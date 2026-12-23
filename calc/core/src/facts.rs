//! (U12, check 3.7) The whole fact assembly of one decision in Rust: one call per decision, the input decoded once,
//! the facts written straight into the decide frame's form (engine/src/calc/wire.js) as JSON text. A port of the
//! U10/U11 JavaScript fact path (engine/src/calc/index.js factsFromInput, pairFact, speedFact, koFlags, survives,
//! legalHpBounds; engine/src/calc/odds.js pairOdds, koStatements, probability, speedOdds; whatif.js through
//! whatif.rs), with the same groups in the same order, the same values and the same 'not computed' causes. The
//! JavaScript form is kept as engine/src/calc/factsjs.js; engine/test/calc_rustfacts.test.js compares the two on
//! every decision of real games (both views, narrowed and with the true spreads).
//!
//! Nothing is kept from one call to the next except data loaded once per process (`load_data`): the pinned Dex's
//! move flags, species data and the what-if reaction lists (engine/src/calc/factdata.js), and the bucket weights
//! as JavaScript parsed them (so the probabilities are the same doubles). Inside one call each case is computed as
//! the JavaScript form did (one read-tracking memo per pair, one speed answer per input), so 3.7 stays uncached.
//!
//!   load_data(json, row names, row offsets, weights)
//!   facts(input, extra, opts) -> Ok(Out {text, rows, not_computed, illusion}) | Err(error)
//!   pair_fact(input, extra, attacker, target, move, opts) -> the fact's value fields as JSON text (the harnesses'
//!     index.js pairFact)
//!   ko_exact(kind, multi, dealt, crit_dealt, hp) -> (certain, possible)   (index.js koFlags with exact values)

use crate::hidden::{self, Guesser, Hidden, Memo, Role};
use crate::input::{ids, FxBuild, Input, InputError, Mon, Side, Sym};
use crate::whatif::{self, Placed, WhatIf};
use crate::{damage, speed, track, Accuracy, DamageOut, Kind, Request, Rolls};
use std::collections::{HashMap, HashSet};
use std::fmt::Write as _;
use std::sync::{Arc, RwLock};

// ---------------------------------------------------------------------------------------------------------
// Data loaded once per process

#[derive(Clone, Copy, Debug)]
pub struct MoveInfo {
    pub damaging: bool,
    pub multi: bool,
    pub ignore_ability: bool,
}

#[derive(Clone, Debug)]
pub struct SpeciesInfo {
    /// Dex.species.get(...).id, and its dictionary code when it has one (some cosmetic formes have none)
    pub id_text: String,
    pub id: Option<Sym>,
    pub types: Option<Vec<Sym>>,
    pub weighthg: i32,
    /// None: the ability is not in the dictionary (a what-if that needs it is an error)
    pub ability0: Option<Sym>,
    pub base_hp: i32,
}

#[derive(Default)]
pub struct FactData {
    pub key: String,
    moves: HashMap<i32, MoveInfo, FxBuild>,
    species: HashMap<String, usize, FxBuild>,
    species_list: Vec<SpeciesInfo>,
    weather_abilities: HashSet<i32, FxBuild>,
    weather_items: HashSet<i32, FxBuild>,
    terrain_abilities: HashSet<i32, FxBuild>,
    terrain_items: HashSet<i32, FxBuild>,
    boost_abilities: HashSet<i32, FxBuild>,
    boost_items: HashSet<i32, FxBuild>,
    boost_conditions: HashSet<i32, FxBuild>,
    end_abilities: HashSet<i32, FxBuild>,
    notrace: HashSet<i32, FxBuild>,
    start_events: HashMap<i32, String, FxBuild>,
    weights: HashMap<String, Vec<f64>>,
}

impl SpeciesInfo {
    /// The species id as a code of this input: its dictionary code, or `like` when that is the same text (an id the
    /// dictionary lacks is one of the input's extra strings).
    pub fn sym(&self, like: Sym, extra: &[String]) -> Result<Sym, String> {
        if let Some(x) = self.id {
            return Ok(x);
        }
        if like.text(extra) == self.id_text {
            return Ok(like);
        }
        Err(format!("whatif: the species id {} is not in the dictionary", self.id_text))
    }

    pub fn types(&self) -> Result<Vec<Sym>, String> {
        self.types.clone().ok_or_else(|| format!("whatif: a type of {} is not in the dictionary", self.id_text))
    }
}

impl FactData {
    /// Showdown's Dex.species.get by id or name (the input's text: an extra string is looked up too).
    pub fn species(&self, id: Sym, extra: &[String]) -> Option<&SpeciesInfo> {
        self.species.get(id.text(extra)).map(|&i| &self.species_list[i])
    }
    pub fn move_info(&self, id: Sym) -> MoveInfo {
        self.moves.get(&id.0).copied().unwrap_or(MoveInfo { damaging: false, multi: false, ignore_ability: false })
    }
    pub fn end_changes_field(&self, a: Sym) -> bool {
        [ids::DESOLATELAND, ids::PRIMORDIALSEA, ids::DELTASTREAM, ids::NEUTRALIZINGGAS, ids::CLOUDNINE, ids::AIRLOCK]
            .contains(&a)
    }
    pub fn reacts_ability(&self, terrain: bool, a: Sym) -> bool {
        a.0 > 0 && if terrain { self.terrain_abilities.contains(&a.0) } else { self.weather_abilities.contains(&a.0) }
    }
    pub fn reacts_item(&self, terrain: bool, a: Sym) -> bool {
        a.0 > 0 && if terrain { self.terrain_items.contains(&a.0) } else { self.weather_items.contains(&a.0) }
    }
    pub fn boost_ability(&self, a: Sym) -> bool {
        a.0 > 0 && self.boost_abilities.contains(&a.0)
    }
    pub fn boost_item(&self, a: Sym) -> bool {
        a.0 > 0 && self.boost_items.contains(&a.0)
    }
    pub fn boost_condition(&self, a: Sym) -> bool {
        a.0 > 0 && self.boost_conditions.contains(&a.0)
    }
    pub fn has_end(&self, a: Sym) -> bool {
        a.0 > 0 && self.end_abilities.contains(&a.0)
    }
    pub fn notrace(&self, a: Sym) -> bool {
        a.0 > 0 && self.notrace.contains(&a.0)
    }
    pub fn start_events(&self, a: Sym) -> Option<&str> {
        if a.0 <= 0 {
            return None;
        }
        self.start_events.get(&a.0).map(|s| s.as_str())
    }
}

static DATA: RwLock<Option<Arc<FactData>>> = RwLock::new(None);

pub fn data() -> Result<Arc<FactData>, String> {
    DATA.read().unwrap().clone().ok_or_else(|| "the fact data is not loaded (engine/src/calc/factdata.js)".to_string())
}

fn sym_req(s: &str) -> Result<Sym, String> {
    crate::input::sym_of(s).filter(|x| x.0 > 0).ok_or_else(|| format!("fact data: {s:?} is not in the dictionary"))
}

fn sym_set(v: &serde_json::Value, key: &str) -> Result<HashSet<i32, FxBuild>, String> {
    let mut out = HashSet::default();
    for x in v[key].as_array().ok_or_else(|| format!("fact data: no {key}"))? {
        out.insert(sym_req(x.as_str().ok_or_else(|| format!("fact data: {key} holds a non-string"))?)?.0);
    }
    Ok(out)
}

/// Loads the fact data (engine/src/calc/factdata.js): `json` (Dex data; its `key` names it: the same key again is
/// a no-op) and the bucket weights as JavaScript parsed them (row `names[i]` has weights[offsets[i]..offsets[i+1]]).
pub fn load_data(json: &str, names: &[String], offsets: &[u32], weights: &[f64]) -> Result<(), String> {
    let v: serde_json::Value = serde_json::from_str(json).map_err(|e| format!("fact data: {e}"))?;
    let key = v["key"].as_str().ok_or("fact data: no key")?.to_string();
    if let Some(d) = DATA.read().unwrap().as_ref() {
        if d.key == key {
            return Ok(());
        }
    }
    let mut d = FactData { key, ..Default::default() };
    for m in v["moves"].as_array().ok_or("fact data: no moves")? {
        let a = m.as_array().ok_or("fact data: a move is not a list")?;
        let id = sym_req(a[0].as_str().ok_or("fact data: a move id")?)?;
        let b = |i: usize| a[i].as_i64() == Some(1);
        d.moves.insert(id.0, MoveInfo { damaging: b(1), multi: b(2), ignore_ability: b(3) });
    }
    for s in v["species"].as_array().ok_or("fact data: no species")? {
        let a = s.as_array().ok_or("fact data: a species is not a list")?;
        let id_text = a[1].as_str().ok_or("fact data: a species id")?.to_string();
        let id = crate::input::sym_of(&id_text).filter(|x| x.0 > 0);
        // a type the dictionary lacks (a nonstandard species' 'Bird') makes the species' types unusable: a what-if
        // that would need them is an error (no such species can be in a game of the format)
        let types: Option<Vec<Sym>> = a[2].as_array().ok_or("fact data: species types")?.iter()
            .map(|t| crate::input::sym_of(t.as_str().unwrap_or("")).filter(|x| x.0 > 0)).collect();
        let ab = a[4].as_str().ok_or("fact data: species ability")?;
        let info = SpeciesInfo {
            id_text,
            id,
            types,
            weighthg: a[3].as_i64().ok_or("fact data: species weight")? as i32,
            ability0: if ab.is_empty() { Some(Sym::EMPTY) } else { crate::input::sym_of(ab).filter(|x| x.0 > 0) },
            base_hp: a[5].as_i64().ok_or("fact data: species hp")? as i32,
        };
        let i = d.species_list.len();
        d.species_list.push(info);
        for k in a[0].as_array().ok_or("fact data: species keys")? {
            d.species.insert(k.as_str().ok_or("fact data: a species key")?.to_string(), i);
        }
    }
    d.weather_abilities = sym_set(&v, "weatherAbilities")?;
    d.weather_items = sym_set(&v, "weatherItems")?;
    d.terrain_abilities = sym_set(&v, "terrainAbilities")?;
    d.terrain_items = sym_set(&v, "terrainItems")?;
    d.boost_abilities = sym_set(&v, "boostAbilities")?;
    d.boost_items = sym_set(&v, "boostItems")?;
    d.boost_conditions = sym_set(&v, "boostConditions")?;
    d.end_abilities = sym_set(&v, "endAbilities")?;
    d.notrace = sym_set(&v, "notrace")?;
    for e in v["startEvents"].as_array().ok_or("fact data: no startEvents")? {
        let a = e.as_array().ok_or("fact data: startEvents")?;
        d.start_events.insert(sym_req(a[0].as_str().unwrap_or(""))?.0, a[1].as_str().unwrap_or("").to_string());
    }
    if offsets.len() != names.len() + 1 || *offsets.last().unwrap_or(&0) as usize != weights.len() {
        return Err("fact data: bucket weights do not match their offsets".to_string());
    }
    for (i, n) in names.iter().enumerate() {
        d.weights.insert(n.clone(), weights[offsets[i] as usize..offsets[i + 1] as usize].to_vec());
    }
    *DATA.write().unwrap() = Some(Arc::new(d));
    Ok(())
}

// ---------------------------------------------------------------------------------------------------------
// The call's options

pub struct Opts {
    /// the number of Pokémon each player brings
    pub team_size: i32,
    /// per sheet index of the viewer's opponent: its usage row (None: no row for its species)
    pub rows: Vec<Option<String>>,
    /// per sheet index of the viewer's opponent: the remaining buckets (None: no narrowing; the prior)
    pub remaining: Vec<Option<Vec<usize>>>,
    /// the harnesses' koOnly (3.5a/b): no faster / slower
    pub ko_only: bool,
}

// ---------------------------------------------------------------------------------------------------------
// Small helpers (index.js)

const LETTERS: &[u8] = b"abcdef";

fn side_of(input: &Input, s: usize) -> &Side {
    if s == 0 { &input.sides.p1 } else { &input.sides.p2 }
}

fn sname(s: usize) -> &'static str {
    if s == 0 { "p1" } else { "p2" }
}

fn slot_str(s: usize, pos: usize) -> String {
    format!("p{}{}", s + 1, LETTERS[pos] as char)
}

fn active_k(input: &Input, s: usize, pos: usize) -> Option<usize> {
    match side_of(input, s).active.get(pos) {
        Some(Some(k)) => Some(*k as usize),
        _ => None,
    }
}

fn slot_mon(input: &Input, s: usize, pos: usize) -> Option<&Mon> {
    active_k(input, s, pos).and_then(|k| side_of(input, s).mons.get(k))
}

/// index.js `known`: the stats and the max HP are in the input.
fn known(m: &Mon) -> bool {
    track::assert_idle().expect("the fact assembly runs between computations");
    m.stats.is_some() && m.maxhp.is_some()
}

fn standing_slots(input: &Input, s: usize) -> Vec<(usize, usize)> {
    let sd = side_of(input, s);
    let mut out = Vec::new();
    for (pos, x) in sd.active.iter().enumerate() {
        if let Some(k) = x {
            if whatif::standing(&sd.mons[*k as usize]) {
                out.push((s, pos));
            }
        }
    }
    out
}

fn has_vol(m: &Mon, id: Sym) -> bool {
    m.volatiles.iter().any(|v| v.id == id)
}

fn has_pseudo(input: &Input, id: Sym) -> bool {
    input.field.pseudo_weather.iter().any(|p| p.id == id)
}

// ---------------------------------------------------------------------------------------------------------
// One fact

#[derive(Clone, Debug)]
pub enum Label {
    Slot(usize, usize),
    Sheet(usize, usize),
}

#[derive(Clone, Debug)]
pub struct Identity {
    pub attacker: Label,
    pub target: Label,
    pub mv: Sym,
    pub group: &'static str,
    pub target_status: Option<&'static str>,
    pub what_if: Option<WhatIf>,
}

#[derive(Clone, Debug)]
pub struct RangeV {
    pub lo: i64,
    pub hi: i64,
    pub crit_lo: i64,
    pub crit_hi: i64,
    pub dealt: Option<(i64, i64, i64, i64)>,
    /// the dealt object's keys in sorted order (a hidden pair's range, as the JavaScript form passed it on)
    pub dealt_sorted: bool,
}

#[derive(Clone, Debug)]
pub enum Prob {
    Exact(bool, bool),
    Odds(f64, f64),
    NotComputed(String),
}

#[derive(Clone, Debug)]
pub enum Faster {
    Exact(bool, bool),
    Odds(f64, f64),
    NotComputed(String),
}

#[derive(Clone, Debug)]
pub struct Values {
    pub kind: Kind,
    pub range: Option<RangeV>,
    pub rolls: Option<Rolls>,
    pub crit_rolls: Option<Rolls>,
    pub dealt: Option<Rolls>,
    pub crit_dealt: Option<Rolls>,
    pub certain: bool,
    pub possible: bool,
    pub prob: Prob,
    pub accuracy: Option<Accuracy>,
    pub type_mod: Option<i32>,
    pub faster: Option<Faster>,
    pub multi: bool,
}

#[derive(Clone, Debug)]
pub enum Body {
    Marked(String),
    Computed(Values),
}

/// The per-call state (index.js Ctx): the call's speed answers per input; nothing outlives the call.
struct Ctx<'a> {
    data: &'a FactData,
    extra: &'a [String],
    opts: &'a Opts,
    viewer: usize,
}

const MOLD_BREAKERS: [Sym; 3] = [ids::MOLDBREAKER, ids::TERAVOLT, ids::TURBOBLAZE];

fn item_works(input: &Input, m: &Mon) -> bool {
    if has_pseudo(input, ids::MAGICROOM) {
        return false;
    }
    if has_vol(m, ids::EMBARGO) {
        return false;
    }
    m.ability != ids::KLUTZ
}

/// index.js `survives`: (certain, maybe).
fn survives(input: &Input, attacker: &Mon, ts: usize, tk: usize, mv: MoveInfo) -> (bool, bool) {
    let target = &side_of(input, ts).mons[tk];
    let full = match (target.hp, target.maxhp) {
        (Some(h), Some(m)) => h == m,
        _ => target.hp_percent == Some(100),
    };
    let sash = full && target.item == ids::FOCUSSASH && item_works(input, target);
    let sturdy = full && target.ability == ids::STURDY && !whatif::ability_suppressed(input, ts, tk)
        && !MOLD_BREAKERS.contains(&attacker.ability) && !mv.ignore_ability;
    let maybe = target.item == ids::FOCUSSASH || target.item == ids::FOCUSBAND || target.ability == ids::STURDY
        || target.ability == ids::DISGUISE || has_vol(target, ids::SUBSTITUTE) || has_vol(target, ids::ENDURE);
    (sash || sturdy, maybe || sash || sturdy)
}

/// index.js `legalHpBounds`.
fn legal_hp_bounds(target: &Mon, data: &FactData, extra: &[String]) -> Option<(i64, i64)> {
    if let Some(h) = target.hp {
        if h > 0 {
            return Some((h as i64, h as i64));
        }
    }
    let sp = data.species(target.species_id, extra)?;
    let pct = match target.hp_percent {
        Some(p) if p > 0 => p as i64,
        _ => return None,
    };
    let mark = hidden::mark_code(target.hp_mark);
    let mut lo = i64::MAX;
    let mut hi = i64::MIN;
    for m in (sp.base_hp + 75)..=(sp.base_hp + 107) {
        let b = hidden::band(m as i64, pct, mark);
        if !b.is_empty() {
            lo = lo.min(*b.start());
            hi = hi.max(*b.end());
        }
    }
    if lo == i64::MAX { None } else { Some((lo, hi)) }
}

fn min_all(a: &[i64], b: &[i64]) -> f64 {
    a.iter().chain(b.iter()).map(|&x| x as f64).fold(f64::INFINITY, f64::min)
}

fn max_all(a: &[i64], b: &[i64]) -> f64 {
    a.iter().chain(b.iter()).map(|&x| x as f64).fold(f64::NEG_INFINITY, f64::max)
}

/// index.js `koFlags` with exact values (the lists after the damage step): (certain, possible).
pub fn ko_exact(damaging: bool, multi: bool, dealt: &[i64], crit_dealt: &[i64], hp: f64) -> (bool, bool) {
    if !damaging {
        return (false, false);
    }
    (min_all(dealt, crit_dealt) >= hp, multi || max_all(dealt, crit_dealt) >= hp)
}

fn is_dmg(k: Kind) -> bool {
    k == Kind::Damage
}

/// faster / slower of the attacker against the target (index.js speedFact), worked out once per pair of slots.
fn speed_fact(ctx: &Ctx, input: &Input, a: (usize, usize), t: (usize, usize), sc: &mut InputCache) -> Result<Option<Faster>, String> {
    if let Some((_, f)) = sc.faster.iter().find(|(k, _)| *k == (a, t)) {
        return Ok(f.clone());
    }
    let f = pair_speed(ctx, input, a, t, sc)?;
    sc.faster.push(((a, t), f.clone()));
    Ok(f)
}

fn pair_speed(ctx: &Ctx, input: &Input, a: (usize, usize), t: (usize, usize), sc: &mut InputCache) -> Result<Option<Faster>, String> {
    if ctx.opts.ko_only {
        return Ok(None);
    }
    let am = slot_mon(input, a.0, a.1).ok_or("speedFact: no attacker")?;
    let tm = slot_mon(input, t.0, t.1).ok_or("speedFact: no target")?;
    if known(am) && known(tm) {
        let s = sc.plain(input, ctx.extra)?;
        let x = s.iter().find(|q| q.side == a.0 && q.pos == a.1);
        let y = s.iter().find(|q| q.side == t.0 && q.pos == t.1);
        let (x, y) = match (x, y) {
            (Some(x), Some(y)) => (x, y),
            _ => return Ok(Some(Faster::NotComputed("speed: slot not read".to_string()))),
        };
        return Ok(Some(match (&x.speed, &y.speed) {
            (Err(c), _) | (Ok(_), Err(c)) => Faster::NotComputed(c.clone()),
            (Ok((_, xa)), Ok((_, ya))) => Faster::Exact(xa > ya, xa < ya),
        }));
    }
    // one of them is the opponent's Pokémon with its spread hidden: the bucket odds [C11]
    let theirs = if a.0 == ctx.viewer { t } else { a };
    let mine = if theirs == a { t } else { a };
    let hm = slot_mon(input, theirs.0, theirs.1).ok_or("speedFact: no hidden Pokémon")?;
    let k = active_k(input, theirs.0, theirs.1).ok_or("speedFact: no hidden Pokémon")?;
    let row = match ctx.opts.rows.get(k).and_then(|r| r.as_deref()) {
        Some(r) => r,
        None => return Ok(Some(Faster::NotComputed(format!("no usage statistics row for {}", hm.sheet_species.text(ctx.extra))))),
    };
    let remaining = ctx.opts.remaining.get(k).and_then(|r| r.as_ref());
    let so = speed_odds(ctx, input, mine, theirs, k, row, remaining, hm.species_id, sc)?;
    Ok(Some(match so {
        Err(c) => Faster::NotComputed(c),
        Ok((f, s)) => if theirs == a { Faster::Odds(s, f) } else { Faster::Odds(f, s) },
    }))
}

/// odds.js `fsum` (Neumaier summation).
fn fsum(xs: impl Iterator<Item = f64>) -> f64 {
    let mut s = 0.0f64;
    let mut c = 0.0f64;
    for x in xs {
        let t = s + x;
        c += if s.abs() >= x.abs() { (s - t) + x } else { (x - t) + s };
        s = t;
    }
    s + c
}

/// odds.js `probability`.
fn probability(weights: &[f64], remaining: &[usize], holds: impl Fn(usize) -> bool) -> Result<f64, String> {
    if remaining.is_empty() {
        return Err("probability: no bucket remains (reset to the prior first)".to_string());
    }
    if let Some(b) = remaining.iter().find(|&&b| b >= weights.len()) {
        return Err(format!("probability: no bucket {b}"));
    }
    let den = fsum(remaining.iter().map(|&b| weights[b]));
    if !(den > 0.0) {
        return Err("probability: the remaining buckets weigh 0".to_string());
    }
    let num = fsum(remaining.iter().filter(|b| holds(**b)).map(|&b| weights[b]));
    Ok(num / den)
}

fn prior(n: usize) -> Vec<usize> {
    (0..n).collect()
}

/// What the facts of one input share inside one call: its speed answers (index.js Ctx.speeds and the speedsMany memo),
/// and per hidden Pokémon the copy of the input its guesses are set on (an input's copy costs more than a hit).
struct InputCache {
    plain: Option<Vec<speed::SlotSpeed>>,
    many: Vec<((usize, usize, Vec<[i32; 6]>), Vec<Result<Vec<speed::SlotSpeed>, String>>)>,
    guessers: Vec<Guesser>,
    /// speed_fact's answers: every move of a pair has the same one
    faster: Vec<(((usize, usize), (usize, usize)), Option<Faster>)>,
}

impl InputCache {
    fn new() -> Self {
        InputCache { plain: None, many: Vec::new(), guessers: Vec::new(), faster: Vec::new() }
    }

    fn plain(&mut self, input: &Input, extra: &[String]) -> Result<&Vec<speed::SlotSpeed>, String> {
        if self.plain.is_none() {
            self.plain = Some(speed::slot_speeds(input, extra).map_err(|e| e.to_string())?);
        }
        Ok(self.plain.as_ref().unwrap())
    }

    fn guesser(&mut self, input: &Input, h: Hidden) -> &mut Guesser {
        let i = match self.guessers.iter().position(|g| (g.hidden.side, g.hidden.index) == (h.side, h.index)) {
            Some(i) => i,
            None => {
                self.guessers.push(Guesser::new(input, h));
                self.guessers.len() - 1
            }
        };
        self.guessers[i].aim(h);
        &mut self.guessers[i]
    }

    /// hidden.rs speeds_guesses, per slot: the answers with sheet entry `index` of side `s` given each guess.
    fn many(&mut self, input: &Input, extra: &[String], s: usize, index: usize, guesses: Vec<[i32; 6]>)
        -> Result<&Vec<Result<Vec<speed::SlotSpeed>, String>>, String> {
        let pos = self.many.iter().position(|(k, _)| k.0 == s && k.1 == index && k.2 == guesses);
        let i = match pos {
            Some(i) => i,
            None => {
                let v = speeds_guesses(input, extra, s, index, &guesses)?;
                self.many.push(((s, index, guesses), v));
                self.many.len() - 1
            }
        };
        Ok(&self.many[i].1)
    }
}

/// hidden.rs `speeds_guesses` in per-slot form: the same guesses, the same read-tracking reuse within the call.
fn speeds_guesses(input: &Input, extra: &[String], s: usize, index: usize, guesses: &[[i32; 6]])
    -> Result<Vec<Result<Vec<speed::SlotSpeed>, String>>, String> {
    let mut state = input.clone();
    if s > 1 || index >= side_of(&state, s).mons.len() {
        return Err(format!("speeds_guesses: no Pokemon {index} on side {s}"));
    }
    let mut memo: Vec<(u8, Vec<([i32; 5], usize)>)> = Vec::new();
    let mut out: Vec<Result<Vec<speed::SlotSpeed>, String>> = Vec::with_capacity(guesses.len());
    'guess: for g in guesses {
        let five = [g[1], g[2], g[3], g[4], g[5]];
        for (mask, list) in &memo {
            let key = masked5(*mask, &five);
            if let Some((_, j)) = list.iter().find(|(k, _)| *k == key) {
                let v = clone_slots(&out[*j]);
                out.push(v);
                continue 'guess;
            }
        }
        let st = hidden::stats_of(g);
        set_guess_stats(&mut state, s, index, st.clone());
        track::begin(&st);
        let r = speed::slot_speeds(&state, extra);
        let mask = track::end().mask;
        let v = r.map_err(|e| e.to_string())?;
        if mask & track::ALL == 0 {
            let key = masked5(mask, &five);
            match memo.iter_mut().find(|(mk, _)| *mk == mask) {
                Some((_, list)) => list.push((key, out.len())),
                None => memo.push((mask, vec![(key, out.len())])),
            }
        }
        out.push(Ok(v));
    }
    Ok(out)
}

fn clone_slots(v: &Result<Vec<speed::SlotSpeed>, String>) -> Result<Vec<speed::SlotSpeed>, String> {
    match v {
        Err(e) => Err(e.clone()),
        Ok(list) => Ok(list.iter().map(|x| speed::SlotSpeed { side: x.side, pos: x.pos, index: x.index, illusion: x.illusion,
            speed: x.speed.clone() }).collect()),
    }
}

fn masked5(mask: u8, five: &[i32; 5]) -> [i32; 5] {
    let mut k = [0; 5];
    for j in 0..5 {
        if mask & (1 << j) != 0 {
            k[j] = five[j];
        }
    }
    k
}

/// Sets a guess's stats on a Pokémon (speeds_guesses; track.rs READ_SITES: runs outside tracking).
fn set_guess_stats(state: &mut Input, s: usize, index: usize, st: crate::input::Stats) {
    let sd = if s == 0 { &mut state.sides.p1 } else { &mut state.sides.p2 };
    sd.mons[index].stats = Some(st);
}

/// odds.js `speedOdds`: Ok(Ok((faster, slower))) | Ok(Err(cause)).
#[allow(clippy::too_many_arguments)]
fn speed_odds(ctx: &Ctx, input: &Input, mine: (usize, usize), theirs: (usize, usize), k: usize, row: &str,
    remaining: Option<&Vec<usize>>, species: Sym, sc: &mut InputCache) -> Result<Result<(f64, f64), String>, String> {
    let table = hidden::table()?;
    let buckets = table.rows.get(row).ok_or_else(|| format!("no bucket row {row}"))?;
    // odds.memberStats (calc.bucketMemberStats): every bucket's representative as stats of the species (an error
    // for a species the pinned data does not have, as there)
    let mut reps = Vec::with_capacity(buckets.len());
    for b in buckets {
        let rep = &b.members[b.rep];
        reps.push(hidden::spread_stats(species, rep.nature, &rep.sp).ok_or(hidden::CAUSE_NO_SPECIES)?);
    }
    let rem: Vec<usize> = match remaining {
        Some(r) if !r.is_empty() => r.clone(),
        _ => prior(buckets.len()),
    };
    let guesses: Vec<[i32; 6]> = rem.iter().map(|&b| reps.get(b).copied().ok_or_else(|| format!("row {row} has no bucket {b}")))
        .collect::<Result<_, _>>()?;
    let tr = has_pseudo(input, ids::TRICKROOM);
    let answers = sc.many(input, ctx.extra, theirs.0, k, guesses)?;
    let mut faster = vec![false; buckets.len()];
    let mut slower = vec![false; buckets.len()];
    for (bi, &b) in rem.iter().enumerate() {
        let s = match &answers[bi] {
            Err(c) => return Ok(Err(c.clone())),
            Ok(s) => s,
        };
        let my = s.iter().find(|q| q.side == mine.0 && q.pos == mine.1);
        let their = s.iter().find(|q| q.side == theirs.0 && q.pos == theirs.1);
        let (my, their) = match (my.map(|x| &x.speed), their.map(|x| &x.speed)) {
            (Some(Ok((m, _))), Some(Ok((t, _)))) => (*m, *t),
            (x, y) => {
                let nc = match (x, y) {
                    (Some(Err(c)), _) => c.clone(),
                    (_, Some(Err(c))) => c.clone(),
                    _ => "speed: slot not read".to_string(),
                };
                return Ok(Err(nc));
            }
        };
        faster[b] = if tr { my < their } else { my > their };
        slower[b] = if tr { my > their } else { my < their };
    }
    let w = ctx.data.weights.get(row).ok_or_else(|| format!("no bucket weights for {row}"))?;
    let f = probability(w, &rem, |b| faster[b])?;
    let s = probability(w, &rem, |b| slower[b])?;
    Ok(Ok((f, s)))
}

/// The odds of one pair against a hidden spread (odds.js pairOdds), as pairFact reads them.
struct PairOdds {
    /// the guaranteed range (Err: its 'not computed' cause)
    range: Result<hidden::Range, String>,
    /// Ok((certain, possible)) or the probability's 'not computed' cause
    prob: Result<(f64, f64), String>,
}

enum OddsOut {
    NoHidden(Option<String>),
    Odds(PairOdds),
}

fn pair_odds(ctx: &Ctx, input: &Input, req: &Request, sc: &mut InputCache) -> Result<OddsOut, String> {
    let h = match hidden::find_hidden(input, req) {
        Ok(Some(h)) => h,
        Ok(None) => return Ok(OddsOut::NoHidden(None)),
        Err(c) => return Ok(OddsOut::NoHidden(Some(c))),
    };
    let sheet = &side_of(input, h.side).mons[h.index];
    let mut memo = Memo::new();
    let g = sc.guesser(input, h);
    let blocker = hidden::guess_blocker(input, &h);
    let row = if h.side == ctx.viewer { None } else { ctx.opts.rows.get(h.index).and_then(|r| r.clone()) };
    let row = match row {
        Some(r) => r,
        None => {
            // no usage row: the guaranteed range only
            let range = hidden::range_with(g, ctx.extra, req, &mut memo);
            return Ok(OddsOut::Odds(PairOdds { range,
                prob: Err(format!("no usage statistics row for {}", sheet.sheet_species.text(ctx.extra))) }));
        }
    };
    let w = ctx.data.weights.get(&row).ok_or_else(|| format!("no bucket weights for {row}"))?;
    let rem: Vec<usize> = match ctx.opts.remaining.get(h.index).and_then(|r| r.as_ref()) {
        Some(r) if !r.is_empty() => r.clone(),
        _ => prior(w.len()),
    };
    let range = hidden::range_with(g, ctx.extra, req, &mut memo);
    let buckets = hidden::bucket_values_with(g, ctx.extra, req, &row, &rem, true, &mut memo);
    if let Some(c) = blocker {
        return Ok(OddsOut::Odds(PairOdds { range, prob: Err(c.to_string()) }));
    }
    let buckets = match buckets {
        Err(c) => return Ok(OddsOut::Odds(PairOdds { range, prob: Err(c) })),
        Ok(b) => b,
    };
    // koStatements
    let mut st: Vec<(bool, bool)> = Vec::with_capacity(buckets.len());
    for b in &buckets {
        let bv = match b {
            Err(c) => return Ok(OddsOut::Odds(PairOdds { range, prob: Err(c.clone()) })),
            Ok(bv) => bv,
        };
        let v = &bv.out;
        if let Some(c) = &v.not_computed {
            return Ok(OddsOut::Odds(PairOdds { range, prob: Err(c.clone()) }));
        }
        let no_values = || "a bucket representative has no values after the damage step".to_string();
        if v.kind != Kind::Damage {
            st.push((false, false));
            continue;
        }
        if h.role == Role::Attacker {
            let t = slot_mon(input, req.target.0, req.target.1);
            let hp = match t.and_then(|t| t.hp) {
                Some(hp) if !v.dealt.is_empty() => hp as f64,
                _ => return Ok(OddsOut::Odds(PairOdds { range, prob: Err(no_values()) })),
            };
            st.push((min_all(&v.dealt, &[]) >= hp, max_all(&v.dealt, &[]) >= hp));
        } else {
            if bv.band.is_empty() {
                return Ok(OddsOut::Odds(PairOdds { range, prob: Err(no_values()) }));
            }
            let certain = bv.band.iter().all(|(hp, d, _)| min_all(d, &[]) >= *hp as f64);
            let possible = bv.band.iter().any(|(hp, d, _)| max_all(d, &[]) >= *hp as f64);
            st.push((certain, possible));
        }
    }
    if st.len() != rem.len() {
        return Err("pairOdds: the bucket values do not match the remaining buckets".to_string());
    }
    let n = w.len();
    let mut hc = vec![false; n.max(1 + rem.iter().copied().max().unwrap_or(0))];
    let mut hp_ = hc.clone();
    for (i, &b) in rem.iter().enumerate() {
        hc[b] = st[i].0;
        hp_[b] = st[i].1;
    }
    let c = probability(w, &rem, |b| hc[b])?;
    let p = probability(w, &rem, |b| hp_[b])?;
    Ok(OddsOut::Odds(PairOdds { range, prob: Ok((c, p)) }))
}

/// The fact of one pair on `input` (index.js pairFact).
fn pair_fact(ctx: &Ctx, input: &Input, a: (usize, usize), t: (usize, usize), mv: Sym, sc: &mut InputCache) -> Result<Body, String> {
    let am = slot_mon(input, a.0, a.1).ok_or_else(|| format!("pairFact: no Pokémon in {}", slot_str(a.0, a.1)))?;
    let tm = slot_mon(input, t.0, t.1).ok_or_else(|| format!("pairFact: no Pokémon in {}", slot_str(t.0, t.1)))?;
    let mi = ctx.data.move_info(mv);
    let multi = mi.multi || am.ability == ids::PARENTALBOND;
    let req = Request { attacker: a, target: t, move_id: mv, hit: 1 };
    if known(am) && known(tm) {
        let out: DamageOut = damage::damage(input, ctx.extra, &req).map_err(|e| e.to_string())?;
        if let Some(c) = out.not_computed {
            return Ok(Body::Marked(c));
        }
        let dmg = is_dmg(out.kind);
        let has_dealt = dmg && !out.dealt.is_empty();
        let has_crit_dealt = dmg && !out.crit_dealt.is_empty();
        if dmg && (out.rolls.is_empty() || out.crit_rolls.is_empty() || has_dealt != has_crit_dealt) {
            return Err("pairFact: a damage answer without its 16 + 16 values".to_string());
        }
        let (certain, possible) = if !dmg {
            (false, false)
        } else if has_dealt {
            ko_exact(true, multi, &out.dealt, &out.crit_dealt, tm.hp.map_or(f64::NAN, |h| h as f64))
        } else {
            (false, true) // koFlags with neither exact values nor a range
        };
        let range = if dmg {
            Some(RangeV {
                lo: *out.rolls.iter().min().unwrap(),
                hi: *out.rolls.iter().max().unwrap(),
                crit_lo: *out.crit_rolls.iter().min().unwrap(),
                crit_hi: *out.crit_rolls.iter().max().unwrap(),
                dealt: if has_dealt {
                    Some((*out.dealt.iter().min().unwrap(), *out.dealt.iter().max().unwrap(),
                        *out.crit_dealt.iter().min().unwrap(), *out.crit_dealt.iter().max().unwrap()))
                } else {
                    None
                },
                dealt_sorted: false,
            })
        } else {
            None
        };
        let faster = speed_fact(ctx, input, a, t, sc)?;
        return Ok(Body::Computed(Values {
            kind: out.kind,
            range,
            rolls: if dmg { Some(out.rolls) } else { None },
            crit_rolls: if dmg { Some(out.crit_rolls) } else { None },
            dealt: if has_dealt { Some(out.dealt) } else { None },
            crit_dealt: if has_crit_dealt { Some(out.crit_dealt) } else { None },
            certain,
            possible,
            prob: Prob::Exact(certain, possible),
            accuracy: out.accuracy,
            type_mod: out.type_mod,
            faster,
            multi,
        }));
    }
    let od = match pair_odds(ctx, input, &req, sc)? {
        OddsOut::NoHidden(c) => return Ok(Body::Marked(c.unwrap_or_else(|| "no hidden Pokémon in the pair".to_string()))),
        OddsOut::Odds(o) => o,
    };
    let r = match od.range {
        Err(c) => return Ok(Body::Marked(c)),
        Ok(r) => r,
    };
    let dmg = is_dmg(r.kind);
    let (certain, possible) = if !dmg {
        (false, false)
    } else {
        match (r.dealt, tm.hp) {
            // koFlags: the range's values after the damage step against the target's exact HP
            (Some((dlo, dhi, dclo, dchi)), Some(hp)) => {
                let hp = hp as i64;
                (dlo.min(dclo) >= hp, multi || dhi.max(dchi) >= hp)
            }
            _ => match legal_hp_bounds(tm, ctx.data, ctx.extra) {
                None => (false, true),
                Some((hlo, hhi)) => {
                    let (sv_certain, sv_maybe) = survives(input, am, t.0, active_k(input, t.0, t.1).unwrap(), mi);
                    (r.lo.min(r.crit_lo) >= hhi && !sv_maybe, multi || (r.hi.max(r.crit_hi) >= hlo && !sv_certain))
                }
            },
        }
    };
    let faster = speed_fact(ctx, input, a, t, sc)?;
    Ok(Body::Computed(Values {
        kind: r.kind,
        range: if dmg { Some(RangeV { lo: r.lo, hi: r.hi, crit_lo: r.crit_lo, crit_hi: r.crit_hi, dealt: r.dealt, dealt_sorted: true }) } else { None },
        rolls: None,
        crit_rolls: None,
        dealt: None,
        crit_dealt: None,
        certain,
        possible,
        prob: match od.prob {
            Ok((c, p)) => Prob::Odds(c, p),
            Err(c) => Prob::NotComputed(c),
        },
        accuracy: r.accuracy,
        type_mod: r.type_mod,
        faster,
        multi,
    }))
}

// ---------------------------------------------------------------------------------------------------------
// Groups (index.js factsFromInput)

pub struct Fact {
    pub id: Identity,
    pub body: Body,
}

fn damaging_moves(m: &Mon, data: &FactData) -> Vec<Sym> {
    m.moves.iter().copied().filter(|&x| data.move_info(x).damaging).collect()
}

/// index.js `pairsOn`: the facts of `from` (slots) against `to` (slots) on `input`. `mon` overrides the Pokémon a
/// slot's moves are read from; `label` the label of a slot.
#[allow(clippy::too_many_arguments)]
fn pairs_on(ctx: &Ctx, input: &Input, from: &[(usize, usize)], to: &[(usize, usize)], group: &'static str,
    label: &dyn Fn((usize, usize)) -> Label, target_status: Option<&'static str>, what_if: Option<WhatIf>,
    cause: Option<&str>, mon: &dyn Fn((usize, usize)) -> Option<Mon>, sc: &mut InputCache, out: &mut Vec<Fact>) -> Result<(), String> {
    for &a in from {
        let moves = match mon(a) {
            Some(m) => damaging_moves(&m, ctx.data),
            None => damaging_moves(slot_mon(input, a.0, a.1).ok_or("pairsOn: no attacker")?, ctx.data),
        };
        for mv in moves {
            for &t in to {
                let id = Identity { attacker: label(a), target: label(t), mv, group, target_status, what_if };
                let body = match cause {
                    Some(c) => Body::Marked(c.to_string()),
                    None => pair_fact(ctx, input, a, t, mv, sc)?,
                };
                out.push(Fact { id, body });
            }
        }
    }
    Ok(())
}

pub struct Facts {
    pub side: usize,
    pub turn: i32,
    pub preview: bool,
    /// in wire.js FACT_GROUPS order: active, theirToMyBench, myToTheirNonActive, preview, ownMega, theirMega
    pub groups: [Option<Vec<Fact>>; 6],
}

fn placed_parts(p: Placed) -> (Option<Input>, Option<String>) {
    match p {
        Placed::Input(x) => (Some(x), None),
        Placed::NotComputed(c) => (None, Some(c)),
    }
}

pub fn compute(input: &Input, extra: &[String], opts: &Opts) -> Result<Facts, String> {
    let data = data()?;
    let viewer = match input.side.text(extra) {
        "p1" => 0,
        "p2" => 1,
        v => return Err(format!("facts: input side {v}")),
    };
    let ctx = Ctx { data: &data, extra, opts, viewer };
    let side = viewer;
    let opp = 1 - side;
    let illusion: Option<&str> = if side_of(input, opp).illusion { Some("illusion") } else { None };
    let mut groups: [Option<Vec<Fact>>; 6] = [None, None, None, None, None, None];
    let no_mon = |_: (usize, usize)| None;
    let slot_label = |x: (usize, usize)| Label::Slot(x.0, x.1);

    if input.preview {
        let mut list = Vec::new();
        let nm = side_of(input, side).mons.len();
        let no = side_of(input, opp).mons.len();
        for i in 0..nm {
            for j in 0..no {
                let w = WhatIf { side, index: i, pos: 0, mega: false, other: Some((opp, j, 0)) };
                let (on, wcause) = placed_parts(whatif::apply(input, &w, &data, extra)?);
                let cause = illusion.map(|x| x.to_string()).or(wcause);
                let on_ref = on.as_ref().unwrap_or(input);
                let my_slot = (side, 0usize);
                let their_slot = (opp, 0usize);
                let label = |x: (usize, usize)| if x == my_slot { Label::Sheet(side, i) } else if x == their_slot { Label::Sheet(opp, j) } else { Label::Slot(x.0, x.1) };
                let mon = |x: (usize, usize)| if x == my_slot { Some(side_of(input, side).mons[i].clone()) }
                    else if x == their_slot { Some(side_of(input, opp).mons[j].clone()) } else { None };
                let mut sc = InputCache::new();
                pairs_on(&ctx, on_ref, &[my_slot], &[their_slot], "preview", &label, None, Some(w), cause.as_deref(), &mon, &mut sc, &mut list)?;
                pairs_on(&ctx, on_ref, &[their_slot], &[my_slot], "preview", &label, None, Some(w), cause.as_deref(), &mon, &mut sc, &mut list)?;
            }
        }
        groups[3] = Some(list);
        return Ok(Facts { side, turn: input.turn, preview: true, groups });
    }

    let mine = standing_slots(input, side);
    let theirs = standing_slots(input, opp);
    let mut sc0 = InputCache::new();
    let mut active = Vec::new();
    pairs_on(&ctx, input, &mine, &theirs, "active", &slot_label, None, None, illusion, &no_mon, &mut sc0, &mut active)?;
    pairs_on(&ctx, input, &theirs, &mine, "active", &slot_label, None, None, illusion, &no_mon, &mut sc0, &mut active)?;
    groups[0] = Some(active);

    // their actives against my brought, benched Pokémon
    let mut bench = Vec::new();
    let my_pos = whatif::choose_pos(input, side);
    let msd = side_of(input, side);
    for k in 0..msd.mons.len() {
        let m = &msd.mons[k];
        if msd.active.iter().any(|x| *x == Some(k as i32)) || !m.in_play || !whatif::standing(m) {
            continue;
        }
        let w = WhatIf { side, index: k, pos: my_pos, mega: false, other: None };
        let (on, wcause) = placed_parts(whatif::apply(input, &w, &data, extra)?);
        let slot = (side, my_pos);
        let from = match &on { Some(x) => standing_slots(x, opp), None => theirs.clone() };
        let on_ref = on.as_ref().unwrap_or(input);
        let cause = illusion.map(|x| x.to_string()).or(wcause);
        let label = |x: (usize, usize)| if x == slot { Label::Sheet(side, k) } else { Label::Slot(x.0, x.1) };
        let mut sc = InputCache::new();
        pairs_on(&ctx, on_ref, &from, &[slot], "theirToMyBench", &label, None, Some(w), cause.as_deref(), &no_mon, &mut sc, &mut bench)?;
    }
    groups[1] = Some(bench);

    // my actives against their not-active sheet entries
    let mut non_active = Vec::new();
    let their_pos = whatif::choose_pos(input, opp);
    let osd = side_of(input, opp);
    let seen = osd.mons.iter().filter(|m| m.in_play).count() as i32;
    let unseen = osd.mons.len() as i32 - seen;
    let all_brought = unseen > 0 && opts.team_size - seen == unseen;
    for k in 0..osd.mons.len() {
        let m = &osd.mons[k];
        if osd.active.iter().any(|x| *x == Some(k as i32)) || m.fainted || (m.in_play && !whatif::standing(m)) {
            continue;
        }
        let w = WhatIf { side: opp, index: k, pos: their_pos, mega: false, other: None };
        let (on, wcause) = placed_parts(whatif::apply(input, &w, &data, extra)?);
        let slot = (opp, their_pos);
        let from = match &on { Some(x) => standing_slots(x, side), None => mine.clone() };
        let on_ref = on.as_ref().unwrap_or(input);
        let cause = illusion.map(|x| x.to_string()).or(wcause);
        let status = if m.in_play { "seen" } else if all_brought { "brought" } else { "unseen" };
        let label = |x: (usize, usize)| if x == slot { Label::Sheet(opp, k) } else { Label::Slot(x.0, x.1) };
        let mut sc = InputCache::new();
        pairs_on(&ctx, on_ref, &from, &[slot], "myToTheirNonActive", &label, Some(status), Some(w), cause.as_deref(), &no_mon,
            &mut sc, &mut non_active)?;
    }
    groups[2] = Some(non_active);

    groups[4] = mega_group(&ctx, input, side, side, "ownMega", illusion)?;
    groups[5] = mega_group(&ctx, input, side, opp, "theirMega", illusion)?;
    Ok(Facts { side, turn: input.turn, preview: false, groups })
}

/// index.js `megaGroup`.
fn mega_group(ctx: &Ctx, input: &Input, side: usize, s: usize, group: &'static str, illusion: Option<&str>)
    -> Result<Option<Vec<Fact>>, String> {
    let sd = side_of(input, s);
    if sd.mega_used {
        return Ok(None);
    }
    let other = 1 - s;
    let mut list = Vec::new();
    let mut any = false;
    for k in 0..sd.mons.len() {
        let m = &sd.mons[k];
        if m.can_mega.is_empty() || m.fainted || (m.in_play && !whatif::standing(m)) {
            continue;
        }
        if s == side && !m.in_play {
            continue;
        }
        any = true;
        let pos = match sd.active.iter().position(|x| *x == Some(k as i32)) {
            Some(p) => p,
            None => whatif::choose_pos(input, s),
        };
        let w = WhatIf { side: s, index: k, pos, mega: true, other: None };
        let (on, wcause) = placed_parts(whatif::apply(input, &w, ctx.data, ctx.extra)?);
        let slot = (s, pos);
        let on_ref = on.as_ref().unwrap_or(input);
        let others = standing_slots(on_ref, other);
        let cause = illusion.map(|x| x.to_string()).or(wcause);
        let label = |x: (usize, usize)| if x == slot { Label::Sheet(s, k) } else { Label::Slot(x.0, x.1) };
        if let Some(c) = cause {
            // the holder's moves are its sheet moves; the other side's actives as they stand
            let orig = standing_slots(input, other);
            for mv in damaging_moves(m, ctx.data) {
                for &t in &orig {
                    list.push(Fact { id: Identity { attacker: Label::Sheet(s, k), target: Label::Slot(t.0, t.1), mv, group,
                        target_status: None, what_if: Some(w) }, body: Body::Marked(c.clone()) });
                }
            }
            for &t in &orig {
                let tm = slot_mon(input, t.0, t.1).ok_or("megaGroup: no Pokémon")?;
                for mv in damaging_moves(tm, ctx.data) {
                    list.push(Fact { id: Identity { attacker: Label::Slot(t.0, t.1), target: Label::Sheet(s, k), mv, group,
                        target_status: None, what_if: Some(w) }, body: Body::Marked(c.clone()) });
                }
            }
            continue;
        }
        let mut sc = InputCache::new();
        pairs_on(ctx, on_ref, &[slot], &others, group, &label, None, Some(w), None, &|_| None, &mut sc, &mut list)?;
        pairs_on(ctx, on_ref, &others, &[slot], group, &label, None, Some(w), None, &|_| None, &mut sc, &mut list)?;
    }
    Ok(if any { Some(list) } else { None })
}

// ---------------------------------------------------------------------------------------------------------
// The frame's form (wire.js encodeFacts) as JSON text

pub const FIELDS: [&str; 20] = ["attacker", "target", "move", "group", "targetStatus", "whatIf", "notComputed", "kind",
    "range", "rolls", "critRolls", "dealt", "critDealt", "certainKO", "possibleKO", "prob", "accuracy", "typeMod",
    "faster", "multiHit"];
pub const GROUPS: [&str; 6] = ["active", "theirToMyBench", "myToTheirNonActive", "preview", "ownMega", "theirMega"];
pub const WIRE_VERSION: i32 = 1;

/// A JSON string literal (serde_json's escaping).
fn jstr(out: &mut String, s: &str) {
    // the only characters serde_json escapes; the facts' own texts have none
    if s.bytes().any(|b| b < 0x20 || b == b'"' || b == b'\\') {
        out.push_str(&serde_json::to_string(s).expect("a string serializes"));
        return;
    }
    out.push('"');
    out.push_str(s);
    out.push('"');
}

/// A double as JavaScript's Number.prototype.toString writes it (the shortest digits that read back as the same
/// double; ECMA-262 Number::toString): so the frame's text is the one JSON.stringify writes.
pub fn js_number(out: &mut String, x: f64) {
    if x == 0.0 {
        out.push('0');
        return;
    }
    if !x.is_finite() {
        out.push_str("null"); // JSON.stringify of NaN / Infinity
        return;
    }
    if x < 0.0 {
        out.push('-');
    }
    let ax = x.abs();
    // the shortest digit count that reads back as the same double ({:e}); of the decimals with that many digits,
    // ECMA-262 takes the one closest to the double, which the exactly rounded form {:.*e} is (when it reads back)
    let short = format!("{:e}", ax);
    let k0 = short.split_once('e').expect("{:e} has an exponent").0.chars().filter(|c| c.is_ascii_digit()).count();
    let near = format!("{:.*e}", k0 - 1, ax);
    let e = if near.parse::<f64>() == Ok(ax) { near } else { short };
    let (mant, exp) = e.split_once('e').expect("{:e} has an exponent");
    let exp: i32 = exp.parse().expect("an exponent");
    let digits: String = mant.chars().filter(|c| *c != '.').collect();
    let k = digits.len() as i32;
    let n = exp + 1;
    if k <= n && n <= 21 {
        out.push_str(&digits);
        for _ in 0..(n - k) {
            out.push('0');
        }
    } else if 0 < n && n <= 21 {
        out.push_str(&digits[..n as usize]);
        out.push('.');
        out.push_str(&digits[n as usize..]);
    } else if -6 < n && n <= 0 {
        out.push_str("0.");
        for _ in 0..(-n) {
            out.push('0');
        }
        out.push_str(&digits);
    } else {
        out.push_str(&digits[..1]);
        if k > 1 {
            out.push('.');
            out.push_str(&digits[1..]);
        }
        out.push('e');
        out.push(if n - 1 >= 0 { '+' } else { '-' });
        let _ = write!(out, "{}", (n - 1).abs());
    }
}

fn label_json(out: &mut String, l: &Label) {
    match l {
        Label::Slot(s, p) => jstr(out, &slot_str(*s, *p)),
        Label::Sheet(s, k) => {
            let _ = write!(out, "\"{}:{}\"", sname(*s), k);
        }
    }
}

fn what_if_field(out: &mut String, w: &Option<WhatIf>) {
    match w {
        None => out.push_str("null"),
        Some(w) => {
            let _ = write!(out, "{{\"side\":\"{}\",\"index\":{},\"pos\":{},\"mega\":{}", sname(w.side), w.index, w.pos, w.mega);
            if let Some((s, i, p)) = w.other {
                let _ = write!(out, ",\"other\":{{\"side\":\"{}\",\"index\":{},\"pos\":{}}}", sname(s), i, p);
            }
            out.push('}');
        }
    }
}

fn nc_json(out: &mut String, cause: &str) {
    out.push_str("{\"cause\":");
    jstr(out, cause);
    out.push('}');
}

fn list_json(out: &mut String, v: &Option<Rolls>) {
    match v {
        None => out.push_str("null"),
        Some(v) => {
            out.push('[');
            for (i, x) in v.iter().enumerate() {
                if i > 0 {
                    out.push(',');
                }
                let _ = write!(out, "{x}");
            }
            out.push(']');
        }
    }
}

fn acc_json(out: &mut String, a: &Option<Accuracy>) {
    match a {
        Some(Accuracy::Percent(p)) => {
            let _ = write!(out, "{p}");
        }
        Some(Accuracy::AlwaysHits) => out.push_str("true"),
        Some(Accuracy::NeverHits) => out.push_str("false"),
        None => out.push_str("null"),
    }
}

fn bit(b: bool) -> &'static str {
    if b { "1" } else { "0" }
}

/// The value fields of a fact (from "notComputed" on), each followed by a comma except the last.
fn values_json(out: &mut String, body: &Body) {
    match body {
        Body::Marked(c) => {
            nc_json(out, c);
            out.push_str(",null,null,null,null,null,null,false,false,null,null,null,null,null");
        }
        Body::Computed(v) => {
            out.push_str("false,");
            jstr(out, v.kind.as_str());
            out.push(',');
            match &v.range {
                None => out.push_str("null"),
                Some(r) => {
                    let _ = write!(out, "{{\"lo\":{},\"hi\":{},\"critLo\":{},\"critHi\":{},\"dealt\":", r.lo, r.hi, r.crit_lo, r.crit_hi);
                    match r.dealt {
                        None => out.push_str("null"),
                        // the exact path builds it in this order; a hidden pair's comes from the range's JSON
                        // (hidden.rs, keys sorted)
                        Some((a, b, c, d)) if !r.dealt_sorted => {
                            let _ = write!(out, "{{\"lo\":{a},\"hi\":{b},\"critLo\":{c},\"critHi\":{d}}}");
                        }
                        Some((a, b, c, d)) => {
                            let _ = write!(out, "{{\"critHi\":{d},\"critLo\":{c},\"hi\":{b},\"lo\":{a}}}");
                        }
                    }
                    out.push('}');
                }
            }
            out.push(',');
            list_json(out, &v.rolls);
            out.push(',');
            list_json(out, &v.crit_rolls);
            out.push(',');
            list_json(out, &v.dealt);
            out.push(',');
            list_json(out, &v.crit_dealt);
            let _ = write!(out, ",{},{},", v.certain, v.possible);
            match &v.prob {
                Prob::Exact(c, p) => {
                    let _ = write!(out, "{{\"certainKO\":{},\"possibleKO\":{}}}", bit(*c), bit(*p));
                }
                Prob::Odds(c, p) => {
                    out.push_str("{\"certainKO\":");
                    js_number(out, *c);
                    out.push_str(",\"possibleKO\":");
                    js_number(out, *p);
                    out.push('}');
                }
                Prob::NotComputed(c) => {
                    out.push_str("{\"notComputed\":");
                    nc_json(out, c);
                    out.push('}');
                }
            }
            out.push(',');
            acc_json(out, &v.accuracy);
            out.push(',');
            match v.type_mod {
                Some(t) => {
                    let _ = write!(out, "{t}");
                }
                None => out.push_str("null"),
            }
            out.push(',');
            match &v.faster {
                None => out.push_str("null"),
                Some(Faster::Exact(f, s)) => {
                    let _ = write!(out, "{{\"faster\":{},\"slower\":{}}}", bit(*f), bit(*s));
                }
                Some(Faster::Odds(f, s)) => {
                    out.push_str("{\"faster\":");
                    js_number(out, *f);
                    out.push_str(",\"slower\":");
                    js_number(out, *s);
                    out.push('}');
                }
                Some(Faster::NotComputed(c)) => {
                    out.push_str("{\"notComputed\":");
                    nc_json(out, c);
                    out.push('}');
                }
            }
            let _ = write!(out, ",{}", v.multi);
        }
    }
}

fn fact_row(out: &mut String, f: &Fact, extra: &[String]) {
    out.push('[');
    label_json(out, &f.id.attacker);
    out.push(',');
    label_json(out, &f.id.target);
    out.push(',');
    jstr(out, f.id.mv.text(extra));
    out.push(',');
    jstr(out, f.id.group);
    out.push(',');
    match f.id.target_status {
        None => out.push_str("null"),
        Some(s) => jstr(out, s),
    }
    out.push(',');
    what_if_field(out, &f.id.what_if);
    out.push(',');
    values_json(out, &f.body);
    out.push(']');
}

pub struct Out {
    pub text: String,
    pub rows: u32,
    pub not_computed: u32,
    pub illusion: u32,
}

/// The facts as the decide frame carries them (wire.js encodeFacts' output, as JSON text).
pub fn wire_text(f: &Facts, extra: &[String]) -> Out {
    let facts: usize = f.groups.iter().flatten().map(|g| g.len()).sum();
    let mut out = String::with_capacity(1024 + 384 * facts);
    let mut rows = 0u32;
    let mut nc = 0u32;
    let mut ill = 0u32;
    let _ = write!(out, "{{\"v\":{WIRE_VERSION},\"side\":\"{}\",\"turn\":{},\"preview\":{},\"fields\":[", sname(f.side), f.turn, f.preview);
    for (i, k) in FIELDS.iter().enumerate() {
        if i > 0 {
            out.push(',');
        }
        jstr(&mut out, k);
    }
    out.push_str("],\"groups\":{");
    for (gi, g) in GROUPS.iter().enumerate() {
        if gi > 0 {
            out.push(',');
        }
        jstr(&mut out, g);
        out.push(':');
        match &f.groups[gi] {
            None => out.push_str("null"),
            Some(list) => {
                out.push('[');
                for (i, x) in list.iter().enumerate() {
                    if i > 0 {
                        out.push(',');
                    }
                    fact_row(&mut out, x, extra);
                    rows += 1;
                    if let Body::Marked(c) = &x.body {
                        nc += 1;
                        if c == "illusion" {
                            ill += 1;
                        }
                    }
                }
                out.push(']');
            }
        }
    }
    let _ = write!(out, "}},\"rows\":{rows}}}");
    Out { text: out, rows, not_computed: nc, illusion: ill }
}

/// One decision's facts as frame text (the binding's `facts`).
pub fn facts(input: &Input, extra: &[String], opts: &Opts) -> Result<Out, String> {
    let f = compute(input, extra, opts)?;
    Ok(wire_text(&f, extra))
}

/// One pair's fact (index.js pairFact for the harnesses): the JSON text of a list of its marker and value fields,
/// in FIELDS order from "notComputed" on (the caller names them; JavaScript reads the numbers, so they are the
/// same doubles as in the frame).
pub fn pair_fact_text(input: &Input, extra: &[String], a: (usize, usize), t: (usize, usize), mv: Sym, opts: &Opts)
    -> Result<String, String> {
    let data = data()?;
    let viewer = match input.side.text(extra) {
        "p1" => 0,
        "p2" => 1,
        v => return Err(format!("facts: input side {v}")),
    };
    let ctx = Ctx { data: &data, extra, opts, viewer };
    let mut sc = InputCache::new();
    let body = pair_fact(&ctx, input, a, t, mv, &mut sc)?;
    let mut row = String::from("[");
    values_json(&mut row, &body);
    row.push(']');
    Ok(row)
}

/// Decodes a packed what-if: [side, index, pos, mega, other side (-1 none), other index, other pos].
pub fn decode_what_if(v: &[i32]) -> Result<WhatIf, String> {
    if v.len() != 7 {
        return Err(format!("what-if: {} ints, not 7", v.len()));
    }
    let u = |x: i32| -> Result<usize, String> { if x >= 0 { Ok(x as usize) } else { Err(format!("what-if: {x}")) } };
    Ok(WhatIf { side: u(v[0])?, index: u(v[1])?, pos: u(v[2])?, mega: v[3] != 0,
        other: if v[4] < 0 { None } else { Some((u(v[4])?, u(v[5])?, u(v[6])?)) } })
}

/// A what-if's input (index.js applyWhatIf for the harnesses: 3.9's input check): Ok(Ok(input)) | Ok(Err(cause)).
pub fn what_if_input(input: &Input, extra: &[String], w: &WhatIf) -> Result<Result<Input, String>, String> {
    let data = data()?;
    Ok(match whatif::apply(input, w, &data, extra)? {
        Placed::Input(x) => Ok(x),
        Placed::NotComputed(c) => Err(c),
    })
}

/// `what_if_input` as JSON text: {"input": input} or {"notComputed": {"cause"}}.
pub fn what_if_json(input: &Input, extra: &[String], w: &WhatIf) -> Result<String, String> {
    Ok(crate::json_text(&match what_if_input(input, extra, w)? {
        Ok(x) => serde_json::json!({"input": x.to_json(extra)}),
        Err(c) => serde_json::json!({"notComputed": {"cause": c}}),
    }))
}

/// Runs `f` and maps an InputError to text (the binding's errors).
pub fn input_err(e: InputError) -> String {
    e.to_string()
}

