//! Ported item handlers (unit U6): every item row of the handler table, ported from the pinned Showdown commit
//! (24c80eefdadc02bbcac1d3a3e69c9f89dad244f7; data/items.ts, which the Champions mod inherits unchanged for every
//! item here) and named in its registry entry. Also ported here, because the berries cannot be exact without
//! them, the four ability rows that exist only because Showdown runs the item-use events inside the damage
//! computation (Unnerve, Cheek Pouch, Cud Chew, Symbiosis; decisions.md, "Phase 3 item-use events (U6)").
//!
//! What runs where (the event target is the Pokémon whose handlers run; `onSource<Event>` handlers belong to the
//! event's source):
//!   - BasePower (target: the attacker): the 17 type-boosting items (4915/4096, priority 15), Muscle Band and Wise
//!     Glasses (4505/4096, priority 16); the Normal Gem used in the TryPrimaryHit step adds the Gem volatile
//!     (conditions::C::Gem, 5325/4096) and is gone for the rest of the computation (`attacker_item`);
//!   - ModifyAtk / ModifySpA (target: the attacker): Choice Band, Choice Specs, Light Ball (priority 1);
//!   - ModifySpD (target: the defender): Assault Vest (priority 1);
//!   - ModifyDamage (target: the attacker; source: the defender): Life Orb, Expert Belt, the Metronome item's
//!     volatile, and the defender's resist berries and Chilan Berry (`onSourceModifyDamage`, which eat the berry:
//!     `eat_item`, with Unnerve's TryEatItem);
//!   - ModifyAccuracy (target: the defender; source: the attacker): Bright Powder, Wide Lens, Zoom Lens
//!     (priority -2);
//!   - Effectiveness (target: the defender): Iron Ball (a Flying holder takes Ground moves neutrally);
//!   - in battle.rs (U5): Air Balloon and Iron Ball in `isGrounded`, Klutz / Magic Room in `ignoringItem`;
//!   - handlers ported whose effect never reaches a value the calculator reports: the choice items' and King's
//!     Rock's ModifyMove (Choice lock; King's Rock's flinch chance), Scope Lens's and Leek's ModifyCritRatio (the
//!     chance of a critical hit is not a fact; both lists are computed), Cud Chew's EatItem (a berry eaten again
//!     later);
//!   - the Damage step (spreadDamage, the values after Showdown's damage step that 3.2c compares; the unit that
//!     computes them calls these): Focus Sash (`damage_step`), and the item-use effects that change the HP the
//!     dealt value is capped at or the item a Pokémon holds there (Cheek Pouch's heal, Symbiosis's handover);
//!   - speed (getStat('spe'), the speed unit calls these): Choice Scarf 1.5x, Iron Ball 0.5x (`spe_modifier`).
//!
//! Rows of this kind not ported, with their status in calc/data/handler-status.json: Focus Band ('not computed':
//! its Damage-step survival is a random draw), Oran Berry and Sitrus Berry (not affecting: their only handler on
//! these events runs when they themselves are eaten, which never happens inside a damage computation); Quick Claw
//! changes only the order (a random draw in getActionSpeed's fractional priority) and goes with the speed unit
//! (U9), as paralysis did in U5.

use super::{Ev, Ported};
use crate::arith::Chain;
use crate::battle::{self, has_item, has_type, has_volatile};
use crate::damage::Ctx;
use crate::dex::{self, move_flags, PHYSICAL, SPECIAL, STATUS};
use crate::events::{Key, Ret, SUB_ITEM, SUB_VOLATILE};
use crate::input::{self, ids, Input, Mon, Sym};
use crate::planted::on as plant;

const ITEMS: &str = "data/items.ts";
const ABILITIES: &str = "data/abilities.ts";

/// The cause when the Metronome item's TryMove step would change the count before the hit (see `metronome`).
pub const CAUSE_METRONOME: &str = "the Metronome item: the move's own TryMove step changes the consecutive-use count before the hit, \
and Showdown's damage function on a copy (the reference) reads the count stored before it, so no value is exact for the move used now";
/// The cause when Symbiosis would hand an ally's item to an attacker whose Gem was just used.
pub const CAUSE_SYMBIOSIS_GEM: &str = "Symbiosis would hand the ally's item to the attacker after its Gem is used, mid-move; \
whether it can (the receiver's switch flag, the TakeItem checks) is not in the calculator's input [C12]";
/// The cause when Zoom Lens's condition (the target still moves this turn) is not in the input.
pub const CAUSE_ZOOM_LENS: &str = "Zoom Lens: whether the target still moves this turn is not in the input (hidden from this player)";
/// The cause for a Damage-step value that depends on a random draw (Focus Band).
pub const CAUSE_FOCUS_BAND: &str = "Focus Band: Showdown's Damage step draws a random number (10%) for the holder to survive at 1 HP [C12]";

macro_rules! type_item {
    ($id:literal, $ty:literal) => {
        Ported { kind: "item", id: $id, events: &["onBasePower"], file: ITEMS,
            handler: concat!("Items.", $id, ".onBasePower (", $ty, " moves 4915/4096)"),
            reads: &["mon.item", "mon.ability", "mon.volatiles:embargo", "field.pseudoWeather:magicroom"] }
    };
}

macro_rules! resist_berry {
    ($id:literal, $ty:literal) => {
        Ported { kind: "item", id: $id, events: &["onSourceModifyDamage"], file: ITEMS,
            handler: concat!("Items.", $id, ".onSourceModifyDamage (super-effective ", $ty,
                " moves 0.5x; Pokemon.eatItem with the UseItem / TryEatItem events)"),
            reads: &["mon.item", "mon.ability", "mon.hp", "mon.hpPercent", "mon.fainted", "mon.volatiles:substitute",
                "mon.volatiles:embargo", "field.pseudoWeather:magicroom", "side.active"] }
    };
}

pub static PORTED: &[Ported] = &[
    // ---- type-boosting items (onBasePowerPriority 15) ----
    type_item!("blackbelt", "Fighting"),
    type_item!("blackglasses", "Dark"),
    type_item!("charcoal", "Fire"),
    type_item!("dragonfang", "Dragon"),
    type_item!("fairyfeather", "Fairy"),
    type_item!("hardstone", "Rock"),
    type_item!("magnet", "Electric"),
    type_item!("metalcoat", "Steel"),
    type_item!("miracleseed", "Grass"),
    type_item!("mysticwater", "Water"),
    type_item!("nevermeltice", "Ice"),
    type_item!("poisonbarb", "Poison"),
    type_item!("sharpbeak", "Flying"),
    type_item!("silkscarf", "Normal"),
    type_item!("silverpowder", "Bug"),
    type_item!("softsand", "Ground"),
    type_item!("spelltag", "Ghost"),
    type_item!("twistedspoon", "Psychic"),
    // ---- category-boosting items (onBasePowerPriority 16) ----
    Ported { kind: "item", id: "muscleband", events: &["onBasePower"], file: ITEMS,
        handler: "Items.muscleband.onBasePower (physical moves 4505/4096)", reads: &["mon.item", "mon.ability"] },
    Ported { kind: "item", id: "wiseglasses", events: &["onBasePower"], file: ITEMS,
        handler: "Items.wiseglasses.onBasePower (special moves 4505/4096)", reads: &["mon.item", "mon.ability"] },
    // ---- Gem ----
    Ported { kind: "item", id: "normalgem", events: &["onSourceTryPrimaryHit"], file: ITEMS,
        handler: "Items.normalgem.onSourceTryPrimaryHit (Pokemon.useItem, then the Gem volatile: Conditions.gem.onBasePower)",
        reads: &["mon.item", "mon.ability", "mon.hp", "mon.volatiles:gem", "side.active"] },
    // ---- stat items ----
    Ported { kind: "item", id: "choiceband", events: &["onModifyAtk", "onModifyMove"], file: ITEMS,
        handler: "Items.choiceband.onModifyAtk (1.5x); onModifyMove (adds the choicelock volatile only)",
        reads: &["mon.item", "mon.ability", "mon.volatiles:dynamax"] },
    Ported { kind: "item", id: "choicespecs", events: &["onModifyMove", "onModifySpA"], file: ITEMS,
        handler: "Items.choicespecs.onModifySpA (1.5x); onModifyMove (adds the choicelock volatile only)",
        reads: &["mon.item", "mon.ability", "mon.volatiles:dynamax"] },
    Ported { kind: "item", id: "choicescarf", events: &["onModifyMove", "onModifySpe"], file: ITEMS,
        handler: "Items.choicescarf.onModifySpe (1.5x, spe_modifier, for the speed unit); onModifyMove (adds the choicelock volatile only)",
        reads: &["mon.item", "mon.ability", "mon.volatiles:dynamax"] },
    Ported { kind: "item", id: "lightball", events: &["onModifyAtk", "onModifySpA"], file: ITEMS,
        handler: "Items.lightball.onModifyAtk, onModifySpA (2x for a Pikachu)", reads: &["mon.item", "mon.ability", "mon.baseSpeciesId"] },
    Ported { kind: "item", id: "assaultvest", events: &["onModifySpD"], file: ITEMS,
        handler: "Items.assaultvest.onModifySpD (1.5x; its onDisableMove only disables status moves)",
        reads: &["mon.item", "mon.ability"] },
    // ---- final damage modifiers ----
    Ported { kind: "item", id: "lifeorb", events: &["onModifyDamage"], file: ITEMS,
        handler: "Items.lifeorb.onModifyDamage (5324/4096)", reads: &["mon.item", "mon.ability"] },
    Ported { kind: "item", id: "expertbelt", events: &["onModifyDamage"], file: ITEMS,
        handler: "Items.expertbelt.onModifyDamage (4915/4096 when super effective)", reads: &["mon.item", "mon.ability"] },
    Ported { kind: "item", id: "metronome", events: &["condition.onModifyDamage", "condition.onTryMove"], file: ITEMS,
        handler: "Items.metronome.condition.onModifyDamage (the volatile's count; 'not computed' when condition.onTryMove would change it)",
        reads: &["mon.volatiles:metronome", "mon.volatiles.move", "mon.volatiles.count", "mon.volatiles:twoturnmove",
            "mon.moveLastTurnResult", "mon.item", "mon.ability"] },
    // ---- berries (onSourceModifyDamage, the defender's) ----
    resist_berry!("babiriberry", "Steel"),
    resist_berry!("chartiberry", "Rock"),
    resist_berry!("chopleberry", "Fighting"),
    resist_berry!("cobaberry", "Flying"),
    resist_berry!("colburberry", "Dark"),
    resist_berry!("habanberry", "Dragon"),
    resist_berry!("kasibberry", "Ghost"),
    resist_berry!("kebiaberry", "Poison"),
    resist_berry!("occaberry", "Fire"),
    resist_berry!("passhoberry", "Water"),
    resist_berry!("payapaberry", "Psychic"),
    resist_berry!("rindoberry", "Grass"),
    resist_berry!("roseliberry", "Fairy"),
    resist_berry!("shucaberry", "Ground"),
    resist_berry!("tangaberry", "Bug"),
    resist_berry!("wacanberry", "Electric"),
    resist_berry!("yacheberry", "Ice"),
    Ported { kind: "item", id: "chilanberry", events: &["onSourceModifyDamage"], file: ITEMS,
        handler: "Items.chilanberry.onSourceModifyDamage (Normal moves 0.5x; Pokemon.eatItem with the UseItem / TryEatItem events)",
        reads: &["mon.item", "mon.ability", "mon.hp", "mon.hpPercent", "mon.fainted", "mon.volatiles:substitute", "side.active"] },
    // ---- accuracy ----
    Ported { kind: "item", id: "brightpowder", events: &["onModifyAccuracy"], file: ITEMS,
        handler: "Items.brightpowder.onModifyAccuracy (3686/4096)", reads: &["mon.item", "mon.ability"] },
    Ported { kind: "item", id: "widelens", events: &["onSourceModifyAccuracy"], file: ITEMS,
        handler: "Items.widelens.onSourceModifyAccuracy (4505/4096)", reads: &["mon.item", "mon.ability"] },
    Ported { kind: "item", id: "zoomlens", events: &["onSourceModifyAccuracy"], file: ITEMS,
        handler: "Items.zoomlens.onSourceModifyAccuracy (4915/4096 unless the target still moves this turn)",
        reads: &["mon.item", "mon.ability", "mon.willMove"] },
    // ---- grounding and effectiveness ----
    Ported { kind: "item", id: "airballoon", events: &["code:isGrounded"], file: "sim/pokemon.ts",
        handler: "Pokemon.isGrounded (item === 'airballoon'; battle.rs is_grounded)", reads: &["mon.item", "mon.ability"] },
    Ported { kind: "item", id: "ironball", events: &["code:isGrounded", "onEffectiveness", "onModifySpe"], file: ITEMS,
        handler: "Items.ironball.onEffectiveness, onModifySpe (0.5x, spe_modifier, for the speed unit); Pokemon.isGrounded",
        reads: &["mon.item", "mon.ability", "mon.types", "mon.addedType", "mon.volatiles:ingrain", "mon.volatiles:smackdown",
            "field.pseudoWeather:gravity"] },
    // ---- no change to the reported values ----
    Ported { kind: "item", id: "kingsrock", events: &["onModifyMove"], file: ITEMS,
        handler: "Items.kingsrock.onModifyMove (adds a 10% flinch secondary only)", reads: &["mon.item"] },
    Ported { kind: "item", id: "scopelens", events: &["onModifyCritRatio"], file: ITEMS,
        handler: "Items.scopelens.onModifyCritRatio (the critical-hit chance only)", reads: &["mon.item"] },
    Ported { kind: "item", id: "leek", events: &["onModifyCritRatio"], file: ITEMS,
        handler: "Items.leek.onModifyCritRatio (the critical-hit chance only)", reads: &["mon.item", "mon.baseSpeciesId"] },
    // ---- the Damage step (the dealt values) ----
    Ported { kind: "item", id: "focussash", events: &["onDamage"], file: ITEMS,
        handler: "Items.focussash.onDamage (Damage step: damage_step; the getDamage values are unchanged)",
        reads: &["mon.item", "mon.ability", "mon.hp", "mon.maxhp"] },
    // ---- ability rows of the item-use events (U6: decisions.md, "Phase 3 item-use events (U6)") ----
    Ported { kind: "ability", id: "unnerve", events: &["onFoeTryEatItem"], file: ABILITIES,
        handler: "Abilities.unnerve.onFoeTryEatItem (a foe's berry is not eaten; effectState.unnerved is set by its onStart)",
        reads: &["mon.ability", "mon.volatiles:gastroacid", "mon.fainted", "mon.hp", "side.active"] },
    Ported { kind: "ability", id: "cheekpouch", events: &["onEatItem"], file: ABILITIES,
        handler: "Abilities.cheekpouch.onEatItem (heals after the berry: only the Damage step's HP cap changes)",
        reads: &["mon.ability", "mon.hp", "mon.maxhp"] },
    Ported { kind: "ability", id: "cudchew", events: &["onEatItem"], file: ABILITIES,
        handler: "Abilities.cudchew.onEatItem (remembers the berry for later only)", reads: &["mon.ability"] },
    Ported { kind: "ability", id: "symbiosis", events: &["onAllyAfterUseItem"], file: ABILITIES,
        handler: "Abilities.symbiosis.onAllyAfterUseItem (hands its item over: 'not computed' for an attacker's Gem, \
only the Damage step's item changes after a defender's berry)",
        reads: &["mon.ability", "mon.item", "side.active"] },
];

/// One ported item handler on a numeric event.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum I {
    /// a type-boosting item: the move type index it boosts
    TypeBoost(i32),
    /// Muscle Band (physical) / Wise Glasses (special): the category
    CategoryBoost(u8),
    ChoiceBand,
    ChoiceSpecs,
    LightBall,
    AssaultVest,
    LifeOrb,
    ExpertBelt,
    /// the Metronome item's volatile with its (unchanged) count
    Metronome(i32),
    /// a resist berry (the move type index it halves, true when it needs a super-effective hit) on the defender
    Berry(i32, bool),
    BrightPowder,
    WideLens,
    ZoomLens,
    IronBall,
}

fn type_idx(name: &str) -> i32 {
    dex::TYPE_NAMES.iter().position(|t| *t == name).unwrap_or_else(|| panic!("type {} is in the type chart", name)) as i32
}

fn ty(name: &str) -> Sym {
    input::sym_of(name).unwrap_or_else(|| panic!("type {} is in the dictionary", name))
}

/// The 17 type-boosting items and the type each boosts (data/items.ts; the scenarios check each against the
/// reference with a move of that type).
fn type_boost_of(item: Sym) -> Option<&'static str> {
    const T: &[(Sym, &str)] = &[
        (ids::BLACKBELT, "Fighting"), (ids::BLACKGLASSES, "Dark"), (ids::CHARCOAL, "Fire"), (ids::DRAGONFANG, "Dragon"),
        (ids::FAIRYFEATHER, "Fairy"), (ids::HARDSTONE, "Rock"), (ids::MAGNET, "Electric"), (ids::METALCOAT, "Steel"),
        (ids::MIRACLESEED, "Grass"), (ids::MYSTICWATER, "Water"), (ids::NEVERMELTICE, "Ice"), (ids::POISONBARB, "Poison"),
        (ids::SHARPBEAK, "Flying"), (ids::SILKSCARF, "Normal"), (ids::SILVERPOWDER, "Bug"), (ids::SOFTSAND, "Ground"),
        (ids::SPELLTAG, "Ghost"), (ids::TWISTEDSPOON, "Psychic"),
    ];
    T.iter().find(|(i, _)| *i == item).map(|(_, t)| *t)
}

/// The 17 resist berries and Chilan Berry: (type halved, needs a super-effective hit).
fn berry_of(item: Sym) -> Option<(&'static str, bool)> {
    const B: &[(Sym, &str)] = &[
        (ids::BABIRIBERRY, "Steel"), (ids::CHARTIBERRY, "Rock"), (ids::CHOPLEBERRY, "Fighting"), (ids::COBABERRY, "Flying"),
        (ids::COLBURBERRY, "Dark"), (ids::HABANBERRY, "Dragon"), (ids::KASIBBERRY, "Ghost"), (ids::KEBIABERRY, "Poison"),
        (ids::OCCABERRY, "Fire"), (ids::PASSHOBERRY, "Water"), (ids::PAYAPABERRY, "Psychic"), (ids::RINDOBERRY, "Grass"),
        (ids::ROSELIBERRY, "Fairy"), (ids::SHUCABERRY, "Ground"), (ids::TANGABERRY, "Bug"), (ids::WACANBERRY, "Electric"),
        (ids::YACHEBERRY, "Ice"),
    ];
    if item == ids::CHILANBERRY {
        return Some(("Normal", false));
    }
    B.iter().find(|(i, _)| *i == item).map(|(_, t)| (*t, true))
}

/// Showdown's `!!pokemon.hp` (exact HP when known, else the HP shown, which is 0 exactly when the HP is 0).
fn has_hp(m: &Mon) -> bool {
    match m.hp {
        Some(h) => h > 0,
        None => m.hp_percent.unwrap_or(0) > 0,
    }
}

/// The active Pokémon of side `s` that are not fainted and have HP (`Side.allies()` / `Pokemon.foes()`).
fn standing(input: &Input, s: usize) -> Vec<(usize, &Mon)> {
    (0..battle::side(input, s).active.len())
        .filter_map(|p| battle::active_mon(input, s, p).map(|m| (p, m)))
        .filter(|(_, m)| !m.fainted && has_hp(m))
        .collect()
}

/// The Normal Gem is used in the TryPrimaryHit step (onSourceTryPrimaryHit, the attacker's item): `target !==
/// source`, a move that is not Status, without the `pledgecombo` flag (no move in the pinned data has it), of the
/// Normal type, and `source.useItem()` (the attacker has HP or the item is a Gem, is active, holds it; the UseItem
/// event has no handler a Gem holder can have). runEvent skips the item while its holder ignores items.
pub fn gem_used(ctx: &Ctx) -> bool {
    let a = ctx.attacker;
    if !has_item(ctx.input, a, ids::NORMALGEM) || ctx.att == ctx.tgt {
        return false;
    }
    ctx.mv.category != STATUS && ctx.mv.type_idx >= 0 && dex::TYPE_NAMES[ctx.mv.type_idx as usize] == "Normal"
}

/// After a used Gem, AfterUseItem runs Symbiosis on a standing ally (its onAllyAfterUseItem; the attacker's own
/// Symbiosis takes from the attacker itself, which then holds nothing, and does nothing): if that ally holds an
/// item, it would be handed to the attacker mid-move, and the handover depends on what the input does not have
/// (the attacker's switch flag; TakeItem). Err(cause) then.
fn symbiosis_after_gem(ctx: &Ctx) -> Result<(), String> {
    let (s, pos) = ctx.att;
    for (p, m) in standing(ctx.input, s) {
        if p != pos && battle::has_ability(m, ids::SYMBIOSIS) && !m.item.is_empty() {
            return Err(CAUSE_SYMBIOSIS_GEM.to_string());
        }
    }
    Ok(())
}

/// The cause when a berry eaten in the hit makes Symbiosis hand the ally's Focus Sash or Focus Band to the target
/// before the Damage step (merge of U6 and U8).
pub const CAUSE_SYMBIOSIS_BERRY: &str = "Symbiosis would hand the ally's Focus Sash or Focus Band to the target after its berry is \
     eaten in the hit, before the Damage step; the handover depends on what the input does not hold (the target's \
     switch flag; TakeItem)";

/// After a resist berry or Chilan Berry is eaten in the hit (`berry_eaten`), AfterUseItem runs Symbiosis on a
/// standing ally of the target (onAllyAfterUseItem; the target's own Symbiosis takes from the target, which holds
/// nothing now, and does nothing). The handed item changes a dealt value only through the Damage step: Focus Band
/// (always) or Focus Sash (when the target is at full HP, `hp` after Cheek Pouch). Err(cause) then; any other item
/// changes no value the calculator reports (merge of U6 and U8).
pub fn symbiosis_after_berry(ctx: &Ctx, hp: i64, maxhp: i64) -> Result<(), String> {
    let (s, pos) = ctx.tgt;
    for (p, m) in standing(ctx.input, s) {
        if p == pos || !battle::has_ability(m, ids::SYMBIOSIS) {
            continue;
        }
        if m.item == ids::FOCUSBAND || (m.item == ids::FOCUSSASH && hp >= maxhp) {
            return Err(CAUSE_SYMBIOSIS_BERRY.to_string());
        }
    }
    Ok(())
}

/// The attacker's item as getDamage sees it (BasePower, ModifyAtk / ModifySpA, ModifyDamage): a Normal Gem used in
/// the TryPrimaryHit step is gone. Accuracy is computed before that step and sees the item it held.
pub fn attacker_item(ctx: &Ctx) -> Result<Sym, String> {
    if gem_used(ctx) {
        symbiosis_after_gem(ctx)?;
        return Ok(Sym::EMPTY);
    }
    Ok(ctx.attacker.item)
}

/// `pokemon.volatiles['dynamax']` (no Dynamax in Champions; the row is 'not computed' if it ever were present).
fn dynamaxed(m: &Mon) -> bool {
    battle::opt_sym("dynamax").map_or(false, |d| has_volatile(m, d))
}

/// `pokemon.baseSpecies.baseSpecies === 'Pikachu'`: Pikachu is the only species of that base in the pinned
/// Champions data (calc/core/tests checks it), so the base species id 'pikachu'.
fn is_pikachu(m: &Mon) -> bool {
    m.base_species_id == ids::PIKACHU
}

/// The Metronome item's volatile (its onModifyDamage), with the count its onTryMove (priority -2, run by the move
/// before damage, not by the reference) would leave: `!pokemon.hasItem('metronome')` removes the volatile; a
/// repeated move after a move that worked counts up; a two-turn move counts 1 or up; anything else resets to 0.
/// The reference reads the stored count; the value is exact only when the step leaves it unchanged (with no
/// item, unchanged means a stored count of 0: the boost is 4096/4096).
fn metronome(ctx: &Ctx) -> Result<Option<i32>, String> {
    let a = ctx.attacker;
    let v = match battle::volatile(a, ids::METRONOME) {
        Some(v) => v,
        None => return Ok(None),
    };
    let stored = v.count.ok_or_else(|| "the Metronome item's volatile without its count in the input".to_string())?;
    let next = if !has_item(ctx.input, a, ids::METRONOME) {
        0
    } else if v.r#move == ctx.mv.id && a.move_last_turn_result == Some(1) {
        stored + 1
    } else if has_volatile(a, ids::TWOTURNMOVE) {
        if v.r#move != ctx.mv.id { 1 } else { stored + 1 }
    } else {
        0
    };
    if next != stored {
        return Err(CAUSE_METRONOME.to_string());
    }
    Ok(Some(stored))
}

/// The item handlers present for an event.
pub fn listeners(ctx: &Ctx, ev: Ev, out: &mut Vec<(Key, super::H)>) -> Result<(), String> {
    let push = |out: &mut Vec<(Key, super::H)>, k: Key, i: I| out.push((k, super::H::Item(i)));
    let input = ctx.input;
    let a = ctx.attacker;
    let t = ctx.target;
    let item_k = |p: i64| Key::new(p, true, SUB_ITEM);
    match ev {
        Ev::BasePower => {
            let item = attacker_item(ctx)?;
            if gem_used(ctx) && !has_volatile(a, ids::GEM) && !plant(601) {
                // the Gem volatile added by the used Gem (Conditions.gem.onBasePower, priority 14)
                out.push((Key::new(14, true, crate::events::SUB_VOLATILE), super::H::Cond(super::conditions::C::Gem)));
            }
            if !item.is_empty() && !battle::ignoring_item(input, a) {
                if let Some(tn) = type_boost_of(item) {
                    push(out, item_k(15), I::TypeBoost(type_idx(tn)));
                } else if item == ids::MUSCLEBAND {
                    push(out, item_k(16), I::CategoryBoost(PHYSICAL));
                } else if item == ids::WISEGLASSES {
                    push(out, item_k(16), I::CategoryBoost(SPECIAL));
                }
            }
        }
        Ev::ModifyAtk | Ev::ModifySpA => {
            let item = attacker_item(ctx)?;
            if !item.is_empty() && !battle::ignoring_item(input, a) {
                if item == ids::CHOICEBAND && ev == Ev::ModifyAtk {
                    push(out, item_k(1), I::ChoiceBand);
                } else if item == ids::CHOICESPECS && ev == Ev::ModifySpA {
                    push(out, item_k(1), I::ChoiceSpecs);
                } else if item == ids::LIGHTBALL {
                    push(out, item_k(1), I::LightBall);
                }
            }
        }
        Ev::ModifySpD => {
            if has_item(input, t, ids::ASSAULTVEST) && !plant(605) {
                push(out, item_k(1), I::AssaultVest);
            }
        }
        Ev::ModifyDef => {}
        Ev::ModifyDamage => {
            let item = attacker_item(ctx)?;
            if !item.is_empty() && !battle::ignoring_item(input, a) {
                if item == ids::LIFEORB {
                    push(out, item_k(0), I::LifeOrb);
                } else if item == ids::EXPERTBELT {
                    push(out, item_k(0), I::ExpertBelt);
                }
            }
            if let Some(count) = metronome(ctx)? {
                push(out, Key::new(0, true, SUB_VOLATILE), I::Metronome(count));
            }
            if !battle::ignoring_item(input, t) {
                if let Some((tn, se)) = berry_of(t.item) {
                    push(out, item_k(0), I::Berry(type_idx(tn), se));
                }
            }
        }
        Ev::ModifyAccuracy => {
            // the defender's onModifyAccuracy, the attacker's onSourceModifyAccuracy (both priority -2); the
            // attacker's item before the TryPrimaryHit step (accuracy comes first)
            if has_item(input, t, ids::BRIGHTPOWDER) {
                push(out, item_k(-2), I::BrightPowder);
            }
            if has_item(input, a, ids::WIDELENS) {
                push(out, item_k(-2), I::WideLens);
            }
            if has_item(input, a, ids::ZOOMLENS) {
                if t.will_move.is_none() {
                    return Err(CAUSE_ZOOM_LENS.to_string());
                }
                push(out, item_k(-2), I::ZoomLens);
            }
        }
        Ev::Effectiveness(_) => {
            if has_item(input, t, ids::IRONBALL) && !plant(608) {
                push(out, item_k(0), I::IronBall);
            }
        }
    }
    Ok(())
}

/// `Pokemon.eatItem()` for the defender's berry, called by its own onSourceModifyDamage: it holds the item, has HP,
/// is active; the UseItem event (no handler a berry holder can have) and the TryEatItem event: the holder's own
/// item and ability (no TryEatItem handler of a resist berry; Ripen's only adds a message and Berserk's returns true
/// for every item that is not a healing berry: ported / reviewed in U7, checked at the U6-U8 merge), and every
/// standing foe's onFoeTryEatItem: Unnerve
/// (`return !this.effectState.unnerved`; the flag is set by its onStart when it comes in or gets the ability and
/// cleared only by its onEnd, when the ability ends or is suppressed, and runEvent skips a suppressed ability).
fn eat_item(ctx: &Ctx) -> bool {
    let t = ctx.target;
    if t.item.is_empty() || !has_hp(t) {
        return false;
    }
    let foe_side = 1 - ctx.tgt.0;
    let unnerved = standing(ctx.input, foe_side).iter().any(|(_, m)| battle::has_ability(m, ids::UNNERVE));
    if unnerved && !plant(604) {
        return false;
    }
    true
}

/// Whether the defender's berry is eaten in this hit (its onSourceModifyDamage condition and Pokemon.eatItem), for
/// the abilities that react to it (Ripen, unit U7) and the Damage step (Cheek Pouch's heal, Symbiosis's handover).
pub fn berry_eaten(ctx: &Ctx) -> bool {
    let t = ctx.target;
    if battle::ignoring_item(ctx.input, t) {
        return false;
    }
    match berry_of(t.item) {
        Some((tn, se)) => berry_triggers(ctx, type_idx(tn), se) && eat_item(ctx),
        None => false,
    }
}

/// The berry's own condition: the ActiveMove's type, a super-effective hit (`target.getMoveHitData(move).typeMod >
/// 0`, the clamped type multiplier) for the resist berries, and not a hit into a substitute (`target.volatiles
/// ['substitute'] && !move.flags['bypasssub'] && !move.infiltrates`).
fn berry_triggers(ctx: &Ctx, type_i: i32, needs_se: bool) -> bool {
    if ctx.mv.type_idx != type_i {
        return false;
    }
    if needs_se && !(ctx.type_mod > 0) && !plant(603) {
        return false;
    }
    let hit_sub = has_volatile(ctx.target, ids::SUBSTITUTE) && ctx.mv.flags & move_flags::BYPASSSUB == 0 && !ctx.mv.infiltrates;
    !hit_sub
}

pub fn apply(ctx: &Ctx, ev: Ev, i: &I, relay: i64, chain: &mut Chain) -> Ret {
    let _ = relay;
    match i {
        I::TypeBoost(type_i) => {
            if ctx.mv.type_idx == *type_i {
                if plant(602) {
                    chain.chain(4505, 4096);
                } else {
                    chain.chain(4915, 4096);
                }
            }
            Ret::Same
        }
        I::CategoryBoost(cat) => {
            // `move.category`: the ActiveMove's category
            if ctx.mv.category == *cat {
                chain.chain(4505, 4096);
            }
            Ret::Same
        }
        I::ChoiceBand | I::ChoiceSpecs => {
            if !dynamaxed(ctx.attacker) {
                chain.chain_f(1.5, 1.0);
            }
            Ret::Same
        }
        I::LightBall => {
            if is_pikachu(ctx.attacker) || plant(609) {
                chain.chain_f(2.0, 1.0);
            }
            Ret::Same
        }
        I::AssaultVest => {
            chain.chain_f(1.5, 1.0);
            Ret::Same
        }
        I::LifeOrb => {
            chain.chain(5324, 4096);
            Ret::Same
        }
        I::ExpertBelt => {
            if ctx.type_mod > 0 || plant(606) {
                chain.chain(4915, 4096);
            }
            Ret::Same
        }
        I::Metronome(count) => {
            const DMG_MOD: [i64; 6] = [4096, 4915, 5734, 6553, 7372, 8192];
            let n = ((*count).clamp(0, 5) + if plant(610) { 1 } else { 0 }).min(5) as usize;
            chain.chain(DMG_MOD[n], 4096);
            Ret::Same
        }
        I::Berry(type_i, se) => {
            if berry_triggers(ctx, *type_i, *se) && eat_item(ctx) {
                chain.chain_f(0.5, 1.0);
            }
            Ret::Same
        }
        I::BrightPowder => {
            // `if (typeof accuracy !== 'number') return;` (only numeric accuracies reach this event here)
            chain.chain(3686, 4096);
            Ret::Same
        }
        I::WideLens => {
            if !plant(607) {
                chain.chain(4505, 4096);
            }
            Ret::Same
        }
        I::ZoomLens => {
            // `!this.queue.willMove(target)`; the listener made the answer 'not computed' when it is not in the input
            if ctx.target.will_move == Some(0) {
                chain.chain(4915, 4096);
            }
            Ret::Same
        }
        I::IronBall => {
            if let Ev::Effectiveness(_) = ev {
                let t = ctx.target;
                if has_volatile(t, ids::INGRAIN) || has_volatile(t, ids::SMACKDOWN) || battle::has_pseudo_weather(ctx.input, ids::GRAVITY) {
                    return Ret::Same;
                }
                if ctx.mv.type_idx >= 0 && dex::TYPE_NAMES[ctx.mv.type_idx as usize] == "Ground" && has_type(t, ty("Flying")) {
                    return Ret::Value(0);
                }
            }
            Ret::Same
        }
    }
}

/// Focus Sash in the Damage step (Battle.spreadDamage's runEvent('Damage'), for the unit that computes the dealt
/// values): `target.hp === target.maxhp && damage >= target.hp && effect.effectType === 'Move'` and
/// `target.useItem()` (HP, active, holding it; no UseItem handler) gives `target.hp - 1`. `damage` is the value
/// spreadDamage passes (getDamage's, at least 1). Ok(None) when Focus Sash does not act; Err(cause) when the
/// holder's HP is not known; Err(CAUSE_FOCUS_BAND) for Focus Band, whose survival is a random draw.
pub fn damage_step(input: &Input, target: &Mon, damage: i64) -> Result<Option<i64>, String> {
    if has_item(input, target, ids::FOCUSBAND) {
        return Err(CAUSE_FOCUS_BAND.to_string());
    }
    if !has_item(input, target, ids::FOCUSSASH) {
        return Ok(None);
    }
    let (hp, maxhp) = match (target.hp, target.maxhp) {
        (Some(h), Some(m)) => (h as i64, m as i64),
        _ => return Err(crate::damage::CAUSE_STATS_UNKNOWN.to_string()),
    };
    if hp > 0 && hp == maxhp && damage >= hp {
        return Ok(Some(hp - 1));
    }
    Ok(None)
}

/// The speed items' onModifySpe (for the speed unit's getStat('spe')): Choice Scarf `chainModify(1.5)` (not while
/// Dynamaxed), Iron Ball `chainModify(0.5)`, each skipped while the holder ignores items. Neither handler has a
/// priority (0), and a Pokémon holds one item.
pub fn spe_modifier(input: &Input, m: &Mon) -> Option<f64> {
    if has_item(input, m, ids::CHOICESCARF) && !dynamaxed(m) {
        return Some(1.5);
    }
    if has_item(input, m, ids::IRONBALL) {
        return Some(0.5);
    }
    None
}
