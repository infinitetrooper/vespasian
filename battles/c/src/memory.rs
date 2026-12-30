//! The allocator of this library: the system's, with each thread keeping the small blocks it frees for its own next use.
//!
//! A game asks for and gives back hundreds of small blocks per decision, and the system's allocator took about a sixth of the
//! time. Here most of them are a list's first block taken off or put on. Every block still comes from the system's allocator
//! on its own and can go back to it from any thread, so a block freed on another thread than the one that asked for it is
//! simply kept there. A thread keeps at most `KEEP` bytes of each size; what is more goes back at once.

use std::alloc::{GlobalAlloc, Layout, System};
use std::cell::Cell;
use std::ptr::null_mut;

pub struct Keeping;

/// Sizes go up by `FINE` until `FINE * FINE_SIZES`, then by `COARSE` until `LARGEST`.
const FINE: usize = 16;
const FINE_SIZES: usize = 64;
const COARSE: usize = 512;
const LARGEST: usize = 8192;
const SIZES: usize = FINE_SIZES + (LARGEST - FINE * FINE_SIZES) / COARSE;
/// how much of each size a thread keeps, in bytes
const KEEP: usize = 1 << 16;

/// A kept block's first bytes: the next one of its size.
struct Kept {
    next: *mut Kept,
}

struct Shelf {
    first: Cell<*mut Kept>,
    /// how many blocks are on it
    count: Cell<u32>,
}

thread_local! {
    // nothing here needs dropping, so a thread can allocate until its very end (see `give_back`)
    static SHELVES: [Shelf; SIZES] = const { [const { Shelf { first: Cell::new(null_mut()), count: Cell::new(0) } }; SIZES] };
}

/// Which shelf a block of this layout belongs to, or None for the system's allocator.
#[inline(always)]
fn shelf(size: usize, align: usize) -> Option<usize> {
    if align > FINE || size > LARGEST || size == 0 {
        None
    } else if size <= FINE * FINE_SIZES {
        Some((size - 1) / FINE)
    } else {
        Some(FINE_SIZES + (size - FINE * FINE_SIZES - 1) / COARSE)
    }
}

/// The size of a shelf's blocks.
#[inline(always)]
const fn size_of_shelf(i: usize) -> usize {
    if i < FINE_SIZES { (i + 1) * FINE } else { FINE * FINE_SIZES + (i + 1 - FINE_SIZES) * COARSE }
}

fn layout(i: usize) -> Layout {
    // SAFETY: the alignment is a power of two, and the size is far from the largest there is
    unsafe { Layout::from_size_align_unchecked(size_of_shelf(i), FINE) }
}

// SAFETY: a block of a shelf's size always has that shelf's own layout for the system's allocator, whatever smaller layout the
// caller asked with; the shelf is found from the caller's layout, which is the same when the block comes back. A kept block is on
// one list, of one thread, and nobody else has it.
unsafe impl GlobalAlloc for Keeping {
    #[inline]
    unsafe fn alloc(&self, wanted: Layout) -> *mut u8 {
        let Some(i) = shelf(wanted.size(), wanted.align()) else { return System.alloc(wanted) };
        SHELVES.with(|s| {
            let first = s[i].first.get();
            if first.is_null() {
                return System.alloc(layout(i));
            }
            s[i].first.set((*first).next);
            s[i].count.set(s[i].count.get() - 1);
            first.cast()
        })
    }

    #[inline]
    unsafe fn dealloc(&self, block: *mut u8, was: Layout) {
        let Some(i) = shelf(was.size(), was.align()) else { return System.dealloc(block, was) };
        SHELVES.with(|s| {
            let count = s[i].count.get();
            if (count as usize + 1) * size_of_shelf(i) > KEEP {
                return System.dealloc(block, layout(i));
            }
            let kept: *mut Kept = block.cast();
            (*kept).next = s[i].first.get();
            s[i].first.set(kept);
            s[i].count.set(count + 1);
        })
    }

    #[inline]
    unsafe fn realloc(&self, block: *mut u8, was: Layout, size: usize) -> *mut u8 {
        let (old, new) = (shelf(was.size(), was.align()), shelf(size, was.align()));
        match (old, new) {
            (Some(a), Some(b)) if a == b => block,
            (None, None) if was.size() != 0 => System.realloc(block, was, size),
            _ => {
                let moved = self.alloc(Layout::from_size_align_unchecked(size, was.align()));
                if !moved.is_null() {
                    std::ptr::copy_nonoverlapping(block, moved, was.size().min(size));
                    self.dealloc(block, was);
                }
                moved
            }
        }
    }
}

/// Gives every block this thread keeps back to the system: a thread that ends calls it last.
pub fn give_back() {
    SHELVES.with(|s| {
        for (i, shelf) in s.iter().enumerate() {
            let mut next = shelf.first.replace(null_mut());
            shelf.count.set(0);
            while !next.is_null() {
                let block = next;
                // SAFETY: the list was this thread's alone, and it is off the shelf now
                unsafe {
                    next = (*block).next;
                    System.dealloc(block.cast(), layout(i));
                }
            }
        }
    })
}
