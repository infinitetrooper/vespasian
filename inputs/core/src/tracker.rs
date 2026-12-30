//! The battle as one player's lines show it: engine/src/tracker.js, rule for rule (its comments say why each is so).
//!
//! A Pokémon seen on the field is a `Mon`, named by its place in `Tracker::pool`: the names of a side, its field slots and the
//! observer's shadows can stand for the same one, and a change through any of them is seen through all.

use crate::ids::{Ids, Name, Set, Sym, Types};
use crate::text::{after_move, condition, count, effect, ident, number, species_of, Hp, Ident, Parts};

pub const BOOSTS: [&str; 7] = ["atk", "def", "spa", "spd", "spe", "accuracy", "evasion"];
pub type Boosts = [i32; 7];
pub const STATUS: [&str; 7] = ["", "brn", "par", "slp", "frz", "psn", "tox"];

/// The place of a status in STATUS (its length for one that is not there).
pub fn status(s: &str) -> u8 {
    STATUS.iter().position(|x| *x == s).unwrap_or(STATUS.len()) as u8
}

/// What a Pokémon goes back to when it leaves the field.
#[derive(Clone, Copy, Debug)]
pub struct Own {
    pub species: Sym,
    pub ability: Option<Sym>,
}

/// A Pokémon as it was before its last switch-in.
#[derive(Clone, Copy, Debug)]
pub struct Before {
    pub hp: Option<Hp>,
    pub status: u8,
    pub item: Option<Sym>,
    pub ability: Option<Sym>,
    pub species: Sym,
    pub fainted: bool,
    /// its own form and whether its ability is hidden, where that was kept
    pub own: Option<(Own, bool)>,
}

pub type MonId = usize;

#[derive(Clone, Debug)]
pub struct Mon {
    pub name: Name,
    pub species: Sym,
    pub sheet: Option<usize>,
    pub hp: Option<Hp>,
    pub status: u8,
    pub boosts: Boosts,
    /// None: never read; Some(NONE): it holds none
    pub item: Option<Sym>,
    pub ability: Option<Sym>,
    /// None: the species' own
    pub types: Option<Types>,
    pub fainted: bool,
    pub position: Option<usize>,
    pub volatiles: Vec<Sym>,
    pub roosting: bool,
    pub own: Own,
    /// an ability this side was not shown to have taken
    pub ability_hidden: bool,
    pub before: Option<Before>,
    pub item_line: bool,
    pub ability_line: bool,
    /// a shadow shown to be the Illusion user (observer.rs)
    pub proven: bool,
}

impl Mon {
    fn start(&mut self, v: Sym) {
        if !self.volatiles.contains(&v) {
            self.volatiles.push(v);
        }
    }
    fn end(&mut self, v: Sym) {
        self.volatiles.retain(|x| *x != v);
    }
}

#[derive(Clone, Default)]
pub struct Side {
    pub sheet: Vec<Set>,
    pub mons: Vec<(Name, MonId)>,
    pub active: [Option<MonId>; 2],
    pub mega_used: bool,
    pub conditions: Vec<Sym>,
}

impl Side {
    pub fn named(&self, n: Name) -> Option<MonId> {
        self.mons.iter().find(|x| x.0 == n).map(|x| x.1)
    }
    pub fn set_name(&mut self, n: Name, id: MonId) {
        match self.mons.iter_mut().find(|x| x.0 == n) {
            Some(x) => x.1 = id,
            None => self.mons.push((n, id)),
        }
    }
    pub fn forget(&mut self, n: Name) {
        self.mons.retain(|x| x.0 != n);
    }
}

#[derive(Clone)]
pub struct Tracker {
    me: usize,
    /// the player knows the opponent's sheet
    open: bool,
    pub pool: Vec<Mon>,
    pub sides: [Side; 2],
    pub turn: f64,
    pub weather: Sym,
    pub terrain: Sym,
    pub pseudo: Vec<Sym>,
    /// while a Trick's lines run: who got which item and used it up at once, shown before the item came
    traded: Option<Vec<(String, String)>>,
    /// the Pokémon whose Cud Chew was just shown: the berry eaten next is not one it holds
    cud_chew: String,
}

/// The lines that Trick and Switcheroo write.
pub fn trade_line(cmd: &str) -> bool {
    matches!(cmd, "-activate" | "-item" | "-enditem" | "-clearnegativeboost" | "-boost")
}

/// The '[from]' of an item taken from its holder.
pub fn steals(from: &str) -> bool {
    matches!(from, "move: Thief" | "move: Covet" | "ability: Magician" | "ability: Pickpocket")
}

fn clamp(v: i32) -> i32 {
    v.clamp(-6, 6)
}


impl Tracker {
    pub fn new(me: usize, open: bool) -> Tracker {
        Tracker { me, open, pool: Vec::with_capacity(16), sides: Default::default(), turn: 0.0, weather: Sym::NONE, terrain: Sym::NONE,
            pseudo: Vec::new(), traded: None, cud_chew: String::new() }
    }

    /// The Pokémon an ident refers to; made (and matched to its sheet entry) on first sight.
    pub fn mon(&mut self, id: Ident, species: Option<Sym>, ids: &mut Ids) -> MonId {
        let name = ids.name(id.name);
        if let Some(m) = self.sides[id.side].named(name) {
            return m;
        }
        let species = species.unwrap_or_else(|| ids.name_id(name));
        let sheet = self.sheet_entry(id.side, species, name, ids);
        let set = sheet.map(|k| &self.sides[id.side].sheet[k]);
        let (item, ability) = (set.map(|s| s.item), set.map(|s| s.ability));
        self.pool.push(Mon { name, species, sheet, hp: None, status: 0, boosts: [0; 7], item, ability, types: None, fainted: false,
            position: None, volatiles: Vec::new(), roosting: false, own: Own { species, ability }, ability_hidden: false, before: None,
            item_line: false, ability_line: false, proven: false });
        self.sides[id.side].mons.push((name, self.pool.len() - 1));
        self.pool.len() - 1
    }

    fn at(&mut self, s: &str, ids: &mut Ids) -> Option<MonId> {
        ident(s).map(|id| self.mon(id, None, ids))
    }

    fn sheet_entry(&self, side: usize, species: Sym, name: Name, ids: &Ids) -> Option<usize> {
        let sd = &self.sides[side];
        let free = |k: &usize| !sd.mons.iter().any(|m| self.pool[m.1].sheet == Some(*k));
        let find = |ok: &dyn Fn(&Set) -> bool| (0..sd.sheet.len()).filter(free).find(|k| ok(&sd.sheet[*k]));
        find(&|s| s.species == species)
            .or_else(|| find(&|s| ids.dex.key(s.species) == ids.dex.key(species)))
            .or_else(|| find(&|s| s.name == name))
    }

    /// What a switch-in takes over: Baton Pass the boosts and the effects it hands on, Shed Tail the Substitute.
    fn passed_on(&self, old: Option<MonId>, tags: &[&str], ids: &Ids) -> Option<(Boosts, Vec<Sym>)> {
        let by = tags.iter().find(|t| matches!(**t, "[from] Baton Pass" | "[from] Shed Tail"))?;
        let old = &self.pool[old?];
        if old.fainted {
            return None;
        }
        let k = &ids.dex.known;
        Some(if *by == "[from] Shed Tail" {
            ([0; 7], old.volatiles.iter().copied().filter(|v| *v == k.substitute).collect())
        } else {
            (old.boosts, old.volatiles.iter().copied().filter(|v| ids.dex.condition(*v).is_some_and(|c| c.passes)).collect())
        })
    }

    fn switch_in(&mut self, p: &Parts, ids: &mut Ids) {
        let Some(id) = ident(p.at(2)) else { return };
        let Some(pos) = id.pos else { return };
        let shown = ids.id(species_of(p.at(3)));
        let prev = self.sides[id.side].active[pos];
        let passed = self.passed_on(prev, p.from(5), ids);
        if let Some(old) = prev {
            let m = &mut self.pool[old];
            m.position = None;
            m.boosts = [0; 7];
            m.volatiles.clear();
            self.own_form(old);
        }
        let name = ids.name(id.name);
        let known = self.sides[id.side].named(name).is_some();
        let i = self.mon(id, Some(shown), ids);
        if self.pool[i].fainted {
            self.undo_stay(id.side, i); // the one that fainted under this name was an Illusion user
        }
        let m = &mut self.pool[i];
        m.before = known.then_some(Before { hp: m.hp, status: m.status, item: m.item, ability: m.ability, species: m.species,
            fainted: m.fainted, own: Some((m.own, m.ability_hidden)) });
        m.item_line = false;
        m.ability_line = false;
        // Illusion beside a transformed Ditto it copies: shown under Ditto's name as the species Ditto has turned into
        let turned = known && ids.dex.species(shown).is_some_and(|s| s.base != ids.dex.key(m.own.species));
        if turned {
            m.species = m.own.species;
        } else if shown.some() {
            m.species = shown;
        }
        m.own.species = m.species;
        m.position = Some(pos);
        (m.boosts, m.volatiles) = passed.unwrap_or_default();
        m.types = turned.then(|| ids.dex.types(shown));
        self.sides[id.side].active[pos] = Some(i);
        self.set_condition(i, p.at(4));
    }

    /// Transform, Psych Up, Costar: the other's stat changes and whether it has Focus Energy or Dragon Cheer.
    fn copy_boosts(&mut self, to: MonId, from: MonId, ids: &Ids) {
        self.pool[to].boosts = self.pool[from].boosts;
        for v in [ids.dex.known.focusenergy, ids.dex.known.dragoncheer] {
            if self.pool[from].volatiles.contains(&v) {
                self.pool[to].start(v);
            } else {
                self.pool[to].end(v);
            }
        }
    }

    /// A Pokémon that leaves the field: its own form, types and ability again.
    fn own_form(&mut self, i: MonId) {
        let m = &mut self.pool[i];
        m.species = m.own.species;
        m.types = None;
        m.roosting = false;
        if !m.ability_hidden && m.own.ability.is_some() {
            m.ability = m.own.ability;
        }
    }

    /// The types shown of a Pokémon now (without an added type).
    fn types_now(&self, i: MonId, ids: &Ids) -> Types {
        let m = &self.pool[i];
        let types = m.types.unwrap_or_else(|| ids.dex.types(m.species));
        let left = Types::of(types.list().iter().copied().filter(|t| !(m.roosting && *t == ids.dex.known.flying)));
        if left.list().is_empty() { Types::of([ids.dex.known.normal]) } else { left }
    }

    /// Whether the player knows both abilities of a swap or copy.
    fn known_ability(&self, s: &str) -> bool {
        self.open || ident(s).is_some_and(|id| id.side == self.me)
    }

    /// `gained`, `given`: the two new abilities, '' between allies.
    fn skill_swap(&mut self, x: MonId, y: Option<MonId>, gained: &str, given: &str, known: bool, ids: &mut Ids) {
        let Some(y) = y else { return };
        let (ax, ay) = if !gained.is_empty() && !given.is_empty() {
            (Some(ids.ability(gained)), Some(ids.ability(given)))
        } else if known {
            (self.pool[y].ability, self.pool[x].ability)
        } else {
            self.pool[x].ability_hidden = true;
            self.pool[y].ability_hidden = true;
            return;
        };
        for (i, a) in [(x, ax), (y, ay)] {
            self.pool[i].ability = a;
            self.pool[i].ability_line = true;
        }
    }

    /// A Pokémon as it was before its last switch-in (an Illusion user came in under its name).
    pub fn undo_stay(&mut self, side: usize, i: MonId) {
        let m = &mut self.pool[i];
        let set = m.sheet.map(|k| &self.sides[side].sheet[k]);
        let b = m.before.unwrap_or_else(|| {
            let (item, ability) = (set.map(|s| s.item), set.map(|s| s.ability));
            let species = set.map_or(m.species, |s| s.species);
            Before { hp: None, status: 0, item, ability, species, fainted: false, own: Some((Own { species, ability }, false)) }
        });
        (m.hp, m.status, m.item, m.ability, m.species, m.fainted) = (b.hp, b.status, b.item, b.ability, b.species, b.fainted);
        if let Some(own) = b.own {
            (m.own, m.ability_hidden) = own;
        }
        m.position = None;
        m.boosts = [0; 7];
        m.volatiles = Vec::new();
        m.types = None;
        m.item_line = false;
        m.ability_line = false;
        m.roosting = false;
    }

    /// Illusion's end: the slot's Pokémon is shown as itself, with what was shown under the disguise.
    fn replace(&mut self, p: &Parts, ids: &mut Ids) {
        let Some(id) = ident(p.at(2)) else { return };
        let Some(pos) = id.pos else { return };
        let shown = ids.id(species_of(p.at(3)));
        let was = self.sides[id.side].active[pos];
        let i = self.mon(id, Some(shown), ids);
        if let Some(w) = was.filter(|w| *w != i) {
            let old = self.pool[w].clone();
            let m = &mut self.pool[i];
            m.hp = old.hp;
            m.status = old.status;
            m.boosts = old.boosts;
            m.volatiles = old.volatiles;
            m.types = old.types;
            m.item_line = old.item_line;
            m.ability_line = old.ability_line;
            m.ability_hidden = old.ability_hidden;
            m.roosting = old.roosting;
            if old.item_line {
                m.item = old.item;
            }
            if old.ability_line {
                m.ability = old.ability;
            }
            self.undo_stay(id.side, w);
            if old.before.is_none() && self.sides[id.side].named(old.name) == Some(w) {
                self.sides[id.side].forget(old.name);
            }
        }
        let m = &mut self.pool[i];
        if shown.some() {
            m.species = shown;
        }
        m.own.species = m.species;
        m.fainted = false;
        m.position = Some(pos);
        self.sides[id.side].active[pos] = Some(i);
    }

    fn set_condition(&mut self, i: MonId, s: &str) {
        let Some(c) = condition(s) else { return };
        let m = &mut self.pool[i];
        m.fainted = c.fainted;
        m.status = status(c.status);
        m.hp = Some(if c.fainted { Hp { now: 0.0, max: m.hp.and_then(|h| h.max) } } else { c.hp });
    }

    fn give_item(&mut self, i: MonId, item: Sym) {
        self.pool[i].item = Some(item);
        self.pool[i].item_line = true;
    }

    fn give_ability(&mut self, i: MonId, ability: Sym) {
        self.pool[i].ability = Some(ability);
        self.pool[i].ability_line = true;
    }

    pub fn line(&mut self, line: &str, p: &Parts, ids: &mut Ids) -> Result<(), String> {
        let cmd = p.cmd();
        let (a, b, c) = (p.at(2), p.at(3), p.at(4));
        let cud_chew = std::mem::take(&mut self.cud_chew);
        if self.traded.is_some() && !trade_line(cmd) {
            self.traded = None;
        }
        match cmd {
            "showteam" => {
                let (side, sets) = crate::ids::sheet(line, ids)?;
                if self.sides[side].mons.iter().any(|m| self.pool[m.1].sheet.is_some()) {
                    return Err("a second sheet of a side that has played".into());
                }
                self.sides[side].sheet = sets;
            }
            "turn" => {
                let n = number(a);
                if n != 0.0 && !n.is_nan() {
                    self.turn = n;
                }
            }
            "upkeep" => {
                for m in self.sides.iter().flat_map(|s| s.active).flatten() {
                    self.pool[m].roosting = false;
                }
            }
            "move" | "cant" => {
                self.at(a, ids);
            }
            "switch" | "drag" => self.switch_in(p, ids),
            "replace" => self.replace(p, ids),
            "swap" => {
                let Some(id) = ident(a) else { return Ok(()) };
                let to = number(b);
                if let (Some(from), true) = (id.pos, to == 0.0 || to == 1.0) {
                    if from as f64 != to {
                        let active = &mut self.sides[id.side].active;
                        active.swap(0, 1);
                        for (i, m) in active.iter().enumerate() {
                            if let Some(m) = m {
                                self.pool[*m].position = Some(i);
                            }
                        }
                    }
                }
            }
            "detailschange" => {
                let Some(i) = self.at(a, ids) else { return Ok(()) };
                let species = ids.id(species_of(b));
                let known = self.known_ability(a);
                let side = ident(a).map_or(0, |x| x.side);
                let m = &mut self.pool[i];
                m.species = species;
                m.types = None; // the new form's
                m.ability = ids.dex.species(species).map(|s| s.ability()); // the new form's, until one is shown
                // a Mega Evolution that fainted has its first form again, with the ability of its set
                if let Some(set) = m.sheet.map(|k| &self.sides[side].sheet[k]).filter(|s| s.species == species && known) {
                    m.ability = Some(set.ability);
                }
                m.own = Own { species, ability: m.ability };
                m.ability_hidden = false;
            }
            "-formechange" => {
                let Some(i) = self.at(a, ids) else { return Ok(()) };
                let species = ids.id(species_of(b));
                self.pool[i].species = species;
                if let Some(s) = ids.dex.species(species) {
                    self.pool[i].types = Some(s.types);
                }
            }
            "-mega" => {
                if let Some(id) = ident(a) {
                    self.sides[id.side].mega_used = true;
                }
            }
            "faint" => {
                if let Some(i) = self.at(a, ids) {
                    let m = &mut self.pool[i];
                    m.fainted = true;
                    m.hp = Some(Hp { now: 0.0, max: m.hp.and_then(|h| h.max) });
                    self.own_form(i);
                }
            }
            "-damage" | "-heal" | "-sethp" => {
                if let Some(i) = self.at(a, ids) {
                    self.set_condition(i, b);
                }
            }
            "-status" | "-curestatus" => {
                if let Some(i) = self.at(a, ids) {
                    self.pool[i].status = if cmd == "-status" { status(b) } else { 0 };
                }
            }
            "-cureteam" => {
                if let Some(id) = ident(a) {
                    for m in &self.sides[id.side].mons {
                        self.pool[m.1].status = 0;
                    }
                }
            }
            "-boost" | "-unboost" | "-setboost" => {
                if let (Some(i), Some(k)) = (self.at(a, ids), BOOSTS.iter().position(|x| *x == b)) {
                    let x = &mut self.pool[i].boosts[k];
                    let n = count(c);
                    *x = clamp(match cmd {
                        "-boost" => *x + n,
                        "-unboost" => *x - n,
                        _ => n,
                    });
                }
            }
            "-clearboost" | "-clearpositiveboost" | "-clearnegativeboost" | "-invertboost" => {
                if let Some(i) = self.at(a, ids) {
                    for x in &mut self.pool[i].boosts {
                        *x = match cmd {
                            "-clearboost" => 0,
                            "-clearpositiveboost" => (*x).min(0),
                            "-clearnegativeboost" => (*x).max(0),
                            _ => -*x,
                        };
                    }
                }
            }
            "-clearallboost" => {
                for m in self.sides.iter().flat_map(|s| s.active).flatten() {
                    self.pool[m].boosts = [0; 7];
                }
            }
            "-copyboost" => {
                if let (Some(to), Some(from)) = (self.at(a, ids), self.at(b, ids)) {
                    self.copy_boosts(to, from, ids);
                }
            }
            "-swapboost" => {
                if let (Some(x), Some(y)) = (self.at(a, ids), self.at(b, ids)) {
                    for (k, name) in BOOSTS.iter().enumerate() {
                        if x != y && (c.is_empty() || c.split(',').any(|s| s.trim() == *name)) {
                            let v = self.pool[x].boosts[k];
                            self.pool[x].boosts[k] = std::mem::replace(&mut self.pool[y].boosts[k], v);
                        }
                    }
                }
            }
            "-enditem" => {
                let i = self.at(a, ids);
                // (a resist berry's second line comes after it was eaten: Symbiosis may have given another item in between)
                if p.from(2).contains(&"[weaken]") {
                    return Ok(());
                }
                if let Some(t) = self.traded.as_mut().filter(|_| !p.from(2).iter().any(|x| x.starts_with("[from]"))) {
                    t.retain(|x| x.0 != a);
                    t.push((a.to_string(), b.to_string()));
                }
                if let Some(i) = i.filter(|_| a != cud_chew) {
                    self.give_item(i, Sym::NONE);
                }
            }
            "-item" => {
                let i = self.at(a, ids);
                if self.traded.as_ref().is_some_and(|t| t.iter().any(|x| x.0 == a && x.1 == b)) {
                    return Ok(());
                }
                if let Some(i) = i {
                    let item = ids.item(b);
                    self.give_item(i, item);
                }
                // a stolen item: only some of the ways to take one also write the victim's |-enditem|
                if p.from(4).iter().any(|t| t.strip_prefix("[from] ").is_some_and(steals)) {
                    if let Some(v) = p.of_tag(4).and_then(|s| self.at(s, ids)).filter(|v| Some(*v) != i) {
                        self.give_item(v, Sym::NONE);
                    }
                }
            }
            "-activate" => self.activate(p, ids),
            "-transform" => {
                let (Some(i), Some(t)) = (self.at(a, ids), self.at(b, ids)) else { return Ok(()) };
                self.pool[i].types = Some(self.types_now(t, ids));
                self.copy_boosts(i, t, ids);
                if self.known_ability(b) {
                    self.pool[i].ability = self.pool[t].ability;
                    self.pool[i].ability_line = true;
                }
                // (Imposter is shown by the line; a Transform used as a move says nothing of the user's own ability)
                if !self.known_ability(a) && !c.contains("ability: Imposter") {
                    self.pool[i].ability_hidden = true;
                }
            }
            "-swapsideconditions" => {
                let k = ids.dex.known;
                let moved = [k.mist, k.lightscreen, k.reflect, k.spikes, k.safeguard, k.tailwind, k.toxicspikes, k.stealthrock,
                    k.stickyweb, k.auroraveil];
                let [x, y] = &mut self.sides;
                for id in moved {
                    let (in_x, in_y) = (x.conditions.contains(&id), y.conditions.contains(&id));
                    if in_x != in_y {
                        let (from, to) = if in_x { (&mut x.conditions, &mut y.conditions) } else { (&mut y.conditions, &mut x.conditions) };
                        from.retain(|q| *q != id);
                        to.push(id);
                    }
                }
            }
            "-singleturn" => {
                if let Some(i) = self.at(a, ids).filter(|_| b == "move: Roost") {
                    self.pool[i].roosting = true;
                }
            }
            "-ability" => {
                if let Some(i) = self.at(a, ids).filter(|_| !b.is_empty()) {
                    let ability = ids.ability(b);
                    self.give_ability(i, ability);
                }
            }
            "-endability" => {
                if let Some(i) = self.at(a, ids) {
                    self.give_ability(i, Sym::NONE);
                }
            }
            "-start" => {
                let Some(i) = self.at(a, ids) else { return Ok(()) };
                let e = ids.id(effect(b));
                if e == ids.dex.known.typechange {
                    self.pool[i].types = self.new_types(i, p, ids);
                } else {
                    self.pool[i].start(e);
                }
            }
            "-end" => {
                let Some(i) = self.at(a, ids) else { return Ok(()) };
                if b == "typechange" {
                    self.pool[i].types = None; // Mimicry when its terrain ends
                } else {
                    let e = ids.id(effect(b));
                    self.pool[i].end(e);
                }
            }
            "-weather" => self.weather = if a == "none" { Sym::NONE } else { ids.id(a) },
            "-fieldstart" | "-fieldend" => {
                let e = ids.id(after_move(a));
                let start = cmd == "-fieldstart";
                if ids.text(e).ends_with("terrain") {
                    self.terrain = if start { e } else { Sym::NONE };
                } else {
                    self.pseudo.retain(|x| *x != e);
                    if start {
                        self.pseudo.push(e);
                    }
                }
            }
            "-sidestart" | "-sideend" => {
                let Some(id) = ident(a) else { return Ok(()) };
                let e = ids.id(after_move(b));
                let list = &mut self.sides[id.side].conditions;
                list.retain(|x| *x != e);
                if cmd == "-sidestart" {
                    list.push(e);
                }
            }
            _ => {}
        }
        Ok(())
    }

    /// The types a |-start|X|typechange| line gives. Reflect Type names no types, only whose they are.
    fn new_types(&mut self, i: MonId, p: &Parts, ids: &mut Ids) -> Option<Types> {
        let c = p.at(4);
        if !c.is_empty() && !c.starts_with('[') {
            return Some(Types::of(c.split('/').filter(|t| !t.is_empty()).map(|t| ids.id(t)).collect::<Vec<_>>()));
        }
        let Some(target) = p.of_tag(4).and_then(|s| self.at(s, ids)) else { return self.pool[i].types };
        let types = Types::of(self.types_now(target, ids).list().iter().copied().filter(|t| t.some()));
        // (a typeless target must have an added type, or the move fails)
        Some(if types.list().is_empty() { Types::of([ids.dex.known.normal]) } else { types })
    }

    /// |-activate| lines that change who holds an item or has an ability.
    fn activate(&mut self, p: &Parts, ids: &mut Ids) {
        let (a, b, c) = (p.at(2), p.at(3), p.at(4));
        let Some(i) = self.at(a, ids) else { return };
        let other = p.of_tag(4).and_then(|s| self.at(s, ids));
        match b {
            "ability: Cud Chew" => self.cud_chew = a.to_string(),
            "move: Trick" => self.traded = Some(Vec::new()), // (Switcheroo's line says Trick too)
            "ability: Symbiosis" => {
                // the item goes from its holder to the ally
                self.give_item(i, Sym::NONE);
                if let Some(o) = other {
                    let item = ids.item(c);
                    self.give_item(o, item);
                }
            }
            "ability: Mummy" | "ability: Lingering Aroma" => {
                // the attacker takes the holder's ability
                if let Some(hit) = self.at(c, ids) {
                    let ability = ids.ability(effect(b));
                    self.give_ability(hit, ability);
                }
            }
            _ if matches!(effect(b), "Skill Swap" | "Wandering Spirit") && !b.starts_with("item: ") => {
                let known = self.known_ability(a);
                self.skill_swap(i, other, c, p.at(5), known, ids);
            }
            _ => {}
        }
    }
}
