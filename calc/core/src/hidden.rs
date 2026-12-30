//! Facts against an opponent's hidden spread [C11] (U11; decisions.md, "Made during build", rows "Phase 3 bucket
//! statements and ruling out" and "Phase 3 hidden spreads: the guesses, the guaranteed range and narrowing (U11)").
//!
//! In the player's view an opponent's Pokémon has no stats, spread or exact HP (engine/src/calc/state.js), so the
//! plain damage answer for a pair with it is 'not computed' (damage::CAUSE_STATS_UNKNOWN). This module computes
//! those pairs over spread guesses, each guess a spread set on the hidden Pokémon of an otherwise unchanged input
//! (its stats derived with the Champions stat formula; its HP stays the percentage shown):
//!
//!   - the **guaranteed range** over every legal spread and nature (`range`): the lowest and highest value of
//!     every roll (and every critical-hit roll; and, when the target's exact HP is known, every value after the
//!     damage step) over every legal spread. How (track.rs records which stats each computation read):
//!       * the stats read only as the damage formula's attack or defence number (calculateStat) move every value
//!         one way, so the extremes are at the corners of the box of each read stat's legal lowest and highest
//!         value (0 Stat Points with a lowering nature, 32 with a raising one); the corners are evaluated until
//!         no corner reads a stat outside the box. One stat read: exactly the range over the legal spreads; two
//!         (Foul Play's attack and defence): a range that contains it;
//!       * a stat read anywhere else (a choice between categories, speed, a power callback): every legal value of
//!         that one stat is evaluated; two or more such stats, or the spread read whole: 'not computed';
//!   - the **bucket values** (`buckets`): each bucket's representative spread (the batch of 10-20 guesses), and
//!     for a target whose HP is shown as a percentage, the values after the damage step at every HP the
//!     percentage allows for that spread (`band`);
//!   - **narrowing** (`narrow_hit`): which buckets still have a member spread consistent with one observed hit.
//!     A member is contradicted only when it is computed exactly and the observation is none of its values;
//!     a member 'not computed' is kept.
//!
//! The hidden Pokémon is the request's attacker or target on the viewer's opponent's side whose stats are not in
//! the input. Its stats are not derived from its spread (so every guess is 'not computed') when it is transformed,
//! has Power Trick or Power Shift, or a sheet holds Power Split, Guard Split or Speed Swap (they change stored
//! stats in battle, and the input does not record it).

use crate::damage;
use crate::input::{self, opt_sym, FxBuild, Input, InputError, Mon, Spread, StatTable, Stats, Sym};
use crate::{battle, dex, track, Accuracy, DamageOut, Kind, Request, Rolls};
use serde_json::{json, Value};
use std::cell::RefCell;
use std::collections::HashMap;
use std::rc::Rc;
use std::sync::{Arc, RwLock};

// ---------------------------------------------------------------------------------------------------------
// Stats from a spread

/// The Champions statModify (data/mods/champions/scripts.ts; this format has no level clause mod): HP = base +
/// Stat Points + 75; another stat = base + Stat Points + 20, then the nature (tr(tr(stat * 110, 16) / 100) raised,
/// x 90 lowered). `plus` / `minus`: stat indices (hp atk def spa spd spe), -1 for none.
pub fn stat_value(base: i32, sp: i32, i: usize, plus: i8, minus: i8) -> i32 {
    if i == 0 {
        return base + sp + 75;
    }
    // a base stat and Stat Points are never negative, so whole numbers give what the doubles give
    let s = (base + sp + 20) as u32;
    let percent = if plus as usize == i { 110 } else if minus as usize == i { 90 } else { return s as i32 };
    ((s * percent) % (1 << 16) / 100) as i32
}

/// Every stat (hp atk def spa spd spe) of a species with a spread; None for an unknown species or nature.
pub fn spread_stats(species: Sym, nature: Sym, sp: &[i32; 6]) -> Option<[i32; 6]> {
    let data = dex::species_data(stats_species_id(species))?;
    let (plus, minus) = dex::nature(nature)?;
    let mut out = [0; 6];
    for i in 0..6 {
        out[i] = stat_value(data.base[i], sp[i], i, plus, minus);
    }
    if Some(species) == opt_sym!("shedinja") {
        out[0] = 1; // species.maxHP
    }
    Some(out)
}

pub const SP_MAX: i32 = 32;
pub const SP_TOTAL: i32 = 66;

/// A stat's lowest and highest legal value (0 Stat Points with a lowering nature, 32 with a raising one).
pub fn legal_extremes(base: i32, i: usize) -> (i32, i32) {
    if i == 0 {
        return (stat_value(base, 0, 0, -1, -1), stat_value(base, SP_MAX, 0, -1, -1));
    }
    let other = if i == 1 { 2 } else { 1 } as i8;
    (stat_value(base, 0, i, other, i as i8), stat_value(base, SP_MAX, i, i as i8, other))
}

/// Every legal value of one stat (other than HP): Stat Points 0..32 under a raising, neutral or lowering nature.
pub fn legal_values(base: i32, i: usize) -> Vec<i32> {
    let other = if i == 1 { 2 } else { 1 } as i8;
    let mut v = Vec::new();
    for sp in 0..=SP_MAX {
        v.push(stat_value(base, sp, i, -1, -1));
        v.push(stat_value(base, sp, i, i as i8, other));
        v.push(stat_value(base, sp, i, other, i as i8));
    }
    v.sort_unstable();
    v.dedup();
    v
}

/// The HP Showdown shows to the other player: floor(100 hp / maxhp), at least 1 while standing, and the colour
/// mark it adds at 20 ('y' above a fifth, else 'r') and 50 ('g' above half, else 'y'): 0 none, 1 y, 2 r, 3 g.
pub fn shown(hp: i64, maxhp: i64) -> (i64, u8) {
    if hp <= 0 {
        return (0, 0);
    }
    let pct = ((100 * hp) as f64 / maxhp as f64).floor() as i64;
    let pct = if pct == 0 { 1 } else { pct };
    let mark = if pct == 20 {
        if hp * 5 > maxhp { 1 } else { 2 }
    } else if pct == 50 {
        if hp * 2 > maxhp { 3 } else { 1 }
    } else {
        0
    };
    (pct, mark)
}

/// The HPs a Pokémon with this max HP can have while the shown percentage and mark are these (`shown` turned round;
/// they lie next to each other).
pub fn band(maxhp: i64, pct: i64, mark: u8) -> std::ops::RangeInclusive<i64> {
    const NONE: std::ops::RangeInclusive<i64> = 1..=0;
    if pct <= 0 || maxhp <= 0 {
        return NONE;
    }
    // floor(100 hp / maxhp) == pct, or 0 shown as 1. From 300 max HP on, 1% leaves out the lowest HPs (HP 1 at 300 to
    // 399, Regidrago's), as the approved calculator does: its search starts at floor(pct maxhp / 100) - 1.
    let first = |p: i64| (p * maxhp + 99) / 100;
    let mut lo = if pct == 1 { (maxhp / 100 - 1).max(1) } else { first(pct) };
    let mut hi = (first(pct + 1) - 1).min(maxhp);
    match (pct, mark) {
        (20, 1) => lo = lo.max(maxhp / 5 + 1),
        (20, 2) => hi = hi.min(maxhp / 5),
        (50, 3) => lo = lo.max(maxhp / 2 + 1),
        (50, 1) => hi = hi.min(maxhp / 2),
        (20 | 50, _) => return NONE,
        (_, 0) => {}
        _ => return NONE,
    }
    lo..=hi
}

pub fn mark_code(sym: Sym) -> u8 {
    match sym.text(&[]) {
        "y" => 1,
        "r" => 2,
        "g" => 3,
        _ => 0,
    }
}

// ---------------------------------------------------------------------------------------------------------
// The bucket table (data/bucket-table.json.gz, loaded by the binding from engine/src/calc/odds.js)

#[derive(Clone, Debug)]
pub struct Member {
    pub nature: Sym,
    pub sp: [i32; 6],
}

#[derive(Clone, Debug)]
pub struct Bucket {
    pub weight: f64,
    /// the representative's index in `members`
    pub rep: usize,
    pub members: Vec<Member>,
}

#[derive(Debug)]
pub struct Table {
    pub sha256: String,
    pub rows: HashMap<String, Vec<Bucket>>,
    /// `row_stats` of the rows, for the last species asked for
    stats: HashMap<String, RwLock<Vec<(Sym, Arc<RowStats>)>>>,
}

/// How many species a row's stats are kept for: a row's Pokémon has a few formes at most, and a check may ask for every species.
pub const SPECIES_KEPT: usize = 6;

/// A row's spreads as stats of a species (hp atk def spa spd spe).
#[derive(Debug)]
pub struct RowStats {
    /// each bucket's representative
    pub reps: Vec<[i32; 6]>,
    /// each bucket's members
    members: Vec<Vec<[i32; 6]>>,
    /// how many different stats each bucket's members have, and those one after the other, in ascending order (`narrow_order`)
    pub different: (Vec<u32>, Vec<i32>),
}

static TABLE: RwLock<Option<Arc<Table>>> = RwLock::new(None);

fn parse_spread(text: &str) -> Result<Member, String> {
    let (n, rest) = text.split_once(':').ok_or_else(|| format!("bucket table: spread {text}"))?;
    let nature = input::sym_of(n).filter(|s| s.0 > 0 && dex::nature(*s).is_some())
        .ok_or_else(|| format!("bucket table: unknown nature in {text}"))?;
    let parts: Vec<i32> = rest.split('/').map(|x| x.parse::<i32>()).collect::<Result<_, _>>()
        .map_err(|_| format!("bucket table: spread {text}"))?;
    if parts.len() != 6 {
        return Err(format!("bucket table: spread {text}"));
    }
    let mut sp = [0; 6];
    sp.copy_from_slice(&parts);
    Ok(Member { nature, sp })
}

/// Loads the bucket table (its JSON text); the same table again is a no-op, a different one replaces it.
pub fn load_table(json_text: &str) -> Result<usize, String> {
    let v: Value = serde_json::from_str(json_text).map_err(|e| format!("bucket table: {e}"))?;
    let sha = v["stats_table_sha256"].as_str().unwrap_or("").to_string();
    if let Some(t) = TABLE.read().unwrap().as_ref() {
        if t.sha256 == sha && !sha.is_empty() {
            return Ok(t.rows.len());
        }
    }
    let rows_v = v["rows"].as_object().ok_or("bucket table: no rows")?;
    let mut rows = HashMap::new();
    for (name, bs) in rows_v {
        let mut buckets = Vec::new();
        for b in bs.as_array().ok_or("bucket table: a row is not a list")? {
            let members_v = b["members"].as_array().ok_or("bucket table: no members")?;
            let rep_text = b["rep"].as_str().ok_or("bucket table: no rep")?;
            let mut members = Vec::with_capacity(members_v.len());
            let mut rep = None;
            for (i, m) in members_v.iter().enumerate() {
                let t = m.as_str().ok_or("bucket table: a member is not text")?;
                if t == rep_text {
                    rep = Some(i);
                }
                members.push(parse_spread(t)?);
            }
            let rep = rep.ok_or_else(|| format!("bucket table: {name}: the rep is not a member"))?;
            let weight = b["weight"].as_f64().ok_or("bucket table: no weight")?;
            buckets.push(Bucket { weight, rep, members });
        }
        rows.insert(name.clone(), buckets);
    }
    let n = rows.len();
    let stats = rows.keys().map(|name| (name.clone(), RwLock::default())).collect();
    *TABLE.write().unwrap() = Some(Arc::new(Table { sha256: sha, rows, stats }));
    Ok(n)
}

pub fn table() -> Result<Arc<Table>, String> {
    TABLE.read().unwrap().clone().ok_or_else(|| "the bucket table is not loaded".to_string())
}

// ---------------------------------------------------------------------------------------------------------
// The hidden Pokémon and the guesses

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Role {
    Attacker,
    Target,
}

#[derive(Clone, Copy, Debug)]
pub struct Hidden {
    pub side: usize,
    pub index: usize,
    pub role: Role,
}

fn sheet_index(input: &Input, s: usize, pos: usize) -> Option<usize> {
    match battle::side(input, s).active.get(pos) {
        Some(Some(i)) if *i >= 0 => Some(*i as usize),
        _ => None,
    }
}

fn mon(input: &Input, s: usize, k: usize) -> &Mon {
    &battle::side(input, s).mons[k]
}

fn mon_mut(input: &mut Input, s: usize, k: usize) -> &mut Mon {
    if s == 0 {
        &mut input.sides.p1.mons[k]
    } else {
        &mut input.sides.p2.mons[k]
    }
}

pub const CAUSE_TRANSFORMED: &str = "the hidden Pokemon is transformed: its stats are copied, not its spread's";
pub const CAUSE_STAT_SWAP: &str = "the hidden Pokemon has Power Trick or Power Shift: its stored stats are swapped";
pub const CAUSE_STAT_MOVES: &str = "a sheet holds Power Split, Guard Split or Speed Swap, which change stored stats";
pub const CAUSE_BOTH_HIDDEN: &str = "both the attacker and the target have hidden spreads";
pub const CAUSE_NO_SPECIES: &str = "the hidden Pokemon's species is not in the pinned data";

/// The species whose base stats a guess uses: the Pokémon's own, or, for a cosmetic forme (Vivillon-Marine, ...),
/// whose pinned entry has no data because Showdown gives it its base species' data, its base species.
pub fn stats_species(m: &crate::input::Mon) -> Sym {
    stats_species_id(m.species_id)
}

pub fn stats_species_id(id: Sym) -> Sym {
    if dex::species_data(id).is_some() { id } else { dex::cosmetic_base(id).unwrap_or(id) }
}

/// The hidden Pokémon of a request (None when neither the attacker nor the target is hidden).
pub fn find_hidden(input: &Input, req: &Request) -> Result<Option<Hidden>, String> {
    let viewer = if input.side.text(&[]) == "p2" { 1 } else { 0 };
    let hidden = |role: Role, (s, pos): (usize, usize)| {
        let index = sheet_index(input, s, pos).filter(|&k| s != viewer && mon(input, s, k).stats.is_none())?;
        Some(Hidden { side: s, index, role })
    };
    match (hidden(Role::Attacker, req.attacker), hidden(Role::Target, req.target)) {
        (Some(_), Some(_)) => Err(CAUSE_BOTH_HIDDEN.to_string()),
        (a, t) => Ok(a.or(t)),
    }
}

fn stat_moves_on_sheets(input: &Input) -> bool {
    let ids = const { [opt_sym!("powersplit"), opt_sym!("guardsplit"), opt_sym!("speedswap")] };
    [&input.sides.p1, &input.sides.p2].iter().any(|sd| sd.mons.iter().any(|m| m.moves.iter().any(|x| ids.contains(&Some(*x)))))
}

/// Why the hidden Pokémon's stats cannot be derived from a spread, if they cannot.
pub fn guess_blocker(input: &Input, h: &Hidden) -> Option<&'static str> {
    let m = mon(input, h.side, h.index);
    if m.transformed {
        return Some(CAUSE_TRANSFORMED);
    }
    for v in [opt_sym!("powertrick"), opt_sym!("powershift")] {
        if v.map_or(false, |id| battle::has_volatile(m, id)) {
            return Some(CAUSE_STAT_SWAP);
        }
    }
    if stat_moves_on_sheets(input) {
        return Some(CAUSE_STAT_MOVES);
    }
    if dex::species_data(stats_species(m)).is_none() {
        return Some(CAUSE_NO_SPECIES);
    }
    None
}

/// An input whose hidden Pokémon takes one guessed spread at a time. `set` writes every field a guess can have, so one
/// Guesser serves any number of requests on its input against the same hidden Pokémon.
pub struct Guesser {
    pub input: Input,
    pub hidden: Hidden,
    species: Sym,
    /// why the hidden Pokémon's stats cannot be derived from a spread (`guess_blocker`)
    pub blocker: Option<&'static str>,
    /// the five stats of every other Pokémon of the input that has them
    others: Vec<[i32; 5]>,
    /// `damage::rows_clear` of the input (no row is about a spread)
    clear: bool,
    /// each stat's lowest and highest legal value for the hidden Pokémon (hp atk def spa spd spe), when its species is known
    legal: Option<[(i32, i32); 6]>,
    /// whether the guess set is the lowest legal value of every stat, without an HP
    at_lows: bool,
}

/// The lowest (`high` false) or the highest legal value of every stat.
fn legal_ends(legal: &[(i32, i32); 6], high: bool) -> [i32; 6] {
    legal.map(|(lo, hi)| if high { hi } else { lo })
}

pub fn stats_of(s: &[i32; 6]) -> Stats {
    Stats { atk: s[1], def: s[2], spa: s[3], spd: s[4], spe: s[5] }
}

fn five_of(s: &Stats) -> [i32; 5] {
    [s.atk, s.def, s.spa, s.spd, s.spe]
}

impl Guesser {
    pub fn new(input: &Input, hidden: Hidden) -> Self {
        Self::with(input, hidden, damage::rows_clear(input))
    }

    /// One for another hidden Pokémon of the same `input`.
    pub fn beside(&self, input: &Input, hidden: Hidden) -> Self {
        Self::with(input, hidden, self.clear)
    }

    fn with(input: &Input, h: Hidden, clear: bool) -> Self {
        let species = stats_species(mon(input, h.side, h.index));
        let mut others = Vec::with_capacity(12);
        for s in 0..2 {
            for (k, m) in battle::side(input, s).mons.iter().enumerate() {
                if let (false, Some(st)) = ((s, k) == (h.side, h.index), &m.stats) {
                    others.push(five_of(st));
                }
            }
        }
        let legal = dex::species_data(species).map(|d| std::array::from_fn(|i| legal_extremes(d.base[i], i)));
        Guesser { input: input.clone(), hidden: h, species, blocker: guess_blocker(input, &h), others, clear, legal, at_lows: false }
    }

    /// Whether its hidden Pokémon is this one (whatever its role).
    pub fn is_of(&self, h: Hidden) -> bool {
        (self.hidden.side, self.hidden.index) == (h.side, h.index)
    }

    /// Whether another Pokémon's five stats are all legal for the hidden one (`mistaken` of some guess).
    fn mistakable(&self) -> bool {
        let legal = |five: &[i32; 5]| self.legal.is_none_or(|l| five.iter().zip(&l[1..]).all(|(v, (lo, hi))| (lo..=hi).contains(&v)));
        self.others.iter().any(legal)
    }

    /// Whether another Pokémon's five stats could be a corner of the legal ones (`mistaken` of some corner).
    fn mistaken_corner(&self, legal: &[(i32, i32); 6]) -> bool {
        self.others.iter().any(|five| five.iter().zip(&legal[1..]).all(|(&v, &(lo, hi))| v == lo || v == hi))
    }

    /// The stats of a spread on this Pokémon (hp atk def spa spd spe), or None for an unknown nature.
    pub fn stats_for(&self, m: &Member) -> Option<[i32; 6]> {
        spread_stats(self.species, m.nature, &m.sp)
    }

    /// Sets a guess: spread and stats (and, when given, an exact HP and max HP).
    pub fn set(&mut self, nature: Sym, sp: &[i32; 6], all: &[i32; 6], hp: Option<(i64, i64)>) {
        self.at_lows = false;
        let m = mon_mut(&mut self.input, self.hidden.side, self.hidden.index);
        let t = |a: &[i32; 6]| StatTable { hp: a[0], atk: a[1], def: a[2], spa: a[3], spd: a[4], spe: a[5] };
        m.spread = Some(Spread { nature, evs: t(sp), ivs: t(&[31; 6]) });
        m.stats = Some(stats_of(all));
        match hp {
            Some((h, mx)) => {
                m.hp = Some(h as i32);
                m.maxhp = Some(mx as i32);
            }
            None => {
                m.hp = None;
                m.maxhp = None;
            }
        }
    }

    /// One computation under the current guess: the answer and what it read (track.rs). The answer keeps its
    /// `dealt_plan` only when nothing before the damage step read the guessed Pokémon's exact HP: its values before that
    /// step are then the same for every HP the shown percentage allows, and the plan gives the values after it.
    pub fn eval_reads(&self, extra: &[String], req: &Request) -> Result<(DamageOut, track::Reads), InputError> {
        self.tracked(|| damage::damage(&self.input, extra, req))
    }

    fn tracked(&self, compute: impl FnOnce() -> Result<DamageOut, InputError>) -> Result<(DamageOut, track::Reads), InputError> {
        let m = mon(&self.input, self.hidden.side, self.hidden.index);
        let guess = m.stats.clone().expect("a guess is set");
        track::begin(&guess);
        let out = compute();
        let reads = track::end();
        let mut out = out?;
        if reads.exact_hp {
            out.dealt_plan = None;
        }
        Ok((out, reads))
    }

    /// Whether another Pokémon has this guess's five stats: what a computation reads of it is then recorded as read of the
    /// hidden one (track.rs), so the read mask is no other guess's, and the answer stands for no other guess.
    fn mistaken(&self, five: &[i32; 5]) -> bool {
        self.others.contains(five)
    }

    /// Sets stats only (the guaranteed range's corners): the spread is a neutral one with no Stat Points, which
    /// nothing reads unless it reads the spread whole (recorded as ALL, which makes the range 'not computed').
    pub fn set_stats(&mut self, all: &[i32; 6]) {
        let neutral = opt_sym!("Serious").unwrap_or(Sym::EMPTY);
        self.set(neutral, &[0; 6], all, None);
    }
}

// ---------------------------------------------------------------------------------------------------------
// (U12, check 3.7) Each distinct case once within one call

/// One computed hit that other guesses repeat with their own attack and defence numbers (damage.rs `Formula`), instead
/// of computing it whole again: the computation takes the same path for every guess when it read the hidden Pokémon's
/// stats only as those two numbers, and its HP only in the damage step (or has the same HP). So the answer and the read
/// mask are the ones a computation of its own would give.
#[derive(Default)]
struct Template(Vec<Hit>);

struct Hit {
    formulas: Box<damage::Formulas>,
    type_mod: Option<i32>,
    accuracy: Option<Accuracy>,
    /// the answer's `dealt_plan`
    plan: Option<damage::DealtPlan>,
    reads: track::Reads,
    /// its guess's HP and max HP: the only ones it stands for when it read them before the damage step
    hp: (Option<i32>, Option<i32>),
}

impl Template {
    /// The answer for the guess set on `g` and what it read, repeated or computed.
    fn eval(&mut self, g: &Guesser, extra: &[String], req: &Request) -> Result<(Rc<DamageOut>, track::Reads), InputError> {
        let m = mon(&g.input, g.hidden.side, g.hidden.index);
        let stats = m.stats.as_ref().expect("a guess is set");
        if let Some(hit) = self.find(g, stats, (m.hp, m.maxhp)) {
            return Ok((Rc::new(hit.repeat(g.hidden.role, stats, (m.hp, m.maxhp))), hit.reads));
        }
        let (mut out, reads) = g.eval_reads(extra, req)?;
        self.learn(g, &mut out, &reads);
        Ok((Rc::new(out), reads))
    }

    /// Keeps a hit computed for the guess set on `g`, when other guesses can repeat it (it takes the answer's formulas).
    fn learn(&mut self, g: &Guesser, out: &mut DamageOut, reads: &track::Reads) {
        if let Some(formulas) = out.formulas.take() {
            let m = mon(&g.input, g.hidden.side, g.hidden.index);
            let stats = m.stats.as_ref().expect("a guess is set");
            // everything it read of the hidden Pokémon is the two numbers' stats
            let numbers = formulas.states.iter().flat_map(|f| [&f.attack, &f.defense]);
            let of_target = g.hidden.role == Role::Target;
            let mask = numbers.filter(|n| n.of_target == of_target).fold(0, |bits, n| bits | track::bit(n.stored));
            if reads.mask == mask && !reads.derived && !g.mistaken(&five_of(stats)) {
                self.0.push(Hit { formulas, type_mod: out.type_mod, accuracy: out.accuracy, plan: out.dealt_plan,
                    reads: *reads, hp: (m.hp, m.maxhp) });
            }
        }
    }

    /// The hit that stands for a guess with these stats, HP and max HP.
    fn find(&self, g: &Guesser, stats: &Stats, hp: (Option<i32>, Option<i32>)) -> Option<&Hit> {
        self.stands(hp).filter(|_| !g.mistaken(&five_of(stats))).map(|i| &self.0[i])
    }

    /// Which hit has the values of a guess with this HP and max HP, whatever its stats. (Another Pokémon with the guess's
    /// stats changes what is recorded as read, never the values.)
    fn stands(&self, hp: (Option<i32>, Option<i32>)) -> Option<usize> {
        self.0.iter().position(|x| {
            !x.reads.exact_hp || x.hp == hp || x.reads.hp_power.is_some_and(|p| crate::handlers::moves::same_hp_power(p, x.hp, hp))
        })
    }
}

impl Hit {
    /// The lowest and the highest value over the corners of the stats it reads.
    fn range(&self, role: Role, legal: &[(i32, i32); 6]) -> Option<Range> {
        let (low, high) = (stats_of(&legal_ends(legal, false)), stats_of(&legal_ends(legal, true)));
        let [plain, crit] = self.formulas.states.each_ref().map(|f| f.span(role == Role::Target, &low, &high));
        let (plain, crit) = (plain?, crit?);
        // the damage step keeps the values in order
        let dealt = if role == Role::Attacker {
            self.dealt_ends(plain).ok()?.zip(self.dealt_ends(crit).ok()?).map(|(p, c)| (p[0], p[1], c[0], c[1]))
        } else {
            None
        };
        Some(Range { kind: Kind::Damage, lo: plain[0], hi: plain[1], crit_lo: crit[0], crit_hi: crit[1], dealt, type_mod: self.type_mod,
            accuracy: self.accuracy, method: Method { stats: self.reads.mask, every_value: false, every_hp: false },
            evaluations: 1 << (self.reads.mask & track::STAT_BITS).count_ones() })
    }

    /// The lowest and the highest value alone, of one critical-hit state.
    fn ends(&self, role: Role, stats: &Stats, crit: bool) -> [i64; 2] {
        self.formulas.states[crit as usize].ends(role == Role::Target, stats)
    }

    /// `ends` of an attacker's hit after the damage step, when the target's HP is in the input.
    fn dealt_ends(&self, mut ends: [i64; 2]) -> Result<Option<[i64; 2]>, String> {
        let (Some(hp), maxhp) = self.formulas.target_hp else { return Ok(None) };
        self.formulas.plan.deal(&mut ends, hp as i64, maxhp.map(i64::from))?;
        Ok(Some(ends))
    }

    /// The answer for a guess: its values, and those after the damage step on the hidden target's HP, when the guess has
    /// one, or on the target's own.
    fn repeat(&self, role: Role, stats: &Stats, guess_hp: (Option<i32>, Option<i32>)) -> DamageOut {
        let [rolls, crit_rolls] = self.formulas.states.each_ref().map(|f| f.rolls(role == Role::Target, stats));
        // (an HP read before the damage step is the guess's own, which that read may have changed: Volt Absorb's heal)
        let hp = if role == Role::Target && !self.reads.exact_hp { guess_hp } else { self.formulas.target_hp };
        match self.formulas.plan.dealt_at(&rolls, hp).and_then(|d| Ok((d, self.formulas.plan.dealt_at(&crit_rolls, hp)?))) {
            Ok((dealt, crit_dealt)) => DamageOut { kind: Kind::Damage, rolls, crit_rolls, type_mod: self.type_mod,
                accuracy: self.accuracy, not_computed: None, dealt, crit_dealt, dealt_plan: self.plan, formulas: None },
            Err(cause) => DamageOut::not_computed(&cause),
        }
    }
}

/// The guesses of one pair (the guaranteed range's points and the bucket values, with every HP of a band) often
/// agree on every stat a computation reads: a physical hit on the hidden Pokémon reads only its Defence, so every
/// guess with the same Defence (and the same HP, when set) gives the same answer. By track.rs's rule (two guesses
/// that agree on every stat a computation read give it the same answer), each such case is computed once per call
/// and its answer reused for the other guesses of the same call: the rule narrow_hit already uses. A computation
/// that read the spread whole (Stance Change: `track::ALL`) is never reused. Lives only for one call (one pair of
/// one decision): nothing is kept from one call or decision to the next.
pub struct Memo {
    entries: Vec<(u8, HashMap<MemoKey, Rc<DamageOut>, FxBuild>)>,
    template: Template,
}

type MemoKey = ([i32; 5], Option<i32>, Option<i32>);

fn masked5(mask: u8, five: &[i32; 5]) -> [i32; 5] {
    let mut k = [0; 5];
    for j in 0..5 {
        if mask & (1 << j) != 0 {
            k[j] = five[j];
        }
    }
    k
}

impl Memo {
    pub fn new() -> Self {
        Memo { entries: Vec::new(), template: Template::default() }
    }

    /// Computes the first guess of a pair, set on `g`: as the hit the others repeat, without its own values, when they can.
    fn start(&mut self, g: &Guesser, extra: &[String], req: &Request) -> Result<(), InputError> {
        let (mut out, reads) = g.tracked(|| damage::damage_formulas(&g.input, extra, req, g.clear))?;
        if out.formulas.is_some() {
            self.template.learn(g, &mut out, &reads);
        } else {
            self.keep(g, Rc::new(out), reads.mask);
        }
        Ok(())
    }

    /// The answer for the guess set on `g` and what it read, computed, repeated (`Template`) or reused (see above).
    pub fn eval(&mut self, g: &Guesser, extra: &[String], req: &Request) -> Result<(Rc<DamageOut>, u8), InputError> {
        let m = mon(&g.input, g.hidden.side, g.hidden.index);
        let s = m.stats.as_ref().expect("a guess is set");
        let five = five_of(s);
        let (hp, maxhp) = (m.hp, m.maxhp);
        for (mask, map) in &self.entries {
            if let Some(v) = map.get(&(masked5(*mask, &five), hp, maxhp)) {
                return Ok((v.clone(), *mask));
            }
        }
        let (o, reads) = self.template.eval(g, extra, req)?;
        self.keep(g, o.clone(), reads.mask);
        Ok((o, reads.mask))
    }

    /// The computation without an HP that read none of the hidden Pokémon's stats, when there was one: it is every guess's.
    fn statless(&self) -> Option<&DamageOut> {
        self.entries.iter().find(|x| x.0 == 0).and_then(|(_, map)| map.get(&([0; 5], None, None))).map(|o| &**o)
    }

    fn keep(&mut self, g: &Guesser, o: Rc<DamageOut>, mask: u8) {
        let m = mon(&g.input, g.hidden.side, g.hidden.index);
        let five = five_of(m.stats.as_ref().expect("a guess is set"));
        if mask & track::ALL == 0 {
            let key = (masked5(mask, &five), m.hp, m.maxhp);
            match self.entries.iter_mut().find(|(mk, _)| *mk == mask) {
                Some((_, map)) => {
                    map.insert(key, o);
                }
                None => self.entries.push((mask, HashMap::from_iter([(key, o)]))),
            }
        }
    }
}

// ---------------------------------------------------------------------------------------------------------
// The guaranteed range

#[derive(Clone, Debug, PartialEq)]
pub struct Range {
    pub kind: Kind,
    pub lo: i64,
    pub hi: i64,
    pub crit_lo: i64,
    pub crit_hi: i64,
    /// the values after the damage step (the target's exact HP known), else None
    pub dealt: Option<(i64, i64, i64, i64)>,
    pub type_mod: Option<i32>,
    pub accuracy: Option<Accuracy>,
    /// how, for the report
    pub method: Method,
    pub evaluations: usize,
}

/// How a range was worked out.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Method {
    /// the stats read (track.rs bits), and whether every legal value of them was tried, not only the corners
    pub stats: u8,
    pub every_value: bool,
    pub every_hp: bool,
}

impl std::fmt::Display for Method {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        let stats = bits_to_stats(self.stats).iter().map(|&i| STAT_NAMES[i]).collect::<Vec<_>>().join("+");
        match (self.every_value, stats.is_empty()) {
            (true, _) => write!(f, "every value of {stats}")?,
            (false, true) => f.write_str("no stat read")?,
            (false, false) => write!(f, "corners of {stats}")?,
        }
        f.write_str(if self.every_hp { ", every legal HP" } else { "" })
    }
}

const STAT_NAMES: [&str; 6] = ["hp", "atk", "def", "spa", "spd", "spe"];
const MAX_ROUNDS: usize = 6;

fn bits_to_stats(mask: u8) -> Vec<usize> {
    let mut v = Vec::new();
    for (i, b) in [track::ATK, track::DEF, track::SPA, track::SPD, track::SPE].iter().enumerate() {
        if mask & b != 0 {
            v.push(i + 1);
        }
    }
    v
}

struct Acc {
    outs: Vec<Rc<DamageOut>>,
    mask: u8,
}

fn summarize(acc: &Acc, method: Method) -> Result<Range, String> {
    let first = &acc.outs[0];
    for o in &acc.outs {
        if let Some(c) = &o.not_computed {
            return Err(c.clone());
        }
        if o.kind != first.kind {
            return Err("the hidden spread changes whether the move deals damage".to_string());
        }
        if o.type_mod != first.type_mod || o.accuracy != first.accuracy {
            return Err("the hidden spread changes the type multiplier or the accuracy".to_string());
        }
    }
    let mut r = Range { kind: first.kind, lo: 0, hi: 0, crit_lo: 0, crit_hi: 0, dealt: None, type_mod: first.type_mod,
        accuracy: first.accuracy, method, evaluations: acc.outs.len() };
    if first.kind == Kind::Damage {
        let all = |f: &dyn Fn(&DamageOut) -> &Rolls| -> (i64, i64) {
            let mut lo = i64::MAX;
            let mut hi = i64::MIN;
            for o in &acc.outs {
                for &v in f(o).iter() {
                    lo = lo.min(v);
                    hi = hi.max(v);
                }
            }
            (lo, hi)
        };
        (r.lo, r.hi) = all(&|o| &o.rolls);
        (r.crit_lo, r.crit_hi) = all(&|o| &o.crit_rolls);
        if acc.outs.iter().all(|o| !o.dealt.is_empty()) {
            let (a, b) = all(&|o| &o.dealt);
            let (c, d) = all(&|o| &o.crit_dealt);
            r.dealt = Some((a, b, c, d));
        }
    }
    Ok(r)
}

/// The guaranteed range over every legal spread of the hidden Pokémon (see the module header). When the answer needs
/// the hidden Pokémon's exact HP (a base power from the user's or the target's HP), every legal max HP is tried
/// with every HP its shown percentage allows, at each corner.
pub fn range(input: &Input, extra: &[String], req: &Request, h: Hidden) -> Result<Range, String> {
    range_with(&mut Guesser::new(input, h), extra, req, &mut Memo::new())
}

/// `range` with the call's Guesser and Memo (the range and the bucket values of one pair share them).
pub fn range_with(g: &mut Guesser, extra: &[String], req: &Request, memo: &mut Memo) -> Result<Range, String> {
    let h = g.hidden;
    if let Some(c) = g.blocker {
        return Err(c.to_string());
    }
    let ext = g.legal.ok_or(CAUSE_NO_SPECIES)?;
    let lows = legal_ends(&ext, false);
    if !g.at_lows {
        g.set_stats(&lows);
        g.at_lows = true;
    }
    memo.start(g, extra, req).map_err(|e| e.to_string())?;
    if let Some(r) = memo.template.range(g, &ext) {
        return Ok(r);
    }
    let base = dex::species_data(g.species).ok_or(CAUSE_NO_SPECIES)?.base;
    let hm = mon(&g.input, h.side, h.index);
    let (pct, mark) = (hm.hp_percent.unwrap_or(0) as i64, mark_code(hm.hp_mark));
    let hp_cause = if h.role == Role::Attacker { crate::handlers::moves::CAUSE_ATTACKER_HP } else { crate::handlers::moves::CAUSE_TARGET_HP };
    let mut hp_pairs: Vec<Option<(i64, i64)>> = vec![None];
    let mut known: u8 = 0;
    let mut rounds = 0;
    'outer: while rounds < MAX_ROUNDS {
        rounds += 1;
        let stats = bits_to_stats(known);
        let mut acc = Acc { outs: Vec::new(), mask: 0 };
        let other = known & (track::OTHER | track::ALL) != 0;
        if known & track::ALL != 0 {
            return Err("guaranteed range: the hidden Pokemon's spread is read whole (Stance Change)".to_string());
        }
        let points: Vec<[i32; 6]>;
        if !other {
            // corners of the box of the read stats
            points = (0..(1u32 << stats.len())).map(|c| {
                let mut s = lows;
                for (j, &i) in stats.iter().enumerate() {
                    if c & (1 << j) != 0 {
                        s[i] = ext[i].1;
                    }
                }
                s
            }).collect();
        } else {
            if stats.len() > 1 {
                return Err(format!("guaranteed range: {} stats of the hidden Pokemon are read outside the damage \
                    formula's attack and defence numbers", stats.len()));
            }
            let i = stats[0];
            points = legal_values(base[i], i).into_iter().map(|v| {
                let mut s = lows;
                s[i] = v;
                s
            }).collect();
        }
        for s in &points {
            for hp in &hp_pairs {
                let mut s2 = *s;
                if let Some((_, m)) = hp {
                    s2[0] = *m as i32;
                }
                let neutral = opt_sym!("Serious").unwrap_or(Sym::EMPTY);
                g.set(neutral, &[0; 6], &s2, *hp);
                let (o, m) = memo.eval(g, extra, req).map_err(|e| e.to_string())?;
                if hp_pairs.len() == 1 && hp_pairs[0].is_none() && o.not_computed.as_deref() == Some(hp_cause) {
                    // the exact HP is needed: every legal max HP, every HP the shown percentage allows
                    let mut pairs = Vec::new();
                    for mx in ext[0].0..=ext[0].1 {
                        for hh in band(mx as i64, pct, mark) {
                            pairs.push(Some((hh, mx as i64)));
                        }
                    }
                    if pairs.is_empty() {
                        return Err(hp_cause.to_string());
                    }
                    if let Some(r) = memo.template.range_of_powers(g, extra, req, &ext, &pairs).map_err(|e| e.to_string())? {
                        return Ok(r);
                    }
                    hp_pairs = pairs;
                    rounds = 0;
                    continue 'outer;
                }
                acc.mask |= m;
                acc.outs.push(o);
            }
        }
        let method = Method { stats: known & track::STAT_BITS, every_value: other, every_hp: hp_pairs[0].is_some() };
        let all = acc.mask | known;
        if all == known && !acc.outs.is_empty() {
            return summarize(&acc, method);
        }
        known = all;
    }
    Err("guaranteed range: the stats read kept changing".to_string())
}

impl Template {
    /// The guaranteed range when the hit's formula gives it: what `range_with` finds at the corners of the stats read
    /// (every corner reads those same stats, so one round of them is enough).
    fn range(&self, g: &Guesser, legal: &[(i32, i32); 6]) -> Option<Range> {
        let hit = self.0.first().filter(|x| x.hp == (None, None))?;
        if g.mistaken_corner(legal) {
            return None;
        }
        hit.range(g.hidden.role, legal)
    }

    /// The range of an attacker's hit whose base power comes from its hidden HP: at every one of `pairs` (HP, max HP),
    /// with one computation for each power they give.
    fn range_of_powers(&mut self, g: &mut Guesser, extra: &[String], req: &Request, legal: &[(i32, i32); 6],
        pairs: &[Option<(i64, i64)>]) -> Result<Option<Range>, InputError> {
        if g.hidden.role != Role::Attacker || g.mistaken_corner(legal) {
            return Ok(None);
        }
        let mut all: Option<Range> = None;
        for pair in pairs.iter().flatten() {
            if self.stands((Some(pair.0 as i32), Some(pair.1 as i32))).is_some() {
                continue;
            }
            let mut lows = legal_ends(legal, false);
            lows[0] = pair.1 as i32;
            g.set(opt_sym!("Serious").unwrap_or(Sym::EMPTY), &[0; 6], &lows, Some(*pair));
            let (mut out, reads) = g.tracked(|| damage::damage_formulas(&g.input, extra, req, g.clear))?;
            let hits = self.0.len();
            self.learn(g, &mut out, &reads);
            let Some(r) = self.0.get(hits).filter(|x| x.reads.hp_power.is_some()).and_then(|x| x.range(Role::Attacker, legal)) else {
                return Ok(None);
            };
            all = Some(match all {
                None => r,
                Some(a) if (a.type_mod, a.accuracy, a.method, a.dealt.is_some()) != (r.type_mod, r.accuracy, r.method, r.dealt.is_some()) => {
                    return Ok(None);
                }
                Some(a) => Range { lo: a.lo.min(r.lo), hi: a.hi.max(r.hi), crit_lo: a.crit_lo.min(r.crit_lo), crit_hi: a.crit_hi.max(r.crit_hi),
                    dealt: a.dealt.zip(r.dealt).map(|(a, r)| (a.0.min(r.0), a.1.max(r.1), a.2.min(r.2), a.3.max(r.3))), ..a },
            });
        }
        Ok(all.map(|r| Range { method: Method { every_hp: true, ..r.method }, evaluations: r.evaluations * pairs.len(), ..r }))
    }

    /// `bucket_kos`'s answer when it is the same for every bucket whatever its stats: the lowest value any legal spread
    /// gives reaches the most HP the target can have, or the highest one doesn't reach the least.
    fn one_ko(&self, role: Role, range: &Range, target_hp: Option<i32>, guesses: &Guesses, shown: (i64, u8)) -> Option<(bool, bool)> {
        let hit = &self.0[self.stands((None, None))?];
        let ((lo, hi), (least, most)) = if role == Role::Attacker {
            let (lo, hi, ..) = range.dealt?;
            ((lo, hi), (target_hp? as i64, target_hp? as i64))
        } else {
            // the damage step must leave alone everything but the cap at the HP left
            if hit.plan? != damage::DealtPlan::default() {
                return None;
            }
            ((range.lo, range.hi), guesses.hps(shown)?)
        };
        if least <= 0 {
            None
        } else if lo >= most {
            Some((true, true))
        } else if hi < least {
            Some((false, false))
        } else {
            None
        }
    }
}

/// The buckets of a usage row that a hidden Pokémon may still have, for all the hits of one call.
pub struct Guesses<'a> {
    row: &'a str,
    /// the row's `row_stats` for its species
    pub by_spread: Arc<RowStats>,
    which: Rc<[usize]>,
    /// the least and the most Speed of any of them
    pub speeds: (i64, i64),
    /// `hps` of the shown HPs asked for so far
    hps: RefCell<Vec<((i64, u8), Option<(i64, i64)>)>>,
}

impl<'a> Guesses<'a> {
    pub fn new(row: &'a str, by_spread: Arc<RowStats>, which: Rc<[usize]>) -> Result<Self, String> {
        match which.iter().find(|&&b| b >= by_spread.reps.len()) {
            Some(b) => Err(format!("row {row} has no bucket {b}")),
            None => {
                let speeds = which.iter().map(|&b| by_spread.reps[b][5] as i64).fold((i64::MAX, 0), |(lo, hi), x| (lo.min(x), hi.max(x)));
                Ok(Guesses { row, by_spread, which, speeds, hps: RefCell::default() })
            }
        }
    }

    /// The least and the most HP the shown percentage and mark allow with any of the buckets; None when one allows none.
    fn hps(&self, shown: (i64, u8)) -> Option<(i64, i64)> {
        if let Some(x) = self.hps.borrow().iter().find(|x| x.0 == shown) {
            return x.1;
        }
        let bands = self.which.iter().map(|&b| band(self.by_spread.reps[b][0] as i64, shown.0, shown.1));
        let hps = bands.map(|b| (!b.is_empty()).then(|| (*b.start(), *b.end())))
            .try_fold((i64::MAX, 0), |all, one| one.map(|b| (all.0.min(b.0), all.1.max(b.1))));
        self.hps.borrow_mut().push((shown, hps));
        hps
    }
}

// ---------------------------------------------------------------------------------------------------------
// Bucket values

/// A hit's values after the damage step (without and with a critical hit) on a hidden target at one HP.
fn both_dealt(plan: &damage::DealtPlan, out: &DamageOut, hp: i64, maxhp: i64) -> Result<(Rolls, Rolls), String> {
    let hp = (Some(hp as i32), Some(maxhp as i32));
    Ok((plan.dealt_at(&out.rolls, hp)?, plan.dealt_at(&out.crit_rolls, hp)?))
}

pub struct BucketValues {
    pub out: Rc<DamageOut>,
    pub stats: [i32; 6],
    /// for a hidden target: (hp, dealt, crit dealt) at every HP its shown percentage allows with this spread
    pub band: Vec<(i64, Rolls, Rolls)>,
}

/// Each listed bucket's representative under the batch (or every bucket when `which` is empty).
pub fn bucket_values(input: &Input, extra: &[String], req: &Request, h: Hidden, row: &str, which: &[usize],
    with_band: bool) -> Result<Vec<Result<BucketValues, String>>, String> {
    bucket_values_with(&mut Guesser::new(input, h), extra, req, row, which, with_band, &mut Memo::new())
}

/// `bucket_values` with the call's Guesser and Memo.
pub fn bucket_values_with(g: &mut Guesser, extra: &[String], req: &Request, row: &str, which: &[usize], with_band: bool,
    memo: &mut Memo) -> Result<Vec<Result<BucketValues, String>>, String> {
    let h = g.hidden;
    if let Some(c) = g.blocker {
        return Err(c.to_string());
    }
    let t = table()?;
    let buckets = t.rows.get(row).ok_or_else(|| format!("no bucket row {row}"))?;
    let all: Vec<usize> = if which.is_empty() { (0..buckets.len()).collect() } else { which.to_vec() };
    let hm = mon(&g.input, h.side, h.index);
    let (pct, mark) = (hm.hp_percent.unwrap_or(0) as i64, mark_code(hm.hp_mark));
    let mut res = Vec::with_capacity(all.len());
    for b in all {
        let bucket = buckets.get(b).ok_or_else(|| format!("row {row} has no bucket {b}"))?;
        let rep = &bucket.members[bucket.rep];
        let stats = match g.stats_for(rep) {
            Some(s) => s,
            None => {
                res.push(Err("a bucket's spread has an unknown nature".to_string()));
                continue;
            }
        };
        g.set(rep.nature, &rep.sp, &stats, None);
        let out = memo.eval(g, extra, req).map_err(|e| e.to_string())?.0;
        let mut bandv = Vec::new();
        if with_band && h.role == Role::Target && out.kind == Kind::Damage {
            let hps = band(stats[0] as i64, pct, mark);
            bandv.reserve_exact(hps.clone().count());
            for hp in hps {
                if let Some(plan) = &out.dealt_plan {
                    match both_dealt(plan, &out, hp, stats[0] as i64) {
                        Ok((dealt, crit_dealt)) => bandv.push((hp, dealt, crit_dealt)),
                        Err(c) => return Ok(vec![Err(c)]),
                    }
                    continue;
                }
                g.set(rep.nature, &rep.sp, &stats, Some((hp, stats[0] as i64)));
                let o = memo.eval(g, extra, req).map_err(|e| e.to_string())?.0;
                if let Some(c) = &o.not_computed {
                    return Ok(vec![Err(c.clone())]);
                }
                bandv.push((hp, o.dealt.clone(), o.crit_dealt.clone()));
            }
        }
        res.push(Ok(BucketValues { out, stats, band: bandv }));
    }
    Ok(res)
}

fn ends_of(rolls: &Rolls) -> Option<[i64; 2]> {
    Some([*rolls.iter().min()?, *rolls.iter().max()?])
}

impl Table {
    /// A usage row's spreads as stats of the species: worked out once per process, as the table is.
    pub fn row_stats(&self, row: &str, species: Sym) -> Result<Arc<RowStats>, String> {
        let known = self.stats.get(row).ok_or_else(|| format!("no bucket row {row}"))?;
        if let Some((_, stats)) = known.read().unwrap().iter().find(|x| x.0 == species) {
            return Ok(stats.clone());
        }
        let buckets = &self.rows[row];
        let members = buckets.iter().map(|b| b.members.iter().map(|m| spread_stats(species, m.nature, &m.sp)).collect::<Option<Vec<_>>>());
        let members = members.collect::<Option<Vec<_>>>().ok_or_else(|| CAUSE_NO_SPECIES.to_string())?;
        let mut different = (Vec::new(), Vec::new());
        for list in &members {
            let mut list = list.clone();
            list.sort_unstable();
            list.dedup();
            different.0.push(list.len() as u32);
            different.1.extend(list.into_iter().flatten());
        }
        let reps = buckets.iter().zip(&members).map(|(b, list)| list[b.rep]).collect();
        let stats = Arc::new(RowStats { reps, members, different });
        let mut known = known.write().unwrap();
        if known.len() == SPECIES_KEPT {
            known.remove(0);
        }
        known.push((species, stats.clone()));
        Ok(stats)
    }
}

/// For each listed bucket, whether its representative's hit always and whether it ever knocks the target out, without a
/// critical hit and at some HP the shown percentage allows (index.js koStatements on `bucket_values_with`, a hit's
/// lowest and highest value standing for all 16). Err: the cause when one of them is 'not computed'. `range`: the pair's
/// guaranteed range, from the same `memo`; it often answers for every bucket at once.
pub fn bucket_kos(g: &mut Guesser, extra: &[String], req: &Request, guesses: Result<&Guesses, &str>, range: &Result<Range, String>,
    memo: &mut Memo) -> Result<Kos, String> {
    if let Some(c) = g.blocker {
        return Err(c.to_string());
    }
    let guesses = guesses?;
    let (row, reps, which) = (guesses.row, &guesses.by_spread.reps, &guesses.which);
    let role = g.hidden.role;
    let hm = mon(&g.input, g.hidden.side, g.hidden.index);
    let (pct, mark) = (hm.hp_percent.unwrap_or(0) as i64, mark_code(hm.hp_mark));
    let target_hp = battle::active_mon(&g.input, req.target.0, req.target.1).and_then(|t| t.hp);
    if let Some(ko) = range.as_ref().ok().and_then(|r| memo.template.one_ko(role, r, target_hp, guesses, (pct, mark))) {
        return Ok(Kos::Same(ko));
    }
    let mut kos = Vec::with_capacity(which.len());
    // the hit that stands for the buckets; those that agree on the stats it read (and, when they are hit, on the max HP)
    // have one answer
    let hit = memo.template.stands((None, None));
    // without one, the range's computation often read no stat (an immune target, a power from the exact HP): every bucket's is that one
    if let Some(o) = memo.statless().filter(|_| hit.is_none()) {
        match (&o.not_computed, o.kind) {
            (Some(c), _) => return Err(c.clone()),
            (None, Kind::Damage) => {}
            _ => return Ok(Kos::Same((false, false))),
        }
    }
    let table = table()?;
    let buckets = table.rows.get(row).ok_or_else(|| format!("no bucket row {row}"))?;
    let mut done: Vec<([i32; 5], i32, (bool, bool))> = Vec::with_capacity(which.len());
    // the first bucket's own cause gives way to an error of the damage step in a later one, as in `bucket_values_with`
    let mut cause: Option<String> = None;
    for &b in which.iter() {
        let stats = &reps[b];
        let rep = &buckets[b].members[buckets[b].rep];
        let key = hit.map(|i| {
            let read = masked5(memo.template.0[i].reads.mask, &five_of(&stats_of(stats)));
            (read, if role == Role::Target { stats[0] } else { 0 })
        });
        if let Some((.., ko)) = key.and_then(|k| done.iter().find(|x| (x.0, x.1) == k)) {
            kos.push(*ko);
            continue;
        }
        // an attacker's values are the ones after the damage step, on the target's own HP
        let (kind, ends, plan) = match hit.map(|i| &memo.template.0[i]) {
            Some(hit) => {
                let ends = hit.ends(role, &stats_of(stats), false);
                match if role == Role::Attacker { hit.dealt_ends(ends) } else { Ok(Some(ends)) } {
                    Ok(ends) => (Kind::Damage, ends, hit.plan),
                    Err(c) => {
                        cause.get_or_insert(c);
                        continue;
                    }
                }
            }
            None => {
                g.set(rep.nature, &rep.sp, stats, None);
                let out = memo.eval(g, extra, req).map_err(|e| e.to_string())?.0;
                if let Some(c) = &out.not_computed {
                    cause.get_or_insert_with(|| c.clone());
                    continue;
                }
                (out.kind, ends_of(if role == Role::Attacker { &out.dealt } else { &out.rolls }), out.dealt_plan)
            }
        };
        if kind != Kind::Damage {
            kos.push((false, false));
            continue;
        }
        let mut at_some_hp = None;
        if role == Role::Attacker {
            if let (Some(hp), Some([lo, hi])) = (target_hp, ends) {
                at_some_hp = Some((lo >= hp as i64, hi >= hp as i64));
            }
        } else {
            let maxhp = stats[0] as i64;
            let mut hps = band(maxhp, pct, mark);
            if let (true, Some([lo, hi])) = (plan == Some(damage::DealtPlan::default()) && !hps.is_empty(), ends) {
                // nothing but the cap at the HP left: the most HP decides always, the least decides ever
                at_some_hp = Some((lo >= *hps.end(), hi >= *hps.start()));
                hps = 1..=0;
            }
            for hp in hps {
                let dealt = match (&plan, ends) {
                    (Some(plan), Some(mut ends)) => {
                        plan.deal(&mut ends, hp, Some(maxhp))?;
                        Some(ends)
                    }
                    _ => {
                        g.set(rep.nature, &rep.sp, stats, Some((hp, maxhp)));
                        let out = memo.eval(g, extra, req).map_err(|e| e.to_string())?.0;
                        if let Some(c) = &out.not_computed {
                            return Err(c.clone());
                        }
                        ends_of(&out.dealt)
                    }
                };
                // a hit that no longer deals damage at this HP has no values: always true of none, never of any
                let (all, any) = dealt.map_or((true, false), |[lo, hi]| (lo >= hp, hi >= hp));
                let (certain, possible) = at_some_hp.unwrap_or((true, false));
                at_some_hp = Some((certain && all, possible || any));
            }
        }
        match at_some_hp {
            Some(ko) => {
                kos.push(ko);
                done.extend(key.map(|(read, maxhp)| (read, maxhp, ko)));
            }
            None => {
                cause.get_or_insert_with(|| "a bucket representative has no values after the damage step".to_string());
            }
        }
    }
    cause.map_or(Ok(Kos::Each(kos)), Err)
}

/// `bucket_kos`: whether each bucket's hit always and whether it ever knocks out.
#[derive(Debug, PartialEq)]
pub enum Kos {
    /// the same for every one of them
    Same((bool, bool)),
    Each(Vec<(bool, bool)>),
}

// ---------------------------------------------------------------------------------------------------------
// Narrowing

/// One observed hit (decisions.md "Phase 3 narrowing observations (U11)").
#[derive(Clone, Copy, Debug)]
pub enum Observation {
    /// the hidden Pokémon hit the viewer's Pokémon, whose exact HP the viewer sees: it lost `loss` HP
    Exact { loss: i64, crit: bool },
    /// the viewer's Pokémon hit the hidden Pokémon: its shown HP went from (pct, mark) to (pct, mark)
    Shown { before: (i64, u8), after: (i64, u8), crit: bool },
}

/// What became of one member of a bucket against an observed hit.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Tried {
    /// at some HP some value gives what was seen
    Fits,
    Ruled,
    NotComputed,
}

impl Hit {
    /// Whether what was seen lies below the hit's lowest value or above its highest at every one of these HPs. Only for a
    /// hit whose damage step leaves alone everything but the cap at the HP left.
    fn out_of_reach(&self, role: Role, stats: &Stats, maxhp: i64, hps: &std::ops::RangeInclusive<i64>, obs: Observation) -> bool {
        if self.formulas.plan != damage::DealtPlan::default() || hps.is_empty() {
            return false;
        }
        match obs {
            Observation::Exact { loss, crit } => {
                let Some(hp) = self.formulas.target_hp.0.filter(|&hp| hp > 0) else { return false };
                let [lo, hi] = self.ends(role, stats, crit).map(|v| v.min(hp as i64));
                loss < lo || loss > hi
            }
            Observation::Shown { after, crit, .. } => {
                let [lo, hi] = self.ends(role, stats, crit);
                // the most HP it can be left with, and the least
                let left = |hp: i64, v: i64| shown(hp - v.min(hp), maxhp).0;
                after.0 > left(*hps.end(), lo) || after.0 < left(*hps.start(), hi)
            }
        }
    }

    /// One member against an observed hit, and at how many HPs it was tried (they go up to the first that settles it).
    fn tries(&self, role: Role, stats: &Stats, maxhp: i64, (pct, mark): (i64, u8), obs: Observation) -> (Tried, usize) {
        let (Observation::Exact { crit, .. } | Observation::Shown { crit, .. }) = obs;
        let hps_shown = band(maxhp, pct, mark);
        if self.out_of_reach(role, stats, maxhp, &hps_shown, obs) {
            return (Tried::Ruled, hps_shown.count());
        }
        let rolls = self.formulas.states[crit as usize].rolls(role == Role::Target, stats);
        let mut hps = 0;
        for hp in hps_shown {
            hps += 1;
            let at = if role == Role::Target { (Some(hp as i32), Some(maxhp as i32)) } else { self.formulas.target_hp };
            match self.formulas.plan.dealt_at(&rolls, at) {
                Ok(dealt) if !dealt.is_empty() => {
                    if agrees(obs, &dealt, &dealt, hp, maxhp) {
                        return (Tried::Fits, hps);
                    }
                }
                _ => return (Tried::NotComputed, hps),
            }
        }
        (Tried::Ruled, hps)
    }
}

pub struct NarrowOut {
    /// per bucket of `remaining`: kept (some member is consistent or not computed)
    pub kept: Vec<bool>,
    /// distinct cases after the read-tracking keys (some of them one computation: `Shared`)
    pub evaluations: usize,
    pub members_checked: usize,
    /// members kept only because a computation for them was 'not computed'
    pub not_computed_members: usize,
}

/// Whether one computation's values agree with the observation at the hidden Pokémon's HP `h` of max HP `m`.
fn agrees(obs: Observation, plain: &[i64], crit: &[i64], h: i64, m: i64) -> bool {
    match obs {
        Observation::Exact { loss, crit: c } => (if c { crit } else { plain }).contains(&loss),
        Observation::Shown { after, crit: c, .. } => {
            (if c { crit } else { plain }).iter().any(|&v| v >= 0 && v <= h && shown(h - v, m) == after)
        }
    }
}

/// One case's values after the damage step (without and with a critical hit), or None when it is 'not computed'. A move
/// that deals no damage has none: an observed hit contradicts it.
type Dealt = Option<Rc<(Rolls, Rolls)>>;

/// The computations of one `narrow_hit` that stand for more than one case: the values before the damage step do not
/// depend on the hidden Pokémon's HP or max HP when nothing before that step read them (`track::Reads::exact_hp`; the
/// observed percentage is one for every case of the call), so the members that agree on every stat the computation
/// read share it, and only the damage step runs for each HP.
///
/// `find` also gives the read mask a computation of its own would have recorded (narrow_hit's keys, so its count of
/// `evaluations`, stay the same). The computation takes the same path, so it reads the same stats of the hidden
/// Pokémon. The mask can only differ through another Pokémon that has the guess's five stats and is taken for it
/// (track.rs), so nothing is shared to or from a guess whose five stats another Pokémon of the input has, nor from a
/// computation that gave a Pokémon stats the input does not hold (`track::Reads::derived`).
struct Shared {
    template: Template,
    cases: Vec<(u8, HashMap<[i32; 5], Rc<DamageOut>, FxBuild>)>,
}

impl Shared {
    fn new() -> Self {
        Shared { template: Template::default(), cases: Vec::new() }
    }

    /// The answer for the guess set on `g`, computed or repeated, kept for the cases it stands for.
    fn eval(&mut self, g: &Guesser, extra: &[String], req: &Request) -> Result<(Dealt, u8), InputError> {
        let (o, reads) = self.template.eval(g, extra, req)?;
        let v = dealt_of(&o);
        self.put(g, o, reads);
        Ok((v, reads.mask))
    }

    fn put(&mut self, g: &Guesser, o: Rc<DamageOut>, reads: track::Reads) {
        let five = &five_of(mon(&g.input, g.hidden.side, g.hidden.index).stats.as_ref().expect("a guess is set"));
        // a 'not computed' answer may come from the damage step, which reads the HP
        let whole = reads.mask & track::ALL != 0 || reads.exact_hp || reads.derived;
        if whole || o.not_computed.is_some() || g.mistaken(five) {
            return;
        }
        let key = masked5(reads.mask, five);
        match self.cases.iter_mut().find(|(mk, _)| *mk == reads.mask) {
            Some((_, map)) => {
                map.insert(key, o);
            }
            None => self.cases.push((reads.mask, HashMap::from_iter([(key, o)]))),
        }
    }

    /// The values after the damage step for a guess at `hp` of `maxhp`, and the read mask, when a computation already
    /// made stands for it.
    fn find(&self, g: &Guesser, five: &[i32; 5], hp: i64, maxhp: i64) -> Option<(Dealt, u8)> {
        let (mask, o) = self.cases.iter().find_map(|(mask, map)| map.get(&masked5(*mask, five)).map(|o| (*mask, o)))?;
        if g.mistaken(five) {
            return None;
        }
        let v = match (g.hidden.role, &o.dealt_plan) {
            // the hidden Pokémon is hit: the damage step at its HP
            (Role::Target, Some(plan)) => both_dealt(plan, o, hp, maxhp).ok().map(Rc::new),
            // it attacks (the target's HP is the same in every case), or deals no damage
            _ => dealt_of(o),
        };
        Some((v, mask))
    }
}

fn dealt_of(o: &DamageOut) -> Dealt {
    if o.not_computed.is_some() {
        None
    } else if o.kind != Kind::Damage {
        Some(Rc::new((Rolls::NONE, Rolls::NONE))) // no damage: contradicted by an observed hit
    } else if o.dealt.is_empty() {
        None // no values after the damage step: nothing to compare
    } else {
        Some(Rc::new((o.dealt.clone(), o.crit_dealt.clone())))
    }
}

/// Which of the `remaining` buckets keep a member consistent with one observed hit. Every member is tried at every
/// HP its shown percentage allows (the hidden Pokémon's HP stays a guess too), with Showdown's damage step (the
/// values after it): a member is consistent when some HP and some value give exactly what the player saw. A
/// member some computation of which is 'not computed' is kept.
pub fn narrow_hit(input: &Input, extra: &[String], req: &Request, h: Hidden, row: &str, remaining: &[usize],
    obs: Observation) -> Result<NarrowOut, String> {
    let t = table()?;
    let buckets = t.rows.get(row).ok_or_else(|| format!("no bucket row {row}"))?;
    if guess_blocker(input, &h).is_some() {
        // nothing can be ruled out
        return Ok(NarrowOut { kept: vec![true; remaining.len()], evaluations: 0, members_checked: 0, not_computed_members: 0 });
    }
    match (obs, h.role) {
        (Observation::Exact { .. }, Role::Attacker) | (Observation::Shown { .. }, Role::Target) => {}
        _ => return Err("narrow_hit: the observation does not match the hidden Pokemon's role".to_string()),
    }
    let hm = mon(input, h.side, h.index);
    let (pct, mark) = match obs {
        Observation::Shown { before, .. } => before,
        Observation::Exact { .. } => (hm.hp_percent.unwrap_or(0) as i64, mark_code(hm.hp_mark)),
    };
    let mut g = Guesser::new(input, h);
    let stats = t.row_stats(row, g.species)?;
    // a guess that another Pokémon's stats are taken for reads differently (`Shared`): then every case goes one by one
    let apart = !g.mistakable() || !remaining.iter().filter_map(|&b| stats.members.get(b)).flatten().any(|s| g.mistaken(&five_of(&stats_of(s))));
    // per read mask: (masked stats, max HP, HP) -> the values
    type Key = ([i32; 5], i64, i64);
    let mut cache: Vec<(u8, HashMap<Key, Dealt, FxBuild>)> = Vec::new();
    let mut shared = Shared::new();
    // what became of a member (`Hit::tries`), by the stats the hit reads and the max HP
    let mut tried: Vec<([i32; 5], i64, Tried)> = Vec::new();
    let mut evaluations = 0;
    let mut members_checked = 0;
    let mut nc_members = 0;
    let mut kept = Vec::with_capacity(remaining.len());
    for &b in remaining {
        let bucket = buckets.get(b).ok_or_else(|| format!("row {row} has no bucket {b}"))?;
        let order = std::iter::once(bucket.rep).chain((0..bucket.members.len()).filter(|&i| i != bucket.rep));
        let mut keep = false;
        for i in order {
            members_checked += 1;
            let m = &bucket.members[i];
            let stats = stats.members[b][i];
            let maxhp = stats[0] as i64;
            let five = [stats[1], stats[2], stats[3], stats[4], stats[5]];
            if let (true, Some(hp)) = (apart && members_checked == 1, band(maxhp, pct, mark).next()) {
                // the first member's hit, for all of them when it has a formula
                g.set(m.nature, &m.sp, &stats, Some((hp, maxhp)));
                let (mut out, reads) = g.tracked(|| damage::damage_formulas(&g.input, extra, req, g.clear)).map_err(|e| e.to_string())?;
                shared.template.learn(&g, &mut out, &reads);
            }
            // one hit stands for every member: no need for the cases one by one
            let hit = if apart { shared.template.0.iter().find(|x| !x.reads.exact_hp) } else { None };
            if let Some(hit) = hit {
                let read = masked5(hit.reads.mask, &five);
                let known = tried.iter().find(|x| (x.0, x.1) == (read, maxhp)).map(|x| x.2);
                let t = known.unwrap_or_else(|| {
                    let (t, hps) = hit.tries(h.role, &stats_of(&stats), maxhp, (pct, mark), obs);
                    evaluations += hps;
                    tried.push((read, maxhp, t));
                    t
                });
                nc_members += (t == Tried::NotComputed) as usize;
                if t != Tried::Ruled {
                    keep = true;
                    break;
                }
                continue;
            }
            let masked = |mask: u8| -> [i32; 5] {
                let mut k = [0; 5];
                for j in 0..5 {
                    if mask & (1 << j) != 0 || mask & track::ALL != 0 {
                        k[j] = five[j];
                    }
                }
                k
            };
            let mut consistent = false;
            let mut nc = false;
            for hp in band(maxhp, pct, mark) {
                let mut values: Option<Dealt> = None;
                for (mask, map) in &cache {
                    if let Some(v) = map.get(&(masked(*mask), maxhp, hp)) {
                        values = Some(v.clone());
                        break;
                    }
                }
                let values = match values {
                    Some(v) => v,
                    None => {
                        evaluations += 1;
                        let (v, mask) = match shared.find(&g, &five, hp, maxhp) {
                            Some(x) => x,
                            None => {
                                g.set(m.nature, &m.sp, &stats, Some((hp, maxhp)));
                                shared.eval(&g, extra, req).map_err(|e| e.to_string())?
                            }
                        };
                        let key = (masked(mask), maxhp, hp);
                        match cache.iter_mut().find(|(mk, _)| *mk == mask) {
                            Some((_, map)) => {
                                map.insert(key, v.clone());
                            }
                            None => {
                                let mut map = HashMap::default();
                                map.insert(key, v.clone());
                                cache.push((mask, map));
                            }
                        }
                        v
                    }
                };
                match values {
                    None => {
                        nc = true;
                        break;
                    }
                    Some(v) => {
                        if agrees(obs, &v.0, &v.1, hp, maxhp) {
                            consistent = true;
                            break;
                        }
                    }
                }
            }
            if let Some(hit) = shared.template.0.iter().find(|x| !x.reads.exact_hp).filter(|_| apart) {
                let t = if nc { Tried::NotComputed } else if consistent { Tried::Fits } else { Tried::Ruled };
                tried.push((masked5(hit.reads.mask, &five), maxhp, t));
            }
            if nc {
                nc_members += 1;
            }
            if consistent || nc {
                keep = true;
                break;
            }
        }
        kept.push(keep);
    }
    Ok(NarrowOut { kept, evaluations, members_checked, not_computed_members: nc_members })
}

// ---------------------------------------------------------------------------------------------------------
// JSON for the binding

fn acc_json(a: &Option<Accuracy>) -> Value {
    match a {
        Some(Accuracy::Percent(p)) => json!(p),
        Some(Accuracy::AlwaysHits) => json!(true),
        Some(Accuracy::NeverHits) => json!(false),
        None => Value::Null,
    }
}

pub fn out_json(o: &DamageOut) -> Value {
    if let Some(c) = &o.not_computed {
        return json!({"notComputed": {"cause": c}});
    }
    let lists = o.kind == Kind::Damage;
    json!({
        "kind": o.kind.as_str(),
        "rolls": if lists { json!(o.rolls[..]) } else { Value::Null },
        "critRolls": if lists { json!(o.crit_rolls[..]) } else { Value::Null },
        "dealt": if lists && !o.dealt.is_empty() { json!(o.dealt[..]) } else { Value::Null },
        "critDealt": if lists && !o.crit_dealt.is_empty() { json!(o.crit_dealt[..]) } else { Value::Null },
        "typeMod": o.type_mod,
        "accuracy": acc_json(&o.accuracy),
        "notComputed": false,
    })
}

pub fn range_json(r: &Result<Range, String>) -> Value {
    match r {
        Err(c) => json!({"notComputed": {"cause": c}}),
        Ok(r) => json!({
            "kind": r.kind.as_str(),
            "lo": if r.kind == Kind::Damage { json!(r.lo) } else { Value::Null },
            "hi": if r.kind == Kind::Damage { json!(r.hi) } else { Value::Null },
            "critLo": if r.kind == Kind::Damage { json!(r.crit_lo) } else { Value::Null },
            "critHi": if r.kind == Kind::Damage { json!(r.crit_hi) } else { Value::Null },
            "dealt": r.dealt.map(|(a, b, c, d)| json!({"lo": a, "hi": b, "critLo": c, "critHi": d})),
            "typeMod": r.type_mod,
            "accuracy": acc_json(&r.accuracy),
            "method": r.method.to_string(),
            "evaluations": r.evaluations,
            "notComputed": false,
        }),
    }
}

/// The hidden Pokémon of a request, the guaranteed range and the bucket values, as JSON (the binding's
/// hiddenPair): {hidden: null | {side, index, role}, range?, buckets?: [{stats, values, band?}]}.
pub fn pair_json(input: &Input, extra: &[String], req: &Request, row: Option<&str>, which: &[usize], with_range: bool,
    with_band: bool) -> Value {
    let h = match find_hidden(input, req) {
        Ok(Some(h)) => h,
        Ok(None) => return json!({"hidden": null}),
        Err(c) => return json!({"hidden": null, "notComputed": {"cause": c}}),
    };
    let mut out = json!({"hidden": {"side": if h.side == 0 { "p1" } else { "p2" }, "index": h.index,
        "role": if h.role == Role::Attacker { "attacker" } else { "target" }}});
    if let Some(c) = guess_blocker(input, &h) {
        out["notComputed"] = json!({"cause": c});
    }
    let mut memo = Memo::new();
    let mut g = Guesser::new(input, h);
    if with_range {
        out["range"] = range_json(&range_with(&mut g, extra, req, &mut memo));
    }
    if let Some(row) = row {
        out["buckets"] = match bucket_values_with(&mut g, extra, req, row, which, with_band, &mut memo) {
            Err(c) => json!({"notComputed": {"cause": c}}),
            Ok(v) => Value::Array(v.iter().map(|x| match x {
                Err(c) => json!({"values": {"notComputed": {"cause": c}}}),
                Ok(bv) => {
                    let mut o = json!({"stats": bv.stats, "values": out_json(&bv.out)});
                    if !bv.band.is_empty() {
                        o["band"] = Value::Array(bv.band.iter().map(|(hp, d, cd)| json!({"hp": hp, "dealt": d[..],
                            "critDealt": cd[..]})).collect());
                    }
                    o
                }
            }).collect()),
        };
    }
    out
}

/// The members of a row's buckets as stats for a species (deduplicated by all six stats within a bucket):
/// [{weight, rep: [6], members: [[6], ...]}] (the speed interface and the harnesses use it).
pub fn member_stats_json(row: &str, species: Sym) -> Result<Value, String> {
    let t = table()?;
    let buckets = t.rows.get(row).ok_or_else(|| format!("no bucket row {row}"))?;
    let mut out = Vec::new();
    for b in buckets {
        let rep = spread_stats(species, b.members[b.rep].nature, &b.members[b.rep].sp).ok_or(CAUSE_NO_SPECIES)?;
        let mut seen = std::collections::BTreeSet::new();
        for m in &b.members {
            seen.insert(spread_stats(species, m.nature, &m.sp).ok_or(CAUSE_NO_SPECIES)?);
        }
        out.push(json!({"weight": b.weight, "rep": rep, "members": seen.into_iter().collect::<Vec<_>>()}));
    }
    Ok(Value::Array(out))
}

/// Decodes a narrowing observation from the binding's ints: [0, loss, crit] or [1, before pct, before mark,
/// after pct, after mark, crit].
pub fn decode_observation(v: &[i32]) -> Result<Observation, String> {
    match v {
        [0, loss, crit] => Ok(Observation::Exact { loss: *loss as i64, crit: *crit != 0 }),
        [1, bp, bm, ap, am, crit] => Ok(Observation::Shown { before: (*bp as i64, *bm as u8), after: (*ap as i64, *am as u8),
            crit: *crit != 0 }),
        _ => Err(format!("bad observation {v:?}")),
    }
}

// ---------------------------------------------------------------------------------------------------------
// Packed entry points (the binding's)

pub fn hidden_pair_packed(input: &[i32], extra: &[String], request: &[i32], row: Option<&str>, which: &[usize],
    with_range: bool, with_band: bool) -> Result<Value, InputError> {
    let state = input::decode(input, extra)?;
    let req = crate::decode_request(request, extra)?;
    Ok(pair_json(&state, extra, &req, row, which, with_range, with_band))
}

pub fn narrow_hit_packed(input: &[i32], extra: &[String], request: &[i32], row: &str, remaining: &[usize],
    obs: &[i32]) -> Result<Value, InputError> {
    let state = input::decode(input, extra)?;
    let req = crate::decode_request(request, extra)?;
    let obs = match decode_observation(obs) {
        Ok(o) => o,
        Err(e) => return Err(InputError(e)),
    };
    let h = match find_hidden(&state, &req) {
        Ok(Some(h)) => h,
        Ok(None) => return Ok(json!({"notComputed": {"cause": "the request has no hidden Pokemon"}})),
        Err(c) => return Ok(json!({"notComputed": {"cause": c}})),
    };
    Ok(match narrow_hit(&state, extra, &req, h, row, remaining, obs) {
        Ok(n) => json!({"kept": n.kept, "evaluations": n.evaluations, "membersChecked": n.members_checked,
            "notComputedMembers": n.not_computed_members, "blocked": guess_blocker(&state, &h)}),
        Err(c) => json!({"notComputed": {"cause": c}}),
    })
}

/// The stats of a species with a spread (tests and the speed interface): hp atk def spa spd spe.
pub fn spread_stats_text(species: &str, nature: &str, sp: &[i32]) -> Option<Vec<i32>> {
    if sp.len() != 6 {
        return None;
    }
    let mut a = [0; 6];
    a.copy_from_slice(sp);
    spread_stats(battle::opt_sym(species)?, battle::opt_sym(nature)?, &a).map(|x| x.to_vec())
}

// ---------------------------------------------------------------------------------------------------------
// (U12, check 3.7) Speeds under many guesses in one call

/// The speed answer (crate::speed::speeds) of the input with the Pokémon at sheet `index` of side `side` (0 = p1)
/// given each guess's stats (hp atk def spa spd spe; only atk..spe are set, as engine/src/calc/speedsource.js
/// withGuess sets them), in order, as the JSON text of their list: the same answers as one call per guess on the
/// input with that guess set. The input is decoded once; a guess that agrees with an earlier one on every stat the
/// earlier computation read (track.rs's rule; Speed alone for the speed code) reuses its answer within this call.
/// Nothing is kept after it.
pub fn speeds_guesses(mut state: Input, extra: &[String], side: usize, index: usize, guesses: &[[i32; 6]])
    -> Result<String, InputError> {
    let n = battle::side(&state, side).mons.len();
    if side > 1 || index >= n {
        return Err(InputError(format!("speeds_guesses: no Pokemon {index} on side {side}")));
    }
    let mut out = String::from("[");
    if guesses.is_empty() {
        out.push(']');
        return Ok(out);
    }
    let priority = crate::speed::priority_text(&state, extra)?;
    // per read mask: the masked stats -> where in `out` their answer is
    let mut memo: Vec<(u8, HashMap<[i32; 5], std::ops::Range<usize>, FxBuild>)> = Vec::new();
    for (i, g) in guesses.iter().enumerate() {
        if i > 0 {
            out.push(',');
        }
        let five = [g[1], g[2], g[3], g[4], g[5]];
        if let Some(at) = memo.iter().find_map(|(mask, map)| map.get(&masked5(*mask, &five))) {
            out.extend_from_within(at.clone());
            continue;
        }
        let st = stats_of(g);
        mon_mut(&mut state, side, index).stats = Some(st.clone());
        let start = out.len();
        track::begin(&st);
        let r = crate::speed::speeds_text(&state, extra, &priority, &mut out);
        let mask = track::end().mask;
        r?;
        if mask & track::ALL == 0 {
            let entry = (masked5(mask, &five), start..out.len());
            match memo.iter_mut().find(|(mk, _)| *mk == mask) {
                Some((_, map)) => {
                    map.insert(entry.0, entry.1);
                }
                None => memo.push((mask, HashMap::from_iter([entry]))),
            }
        }
    }
    out.push(']');
    Ok(out)
}

pub fn speeds_guesses_packed(input: &[i32], extra: &[String], side: usize, index: usize, flat: &[i32])
    -> Result<String, InputError> {
    if flat.len() % 6 != 0 {
        return Err(InputError(format!("speeds_guesses: {} stats, not a multiple of 6", flat.len())));
    }
    let state = input::decode(input, extra)?;
    let guesses: Vec<[i32; 6]> = flat.chunks(6).map(|c| [c[0], c[1], c[2], c[3], c[4], c[5]]).collect();
    speeds_guesses(state, extra, side, index, &guesses)
}

// ---------------------------------------------------------------------------------------------------------
// Narrowing by the order two moves ran in, in one call

/// Two move actions of equal order and priority seen to run one after the other. A slot is (side, position).
pub struct SeenOrder<'a> {
    pub hidden_slot: (usize, usize),
    pub hidden_move: &'a str,
    /// the hidden Pokémon's sheet index (a member's stats are set there)
    pub hidden_index: usize,
    pub my_slot: (usize, usize),
    pub my_move: &'a str,
    pub hidden_first: bool,
}

/// Which remaining buckets keep a member consistent with an observed order: the walk of engine/src/calc/narrow.js
/// observeOrder with engine/src/calc/speedsource.js orderKeys as its speed source. Buckets in order, each one's members
/// in order until one is consistent; each distinct Speed is asked once. A member is consistent when the Pokémon that
/// moved first has an action speed at least the other's, and always when orderKeys' answer is 'not computed': a slot
/// without a Speed answer, or a queued move without a priority there. `lens`: how many members each bucket of the row
/// has; `flat`: their stats (hp atk def spa spd spe) one after the other. Returns the number of distinct Speeds asked
/// and one answer per remaining bucket; the errors are `speeds_guesses`'.
pub fn narrow_order(mut state: Input, extra: &[String], seen: &SeenOrder, lens: &[u32], flat: &[i32], remaining: &[u32])
    -> Result<(u32, Vec<bool>), InputError> {
    if flat.len() % 6 != 0 {
        return Err(InputError(format!("speeds_guesses: {} stats, not a multiple of 6", flat.len())));
    }
    let mut members: Vec<&[i32]> = Vec::with_capacity(lens.len());
    let mut rest = flat;
    for &n in lens {
        let (bucket, after) = rest.split_at_checked(n as usize * 6)
            .ok_or_else(|| InputError("narrow_order: fewer members than the buckets' lengths".to_string()))?;
        members.push(bucket);
        rest = after;
    }
    let (side, index) = (seen.hidden_slot.0, seen.hidden_index);
    if side > 1 || index >= battle::side(&state, side).mons.len() {
        return Err(InputError(format!("speeds_guesses: no Pokemon {index} on side {side}")));
    }
    // no move priority reads a stat (`speed::speeds_text`), so whether there is one is asked once for every guess
    let known = queued_priority_known(&state, extra, seen.hidden_slot, seen.hidden_move)?
        && queued_priority_known(&state, extra, seen.my_slot, seen.my_move)?;
    let mut asked: Vec<(i32, bool)> = Vec::new(); // Speed -> consistent
    let mut kept = Vec::with_capacity(remaining.len());
    for &b in remaining {
        let bucket = members.get(b as usize).ok_or_else(|| InputError(format!("narrow_order: no bucket {b}")))?;
        let mut keep = false;
        for g in bucket.chunks_exact(6) {
            keep = match asked.iter().find(|(spe, _)| *spe == g[5]) {
                Some(&(_, ok)) => ok,
                None => {
                    let st = stats_of(&[g[0], g[1], g[2], g[3], g[4], g[5]]);
                    mon_mut(&mut state, side, index).stats = Some(st.clone());
                    track::begin(&st);
                    let slots = crate::speed::slot_speeds(&state, extra);
                    track::end();
                    let slots = slots?;
                    let action_speed = |slot: (usize, usize)| {
                        slots.iter().find(|x| (x.side, x.pos) == slot).and_then(|x| x.speed.as_ref().ok()).map(|&(_, a)| a)
                    };
                    let ok = match (action_speed(seen.hidden_slot), action_speed(seen.my_slot)) {
                        (Some(hidden), Some(mine)) if known => if seen.hidden_first { hidden >= mine } else { mine >= hidden },
                        _ => true, // not computed: never ruled out
                    };
                    asked.push((g[5], ok));
                    ok
                }
            };
            if keep {
                break;
            }
        }
        kept.push(keep);
    }
    Ok((asked.len() as u32, kept))
}

pub fn narrow_order_packed(input: &[i32], extra: &[String], seen: &SeenOrder, lens: &[u32], flat: &[i32], remaining: &[u32])
    -> Result<(u32, Vec<bool>), InputError> {
    narrow_order(input::decode(input, extra)?, extra, seen, lens, flat, remaining)
}

/// Whether `speed::speeds` gives the slot's queued move a priority: the slot has an active Pokémon that is not possibly
/// disguised, every move of it has a priority, and the queued one is among them.
fn queued_priority_known(state: &Input, extra: &[String], slot: (usize, usize), queued: &str) -> Result<bool, InputError> {
    let slots = crate::speed::slot_speeds(state, extra)?;
    let Some(x) = slots.iter().find(|x| (x.side, x.pos) == slot && !x.illusion) else { return Ok(false) };
    let m = mon(state, x.side, x.index);
    let mut moves = m.moves.iter().filter(|mv| !mv.is_empty());
    Ok(moves.clone().all(|&mv| crate::speed::priority(state, m, mv).is_ok()) && moves.any(|mv| mv.text(extra) == queued))
}
