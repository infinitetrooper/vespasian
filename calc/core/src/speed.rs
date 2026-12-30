//! Speed and action order (unit U9; checks 3.4a-d), ported from the pinned Showdown commit
//! (24c80eefdadc02bbcac1d3a3e69c9f89dad244f7):
//!   - `Pokemon.getStat('spe', false, false)` (sim/pokemon.ts): the stored Speed, the stage from the boost table
//!     (the ModifyBoost event runs first; its only handler in the pinned Champions data, Unaware's, never touches
//!     Speed), the ModifySpe event, then the cap at 10000;
//!   - the ModifySpe handlers: paralysis (data/conditions.ts, priority -101, `finalModify` then 50%), Choice Scarf
//!     and Iron Ball (data/items.ts; `items::spe_modifier`, U6), Chlorophyll, Swift Swim, Sand Rush, Slush Rush, Surge
//!     Surfer, Quick Feet, Slow Start (`abilities::slow_start_active`, U7) and Unburden's volatile
//!     (data/abilities.ts), Tailwind's side condition (data/moves.ts), in Showdown's handler order (events.rs);
//!   - the Champions `Pokemon.getActionSpeed` (data/mods/champions/scripts.ts): the Speed, negated under Trick
//!     Room (no 10000 - speed and no 13-bit truncation, unlike sim/pokemon.ts);
//!   - `Battle.getActionSpeed(action)` (sim/battle.ts) for a move: the base move's priority, the move's own
//!     ModifyPriority (Grassy Glide), the ModifyPriority event (Prankster, Gale Wings), plus the fractional
//!     priority `BattleQueue.resolveAction` sets from the FractionalPriority event (Stall -0.1; Quick Claw and
//!     Quick Draw draw a random number: the fractional priority is then 'random', which the order checks leave
//!     out, as the plan says);
//!   - the order Showdown's queue sorts move actions of one priority into (`comparePriority`: priority, then the
//!     action speed, high first); an exact tie is a random shuffle (`speedSort`), listed here in slot order.
//! Gyro Ball and Electro Ball read `getStat('spe')` of both Pokémon inside getDamage (`damage_speeds`, called by
//! handlers/moves.rs).
//!
//! Every function reads the calculator's input only. Answers carry the 'not computed' marker [C12]: a slot whose
//! stats are not in the input (an opponent's hidden spread), a slot on the opponent's side while it may hold a
//! disguised Pokémon (Illusion), and a slot whose Speed reads the weather while a possibly disguised Pokémon shows a
//! weather-suppressing ability (the ability shown is not its own).

use crate::arith::Chain;
use crate::battle::{self, active_mon, has_ability, has_side_condition, has_volatile, side};
use crate::damage::{Ctx, CAUSE_ILLUSION, CAUSE_STATS_UNKNOWN};
use crate::dex::{self, ability_flags, STATUS};
use crate::events::{self, Key, Ret, SUB_ABILITY, SUB_ITEM, SUB_SIDE, SUB_STATUS, SUB_VOLATILE};
use crate::handlers::{abilities, items, Ported};
use crate::input::{ids, opt_sym, type_idx, Input, InputError, Mon, Sym};
use serde_json::{json, Map, Value};
use std::fmt::Write as _;

const POKEMON: &str = "sim/pokemon.ts";
const BATTLE: &str = "sim/battle.ts";
const CHAMPIONS: &str = "data/mods/champions/scripts.ts";
const CONDITIONS: &str = "data/conditions.ts";
const ITEMS: &str = "data/items.ts";
const AB: &str = "data/abilities.ts";
const MOVES: &str = "data/moves.ts";


/// The speed rows ported here (registered in handlers/mod.rs). Choice Scarf, Iron Ball and Slow Start are
/// registered with their other events by the item and ability units; their onModifySpe runs here.
pub static PORTED: &[Ported] = &[
    Ported { kind: "condition", id: "par", events: &["onModifySpe"], file: CONDITIONS,
        handler: "Conditions.par.onModifySpe (priority -101: finalModify, then 50% unless Quick Feet)",
        reads: &["mon.status", "mon.ability", "mon.volatiles:gastroacid", "mon.stats.spe", "mon.boosts.spe"] },
    Ported { kind: "item", id: "quickclaw", events: &["onFractionalPriority"], file: ITEMS,
        handler: "Items.quickclaw.onFractionalPriority (a random draw: the fractional priority is 'random')",
        reads: &["mon.item", "mon.ability", "field.pseudoWeather:magicroom"] },
    Ported { kind: "ability", id: "chlorophyll", events: &["onModifySpe"], file: AB,
        handler: "Abilities.chlorophyll.onModifySpe (pokemon.effectiveWeather())",
        reads: &["mon.ability", "field.weather", "mon.item", "mon.fainted"] },
    Ported { kind: "ability", id: "galewings", events: &["onModifyPriority"], file: AB,
        handler: "Abilities.galewings.onModifyPriority (a Flying move at full HP)",
        reads: &["mon.ability", "mon.hp", "mon.maxhp", "mon.hpPercent", "mon.moves"] },
    Ported { kind: "ability", id: "prankster", events: &["onModifyPriority"], file: AB,
        handler: "Abilities.prankster.onModifyPriority (a status move)", reads: &["mon.ability", "mon.moves"] },
    Ported { kind: "ability", id: "quickdraw", events: &["onFractionalPriority"], file: AB,
        handler: "Abilities.quickdraw.onFractionalPriority (a random draw for a non-status move: 'random')",
        reads: &["mon.ability", "mon.moves"] },
    Ported { kind: "ability", id: "quickfeet", events: &["onModifySpe"], file: AB,
        handler: "Abilities.quickfeet.onModifySpe (1.5x with a status)", reads: &["mon.ability", "mon.status"] },
    Ported { kind: "ability", id: "sandrush", events: &["onModifySpe"], file: AB,
        handler: "Abilities.sandrush.onModifySpe (field.isWeather('sandstorm'))", reads: &["mon.ability", "field.weather"] },
    Ported { kind: "ability", id: "slushrush", events: &["onModifySpe"], file: AB,
        handler: "Abilities.slushrush.onModifySpe (field.isWeather(['hail', 'snowscape']))", reads: &["mon.ability", "field.weather"] },
    Ported { kind: "ability", id: "stall", events: &["onFractionalPriority"], file: AB,
        handler: "Abilities.stall.onFractionalPriority (the constant -0.1)", reads: &["mon.ability"] },
    Ported { kind: "ability", id: "surgesurfer", events: &["onModifySpe"], file: AB,
        handler: "Abilities.surgesurfer.onModifySpe (field.isTerrain('electricterrain'))", reads: &["mon.ability", "field.terrain"] },
    Ported { kind: "ability", id: "swiftswim", events: &["onModifySpe"], file: AB,
        handler: "Abilities.swiftswim.onModifySpe (pokemon.effectiveWeather())",
        reads: &["mon.ability", "field.weather", "mon.item", "mon.fainted"] },
    Ported { kind: "ability", id: "unburden", events: &["condition.onModifySpe", "onAfterUseItem"], file: AB,
        handler: "Abilities.unburden.condition.onModifySpe (2x with no item); onAfterUseItem (adds that volatile: the input \
             carries the volatile itself)",
        reads: &["mon.volatiles:unburden", "mon.item", "mon.ability", "mon.volatiles:gastroacid"] },
    Ported { kind: "move", id: "electroball", events: &["basePowerCallback"], file: MOVES,
        handler: "Moves.electroball.basePowerCallback (pokemon.getStat('spe') / target.getStat('spe'); speed.rs)",
        reads: &["mon.stats.spe", "mon.boosts.spe", "mon.status", "mon.ability", "mon.item", "mon.volatiles:unburden", "mon.volatiles:gastroacid", "mon.abilityCounter", "side.conditions:tailwind", "field.weather", "field.terrain", "field.pseudoWeather:magicroom"] },
    Ported { kind: "move", id: "grassyglide", events: &["onModifyPriority"], file: MOVES,
        handler: "Moves.grassyglide.onModifyPriority (Grassy Terrain and a grounded user)",
        reads: &["field.terrain", "mon.types", "mon.volatiles", "mon.item", "mon.ability", "field.pseudoWeather:gravity"] },
    Ported { kind: "move", id: "gyroball", events: &["basePowerCallback"], file: MOVES,
        handler: "Moves.gyroball.basePowerCallback (target.getStat('spe') / pokemon.getStat('spe'); speed.rs)",
        reads: &["mon.stats.spe", "mon.boosts.spe", "mon.status", "mon.ability", "mon.item", "mon.volatiles:unburden", "mon.volatiles:gastroacid", "mon.abilityCounter", "side.conditions:tailwind", "field.weather", "field.terrain", "field.pseudoWeather:magicroom"] },
    Ported { kind: "move", id: "tailwind", events: &["condition.onModifySpe"], file: MOVES,
        handler: "Moves.tailwind.condition.onModifySpe (2x on its side)", reads: &["side.conditions:tailwind"] },
    Ported { kind: "move", id: "trickroom", events: &["code:getActionSpeed"], file: CHAMPIONS,
        handler: "Scripts.pokemon.getActionSpeed (the Champions mod: -speed under Trick Room); Pokemon.getStat (sim/pokemon.ts)",
        reads: &["field.pseudoWeather:trickroom", "mon.stats.spe", "mon.boosts.spe"] },
];

/// Showdown files the speed code itself is ported from (besides the handlers' files above).
pub const CODE_SOURCES: &[&str] = &[POKEMON, BATTLE, CHAMPIONS, "sim/battle-queue.ts"];

/// One ModifySpe handler present.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum S {
    Par,
    /// Choice Scarf (1.5) or Iron Ball (0.5)
    Item(u8),
    /// a weather or terrain ability's 2x (already known to apply)
    Double,
    QuickFeet,
    SlowStart,
    Unburden,
    Tailwind,
}

/// `pokemon.effectiveWeather()` as the weather-speed abilities call it: `this.battle.effect` is the ability then,
/// so Mega Sol's branch (a Move, a Weather or Mega Sol itself as the source) never applies; Utility Umbrella is not
/// in the pinned Champions data.
fn weather(input: &Input) -> Sym {
    battle::field_effective_weather(input)
}

fn weather_ability_applies(input: &Input, m: &Mon) -> Option<bool> {
    let w = weather(input);
    let a = m.ability;
    if a == ids::CHLOROPHYLL {
        Some(w == ids::SUNNYDAY || w == ids::DESOLATELAND)
    } else if a == ids::SWIFTSWIM {
        Some(w == ids::RAINDANCE || w == ids::PRIMORDIALSEA)
    } else if a == ids::SANDRUSH {
        Some(w == ids::SANDSTORM)
    } else if a == ids::SLUSHRUSH {
        Some(w == ids::HAIL || w == ids::SNOWSCAPE)
    } else {
        None
    }
}

/// The ModifySpe handlers Showdown's runEvent('ModifySpe', pokemon) finds for an active Pokémon (findEventHandlers:
/// its status, volatiles, ability and item, then its side's conditions; no ally, foe, field or format handler has
/// this event in the pinned data), each with its sort key. A benched Pokémon has none (its handlers are only looked
/// for while it or the source is active).
fn listeners(input: &Input, s: usize, m: &Mon, active: bool) -> Vec<(Key, S)> {
    let mut out = Vec::new();
    if !active {
        return out;
    }
    // status (effect type Status: subOrder 0); onModifySpePriority -101
    if m.status == ids::PAR {
        out.push((Key::new(-101, true, SUB_STATUS), S::Par));
    }
    // volatiles (Condition: 2)
    if has_volatile(m, ids::UNBURDEN) {
        out.push((Key::new(0, true, SUB_VOLATILE), S::Unburden));
    }
    // the ability (7); runEvent skips it while the Pokémon is ignoring its ability (has_ability)
    if has_ability(m, m.ability) {
        match weather_ability_applies(input, m) {
            Some(true) => out.push((Key::new(0, true, SUB_ABILITY), S::Double)),
            Some(false) => {}
            None => {
                if m.ability == ids::SURGESURFER {
                    if input.field.terrain == ids::ELECTRICTERRAIN {
                        out.push((Key::new(0, true, SUB_ABILITY), S::Double));
                    }
                } else if m.ability == ids::QUICKFEET {
                    out.push((Key::new(0, true, SUB_ABILITY), S::QuickFeet));
                } else if abilities::slow_start_active(m) {
                    out.push((Key::new(0, true, SUB_ABILITY), S::SlowStart));
                }
            }
        }
    }
    // the item (8): Choice Scarf, Iron Ball (skipped while the item is ignored: has_item)
    match items::spe_modifier(input, m) {
        Some(x) if x > 1.0 => out.push((Key::new(0, true, SUB_ITEM), S::Item(15))),
        Some(_) => out.push((Key::new(0, true, SUB_ITEM), S::Item(5))),
        None => {}
    }
    // the side's conditions (4): held by the side, not a Pokémon (no speed of its own)
    if has_side_condition(side(input, s), ids::TAILWIND) {
        out.push((Key::new(0, false, SUB_SIDE), S::Tailwind));
    }
    out
}

fn apply(input: &Input, m: &Mon, h: &S, relay: i64, chain: &mut Chain) -> Ret {
    let _ = input;
    match h {
        S::Par => {
            // spe = this.finalModify(spe); if (!pokemon.hasAbility('quickfeet')) spe = Math.floor(spe * 50 / 100)
            let mut spe = chain.apply(relay);
            *chain = Chain::new();
            if !has_ability(m, ids::QUICKFEET) {
                spe = ((spe * 50) as f64 / 100.0).floor() as i64;
            }
            Ret::Value(spe)
        }
        S::Item(tenths) => {
            chain.chain_f(*tenths as f64 / 10.0, 1.0);
            Ret::Same
        }
        S::Double | S::Unburden | S::Tailwind => {
            if let S::Unburden = h {
                // the volatile's handler: `!pokemon.item && !pokemon.ignoringAbility()`
                if !m.item.is_empty() || battle::ignoring_ability(m) {
                    return Ret::Same;
                }
            }
            chain.chain_f(2.0, 1.0);
            Ret::Same
        }
        S::QuickFeet => {
            if !m.status.is_empty() {
                chain.chain_f(1.5, 1.0);
            }
            Ret::Same
        }
        S::SlowStart => {
            chain.chain_f(0.5, 1.0);
            Ret::Same
        }
    }
}

/// `Pokemon.getStat('spe', false, false)` for a Pokémon of side `s` whose stored Speed is `stored` (the input's, or
/// a spread guess's for the probability unit): the boost table, the ModifySpe event (only while `active`), the cap
/// at 10000. Err(cause) when Showdown's order of tied handlers would change the value (it never does for the pinned
/// handlers, whose modifiers chain exactly).
pub fn stat_with(input: &Input, s: usize, m: &Mon, stored: i64, active: bool) -> Result<i64, String> {
    stat_from(input, m, &listeners(input, s, m, active), stored)
}

/// `stat_with` (active) for each of these stored stats: what acts on the Speed never depends on it.
pub fn stats_with(input: &Input, s: usize, m: &Mon, stored: impl Iterator<Item = i64>) -> Result<Vec<i64>, String> {
    let handlers = listeners(input, s, m, true);
    stored.map(|x| stat_from(input, m, &handlers, x)).collect()
}

/// `stats_with` of the least and the most of some stored stats (a Speed never goes down when the stored one goes up).
/// None when several handlers act: whether their order matters can depend on the stat.
pub fn ends_with(input: &Input, s: usize, m: &Mon, (least, most): (i64, i64)) -> Option<(i64, i64)> {
    let handlers = listeners(input, s, m, true);
    if handlers.len() > 1 {
        return None;
    }
    let stat = |x| stat_from(input, m, &handlers, x).ok();
    Some((stat(least)?, stat(most)?))
}

fn stat_from(input: &Input, m: &Mon, handlers: &[(Key, S)], stored: i64) -> Result<i64, String> {
    const TABLE: [f64; 7] = [1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0];
    let b = m.boosts.spe.clamp(-6, 6);
    let mut stat = if b >= 0 {
        (stored as f64 * TABLE[b as usize]).floor() as i64
    } else {
        (stored as f64 / TABLE[(-b) as usize]).floor() as i64
    };
    stat = events::run_numeric(handlers, stat, |h, v, c| apply(input, m, h, v, c))?;
    if stat > 10000 {
        stat = 10000;
    }
    Ok(stat)
}

/// `getStat('spe')` from the Pokémon's own stored stats; Err(CAUSE_STATS_UNKNOWN) when they are not in the input.
pub fn stat_of(input: &Input, s: usize, m: &Mon, active: bool) -> Result<i64, String> {
    let st = m.stats.as_ref().ok_or_else(|| CAUSE_STATS_UNKNOWN.to_string())?;
    // (merge of U9 and U11) a read of the stored Speed outside the damage formula: recorded for the hidden-spread
    // guesses (track.rs), so a range or a narrowing that reads Speed (Gyro Ball, Electro Ball) tries every Speed
    crate::track::note_other(st, crate::damage::StatId::Spe);
    stat_with(input, s, m, st.spe as i64, active)
}

/// The Champions `Pokemon.getActionSpeed()` from a Speed: negated under Trick Room (the format has no Twisted
/// Dimension rule).
pub fn action_speed(input: &Input, stat: i64) -> i64 {
    if battle::has_pseudo_weather(input, ids::TRICKROOM) {
        -stat
    } else {
        stat
    }
}

/// The fractional priority `resolveAction` gives a move action: a number, or Random when Showdown draws for it.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Fractional {
    Value(f64),
    Random,
}

/// A move's priority for an active Pokémon: Showdown's `getActionSpeed(action)` integer part (the base move's
/// priority, Grassy Glide's own ModifyPriority, then the ModifyPriority event) and the fractional priority.
pub fn priority(input: &Input, m: &Mon, move_id: Sym) -> Result<(i64, Fractional), String> {
    let mv = dex::move_data(move_id).ok_or_else(|| format!("move {} is not in the pinned data", move_id.text(&[])))?;
    let mut p = mv.priority as i64;
    // singleEvent('ModifyPriority', move): Grassy Glide
    if move_id == ids::GRASSYGLIDE && input.field.terrain == ids::GRASSYTERRAIN
        && battle::is_grounded(input, m, false, false) == Some(true)
    {
        p += 1;
    }
    // runEvent('ModifyPriority', pokemon, target, move): the user's ability (no other handler has this event)
    if has_ability(m, ids::PRANKSTER) && mv.category == STATUS {
        p += 1;
    } else if has_ability(m, ids::GALEWINGS) && mv.type_idx == type_idx!("Flying") && full_hp(m)? {
        p += 1;
    }
    // runEvent('FractionalPriority', pokemon, null, move, 0): Stall (priority 0, a constant), Quick Draw (-1),
    // Quick Claw (-2)
    let mut frac = Fractional::Value(0.0);
    if has_ability(m, ids::STALL) {
        frac = Fractional::Value(-0.1);
    }
    if has_ability(m, ids::QUICKDRAW) && mv.category != STATUS {
        frac = Fractional::Random;
    }
    // Quick Claw: `priority <= 0` (the fractional so far: 0 or -0.1) always holds; Mycelium Might is not in the
    // pinned Champions data
    if battle::has_item(input, m, ids::QUICKCLAW) {
        let mycelium = opt_sym!("myceliummight").map_or(false, |x| has_ability(m, x));
        if !(mv.category == STATUS && mycelium) {
            frac = Fractional::Random;
        }
    }
    Ok((p, frac))
}

/// `pokemon.hp === pokemon.maxhp`: from the exact HP when the input has it, else from the HP shown (the Champions
/// percentage is 100 exactly at full HP).
fn full_hp(m: &Mon) -> Result<bool, String> {
    match (m.hp, m.maxhp) {
        (Some(h), Some(x)) => Ok(h == x),
        _ => m.hp_percent.map(|p| p == 100).ok_or_else(|| "the Pokemon's HP is not in the input".to_string()),
    }
}

/// The two Speeds Gyro Ball and Electro Ball read inside getDamage: (the attacker's, the target's), each Pokémon as
/// the move's preparation left it.
pub fn damage_speeds(ctx: &Ctx) -> Result<(i64, i64), String> {
    if crate::handlers::items::gem_used(ctx) {
        // unreachable in Reg M-D (no Normal-type Gyro Ball or Electro Ball: Normalize is not obtainable); a used Gem
        // would add Unburden's volatile and could hand over an item mid-move
        return Err("a Gem used up in the same hit as a move that reads Speed".to_string());
    }
    let a = stat_of(ctx.input, ctx.att.0, ctx.attacker, true)?;
    let t = stat_of(ctx.input, ctx.tgt.0, ctx.target, true)?;
    Ok((a, t))
}

fn slot_name(s: usize, pos: usize) -> String {
    format!("p{}{}", s + 1, (b'a' + pos as u8) as char)
}

/// Whether a slot's Speed reads the weather (a weather-speed ability it is not ignoring, with a weather up).
fn reads_weather(input: &Input, m: &Mon) -> bool {
    has_ability(m, m.ability) && weather_ability_applies(input, m).is_some() && !input.field.weather.is_empty()
}

fn frac_json(f: Fractional) -> Value {
    match f {
        Fractional::Random => json!("random"),
        Fractional::Value(v) if v == v.trunc() => json!(v as i64),
        Fractional::Value(v) => json!(v),
    }
}

/// (U12) One active, not fainted Pokémon's Speed answer: (Speed, action speed) or the 'not computed' cause.
pub struct SlotSpeed {
    pub side: usize,
    pub pos: usize,
    /// its sheet index
    pub index: usize,
    /// on the viewer's opponent's side while it may hold a disguised Pokémon (every answer of the slot is marked)
    pub illusion: bool,
    pub speed: Result<(i64, i64), String>,
}

/// (U12) The Speed part of `speeds`, per slot in `battle::actives` order (the fact path reads it without building
/// JSON; `speeds` builds its answer from it, so both give the same values).
pub fn slot_speeds(input: &Input, extra: &[String]) -> Result<Vec<SlotSpeed>, InputError> {
    let viewer = input.side.text(extra);
    let opp = match viewer {
        "p1" => 1,
        "p2" => 0,
        v => return Err(InputError(format!("input side {}", v))),
    };
    let illusion = side(input, opp).illusion;
    // a possibly disguised Pokémon shows another sheet entry's ability; if one shown on the field suppresses the
    // weather, the real field may not (the Illusion user's own ability does not)
    let shown_suppressor = illusion
        && (0..side(input, opp).active.len()).filter_map(|p| active_mon(input, opp, p)).any(|m| {
            !m.fainted && !battle::ignoring_ability(m) && dex::ability_bits(m.ability) & ability_flags::SUPPRESS_WEATHER != 0
        });
    let mut out = Vec::with_capacity(4);
    for s in 0..2 {
        let sd = side(input, s);
        for pos in 0..sd.active.len() {
            let index = match sd.active[pos] {
                Some(i) if i >= 0 && (i as usize) < sd.mons.len() => i as usize,
                _ => continue,
            };
            let m = &sd.mons[index];
            if m.fainted {
                continue;
            }
            if illusion && s == opp {
                out.push(SlotSpeed { side: s, pos, index, illusion: true, speed: Err(CAUSE_ILLUSION.to_string()) });
                continue;
            }
            let speed = if shown_suppressor && reads_weather(input, m) {
                Err(CAUSE_ILLUSION.to_string())
            } else {
                stat_of(input, s, m, true).map(|stat| (stat, action_speed(input, stat)))
            };
            out.push(SlotSpeed { side: s, pos, index, illusion: false, speed });
        }
    }
    Ok(out)
}

/// Every active Pokémon's Speed and action speed, the order of their move actions at equal priority, and the
/// priority of each of their moves:
///   {"speeds": {slot: {"stat", "actionSpeed"} | {"notComputed": {"cause"}}},
///    "order": [computed slots, highest action speed first; exact ties in slot order],
///    "priority": {slot: {move: {"priority", "fractional": number | "random"}} | {"notComputed": {"cause"}}}}
pub fn speeds(input: &Input, extra: &[String]) -> Result<Value, InputError> {
    let slots = slot_speeds(input, extra)?;
    let mut sp = Map::new();
    let mut pr = Map::new();
    let mut computed: Vec<(String, i64)> = Vec::new();
    for x in &slots {
        let slot = slot_name(x.side, x.pos);
        let nc = |c: &str| json!({"notComputed": {"cause": c}});
        match &x.speed {
            Ok((stat, a)) => {
                sp.insert(slot.clone(), json!({"stat": stat, "actionSpeed": a}));
                computed.push((slot.clone(), *a));
            }
            Err(c) => {
                sp.insert(slot.clone(), nc(c));
            }
        }
        if x.illusion {
            pr.insert(slot, nc(CAUSE_ILLUSION));
            continue;
        }
        let m = battle::side(input, x.side).mons.get(x.index).expect("an active slot names a sheet entry");
        let mut moves = Map::new();
        let mut cause = None;
        for &mv in &m.moves {
            if mv.is_empty() {
                continue;
            }
            match priority(input, m, mv) {
                Ok((p, f)) => {
                    moves.insert(mv.text(extra).to_string(), json!({"priority": p, "fractional": frac_json(f)}));
                }
                Err(c) => {
                    cause = Some(c);
                    break;
                }
            }
        }
        pr.insert(slot, match cause {
            Some(c) => nc(&c),
            None => Value::Object(moves),
        });
    }
    computed.sort_by(|a, b| b.1.cmp(&a.1).then(a.0.cmp(&b.0)));
    Ok(json!({
        "speeds": Value::Object(sp),
        "order": computed.into_iter().map(|x| x.0).collect::<Vec<_>>(),
        "priority": Value::Object(pr),
    }))
}

/// The JSON text of `speeds`' answer (`json_text(&speeds(input, extra)?)`, byte for byte: serde_json writes an object's
/// keys in order), appended to `out`: the binding's answers under many guesses (hidden.rs `speeds_guesses`) are written
/// without building the answer first. `priority` is `priority_text` of the same input: no move priority reads a stat, so
/// it is one text for every guess.
pub fn speeds_text(input: &Input, extra: &[String], priority: &str, out: &mut String) -> Result<(), InputError> {
    let slots = slot_speeds(input, extra)?;
    let mut order: Vec<(i64, usize)> =
        slots.iter().enumerate().filter_map(|(i, x)| x.speed.as_ref().ok().map(|(_, a)| (-a, i))).collect();
    order.sort_unstable();
    out.push_str("{\"order\":[");
    for (n, (_, i)) in order.into_iter().enumerate() {
        comma(out, n);
        slot_text(out, &slots[i]);
    }
    out.push_str("],\"priority\":");
    out.push_str(priority);
    out.push_str(",\"speeds\":{");
    for (n, x) in slots.iter().enumerate() {
        comma(out, n);
        slot_text(out, x);
        match &x.speed {
            Ok((stat, a)) => {
                let _ = write!(out, ":{{\"actionSpeed\":{a},\"stat\":{stat}}}");
            }
            Err(c) => nc_text(out, c),
        }
    }
    out.push_str("}}");
    Ok(())
}

/// The "priority" part of `speeds`' answer as JSON text (see `speeds_text`).
pub fn priority_text(input: &Input, extra: &[String]) -> Result<String, InputError> {
    let mut out = String::from("{");
    for (n, x) in slot_speeds(input, extra)?.iter().enumerate() {
        comma(&mut out, n);
        slot_text(&mut out, x);
        if x.illusion {
            nc_text(&mut out, CAUSE_ILLUSION);
            continue;
        }
        let m = battle::side(input, x.side).mons.get(x.index).expect("an active slot names a sheet entry");
        // the first move, in sheet order, whose priority is 'not computed' marks them all
        let moves = m.moves.iter().filter(|mv| !mv.is_empty());
        let found: Result<Vec<_>, String> = moves.map(|&mv| Ok((mv.text(extra), priority(input, m, mv)?))).collect();
        match found {
            Err(c) => nc_text(&mut out, &c),
            Ok(mut list) => {
                list.sort_by(|a, b| a.0.cmp(b.0));
                list.dedup_by(|a, b| a.0 == b.0);
                out.push_str(":{");
                for (i, (name, (p, f))) in list.into_iter().enumerate() {
                    comma(&mut out, i);
                    out.push_str(&crate::json_text(&json!(name)));
                    let _ = write!(out, ":{{\"fractional\":{},\"priority\":{p}}}", crate::json_text(&frac_json(f)));
                }
                out.push('}');
            }
        }
    }
    out.push('}');
    Ok(out)
}

fn comma(out: &mut String, n: usize) {
    if n > 0 {
        out.push(',');
    }
}

fn slot_text(out: &mut String, x: &SlotSpeed) {
    let _ = write!(out, "\"{}\"", slot_name(x.side, x.pos));
}

/// `:{"notComputed":{"cause":...}}`
fn nc_text(out: &mut String, cause: &str) {
    let _ = write!(out, ":{{\"notComputed\":{{\"cause\":{}}}}}", crate::json_text(&json!(cause)));
}
