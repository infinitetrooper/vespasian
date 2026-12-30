//! Closed team sheets: what an opponent's hidden item, ability and moves most likely are, from the set odds of the team pack and
//! what the lines have shown (engine/src/belief/index.js, rule for rule; its header has the reasoning).
//!
//! Two kinds of cases are weighed: the Pokémon runs one of the species' listed sets that agree with everything shown, each by its
//! weight; or it runs a set that is not listed, whose details are taken as independent draws from what the lists hold beyond the
//! listed sets. The guess is the heaviest listed set that agrees; without one, the likeliest options. Sums are made in
//! JavaScript's order, so the chances are the same numbers.

use crate::ids::{Dex, Sym};
use crate::reader::Entered;
use serde::Deserialize;
use std::collections::{BTreeMap, HashMap};

const FORMAT: &str = "vespasian-set-odds/2";
/// the chance of an option that the lists do not have
const RARE: f64 = 1e-4;
const MOVES: usize = 4;

fn clamp(p: f64) -> f64 {
    p.clamp(0.01, 0.99)
}

#[derive(Deserialize)]
struct File {
    format: String,
    species: BTreeMap<String, SpeciesOdds>,
    aliases: BTreeMap<String, String>,
}

#[derive(Deserialize)]
struct SpeciesOdds {
    sets: Vec<SetOdds>,
    outside: f64,
    items: Vec<(String, f64)>,
    abilities: Vec<(String, f64)>,
    moves: Vec<(String, f64)>,
}

#[derive(Deserialize)]
struct SetOdds {
    item: String,
    ability: String,
    moves: Vec<String>,
    w: f64,
}

struct Listed {
    item: Sym,
    ability: Sym,
    moves: Vec<Sym>,
    w: f64,
}

/// An option, its chance, and its chance in a set that is not listed.
struct Choice {
    id: Sym,
    p: f64,
    rest: f64,
}

struct Row {
    sets: Vec<Listed>,
    outside: f64,
    // in order of weight
    items: Vec<Choice>,
    abilities: Vec<Choice>,
    moves: Vec<Choice>,
}

fn rest(options: &[Choice], id: Sym) -> Option<f64> {
    options.iter().find(|c| c.id == id).map(|c| c.rest)
}

/// What is left of the unlisted chance without the options `out`.
fn left(options: &[Choice], out: &[Sym]) -> f64 {
    1.0 - out.iter().fold(0.0, |x, id| x + rest(options, *id).unwrap_or(0.0))
}

/// The set odds of a team pack, by species.
pub struct Odds {
    rows: HashMap<Sym, Row>,
}

/// What is believed of one Pokémon. The chance of a detail that was shown is 1.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Belief {
    pub item: Sym,
    pub item_p: f64,
    pub ability: Sym,
    pub ability_p: f64,
    pub moves: Vec<(Sym, f64)>,
}

impl Odds {
    pub fn load(json: &str, dex: &Dex) -> Result<Odds, String> {
        let f: File = serde_json::from_str(json).map_err(|e| format!("set odds: {e}"))?;
        if f.format != FORMAT {
            return Err(format!("set odds of the format {}, not {FORMAT}", f.format));
        }
        let id = |s: &str| dex.find(s).ok_or_else(|| format!("set odds: no such id: {s}"));
        let mut rows = HashMap::new();
        let names = f.species.iter().map(|(name, s)| (name, s)).chain(f.aliases.iter().filter(|a| !f.species.contains_key(a.0))
            .filter_map(|(a, name)| Some((a, f.species.get(name)?))));
        for (name, s) in names {
            let sets = s.sets.iter().map(|x| Ok(Listed { item: id(&x.item)?, ability: id(&x.ability)?,
                moves: x.moves.iter().map(|m| id(m)).collect::<Result<_, _>>()?, w: x.w })).collect::<Result<Vec<_>, String>>()?;
            // the chance of each option in a set that is not listed: what is left of it when the listed sets are taken away
            let choices = |list: &[(String, f64)], times: &dyn Fn(&Listed, Sym) -> usize| list.iter().map(|(x, p)| {
                let x = id(x)?;
                let listed = sets.iter().flat_map(|s| (0..times(s, x)).map(|_| s.w)).fold(0.0, |a, w| a + w);
                Ok(Choice { id: x, p: *p, rest: RARE.max((p - listed) / s.outside.max(RARE)) })
            }).collect::<Result<Vec<_>, String>>();
            let row = Row { items: choices(&s.items, &|s, x| (s.item == x) as usize)?, abilities: choices(&s.abilities, &|s, x| (s.ability == x) as usize)?,
                moves: choices(&s.moves, &|s, x| s.moves.iter().filter(|m| **m == x).count())?, outside: s.outside, sets };
            rows.insert(id(name)?, row);
        }
        Ok(Odds { rows })
    }

    /// `team_shown`: items shown on teammates; `taken`: items already believed of teammates.
    fn believe(&self, dex: &Dex, shown: &Entered, team_shown: &[Sym], taken: &[Sym]) -> Belief {
        let moves = &shown.moves[..shown.moves.len().min(MOVES)];
        let known = moves.iter().map(|m| (*m, 1.0));
        let shown_ability = shown.ability.filter(|a| a.some());
        let item_hidden = shown.item.is_none();
        let item = shown.item.unwrap_or(Sym::NONE);
        let mut cannot: &[Sym] = if shown_ability.is_some() { &[] } else { &shown.ruled_out };
        let Some(row) = self.rows.get(&shown.species) else {
            let abilities = dex.species(shown.species).map_or(crate::ids::Types::NONE, |s| s.abilities);
            let can = abilities.list();
            let ability = shown_ability.or(can.iter().copied().find(|a| !cannot.contains(a))).or(can.first().copied()).unwrap_or(Sym::NONE);
            let ability_p = if shown_ability.is_some() { 1.0 } else if can.is_empty() { 0.0 } else { 1.0 / can.len() as f64 };
            return Belief { item, item_p: if item_hidden { 0.0 } else { 1.0 }, ability, ability_p, moves: known.collect() };
        };
        let banned: &[Sym] = if item.some() { &[] } else { team_shown };
        let only_ability = matches!(row.abilities.as_slice(), [a] if a.p == 1.0);
        if only_ability || row.abilities.iter().all(|a| cannot.contains(&a.id)) {
            cannot = &[];
        }
        let agree: Vec<&Listed> = row.sets.iter().filter(|s| (if item_hidden { !banned.contains(&s.item) } else { !item.some() || s.item == item })
            && shown_ability.map_or(!cannot.contains(&s.ability), |a| s.ability == a) && moves.iter().all(|m| s.moves.contains(m))).collect();

        // the chance of what is shown for a set that is not listed
        let (items, abilities) = (RARE.max(left(&row.items, banned)), RARE.max(left(&row.abilities, cannot)));
        let mut seen = if item_hidden { items } else if item.some() { rest(&row.items, item).unwrap_or(RARE) } else { 1.0 };
        seen *= shown_ability.map_or(abilities, |a| rest(&row.abilities, a).unwrap_or(RARE));
        for m in moves {
            seen *= rest(&row.moves, *m).unwrap_or(RARE);
        }
        let other = row.outside.max(RARE) * seen;
        let all = agree.iter().fold(0.0, |x, s| x + s.w) + other;
        let share = |has: &dyn Fn(&Listed) -> bool, alone: f64| {
            clamp((agree.iter().fold(0.0, |x, s| x + if has(s) { s.w } else { 0.0 }) + other * alone) / all)
        };

        let free = |id: Sym| !banned.contains(&id) && !taken.contains(&id);
        let best = agree.iter().find(|s| !item_hidden || free(s.item)).or(agree.first());
        let mut out = Belief { item, item_p: 1.0, ability: shown_ability.unwrap_or(Sym::NONE), ability_p: 1.0, moves: Vec::new() };
        if item_hidden {
            let guess = best.map(|s| s.item).filter(|i| free(*i)).or_else(|| row.items.iter().map(|c| c.id).find(|i| free(*i))).unwrap_or(Sym::NONE);
            out.item = guess;
            out.item_p = if guess.some() { share(&|s| s.item == guess, rest(&row.items, guess).unwrap_or(0.0) / items) } else { 0.0 };
        }
        if shown_ability.is_none() {
            let guess = best.map(|s| s.ability).or_else(|| row.abilities.iter().map(|c| c.id).find(|a| !cannot.contains(a))).unwrap_or(Sym::NONE);
            out.ability = guess;
            out.ability_p = if only_ability { 1.0 } else { share(&|s| s.ability == guess, rest(&row.abilities, guess).unwrap_or(0.0) / abilities) };
        }
        let more: Vec<Sym> = match best {
            Some(s) => s.moves.iter().copied().filter(|m| !moves.contains(m)).collect(),
            None => row.moves.iter().map(|c| c.id).filter(|m| !moves.contains(m)).take(MOVES - moves.len()).collect(),
        };
        let mut more: Vec<(Sym, f64)> = more.into_iter().map(|id| (id, share(&|s| s.moves.contains(&id), rest(&row.moves, id).unwrap_or(0.0)))).collect();
        more.sort_by(|a, b| b.1.total_cmp(&a.1).then(a.0.cmp(&b.0)));
        out.moves = known.chain(more).collect();
        out
    }

    /// The beliefs about a whole team, in sheet order: no two of its Pokémon hold the same item.
    pub fn team(&self, dex: &Dex, entries: &[Entered]) -> Vec<Belief> {
        let mut taken = Vec::new();
        entries.iter().map(|e| {
            let mut others: Vec<Sym> = Vec::with_capacity(entries.len());
            for i in entries.iter().filter_map(|x| x.item).filter(|i| i.some() && Some(*i) != e.item) {
                if !others.contains(&i) {
                    others.push(i);
                }
            }
            let b = self.believe(dex, e, &others, &taken);
            if e.item.is_none() && b.item.some() {
                taken.push(b.item);
            }
            b
        }).collect()
    }
}
