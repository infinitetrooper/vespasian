//! What the game has shown of every sheet entry of both sides: engine/src/obs4/revealed.js, rule for rule (its comments say
//! what counts as shown and why). Reads a line after the tracker has.

use crate::ids::{Ids, Name, Sym};
use crate::text::{ident, number, species_of, tag_text, Parts};
use crate::tracker::{MonId, Tracker};

#[derive(Clone, Default, Debug)]
pub struct Shown {
    pub item: bool,
    pub ability: bool,
    pub moves: Vec<Sym>,
}

fn add(list: &mut Vec<Sym>, id: Sym) {
    if !list.contains(&id) {
        list.push(id);
    }
}

/// What was shown in one stay on the field, and what the record of its name held before.
#[derive(Clone)]
struct Stay {
    k: usize,
    before: Shown,
    here: Shown,
}

#[derive(Clone, Copy, PartialEq)]
pub(crate) enum Kind {
    Item,
    Ability,
    Move,
}

/// 'item: Leftovers', 'ability: X', 'move: X'
pub(crate) fn effect_of(s: &str) -> Option<(Kind, &str)> {
    let s = s.trim();
    let s = s.strip_prefix("[from]").map_or(s, str::trim_start);
    let (kind, name) = s.split_once(':')?;
    let kind = match kind {
        "item" => Kind::Item,
        "ability" => Kind::Ability,
        "move" => Kind::Move,
        _ => return None,
    };
    let name = name.trim();
    (!name.is_empty()).then_some((kind, name))
}

pub enum Holder {
    Of,
    Subject,
    Nobody,
}

/// Whose item or ability a '[from] item: X' / '[from] ability: X' line shows (revealed.js holderIn).
pub fn holder_in(cmd: &str, ability: Option<&str>, has_of: bool) -> Holder {
    match ability {
        _ if !has_of => Holder::Subject,
        Some("Pickpocket" | "Magician") => if cmd == "-item" { Holder::Subject } else { Holder::Nobody },
        Some("Hospitality") => Holder::Of,
        _ if cmd == "-heal" => Holder::Subject,
        _ => Holder::Of,
    }
}

#[derive(Clone)]
pub struct Revealed {
    closed: bool,
    /// by side and sheet index
    shown: [Vec<Shown>; 2],
    /// by side and field position
    stays: [[Option<Stay>; 2]; 2],
    /// inside a move that can feed another's berry to a Pokémon
    feeding: bool,
    /// the stays that ended with that name shown fainting
    fell: Vec<(usize, Name, Stay)>,
}

impl Revealed {
    pub fn new(closed: bool) -> Revealed {
        Revealed { closed, shown: Default::default(), stays: Default::default(), feeding: false, fell: Vec::new() }
    }

    pub fn entry(&mut self, side: usize, k: usize) -> &mut Shown {
        let list = &mut self.shown[side];
        if list.len() <= k {
            list.resize_with(k + 1, Shown::default);
        }
        &mut list[k]
    }

    /// The side, sheet index and record of the Pokémon an ident names.
    fn entry_of(&self, s: &str, t: &Tracker, ids: &mut Ids) -> Option<(usize, usize, MonId)> {
        let id = ident(s)?;
        let m = t.sides[id.side].named(ids.name(id.name))?;
        Some((id.side, t.pool[m].sheet?, m))
    }

    fn on_sheet(t: &Tracker, side: usize, k: usize, mv: Sym) -> bool {
        t.sides[side].sheet.get(k).is_some_and(|s| s.moves.contains(&mv))
    }

    fn stay(&mut self, s: &str) -> Option<&mut Stay> {
        let id = ident(s)?;
        self.stays[id.side][id.pos?].as_mut()
    }

    /// Follows the stays on the field: for every line, before what it reveals.
    fn follow(&mut self, cmd: &str, args: &[&str], t: &Tracker, ids: &mut Ids) {
        let Some(id) = args.first().and_then(|s| ident(s)) else { return };
        let (side, name) = (id.side, ids.name(id.name));
        let is = |x: &(usize, Name, Stay)| x.0 == side && x.1 == name;
        let Some(pos) = id.pos else {
            if cmd == "-heal" {
                self.fell.retain(|x| !is(x)); // Revival Blessing
            }
            return;
        };
        match cmd {
            "faint" => {
                if let Some(st) = self.stays[side][pos].take() {
                    self.fell.retain(|x| !is(x));
                    self.fell.push((side, name, st));
                }
            }
            "swap" => {
                if args.get(1).map_or(f64::NAN, |x| number(x)) != pos as f64 {
                    self.stays[side].swap(0, 1);
                }
            }
            "replace" => {
                let Some(st) = self.stays[side][pos].clone() else { return };
                self.undo(side, &st, pos, t);
                if let Some((s, k, _)) = self.entry_of(args[0], t, ids) {
                    self.add_stay(s, k, &st.here, t);
                }
            }
            "switch" | "drag" => {
                if let Some(i) = self.fell.iter().position(is) {
                    let st = self.fell.remove(i).2;
                    self.undo(side, &st, pos, t);
                }
                self.stays[side][pos] = self.entry_of(args[0], t, ids)
                    .map(|(s, k, _)| Stay { k, before: self.entry(s, k).clone(), here: Shown::default() });
            }
            _ => {}
        }
    }

    fn add_stay(&mut self, side: usize, k: usize, st: &Shown, t: &Tracker) {
        let e = self.entry(side, k);
        e.item |= st.item;
        e.ability |= st.ability;
        for mv in &st.moves {
            if Self::on_sheet(t, side, k, *mv) {
                add(&mut e.moves, *mv);
            }
        }
    }

    /// Takes a stay's reveals out of its name's record (kept: what a second Pokémon of that name has revealed).
    fn undo(&mut self, side: usize, st: &Stay, pos: usize, t: &Tracker) {
        *self.entry(side, st.k) = st.before.clone();
        if let Some(o) = self.stays[side][1 - pos].clone().filter(|o| o.k == st.k) {
            self.add_stay(side, st.k, &o.here, t);
        }
    }

    fn reveal_move(&mut self, s: &str, name: &str, t: &Tracker, ids: &mut Ids) {
        let Some((side, k, _)) = self.entry_of(s, t, ids) else { return };
        let id = ids.id(name);
        if let Some(st) = self.stay(s) {
            add(&mut st.here.moves, id);
        }
        if Self::on_sheet(t, side, k, id) {
            add(&mut self.entry(side, k).moves, id);
        }
    }

    fn reveal(&mut self, s: &str, kind: Kind, name: &str, t: &mut Tracker, ids: &mut Ids) {
        let x = self.entry_of(s, t, ids);
        if let Some(st) = self.stay(s) {
            if kind == Kind::Item { st.here.item = true } else { st.here.ability = true }
        }
        let Some((side, k, m)) = x else { return };
        // an item named that is not this Pokémon's (an Illusion user's own) does not show this Pokémon's item. Closed
        // sheets: the player sees that item on it, so it is shown until |replace|
        if kind == Kind::Item && !name.is_empty() {
            let id = ids.id(name);
            if t.pool[m].item.is_some_and(|x| x.some() && x != id) {
                if !self.closed {
                    return;
                }
                t.pool[m].item = Some(ids.dex.item_id(id));
                t.pool[m].item_line = true;
            }
        }
        let e = self.entry(side, k);
        if kind == Kind::Item { e.item = true } else { e.ability = true }
    }

    /// An item's effect that names no item of its subject's: a berry another Pokémon held.
    fn fed(&self, name: &str, ids: &mut Ids) -> bool {
        self.feeding && {
            let id = ids.id(name);
            ids.dex.item(id).is_some_and(|x| x.berry)
        }
    }

    pub fn line(&mut self, p: &Parts, t: &mut Tracker, ids: &mut Ids) {
        let cmd = p.cmd();
        // the parts that are no '[from]' or '[of]' tag, and those tags
        let mut args = [""; 4];
        let mut n = 0;
        let (mut from, mut of) = (None, None);
        for x in p.from(2) {
            if let Some(v) = tag_text(x, "from") {
                from = Some(v.trim_start());
            } else if let Some(v) = tag_text(x, "of") {
                of = Some(v.trim_start());
            } else if n < args.len() {
                args[n] = x;
                n += 1;
            }
        }
        let subject = args[0];
        let source = from.and_then(effect_of);
        if matches!(cmd, "" | "switch" | "cant" | "upkeep" | "turn") {
            self.feeding = false;
        }
        self.follow(cmd, &args[..n], t, ids);
        match cmd {
            "move" => {
                let k = ids.dex.known;
                let mv = ids.id(args[1]);
                self.feeding = [k.bugbite, k.pluck, k.fling].contains(&mv);
                let own = from.is_none_or(|x| {
                    let src = ids.id(x.strip_prefix("move:").unwrap_or(x));
                    [k.lockedmove, k.sleeptalk, k.instruct].contains(&src) || (src == k.round && mv == k.round)
                });
                if own {
                    self.reveal_move(subject, args[1], t, ids);
                }
                return; // a move line's [from] is never an item or ability of the user's own
            }
            "cant" => {
                if !args[2].is_empty() {
                    self.reveal_move(subject, args[2], t, ids);
                }
            }
            "-item" | "-enditem" => self.reveal(subject, Kind::Item, "", t, ids),
            "-mega" => {
                self.reveal(subject, Kind::Item, "", t, ids);
                self.reveal(subject, Kind::Ability, "", t, ids);
            }
            "detailschange" => {
                let species = ids.id(species_of(args[1]));
                if ids.dex.species(species).is_some_and(|s| s.mega) {
                    self.reveal(subject, Kind::Ability, "", t, ids);
                }
            }
            "-ability" => {
                match source {
                    Some((Kind::Ability, name)) if ids.id(name) == ids.dex.known.trace => {
                        // the subject holds Trace (and now shows the traced ability)
                        self.reveal(subject, Kind::Ability, "", t, ids);
                        if let Some(x) = of.filter(|x| !x.is_empty()) {
                            self.reveal(x, Kind::Ability, "", t, ids);
                        }
                    }
                    Some((Kind::Move, _)) => {} // an ability given by a move (Skill Swap, Role Play, ...)
                    _ => self.reveal(subject, Kind::Ability, "", t, ids),
                }
                return;
            }
            "-activate" | "-block" | "-start" | "-end" => match effect_of(args[1]) {
                Some((Kind::Item, name)) if !self.fed(name, ids) => self.reveal(subject, Kind::Item, name, t, ids),
                Some((Kind::Ability, _)) => self.reveal(subject, Kind::Ability, "", t, ids),
                _ => {}
            },
            _ => {}
        }
        let Some((kind, name)) = source.filter(|s| s.0 != Kind::Move) else { return };
        if kind == Kind::Item && self.fed(name, ids) {
            return;
        }
        let of = of.filter(|x| !x.is_empty());
        let owner = match holder_in(cmd, (kind == Kind::Ability).then_some(name), of.is_some()) {
            Holder::Of => of.unwrap_or(""),
            Holder::Subject => subject,
            Holder::Nobody => return,
        };
        self.reveal(owner, kind, name, t, ids);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn effects() {
        assert!(matches!(effect_of("[from] item: Leftovers"), Some((Kind::Item, "Leftovers"))));
        assert!(matches!(effect_of("ability: Rough Skin"), Some((Kind::Ability, "Rough Skin"))));
        assert!(effect_of("psn").is_none() && effect_of("item:").is_none());
    }

    #[test]
    fn holders() {
        assert!(matches!(holder_in("-damage", None, true), Holder::Of));
        assert!(matches!(holder_in("-heal", None, true), Holder::Subject));
        assert!(matches!(holder_in("-heal", Some("Hospitality"), true), Holder::Of));
        assert!(matches!(holder_in("-enditem", Some("Magician"), true), Holder::Nobody));
    }
}
