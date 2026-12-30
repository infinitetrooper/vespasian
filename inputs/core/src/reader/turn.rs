//! What Showdown does between actions and at a turn's end, much of it without a line.

use super::{Reader, BROUGHT};
use crate::ids::group;
use crate::text::{number, Parts};
use super::mon::MonId;

/// One turn less. None: it is over.
fn less(turns: i32, unsure: bool) -> Option<i32> {
    match turns - 1 {
        n if n > 0 => Some(n),
        _ => unsure.then_some(1), // its setter may hold what makes it last: its end is a line
    }
}

impl Reader {
    pub(super) fn next_turn(&mut self, p: &Parts) {
        self.end_action();
        self.count_turn();
        self.turn = number(p.at(2)) as i32;
        self.acted = Default::default();
        self.move_phase = false;
        self.switched_this_turn = false;
        self.after_upkeep = false;
        self.in_turn = false;
        self.ready.clear();
        self.aimed = [None; 2];
        self.instructed = None;
    }

    pub(super) fn upkeep(&mut self) {
        self.end_action();
        let known = self.ids.dex.known;
        let there: Vec<MonId> = self.standing().filter(|m| self.pool[*m].on_field && !self.pool[*m].fainted).collect();
        for &m in &there {
            let m = &mut self.pool[m];
            // Slow Start's turns (its last is shown by its '-end' line)
            if m.ability == known.slowstart && !m.slow_stopped && m.active_turns != 0 && m.ability_counter > 1 {
                m.ability_counter -= 1;
            }
            if m.ability == known.cudchew && m.ability_counter != 0 {
                if m.chews_late { m.chews_late = false } else { m.ability_counter -= 1 }
            }
        }
        self.count_down(&there);
        self.after_upkeep = true;
        self.check_fainted();
    }

    /// Showdown's checkFainted (run when the turn's actions are all done): a fainted Pokémon still in its slot is shown as
    /// 'fnt' when its side has a Pokémon left to send in.
    pub(super) fn check_fainted(&mut self) {
        let fnt = self.ids.dex.known.fnt;
        for s in 0..2 {
            if self.bench_left(s) == 0 {
                continue;
            }
            let sd = &self.sides[s];
            for m in (0..2).filter_map(|pos| sd.at(pos)) {
                if self.pool[m].fainted {
                    self.pool[m].status = fnt;
                }
            }
            if let Some(f) = sd.fallen_as.filter(|f| sd.active[f.pos].is_none()) {
                self.pool[f.m].status = fnt;
            }
        }
    }

    /// A Pokémon's place in Showdown's order of its side: its slot, also once it has fainted there; on the bench, the last
    /// request's order, changed by each switch since. An opponent's order is not shown ('c').
    pub(super) fn place_of(&self, m: MonId) -> usize {
        let m = &self.pool[m];
        let sd = &self.sides[m.side];
        if let Some(pos) = sd.active.iter().position(|a| *a == Some(m.k)) {
            return pos;
        }
        let at = self.order.iter().position(|k| *k == Some(m.k)).filter(|_| sd.own);
        at.unwrap_or(2).max(2)
    }

    /// How many Pokémon of a side could still be sent in (four are brought; the fainted and those on the field cannot).
    fn bench_left(&self, s: usize) -> usize {
        let sd = &self.sides[s];
        let left = |m: MonId| !self.pool[m].fainted && !self.pool[m].on_field;
        if let Some(b) = sd.brought.as_ref().filter(|_| sd.own) {
            return b.iter().filter(|k| sd.mon(**k).is_some_and(left)).count();
        }
        let seen = || sd.mons.iter().map(|x| x.1).filter(|m| self.pool[*m].seen);
        let count = seen().count() + sd.shadow.is_some() as usize + sd.fallen_as.is_some() as usize; // (two shown under one name)
        BROUGHT.saturating_sub(count) + seen().filter(|m| left(*m)).count()
    }

    /// Showdown's nextTurn bookkeeping for the Pokémon on the field (`turn` is still the last one).
    fn count_turn(&mut self) {
        let first = self.turn == 0;
        let there: Vec<MonId> = self.standing().collect();
        for id in there {
            let mut hits = std::mem::take(&mut self.pool[id].attacked_by);
            hits.retain(|a| self.pool[a.source].on_field && !self.pool[a.source].fainted);
            hits.iter_mut().for_each(|a| a.this_turn = false);
            let known = self.ids.dex.known;
            let m = &mut self.pool[id];
            m.attacked_by = hits;
            m.newly_switched = false;
            m.last_turn_result = m.this_turn_result.take();
            if !first {
                (m.stats_raised, m.stats_lowered, m.hurt_this_turn) = (false, false, false);
            }
            if m.vols.get(known.choicelock).is_some_and(|c| !self.ids.dex.is(m.item, group::CHOICE) || !m.moves.contains(&c.mv)) {
                m.vols.delete(known.choicelock);
            }
            if !m.fainted {
                m.active_turns += 1;
            }
        }
    }

    /// The turns that run out at the turn's end.
    fn count_down(&mut self, there: &[MonId]) {
        let known = self.ids.dex.known;
        for &m in there {
            let m = &mut self.pool[m];
            if m.status == known.slp {
                m.vols.delete(known.lockedmove);
            }
            let mut over = Vec::new();
            for v in m.vols.0.iter_mut().filter(|v| self.ids.dex.is(v.id, group::SILENT_END)) {
                let Some(n) = &mut v.turns else { continue };
                *n -= 1;
                if *n <= 0 {
                    over.push(v.id);
                    if v.id == known.twoturnmove && v.mv.some() {
                        over.push(v.mv);
                    }
                }
            }
            for id in over {
                m.vols.delete(id);
            }
        }
        for sd in &mut self.sides {
            sd.conditions.retain_mut(|c| {
                let Some(n) = c.turns else { return true };
                c.turns = less(n, c.unsure);
                c.turns.is_some()
            });
        }
        let f = &mut self.field;
        if let Some(n) = f.weather_turns.filter(|_| f.weather.some()) {
            f.weather_turns = less(n, f.weather_unsure);
            if f.weather_turns.is_none() {
                f.weather = Default::default();
            }
        }
        if let Some(n) = f.terrain_turns.filter(|_| f.terrain.some()) {
            f.terrain_turns = less(n, f.terrain_unsure);
            if f.terrain_turns.is_none() {
                f.terrain = Default::default();
            }
        }
        f.pseudo.retain_mut(|(_, turns)| {
            let Some(n) = *turns else { return true };
            *turns = less(n, false);
            turns.is_some()
        });
    }
}
