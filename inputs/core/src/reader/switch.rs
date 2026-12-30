//! Pokémon that come in, leave, faint, change form or place, and the ends of Illusions.

use super::mon::{details, stats_of, Mon, MonId, Stay, Vol, Who};
use super::{Fallen, Reader};
use crate::ids::{group, Species, Sym, Types};
use crate::text::{number, Parts};
use std::sync::Arc;

/// What Baton Pass or Shed Tail hands on.
struct Passed {
    shed: bool,
    boosts: super::mon::Boosts,
    vols: Vec<Vol>,
}

impl Reader {
    /// The form of a Pokémon that team preview shows without it ('Gourgeist-*'), at its first switch-in.
    fn show_form(&mut self, side: usize, k: usize, name: &str) {
        let id = self.ids.id(name);
        let sp = self.species(id);
        if sp.mega || sp.battle_only || self.species(self.sides[side].sheet[k].species).id == sp.id {
            return;
        }
        Arc::make_mut(&mut self.sides[side].sheet[k]).species = sp.id;
        if let Some(m) = self.sides[side].mon(k) {
            self.pool[m].base_species = sp.calc;
        }
        self.shown_version += 1;
    }

    /// The species a line's details mean: some forms are shown under their base form's name only (Greninja-Bond).
    fn meant(&mut self, side: usize, k: usize, name: &str) -> Species {
        let id = self.ids.id(name);
        let sheet = self.species(self.sides[side].sheet[k].species);
        if self.ids.dex.is(sheet.id, group::SHOWN_AS_BASE) && sheet.base == id { sheet } else { self.species(id) }
    }

    pub(super) fn switch_in(&mut self, p: &Parts) {
        let Some(id) = self.who(p.at(2)) else { return };
        let Some(pos) = id.pos else { return };
        let s = id.side;
        let own = self.sides[s].own;
        let (text, level, gender) = details(p.at(3));
        if !own {
            // an opponent's Pokémon shown fainting comes back alive: the one that fainted was its Illusion user
            let kd = self.sheet_index(s, id.name, p.at(3));
            let down = kd.and_then(|k| self.sides[s].mon(k)).filter(|m| self.pool[*m].fainted);
            let fallen = self.sides[s].fallen_as.filter(|f| Some(f.k) == kd);
            if let Some(m) = down {
                self.faint_was_illusion(s, m);
            } else if let Some(f) = fallen {
                self.faint_was_illusion(s, f.m);
            }
            if fallen.is_some() {
                self.sides[s].fallen_as = None;
            }
        }
        let old = self.sides[s].at(pos);
        let passed = old.filter(|m| self.pool[*m].on_field).and_then(|m| self.passed(m, p));
        if let Some(m) = old {
            if !self.pool[m].fainted || self.pool[m].on_field {
                self.switch_out(m); // (also one revived into its own slot: cleared)
            } else {
                // (Showdown clears a fainted one's status when another takes its slot)
                let m = &mut self.pool[m];
                (m.status, m.stats_raised, m.stats_lowered) = (Sym::NONE, false, false);
            }
        }
        if let Some(f) = self.sides[s].fallen_as.filter(|f| f.pos == pos && self.sides[s].active[pos].is_none()) {
            self.pool[f.m].status = Sym::NONE;
        }
        if let Some((at, m)) = self.sides[s].shadow {
            // one of two under one name leaves: the other is the Pokémon of that name
            let k = self.pool[m].k;
            if at != pos && old.is_some() && self.sides[s].mon(k) == old {
                self.stands(s, k, m);
            }
            if at == pos || self.sides[s].mon(k) == Some(m) {
                self.sides[s].shadow = None;
            }
        }
        let mut k = self.sheet_index(s, id.name, p.at(3));
        let mut disguised = false;
        if own {
            if let Some(want) = self.expected[pos].take() {
                // the player's own choice says which Pokémon comes in: an Illusion user shows another's name and details
                if Some(want) != k && p.cmd() == "switch" {
                    disguised = true;
                    k = Some(want);
                }
            }
        }
        let Some(k) = k else { return };
        if own {
            if let Some(i) = self.order.iter().position(|x| *x == Some(k)) {
                self.order.swap(pos, i); // (the two trade places)
            }
        }
        if self.closed && !own && self.sides[s].preview[k].form_hidden {
            self.show_form(s, k, text);
        }
        let had = self.sides[s].mon(k);
        let m = match had {
            Some(first) if !own && self.pool[first].on_field && !self.pool[first].fainted && self.pool[first].position != Some(pos) => {
                // the name is standing in the other slot: that one keeps its record, the newcomer starts from what the name
                // was before that one came in
                self.sides[s].shadow = self.pool[first].position.map(|at| (at, first));
                let m = self.new_mon(s, k);
                let first = self.pool[first].clone();
                let new = &mut self.pool[m];
                if let Some(b) = &first.before {
                    new.restore(b);
                }
                (new.name, new.shown_name) = (first.name, first.shown_name);
                self.shown_version += 1; // (the newcomer has another record than the first)
                self.sides[s].set_name(first.shown_name, k);
                m
            }
            Some(m) => m,
            None => self.new_mon(s, k),
        };
        self.pool[m].item_line = false;
        let before = self.pool[m].snapshot();
        self.pool[m].before = Some(before);
        self.pool[m].stay = Stay::default();
        self.call(s, m, id);
        let sp = if disguised { self.species(self.pool[m].base_species) } else { self.meant(s, k, text) };
        let mon = &mut self.pool[m];
        if !own {
            mon.name = id.name;
        }
        if !disguised {
            (mon.species, mon.level, mon.gender) = (sp.calc, level, gender);
        }
        (mon.types, mon.weighthg, mon.added_type) = (sp.types, sp.weighthg, Sym::NONE);
        (mon.seen, mon.on_field, mon.position) = (true, true, Some(pos));
        (mon.active_turns, mon.active_move_actions, mon.protean_used, mon.fallen, mon.ability_counter) = (0, 0, false, 0, 0);
        mon.berry_weaken = false;
        mon.boosts = [0; 7];
        mon.vols.0.clear();
        if let Some(c) = passed {
            // (copyVolatileFrom: the incoming one is cleared, then takes the boosts and the volatiles that can be passed)
            self.clear_volatile(m);
            let powertrick = self.ids.dex.known.powertrick;
            let mon = &mut self.pool[m];
            if !c.shed {
                mon.boosts = c.boosts;
            }
            mon.vols.0 = c.vols;
            if mon.vols.has(powertrick) {
                mon.swap_attack_defense(); // (its onCopy)
            }
        }
        self.set_hp(m, p.at(4));
        self.sides[s].active[pos] = Some(k);
        if self.turn > 0 {
            self.acted[s][pos] = true; // a switch-in has no move this turn
        }
        if !self.move_phase {
            self.switched_this_turn = true;
        }
        // a Pokémon carrying a Metronome item: Showdown adds its volatile on switch-in (an item's Start runs even when the item
        // is ignored; one passed by Baton Pass is kept)
        if self.may_hold(m, self.ids.dex.known.metronome) && !self.ignores_item(m) {
            self.carry_metronome(m);
        }
    }

    pub(super) fn carry_metronome(&mut self, m: MonId) {
        let id = self.ids.dex.known.metronome;
        if !self.pool[m].vols.has(id) {
            self.pool[m].vols.set(Vol { id, count: Some(0), ..Vol::default() });
        }
    }

    fn passed(&self, m: MonId, p: &Parts) -> Option<Passed> {
        let shed = match p.tag(5, "from") {
            Some("Baton Pass") => false,
            Some("Shed Tail") => true,
            _ => return None,
        };
        let m = &self.pool[m];
        let dex = &self.ids.dex;
        let vols = m.vols.0.iter().filter(|v| if shed { v.id == dex.known.substitute } else { dex.condition(v.id).is_none_or(|c| c.passes) });
        Some(Passed { shed, boosts: m.boosts, vols: vols.copied().collect() })
    }

    /// The lines call it `id` from here on.
    fn call(&mut self, s: usize, m: MonId, id: Who) {
        let mon = &mut self.pool[m];
        if mon.shown_name != id.name {
            let old = std::mem::replace(&mut mon.shown_name, id.name);
            self.sides[s].names.retain(|x| x.0 != old);
            let k = mon.k;
            self.sides[s].set_name(id.name, k);
        }
    }

    /// The side's one possible Illusion user by its sheet, if that is not `k`.
    fn illusion_user(&self, s: usize, k: usize) -> Option<usize> {
        let illusion = self.ids.dex.known.illusion;
        let mut users = self.sides[s].sheet.iter().enumerate().filter(|x| x.1.ability == illusion).map(|x| x.0);
        users.next().filter(|u| users.next().is_none() && *u != k)
    }

    /// Its record, if it has not fainted. No line has named one not yet seen: its name is as such an entry's is given.
    fn illusion_record(&mut self, s: usize, u: usize) -> Option<MonId> {
        let z = match self.sides[s].mon(u) {
            Some(z) => z,
            None => self.new_mon(s, u),
        };
        if self.pool[z].fainted {
            return None;
        }
        if !self.pool[z].seen {
            self.pool[z].name = self.base_name(s, u);
        }
        Some(z)
    }

    /// An opponent's Pokémon the lines showed fainting is shown coming onto the field alive, with no Revival Blessing between:
    /// the one that fainted was the side's Illusion user disguised as it. The shown state moves to that one's record, and
    /// `prev` is as it was before that disguised switch-in. Nothing is done when the sheet does not name exactly one user.
    fn faint_was_illusion(&mut self, s: usize, prev: MonId) {
        let k = self.pool[prev].k;
        let Some(z) = self.illusion_user(s, k).and_then(|u| self.illusion_record(s, u)) else { return };
        self.move_shown(prev, z, None);
        self.pool[z].on_field = false;
        let u = self.pool[z].k;
        for a in self.sides[s].active.iter_mut().filter(|a| **a == Some(k)) {
            *a = Some(u);
        }
    }

    /// The one still standing of two under one name is the side's Illusion user (the other, the real one, fainted): what was
    /// shown there is its own. False when the sheet does not name exactly one user.
    fn is_the_illusion(&mut self, s: usize, shown: MonId, pos: usize) -> bool {
        let Some(z) = self.illusion_user(s, self.pool[shown].k).and_then(|u| self.illusion_record(s, u)) else { return false };
        let typed = self.changed_types(shown);
        let (added, name) = (self.pool[shown].added_type, self.pool[shown].shown_name);
        self.move_shown(shown, z, Some(pos));
        let lock = self.ids.dex.known.choicelock;
        let new = &mut self.pool[z];
        if let Some(t) = typed {
            new.types = t;
        }
        new.added_type = added;
        new.shown_name = name; // the lines go on naming it so
        new.vols.delete(lock);
        self.sides[s].active[pos] = Some(new.k);
        true
    }

    /// Its types, when a move or ability changed them (Soak).
    fn changed_types(&self, m: MonId) -> Option<Types> {
        let m = &self.pool[m];
        Some(m.types).filter(|t| *t != self.species(m.species).types)
    }

    /// Showdown's switch-out of a Pokémon with HP.
    fn switch_out(&mut self, m: MonId) {
        self.clear_volatile(m);
        let m = &mut self.pool[m];
        (m.on_field, m.position, m.stats_raised, m.stats_lowered) = (false, None, false, false);
        if m.fainted {
            m.status = Sym::NONE;
        }
    }

    /// A Pokémon that leaves frees the ones it trapped, and the one that trapped it (Showdown's linked volatiles).
    fn let_go(&mut self, m: MonId) {
        let trapped = self.ids.dex.known.trapped;
        let held = self.pool[m].vols.get(trapped).and_then(|v| v.by);
        self.pool[m].vols.delete(trapped);
        if let Some(by) = held {
            self.trapper(by);
        }
        let there: Vec<MonId> = self.standing().filter(|x| *x != m).collect();
        for x in there {
            if self.pool[x].vols.get(trapped).is_some_and(|v| v.by == Some(m)) {
                self.pool[x].vols.delete(trapped);
            }
        }
    }

    /// Showdown's 'trapper' volatile: on a Pokémon for as long as one it trapped is still trapped.
    pub(super) fn trapper(&mut self, m: MonId) {
        let known = self.ids.dex.known;
        let holds = self.standing().any(|x| self.pool[x].vols.get(known.trapped).is_some_and(|v| v.by == Some(m)));
        if !holds {
            self.pool[m].vols.delete(known.trapper);
        } else if !self.pool[m].vols.has(known.trapper) {
            self.add_vol(m, known.trapper);
        }
    }

    /// Champions' clearVolatile.
    pub(super) fn clear_volatile(&mut self, id: MonId) {
        let known = self.ids.dex.known;
        if self.pool[id].vols.has(known.commanded) {
            // a Dondozo falls or leaves: the Tatsugiri comes out of it, and no line says so
            for (_, o) in &self.sides[self.pool[id].side].mons {
                self.pool[*o].vols.delete(known.commanding);
            }
        }
        self.let_go(id);
        let sp = self.species(self.pool[id].base_species);
        let m = &mut self.pool[id];
        m.boosts = [0; 7];
        (m.lost_item, m.swapped, m.transformed) = (false, false, false);
        m.moves = m.base_moves.clone();
        m.ability = m.base_ability;
        m.vols.0.clear();
        (m.last_turn_result, m.this_turn_result) = (None, None);
        m.attacked_by.clear();
        (m.hurt_this_turn, m.newly_switched, m.times_attacked) = (false, true, 0);
        (m.species, m.types, m.weighthg, m.added_type) = (m.base_species, sp.types, sp.weighthg, Sym::NONE);
        self.own_stats(id, &sp); // (Stance Change, Transform, Power Split: its stats are its own form's again)
    }

    /// A Pokémon's own stats in a form (Showdown's setSpecies), and its HP then; an opponent's are not known.
    fn own_stats(&mut self, m: MonId, sp: &Species) -> Option<i32> {
        let m = &mut self.pool[m];
        m.stats_moved = false;
        m.stats = None;
        let sd = &self.sides[m.side];
        if !sd.own {
            return None;
        }
        let s = stats_of(&sd.sheet[m.k], &sp.stats);
        m.stats = Some([s[1], s[2], s[3], s[4], s[5]]);
        Some(s[0])
    }

    /// Illusion ends: the slot's Pokémon is shown as itself.
    pub(super) fn replace(&mut self, p: &Parts) {
        let Some(id) = self.who(p.at(2)) else { return };
        let Some(pos) = id.pos else { return };
        let s = id.side;
        let prev = self.sides[s].at(pos);
        let typed = prev.and_then(|m| self.changed_types(m));
        let added = prev.map_or(Sym::NONE, |m| self.pool[m].added_type);
        let Some(k) = self.sheet_index(s, id.name, p.at(3)) else { return };
        let m = match self.sides[s].mon(k) {
            Some(m) => m,
            None => self.new_mon(s, k),
        };
        // the shown state moves to the Pokémon really there; the disguise's own Pokémon never came in (it is as it was before
        // that switch-in)
        if let Some(prev) = prev.filter(|x| *x != m) {
            self.move_shown(prev, m, Some(pos));
            let name = self.pool[prev].k;
            if let Some((_, first)) = self.sides[s].shadow.take() {
                if first != prev {
                    self.stands(s, name, first); // of two under one name this one was the Illusion user: the other is the real one
                }
            } else if let Some(f) = self.sides[s].fallen_as.filter(|f| f.k == name) {
                self.stands(s, name, f.m); // the one that fainted under that name was the real one
                self.sides[s].fallen_as = None;
            }
        }
        let own = self.sides[s].own;
        let (text, level, gender) = details(p.at(3));
        let species = self.ids.id(text);
        let sp = self.species(species);
        let lock = self.ids.dex.known.choicelock;
        let new = &mut self.pool[m];
        if !own {
            // a Choice lock inferred from the disguise's item and moves is not the Illusion user's own
            new.vols.delete(lock);
            new.name = id.name;
        }
        (new.species, new.types, new.added_type) = (sp.calc, typed.unwrap_or(sp.types), added);
        (new.level, new.gender, new.seen, new.on_field, new.position) = (level, gender, true, true, Some(pos));
        self.call(s, m, id);
        self.sides[s].active[pos] = Some(k);
    }

    pub(super) fn swap(&mut self, p: &Parts) {
        let Some(id) = self.who(p.at(2)) else { return };
        let s = id.side;
        let Some(from) = id.pos else { return };
        let to = match number(p.at(3)) {
            0.0 => 0,
            1.0 => 1,
            _ => return,
        };
        if from == to {
            return;
        }
        let sd = &mut self.sides[s];
        let (a, b) = (sd.at(from), sd.at(to));
        if let Some(x) = &mut sd.shadow {
            x.0 = 1 - x.0;
        }
        if let Some(x) = &mut sd.fallen_as {
            x.pos = 1 - x.pos;
        }
        sd.active.swap(0, 1);
        if sd.own {
            if self.order.len() > 1 {
                self.order.swap(0, 1);
            }
            self.aimed.swap(0, 1); // (what each of the two chose goes with it)
        }
        self.acted[s].swap(0, 1);
        for (m, pos) in [(a, to), (b, from)] {
            if let Some(m) = m {
                self.pool[m].position = Some(pos);
            }
        }
        // the action being read stays its user's: the partner's own move comes from the slot the user left
        for act in self.act.iter_mut().chain(&mut self.outer).filter(|x| x.slot.0 == s) {
            act.slot.1 = 1 - act.slot.1;
        }
        if let Some(m) = a.filter(|_| p.tag(4, "from") == Some("move: Ally Switch")) {
            self.add_vol(m, self.ids.dex.known.allyswitch); // its counter
        }
    }

    /// A change that lasts: a Mega Evolution.
    pub(super) fn details_change(&mut self, p: &Parts) {
        let Some(m) = self.named(p.at(2)) else { return };
        let species = self.ids.id(details(p.at(3)).0);
        let sp = self.species(species);
        self.take_form(m, &sp);
        self.pool[m].base_species = sp.calc;
        if let Some(hp) = self.own_stats(m, &sp) {
            self.pool[m].maxhp = hp; // (Showdown keeps the HP)
        }
        if sp.mega && sp.ability().some() {
            self.set_ability(m, sp.ability()); // (its state starts again: Protean can change the type once more)
            self.pool[m].base_ability = sp.ability();
        }
    }

    fn take_form(&mut self, m: MonId, sp: &Species) {
        let m = &mut self.pool[m];
        (m.species, m.types, m.added_type, m.weighthg) = (sp.calc, sp.types, Sym::NONE, sp.weighthg);
    }

    /// A change that ends with the stay (Stance Change).
    pub(super) fn form_change(&mut self, p: &Parts) {
        let Some(m) = self.named(p.at(2)) else { return };
        let species = self.ids.id(p.at(3));
        let sp = self.species(species);
        self.take_form(m, &sp);
        self.own_stats(m, &sp);
    }

    pub(super) fn mega(&mut self, p: &Parts) {
        let Some(id) = self.who(p.at(2)) else { return };
        self.sides[id.side].mega_used = true;
        for (_, m) in &self.sides[id.side].mons {
            self.pool[*m].can_mega = Sym::NONE;
        }
        if let Some(m) = self.mon_of(id) {
            self.pool[m].this_turn_result = Some(true);
        }
    }

    pub(super) fn faint(&mut self, p: &Parts) {
        let Some(id) = self.who(p.at(2)) else { return };
        let Some(m) = self.mon_of(id) else { return };
        let s = id.side;
        self.sides[s].total_fainted = (self.sides[s].total_fainted + 1).min(100);
        let mon: &mut Mon = &mut self.pool[m];
        (mon.hp, mon.pct, mon.mark, mon.fainted) = (0, 0, 0, true);
        self.clear_volatile(m);
        self.pool[m].on_field = false;
        if let Some((_, hit)) = self.felled.take().filter(|f| f.0 == m) {
            self.pool[m].times_attacked += 1;
            self.pool[m].attacked_by.push(hit);
        }
        // two shown under one name: the one still standing is the Pokémon of that name
        let k = self.pool[m].k;
        let other = id.pos.filter(|pos| !self.sides[s].own && self.sides[s].active[1 - pos] == Some(k))
            .and_then(|pos| Some((pos, self.sides[s].at(1 - pos)?))).filter(|(_, o)| *o != m && self.pool[*o].on_field);
        if let Some((pos, other)) = other {
            if self.direct.hit(s, pos) && self.is_the_illusion(s, other, 1 - pos) {
                self.stands(s, k, m);
                self.sides[s].shadow = None;
                return;
            }
            self.stands(s, k, other);
            let sd = &mut self.sides[s];
            sd.shadow = None;
            sd.active[pos] = None;
            sd.fallen_as = Some(Fallen { k, m, pos });
        }
        if self.after_upkeep {
            self.check_fainted(); // (Perish Song: a line after the turn's end, and maybe no request to me before the next)
        }
    }
}
