//! The legal choices of a request: engine/src/actions.js, rule for rule and in its order (its comments give the rules).

use crate::ids::{Aim, Ids, Sym};
use crate::request::Request;

const SLOTS: usize = 2;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Slot {
    Pass,
    /// to the Pokémon at that place in the request (from 0)
    Switch(usize),
    Move {
        /// its place in the request's list of moves (from 0)
        at: usize,
        id: Sym,
        /// Showdown's target location; 0: none is sent
        target: i8,
        mega: Option<Mega>,
    },
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Mega {
    Any,
    X,
    Y,
}

#[derive(Clone, Debug, Default)]
pub enum Legal {
    /// nothing is asked
    #[default]
    Wait,
    /// (the two that lead, the two that stay behind them), places in the request
    Preview(Vec<[u8; 4]>),
    /// each slot's options, and the pairs of them that can be chosen together
    Turn { slots: [Vec<Slot>; SLOTS], joint: Vec<[u8; SLOTS]> },
}

/// Where a move of this kind can be aimed by the Pokémon in a slot.
fn targets(aim: Aim, slot: usize) -> &'static [i8] {
    match (aim, slot) {
        (Aim::Fixed, _) => &[0],
        (Aim::Normal | Aim::Any, 0) => &[1, 2, -2],
        (Aim::Normal | Aim::Any, _) => &[1, 2, -1],
        (Aim::AdjacentAlly, 0) => &[-2],
        (Aim::AdjacentAlly, _) => &[-1],
        (Aim::AdjacentAllyOrSelf, _) => &[-1, -2],
        (Aim::AdjacentFoe, _) => &[1, 2],
    }
}

impl Legal {
    /// The choices of `r`, without those in `refused` (texts Showdown has turned down for this request).
    pub fn of(r: &Request, refused: &[&str], ids: &mut Ids) -> Result<Legal, String> {
        let mut legal = if r.wait {
            Legal::Wait
        } else if r.team_preview {
            preview(r)?
        } else if let Some(force) = &r.force_switch {
            forced(r, force)?
        } else if r.active.is_some() {
            turn(r, ids)?
        } else {
            Legal::Wait
        };
        if !refused.is_empty() {
            let keep: Vec<bool> = (0..legal.len()).map(|i| !refused.contains(&legal.choice(i).as_str())).collect();
            let mut keep = keep.into_iter();
            let mut kept = || keep.next().unwrap_or(false);
            match &mut legal {
                Legal::Wait => {}
                Legal::Preview(list) => list.retain(|_| kept()),
                Legal::Turn { joint, .. } => joint.retain(|_| kept()),
            }
        }
        Ok(legal)
    }

    pub fn len(&self) -> usize {
        match self {
            Legal::Wait => 0,
            Legal::Preview(list) => list.len(),
            Legal::Turn { joint, .. } => joint.len(),
        }
    }

    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }

    /// The text Showdown takes for choice `i`.
    pub fn choice(&self, i: usize) -> String {
        match self {
            Legal::Wait => String::new(),
            Legal::Preview(list) => format!("team {}", list[i].map(|p| (p + 1).to_string()).concat()),
            Legal::Turn { slots, joint } => {
                let [a, b] = joint[i];
                format!("{}, {}", slot_text(slots[0][a as usize]), slot_text(slots[1][b as usize]))
            }
        }
    }
}

fn slot_text(s: Slot) -> String {
    match s {
        Slot::Pass => "pass".into(),
        Slot::Switch(to) => format!("switch {}", to + 1),
        Slot::Move { at, target, mega, .. } => {
            let mut out = format!("move {}", at + 1);
            if target != 0 {
                out += &format!(" {target}");
            }
            out + match mega {
                None => "",
                Some(Mega::Any) => " mega",
                Some(Mega::X) => " megax",
                Some(Mega::Y) => " megay",
            }
        }
    }
}

fn preview(r: &Request) -> Result<Legal, String> {
    let n = r.team().len() as u8;
    if n < 4 || n > 6 || r.max_chosen_team_size.is_some_and(|m| m != 4) || (r.max_chosen_team_size.is_none() && n != 4) {
        return Err("a team preview that is not bring 4".into());
    }
    let mut out = Vec::with_capacity(90);
    for a in 0..n {
        for b in a + 1..n {
            for c in b + 1..n {
                for d in c + 1..n {
                    out.extend([[a, b, c, d], [a, c, b, d], [a, d, b, c], [b, c, a, d], [b, d, a, c], [c, d, a, b]]);
                }
            }
        }
    }
    Ok(Legal::Preview(out))
}

/// The live Pokémon on the bench.
fn bench(r: &Request) -> impl Iterator<Item = usize> + '_ {
    (SLOTS..r.team().len()).filter(|i| !r.team()[*i].fainted())
}

fn joint(slots: [Vec<Slot>; SLOTS], ok: impl Fn(Slot, Slot) -> bool) -> Legal {
    let mut joint = Vec::with_capacity(slots[0].len() * slots[1].len());
    for (i, a) in slots[0].iter().enumerate() {
        for (j, b) in slots[1].iter().enumerate() {
            let same = matches!((a, b), (Slot::Switch(x), Slot::Switch(y)) if x == y);
            if !same && ok(*a, *b) {
                joint.push([i as u8, j as u8]);
            }
        }
    }
    Legal::Turn { slots, joint }
}

fn turn(r: &Request, ids: &mut Ids) -> Result<Legal, String> {
    let active = r.active.as_deref().unwrap_or(&[]);
    if active.len() != SLOTS {
        return Err(format!("a request for {} field slots", active.len()));
    }
    let mut slots = [Vec::with_capacity(32), Vec::with_capacity(32)];
    for (x, out) in slots.iter_mut().enumerate() {
        let mon = r.team().get(x);
        let (Some(data), Some(_)) = (&active[x], mon.filter(|m| !m.fainted() && !m.commanding)) else {
            out.push(Slot::Pass);
            continue;
        };
        let megas = [(data.mega, Mega::Any), (data.mega_x, Mega::X), (data.mega_y, Mega::Y)];
        for (at, m) in data.moves.iter().enumerate().filter(|m| !m.1.disabled) {
            let id = ids.id(&m.id);
            for &target in targets(Aim::of(&m.target), x) {
                out.push(Slot::Move { at, id, target, mega: None });
                out.extend(megas.iter().filter(|g| g.0).map(|g| Slot::Move { at, id, target, mega: Some(g.1) }));
            }
        }
        if !data.trapped {
            out.extend(bench(r).map(Slot::Switch));
        }
    }
    let mega = |s: Slot| matches!(s, Slot::Move { mega: Some(_), .. });
    Ok(joint(slots, |a, b| !(mega(a) && mega(b))))
}

fn forced(r: &Request, force: &[bool]) -> Result<Legal, String> {
    if force.len() != SLOTS {
        return Err(format!("a forced switch of {} field slots", force.len()));
    }
    let team = r.team();
    let reviving = |x: usize| team.get(x).is_some_and(|m| m.reviving);
    let flagged = force.iter().filter(|f| **f).count();
    let switches = flagged.min(bench(r).count());
    let passes = flagged - switches;
    let options = |x: usize| {
        if !force[x] {
            return vec![Slot::Pass];
        }
        let mut out: Vec<Slot> = if reviving(x) {
            (0..team.len()).filter(|i| team[*i].fainted()).map(Slot::Switch).collect()
        } else {
            bench(r).map(Slot::Switch).collect()
        };
        if passes > 0 {
            out.push(Slot::Pass);
        }
        out
    };
    Ok(joint([options(0), options(1)], |a, b| {
        let (mut in_left, mut pass_left) = (switches, passes);
        for (x, s) in [a, b].into_iter().enumerate().filter(|s| force[s.0]) {
            let left = if s == Slot::Pass { &mut pass_left } else { &mut in_left };
            if *left == 0 && !(s != Slot::Pass && reviving(x)) {
                return false;
            }
            *left = left.saturating_sub(1);
        }
        in_left == 0
    }))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::ids::Dex;
    use std::sync::Arc;

    fn legal(json: &str, refused: &[&str]) -> Vec<String> {
        let mut ids = Ids::new(Arc::new(Dex::load().unwrap()));
        let l = Legal::of(&Request::parse(json).unwrap(), refused, &mut ids).unwrap();
        (0..l.len()).map(|i| l.choice(i)).collect()
    }

    #[test]
    fn preview_has_90() {
        let mon = r#"{"condition":"1/1"}"#;
        let l = legal(&format!(r#"{{"teamPreview":true,"maxChosenTeamSize":4,"side":{{"pokemon":[{}]}}}}"#, [mon; 6].join(",")), &["team 1234"]);
        assert_eq!((l.len(), l[0].as_str()), (89, "team 1324"));
    }

    #[test]
    fn one_mega_and_no_shared_switch() {
        let move1 = r#"{"moves":[{"id":"scald","target":"self"}],"canMegaEvo":true}"#;
        let mon = r#"{"condition":"1/1"}"#;
        let l = legal(&format!(r#"{{"active":[{move1},{move1}],"side":{{"pokemon":[{mon},{mon},{mon}]}}}}"#), &[]);
        assert_eq!(l, ["move 1, move 1", "move 1, move 1 mega", "move 1, switch 3", "move 1 mega, move 1", "move 1 mega, switch 3",
            "switch 3, move 1", "switch 3, move 1 mega"]);
    }

    #[test]
    fn two_faint_and_one_is_left() {
        let l = legal(r#"{"forceSwitch":[true,true],"side":{"pokemon":[{"condition":"0 fnt"},{"condition":"0 fnt"},{"condition":"1/1"}]}}"#, &[]);
        assert_eq!(l, ["switch 3, pass", "pass, switch 3"]);
    }
}
