//! The pool as C functions, for Python's ctypes (vespasian/rsbattles/pool.py, which says what each does). ctypes releases Python's lock
//! during a call. A pool is used by one caller at a time.

mod memory;

use serde::Deserialize;
use std::ffi::{c_char, CString};
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::path::Path;
use std::sync::Arc;
use vespasian_battles::{Answer, Batch, Pool, Spec};
use vespasian_inputs::Shared;

#[global_allocator]
static MEMORY: memory::Keeping = memory::Keeping;

/// An answer, as Python lays it out.
#[repr(C)]
pub struct RawAnswer {
    game: u64,
    q: u32,
    choice: u32,
}

/// One decision; its block starts at `at` of the batch's blocks.
#[repr(C)]
pub struct RawRow {
    game: u64,
    at: u64,
    len: u32,
    round: u32,
    q: u32,
    n: u32,
    side: u8,
    kind: u8,
    hidden: u8,
}

/// What a step gave; every pointer lasts until `vb_free`. Python reads the fields in this order.
#[repr(C)]
pub struct Out {
    rows: *const RawRow,
    n_rows: u64,
    blocks: *const u8,
    n_blocks: u64,
    /// UTF-8: a line for each row, its 12 places with a tab between two
    places: *const u8,
    n_places: u64,
    /// UTF-8: a line of JSON for each game that ended
    ends: *const u8,
    n_ends: u64,
    /// UTF-8: why nothing was played, if this is not empty
    error: *const u8,
    n_error: u64,
    forced: u64,
    held: (Vec<RawRow>, Vec<u8>, String, String, String),
}

#[derive(Deserialize)]
struct SpecText {
    id: u64,
    seed: u32,
    teams: [String; 2],
    closed: bool,
    training: bool,
    shuffle: bool,
    record: bool,
}

fn out(result: Result<Batch, String>) -> *mut Out {
    let (batch, error) = result.map_or_else(|e| (Batch::default(), e), |b| (b, String::new()));
    let (mut rows, mut places, mut at) = (Vec::with_capacity(batch.rows.len()), String::new(), 0);
    for row in &batch.rows {
        let a = &row.ask;
        rows.push(RawRow { game: row.game, at, len: a.len as u32, round: a.round, q: a.q, n: a.n, side: a.side as u8, kind: a.kind,
            hidden: row.hidden.into() });
        at += a.len as u64;
        places += &a.places.join("\t");
        places.push('\n');
    }
    let ends: String = batch.ends.iter().map(|e| format!("{e}\n")).collect();
    let held = (rows, batch.blocks, places, ends, error);
    Box::into_raw(Box::new(Out { rows: held.0.as_ptr(), n_rows: held.0.len() as u64, blocks: held.1.as_ptr(), n_blocks: held.1.len() as u64,
        places: held.2.as_ptr(), n_places: held.2.len() as u64, ends: held.3.as_ptr(), n_ends: held.3.len() as u64, error: held.4.as_ptr(),
        n_error: held.4.len() as u64, forced: batch.forced, held }))
}

/// `n` things at `p`; none may be a null pointer.
///
/// # Safety
/// `p` points to `n` of them unless `n` is 0.
unsafe fn list<'a, T>(p: *const T, n: u64) -> &'a [T] {
    if n == 0 { &[] } else { std::slice::from_raw_parts(p, n as usize) }
}

unsafe fn text<'a>(p: *const u8, n: u64) -> Result<&'a str, String> {
    std::str::from_utf8(list(p, n)).map_err(|e| e.to_string())
}

/// The hash of the sources this was built from.
#[no_mangle]
pub extern "C" fn vb_build_hash() -> *const c_char {
    concat!(env!("VESPASIAN_BATTLES_BUILD_HASH"), "\0").as_ptr().cast()
}

/// A pool, or null with the reason in `error` (freed with `vb_free_text`).
///
/// # Safety
/// Each text is `n` bytes; `error` can be written.
#[no_mangle]
pub unsafe extern "C" fn vb_open(root: *const u8, n_root: u64, buckets: *const u8, n_buckets: u64, sets: *const u8, n_sets: u64, threads: u32,
    error: *mut *mut c_char) -> *mut Pool {
    let open = || -> Result<Pool, String> {
        let shared = Shared::load(Path::new(text(root, n_root)?), text(buckets, n_buckets)?, text(sets, n_sets)?)?;
        Ok(Pool::new(Arc::new(shared), threads as usize, memory::give_back))
    };
    match catch_unwind(AssertUnwindSafe(open)).unwrap_or_else(|_| Err("it panicked".into())) {
        Ok(pool) => Box::into_raw(Box::new(pool)),
        Err(e) => {
            *error = CString::new(e.replace('\0', " ")).unwrap_or_default().into_raw();
            std::ptr::null_mut()
        }
    }
}

/// `Pool::step`. `new`: a JSON list of games. Never null.
///
/// # Safety
/// `pool` is of `vb_open`, and nobody else uses it now.
#[no_mangle]
pub unsafe extern "C" fn vb_step(pool: *mut Pool, answers: *const RawAnswer, n_answers: u64, new: *const u8, n_new: u64) -> *mut Out {
    let step = || -> Result<Batch, String> {
        let answers: Vec<Answer> = list(answers, n_answers).iter().map(|a| Answer { game: a.game, q: a.q, choice: a.choice }).collect();
        let new: Vec<SpecText> = serde_json::from_str(text(new, n_new)?).map_err(|e| format!("the new games: {e}"))?;
        let new = new.into_iter().map(|s| Spec { id: s.id, seed: s.seed, teams: s.teams, closed: s.closed, training: s.training,
            shuffle: s.shuffle, record: s.record }).collect();
        (*pool).step(&answers, new)
    };
    out(catch_unwind(AssertUnwindSafe(step)).unwrap_or_else(|_| Err("it panicked".into())))
}

/// How many games are being played.
///
/// # Safety
/// `pool` is of `vb_open`.
#[no_mangle]
pub unsafe extern "C" fn vb_games(pool: *const Pool) -> u64 {
    (*pool).len() as u64
}

/// # Safety
/// `out` is of `vb_step` and freed once.
#[no_mangle]
pub unsafe extern "C" fn vb_free(out: *mut Out) {
    drop(Box::from_raw(out));
}

/// # Safety
/// `text` is the error of `vb_open` and freed once.
#[no_mangle]
pub unsafe extern "C" fn vb_free_text(text: *mut c_char) {
    drop(CString::from_raw(text));
}

/// # Safety
/// `pool` is of `vb_open` and closed once.
#[no_mangle]
pub unsafe extern "C" fn vb_close(pool: *mut Pool) {
    drop(Box::from_raw(pool));
}
