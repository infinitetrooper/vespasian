//! The lines of effects ('-damage', '-boost', '-item', '-start', ...): what they do to a Pokémon.

use super::mon::{health, stat_index, Attack, MonId, Vol, BOOSTS};
use super::{Landing, Reader};
use crate::ids::{group, Sym, Types};
use crate::text::{count, effect, Parts};

/// The Pokémon's ability is another from here on.
fn gives_ability(from: &str) -> bool {
    matches!(from, "move: Skill Swap" | "move: Role Play" | "move: Entrainment" | "move: Simple Beam" | "move: Worry Seed" | "move: Doodle"
        | "ability: Trace" | "ability: Mummy" | "ability: Lingering Aroma" | "ability: Wandering Spirit" | "ability: Receiver"
        | "ability: Power of Alchemy")
}

fn is_trick(from: &str) -> bool {
    matches!(from, "move: Trick" | "move: Switcheroo")
}

/// 'perish3', 'fallen2' -> the number
fn numbered(s: &str, name: &str) -> Option<i32> {
    s.strip_prefix(name).filter(|n| n.len() == 1)?.parse().ok()
}

impl Reader {
    pub(super) fn effect(&mut self, cmd: &str, p: &Parts) {
        match cmd {
            "weather" => return self.weather(p),
            "fieldstart" => return self.field_start(p),
            "fieldactivate" => return self.field_activate(p),
            "fieldend" => return self.field_end(p),
            "sidestart" => return self.side_start(p),
            "sideend" => return self.side_end(p),
            "swapsideconditions" => return self.swap_conditions(),
            "mega" => return self.mega(p),
            "cureteam" => {
                let Some(id) = self.who(p.at(2)) else { return };
                for (_, m) in &self.sides[id.side].mons {
                    self.pool[*m].status = Sym::NONE;
                }
                return;
            }
            "clearallboost" => {
                let there: Vec<MonId> = self.sides.iter().flat_map(|s| s.active.iter().flatten().filter_map(|k| s.mon(*k))).collect();
                there.into_iter().for_each(|m| self.pool[m].boosts = [0; 7]);
                return;
            }
            _ => {}
        }
        let Some(who) = self.who(p.at(2)) else { return };
        let Some(m) = self.mon_of(who) else { return };
        match cmd {
            "damage" => self.damage(m, p),
            "heal" => {
                let fainted = self.pool[m].fainted;
                self.set_hp(m, p.at(3));
                if fainted && !self.pool[m].fainted {
                    self.pool[m].status = Sym::NONE; // Revival Blessing (its other state is kept)
                }
            }
            "sethp" => self.set_hp(m, p.at(3)),
            "status" => self.pool[m].status = self.ids.id(p.at(3)),
            "curestatus" => self.pool[m].status = Sym::NONE,
            "boost" | "unboost" => {
                let n = count(p.at(4));
                self.note_boost(who, n, p);
                let Some(i) = stat_index(p.at(3)) else { return };
                let minimize = self.ids.dex.known.minimize;
                let mon = &mut self.pool[m];
                if cmd == "boost" {
                    mon.boosts[i] = (mon.boosts[i] + n).clamp(-6, 6);
                    mon.stats_raised |= n > 0;
                    if self.act.as_ref().is_some_and(|a| a.mon == m && a.mv == Some(minimize)) {
                        self.add_vol(m, minimize);
                    }
                } else {
                    mon.boosts[i] = (mon.boosts[i] - n).clamp(-6, 6);
                    mon.stats_lowered |= n > 0;
                }
            }
            "setboost" => {
                let Some(i) = stat_index(p.at(3)) else { return };
                let n = count(p.at(4));
                let mon = &mut self.pool[m];
                mon.stats_raised |= n > mon.boosts[i]; // (Belly Drum, Anger Point)
                mon.boosts[i] = n;
            }
            "clearboost" => self.pool[m].boosts = [0; 7],
            "clearpositiveboost" => self.pool[m].boosts.iter_mut().for_each(|b| *b = (*b).min(0)),
            "clearnegativeboost" => self.pool[m].boosts.iter_mut().for_each(|b| *b = (*b).max(0)),
            "invertboost" => self.pool[m].boosts.iter_mut().for_each(|b| *b = -*b),
            "copyboost" => {
                let Some(from) = self.named(p.at(3)) else { return };
                self.pool[m].boosts = self.pool[from].boosts;
                self.copy_crit_boosts(m, from);
            }
            "swapboost" => {
                let Some(b) = self.named(p.at(3)) else { return };
                let swaps: Vec<usize> = if p.at(4).is_empty() { (0..7).collect() } else { p.at(4).split(", ").filter_map(|s| stat_index(s.trim())).collect() };
                for i in swaps {
                    let (x, y) = (self.pool[m].boosts[i], self.pool[b].boosts[i]);
                    (self.pool[m].boosts[i], self.pool[b].boosts[i]) = (y, x);
                }
            }
            "enditem" => self.end_item(m, p),
            "item" => self.item(m, p),
            "ability" => {
                if p.tag(5, "from").is_some_and(gives_ability) {
                    let ability = self.ids.id(p.at(3));
                    self.set_ability(m, ability);
                }
            }
            "endability" => self.add_vol(m, self.ids.dex.known.gastroacid),
            "transform" => self.transform(m, p),
            "formechange" => self.form_change(p),
            "start" => self.start_effect(m, p),
            "end" => self.end_effect(m, p),
            "singleturn" => self.single_turn(m, p),
            "singlemove" => {
                let id = self.ids.id(effect(p.at(3)));
                self.add_vol(m, id);
            }
            "activate" => self.activate(m, p),
            "prepare" => {
                let known = self.ids.dex.known;
                let mv = self.ids.id(p.at(3));
                if mv == known.chillyreception {
                    return; // (shown before the move, which got it ready; it is not a charge)
                }
                self.add_vol(m, mv);
                self.pool[m].vols.set(Vol { id: known.twoturnmove, mv, turns: Some(2), ..Vol::default() });
                if self.is_user(who) {
                    self.act.iter_mut().for_each(|a| a.charging = true);
                }
            }
            "mustrecharge" => {
                let v = self.vol_for(self.ids.dex.known.mustrecharge, 2);
                self.pool[m].vols.set(v);
            }
            _ => {}
        }
    }

    // HP ------------------------------------------------------------------------------------------------------
    pub(super) fn set_hp(&mut self, m: MonId, condition: &str) {
        let Some(c) = health(condition) else { return };
        let status = self.ids.id(c.status);
        let own = self.pool[m].side == self.me;
        let m = &mut self.pool[m];
        m.fainted = c.fainted;
        if c.fainted {
            (m.hp, m.pct, m.mark) = (0, 0, 0);
            return;
        }
        if own {
            (m.hp, m.maxhp) = (c.hp, c.max);
            m.show_hp();
        } else {
            (m.pct, m.mark) = (c.hp, c.mark);
        }
        m.status = status;
    }

    fn damage(&mut self, m: MonId, p: &Parts) {
        let known = self.ids.dex.known;
        let own = self.pool[m].side == self.me;
        let before = self.pool[m].hp;
        self.set_hp(m, p.at(3));
        let from = p.tag(4, "from").filter(|x| !x.is_empty());
        let user = self.who(p.at(2)).is_some_and(|w| self.is_user(w));
        let fainted = self.pool[m].fainted;
        let direct = from == Some("recoil") // (Struggle)
            || from.is_none() && user && self.act.as_ref().is_some_and(|a| a.costs);
        if !direct {
            self.pool[m].hurt_this_turn = !fainted;
        }
        if let Some(a) = self.act.as_mut().filter(|_| fainted && user) {
            a.felled_by_line(from);
        }
        let lost = if own { before - self.pool[m].hp } else { 0 };
        if from.is_some() {
            return;
        }
        if let Some(l) = self.landing.take_if(|l| l.on == m) {
            let slot = (self.pool[l.source].side, self.place_of(l.source));
            let hit = Attack { source: l.source, mv: l.mv, slot, this_turn: true, hit: true, damage: lost };
            let m_ = &mut self.pool[m];
            m_.berry_weaken = false;
            if fainted {
                self.felled = Some((m, hit)); // (its record is made after the faint)
            } else {
                m_.times_attacked += 1;
                m_.attacked_by.push(hit);
            }
            return;
        }
        let Some((user_mon, mv)) = self.act.as_ref().and_then(|a| Some((a.mon, a.mv?))) else { return };
        if user {
            return;
        }
        let Some(who) = self.who(p.at(2)) else { return };
        let Some(t) = self.target(who) else { return };
        t.hits += 1;
        t.damage = lost;
        if !self.ids.dex.mov(mv).is_some_and(|x| x.fixed) {
            self.pool[m].berry_weaken = false; // Ripen's halving is spent (its onSourceModifyDamage)
        }
        // Fake Out always flinches what it hits (its 100% secondary) unless that is blocked
        let mon = &self.pool[m];
        if mv == known.fakeout && !fainted && ![known.innerfocus, known.shielddust].contains(&mon.ability) && mon.item != known.covertcloak
            && self.pool[user_mon].ability != known.sheerforce {
            self.add_vol(m, known.flinch);
        }
    }

    fn copy_crit_boosts(&mut self, m: MonId, from: MonId) {
        let kept: Vec<Sym> = self.pool[from].vols.0.iter().map(|v| v.id).collect();
        let dex = &self.ids.dex;
        self.pool[m].vols.0.retain(|v| !dex.is(v.id, group::COPIED) || kept.contains(&v.id));
    }

    // items and abilities ---------------------------------------------------------------------------------------
    /// It holds this item, or an item that is hidden and could be this one.
    pub(super) fn may_hold(&self, m: MonId, item: Sym) -> bool {
        !self.pool[m].item_known || self.pool[m].item == item
    }

    pub(super) fn ignores_item(&self, m: MonId) -> bool {
        let known = &self.ids.dex.known;
        self.pool[m].ability == known.klutz || self.pool[m].vols.has(known.embargo) || self.field.has(known.magicroom)
    }

    /// The Pokémon no longer holds its item (Showdown's takeItem: no lastItem).
    fn lose_item(&mut self, m: MonId) {
        self.item_gone(m);
        self.pool[m].item = Sym::NONE;
        self.unburden(m);
    }

    fn item_gone(&mut self, m: MonId) {
        let m = &mut self.pool[m];
        (m.item_line, m.item_known, m.lost_item) = (true, true, m.on_field);
    }

    fn unburden(&mut self, m: MonId) {
        let unburden = self.ids.dex.known.unburden;
        if self.pool[m].ability == unburden && self.pool[m].on_field {
            self.add_vol(m, unburden);
        }
    }

    /// Showdown's setItem. It runs the new item's Start: a Choice item forgets the move that another one locked in; a Metronome
    /// item adds its volatile.
    fn gain_item(&mut self, m: MonId, item: Sym) {
        let known = self.ids.dex.known;
        let mon = &mut self.pool[m];
        (mon.item, mon.item_known, mon.lost_item, mon.item_line) = (item, true, false, true);
        if self.ids.dex.is(item, group::CHOICE) {
            mon.vols.delete(known.choicelock);
        }
        if item == known.metronome && mon.on_field {
            self.carry_metronome(m);
        }
    }

    /// Showdown's setAbility on the field: the ability's own state starts again; what the old one kept up ends.
    pub(super) fn set_ability(&mut self, m: MonId, ability: Sym) {
        let unburden = self.ids.dex.known.unburden;
        let m = &mut self.pool[m];
        if m.ability == unburden && ability != unburden {
            m.vols.delete(unburden);
        }
        m.ability = ability;
        (m.protean_used, m.ability_counter, m.berry_weaken, m.fallen) = (false, 0, false, 0);
    }

    fn end_item(&mut self, m: MonId, p: &Parts) {
        let who = self.who(p.at(2));
        if self.cud_chew.is_some() && self.cud_chew == who {
            // Cud Chew eats its last berry again: not the item it holds
            (self.pool[m].ate_berry, self.pool[m].ability_counter) = (true, 0);
            return;
        }
        if p.tag(4, "weaken").is_some() {
            return; // (the berry eaten on the lines before; Symbiosis may have given another item since)
        }
        self.item_gone(m);
        let item = self.ids.id(p.at(3));
        let from = p.tag(4, "from").filter(|x| !x.is_empty());
        if let (Some(list), Some(who), None) = (&mut self.traded, who, from) {
            list.push((who, item));
        }
        let eaten = p.tag(4, "eat").is_some();
        let mut last = false; // Showdown keeps it as the last item it had
        match from {
            Some("stealeat") => { // Bug Bite, Pluck: taken and eaten by the attacker
                if let Some(eater) = p.tag(4, "of").and_then(|x| self.named(x)) {
                    self.ate(eater, item);
                }
            }
            Some("move: Knock Off") => {}
            Some("move: Fling") => {
                last = true;
                // a berry is eaten by the one it hits, without a line that says so
                let berry = self.ids.dex.item(item).is_some_and(|x| x.berry);
                let hit: Vec<MonId> = self.act.iter().filter(|a| a.mon == m && berry).flat_map(|a| &a.targets)
                    .filter(|t| t.hits > 0 && !t.sub).map(|t| t.mon).collect();
                for t in hit {
                    self.ate(t, item);
                    self.chews(t, item);
                }
            }
            _ if eaten => {
                last = true;
                self.pool[m].ate_berry = true;
                // (one eaten against a hit is spent on that hit: its '-damage' line comes after this one)
                self.ripen(m, item);
                self.chews(m, item);
            }
            // taken (Thief, Pickpocket, Magician): takeItem keeps no last item. A popped Air Balloon is cleared directly
            Some(f) => last = item != self.ids.dex.known.airballoon && !f.starts_with("move:") && f.to_ascii_lowercase().contains("gem"),
            None => last = item != self.ids.dex.known.airballoon,
        }
        if last {
            self.pool[m].last_item = item;
        }
        self.pool[m].item = Sym::NONE;
        self.unburden(m);
    }

    /// A berry another Pokémon held.
    fn ate(&mut self, m: MonId, item: Sym) {
        self.pool[m].ate_berry |= self.ids.dex.item(item).is_some_and(|x| x.eaten);
        self.ripen(m, item);
    }

    /// Ripen remembers a berry that weakens a type, for the next hit (its onEatItem).
    fn ripen(&mut self, m: MonId, item: Sym) {
        let known = &self.ids.dex.known;
        if self.pool[m].ability == known.ripen && !self.pool[m].vols.has(known.gastroacid) {
            self.pool[m].berry_weaken = self.ids.dex.item(item).is_some_and(|x| x.berry && x.weakens);
        }
    }

    /// Cud Chew counts from the berry to the end of the next turn (one eaten as a turn ends: of the turn after it).
    fn chews(&mut self, m: MonId, item: Sym) {
        let known = &self.ids.dex.known;
        if self.pool[m].ability != known.cudchew || self.pool[m].vols.has(known.gastroacid) || !self.ids.dex.item(item).is_some_and(|x| x.berry) {
            return;
        }
        let late = self.act.is_none() && !self.others_pending();
        let m = &mut self.pool[m];
        (m.chews_late, m.ability_counter) = (late, if late { 1 } else { 2 });
    }

    fn item(&mut self, m: MonId, p: &Parts) {
        let item = self.ids.id(p.at(3));
        let from = p.tag(4, "from").unwrap_or("");
        match from {
            "move: Trick" | "move: Switcheroo" | "move: Thief" | "move: Covet" | "move: Bestow" | "move: Recycle" | "ability: Harvest"
            | "ability: Pickup" | "ability: Pickpocket" | "ability: Magician" => {
                let who = self.who(p.at(2));
                if self.traded.as_ref().and_then(|t| t.iter().rev().find(|x| Some(x.0) == who)).is_some_and(|x| x.1 == item) {
                    return; // got and used up at once (White Herb), shown the other way round
                }
                if is_trick(from) && (self.pool[m].item.some() || !self.pool[m].item_known) {
                    self.lose_item(m); // (its own was taken first)
                }
                self.gain_item(m, item);
                match from {
                    // the last item it used is back
                    "move: Recycle" | "ability: Harvest" => self.pool[m].last_item = Sym::NONE,
                    // the one that another used this turn: its last user has it no more
                    "ability: Pickup" => {
                        let user = self.standing().find(|x| *x != m && self.pool[*x].on_field && self.pool[*x].last_item == item);
                        if let Some(x) = user {
                            self.pool[x].last_item = Sym::NONE;
                        }
                    }
                    // stolen: not every way to take an item writes the victim's '-enditem' (Covet, Magician)
                    "move: Thief" | "move: Covet" | "ability: Magician" | "ability: Pickpocket" => {
                        let victim = p.tag(4, "of").and_then(|x| self.named(x));
                        if let Some(v) = victim.filter(|v| *v != m && self.pool[*v].item.some()) {
                            self.lose_item(v);
                        }
                    }
                    _ => {}
                }
            }
            // revealed (Air Balloon on entry, Frisk): the item is what it already was
            _ if (from.is_empty() || from.starts_with("ability: Frisk")) && !self.pool[m].item.some() => self.pool[m].item = item,
            _ => {}
        }
    }

    fn transform(&mut self, m: MonId, p: &Parts) {
        let Some(t) = self.named(p.at(3)) else { return };
        let from = self.pool[t].clone();
        self.set_ability(m, from.ability);
        let mon = &mut self.pool[m];
        mon.transformed = true;
        (mon.species, mon.types, mon.added_type, mon.weighthg) = (from.species, from.types, from.added_type, from.weighthg);
        mon.boosts = from.boosts;
        mon.moves = if self.closed && from.side == self.foe && !from.transformed { from.shown_moves } else { from.moves };
        mon.stats_moved = true;
        mon.stats = from.stats;
        mon.times_attacked = from.times_attacked;
        self.copy_crit_boosts(m, t);
    }

    // volatiles --------------------------------------------------------------------------------------------------
    /// The types a '-start|X|typechange' line gives. Reflect Type names none, only whose they are ('[of]' its target).
    fn change_types(&mut self, m: MonId, p: &Parts) {
        let given = p.at(4);
        let (types, added) = if !given.is_empty() && !given.starts_with('[') {
            (Types::of(given.split('/').map(|x| self.ids.id(x)).collect::<Vec<_>>()), Sym::NONE)
        } else if let Some(t) = p.tag(4, "of").and_then(|x| self.named(x)) {
            let known = &self.ids.dex.known;
            let t = &self.pool[t];
            let roost = t.vols.has(known.roost);
            let types = Types::of(t.types.list().iter().copied().filter(|x| x.some() && !(*x == known.flying && roost)));
            (if types.list().is_empty() { Types::of([known.normal]) } else { types }, t.added_type)
        } else {
            return;
        };
        (self.pool[m].types, self.pool[m].added_type) = (types, added); // (Showdown's setType drops an added type)
    }

    fn start_effect(&mut self, m: MonId, p: &Parts) {
        let known = self.ids.dex.known;
        let raw = p.at(3);
        if raw == "typechange" {
            let from = p.tag(4, "from").filter(|x| !x.is_empty());
            if p.tag(4, "silent").is_some() && from.is_none() {
                return; // nextTurn's re-announcement of the shown types
            }
            self.change_types(m, p);
            if from.is_some_and(|f| f.contains("ability: Protean") || f.contains("ability: Libero")) {
                self.pool[m].protean_used = true;
            }
            return;
        }
        if raw == "typeadd" {
            self.pool[m].added_type = self.ids.id(p.at(4));
            return;
        }
        if numbered(raw, "perish").is_some() {
            let v = self.vol_for(known.perishsong, 4);
            return self.pool[m].vols.set(v);
        }
        if let Some(n) = numbered(raw, "fallen") {
            self.pool[m].fallen = n;
            return;
        }
        for (name, id) in [("protosynthesis", known.protosynthesis), ("quarkdrive", known.quarkdrive)] {
            if let Some(stat) = raw.strip_prefix(name).filter(|s| BOOSTS[..5].contains(s)) {
                let stat = self.ids.id(stat);
                let v = Vol { stat, ..self.vol(id) };
                return self.pool[m].vols.set(v);
            }
        }
        if let Some(n) = numbered(raw, "stockpile").or_else(|| numbered(raw, "Stockpile")) {
            let v = Vol { layers: Some(n), ..self.vol(known.stockpile) };
            return self.pool[m].vols.set(v);
        }
        let id = self.ids.id(effect(raw));
        if !id.some() {
            return;
        }
        if id == known.futuresight || id == known.doomdesire {
            // waits on the target's slot; nothing on its user
            let user = self.who(p.at(2)).is_some_and(|w| self.is_user(w));
            if let Some((side, pos)) = self.act.as_ref().filter(|_| user).and_then(|a| a.main?.place()) {
                self.sides[side].future[pos] = Some((m, id));
            }
            return;
        }
        if id == known.slowstart {
            // (kept in the ability's state, not a volatile)
            (self.pool[m].ability_counter, self.pool[m].slow_stopped) = (5, false);
            return;
        }
        if id == known.disable || id == known.encore {
            let mv = if id == known.disable { self.ids.id(p.at(4)) } else { self.pool[m].last_move };
            let v = Vol { mv, ..self.vol(id) };
            return self.pool[m].vols.set(v);
        }
        if id == known.confusion && p.tag(4, "fatigue").is_some() {
            self.pool[m].vols.delete(known.lockedmove);
            self.act.iter_mut().filter(|a| a.mon == m).for_each(|a| a.tired = true);
        }
        if id == known.smackdown {
            // (one in the air comes down, its move is over)
            for v in [known.fly, known.bounce, known.twoturnmove, known.magnetrise, known.telekinesis] {
                self.pool[m].vols.delete(v);
            }
        }
        if self.pool[m].vols.has(id) {
            return;
        }
        self.add_vol(m, id);
        if id == known.powertrick {
            self.pool[m].swap_attack_defense();
        }
    }

    fn end_effect(&mut self, m: MonId, p: &Parts) {
        let known = self.ids.dex.known;
        let raw = p.at(3);
        if raw == "typechange" {
            // Mimicry when its terrain ends
            self.pool[m].types = self.species(self.pool[m].base_species).types;
            self.pool[m].added_type = Sym::NONE;
            return;
        }
        let bare = effect(raw).to_ascii_lowercase().replace(' ', "");
        let mut id = if bare.starts_with("protosynthesis") {
            known.protosynthesis
        } else if bare.starts_with("quarkdrive") {
            known.quarkdrive
        } else {
            self.ids.id(&bare)
        };
        if id == known.illusion {
            return;
        }
        if id == known.slowstart {
            // (stopped before its last turn: the count stays where it is)
            let m = &mut self.pool[m];
            if p.from(0).contains(&"[silent]") { m.slow_stopped = true } else { m.ability_counter = 0 }
            return;
        }
        if self.ids.text(id).starts_with("perish") {
            id = known.perishsong;
        }
        // the line names the move (Infestation); Octolock's has the same tag
        if p.from(0).contains(&"[partiallytrapped]") && id != known.octolock {
            id = known.partiallytrapped;
        }
        if id == known.powertrick && self.pool[m].vols.has(id) {
            self.pool[m].swap_attack_defense();
        }
        if id == known.futuresight || id == known.doomdesire {
            // it lands now, a hit of the one that used it
            self.end_action();
            let Some((side, pos)) = self.who(p.at(2)).and_then(|w| w.place()) else { return };
            if let Some((source, mv)) = self.sides[side].future[pos].take() {
                self.landing = Some(Landing { source, mv, on: m });
            }
            return;
        }
        self.pool[m].vols.delete(id);
    }

    fn raise_stall(&mut self, m: MonId) {
        let v = self.vol_for(self.ids.dex.known.stall, 2);
        self.pool[m].vols.set(v);
    }

    fn single_turn(&mut self, m: MonId, p: &Parts) {
        let known = self.ids.dex.known;
        let id = self.ids.id(effect(p.at(3)));
        if id == known.instruct {
            self.instructed = self.who(p.at(2)).and_then(|w| w.place());
            return;
        }
        if self.ids.dex.is(id, group::PROTECTS_SIDE) {
            let side = self.pool[m].side;
            self.sides[side].set_condition(super::Condition { id, turns: Some(1), layers: None, unsure: false });
            // Wide Guard and Quick Guard raise the user's stall counter when they work (onHitSide), as Protect does
            if id == known.wideguard || id == known.quickguard {
                self.raise_stall(m);
            }
            return;
        }
        if let Some((mv, stalling)) = self.act.as_ref().and_then(|a| Some((a.mv?, a.stalling))).filter(|_| id == known.protect || id == known.endure) {
            let v = self.ids.dex.mov(mv).map(|x| x.volatile).filter(|v| v.some()).unwrap_or(id);
            let v = self.vol_for(v, 1);
            self.pool[m].vols.set(v);
            if stalling {
                self.raise_stall(m);
            }
            return;
        }
        if id == known.helpinghand {
            if let Some(v) = self.pool[m].vols.get_mut(id) {
                v.multiplier = v.multiplier.map(|x| x * 3 / 2);
                return;
            }
            let v = Vol { multiplier: Some(6144), ..self.vol_for(id, 1) };
            return self.pool[m].vols.set(v);
        }
        self.add_vol(m, id);
    }

    fn activate(&mut self, m: MonId, p: &Parts) {
        let known = self.ids.dex.known;
        let raw = p.at(3);
        let id = self.ids.id(effect(raw));
        if id == known.trapped {
            // by the move's user; Jaw Lock's user by its target; a Pokémon that traps itself (No Retreat) by nobody
            let by = self.act.as_ref().and_then(|a| {
                let mv = a.mv?;
                if a.mon != m { Some(a.mon) } else if mv == known.jawlock { a.main_mon } else { None }
            });
            let v = Vol { by, ..self.vol(id) };
            self.pool[m].vols.set(v);
            if let Some(by) = by {
                self.trapper(by);
            }
            return;
        }
        let other = p.tag(4, "of").and_then(|x| self.named(x));
        match raw {
            "move: Power Split" => return self.mix_stats(m, other, Some([0, 2])),
            "move: Guard Split" => return self.mix_stats(m, other, Some([1, 3])),
            "move: Speed Swap" => return self.mix_stats(m, other, None),
            "ability: Dancer" => return self.dances(m, p), // it dances at once: a move of its own that takes no action
            "move: Lock-On" => { // its user's
                let v = self.vol_for(known.lockon, 2);
                return self.pool[m].vols.set(v);
            }
            "Skill Swap" => { // the user's new ability and the other's; not named between allies
                let Some(o) = other else { return };
                let (a, b) = if p.at(4).is_empty() { (self.pool[o].ability, self.pool[m].ability) } else { (self.ids.id(p.at(4)), self.ids.id(p.at(5))) };
                self.set_ability(m, a);
                self.set_ability(o, b);
                (self.pool[m].swapped, self.pool[o].swapped) = (true, true);
                return;
            }
            "ability: Mummy" | "ability: Lingering Aroma" => { // the one that touched it takes the ability
                if let Some(hit) = self.named(p.at(4)) {
                    self.set_ability(hit, id);
                }
                return;
            }
            "ability: Symbiosis" => { // the holder's item goes to its ally
                self.lose_item(m);
                if let Some(o) = other {
                    let item = self.ids.id(p.at(4));
                    self.gain_item(o, item);
                }
                return;
            }
            "move: Trick" => { // (Switcheroo's line says Trick too)
                self.traded = Some(Vec::new());
                return;
            }
            "ability: Cud Chew" => {
                self.cud_chew = self.who(p.at(2));
                return;
            }
            "move: Gravity" => { // it comes down, its move with it
                let vols = &mut self.pool[m].vols;
                if vols.has(known.fly) || vols.has(known.bounce) {
                    [known.fly, known.bounce, known.twoturnmove].iter().for_each(|v| vols.delete(*v));
                }
                vols.delete(known.magnetrise);
                vols.delete(known.telekinesis);
                return;
            }
            _ => {}
        }
        if raw.starts_with("move: ") && self.ids.dex.is(id, group::TRAPS) {
            return self.add_vol(m, known.partiallytrapped);
        }
        if raw == "move: Feint" || p.at(4) == "[broken]" {
            // its protection is gone (Showdown's hitStepBreakProtect)
            let dex = &self.ids.dex;
            let side = self.pool[m].side;
            self.pool[m].vols.0.retain(|v| v.id != known.stall && !dex.is(v.id, group::PROTECTS));
            self.sides[side].conditions.retain(|c| !dex.is(c.id, group::PROTECTS_SIDE));
            return;
        }
        if effect(raw) == "Commander" {
            // the Dondozo it went into is marked too, for as long as that one stays
            self.add_vol(m, known.commanding);
            if let Some(o) = other {
                self.add_vol(o, known.commanded);
            }
        }
    }

    /// Power Split and Guard Split give both the average of two stats, rounded down; Speed Swap trades the Speeds.
    fn mix_stats(&mut self, a: MonId, b: Option<MonId>, split: Option<[usize; 2]>) {
        let Some(b) = b else { return };
        let both = self.pool[a].stats.zip(self.pool[b].stats);
        for m in [a, b] {
            self.pool[m].stats_moved = true;
        }
        let new = both.map(|(mut x, mut y)| {
            match split {
                Some(stats) => for i in stats {
                    x[i] = (x[i] + y[i]).div_euclid(2);
                    y[i] = x[i];
                },
                None => std::mem::swap(&mut x[4], &mut y[4]),
            }
            (x, y)
        });
        (self.pool[a].stats, self.pool[b].stats) = (new.map(|n| n.0), new.map(|n| n.1));
    }
}
