//! What Python calls (vespasian/rschooser/chooser.py). A panic never crosses into Python: it comes back as an error.

mod math;
mod model;
mod wire;

use std::panic::{catch_unwind, AssertUnwindSafe};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Mutex;

use model::{Model, Scratch};

/// The number of positions that go through the model together: their token rows and widest layer stay in the processor's cache.
const CHUNK: usize = 64;

/// The hash of the sources this was built from, 64 hex characters (vespasian/rschooser/build.py works it out).
#[no_mangle]
pub static CHOOSER_BUILD_HASH: [u8; 64] = {
    let (from, mut to, mut i) = (env!("VESPASIAN_CHOOSER_BUILD_HASH").as_bytes(), [0; 64], 0);
    while i < 64 {
        to[i] = from[i];
        i += 1;
    }
    to
};

/// The weights and how to read a position (chooser.py writes both), the 16 bytes every block must start with, and whether the
/// transformer's layers run in half precision. Null on an error.
///
/// # Safety
/// `x`, `plan` and `head` point to nx, np and 16 values.
#[no_mangle]
pub unsafe extern "C" fn chooser_new(x: *const f32, nx: usize, plan: *const i32, np: usize, head: *const u8, half: i32) -> *mut Model {
    catch_unwind(|| {
        let (x, plan) = (std::slice::from_raw_parts(x, nx), std::slice::from_raw_parts(plan, np));
        Box::into_raw(Box::new(Model::new(x, plan, *(head as *const [u8; 16]), half != 0)))
    })
    .unwrap_or(std::ptr::null_mut())
}

/// # Safety
/// `m` came from chooser_new and is not used again.
#[no_mangle]
pub unsafe extern "C" fn chooser_free(m: *mut Model) {
    drop(Box::from_raw(m));
}

/// Scores n blocks on `threads` threads: logits [n, width], value [n]. 0, or 1 + the place of a block that can't be read, or -1.
///
/// # Safety
/// `m` came from chooser_new; blocks and sizes hold n entries, each block that many bytes; logits and value have room.
#[no_mangle]
pub unsafe extern "C" fn chooser_run(m: *const Model, blocks: *const *const u8, sizes: *const usize, n: usize, width: usize,
                                     threads: usize, logits: *mut f32, value: *mut f32) -> i64 {
    let done = catch_unwind(AssertUnwindSafe(|| {
        let m = &*m;
        let (at, len) = (std::slice::from_raw_parts(blocks, n), std::slice::from_raw_parts(sizes, n));
        let mut read = Vec::with_capacity(n);
        for i in 0..n {
            match m.read(std::slice::from_raw_parts(at[i], len[i])) {
                Some(b) if b.n_joint.max(b.n_preview) <= width => read.push(b),
                _ => return 1 + i as i64,
            }
        }
        let mut s = Scratch::default();
        let shared = m.shared(&read, &mut s);
        let logits = std::slice::from_raw_parts_mut(logits, n * width);
        let value = std::slice::from_raw_parts_mut(value, n);
        let parts: Vec<_> = logits.chunks_mut(CHUNK * width).zip(value.chunks_mut(CHUNK)).map(|p| Mutex::new(Some(p))).collect();
        let next = AtomicUsize::new(0);
        let work = |s: &mut Scratch| loop {
            let i = next.fetch_add(1, Ordering::Relaxed);
            let Some(p) = parts.get(i) else { break };
            let (l, v) = p.lock().unwrap().take().unwrap();
            m.choose(&read, i * CHUNK, &shared, width, l, v, s);
        };
        std::thread::scope(|scope| {
            for _ in 1..threads {
                scope.spawn(|| work(&mut Scratch::default()));
            }
            work(&mut s);
        });
        0
    }));
    done.unwrap_or(-1)
}
