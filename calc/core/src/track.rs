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
//! The same holds for the exact HP and max HP (`Mon.hp`, `Mon.maxhp`), which hidden.rs shares one computation across:
//! the values a hit gives before Showdown's damage step are the same for every HP the shown percentage allows, unless
//! something before that step read the exact HP (Volt Absorb's heal, a base power from the target's HP). **Every read
//! of a Pokémon's exact HP or max HP goes through `exact_hp`, `exact_maxhp` or `hp_for_power`, or is one of `HP_READ_SITES`**, each of
//! which gives the same answer for every HP of one shown percentage or is the damage step itself
//! (engine/test/calc_hpband.test.js scans for any other).
//!
//! A read is recorded when tracking is on and the Stats read are equal to the guess: the hidden Pokémon's always
//! are; another Pokémon whose five stats happen to be equal is recorded too, which only makes a key finer (safe).

use crate::damage::StatId;
use crate::input::{Mon, Stats, Sym};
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

/// The functions allowed to read `.hp` / `.maxhp` without recording it (the source-scan test's list), and why a
/// computation that only reads the HP there can stand for every HP of the band.
pub const HP_READ_SITES: &[(&str, &str)] = &[
    // the same answer for every HP one shown percentage allows, and for the percentage alone: `hp > 0` is `shown > 0`
    // and `hp >= maxhp` is `shown == 100` (hidden.rs `shown`)
    ("battle.rs", "has_hp"),
    ("battle.rs", "full_hp"),
    ("speed.rs", "full_hp"),
    // the damage step: what else it reads is the DealtPlan, which gives its values for any HP
    ("damage.rs", "dealt_lists"),
    // the HP that step runs on, kept with a hit that other guesses repeat (hidden.rs `Hit`)
    ("damage.rs", "values"),
    // these run between computations, never inside one
    ("facts.rs", "known"),
    ("facts.rs", "survives"),
    ("facts.rs", "legal_hp_bounds"),
    ("facts.rs", "pair_fact"),
    ("whatif.rs", "standing"),
    ("whatif.rs", "place_in"),
    ("whatif.rs", "mega_evolve"),
    ("hidden.rs", "*"),
    ("track.rs", "*"),
];

/// What one computation read of the guessed Pokémon.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Reads {
    /// which stats, and how (the bits above)
    pub mask: u8,
    /// its exact HP or max HP was read before the damage step: the answer holds for this HP only
    pub exact_hp: bool,
    /// that HP was read for the move's base power and nothing else: the answer holds for every HP that gives that power
    /// (the move and its base power before the HP counted; handlers/moves.rs `attacker_hp_power`)
    pub hp_power: Option<(Sym, i64)>,
    /// some Pokémon's stats were worked out from its spread again (Stance Change): from there on it has stats that are
    /// not in the input, so they could equal a guess's without the input showing it
    pub derived: bool,
}

#[derive(Clone, Copy)]
struct Track {
    guess: [i32; 5],
    reads: Reads,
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
    TRACK.with(|t| t.set(Some(Track { guess: arr(guess), reads: Reads::default() })));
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
pub fn end() -> Reads {
    TRACK.with(|t| t.replace(None).map_or(Reads::default(), |x| x.reads))
}

/// `hp_read`: also its exact HP, for a base power (Some) or for anything else.
fn record(stats: &Stats, bits: u8, hp_read: Option<Option<(Sym, i64)>>) {
    TRACK.with(|t| {
        if let Some(mut x) = t.get() {
            if x.guess == arr(stats) {
                x.reads.mask |= bits;
                if let Some(power) = hp_read {
                    x.reads.hp_power = power.filter(|_| !x.reads.exact_hp || x.reads.hp_power == power);
                    x.reads.exact_hp = true;
                }
                t.set(Some(x));
            }
        }
    });
}

/// A stored stat read for the damage formula's attack or defence number (calculateStat).
pub fn note(stats: &Stats, stat: StatId) {
    record(stats, bit(stat), None);
}

/// A stored stat read for anything else (getStat for a choice, speed, a power callback).
pub fn note_other(stats: &Stats, stat: StatId) {
    record(stats, bit(stat) | OTHER, None);
}

/// The spread read (every stat derived from it). The Pokémon goes on with stats that are not the guess's, so what is
/// read of it from here on is not recognised: its HP counts as read.
pub fn note_all(stats: &Stats) {
    record(stats, STAT_BITS | OTHER | ALL, Some(None));
    TRACK.with(|t| {
        if let Some(mut x) = t.get() {
            x.reads.derived = true;
            t.set(Some(x));
        }
    });
}

/// The guessed Pokémon is recognised by its stats, as for the stat reads (one without stats is never the guessed one).
fn note_hp(m: &Mon, power: Option<(Sym, i64)>) {
    if let Some(s) = &m.stats {
        record(s, 0, Some(power));
    }
}

/// `m.hp` and `m.maxhp`, read for the base power of move `id` (`base` before the HP counts) and nothing else.
pub fn hp_for_power(m: &Mon, id: Sym, base: i64) -> (Option<i32>, Option<i32>) {
    note_hp(m, Some((id, base)));
    (m.hp, m.maxhp)
}

/// `m.hp`, recorded: a read of the exact HP before the damage step.
pub fn exact_hp(m: &Mon) -> Option<i32> {
    note_hp(m, None);
    m.hp
}

/// `m.maxhp`, recorded.
pub fn exact_maxhp(m: &Mon) -> Option<i32> {
    note_hp(m, None);
    m.maxhp
}
