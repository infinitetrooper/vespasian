//! The handler table's rows (calc/data/handler-rows.json, generated from the pinned Showdown by
//! engine/tools/calc_gen.js; compiled in by calc/core/build.rs) and each row's status as the calculator sees it:
//! ported (in the registry, handlers/mod.rs), reviewed as not damage- or speed-affecting or as 'not computed'
//! (handler-status.json, status.rs), or not yet assigned.
//!
//! The calculator computes a value only when every row present in the computation is either ported or reviewed
//! as not affecting it; any other row present marks the answer 'not computed' with that row named in the cause
//! [C12]. This is what keeps an attack whose handler is not ported yet from getting a wrong value.

use crate::input::Sym;

include!(concat!(env!("OUT_DIR"), "/rows_gen.rs"));

/// The four kinds of handler-table rows.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum RowKind {
    Condition,
    Item,
    Ability,
    Move,
}

impl RowKind {
    pub fn as_str(self) -> &'static str {
        match self {
            RowKind::Condition => "condition",
            RowKind::Item => "item",
            RowKind::Ability => "ability",
            RowKind::Move => "move",
        }
    }

    fn codes(self) -> &'static [i32] {
        match self {
            RowKind::Condition => &ROWS_CONDITION,
            RowKind::Item => &ROWS_ITEM,
            RowKind::Ability => &ROWS_ABILITY,
            RowKind::Move => &ROWS_MOVE,
        }
    }
}

/// Whether `id` has a row of this kind whose every event is about speed or action order only (onModifySpe,
/// onFractionalPriority, onModifyPriority, getActionSpeed) (U5). Such a row cannot change a damage value unless
/// the move reads speed (damage.rs).
pub fn is_speed_only(kind: RowKind, id: Sym) -> bool {
    let codes: &[i32] = match kind {
        RowKind::Condition => &SPEED_ONLY_CONDITION,
        RowKind::Item => &SPEED_ONLY_ITEM,
        RowKind::Ability => &SPEED_ONLY_ABILITY,
        RowKind::Move => &SPEED_ONLY_MOVE,
    };
    id.0 > 0 && codes.binary_search(&id.0).is_ok()
}

/// Whether `id` has a row of this kind.
pub fn is_row(kind: RowKind, id: Sym) -> bool {
    id.0 > 0 && kind.codes().binary_search(&id.0).is_ok()
}

/// A row's status for the calculator.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum RowStatus {
    /// no row: nothing in Showdown's data changes damage, accuracy, type or speed through this id
    NoRow,
    /// ported: the calculator computes it (the registry names the Showdown handler it was ported from)
    Ported,
    /// reviewed as not damage- or speed-affecting (the reason is in handler-status.json)
    NotAffecting,
    /// reviewed as 'not computed', with its cause
    NotComputed(&'static str),
    /// a row no unit has ported or reviewed yet
    Unassigned,
}

/// The status of the row `kind:id`.
pub fn status(kind: RowKind, id: Sym) -> RowStatus {
    if !is_row(kind, id) {
        return RowStatus::NoRow;
    }
    let text = id.text(&[]);
    if crate::handlers::is_ported(kind.as_str(), &text) {
        return RowStatus::Ported;
    }
    for s in crate::status::STATUS.iter() {
        if s.kind == kind.as_str() && s.id == text {
            return match s.status {
                "not_affecting" => RowStatus::NotAffecting,
                _ => RowStatus::NotComputed(s.text),
            };
        }
    }
    RowStatus::Unassigned
}

/// The cause a row present in a computation gives for 'not computed', or None when the row lets the
/// computation go ahead (no row, ported, or reviewed as not affecting).
pub fn blocking_cause(kind: RowKind, id: Sym) -> Option<String> {
    match status(kind, id) {
        RowStatus::NoRow | RowStatus::Ported | RowStatus::NotAffecting => None,
        RowStatus::NotComputed(c) => Some(format!("{}:{}: {}", kind.as_str(), id.text(&[]), c)),
        RowStatus::Unassigned => Some(format!("{}:{}: handler not ported yet", kind.as_str(), id.text(&[]))),
    }
}

/// Per dictionary code, one bit per row kind: `blocking_cause` gives a cause (bits 0-3), `is_speed_only` (bits 4-7);
/// and `move_reads_speed_ref` (bit 8). Fixed data of the build, worked out once per process from those definitions
/// themselves (calc/core/tests/rows.rs compares every code), so the usual case (nothing blocks) builds no text.
fn flags(id: Sym) -> u16 {
    use std::sync::OnceLock;
    static FLAGS: OnceLock<Vec<u16>> = OnceLock::new();
    if id.0 <= 0 {
        return 0;
    }
    let t = FLAGS.get_or_init(|| {
        let of = |code: usize| -> u16 {
            let id = Sym(code as i32);
            let mut f = 0;
            for kind in KINDS {
                f |= (blocking_cause(kind, id).is_some() as u16) << kind as u16;
                f |= (is_speed_only(kind, id) as u16) << (SPEED_ONLY + kind as u16);
            }
            f | (move_reads_speed_ref(id) as u16) << READS_SPEED
        };
        (0..=crate::input::DICT.len()).map(of).collect()
    });
    t[id.0 as usize]
}

const KINDS: [RowKind; 4] = [RowKind::Condition, RowKind::Item, RowKind::Ability, RowKind::Move];
const SPEED_ONLY: u16 = 4;
const READS_SPEED: u16 = 8;

/// The kinds of `id`'s rows that block a computation (bits 0-3): those with a blocking cause, without the rows about
/// speed only when speed cannot matter.
fn blocking_kinds(id: Sym, speed_matters: bool) -> u16 {
    let f = flags(id);
    f & 0xf & if speed_matters { 0xf } else { !(f >> SPEED_ONLY) }
}

/// Whether the row `kind:id` blocks a computation (`blocking_cause` gives its cause), a row about speed only
/// (`is_speed_only`) only when `speed_matters`.
pub fn may_block(kind: RowKind, id: Sym, speed_matters: bool) -> bool {
    blocking_kinds(id, speed_matters) & 1 << kind as u16 != 0
}

/// `may_block` for a row of any kind with this id (see `condition_blocking_cause`).
pub fn may_block_condition(id: Sym, speed_matters: bool) -> bool {
    blocking_kinds(id, speed_matters) != 0
}

/// Whether the move's own port reads speed (Gyro Ball, Electro Ball and the like read getStat('spe')), so rows
/// about speed only can change its damage.
pub fn move_reads_speed(move_id: Sym) -> bool {
    flags(move_id) & 1 << READS_SPEED != 0
}

/// The definition of `move_reads_speed`: the registry's reads of the move.
pub fn move_reads_speed_ref(move_id: Sym) -> bool {
    use std::collections::HashSet;
    use std::sync::OnceLock;
    static SET: OnceLock<HashSet<&'static str>> = OnceLock::new();
    SET.get_or_init(|| {
        crate::handlers::registry()
            .iter()
            .filter(|p| p.kind == "move" && p.reads.iter().any(|r| r.ends_with(".spe") || r.contains("speed")))
            .map(|p| p.id)
            .collect()
    })
    .contains(move_id.text(&[]))
}

/// For a condition id (a status, volatile, weather, terrain, pseudo-weather, side condition or species
/// condition): the blocking cause of every row with that id, of any kind. Showdown resolves such an id to
/// data/conditions.ts, else to the move, ability or item whose embedded condition it is; the calculator checks
/// every kind, so no owner can be missed.
pub fn condition_blocking_cause(id: Sym) -> Option<String> {
    if id.0 <= 0 {
        return None;
    }
    for kind in [RowKind::Condition, RowKind::Move, RowKind::Ability, RowKind::Item] {
        if let Some(c) = blocking_cause(kind, id) {
            return Some(c);
        }
    }
    None
}
