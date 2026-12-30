//! The pieces of Showdown's Pokemon, Side and Field the handlers read, ported from the pinned commit
//! (sim/pokemon.ts `ignoringAbility`, `ignoringItem`, `hasAbility`, `hasItem`, `getTypes`, `hasType`,
//! `isGrounded`, `isSemiInvulnerable`, `effectiveWeather`; sim/field.ts `effectiveWeather`, `suppressingWeather`;
//! sim/battle.ts `suppressingAbility`) (added in U5).
//!
//! Every function reads the calculator's input only. A part of a Showdown function that tests an id the pinned
//! Champions data does not have (an ability, item or move that cannot be in a Champions battle, so the battle and
//! the input can never hold it) is noted where it is left out; `opt_sym` returns None for such an id, so the
//! test is skipped exactly when it could never be true.

use crate::dex::{self, ability_flags};
use crate::input::{self, ids, opt_sym, ty, Input, Mon, Side, Sym};

/// A dictionary id that may not be in the dictionary (None when the pinned data has no such id).
pub fn opt_sym(s: &str) -> Option<Sym> {
    input::sym_of(s).filter(|x| x.0 > 0)
}

pub fn side(input: &Input, s: usize) -> &Side {
    if s == 0 {
        &input.sides.p1
    } else {
        &input.sides.p2
    }
}

/// The Pokémon in an active slot (side 0 = p1, position 0 = a).
pub fn active_mon(input: &Input, s: usize, pos: usize) -> Option<&Mon> {
    let sd = side(input, s);
    match sd.active.get(pos) {
        Some(Some(i)) if *i >= 0 => sd.mons.get(*i as usize),
        _ => None,
    }
}

/// Every Pokémon in an active slot: (side, position, mon).
pub fn actives(input: &Input) -> impl Iterator<Item = (usize, usize, &Mon)> {
    slots(input).filter_map(move |(s, pos)| active_mon(input, s, pos).map(|m| (s, pos, m)))
}

/// Every active slot, empty ones included: (side, position).
pub fn slots(input: &Input) -> impl Iterator<Item = (usize, usize)> {
    let (a, b) = (side(input, 0).active.len(), side(input, 1).active.len());
    (0..a).map(|p| (0, p)).chain((0..b).map(|p| (1, p)))
}

pub fn has_volatile(m: &Mon, id: Sym) -> bool {
    id.0 > 0 && m.volatiles.iter().any(|v| v.id == id)
}

pub fn volatile<'a>(m: &'a Mon, id: Sym) -> Option<&'a input::Volatile> {
    if id.0 <= 0 {
        return None;
    }
    m.volatiles.iter().find(|v| v.id == id)
}

pub fn has_pseudo_weather(input: &Input, id: Sym) -> bool {
    id.0 > 0 && input.field.pseudo_weather.iter().any(|p| p.id == id)
}

pub fn has_side_condition(sd: &Side, id: Sym) -> bool {
    id.0 > 0 && sd.conditions.iter().any(|c| c.id == id)
}

/// `Pokemon.ignoringAbility()` for an active Pokémon. Left out: the Ability Shield item and the Neutralizing
/// Gas ability are not in the pinned Champions data (the Neutralizing Gas loop is the only place the
/// 'commanding' volatile changes it).
pub fn ignoring_ability(m: &Mon) -> bool {
    let bits = dex::ability_bits(m.ability);
    if bits & ability_flags::NOTRANSFORM != 0 && m.transformed {
        return true;
    }
    if bits & ability_flags::CANTSUPPRESS != 0 {
        return false;
    }
    if has_volatile(m, ids::GASTROACID) {
        return true;
    }
    // (calc/core/tests/conditions.rs checks the pinned dictionary has neither id, so a new pin with them fails)
    false
}

/// `Pokemon.ignoringItem()` for an active Pokémon (no Fling here). Left out: no item in the pinned Champions data
/// is a Primal Orb or has `ignoreKlutz`, and Embargo is not in it.
pub fn ignoring_item(input: &Input, m: &Mon) -> bool {
    if let Some(e) = opt_sym!("embargo") {
        if has_volatile(m, e) {
            return true;
        }
    }
    if has_pseudo_weather(input, ids::MAGICROOM) {
        return true;
    }
    has_ability(m, ids::KLUTZ)
}

/// `Pokemon.hasAbility(id)`.
pub fn has_ability(m: &Mon, id: Sym) -> bool {
    id.0 > 0 && m.ability == id && !ignoring_ability(m)
}

/// Showdown's `!!pokemon.hp` for a Pokémon on the field (the exact HP when known, else the HP shown, which is 0
/// exactly when the HP is 0).
pub fn has_hp(m: &Mon) -> bool {
    match m.hp {
        Some(h) => h > 0,
        None => m.hp_percent.unwrap_or(0) > 0,
    }
}

/// `target.hp >= target.maxhp` (Multiscale): exactly when the shown percentage is 100 (floor(100 hp / maxhp)).
pub fn full_hp(m: &Mon) -> bool {
    match (m.hp, m.maxhp) {
        (Some(hp), Some(maxhp)) => hp >= maxhp,
        _ => m.hp_percent == Some(100),
    }
}

/// `Pokemon.hasItem(id)`.
pub fn has_item(input: &Input, m: &Mon, id: Sym) -> bool {
    id.0 > 0 && m.item == id && !ignoring_item(input, m)
}

/// `Pokemon.getTypes()` with the Type event's handlers ported so far (Roost's, U8; Arceus's and Silvally's cannot
/// be present): the types, ['Normal'] if there are none (gen >= 5),
/// then the added type. `with_added = false` is `getTypes(true)`.
pub fn types_of(m: &Mon, with_added: bool, plant_ignore_added: bool) -> impl Iterator<Item = Sym> + '_ {
    // Roost's volatile (U8): its onType removes Flying (`types.filter(type => type !== 'Flying')`) before the
    // 'Normal' fallback, so a pure Flying type is Normal while it roosts
    let gone = if has_volatile(m, ids::ROOST) && !crate::planted::on(801) { Some(ty!("Flying")) } else { None };
    let own = m.types.iter().copied().filter(move |x| Some(*x) != gone);
    let none = own.clone().next().is_none();
    let normal = if none { Some(ty!("Normal")) } else { None };
    let added = if with_added && !m.added_type.is_empty() && !plant_ignore_added { Some(m.added_type) } else { None };
    own.chain(normal).chain(added)
}

pub fn has_type(m: &Mon, ty: Sym) -> bool {
    types_of(m, true, false).any(|t| t == ty)
}

/// `Pokemon.isSemiInvulnerable()`. Left out: Shadow Force and Sky Drop are not in the pinned Champions data.
pub fn is_semi_invulnerable(m: &Mon) -> bool {
    [ids::FLY, ids::BOUNCE, ids::DIVE, ids::DIG, ids::PHANTOMFORCE].iter().any(|&v| has_volatile(m, v))
}

/// `Pokemon.isGrounded(negateImmunity)`: Some(true) grounded, Some(false) not, None for Levitate (Showdown's
/// `null`, falsy). `suppressing_ability` is `battle.suppressingAbility(this)` (Mold Breaker and the like).
/// Left out: Telekinesis is not in the pinned Champions data.
pub fn is_grounded(input: &Input, m: &Mon, negate_immunity: bool, suppressing_ability: bool) -> Option<bool> {
    if has_pseudo_weather(input, ids::GRAVITY) {
        return Some(true);
    }
    if has_volatile(m, ids::INGRAIN) {
        return Some(true);
    }
    if has_volatile(m, ids::SMACKDOWN) {
        return Some(true);
    }
    let item = if ignoring_item(input, m) { Sym::EMPTY } else { m.item };
    if item == ids::IRONBALL {
        return Some(true);
    }
    let flying = ty!("Flying");
    let roost_unknown = has_volatile(m, ids::ROOST) && opt_sym!("???").map_or(false, |u| has_type(m, u));
    if !negate_immunity && has_type(m, flying) && !roost_unknown {
        return Some(false);
    }
    if (has_ability(m, ids::LEVITATE) || has_ability(m, ids::EELEVATE)) && !suppressing_ability {
        return None;
    }
    if has_volatile(m, ids::MAGNETRISE) {
        return Some(false);
    }
    Some(item != ids::AIRBALLOON)
}

/// `Field.suppressingWeather()`: an active Pokémon that has not fainted holds an ability with `suppressWeather`
/// (Cloud Nine) that it is not ignoring (`abilityState.ending` is only set while an ability is being removed,
/// never at a point the calculator is asked about).
pub fn suppressing_weather(input: &Input) -> bool {
    let suppresses = |m: &Mon| {
        dex::ability_bits(m.ability) & ability_flags::SUPPRESS_WEATHER != 0 && !m.fainted && !ignoring_ability(m)
    };
    let on_side = |s: usize| (0..side(input, s).active.len()).any(|pos| active_mon(input, s, pos).is_some_and(suppresses));
    on_side(0) || on_side(1)
}

/// `Field.effectiveWeather()`.
pub fn field_effective_weather(input: &Input) -> Sym {
    if input.field.weather.is_empty() || suppressing_weather(input) {
        Sym::EMPTY
    } else {
        input.field.weather
    }
}

/// `Pokemon.effectiveWeather(sourceEffect)` as a weather handler or a move calls it (the source effect is then a
/// Weather or a Move). `active` is `battle.activePokemon` (the attacker). Left out: Utility Umbrella is not in
/// the pinned Champions data.
pub fn mon_effective_weather(input: &Input, _m: &Mon, active: Option<&Mon>) -> Sym {
    let weather = field_effective_weather(input);
    if let Some(a) = active {
        if has_ability(a, ids::MEGASOL) {
            return ids::SUNNYDAY;
        }
    }
    weather
}

/// Whether two sides are the same or allies (`Side.hasAlly`: doubles has no ally sides).
pub fn same_side(a: usize, b: usize) -> bool {
    a == b
}
