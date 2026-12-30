//! Closed sheets: what the lines have named of the opponent's items, abilities, and moves. A detail is hidden (None) until a line
//! names it; an item shown to be none is Some(Sym::NONE).
//!
//! Also the abilities that always show themselves when their Pokémon comes in: one that came in without that line does not have
//! them (engine/src/belief/announced.js; proved there by scripted switch-ins).

use super::mon::{own_move, Mon, MonId, Stay};
use super::Reader;
use crate::ids::{group, Sym};
use crate::revealed::{effect_of, holder_in, Holder, Kind};
use crate::text::{after_move, Parts};

/// What must hold for an ability's line to be certain.
#[derive(Clone, Copy)]
enum When {
    Always,
    /// one of the player's Pokémon stands on the field
    Foe,
    /// one of them holds an item
    Item,
    /// that weather is not up already
    Weather(&'static str),
    Terrain(&'static str),
}

const ANNOUNCED: [(&str, When); 15] = [
    ("cloudnine", When::Always), ("moldbreaker", When::Always), ("pressure", When::Always), ("supersweetsyrup", When::Always),
    ("unnerve", When::Always), ("intimidate", When::Foe), ("download", When::Foe), ("frisk", When::Item),
    ("drizzle", When::Weather("raindance")), ("drought", When::Weather("sunnyday")), ("sandstream", When::Weather("sandstorm")),
    ("snowwarning", When::Weather("snowscape")), ("electricsurge", When::Terrain("electricterrain")),
    ("grassysurge", When::Terrain("grassyterrain")), ("psychicsurge", When::Terrain("psychicterrain")),
];

/// An opponent's Pokémon whose entry lines are being read.
#[derive(Clone)]
struct Entry {
    m: MonId,
    foes: Vec<MonId>,
    /// those up meanwhile
    weathers: Vec<Sym>,
    terrains: Vec<Sym>,
}

#[derive(Clone, Default)]
pub(super) struct EntryWatch {
    entries: Vec<Entry>,
}

/// What the lines have shown of a sheet entry.
#[derive(Clone, Debug, PartialEq)]
pub struct Entered {
    pub species: Sym,
    pub item: Option<Sym>,
    pub ability: Option<Sym>,
    pub moves: Vec<Sym>,
    pub ruled_out: Vec<Sym>,
}

impl Reader {
    /// What the lines have shown of the opponent's sheet entry `k`.
    pub fn shown(&self, k: usize) -> Entered {
        let sd = &self.sides[self.foe];
        let species = sd.sheet[k].species;
        match sd.mon(k).map(|m| &self.pool[m]) {
            None => Entered { species, item: None, ability: Some(sd.sheet[k].ability).filter(|a| a.some()), moves: Vec::new(), ruled_out: Vec::new() },
            Some(m) => Entered { species, item: m.shown_item, ability: m.shown_ability, moves: m.shown_moves.clone(), ruled_out: m.ruled_out.clone() },
        }
    }

    /// The item and ability the opponent's entry `k` is known to have now.
    pub fn now(&self, k: usize) -> (Option<Sym>, Option<Sym>) {
        let sd = &self.sides[self.foe];
        let m = sd.mon(k).map(|m| &self.pool[m]);
        let sheet = Some(sd.sheet[k].ability).filter(|a| a.some());
        (m.filter(|m| m.item_known).map(|m| m.item), m.map(|m| m.ability).filter(|a| a.some()).or(sheet))
    }

    /// Goes up when what `shown` gives may have changed.
    pub fn shown_version(&self) -> u32 {
        self.shown_version
    }

    /// The species on the opponent's sheet.
    pub fn sheet(&self) -> impl Iterator<Item = Sym> + '_ {
        self.sides[self.foe].sheet.iter().map(|s| s.species)
    }

    /// Entry `k`'s Pokémon is `m` from here on (of two under one name).
    pub(super) fn stands(&mut self, side: usize, k: usize, m: MonId) {
        self.sides[side].set_mon(k, m);
        self.shown_version += 1;
    }

    /// Illusion's end: what the stay has shown is the real one's.
    pub(super) fn move_reveals(&mut self, prev: &Mon, m: MonId) {
        let m = &mut self.pool[m];
        let st = &prev.stay;
        m.shown_item = m.shown_item.or(st.item);
        if prev.item_line || (!m.item_known && st.item.is_some()) {
            (m.item, m.item_known) = (prev.item, prev.item_known);
        }
        m.lost_item = prev.lost_item;
        if let Some(a) = st.ability.filter(|a| !m.ability.some() && a.some()) {
            (m.ability, m.base_ability, m.shown_ability) = (a, a, Some(a));
        }
        for mv in &st.moves {
            if !m.shown_moves.contains(mv) && m.shown_moves.len() < 4 {
                m.shown_moves.push(*mv);
            }
        }
        m.stay = Stay { item: st.item, ability: st.ability, moves: st.moves.clone() };
        self.shown_version += 1;
    }

    fn show_item(&mut self, m: Option<MonId>, item: Sym) {
        let Some(m) = m.map(|m| &mut self.pool[m]).filter(|m| !m.item_known) else { return };
        (m.item_known, m.item) = (true, item);
        m.shown_item = m.shown_item.or(Some(item));
        m.stay.item = Some(item);
        self.shown_version += 1;
    }

    /// The item it came with is named after it has left its hands.
    fn show_sheet_item(&mut self, m: Option<MonId>, item: Sym) {
        let Some(m) = m.map(|m| &mut self.pool[m]).filter(|m| m.shown_item.is_none()) else { return };
        m.shown_item = Some(item);
        m.stay.item = Some(item);
        self.shown_version += 1;
    }

    fn show_ability(&mut self, m: Option<MonId>, ability: Sym) {
        let Some(m) = m.map(|m| &mut self.pool[m]).filter(|m| !m.ability.some()) else { return };
        m.ability = ability;
        self.shown_version += 1;
        if m.swapped {
            return; // not the one it came with
        }
        if !m.base_ability.some() {
            m.base_ability = ability;
        }
        m.shown_ability = m.shown_ability.or(Some(ability));
        m.stay.ability = Some(ability);
    }

    fn show_move(&mut self, m: Option<MonId>, mv: Sym) {
        let Some(m) = m.map(|m| &mut self.pool[m]) else { return };
        if m.transformed || !mv.some() || self.ids.dex.is(mv, group::NOT_A_SHEET_MOVE) || m.shown_moves.contains(&mv) || m.shown_moves.len() >= 4 {
            return;
        }
        m.shown_moves.push(mv);
        m.stay.moves.push(mv);
        self.shown_version += 1;
    }

    /// The opponent's Pokémon a line names (None: an own one, or nobody).
    fn foe_mon(&mut self, ident: &str) -> Option<MonId> {
        let id = self.who(ident).filter(|w| w.side == self.foe)?;
        self.mon_of(id)
    }

    /// A berry's effect inside Bug Bite, Pluck or Fling: the one it works on ate another's.
    fn fed(&mut self, item: Sym) -> bool {
        let feeds = self.act.as_ref().and_then(|a| a.mv).is_some_and(|mv| self.ids.dex.is(mv, group::FEEDS));
        feeds && self.ids.dex.item(item).is_some_and(|x| x.berry)
    }

    /// What a line names of the opponent's hidden details, read before the line changes the state.
    pub(super) fn show(&mut self, cmd: &str, p: &Parts) {
        let known = self.ids.dex.known;
        let (tag, of_tag) = (p.tag(3, "from"), p.tag(3, "of"));
        let from = tag.and_then(effect_of).map(|(kind, name)| (kind, name, self.ids.id(name)));
        let m = self.foe_mon(p.at(2));
        let of = of_tag.and_then(|x| self.foe_mon(x));
        if from.is_some_and(|f| f.0 == Kind::Ability && f.2 == known.neutralizinggas) {
            self.gas_seen = true;
        }
        match cmd {
            "move" => {
                let own = own_move(p) || tag.is_some_and(|x| {
                    let source = self.ids.id(x.strip_prefix("move:").unwrap_or(x));
                    self.ids.dex.is(source, group::OWN_MOVE_SOURCES)
                });
                if own {
                    let mv = self.ids.id(p.at(3));
                    self.show_move(m, mv);
                }
                return;
            }
            "cant" => {
                // a Pokémon whose ability stops another's move is the one named; the move is the '[of]' one's
                match effect_of(p.at(3)) {
                    Some((Kind::Ability, name)) => {
                        let a = self.ids.id(name);
                        self.show_ability(m, a);
                    }
                    _ if !p.at(4).is_empty() && !p.at(4).starts_with('[') => {
                        let mv = self.ids.id(p.at(4));
                        self.show_move(m, mv);
                    }
                    _ => {}
                }
                return;
            }
            "-item" | "-enditem" => {
                self.show_item_line(cmd, p, tag.unwrap_or(""), m, of);
                if cmd == "-enditem" {
                    return;
                }
            }
            "-mega" => {
                let stone = self.ids.id(p.at(4));
                self.show_item(m, stone);
            }
            "-ability" => {
                let a = self.ids.id(p.at(3));
                self.gas_seen |= a == known.neutralizinggas;
                match from {
                    None => self.show_ability(m, a),
                    Some((Kind::Ability, _, own)) => {
                        // Trace, Receiver: its own ability, and whose it copies
                        self.show_ability(m, own);
                        self.show_ability(of, a);
                    }
                    _ => {}
                }
                return;
            }
            "-activate" | "-block" | "-start" | "-end" => self.show_effect(cmd, p, m, of, of_tag),
            _ => {}
        }
        let Some((kind, name, id)) = from.filter(|f| f.0 != Kind::Move) else { return };
        let ability = kind == Kind::Ability;
        let owner = match holder_in(cmd, ability.then_some(name), of_tag.is_some_and(|x| !x.is_empty())) {
            Holder::Of => of,
            Holder::Subject => m,
            Holder::Nobody => None,
        };
        if ability {
            self.show_ability(owner, id);
        } else if !self.fed(id) {
            self.show_item(owner, id);
        }
    }

    fn show_effect(&mut self, cmd: &str, p: &Parts, m: Option<MonId>, of: Option<MonId>, of_tag: Option<&str>) {
        let known = self.ids.dex.known;
        let named = self.ids.id(p.at(4));
        match effect_of(p.at(3)) {
            Some((Kind::Item, name)) => {
                let item = self.ids.id(name);
                if !self.fed(item) {
                    self.show_item(m, item);
                }
            }
            Some((Kind::Ability, name)) => {
                let a = self.ids.id(name);
                // a veil's line names the Pokémon it guards; the one with the ability is the '[of]' one
                let veil = cmd == "-block" && of_tag.is_some_and(|x| !x.is_empty());
                self.show_ability(if veil { of } else { m }, a);
                if a == known.symbiosis {
                    self.show_item(m, named);
                }
                if a == known.forewarn {
                    self.show_move(of, named);
                }
            }
            _ => {}
        }
        if cmd != "-activate" {
            return;
        }
        if matches!(p.at(3), "move: Trick" | "move: Switcheroo") {
            let both = [Some(p.at(2)), of_tag].map(|x| x.and_then(|x| self.named(x)));
            self.trick = both.into_iter().flatten().collect();
        }
        if after_move(p.at(3)) == "Skill Swap" && !p.at(4).is_empty() && !p.at(4).starts_with('[') {
            let now = self.ids.id(p.at(5)); // the line names what each has now
            self.show_ability(m, now);
            self.show_ability(of, named);
        }
    }

    fn show_item_line(&mut self, cmd: &str, p: &Parts, from: &str, m: Option<MonId>, of: Option<MonId>) {
        let item = self.ids.id(p.at(3));
        let who = self.who(p.at(2));
        if cmd == "-enditem" && who.is_some() && self.cud_chew == who {
            return; // not an item it holds
        }
        if matches!(from, "move: Trick" | "move: Switcheroo") && !self.trick.is_empty() {
            let me = who.and_then(|w| self.mon_of(w));
            let giver = self.trick.iter().copied().find(|x| Some(*x) != me).filter(|x| self.pool[*x].side == self.foe);
            if cmd == "-item" {
                self.show_sheet_item(giver, item); // what it received is what the other came with
            } else {
                self.show_item(m, item);
                self.show_sheet_item(giver, Sym::NONE); // it received nothing
            }
            return;
        }
        match from {
            "move: Thief" | "move: Covet" | "ability: Magician" | "ability: Pickpocket" if cmd == "-item" => {
                self.show_item(of, item);
                self.show_item(m, Sym::NONE); // only a Pokémon without an item takes one
            }
            "move: Recycle" | "move: Bestow" | "ability: Harvest" | "ability: Pickup" if cmd == "-item" => {
                self.show_item(m, Sym::NONE);
                if from == "move: Bestow" {
                    self.show_item(of, item);
                }
            }
            _ => self.show_item(m, item),
        }
    }

    // abilities that did not show themselves -----------------------------------------------------------------------
    /// The player's own Pokémon standing on the field.
    fn own_standing(&self) -> Vec<MonId> {
        (0..2).filter_map(|pos| self.sides[self.me].at(pos)).filter(|m| self.pool[*m].on_field && !self.pool[*m].fainted).collect()
    }

    /// Follows the opponent's switch-ins, after the state has read the line. When the lines of an entry are over, the abilities
    /// that would have shown themselves are ruled out.
    pub(super) fn watch_entries(&mut self, cmd: &str, p: &Parts) {
        match cmd {
            "move" | "cant" | "upkeep" | "turn" | "win" | "tie" => self.close_entries(),
            "switch" | "drag" => {
                if let Some(m) = self.foe_mon(p.at(2)) {
                    let entry = Entry { m, foes: self.own_standing(), weathers: vec![self.field.weather], terrains: vec![self.field.terrain] };
                    self.watch.entries.push(entry);
                }
            }
            "-weather" => self.watch.entries.iter_mut().for_each(|e| e.weathers.push(self.field.weather)),
            "-fieldstart" => self.watch.entries.iter_mut().for_each(|e| e.terrains.push(self.field.terrain)),
            _ => {}
        }
    }

    fn close_entries(&mut self) {
        let entries = std::mem::take(&mut self.watch.entries);
        let foe = &self.sides[self.foe];
        // nothing is ruled out while the opponent may have an Illusion user (the one shown is then perhaps not the one there), or
        // after Neutralizing Gas has been shown
        if entries.is_empty() || self.gas_seen || foe.sheet.iter().enumerate()
            .any(|(k, set)| self.species(set.species).illusion && !foe.mon(k).is_some_and(|m| self.pool[m].fainted)) {
            return;
        }
        let together = self.turn == 0 || self.after_upkeep; // sent in at the same time as the player's own
        let now = self.own_standing();
        for e in entries {
            let mon = &self.pool[e.m];
            if mon.fainted || !mon.on_field || mon.ability.some() {
                continue;
            }
            let mut foes = now.iter().filter(|m| together || e.foes.contains(m)).peekable();
            let foe = foes.peek().is_some();
            let item = foes.any(|m| self.pool[*m].item.some());
            let mut more = false;
            for (id, when) in ANNOUNCED {
                let certain = match when {
                    When::Always => true,
                    When::Foe => foe,
                    When::Item => item,
                    When::Weather(w) => !e.weathers.contains(&self.ids.id(w)),
                    When::Terrain(t) => !e.terrains.contains(&self.ids.id(t)),
                };
                let id = self.ids.id(id);
                let out = &mut self.pool[e.m].ruled_out;
                if certain && !out.contains(&id) {
                    out.push(id);
                    more = true;
                }
            }
            self.shown_version += more as u32;
        }
    }
}
