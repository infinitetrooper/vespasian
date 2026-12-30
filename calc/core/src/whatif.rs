//! (U12, check 3.7) The what-if inputs of the C10 fact groups, in Rust: a line-by-line port of
//! engine/src/calc/whatif.js (U10), which stays as the JavaScript form the tests compare this one with
//! (engine/test/calc_rustfacts.test.js: the same input, or the same 'not computed' cause, on every what-if of real
//! game states). It works on the calculator's input only (a clone of it), never on a battle. The Showdown data it
//! needs (species types, weight, first ability; which abilities and items react to a weather, terrain or stat
//! change; which abilities have an End or a Start handler) is read by engine/src/calc/factdata.js from the pinned
//! Dex with whatif.js's own rules and loaded once per process (facts::load_data), so both forms read the same data.
//!
//!   place_in(input, side, index, pos) -> Ok(Placed::Input | Placed::NotComputed(cause)) | Err(error)
//!   mega_evolve(input, side, index)     the same
//!   choose_pos(input, side)             the first active position that is empty or holds a fainted Pokémon, else 0
//!   standing(m), ability_suppressed(input, side, index)
//! A JS `throw` (a what-if that cannot be asked) is an Err here; the binding throws it.
//!
//! Every read of a Pokémon's stored stats or spread here runs outside any tracked computation (track.rs READ_SITES
//! lists `clear_leaving` and `mega_evolve`; both check that no tracking is on).

use crate::facts::FactData;
use crate::hidden::spread_stats;
use crate::input::{ids, Boosts, Input, Mon, Side, Stats, Sym};
use crate::track;

pub enum Placed {
    Input(Input),
    NotComputed(String),
}

fn side_mut(input: &mut Input, s: usize) -> &mut Side {
    if s == 0 {
        &mut input.sides.p1
    } else {
        &mut input.sides.p2
    }
}

fn side(input: &Input, s: usize) -> &Side {
    if s == 0 {
        &input.sides.p1
    } else {
        &input.sides.p2
    }
}

/// whatif.js `standing`: not fainted, and HP above 0 (the shown percentage when the exact HP is hidden).
pub fn standing(m: &Mon) -> bool {
    !m.fainted && match m.hp {
        None => m.hp_percent != Some(0),
        Some(h) => h > 0,
    }
}

fn active_index(sd: &Side, pos: usize) -> Option<usize> {
    match sd.active.get(pos) {
        Some(Some(k)) => Some(*k as usize),
        _ => None,
    }
}

fn is_active(sd: &Side, k: usize) -> bool {
    sd.active.iter().any(|x| *x == Some(k as i32))
}

pub fn choose_pos(input: &Input, s: usize) -> usize {
    let sd = side(input, s);
    for i in 0..sd.active.len() {
        match active_index(sd, i) {
            None => return i,
            Some(k) => {
                if sd.mons.get(k).map_or(true, |m| !standing(m)) {
                    return i;
                }
            }
        }
    }
    0
}

fn has_vol(m: &Mon, id: Sym) -> bool {
    m.volatiles.iter().any(|v| v.id == id)
}

/// whatif.js `abilitySuppressed` of the Pokémon at sheet index `k` of side `s` (Gastro Acid, or an active, standing,
/// not suppressed Neutralizing Gas on the field other than itself).
pub fn ability_suppressed(input: &Input, s: usize, k: usize) -> bool {
    let m = &side(input, s).mons[k];
    if has_vol(m, ids::GASTROACID) {
        return true;
    }
    for s2 in 0..2 {
        let sd = side(input, s2);
        for x in sd.active.iter().flatten() {
            let k2 = *x as usize;
            if s2 == s && k2 == k {
                continue;
            }
            let o = &sd.mons[k2];
            if standing(o) && o.ability == ids::NEUTRALIZINGGAS && !has_vol(o, ids::GASTROACID) {
                return true;
            }
        }
    }
    false
}

/// whatif.js `shown`: the percentage and mark Showdown shows the other player.
fn shown(hp: i32, maxhp: i32) -> (i32, Sym) {
    if hp == 0 {
        return (0, Sym::EMPTY);
    }
    let mut pct = ((100.0 * hp as f64) / maxhp as f64).floor() as i32;
    if pct == 0 {
        pct = 1;
    }
    let mark = if pct == 20 {
        if hp * 5 > maxhp { ids::Y } else { ids::R }
    } else if pct == 50 {
        if hp * 2 > maxhp { ids::G } else { ids::Y }
    } else {
        Sym::EMPTY
    };
    (pct, mark)
}

fn spread_six(m: &Mon) -> Option<(Sym, [i32; 6])> {
    track::assert_idle().expect("the what-ifs run between computations");
    m.spread.as_ref().map(|sp| (sp.nature, [sp.evs.hp, sp.evs.atk, sp.evs.def, sp.evs.spa, sp.evs.spd, sp.evs.spe]))
}

/// clearVolatile of a Pokémon leaving the field plus switchIn's resets of it (whatif.js clearLeaving); Some(cause)
/// when it cannot be made exact.
fn clear_leaving(m: &mut Mon, data: &FactData, extra: &[String]) -> Result<Option<String>, String> {
    track::assert_idle()?;
    m.boosts = Boosts { atk: 0, def: 0, spa: 0, spd: 0, spe: 0, accuracy: 0, evasion: 0 };
    m.ability = m.base_ability;
    m.transformed = false;
    m.volatiles = Vec::new();
    m.move_last_turn_result = None;
    m.attacked_by = Vec::new();
    m.hurt_this_turn = false;
    m.newly_switched = true;
    m.times_attacked = 0;
    m.stats_raised_this_turn = false;
    m.stats_lowered_this_turn = false;
    m.will_move = Some(0);
    let sp = data.species(m.base_species_id, extra).ok_or_else(|| format!("whatif: unknown species {}", m.base_species_id.text(extra)))?;
    let sp_id = sp.sym(m.base_species_id, extra)?;
    m.species_id = sp_id;
    m.types = sp.types()?;
    m.added_type = Sym::EMPTY;
    m.weighthg = sp.weighthg;
    if m.stats.is_some() {
        let (nature, six) = match spread_six(m) {
            Some(x) => x,
            None => return Ok(Some("the stats of the Pokémon leaving the slot need its spread".to_string())),
        };
        let st = if nature.0 > 0 { spread_stats(sp_id, nature, &six) } else { None };
        let st = match st {
            Some(s) => s,
            None => return Ok(Some(format!("no stats for {}", sp.id_text))),
        };
        m.stats = Some(Stats { atk: st[1], def: st[2], spa: st[3], spd: st[4], spe: st[5] });
    }
    Ok(None)
}

/// whatif.js `placeIn`.
pub fn place_in(input: &Input, s: usize, index: usize, pos: usize, data: &FactData, extra: &[String]) -> Result<Placed, String> {
    let sname = if s == 0 { "p1" } else { "p2" };
    if index >= side(input, s).mons.len() {
        return Err(format!("whatif: no sheet entry {index} on {sname}"));
    }
    if is_active(side(input, s), index) {
        return Err(format!("whatif: entry {index} of {sname} is already active"));
    }
    let mut out = input.clone();
    let old_k = active_index(side(&out, s), pos);
    if let Some(ok) = old_k {
        let old_standing = standing(&side(&out, s).mons[ok]);
        if old_standing {
            let ab = side(&out, s).mons[ok].ability;
            if data.end_changes_field(ab) {
                return Ok(Placed::NotComputed(format!(
                    "the Pokémon leaving the slot has {}, whose end changes the field (not computed)", ab.text(extra))));
            }
            let suppressed = ability_suppressed(input, s, ok);
            let old = &mut side_mut(&mut out, s).mons[ok];
            if !suppressed && ab == ids::NATURALCURE {
                old.status = Sym::EMPTY;
            }
            if !suppressed && ab == ids::REGENERATOR {
                let (hp, maxhp) = match (old.hp, old.maxhp) {
                    (Some(h), Some(mx)) => (h, mx),
                    (None, _) => return Ok(Placed::NotComputed(
                        "Regenerator heals the hidden HP of the Pokémon leaving the slot".to_string())),
                    (Some(_), None) => return Err("whatif: an exact HP without a max HP".to_string()),
                };
                let heal = std::cmp::max(1, maxhp / 3);
                let mut h = hp;
                if h < maxhp {
                    h = std::cmp::min(maxhp, h + heal);
                }
                old.hp = Some(h);
                let (p, mk) = shown(h, maxhp);
                old.hp_percent = Some(p);
                old.hp_mark = mk;
            }
            if !suppressed && ab == ids::ZEROTOHERO {
                return Ok(Placed::NotComputed("Zero to Hero changes the form of the Pokémon leaving the slot".to_string()));
            }
            if let Some(c) = clear_leaving(old, data, extra)? {
                return Ok(Placed::NotComputed(c));
            }
        } else {
            let old = &mut side_mut(&mut out, s).mons[ok];
            old.status = Sym::EMPTY;
            old.stats_raised_this_turn = false;
            old.stats_lowered_this_turn = false;
        }
    }
    let sd = side_mut(&mut out, s);
    let m = &mut sd.mons[index];
    if !m.in_play {
        m.in_play = true;
        m.newly_switched = true;
        if m.hp_percent.is_none() {
            if let Some(h) = m.hp {
                let mx = m.maxhp.ok_or("whatif: an exact HP without a max HP")?;
                let (p, mk) = shown(h, mx);
                m.hp_percent = Some(p);
                m.hp_mark = mk;
            }
        }
    }
    m.active_turns = 0;
    m.active_move_actions = 0;
    m.protean_used = false;
    m.fallen = 0;
    m.ability_counter = 0;
    m.berry_weaken = false;
    m.will_move = Some(0);
    if pos >= sd.active.len() {
        // JS `sd.active[pos] = index` on a shorter list fills the gap with holes (never asked: positions are 0..1)
        return Err(format!("whatif: position {pos} is outside {sname}'s active list"));
    }
    sd.active[pos] = Some(index as i32);
    Ok(Placed::Input(out))
}

/// Every standing Pokémon in an active slot: (side, position, sheet index), p1 first (whatif.js activeMons).
fn active_mons(input: &Input) -> Vec<(usize, usize, usize)> {
    let mut out = Vec::new();
    for s in 0..2 {
        let sd = side(input, s);
        for (pos, x) in sd.active.iter().enumerate() {
            if let Some(k) = x {
                let k = *k as usize;
                if standing(&sd.mons[k]) {
                    out.push((s, pos, k));
                }
            }
        }
    }
    out
}

fn reacts_to(input: &Input, terrain: bool, data: &FactData, extra: &[String]) -> Option<String> {
    for (s, _, k) in active_mons(input) {
        let m = &side(input, s).mons[k];
        if data.reacts_ability(terrain, m.ability) && !ability_suppressed(input, s, k) {
            return Some(format!("ability {}", m.ability.text(extra)));
        }
        if data.reacts_item(terrain, m.item) {
            return Some(format!("item {}", m.item.text(extra)));
        }
    }
    None
}

fn weather_setter(a: Sym) -> Option<Sym> {
    match a {
        x if x == ids::DROUGHT => Some(ids::SUNNYDAY),
        x if x == ids::DRIZZLE => Some(ids::RAINDANCE),
        x if x == ids::SANDSTREAM => Some(ids::SANDSTORM),
        x if x == ids::SNOWWARNING => Some(ids::SNOWSCAPE),
        _ => None,
    }
}

fn terrain_setter(a: Sym) -> Option<Sym> {
    match a {
        x if x == ids::ELECTRICSURGE => Some(ids::ELECTRICTERRAIN),
        x if x == ids::PSYCHICSURGE => Some(ids::PSYCHICTERRAIN),
        x if x == ids::GRASSYSURGE => Some(ids::GRASSYTERRAIN),
        x if x == ids::MISTYSURGE => Some(ids::MISTYTERRAIN),
        _ => None,
    }
}

fn message_only_start(a: Sym) -> bool {
    [ids::MOLDBREAKER, ids::TERAVOLT, ids::TURBOBLAZE, ids::PRESSURE, ids::FAIRYAURA, ids::DARKAURA, ids::AURABREAK]
        .contains(&a)
}

/// A Mega ability's Start on the transformed input (whatif.js startEffects); Some(cause) when not computed.
fn start_effects(input: &mut Input, s: usize, index: usize, ability: Sym, data: &FactData, extra: &[String])
    -> Result<Option<String>, String> {
    let at = ability.text(extra);
    if let Some(w) = weather_setter(ability) {
        let f = &mut input.field;
        if f.weather == w || [ids::DESOLATELAND, ids::PRIMORDIALSEA, ids::DELTASTREAM].contains(&f.weather) {
            return Ok(None);
        }
        f.weather = w;
        f.weather_turns = Some(5);
        if let Some(who) = reacts_to(input, false, data, extra) {
            return Ok(Some(format!("the Mega's {at} changes the weather, and {who} reacts to it (not computed)")));
        }
        return Ok(None);
    }
    if let Some(t) = terrain_setter(ability) {
        let f = &mut input.field;
        if f.terrain == t {
            return Ok(None);
        }
        f.terrain = t;
        f.terrain_turns = Some(5);
        if let Some(who) = reacts_to(input, true, data, extra) {
            return Ok(Some(format!("the Mega's {at} changes the terrain, and {who} reacts to it (not computed)")));
        }
        return Ok(None);
    }
    if ability == ids::THERMALEXCHANGE {
        let m = &mut side_mut(input, s).mons[index];
        if m.status == ids::BRN {
            m.status = Sym::EMPTY;
        }
        return Ok(None);
    }
    if ability == ids::TRACE {
        let m = &side(input, s).mons[index];
        if m.item == ids::ABILITYSHIELD {
            return Ok(Some("Trace with Ability Shield (not computed)".to_string()));
        }
        let foes: Vec<Sym> = active_mons(input).into_iter().filter(|x| x.0 != s)
            .map(|(s2, _, k)| side(input, s2).mons[k].ability).collect();
        if foes.iter().any(|a| *a == ids::NOABILITY) {
            return Ok(None);
        }
        let mut uniq: Vec<Sym> = Vec::new();
        for a in foes {
            if !data.notrace(a) && a != ids::NOABILITY && !uniq.contains(&a) {
                uniq.push(a);
            }
        }
        if uniq.is_empty() {
            return Ok(None);
        }
        if uniq.len() > 1 {
            return Ok(Some("Trace copies one of two different abilities at random (not computed)".to_string()));
        }
        side_mut(input, s).mons[index].ability = uniq[0];
        return start_effects(input, s, index, uniq[0], data, extra);
    }
    if ability == ids::INTIMIDATE {
        for (s2, _, k) in active_mons(input) {
            let m = &side(input, s2).mons[k];
            let why = if data.boost_ability(m.ability) && !ability_suppressed(input, s2, k) {
                Some(format!("ability {}", m.ability.text(extra)))
            } else if data.boost_item(m.item) {
                Some(format!("item {}", m.item.text(extra)))
            } else {
                m.volatiles.iter().find(|v| data.boost_condition(v.id)).map(|v| v.id.text(extra).to_string())
            };
            if let Some(w) = why {
                return Ok(Some(format!("the Mega's Intimidate meets {w}, which acts in the stat change (not computed)")));
            }
            if let Some(c) = side(input, s2).conditions.iter().find(|c| data.boost_condition(c.id)) {
                return Ok(Some(format!("the Mega's Intimidate meets {}, which acts in the stat change (not computed)",
                    c.id.text(extra))));
            }
        }
        for (s2, _, k) in active_mons(input) {
            let m = &mut side_mut(input, s2).mons[k];
            if s2 == s || has_vol(m, ids::SUBSTITUTE) {
                continue;
            }
            if m.boosts.atk > -6 {
                m.boosts.atk -= 1;
                m.stats_lowered_this_turn = true;
            }
        }
        return Ok(None);
    }
    if message_only_start(ability) {
        return Ok(None);
    }
    if let Some(events) = data.start_events(ability) {
        return Ok(Some(format!("the Mega's ability {at} acts as it starts ({events}; not computed)")));
    }
    Ok(None)
}

/// whatif.js `megaEvolve`.
pub fn mega_evolve(input: &Input, s: usize, index: usize, data: &FactData, extra: &[String]) -> Result<Placed, String> {
    track::assert_idle()?;
    let sname = if s == 0 { "p1" } else { "p2" };
    {
        let sd = side(input, s);
        match sd.mons.get(index) {
            Some(m) if !m.can_mega.is_empty() && !sd.mega_used => {}
            _ => return Err(format!("whatif: entry {index} of {sname} cannot Mega Evolve")),
        }
    }
    let mut out = input.clone();
    let can_mega = side(&out, s).mons[index].can_mega;
    let sp = data.species(can_mega, extra).ok_or_else(|| format!("whatif: unknown Mega form {}", can_mega.text(extra)))?.clone();
    if !is_active(side(&out, s), index) {
        return Err(format!("whatif: entry {index} of {sname} is not active"));
    }
    let sp_id = sp.sym(can_mega, extra)?;
    let old_ability = side(&out, s).mons[index].ability;
    let new_ability = sp.ability0.ok_or_else(|| format!("whatif: the ability of {} is not in the dictionary", sp.id_text))?;
    let suppressed = ability_suppressed(input, s, index);
    let oa = old_ability.text(extra);
    if !suppressed && data.end_changes_field(old_ability) {
        return Ok(Placed::NotComputed(format!("Mega Evolution ends {oa}, which changes the field (not computed)")));
    }
    let proto = old_ability == ids::PROTOSYNTHESIS || old_ability == ids::QUARKDRIVE;
    if !suppressed && data.has_end(old_ability) && !proto && old_ability != ids::UNNERVE {
        return Ok(Placed::NotComputed(format!("Mega Evolution ends {oa}, whose End handler is not computed")));
    }
    {
        let m = &mut side_mut(&mut out, s).mons[index];
        if !suppressed && proto {
            m.volatiles.retain(|v| v.id != old_ability);
        }
        m.species_id = sp_id;
        m.base_species_id = sp_id;
        m.types = sp.types()?;
        m.added_type = Sym::EMPTY;
        m.weighthg = sp.weighthg;
        m.ability = new_ability;
        m.base_ability = new_ability;
        m.protean_used = false;
        m.fallen = 0;
        m.ability_counter = 0;
        m.berry_weaken = false;
        if m.stats.is_some() {
            let (nature, six) = match spread_six(m) {
                Some(x) => x,
                None => return Ok(Placed::NotComputed("the Mega form's stats need the spread".to_string())),
            };
            let st = if nature.0 > 0 { spread_stats(sp_id, nature, &six) } else { None };
            let st = match st {
                Some(x) => x,
                None => return Ok(Placed::NotComputed(format!("no stats for {}", sp.id_text))),
            };
            m.stats = Some(Stats { atk: st[1], def: st[2], spa: st[3], spd: st[4], spe: st[5] });
            if let Some(mx) = m.maxhp {
                if st[0] != mx {
                    return Ok(Placed::NotComputed("the Mega form changes the max HP".to_string()));
                }
            }
        }
    }
    {
        let sd = side_mut(&mut out, s);
        for k in 0..sd.mons.len() {
            if !sd.mons[k].can_mega.is_empty() {
                sd.mons[k].can_mega = Sym::EMPTY;
            }
        }
        sd.mega_used = true;
    }
    if !suppressed {
        if let Some(c) = start_effects(&mut out, s, index, new_ability, data, extra)? {
            return Ok(Placed::NotComputed(c));
        }
    }
    for (s2, _, k) in active_mons(&out) {
        let x = &side(&out, s2).mons[k];
        if x.ability == ids::OPPORTUNIST && !ability_suppressed(&out, s2, k) {
            return Ok(Placed::NotComputed("Opportunist acts after the Mega Evolution with boosts it stored (not computed)".to_string()));
        }
        if x.item == ids::MIRRORHERB {
            return Ok(Placed::NotComputed("Mirror Herb acts after the Mega Evolution with boosts it stored (not computed)".to_string()));
        }
        let b = &x.boosts;
        if x.item == ids::WHITEHERB && [b.atk, b.def, b.spa, b.spd, b.spe, b.accuracy, b.evasion].iter().any(|v| *v < 0) {
            return Ok(Placed::NotComputed("White Herb restores a lowered stat after the Mega Evolution (not computed)".to_string()));
        }
    }
    Ok(Placed::Input(out))
}

/// index.js `clearActives`: a copy with each side's active list at least 2 long.
pub fn clear_actives(input: &Input) -> Input {
    let mut out = input.clone();
    for s in 0..2 {
        let a = &mut side_mut(&mut out, s).active;
        while a.len() < 2 {
            a.push(None);
        }
    }
    out
}

/// One what-if (a fact's `whatIf`): the sheet entry `index` of `side` placed in `pos` (unless already there), Mega
/// Evolved when `mega`; at team preview (`other`) both entries placed on a copy with the actives cleared
/// (index.js applyWhatIf).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct WhatIf {
    pub side: usize,
    pub index: usize,
    pub pos: usize,
    pub mega: bool,
    pub other: Option<(usize, usize, usize)>,
}

pub fn apply(input: &Input, w: &WhatIf, data: &FactData, extra: &[String]) -> Result<Placed, String> {
    if let Some((os, oi, op)) = w.other {
        let cleared = clear_actives(input);
        return match place_in(&cleared, w.side, w.index, w.pos, data, extra)? {
            Placed::Input(x) => place_in(&x, os, oi, op, data, extra),
            nc => Ok(nc),
        };
    }
    let already = active_index(side(input, w.side), w.pos) == Some(w.index);
    let placed = if already { Placed::Input(input.clone()) } else { place_in(input, w.side, w.index, w.pos, data, extra)? };
    if !w.mega {
        return Ok(placed);
    }
    match placed {
        Placed::Input(x) => mega_evolve(&x, w.side, w.index, data, extra),
        nc => Ok(nc),
    }
}
