//! Ported condition handlers (unit U5): weather, terrain, screens and the other side and field conditions,
//! statuses, ally support (Helping Hand and the like) and the volatiles of support moves. Every handler is ported
//! from the pinned Showdown commit (24c80eefdadc02bbcac1d3a3e69c9f89dad244f7) and named in its registry entry.
//!
//! What runs where:
//!   - numeric events (events.rs order): BasePower (Gem, Helping Hand, Charge, the four terrains), ModifyDef
//!     (Snowscape), ModifySpD (Sandstorm), ModifyDamage (Reflect, Light Screen, Aurora Veil), ModifyAccuracy
//!     (Gravity), Effectiveness (Delta Stream);
//!   - `weather_modify_damage`: the WeatherModifyDamage priority event (one weather at a time);
//!   - `modify_move`: the ModifyMove event (Gravity stops a move with the `gravity` flag; Freeze thaws the user of
//!     a `defrost` move; Wonder Room's swap of an offensive stat override);
//!   - in the formula (damage.rs): burn (modifyDamage), Gravity, Magic Room and the rest in battle.rs
//!     (`isGrounded`, `ignoringItem`, `ignoringAbility`), Wonder Room in `calculateStat`, Commanding in the spread
//!     target count (the Champions `getMoveTargets`).
//!   - Quick Guard's and Wide Guard's TryHit: whether the protection stops the move is outside the damage facts
//!     (the reference, Showdown's damage function on a copy, computes the damage the move would do; 3.5a), but it
//!     asks checkMoveBypassesProtect, whose HitProtect event may let the move through and set bypassProtect, which
//!     the Champions modifyDamage turns into 0.25x (`bypass_protect`; found by the U5 development run, seed 502);
//!   - handlers ported whose effect never reaches a value the calculator reports: Psychic Terrain's TryHit (it
//!     only blocks a priority move into a grounded target, same reason), Focus Energy's and
//!     Dragon Cheer's ModifyCritRatio (the facts give the values without and with a critical hit; the chance of
//!     one is not a fact), Helping Hand's own TryHit (it only decides whether Helping Hand fails).
//!
//! Rows of this kind not ported, with their reviewed status in calc/data/handler-status.json: Arceus, Silvally,
//! Dynamax, Rollout's storage (cannot be present in Reg M-D: 'not computed' if they ever were), partial trapping
//! (not affecting); paralysis, Tailwind and Trick Room change only speed and order (the speed unit, U9).

use super::{Ev, Ported};
use crate::arith::{modify_f, Chain};
use crate::battle::{self, has_pseudo_weather, has_side_condition, has_type, has_volatile, is_grounded, is_semi_invulnerable};
use crate::damage::Ctx;
use crate::dex::{self, move_flags, PHYSICAL, SPECIAL, STATUS};
use crate::events::{Key, Ret, SUB_FIELD, SUB_SIDE, SUB_VOLATILE};
use crate::input::{self, ids, Mon, Sym};
use crate::planted::on as plant;

const MOVES: &str = "data/moves.ts";
const CONDITIONS: &str = "data/conditions.ts";

pub static PORTED: &[Ported] = &[
    // ---- conditions (data/conditions.ts) ----
    Ported { kind: "condition", id: "brn", events: &["code:modifyDamage"], file: "data/mods/champions/scripts.ts",
        handler: "Scripts.actions.modifyDamage (pokemon.status === 'brn')",
        reads: &["mon.status", "mon.ability", "mon.volatiles:gastroacid", "mon.transformed"] },
    Ported { kind: "condition", id: "frz", events: &["onModifyMove"], file: CONDITIONS,
        handler: "Conditions.frz.onModifyMove", reads: &["mon.status"] },
    Ported { kind: "condition", id: "sandstorm", events: &["onModifySpD"], file: CONDITIONS,
        handler: "Conditions.sandstorm.onModifySpD", reads: &["field.weather", "mon.types", "mon.addedType", "mon.ability", "mon.fainted"] },
    Ported { kind: "condition", id: "snowscape", events: &["onModifyDef"], file: CONDITIONS,
        handler: "Conditions.snowscape.onModifyDef", reads: &["field.weather", "mon.types", "mon.addedType", "mon.ability", "mon.fainted"] },
    Ported { kind: "condition", id: "raindance", events: &["onWeatherModifyDamage"], file: CONDITIONS,
        handler: "Conditions.raindance.onWeatherModifyDamage", reads: &["field.weather", "mon.ability", "mon.item", "mon.fainted"] },
    Ported { kind: "condition", id: "sunnyday", events: &["onWeatherModifyDamage"], file: CONDITIONS,
        handler: "Conditions.sunnyday.onWeatherModifyDamage", reads: &["field.weather", "mon.ability", "mon.item", "mon.fainted"] },
    Ported { kind: "condition", id: "primordialsea", events: &["onTryMove", "onWeatherModifyDamage"], file: CONDITIONS,
        handler: "Conditions.primordialsea.onWeatherModifyDamage; onTryMove (stops a Fire move being used only)", reads: &["field.weather", "mon.ability", "mon.item", "mon.fainted"] },
    Ported { kind: "condition", id: "desolateland", events: &["onTryMove", "onWeatherModifyDamage"], file: CONDITIONS,
        handler: "Conditions.desolateland.onWeatherModifyDamage; onTryMove (stops a Water move being used only)", reads: &["field.weather", "mon.ability", "mon.item", "mon.fainted"] },
    Ported { kind: "condition", id: "deltastream", events: &["onEffectiveness"], file: CONDITIONS,
        handler: "Conditions.deltastream.onEffectiveness", reads: &["field.weather", "mon.types", "mon.ability", "mon.fainted"] },
    Ported { kind: "condition", id: "gem", events: &["onBasePower"], file: CONDITIONS,
        handler: "Conditions.gem.onBasePower", reads: &["mon.volatiles:gem"] },
    Ported { kind: "condition", id: "commanding", events: &["code:ignoringAbility"], file: "sim/pokemon.ts",
        handler: "Pokemon.ignoringAbility (and the Champions getMoveTargets, data/mods/champions/scripts.ts)",
        reads: &["mon.volatiles:commanding"] },
    // ---- side and field conditions of moves (data/moves.ts, `condition`) ----
    Ported { kind: "move", id: "reflect", events: &["condition.onAnyModifyDamage"], file: MOVES,
        handler: "Moves.reflect.condition.onAnyModifyDamage", reads: &["side.conditions:reflect"] },
    Ported { kind: "move", id: "lightscreen", events: &["condition.onAnyModifyDamage"], file: MOVES,
        handler: "Moves.lightscreen.condition.onAnyModifyDamage", reads: &["side.conditions:lightscreen"] },
    Ported { kind: "move", id: "auroraveil", events: &["condition.onAnyModifyDamage"], file: MOVES,
        handler: "Moves.auroraveil.condition.onAnyModifyDamage",
        reads: &["side.conditions:auroraveil", "side.conditions:reflect", "side.conditions:lightscreen"] },
    Ported { kind: "move", id: "electricterrain", events: &["condition.onBasePower"], file: MOVES,
        handler: "Moves.electricterrain.condition.onBasePower", reads: &["field.terrain", "mon.types", "mon.volatiles", "mon.item", "mon.ability", "field.pseudoWeather:gravity"] },
    Ported { kind: "move", id: "grassyterrain", events: &["condition.onBasePower"], file: MOVES,
        handler: "Moves.grassyterrain.condition.onBasePower", reads: &["field.terrain", "mon.types", "mon.volatiles", "mon.item", "mon.ability", "field.pseudoWeather:gravity"] },
    Ported { kind: "move", id: "mistyterrain", events: &["condition.onBasePower"], file: MOVES,
        handler: "Moves.mistyterrain.condition.onBasePower", reads: &["field.terrain", "mon.types", "mon.volatiles", "mon.item", "mon.ability", "field.pseudoWeather:gravity"] },
    Ported { kind: "move", id: "psychicterrain", events: &["condition.onBasePower", "condition.onTryHit"], file: MOVES,
        handler: "Moves.psychicterrain.condition.onBasePower, condition.onTryHit (blocks the move only)",
        reads: &["field.terrain", "mon.types", "mon.volatiles", "mon.item", "mon.ability", "field.pseudoWeather:gravity"] },
    Ported { kind: "move", id: "gravity", events: &["code:isGrounded", "condition.onModifyAccuracy", "condition.onModifyMove"], file: MOVES,
        handler: "Moves.gravity.condition.onModifyAccuracy, condition.onModifyMove; Pokemon.isGrounded",
        reads: &["field.pseudoWeather:gravity"] },
    Ported { kind: "move", id: "magicroom", events: &["code:ignoringItem"], file: "sim/pokemon.ts",
        handler: "Pokemon.ignoringItem (field.pseudoWeather['magicroom'])", reads: &["field.pseudoWeather:magicroom"] },
    Ported { kind: "move", id: "wonderroom", events: &["code:calculateStat", "code:getStat", "condition.onModifyMove"], file: "sim/pokemon.ts",
        handler: "Pokemon.calculateStat, Pokemon.getStat (Wonder Room swaps the stored Def and Sp. Def); Moves.wonderroom.condition.onModifyMove",
        reads: &["field.pseudoWeather:wonderroom", "mon.stats.def", "mon.stats.spd"] },
    Ported { kind: "move", id: "quickguard", events: &["condition.onTryHit"], file: MOVES,
        handler: "Moves.quickguard.condition.onTryHit (blocks the move, or lets it through via Battle.checkMoveBypassesProtect: bypass_protect)",
        reads: &["side.conditions:quickguard", "mon.ability"] },
    Ported { kind: "move", id: "wideguard", events: &["condition.onTryHit"], file: MOVES,
        handler: "Moves.wideguard.condition.onTryHit (blocks the move, or lets it through via Battle.checkMoveBypassesProtect: bypass_protect)",
        reads: &["side.conditions:wideguard", "mon.ability"] },
    // ---- ally support and support volatiles ----
    Ported { kind: "move", id: "helpinghand", events: &["condition.onBasePower", "onTryHit"], file: MOVES,
        handler: "Moves.helpinghand.condition.onBasePower (effectState.multiplier); onTryHit (fails the move only)",
        reads: &["mon.volatiles:helpinghand", "mon.volatiles.multiplier"] },
    Ported { kind: "move", id: "dragoncheer", events: &["condition.onModifyCritRatio"], file: MOVES,
        handler: "Moves.dragoncheer.condition.onModifyCritRatio (the critical-hit chance only)", reads: &["mon.volatiles:dragoncheer"] },
    Ported { kind: "move", id: "focusenergy", events: &["condition.onModifyCritRatio"], file: MOVES,
        handler: "Moves.focusenergy.condition.onModifyCritRatio (the critical-hit chance only)", reads: &["mon.volatiles:focusenergy"] },
    Ported { kind: "move", id: "charge", events: &["condition.onBasePower"], file: MOVES,
        handler: "Moves.charge.condition.onBasePower", reads: &["mon.volatiles:charge"] },
];

/// One ported condition handler on a numeric event.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum C {
    Gem,
    /// Helping Hand with its effectState.multiplier x 4096
    HelpingHand(i64),
    Charge,
    ElectricTerrain,
    GrassyTerrain,
    MistyTerrain,
    PsychicTerrain,
    Sandstorm,
    Snowscape,
    /// a screen on side 0 / 1
    Reflect(usize),
    LightScreen(usize),
    AuroraVeil(usize),
    Gravity,
    DeltaStream,
}

fn ty(name: &str) -> Sym {
    input::sym_of(name).unwrap_or_else(|| panic!("type {} is in the dictionary", name))
}

/// The ActiveMove's type is `name`.
fn move_is(ctx: &Ctx, name: &str) -> bool {
    ctx.mv.type_idx >= 0 && dex::TYPE_NAMES[ctx.mv.type_idx as usize] == name
}

/// `pokemon.isGrounded()` for the attacker (no Mold Breaker for itself) or another Pokémon (the move's
/// ignoreAbility suppresses its Levitate: battle.suppressingAbility).
fn grounded(ctx: &Ctx, m: &Mon, is_attacker: bool) -> bool {
    let suppressing = !is_attacker && ctx.mv.ignore_ability;
    let g = is_grounded(ctx.input, m, false, suppressing) == Some(true);
    if plant(34) && is_attacker {
        return true;
    }
    g
}

fn weather_active(ctx: &Ctx, id: Sym) -> bool {
    // runEvent skips every Weather handler while the weather is suppressed (Cloud Nine)
    ctx.input.field.weather == id && !battle::suppressing_weather(ctx.input)
}

/// The condition handlers present for an event.
pub fn listeners(ctx: &Ctx, ev: Ev, out: &mut Vec<(Key, super::H)>) -> Result<(), String> {
    let push = |out: &mut Vec<(Key, super::H)>, k: Key, c: C| out.push((k, super::H::Cond(c)));
    let f = &ctx.input.field;
    match ev {
        Ev::BasePower => {
            let a = ctx.attacker;
            if has_volatile(a, ids::GEM) {
                push(out, Key::new(14, true, SUB_VOLATILE), C::Gem);
            }
            if let Some(v) = battle::volatile(a, ids::HELPINGHAND) {
                let m = v.multiplier.ok_or_else(|| "Helping Hand without its multiplier in the input".to_string())?;
                if !plant(37) && !plant(38) {
                    push(out, Key::new(10, true, SUB_VOLATILE), C::HelpingHand(m as i64));
                }
            }
            if has_volatile(a, ids::CHARGE) && !plant(44) {
                push(out, Key::new(9, true, SUB_VOLATILE), C::Charge);
            }
            let terrain = f.terrain;
            let k = Key::new(6, false, SUB_FIELD);
            if terrain == ids::ELECTRICTERRAIN {
                push(out, k, C::ElectricTerrain);
            } else if terrain == ids::GRASSYTERRAIN {
                push(out, k, C::GrassyTerrain);
            } else if terrain == ids::MISTYTERRAIN {
                push(out, k, C::MistyTerrain);
            } else if terrain == ids::PSYCHICTERRAIN {
                push(out, k, C::PsychicTerrain);
            }
        }
        Ev::ModifySpD => {
            if weather_active(ctx, ids::SANDSTORM) && !plant(29) {
                push(out, Key::new(10, false, SUB_FIELD), C::Sandstorm);
            }
        }
        Ev::ModifyDef => {
            if weather_active(ctx, ids::SNOWSCAPE) {
                push(out, Key::new(10, false, SUB_FIELD), C::Snowscape);
            }
        }
        Ev::ModifyAtk | Ev::ModifySpA => {}
        Ev::ModifyDamage => {
            for s in 0..2 {
                let sd = battle::side(ctx.input, s);
                let k = Key::new(0, false, SUB_SIDE);
                if has_side_condition(sd, ids::REFLECT) {
                    push(out, k, C::Reflect(s));
                }
                if has_side_condition(sd, ids::LIGHTSCREEN) {
                    push(out, k, C::LightScreen(s));
                }
                if has_side_condition(sd, ids::AURORAVEIL) {
                    push(out, k, C::AuroraVeil(s));
                }
            }
        }
        Ev::ModifyAccuracy => {
            if has_pseudo_weather(ctx.input, ids::GRAVITY) && !plant(40) {
                push(out, Key::new(0, false, SUB_FIELD), C::Gravity);
            }
        }
        Ev::Effectiveness(_) => {
            if weather_active(ctx, ids::DELTASTREAM) && !plant(42) {
                push(out, Key::new(-1, false, SUB_FIELD), C::DeltaStream);
            }
        }
    }
    Ok(())
}

/// A screen's onAnyModifyDamage: `target !== source && this.effectState.target.hasAlly(target)` (the screen is
/// on the target's side), `battle.getCategory(move)` (the ActiveMove's category: `dex.moves.get` returns an
/// ActiveMove as it is, so Shell Side Arm's ModifyMove counts; U8), not a critical hit, the move does not
/// infiltrate.
fn screen(ctx: &Ctx, side: usize, chain: &mut Chain) {
    if plant(32) || !ctx.crit {
        if !ctx.mv.infiltrates {
            if plant(31) {
                chain.chain_f(0.5, 1.0);
            } else {
                chain.chain(2732, 4096);
            }
        }
    }
    let _ = side;
}

pub fn apply(ctx: &Ctx, ev: Ev, c: &C, relay: i64, chain: &mut Chain) -> Ret {
    let a = ctx.attacker;
    let t = ctx.target;
    match c {
        C::Gem => {
            if plant(43) {
                chain.chain_f(1.5, 1.0);
            } else {
                chain.chain(5325, 4096);
            }
            Ret::Same
        }
        C::HelpingHand(m4096) => {
            chain.chain_f(*m4096 as f64 / 4096.0, 1.0);
            Ret::Same
        }
        C::Charge => {
            if move_is(ctx, "Electric") {
                chain.chain_f(2.0, 1.0);
            }
            Ret::Same
        }
        C::ElectricTerrain => {
            if move_is(ctx, "Electric") && grounded(ctx, a, true) && !is_semi_invulnerable(a) {
                terrain_boost(chain);
            }
            Ret::Same
        }
        C::GrassyTerrain => {
            let weakened = [ids::EARTHQUAKE, ids::BULLDOZE].contains(&ctx.mv.id)
                || battle::opt_sym("magnitude").map_or(false, |m| m == ctx.mv.id);
            if weakened && grounded(ctx, t, false) && !is_semi_invulnerable(t) && !plant(35) {
                chain.chain_f(0.5, 1.0);
                return Ret::Same;
            }
            if move_is(ctx, "Grass") && grounded(ctx, a, true) {
                terrain_boost(chain);
            }
            Ret::Same
        }
        C::MistyTerrain => {
            if move_is(ctx, "Dragon") && grounded(ctx, t, false) && !is_semi_invulnerable(t) && !plant(36) {
                chain.chain_f(0.5, 1.0);
            }
            Ret::Same
        }
        C::PsychicTerrain => {
            if move_is(ctx, "Psychic") && grounded(ctx, a, true) && !is_semi_invulnerable(a) {
                terrain_boost(chain);
            }
            Ret::Same
        }
        C::Sandstorm => {
            // onModifySpD(spd, pokemon): the event's target (the defender)
            let rock = ty("Rock");
            if has_type(t, rock) && battle::mon_effective_weather(ctx.input, t, Some(a)) == ids::SANDSTORM {
                return Ret::Value(modify_f(relay, 1.5, 1.0));
            }
            Ret::Same
        }
        C::Snowscape => {
            let ice = ty("Ice");
            let holder = if plant(30) { a } else { t };
            if has_type(holder, ice) && battle::mon_effective_weather(ctx.input, holder, Some(a)) == ids::SNOWSCAPE {
                return Ret::Value(modify_f(relay, 1.5, 1.0));
            }
            Ret::Same
        }
        C::Reflect(s) => {
            if ctx.tgt.0 == *s && ctx.att != ctx.tgt && ctx.mv.category == PHYSICAL {
                screen(ctx, *s, chain);
            }
            Ret::Same
        }
        C::LightScreen(s) => {
            if ctx.tgt.0 == *s && ctx.att != ctx.tgt && ctx.mv.category == SPECIAL {
                screen(ctx, *s, chain);
            }
            Ret::Same
        }
        C::AuroraVeil(s) => {
            if ctx.tgt.0 == *s && ctx.att != ctx.tgt {
                let ts = battle::side(ctx.input, ctx.tgt.0);
                let cat = ctx.mv.category;
                let covered = (has_side_condition(ts, ids::REFLECT) && cat == PHYSICAL)
                    || (has_side_condition(ts, ids::LIGHTSCREEN) && cat == SPECIAL);
                if covered {
                    return Ret::Same;
                }
                screen(ctx, *s, chain);
            }
            Ret::Same
        }
        C::Gravity => {
            // `if (typeof accuracy !== 'number') return;` (only numeric accuracies reach this event here)
            chain.chain(6840, 4096);
            Ret::Same
        }
        C::DeltaStream => {
            if let Ev::Effectiveness(type_name) = ev {
                if ctx.mv.category != STATUS && type_name == ty("Flying") && relay > 0 {
                    return Ret::Value(0);
                }
            }
            Ret::Same
        }
    }
}

fn terrain_boost(chain: &mut Chain) {
    if plant(33) {
        chain.chain_f(1.5, 1.0);
    } else {
        chain.chain(5325, 4096);
    }
}

/// The WeatherModifyDamage priority event (one weather at a time; skipped while the weather is suppressed):
/// Rain Dance, Sunny Day, Primordial Sea, Desolate Land, each testing the defender's effective weather.
pub fn weather_modify_damage(ctx: &Ctx, damage: i64) -> i64 {
    let w = ctx.input.field.weather;
    if w.is_empty() || battle::suppressing_weather(ctx.input) {
        return damage;
    }
    let mut chain = Chain::new();
    let a = ctx.attacker;
    let def_weather = || battle::mon_effective_weather(ctx.input, ctx.target, Some(a));
    let (boost, weaken) = if plant(27) { (0.5, 1.5) } else { (1.5, 0.5) };
    if w == ids::RAINDANCE {
        if def_weather() == ids::RAINDANCE {
            if move_is(ctx, "Water") {
                chain.chain_f(boost, 1.0);
            } else if move_is(ctx, "Fire") {
                chain.chain_f(weaken, 1.0);
            }
        }
    } else if w == ids::SUNNYDAY {
        let hydrosteam = battle::opt_sym("hydrosteam").map_or(false, |h| h == ctx.mv.id);
        if hydrosteam && battle::mon_effective_weather(ctx.input, a, Some(a)) == ids::SUNNYDAY {
            chain.chain_f(1.5, 1.0);
        } else if def_weather() == ids::SUNNYDAY {
            if move_is(ctx, "Fire") {
                chain.chain_f(boost, 1.0);
            } else if move_is(ctx, "Water") {
                chain.chain_f(weaken, 1.0);
            }
        }
    } else if w == ids::PRIMORDIALSEA {
        if def_weather() == ids::PRIMORDIALSEA && move_is(ctx, "Water") {
            chain.chain_f(1.5, 1.0);
        }
    } else if w == ids::DESOLATELAND {
        if def_weather() == ids::DESOLATELAND && move_is(ctx, "Fire") {
            chain.chain_f(1.5, 1.0);
        }
    }
    chain.apply(damage)
}

/// The ModifyMove event's condition handlers (prepareMove runs it before damage): Freeze's onModifyMove thaws
/// the user of a `defrost` move (`pokemon.clearStatus()`, so a later status check sees no status); Gravity's
/// returns false for a move with the `gravity` flag (the move cannot be used: kind 'cannot'); Wonder Room's swaps
/// an offensive stat override of Def / Sp. Def. Returns false when the move cannot be used.
pub fn modify_move(ctx: &mut Ctx) -> bool {
    if ctx.att_status == ids::FRZ && ctx.mv.flags & move_flags::DEFROST != 0 {
        ctx.att_status = Sym::EMPTY;
    }
    if has_pseudo_weather(ctx.input, ids::WONDERROOM) {
        if let Some(st) = ctx.mv.override_offensive_stat {
            ctx.mv.override_offensive_stat = Some(match st {
                crate::damage::StatId::Def => crate::damage::StatId::Spd,
                crate::damage::StatId::Spd => crate::damage::StatId::Def,
                other => other,
            });
        }
    }
    if has_pseudo_weather(ctx.input, ids::GRAVITY) && ctx.mv.flags & move_flags::GRAVITY != 0 {
        return false;
    }
    true
}

/// The Champions modifyDamage's bypassProtect step (`target.getMoveHitData(move).bypassProtect`: 0.25x after the
/// ModifyDamage event). Only Battle.checkMoveBypassesProtect sets bypassProtect: a protection's TryHit (Quick
/// Guard for a move of priority above 0.1, Wide Guard for a spread move, the Protect family's volatiles) asks the
/// HitProtect event, and a HitProtect handler that returns false lets the move through and sets it (Unseen Fist and
/// Piercing Drill, for a contact move; Z / Max moves do not exist in Champions). Those two handlers are ability rows
/// (unit U7) and the Protect family's are move rows (unit U8); while any of them is present the answer is 'not
/// computed' (rows.rs), so with the rows ported so far nothing sets bypassProtect. The unit that ports a HitProtect
/// handler ports this check with it (Quick Guard: `move.priority > 0.1`; Wide Guard: target allAdjacent or
/// allAdjacentFoes; the move has the `protect` flag; then the handler).
pub fn bypass_protect(ctx: &Ctx) -> bool {
    if plant(45) {
        return false;
    }
    let ts = battle::side(ctx.input, ctx.tgt.0);
    let mv = &ctx.mv;
    // Quick Guard: `if (move.priority <= 0.1) return;` (the ActiveMove's priority is the move data's here: no
    // ported handler changes it); Wide Guard: `if (move.target !== 'allAdjacent' && move.target !==
    // 'allAdjacentFoes') return;`. Both TryHit handlers have priority 4 and run before Psychic Terrain's (a field
    // condition, same priority, later sub-order), so a block by Psychic Terrain does not stop them.
    let quick = has_side_condition(ts, ids::QUICKGUARD) && mv.data.priority > 0;
    // (U8) the ActiveMove's target: Expanding Force spreads in Psychic Terrain (its ModifyMove runs first)
    let wide = has_side_condition(ts, ids::WIDEGUARD)
        && matches!(dex::TARGETS[mv.target as usize], "allAdjacent" | "allAdjacentFoes");
    if !quick && !wide {
        // (U8) the Protect family's volatiles ask the same check (moves::protect_bypassed)
        return super::moves::protect_bypassed(ctx);
    }
    // checkMoveBypassesProtect(move, source, target): with the move's `protect` flag, runEvent('HitProtect')
    // decides; without it the move is not blocked and bypassProtect is not set (Z / Max moves are not in Champions)
    if mv.flags & move_flags::PROTECT == 0 {
        return false;
    }
    super::abilities::hit_protect_lets_through(ctx)
}

/// Added in U7: whether a TryHit handler of a priority above `priority` stops the TryHit event before a handler of
/// that priority runs (runEvent with an array target: a falsy return ends the event for that target; the handlers
/// sort by priority, compareLeftToRightOrder). The ported ones above every ability's (priority 4): Quick Guard and
/// Wide Guard (NOT_FAIL, falsy, when they block: the move has the `protect` flag and no HitProtect handler lets it
/// through) and Psychic Terrain (null for a move of priority above 0.1 into a grounded, not semi-invulnerable foe
/// that is not the user). The Protect family's TryHit (priority 3) belongs to the moves unit (U8).
pub fn try_hit_stopped_before(ctx: &Ctx, priority: i64) -> bool {
    if priority >= 4 || ctx.att == ctx.tgt {
        return false;
    }
    // the Protect family (priority 3, U8; joined at the U6-U8 merge)
    if priority < 3 && super::moves::protect_stops_try_hit(ctx) {
        return true;
    }
    let ts = battle::side(ctx.input, ctx.tgt.0);
    let mv = &ctx.mv;
    let guarded = mv.flags & move_flags::PROTECT != 0 && !super::abilities::hit_protect_lets_through(ctx);
    if guarded && has_side_condition(ts, ids::QUICKGUARD) && mv.data.priority > 0 {
        return true;
    }
    if guarded
        && has_side_condition(ts, ids::WIDEGUARD)
        && matches!(dex::TARGETS[mv.target as usize], "allAdjacent" | "allAdjacentFoes")
    {
        return true;
    }
    if ctx.input.field.terrain == ids::PSYCHICTERRAIN
        && mv.data.priority > 0
        && dex::TARGETS[mv.target as usize] != "self"
        && !is_semi_invulnerable(ctx.target)
        && !battle::same_side(ctx.att.0, ctx.tgt.0)
        && grounded(ctx, ctx.target, false)
    {
        return true;
    }
    false
}

/// Burn in modifyDamage: `pokemon.status === 'brn' && move.category === 'Physical' && !pokemon.hasAbility('guts')`
/// halves the damage, except Facade (gen >= 6).
pub fn burn(ctx: &Ctx, damage: i64) -> i64 {
    let physical = ctx.mv.category == PHYSICAL || plant(26);
    if ctx.att_status == ids::BRN && physical && !battle::has_ability(ctx.attacker, ids::GUTS) && !plant(25) {
        if ctx.mv.id != ids::FACADE {
            return modify_f(damage, 0.5, 1.0);
        }
    }
    damage
}

/// Wonder Room in `calculateStat` / `getStat`: the stored Def and Sp. Def are swapped before anything else.
pub fn wonder_room_swap(ctx_input: &input::Input) -> bool {
    has_pseudo_weather(ctx_input, ids::WONDERROOM) && !plant(41)
}

/// The Champions `getMoveTargets` leaves a commanding Pokémon out of a spread move's targets.
pub fn commanding(m: &Mon) -> bool {
    has_volatile(m, ids::COMMANDING)
}
