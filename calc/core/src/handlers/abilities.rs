//! Ported ability handlers (unit U7). One registry entry per ported handler-table row; every handler is ported
//! from the pinned Showdown commit (24c80eefdadc02bbcac1d3a3e69c9f89dad244f7), data/abilities.ts with the
//! Champions mod's changes (data/mods/champions/abilities.ts), and named in its registry entry.
//!
//! Ported early, in U5: the two HitProtect handlers (Unseen Fist, Piercing Drill). The U5 development run (seed
//! 502) found that a protection condition's TryHit (Quick Guard, Wide Guard; ported in U5) asks
//! Battle.checkMoveBypassesProtect, whose HitProtect event these two answer: a contact move gets through and the
//! Champions modifyDamage multiplies its damage by 0.25 (conditions::bypass_protect).
//!
//! Where each handler runs (Showdown's order, sim/battle.ts runEvent / findEventHandlers):
//!   - the move's preparation before damage (the reference's prepareMove, candidate A's): ModifyType
//!     (`modify_type`: Aerilate, Pixilate, Refrigerate, Dragonize, Liquid Voice), ModifyMove (`modify_move`:
//!     Mold Breaker, Infiltrator, Keen Eye, Illuminate, Long Reach, Scrappy, Sheer Force, Stalwart, Stance
//!     Change, and the ones that change no value: Skill Link, Stench, Battle Bond), PrepareHit (`prepare_hit`:
//!     Protean, Libero, Parental Bond), TryHit (`try_hit`: Flash Fire makes the move always hit; the absorbing
//!     abilities heal or raise a stat; Magic Bounce; the ones that only block the move);
//!   - numeric events through handlers/mod.rs (`listeners` / `apply`, events.rs order): BasePower, ModifyAtk,
//!     ModifySpA, ModifyDef, ModifyDamage, ModifyAccuracy, Effectiveness (Disguise);
//!   - in the formula (damage.rs): the CriticalHit event (`critical_hit`: Battle Armor, Shell Armor, Disguise),
//!     ModifyBoost (`modify_boost`: Unaware), the Accuracy event (`accuracy_event`: No Guard), ModifySTAB
//!     (`modify_stab`: Adaptability), WeatherModifyDamage (`mega_sol_weather`: Mega Sol), the Parental Bond
//!     second hit's 0.25x (modifyDamage), Scrappy in runImmunity (`ignores_immunity`);
//!   - already in battle.rs / damage.rs since U4-U5 and registered here: Levitate and Eelevate (isGrounded,
//!     runImmunity), Cloud Nine (suppressingWeather), Klutz (ignoringItem), Guts in the burn step (modifyDamage),
//!     Mega Sol in Pokemon.effectiveWeather;
//!   - outside the values the calculator reports, ported for the units that compute them: the Damage event of a
//!     move's hit (`damage_event`: Disguise, Sturdy; Heatproof's acts on burn damage only) for the values after
//!     Showdown's damage step (3.2c, U8); ModifyWeight (`modify_weight`: Heavy Metal, Light Metal) for the
//!     weight-based moves (U8); Slow Start's ModifySpe (`slow_start_active`) for speed (U9); Merciless and Super
//!     Luck change only the chance of a critical hit (the facts give the values without and with one).
//!
//! Ability suppression (Battle.runEvent): a handler does not run while its holder ignores its ability (Gastro
//! Acid, a transformed holder of a `notransform` ability; battle::has_ability), nor, for a `breakable` ability,
//! while the move ignores abilities (Mold Breaker's ModifyMove) and the holder is not the attacker
//! (Battle.suppressingAbility). Handlers of other Pokémon (onAlly / onAny) come from the Pokémon on the field
//! that have HP (Side.allies); the event target's own handlers and the source's onSource handlers always run.
//!
//! Rows of this kind not ported here: the ones whose every event is about speed or action order only (Chlorophyll,
//! Gale Wings, Prankster, Quick Draw, Quick Feet, Sand Rush, Slush Rush, Stall, Surge Surfer, Swift Swim,
//! Unburden) go with the speed unit (U9), as U5 left paralysis, Tailwind and Trick Room; Berserk, Gluttony,
//! Magic Guard, Poison Heal, Rock Head and Damp are reviewed as not affecting (calc/data/handler-status.json):
//! their only listed handler acts on damage that is not a move's.

use super::{Ev, Ported, H};
use crate::arith::{modify_f, trunc_f, Chain};
use crate::battle::{self, has_type, has_volatile, types_of};
use crate::damage::{Ctx, StatId};
use crate::dex::{self, ability_flags, move_flags, move_traits, PHYSICAL, STATUS};
use crate::events::{Key, Ret, SUB_ABILITY, SUB_VOLATILE};
use crate::input::{self, ids, Mon, Sym};
use crate::planted::on as plant;

const AB: &str = "data/abilities.ts";
const CH: &str = "data/mods/champions/abilities.ts";

/// The reads every ability handler makes to know whether its holder's ability runs (has_ability, suppression).
macro_rules! reads {
    ($($x:expr),* $(,)?) => {
        &["mon.ability", "mon.volatiles:gastroacid", "mon.transformed", "mon.hp", "mon.hpPercent", $($x),*]
    };
}

pub static PORTED: &[Ported] = &[
    Ported { kind: "ability", id: "unseenfist", events: &["onHitProtect"], file: CH,
        handler: "Abilities.unseenfist.onHitProtect (Champions; the base onModifyMove is removed there)",
        reads: &["mon.ability", "mon.volatiles:gastroacid", "mon.transformed"] },
    Ported { kind: "ability", id: "piercingdrill", events: &["onHitProtect"], file: AB,
        handler: "Abilities.piercingdrill.onHitProtect (inherited by the Champions mod)",
        reads: &["mon.ability", "mon.volatiles:gastroacid", "mon.transformed"] },
    // ---- U7: base power ----
    Ported { kind: "ability", id: "aerilate", events: &["onBasePower", "onModifyType"], file: AB,
        handler: "Abilities.aerilate.onModifyType, onBasePower (typeChangerBoosted, 4915/4096)", reads: reads!() },
    Ported { kind: "ability", id: "pixilate", events: &["onBasePower", "onModifyType"], file: AB,
        handler: "Abilities.pixilate.onModifyType, onBasePower (typeChangerBoosted, 4915/4096)", reads: reads!() },
    Ported { kind: "ability", id: "refrigerate", events: &["onBasePower", "onModifyType"], file: AB,
        handler: "Abilities.refrigerate.onModifyType, onBasePower (typeChangerBoosted, 4915/4096)", reads: reads!() },
    Ported { kind: "ability", id: "dragonize", events: &["onBasePower", "onModifyType"], file: CH,
        handler: "Abilities.dragonize.onModifyType, onBasePower (made standard by the Champions mod)", reads: reads!() },
    Ported { kind: "ability", id: "analytic", events: &["onBasePower"], file: AB,
        handler: "Abilities.analytic.onBasePower (battle.queue.willMove of every other Pokemon on the field)",
        reads: reads!("mon.willMove", "mon.fainted") },
    Ported { kind: "ability", id: "ironfist", events: &["onBasePower"], file: AB,
        handler: "Abilities.ironfist.onBasePower", reads: reads!() },
    Ported { kind: "ability", id: "megalauncher", events: &["onBasePower"], file: AB,
        handler: "Abilities.megalauncher.onBasePower", reads: reads!() },
    Ported { kind: "ability", id: "punkrock", events: &["onBasePower", "onSourceModifyDamage"], file: AB,
        handler: "Abilities.punkrock.onBasePower, onSourceModifyDamage", reads: reads!() },
    Ported { kind: "ability", id: "reckless", events: &["onBasePower"], file: AB,
        handler: "Abilities.reckless.onBasePower (move.recoil, move.hasCrashDamage)", reads: reads!() },
    Ported { kind: "ability", id: "rivalry", events: &["onBasePower"], file: AB,
        handler: "Abilities.rivalry.onBasePower", reads: reads!("mon.gender") },
    Ported { kind: "ability", id: "sandforce", events: &["onBasePower"], file: AB,
        handler: "Abilities.sandforce.onBasePower (field.isWeather)", reads: reads!("field.weather") },
    Ported { kind: "ability", id: "sharpness", events: &["onBasePower"], file: AB,
        handler: "Abilities.sharpness.onBasePower", reads: reads!() },
    Ported { kind: "ability", id: "sheerforce", events: &["onBasePower", "onModifyMove"], file: AB,
        handler: "Abilities.sheerforce.onModifyMove (hasSheerForce), onBasePower", reads: reads!() },
    Ported { kind: "ability", id: "strongjaw", events: &["onBasePower"], file: AB,
        handler: "Abilities.strongjaw.onBasePower", reads: reads!() },
    Ported { kind: "ability", id: "supremeoverlord", events: &["onBasePower"], file: AB,
        handler: "Abilities.supremeoverlord.onBasePower (effectState.fallen)", reads: reads!("mon.fallen") },
    Ported { kind: "ability", id: "technician", events: &["onBasePower"], file: AB,
        handler: "Abilities.technician.onBasePower (the base power after the event's modifier so far)", reads: reads!() },
    Ported { kind: "ability", id: "toughclaws", events: &["onBasePower"], file: AB,
        handler: "Abilities.toughclaws.onBasePower", reads: reads!() },
    Ported { kind: "ability", id: "toxicboost", events: &["onBasePower"], file: CH,
        handler: "Abilities.toxicboost.onBasePower (Champions: physical moves 2x while poisoned)", reads: reads!("mon.status") },
    Ported { kind: "ability", id: "steelyspirit", events: &["onAllyBasePower"], file: AB,
        handler: "Abilities.steelyspirit.onAllyBasePower", reads: reads!() },
    Ported { kind: "ability", id: "fairyaura", events: &["onAnyBasePower"], file: AB,
        handler: "Abilities.fairyaura.onAnyBasePower (move.auraBooster: one booster per move)", reads: reads!() },
    Ported { kind: "ability", id: "dryskin", events: &["onSourceBasePower", "onTryHit"], file: AB,
        handler: "Abilities.dryskin.onSourceBasePower; onTryHit (heals 1/4; the values are the move's, as the reference ignores TryHit's result)",
        reads: reads!("mon.maxhp") },
    // ---- U7: attack and defense stats ----
    Ported { kind: "ability", id: "blaze", events: &["onModifyAtk", "onModifySpA"], file: AB,
        handler: "Abilities.blaze.onModifyAtk, onModifySpA (hp <= maxhp / 3)", reads: reads!("mon.maxhp") },
    Ported { kind: "ability", id: "overgrow", events: &["onModifyAtk", "onModifySpA"], file: AB,
        handler: "Abilities.overgrow.onModifyAtk, onModifySpA (hp <= maxhp / 3)", reads: reads!("mon.maxhp") },
    Ported { kind: "ability", id: "torrent", events: &["onModifyAtk", "onModifySpA"], file: AB,
        handler: "Abilities.torrent.onModifyAtk, onModifySpA (hp <= maxhp / 3)", reads: reads!("mon.maxhp") },
    Ported { kind: "ability", id: "swarm", events: &["onModifyAtk", "onModifySpA"], file: AB,
        handler: "Abilities.swarm.onModifyAtk, onModifySpA (hp <= maxhp / 3)", reads: reads!("mon.maxhp") },
    Ported { kind: "ability", id: "dragonsmaw", events: &["onModifyAtk", "onModifySpA"], file: AB,
        handler: "Abilities.dragonsmaw.onModifyAtk, onModifySpA", reads: reads!() },
    Ported { kind: "ability", id: "firemane", events: &["onModifyAtk", "onModifySpA"], file: CH,
        handler: "Abilities.firemane.onModifyAtk, onModifySpA (made standard by the Champions mod)", reads: reads!() },
    Ported { kind: "ability", id: "transistor", events: &["onModifyAtk", "onModifySpA"], file: AB,
        handler: "Abilities.transistor.onModifyAtk, onModifySpA", reads: reads!() },
    Ported { kind: "ability", id: "stakeout", events: &["onModifyAtk", "onModifySpA"], file: AB,
        handler: "Abilities.stakeout.onModifyAtk, onModifySpA (defender.activeTurns)", reads: reads!("mon.activeTurns") },
    Ported { kind: "ability", id: "flashfire", events: &["condition.onModifyAtk", "condition.onModifySpA", "onTryHit"], file: CH,
        handler: "Abilities.flashfire.onTryHit (move.accuracy = true, the volatile), condition.onModifyAtk, condition.onModifySpA (Champions)",
        reads: reads!("mon.volatiles:flashfire") },
    Ported { kind: "ability", id: "guts", events: &["code:modifyDamage", "onModifyAtk"], file: AB,
        handler: "Abilities.guts.onModifyAtk; modifyDamage's burn step (data/mods/champions/scripts.ts, conditions::burn)",
        reads: reads!("mon.status") },
    Ported { kind: "ability", id: "hugepower", events: &["onModifyAtk"], file: AB,
        handler: "Abilities.hugepower.onModifyAtk", reads: reads!() },
    Ported { kind: "ability", id: "purepower", events: &["onModifyAtk"], file: AB,
        handler: "Abilities.purepower.onModifyAtk", reads: reads!() },
    Ported { kind: "ability", id: "hustle", events: &["onModifyAtk", "onSourceModifyAccuracy"], file: AB,
        handler: "Abilities.hustle.onModifyAtk (this.modify(atk, 1.5)), onSourceModifyAccuracy", reads: reads!() },
    Ported { kind: "ability", id: "minus", events: &["onModifySpA"], file: AB,
        handler: "Abilities.minus.onModifySpA (an ally with Plus or Minus)", reads: reads!() },
    Ported { kind: "ability", id: "plus", events: &["onModifySpA"], file: AB,
        handler: "Abilities.plus.onModifySpA (an ally with Plus or Minus)", reads: reads!() },
    Ported { kind: "ability", id: "solarpower", events: &["onModifySpA"], file: AB,
        handler: "Abilities.solarpower.onModifySpA (pokemon.effectiveWeather)", reads: reads!("field.weather") },
    Ported { kind: "ability", id: "slowstart", events: &["onModifyAtk", "onModifySpe"], file: AB,
        handler: "Abilities.slowstart.onModifyAtk; onModifySpe (slow_start_active, for the speed unit U9) (effectState.counter)",
        reads: reads!("mon.abilityCounter") },
    Ported { kind: "ability", id: "waterbubble", events: &["onModifyAtk", "onModifySpA", "onSourceModifyAtk", "onSourceModifySpA"], file: AB,
        handler: "Abilities.waterbubble.onModifyAtk, onModifySpA, onSourceModifyAtk, onSourceModifySpA", reads: reads!() },
    Ported { kind: "ability", id: "heatproof", events: &["onDamage", "onSourceModifyAtk", "onSourceModifySpA"], file: AB,
        handler: "Abilities.heatproof.onSourceModifyAtk, onSourceModifySpA; onDamage (burn damage only: damage_event)", reads: reads!() },
    Ported { kind: "ability", id: "purifyingsalt", events: &["onSourceModifyAtk", "onSourceModifySpA"], file: AB,
        handler: "Abilities.purifyingsalt.onSourceModifyAtk, onSourceModifySpA", reads: reads!() },
    Ported { kind: "ability", id: "thickfat", events: &["onSourceModifyAtk", "onSourceModifySpA"], file: AB,
        handler: "Abilities.thickfat.onSourceModifyAtk, onSourceModifySpA", reads: reads!() },
    Ported { kind: "ability", id: "furcoat", events: &["onModifyDef"], file: AB,
        handler: "Abilities.furcoat.onModifyDef", reads: reads!() },
    Ported { kind: "ability", id: "grasspelt", events: &["onModifyDef"], file: AB,
        handler: "Abilities.grasspelt.onModifyDef (field.isTerrain)", reads: reads!("field.terrain") },
    Ported { kind: "ability", id: "marvelscale", events: &["onModifyDef"], file: AB,
        handler: "Abilities.marvelscale.onModifyDef", reads: reads!("mon.status") },
    // ---- U7: final damage ----
    Ported { kind: "ability", id: "sniper", events: &["onModifyDamage"], file: AB,
        handler: "Abilities.sniper.onModifyDamage (moveHit.crit)", reads: reads!() },
    Ported { kind: "ability", id: "friendguard", events: &["onAnyModifyDamage"], file: AB,
        handler: "Abilities.friendguard.onAnyModifyDamage", reads: reads!() },
    Ported { kind: "ability", id: "auraguard", events: &["onSourceModifyDamage"], file: CH,
        handler: "Abilities.auraguard.onSourceModifyDamage (made standard by the Champions mod)", reads: reads!() },
    Ported { kind: "ability", id: "filter", events: &["onSourceModifyDamage"], file: AB,
        handler: "Abilities.filter.onSourceModifyDamage (moveHit.typeMod > 0)", reads: reads!("mon.types") },
    Ported { kind: "ability", id: "solidrock", events: &["onSourceModifyDamage"], file: AB,
        handler: "Abilities.solidrock.onSourceModifyDamage (moveHit.typeMod > 0)", reads: reads!("mon.types") },
    Ported { kind: "ability", id: "fluffy", events: &["onSourceModifyDamage"], file: AB,
        handler: "Abilities.fluffy.onSourceModifyDamage", reads: reads!() },
    Ported { kind: "ability", id: "multiscale", events: &["onSourceModifyDamage"], file: AB,
        handler: "Abilities.multiscale.onSourceModifyDamage (target.hp >= target.maxhp)", reads: reads!("mon.maxhp") },
    Ported { kind: "ability", id: "ripen", events: &["onEatItem", "onSourceModifyDamage", "onTryEatItem"], file: AB,
        handler: "Abilities.ripen.onSourceModifyDamage (abilityState.berryWeaken, set by its onEatItem when a resist berry or \
                  Chilan Berry is eaten in this hit; onTryEatItem only adds a message) (onEatItem / onTryEatItem at the U6-U8 merge)",
        reads: reads!("mon.berryWeaken", "mon.item") },
    // ---- U7: accuracy ----
    Ported { kind: "ability", id: "compoundeyes", events: &["onSourceModifyAccuracy"], file: AB,
        handler: "Abilities.compoundeyes.onSourceModifyAccuracy", reads: reads!() },
    Ported { kind: "ability", id: "sandveil", events: &["onModifyAccuracy"], file: AB,
        handler: "Abilities.sandveil.onModifyAccuracy (field.isWeather)", reads: reads!("field.weather") },
    Ported { kind: "ability", id: "snowcloak", events: &["onModifyAccuracy"], file: AB,
        handler: "Abilities.snowcloak.onModifyAccuracy (field.isWeather)", reads: reads!("field.weather") },
    Ported { kind: "ability", id: "tangledfeet", events: &["onModifyAccuracy"], file: AB,
        handler: "Abilities.tangledfeet.onModifyAccuracy", reads: reads!("mon.volatiles:confusion") },
    Ported { kind: "ability", id: "noguard", events: &["onAnyAccuracy"], file: AB,
        handler: "Abilities.noguard.onAnyAccuracy (hitStepAccuracy's Accuracy event)", reads: reads!() },
    Ported { kind: "ability", id: "unaware", events: &["onAnyModifyBoost"], file: AB,
        handler: "Abilities.unaware.onAnyModifyBoost (calculateStat and hitStepAccuracy's ModifyBoost event)",
        reads: reads!("mon.boosts") },
    Ported { kind: "ability", id: "keeneye", events: &["onModifyMove"], file: AB,
        handler: "Abilities.keeneye.onModifyMove (move.ignoreEvasion)", reads: reads!() },
    Ported { kind: "ability", id: "illuminate", events: &["onModifyMove"], file: AB,
        handler: "Abilities.illuminate.onModifyMove (move.ignoreEvasion)", reads: reads!() },
    // ---- U7: critical hits, type effectiveness, same-type bonus, weather ----
    Ported { kind: "ability", id: "battlearmor", events: &["onCriticalHit"], file: AB,
        handler: "Abilities.battlearmor.onCriticalHit (the constant false)", reads: reads!() },
    Ported { kind: "ability", id: "shellarmor", events: &["onCriticalHit"], file: AB,
        handler: "Abilities.shellarmor.onCriticalHit (the constant false)", reads: reads!() },
    Ported { kind: "ability", id: "disguise", events: &["onCriticalHit", "onDamage", "onEffectiveness"], file: AB,
        handler: "Abilities.disguise.onCriticalHit, onEffectiveness; onDamage (damage_event)",
        reads: reads!("mon.speciesId", "mon.volatiles:substitute", "mon.types") },
    Ported { kind: "ability", id: "merciless", events: &["onModifyCritRatio"], file: AB,
        handler: "Abilities.merciless.onModifyCritRatio (the critical-hit chance only)", reads: reads!("mon.status") },
    Ported { kind: "ability", id: "superluck", events: &["onModifyCritRatio"], file: AB,
        handler: "Abilities.superluck.onModifyCritRatio (the critical-hit chance only)", reads: reads!() },
    Ported { kind: "ability", id: "adaptability", events: &["onModifySTAB"], file: AB,
        handler: "Abilities.adaptability.onModifySTAB", reads: reads!("mon.types", "mon.addedType") },
    Ported { kind: "ability", id: "megasol", events: &["code:effectiveWeather", "onWeatherModifyDamage"], file: CH,
        handler: "Abilities.megasol.onWeatherModifyDamage (Sunny Day's handler, first by priority); Pokemon.effectiveWeather (sim/pokemon.ts)",
        reads: reads!("field.weather") },
    Ported { kind: "ability", id: "cloudnine", events: &["data:suppressWeather"], file: "sim/field.ts",
        handler: "Field.suppressingWeather (battle::suppressing_weather; Abilities.cloudnine.suppressWeather)",
        reads: reads!("mon.fainted") },
    // ---- U7: the move's preparation ----
    Ported { kind: "ability", id: "liquidvoice", events: &["onModifyType"], file: AB,
        handler: "Abilities.liquidvoice.onModifyType", reads: reads!("mon.volatiles:dynamax") },
    Ported { kind: "ability", id: "moldbreaker", events: &["onModifyMove"], file: AB,
        handler: "Abilities.moldbreaker.onModifyMove (move.ignoreAbility; Battle.suppressingAbility)", reads: reads!() },
    Ported { kind: "ability", id: "infiltrator", events: &["onModifyMove"], file: AB,
        handler: "Abilities.infiltrator.onModifyMove (move.infiltrates: the screens)", reads: reads!() },
    Ported { kind: "ability", id: "longreach", events: &["onModifyMove"], file: AB,
        handler: "Abilities.longreach.onModifyMove (the contact flag removed)", reads: reads!() },
    Ported { kind: "ability", id: "scrappy", events: &["onModifyMove"], file: AB,
        handler: "Abilities.scrappy.onModifyMove (move.ignoreImmunity Fighting, Normal; Pokemon.runImmunity)", reads: reads!() },
    Ported { kind: "ability", id: "stalwart", events: &["onModifyMove"], file: CH,
        handler: "Abilities.stalwart.onModifyMove (Champions: tracksTarget, the bypasssub flag)", reads: reads!() },
    Ported { kind: "ability", id: "stancechange", events: &["onModifyMove"], file: AB,
        handler: "Abilities.stancechange.onModifyMove (Pokemon.formeChange: Champions statModify from the spread, setType)",
        reads: reads!("mon.speciesId", "mon.spread", "mon.stats") },
    Ported { kind: "ability", id: "skilllink", events: &["onModifyMove"], file: AB,
        handler: "Abilities.skilllink.onModifyMove (the hit count and per-hit accuracy only: no value the calculator reports)", reads: reads!() },
    Ported { kind: "ability", id: "stench", events: &["onModifyMove"], file: AB,
        handler: "Abilities.stench.onModifyMove (adds a flinch chance only: no value the calculator reports)", reads: reads!() },
    Ported { kind: "ability", id: "battlebond", events: &["onModifyMove"], file: AB,
        handler: "Abilities.battlebond.onModifyMove (Greninja-Ash's hit count only; Greninja-Ash is not in the Champions data)",
        reads: reads!("mon.speciesId") },
    Ported { kind: "ability", id: "protean", events: &["onPrepareHit"], file: AB,
        handler: "Abilities.protean.onPrepareHit (Pokemon.setType; effectState.protean)", reads: reads!("mon.proteanUsed", "mon.types", "mon.addedType") },
    Ported { kind: "ability", id: "libero", events: &["onPrepareHit"], file: AB,
        handler: "Abilities.libero.onPrepareHit (Pokemon.setType; effectState.libero)", reads: reads!("mon.proteanUsed", "mon.types", "mon.addedType") },
    Ported { kind: "ability", id: "parentalbond", events: &["onPrepareHit"], file: AB,
        handler: "Abilities.parentalbond.onPrepareHit (multihitType 'parentalbond'; the second hit's 0.25x in modifyDamage)", reads: reads!() },
    // ---- U7: TryHit (the reference ignores TryHit's result: the values are the move's; side effects kept) ----
    Ported { kind: "ability", id: "voltabsorb", events: &["onTryHit"], file: AB,
        handler: "Abilities.voltabsorb.onTryHit (heals 1/4)", reads: reads!("mon.maxhp") },
    Ported { kind: "ability", id: "waterabsorb", events: &["onTryHit"], file: AB,
        handler: "Abilities.waterabsorb.onTryHit (heals 1/4)", reads: reads!("mon.maxhp") },
    Ported { kind: "ability", id: "eartheater", events: &["onTryHit"], file: AB,
        handler: "Abilities.eartheater.onTryHit (heals 1/4)", reads: reads!("mon.maxhp") },
    Ported { kind: "ability", id: "lightningrod", events: &["onTryHit"], file: AB,
        handler: "Abilities.lightningrod.onTryHit (Sp. Atk +1)", reads: reads!("mon.boosts") },
    Ported { kind: "ability", id: "stormdrain", events: &["onTryHit"], file: AB,
        handler: "Abilities.stormdrain.onTryHit (Sp. Atk +1)", reads: reads!("mon.boosts") },
    Ported { kind: "ability", id: "sapsipper", events: &["onTryHit"], file: AB,
        handler: "Abilities.sapsipper.onTryHit (Attack +1)", reads: reads!("mon.boosts") },
    Ported { kind: "ability", id: "motordrive", events: &["onTryHit"], file: AB,
        handler: "Abilities.motordrive.onTryHit (Speed +1)", reads: reads!("mon.boosts") },
    Ported { kind: "ability", id: "magicbounce", events: &["onTryHit"], file: AB,
        handler: "Abilities.magicbounce.onTryHit (the reflected move: 'not computed' when it can change what accuracy reads)",
        reads: reads!("mon.volatiles:fly") },
    Ported { kind: "ability", id: "bulletproof", events: &["onTryHit"], file: AB,
        handler: "Abilities.bulletproof.onTryHit (blocks the move only)", reads: reads!() },
    Ported { kind: "ability", id: "goodasgold", events: &["onTryHit"], file: AB,
        handler: "Abilities.goodasgold.onTryHit (blocks the move only)", reads: reads!() },
    Ported { kind: "ability", id: "oblivious", events: &["onTryHit"], file: AB,
        handler: "Abilities.oblivious.onTryHit (blocks the move only)", reads: reads!() },
    Ported { kind: "ability", id: "overcoat", events: &["onTryHit"], file: AB,
        handler: "Abilities.overcoat.onTryHit (blocks the move only)", reads: reads!() },
    Ported { kind: "ability", id: "soundproof", events: &["onTryHit"], file: AB,
        handler: "Abilities.soundproof.onTryHit (blocks the move only)", reads: reads!() },
    Ported { kind: "ability", id: "telepathy", events: &["onTryHit"], file: AB,
        handler: "Abilities.telepathy.onTryHit (blocks the move only)", reads: reads!() },
    Ported { kind: "ability", id: "sturdy", events: &["onDamage", "onTryHit"], file: AB,
        handler: "Abilities.sturdy.onTryHit (blocks a one-hit KO move only); onDamage (damage_event)", reads: reads!("mon.maxhp") },
    // ---- U7: rows read by name in Showdown's own functions (ported in U4-U5's code) ----
    Ported { kind: "ability", id: "levitate", events: &["code:isGrounded", "code:runImmunity"], file: "sim/pokemon.ts",
        handler: "Pokemon.isGrounded, Pokemon.runImmunity (battle::is_grounded; Battle.suppressingAbility)", reads: reads!() },
    Ported { kind: "ability", id: "eelevate", events: &["code:isGrounded", "code:runImmunity"], file: "sim/pokemon.ts",
        handler: "Pokemon.isGrounded, Pokemon.runImmunity (battle::is_grounded; Battle.suppressingAbility)", reads: reads!() },
    Ported { kind: "ability", id: "klutz", events: &["code:ignoringItem"], file: "sim/pokemon.ts",
        handler: "Pokemon.ignoringItem (battle::ignoring_item)", reads: reads!() },
    Ported { kind: "ability", id: "heavymetal", events: &["onModifyWeight"], file: AB,
        handler: "Abilities.heavymetal.onModifyWeight (modify_weight, for the weight-based moves, U8)", reads: reads!("mon.weighthg") },
    Ported { kind: "ability", id: "lightmetal", events: &["onModifyWeight"], file: AB,
        handler: "Abilities.lightmetal.onModifyWeight (modify_weight, for the weight-based moves, U8)", reads: reads!("mon.weighthg") },
];

// ---------------------------------------------------------------------------------------------------------
// State the abilities put on the move (Showdown's ActiveMove fields)

/// The ActiveMove fields the ability handlers set (U7), carried in `ActiveMove::abil`.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct MoveState {
    /// move.typeChangerBoosted: an -ate ability changed the move's type (its BasePower boost)
    pub type_changer_boosted: bool,
    /// move.hasSheerForce (Sheer Force removed the move's secondary effects)
    pub has_sheer_force: bool,
    /// move.ignoreEvasion (Keen Eye, Illuminate)
    pub ignore_evasion: bool,
    /// move.ignoreImmunity['Fighting'] and ['Normal'] (Scrappy)
    pub ignore_immunity_fighting_normal: bool,
    /// move.multihitType === 'parentalbond'
    pub parental_bond: bool,
    /// move.accuracy = true (Flash Fire's TryHit)
    pub accuracy_true: bool,
}

// ---------------------------------------------------------------------------------------------------------
// Helpers

fn ty(name: &str) -> Sym {
    input::sym_of(name).unwrap_or_else(|| panic!("type {} is in the dictionary", name))
}

/// The ActiveMove's type is `name`.
fn move_is(ctx: &Ctx, name: &str) -> bool {
    ctx.mv.type_idx >= 0 && dex::TYPE_NAMES[ctx.mv.type_idx as usize] == name
}

fn flag(ctx: &Ctx, f: u64) -> bool {
    ctx.mv.flags & f != 0
}

/// Showdown's `!!pokemon.hp` (the exact HP when known, else the HP shown, which is 0 exactly when the HP is 0).
fn has_hp(m: &Mon) -> bool {
    match m.hp {
        Some(h) => h > 0,
        None => m.hp_percent.unwrap_or(0) > 0,
    }
}

/// The Pokémon in a slot as this computation sees it: the attacker and the target as changed by the move's
/// preparation (Stance Change, Protean, a TryHit heal), the others as in the input.
fn mon_at<'a>(ctx: &'a Ctx, slot: (usize, usize)) -> Option<&'a Mon> {
    if slot == ctx.att {
        Some(ctx.attacker)
    } else if slot == ctx.tgt {
        Some(ctx.target)
    } else {
        battle::active_mon(ctx.input, slot.0, slot.1)
    }
}

/// Every Pokémon on the field, as this computation sees it.
fn field_mons<'a>(ctx: &'a Ctx) -> Vec<((usize, usize), &'a Mon)> {
    let mut out = Vec::new();
    for s in 0..2 {
        for p in 0..battle::side(ctx.input, s).active.len() {
            if let Some(m) = mon_at(ctx, (s, p)) {
                out.push(((s, p), m));
            }
        }
    }
    out
}

/// The holder's ability is `id` and its handlers run (see the module comment: not ignored, and a breakable
/// ability not suppressed by the move's ignoreAbility unless the holder is the attacker).
fn active(ctx: &Ctx, holder: (usize, usize), m: &Mon, id: Sym) -> bool {
    if !battle::has_ability(m, id) {
        return false;
    }
    // Battle.suppressingAbility: the attacker is active, the holder is not the attacker, the move ignores
    // abilities and the holder has no Ability Shield
    let breakable = dex::ability_bits(id) & ability_flags::BREAKABLE != 0;
    if breakable && ctx.mv.ignore_ability && holder != ctx.att && !plant(303) {
        let shield = battle::opt_sym("abilityshield").is_some_and(|s| battle::has_item(ctx.input, m, s));
        if !shield {
            return false;
        }
    }
    true
}

fn att_has(ctx: &Ctx, id: Sym) -> bool {
    active(ctx, ctx.att, ctx.attacker, id)
}

fn tgt_has(ctx: &Ctx, id: Sym) -> bool {
    active(ctx, ctx.tgt, ctx.target, id)
}

/// The Pokémon on the field with HP holding `id` and running it (onAny / onAlly handlers: Side.allies).
fn holders(ctx: &Ctx, id: Sym) -> Vec<(usize, usize)> {
    field_mons(ctx).into_iter().filter(|(slot, m)| has_hp(m) && active(ctx, *slot, m, id)).map(|(s, _)| s).collect()
}

/// `pokemon.hp <= pokemon.maxhp / 3` (Blaze and the like) for the attacker; Err when the HP is not known exactly
/// and the percentage shown does not decide it.
fn at_most_third(m: &Mon) -> Result<bool, String> {
    if let (Some(hp), Some(maxhp)) = (m.hp, m.maxhp) {
        return Ok(hp as f64 <= maxhp as f64 / 3.0);
    }
    match m.hp_percent {
        // shown = floor(100 * hp / maxhp) (at least 1): 32 or less means hp < 0.33 maxhp; 34 or more means more
        Some(p) if p <= 32 => Ok(true),
        Some(p) if p >= 34 => Ok(false),
        _ => Err("the attacker's HP is not known exactly (a third of its HP)".to_string()),
    }
}

/// `target.hp >= target.maxhp` (Multiscale): exactly when the shown percentage is 100 (floor(100 hp / maxhp)).
fn full_hp(m: &Mon) -> bool {
    match (m.hp, m.maxhp) {
        (Some(hp), Some(maxhp)) => hp >= maxhp,
        _ => m.hp_percent == Some(100),
    }
}

fn is_species(m: &Mon, names: &[Sym]) -> bool {
    names.contains(&m.species_id)
}

/// Disguise's `hitSub`: the target is behind a Substitute the move does not bypass.
fn hits_substitute(ctx: &Ctx) -> bool {
    has_volatile(ctx.target, ids::SUBSTITUTE) && !flag(ctx, move_flags::BYPASSSUB) && !ctx.mv.infiltrates
}

/// Disguise is up: the target is Mimikyu (or Mimikyu-Totem) in its disguised form, the move hits it and not a
/// Substitute, and it is not immune (`target.runImmunity(move)`).
pub fn disguise_up(ctx: &Ctx) -> bool {
    tgt_has(ctx, ids::DISGUISE)
        && is_species(ctx.target, &[ids::MIMIKYU, ids::MIMIKYUTOTEM])
        && !hits_substitute(ctx)
        && !crate::damage::immune_to_move(ctx)
}

// ---------------------------------------------------------------------------------------------------------
// The move's preparation

/// runEvent('ModifyType', attacker, target, move): the attacker's ability (Aerilate, Pixilate, Refrigerate,
/// Dragonize: a Normal move takes the type and is boosted; Liquid Voice: a sound move becomes Water). Runs after the
/// move's own ModifyType (U8). No Z / Max moves or Terastallization in Champions.
pub fn modify_type(ctx: &mut Ctx) {
    let ates = [
        (ids::AERILATE, "Flying"),
        (ids::PIXILATE, "Fairy"),
        (ids::REFRIGERATE, "Ice"),
        (ids::DRAGONIZE, "Dragon"),
    ];
    let no_modify = ["judgment", "multiattack", "naturalgift", "revelationdance", "technoblast", "terrainpulse", "weatherball"];
    for (id, t) in ates {
        if att_has(ctx, id) && move_is(ctx, "Normal") {
            let excluded = no_modify.iter().any(|x| battle::opt_sym(x) == Some(ctx.mv.id));
            if !excluded {
                ctx.mv.type_idx = dex::type_index(ty(t)).expect("a chart type") as i32;
                ctx.mv.abil.type_changer_boosted = !plant(302);
            }
        }
    }
    if att_has(ctx, ids::LIQUIDVOICE) && flag(ctx, move_flags::SOUND) && !has_volatile(ctx.attacker, ids::DYNAMAX) {
        ctx.mv.type_idx = dex::type_index(ty("Water")).expect("Water") as i32;
    }
}

/// The attacker's ModifyMove handlers (runEvent('ModifyMove')). Returns the attacker after Stance Change's forme
/// change (Aegislash -> Aegislash-Blade for a damaging move, -> Aegislash for King's Shield), if it changes.
pub fn modify_move(ctx: &mut Ctx) -> Result<Option<Mon>, String> {
    if att_has(ctx, ids::MOLDBREAKER) {
        ctx.mv.ignore_ability = true;
    }
    if att_has(ctx, ids::INFILTRATOR) {
        ctx.mv.infiltrates = true;
    }
    if att_has(ctx, ids::KEENEYE) || att_has(ctx, ids::ILLUMINATE) {
        ctx.mv.abil.ignore_evasion = true;
    }
    if att_has(ctx, ids::LONGREACH) {
        ctx.mv.flags &= !move_flags::CONTACT;
    }
    if att_has(ctx, ids::SCRAPPY) && !ctx.mv.data.ignore_immunity {
        ctx.mv.abil.ignore_immunity_fighting_normal = true;
    }
    if att_has(ctx, ids::STALWART) {
        ctx.mv.flags |= move_flags::BYPASSSUB;
    }
    let traits = dex::move_traits_of(ctx.mv.id);
    if att_has(ctx, ids::SHEERFORCE) && traits & move_traits::SECONDARIES != 0 && traits & move_traits::SHEER_FORCE_BOOST == 0 {
        ctx.mv.abil.has_sheer_force = true;
    }
    // Skill Link, Stench and Battle Bond change the hit count, a flinch chance and Greninja-Ash's hit count only.
    stance_change(ctx)
}

/// Stance Change's onModifyMove: `attacker.formeChange(targetForme)` (not permanent): Pokemon.setSpecies sets the
/// stats from the new forme's base stats and the set (the Champions statModify), and the types (setType, which also
/// clears an added type). The HP and the ability stay.
fn stance_change(ctx: &Ctx) -> Result<Option<Mon>, String> {
    let a = ctx.attacker;
    if !att_has(ctx, ids::STANCECHANGE) || a.transformed || !is_species(a, &[ids::AEGISLASH, ids::AEGISLASHBLADE]) {
        return Ok(None);
    }
    if ctx.mv.category == STATUS && ctx.mv.id != ids::KINGSSHIELD {
        return Ok(None);
    }
    let forme = if ctx.mv.id == ids::KINGSSHIELD { ids::AEGISLASH } else { ids::AEGISLASHBLADE };
    if a.species_id == forme || plant(315) {
        return Ok(None);
    }
    let sp = dex::species_data(forme).ok_or_else(|| "Stance Change: the forme is not in the pinned data".to_string())?;
    let now = dex::species_data(a.species_id).ok_or_else(|| "Stance Change: the species is not in the pinned data".to_string())?;
    let spread = a.spread.as_ref().ok_or_else(|| crate::damage::CAUSE_STATS_UNKNOWN.to_string())?;
    let stats = a.stats.as_ref().ok_or_else(|| crate::damage::CAUSE_STATS_UNKNOWN.to_string())?;
    crate::track::note_all(stats); // (U11) the spread is read: every stat (track.rs)
    // Dex.natures.get: an unknown name is a nature with no raised or lowered stat
    let (plus, minus) = dex::nature(spread.nature).unwrap_or((-1, -1));
    let evs = [spread.evs.hp, spread.evs.atk, spread.evs.def, spread.evs.spa, spread.evs.spd, spread.evs.spe];
    // Champions statModify (no level clause mod in this format): stat = base + evs + 20, then the nature
    // (16-bit truncation: tr(tr(stat * 110, 16) / 100))
    let stat = |base: &[i32; 6], i: usize| -> i32 {
        let mut s = (base[i] + evs[i] + 20) as f64;
        if plus >= 0 && plus as usize == i {
            s = trunc_f(trunc_f(s * 110.0, 16) as f64 / 100.0, 0) as f64;
        } else if minus >= 0 && minus as usize == i {
            s = trunc_f(trunc_f(s * 90.0, 16) as f64 / 100.0, 0) as f64;
        }
        s as i32
    };
    // the formula must give the attacker's stats in its current forme, or the new forme's are not known exactly
    let current = [stats.atk, stats.def, stats.spa, stats.spd, stats.spe];
    if (1..6).any(|i| stat(&now.base, i) != current[i - 1]) {
        return Err("Stance Change: the stat formula does not give the attacker's stats in its current forme".to_string());
    }
    let mut m = a.clone();
    m.species_id = forme;
    let b = &sp.base;
    m.stats = Some(crate::input::Stats { atk: stat(b, 1), def: stat(b, 2), spa: stat(b, 3), spd: stat(b, 4), spe: stat(b, 5) });
    m.types = sp.types.iter().filter(|&&t| t > 0).map(|&t| Sym(t)).collect();
    m.added_type = Sym::EMPTY;
    m.weighthg = sp.weighthg as i32;
    Ok(Some(m))
}

/// runEvent('PrepareHit', attacker, target, move): Protean / Libero (the attacker becomes the move's type, once per
/// time on the field), Parental Bond (a single-target damaging move hits twice). `spread` is move.spreadHit. Returns
/// the attacker after a type change, if any.
pub fn prepare_hit(ctx: &mut Ctx, spread: bool) -> Option<Mon> {
    let a = ctx.attacker;
    let traits = dex::move_traits_of(ctx.mv.id);
    if att_has(ctx, ids::PARENTALBOND)
        && ctx.mv.category != STATUS
        && traits & (move_traits::MULTIHIT | move_traits::OHKO) == 0
        // `move.multihit` is also set at run time by Beat Up's own onModifyMove (the number of allies that join),
        // before PrepareHit (found by the U6-U8 merge's full check, seed 900)
        && (ctx.mv.id != ids::BEATUP || plant(903))
        && !flag(ctx, move_flags::NOPARENTALBOND)
        && !flag(ctx, move_flags::CHARGE)
        && !flag(ctx, move_flags::FUTUREMOVE)
        && !spread
    {
        ctx.mv.abil.parental_bond = !plant(313);
    }
    let protean = att_has(ctx, ids::PROTEAN) || att_has(ctx, ids::LIBERO);
    if !protean || a.protean_used || plant(312) {
        return None;
    }
    if flag(ctx, move_flags::FUTUREMOVE) || traits & move_traits::CALLS_MOVE != 0 || ctx.mv.type_idx < 0 {
        return None;
    }
    let t = dex::type_sym(ctx.mv.type_idx as usize);
    let now = types_of(a, true, false);
    if now.len() == 1 && now[0] == t {
        return None;
    }
    // setType: refused for Arceus / Silvally and a Terastallized Pokémon, none of which is in Champions
    let mut m = a.clone();
    m.types = vec![t];
    m.added_type = Sym::EMPTY;
    Some(m)
}

/// The cause when Magic Bounce reflects a move that can change what the move's own accuracy reads.
pub const CAUSE_MAGIC_BOUNCE: &str = "Magic Bounce reflects the move first, and the reflected move can change the attacker's ability, \
item, stat stages or place, which its accuracy reads (Showdown runs the reflected move on the copy, with random draws)";

/// runEvent('TryHit', [target], attacker, move) for the target's ability (compareLeftToRightOrder: priority, then
/// the order found; an earlier handler that returns a falsy value stops the event, conditions::try_hit_stopped_before).
/// The reference ignores the event's result (the values are the move's), but its side effects stay on the copy:
/// Flash Fire makes the move always hit; Volt Absorb, Water Absorb, Dry Skin and Earth Eater heal 1/4 of the max
/// HP; Lightning Rod, Storm Drain, Sap Sipper and Motor Drive raise a stat. Magic Bounce reflects a reflectable
/// move: 'not computed' when the reflected move can change the attacker's ability, item, stat stages or place
/// (CAUSE_MAGIC_BOUNCE); otherwise nothing the original move's values or accuracy read changes. Returns the target
/// after a heal or a stat raise, if any.
pub fn try_hit(ctx: &mut Ctx) -> Result<Option<Mon>, String> {
    let t = ctx.target;
    if ctx.att == ctx.tgt {
        return Ok(None); // every ability TryHit here starts with `target !== source` or does nothing to its user
    }
    // Magic Bounce (priority 1), Sap Sipper (1); the others 0
    if tgt_has(ctx, ids::MAGICBOUNCE) {
        if flag(ctx, move_flags::REFLECTABLE)
            && !battle::is_semi_invulnerable(t)
            && !super::conditions::try_hit_stopped_before(ctx, 1)
        {
            // the reflected move changes the attacker's ability (Entrainment, Gastro Acid, Simple Beam, Worry
            // Seed), accuracy stage (Topsy-Turvy), item (Corrosive Gas) or place (Roar, Whirlwind, Parting
            // Shot), or lowers its evasion, which an attacker's Mirror Armor turns onto the target (Sweet Scent)
            let changes = ["entrainment", "gastroacid", "simplebeam", "worryseed", "topsyturvy", "corrosivegas", "roar",
                "whirlwind", "partingshot", "sweetscent"];
            if changes.iter().any(|x| battle::opt_sym(x) == Some(ctx.mv.id)) {
                return Err(CAUSE_MAGIC_BOUNCE.to_string());
            }
        }
        return Ok(None);
    }
    let boost = |stat: StatId| -> Option<Mon> {
        let mut m = t.clone();
        let b = match stat {
            StatId::Atk => &mut m.boosts.atk,
            StatId::Spa => &mut m.boosts.spa,
            _ => &mut m.boosts.spe,
        };
        if *b >= 6 {
            return None;
        }
        *b += 1;
        Some(m)
    };
    let heal = || -> Option<Mon> {
        // Battle.heal(target.baseMaxhp / 4): trunc, at least 1; nothing at 0 HP or full HP (Pokemon.heal).
        // Battle.heal runs runEvent('TryHeal') first: Heal Block's volatile (Moves.healblock.condition.onTryHeal,
        // given by Psychic Noise) returns false for an ability's heal, so nothing is healed (found by the clean
        // formal run formal-r4, check 3.14d: Double Shock into a Volt Absorb Kangaskhan under Heal Block; the
        // same rule as Cheek Pouch's heal in damage.rs dealt_lists)
        let (hp, maxhp) = (t.hp?, t.maxhp?);
        if hp <= 0 || hp >= maxhp {
            return None;
        }
        if battle::opt_sym("healblock").map_or(false, |h| battle::has_volatile(t, h)) {
            return None;
        }
        let amount = (trunc_f(maxhp as f64 / 4.0, 0) as i32).max(1);
        let mut m = t.clone();
        let new_hp = (hp + amount).min(maxhp);
        m.hp = Some(new_hp);
        m.hp_percent = Some(((100.0 * new_hp as f64 / maxhp as f64).floor() as i32).max(1));
        Some(m)
    };
    if tgt_has(ctx, ids::SAPSIPPER) {
        if move_is(ctx, "Grass") && !super::conditions::try_hit_stopped_before(ctx, 1) {
            return Ok(boost(StatId::Atk));
        }
        return Ok(None);
    }
    if super::conditions::try_hit_stopped_before(ctx, 0) {
        return Ok(None);
    }
    if tgt_has(ctx, ids::FLASHFIRE) && move_is(ctx, "Fire") {
        ctx.mv.abil.accuracy_true = !plant(314);
        return Ok(None);
    }
    if (tgt_has(ctx, ids::VOLTABSORB) && move_is(ctx, "Electric"))
        || (tgt_has(ctx, ids::WATERABSORB) && move_is(ctx, "Water"))
        || (tgt_has(ctx, ids::DRYSKIN) && move_is(ctx, "Water"))
        || (tgt_has(ctx, ids::EARTHEATER) && move_is(ctx, "Ground"))
    {
        return Ok(heal());
    }
    if (tgt_has(ctx, ids::LIGHTNINGROD) && move_is(ctx, "Electric")) || (tgt_has(ctx, ids::STORMDRAIN) && move_is(ctx, "Water")) {
        return Ok(boost(StatId::Spa));
    }
    if tgt_has(ctx, ids::MOTORDRIVE) && move_is(ctx, "Electric") {
        return Ok(boost(StatId::Spe));
    }
    // Bulletproof, Good as Gold, Oblivious, Overcoat, Soundproof, Telepathy, Sturdy: block the move only
    Ok(None)
}

/// Scrappy's move.ignoreImmunity for the move's type (Pokemon.runImmunity: `move.ignoreImmunity[type]`).
pub fn ignores_immunity(ctx: &Ctx) -> bool {
    ctx.mv.abil.ignore_immunity_fighting_normal && (move_is(ctx, "Fighting") || move_is(ctx, "Normal"))
}

// ---------------------------------------------------------------------------------------------------------
// Events run directly by the formula

/// runEvent('CriticalHit', target, null, move) with the critical hit forced: false (no critical hit) for Battle
/// Armor and Shell Armor (the constant false) and for Disguise while it is up.
pub fn critical_hit(ctx: &Ctx) -> bool {
    if plant(310) {
        return true;
    }
    if tgt_has(ctx, ids::BATTLEARMOR) || tgt_has(ctx, ids::SHELLARMOR) {
        return false;
    }
    !disguise_up(ctx)
}

/// Which Pokémon a ModifyBoost event is for (calculateStat's statUser; hitStepAccuracy's).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum StatUser {
    Attacker,
    Target,
}

/// A boost table entry ModifyBoost can change.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum BoostId {
    Atk,
    Def,
    Spa,
    Spd,
    Accuracy,
    Evasion,
}

/// runEvent('ModifyBoost', statUser): Unaware's onAnyModifyBoost (`unawareUser === activePokemon && pokemon ===
/// activeTarget` zeroes def, spd and evasion; `pokemon === activePokemon && unawareUser === activeTarget` zeroes
/// atk, def, spa and accuracy). Only the attacker and the target can be those two.
pub fn modify_boost(ctx: &Ctx, user: StatUser, stat: BoostId, boost: i32) -> i32 {
    if plant(304) || ctx.att == ctx.tgt {
        return boost;
    }
    match user {
        StatUser::Target => {
            if has_hp(ctx.attacker) && att_has(ctx, ids::UNAWARE) && matches!(stat, BoostId::Def | BoostId::Spd | BoostId::Evasion) {
                return 0;
            }
        }
        StatUser::Attacker => {
            if has_hp(ctx.target)
                && tgt_has(ctx, ids::UNAWARE)
                && matches!(stat, BoostId::Atk | BoostId::Def | BoostId::Spa | BoostId::Accuracy)
            {
                return 0;
            }
        }
    }
    boost
}

/// runEvent('Accuracy', target, source, move, accuracy): No Guard's onAnyAccuracy returns true when its holder is
/// the attacker or the target. Returns true when the move then always hits.
pub fn accuracy_event(ctx: &Ctx) -> bool {
    (has_hp(ctx.attacker) && att_has(ctx, ids::NOGUARD)) || (has_hp(ctx.target) && tgt_has(ctx, ids::NOGUARD))
}

/// runEvent('ModifySTAB', attacker, target, move, stab): Adaptability (`move.forceSTAB || source.hasType(type)`:
/// 2, or 2.25 from 2). No ported move sets forceSTAB (the Pledge combinations are moves, U8).
pub fn modify_stab(ctx: &Ctx, stab: f64) -> f64 {
    if plant(307) {
        return stab;
    }
    if att_has(ctx, ids::ADAPTABILITY) && ctx.mv.type_idx >= 0 && has_type(ctx.attacker, dex::type_sym(ctx.mv.type_idx as usize)) {
        return if stab == 2.0 { 2.25 } else { 2.0 };
    }
    stab
}

/// Mega Sol's onWeatherModifyDamage (priority 1, before any weather's; the priority event stops at the first
/// handler that returns a value, and Mega Sol returns the damage): Sunny Day's handler with the attacker's and the
/// defender's effectiveWeather both 'sunnyday' (Pokemon.effectiveWeather: battle.activePokemon has Mega Sol and the
/// source effect is Mega Sol). It runs whatever the weather, Cloud Nine included. None when the attacker has no
/// active Mega Sol (the weather's own handler then runs: conditions::weather_modify_damage).
pub fn mega_sol_weather(ctx: &Ctx, damage: i64) -> Option<i64> {
    if !att_has(ctx, ids::MEGASOL) {
        return None;
    }
    let mut chain = Chain::new();
    if ctx.mv.id == ids::HYDROSTEAM {
        chain.chain_f(1.5, 1.0);
    } else if move_is(ctx, "Fire") {
        chain.chain_f(1.5, 1.0);
    } else if move_is(ctx, "Water") {
        chain.chain_f(0.5, 1.0);
    }
    Some(chain.apply(damage))
}

/// The Damage event of a move's hit on the target (Battle.spreadDamage), for the values after Showdown's damage
/// step (3.2c, U8): Disguise (priority 1) takes the hit (0) while up; Sturdy (priority -30) leaves 1 HP from full
/// HP. Heatproof's onDamage acts on burn damage only. `hp` / `maxhp`: the target's exact HP.
pub fn damage_event(ctx: &Ctx, damage: i64, hp: i64, maxhp: i64) -> i64 {
    let t = ctx.target;
    let mut d = damage;
    if tgt_has(ctx, ids::DISGUISE) && is_species(t, &[ids::MIMIKYU, ids::MIMIKYUTOTEM]) {
        return 0;
    }
    if tgt_has(ctx, ids::STURDY) && hp == maxhp && d >= hp {
        d = hp - 1;
    }
    d
}

/// Pokemon.getWeight's ModifyWeight event for the holder's ability (U8's weight-based moves): Heavy Metal
/// (priority 1) doubles, Light Metal halves (trunc). `holder_is_attacker` decides the Mold Breaker suppression.
pub fn modify_weight(ctx: &Ctx, holder: (usize, usize), m: &Mon, weighthg: i64) -> i64 {
    let mut w = weighthg;
    if active(ctx, holder, m, ids::HEAVYMETAL) {
        w *= 2;
    }
    if active(ctx, holder, m, ids::LIGHTMETAL) {
        w = trunc_f(w as f64 / 2.0, 0);
    }
    w
}

/// Slow Start's onModifyAtk / onModifySpe condition (`this.effectState.counter`): for the speed unit (U9).
pub fn slow_start_active(m: &Mon) -> bool {
    battle::has_ability(m, ids::SLOWSTART) && m.ability_counter > 0
}

// ---------------------------------------------------------------------------------------------------------
// Numeric events

/// One ported ability handler on a numeric event (what it does once its conditions are known).
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum A {
    /// `chainModify([n, d])`
    Chain(i64, i64),
    /// `chainModify(x)` with a decimal
    ChainF(f64),
    /// `return this.modify(value, x)` (Hustle)
    Modify(f64),
    /// Technician: `modify(basePower, this.event.modifier) <= 60` then 1.5x
    Technician,
    /// `return value` (Disguise's Effectiveness: 0)
    Value(i64),
}

fn push(out: &mut Vec<(Key, H)>, priority: i64, a: A) {
    out.push((Key::new(priority, true, SUB_ABILITY), H::Abil(a)));
}

/// The ability handlers (and Flash Fire's volatile) present for an event.
pub fn listeners(ctx: &Ctx, ev: Ev, out: &mut Vec<(Key, H)>) -> Result<(), String> {
    let a = ctx.attacker;
    let t = ctx.target;
    match ev {
        Ev::BasePower => {
            if att_has(ctx, ids::TECHNICIAN) {
                push(out, 30, A::Technician);
            }
            if att_has(ctx, ids::RIVALRY) && !a.gender.is_empty() && !t.gender.is_empty() {
                push(out, 24, if a.gender == t.gender { A::ChainF(1.25) } else { A::ChainF(0.75) });
            }
            let ate = [ids::AERILATE, ids::PIXILATE, ids::REFRIGERATE, ids::DRAGONIZE].iter().any(|&x| att_has(ctx, x));
            if ate && ctx.mv.abil.type_changer_boosted {
                push(out, 23, A::Chain(4915, 4096));
            }
            if att_has(ctx, ids::IRONFIST) && flag(ctx, move_flags::PUNCH) {
                push(out, 23, A::Chain(4915, 4096));
            }
            let traits = dex::move_traits_of(ctx.mv.id);
            if att_has(ctx, ids::RECKLESS) && traits & (move_traits::RECOIL | move_traits::CRASH_DAMAGE) != 0 {
                push(out, 23, A::Chain(4915, 4096));
            }
            for holder in holders(ctx, ids::STEELYSPIRIT) {
                if holder.0 == ctx.att.0 && move_is(ctx, "Steel") {
                    push(out, 22, A::ChainF(1.5));
                }
            }
            if att_has(ctx, ids::ANALYTIC) {
                let mut boosted = true;
                for (slot, m) in field_mons(ctx) {
                    if slot == ctx.att || m.fainted {
                        continue;
                    }
                    match m.will_move {
                        Some(0) => {}
                        Some(_) => {
                            boosted = false;
                            break;
                        }
                        None => return Err("Analytic: whether another Pokemon still moves this turn is not known".to_string()),
                    }
                }
                if boosted {
                    push(out, 21, A::Chain(5325, 4096));
                }
            }
            let sand = battle::field_effective_weather(ctx.input) == ids::SANDSTORM;
            if att_has(ctx, ids::SANDFORCE) && sand && (move_is(ctx, "Rock") || move_is(ctx, "Ground") || move_is(ctx, "Steel")) {
                push(out, 21, A::Chain(5325, 4096));
            }
            let sf = ctx.mv.abil.has_sheer_force || dex::move_traits_of(ctx.mv.id) & move_traits::SHEER_FORCE_BOOST != 0;
            if att_has(ctx, ids::SHEERFORCE) && (sf || plant(318)) {
                push(out, 21, A::Chain(5325, 4096));
            }
            if att_has(ctx, ids::SUPREMEOVERLORD) && a.fallen > 0 {
                const POW: [i64; 6] = [4096, 4506, 4915, 5325, 5734, 6144];
                let f = if plant(320) { (a.fallen + 1).min(5) } else { a.fallen.min(5) };
                push(out, 21, A::Chain(POW[f as usize], 4096));
            }
            if att_has(ctx, ids::TOUGHCLAWS) && flag(ctx, move_flags::CONTACT) {
                push(out, 21, A::Chain(5325, 4096));
            }
            // Fairy Aura: the first holder to run sets move.auraBooster; the others then do nothing (one 5448)
            if ctx.att != ctx.tgt && ctx.mv.category != STATUS && move_is(ctx, "Fairy") && !holders(ctx, ids::FAIRYAURA).is_empty() {
                push(out, 20, A::Chain(5448, 4096));
            }
            if att_has(ctx, ids::MEGALAUNCHER) && flag(ctx, move_flags::PULSE) {
                push(out, 19, A::ChainF(1.5));
            }
            if att_has(ctx, ids::SHARPNESS) && flag(ctx, move_flags::SLICING) {
                push(out, 19, A::ChainF(1.5));
            }
            if att_has(ctx, ids::STRONGJAW) && flag(ctx, move_flags::BITE) {
                push(out, 19, A::ChainF(1.5));
            }
            let poisoned = ctx.att_status == ids::PSN || ctx.att_status == ids::TOX;
            if att_has(ctx, ids::TOXICBOOST) && poisoned && ctx.mv.category == PHYSICAL {
                push(out, 19, A::ChainF(2.0));
            }
            if tgt_has(ctx, ids::DRYSKIN) && move_is(ctx, "Fire") {
                push(out, 17, A::ChainF(1.25));
            }
            if att_has(ctx, ids::PUNKROCK) && flag(ctx, move_flags::SOUND) {
                push(out, 7, A::Chain(5325, 4096));
            }
        }
        Ev::ModifyAtk | Ev::ModifySpA => {
            let atk = ev == Ev::ModifyAtk;
            let fire = move_is(ctx, "Fire");
            // the attacker's own (priority 5 unless noted)
            for (id, ty_name) in [(ids::BLAZE, "Fire"), (ids::OVERGROW, "Grass"), (ids::TORRENT, "Water"), (ids::SWARM, "Bug")] {
                if att_has(ctx, id) && move_is(ctx, ty_name) && at_most_third(a)? {
                    push(out, 5, A::ChainF(1.5));
                }
            }
            if (att_has(ctx, ids::DRAGONSMAW) && move_is(ctx, "Dragon")) || (att_has(ctx, ids::FIREMANE) && fire) {
                push(out, 5, A::ChainF(1.5));
            }
            if att_has(ctx, ids::TRANSISTOR) && move_is(ctx, "Electric") {
                push(out, 5, A::Chain(5325, 4096));
            }
            if att_has(ctx, ids::STAKEOUT) && t.active_turns == 0 {
                push(out, 5, A::ChainF(2.0));
            }
            if has_volatile(a, ids::FLASHFIRE) && fire {
                out.push((Key::new(5, true, SUB_VOLATILE), H::Abil(A::ChainF(1.5))));
            }
            if att_has(ctx, ids::WATERBUBBLE) && move_is(ctx, "Water") {
                push(out, 0, A::ChainF(2.0));
            }
            if atk || plant(308) {
                if att_has(ctx, ids::GUTS) && !ctx.att_status.is_empty() && !plant(316) {
                    push(out, 5, A::ChainF(1.5));
                }
                if att_has(ctx, ids::HUGEPOWER) || att_has(ctx, ids::PUREPOWER) {
                    push(out, 5, A::ChainF(2.0));
                }
            }
            if atk {
                if att_has(ctx, ids::HUSTLE) {
                    push(out, 5, A::Modify(1.5));
                }
                if att_has(ctx, ids::SLOWSTART) && a.ability_counter > 0 {
                    push(out, 5, A::ChainF(0.5));
                }
            } else {
                if att_has(ctx, ids::MINUS) || att_has(ctx, ids::PLUS) {
                    let ally = field_mons(ctx).into_iter().any(|(slot, m)| {
                        slot.0 == ctx.att.0 && slot != ctx.att && has_hp(m) && !m.fainted
                            && (battle::has_ability(m, ids::MINUS) || battle::has_ability(m, ids::PLUS))
                    });
                    if ally {
                        push(out, 5, A::ChainF(1.5));
                    }
                }
                let w = battle::field_effective_weather(ctx.input);
                if att_has(ctx, ids::SOLARPOWER) && (w == ids::SUNNYDAY || w == ids::DESOLATELAND) {
                    push(out, 5, A::ChainF(1.5));
                }
            }
            // the defender's onSource handlers
            let ice = move_is(ctx, "Ice");
            let source_prio = if atk { 6 } else { 5 };
            if tgt_has(ctx, ids::THICKFAT) && (ice || fire) && !plant(309) {
                push(out, source_prio, A::ChainF(0.5));
            }
            if tgt_has(ctx, ids::HEATPROOF) && fire {
                push(out, source_prio, A::ChainF(0.5));
            }
            if tgt_has(ctx, ids::PURIFYINGSALT) && move_is(ctx, "Ghost") {
                push(out, source_prio, A::ChainF(0.5));
            }
            if tgt_has(ctx, ids::WATERBUBBLE) && fire {
                push(out, 5, A::ChainF(0.5));
            }
        }
        Ev::ModifyDef => {
            if tgt_has(ctx, ids::FURCOAT) {
                push(out, 6, A::ChainF(if plant(319) { 1.5 } else { 2.0 }));
            }
            if tgt_has(ctx, ids::GRASSPELT) && ctx.input.field.terrain == ids::GRASSYTERRAIN {
                push(out, 6, A::ChainF(1.5));
            }
            if tgt_has(ctx, ids::MARVELSCALE) && !t.status.is_empty() {
                push(out, 6, A::ChainF(1.5));
            }
        }
        Ev::ModifySpD => {}
        Ev::ModifyDamage => {
            if att_has(ctx, ids::SNIPER) && ctx.crit {
                push(out, 0, A::ChainF(1.5));
            }
            for holder in holders(ctx, ids::FRIENDGUARD) {
                if (ctx.tgt != holder || plant(311)) && ctx.tgt.0 == holder.0 {
                    push(out, 0, A::ChainF(0.75));
                }
            }
            if tgt_has(ctx, ids::AURAGUARD) && flag(ctx, move_flags::CONTACT) {
                push(out, 0, A::ChainF(0.5));
            }
            let type_mod_positive = ctx.type_mod > 0;
            if (tgt_has(ctx, ids::FILTER) || tgt_has(ctx, ids::SOLIDROCK)) && (type_mod_positive || plant(306)) {
                push(out, 0, A::ChainF(0.75));
            }
            if tgt_has(ctx, ids::FLUFFY) {
                let mut m = 1.0;
                if move_is(ctx, "Fire") {
                    m *= 2.0;
                }
                if flag(ctx, move_flags::CONTACT) {
                    m /= 2.0;
                }
                push(out, 0, A::ChainF(m));
            }
            if tgt_has(ctx, ids::MULTISCALE) && (full_hp(t) || plant(305)) {
                push(out, 0, A::ChainF(0.5));
            }
            if tgt_has(ctx, ids::PUNKROCK) && flag(ctx, move_flags::SOUND) {
                push(out, 0, A::ChainF(0.5));
            }
            // abilityState.berryWeaken: the stored flag, or set by Ripen's onEatItem when the target's resist berry
            // or Chilan Berry (priority 0, before this handler's -1) is eaten in this hit (merge of U6 and U7)
            if tgt_has(ctx, ids::RIPEN) && (t.berry_weaken || crate::handlers::items::berry_eaten(ctx)) {
                push(out, -1, A::ChainF(0.5));
            }
        }
        Ev::ModifyAccuracy => {
            let w = battle::field_effective_weather(ctx.input);
            if tgt_has(ctx, ids::SANDVEIL) && w == ids::SANDSTORM {
                push(out, -1, A::Chain(3277, 4096));
            }
            if tgt_has(ctx, ids::SNOWCLOAK) && (w == ids::SNOWSCAPE || battle::opt_sym("hail") == Some(w)) {
                push(out, -1, A::Chain(3277, 4096));
            }
            if tgt_has(ctx, ids::TANGLEDFEET) && has_volatile(t, ids::CONFUSION) {
                push(out, -1, A::ChainF(0.5));
            }
            if att_has(ctx, ids::COMPOUNDEYES) {
                push(out, -1, A::Chain(5325, 4096));
            }
            if att_has(ctx, ids::HUSTLE) && ctx.mv.category == PHYSICAL && !plant(317) {
                push(out, -1, A::Chain(3277, 4096));
            }
        }
        Ev::Effectiveness(_) => {
            if ctx.mv.category != STATUS && disguise_up(ctx) {
                push(out, 0, A::Value(0));
            }
        }
    }
    Ok(())
}

/// Runs one ability handler.
pub fn apply(_ctx: &Ctx, _ev: Ev, a: &A, relay: i64, chain: &mut Chain) -> Ret {
    match a {
        A::Chain(n, d) => {
            chain.chain(*n, *d);
            Ret::Same
        }
        A::ChainF(x) => {
            chain.chain_f(*x, 1.0);
            Ret::Same
        }
        A::Modify(x) => Ret::Value(modify_f(relay, *x, 1.0)),
        A::Technician => {
            let after = modify_f(relay, chain.modifier, 1.0);
            if after < 60 || (after == 60 && !plant(301)) {
                chain.chain_f(1.5, 1.0);
            }
            Ret::Same
        }
        A::Value(v) => Ret::Value(*v),
    }
}

/// `runEvent('HitProtect', attacker, defender, move)` returns a falsy value: a HitProtect handler lets the move
/// through and sets `bypassProtect`. The only handlers are the attacker's own `onHitProtect` (no Ally / Foe /
/// Source / Any form exists): Unseen Fist and Piercing Drill, `if (move.flags['contact']) { ...bypassProtect =
/// this.effect; return false; }`. runEvent skips an ability whose holder is ignoring it (`has_ability`); the
/// attacker's own Mold Breaker never suppresses its own ability.
pub fn hit_protect_lets_through(ctx: &Ctx) -> bool {
    let a = ctx.attacker;
    let holder = battle::has_ability(a, ids::UNSEENFIST) || battle::has_ability(a, ids::PIERCINGDRILL);
    holder && ctx.mv.flags & move_flags::CONTACT != 0
}
