//! The reader's state as the calculator's input.

use super::mon::{MonId, Vol};
use super::Reader;
use crate::belief::Belief;
use crate::ids::{Name, Sym};
use std::sync::Arc;
use vespasian_calc::hidden;
use vespasian_calc::input::{self, sym_of, AttackedBy, Boosts, Input, Mon, PseudoWeather, Side, SideCondition, Sides, Spread, StatTable, Stats,
    Volatile};

/// What the input leaves empty of an opponent's sheet entry because no line has shown it (closed sheets).
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Hidden {
    pub sheet_item: bool,
    pub item: bool,
    pub sheet_ability: bool,
    pub ability: bool,
    pub base_ability: bool,
    /// it lost an item in this stay, and its ability is hidden: Unburden is up if it has that
    pub lost_item: bool,
    /// the count of a Metronome that it may hold
    pub metronome: Option<Volatile>,
}

/// The calculator's input at one moment, with what is hidden in it, by the opponent's sheet entries (none with open sheets).
#[derive(Clone, Debug)]
pub struct View {
    pub input: Input,
    pub hidden: Vec<Hidden>,
}

pub(super) fn no_spread() -> Spread {
    let all = |n| StatTable { hp: n, atk: n, def: n, spa: n, spd: n, spe: n };
    Spread { nature: input::Sym::EMPTY, evs: all(0), ivs: all(31) }
}

/// The dictionary's word for a text that is always in it.
pub(crate) fn word(s: &str) -> input::Sym {
    sym_of(s).unwrap_or(input::Sym::EMPTY)
}

impl Reader {
    /// The calculator's name for an id.
    pub fn code(&mut self, s: Sym) -> input::Sym {
        let c = self.ids.dex.calc(s)[0];
        if !c.is_empty() || !s.some() { c } else { self.text_code(&self.ids.text(s).to_string()) }
    }

    fn text_code(&mut self, text: &str) -> input::Sym {
        sym_of(text).unwrap_or_else(|| {
            let k = self.extra.iter().position(|x| *x == text).unwrap_or_else(|| {
                self.extra.push(text.to_string());
                self.extra.len() - 1
            });
            input::Sym(-(1 + k as i32))
        })
    }

    fn type_code(&mut self, s: Sym) -> input::Sym {
        if s.some() { self.ids.dex.calc(s)[1] } else { self.text_code("???") }
    }

    fn name_code(&mut self, n: Name) -> input::Sym {
        if let Some(x) = self.name_codes.iter().find(|x| x.0 == n) {
            return x.1;
        }
        let text = self.ids.name_text(n).to_string();
        let c = self.text_code(&text);
        self.name_codes.push((n, c));
        c
    }

    /// The name an entry not seen yet is given: its base species'.
    pub(super) fn base_name(&mut self, side: usize, k: usize) -> Name {
        let dex = self.ids.dex.clone();
        self.ids.name(dex.base_name(self.sides[side].sheet[k].species))
    }

    /// The position as the player sees it.
    pub fn view(&mut self) -> View {
        let mut hidden = Vec::new();
        let mut sides = [0, 1].map(|s| Some(self.side_out(s, &mut hidden)));
        let f = &self.field;
        let (weather, terrain) = (f.weather, f.terrain);
        let (weather_turns, terrain_turns) = (f.weather_turns.filter(|_| weather.some()), f.terrain_turns.filter(|_| terrain.some()));
        let mut pseudo = f.pseudo.clone();
        pseudo.sort_by(|a, b| self.ids.text(a.0).cmp(self.ids.text(b.0)));
        let field = input::Field { weather: self.code(weather), weather_turns, terrain: self.code(terrain), terrain_turns,
            pseudo_weather: pseudo.into_iter().map(|(id, turns)| PseudoWeather { id: self.code(id), turns }).collect() };
        let [p1, p2] = [0, 1].map(|s| sides[s].take().expect("both sides are read"));
        View { input: Input { side: word(["p1", "p2"][self.me]), turn: self.turn, preview: self.turn == 0, field, sides: Sides { p1, p2 } }, hidden }
    }

    /// The input of `view` with the guesses in the places of what is hidden (engine/src/belief/index.js believeInput).
    pub fn believed(&mut self, view: &View, beliefs: &[Belief]) -> Input {
        let mut input = view.input.clone();
        let known = self.ids.dex.known;
        let (unburden, metronome) = (self.code(known.unburden), self.code(known.metronome));
        for (k, (h, b)) in view.hidden.iter().zip(beliefs).enumerate() {
            let foe = if self.foe == 0 { &mut input.sides.p1 } else { &mut input.sides.p2 };
            let mega_used = foe.mega_used;
            let Some(m) = foe.mons.get_mut(k) else { continue };
            let (item, ability) = (self.code(b.item), self.code(b.ability));
            for (hidden, place, guess) in [(h.sheet_item, &mut m.sheet_item, item), (h.item, &mut m.item, item),
                (h.sheet_ability, &mut m.sheet_ability, ability), (h.ability, &mut m.ability, ability), (h.base_ability, &mut m.base_ability, ability)] {
                if hidden {
                    *place = guess;
                }
            }
            if !m.transformed {
                for (mv, _) in &b.moves {
                    let mv = self.code(*mv);
                    if m.moves.len() < 4 && !m.moves.contains(&mv) {
                        m.moves.push(mv);
                    }
                }
            }
            let [species, held] = [m.sheet_species, m.item].map(|x| self.ids.id(x.text(&self.extra)));
            m.can_mega = if mega_used { input::Sym::EMPTY } else { self.code(self.mega_of(species, held)) };
            if h.lost_item && m.ability == unburden {
                m.volatiles.push(Volatile { id: unburden, layers: None, stat: input::Sym::EMPTY, r#move: input::Sym::EMPTY, count: None, multiplier: None });
            }
            m.volatiles.extend(h.metronome.clone().filter(|_| m.item == metronome));
            m.volatiles.sort_by(|a, b| a.id.text(&self.extra).cmp(b.id.text(&self.extra)));
        }
        input
    }

    fn side_out(&mut self, s: usize, hidden: &mut Vec<Hidden>) -> Side {
        let own = self.sides[s].own;
        let mut mons = Vec::with_capacity(6);
        for k in 0..self.sides[s].sheet.len() {
            let sd = &self.sides[s];
            // (two of one name: the first's state)
            let m = sd.shadow.map(|x| x.1).filter(|m| self.pool[*m].k == k).or(sd.mon(k));
            let mut out = match m.filter(|m| self.pool[*m].seen) {
                Some(m) => self.mon_out(m, s, k),
                None => self.entry_out(m, s, k),
            };
            if self.closed && !own {
                hidden.push(self.hide(&mut out, m, s, k));
            }
            mons.push(out);
        }
        let sd = &self.sides[s];
        let illusion = self.ids.dex.known.illusion;
        let illusion = !own && sd.sheet.iter().enumerate().any(|(k, set)| set.ability == illusion && !sd.mon(k).is_some_and(|m| self.pool[m].fainted));
        let mut conditions = sd.conditions.clone();
        conditions.sort_by(|a, b| self.ids.text(a.id).cmp(self.ids.text(b.id)));
        let conditions = conditions.into_iter().map(|c| SideCondition { id: self.code(c.id), turns: c.turns, layers: c.layers }).collect();
        let sd = &self.sides[s];
        Side { active: sd.active.iter().map(|k| k.map(|k| k as i32)).collect(), mega_used: sd.mega_used, illusion,
            total_fainted: sd.total_fainted, conditions, mons: mons.into() }
    }

    /// Takes out of an opponent's entry what the lines have not shown.
    fn hide(&mut self, out: &mut Mon, m: Option<MonId>, s: usize, k: usize) -> Hidden {
        let Some(m) = m else {
            let ability = self.sides[s].sheet[k].ability;
            (out.sheet_item, out.item) = (input::Sym::EMPTY, input::Sym::EMPTY);
            let no = !ability.some();
            return Hidden { sheet_item: true, item: true, sheet_ability: no, ability: no, base_ability: no, ..Hidden::default() };
        };
        let m = &self.pool[m];
        let (item_known, transformed) = (m.item_known, m.transformed);
        let mut h = Hidden { sheet_item: m.shown_item.is_none(), item: !item_known, sheet_ability: m.shown_ability.is_none(),
            ability: !m.ability.some(), base_ability: !m.base_ability.some(), lost_item: m.lost_item && !m.ability.some(), metronome: None };
        let (item, ability, base) = (if item_known { m.item } else { Sym::NONE }, m.ability, m.base_ability);
        let (sheet_item, sheet_ability) = (m.shown_item.unwrap_or(Sym::NONE), m.shown_ability.unwrap_or(Sym::NONE));
        if !transformed {
            let moves = m.shown_moves.clone();
            out.moves = moves.into_iter().map(|x| self.code(x)).collect();
        }
        (out.sheet_item, out.sheet_ability) = (self.code(sheet_item), self.code(sheet_ability));
        (out.item, out.ability, out.base_ability) = (self.code(item), self.code(ability), self.code(base));
        if !item_known {
            let id = self.code(self.ids.dex.known.metronome);
            h.metronome = out.volatiles.iter().position(|v| v.id == id).map(|i| out.volatiles.remove(i));
        }
        h
    }

    /// An entry with its sheet values only: not seen yet, or left behind.
    fn entry_out(&mut self, m: Option<MonId>, s: usize, k: usize) -> Mon {
        let own = self.sides[s].own;
        let name = if own { self.sides[s].sheet[k].name } else { self.base_name(s, k) };
        let sd = &self.sides[s];
        let set = Arc::clone(&sd.sheet[k]);
        let gender = sd.preview.get(k).map(|p| p.gender).or(m.map(|m| self.pool[m].gender)).unwrap_or("");
        let can_mega = if sd.mega_used { Sym::NONE } else { self.mega_of(set.species, set.item) };
        let sp = self.species(set.species);
        let (species, item, ability) = (self.code(sp.calc), self.code(set.item), self.code(set.ability));
        Mon { name: self.name_code(name), sheet_species: species, sheet_item: item, sheet_ability: ability, species_id: species,
            base_species_id: species, level: set.level, gender: word(gender), in_play: false,
            types: sp.types.list().iter().map(|t| self.type_code(*t)).collect(), added_type: input::Sym::EMPTY, hp: None, maxhp: None,
            hp_percent: if own { None } else { Some(100) }, hp_mark: input::Sym::EMPTY, fainted: false, status: input::Sym::EMPTY,
            boosts: boosts([0; 7]), item, last_item: input::Sym::EMPTY, item_knocked_off: false, ate_berry: false, ability, base_ability: ability,
            moves: set.moves.iter().map(|x| self.code(*x)).collect(), volatiles: Vec::new(), active_turns: 0, active_move_actions: 0,
            can_mega: self.code(can_mega), transformed: false, weighthg: sp.weighthg, protean_used: false, fallen: 0, times_attacked: 0,
            move_last_turn_result: None, ability_counter: 0, berry_weaken: false, newly_switched: false, hurt_this_turn: false,
            stats_raised_this_turn: false, stats_lowered_this_turn: false, will_move: Some(0), attacked_by: Vec::new(), stats: None,
            spread: own.then(|| set.spread.clone()) }
    }

    fn volatile(&mut self, v: &Vol) -> Volatile {
        Volatile { id: self.code(v.id), layers: v.layers, stat: self.code(v.stat), r#move: self.code(v.mv), count: v.count, multiplier: v.multiplier }
    }

    fn mon_out(&mut self, id: MonId, s: usize, k: usize) -> Mon {
        const MARKS: [&str; 4] = ["", "y", "r", "g"];
        // (a Future Sight can land when the one that used it is on the bench)
        const PLACES: [[&str; 6]; 2] = [["p1a", "p1b", "p1c", "p1d", "p1e", "p1f"], ["p2a", "p2b", "p2c", "p2d", "p2e", "p2f"]];
        let own = self.sides[s].own;
        let set = Arc::clone(&self.sides[s].sheet[k]);
        let sheet_species = self.species(set.species).calc;
        let m = self.pool[id].clone();
        let (pct, mark) = if m.fainted {
            (0, 0)
        } else if own {
            let (pct, mark) = hidden::shown(m.hp as i64, m.maxhp as i64);
            (pct as i32, mark)
        } else {
            (m.pct, m.mark)
        };
        let will_move = m.position.is_some_and(|x| m.on_field && self.in_turn && !self.after_upkeep && !m.fainted && !self.acted[s][x]
            && self.act.as_ref().is_none_or(|a| a.slot != (s, x)) && self.starting != Some((s, x)));
        let mut vols = m.vols.0;
        vols.sort_by(|a, b| self.ids.text(a.id).cmp(self.ids.text(b.id)));
        let attacked_by = m.attacked_by.iter().map(|a| AttackedBy { side: word(["p1", "p2"][a.slot.0]), index: self.pool[a.source].k as i32,
            r#move: self.code(a.mv), slot: self.text_code(PLACES[a.slot.0][a.slot.1]), this_turn: a.this_turn, hit: a.hit,
            damage: own.then_some(a.damage) }).collect();
        Mon { name: self.name_code(m.name), sheet_species: self.code(sheet_species), sheet_item: self.code(set.item),
            sheet_ability: self.code(set.ability), species_id: self.code(m.species), base_species_id: self.code(m.base_species), level: m.level,
            gender: word(m.gender), in_play: true, types: m.types.list().iter().map(|t| self.type_code(*t)).collect(),
            added_type: if m.added_type.some() { self.type_code(m.added_type) } else { input::Sym::EMPTY }, hp: own.then_some(m.hp),
            maxhp: own.then_some(m.maxhp), hp_percent: Some(pct), hp_mark: word(MARKS[mark as usize]), fainted: m.fainted,
            status: self.code(m.status), boosts: boosts(m.boosts), item: self.code(m.item), last_item: self.code(m.last_item),
            item_knocked_off: false, ate_berry: m.ate_berry, ability: self.code(m.ability), base_ability: self.code(m.base_ability),
            moves: m.moves.iter().map(|x| self.code(*x)).collect(), volatiles: vols.iter().map(|v| self.volatile(v)).collect(),
            active_turns: m.active_turns, active_move_actions: m.active_move_actions, can_mega: self.code(m.can_mega), transformed: m.transformed,
            weighthg: m.weighthg, protean_used: m.protean_used, fallen: m.fallen, times_attacked: m.times_attacked,
            move_last_turn_result: m.last_turn_result.map(|x| x as i32), ability_counter: m.ability_counter, berry_weaken: m.berry_weaken,
            newly_switched: m.newly_switched, hurt_this_turn: m.hurt_this_turn, stats_raised_this_turn: m.stats_raised,
            stats_lowered_this_turn: m.stats_lowered,
            // the opponent's choice to switch is not shown before the switches are over
            will_move: (own || self.move_phase || !self.switched_this_turn).then_some(will_move as i32), attacked_by,
            stats: m.stats.filter(|_| own).map(|[atk, def, spa, spd, spe]| Stats { atk, def, spa, spd, spe }), spread: own.then(|| set.spread.clone()) }
    }
}

fn boosts([atk, def, spa, spd, spe, accuracy, evasion]: [i32; 7]) -> Boosts {
    Boosts { atk, def, spa, spd, spe, accuracy, evasion }
}
