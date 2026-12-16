//! Which stats of a hidden-spread Pokémon one computation read (U11, decisions.md "Phase 3 hidden spreads: the
//! guesses, the guaranteed range and narrowing (U11)").
//!
//! When the calculator evaluates an opponent's Pokémon under one guessed spread (calc/core/src/hidden.rs), it
//! records which of that Pokémon's stored stats the computation read, and how. Two guesses that agree on every
//! stat a computation read give that computation the same answer: the computation is deterministic and the
//! guesses differ in nothing else it reads (the hidden Pokémon's exact HP stays unknown in the player's view, and
//! its spread is only read by Stance Change, which is recorded as reading everything). hidden.rs uses this to
//! compute each distinct case once, and to pick the guaranteed range's method.
//!
//! The rule that keeps this sound: **every read of a Pokémon's stored stats (`Mon.stats`) or spread (`Mon.spread`)
//! goes through `note`, `note_other` or `note_all`.** engine/test/calc_buckets.test.js scans calc/core/src and
//! fails naming any read outside the allowed places (`READ_SITES`).
//!
//! A read is recorded when tracking is on and the Stats read are equal to the guess: the hidden Pokémon's always
//! are; another Pokémon whose five stats happen to be equal is recorded too, which only makes a key finer (safe).

use crate::damage::StatId;
use crate::input::Stats;
use std::cell::Cell;

/// A stat read by the damage formula's attack or defence number (`calculateStat`), where the value only moves
/// the answer one way.
pub const ATK: u8 = 1;
pub const DEF: u8 = 2;
pub const SPA: u8 = 4;
pub const SPD: u8 = 8;
pub const SPE: u8 = 16;
/// A stat read anywhere else (getStat for a choice, a base-power callback, speed): no monotone rule is assumed.
pub const OTHER: u8 = 32;
/// The spread itself was read (Stance Change re-derives every stat from it): the key is every stat.
pub const ALL: u8 = 64;
pub const STAT_BITS: u8 = ATK | DEF | SPA | SPD | SPE;

/// The source files and functions allowed to read `.stats` / `.spread` fields (the source-scan test's list).
pub const READ_SITES: &[(&str, &str)] = &[
    ("damage.rs", "calculate_stat"),
    ("damage.rs", "get_stat"),
    ("damage.rs", "values"),
    ("handlers/abilities.rs", "stance_change"),
    ("speed.rs", "stat_of"),
    ("hidden.rs", "*"),
    ("track.rs", "*"),
    // (U12) the fact assembly and the what-ifs read stats only between computations: each of these checks that no
    // tracking is on (`assert_idle`), so a read here can never be missed by a tracked computation
    ("facts.rs", "known"),
    ("whatif.rs", "spread_six"),
    ("whatif.rs", "clear_leaving"),
    ("whatif.rs", "mega_evolve"),
];

#[derive(Clone, Copy)]
struct Track {
    guess: [i32; 5],
    mask: u8,
}

thread_local! {
    static TRACK: Cell<Option<Track>> = const { Cell::new(None) };
}

fn arr(s: &Stats) -> [i32; 5] {
    [s.atk, s.def, s.spa, s.spd, s.spe]
}

pub fn bit(stat: StatId) -> u8 {
    match stat {
        StatId::Atk => ATK,
        StatId::Def => DEF,
        StatId::Spa => SPA,
        StatId::Spd => SPD,
        StatId::Spe => SPE,
    }
}

/// Starts recording reads of a Pokémon whose stats equal `guess`.
pub fn begin(guess: &Stats) {
    TRACK.with(|t| t.set(Some(Track { guess: arr(guess), mask: 0 })));
}

/// (U12) Err while a computation is being tracked: the fact assembly's own reads of stats (READ_SITES' facts.rs and
/// whatif.rs entries) must run between computations, never inside one.
pub fn assert_idle() -> Result<(), String> {
    if TRACK.with(|t| t.get().is_some()) {
        return Err("a stats read outside the tracked places ran while a computation was tracked".to_string());
    }
    Ok(())
}

/// Stops recording and returns what was read.
pub fn end() -> u8 {
    TRACK.with(|t| t.replace(None).map_or(0, |x| x.mask))
}

fn add(stats: &Stats, bits: u8) {
    TRACK.with(|t| {
        if let Some(mut x) = t.get() {
            if x.guess == arr(stats) {
                x.mask |= bits;
                t.set(Some(x));
            }
        }
    });
}

/// A stored stat read for the damage formula's attack or defence number (calculateStat).
pub fn note(stats: &Stats, stat: StatId) {
    add(stats, bit(stat));
}

/// A stored stat read for anything else (getStat for a choice, speed, a power callback).
pub fn note_other(stats: &Stats, stat: StatId) {
    add(stats, bit(stat) | OTHER);
}

/// The spread read (every stat derived from it).
pub fn note_all(stats: &Stats) {
    add(stats, STAT_BITS | OTHER | ALL);
}
