//! Ported move handlers (unit U8), from the pinned Showdown commit (24c80eefdadc02bbcac1d3a3e69c9f89dad244f7),
//! data/moves.ts as the Champions mod inherits it (data/mods/champions/moves.ts changes no handler ported here
//! except Curse's volatileStatus, which no fact reads). Each row's registry entry names its handler.
//!
//! Where each piece runs, in Showdown's order (the reference's `prepareMove`, then `getDamage`):
//!   1. the move's own ModifyType and ModifyMove (`modify_type_and_move`): Aura Wheel, Raging Bull, Terrain Pulse
//!      and Weather Ball change the type; Weather Ball and Terrain Pulse double the base power; Thunder, Hurricane
//!      and Blizzard change the accuracy; Expanding Force spreads; Shell Side Arm picks its category; Struggle
//!      becomes typeless ('???'); Curse and Beat Up change only what no fact reads (the target of a status move,
//!      Beat Up's list of allies, read again by its base-power callback);
//!   2. the ModifyType event (`modify_type_event`: Electrify) and the ModifyMove event (`modify_move_event`: Throat
//!      Chop stops a sound move; conditions.rs has the rest);
//!   3. accuracy (damage.rs `accuracy`): the one-hit-KO branch (`ohko_accuracy`), ignoreEvasion, Toxic used by a
//!      Poison type, the Accuracy event (`accuracy_event`: Glaive Rush, Minimize, Lock-On);
//!   4. PrepareHit, TryHit, the move's own TryHit and TryPrimaryHit (`before_damage`): Fling's base power; the
//!      Protect family's TryHit (King's Shield, Spiky Shield and Baneful Bunker act on a contact attacker; the
//!      HitProtect check lets a move through for conditions::bypass_protect); Brick Break, Psychic Fangs and
//!      Raging Bull break the target side's screens; Pollen Puff into an ally; Uproar wakes every sleeper;
//!      Substitute's own getDamage (its effects on the user);
//!   5. getDamage: one-hit-KO, damage callbacks and level damage (`fixed_damage`); base-power callbacks
//!      (`base_power`); the move's own BasePower handler and the move volatiles' BasePower and ModifyDamage
//!      handlers (`listeners` / `apply`, events.rs order); the stat overrides (Body Press, Foul Play, Psyshock,
//!      Darkest Lariat, Sacred Sword: `offensive_stat`, `defensive_stat`, MoveExtra); the move's own Effectiveness
//!      (`effectiveness_single`: Flying Press, Freeze-Dry); Roost's type change (battle.rs `types_of`);
//!   6. Battle.spreadDamage on the value (damage.rs `dealt_lists`): Endure's Damage handler (`damage_event`).
//!
//! 'Not computed' [C12], each with its cause: Fickle Beam (its 30% double power is another random draw inside the
//! damage function: decisions.md, "Made during build"); Counter and Mirror Coat (the damage they return is kept in
//! their volatile, not in the input); Shell Side Arm when both categories tie (Showdown picks one at random);
//! Lock-On's locked target (not in the input); Round when another Pokémon on the field knows Round (its power
//! doubles when Showdown moved it up behind another Round, which the input does not show); Beat Up when the bench
//! order decides the hit; Metal Burst and Comeuppance when 1.5 x the damage taken is not a whole number; a hit into
//! a Substitute whose own getDamage changes the user or the item in a way the next one reads; the Protect family's
//! side effects when an ability or item that reacts to them is on the field; a value that reads HP, damage taken or
//! a queue entry the input does not have (the opponent's exact HP, for instance).
//!
//! Rows of this kind left to other units: Gyro Ball and Electro Ball read speed (getStat('spe'), the speed unit,
//! U9), as do Grassy Glide (priority), Tailwind and Trick Room.

use super::{Ev, Ported, H};
use crate::arith::Chain;
use crate::battle::{
    self, has_ability, has_pseudo_weather, has_side_condition, has_type, has_volatile, is_grounded, is_semi_invulnerable,
    opt_sym,
};
use crate::damage::{Ctx, StatId};
use crate::dex::{self, move_flags, PHYSICAL, STATUS};
use crate::events::{Key, Ret, SUB_VOLATILE};
use crate::input::{ids, opt_sym, ty, type_idx, Input, Mon, Side, Sym};
use crate::planted::on as plant;
use crate::track;
use crate::Accuracy;

const MOVES: &str = "data/moves.ts";

/// A move's data fields the ports read (data/moves.ts; calc/core/build.rs `gen_moves` writes one per move that has
/// any of them, sorted by code).
#[derive(Debug)]
pub struct MoveExtra {
    pub code: i32,
    /// `multihit` (min, max hits; (0, 0) for none)
    pub hits: (i32, i32),
    /// `ohko`: 0 none, 1 true, 2 'Ice' (Sheer Cold)
    pub ohko: u8,
    /// `damage: 'level'`
    pub level_damage: bool,
    /// `overrideOffensivePokemon: 'target'`
    pub offensive_pokemon_target: bool,
    /// `overrideOffensiveStat` / `overrideDefensiveStat`: 0 none, 1 atk, 2 def, 3 spa, 4 spd
    pub offensive_stat: u8,
    pub defensive_stat: u8,
    pub ignore_defensive: bool,
    pub ignore_evasion: bool,
    pub smart_target: bool,
    pub multiaccuracy: bool,
}

include!(concat!(env!("OUT_DIR"), "/moves_gen.rs"));

pub static PORTED: &[Ported] = &[
    // ---- base-power callbacks ----
    Ported { kind: "move", id: "acrobatics", events: &["basePowerCallback"], file: MOVES,
        handler: "Moves.acrobatics.basePowerCallback", reads: &["mon.item"] },
    Ported { kind: "move", id: "assurance", events: &["basePowerCallback"], file: MOVES,
        handler: "Moves.assurance.basePowerCallback", reads: &["mon.hurtThisTurn"] },
    Ported { kind: "move", id: "avalanche", events: &["basePowerCallback"], file: MOVES,
        handler: "Moves.avalanche.basePowerCallback (pokemon.attackedBy)",
        reads: &["mon.attackedBy.side", "mon.attackedBy.index", "mon.attackedBy.thisTurn", "mon.attackedBy.hit",
            "mon.attackedBy.damage", "side.active"] },
    Ported { kind: "move", id: "beatup", events: &["basePowerCallback", "onModifyMove"], file: MOVES,
        handler: "Moves.beatup.onModifyMove (move.allies), basePowerCallback (5 + base Attack / 10 of each ally in turn)",
        reads: &["side.active", "side.mons", "mon.sheetSpecies", "mon.fainted", "mon.status", "mon.volatiles:substitute"] },
    Ported { kind: "move", id: "crushgrip", events: &["basePowerCallback"], file: MOVES,
        handler: "Moves.crushgrip.basePowerCallback", reads: &["mon.hp", "mon.maxhp"] },
    Ported { kind: "move", id: "hardpress", events: &["basePowerCallback"], file: MOVES,
        handler: "Moves.hardpress.basePowerCallback", reads: &["mon.hp", "mon.maxhp"] },
    Ported { kind: "move", id: "dragonenergy", events: &["basePowerCallback"], file: MOVES,
        handler: "Moves.dragonenergy.basePowerCallback", reads: &["mon.hp", "mon.maxhp"] },
    Ported { kind: "move", id: "eruption", events: &["basePowerCallback"], file: MOVES,
        handler: "Moves.eruption.basePowerCallback", reads: &["mon.hp", "mon.maxhp"] },
    Ported { kind: "move", id: "waterspout", events: &["basePowerCallback"], file: MOVES,
        handler: "Moves.waterspout.basePowerCallback", reads: &["mon.hp", "mon.maxhp"] },
    Ported { kind: "move", id: "flail", events: &["basePowerCallback"], file: MOVES,
        handler: "Moves.flail.basePowerCallback", reads: &["mon.hp", "mon.maxhp"] },
    Ported { kind: "move", id: "reversal", events: &["basePowerCallback"], file: MOVES,
        handler: "Moves.reversal.basePowerCallback", reads: &["mon.hp", "mon.maxhp"] },
    Ported { kind: "move", id: "grassknot", events: &["basePowerCallback", "onTryHit"], file: MOVES,
        handler: "Moves.grassknot.basePowerCallback (target.getWeight()); onTryHit (Dynamax only)", reads: &["mon.weighthg", "mon.ability"] },
    Ported { kind: "move", id: "lowkick", events: &["basePowerCallback", "onTryHit"], file: MOVES,
        handler: "Moves.lowkick.basePowerCallback (target.getWeight()); onTryHit (Dynamax only)", reads: &["mon.weighthg", "mon.ability"] },
    Ported { kind: "move", id: "heatcrash", events: &["basePowerCallback", "onTryHit"], file: MOVES,
        handler: "Moves.heatcrash.basePowerCallback (both weights); onTryHit (Dynamax only)", reads: &["mon.weighthg", "mon.ability"] },
    Ported { kind: "move", id: "heavyslam", events: &["basePowerCallback", "onTryHit"], file: MOVES,
        handler: "Moves.heavyslam.basePowerCallback (both weights); onTryHit (Dynamax only)", reads: &["mon.weighthg", "mon.ability"] },
    Ported { kind: "move", id: "hex", events: &["basePowerCallback"], file: MOVES,
        handler: "Moves.hex.basePowerCallback", reads: &["mon.status", "mon.ability"] },
    Ported { kind: "move", id: "infernalparade", events: &["basePowerCallback"], file: MOVES,
        handler: "Moves.infernalparade.basePowerCallback", reads: &["mon.status", "mon.ability"] },
    Ported { kind: "move", id: "lastrespects", events: &["basePowerCallback"], file: MOVES,
        handler: "Moves.lastrespects.basePowerCallback", reads: &["side.totalFainted"] },
    Ported { kind: "move", id: "payback", events: &["basePowerCallback"], file: MOVES,
        handler: "Moves.payback.basePowerCallback (target.newlySwitched, queue.willMove)",
        reads: &["mon.newlySwitched", "mon.willMove"] },
    Ported { kind: "move", id: "powertrip", events: &["basePowerCallback"], file: MOVES,
        handler: "Moves.powertrip.basePowerCallback (pokemon.positiveBoosts)", reads: &["mon.boosts"] },
    Ported { kind: "move", id: "storedpower", events: &["basePowerCallback"], file: MOVES,
        handler: "Moves.storedpower.basePowerCallback (pokemon.positiveBoosts)", reads: &["mon.boosts"] },
    Ported { kind: "move", id: "ragefist", events: &["basePowerCallback"], file: MOVES,
        handler: "Moves.ragefist.basePowerCallback", reads: &["mon.timesAttacked"] },
    Ported { kind: "move", id: "risingvoltage", events: &["basePowerCallback"], file: MOVES,
        handler: "Moves.risingvoltage.basePowerCallback", reads: &["field.terrain", "mon.types", "mon.volatiles", "mon.item", "mon.ability", "field.pseudoWeather:gravity"] },
    Ported { kind: "move", id: "round", events: &["basePowerCallback"], file: MOVES,
        handler: "Moves.round.basePowerCallback (move.sourceEffect; 'not computed' when another active Pokemon knows Round)",
        reads: &["mon.moves", "side.active"] },
    Ported { kind: "move", id: "spitup", events: &["basePowerCallback"], file: MOVES,
        handler: "Moves.spitup.basePowerCallback", reads: &["mon.volatiles:stockpile", "mon.volatiles.layers"] },
    Ported { kind: "move", id: "stompingtantrum", events: &["basePowerCallback"], file: MOVES,
        handler: "Moves.stompingtantrum.basePowerCallback", reads: &["mon.moveLastTurnResult"] },
    Ported { kind: "move", id: "temperflare", events: &["basePowerCallback"], file: MOVES,
        handler: "Moves.temperflare.basePowerCallback", reads: &["mon.moveLastTurnResult"] },
    Ported { kind: "move", id: "tripleaxel", events: &["basePowerCallback", "data:multiaccuracy", "data:multihit"], file: MOVES,
        handler: "Moves.tripleaxel.basePowerCallback (20 x move.hit); multihit, multiaccuracy (hitStepMoveHitLoop only)", reads: &[] },
    Ported { kind: "move", id: "watershuriken", events: &["basePowerCallback", "data:multihit"], file: MOVES,
        handler: "Moves.watershuriken.basePowerCallback (Greninja-Ash with Battle Bond); multihit",
        reads: &["mon.speciesId", "mon.ability", "mon.transformed"] },
    // ---- damage callbacks, fixed damage, one-hit KO ----
    Ported { kind: "move", id: "comeuppance", events: &["damageCallback"], file: MOVES,
        handler: "Moves.comeuppance.damageCallback (pokemon.getLastDamagedBy(true))",
        reads: &["mon.attackedBy.side", "mon.attackedBy.hit", "mon.attackedBy.damage"] },
    Ported { kind: "move", id: "metalburst", events: &["damageCallback"], file: MOVES,
        handler: "Moves.metalburst.damageCallback (pokemon.getLastDamagedBy(true))",
        reads: &["mon.attackedBy.side", "mon.attackedBy.hit", "mon.attackedBy.damage"] },
    Ported { kind: "move", id: "counter", events: &["damageCallback"], file: MOVES,
        handler: "Moves.counter.damageCallback (0 without the volatile; with it 'not computed': its damage is not in the input)",
        reads: &["mon.volatiles:counter"] },
    Ported { kind: "move", id: "mirrorcoat", events: &["damageCallback"], file: MOVES,
        handler: "Moves.mirrorcoat.damageCallback (0 without the volatile; with it 'not computed': its damage is not in the input)",
        reads: &["mon.volatiles:mirrorcoat"] },
    Ported { kind: "move", id: "endeavor", events: &["damageCallback", "onTryImmunity"], file: MOVES,
        handler: "Moves.endeavor.damageCallback; onTryImmunity (hitStepTryImmunity, after the damage facts)", reads: &["mon.hp"] },
    Ported { kind: "move", id: "finalgambit", events: &["damageCallback"], file: MOVES,
        handler: "Moves.finalgambit.damageCallback (the user's HP; it faints)", reads: &["mon.hp"] },
    Ported { kind: "move", id: "superfang", events: &["damageCallback"], file: MOVES,
        handler: "Moves.superfang.damageCallback", reads: &["mon.hp"] },
    Ported { kind: "move", id: "nightshade", events: &["data:damage"], file: "sim/battle-actions.ts",
        handler: "BattleActions.getDamage (move.damage === 'level')", reads: &["mon.level"] },
    Ported { kind: "move", id: "seismictoss", events: &["data:damage"], file: "sim/battle-actions.ts",
        handler: "BattleActions.getDamage (move.damage === 'level')", reads: &["mon.level"] },
    Ported { kind: "move", id: "fissure", events: &["data:ohko"], file: "sim/battle-actions.ts",
        handler: "BattleActions.getDamage (target.maxhp), hitStepAccuracy (the one-hit-KO branch)", reads: &["mon.maxhp", "mon.level"] },
    Ported { kind: "move", id: "guillotine", events: &["data:ohko"], file: "sim/battle-actions.ts",
        handler: "BattleActions.getDamage (target.maxhp), hitStepAccuracy (the one-hit-KO branch)", reads: &["mon.maxhp", "mon.level"] },
    Ported { kind: "move", id: "horndrill", events: &["data:ohko"], file: "sim/battle-actions.ts",
        handler: "BattleActions.getDamage (target.maxhp), hitStepAccuracy (the one-hit-KO branch)", reads: &["mon.maxhp", "mon.level"] },
    Ported { kind: "move", id: "sheercold", events: &["data:ohko"], file: "sim/battle-actions.ts",
        handler: "BattleActions.getDamage (target.maxhp), hitStepAccuracy (ohko 'Ice': 20 for a non-Ice user, Ice targets never hit)",
        reads: &["mon.maxhp", "mon.level", "mon.types", "mon.addedType"] },
    // ---- the move's own BasePower handler ----
    Ported { kind: "move", id: "barbbarrage", events: &["onBasePower"], file: MOVES,
        handler: "Moves.barbbarrage.onBasePower", reads: &["mon.status"] },
    Ported { kind: "move", id: "venoshock", events: &["onBasePower"], file: MOVES,
        handler: "Moves.venoshock.onBasePower", reads: &["mon.status"] },
    Ported { kind: "move", id: "expandingforce", events: &["onBasePower", "onModifyMove"], file: MOVES,
        handler: "Moves.expandingforce.onBasePower, onModifyMove (move.target = 'allAdjacentFoes')",
        reads: &["field.terrain", "mon.types", "mon.volatiles", "mon.item", "mon.ability", "field.pseudoWeather:gravity"] },
    Ported { kind: "move", id: "mistyexplosion", events: &["onBasePower"], file: MOVES,
        handler: "Moves.mistyexplosion.onBasePower",
        reads: &["field.terrain", "mon.types", "mon.volatiles", "mon.item", "mon.ability", "field.pseudoWeather:gravity"] },
    Ported { kind: "move", id: "facade", events: &["code:modifyDamage", "onBasePower"], file: MOVES,
        handler: "Moves.facade.onBasePower; the burn exception in modifyDamage (conditions::burn)", reads: &["mon.status"] },
    Ported { kind: "move", id: "gravapple", events: &["onBasePower"], file: MOVES,
        handler: "Moves.gravapple.onBasePower", reads: &["field.pseudoWeather:gravity"] },
    Ported { kind: "move", id: "knockoff", events: &["onBasePower"], file: MOVES,
        handler: "Moves.knockoff.onBasePower (the item's own TakeItem: Mega Stones of the holder's species stay)",
        reads: &["mon.item", "mon.baseSpeciesId"] },
    Ported { kind: "move", id: "lashout", events: &["onBasePower"], file: MOVES,
        handler: "Moves.lashout.onBasePower", reads: &["mon.statsLoweredThisTurn"] },
    Ported { kind: "move", id: "solarbeam", events: &["onBasePower", "onTryMove"], file: MOVES,
        handler: "Moves.solarbeam.onBasePower (pokemon.effectiveWeather()); onTryMove (whether it charges or hits now only)", reads: &["field.weather", "mon.ability", "mon.fainted"] },
    Ported { kind: "move", id: "solarblade", events: &["onBasePower", "onTryMove"], file: MOVES,
        handler: "Moves.solarblade.onBasePower (pokemon.effectiveWeather()); onTryMove (whether it charges or hits now only)", reads: &["field.weather", "mon.ability", "mon.fainted"] },
    // ---- the move's own Effectiveness ----
    Ported { kind: "move", id: "flyingpress", events: &["onEffectiveness"], file: MOVES,
        handler: "Moves.flyingpress.onEffectiveness", reads: &["mon.types", "mon.addedType"] },
    Ported { kind: "move", id: "freezedry", events: &["onEffectiveness"], file: MOVES,
        handler: "Moves.freezedry.onEffectiveness", reads: &["mon.types", "mon.addedType"] },
    // ---- the move's own ModifyType / ModifyMove ----
    Ported { kind: "move", id: "aurawheel", events: &["onModifyType"], file: MOVES,
        handler: "Moves.aurawheel.onModifyType", reads: &["mon.speciesId"] },
    Ported { kind: "move", id: "ragingbull", events: &["onModifyType", "onTryHit"], file: MOVES,
        handler: "Moves.ragingbull.onModifyType, onTryHit (removes the target side's screens)",
        reads: &["mon.speciesId", "side.conditions:reflect", "side.conditions:lightscreen", "side.conditions:auroraveil"] },
    Ported { kind: "move", id: "terrainpulse", events: &["onModifyMove", "onModifyType"], file: MOVES,
        handler: "Moves.terrainpulse.onModifyType, onModifyMove",
        reads: &["field.terrain", "mon.types", "mon.volatiles", "mon.item", "mon.ability", "field.pseudoWeather:gravity"] },
    Ported { kind: "move", id: "weatherball", events: &["onModifyMove", "onModifyType"], file: MOVES,
        handler: "Moves.weatherball.onModifyType, onModifyMove (pokemon.effectiveWeather())",
        reads: &["field.weather", "mon.ability", "mon.fainted"] },
    Ported { kind: "move", id: "blizzard", events: &["onModifyMove"], file: MOVES,
        handler: "Moves.blizzard.onModifyMove (field.isWeather)", reads: &["field.weather", "mon.ability", "mon.fainted"] },
    Ported { kind: "move", id: "hurricane", events: &["onModifyMove"], file: MOVES,
        handler: "Moves.hurricane.onModifyMove (target.effectiveWeather())", reads: &["field.weather", "mon.ability", "mon.fainted"] },
    Ported { kind: "move", id: "thunder", events: &["onModifyMove"], file: MOVES,
        handler: "Moves.thunder.onModifyMove (target.effectiveWeather())", reads: &["field.weather", "mon.ability", "mon.fainted"] },
    Ported { kind: "move", id: "shellsidearm", events: &["onModifyMove", "onPrepareHit"], file: MOVES,
        handler: "Moves.shellsidearm.onModifyMove (getStat unboosted = false, unmodified = true); onPrepareHit (message only)",
        reads: &["mon.stats.atk", "mon.stats.def", "mon.stats.spa", "mon.stats.spd", "mon.boosts", "mon.level", "field.pseudoWeather:wonderroom"] },
    Ported { kind: "move", id: "struggle", events: &["code:runEffectiveness", "onModifyMove"], file: MOVES,
        handler: "Moves.struggle.onModifyMove (move.type = '???'); Pokemon.runEffectiveness ('???' has no matchup)", reads: &[] },
    Ported { kind: "move", id: "curse", events: &["onModifyMove", "onTryHit"], file: "data/mods/champions/moves.ts",
        handler: "Moves.curse.onModifyMove (the target of a status move), onTryHit (fails the move only)", reads: &["mon.types"] },
    Ported { kind: "move", id: "growth", events: &["onModifyMove"], file: MOVES,
        handler: "Moves.growth.onModifyMove (its own boosts only)", reads: &[] },
    // ---- the move's own TryMove (user decision 2026-12-22) ----
    Ported { kind: "move", id: "electroshot", events: &["onTryMove"], file: MOVES,
        handler: "Moves.electroshot.onTryMove (in rain it hits in the same action, after its own Sp. Atk +1: Battle.boost with Contrary and Simple)",
        reads: &["field.weather", "mon.ability", "mon.fainted", "mon.boosts.spa", "mon.volatiles:electroshot", "mon.volatiles:gastroacid"] },
    Ported { kind: "move", id: "phantomforce", events: &["onTryMove"], file: MOVES,
        handler: "Moves.phantomforce.onTryMove (the second turn removes the user's own volatile before the hit)", reads: &["mon.volatiles:phantomforce"] },
    // ---- the move's own TryHit / PrepareHit ----
    Ported { kind: "move", id: "brickbreak", events: &["onTryHit"], file: MOVES,
        handler: "Moves.brickbreak.onTryHit (removes the target side's screens)",
        reads: &["side.conditions:reflect", "side.conditions:lightscreen", "side.conditions:auroraveil"] },
    Ported { kind: "move", id: "psychicfangs", events: &["onTryHit"], file: MOVES,
        handler: "Moves.psychicfangs.onTryHit (removes the target side's screens)",
        reads: &["side.conditions:reflect", "side.conditions:lightscreen", "side.conditions:auroraveil"] },
    Ported { kind: "move", id: "pollenpuff", events: &["onTryHit", "onTryMove"], file: MOVES,
        handler: "Moves.pollenpuff.onTryHit (an ally: basePower 0, infiltrates); onTryMove (fails the move only)", reads: &["side.active"] },
    Ported { kind: "move", id: "poltergeist", events: &["onTryHit"], file: MOVES,
        handler: "Moves.poltergeist.onTryHit (message only; its onTry is not part of the damage facts)", reads: &[] },
    Ported { kind: "move", id: "uproar", events: &["onTryHit"], file: MOVES,
        handler: "Moves.uproar.onTryHit (every active sleeper wakes)", reads: &["mon.status"] },
    Ported { kind: "move", id: "fling", events: &["onPrepareHit"], file: MOVES,
        handler: "Moves.fling.onPrepareHit (move.basePower = item.fling.basePower; ignoringItem(true); the item's TakeItem)",
        reads: &["mon.item", "mon.ability", "mon.baseSpeciesId", "mon.volatiles:embargo", "field.pseudoWeather:magicroom"] },
    // status moves whose own handlers only decide whether the move works (a status move does no damage: kind
    // 'nodamage'; no fact reads what these handlers change)
    Ported { kind: "move", id: "allyswitch", events: &["onPrepareHit"], file: MOVES,
        handler: "Moves.allyswitch.onPrepareHit (its own volatile only)", reads: &[] },
    Ported { kind: "move", id: "destinybond", events: &["onPrepareHit"], file: MOVES,
        handler: "Moves.destinybond.onPrepareHit (fails the move only)", reads: &[] },
    Ported { kind: "move", id: "detect", events: &["onPrepareHit"], file: MOVES,
        handler: "Moves.detect.onPrepareHit (StallMove: whether the move works only)", reads: &[] },
    Ported { kind: "move", id: "clangoroussoul", events: &["onTryHit"], file: MOVES,
        handler: "Moves.clangoroussoul.onTryHit (its own boosts only)", reads: &[] },
    Ported { kind: "move", id: "disable", events: &["onTryHit"], file: "data/mods/champions/moves.ts",
        handler: "Moves.disable.onTryHit (fails the move only)", reads: &[] },
    Ported { kind: "move", id: "entrainment", events: &["onTryHit"], file: MOVES,
        handler: "Moves.entrainment.onTryHit (fails the move only)", reads: &[] },
    Ported { kind: "move", id: "healingwish", events: &["onTryHit"], file: MOVES,
        handler: "Moves.healingwish.onTryHit (fails the move only)", reads: &[] },
    Ported { kind: "move", id: "revivalblessing", events: &["onTryHit"], file: MOVES,
        handler: "Moves.revivalblessing.onTryHit (fails the move only)", reads: &[] },
    Ported { kind: "move", id: "roleplay", events: &["onTryHit"], file: MOVES,
        handler: "Moves.roleplay.onTryHit (fails the move only)", reads: &[] },
    Ported { kind: "move", id: "shedtail", events: &["onTryHit"], file: MOVES,
        handler: "Moves.shedtail.onTryHit (fails the move only)", reads: &[] },
    Ported { kind: "move", id: "simplebeam", events: &["onTryHit"], file: MOVES,
        handler: "Moves.simplebeam.onTryHit (fails the move only)", reads: &[] },
    Ported { kind: "move", id: "worryseed", events: &["onTryHit", "onTryImmunity"], file: MOVES,
        handler: "Moves.worryseed.onTryHit (fails the move only); onTryImmunity (hitStepTryImmunity, after the damage facts)", reads: &[] },
    Ported { kind: "move", id: "yawn", events: &["onTryHit"], file: MOVES,
        handler: "Moves.yawn.onTryHit (fails the move only)", reads: &[] },
    // ---- the Protect family (the move's own PrepareHit; its volatile's TryHit) ----
    Ported { kind: "move", id: "protect", events: &["condition.onTryHit", "onPrepareHit"], file: MOVES,
        handler: "Moves.protect.condition.onTryHit (blocks the move only, or lets it through via checkMoveBypassesProtect: bypass_protect); onPrepareHit (StallMove)",
        reads: &["mon.volatiles:protect", "mon.ability"] },
    Ported { kind: "move", id: "kingsshield", events: &["condition.onTryHit", "onPrepareHit"], file: MOVES,
        handler: "Moves.kingsshield.condition.onTryHit (a blocked contact move: the attacker's Attack -1); onPrepareHit (StallMove)",
        reads: &["mon.volatiles:kingsshield", "mon.ability", "mon.item", "mon.boosts.atk"] },
    Ported { kind: "move", id: "spikyshield", events: &["condition.onTryHit", "onPrepareHit"], file: MOVES,
        handler: "Moves.spikyshield.condition.onTryHit (a blocked contact move: the attacker loses 1/8 of its HP); onPrepareHit (StallMove)",
        reads: &["mon.volatiles:spikyshield", "mon.ability", "mon.item", "mon.hp", "mon.maxhp"] },
    Ported { kind: "move", id: "banefulbunker", events: &["condition.onTryHit", "onPrepareHit"], file: MOVES,
        handler: "Moves.banefulbunker.condition.onTryHit (a blocked contact move: the attacker is poisoned); onPrepareHit (StallMove)",
        reads: &["mon.volatiles:banefulbunker", "mon.ability", "mon.item", "mon.status", "mon.types", "field.terrain", "side.conditions:safeguard"] },
    Ported { kind: "move", id: "endure", events: &["condition.onDamage", "onPrepareHit"], file: MOVES,
        handler: "Moves.endure.condition.onDamage (Battle.spreadDamage: the target keeps 1 HP); onPrepareHit (StallMove)",
        reads: &["mon.volatiles:endure", "mon.hp"] },
    // ---- move volatiles on the field ----
    Ported { kind: "move", id: "bounce", events: &["condition.onSourceBasePower", "onTryMove"], file: MOVES,
        handler: "Moves.bounce.condition.onSourceBasePower (Gust, Twister); onTryMove (the second turn removes the user's own volatile before the hit)", reads: &["mon.volatiles:bounce"] },
    Ported { kind: "move", id: "dig", events: &["condition.onSourceModifyDamage", "onTryMove"], file: MOVES,
        handler: "Moves.dig.condition.onSourceModifyDamage (Earthquake, Magnitude); onTryMove (the second turn removes the user's own volatile before the hit)", reads: &["mon.volatiles:dig"] },
    Ported { kind: "move", id: "dive", events: &["condition.onSourceModifyDamage", "onTryMove"], file: MOVES,
        handler: "Moves.dive.condition.onSourceModifyDamage (Surf, Whirlpool); onTryMove (the second turn removes the user's own volatile before the hit)", reads: &["mon.volatiles:dive"] },
    Ported { kind: "move", id: "fly", events: &["condition.onSourceModifyDamage", "onTryMove"], file: MOVES,
        handler: "Moves.fly.condition.onSourceModifyDamage (Gust, Twister); onTryMove (the second turn removes the user's own volatile before the hit)", reads: &["mon.volatiles:fly"] },
    Ported { kind: "move", id: "glaiverush", events: &["condition.onAccuracy", "condition.onSourceModifyDamage"], file: MOVES,
        handler: "Moves.glaiverush.condition.onAccuracy, condition.onSourceModifyDamage", reads: &["mon.volatiles:glaiverush"] },
    Ported { kind: "move", id: "minimize", events: &["condition.onAccuracy", "condition.onSourceModifyDamage"], file: MOVES,
        handler: "Moves.minimize.condition.onAccuracy, condition.onSourceModifyDamage (moves with the minimize flag)",
        reads: &["mon.volatiles:minimize"] },
    Ported { kind: "move", id: "lockon", events: &["condition.onSourceAccuracy", "onTryHit"], file: MOVES,
        handler: "Moves.lockon.condition.onSourceAccuracy ('not computed': the locked target is not in the input); onTryHit (fails the move only)",
        reads: &["mon.volatiles:lockon"] },
    Ported { kind: "move", id: "electrify", events: &["condition.onModifyType", "onTryHit"], file: MOVES,
        handler: "Moves.electrify.condition.onModifyType; onTryHit (fails the move only)", reads: &["mon.volatiles:electrify"] },
    Ported { kind: "move", id: "throatchop", events: &["condition.onModifyMove"], file: MOVES,
        handler: "Moves.throatchop.condition.onModifyMove (a sound move cannot be used)", reads: &["mon.volatiles:throatchop"] },
    // added after formal run 2 (3.2 seed 2212249900): the Heal Block move is not in the Champions data, but Psychic
    // Noise gives its volatile (calc_gen.js givenConditionIds)
    Ported { kind: "move", id: "healblock", events: &["condition.onModifyMove"], file: MOVES,
        handler: "Moves.healblock.condition.onModifyMove (a move with the heal flag cannot be used: Recover, Drain Punch, ...)",
        reads: &["mon.volatiles:healblock"] },
    Ported { kind: "move", id: "substitute", events: &["condition.onTryPrimaryHit", "onTryHit"], file: MOVES,
        handler: "Moves.substitute.condition.onTryPrimaryHit (its own getDamage: Final Gambit's user faints; recoil, drain, Beat Up and Air Balloon 'not computed'); onTryHit (fails the move only)",
        reads: &["mon.volatiles:substitute", "mon.item", "mon.hp"] },
    Ported { kind: "move", id: "roost", events: &["code:isGrounded", "condition.onType"], file: MOVES,
        handler: "Moves.roost.condition.onType (Flying removed: battle::types_of); Pokemon.isGrounded",
        reads: &["mon.volatiles:roost", "mon.types"] },
    Ported { kind: "move", id: "ingrain", events: &["code:isGrounded"], file: "sim/pokemon.ts",
        handler: "Pokemon.isGrounded ('ingrain' in this.volatiles)", reads: &["mon.volatiles:ingrain"] },
    Ported { kind: "move", id: "smackdown", events: &["code:isGrounded"], file: "sim/pokemon.ts",
        handler: "Pokemon.isGrounded ('smackdown' in this.volatiles)", reads: &["mon.volatiles:smackdown"] },
    Ported { kind: "move", id: "magnetrise", events: &["code:isGrounded"], file: "sim/pokemon.ts",
        handler: "Pokemon.isGrounded ('magnetrise' in this.volatiles)", reads: &["mon.volatiles:magnetrise"] },
    Ported { kind: "move", id: "gastroacid", events: &["code:ignoringAbility", "onTryHit"], file: "sim/pokemon.ts",
        handler: "Pokemon.ignoringAbility (this.volatiles['gastroacid']); Moves.gastroacid.onTryHit (fails the move only)",
        reads: &["mon.volatiles:gastroacid"] },
    // ---- data fields read by getDamage / hitStepAccuracy ----
    Ported { kind: "move", id: "bodypress", events: &["data:overrideOffensiveStat"], file: "sim/battle-actions.ts",
        handler: "BattleActions.getDamage (move.overrideOffensiveStat; Wonder Room swaps it)", reads: &["mon.stats.def", "mon.boosts.def"] },
    Ported { kind: "move", id: "foulplay", events: &["data:overrideOffensivePokemon"], file: "sim/battle-actions.ts",
        handler: "BattleActions.getDamage (move.overrideOffensivePokemon)", reads: &["mon.stats.atk", "mon.boosts.atk"] },
    Ported { kind: "move", id: "psyshock", events: &["data:overrideDefensiveStat"], file: "sim/battle-actions.ts",
        handler: "BattleActions.getDamage (move.overrideDefensiveStat)", reads: &["mon.stats.def", "mon.boosts.def"] },
    Ported { kind: "move", id: "darkestlariat", events: &["data:ignoreDefensive", "data:ignoreEvasion"], file: "sim/battle-actions.ts",
        handler: "BattleActions.getDamage (move.ignoreDefensive), hitStepAccuracy (move.ignoreEvasion)", reads: &["mon.boosts"] },
    Ported { kind: "move", id: "sacredsword", events: &["data:ignoreDefensive", "data:ignoreEvasion"], file: "sim/battle-actions.ts",
        handler: "BattleActions.getDamage (move.ignoreDefensive), hitStepAccuracy (move.ignoreEvasion)", reads: &["mon.boosts"] },
    Ported { kind: "move", id: "toxic", events: &["code:hitStepAccuracy"], file: "sim/battle-actions.ts",
        handler: "BattleActions.hitStepAccuracy (Toxic used by a Poison type never misses)", reads: &["mon.types", "mon.addedType"] },
    Ported { kind: "move", id: "futuresight", events: &["data:ignoreImmunity"], file: "sim/pokemon.ts",
        handler: "Pokemon.runImmunity (move.ignoreImmunity)", reads: &[] },
    Ported { kind: "move", id: "explosion", events: &["code:getDamage"], file: "sim/battle-actions.ts",
        handler: "BattleActions.getDamage (the defense halving is gen <= 4 only: no effect)", reads: &[] },
    Ported { kind: "move", id: "selfdestruct", events: &["code:getDamage"], file: "sim/battle-actions.ts",
        handler: "BattleActions.getDamage (the defense halving is gen <= 4 only: no effect)", reads: &[] },
    Ported { kind: "move", id: "dragondarts", events: &["data:multihit", "data:smartTarget"], file: "sim/battle-actions.ts",
        handler: "multihit (hit by hit); smartTarget (no spread reduction: trySpreadMoveHit)", reads: &[] },
    Ported { kind: "move", id: "populationbomb", events: &["data:multiaccuracy", "data:multihit"], file: "sim/battle-actions.ts",
        handler: "multihit (hit by hit); multiaccuracy (hitStepMoveHitLoop only)", reads: &[] },
    Ported { kind: "move", id: "bonerush", events: &["data:multihit"], file: "sim/battle-actions.ts", handler: "multihit (hit by hit)", reads: &[] },
    Ported { kind: "move", id: "bulletseed", events: &["data:multihit"], file: "sim/battle-actions.ts", handler: "multihit (hit by hit)", reads: &[] },
    Ported { kind: "move", id: "doublehit", events: &["data:multihit"], file: "sim/battle-actions.ts", handler: "multihit (hit by hit)", reads: &[] },
    Ported { kind: "move", id: "dualwingbeat", events: &["data:multihit"], file: "sim/battle-actions.ts", handler: "multihit (hit by hit)", reads: &[] },
    Ported { kind: "move", id: "iciclespear", events: &["data:multihit"], file: "sim/battle-actions.ts", handler: "multihit (hit by hit)", reads: &[] },
    Ported { kind: "move", id: "pinmissile", events: &["data:multihit"], file: "sim/battle-actions.ts", handler: "multihit (hit by hit)", reads: &[] },
    Ported { kind: "move", id: "rockblast", events: &["data:multihit"], file: "sim/battle-actions.ts", handler: "multihit (hit by hit)", reads: &[] },
    Ported { kind: "move", id: "scaleshot", events: &["data:multihit"], file: "sim/battle-actions.ts", handler: "multihit (hit by hit)", reads: &[] },
    Ported { kind: "move", id: "tailslap", events: &["data:multihit"], file: "sim/battle-actions.ts", handler: "multihit (hit by hit)", reads: &[] },
    Ported { kind: "move", id: "twinbeam", events: &["data:multihit"], file: "sim/battle-actions.ts", handler: "multihit (hit by hit)", reads: &[] },
    // critical-hit ratio and forced critical hits: the facts give the values without and with a critical hit;
    // the chance of one is not a fact
    Ported { kind: "move", id: "aircutter", events: &["data:critRatio"], file: MOVES, handler: "critRatio (the critical-hit chance only)", reads: &[] },
    Ported { kind: "move", id: "aquacutter", events: &["data:critRatio"], file: MOVES, handler: "critRatio (the critical-hit chance only)", reads: &[] },
    Ported { kind: "move", id: "blazekick", events: &["data:critRatio"], file: MOVES, handler: "critRatio (the critical-hit chance only)", reads: &[] },
    Ported { kind: "move", id: "crabhammer", events: &["data:critRatio"], file: MOVES, handler: "critRatio (the critical-hit chance only)", reads: &[] },
    Ported { kind: "move", id: "crosschop", events: &["data:critRatio"], file: MOVES, handler: "critRatio (the critical-hit chance only)", reads: &[] },
    Ported { kind: "move", id: "crosspoison", events: &["data:critRatio"], file: MOVES, handler: "critRatio (the critical-hit chance only)", reads: &[] },
    Ported { kind: "move", id: "drillrun", events: &["data:critRatio"], file: MOVES, handler: "critRatio (the critical-hit chance only)", reads: &[] },
    Ported { kind: "move", id: "leafblade", events: &["data:critRatio"], file: MOVES, handler: "critRatio (the critical-hit chance only)", reads: &[] },
    Ported { kind: "move", id: "nightslash", events: &["data:critRatio"], file: MOVES, handler: "critRatio (the critical-hit chance only)", reads: &[] },
    Ported { kind: "move", id: "psychocut", events: &["data:critRatio"], file: MOVES, handler: "critRatio (the critical-hit chance only)", reads: &[] },
    Ported { kind: "move", id: "shadowclaw", events: &["data:critRatio"], file: MOVES, handler: "critRatio (the critical-hit chance only)", reads: &[] },
    Ported { kind: "move", id: "skyattack", events: &["data:critRatio", "onTryMove"], file: MOVES, handler: "critRatio (the critical-hit chance only); onTryMove (whether it charges or hits now only)", reads: &[] },
    Ported { kind: "move", id: "slash", events: &["data:critRatio"], file: MOVES, handler: "critRatio (the critical-hit chance only)", reads: &[] },
    Ported { kind: "move", id: "snipeshot", events: &["data:critRatio"], file: MOVES, handler: "critRatio (the critical-hit chance only)", reads: &[] },
    Ported { kind: "move", id: "stoneedge", events: &["data:critRatio"], file: MOVES, handler: "critRatio (the critical-hit chance only)", reads: &[] },
    Ported { kind: "move", id: "triplearrows", events: &["data:critRatio"], file: MOVES, handler: "critRatio (the critical-hit chance only)", reads: &[] },
    Ported { kind: "move", id: "flowertrick", events: &["data:willCrit"], file: MOVES, handler: "willCrit (the critical-hit chance only: both lists are given)", reads: &[] },
    Ported { kind: "move", id: "frostbreath", events: &["data:willCrit"], file: MOVES, handler: "willCrit (the critical-hit chance only: both lists are given)", reads: &[] },
    Ported { kind: "move", id: "stormthrow", events: &["data:willCrit"], file: MOVES, handler: "willCrit (the critical-hit chance only: both lists are given)", reads: &[] },
];

// ---------------------------------------------------------------------------------------------------------
// 'not computed' causes [C12]

pub const CAUSE_FICKLE_BEAM: &str =
    "Fickle Beam: its 30% chance of double power is another random draw inside the damage function [C12]";
pub const CAUSE_COUNTER: &str = "Counter / Mirror Coat: the damage they return is kept in their volatile, not in the input";
pub const CAUSE_SHELL_SIDE_ARM_TIE: &str =
    "Shell Side Arm: its physical and special estimates are equal, so Showdown picks the category at random";
pub const CAUSE_LOCK_ON: &str = "Lock-On: the Pokemon it locked on to is not in the input";
pub const CAUSE_ROUND: &str =
    "Round: another Pokemon on the field knows Round, so this one may have been moved up behind it at double power (not in the input)";
pub const CAUSE_BEAT_UP_ORDER: &str = "Beat Up: the hit comes from a benched ally, and the bench order is not in the input";
pub const CAUSE_BEAT_UP_HITS: &str = "Beat Up: fewer allies can join than the hit asked for";
pub const CAUSE_HALF_DAMAGE: &str = "Metal Burst / Comeuppance: 1.5 x the damage taken is not a whole number";
pub const CAUSE_DAMAGE_TAKEN: &str = "the damage it took is not in the input (the opponent's exact HP is hidden)";
pub const CAUSE_ATTACKER_HP: &str = "the attacker's exact HP is not in the input";
pub const CAUSE_TARGET_HP: &str = "the target's exact HP is not in the input";
pub const CAUSE_WILL_MOVE: &str = "whether the target still moves this turn is not in the input";
pub const CAUSE_SUB_RECOIL: &str =
    "a hit into a Substitute with recoil or drain: the recoil or healing from Substitute's own damage roll comes before the value";
pub const CAUSE_SUB_BALLOON: &str = "a hit into a Substitute while the target holds an Air Balloon: Substitute's own hit pops it first";
/// Added at the U6-U8 merge: Substitute's own getDamage (TryPrimaryHit) can break the Substitute, and the value's
/// getDamage then sees no Substitute; the Substitute's HP is not in the input.
pub const CAUSE_SUB_BREAK: &str = "a hit into a Substitute with a resist berry or Disguise behind it: if Substitute's own hit \
     breaks it, the berry is eaten or Disguise acts in the value; the Substitute's HP is not in the input";
pub const CAUSE_PROTECT_REACTS: &str =
    "a protection's effect on the attacker (King's Shield, Spiky Shield, Baneful Bunker) with an ability or item on the field that reacts to it";
pub const CAUSE_PROTECT_MANY: &str = "more than one protection with an effect on the attacker at once (Showdown's order is not known)";

// ---------------------------------------------------------------------------------------------------------
// Helpers

/// The move's data extras, if it has any.
pub fn extra(id: Sym) -> Option<&'static MoveExtra> {
    if id.0 <= 0 {
        return None;
    }
    MOVE_EXTRA.binary_search_by_key(&id.0, |e| e.code).ok().map(|i| &MOVE_EXTRA[i])
}

fn stat_of(code: u8) -> Option<StatId> {
    match code {
        1 => Some(StatId::Atk),
        2 => Some(StatId::Def),
        3 => Some(StatId::Spa),
        4 => Some(StatId::Spd),
        _ => None,
    }
}

/// `move.overrideOffensiveStat` (Body Press: 'def'), before the ModifyMove event (Wonder Room swaps it there).
pub fn offensive_stat(ctx: &Ctx) -> Option<StatId> {
    if plant(806) {
        return None;
    }
    ctx.mv.extra.and_then(|e| stat_of(e.offensive_stat))
}

/// `move.overrideDefensiveStat` (Psyshock: 'def').
pub fn defensive_stat(ctx: &Ctx) -> Option<StatId> {
    if plant(808) {
        return None;
    }
    ctx.mv.extra.and_then(|e| stat_of(e.defensive_stat))
}

/// `pokemon.boosts[stat]`.
pub fn boost_of(m: &Mon, stat: StatId) -> i32 {
    match stat {
        StatId::Atk => m.boosts.atk,
        StatId::Def => m.boosts.def,
        StatId::Spa => m.boosts.spa,
        StatId::Spd => m.boosts.spd,
        StatId::Spe => m.boosts.spe,
    }
}

/// The id is this one (`opt_sym!`: None when the pinned data has no such id).
fn is(id: Sym, name: Option<Sym>) -> bool {
    name == Some(id)
}

fn side_sym(s: usize) -> Sym {
    if s == 0 { ids::P1 } else { ids::P2 }
}

fn side_mut(input: &mut Input, s: usize) -> &mut Side {
    if s == 0 {
        &mut input.sides.p1
    } else {
        &mut input.sides.p2
    }
}

fn active_mut(input: &mut Input, s: usize, pos: usize) -> Option<&mut Mon> {
    let sd = side_mut(input, s);
    let idx = (*sd.active.get(pos)?)?;
    sd.mons.get_mut(idx as usize)
}

/// The team index of the Pokémon at a slot.
fn team_index(input: &Input, s: usize, pos: usize) -> Option<i32> {
    *battle::side(input, s).active.get(pos)?
}

/// `pokemon.isGrounded()` for the attacker itself (the move's ignoreAbility never suppresses its own ability).
fn attacker_grounded(ctx: &Ctx) -> bool {
    is_grounded(ctx.input, ctx.attacker, false, false) == Some(true)
}

/// `target.isGrounded()` while the move is being used (battle.suppressingAbility: the move's ignoreAbility).
fn target_grounded(ctx: &Ctx) -> bool {
    is_grounded(ctx.input, ctx.target, false, ctx.mv.ignore_ability) == Some(true)
}

fn exact_hp(m: &Mon, cause: &str) -> Result<(i64, i64), String> {
    match (track::exact_hp(m), track::exact_maxhp(m)) {
        (Some(h), Some(mx)) => Ok((h as i64, mx as i64)),
        _ => Err(cause.to_string()),
    }
}

/// `Pokemon.getWeight()`: max(1, the ModifyWeight event on weighthg). The event's handlers are the ability rows
/// Heavy Metal and Light Metal (Float Stone is not in the Champions data), ported by U7 as
/// `abilities::modify_weight` (Mold Breaker suppression by the holder's slot) and joined here at the U6-U8 merge.
fn weight(ctx: &Ctx, holder: (usize, usize), m: &Mon) -> i64 {
    let w = m.weighthg as i64;
    (if plant(905) { w } else { super::abilities::modify_weight(ctx, holder, m, w) }).max(1)
}

/// The species table entry (base Attack, base species code) of a species code.
fn species(code: Sym) -> Option<(i32, i32)> {
    SPECIES.binary_search_by_key(&code.0, |s| s.0).ok().map(|i| (SPECIES[i].1, SPECIES[i].2))
}

/// The item's own `onTakeItem` (Showdown's singleEvent TakeItem runs even while the item is being ignored): only
/// Mega Stones have one in the Champions data. Most stay with a holder whose base species' base species is a key
/// of the stone's megaStone map; Floettite, Meowsticite and Tatsugirinite compare the base species' name with the
/// map's keys and values. Returns whether the item can be taken.
pub fn takeable(item: Sym, holder: &Mon) -> bool {
    let Some(i) = MEGA_STONES.binary_search_by_key(&item.0, |m| m.0).ok() else {
        return true;
    };
    let pairs = MEGA_STONES[i].1;
    if plant(802) {
        return true;
    }
    let base = holder.base_species_id;
    if MEGA_RULE_B.iter().any(|n| is(item, opt_sym(n))) {
        // `!item.megaStone[source.baseSpecies.name] && !Object.values(item.megaStone).includes(source.baseSpecies.name)`
        return !pairs.iter().any(|&(k, v)| k == base.0 || v == base.0);
    }
    // `!item.megaStone?.[source.baseSpecies.baseSpecies]`
    let Some((_, base_of_base)) = species(base) else {
        return true;
    };
    !pairs.iter().any(|&(k, _)| k == base_of_base)
}

/// The Mega Stones whose onTakeItem compares the base species' name with both sides of the megaStone map
/// (data/mods/champions/items.ts; engine/test/calc_moves.test.js checks this list against Showdown).
pub static MEGA_RULE_B: &[&str] = &["floettite", "meowsticite", "tatsugirinite"];

/// Abilities and items whose handlers react to a stat change (ChangeBoost, TryBoost, AfterEachBoost, AfterBoost,
/// FoeAfterBoost, AllyTryBoost) in the Champions data (engine/test/calc_moves.test.js checks the list against
/// Showdown).
pub static BOOST_REACTORS: &[&str] = &[
    "bigpecks", "clearbody", "competitive", "contrary", "defiant", "flowerveil", "guarddog", "hypercutter",
    "illuminate", "innerfocus", "keeneye", "mirrorarmor", "oblivious", "opportunist", "owntempo", "rattled", "ripen",
    "scrappy", "simple", "whitesmoke", "adrenalineorb", "mirrorherb",
];
/// Abilities and items whose handlers react to a status (SetStatus, AllySetStatus, AfterSetStatus, Immunity).
pub static STATUS_REACTORS: &[&str] = &[
    "flowerveil", "icebody", "immunity", "insomnia", "leafguard", "limber", "magmaarmor", "oblivious", "overcoat",
    "purifyingsalt", "sandforce", "sandrush", "sandveil", "snowcloak", "sweetveil", "synchronize", "thermalexchange",
    "vitalspirit", "waterbubble", "waterveil", "lumberry",
];
/// Abilities and items whose handlers react to damage (Damage, AnyDamage).
pub static DAMAGE_REACTORS: &[&str] = &[
    "berserk", "damp", "disguise", "gluttony", "heatproof", "magicguard", "poisonheal", "rockhead", "sturdy",
    "focusband", "focussash",
];

fn field_has_reactor(input: &Input, list: &[&str]) -> bool {
    battle::actives(input).any(|(_, _, m)| list.iter().any(|n| is(m.ability, opt_sym(n)) || is(m.item, opt_sym(n))))
}

// ---------------------------------------------------------------------------------------------------------
// 1-2. ModifyType and ModifyMove

/// The move's own singleEvent ModifyType and ModifyMove (prepareMove), in that order.
pub fn modify_type_and_move(ctx: &mut Ctx) -> Result<(), String> {
    let id = ctx.mv.id;
    let a = ctx.attacker;
    // ---- onModifyType ----
    if id == ids::AURAWHEEL {
        let hangry = is(a.species_id, opt_sym!("morpekohangry"));
        ctx.mv.type_idx = if hangry { type_idx!("Dark") } else { type_idx!("Electric") };
    } else if id == ids::RAGINGBULL {
        if is(a.species_id, opt_sym!("taurospaldeacombat")) {
            ctx.mv.type_idx = type_idx!("Fighting");
        } else if is(a.species_id, opt_sym!("taurospaldeablaze")) {
            ctx.mv.type_idx = type_idx!("Fire");
        } else if is(a.species_id, opt_sym!("taurospaldeaaqua")) {
            ctx.mv.type_idx = type_idx!("Water");
        }
    } else if id == ids::TERRAINPULSE {
        if attacker_grounded(ctx) {
            let t = ctx.input.field.terrain;
            if t == ids::ELECTRICTERRAIN {
                ctx.mv.type_idx = type_idx!("Electric");
            } else if t == ids::GRASSYTERRAIN {
                ctx.mv.type_idx = type_idx!("Grass");
            } else if t == ids::MISTYTERRAIN {
                ctx.mv.type_idx = type_idx!("Fairy");
            } else if t == ids::PSYCHICTERRAIN {
                ctx.mv.type_idx = type_idx!("Psychic");
            }
        }
    } else if id == ids::WEATHERBALL {
        let w = battle::mon_effective_weather(ctx.input, a, Some(a));
        if w == ids::SUNNYDAY || w == ids::DESOLATELAND {
            ctx.mv.type_idx = type_idx!("Fire");
        } else if w == ids::RAINDANCE || w == ids::PRIMORDIALSEA {
            ctx.mv.type_idx = type_idx!("Water");
        } else if w == ids::SANDSTORM {
            ctx.mv.type_idx = type_idx!("Rock");
        } else if is(w, opt_sym!("hail")) || w == ids::SNOWSCAPE {
            ctx.mv.type_idx = type_idx!("Ice");
        }
    }
    // ---- onModifyMove ----
    if id == ids::WEATHERBALL {
        let w = battle::mon_effective_weather(ctx.input, a, Some(a));
        let any = [ids::SUNNYDAY, ids::DESOLATELAND, ids::RAINDANCE, ids::PRIMORDIALSEA, ids::SANDSTORM, ids::SNOWSCAPE]
            .contains(&w)
            || is(w, opt_sym!("hail"));
        if any && !plant(813) {
            ctx.mv.base_power *= 2;
        }
    } else if id == ids::TERRAINPULSE {
        if !ctx.input.field.terrain.is_empty() && attacker_grounded(ctx) {
            ctx.mv.base_power *= 2;
        }
    } else if id == ids::BLIZZARD {
        let w = battle::field_effective_weather(ctx.input);
        if is(w, opt_sym!("hail")) || w == ids::SNOWSCAPE {
            ctx.mv.accuracy = -1;
        }
    } else if id == ids::THUNDER || id == ids::HURRICANE {
        // `target?.effectiveWeather()` (the battle's effect is the move: Mega Sol applies)
        let w = battle::mon_effective_weather(ctx.input, ctx.target, Some(a));
        if w == ids::RAINDANCE || w == ids::PRIMORDIALSEA {
            ctx.mv.accuracy = -1;
        } else if w == ids::SUNNYDAY || w == ids::DESOLATELAND {
            ctx.mv.accuracy = 50;
        }
    } else if id == ids::EXPANDINGFORCE {
        if ctx.input.field.terrain == ids::PSYCHICTERRAIN && attacker_grounded(ctx) && !plant(823) {
            ctx.mv.target = dex::target_index("allAdjacentFoes");
        }
    } else if id == ids::SHELLSIDEARM {
        shell_side_arm(ctx)?;
    } else if id == ids::STRUGGLE {
        ctx.mv.type_idx = -1; // '???'
    } else if id == ids::CURSE {
        // `move.target = 'self'` for a non-Ghost user, 'randomNormal' into an ally: the target of a status move
        let ghost = has_type(a, ty!("Ghost"));
        if !ghost {
            ctx.mv.target = dex::target_index("self");
        } else if ctx.att != ctx.tgt && battle::same_side(ctx.att.0, ctx.tgt.0) {
            ctx.mv.target = dex::target_index("randomNormal");
        }
    }
    Ok(())
}

/// Shell Side Arm's onModifyMove: compares estimates from getStat(stat, unboosted = false, unmodified = true).
fn shell_side_arm(ctx: &mut Ctx) -> Result<(), String> {
    let a = ctx.attacker;
    let t = ctx.target;
    let atk = crate::damage::get_stat(ctx, a, StatId::Atk, false, true)? as f64;
    let spa = crate::damage::get_stat(ctx, a, StatId::Spa, false, true)? as f64;
    let def = crate::damage::get_stat(ctx, t, StatId::Def, false, true)? as f64;
    let spd = crate::damage::get_stat(ctx, t, StatId::Spd, false, true)? as f64;
    let l = ((2 * a.level) as f64 / 5.0 + 2.0).floor();
    let physical = ((l * 90.0 * atk).floor() / def).floor();
    let physical = (physical / 50.0).floor();
    let special = ((l * 90.0 * spa).floor() / spd).floor();
    let special = (special / 50.0).floor();
    if physical == special {
        return Err(CAUSE_SHELL_SIDE_ARM_TIE.to_string());
    }
    if physical > special {
        ctx.mv.category = PHYSICAL;
        ctx.mv.flags |= move_flags::CONTACT;
    }
    Ok(())
}

/// The ModifyType event's move handlers: Electrify's volatile on the attacker (`move.id !== 'struggle'`).
pub fn modify_type_event(ctx: &mut Ctx) {
    if has_volatile(ctx.attacker, ids::ELECTRIFY) && ctx.mv.id != ids::STRUGGLE {
        ctx.mv.type_idx = type_idx!("Electric");
    }
}

/// The ModifyMove event's move handlers: Throat Chop's volatile stops a sound move, Heal Block's volatile a move
/// with the heal flag (`if (move.flags['heal'] && !move.isZ && !move.isMax) return false;` Z and Max moves are not
/// in Champions) (false: it cannot be used). Either one returning false ends the event, so their order does not
/// matter.
pub fn modify_move_event(ctx: &mut Ctx) -> bool {
    if has_volatile(ctx.attacker, ids::THROATCHOP) && ctx.mv.flags & move_flags::SOUND != 0 {
        return false;
    }
    !(has_volatile(ctx.attacker, ids::HEALBLOCK) && ctx.mv.flags & move_flags::HEAL != 0)
}

/// The moves whose user is semi-invulnerable between their two turns (Shadow Force is not in the pinned Champions data).
const SEMI_INVULNERABLE_MOVES: [Sym; 5] = [ids::FLY, ids::DIG, ids::DIVE, ids::BOUNCE, ids::PHANTOMFORCE];

/// The move's own singleEvent TryMove (useMoveInner, after ModifyMove and before trySpreadMoveHit's PrepareHit; user
/// decision 2026-12-22, found by 4.20): the attacker as the move leaves it when it goes on to hit in this action, or
/// None when nothing changes. Every charging move starts with `if (attacker.removeVolatile(move.id)) return;`.
/// Fly, Dig, Dive, Bounce, Phantom Force: on the second turn the user is therefore no longer semi-invulnerable when it
/// hits, so Electric Terrain boosts the move if Electrify made it Electric (`!attacker.isSemiInvulnerable()`; Electrify
/// reaches a semi-invulnerable user through No Guard). 'twoturnmove' stays, as in Showdown. On the charge turn
/// nothing is dealt and the answer stays the hit from the battle as it is.
/// Electro Shot: the second turn of a charged one hits with the raise already in the battle's stages. Otherwise `this.boost({spa: 1}, attacker, attacker, move)`,
/// and in rain (the attacker's effective weather) the move goes on to hit. Out of rain this action only charges and
/// deals nothing: the answer stays the hit from the stages as they are, as for every charging move.
/// Battle.boost: the ChangeBoost event (Contrary -1, Simple +2; Ripen acts on berries only), the cap at 6 stages, and
/// a TryBoost event whose handlers all let a Pokemon's own raise or drop through. Power Herb (ChargeMove) and Utility
/// Umbrella are not in the pinned Champions data (engine/test/calc_electroshot.test.js checks both lists).
pub fn try_move(ctx: &Ctx) -> Option<Box<Mon>> {
    let a = ctx.attacker;
    if SEMI_INVULNERABLE_MOVES.contains(&ctx.mv.id) {
        if !has_volatile(a, ctx.mv.id) || plant(829) {
            return None;
        }
        let mut m = Box::new(a.clone());
        m.volatiles.retain(|v| v.id != ctx.mv.id);
        return Some(m);
    }
    if ctx.mv.id != ids::ELECTROSHOT || has_volatile(a, ids::ELECTROSHOT) || plant(824) {
        return None;
    }
    let w = battle::mon_effective_weather(ctx.input, a, Some(a));
    if w != ids::RAINDANCE && w != ids::PRIMORDIALSEA {
        return None;
    }
    let by = if has_ability(a, ids::CONTRARY) {
        -1
    } else if has_ability(a, ids::SIMPLE) {
        2
    } else {
        1
    };
    let mut m = Box::new(a.clone());
    m.boosts.spa = (m.boosts.spa + by).clamp(-6, 6);
    Some(m)
}

// ---------------------------------------------------------------------------------------------------------
// 3. Accuracy

/// hitStepAccuracy's one-hit-KO branch: None for other moves; Some(None) when the move cannot hit (a lower level,
/// or Sheer Cold into an Ice type); Some(Some(accuracy)) otherwise (30, Sheer Cold 20 from a non-Ice user, plus
/// the level difference; a semi-invulnerable target keeps the move's own accuracy).
pub fn ohko_accuracy(ctx: &Ctx) -> Option<Option<i32>> {
    let e = ctx.mv.extra?;
    if e.ohko == 0 {
        return None;
    }
    let a = ctx.attacker;
    let t = ctx.target;
    if is_semi_invulnerable(t) {
        return Some(Some(ctx.mv.accuracy));
    }
    let mut acc = 30;
    if e.ohko == 2 && !has_type(a, ty!("Ice")) {
        acc = 20;
    }
    if a.level >= t.level && (e.ohko == 1 || !has_type(t, ty!("Ice"))) {
        if !plant(812) {
            acc += a.level - t.level;
        }
        Some(Some(acc))
    } else {
        Some(None)
    }
}

/// The Accuracy event (runEvent('Accuracy', target, source, move, accuracy)) for the move handlers: Glaive Rush's
/// and Minimize's volatiles on the target return true (Minimize for moves with the minimize flag); Lock-On's on the
/// attacker returns true against the Pokémon it locked on to, which the input does not have.
pub fn accuracy_event(ctx: &Ctx, acc: Option<f64>) -> Result<Accuracy, String> {
    let Some(a) = acc else {
        return Ok(Accuracy::AlwaysHits);
    };
    let t = ctx.target;
    if has_volatile(t, ids::GLAIVERUSH) && !plant(821) {
        return Ok(Accuracy::AlwaysHits);
    }
    if has_volatile(t, ids::MINIMIZE) && ctx.mv.flags & move_flags::MINIMIZE != 0 {
        return Ok(Accuracy::AlwaysHits);
    }
    if has_volatile(ctx.attacker, ids::LOCKON) {
        return Err(CAUSE_LOCK_ON.to_string());
    }
    Ok(Accuracy::Percent(a as i32))
}

// ---------------------------------------------------------------------------------------------------------
// 4. PrepareHit, TryHit, the move's own TryHit, TryPrimaryHit

/// The battle as getDamage sees it, when the steps before it changed something.
pub struct Changed {
    pub input: Input,
}

fn protect_flag_blocks(ctx: &Ctx, block_status: bool) -> bool {
    // checkMoveBypassesProtect: `(move.category !== 'Status' || blockStatus) && move.flags['protect'] &&
    // runEvent('HitProtect', ...)` -> blocked
    (ctx.mv.category != STATUS || block_status)
        && ctx.mv.flags & move_flags::PROTECT != 0
        && !super::abilities::hit_protect_lets_through(ctx)
}

/// Whether a TryHit handler of priority 4 (Quick Guard, Wide Guard, Psychic Terrain) stops the event before the
/// Protect family's (priority 3) runs.
fn blocked_before_protect(ctx: &Ctx) -> bool {
    let ts = battle::side(ctx.input, ctx.tgt.0);
    let mv = &ctx.mv;
    let quick = has_side_condition(ts, ids::QUICKGUARD) && mv.data.priority > 0;
    let wide = has_side_condition(ts, ids::WIDEGUARD) && matches!(dex::TARGETS[mv.target as usize], "allAdjacent" | "allAdjacentFoes");
    if (quick || wide) && protect_flag_blocks(ctx, true) {
        return true;
    }
    // Psychic Terrain's onTryHit: `effect.priority <= 0.1 || effect.target === 'self'` -> no; semi-invulnerable or
    // an ally -> no; a target in the air -> no; else null (blocked)
    if ctx.input.field.terrain == ids::PSYCHICTERRAIN
        && mv.data.priority > 0
        && dex::TARGETS[mv.target as usize] != "self"
        && !is_semi_invulnerable(ctx.target)
        && !battle::same_side(ctx.att.0, ctx.tgt.0)
        && target_grounded(ctx)
    {
        return true;
    }
    false
}

/// Whether one of the Protect family's volatiles lets the move through only by a HitProtect handler (bypassProtect:
/// the Champions 0.25x): a protection the TryHit event reaches, a move with the protect flag (King's Shield: not a
/// status move), and a HitProtect handler that returns false.
pub fn protect_bypassed(ctx: &Ctx) -> bool {
    let t = ctx.target;
    let any = [ids::PROTECT, ids::SPIKYSHIELD, ids::BANEFULBUNKER].iter().any(|&v| has_volatile(t, v))
        || (has_volatile(t, ids::KINGSSHIELD) && ctx.mv.category != STATUS);
    any && !blocked_before_protect(ctx)
        && ctx.mv.flags & move_flags::PROTECT != 0
        && super::abilities::hit_protect_lets_through(ctx)
}

/// The move's own PrepareHit (singleEvent, before runEvent('PrepareHit')): Fling's power from the item. (Split out
/// of U8's `before_damage` at the U6-U8 merge, so the abilities' PrepareHit (Protean, Libero, Parental Bond) runs
/// after it, as in Showdown.)
pub fn prepare_hit(ctx: &mut Ctx) {
    if ctx.mv.id == ids::FLING {
        fling(ctx);
    }
}

/// Whether a TryHit handler of priority 3 or more stops the TryHit event: Quick Guard, Wide Guard or Psychic
/// Terrain (4), or a protection of the Protect family that blocks the move (3; its onTryHit returns NOT_FAIL, a
/// falsy value, which ends runEvent). The abilities' TryHit handlers (priority 1 and 0) then do not run (merge of
/// U7 and U8).
pub fn protect_stops_try_hit(ctx: &Ctx) -> bool {
    if ctx.att == ctx.tgt {
        return false;
    }
    if blocked_before_protect(ctx) {
        return true;
    }
    let t = ctx.target;
    [ids::PROTECT, ids::SPIKYSHIELD, ids::BANEFULBUNKER, ids::KINGSSHIELD]
        .iter()
        .any(|&v| has_volatile(t, v) && protect_flag_blocks(ctx, v != ids::KINGSSHIELD))
}

/// The TryHit event's Protect family (priority 3, after Quick Guard, Wide Guard and Psychic Terrain): a shield's
/// effect on a contact attacker (King's Shield lowers its Attack, Spiky Shield hurts it, Baneful Bunker poisons it).
/// Returns the changed battle (from `damage::input_of`, so the changes the move's preparation made to the attacker
/// stay), or None when nothing changed.
pub fn try_hit_protect(ctx: &Ctx) -> Result<Option<Input>, String> {
    let mut changed: Option<Input> = None;
    // ---- runEvent TryHit on the target: the Protect family (priority 3, after Quick Guard, Wide Guard and Psychic
    // Terrain) ----
    let t = ctx.target;
    let shields: Vec<Sym> = [ids::KINGSSHIELD, ids::SPIKYSHIELD, ids::BANEFULBUNKER]
        .iter()
        .copied()
        .filter(|&v| has_volatile(t, v))
        .collect();
    if !shields.is_empty() && !blocked_before_protect(ctx) {
        let contact = ctx.mv.flags & move_flags::CONTACT != 0;
        let mut acting: Vec<Sym> = Vec::new();
        for &v in &shields {
            let block_status = v != ids::KINGSSHIELD;
            if protect_flag_blocks(ctx, block_status) && contact {
                acting.push(v);
            }
        }
        // a plain Protect that blocks first would stop the event before a shield: with several protections the
        // order among a Pokémon's volatiles is Showdown's speed sort (equal priority); only one with an effect is
        // computed
        let plain_blocks = has_volatile(t, ids::PROTECT) && protect_flag_blocks(ctx, true);
        if acting.len() > 1 || (!acting.is_empty() && plain_blocks) {
            return Err(CAUSE_PROTECT_MANY.to_string());
        }
        if let Some(&v) = acting.first() {
            let mut inp = changed.take().unwrap_or_else(|| crate::damage::input_of(ctx));
            let holder_corrosion = has_ability(t, ids::CORROSION);
            if v == ids::KINGSSHIELD {
                if field_has_reactor(ctx.input, BOOST_REACTORS) {
                    return Err(CAUSE_PROTECT_REACTS.to_string());
                }
                if !plant(822) {
                    let am = active_mut(&mut inp, ctx.att.0, ctx.att.1).expect("the attacker is active");
                    // Battle.boost: a stage actually lowered (not already -6) also sets statsLoweredThisTurn, which
                    // Lash Out reads (found by the U6-U8 merge's full check, seed 900)
                    if am.boosts.atk > -6 {
                        am.boosts.atk -= 1;
                        am.stats_lowered_this_turn = !plant(902);
                    }
                }
            } else if v == ids::SPIKYSHIELD {
                if field_has_reactor(ctx.input, DAMAGE_REACTORS) {
                    return Err(CAUSE_PROTECT_REACTS.to_string());
                }
                let am = active_mut(&mut inp, ctx.att.0, ctx.att.1).expect("the attacker is active");
                if let (Some(h), Some(mx)) = (track::exact_hp(am), track::exact_maxhp(am)) {
                    // this.damage(source.baseMaxhp / 8): spreadDamage floors it and raises it to 1; the HP cap
                    if h > 0 && !plant(828) {
                        let d = ((mx as f64 / 8.0).floor() as i32).max(1);
                        am.hp = Some((h - d).max(0));
                    }
                } else if let (None, Some(p)) = (track::exact_hp(am), am.hp_percent) {
                    // The exact HP is not in the input (the opponent's attacker): only the HP shown,
                    // p = floor(100 hp / maxhp), at least 1 while standing. Found by formal run formal-r5 (3.14d with
                    // 3.14a, seed 554975074, situation 738252): the shield's 1/8 never reached the HP shown, so an
                    // attacker it knocks out kept its No Guard (and Fairy Aura, Steely Spirit...) and an attacker it
                    // takes to a third of its HP or less missed Blaze. Every species in the data has a max HP of 8 or
                    // more, so the 1/8 is floor(maxhp / 8), at most maxhp / 8.
                    //   p <= 11: hp < 0.12 maxhp, so hp <= floor(maxhp / 8): it faints at every HP the percentage
                    //            allows (shown 0: `!!pokemon.hp` is false);
                    //   p == 12: it faints at some of them and not at others: not computed (the attacker's HP);
                    //   p >= 13: hp >= 0.13 maxhp > maxhp / 8: it keeps HP. The only other reader of the HP shown is
                    //            `hp <= maxhp / 3` (Blaze and the like), which p <= 32 (true) and p >= 46 (false,
                    //            hp - maxhp / 8 >= 0.335 maxhp) decide the same before and after; for 34..45 it is
                    //            no longer decided, so 33, the value that reader refuses to decide on.
                    if p > 0 && !plant(828) {
                        if p <= 11 {
                            am.hp_percent = Some(0);
                        } else if p == 12 {
                            return Err(CAUSE_ATTACKER_HP.to_string());
                        } else if (34..=45).contains(&p) {
                            am.hp_percent = Some(33);
                        }
                    }
                }
            } else {
                // Baneful Bunker: source.trySetStatus('psn', target) (the attacker's status after ModifyMove: a
                // thawed attacker has none)
                if ctx.att_status.is_empty() {
                    if field_has_reactor(ctx.input, STATUS_REACTORS) {
                        return Err(CAUSE_PROTECT_REACTS.to_string());
                    }
                    let a = ctx.attacker;
                    let immune_type = !holder_corrosion && (has_type(a, ty!("Poison")) || has_type(a, ty!("Steel")));
                    let misty = ctx.input.field.terrain == ids::MISTYTERRAIN
                        && is_grounded(ctx.input, a, false, false) == Some(true)
                        && !is_semi_invulnerable(a);
                    let safeguard = has_side_condition(battle::side(ctx.input, ctx.att.0), ids::SAFEGUARD);
                    if !immune_type && !misty && !safeguard {
                        let am = active_mut(&mut inp, ctx.att.0, ctx.att.1).expect("the attacker is active");
                        am.status = ids::PSN;
                    }
                }
            }
            changed = Some(inp);
        }
    }
    Ok(changed)
}

/// After the TryHit event (and after accuracy, which reads the battle as the TryHit event left it): the move's own
/// TryHit (screens broken, Pollen Puff, Uproar) and TryPrimaryHit (Substitute). `changed` is the battle as the
/// TryHit event left it when a shield changed it. Returns the changed battle, if anything getDamage reads changed.
pub fn after_try_hit(ctx: &mut Ctx, changed: Option<Input>) -> Result<Option<Changed>, String> {
    let mut changed = changed;
    let id = ctx.mv.id;
    // ---- the move's own TryHit (spreadMoveHit) ----
    if id == ids::BRICKBREAK || id == ids::PSYCHICFANGS || id == ids::RAGINGBULL {
        let ts = battle::side(changed.as_ref().unwrap_or(ctx.input), ctx.tgt.0);
        let screens = [ids::REFLECT, ids::LIGHTSCREEN, ids::AURORAVEIL];
        if screens.iter().any(|&c| has_side_condition(ts, c)) && !plant(816) {
            let mut inp = changed.take().unwrap_or_else(|| crate::damage::input_of(ctx));
            side_mut(&mut inp, ctx.tgt.0).conditions.retain(|c| !screens.contains(&c.id));
            changed = Some(inp);
        }
    } else if id == ids::POLLENPUFF {
        if battle::same_side(ctx.att.0, ctx.tgt.0) {
            ctx.mv.base_power = 0;
            ctx.mv.infiltrates = true;
        }
    } else if id == ids::UPROAR {
        let cur = changed.as_ref().unwrap_or(ctx.input);
        if battle::actives(cur).any(|(_, _, m)| m.status == ids::SLP) {
            let mut inp = changed.take().unwrap_or_else(|| crate::damage::input_of(ctx));
            for s in 0..2 {
                for pos in 0..battle::side(&inp, s).active.len() {
                    if let Some(m) = active_mut(&mut inp, s, pos) {
                        if m.status == ids::SLP {
                            m.status = Sym::EMPTY;
                        }
                    }
                }
            }
            changed = Some(inp);
        }
    }
    // ---- TryPrimaryHit: Substitute's own getDamage ----
    let t = ctx.target;
    let sub = has_volatile(t, ids::SUBSTITUTE)
        && ctx.att != ctx.tgt
        && ctx.mv.flags & move_flags::BYPASSSUB == 0
        && !ctx.mv.infiltrates;
    if sub {
        if RECOIL_OR_DRAIN.binary_search(&id.0).is_ok() {
            return Err(CAUSE_SUB_RECOIL.to_string());
        }
        // Beat Up: no cause here (bug hunt round 2). Showdown's hit k reads ally k-1 whether or not a Substitute
        // takes it: Substitute's own getDamage is that hit, and no second getDamage follows for the target.
        if t.item == ids::AIRBALLOON {
            return Err(CAUSE_SUB_BALLOON.to_string());
        }
        if id == ids::FINALGAMBIT && !immune_to_move(ctx) {
            // its damage callback faints the user inside Substitute's own getDamage: the next one returns 0
            let mut inp = changed.take().unwrap_or_else(|| crate::damage::input_of(ctx));
            let am = active_mut(&mut inp, ctx.att.0, ctx.att.1).expect("the attacker is active");
            am.hp = Some(0);
            changed = Some(inp);
        }
    }
    Ok(changed.map(|input| Changed { input }))
}

/// Added at the U6-U8 merge (found by the full check's differential run, seed 900): whether the value depends on
/// the Substitute surviving its own hit. Substitute's onTryPrimaryHit runs getDamage once (a resist berry is not
/// eaten and Disguise does not act behind it: their `hitSub`), takes that damage from the Substitute's HP and
/// removes the Substitute when it reaches 0; the value's getDamage then reads the target without it. That changes
/// the value only when a reader of `hitSub` would act once the Substitute is gone: a resist berry or Chilan Berry
/// that would be eaten (U6) or Disguise up (U7). Called with `type_mod` set.
pub fn sub_break_matters(ctx: &Ctx) -> bool {
    let t = ctx.target;
    let sub = has_volatile(t, ids::SUBSTITUTE)
        && ctx.att != ctx.tgt
        && ctx.mv.flags & move_flags::BYPASSSUB == 0
        && !ctx.mv.infiltrates;
    if !sub {
        return false;
    }
    let mut gone = t.clone();
    gone.volatiles.retain(|v| v.id != ids::SUBSTITUTE);
    let c = Ctx {
        input: ctx.input,
        att: ctx.att,
        tgt: ctx.tgt,
        attacker: ctx.attacker,
        target: &gone,
        mv: ctx.mv.clone(),
        att_status: ctx.att_status,
        crit: ctx.crit,
        hit: ctx.hit,
        type_mod: ctx.type_mod,
    };
    super::items::berry_eaten(&c) || super::abilities::disguise_up(&c)
}

/// runImmunity for the move's type (damage.rs's rule), for Substitute's own getDamage.
fn immune_to_move(ctx: &Ctx) -> bool {
    crate::damage::immune_pub(ctx)
}

/// Fling's onPrepareHit: `if (source.ignoringItem(true)) return false;` the item's own TakeItem; `if (!item.fling)
/// return false;` then `move.basePower = item.fling.basePower` (berries 10, Mega Stones 80, from the data).
fn fling(ctx: &mut Ctx) {
    let a = ctx.attacker;
    // `ignoringItem(true)`: as ignoringItem, except that Klutz counts even for an item marked ignoreKlutz
    let klutz = opt_sym!("klutz").map_or(false, |k| has_ability(a, k));
    if battle::ignoring_item(ctx.input, a) || klutz {
        return;
    }
    if a.item.is_empty() || !takeable(a.item, a) {
        return;
    }
    if let Ok(i) = FLING.binary_search_by_key(&a.item.0, |f| f.0) {
        ctx.mv.base_power = FLING[i].1 as i64;
    }
}

// ---------------------------------------------------------------------------------------------------------
// 5. getDamage

/// getDamage's early returns: `if (move.ohko) return target.maxhp;` the damage callback; `move.damage === 'level'`.
pub fn fixed_damage(ctx: &Ctx) -> Result<Option<i64>, String> {
    let a = ctx.attacker;
    let t = ctx.target;
    let id = ctx.mv.id;
    if let Some(e) = ctx.mv.extra {
        if e.ohko > 0 {
            return track::exact_maxhp(t).map(|m| Some(m as i64)).ok_or_else(|| CAUSE_TARGET_HP.to_string());
        }
    }
    if id == ids::SUPERFANG {
        let (h, _) = exact_hp(t, CAUSE_TARGET_HP)?;
        let half = h as f64 / 2.0;
        let v = if plant(811) { half.ceil() } else { half.floor() } as i64;
        return Ok(Some(v.max(1)));
    }
    if id == ids::ENDEAVOR {
        let (th, _) = exact_hp(t, CAUSE_TARGET_HP)?;
        let (ah, _) = exact_hp(a, CAUSE_ATTACKER_HP)?;
        return Ok(Some(th - ah));
    }
    if id == ids::FINALGAMBIT {
        return track::exact_hp(a).map(|h| Some(h as i64)).ok_or_else(|| CAUSE_ATTACKER_HP.to_string());
    }
    if id == ids::COUNTER || id == ids::MIRRORCOAT {
        if has_volatile(a, id) {
            return Err(CAUSE_COUNTER.to_string());
        }
        return Ok(Some(0));
    }
    if id == ids::METALBURST || id == ids::COMEUPPANCE {
        // pokemon.getLastDamagedBy(true): the last entry with a numeric damage value from the other side
        let own = side_sym(ctx.att.0);
        let last = a.attacked_by.iter().filter(|x| x.hit && x.side != own).last();
        let Some(x) = last else {
            return Ok(Some(0));
        };
        let d = x.damage.ok_or_else(|| CAUSE_DAMAGE_TAKEN.to_string())? as i64;
        if d % 2 != 0 {
            return Err(CAUSE_HALF_DAMAGE.to_string());
        }
        let v = d * 3 / 2;
        return Ok(Some(if v == 0 { 1 } else { v }));
    }
    if ctx.mv.extra.map_or(false, |e| e.level_damage) {
        let who = if plant(810) { t } else { a };
        return Ok(Some(who.level as i64));
    }
    Ok(None)
}

/// The base power after the base-power callback.
pub enum BasePower {
    /// a number (getDamage then raises it to at least 1, flooring it)
    Value(i64),
    /// 0: getDamage returns undefined (no damage)
    Zero,
    /// false: getDamage returns false (Spit Up without Stockpile)
    False,
}

fn pct_bp(full: f64, h: i64, mx: i64) -> i64 {
    // Math.floor(Math.floor((full * (100 * Math.floor(hp * 4096 / maxHP)) + 2048 - 1) / 4096) / 100) || 1
    let r = ((h * 4096) as f64 / mx as f64).floor();
    let x = ((full * (100.0 * r) + 2047.0) / 4096.0).floor();
    let v = (x / 100.0).floor() as i64;
    if v == 0 {
        1
    } else {
        v
    }
}

/// The base-power callback of a move whose power comes from its user's HP.
fn attacker_hp_power(id: Sym, base: i64, h: i64, mx: i64) -> f64 {
    if id != ids::FLAIL && id != ids::REVERSAL {
        let v = base as f64 * h as f64 / mx as f64;
        return if plant(827) { v.ceil() } else { v };
    }
    let ratio = (((h * if plant(804) { 64 } else { 48 }) as f64 / mx as f64).floor() as i64).max(1);
    (if ratio < 2 {
        200
    } else if ratio < 5 {
        150
    } else if ratio < 10 {
        100
    } else if ratio < 17 {
        80
    } else if ratio < 33 {
        40
    } else {
        20
    }) as f64
}

/// Whether such a move has the same base power at both HPs (`base_power`'s own rounding).
pub fn same_hp_power((id, base): (Sym, i64), a: (Option<i32>, Option<i32>), b: (Option<i32>, Option<i32>)) -> bool {
    let of = |hp| match hp {
        (Some(h), Some(mx)) if h > 0 => Some(whole_power(attacker_hp_power(id, base, h as i64, mx as i64))),
        _ => None,
    };
    of(a).is_some() && of(a) == of(b)
}

/// A callback's power as getDamage takes it.
fn whole_power(bp: f64) -> i64 {
    (bp.floor() as i64).max(1)
}

/// `move.basePower`, or the base-power callback's result.
pub fn base_power(ctx: &Ctx) -> Result<BasePower, String> {
    let a = ctx.attacker;
    let t = ctx.target;
    let id = ctx.mv.id;
    let base = ctx.mv.base_power as f64;
    let bp: f64 = if id == ids::ACROBATICS {
        // `!pokemon.item`: the item as getDamage sees it (a Normal Gem used in TryPrimaryHit is gone: U6's
        // `items::attacker_item`, joined at the U6-U8 merge)
        if super::items::attacker_item(ctx)?.is_empty() || plant(825) { base * 2.0 } else { base }
    } else if id == ids::ASSURANCE {
        if t.hurt_this_turn { base * 2.0 } else { base }
    } else if id == ids::AVALANCHE {
        let ts = side_sym(ctx.tgt.0);
        let ti = team_index(ctx.input, ctx.tgt.0, ctx.tgt.1).ok_or_else(|| "the target's slot is empty".to_string())?;
        let mut hit = false;
        for x in a.attacked_by.iter().filter(|x| x.side == ts && x.index == ti && x.this_turn) {
            match x.damage {
                Some(d) if d > 0 => hit = true,
                Some(_) => {}
                None if x.hit => return Err(CAUSE_DAMAGE_TAKEN.to_string()),
                None => {}
            }
        }
        if hit { base * 2.0 } else { base }
    } else if id == ids::BEATUP {
        beat_up(ctx)? as f64
    } else if id == ids::CRUSHGRIP {
        let (h, mx) = exact_hp(t, CAUSE_TARGET_HP)?;
        pct_bp(120.0, h, mx) as f64
    } else if id == ids::HARDPRESS {
        let (h, mx) = exact_hp(t, CAUSE_TARGET_HP)?;
        pct_bp(100.0, h, mx) as f64
    } else if [ids::DRAGONENERGY, ids::ERUPTION, ids::WATERSPOUT, ids::FLAIL, ids::REVERSAL].contains(&id) {
        let (Some(h), Some(mx)) = track::hp_for_power(a, id, ctx.mv.base_power) else { return Err(CAUSE_ATTACKER_HP.to_string()) };
        attacker_hp_power(id, ctx.mv.base_power, h as i64, mx as i64)
    } else if id == ids::GRASSKNOT || id == ids::LOWKICK {
        let w = if plant(805) { weight(ctx, ctx.tgt, t) / 10 } else { weight(ctx, ctx.tgt, t) };
        (if w >= 2000 {
            120
        } else if w >= 1000 {
            100
        } else if w >= 500 {
            80
        } else if w >= 250 {
            60
        } else if w >= 100 {
            40
        } else {
            20
        }) as f64
    } else if id == ids::GYROBALL {
        // U9: Math.floor(25 * target.getStat('spe') / pokemon.getStat('spe')) + 1; 1 if not finite; at most 150
        let (ps, ts) = crate::speed::damage_speeds(ctx)?;
        if ps == 0 { 1.0 } else { ((25 * ts) as f64 / ps as f64).floor().min(149.0) + 1.0 }
    } else if id == ids::ELECTROBALL {
        // U9: ratio = Math.floor(pokemon.getStat('spe') / target.getStat('spe')) (0 if not finite);
        // [40, 60, 80, 120, 150][Math.min(ratio, 4)]
        let (ps, ts) = crate::speed::damage_speeds(ctx)?;
        let ratio = if ts == 0 { 0 } else { (ps / ts).min(4) };
        [40.0, 60.0, 80.0, 120.0, 150.0][ratio as usize]
    } else if id == ids::HEATCRASH || id == ids::HEAVYSLAM {
        let tw = weight(ctx, ctx.tgt, t);
        let pw = weight(ctx, ctx.att, a);
        (if pw >= tw * 5 {
            120
        } else if pw >= tw * 4 {
            100
        } else if pw >= tw * 3 {
            80
        } else if pw >= tw * 2 {
            60
        } else {
            40
        }) as f64
    } else if id == ids::HEX || id == ids::INFERNALPARADE {
        let comatose = opt_sym!("comatose").map_or(false, |c| has_ability(t, c));
        if (!t.status.is_empty() || comatose) && !plant(815) { base * 2.0 } else { base }
    } else if id == ids::LASTRESPECTS {
        (50 + 50 * battle::side(ctx.input, ctx.att.0).total_fainted) as f64
    } else if id == ids::PAYBACK {
        if t.newly_switched {
            base
        } else {
            match t.will_move {
                Some(1) => base,
                Some(_) => base * 2.0,
                None => return Err(CAUSE_WILL_MOVE.to_string()),
            }
        }
    } else if id == ids::POWERTRIP || id == ids::STOREDPOWER {
        let b = &a.boosts;
        let all = [b.atk, b.def, b.spa, b.spd, b.spe, b.accuracy, b.evasion];
        let pos: i32 = if plant(826) {
            all.iter().filter(|&&x| x > 0).count() as i32
        } else {
            all.iter().filter(|&&x| x > 0).sum()
        };
        base + 20.0 * pos as f64
    } else if id == ids::RAGEFIST {
        (350.min(50 + 50 * a.times_attacked)) as f64
    } else if id == ids::RISINGVOLTAGE {
        if ctx.input.field.terrain == ids::ELECTRICTERRAIN && target_grounded(ctx) { base * 2.0 } else { base }
    } else if id == ids::ROUND {
        // `move.sourceEffect === 'round'`: only when Showdown moved this Round up behind another one this turn
        let others = battle::actives(ctx.input)
            .any(|(s, p, m)| (s, p) != ctx.att && m.moves.contains(&ids::ROUND));
        if others {
            return Err(CAUSE_ROUND.to_string());
        }
        base
    } else if id == ids::SPITUP {
        match battle::volatile(a, ids::STOCKPILE).and_then(|v| v.layers) {
            Some(l) if l > 0 => (l * 100) as f64,
            _ => return Ok(BasePower::False),
        }
    } else if id == ids::STOMPINGTANTRUM || id == ids::TEMPERFLARE {
        if a.move_last_turn_result == Some(0) { base * 2.0 } else { base }
    } else if id == ids::TRIPLEAXEL {
        (20 * if plant(803) { 1 } else { ctx.hit }) as f64
    } else if id == ids::WATERSHURIKEN {
        let ash = is(a.species_id, opt_sym!("greninjaash")) && has_ability(a, ids::BATTLEBOND) && !a.transformed;
        if ash { base + 5.0 } else { base }
    } else {
        base
    };
    if bp == 0.0 {
        return Ok(BasePower::Zero);
    }
    Ok(BasePower::Value(whole_power(bp)))
}

/// Beat Up: `move.allies = pokemon.side.pokemon.filter(ally => ally === pokemon || !ally.fainted && !ally.status)`
/// (side.pokemon: the active positions first, then the bench in an order the input does not keep), then each hit
/// takes the next ally: 5 + floor(base Attack / 10) of its set's species.
fn beat_up(ctx: &Ctx) -> Result<i64, String> {
    let input = ctx.input;
    let (s, _) = ctx.att;
    let sd = battle::side(input, s);
    let user = team_index(input, s, ctx.att.1);
    let eligible = |k: usize| -> bool {
        let m = &sd.mons[k];
        Some(k as i32) == user || (!m.fainted && m.status.is_empty())
    };
    let bp_of = |k: usize| -> Result<i64, String> {
        let (atk, _) = species(sd.mons[k].sheet_species)
            .ok_or_else(|| "Beat Up: an ally's species is not in the pinned data".to_string())?;
        Ok(5 + (atk / 10) as i64)
    };
    let mut front: Vec<usize> = Vec::new();
    let in_front: Vec<usize> = sd.active.iter().filter_map(|x| x.map(|i| i as usize)).collect();
    for x in sd.active.iter() {
        if let Some(k) = *x {
            if eligible(k as usize) {
                front.push(k as usize);
            }
        }
    }
    let bench: Vec<usize> = (0..sd.mons.len()).filter(|k| !in_front.contains(k) && eligible(*k)).collect();
    let k = ctx.hit.max(1) as usize - 1;
    if k < front.len() {
        return bp_of(front[k]);
    }
    if k >= front.len() + bench.len() {
        return Err(CAUSE_BEAT_UP_HITS.to_string());
    }
    let first = bp_of(bench[0])?;
    for &b in &bench[1..] {
        if bp_of(b)? != first {
            return Err(CAUSE_BEAT_UP_ORDER.to_string());
        }
    }
    Ok(first)
}

/// The move's own singleEvent Effectiveness, per defending type: Flying Press adds the Flying matchup; Freeze-Dry
/// is super effective on Water.
pub fn effectiveness_single(ctx: &Ctx, t: Sym, type_mod: i64) -> i64 {
    let id = ctx.mv.id;
    if id == ids::FLYINGPRESS && !plant(817) {
        let fly = type_idx!("Flying") as usize;
        let add = match dex::type_index(t) {
            Some(d) => match dex::DAMAGE_TAKEN[d][fly] {
                1 => 1,
                2 => -1,
                _ => 0,
            },
            None => 0,
        };
        return type_mod + add;
    }
    if id == ids::FREEZEDRY && t == ty!("Water") && !plant(818) {
        return 1;
    }
    type_mod
}

/// One ported move handler on a numeric event.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum M {
    /// the move's own onBasePower
    OwnBasePower,
    /// a volatile on the target: onSourceBasePower (Bounce), onSourceModifyDamage (Dig, Dive, Fly, Glaive Rush,
    /// Minimize)
    Bounce,
    Dig,
    Dive,
    Fly,
    GlaiveRush,
    Minimize,
}

const OWN_BASE_POWER: [Sym; 10] = [
    ids::BARBBARRAGE, ids::VENOSHOCK, ids::EXPANDINGFORCE, ids::MISTYEXPLOSION, ids::FACADE, ids::GRAVAPPLE,
    ids::KNOCKOFF, ids::LASHOUT, ids::SOLARBEAM, ids::SOLARBLADE,
];

/// The move handlers present for an event (their sort keys: the move's own handler is held by the attacker, the
/// move effect's subOrder 0; a volatile's by its holder, subOrder 2; no Order or Priority is set on any of them).
pub fn listeners(ctx: &Ctx, ev: Ev, out: &mut Vec<(Key, H)>) -> Result<(), String> {
    let t = ctx.target;
    let push = |out: &mut Vec<(Key, H)>, k: Key, m: M| out.push((k, H::Move(m)));
    match ev {
        Ev::BasePower => {
            if ctx.mv.id == ids::FICKLEBEAM {
                return Err(CAUSE_FICKLE_BEAM.to_string());
            }
            if OWN_BASE_POWER.contains(&ctx.mv.id) {
                push(out, Key::new(0, true, 0), M::OwnBasePower);
            }
            if has_volatile(t, ids::BOUNCE) {
                push(out, Key::new(0, true, SUB_VOLATILE), M::Bounce);
            }
        }
        Ev::ModifyDamage => {
            let k = Key::new(0, true, SUB_VOLATILE);
            if has_volatile(t, ids::DIG) {
                push(out, k, M::Dig);
            }
            if has_volatile(t, ids::DIVE) {
                push(out, k, M::Dive);
            }
            if has_volatile(t, ids::FLY) {
                push(out, k, M::Fly);
            }
            if has_volatile(t, ids::GLAIVERUSH) && !plant(821) {
                push(out, k, M::GlaiveRush);
            }
            if has_volatile(t, ids::MINIMIZE) {
                push(out, k, M::Minimize);
            }
        }
        _ => {}
    }
    Ok(())
}

fn gust_or_twister(ctx: &Ctx) -> bool {
    is(ctx.mv.id, opt_sym!("gust")) || is(ctx.mv.id, opt_sym!("twister"))
}

pub fn apply(ctx: &Ctx, _ev: Ev, m: &M, _relay: i64, chain: &mut Chain) -> Ret {
    let a = ctx.attacker;
    let t = ctx.target;
    match m {
        M::OwnBasePower => {
            let id = ctx.mv.id;
            if id == ids::BARBBARRAGE || id == ids::VENOSHOCK {
                if t.status == ids::PSN || t.status == ids::TOX {
                    chain.chain_f(2.0, 1.0);
                }
            } else if id == ids::EXPANDINGFORCE {
                if ctx.input.field.terrain == ids::PSYCHICTERRAIN && attacker_grounded(ctx) {
                    chain.chain_f(1.5, 1.0);
                }
            } else if id == ids::MISTYEXPLOSION {
                if ctx.input.field.terrain == ids::MISTYTERRAIN && attacker_grounded(ctx) {
                    chain.chain_f(1.5, 1.0);
                }
            } else if id == ids::FACADE {
                if !ctx.att_status.is_empty() && ctx.att_status != ids::SLP && !plant(814) {
                    chain.chain_f(2.0, 1.0);
                }
            } else if id == ids::GRAVAPPLE {
                if has_pseudo_weather(ctx.input, ids::GRAVITY) {
                    chain.chain_f(1.5, 1.0);
                }
            } else if id == ids::KNOCKOFF {
                // `const item = target.getItem(); if (!this.singleEvent('TakeItem', item, ...)) return; if (item.id)`
                if !t.item.is_empty() && takeable(t.item, t) {
                    chain.chain_f(1.5, 1.0);
                }
            } else if id == ids::LASHOUT {
                if a.stats_lowered_this_turn {
                    chain.chain_f(2.0, 1.0);
                }
            } else if id == ids::SOLARBEAM || id == ids::SOLARBLADE {
                let w = battle::mon_effective_weather(ctx.input, a, Some(a));
                let weak = [ids::RAINDANCE, ids::PRIMORDIALSEA, ids::SANDSTORM, ids::SNOWSCAPE].contains(&w) || is(w, opt_sym!("hail"));
                if weak {
                    chain.chain_f(0.5, 1.0);
                }
            }
            Ret::Same
        }
        M::Bounce | M::Fly => {
            if gust_or_twister(ctx) {
                chain.chain_f(2.0, 1.0);
            }
            Ret::Same
        }
        M::Dig => {
            if ctx.mv.id == ids::EARTHQUAKE || is(ctx.mv.id, opt_sym!("magnitude")) {
                chain.chain_f(2.0, 1.0);
            }
            Ret::Same
        }
        M::Dive => {
            if ctx.mv.id == ids::SURF || is(ctx.mv.id, opt_sym!("whirlpool")) {
                chain.chain_f(2.0, 1.0);
            }
            Ret::Same
        }
        M::GlaiveRush => {
            chain.chain_f(2.0, 1.0);
            Ret::Same
        }
        M::Minimize => {
            if ctx.mv.flags & move_flags::MINIMIZE != 0 {
                chain.chain_f(2.0, 1.0);
            }
            Ret::Same
        }
    }
}

// ---------------------------------------------------------------------------------------------------------
// 6. Battle.spreadDamage

/// The Damage event's move handlers (runEvent('Damage', target, source, move, damage)): whether Endure's volatile keeps
/// the target at 1 HP (`effect.effectType === 'Move' && damage >= target.hp` -> `target.hp - 1`).
pub fn damage_event(ctx: &Ctx) -> bool {
    has_volatile(ctx.target, ids::ENDURE) && !plant(819)
}
