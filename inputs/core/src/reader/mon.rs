//! One Pokémon as the lines have shown it, and the texts its record is made from.

use crate::ids::{Name, Set, Sym, Types};
use crate::text::Parts;
use vespasian_calc::{dex, hidden};

pub type MonId = usize;
/// (side, field position)
pub type Place = (usize, usize);

/// A Pokémon as a line names it.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Who {
    pub side: usize,
    pub pos: Option<usize>,
    pub name: Name,
}

#[derive(Clone, Copy, Debug, Default)]
pub struct Vol {
    pub id: Sym,
    pub layers: Option<i32>,
    pub stat: Sym,
    pub mv: Sym,
    pub count: Option<i32>,
    pub multiplier: Option<i32>,
    /// turns left
    pub turns: Option<i32>,
    /// the Pokémon that trapped it
    pub by: Option<MonId>,
    /// a rampage's turns so far
    pub used: i32,
}

#[derive(Clone, Debug, Default)]
pub struct Vols(pub Vec<Vol>);

impl Vols {
    pub fn get(&self, id: Sym) -> Option<&Vol> {
        self.0.iter().find(|v| v.id == id)
    }
    pub fn get_mut(&mut self, id: Sym) -> Option<&mut Vol> {
        self.0.iter_mut().find(|v| v.id == id)
    }
    pub fn has(&self, id: Sym) -> bool {
        self.get(id).is_some()
    }
    pub fn set(&mut self, v: Vol) {
        match self.get_mut(v.id) {
            Some(x) => *x = v,
            None => self.0.push(v),
        }
    }
    pub fn delete(&mut self, id: Sym) {
        self.0.retain(|v| v.id != id);
    }
}

#[derive(Clone, Copy, Debug)]
pub struct Attack {
    pub source: MonId,
    pub mv: Sym,
    pub slot: Place,
    pub this_turn: bool,
    pub hit: bool,
    pub damage: i32,
}

/// What a stay on the field has shown.
#[derive(Clone, Debug, Default)]
pub struct Stay {
    pub item: Option<Sym>,
    pub ability: Option<Sym>,
    pub moves: Vec<Sym>,
}

pub type Boosts = [i32; 7];
pub const BOOSTS: [&str; 7] = ["atk", "def", "spa", "spd", "spe", "accuracy", "evasion"];

pub fn stat_index(s: &str) -> Option<usize> {
    BOOSTS.iter().position(|b| *b == s)
}

#[derive(Clone, Debug)]
pub struct Mon {
    pub side: usize,
    /// its place on the team sheet
    pub k: usize,
    pub name: Name,
    /// what the lines call it now (an Illusion user: the other's name)
    pub shown_name: Name,
    pub species: Sym,
    pub base_species: Sym,
    pub level: i32,
    pub gender: &'static str,
    pub types: Types,
    pub added_type: Sym,
    /// exact, for the player's own
    pub hp: i32,
    pub maxhp: i32,
    /// as the other player is shown it: per cent and colour (hidden::shown)
    pub pct: i32,
    pub mark: u8,
    pub fainted: bool,
    pub status: Sym,
    pub boosts: Boosts,
    pub item: Sym,
    pub last_item: Sym,
    /// it lost or got an item in this stay
    pub item_line: bool,
    pub ate_berry: bool,
    pub ability: Sym,
    pub base_ability: Sym,
    pub moves: Vec<Sym>,
    pub base_moves: Vec<Sym>,
    pub vols: Vols,
    pub active_turns: i32,
    pub active_move_actions: i32,
    pub can_mega: Sym,
    pub transformed: bool,
    pub weighthg: i32,
    /// Slow Start was ended early (Gastro Acid): its count stands still
    pub slow_stopped: bool,
    /// its stats are kept from the lines, not the request
    pub stats_moved: bool,
    pub protean_used: bool,
    pub fallen: i32,
    pub times_attacked: i32,
    pub last_turn_result: Option<bool>,
    pub this_turn_result: Option<bool>,
    pub ability_counter: i32,
    /// Cud Chew: the berry was eaten as a turn ended
    pub chews_late: bool,
    pub berry_weaken: bool,
    pub newly_switched: bool,
    pub hurt_this_turn: bool,
    pub stats_raised: bool,
    pub stats_lowered: bool,
    pub attacked_by: Vec<Attack>,
    /// atk, def, spa, spd, spe; None: not known
    pub stats: Option<[i32; 5]>,
    pub seen: bool,
    pub on_field: bool,
    pub position: Option<usize>,
    pub last_move: Sym,
    // closed sheets: what the lines have named of its sheet entry (None: nothing), whether its present item is known, whether
    // it lost one in this stay, the abilities its silent entries rule out, what this stay has shown
    pub shown_item: Option<Sym>,
    pub shown_ability: Option<Sym>,
    pub shown_moves: Vec<Sym>,
    pub item_known: bool,
    pub lost_item: bool,
    pub ruled_out: Vec<Sym>,
    /// its ability was swapped in this stay
    pub swapped: bool,
    pub stay: Stay,
    /// what it was before it came in, in case the one that came in is an Illusion user in its shape
    pub before: Option<Box<Mon>>,
}

impl Mon {
    /// Back to what `old` was; its names and place stay.
    pub fn restore(&mut self, old: &Mon) {
        let (k, name, shown_name, before) = (self.k, self.name, self.shown_name, self.before.take());
        *self = Mon { k, name, shown_name, before, ..old.clone() };
    }

    /// A copy to go back to (it holds one step, never a chain of them).
    pub fn snapshot(&mut self) -> Box<Mon> {
        self.before = None;
        Box::new(self.clone())
    }

    /// The HP share both players see.
    pub fn show_hp(&mut self) {
        let (pct, mark) = hidden::shown(self.hp as i64, self.maxhp as i64);
        (self.pct, self.mark) = (pct as i32, mark);
    }

    /// Power Trick (nothing to do for stats that are not known).
    pub fn swap_attack_defense(&mut self) {
        self.stats_moved = true;
        if let Some(s) = &mut self.stats {
            s.swap(0, 1);
        }
    }
}

/// Champions' stats of a set in a form: hp, atk, def, spa, spd, spe.
pub fn stats_of(set: &Set, base: &[i32; 6]) -> [i32; 6] {
    let (plus, minus) = dex::nature(set.spread.nature).unwrap_or((-1, -1));
    let e = &set.spread.evs;
    let sp = [e.hp, e.atk, e.def, e.spa, e.spd, e.spe];
    std::array::from_fn(|i| hidden::stat_value(base[i], sp[i], i, plus, minus))
}

/// 'Charizard, L50, M' -> (species text, level, gender)
pub fn details(d: &str) -> (&str, i32, &'static str) {
    let mut parts = d.split(',').map(str::trim);
    let species = parts.next().unwrap_or("");
    let (mut level, mut gender) = (100, "");
    for p in parts {
        if let Some(n) = p.strip_prefix('L').and_then(|x| x.parse().ok()) {
            level = n;
        } else if p == "M" || p == "F" {
            gender = crate::ids::gender(p);
        }
    }
    (species, level, gender)
}

/// '154/172 par' (own, exact), '54/100y par' (an opponent's, as shown), '0 fnt'.
pub struct Health<'a> {
    pub hp: i32,
    pub max: i32,
    pub mark: u8,
    pub status: &'a str,
    pub fainted: bool,
}

pub fn health(s: &str) -> Option<Health<'_>> {
    let mut words = s.split_whitespace();
    let (hp, status) = (words.next().unwrap_or(""), words.next().unwrap_or(""));
    if hp == "0" || status == "fnt" {
        return Some(Health { hp: 0, max: 0, mark: 0, status: "", fainted: true });
    }
    let (now, max) = hp.split_once('/')?;
    let digits = max.trim_end_matches(['y', 'r', 'g']);
    let mark = match &max[digits.len()..] {
        "" => 0,
        "y" => 1,
        "r" => 2,
        "g" => 3,
        _ => return None,
    };
    Some(Health { hp: now.parse().ok()?, max: digits.parse().ok()?, mark, status, fainted: false })
}

/// Whether a '|move|' line is a Pokémon's own chosen move, not one another move or an ability made it use. A Round after
/// another's Round has '[from] move: Round': its own action, made to come next.
pub fn own_move(p: &Parts) -> bool {
    match p.tag(4, "from") {
        None | Some("" | "lockedmove") => true,
        Some("move: Round") => p.at(3) == "Round",
        _ => false,
    }
}

