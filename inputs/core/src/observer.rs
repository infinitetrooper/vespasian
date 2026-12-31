//! One player's view as the encoder needs it: engine/src/obs4/index.js, rule for rule (its comments say why each is so).

use crate::direct::DirectHits;
use crate::history::History;
use crate::ids::{Ids, Name, Species, Sym, Types};
use crate::request::Request;
use crate::revealed::Revealed;
use crate::text::{after_move, condition, ident, number, species_of, Hp, Ident, Parts};
use crate::tracker::{status, Before, Boosts, Mon, MonId, Tracker};
use crate::Believed;

pub const TEAM: usize = 6;
pub const MOVES: usize = 4;

#[derive(Clone, Copy, PartialEq, Eq, Debug, Default)]
pub enum Seen {
    #[default]
    Unseen,
    Brought,
    Field,
}

#[derive(Clone, Copy, Default, Debug)]
pub struct MoveView {
    pub id: Sym,
    /// PP left and at most (None: not shown)
    pub pp: Option<(f64, Option<f64>)>,
    pub disabled: bool,
    pub revealed: bool,
}

/// One Pokémon of the observation.
#[derive(Clone, Debug)]
pub struct MonView {
    pub key: Sym,
    pub name: Sym,
    /// its place in its side's sheet
    pub sheet: Option<usize>,
    /// as the dictionary has it (a cosmetic form is its base species)
    pub species: Sym,
    /// the form whose base stats it has now
    pub form: Sym,
    pub types: Types,
    pub hp_frac: f64,
    pub status: u8,
    pub boosts: Boosts,
    /// None: not shown (closed sheets)
    pub item: Option<Sym>,
    pub ability: Option<Sym>,
    pub moves: Vec<MoveView>,
    pub maxhp: Option<f64>,
    /// atk def spa spd spe
    pub stats: Option<[Option<f64>; 5]>,
    pub position: Option<usize>,
    pub fainted: bool,
    pub brought: bool,
    pub seen: Seen,
    pub mega: bool,
    pub stone: bool,
    pub mega_form: Option<Sym>,
    pub can_mega: bool,
    pub volatiles: Vec<Sym>,
    pub item_revealed: bool,
    pub ability_revealed: bool,
    /// guesses for what is not shown, with their chances (closed sheets with beliefs)
    pub belief: Option<Belief>,
}

#[derive(Clone, Debug, Default)]
pub struct Belief {
    pub item: Option<(Sym, f64)>,
    pub ability: Option<(Sym, f64)>,
    pub moves: Vec<(Sym, f64)>,
}

/// What requests have shown of one of the player's own Pokémon.
#[derive(Clone)]
struct Own {
    maxhp: Option<f64>,
    pp: Vec<(Sym, f64, Option<f64>)>,
}

pub struct Observation {
    pub turn: f64,
    pub preview: bool,
    pub own: Vec<MonView>,
    pub opp: Vec<MonView>,
    pub mega_available: [bool; 2],
    pub mega_available_known: bool,
}

#[derive(Clone)]
pub struct Observer {
    pub side: usize,
    pub foe: usize,
    pub closed: bool,
    pub t: Tracker,
    pub rev: Revealed,
    pub history: History,
    team_size: [Option<f64>; 2],
    /// how many layers of spikes and of toxic spikes, by side
    pub layers: [[f64; 2]; 2],
    /// by own ident
    asked: Vec<(String, Own)>,
    /// own key -> stats and maximum HP as last shown in a request
    shown: Vec<(Sym, [Option<f64>; 5], f64)>,
    /// two Pokémon of a side under one name (Illusion beside its disguise): the first one's own record, by its slot
    shadows: [[Option<MonId>; 2]; 2],
    direct: DirectHits,
    /// the one of two such Pokémon that fainted while the other stands
    fainted_as: Vec<(usize, Name, MonId)>,
}

fn dict_species(s: Sym, ids: &Ids) -> Sym {
    ids.dex.species(s).map_or(s, |x| if x.cosmetic { x.base } else { x.id })
}

fn mega_form(item: Sym, species: Sym, ids: &Ids) -> Option<Sym> {
    let mega = ids.dex.species(species).is_some_and(|s: &Species| s.mega);
    if mega { None } else { ids.dex.mega_form(item, species) }
}

fn is_stone(item: Sym, ids: &Ids) -> bool {
    ids.dex.item(item).is_some_and(|x| x.stone)
}

fn share(hp: Option<Hp>) -> Option<f64> {
    let h = hp?;
    let max = h.max.filter(|m| *m != 0.0)?;
    Some((h.now / max).clamp(0.0, 1.0))
}

impl Observer {
    pub fn new(side: usize, closed: bool) -> Observer {
        Observer { side, foe: 1 - side, closed, t: Tracker::new(side, !closed), rev: Revealed::new(closed),
            history: History::new(side, closed), team_size: [None; 2], layers: Default::default(), asked: Vec::new(), shown: Vec::new(),
            shadows: Default::default(), direct: DirectHits::default(), fainted_as: Vec::new() }
    }

    pub fn line(&mut self, line: &str, ids: &mut Ids) -> Result<(), String> {
        if !line.starts_with('|') {
            return Ok(());
        }
        let p = Parts::of(line);
        self.direct.line(&p);
        if !self.disguise(line, &p, ids)? {
            self.t.line(line, &p, ids)?;
        }
        self.rev.line(&p, &mut self.t, ids);
        self.extra(&p, ids);
        self.history.line(line, &p, ids)
    }

    /// Keeps two Pokémon shown under one name apart (index.js _disguise). True: the line was the shadow's, and the tracker's
    /// own record of the name must not read it.
    fn disguise(&mut self, line: &str, p: &Parts, ids: &mut Ids) -> Result<bool, String> {
        let cmd = p.cmd();
        if cmd == "-clearallboost" {
            for d in self.shadows.iter().flatten().flatten() {
                self.t.pool[*d].boosts = [0; 7];
            }
        }
        let Some(Ident { side: s, pos: Some(x), name }) = ident(p.at(2)) else { return Ok(false) };
        let name = ids.name(name);
        let other = 1 - x;
        match cmd {
            "replace" => {
                if let Some(d) = self.shadows[s][x].take() {
                    self.t.sides[s].active[x] = Some(d); // the first of the two was the Illusion user
                    return Ok(false);
                }
                let was = self.t.sides[s].active[x];
                if self.shadows[s][other].is_some() {
                    self.take_name(s, other); // the newcomer was: the shadow's Pokémon is the real one
                } else if let Some(w) = was.filter(|w| self.t.pool[*w].name != name) {
                    // one shown under this name fainted, and the one that stood is the Illusion user: the real one fainted
                    if let Some(f) = self.take_fainted(s, self.t.pool[w].name) {
                        let f = &self.t.pool[f];
                        let b = Before { hp: Some(Hp { now: 0.0, max: f.hp.and_then(|h| h.max) }), status: 0, item: f.item, ability: f.ability,
                            species: f.species, fainted: true, own: None };
                        self.t.pool[w].before = Some(b);
                    }
                }
                return Ok(false);
            }
            "switch" | "drag" => {
                if let Some(m) = self.t.sides[s].active[x] {
                    if self.t.pool[m].position != Some(x) {
                        self.t.sides[s].active[x] = None; // its Pokémon is elsewhere now
                    }
                }
                let fell = self.take_fainted(s, name);
                if let Some(d) = fell.or_else(|| self.t.sides[s].named(name)) {
                    if s == self.foe && (fell.is_some() || self.t.pool[d].fainted) {
                        self.illusion_fainted(d, true, ids);
                    }
                }
                if let Some(d) = self.shadows[s][x].take() {
                    if self.t.pool[d].proven && s == self.foe {
                        self.illusion_fainted(d, false, ids);
                    }
                    self.t.sides[s].active[x] = Some(d); // the one the tracker sees leave (Baton Pass takes over its boosts)
                }
                if let Some(m) = self.t.sides[s].active[other] {
                    let mon = &self.t.pool[m];
                    if !mon.fainted && mon.position == Some(other) && mon.name == name {
                        let copy = mon.clone();
                        self.t.pool.push(copy);
                        self.shadows[s][other] = Some(self.t.pool.len() - 1);
                        self.t.undo_stay(s, m); // the name's record is the newcomer's now: as before the first came in
                        self.t.sides[s].active[other] = None;
                    }
                }
                return Ok(false);
            }
            "swap" => {
                if number(p.at(3)) != x as f64 {
                    self.shadows[s].swap(0, 1); // Ally Switch: the shadow changes slot too
                }
                return Ok(false);
            }
            _ => {}
        }
        let d = self.shadows[s][x];
        if cmd == "faint" {
            let m = self.t.sides[s].active[other];
            let beside = self.shadows[s][other].is_some_and(|o| self.t.pool[o].name == name);
            let two = beside || (d.is_some() && m.is_some_and(|m| self.t.pool[m].position == Some(other) && self.t.pool[m].name == name));
            if two && self.direct.hit(s, x) {
                if let Some(d) = d {
                    // the first of the two is the real one: it has the name, the newcomer stands as the shadow
                    self.shadows[s][other] = m;
                    let sd = &mut self.t.sides[s];
                    sd.set_name(self.t.pool[d].name, d);
                    sd.active = [None; 2];
                    sd.active[x] = Some(d);
                    self.shadows[s][x] = None;
                }
                if let Some(o) = self.shadows[s][other] {
                    self.t.pool[o].proven = true;
                }
                return Ok(false);
            }
            if two {
                if let Some(f) = d.or(self.t.sides[s].active[x]) {
                    self.fainted_as.retain(|q| (q.0, q.1) != (s, name));
                    self.fainted_as.push((s, name, f));
                }
                if beside {
                    self.take_name(s, other);
                    self.t.sides[s].active[x] = None;
                } else {
                    self.shadows[s][x] = None; // the tracker's record already is the one standing
                }
                return Ok(true);
            }
            if let Some(d) = d {
                // the other one of that name has left the field: the name is shown fainting
                self.shadows[s][x] = None;
                if self.t.pool[d].proven {
                    if s == self.foe {
                        self.illusion_fainted(d, true, ids);
                    }
                    return Ok(true);
                }
                self.t.sides[s].set_name(self.t.pool[d].name, d);
                self.t.sides[s].active[x] = Some(d);
                return Ok(false);
            }
        }
        let Some(d) = d else { return Ok(false) };
        // the tracker reads the line for the shadow's own record
        let own = self.t.pool[d].name;
        let named = self.t.sides[s].named(own);
        self.t.sides[s].set_name(own, d);
        self.t.line(line, p, ids)?;
        match named {
            Some(n) => self.t.sides[s].set_name(own, n),
            None => self.t.sides[s].forget(own),
        }
        Ok(true)
    }

    fn take_fainted(&mut self, side: usize, name: Name) -> Option<MonId> {
        let i = self.fainted_as.iter().position(|q| (q.0, q.1) == (side, name))?;
        Some(self.fainted_as.remove(i).2)
    }

    /// The shadow in slot `x` is the Pokémon of that name from here on.
    fn take_name(&mut self, s: usize, x: usize) {
        if let Some(d) = self.shadows[s][x].take() {
            self.t.pool[d].position = Some(x);
            self.t.sides[s].set_name(self.t.pool[d].name, d);
            self.t.sides[s].active[x] = Some(d);
        }
    }

    /// The opponent's Illusion user is shown to be the one that fainted (or, not `fainted`, that left the field) with the
    /// record `down`.
    fn illusion_fainted(&mut self, down: MonId, fainted: bool, ids: &mut Ids) {
        let side = &self.t.sides[self.foe];
        let mut can = (0..side.sheet.len()).filter(|k| ids.dex.species(side.sheet[*k].species).is_some_and(|s| s.illusion));
        let (Some(k), None) = (can.next(), can.next()) else { return };
        let down = self.t.pool[down].clone();
        if down.sheet == Some(k) {
            return;
        }
        let z = match side.mons.iter().find(|m| self.t.pool[m.1].sheet == Some(k)) {
            Some(m) if self.t.pool[m.1].position.is_some() => return,
            Some(m) => m.1,
            None => {
                let species = side.sheet[k].species;
                let dex = ids.dex.clone();
                let name = dex.base_name(species);
                self.t.mon(Ident { side: self.foe, pos: None, name }, Some(species), ids)
            }
        };
        let z = &mut self.t.pool[z];
        if fainted {
            z.fainted = true;
            z.hp = Some(Hp { now: 0.0, max: down.hp.and_then(|h| h.max) });
            z.status = 0;
        } else {
            z.hp = down.hp;
            z.status = down.status;
        }
        if down.item_line {
            z.item = down.item;
        }
    }

    fn extra(&mut self, p: &Parts, ids: &mut Ids) {
        let k = &ids.dex.known;
        let layered = [k.spikes, k.toxicspikes];
        match p.cmd() {
            "teamsize" => {
                if let Some(s) = ["p1", "p2"].iter().position(|x| *x == p.at(2)) {
                    self.team_size[s] = Some(number(p.at(3))).filter(|n| *n != 0.0 && !n.is_nan());
                }
            }
            "-sidestart" | "-sideend" => {
                let Some(id) = ident(p.at(2)) else { return };
                let e = ids.id(after_move(p.at(3)));
                if let Some(i) = layered.iter().position(|x| *x == e) {
                    let n = &mut self.layers[id.side][i];
                    *n = if p.cmd() == "-sidestart" { *n + 1.0 } else { 0.0 };
                }
            }
            "-swapsideconditions" => self.layers.swap(0, 1), // Court Change
            _ => {}
        }
    }

    /// Closed sheets with beliefs: the opponent's sheet is what the reader of the lines has been shown (pipeline.js
    /// _shownSheets), before new lines are read and, `read`, after.
    pub fn show_sheet(&mut self, b: &Believed, read: bool, ids: &Ids) -> Result<(), String> {
        let side = &mut self.t.sides[self.foe];
        if side.sheet.len() != b.opp.len() {
            return Err(format!("beliefs about {} Pokémon of a sheet of {}", b.opp.len(), side.sheet.len()));
        }
        for (set, is) in side.sheet.iter_mut().zip(&b.opp) {
            set.species = is.shown.species;
            set.moves.clone_from(&is.shown.moves);
            set.item = is.shown.item.unwrap_or(Sym::NONE);
            set.ability = is.shown.ability.unwrap_or(Sym::NONE);
        }
        if !read {
            return Ok(());
        }
        for (_, m) in &side.mons {
            let m = &mut self.t.pool[*m];
            let Some(is) = m.sheet.map(|k| &b.opp[k]) else { continue };
            if let Some(x) = is.now_item.filter(|x| x.some() && !m.item.is_some_and(Sym::some)) {
                m.item = Some(ids.dex.item_id(x));
            }
            if let Some(x) = is.now_ability.filter(|x| x.some() && !m.ability.is_some_and(Sym::some)) {
                m.ability = Some(ids.dex.ability_id(x));
            }
        }
        Ok(())
    }

    pub fn observe(&mut self, r: &Request, believed: Option<&Believed>, ids: &mut Ids) -> Observation {
        let preview = r.team_preview;
        let own = self.own(r, preview, ids);
        let mut opp = self.opp(preview, ids);
        for x in 0..2 {
            if let Some(d) = self.shadows[self.foe][x] {
                self.show_disguised(x, d, &mut opp, ids);
            }
        }
        let used = |s: usize| self.t.sides[s].mega_used;
        let ready = |m: &MonView| m.stone && m.mega_form.is_some() && !m.fainted && !m.mega;
        let mega_own = !used(self.side) && own.iter().any(|m| ready(m) && m.brought);
        let mega_opp = !used(self.foe) && opp.iter().any(ready);
        let known = !self.closed || used(self.foe) || mega_opp || opp.iter().all(|m| m.fainted || m.item.is_some());
        if !preview {
            // Illusion: the request shows the player's own active Pokémon as they really are (the history reads lines)
            for (pos, m) in r.team().iter().enumerate().take(2).filter(|x| x.1.active) {
                let species = ids.id(species_of(&m.details));
                if species.some() {
                    self.history.own_active(pos, species, ids);
                }
            }
        }
        if let Some(b) = believed {
            for m in &mut opp {
                believe(m, &b.opp[m.sheet.unwrap_or(0)]);
            }
        }
        Observation { turn: self.t.turn, preview, own, opp, mega_available: [mega_own, mega_opp], mega_available_known: known }
    }

    /// An opponent's slot whose Pokémon is disguised as the teammate beside it: the side's one possible Illusion user.
    fn show_disguised(&self, x: usize, d: MonId, opp: &mut [MonView], ids: &Ids) {
        if opp.iter().any(|m| m.position == Some(x) && !m.fainted) {
            return;
        }
        let can = |m: &MonView| !m.fainted && m.position.is_none() && ids.dex.species(m.name).is_some_and(|s| s.illusion);
        let mut users = opp.iter_mut().filter(|m| can(m));
        let (Some(u), None) = (users.next(), users.next()) else { return };
        let d: &Mon = &self.t.pool[d];
        u.seen = Seen::Field;
        if d.fainted {
            u.fainted = true;
            u.hp_frac = 0.0;
            u.status = 0;
            return;
        }
        u.position = Some(x);
        if let Some(h) = share(d.hp) {
            u.hp_frac = h;
        }
        u.status = d.status;
        if d.proven {
            // shown to be the Illusion user: all that is shown there is its own
            u.boosts = d.boosts;
            u.volatiles = d.volatiles.clone();
            if let Some(t) = d.types {
                u.types = t;
            }
            if d.item_line {
                u.item = Some(d.item.unwrap_or(Sym::NONE));
            }
        }
    }

    fn own(&mut self, r: &Request, preview: bool, ids: &mut Ids) -> Vec<MonView> {
        let mut out: Vec<MonView> = Vec::with_capacity(TEAM);
        for (i, p) in r.team().iter().enumerate() {
            let named = ident(&p.ident).map(|id| ids.name(id.name));
            let species = ids.id(species_of(&p.details));
            let key = ids.dex.key(species);
            let k = self.t.sides[self.side].sheet.iter().position(|s| ids.dex.key(s.species) == key);
            let c = condition(&p.condition);
            let fainted = c.as_ref().is_none_or(|c| c.fainted);
            let hp = c.as_ref().filter(|c| !c.fainted).map(|c| c.hp);
            let at = self.asked.iter().position(|x| x.0 == p.ident).unwrap_or_else(|| {
                self.asked.push((p.ident.to_string(), Own { maxhp: None, pp: Vec::new() }));
                self.asked.len() - 1
            });
            let asked = &mut self.asked[at].1;
            if let Some(h) = hp {
                asked.maxhp = h.max;
            }
            let maxhp = asked.maxhp.filter(|m| !fainted || *m != 0.0);
            let on_field = !preview && p.active && i < 2;
            let side = &self.t.sides[self.side];
            // by slot on the field: an Illusion user's lines name the Pokémon it is shown as
            let there = if on_field && !fainted { self.shadows[self.side][i].or(side.active[i]) } else { None };
            let tm = there.or_else(|| side.named(named?)).map(|m| &self.t.pool[m]);
            // the form it is in now: the request names a form only when the change lasts (not Stance Change)
            let form = tm.filter(|m| on_field && !fainted && ids.dex.key(m.species) == key).map_or(species, |m| m.species);
            let item = ids.id(&p.item);
            let act = if preview || !p.active { None } else { r.active.as_ref().and_then(|a| a.get(i)?.as_ref()) };
            for m in act.iter().flat_map(|a| &a.moves) {
                let Some(pp) = m.pp else { continue };
                let id = ids.id(&m.id);
                match asked.pp.iter_mut().find(|x| x.0 == id) {
                    Some(x) => (x.1, x.2) = (pp, m.maxpp),
                    None => asked.pp.push((id, pp, m.maxpp)),
                }
            }
            let shown = k.map(|k| self.rev.entry(self.side, k).clone()).unwrap_or_default();
            let moves = p.moves.iter().map(|m| {
                let id = ids.id(m);
                let now = act.and_then(|a| a.moves.iter().find(|x| ids.id(&x.id) == id));
                MoveView { id, pp: asked.pp.iter().find(|x| x.0 == id).map(|x| (x.1, x.2)), disabled: now.is_some_and(|x| x.disabled),
                    revealed: shown.moves.contains(&id) }
            }).collect();
            let stats = p.stats.as_ref().map(|s| [s.atk, s.def, s.spa, s.spd, s.spe]);
            if let (Some(s), Some(hp)) = (stats, maxhp.filter(|m| *m != 0.0)) {
                self.shown.retain(|x| x.0 != key);
                self.shown.push((key, s, hp));
            }
            out.push(MonView {
                key,
                name: k.map_or(species, |k| self.t.sides[self.side].sheet[k].species),
                sheet: k,
                species: dict_species(form, ids),
                form,
                types: tm.and_then(|m| m.types).unwrap_or_else(|| ids.dex.types(form)),
                hp_frac: hp.and_then(|h| h.max.filter(|m| *m != 0.0).map(|m| h.now / m)).unwrap_or(0.0),
                status: c.filter(|c| !c.fainted).map_or(0, |c| status(c.status)),
                boosts: tm.filter(|_| on_field).map_or([0; 7], |m| m.boosts),
                item: Some(item),
                ability: Some(ids.id(if p.ability.is_empty() { &p.base_ability } else { &p.ability })),
                moves,
                maxhp,
                stats,
                position: on_field.then_some(i),
                fainted,
                brought: true,
                seen: Seen::Unseen,
                mega: ids.dex.species(species).is_some_and(|s| s.mega),
                stone: is_stone(item, ids),
                mega_form: mega_form(item, species, ids),
                can_mega: act.is_some_and(|a| a.mega || a.mega_x || a.mega_y),
                volatiles: tm.filter(|_| on_field && !fainted).map_or_else(Vec::new, |m| m.volatiles.clone()),
                item_revealed: shown.item,
                ability_revealed: shown.ability,
                belief: None,
            });
        }
        // Pokémon left behind at team preview: from the player's own sheet, in sheet order
        for k in 0..self.t.sides[self.side].sheet.len() {
            let set = &self.t.sides[self.side].sheet[k];
            let key = ids.dex.key(set.species);
            if out.len() >= TEAM || out.iter().any(|m| m.key == key) {
                continue;
            }
            let shown = self.rev.entry(self.side, k).clone();
            let asked = self.shown.iter().find(|x| x.0 == key);
            out.push(MonView {
                key,
                name: set.species,
                sheet: Some(k),
                species: dict_species(set.species, ids),
                form: set.species,
                types: ids.dex.types(set.species),
                hp_frac: 1.0,
                status: 0,
                boosts: [0; 7],
                item: Some(set.item),
                ability: Some(set.ability),
                moves: set.moves.iter().map(|m| MoveView { id: *m, revealed: shown.moves.contains(m), ..Default::default() }).collect(),
                maxhp: asked.map(|x| x.2),
                stats: asked.map(|x| x.1),
                position: None,
                fainted: false,
                brought: false,
                seen: Seen::Unseen,
                mega: ids.dex.species(set.species).is_some_and(|s| s.mega),
                stone: is_stone(set.item, ids),
                mega_form: mega_form(set.item, set.species, ids),
                can_mega: false,
                volatiles: Vec::new(),
                item_revealed: shown.item,
                ability_revealed: shown.ability,
                belief: None,
            });
        }
        out
    }

    fn opp(&mut self, preview: bool, ids: &Ids) -> Vec<MonView> {
        let foe = &self.t.sides[self.foe];
        let of = |k: usize| foe.mons.iter().rev().map(|m| &self.t.pool[m.1]).find(|m| m.sheet == Some(k));
        let n = foe.sheet.len();
        let seen = (0..n).filter(|k| of(*k).is_some()).count();
        let unseen = n - seen;
        let all_brought = !preview && unseen > 0 && self.team_size[self.foe].is_some_and(|s| s - seen as f64 == unseen as f64);
        foe.sheet.iter().enumerate().map(|(k, set)| {
            let m = of(k);
            let r = self.rev.entry(self.foe, k).clone();
            let species = m.map_or(set.species, |m| m.species);
            let item = m.and_then(|m| m.item).unwrap_or(set.item);
            let ability = m.and_then(|m| m.ability).unwrap_or(set.ability);
            let item_known = !self.closed || r.item;
            let there = m.filter(|m| m.position.is_some() && !m.fainted);
            MonView {
                key: ids.dex.key(set.species),
                name: set.species,
                sheet: Some(k),
                species: dict_species(species, ids),
                form: species,
                types: m.and_then(|m| m.types).unwrap_or_else(|| ids.dex.types(species)),
                hp_frac: m.map_or(1.0, |m| if m.fainted { 0.0 } else { share(m.hp).unwrap_or(1.0) }),
                status: m.filter(|m| !m.fainted).map_or(0, |m| m.status),
                boosts: there.map_or([0; 7], |m| m.boosts),
                item: item_known.then_some(item),
                ability: (!self.closed || r.ability).then_some(ability),
                moves: set.moves.iter().filter(|m| !self.closed || r.moves.contains(m))
                    .map(|m| MoveView { id: *m, revealed: r.moves.contains(m), ..Default::default() }).collect(),
                maxhp: None,
                stats: None,
                position: there.and_then(|m| m.position),
                fainted: m.is_some_and(|m| m.fainted),
                brought: true,
                seen: if m.is_some() { Seen::Field } else if all_brought { Seen::Brought } else { Seen::Unseen },
                mega: ids.dex.species(species).is_some_and(|s| s.mega),
                stone: item_known && is_stone(item, ids),
                mega_form: if item_known { mega_form(item, species, ids) } else { None },
                can_mega: false,
                volatiles: there.map_or_else(Vec::new, |m| m.volatiles.clone()),
                item_revealed: r.item,
                ability_revealed: r.ability,
                belief: None,
            }
        }).collect()
    }
}

/// The guesses for what the observation does not show of an opponent (pipeline.js _beliefsInto).
fn believe(m: &mut MonView, is: &crate::OppKnown) {
    // a swap between two opponents names no abilities, and the tracker keeps both; the caller knows what is known
    if m.ability.is_some() {
        m.ability = is.now_ability;
    }
    let mut has: Vec<Sym> = Vec::with_capacity(MOVES);
    for x in &m.moves {
        if !has.contains(&x.id) {
            has.push(x.id);
        }
    }
    let moves: Vec<_> = is.guess.moves.iter().copied().filter(|x| !has.contains(&x.0))
        .take(MOVES.saturating_sub(has.len())).collect();
    // (a detail that is known now, though the observation does not show it, is sure)
    let guess = |shown: Option<Sym>, now: Option<Sym>, guess: (Sym, f64)| if shown.is_some() { None } else { Some(now.map_or(guess, |x| (x, 1.0))) };
    let (item, ability) = ((is.guess.item, is.guess.item_p), (is.guess.ability, is.guess.ability_p));
    m.belief = Some(Belief { item: guess(m.item, is.now_item, item), ability: guess(m.ability, is.now_ability, ability), moves });
}
