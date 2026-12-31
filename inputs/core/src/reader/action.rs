//! Moves: when a Pokémon's action starts, what its lines say came of it, and the records Showdown makes as it ends.

use super::mon::{own_move, Attack, MonId, Place, Vol, Who};
use super::{Last, Reader, Start};
use crate::ids::{group, Move, Sym};
use crate::text::{after_move, effect, ident, number, Parts};

/// A target of the move being read, from its first mention.
#[derive(Clone)]
pub(super) struct Target {
    side: usize,
    k: usize,
    pub(super) mon: MonId,
    slot: Option<Place>,
    pub(super) damage: i32,
    /// its damage lines
    pub(super) hits: i32,
    failed: bool,
    neutral: bool,
    /// a Substitute took it
    pub(super) sub: bool,
    /// a line shows the move did something to it
    effect: bool,
    /// a line shows its stats changed
    boosted: bool,
}

/// The move action being read.
#[derive(Clone)]
pub(super) struct Act {
    pub(super) slot: Place,
    pub(super) k: usize,
    pub(super) mon: MonId,
    pub(super) mv: Option<Sym>,
    pub(super) targets: Vec<Target>,
    /// the slots a '[spread]' tag lists
    spread: Option<Vec<Place>>,
    hit_count: Option<i32>,
    failed: bool,
    /// its result is neither a success nor a failure
    neutral: bool,
    cant: bool,
    recharge: bool,
    no_target: bool,
    pub(super) charging: bool,
    /// whom the '|move|' line names
    pub(super) main: Option<Who>,
    pub(super) main_mon: Option<MonId>,
    /// the untagged damage of its user is the move's cost
    pub(super) costs: bool,
    pub(super) stalling: bool,
    still: bool,
    /// a move beside the action its Pokémon has or had this turn (Dancer, Instruct)
    extra: bool,
    worked: bool,
    intimidates: bool,
    /// a move of its own stats only: whether any was there to change, and whether one did
    self_boosts: Option<bool>,
    pub(super) tired: bool,
    /// its user fainted after it, from what it costs
    felled_after: bool,
    /// the Metronome item's volatile as it was before this move counted
    metronome: Option<(MonId, Vol)>,
}

impl Act {
    fn new(slot: Place, k: usize, mon: MonId) -> Act {
        Act { slot, k, mon, mv: None, targets: Vec::new(), spread: None, hit_count: None, failed: false, neutral: false, cant: false,
            recharge: false, no_target: false, charging: false, main: None, main_mon: None, costs: false, stalling: false, still: false,
            extra: false, worked: false, intimidates: false, self_boosts: None, tired: false, felled_after: false, metronome: None }
    }

    /// What was `prev`'s is `m`'s: the end of an Illusion.
    pub(super) fn moved(&mut self, prev: MonId, m: MonId, side: usize, k: usize) {
        if self.mon == prev {
            (self.mon, self.k) = (m, k);
        }
        if self.main_mon == Some(prev) {
            self.main_mon = Some(m);
        }
        if let Some(i) = self.targets.iter().position(|t| t.mon == prev) {
            let t = Target { mon: m, side, k, ..self.targets.remove(i) };
            self.targets.retain(|x| (x.side, x.k) != (side, k));
            self.targets.push(t);
        }
    }

    /// Its user fainted, by a line with this '[from]'.
    pub(super) fn felled_by_line(&mut self, from: Option<&str>) {
        // (High Jump Kick's crash, Steel Beam's cost: the line names the move)
        self.felled_after = from.is_some_and(|f| matches!(f, "Recoil" | "item: Life Orb") || (f != "move" && f.bytes().all(|b| b.is_ascii_lowercase())));
    }
}

impl Who {
    pub(super) fn place(self) -> Option<Place> {
        Some((self.side, self.pos?))
    }
}

/// The lines that show a move did something to a target.
fn shows_effect(cmd: &str) -> bool {
    matches!(cmd, "-heal" | "-status" | "-boost" | "-unboost" | "-start" | "-singleturn" | "-item" | "-enditem" | "-activate" | "-setboost"
        | "-clearboost" | "-clearpositiveboost" | "-clearnegativeboost" | "-transform" | "-swapboost" | "-curestatus" | "-sethp" | "-copyboost"
        | "-invertboost" | "-singlemove" | "-formechange" | "drag" | "-ability" | "-endability")
}

fn of_item_or_ability(from: Option<&str>) -> bool {
    from.is_some_and(|f| f.starts_with("item: ") || f.starts_with("ability: "))
}

impl Reader {
    fn data(&self, mv: Sym) -> Option<Move> {
        self.ids.dex.mov(mv).copied()
    }

    /// Whether a status move changes its target's stats (Charm, Swagger).
    fn boosts_only(&self, mv: Sym) -> bool {
        self.data(mv).is_some_and(|m| m.status && m.boosts && !m.on_self)
    }

    /// The target record of the move action being read.
    pub(super) fn target(&mut self, id: Who) -> Option<&mut Target> {
        self.act.as_ref()?;
        let mon = self.mon_of(id)?;
        let k = self.pool[mon].k;
        let list = &mut self.act.as_mut()?.targets;
        let at = match list.iter().position(|t| (t.side, t.k) == (id.side, k)) {
            Some(i) => i,
            None => {
                list.push(Target { side: id.side, k, mon, slot: id.place(), damage: 0, hits: 0, failed: false, neutral: false, sub: false,
                    effect: false, boosted: false });
                list.len() - 1
            }
        };
        list.get_mut(at)
    }

    pub(super) fn is_user(&self, id: Who) -> bool {
        self.act.as_ref().is_some_and(|a| id.side == a.slot.0 && self.k(id) == Some(a.k))
    }

    /// Whether another Pokémon still has a move to make this turn (Showdown's queue.willAct()).
    pub(super) fn others_pending(&self) -> bool {
        let slot = self.act.as_ref().map(|a| a.slot);
        (0..2).flat_map(|s| [(s, 0), (s, 1)]).any(|(s, x)| {
            self.sides[s].at(x).is_some_and(|m| self.pool[m].on_field && !self.pool[m].fainted) && !self.acted[s][x] && slot != Some((s, x))
        })
    }

    /// The Pokémon in this slot still has its move action of this turn to run (Showdown's queue.willMove).
    pub fn will_act(&self, (s, x): Place) -> bool {
        self.in_turn && !self.after_upkeep && self.sides[s].at(x).is_some_and(|m| self.pool[m].on_field && !self.pool[m].fainted)
            && !self.acted[s][x] && self.act.as_ref().is_none_or(|a| a.slot != (s, x)) && self.starting != Some((s, x))
    }

    // boosts of the move being read ------------------------------------------------------------------------------
    /// A stat move whose boosts all changed nothing has failed: on its user (Showdown: boost() false, no effect), or on a target
    /// that kept them all (Charm at -6).
    pub(super) fn note_boost(&mut self, who: Who, n: i32, p: &Parts) {
        if p.tag(5, "from").is_some_and(|f| !f.is_empty()) {
            return;
        }
        let Some(mv) = self.act.as_ref().and_then(|a| a.mv) else { return };
        if self.is_user(who) {
            if self.data(mv).is_some_and(|m| m.status && m.boosts && m.on_self) {
                self.act.iter_mut().for_each(|a| a.self_boosts = Some(a.self_boosts.unwrap_or(false) || n != 0));
            }
        } else if self.boosts_only(mv) {
            if let Some(t) = self.target(who).filter(|_| n != 0) {
                t.boosted = true;
            }
        }
    }

    // what a line inside a move action says about its outcome on each target (Showdown's hit steps) -----------------
    pub(super) fn note(&mut self, cmd: &str, p: &Parts) {
        let who = self.who(p.at(2));
        let user = who.is_some_and(|w| self.is_user(w));
        let Some(a) = &mut self.act else { return };
        let Some(mv) = a.mv else {
            // before the move line: the action's Pokémon could not move (BeforeMove failed)
            if cmd == "cant" || (cmd == "-damage" && p.at(4).contains("confusion")) {
                a.cant = true;
            }
            if cmd == "cant" && p.at(3) == "recharge" {
                a.recharge = true;
            }
            return;
        };
        let known = self.ids.dex.known;
        let data = self.data(mv);
        let status = data.is_some_and(|m| m.status);
        let from = p.tag(3, "from");
        let of = p.tag(3, "of").and_then(|x| self.who(x));
        let eff = self.ids.id(effect(p.at(3)));
        let protects = self.ids.dex.is(eff, group::PROTECTS);
        let blocked = self.ids.dex.is(eff, group::FAIL_ACTIVATE);
        let foe = who.filter(|_| !user);
        if let Some(w) = foe.filter(|_| shows_effect(cmd) && !of_item_or_ability(from)) {
            let block = cmd == "-activate" && (protects || blocked);
            if let Some(t) = self.target(w).filter(|_| !block) {
                t.effect = true;
            }
        } else if user && matches!(cmd, "-ability" | "-start" | "-copyboost" | "-swapboost" | "-transform" | "-activate") && !of_item_or_ability(from) {
            // a move that shows its effect on the user, naming the target (Role Play, Reflect Type, Skill Swap, Psych Up, Power
            // Swap, Transform)
            let at = match cmd {
                "-copyboost" | "-swapboost" | "-transform" => self.who(p.at(3)),
                _ if mv == known.conversion2 => self.act.as_ref().and_then(|a| a.main),
                _ => of,
            };
            self.on_target(at, |t| t.effect = true);
        }
        match cmd {
            "-block" => {
                if self.ids.dex.is(eff, group::VEILS) && status {
                    if user {
                        self.act.iter_mut().for_each(|a| a.failed = true); // (Rest)
                    } else {
                        self.on_target(who, |t| t.failed = true);
                    }
                }
            }
            "-immune" | "-miss" => {
                let at = if cmd == "-miss" { self.who(p.at(3)).or(who) } else { who };
                let intimidates = self.act.as_ref().is_some_and(|a| a.intimidates);
                let t = at.and_then(|w| self.target(w));
                // Swagger on one that cannot be confused: its Attack rose. And not the move: the Intimidate it gave (Role Play,
                // Skill Swap), or the status that Synchronize sent back
                let boosted = t.as_ref().is_some_and(|t| t.boosted);
                if boosted || cmd == "-immune" && (intimidates || t.as_ref().is_some_and(|t| t.hits > 0)) {
                    return;
                }
                match t {
                    Some(t) => t.failed = true,
                    None => self.act.iter_mut().for_each(|a| a.failed = true),
                }
            }
            "-fail" => self.note_fail(p, who, user, mv, data),
            "-activate" => {
                if eff == known.powder && user {
                    self.metronome_undo(); // Powder's TryMove (priority -1)
                }
                let sub = eff == known.substitute && p.tag(4, "damage").is_some();
                match who.and_then(|w| self.target(w)) {
                    Some(t) if protects => t.neutral = true,
                    Some(t) if blocked && !t.boosted => (t.failed, t.effect) = (true, false),
                    Some(t) if sub => t.sub = true,
                    None if protects => self.act.iter_mut().for_each(|a| a.neutral = true),
                    _ => {}
                }
            }
            // the hit that breaks a Substitute (a Pokémon's own ends only as it leaves)
            "-end" if eff == known.substitute && !status => self.on_target(foe, |t| t.sub = true),
            "cant" => {
                // a move blocked by an ability on the target side (Queenly Majesty): '[of]' the user. Or by the move's own check
                // (Pollen Puff under Heal Block). Both stop it before the Metronome item's step
                let by = p.tag(4, "of").filter(|x| !x.is_empty());
                let by_user = by.and_then(|x| self.who(x)).is_some_and(|w| self.is_user(w));
                if by_user {
                    self.act.iter_mut().for_each(|a| a.failed = true);
                }
                if by_user || (by.is_none() && user) {
                    self.metronome_undo();
                }
            }
            "-ability" => {
                if eff == known.intimidate {
                    self.act.iter_mut().for_each(|a| a.intimidates = true);
                }
                if from == Some("move: Doodle") {
                    let main = self.act.as_ref().and_then(|a| a.main);
                    self.on_target(main, |t| t.effect = true);
                }
                // an ability that takes the move in and boosts instead
                if self.ids.dex.is(eff, group::ABSORB_BOOST) {
                    if let Some(t) = who.and_then(|w| self.target(w)) {
                        t.failed = true;
                    }
                }
            }
            "-start" => {
                let confuses = p.at(3) == "confusion" && self.boosts_only(mv); // (Swagger at +6)
                if let Some(t) = who.filter(|_| confuses || p.at(3) == "ability: Flash Fire").and_then(|w| self.target(w)) {
                    if confuses { t.boosted = true } else { t.failed = true }
                }
            }
            "-heal" => {
                if matches!(from, Some("ability: Water Absorb" | "ability: Volt Absorb" | "ability: Earth Eater" | "ability: Dry Skin")) {
                    if let Some(t) = who.and_then(|w| self.target(w)) {
                        t.failed = true;
                    }
                }
            }
            "-hitcount" => {
                let n = number(p.at(3)) as i32;
                self.act.iter_mut().for_each(|a| a.hit_count = Some(n));
            }
            "move" => self.note_move(p, who, user, mv, data),
            "-anim" => {
                // a charge move that fires at once (Solar Beam in sun, Electro Shot in rain): no charge turn
                let Some(a) = self.act.as_mut().filter(|a| a.charging && user) else { return };
                a.charging = false;
                let (mon, no_main) = (a.mon, a.main.is_none());
                self.pool[mon].vols.delete(mv);
                self.pool[mon].vols.delete(known.twoturnmove);
                if let Some(w) = self.who(p.at(4)).filter(|_| no_main) {
                    self.aim(w);
                }
            }
            _ => {}
        }
    }

    /// Marks the target `who`, unless that is the user.
    fn on_target(&mut self, who: Option<Who>, mark: impl FnOnce(&mut Target)) {
        if let Some(t) = who.filter(|w| !self.is_user(*w)).and_then(|w| self.target(w)) {
            mark(t);
        }
    }

    /// The move's line names `w`.
    fn aim(&mut self, w: Who) {
        let mon = self.mon_of(w);
        if let Some(a) = &mut self.act {
            (a.main, a.main_mon) = (Some(w), mon);
        }
        self.on_target(Some(w), |_| {});
    }

    fn note_fail(&mut self, p: &Parts, who: Option<Who>, user: bool, mv: Sym, data: Option<Move>) {
        let known = self.ids.dex.known;
        let eff = p.at(3);
        let Some((mon, stalling, still)) = self.act.as_ref().map(|a| (a.mon, a.stalling, a.still)) else { return };
        if stalling && user && self.others_pending() {
            self.pool[mon].vols.delete(known.stall);
        }
        if mv == known.allyswitch && user {
            // nobody to trade with: counted; its chance failed: cleared
            if eff == "move: Ally Switch" { self.add_vol(mon, known.allyswitch) } else { self.pool[mon].vols.delete(known.allyswitch) }
        }
        if mv == known.corrosivegas {
            // (on one without an item: it was hit all the same)
            if let Some(t) = who.and_then(|w| self.target(w)) {
                t.effect = true;
            }
            return;
        }
        if mv == known.allyswitch && eff == "move: Ally Switch" {
            return; // (its onHit gives NOT_FAIL)
        }
        // a status that did not come back to the user (Synchronize)
        let id = self.ids.id(eff);
        if user && !eff.contains(':') && self.ids.dex.condition(id).is_some_and(|c| c.status) && !data.is_some_and(|m| m.on_self) {
            return;
        }
        let named = self.ids.id(after_move(eff));
        if user && eff.starts_with("move: ") && named == mv && p.tag(4, "weak").is_none() && mv != known.substitute && mv != known.shedtail {
            self.act.iter_mut().for_each(|a| a.neutral = true); // the move's own TryMove check (Double Shock: null)
            if data.is_some_and(|m| m.tries) {
                self.metronome_undo();
            }
            return;
        }
        // the weather's TryMove check: before the Metronome item's
        if user && matches!(p.tag(4, "from"), Some("Primordial Sea" | "Desolate Land")) {
            self.metronome_undo();
        }
        let foe = who.filter(|_| !user);
        if eff == "unboost" {
            // a stat drop stopped (Clear Body): the move itself went through, unless it is all it does
            let all = self.boosts_only(mv);
            if let Some(t) = foe.and_then(|w| self.target(w)).filter(|_| !all) {
                t.effect = true;
            }
            return;
        }
        if eff.is_empty() && user && self.into_substitute(mv, data) {
            self.act.iter_mut().for_each(|a| a.worked = true);
            return;
        }
        if eff == "heal" && mv == known.rest {
            self.act.iter_mut().for_each(|a| a.failed = true); // Rest at full HP does nothing
            return;
        }
        if eff == "heal" && !still {
            return; // a heal move's own check (Synthesis: NOT_FAIL), not the generic one
        }
        match foe.and_then(|w| self.target(w)) {
            Some(t) => t.failed = true,
            None => self.act.iter_mut().for_each(|a| a.failed = true),
        }
    }

    /// A move line inside the action: a move that this one calls, or that took it.
    fn note_move(&mut self, p: &Parts, who: Option<Who>, user: bool, mv: Sym, data: Option<Move>) {
        let from = p.tag(4, "from").unwrap_or("");
        let called = self.ids.id(p.at(3));
        // (Copycat, Sleep Talk, Me First): Showdown's useMove on the same user; what comes of it is what came of the action
        if user && from.starts_with("move: ") && self.ids.id(after_move(from)) == mv && data.is_some_and(|m| m.calls) {
            let Some(a) = self.act.take() else { return };
            self.act = Some(Act { extra: a.extra, ..Act::new(a.slot, a.k, a.mon) });
            self.set_move(called, p);
            return;
        }
        // bounced back: the target's TryHit gives null, which Showdown counts as a failure; snatched: so is the PrepareHit of the
        // one it was taken from. The lines that follow belong to the bouncer's move
        if matches!(from, "ability: Magic Bounce" | "move: Magic Coat" | "move: Snatch") {
            let Some(w) = who else { return };
            if let Some(t) = self.target(w) {
                t.failed = true;
            }
            self.act.iter_mut().for_each(|a| a.failed = true);
            if let (Some(m), Some(slot)) = (self.mon_of(w), w.place()) {
                self.outer.extend(self.act.take());
                self.act = Some(Act::new(slot, self.pool[m].k, m));
                self.set_move(called, p);
            }
        }
    }

    /// A status move that a Substitute stopped: '-fail' on its user, and Showdown counts it as one that worked. The line hides the
    /// target, so one of the opponent's that failed for another reason beside a Substitute is taken for this too; it is taken to be
    /// aimed at the player's side.
    fn into_substitute(&self, mv: Sym, data: Option<Move>) -> bool {
        let (Some(a), Some(m)) = (&self.act, data) else { return false };
        let known = &self.ids.dex.known;
        if !a.still || !m.status || m.bypasses_substitute || m.no_target || (self.pool[a.mon].ability == known.infiltrator && m.infiltrates) {
            return false;
        }
        let there = |(s, x): Place| self.sides[s].at(x).filter(|m| self.pool[*m].on_field && !self.pool[*m].fainted);
        let covered = |at: Place| there(at).is_some_and(|m| self.pool[m].vols.has(known.substitute));
        let me = a.slot.0;
        let aimed = if me == self.me { self.aimed[a.slot.1].filter(|x| x.0 == mv).and_then(|x| x.1) } else { None };
        match aimed {
            // (one aimed at an opponent that is gone goes to the other one)
            Some(at) if at.0 != me => [at, (at.0, 1 - at.1)].into_iter().find(|x| there(*x).is_some()).is_some_and(covered),
            Some(at) => covered(at),
            None => covered((1 - me, 0)) || covered((1 - me, 1)),
        }
    }

    // the end of an action -------------------------------------------------------------------------------------------
    /// Ends the move action being read: its result (Showdown's moveThisTurnResult), the 'attacked by' records and the hit counts
    /// (Rage Fist) on its targets.
    pub(super) fn end_action(&mut self) {
        while let Some(outer) = self.outer.pop() {
            self.end_one();
            self.act = Some(outer);
        }
        self.end_one();
    }

    fn end_one(&mut self) {
        if self.act.as_ref().is_some_and(|a| a.charging) {
            self.metronome_undo(); // a charge turn: the move's TryMove gives null before the item's step
        }
        let Some(mut a) = self.act.take() else { return };
        let known = self.ids.dex.known;
        let user = a.mon;
        if a.mv == Some(known.beakblast) {
            self.pool[user].vols.delete(known.beakblast); // (its onAfterMove)
        }
        let Some(mv) = a.mv else {
            if a.cant {
                let m = &mut self.pool[user];
                m.this_turn_result = if a.recharge || m.fainted { None } else { Some(false) }; // (mustrecharge gives null; so does a faint)
                if let Some(two) = m.vols.get(known.twoturnmove).copied() {
                    // the charged move is aborted
                    m.vols.delete(known.twoturnmove);
                    m.vols.delete(two.mv);
                }
            }
            return;
        };
        let data = self.data(mv);
        let smart = data.is_some_and(|m| m.smart);
        let mut targets = std::mem::take(&mut a.targets);
        targets.retain(|t| (t.side, t.k) != (a.slot.0, a.k));
        let result = if a.no_target {
            Some(false)
        } else if a.worked && !targets.iter().any(|t| t.boosted || t.effect) {
            Some(true)
        } else if data.is_some_and(|m| m.no_target) {
            if a.failed || a.self_boosts == Some(false) { Some(false) } else if a.neutral { None } else { Some(true) }
        } else {
            // one whose stats all stayed as they were (Charm at -6, Clear Body): Showdown's boost() did nothing
            if self.boosts_only(mv) {
                targets.iter_mut().filter(|t| !t.boosted && !t.neutral).for_each(|t| t.failed = true);
            }
            let any_fail = a.failed || targets.iter().any(|t| t.failed);
            let landed;
            if let Some(spread) = &a.spread {
                // '[spread]' lists the targets left after the hit steps (the move's result); a target whose effect then failed
                // (Life Dew on a full-HP ally) gets no record
                targets.retain(|t| t.slot.is_some_and(|s| spread.contains(&s)));
                landed = !targets.is_empty() || spread.contains(&a.slot);
                targets.retain(|t| !t.failed);
            } else {
                let main = a.main_mon.map(|m| (self.pool[m].side, self.pool[m].k));
                let stopped = a.failed || a.neutral;
                targets.retain(|t| !t.failed && !t.neutral
                    && (t.hits > 0 || t.sub || (!stopped && !smart && Some((t.side, t.k)) == main)));
                landed = !targets.is_empty() || (a.main_mon == Some(user) && !stopped);
            }
            let result = if a.worked { Some(true) } else if a.charging { None } else if landed { Some(true) } else if any_fail { Some(false) } else { None };
            // the per-target records Showdown makes after the hit loop (gotAttacked; Rage Fist's count)
            for t in &targets {
                if t.hits == 0 && (t.sub || !t.effect) {
                    continue; // nothing happened to it (Pollen Puff on a full-HP ally: NOT_FAIL)
                }
                let hit = t.hits > 0 && !data.is_some_and(|m| m.status);
                let m = &mut self.pool[t.mon]; // (one that fainted from the hit still gets the record: it is made after the faint)
                if !m.on_field && !m.fainted {
                    continue; // dragged out (Whirlwind): the switch-out cleared it
                }
                m.attacked_by.push(Attack { source: user, mv, slot: a.slot, this_turn: true, hit, damage: if hit { t.damage } else { 0 } });
                if hit {
                    m.times_attacked += a.hit_count.filter(|_| !smart).unwrap_or(t.hits);
                }
            }
            if data.is_some_and(|m| m.rampage) {
                self.rampage(&a, mv, result);
            }
            result
        };
        // a user that fainted inside its move (Rocky Helmet: in the hit loop, whose faints are resolved before the result is set)
        // keeps the result; one that fainted after it (recoil, Life Orb) was cleared afterwards
        let m = &mut self.pool[user];
        if !m.fainted && !m.on_field {
            return; // dragged out during its own action (Red Card): switching out cleared it
        }
        if !m.fainted || !a.felled_after {
            m.this_turn_result = result;
        }
    }

    /// Outrage and the like: two or three turns, then confusion. One that did not hit ends it at once (onAfterMove). Its last turn
    /// is shown by the confusion; where that is kept off (Own Tempo) only by the third turn.
    fn rampage(&mut self, a: &Act, mv: Sym, result: Option<bool>) {
        let id = self.ids.dex.known.lockedmove;
        let m = &mut self.pool[a.mon];
        let used = m.vols.get(id).map_or(0, |v| v.used) + 1;
        if result != Some(true) || a.tired || m.fainted || used >= 3 {
            m.vols.delete(id);
        } else {
            m.vols.set(Vol { id, mv, used, turns: Some(2), ..Vol::default() });
        }
    }

    // the start of an action --------------------------------------------------------------------------------------------
    /// A line that starts a Pokémon's move action, before the state reads it.
    pub(super) fn action_start(&mut self, cmd: &str, p: &Parts) -> Option<Start> {
        let known = self.ids.dex.known;
        match cmd {
            "move" if own_move(p) => {}
            "cant" if p.tag(4, "of").is_none_or(str::is_empty) => {} // (else blocked by the target's ability: part of the user's action)
            "-activate" if matches!(p.at(3), "confusion" | "move: Attract") => {} // (shown before it moves)
            "-curestatus" if matches!(p.at(3), "slp" | "frz") && p.at(4) == "[msg]" => {
                // woken or thawed at the start of its own move: not by its berry, not by a hit of a Fire or a thawing move inside
                // another Pokémon's move, and not by Uproar, which wakes everyone on the field before it hits
                let who = self.who(p.at(2));
                if self.eating.is_some() && self.eating == who {
                    return None;
                }
                if let Some(mv) = self.act.as_ref().and_then(|a| a.mv) {
                    let k = who.and_then(|w| Some((w.side, self.k(w)?)));
                    let hit = self.act.iter().flat_map(|a| &a.targets).any(|t| Some((t.side, t.k)) == k && t.hits > 0);
                    let thaws = self.data(mv).is_some_and(|m| m.thaws || (self.ids.text(m.kind) == "fire" && !m.status));
                    if p.at(3) == "frz" && hit && thaws || mv == known.uproar && p.at(3) == "slp" && self.last_cmd != Last::Other {
                        return None;
                    }
                }
            }
            "-formechange" if p.at(3).starts_with("Aegislash") => {} // Stance Change, before its move
            _ => return None,
        }
        let slot = ident(p.at(2)).and_then(|i| Some((i.side, i.pos?)))?;
        let real = self.outer.first().or(self.act.as_ref()); // (not a bounced move inside it)
        if real.is_some_and(|a| a.slot == slot && (!a.extra || a.mv.is_none())) {
            return None; // the same action goes on
        }
        let there = self.sides[slot.0].at(slot.1);
        if self.instructed == Some(slot) {
            // Instruct: the move again, beside the action of its own it had or still has
            self.instructed = None;
            self.end_action();
            self.begin_extra(slot, there?);
            return None;
        }
        if self.acted[slot.0][slot.1] {
            return None;
        }
        self.end_action();
        let (m, k) = (self.sides[slot.0].at(slot.1)?, self.sides[slot.0].active[slot.1]?);
        if cmd == "cant" && p.at(3) == "flinch" {
            self.add_vol(m, known.flinch); // added unseen by the hit
        }
        // Counter, Mirror Coat and Chilly Reception are got ready at the turn's start, which no line shows: their own action does
        let mv = if cmd == "move" { self.ids.id(p.at(3)) } else { Sym::NONE };
        if self.ids.dex.is(mv, group::COUNTERS) {
            let v = self.vol_for(mv, 1);
            self.pool[m].vols.set(v);
        }
        self.starting = Some(slot); // the queue no longer holds the action being started
        let view = self.view();
        self.starting = None;
        self.move_phase = true;
        self.acted[slot.0][slot.1] = true;
        let mon = &mut self.pool[m];
        mon.active_move_actions += 1;
        mon.vols.delete(known.glaiverush); // removed before its next move (onBeforeMove)
        mon.vols.delete(known.destinybond);
        if !self.ids.dex.is(mon.item, group::CHOICE) {
            mon.vols.delete(known.choicelock);
        }
        self.act = Some(Act::new(slot, k, m));
        Some(Start { slot, k, view })
    }

    fn begin_extra(&mut self, slot: Place, m: MonId) {
        let destinybond = self.ids.dex.known.destinybond;
        let mon = &mut self.pool[m];
        mon.active_move_actions += 1;
        mon.vols.delete(destinybond);
        self.act = Some(Act { extra: true, ..Act::new(slot, mon.k, m) });
    }

    /// Dancer: a move of its own that takes no action.
    pub(super) fn dances(&mut self, m: MonId, p: &Parts) {
        self.end_action();
        if let Some(slot) = self.who(p.at(2)).and_then(|w| w.place()) {
            self.begin_extra(slot, m);
        }
    }

    pub(super) fn moved(&mut self, p: &Parts) {
        let Some(who) = self.who(p.at(2)) else { return };
        let Some(m) = self.mon_of(who) else { return };
        let mv = self.ids.id(p.at(3));
        if self.act.as_ref().is_some_and(|a| Some(a.slot) == who.place() && a.mv.is_none() && (own_move(p) || a.extra)) {
            self.set_move(mv, p);
        }
        self.pool[m].last_move = mv;
        self.metronome_use(m, who, mv, p);
    }

    /// The Metronome item's count of uses in a row (Showdown's items.js metronome, onTryMove at priority -2). It runs at the move's
    /// TryMove step, after the '|move|' line, for every move that gets there (not a move that calls another): the count goes up when
    /// the move is the last one and the user's move last turn worked, a two-turn move's second turn makes it 1 (a new move) or one
    /// more, anything else makes it 0; the item no longer held or ignored, the volatile goes. A move that stops before that step does
    /// not change it: one with no target at all, a charge turn, and the ones `note` undoes from the lines that follow.
    fn metronome_use(&mut self, m: MonId, who: Who, mv: Sym, p: &Parts) {
        let known = self.ids.dex.known;
        let Some(v) = self.pool[m].vols.get(known.metronome).copied() else { return };
        if p.tag(4, "notarget").is_some() && p.at(4).is_empty() {
            return; // Showdown's first '[notarget]' check comes before TryMove
        }
        if !self.may_hold(m, known.metronome) || self.ignores_item(m) {
            self.pool[m].vols.delete(known.metronome);
        } else if !self.data(mv).is_some_and(|x| x.calls) {
            let mon = &mut self.pool[m];
            let more = v.count.unwrap_or(0) + 1;
            let count = if v.mv == mv && mon.last_turn_result == Some(true) {
                more
            } else if mon.vols.has(known.twoturnmove) {
                if v.mv != mv { 1 } else { more }
            } else {
                0
            };
            mon.vols.set(Vol { mv, count: Some(count), ..v });
        }
        if self.is_user(who) {
            self.act.iter_mut().for_each(|a| a.metronome = Some((m, v)));
        }
    }

    /// The move stopped before its TryMove step reached the Metronome item: its count is as it was.
    fn metronome_undo(&mut self) {
        if let Some((m, v)) = self.act.as_mut().and_then(|a| a.metronome.take()) {
            self.pool[m].vols.set(v);
        }
    }

    fn set_move(&mut self, mv: Sym, p: &Parts) {
        let known = self.ids.dex.known;
        let main = self.who(p.at(4));
        let main_mon = main.and_then(|w| self.mon_of(w));
        let Some(a) = &mut self.act else { return };
        let user = a.mon;
        a.mv = Some(mv);
        a.costs = self.ids.dex.is(mv, group::COSTS);
        (a.main, a.main_mon) = (main, main_mon);
        a.no_target |= p.tag(4, "notarget").is_some();
        a.still |= p.tag(4, "still").is_some();
        a.stalling |= self.ids.dex.is(mv, group::STALLING); // its counter: set when it works, dropped when its chance fails
        if p.tag(4, "miss").is_some() {
            if let Some(t) = main.and_then(|w| self.target(w)) {
                t.failed = true;
            }
        }
        if let Some(list) = p.tag(4, "spread") {
            let slots: Vec<Place> = list.split(',').filter_map(|x| {
                let x = x.trim();
                Some((super::side_of(x)?, match x.as_bytes().get(2)? { b'a' => 0, b'b' => 1, _ => return None }))
            }).collect();
            for &(s, x) in &slots {
                if let Some(m) = self.sides[s].active[x].and_then(|k| self.sides[s].mon(k)) {
                    self.target(Who { side: s, pos: Some(x), name: self.pool[m].shown_name });
                }
            }
            self.act.iter_mut().for_each(|a| a.spread = Some(slots.clone()));
        } else {
            self.on_target(main, |_| {});
        }
        let own = own_move(p); // the Pokémon's own move (not a bounced one)
        if p.tag(4, "from") == Some("lockedmove") {
            if mv != known.uproar {
                self.pool[user].vols.delete(mv); // a two-turn move's second turn
            }
        } else if own {
            self.pool[user].vols.delete(known.lockedmove);
        }
        // a choice item locks the move in when it is used (choicelock onStart)
        if own && self.ids.dex.is(self.pool[user].item, group::CHOICE) && !self.ignores_item(user) && !self.pool[user].vols.has(known.choicelock) {
            let v = Vol { mv, ..self.vol(known.choicelock) };
            self.pool[user].vols.set(v);
        }
    }

    pub(super) fn cant(&mut self, p: &Parts) {
        let Some(m) = self.named(p.at(2)) else { return };
        let known = self.ids.dex.known;
        match p.at(3) {
            "recharge" => self.pool[m].vols.delete(known.mustrecharge),
            "flinch" => self.add_vol(m, known.flinch),
            _ => {}
        }
    }
}
