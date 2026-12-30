//! Names as numbers. A `Sym` stands for a name's id (Showdown's toID); one number for one id, whatever it names (a move, an
//! item, a species, an effect). The ids of the pinned Showdown are inputs/data/dex.json's, in sorted order, so two of them
//! compare as their texts do; an id it does not have gets a number of its own for the rest of the game.

use crate::text::Parts;
use serde::Deserialize;
use std::collections::HashMap;
use std::hash::{BuildHasherDefault, Hasher};
use std::sync::Arc;
use vespasian_calc::input::{self, sym_of, Spread, StatTable};

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, PartialOrd, Ord, Default)]
pub struct Sym(pub u32);

impl Sym {
    pub const NONE: Sym = Sym(0);
    pub fn some(self) -> bool {
        self != Sym::NONE
    }
}

/// A Pokémon's name as its idents write it.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Name(u32);

/// A short list of ids: a species' types, or its abilities.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Types {
    list: [Sym; 4],
    len: u8,
}

impl Types {
    pub const NONE: Types = Types { list: [Sym::NONE; 4], len: 0 };
    pub fn of(it: impl IntoIterator<Item = Sym>) -> Types {
        let mut t = Types { list: [Sym::NONE; 4], len: 0 };
        for x in it.into_iter().take(4) {
            t.list[t.len as usize] = x;
            t.len += 1;
        }
        t
    }
    pub fn list(&self) -> &[Sym] {
        &self.list[..self.len as usize]
    }
}

#[derive(Clone, Copy, Debug)]
pub struct Species {
    pub id: Sym,
    pub base: Sym,
    pub types: Types,
    pub stats: [i32; 6],
    pub abilities: Types,
    pub mega: bool,
    pub cosmetic: bool,
    pub illusion: bool,
    pub klutz: bool,
    /// a form taken in battle only
    pub battle_only: bool,
    /// the id the calculator knows it by
    pub calc: Sym,
    pub weighthg: i32,
}

impl Species {
    /// Its first ability.
    pub fn ability(&self) -> Sym {
        self.abilities.list().first().copied().unwrap_or(Sym::NONE)
    }
}

#[derive(Clone, Debug, Default)]
pub struct Item {
    pub id: Sym,
    pub berry: bool,
    pub stone: bool,
    /// does something when eaten
    pub eaten: bool,
    /// weakens a hit
    pub weakens: bool,
    /// (species, the Mega form the stone makes of it)
    pub megas: Vec<(Sym, Sym)>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Aim {
    Normal,
    Any,
    AdjacentAlly,
    AdjacentAllyOrSelf,
    AdjacentFoe,
    /// the user picks no target
    Fixed,
}

impl Aim {
    pub fn of(target: &str) -> Aim {
        match target {
            "normal" => Aim::Normal,
            "any" => Aim::Any,
            "adjacentAlly" => Aim::AdjacentAlly,
            "adjacentAllyOrSelf" => Aim::AdjacentAllyOrSelf,
            "adjacentFoe" => Aim::AdjacentFoe,
            _ => Aim::Fixed,
        }
    }
}

#[derive(Clone, Copy, Debug)]
pub struct Move {
    pub id: Sym,
    pub aim: Aim,
    pub stalling: bool,
    /// it locks its user in for 2 or 3 turns (Outrage)
    pub rampage: bool,
    pub status: bool,
    pub boosts: bool,
    /// it makes its user use another move
    pub calls: bool,
    pub heals: bool,
    pub bypasses_substitute: bool,
    pub infiltrates: bool,
    /// Dragon Darts
    pub smart: bool,
    /// more than one hit
    pub multi: bool,
    /// its damage does not go through the damage formula
    pub fixed: bool,
    pub thaws: bool,
    /// it has a check of its own before it is tried
    pub tries: bool,
    pub on_self: bool,
    /// it does not go through the hit loop: its target is its user, a side, or the field
    pub no_target: bool,
    pub kind: Sym,
    pub priority: i32,
    /// the volatile it adds
    pub volatile: Sym,
}

#[derive(Clone, Copy, Debug)]
pub struct Condition {
    /// Baton Pass hands it on
    pub passes: bool,
    pub status: bool,
    pub turns: Option<i32>,
}

/// FxHash: the texts are short and trusted.
#[derive(Default)]
pub struct Fx(u64);

impl Hasher for Fx {
    fn write(&mut self, bytes: &[u8]) {
        for c in bytes.chunks(8) {
            let mut w = [0u8; 8];
            w[..c.len()].copy_from_slice(c);
            self.0 = (self.0.rotate_left(5) ^ u64::from_le_bytes(w)).wrapping_mul(0x517c_c1b7_2722_0a95);
        }
    }
    fn finish(&self) -> u64 {
        self.0
    }
}

type SpeciesRow = (u32, u32, u32, Vec<u32>, [i32; 6], Vec<u32>, u32, u32, i32);

#[derive(Deserialize)]
struct File {
    ids: Vec<String>,
    species: Vec<SpeciesRow>,
    items: Vec<(u32, u32, u32, Vec<(u32, u32)>)>,
    abilities: Vec<(u32, u32)>,
    moves: Vec<(u32, u32, String, u32, u32, i32, u32)>,
    conditions: Vec<(u32, u32, i32)>,
    names: Vec<(u32, String)>,
}

macro_rules! known {
    ($($name:ident = $text:literal),* $(,)?) => {
        /// The ids the code asks for by name.
        #[derive(Clone, Copy)]
        #[allow(non_snake_case)]
        pub struct Known { $(pub $name: Sym),*, pub perish: [Sym; 10] }
        impl Known {
            fn of(find: &dyn Fn(&str) -> Sym) -> Known {
                Known { $($name: find($text)),*, perish: std::array::from_fn(|i| find(&format!("perish{i}"))) }
            }
        }
    };
}
known! {
    substitute = "substitute", confusion = "confusion", taunt = "taunt", encore = "encore", leechseed = "leechseed",
    yawn = "yawn", disable = "disable", healblock = "healblock", torment = "torment", focusenergy = "focusenergy",
    saltcure = "saltcure", dragoncheer = "dragoncheer", tailwind = "tailwind", reflect = "reflect",
    lightscreen = "lightscreen", auroraveil = "auroraveil", safeguard = "safeguard", mist = "mist",
    stealthrock = "stealthrock", spikes = "spikes", toxicspikes = "toxicspikes", stickyweb = "stickyweb",
    trickroom = "trickroom", gravity = "gravity", magicroom = "magicroom", wonderroom = "wonderroom",
    typechange = "typechange", flying = "flying", normal = "normal", klutz = "klutz", transform = "transform",
    wideguard = "wideguard", quickguard = "quickguard", round = "round", recharge = "recharge", bugbite = "bugbite",
    pluck = "pluck", fling = "fling", trace = "trace", lockedmove = "lockedmove", sleeptalk = "sleeptalk",
    instruct = "instruct", choiceband = "choiceband", choicespecs = "choicespecs", choicescarf = "choicescarf",
    damprock = "damprock", heatrock = "heatrock", smoothrock = "smoothrock", icyrock = "icyrock",
    terrainextender = "terrainextender", lightclay = "lightclay", raindance = "raindance", sunnyday = "sunnyday",
    sandstorm = "sandstorm", snowscape = "snowscape", hail = "hail", desolateland = "desolateland",
    primordialsea = "primordialsea", deltastream = "deltastream", electricterrain = "electricterrain",
    grassyterrain = "grassyterrain", mistyterrain = "mistyterrain", psychicterrain = "psychicterrain",
    illusion = "illusion", metronome = "metronome", choicelock = "choicelock", twoturnmove = "twoturnmove", stall = "stall",
    powertrick = "powertrick", trapped = "trapped", trapper = "trapper", commanded = "commanded", commanding = "commanding",
    allyswitch = "allyswitch", unburden = "unburden", slowstart = "slowstart", cudchew = "cudchew", gastroacid = "gastroacid",
    embargo = "embargo", minimize = "minimize", flinch = "flinch", ripen = "ripen", perishsong = "perishsong",
    stockpile = "stockpile", protosynthesis = "protosynthesis", quarkdrive = "quarkdrive", futuresight = "futuresight",
    doomdesire = "doomdesire", smackdown = "smackdown", fly = "fly", bounce = "bounce", magnetrise = "magnetrise",
    telekinesis = "telekinesis", partiallytrapped = "partiallytrapped", octolock = "octolock", helpinghand = "helpinghand",
    protect = "protect", endure = "endure", mustrecharge = "mustrecharge", chillyreception = "chillyreception",
    fairylock = "fairylock", airballoon = "airballoon", roost = "roost", destinybond = "destinybond", glaiverush = "glaiverush",
    lockon = "lockon", jawlock = "jawlock", corrosivegas = "corrosivegas", conversion2 = "conversion2", shedtail = "shedtail",
    rest = "rest", uproar = "uproar", beakblast = "beakblast", powder = "powder", intimidate = "intimidate", slp = "slp",
    frz = "frz", fnt = "fnt", fakeout = "fakeout", innerfocus = "innerfocus", shielddust = "shielddust", sheerforce = "sheerforce",
    covertcloak = "covertcloak", infiltrator = "infiltrator", neutralizinggas = "neutralizinggas", symbiosis = "symbiosis",
    forewarn = "forewarn", mentalherb = "mentalherb", ironball = "ironball", levitate = "levitate", ingrain = "ingrain",
    galewings = "galewings", prankster = "prankster", triage = "triage", grassyglide = "grassyglide",
    myceliummight = "myceliummight", laggingtail = "laggingtail", fullincense = "fullincense",
}

pub struct Dex {
    texts: Vec<String>,
    index: HashMap<String, Sym, BuildHasherDefault<Fx>>,
    species: Vec<Option<Species>>,
    items: Vec<Option<Item>>,
    abilities: Vec<Option<Sym>>,
    moves: Vec<Option<Move>>,
    conditions: Vec<Option<Condition>>,
    /// base species, with their names as the lines write them
    names: Vec<(Sym, String)>,
    pub known: Known,
    /// by id, the `group`s it is in
    groups: Vec<u32>,
    /// by id, the calculator's name for it, and for the type of that name ('' for one it does not have)
    calc: Vec<[input::Sym; 2]>,
}

/// Ids that Showdown's rules, or the lines, treat alike.
pub mod group {
    macro_rules! groups {
        ($($(#[$doc:meta])* $name:ident($bit:literal) = $ids:literal),* $(,)?) => {
            $($(#[$doc])* pub const $name: u32 = 1 << $bit;)*
            pub(super) const ALL: &[(u32, &str)] = &[$(($name, $ids)),*];
        };
    }
    groups! {
        /// the blocks that stop a move without making it fail (Showdown's NOT_FAIL: the move's result is null)
        PROTECTS(0) = "protect detect kingsshield spikyshield banefulbunker silktrap burningbulwark obstruct maxguard wideguard quickguard matblock craftyshield",
        PROTECTS_SIDE(1) = "quickguard wideguard craftyshield matblock",
        /// the moves that add Showdown's 'stall' counter when they work
        STALLING(2) = "protect detect kingsshield spikyshield banefulbunker silktrap burningbulwark obstruct maxguard endure",
        /// a target's block shown as '-activate' that makes the move fail on it
        FAIL_ACTIVATE(3) = "psychicterrain electricterrain mistyterrain safeguard sweetveil flowerveil aromaveil pastelveil telepathy",
        ABSORB_BOOST(4) = "lightningrod stormdrain motordrive sapsipper wellbakedbody windrider",
        /// the side conditions Court Change moves to the other side
        COURT_CHANGE(5) = "mist lightscreen reflect spikes safeguard tailwind toxicspikes stealthrock waterpledge firepledge grasspledge stickyweb auroraveil",
        /// the volatiles that go with copied stat changes
        COPIED(6) = "dragoncheer focusenergy",
        /// moves with these in '[from]' are the Pokémon's own
        OWN_MOVE_SOURCES(7) = "lockedmove sleeptalk instruct",
        FEEDS(8) = "bugbite pluck fling",
        NOT_A_SHEET_MOVE(9) = "struggle recharge",
        SHOWN_AS_BASE(10) = "greninjabond rockruffdusk",
        CHOICE(11) = "choiceband choicescarf choicespecs",
        /// volatiles that end without a line: counted down at each turn's end, as Showdown does
        SILENT_END(12) = "stall allyswitch flinch protect kingsshield spikyshield banefulbunker silktrap burningbulwark obstruct maxguard endure helpinghand followme ragepowder roost twoturnmove mustrecharge focuspunch spotlight powder electrify magiccoat snatch quash instruct grudge rage lockon counter mirrorcoat chillyreception beakblast lockedmove",
        /// got ready at the turn's start, which no line shows
        COUNTERS(13) = "counter mirrorcoat chillyreception",
        /// abilities that keep an effect from their side, by the '-block' line that shows it
        VEILS(14) = "aromaveil flowerveil pastelveil sweetveil",
        /// the untagged damage of these on their own user is a cost
        COSTS(15) = "substitute bellydrum curse shedtail filletaway clangoroussoul",
        /// they change who moves when
        ORDER_MOVES(16) = "afteryou quash instruct round firepledge waterpledge grasspledge",
        /// they keep a target in place until they end
        TRAPS(17) = "bind wrap firespin whirlpool sandtomb clamp infestation magmastorm snaptrap thundercage",
        TERRAINS(18) = "electricterrain grassyterrain mistyterrain psychicterrain",
        /// they have no turns to count
        ENDLESS(19) = "desolateland primordialsea deltastream",
    }
}

fn column<T: Clone>(n: usize, rows: impl Iterator<Item = (u32, T)>) -> Vec<Option<T>> {
    let mut out = vec![None; n];
    for (i, x) in rows {
        out[i as usize] = Some(x);
    }
    out
}

impl Dex {
    pub fn load() -> Result<Dex, String> {
        let f: File = serde_json::from_str(include_str!("../../data/dex.json")).map_err(|e| format!("dex.json: {e}"))?;
        let n = f.ids.len();
        let index: HashMap<_, _, _> = f.ids.iter().enumerate().map(|(i, s)| (s.clone(), Sym(i as u32))).collect();
        let find = |s: &str| *index.get(s).unwrap_or_else(|| panic!("dex.json has no {s}"));
        let known = Known::of(&find);
        let mut groups = vec![0; n];
        for (bit, list) in group::ALL {
            list.split(' ').for_each(|x| groups[find(x).0 as usize] |= bit);
        }
        let calc = f.ids.iter().map(|id| {
            let mut name = id.clone();
            if let Some(first) = name.get_mut(..1) {
                first.make_ascii_uppercase();
            }
            [id, &name].map(|x| sym_of(x).unwrap_or(input::Sym::EMPTY))
        }).collect();
        Ok(Dex {
            known,
            groups,
            calc,
            species: column(n, f.species.into_iter().map(|(a, id, base, types, stats, abilities, bits, calc, weighthg)| {
                let bit = |b: u32| bits & b != 0;
                (a, Species { id: Sym(id), base: Sym(base), types: Types::of(types.into_iter().map(Sym)), stats,
                    abilities: Types::of(abilities.into_iter().map(Sym)), mega: bit(1), cosmetic: bit(2), illusion: bit(4), klutz: bit(8),
                    battle_only: bit(16), calc: Sym(calc), weighthg })
            })),
            items: column(n, f.items.into_iter().map(|(a, id, bits, megas)| {
                (a, Item { id: Sym(id), berry: bits & 1 != 0, stone: bits & 2 != 0, eaten: bits & 4 != 0, weakens: bits & 8 != 0,
                    megas: megas.iter().map(|m| (Sym(m.0), Sym(m.1))).collect() })
            })),
            abilities: column(n, f.abilities.into_iter().map(|(a, id)| (a, Sym(id)))),
            moves: column(n, f.moves.into_iter().map(|(a, id, target, bits, kind, priority, volatile)| {
                let bit = |i: u32| bits >> i & 1 != 0;
                (a, Move { id: Sym(id), aim: Aim::of(&target), stalling: bit(0), rampage: bit(1), status: bit(2), boosts: bit(3), calls: bit(4),
                    heals: bit(5), bypasses_substitute: bit(6), infiltrates: bit(7), smart: bit(8), multi: bit(9), fixed: bit(10),
                    thaws: bit(11), tries: bit(12), on_self: target == "self",
                    no_target: ["self", "allySide", "foeSide", "all", "allyTeam"].contains(&target.as_str()),
                    kind: Sym(kind), priority, volatile: Sym(volatile) })
            })),
            conditions: column(n, f.conditions.into_iter().map(|(a, bits, turns)| {
                (a, Condition { passes: bits & 1 != 0, status: bits & 2 != 0, turns: (turns > 0).then_some(turns) })
            })),
            names: f.names.into_iter().map(|(a, name)| (Sym(a), name)).collect(),
            index,
            texts: f.ids,
        })
    }

    pub fn len(&self) -> usize {
        self.texts.len()
    }
    pub fn is(&self, s: Sym, group: u32) -> bool {
        self.groups.get(s.0 as usize).is_some_and(|g| g & group != 0)
    }
    /// The calculator's names for an id and for the type of that name.
    pub fn calc(&self, s: Sym) -> [input::Sym; 2] {
        self.calc.get(s.0 as usize).copied().unwrap_or([input::Sym::EMPTY; 2])
    }
    pub fn find(&self, id: &str) -> Option<Sym> {
        self.index.get(id).copied()
    }
    pub fn species(&self, s: Sym) -> Option<&Species> {
        self.species.get(s.0 as usize)?.as_ref()
    }
    pub fn item(&self, s: Sym) -> Option<&Item> {
        self.items.get(s.0 as usize)?.as_ref()
    }
    pub fn mov(&self, s: Sym) -> Option<&Move> {
        self.moves.get(s.0 as usize)?.as_ref()
    }
    /// The item, ability or move an id leads to (an alias to its own), or the id itself.
    pub fn item_id(&self, s: Sym) -> Sym {
        self.item(s).map_or(s, |x| x.id)
    }
    pub fn ability_id(&self, s: Sym) -> Sym {
        self.abilities.get(s.0 as usize).copied().flatten().unwrap_or(s)
    }
    pub fn move_id(&self, s: Sym) -> Sym {
        self.mov(s).map_or(s, |x| x.id)
    }
    /// The base species' id: a Pokémon's key within its team.
    pub fn key(&self, s: Sym) -> Sym {
        self.species(s).map_or(s, |x| x.base)
    }
    pub fn types(&self, s: Sym) -> Types {
        self.species(s).map_or(Types::of([Sym::NONE]), |x| x.types) // ('???')
    }
    pub fn condition(&self, s: Sym) -> Option<&Condition> {
        self.conditions.get(s.0 as usize)?.as_ref()
    }
    /// The name of a species' base species.
    pub fn base_name(&self, s: Sym) -> &str {
        let base = self.key(s);
        self.names.iter().find(|x| x.0 == base).map_or("", |x| x.1.as_str())
    }
    pub fn mega_form(&self, item: Sym, species: Sym) -> Option<Sym> {
        let megas = &self.item(item)?.megas;
        let of = |s: Sym| megas.iter().find(|m| m.0 == s).map(|m| m.1);
        of(species).or_else(|| of(self.key(species)))
    }
}

/// The names of one game: the Dex's, and those it does not have.
pub struct Ids {
    pub dex: Arc<Dex>,
    more: Vec<String>,
    names: Vec<String>,
}

fn id_text(s: &str, out: &mut String) {
    if s.is_ascii() {
        out.extend(s.bytes().filter(u8::is_ascii_alphanumeric).map(|b| b.to_ascii_lowercase() as char));
    } else {
        out.extend(s.chars().flat_map(char::to_lowercase).filter(char::is_ascii_alphanumeric));
    }
}

impl Ids {
    pub fn new(dex: Arc<Dex>) -> Ids {
        Ids { dex, more: Vec::new(), names: Vec::new() }
    }

    /// toID(text)
    pub fn id(&mut self, text: &str) -> Sym {
        if let Some(s) = self.dex.find(text) {
            return s;
        }
        let mut id = String::with_capacity(text.len());
        id_text(text, &mut id);
        if let Some(s) = self.dex.find(&id) {
            return s;
        }
        let n = self.more.iter().position(|x| *x == id).unwrap_or_else(|| {
            self.more.push(id);
            self.more.len() - 1
        });
        Sym((self.dex.len() + n) as u32)
    }

    pub fn text(&self, s: Sym) -> &str {
        let i = s.0 as usize;
        self.dex.texts.get(i).unwrap_or_else(|| &self.more[i - self.dex.len()])
    }

    pub fn name(&mut self, s: &str) -> Name {
        let n = self.names.iter().position(|x| x == s).unwrap_or_else(|| {
            self.names.push(s.to_string());
            self.names.len() - 1
        });
        Name(n as u32)
    }

    pub fn name_text(&self, n: Name) -> &str {
        &self.names[n.0 as usize]
    }

    /// The id of a Pokémon's name.
    pub fn name_id(&mut self, n: Name) -> Sym {
        let text = std::mem::take(&mut self.names[n.0 as usize]);
        let s = self.id(&text);
        self.names[n.0 as usize] = text;
        s
    }

    pub fn item(&mut self, text: &str) -> Sym {
        let s = self.id(text);
        self.dex.item_id(s)
    }
    pub fn ability(&mut self, text: &str) -> Sym {
        let s = self.id(text);
        self.dex.ability_id(s)
    }
    pub fn mov(&mut self, text: &str) -> Sym {
        let s = self.id(text);
        self.dex.move_id(s)
    }
}

/// One entry of a team sheet.
#[derive(Clone, Debug)]
pub struct Set {
    pub name: Name,
    /// what the lines call it: its nickname, or its species'
    pub called: Name,
    pub species: Sym,
    pub item: Sym,
    pub ability: Sym,
    pub moves: Vec<Sym>,
    pub level: i32,
    /// "M", "F", or "" for a sheet that does not say
    pub gender: &'static str,
    pub spread: Spread,
}

/// "M", "F", or "" for anything else.
pub fn gender(s: &str) -> &'static str {
    match s {
        "M" => "M",
        "F" => "F",
        _ => "",
    }
}

/// 'a,b,c,d,e,f' -> its six numbers; `empty` for one that is left out, 0 for all when there are none at all.
fn six(s: &str, empty: i32) -> StatTable {
    let mut n = s.split(',').map(|x| if x.is_empty() { empty } else { x.parse().unwrap_or(0) });
    let mut next = || if s.is_empty() { empty } else { n.next().unwrap_or(0) };
    StatTable { hp: next(), atk: next(), def: next(), spa: next(), spd: next(), spe: next() }
}

/// A |showteam| line's side and sets.
pub fn sheet(line: &str, ids: &mut Ids) -> Result<(usize, Vec<Set>), String> {
    let mut head = line.splitn(4, '|');
    let side = match head.nth(2) {
        Some("p1") => 0,
        Some("p2") => 1,
        _ => return Err(format!("a sheet of no side: {line:.40}")),
    };
    Ok((side, unpack(head.next().unwrap_or(""), ids)?))
}

/// The sets of a packed team (Showdown's Teams.unpack: name|species|item|ability|moves|... joined by ']').
pub fn unpack(packed: &str, ids: &mut Ids) -> Result<Vec<Set>, String> {
    let mut out = Vec::with_capacity(6);
    for set in packed.split(']') {
        let p = Parts::of(set);
        if p.from(0).len() < 12 {
            return Err(format!("a sheet entry that is cut short: {set:.60}"));
        }
        let species = ids.id(if p.at(1).is_empty() { p.at(0) } else { p.at(1) });
        let ability = match p.at(3) {
            "" => ids.dex.species(species).map_or(Sym::NONE, |s| s.ability()),
            a @ ("0" | "1" | "H" | "S") => return Err(format!("a sheet with the ability slot {a}")),
            a => ids.ability(a),
        };
        let spread = Spread { nature: sym_of(p.at(5)).ok_or_else(|| format!("no nature {}", p.at(5)))?, evs: six(p.at(6), 0), ivs: six(p.at(8), 31) };
        out.push(Set { name: ids.name(p.at(0)), called: ids.name(if p.at(0).is_empty() { p.at(1) } else { p.at(0) }), species,
            item: ids.item(p.at(2)), ability, moves: p.at(4).split(',').map(|m| ids.mov(m)).collect(),
            level: p.at(10).parse().unwrap_or(100), gender: gender(p.at(7)), spread });
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn ids() -> Ids {
        Ids::new(Arc::new(Dex::load().unwrap()))
    }

    #[test]
    fn ids_sort_as_their_texts_and_new_ones_are_kept() {
        let mut x = ids();
        assert!(x.dex.texts.windows(2).all(|w| w[0] < w[1]));
        assert_eq!(x.id(""), Sym::NONE);
        assert_eq!(x.id("Will-O-Wisp"), x.id("willowisp"));
        let (a, b) = (x.id("No Such Thing"), x.id("nosuchthing"));
        assert_eq!(a, b);
        assert_eq!(x.text(a), "nosuchthing");
        assert_eq!(x.id("Flabébé"), x.id("flabb"));
    }

    #[test]
    fn a_stone_makes_a_mega_form() {
        let mut x = ids();
        let (stone, zard, other) = (x.item("Charizardite X"), x.id("Charizard"), x.id("Milotic"));
        let form = x.id("Charizard-Mega-X");
        assert_eq!(x.dex.mega_form(stone, zard), Some(form));
        assert_eq!(x.dex.mega_form(stone, other), None);
        assert!(x.dex.species(form).unwrap().mega);
    }

    #[test]
    fn sheets() {
        let mut x = ids();
        let (side, s) = sheet("|showteam|p2|Bob|Milotic|Leftovers||Scald,Icy Wind||||||50|]|Zoroark-Hisui|| |||||||50|", &mut x).unwrap();
        assert_eq!((side, s.len(), s[0].moves.len()), (1, 2, 2));
        assert_eq!(x.text(s[0].ability), "marvelscale"); // an empty ability is the species' first
        assert_eq!((s[1].ability, s[1].item, s[1].moves[0]), (Sym::NONE, Sym::NONE, Sym::NONE));
        assert!(sheet("|showteam|p2|Bob|Milotic", &mut x).is_err());
    }
}
