//! The calculator's input rebuilt from what a player is shown: the battle's lines and that player's own requests, and nothing
//! else. engine/src/bot/protocol_state.js, rule for rule; its comments say why each rule is as it is, and this file's order
//! is its order. V2's live bot and its closed-sheet training play on the JavaScript form.
//!
//! The rules in short:
//! - The player's own team is known. The opponent's sheet comes with its |showteam| line (open sheets), or is what the lines
//!   have shown (closed sheets: `closed`), with a mark on each detail that is still hidden (`out::Hidden`).
//! - What Showdown keeps per Pokémon (turns on the field, hits taken, the last move's result, volatiles) is set and cleared
//!   where Showdown does it, from the lines that show it. What ends without a line is counted down at the turn's end.
//! - Illusion is read as shown. When it ends (|replace|), what was shown moves to the Pokémon really there. Of two opponents
//!   under one name, the first keeps a record of its own (`Side::shadow`), and one that fainted is kept (`Side::fallen_as`)
//!   until the lines show which of the two it was.
//! - Moves inside a move (Copycat's, a bounced one, Dancer, Instruct) are read as actions of their own.

mod action;
mod effects;
mod field;
pub mod mon;
pub mod out;
pub mod seen;
mod shown;
mod switch;
mod turn;

use crate::direct::DirectHits;
use crate::ids::{group, unpack, Dex, Ids, Name, Set, Species, Sym, Types};
use crate::request::Request;
use crate::text::{ident, species_of, Parts};
use action::Act;
use mon::{details, health, stats_of, Mon, MonId, Place, Stay, Vol, Vols, Who};
pub use shown::Entered;
use shown::EntryWatch;
use std::sync::Arc;
use vespasian_calc::input;

/// VGC: four of the six are brought.
const BROUGHT: usize = 4;

#[derive(Clone, Copy, Debug)]
struct Condition {
    id: Sym,
    turns: Option<i32>,
    layers: Option<i32>,
    /// its setter may hold what makes it last: its end is a line
    unsure: bool,
}

#[derive(Clone)]
struct Preview {
    gender: &'static str,
    /// shown without its form ('Gourgeist-*')
    form_hidden: bool,
}

#[derive(Clone)]
struct Side {
    own: bool,
    sheet: Vec<Arc<Set>>,
    preview: Vec<Preview>,
    /// by sheet index, in the order they were made
    mons: Vec<(usize, MonId)>,
    active: [Option<usize>; 2],
    /// Future Sight and the like: who used it, and which
    future: [Option<(MonId, Sym)>; 2],
    conditions: Vec<Condition>,
    total_fainted: i32,
    mega_used: bool,
    names: Vec<(Name, usize)>,
    brought: Option<Vec<usize>>,
    shadow: Option<(usize, MonId)>,
    fallen_as: Option<Fallen>,
}

#[derive(Clone, Copy)]
struct Fallen {
    k: usize,
    m: MonId,
    pos: usize,
}

impl Side {
    fn mon(&self, k: usize) -> Option<MonId> {
        self.mons.iter().find(|x| x.0 == k).map(|x| x.1)
    }
    fn set_mon(&mut self, k: usize, m: MonId) {
        match self.mons.iter_mut().find(|x| x.0 == k) {
            Some(x) => x.1 = m,
            None => self.mons.push((k, m)),
        }
    }
    fn set_name(&mut self, name: Name, k: usize) {
        match self.names.iter_mut().find(|x| x.0 == name) {
            Some(x) => x.1 = k,
            None => self.names.push((name, k)),
        }
    }
    /// The Pokémon standing in a slot.
    fn at(&self, pos: usize) -> Option<MonId> {
        match self.shadow {
            Some((p, m)) if p == pos => Some(m),
            _ => self.mon(self.active[pos]?),
        }
    }
    fn condition(&mut self, id: Sym) -> Option<&mut Condition> {
        self.conditions.iter_mut().find(|c| c.id == id)
    }
    fn set_condition(&mut self, c: Condition) {
        match self.condition(c.id) {
            Some(x) => *x = c,
            None => self.conditions.push(c),
        }
    }
    fn end_condition(&mut self, id: Sym) {
        self.conditions.retain(|c| c.id != id);
    }
}

#[derive(Clone, Default)]
struct Field {
    weather: Sym,
    weather_turns: Option<i32>,
    weather_unsure: bool,
    terrain: Sym,
    terrain_turns: Option<i32>,
    terrain_unsure: bool,
    /// Trick Room, Gravity and the like, with their turns
    pseudo: Vec<(Sym, Option<i32>)>,
}

impl Field {
    fn has(&self, id: Sym) -> bool {
        self.pseudo.iter().any(|x| x.0 == id)
    }
    fn set(&mut self, id: Sym, turns: Option<i32>) {
        match self.pseudo.iter_mut().find(|x| x.0 == id) {
            Some(x) => x.1 = turns,
            None => self.pseudo.push((id, turns)),
        }
    }
}

/// A Future Sight that lands, until its damage line.
#[derive(Clone)]
struct Landing {
    source: MonId,
    mv: Sym,
    on: MonId,
}

/// The start of a Pokémon's move action, with the calculator's input as it was then.
pub struct Start {
    pub slot: Place,
    pub k: usize,
    pub view: out::View,
}

#[derive(Clone)]
pub struct Reader {
    pub ids: Ids,
    /// the player
    pub me: usize,
    pub foe: usize,
    pub closed: bool,
    pool: Vec<Mon>,
    sides: [Side; 2],
    field: Field,
    turn: i32,
    started: bool,
    direct: DirectHits,
    /// goes up when what the lines have shown of the opponent's sheet changes
    shown_version: u32,
    /// Neutralizing Gas has been shown this game
    gas_seen: bool,
    watch: EntryWatch,
    /// the Pokémon of a Trick being shown
    trick: Vec<MonId>,
    /// while the lines of a Trick run: who got an item and used it up at once
    traded: Option<Vec<(Who, Sym)>>,
    /// the player's own Counter and Mirror Coat, chosen but not got ready yet
    ready: Vec<(MonId, Sym)>,
    landing: Option<Landing>,
    /// one that a landing hit made faint
    felled: Option<(MonId, mon::Attack)>,
    /// whose berry was eaten on the line before
    eating: Option<Who>,
    cud_chew: Option<Who>,
    /// the player's sheet indices in Showdown's order
    order: Vec<Option<usize>>,
    /// by own field position, the move chosen this turn and where it is aimed
    aimed: [Option<(Sym, Option<Place>)>; 2],
    /// the slot of the Pokémon that Instruct makes move next
    instructed: Option<Place>,
    /// by own field position, the sheet index the player chose to send in there (Illusion shows another)
    expected: [Option<usize>; 2],
    act: Option<Act>,
    /// the actions a bounced move interrupted
    outer: Vec<Act>,
    /// the slots whose move action has run this turn
    acted: [[bool; 2]; 2],
    /// a move action has started this turn (the switches are over)
    move_phase: bool,
    switched_this_turn: bool,
    after_upkeep: bool,
    in_turn: bool,
    /// the slot whose action is being started
    starting: Option<Place>,
    last_cmd: Last,
    /// the texts of this game that the calculator's dictionary does not have
    pub extra: Vec<String>,
    name_codes: Vec<(Name, input::Sym)>,
}

#[derive(Clone, Copy, PartialEq)]
enum Last {
    Move,
    CureStatus,
    Other,
}

impl Reader {
    /// `team`: the player's own team, packed, in sheet order.
    pub fn new(dex: Arc<Dex>, me: usize, team: &str, closed: bool) -> Result<Reader, String> {
        let mut ids = Ids::new(dex);
        let mut sheet = Some(unpack(team, &mut ids)?.into_iter().map(Arc::new).collect());
        let sides = [0, 1].map(|s| Side { own: s == me, sheet: if s == me { sheet.take().unwrap_or_default() } else { Vec::new() },
            preview: Vec::new(), mons: Vec::new(), active: [None; 2], future: [None; 2], conditions: Vec::new(), total_fainted: 0,
            mega_used: false, names: Vec::new(), brought: None, shadow: None, fallen_as: None });
        Ok(Reader { ids, me, foe: 1 - me, closed, pool: Vec::new(), sides, field: Field::default(), turn: 0, started: false,
            direct: DirectHits::default(), shown_version: 0, gas_seen: false, watch: EntryWatch::default(), trick: Vec::new(), traded: None,
            ready: Vec::new(), landing: None, felled: None, eating: None, cud_chew: None, order: Vec::new(), aimed: [None; 2],
            instructed: None, expected: [None; 2], act: None, outer: Vec::new(), acted: Default::default(), move_phase: false,
            switched_this_turn: false, after_upkeep: false, in_turn: false, starting: None, last_cmd: Last::Other, extra: Vec::new(),
            name_codes: Vec::new() })
    }

    // looking things up ---------------------------------------------------------------------------------
    fn who(&mut self, s: &str) -> Option<Who> {
        let id = ident(s)?;
        Some(Who { side: id.side, pos: id.pos, name: self.ids.name(id.name) })
    }

    /// The sheet index of a Pokémon named in a line.
    fn k(&self, id: Who) -> Option<usize> {
        let sd = &self.sides[id.side];
        if let Some(k) = id.pos.and_then(|p| sd.active[p]) {
            if sd.mon(k).is_some_and(|m| self.pool[m].shown_name == id.name) {
                return Some(k);
            }
        }
        sd.names.iter().find(|x| x.0 == id.name).map(|x| x.1)
    }

    fn mon_of(&self, id: Who) -> Option<MonId> {
        if let Some((pos, m)) = self.sides[id.side].shadow {
            if id.pos == Some(pos) && id.name == self.pool[m].shown_name {
                return Some(m);
            }
        }
        self.sides[id.side].mon(self.k(id)?)
    }

    fn named(&mut self, s: &str) -> Option<MonId> {
        let id = self.who(s)?;
        self.mon_of(id)
    }

    fn species(&self, s: Sym) -> Species {
        const NONE: Species = Species { id: Sym::NONE, base: Sym::NONE, types: Types::NONE, stats: [0; 6], abilities: Types::NONE,
            mega: false, cosmetic: false, illusion: false, klutz: false, battle_only: false, calc: Sym::NONE, weighthg: 0 };
        self.ids.dex.species(s).copied().unwrap_or(NONE)
    }

    fn vol(&self, id: Sym) -> Vol {
        Vol { id, turns: self.ids.dex.condition(id).and_then(|c| c.turns), ..Vol::default() }
    }

    fn vol_for(&self, id: Sym, turns: i32) -> Vol {
        Vol { id, turns: Some(turns), ..Vol::default() }
    }

    fn add_vol(&mut self, m: MonId, id: Sym) {
        let v = self.vol(id);
        self.pool[m].vols.set(v);
    }

    /// Everyone standing in a slot, p1's first.
    fn standing(&self) -> impl Iterator<Item = MonId> + '_ {
        (0..2).flat_map(move |s| (0..2).filter_map(move |pos| self.sides[s].at(pos)))
    }

    /// The sheet index a switch-in's details point at (by species, then base species; the player's own by name).
    fn sheet_index(&mut self, side: usize, name: Name, d: &str) -> Option<usize> {
        let id = self.ids.id(species_of(d));
        let sp = self.species(id);
        let sd = &self.sides[side];
        if sd.own {
            if let Some(k) = sd.sheet.iter().position(|s| s.called == name) {
                return Some(k);
            }
        } else if let Some(m) = sd.mons.iter().map(|x| &self.pool[x.1]).find(|m| m.on_field && m.transformed && m.shown_name == name) {
            // Illusion beside a transformed Ditto it copies: Ditto's name with the species Ditto has turned into
            return Some(m.k);
        }
        sd.sheet.iter().position(|s| self.species(s.species).id == sp.id)
            .or_else(|| sd.sheet.iter().position(|s| self.species(s.species).base == sp.base))
    }

    fn new_mon(&mut self, side: usize, k: usize) -> MonId {
        let sd = &self.sides[side];
        let set = &sd.sheet[k];
        let sp = self.species(set.species);
        let own = sd.own;
        let stats = own.then(|| stats_of(set, &sp.stats));
        let hp = stats.map_or(0, |s| s[0]);
        let gender = match sd.preview.get(k).map_or("", |p| p.gender) {
            "" => set.gender,
            g => g,
        };
        let m = Mon { side, k, name: set.name, shown_name: set.called, species: sp.calc, base_species: sp.calc, level: set.level, gender,
            types: sp.types, added_type: Sym::NONE, hp, maxhp: hp, pct: 100, mark: 0, fainted: false, status: Sym::NONE, boosts: [0; 7],
            item: set.item, last_item: Sym::NONE, item_line: false, ate_berry: false, ability: set.ability, base_ability: set.ability,
            moves: set.moves.clone(), base_moves: set.moves.clone(), vols: Vols::default(), active_turns: 0, active_move_actions: 0,
            can_mega: if sd.mega_used { Sym::NONE } else { self.mega_of(set.species, set.item) }, transformed: false,
            weighthg: sp.weighthg, slow_stopped: false, stats_moved: false, protean_used: false, fallen: 0, times_attacked: 0,
            last_turn_result: None, this_turn_result: None, ability_counter: 0, chews_late: false, berry_weaken: false, newly_switched: true,
            hurt_this_turn: false, stats_raised: false, stats_lowered: false, attacked_by: Vec::new(),
            stats: stats.map(|s| [s[1], s[2], s[3], s[4], s[5]]), seen: own, on_field: false, position: None, last_move: Sym::NONE,
            shown_item: None, shown_ability: Some(set.ability).filter(|a| a.some()), shown_moves: Vec::new(), item_known: !self.closed || own,
            lost_item: false, ruled_out: Vec::new(), swapped: false, stay: Stay::default(), before: None };
        let called = m.shown_name;
        self.pool.push(m);
        let id = self.pool.len() - 1;
        self.sides[side].set_mon(k, id);
        self.sides[side].set_name(called, k);
        id
    }

    /// The form a set would Mega Evolve into.
    pub(crate) fn mega_of(&self, species: Sym, item: Sym) -> Sym {
        let species = self.species(species).id;
        self.ids.dex.item(item).and_then(|x| x.megas.iter().find(|m| m.0 == species)).map_or(Sym::NONE, |m| m.1)
    }

    // the player's requests and choices -------------------------------------------------------------------
    /// The player sends the Pokémon at that place of its request to its field position `pos`.
    pub fn sends(&mut self, pos: usize, to: usize, r: &Request) {
        let Some((id, details)) = r.team().get(to).and_then(|p| Some((ident(&p.ident)?, &p.details))) else { return };
        let name = self.ids.name(id.name);
        if let Some(k) = self.sheet_index(self.me, name, details) {
            self.expected[pos] = Some(k);
        }
    }

    /// The player's own chosen move, and where it is aimed.
    pub fn chose(&mut self, pos: usize, mv: Sym, target: Option<Place>) {
        self.aimed[pos] = Some((mv, target));
        if let Some(m) = self.sides[self.me].at(pos).filter(|_| self.ids.dex.is(mv, group::COUNTERS)) {
            self.ready.push((m, mv));
        }
    }

    pub fn request(&mut self, r: &Request) {
        self.end_action(); // a request comes after the action that asked for it
        if self.after_upkeep {
            self.check_fainted();
        }
        let me = self.me;
        let mut listed = Vec::with_capacity(6);
        for p in r.team() {
            let name = ident(&p.ident).map_or("", |id| id.name);
            let name = self.ids.name(name);
            let k = self.sheet_index(me, name, &p.details);
            listed.push(k);
            if let Some(k) = k.filter(|k| self.sides[me].mon(*k).is_none()) {
                self.new_mon(me, k);
            }
        }
        // the request names the Pokémon really in each slot: an Illusion user the lines showed as another is put right
        let slots = r.active.as_ref().map(Vec::len).or(r.force_switch.as_ref().map(Vec::len)).unwrap_or(0);
        for pos in 0..slots.min(listed.len()).min(2) {
            let (Some(real), Some(shown)) = (listed[pos], self.sides[me].active[pos]) else { continue };
            if real == shown {
                continue;
            }
            let (Some(s), Some(m)) = (self.sides[me].mon(shown), self.sides[me].mon(real)) else { continue };
            if !self.pool[s].on_field || self.pool[m].fainted {
                continue;
            }
            self.move_shown(s, m, Some(pos));
            self.sides[me].active[pos] = Some(real);
        }
        for (i, p) in r.team().iter().enumerate() {
            let Some(m) = listed[i].and_then(|k| self.sides[me].mon(k)) else { continue };
            let [item, ability, base_ability] = [&p.item, &p.ability, &p.base_ability].map(|x| self.ids.id(x));
            let moves = p.moves.iter().map(|x| self.ids.id(x)).collect();
            let m = &mut self.pool[m];
            if let Some(c) = health(&p.condition) {
                m.fainted = c.fainted;
                m.hp = c.hp;
                if !c.fainted {
                    m.maxhp = c.max;
                }
            }
            (m.item, m.ability, m.base_ability, m.moves) = (item, ability, base_ability, moves);
            if !m.stats_moved {
                m.stats = p.stats.map(|s| [s.atk, s.def, s.spa, s.spd, s.spe].map(|x| x.unwrap_or(0.0) as i32));
            }
            // a rampage that ended without its confusion being shown: the request offers the other moves again
            if r.active.as_ref().and_then(|a| a.get(i)?.as_ref()).is_some_and(|a| a.moves.len() > 1) {
                m.vols.delete(self.ids.dex.known.lockedmove);
            }
        }
        if !r.team_preview && self.sides[me].brought.is_none() && self.started {
            self.sides[me].brought = Some(listed.iter().copied().flatten().collect());
        }
        self.order = listed;
    }

    /// The shown state of `prev` (an Illusion's disguise) moves to `m`, the Pokémon really there.
    fn move_shown(&mut self, prev: MonId, m: MonId, pos: Option<usize>) {
        let side = self.pool[prev].side;
        let own = self.sides[side].own;
        let p = self.pool[prev].clone();
        {
            let m = &mut self.pool[m];
            (m.hp, m.pct, m.mark, m.fainted, m.status, m.boosts) = (p.hp, p.pct, p.mark, p.fainted, p.status, p.boosts);
            m.vols = p.vols.clone();
            (m.active_turns, m.active_move_actions, m.times_attacked) = (p.active_turns, p.active_move_actions, p.times_attacked);
            m.attacked_by = p.attacked_by.clone();
            (m.newly_switched, m.hurt_this_turn, m.stats_raised, m.stats_lowered) = (p.newly_switched, p.hurt_this_turn, p.stats_raised, p.stats_lowered);
            (m.this_turn_result, m.last_turn_result) = (p.this_turn_result, p.last_turn_result);
            // item changes shown in this stay happened to the Pokémon really there
            if p.item_line {
                (m.item, m.last_item, m.ate_berry, m.item_line) = (p.item, p.last_item, p.ate_berry, p.item_line);
            }
        }
        if self.closed && !own {
            self.move_reveals(&p, m);
        }
        if own && self.pool[m].maxhp == 0 {
            self.pool[m].maxhp = p.maxhp;
        }
        let old = &mut self.pool[prev];
        if let Some(b) = old.before.take() {
            old.restore(&b);
            old.before = Some(b);
        }
        old.on_field = false;
        old.position = None;
        let new = &mut self.pool[m];
        new.on_field = true;
        new.position = pos;
        new.seen = true;
        if own {
            new.shown_name = p.shown_name; // still shown as the other until its Illusion ends
        }
        let k = new.k;
        for (_, x) in self.sides.iter().flat_map(|s| &s.mons) {
            let x = &mut self.pool[*x];
            for a in x.attacked_by.iter_mut().filter(|a| a.source == prev) {
                a.source = m;
            }
            for v in x.vols.0.iter_mut().filter(|v| v.by == Some(prev)) {
                v.by = Some(m);
            }
        }
        for a in self.act.iter_mut().chain(&mut self.outer) {
            a.moved(prev, m, side, k);
        }
    }

    // lines -----------------------------------------------------------------------------------------------
    pub fn turn_not_begun(&mut self) {
        self.in_turn = false;
    }

    /// Reads one line up to where a move action would start, and says so.
    pub fn before(&mut self, p: &Parts) -> Option<Start> {
        self.direct.line(p);
        let cmd = p.cmd();
        if cmd == "switch" && self.act.is_some() {
            self.end_action(); // a switch is its own action (a drag is part of a move)
        }
        if cmd != "turn" {
            if self.turn > 0 {
                self.in_turn = true;
            }
            for (m, mv) in std::mem::take(&mut self.ready) {
                if self.pool[m].on_field {
                    let v = self.vol_for(mv, 1);
                    self.pool[m].vols.set(v);
                }
            }
        }
        self.action_start(cmd, p)
    }

    /// Reads the line itself.
    pub fn line(&mut self, line: &str, p: &Parts) -> Result<(), String> {
        let cmd = p.cmd();
        if self.act.is_some() {
            self.note(cmd, p);
        }
        if self.closed {
            self.show(cmd, p);
        }
        match cmd {
            "" => self.end_action(),
            "poke" => self.poke(p),
            "showteam" => self.showteam(line)?,
            "start" => self.start(),
            "turn" => self.next_turn(p),
            "upkeep" => self.upkeep(),
            "switch" | "drag" => self.switch_in(p),
            "replace" => self.replace(p),
            "swap" => self.swap(p),
            "detailschange" => self.details_change(p),
            "faint" => self.faint(p),
            "move" => self.moved(p),
            "cant" => self.cant(p),
            _ => {
                if let Some(cmd) = cmd.strip_prefix('-') {
                    self.effect(cmd, p);
                }
            }
        }
        if self.closed {
            self.watch_entries(cmd, p);
        }
        if cmd != "-activate" {
            self.cud_chew = None;
        }
        if !matches!(cmd, "-activate" | "-item" | "-enditem") {
            self.trick.clear();
        }
        if !matches!(cmd, "-end" | "-crit" | "-supereffective" | "-resisted" | "-enditem" | "-activate" | "-damage") {
            self.landing = None;
        }
        self.last_cmd = match cmd {
            "move" => Last::Move,
            "-curestatus" => Last::CureStatus,
            _ => Last::Other,
        };
        self.eating = if cmd == "-enditem" && p.from(0).contains(&"[eat]") { self.who(p.at(2)) } else { None };
        if !matches!(cmd, "-activate" | "-item" | "-enditem" | "-clearnegativeboost" | "-boost") {
            self.traded = None;
        }
        Ok(())
    }

    // team preview ------------------------------------------------------------------------------------------
    fn poke(&mut self, p: &Parts) {
        let Some(side) = side_of(p.at(2)) else { return };
        let (text, level, gender) = details(p.at(3));
        let form_hidden = text.ends_with("-*");
        let shown = text.strip_suffix("-*").unwrap_or(text);
        let species = self.ids.id(shown);
        self.sides[side].preview.push(Preview { gender, form_hidden });
        if self.closed && side == self.foe {
            // (Illusion is the only ability of the Pokémon that have it: the species shows it)
            let sp = self.species(species);
            let only = sp.illusion && sp.abilities.list().len() == 1;
            let set = Set { name: self.ids.name(""), called: self.ids.name(shown), species, item: Sym::NONE,
                ability: if only { self.ids.dex.known.illusion } else { Sym::NONE }, moves: Vec::new(), level, gender, spread: out::no_spread() };
            self.sides[side].sheet.push(Arc::new(set));
            self.shown_version += 1;
        }
    }

    fn showteam(&mut self, line: &str) -> Result<(), String> {
        if self.closed {
            return Ok(());
        }
        let (side, sheet) = crate::ids::sheet(line, &mut self.ids)?;
        if side == self.foe {
            self.sides[side].sheet = sheet.into_iter().map(Arc::new).collect();
        }
        Ok(())
    }

    fn start(&mut self) {
        self.started = true;
        // Showdown drops the Pokémon left behind from the battle; the player's four come with the request
        let own = &mut self.sides[self.me];
        own.mons.clear();
        own.names.clear();
    }

    /// The opponent's sheet as team preview showed it, as a |showteam| line for the observer (closed sheets).
    pub fn preview_sheets(&self, team: &str) -> [String; 2] {
        let foe: Vec<String> = self.sides[self.foe].sheet.iter()
            .map(|s| format!("{}||| ||||{}|||{}|", self.ids.name_text(s.called), s.gender, s.level)).collect();
        let mut out = [String::new(), String::new()];
        out[self.me] = format!("|showteam|p{}|{team}", self.me + 1);
        out[self.foe] = format!("|showteam|p{}|{}", self.foe + 1, foe.join("]"));
        out
    }
}

/// 'p1...' -> 0, 'p2...' -> 1
fn side_of(s: &str) -> Option<usize> {
    match s.as_bytes() {
        [b'p', b'1', ..] => Some(0),
        [b'p', b'2', ..] => Some(1),
        _ => None,
    }
}
