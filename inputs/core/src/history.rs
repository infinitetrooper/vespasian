//! The last two turns, the counters and the locks of every Pokémon, and the field's timers: engine/src/obs4/history.js, rule
//! for rule (its comments say how each is read and why).

use crate::direct::DirectHits;
use crate::ids::{Aim, Ids, Name, Sym};
use crate::revealed::{holder_in, Holder};
use crate::text::{after_move, hp, ident, number, species_of, Hp, Ident, Parts};
use crate::tracker::{steals, trade_line};

/// Showdown's stall counter stops at 3^6.
const STALL_MAX: f64 = 6.0;

/// A Pokémon's record: its side (0: the viewer's), its base species, and for a second one shown under that name the slot it
/// came in at (1 or 2; 0 for none).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Key {
    pub rel: usize,
    pub species: Sym,
    shadow: u8,
}

impl Key {
    /// The name the player sees.
    pub fn shown(self) -> Key {
        Key { shadow: 0, ..self }
    }
}

/// A field slot: the viewer's a and b (0, 1), the opponent's (2, 3).
pub type Slot = usize;

#[derive(Clone, Copy, Debug, PartialEq, Eq, Default)]
pub enum Act {
    #[default]
    None,
    Move,
    Switch,
    Cant,
}

#[derive(Clone, Copy, Debug, Default)]
pub struct Action {
    pub kind: Act,
    pub mov: Sym,
    pub target: Option<Slot>,
    pub mega: bool,
    /// % of its HP each slot lost to this action
    pub damage: [Option<f64>; 4],
    pub actor: Option<Key>,
    /// it tried to act while confused; a move may follow
    confused: bool,
    acted: bool,
}

#[derive(Clone, Copy, Debug, Default)]
pub struct Turn {
    pub first: Option<Slot>,
    pub actions: [Action; 4],
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Stall {
    No,
    Pending,
    Failed,
}

/// Encore, Disable or Taunt on a Pokémon.
#[derive(Clone, Copy, Debug)]
pub struct Lock {
    pub mov: Sym,
    elapsed: f64,
    dur: f64,
    acted_after: bool,
    /// its length if its target still acts this turn, and if not
    pending: Option<(f64, f64)>,
}

#[derive(Clone, Copy, Debug)]
pub struct Rampage {
    pub mov: Sym,
    uses: u32,
    tentative: bool,
}

/// What belongs to a Pokémon's current time on the field.
#[derive(Clone, Copy, Debug)]
struct Stay {
    hp: Option<Hp>,
    move_actions: u32,
    active_turns: u32,
    last_move: Sym,
    protect: f64,
    stall: Stall,
    choice: Sym,
    /// encore, disable, taunt
    locks: [Option<Lock>; 3],
    rampage: Option<Rampage>,
    acted: bool,
    rampaged: bool,
}

const ENCORE: usize = 0;
const DISABLE: usize = 1;
const TAUNT: usize = 2;

impl Stay {
    fn new(hp: Option<Hp>) -> Stay {
        Stay { hp, move_actions: 0, active_turns: 0, last_move: Sym::NONE, protect: 0.0, stall: Stall::No, choice: Sym::NONE,
            locks: [None; 3], rampage: None, acted: false, rampaged: false }
    }
}

#[derive(Clone)]
struct Mon {
    key: Key,
    active: bool,
    pos: Option<usize>,
    s: Stay,
    /// the items it has held, as far as they are known, and which it holds now
    items: Vec<Option<Sym>>,
    epoch: usize,
    /// as it came in
    entry: Option<(usize, Option<Sym>)>,
    hp_before: Option<Option<Hp>>,
    /// which stay on the field a timer's setter acted in
    stint: u32,
    ability: Option<Sym>,
    own_ability: Option<Sym>,
    ability_given: bool,
    label: Sym,
    name: Option<Name>,
}

impl Mon {
    fn item(&self) -> Option<Sym> {
        self.items.get(self.epoch).copied().flatten()
    }
    fn set_item(&mut self, x: Option<Sym>) {
        if self.items.len() <= self.epoch {
            self.items.resize(self.epoch + 1, None);
        }
        self.items[self.epoch] = x;
    }
    fn reveal_item(&mut self, x: Sym) {
        if self.item().is_none() {
            self.set_item(Some(x));
        }
    }
    fn change_item(&mut self, x: Sym) {
        self.epoch += 1;
        self.set_item(Some(x));
        self.s.choice = Sym::NONE;
    }
    fn some_ability(&self) -> Option<Sym> {
        self.ability.filter(|a| a.some())
    }
    /// The item changes shown in this stay were an Illusion user's: the item is again what it was before.
    fn undo_items(&mut self) {
        let Some((epoch, item)) = self.entry else { return };
        if self.epoch == epoch && self.item() == item {
            return;
        }
        self.items.push(item); // (appended: a timer set in the stay keeps the item it was set with)
        self.epoch = self.items.len() - 1;
        self.entry = Some((self.epoch, item));
    }
}

#[derive(Clone, Copy)]
struct Setter {
    key: Key,
    epoch: usize,
    stint: u32,
}

#[derive(Clone, Copy)]
struct Timer {
    base: f64,
    ext: f64,
    /// the item that makes it last `ext` turns
    item: Sym,
    setter: Option<Setter>,
    elapsed: f64,
}

/// A timer as the player knows it: turns left, None when that depends on an item not shown.
pub type Left = Option<f64>;

const WEATHER: usize = 0;
const TERRAIN: usize = 1;
const TRICK_ROOM: usize = 2;
const TAILWIND: usize = 3;
/// reflect, light screen, aurora veil of the viewer's side, then of the opponent's
const SCREENS: usize = 5;
const TIMERS: usize = 11;

pub struct Locks {
    /// the move a choice item holds it to (NONE: none); None: not known
    pub choice: Option<Sym>,
    pub encore: Option<(Sym, f64)>,
    pub disable: Option<(Sym, f64)>,
    pub taunt: Option<f64>,
    pub rampage: Option<(Sym, bool)>,
}

pub struct Counters {
    pub key: Key,
    pub protect: f64,
    pub first_turn: bool,
    pub last_move: Sym,
    pub locks: Locks,
}

#[derive(Clone)]
pub struct History {
    side: usize,
    closed: bool,
    mons: Vec<Mon>,
    direct: DirectHits,
    active: [[Option<Key>; 2]; 2],
    /// the turn being played (between |turn| and |upkeep|)
    turn: Option<Turn>,
    pub last: [Option<Turn>; 2],
    /// the action damage lines belong to
    ctx: Option<(Slot, Key)>,
    /// the Pokémon whose move is being read
    mover: Option<Key>,
    magic_room: bool,
    traded: Option<Vec<(String, Sym)>>,
    cud_chew: String,
    timers: [Option<Timer>; TIMERS],
    /// what terrain is up
    terrain: Sym,
    /// a Persistent activation waiting for the effect it lengthens
    persistent: Sym,
}

fn may_have_illusion(m: &Mon, ids: &Ids) -> bool {
    [m.label, m.key.species].iter().any(|n| ids.dex.species(*n).is_some_and(|s| s.illusion))
}

/// The '[from]' of a |-ability| line that does not show the Pokémon's own.
fn gives_ability(from: &str) -> bool {
    from.starts_with("move: ") || matches!(from, "ability: Trace" | "ability: Mummy" | "ability: Lingering Aroma" |
        "ability: Wandering Spirit" | "ability: Receiver" | "ability: Power of Alchemy")
}

fn blocks_move(what: &str) -> bool {
    what.strip_prefix("move: ").is_some_and(|m| matches!(m, "Protect" | "Detect" | "Spiky Shield" | "King's Shield" | "Baneful Bunker" |
        "Silk Trap" | "Burning Bulwark" | "Obstruct" | "Max Guard"))
}

/// The text of a '[from]' tag that has one.
fn from_text<'a>(p: &Parts<'a>, i: usize) -> Option<&'a str> {
    p.tag(i, "from").filter(|x| !x.is_empty())
}

fn of_text<'a>(p: &Parts<'a>, i: usize) -> Option<&'a str> {
    p.tag(i, "of").filter(|x| !x.is_empty())
}

impl History {
    pub fn new(side: usize, closed: bool) -> History {
        History { side, closed, mons: Vec::with_capacity(16), direct: DirectHits::default(), active: [[None; 2]; 2], turn: None,
            last: [None; 2], ctx: None, mover: None, magic_room: false, traded: None, cud_chew: String::new(), timers: [None; TIMERS],
            terrain: Sym::NONE, persistent: Sym::NONE }
    }

    fn rel(&self, side: usize) -> usize {
        (side != self.side) as usize
    }

    fn key_of_species(&self, side: usize, species: Sym, ids: &Ids) -> Key {
        Key { rel: self.rel(side), species: ids.dex.key(species), shadow: 0 }
    }

    fn find(&self, key: Key) -> Option<usize> {
        self.mons.iter().position(|m| m.key == key)
    }

    fn mon(&mut self, key: Key) -> &mut Mon {
        let i = self.find(key).unwrap_or_else(|| {
            self.mons.push(Mon { key, active: false, pos: None, s: Stay::new(None), items: vec![None], epoch: 0, entry: None,
                hp_before: None, stint: 0, ability: None, own_ability: None, ability_given: false, label: Sym::NONE, name: None });
            self.mons.len() - 1
        });
        &mut self.mons[i]
    }

    /// The record of the Pokémon an ident names: the slot's, or (if none is known) its name's.
    fn key_at(&mut self, id: Ident, ids: &mut Ids) -> Key {
        if let Some(k) = id.pos.and_then(|x| self.active[id.side][x]) {
            return k;
        }
        let species = ids.id(id.name);
        let key = self.key_of_species(id.side, species, ids);
        if let Some(x) = id.pos {
            let m = self.mon(key);
            m.active = true;
            m.pos = Some(x);
            self.active[id.side][x] = Some(key);
        }
        key
    }

    fn key_of(&mut self, s: &str, ids: &mut Ids) -> Option<Key> {
        ident(s).map(|id| self.key_at(id, ids))
    }

    fn slot(&self, id: Ident) -> Option<Slot> {
        id.pos.map(|x| self.rel(id.side) * 2 + x)
    }

    /// The item of `key` went to another Pokémon.
    fn lose_item(&mut self, key: Key, item: Sym) {
        let m = self.mon(key);
        if m.item() != Some(Sym::NONE) {
            m.set_item(Some(item));
            m.change_item(Sym::NONE);
        }
    }

    /// `ability` is now on `key`; `old`: the one it had, when the line names it.
    fn give_ability(&mut self, key: Key, ability: Option<Sym>, old: Sym) {
        let m = self.mon(key);
        if m.own_ability.is_none() && !m.ability_given && old.some() {
            m.own_ability = Some(old);
        }
        m.ability = ability;
        m.ability_given = true;
    }

    /// Whether the Pokémon has Klutz (None: not known).
    fn klutz(m: &Mon, ids: &Ids) -> Option<bool> {
        if let Some(a) = m.some_ability() {
            return Some(a == ids.dex.known.klutz);
        }
        let species = match m.key.shadow {
            0 => Some(m.key.species),
            // (the shadow's record is named so, which is no species: not known)
            x => ids.dex.find(&format!("{}{}", ids.text(m.key.species), ["a", "b"][x as usize - 1])),
        };
        if species.and_then(|s| ids.dex.species(s)).is_none_or(|s| s.klutz) { None } else { Some(false) }
    }

    /// Whether held items surely do nothing for this Pokémon now.
    fn ignores_item(&mut self, key: Key, ids: &Ids) -> bool {
        self.magic_room || Self::klutz(self.mon(key), ids) == Some(true)
    }

    // ---------------------------------------------------------------- leaving and entering the field

    fn leave(&mut self, key: Key, fainted: bool) {
        let m = self.mon(key);
        m.active = false;
        m.pos = None;
        let hp = if fainted { Some(Hp { now: 0.0, max: m.s.hp.map_or(Some(100.0), |h| h.max) }) } else { m.s.hp };
        m.s = Stay { acted: m.s.acted, rampaged: m.s.rampaged, ..Stay::new(hp) };
        if m.ability_given {
            m.ability = m.own_ability;
        }
        m.ability_given = false;
    }

    fn enter(&mut self, id: Ident, pos: usize, p: &Parts, ids: &mut Ids) -> Key {
        let side = id.side;
        // Baton Pass hands on Showdown's stall counter, Taunt and a rampage
        let prev = self.active[side][pos];
        let passed = prev.filter(|_| p.tag(5, "from") == Some("Baton Pass")).map(|k| self.mon(k).s);
        let species = ids.id(species_of(p.at(3)));
        let name = ids.name(id.name);
        let own_name = ids.name_id(name);
        let mut key = self.key_of_species(side, if species.some() { species } else { own_name }, ids);
        // Illusion beside a transformed Ditto it copies: the line has Ditto's name with the species Ditto has turned into
        let beside = self.active[side][1 - pos];
        if let Some(b) = beside.filter(|b| self.mons[self.find(*b).unwrap_or(0)].name == Some(name)) {
            key = b.shown();
        }
        // Illusion disguised as the teammate in the other slot: this slot gets a shadow record until the disguise breaks
        let mut shown_as = None;
        if beside == Some(key) {
            shown_as = Some(key);
            key.shadow = pos as u8 + 1;
        } else if let Some(i) = self.find(key) {
            let m = &mut self.mons[i];
            if m.s.hp.is_some_and(|h| h.now == 0.0) {
                m.undo_items(); // shown fainting, back alive: an Illusion user fainted under its name
            }
        }
        if let Some(old) = prev.filter(|k| *k != key) {
            self.leave(old, false);
            // the disguise left unrevealed, so the teammate it copied gets its own name back
            self.give_back(side, 1 - pos, old);
        }
        let fresh = self.find(key).is_none();
        // a new shadow record holds the item the player knows for the name it shows, as it was before the first came in
        let first = shown_as.filter(|_| fresh).map(|k| self.mon(k).entry.and_then(|e| e.1));
        let m = self.mon(key);
        if let Some(item) = first {
            m.items[0] = item;
        }
        m.entry = Some((m.epoch, m.item()));
        m.stint += 1;
        if !m.label.some() {
            m.label = own_name;
        }
        m.name = Some(name);
        m.hp_before = Some(m.s.hp); // restored if this entry turns out to be an Illusion disguise
        m.active = true;
        m.pos = Some(pos);
        // (an Encore, Disable, Taunt or rampage of its own ended when it left)
        let s = &mut m.s;
        (s.move_actions, s.active_turns, s.last_move, s.choice, s.protect, s.stall) = (0, 0, Sym::NONE, Sym::NONE, 0.0, Stall::No);
        if let Some(g) = passed {
            (s.protect, s.locks[TAUNT], s.rampage) = (g.protect, g.locks[TAUNT], g.rampage);
        }
        if let Some(h) = hp(p.at(4)) {
            s.hp = Some(h);
        }
        self.active[side][pos] = Some(key);
        key
    }

    // ---------------------------------------------------------------- timers

    fn timer(&mut self, base: f64, setter: Option<Key>, item: Sym, ext: f64, ids: &mut Ids) -> Option<Timer> {
        let mut item = item;
        let setter = setter.map(|key| {
            if item.some() && self.ignores_item(key, ids) {
                item = Sym::NONE; // (Magic Room, Klutz: the item did not lengthen it)
            }
            let m = self.mon(key);
            Setter { key, epoch: m.epoch, stint: m.stint }
        });
        Some(Timer { base, ext, item, setter, elapsed: 0.0 })
    }

    fn left(&self, i: usize) -> Left {
        let Some(t) = &self.timers[i] else { return Some(0.0) };
        let mut dur = t.base;
        if t.item.some() {
            let item = t.setter.and_then(|s| self.mons[self.find(s.key)?].items.get(s.epoch).copied().flatten());
            dur = match item {
                Some(x) => if x == t.item { t.ext } else { t.base },
                None if t.elapsed >= t.base => t.ext, // it outlasted its normal length: the player saw it
                None => return None,
            };
        }
        Some((dur - t.elapsed).max(0.0))
    }

    pub fn weather(&self) -> Left {
        self.left(WEATHER)
    }
    pub fn terrain(&self) -> Left {
        self.left(TERRAIN)
    }
    pub fn trick_room(&self) -> Left {
        self.left(TRICK_ROOM)
    }
    pub fn tailwind(&self, rel: usize) -> Left {
        self.left(TAILWIND + rel)
    }
    /// 0: reflect, 1: light screen, 2: aurora veil
    pub fn screen(&self, rel: usize, i: usize) -> Left {
        self.left(SCREENS + rel * 3 + i)
    }

    /// The turns that the player's own screen has left for certain. One that Court Change brought over may have been made to last
    /// by an item not shown: it is counted as one that was not, until it outlasts that. (The row has no mark for a time that is
    /// not known: today's encoder refuses the decision.)
    pub fn own_screen(&self, i: usize) -> f64 {
        let sure = self.timers[SCREENS + i].as_ref().map_or(0.0, |t| t.base - t.elapsed);
        self.screen(0, i).unwrap_or(sure)
    }

    /// Illusion resolved: the timers `from` set in its current stay (all of them for a shadow) were set by `to`.
    fn move_setter(&mut self, from: Key, to: Key) {
        let Some(a) = self.find(from) else { return };
        let (a_epoch, a_stint) = (self.mons[a].epoch, self.mons[a].stint);
        let b = self.mon(to);
        let (b_epoch, b_stint) = (b.epoch, b.stint);
        for s in self.timers.iter_mut().flatten().filter_map(|t| t.setter.as_mut()) {
            if s.key == from && (from.shadow != 0 || s.stint == a_stint) {
                *s = Setter { key: to, epoch: (b_epoch + s.epoch).saturating_sub(a_epoch), stint: b_stint };
            }
        }
    }

    fn setter_of(&mut self, p: &Parts, i: usize, ids: &mut Ids) -> Option<Key> {
        match of_text(p, i) {
            Some(s) => self.key_of(s, ids),
            None => self.mover,
        }
    }

    // ---------------------------------------------------------------- lines

    pub fn line(&mut self, line: &str, p: &Parts, ids: &mut Ids) -> Result<(), String> {
        self.direct.line(p);
        if line == "|" {
            self.ctx = None; // a blank line starts the turn's actions or the end-of-turn effects
            self.mover = None;
            return Ok(());
        }
        let cmd = p.cmd();
        let cud_chew = std::mem::take(&mut self.cud_chew);
        if self.traded.is_some() && !trade_line(cmd) {
            self.traded = None;
        }
        match cmd {
            "showteam" => self.on_showteam(line, ids)?,
            "poke" => {
                let species = ids.id(species_of(p.at(3)));
                if let (Some(side), true) = (["p1", "p2"].iter().position(|x| *x == p.at(2)), species.some()) {
                    let key = self.key_of_species(side, species, ids);
                    let m = self.mon(key);
                    if !m.label.some() {
                        m.label = species;
                    }
                }
            }
            "turn" => self.on_turn(),
            "upkeep" => self.on_upkeep(),
            "switch" | "drag" => {
                let Some(id) = ident(p.at(2)) else { return Ok(()) };
                let (Some(pos), Some(slot)) = (id.pos, self.slot(id)) else { return Ok(()) };
                let key = self.enter(id, pos, p, ids);
                if let Some(a) = self.turn.as_mut().map(|t| &mut t.actions[slot]).filter(|a| cmd == "switch" && !a.acted && a.kind == Act::None) {
                    a.kind = Act::Switch;
                    a.actor = Some(key);
                    a.acted = true;
                    self.ctx = Some((slot, key));
                }
            }
            "replace" => {
                // Illusion broke: the slot's Pokémon is shown as what it really is
                let species = ids.id(species_of(p.at(3)));
                if let Some(Ident { side, pos: Some(x), .. }) = ident(p.at(2)).filter(|_| species.some()) {
                    self.transfer(side, x, self.key_of_species(side, species, ids));
                }
            }
            "swap" => {
                let to = number(p.at(3));
                if let Some(Ident { side, pos: Some(_), .. }) = ident(p.at(2)).filter(|_| to == 0.0 || to == 1.0) {
                    self.active[side].swap(0, 1);
                    for x in 0..2 {
                        if let Some(k) = self.active[side][x] {
                            self.mon(k).pos = Some(x);
                        }
                    }
                }
            }
            "faint" => {
                let Some(id) = ident(p.at(2)) else { return Ok(()) };
                if let Some(x) = id.pos {
                    self.real_faints(id.side, x, ids);
                }
                let key = self.key_at(id, ids);
                self.leave(key, true);
                if let Some(x) = id.pos {
                    if self.active[id.side][x] == Some(key) {
                        self.active[id.side][x] = None;
                    }
                    // Illusion: one of two shown under this name fainted unrevealed: the one still standing is the live one
                    self.give_back(id.side, 1 - x, key);
                }
            }
            "move" => self.on_move(p, ids),
            "cant" => self.on_cant(p, ids),
            "-transform" => {
                // after Transform its moves are the target's, so a choice lock on Transform itself ends
                if let Some(k) = self.key_of(p.at(2), ids) {
                    let transform = ids.dex.known.transform;
                    if let Some(m) = self.find(k).map(|i| &mut self.mons[i]).filter(|m| m.s.choice == transform) {
                        m.s.choice = Sym::NONE;
                    }
                }
            }
            "-mega" => {
                let Some(id) = ident(p.at(2)) else { return Ok(()) };
                let key = self.key_at(id, ids);
                if !p.at(4).is_empty() {
                    let item = ids.id(p.at(4));
                    self.mon(key).reveal_item(item);
                }
                if let (Some(t), Some(slot)) = (self.turn.as_mut(), id.pos.map(|x| (id.side != self.side) as usize * 2 + x)) {
                    t.actions[slot].mega = true;
                }
            }
            "-damage" | "-heal" | "-sethp" => self.on_hp(p, ids),
            "-fail" => {
                let key = self.key_of(p.at(2), ids);
                if let Some((_, k)) = self.ctx.filter(|c| Some(c.1) == key) {
                    let m = self.mon(k);
                    if m.s.stall == Stall::Pending {
                        m.s.stall = Stall::Failed;
                    }
                    self.action_failed();
                }
                self.item_tag(p, 3, ids);
            }
            "-item" => self.on_item(p, ids),
            "-enditem" => {
                if cud_chew.is_empty() || p.at(2) != cud_chew {
                    self.on_end_item(p, ids);
                }
            }
            "-start" => {
                if p.at(3) == "ability: Flash Fire" {
                    self.action_failed(); // it took the move in (Raging Fury)
                }
                self.on_start(p, ids);
            }
            "-end" => {
                let Some(key) = self.key_of(p.at(2), ids) else { return Ok(()) };
                let id = ids.id(after_move(p.at(3)));
                self.item_tag(p, 4, ids);
                let k = &ids.dex.known;
                if let Some(i) = [k.encore, k.disable, k.taunt].iter().position(|x| *x == id) {
                    self.mon(key).s.locks[i] = None;
                }
            }
            "-miss" | "-immune" => {
                self.action_failed();
                self.item_tag(p, 3, ids);
            }
            "-activate" => self.on_activate(p, ids),
            "-ability" => {
                // the holder's current ability
                let key = self.key_of(p.at(2), ids);
                if p.at(3) == "Sap Sipper" && p.at(4) == "boost" {
                    self.action_failed(); // it took the move in (Petal Dance)
                }
                if let Some(key) = key.filter(|_| !p.at(3).is_empty()) {
                    let ability = Some(ids.id(p.at(3)));
                    if from_text(p, 4).is_some_and(gives_ability) {
                        let old = if p.at(4).starts_with('[') { Sym::NONE } else { ids.id(p.at(4)) };
                        self.give_ability(key, ability, old);
                    } else {
                        let m = self.mon(key);
                        m.ability = ability;
                        if !m.ability_given && m.own_ability.is_none() {
                            m.own_ability = ability;
                        }
                    }
                }
                self.item_tag(p, 4, ids);
            }
            "-weather" => {
                if p.tag(3, "upkeep").is_some() {
                    return Ok(());
                }
                self.item_tag(p, 3, ids);
                let id = ids.id(p.at(2));
                self.timers[WEATHER] = if !id.some() || p.at(2) == "none" {
                    None
                } else {
                    let k = ids.dex.known;
                    let rock = [(k.raindance, k.damprock), (k.sunnyday, k.heatrock), (k.sandstorm, k.smoothrock), (k.snowscape, k.icyrock),
                        (k.hail, k.icyrock)].iter().find(|x| x.0 == id).map_or(Sym::NONE, |x| x.1);
                    let setter = self.setter_of(p, 3, ids);
                    self.timer(5.0, setter, rock, 8.0, ids)
                };
            }
            "-fieldstart" => {
                let id = ids.id(after_move(p.at(2)));
                let setter = self.setter_of(p, 3, ids);
                let k = ids.dex.known;
                if id == k.trickroom {
                    let base = if self.persistent == k.trickroom { 7.0 } else { 5.0 };
                    self.persistent = Sym::NONE;
                    self.timers[TRICK_ROOM] = self.timer(base, setter, Sym::NONE, base, ids);
                } else if id == k.magicroom {
                    self.magic_room = true;
                } else if ids.text(id).ends_with("terrain") {
                    self.timers[TERRAIN] = self.timer(5.0, setter, k.terrainextender, 8.0, ids);
                    self.terrain = id;
                }
            }
            "-fieldend" => {
                let id = ids.id(after_move(p.at(2)));
                let k = &ids.dex.known;
                if id == k.trickroom {
                    self.timers[TRICK_ROOM] = None;
                } else if id == k.magicroom {
                    self.magic_room = false;
                } else if self.terrain == id {
                    self.timers[TERRAIN] = None;
                }
            }
            "-swapsideconditions" => {
                self.timers.swap(TAILWIND, TAILWIND + 1); // Court Change
                for i in 0..3 {
                    self.timers.swap(SCREENS + i, SCREENS + 3 + i);
                }
            }
            "-sidestart" | "-sideend" => {
                let Some(id) = ident(p.at(2)) else { return Ok(()) };
                let rel = self.rel(id.side);
                let effect = ids.id(after_move(p.at(3)));
                let k = ids.dex.known;
                let start = cmd == "-sidestart";
                if effect == k.tailwind {
                    let base = if self.persistent == k.tailwind { 6.0 } else { 4.0 };
                    if start {
                        self.persistent = Sym::NONE;
                    }
                    let setter = if start { self.setter_of(p, 4, ids) } else { None };
                    self.timers[TAILWIND + rel] = if start { self.timer(base, setter, Sym::NONE, base, ids) } else { None };
                } else if let Some(i) = [k.reflect, k.lightscreen, k.auroraveil].iter().position(|x| *x == effect) {
                    let setter = if start { self.setter_of(p, 4, ids) } else { None };
                    self.timers[SCREENS + rel * 3 + i] = if start { self.timer(5.0, setter, k.lightclay, 8.0, ids) } else { None };
                }
            }
            _ if cmd.starts_with('-') => self.item_tag(p, 3, ids),
            _ => {}
        }
        Ok(())
    }

    fn on_activate(&mut self, p: &Parts, ids: &mut Ids) {
        let key = self.key_of(p.at(2), ids);
        let what = p.at(3);
        if what == "confusion" {
            return self.on_confused_try(p, ids);
        }
        if blocks_move(what) {
            self.action_failed();
        }
        if what == "move: Feint" || p.at(4) == "[broken]" {
            // its protection was broken: Showdown's stall counter goes too
            if let Some(k) = key {
                let m = self.mon(k);
                m.s.stall = Stall::Failed;
                m.s.protect = 0.0;
            }
            return;
        }
        if what == "move: Trick" {
            self.traded = Some(Vec::new()); // (Switcheroo's line says Trick too)
        }
        if let Some(k) = key {
            let other = of_text(p, 4).and_then(|s| self.key_of(s, ids));
            match what {
                "ability: Cud Chew" => {
                    self.cud_chew = p.at(2).to_string();
                    return;
                }
                "ability: Symbiosis" => {
                    // the holder's item goes to its ally
                    let item = ids.id(p.at(4));
                    self.lose_item(k, item);
                    if let Some(o) = other {
                        self.mon(o).change_item(item);
                    }
                    return;
                }
                "ability: Mummy" | "ability: Lingering Aroma" => {
                    // the attacker takes the holder's ability
                    let old = p.from(5).iter().find_map(|x| x.strip_prefix("[ability] ")).map_or(Sym::NONE, |x| ids.id(x));
                    if let Some(hit) = self.key_of(p.at(4), ids) {
                        let ability = ids.id(&what["ability: ".len()..]);
                        self.give_ability(hit, Some(ability), old);
                    }
                    return;
                }
                "Skill Swap" => {
                    // names the user's new ability and the other's; neither between allies
                    let Some(o) = other else { return };
                    let (a, b) = if p.at(4).is_empty() {
                        (self.mon(o).ability, self.mon(k).ability)
                    } else {
                        (Some(ids.id(p.at(4))), Some(ids.id(p.at(5))))
                    };
                    let (old, old_other) = (ids.id(p.at(5)), ids.id(p.at(4)));
                    self.give_ability(k, a, old);
                    self.give_ability(o, b, old_other);
                    return;
                }
                "ability: Persistent" => self.persistent = p.tag(4, "move").map_or(Sym::NONE, |x| ids.id(x)),
                _ => {}
            }
            if let Some(item) = what.strip_prefix("item: ") {
                let item = ids.id(item);
                self.mon(k).reveal_item(item);
            }
        }
        self.item_tag(p, 4, ids);
    }

    fn on_showteam(&mut self, line: &str, ids: &mut Ids) -> Result<(), String> {
        let (side, sets) = crate::ids::sheet(line, ids)?;
        for set in sets {
            let key = self.key_of_species(side, set.species, ids);
            let known = key.rel == 0 || !self.closed;
            let m = self.mon(key);
            if !m.label.some() {
                m.label = set.species;
            }
            if known {
                m.items[0].get_or_insert(set.item);
                m.ability = m.some_ability().or(Some(set.ability));
                m.own_ability.get_or_insert(set.ability);
            }
        }
        Ok(())
    }

    fn finish_turn(&mut self) {
        if let Some(t) = self.turn.take() {
            self.last = [Some(t), self.last[0]];
            self.ctx = None;
            self.mover = None;
        }
    }

    fn on_turn(&mut self) {
        self.finish_turn();
        for k in self.active.into_iter().flatten().flatten() {
            self.mon(k).s.active_turns += 1;
        }
        for m in &mut self.mons {
            m.s.acted = false;
            m.s.rampaged = false;
            m.s.stall = Stall::No;
        }
        self.turn = Some(Turn::default());
        self.ctx = None;
    }

    fn on_upkeep(&mut self) {
        for t in self.timers.iter_mut().flatten() {
            t.elapsed += 1.0;
        }
        for m in &mut self.mons {
            for e in m.s.locks.iter_mut().flatten() {
                // its length depends on whether its target still acted after it
                if let Some((acts, not)) = e.pending.take() {
                    e.dur = if e.acted_after { acts } else { not };
                }
                e.elapsed += 1.0;
            }
            // Showdown's stall counter survives only a turn in which the Pokémon protected again
            m.s.protect = if m.s.stall == Stall::Pending { STALL_MAX.min(m.s.protect + 1.0) } else { 0.0 };
            m.s.stall = Stall::No;
            if !m.s.rampaged {
                m.s.rampage = None;
            }
            if let Some(r) = &mut m.s.rampage {
                r.tentative = false;
            }
        }
        self.finish_turn();
    }

    // ---------------------------------------------------------------- Illusion

    fn rename_actors(&mut self, from: Key, to: Key) {
        for a in self.turn.iter_mut().chain(self.last.iter_mut().flatten()).flat_map(|t| &mut t.actions) {
            if a.actor == Some(from) {
                a.actor = Some(to);
            }
        }
        if let Some(c) = &mut self.ctx {
            if c.1 == from {
                c.1 = to;
            }
        }
        if self.mover == Some(from) {
            self.mover = Some(to);
        }
    }

    /// The Pokémon in slot `x` was shown as the slot's occupant but is really `to`: its time on the field moves to `to`, and the
    /// occupant goes back to how it was before the disguise came in.
    fn transfer(&mut self, side: usize, x: usize, to: Key) {
        let Some(from) = self.active[side][x].filter(|k| *k != to) else { return };
        // the item changes shown on `from` in this stay happened to `to`
        let a = self.mon(from);
        let stay = a.s;
        if let Some((epoch, item)) = a.entry {
            let shown = a.items.get(epoch).copied().flatten();
            let changes = a.items[(epoch + 1).min(a.items.len())..(a.epoch + 1).min(a.items.len())].to_vec();
            let b = self.mon(to);
            // the item shown used up, taken or revealed, when it was not known to be `to`'s
            if b.item().is_none() && shown != item {
                b.set_item(shown);
            }
            b.epoch += changes.len();
            b.items.extend(changes);
        }
        self.move_setter(from, to);
        self.mon(from).undo_items();
        let b = self.mon(to);
        b.s = stay;
        b.active = true;
        b.pos = Some(x);
        self.active[side][x] = Some(to);
        let other = self.active[side][1 - x];
        if other != Some(from) {
            // the disguise's own Pokémon is not on the field: undo what its entry did
            let a = self.mon(from);
            a.active = false;
            a.pos = None;
            a.s = Stay::new(a.hp_before.unwrap_or(a.s.hp));
        }
        self.rename_actors(from, to);
        if from.shadow != 0 {
            self.mons.retain(|m| m.key != from);
        }
        // the Pokémon the disguise copied may be in the other slot under a shadow record: it gets its own name back
        if let Some(o) = other.filter(|o| *o != from && o.shown() == from) {
            self.rename(o, from, 1 - x, side);
        }
    }

    /// The Pokémon `key` left the field or fainted unrevealed: a shadow record of that name in slot `x` gets the name back.
    fn give_back(&mut self, side: usize, x: usize, key: Key) {
        if let Some(o) = self.active[side][x].filter(|o| *o != key && o.shown() == key) {
            self.mon(key).stint += 1;
            self.rename(o, key, x, side);
        }
    }

    /// One of two Pokémon shown under one name faints after an attack's hit that did not end an Illusion: it is the real one, so
    /// the one still standing is the side's Illusion user.
    fn real_faints(&mut self, side: usize, x: usize, ids: &Ids) {
        let (Some(a), Some(b)) = (self.active[side][x], self.active[side][1 - x]) else { return };
        if a.shown() != b.shown() || !self.direct.hit(side, x) {
            return;
        }
        let rel = self.rel(side);
        let mut can = self.mons.iter().filter(|m| m.key.rel == rel && m.key.shadow == 0 && !m.active && may_have_illusion(m, ids));
        if let (Some(m), None) = (can.next(), can.next()) {
            let to = m.key;
            self.transfer(side, 1 - x, to);
        }
    }

    /// Moves a shadow record back to its real key.
    fn rename(&mut self, shadow: Key, key: Key, x: usize, side: usize) {
        self.mon(shadow);
        self.mon(key);
        let (Some(a), Some(b)) = (self.find(shadow), self.find(key)) else { return };
        let (items, epoch, entry, stay) = (self.mons[a].items.clone(), self.mons[a].epoch, self.mons[a].entry, self.mons[a].s);
        let b = &mut self.mons[b];
        // its item is the one seen on it; nothing to carry when no item change was shown on either and its own is unknown
        if epoch != 0 || b.epoch != 0 || items[0].is_some() {
            let n = b.items.len();
            b.epoch = n + epoch;
            b.items.extend(items);
            b.entry = Some((n + entry.map_or(0, |e| e.0), entry.and_then(|e| e.1)));
        }
        self.move_setter(shadow, key);
        let b = self.mon(key);
        b.s = stay;
        b.active = true;
        b.pos = Some(x);
        self.active[side][x] = Some(key);
        self.rename_actors(shadow, key);
        self.mons.retain(|m| m.key != shadow);
    }

    /// The viewer's own active Pokémon as its request shows it (the truth, Illusion included).
    pub fn own_active(&mut self, pos: usize, species: Sym, ids: &Ids) {
        self.transfer(self.side, pos, self.key_of_species(self.side, species, ids));
    }

    // ---------------------------------------------------------------- actions

    /// The slot's action of this turn, unless it has acted; marks it, and who was first.
    fn act(&mut self, slot: Option<Slot>, key: Key) -> Option<&mut Action> {
        let (t, slot) = (self.turn.as_mut()?, slot?);
        let a = &mut t.actions[slot];
        if a.acted && !(a.confused && a.actor == Some(key)) {
            return None;
        }
        a.acted = true;
        a.confused = false;
        a.actor = Some(key);
        t.first.get_or_insert(slot);
        self.ctx = Some((slot, key));
        Some(a)
    }

    fn lock_in(&mut self, key: Key, mv: Sym, ids: &mut Ids) {
        let ignores = self.ignores_item(key, ids);
        let m = self.mon(key);
        m.s.last_move = mv;
        if !m.s.choice.some() && !ignores {
            m.s.choice = mv; // (an item that does nothing locks nothing in)
        }
    }

    fn on_move(&mut self, p: &Parts, ids: &mut Ids) {
        let Some(id) = ident(p.at(2)) else { return };
        let key = self.key_at(id, ids);
        let slot = self.slot(id);
        let mv = ids.mov(p.at(3));
        let info = ids.dex.mov(mv).copied();
        let k = ids.dex.known;
        let from = from_text(p, 5).unwrap_or("");
        // '[from]lockedmove': the user's own locked action (a rampage's later turns, a two-turn move's second turn)
        let locked = !from.is_empty() && ids.id(from) == k.lockedmove;
        // a Round after another Pokémon's Round: its own chosen move, made to come next
        let queued = mv == k.round && from == "move: Round";
        let still = p.tag(5, "still").is_some();
        let raises = info.is_some_and(|m| m.stalling || mv == k.wideguard || mv == k.quickguard);
        self.mover = Some(key);
        if !from.is_empty() && !locked && !queued {
            if from.starts_with("move:") {
                // a move called by another move: the caller was the action (its counter goes up all the same)
                if raises && !still {
                    self.mon(key).s.stall = Stall::Pending;
                }
                return;
            }
            self.ctx = None; // a reflected move (Magic Bounce) or a Dancer's is not its user's action
            if from.split_whitespace().collect::<String>().eq_ignore_ascii_case("ability:dancer") {
                self.mon(key).s.move_actions += 1;
            }
            return;
        }
        self.lock_in(key, mv, ids);
        let s = &mut self.mon(key).s;
        s.move_actions += 1;
        s.acted = true;
        s.stall = if raises { Stall::Pending } else { Stall::No };
        if info.is_some_and(|m| m.rampage) {
            // Showdown's lock lasts 2 or 3 uses; a use that misses, is blocked or fails ends it silently
            let hit = !still && p.tag(5, "miss").is_none() && p.tag(5, "notarget").is_none();
            s.rampage = match s.rampage.filter(|r| locked && r.mov == mv) {
                Some(r) if r.uses < 2 && hit => Some(Rampage { mov: mv, uses: r.uses + 1, tentative: true }),
                None if !locked && hit => Some(Rampage { mov: mv, uses: 1, tentative: true }),
                _ => None,
            };
            s.rampaged = true;
        }
        let target = ident(p.at(4)).filter(|_| info.is_some_and(|m| m.aim != Aim::Fixed)).and_then(|t| self.slot(t));
        self.ctx = None; // (unless the slot has yet to act this turn)
        if let Some(a) = self.act(slot, key) {
            a.kind = Act::Move;
            a.mov = mv;
            a.target = target;
            self.note_action(key);
        }
    }

    /// X tries to act while confused: its slot's action reads 'cant' unless a move follows.
    fn on_confused_try(&mut self, p: &Parts, ids: &mut Ids) {
        let Some(id) = ident(p.at(2)) else { return };
        let key = self.key_at(id, ids);
        let s = &mut self.mon(key).s;
        s.move_actions += 1;
        s.acted = true;
        self.note_action(key);
        let slot = self.slot(id);
        if self.turn.as_ref().zip(slot).is_none_or(|(t, x)| t.actions[x].acted) {
            return;
        }
        if let Some(a) = self.act(slot, key) {
            a.kind = Act::Cant;
            a.mov = Sym::NONE;
            a.confused = true;
        }
    }

    /// The current action did not reach its target: a tentative rampage does not lock.
    fn action_failed(&mut self) {
        if let Some((_, k)) = self.ctx {
            let m = self.mon(k);
            m.s.rampage = m.s.rampage.filter(|r| !r.tentative);
        }
    }

    fn on_cant(&mut self, p: &Parts, ids: &mut Ids) {
        // |cant|<holder>|ability: Dazzling|<move>|[of] <mover>: the action is the mover's, which had already used the move
        let blocked = of_text(p, 5).filter(|_| p.at(3).starts_with("ability: "));
        let Some(id) = ident(blocked.unwrap_or(p.at(2))) else { return };
        let key = self.key_at(id, ids);
        let mv = ids.mov(p.at(4));
        let s = &mut self.mon(key).s;
        s.move_actions += 1;
        s.acted = true;
        s.stall = Stall::No;
        if blocked.is_some() && mv.some() {
            self.lock_in(key, mv, ids);
        }
        let slot = self.slot(id);
        if self.turn.as_ref().zip(slot).is_none_or(|(t, x)| t.actions[x].acted) {
            return;
        }
        if let Some(a) = self.act(slot, key) {
            a.kind = Act::Cant;
            a.mov = mv;
            self.note_action(key);
        }
    }

    /// A Pokémon acted: effects started on it earlier this turn now know it still acted after them.
    fn note_action(&mut self, key: Key) {
        for m in &mut self.mons {
            if m.key != key {
                if let Some(r) = &mut m.s.rampage {
                    r.tentative = false;
                }
            } else {
                for e in m.s.locks.iter_mut().flatten().filter(|e| e.pending.is_some()) {
                    e.acted_after = true;
                }
            }
        }
    }

    fn on_hp(&mut self, p: &Parts, ids: &mut Ids) {
        let Some(id) = ident(p.at(2)) else { return };
        let key = self.key_at(id, ids);
        self.item_tag(p, 4, ids);
        let Some(h) = hp(p.at(3)) else { return };
        let slot = self.slot(id);
        let m = self.mon(key);
        let max = h.max.or(m.s.hp.map_or(Some(100.0), |x| x.max));
        let share = |x: Hp| x.now / x.max.unwrap_or(0.0);
        let before = m.s.hp.map_or(1.0, share);
        let now = Hp { now: h.now, max };
        m.s.hp = Some(now);
        let (Some((x, _)), Some(t), Some(target)) = (self.ctx, self.turn.as_mut(), slot) else { return };
        if p.cmd() != "-damage" || p.tag(4, "from").is_some() {
            return;
        }
        let pct = ((before - share(now)) * 100.0).min(100.0).max(0.0);
        let d = &mut t.actions[x].damage[target];
        *d = Some(d.map_or(pct, |d| (d + pct).min(100.0)));
    }

    // ---------------------------------------------------------------- items

    /// A [from] item: tag names an item its holder holds.
    fn item_tag(&mut self, p: &Parts, i: usize, ids: &mut Ids) {
        let Some(item) = p.tag(i, "from").and_then(|x| x.strip_prefix("item: ")) else { return };
        let of = of_text(p, i);
        let who = match holder_in(p.cmd(), None, of.is_some()) {
            Holder::Of => of.unwrap_or(""),
            _ => p.at(2),
        };
        if let Some(k) = self.key_of(who, ids) {
            let item = ids.id(item);
            self.mon(k).reveal_item(item);
        }
    }

    fn on_item(&mut self, p: &Parts, ids: &mut Ids) {
        let Some(key) = self.key_of(p.at(2), ids) else { return };
        let id = ids.id(p.at(3));
        let from = from_text(p, 4).unwrap_or("");
        if self.traded.as_ref().is_some_and(|t| t.iter().any(|x| x.0 == p.at(2) && x.1 == id)) {
            return;
        }
        let m = self.mon(key);
        if from.is_empty() || from == "ability: Frisk" || p.tag(4, "identify").is_some() {
            m.set_item(Some(id));
        } else {
            m.change_item(id);
        }
        // (only some of the ways to take an item write its |-enditem|)
        if let Some(v) = of_text(p, 4).filter(|_| steals(from)).and_then(|s| self.key_of(s, ids)).filter(|v| *v != key) {
            self.lose_item(v, id);
        }
    }

    fn on_end_item(&mut self, p: &Parts, ids: &mut Ids) {
        let Some(key) = self.key_of(p.at(2), ids) else { return };
        // (a resist berry's second line comes after it was eaten: Symbiosis may have given another item in between)
        if p.from(2).iter().any(|x| *x == "[weaken]") {
            return;
        }
        let id = ids.id(p.at(3));
        if let Some(t) = self.traded.as_mut().filter(|_| p.tag(4, "from").is_none()) {
            t.retain(|x| x.0 != p.at(2));
            t.push((p.at(2).to_string(), id));
            self.mon(key).change_item(id);
        }
        let m = self.mon(key);
        m.set_item(Some(id));
        m.change_item(Sym::NONE);
    }

    fn on_start(&mut self, p: &Parts, ids: &mut Ids) {
        let Some(key) = self.key_of(p.at(2), ids) else { return };
        self.item_tag(p, 4, ids);
        let id = ids.id(after_move(p.at(3)));
        let k = ids.dex.known;
        let moving = self.ctx.is_some_and(|c| c.1 == key);
        let named = ids.mov(p.at(4));
        let s = &mut self.mon(key).s;
        let lock = |mov, dur, pending| Some(Lock { mov, elapsed: 0.0, dur, acted_after: false, pending });
        if id == k.encore {
            // 3 turns, one more if its target does not act again this turn
            s.locks[ENCORE] = lock(s.last_move, 4.0, Some((3.0, 4.0)));
        } else if id == k.disable {
            // 5 turns, one fewer if its target still acts this turn or is the Pokémon moving now (Cursed Body)
            s.locks[DISABLE] = if moving { lock(named, 4.0, None) } else { lock(named, 5.0, Some((4.0, 5.0))) };
        } else if id == k.taunt {
            // 3 turns, one more if its target was on the field before this turn and does not act again this turn
            let not = if s.active_turns > 0 { 4.0 } else { 3.0 };
            s.locks[TAUNT] = lock(Sym::NONE, not, Some((3.0, not)));
        } else if id == k.confusion && p.tag(4, "fatigue").is_some() {
            s.rampage = None;
        }
    }

    // ---------------------------------------------------------------- what the encoder reads

    pub fn counters(&self, ids: &Ids) -> Vec<Counters> {
        self.mons.iter().filter(|m| m.key.shadow == 0).map(|m| self.counters_of(m, ids)).collect()
    }

    fn counters_of(&self, m: &Mon, ids: &Ids) -> Counters {
        let s = &m.s;
        let left = |i: usize| {
            let e = s.locks[i].as_ref()?;
            // in the middle of a turn, a target on the field since it began that has not acted yet still will
            let will = e.acted_after || (self.turn.is_some() && !s.acted && s.active_turns > 0);
            let dur = e.pending.map_or(e.dur, |(acts, not)| if will { acts } else { not });
            Some((e.mov, (dur - e.elapsed).max(0.0)))
        };
        let k = ids.dex.known;
        let is_choice = |x: Sym| [k.choiceband, k.choicespecs, k.choicescarf].contains(&x);
        // Klutz makes a held choice item do nothing; while the ability is unknown the lock is known only if the species
        // cannot have Klutz (Magic Room keeps a lock)
        let choice = if m.active && s.choice.some() {
            match (m.item(), Self::klutz(m, ids)) {
                (None, _) => None,
                (Some(x), _) if !is_choice(x) => Some(Sym::NONE),
                (_, None) => None,
                (_, Some(klutz)) => Some(if klutz { Sym::NONE } else { s.choice }),
            }
        } else {
            Some(Sym::NONE)
        };
        Counters {
            key: m.key,
            // (mid-turn, Showdown's counter already holds this turn's Protect)
            protect: match s.stall {
                Stall::Pending => STALL_MAX.min(s.protect + 1.0),
                Stall::Failed => 0.0,
                Stall::No => s.protect,
            },
            first_turn: m.active && s.move_actions == 0,
            last_move: s.last_move,
            locks: Locks { choice, encore: left(ENCORE), disable: left(DISABLE), taunt: left(TAUNT).map(|x| x.1),
                rampage: s.rampage.map(|r| (r.mov, r.uses >= 2)) },
        }
    }
}


#[cfg(test)]
mod tests {
    use super::*;
    use crate::ids::Dex;
    use std::sync::Arc;

    fn read(lines: &[&str]) -> (History, Ids) {
        let mut ids = Ids::new(Arc::new(Dex::load().unwrap()));
        let mut h = History::new(0, false);
        for l in lines {
            h.line(l, &Parts::of(l), &mut ids).unwrap();
        }
        (h, ids)
    }

    #[test]
    fn a_turn_is_kept() {
        let (h, mut ids) = read(&["|switch|p1a: Milotic|Milotic, L50|100/100", "|switch|p2a: Garchomp|Garchomp, L50|100/100", "|turn|1",
            "|move|p1a: Milotic|Scald|p2a: Garchomp", "|-damage|p2a: Garchomp|60/100", "|-damage|p2a: Garchomp|50/100|[from] brn", "|", "|upkeep"]);
        let t = h.last[0].unwrap();
        assert_eq!((t.first, t.actions[0].kind, t.actions[0].target), (Some(0), Act::Move, Some(2)));
        assert_eq!(t.actions[0].damage[2], Some(40.0));
        assert_eq!(t.actions[0].mov, ids.id("scald"));
        assert!(h.last[1].is_none());
    }

    #[test]
    fn protect_counts_up_and_a_lock_runs_out() {
        let (h, mut ids) = read(&["|switch|p1a: Milotic|Milotic, L50|100/100", "|turn|1", "|move|p1a: Milotic|Protect|p1a: Milotic",
            "|-singleturn|p1a: Milotic|Protect", "|-start|p1a: Milotic|Encore", "|", "|upkeep", "|turn|2"]);
        let c = h.counters(&ids);
        assert_eq!((c[0].protect, c[0].first_turn), (1.0, false));
        assert_eq!(c[0].locks.encore, Some((ids.id("protect"), 3.0)));
    }
}
