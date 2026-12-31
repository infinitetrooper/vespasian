//! Which Pokémon on the field a player's own lines prove to be shown as themselves: an attack's hit ends Illusion
//! (engine/src/direct_hits.js, which says why the untagged damage lines are the attacks').

use crate::text::{ident, number, Parts};

type Slot = (usize, usize);

#[derive(Clone, Default)]
pub struct DirectHits {
    hits: [[bool; 2]; 2],
    /// the slot whose move is being read
    mover: Option<Slot>,
}

impl DirectHits {
    pub fn line(&mut self, p: &Parts) {
        let cmd = p.cmd();
        if matches!(cmd, "" | "upkeep" | "turn") {
            self.mover = None;
            return;
        }
        let Some((s, x)) = ident(p.at(2)).and_then(|i| Some((i.side, i.pos?))) else { return };
        match cmd {
            "move" => self.mover = Some((s, x)),
            "-damage" => {
                if self.mover != Some((s, x)) && p.from(4).iter().all(|t| t.is_empty()) {
                    self.hits[s][x] = true;
                }
            }
            "switch" | "drag" | "replace" => self.hits[s][x] = false,
            "swap" if number(p.at(3)) != x as f64 => {
                self.hits[s].swap(0, 1);
                if let Some((ms, mx)) = self.mover.filter(|m| m.0 == s) {
                    self.mover = Some((ms, 1 - mx));
                }
            }
            _ => {}
        }
    }

    /// The Pokémon now in (or last in) that slot has taken an attack's hit in this stay, and no |replace| followed.
    pub fn hit(&self, side: usize, pos: usize) -> bool {
        self.hits[side][pos]
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_an_attacks_hit_counts() {
        let mut d = DirectHits::default();
        let mut read = |lines: &[&str]| lines.iter().for_each(|l| d.line(&Parts::of(l)));
        read(&["|move|p1a: X|Tackle|p2a: Y", "|-damage|p2a: Y|50/100", "|-damage|p1a: X|90/100",
            "|-damage|p2b: Z|50/100|[from] psn"]);
        assert_eq!((d.hit(1, 0), d.hit(0, 0), d.hit(1, 1)), (true, false, false));
        d.line(&Parts::of("|swap|p2a: Y|1|[from] move: Ally Switch"));
        assert_eq!((d.hit(1, 0), d.hit(1, 1)), (false, true));
        d.line(&Parts::of("|replace|p2b: W|W, L50"));
        assert!(!d.hit(1, 1));
    }
}
