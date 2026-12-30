//! The registry of ported handlers (decisions.md, "Phase 3 handler table and status sources"). Each entry is
//! one handler-table row the calculator computes exactly: its kind and id, the handler events it ports, the
//! Showdown file and handler it was ported from, and every input field the port reads (3.15c). The handler
//! table generator (engine/tools/calc_gen.js) reads this registry through the addon to give such rows the
//! status 'ported'. Rows not here take their status from calc/data/handler-status.json (status.rs).
//!
//! The four lists are filled by the handler units (conditions, items, abilities, moves).
//!
//! Event dispatch (added in U5): every ported handler that runs on a numeric event is one variant of `H`. For an
//! event, `listeners()` collects the handlers present (each module adds its own) with Showdown's sort keys, and
//! `apply()` runs one of them; the order and the ties are events.rs's.

pub mod abilities;
pub mod conditions;
pub mod items;
pub mod moves;

use crate::arith::Chain;
use crate::damage::Ctx;
use crate::events::{Key, Ret};
use crate::input::Sym;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Ported {
    /// 'item' | 'ability' | 'move' | 'condition'
    pub kind: &'static str,
    pub id: &'static str,
    /// The handler-table events this port covers (the row's `events`).
    pub events: &'static [&'static str],
    /// Showdown source file it was ported from (relative to the Showdown package, e.g. "data/items.ts").
    pub file: &'static str,
    /// The handler, e.g. "Items.choiceband.onModifyAtk".
    pub handler: &'static str,
    /// Input fields the port reads (names as in engine/src/harness/calc_coverage.js).
    pub reads: &'static [&'static str],
}

/// Every ported handler, in kind order.
pub fn registry() -> Vec<Ported> {
    let mut out = Vec::new();
    out.extend_from_slice(conditions::PORTED);
    out.extend_from_slice(items::PORTED);
    out.extend_from_slice(abilities::PORTED);
    out.extend_from_slice(moves::PORTED);
    out.extend_from_slice(crate::speed::PORTED);
    out
}

/// Whether `kind:id` is ported (the registry, read once).
pub fn is_ported(kind: &str, id: &str) -> bool {
    use std::collections::HashSet;
    use std::sync::OnceLock;
    static SET: OnceLock<HashSet<(&'static str, &'static str)>> = OnceLock::new();
    SET.get_or_init(|| registry().iter().map(|p| (p.kind, p.id)).collect()).contains(&(kind, id))
}

/// The registry as JSON (for the handler-table generator).
pub fn registry_json() -> serde_json::Value {
    serde_json::Value::Array(
        registry()
            .iter()
            .map(|p| {
                serde_json::json!({
                    "kind": p.kind, "id": p.id, "events": p.events,
                    "source": {"file": p.file, "handler": p.handler}, "reads": p.reads,
                })
            })
            .collect(),
    )
}

/// The numeric events the ported handlers run on.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Ev {
    /// runEvent('BasePower', source, target, move, basePower, true)
    BasePower,
    /// runEvent('ModifyAtk' / 'ModifySpA', source, target, move, attack)
    ModifyAtk,
    ModifySpA,
    /// runEvent('ModifyDef' / 'ModifySpD', target, source, move, defense)
    ModifyDef,
    ModifySpD,
    /// runEvent('ModifyDamage', source, target, move, baseDamage)
    ModifyDamage,
    /// runEvent('ModifyAccuracy', target, source, move, accuracy)
    ModifyAccuracy,
    /// runEvent('Effectiveness', target, type, move, typeMod), once per defending type
    Effectiveness(Sym),
}

/// One ported handler on a numeric event.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum H {
    Cond(conditions::C),
    /// an item handler (U6)
    Item(items::I),
    /// an ability handler (U7)
    Abil(abilities::A),
    /// (U8) a move's own handler or a move volatile's
    Move(moves::M),
}

impl H {
    /// Whether the handler does the same to every value (events.rs `Steady`): it chains the same modifiers, or returns
    /// `modify(value, x)` with the same x, whatever the event's value and the chain so far (items and moves name both
    /// unused in their `apply`; a new kind of condition or ability handler has to be put on one side here).
    pub fn steady(&self) -> bool {
        use {abilities::A, conditions::C};
        match self {
            H::Cond(C::DeltaStream) => false,
            H::Cond(
                C::Gem | C::HelpingHand(_) | C::Charge | C::ElectricTerrain | C::GrassyTerrain | C::MistyTerrain
                | C::PsychicTerrain | C::Reflect(_) | C::LightScreen(_) | C::AuroraVeil(_) | C::Gravity | C::Sandstorm
                | C::Snowscape,
            ) => true,
            H::Item(_) | H::Move(_) => true,
            H::Abil(A::Chain(..) | A::ChainF(_) | A::Modify(_)) => true,
            H::Abil(A::Technician | A::Value(_)) => false,
        }
    }
}

/// Every ported handler present for this event, with its sort key.
pub fn listeners(ctx: &Ctx, ev: Ev) -> Result<Vec<(Key, H)>, String> {
    let mut out = Vec::new();
    conditions::listeners(ctx, ev, &mut out)?;
    items::listeners(ctx, ev, &mut out)?;
    abilities::listeners(ctx, ev, &mut out)?;
    moves::listeners(ctx, ev, &mut out)?;
    Ok(out)
}

/// Runs one handler.
pub fn apply(ctx: &Ctx, ev: Ev, h: &H, relay: i64, chain: &mut Chain) -> Ret {
    match h {
        H::Cond(c) => conditions::apply(ctx, ev, c, relay, chain),
        H::Item(i) => items::apply(ctx, ev, i, relay, chain),
        H::Abil(a) => abilities::apply(ctx, ev, a, relay, chain),
        H::Move(m) => moves::apply(ctx, ev, m, relay, chain),
    }
}

/// Runs a numeric event over every ported handler present.
pub fn run(ctx: &Ctx, ev: Ev, relay: i64) -> Result<i64, String> {
    let ls = listeners(ctx, ev)?;
    crate::events::run_numeric(&ls, relay, |h, v, c| apply(ctx, ev, h, v, c))
}
