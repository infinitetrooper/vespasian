//! The encoder: a line-by-line port of vespasian/encoder (Encoder4.encode: board.py tokens / mons / field, facts.py
//! rows / fill, options.py fill, history.py encode_history, names.py mask_names). Every value is computed in f64 in
//! Python's order of operations and stored as f32 at the end, as numpy's assignment does; every place the Python
//! encoder raises is a refusal here (the message need not match: 4.28 compares only that both refuse).

use crate::layout::{self as L, col};
use crate::py::{self, N, NKey, R};
use crate::pyjson::{self, Value};
use crate::tables::Tables;
use std::collections::HashMap;

// ------------------------------------------------------------------------------------------------ the arrays
/// One position's arrays, Encoder4's tensors (row-major), with the counts the wire block carries.
pub struct Pos {
    pub mon_cat: Vec<i64>,
    pub mon_num: Vec<f32>,
    pub move_cat: Vec<i64>,
    pub move_num: Vec<f32>,
    pub move_mask: Vec<bool>,
    pub field_cat: Vec<i64>,
    pub field_num: Vec<f32>,
    pub fact_cat: Vec<i64>,
    pub fact_num: Vec<f32>,
    pub fact_mask: Vec<bool>,
    pub sopt_cat: Vec<i64>,
    pub sopt_num: Vec<f32>,
    pub sopt_mask: Vec<bool>,
    pub joint: Vec<i64>,
    pub joint_mask: Vec<bool>,
    pub preview_opt: Vec<i64>,
    pub preview_mask: Vec<bool>,
    pub hist_turn_cat: Vec<i64>,
    pub hist_turn_num: Vec<f32>,
    pub hist_act_cat: Vec<i64>,
    pub hist_act_num: Vec<f32>,
    pub hist_mon_cat: Vec<i64>,
    pub hist_mon_num: Vec<f32>,
    pub hist_field_num: Vec<f32>,
    /// moves listed per token (each token's move_mask is this prefix)
    pub moves_per_token: [u8; L::N_TOKENS],
    pub n_facts: usize,
    pub n_sopt: [usize; 2],
    pub n_joint: usize,
    pub n_preview: usize,
    /// facts left out (Illusion), as meta["facts_dropped_illusion"]
    pub dropped_illusion: usize,
    pub hidden: bool,
}

fn zi(t: &str) -> Vec<i64> {
    vec![0; L::size(L::tensor(t).shape)]
}
fn zf(t: &str) -> Vec<f32> {
    vec![0.0; L::size(L::tensor(t).shape)]
}
fn zb(t: &str) -> Vec<bool> {
    vec![false; L::size(L::tensor(t).shape)]
}

impl Pos {
    fn blank() -> Pos {
        Pos {
            mon_cat: zi("mon_cat"),
            mon_num: zf("mon_num"),
            move_cat: zi("move_cat"),
            move_num: zf("move_num"),
            move_mask: zb("move_mask"),
            field_cat: zi("field_cat"),
            field_num: zf("field_num"),
            fact_cat: zi("fact_cat"),
            fact_num: zf("fact_num"),
            fact_mask: zb("fact_mask"),
            sopt_cat: zi("sopt_cat"),
            sopt_num: zf("sopt_num"),
            sopt_mask: zb("sopt_mask"),
            joint: zi("joint"),
            joint_mask: zb("joint_mask"),
            preview_opt: zi("preview_opt"),
            preview_mask: zb("preview_mask"),
            hist_turn_cat: zi("hist_turn_cat"),
            hist_turn_num: zf("hist_turn_num"),
            hist_act_cat: zi("hist_act_cat"),
            hist_act_num: zf("hist_act_num"),
            hist_mon_cat: zi("hist_mon_cat"),
            hist_mon_num: zf("hist_mon_num"),
            hist_field_num: zf("hist_field_num"),
            moves_per_token: [0; L::N_TOKENS],
            n_facts: 0,
            n_sopt: [0, 0],
            n_joint: 0,
            n_preview: 0,
            dropped_illusion: 0,
            hidden: false,
        }
    }

    /// The int64 tensor of that name.
    pub fn cat(&self, name: &str) -> &Vec<i64> {
        match name {
            "mon_cat" => &self.mon_cat,
            "move_cat" => &self.move_cat,
            "field_cat" => &self.field_cat,
            "fact_cat" => &self.fact_cat,
            "sopt_cat" => &self.sopt_cat,
            "joint" => &self.joint,
            "preview_opt" => &self.preview_opt,
            "hist_turn_cat" => &self.hist_turn_cat,
            "hist_act_cat" => &self.hist_act_cat,
            "hist_mon_cat" => &self.hist_mon_cat,
            _ => panic!("no int64 tensor {}", name),
        }
    }

    fn cat_mut(&mut self, name: &str) -> &mut Vec<i64> {
        match name {
            "mon_cat" => &mut self.mon_cat,
            "move_cat" => &mut self.move_cat,
            "field_cat" => &mut self.field_cat,
            "fact_cat" => &mut self.fact_cat,
            "sopt_cat" => &mut self.sopt_cat,
            "joint" => &mut self.joint,
            "preview_opt" => &mut self.preview_opt,
            "hist_turn_cat" => &mut self.hist_turn_cat,
            "hist_act_cat" => &mut self.hist_act_cat,
            "hist_mon_cat" => &mut self.hist_mon_cat,
            _ => panic!("no int64 tensor {}", name),
        }
    }

    /// The float32 tensor of that name.
    pub fn num(&self, name: &str) -> &Vec<f32> {
        match name {
            "mon_num" => &self.mon_num,
            "move_num" => &self.move_num,
            "field_num" => &self.field_num,
            "fact_num" => &self.fact_num,
            "sopt_num" => &self.sopt_num,
            "hist_turn_num" => &self.hist_turn_num,
            "hist_act_num" => &self.hist_act_num,
            "hist_mon_num" => &self.hist_mon_num,
            "hist_field_num" => &self.hist_field_num,
            _ => panic!("no float32 tensor {}", name),
        }
    }
}

// strides
const MC: usize = L::MON_CAT.len();
const MN: usize = L::MON_NUM.len();
const VC: usize = L::MOVE_CAT.len();
const VN: usize = L::MOVE_NUM.len();
const FC: usize = L::FACT_CAT.len();
const FN: usize = L::FACT_NUM.len();
const SC: usize = L::SOPT_CAT.len();
const SN: usize = L::SOPT_NUM.len();

macro_rules! c {
    ($cols:expr, $name:expr) => {{
        const I: usize = col($cols, $name);
        I
    }};
}

fn f32of(x: f64) -> f32 {
    x as f32
}

fn b2f(b: bool) -> f32 {
    if b {
        1.0
    } else {
        0.0
    }
}

const STATS6: [&str; 6] = ["hp", "atk", "def", "spa", "spd", "spe"];
const BOOSTS: [&str; 7] = ["atk", "def", "spa", "spd", "spe", "accuracy", "evasion"];
const VOLATILES: [&str; 12] = ["substitute", "confusion", "taunt", "encore", "leechseed", "yawn", "disable", "healblock",
    "torment", "focusenergy", "saltcure", "perish"];
const SIDE_CONDITIONS: [&str; 10] = ["tailwind", "reflect", "lightscreen", "auroraveil", "safeguard", "mist",
    "stealthrock", "spikes", "toxicspikes", "stickyweb"];
const PSEUDO: [(&str, &str); 4] = [("trickroom", "trick_room"), ("gravity", "gravity"), ("magicroom", "magicroom"),
    ("wonderroom", "wonderroom")];
const STAT_SCALE: f64 = 400.0;
const BASE_SCALE: f64 = 255.0;

// ------------------------------------------------------------------------------------------------ markers
fn rules(obs4: &Value) -> R<&'static str> {
    match py::get(obs4, "rules")? {
        Some(Value::Str(s)) if s == "open" => Ok("open"),
        Some(Value::Str(s)) if s == "closed" => Ok("closed"),
        r => Err(format!("obs4.rules must be 'open' or 'closed', not {:?}", r)),
    }
}

/// markers.opp_known: (item known, ability known)
fn opp_known(obs4: &Value, m: &Value) -> R<(bool, bool)> {
    let closed = rules(obs4)? == "closed";
    let item = py::getn(m, "item")?.is_some();
    let ability = py::getn(m, "ability")?.is_some();
    if !closed && !(item && ability) {
        return Err("open sheets but the observation leaves out a detail".into());
    }
    Ok((item, ability))
}

/// markers.Details: an opponent entry's item and ability, shown or guessed (None: unknown), with their confidences, and
/// the moves guessed besides the shown ones, the surest first.
struct Details<'a> {
    item: Option<&'a Value>,
    item_p: f64,
    ability: Option<&'a Value>,
    ability_p: f64,
    guesses: Vec<(&'a str, f64)>,
}

fn has_belief(m: &Value) -> R<bool> {
    Ok(py::getn(m, "belief")?.is_some())
}

fn probability(v: Option<&Value>) -> R<f64> {
    match v {
        Some(x @ (Value::Int(_) | Value::Float(_))) => {
            let p = py::to_f(py::num(x)?);
            if (0.0..=1.0).contains(&p) {
                Ok(p)
            } else {
                Err(format!("a belief's probability must be a number from 0 to 1, not {}", p))
            }
        }
        other => Err(format!("a belief's probability must be a number from 0 to 1, not {:?}", other)),
    }
}

fn guess<'a>(b: &'a Value, name: &str, p: &str) -> R<(Option<&'a Value>, f64)> {
    match py::getn(b, name)? {
        None => Ok((None, 0.0)),
        Some(v @ Value::Str(_)) => {
            let p = probability(py::get(b, p)?)?;
            Ok(if p > 0.0 { (Some(v), p) } else { (None, 0.0) })
        }
        Some(v) => Err(format!("a belief names {:?}", v)),
    }
}

/// markers.details
fn details<'a>(obs4: &Value, m: &'a Value) -> R<Details<'a>> {
    let (item, ability) = opp_known(obs4, m)?;
    let mut d = Details {
        item: py::getn(m, "item")?,
        item_p: item as u8 as f64,
        ability: py::getn(m, "ability")?,
        ability_p: ability as u8 as f64,
        guesses: Vec::new(),
    };
    let b = match py::getn(m, "belief")? {
        None => return Ok(d),
        Some(b) => b,
    };
    if rules(obs4)? != "closed" {
        return Err("open sheets but the observation carries a belief".into());
    }
    if !matches!(b, Value::Object(_)) {
        return Err(format!("a belief that is a {}", py::type_name(b)));
    }
    if !item {
        (d.item, d.item_p) = guess(b, "item", "itemP")?;
    }
    if !ability {
        (d.ability, d.ability_p) = guess(b, "ability", "abilityP")?;
    }
    let shown = py::iter_items(py::or_list(py::get(m, "moves")?))?;
    let moves: &[Value] = match py::getn(b, "moves")? {
        None => &[],
        Some(Value::List(xs)) => xs,
        Some(_) => return Err("a belief's moves are not a list".into()),
    };
    for g in moves {
        let mid = match py::get(g, "id")? {
            Some(Value::Str(s)) if !s.is_empty() => s.as_str(),
            other => return Err(format!("a belief's move has the id {:?}", other)),
        };
        let mut known = false;
        for mv in shown.iter() {
            known |= py::eq_str(py::idx(mv, "id")?, mid);
        }
        if known {
            continue;
        }
        if d.guesses.iter().any(|(x, _)| *x == mid) {
            return Err(format!("a belief names the move {} twice", mid));
        }
        d.guesses.push((mid, probability(py::get(g, "p")?)?));
    }
    d.guesses.retain(|(_, p)| *p > 0.0);
    d.guesses.sort_by(|a, b| b.1.total_cmp(&a.1).then_with(|| a.0.cmp(b.0)));
    Ok(d)
}

// ------------------------------------------------------------------------------------------------ tokens
struct Tok<'a> {
    names: Vec<String>, // "own:<name>", "" for none
    mons: [Option<&'a Value>; L::N_TOKENS],
    by_key: HashMap<String, usize>,
    own_sheet: HashMap<NKey, usize>,
    opp_sheet: HashMap<NKey, usize>,
    own_pos: Vec<(i128, usize)>,
    opp_pos: Vec<(i128, usize)>,
}

fn pos_get(table: &[(i128, usize)], k: i128) -> Option<usize> {
    table.iter().find(|(p, _)| *p == k).map(|(_, t)| *t)
}

fn pos_get_n(table: &[(i128, usize)], k: N) -> Option<usize> {
    match py::nkey(k) {
        NKey::I(i) => pos_get(table, i),
        NKey::F(_) => None,
    }
}

fn tokens(obs4: &Value) -> R<Tok<'_>> {
    let mut t = Tok {
        names: vec![String::new(); L::N_TOKENS],
        mons: [None; L::N_TOKENS],
        by_key: HashMap::new(),
        own_sheet: HashMap::new(),
        opp_sheet: HashMap::new(),
        own_pos: Vec::new(),
        opp_pos: Vec::new(),
    };
    let own = py::or_list(py::get(obs4, "own")?);
    let opp = py::or_list(py::get(obs4, "opp")?);
    if py::py_len(own)? > 6 || py::py_len(opp)? > 6 {
        return Err("more than 6 Pokémon on a side".into());
    }
    for (base, side, mons) in [(0usize, "own", own), (6usize, "opp", opp)] {
        let list = match mons {
            Value::List(xs) => xs,
            other => return Err(format!("{} must be a list, not {}", side, py::type_name(other))),
        };
        for (i, m) in list.iter().enumerate() {
            let k = base + i;
            let name = format!("{}:{}", side, py::py_str(py::idx(m, "name")?)?);
            if t.names.iter().any(|n| *n == name) {
                return Err(format!("two tokens named {}", name));
            }
            t.names[k] = name;
            t.mons[k] = Some(m);
            t.by_key.insert(format!("{}:{}", side, py::py_str(py::idx(m, "key")?)?), k);
            if let Some(sh) = py::getn(m, "sheet")? {
                let n = match sh {
                    Value::Int(_) | Value::Bool(_) | Value::Float(_) => py::num(sh)?,
                    other => return Err(format!("'>=' not supported between '{}' and 'int'", py::type_name(other))),
                };
                if py::le(N::I(0), n) {
                    let table = if side == "own" { &mut t.own_sheet } else { &mut t.opp_sheet };
                    table.insert(py::nkey(n), k);
                }
            }
            if let Some(p) = py::getn(m, "position")? {
                // board.mons indexes "ab" with it, so anything but an int is refused there
                let p = py::int_index(p)?;
                let table = if side == "own" { &mut t.own_pos } else { &mut t.opp_pos };
                if pos_get(table, p).is_some() {
                    return Err(format!("two {} Pokémon in field position {}", side, p));
                }
                table.push((p, k));
            }
        }
    }
    Ok(t)
}

// ------------------------------------------------------------------------------------------------ board
fn types(t: &Tables, v: Option<&Value>) -> R<(i64, i64)> {
    let lst = py::or_list(v);
    let mut ids = Vec::new();
    for x in py::iter_items(lst)?.iter() {
        ids.push(t.did_str("types", &py::toid(Some(x))?)?);
    }
    Ok((ids.first().copied().unwrap_or(0), ids.get(1).copied().unwrap_or(0)))
}

fn state(m: &Value, own: bool, preview: bool) -> R<&'static str> {
    if preview {
        return Ok("preview");
    }
    if py::opt_truthy(py::get(m, "fainted")?) {
        return Ok("fainted");
    }
    if py::getn(m, "position")?.is_some() {
        return Ok("active");
    }
    if own {
        return Ok(if py::opt_truthy(py::get(m, "brought")?) { "bench" } else { "not_brought" });
    }
    Ok("off_field")
}

/// min(1.0, x / scale)
fn min1(x: N, scale: f64) -> R<f64> {
    Ok(py::to_f(py::pmin(N::F(1.0), N::F(py::div(x, N::F(scale))?))))
}

fn stat_range(base: &Value) -> R<([N; 6], [N; 6])> {
    let mut lo = [N::I(0); 6];
    let mut hi = [N::I(0); 6];
    for (i, s) in STATS6.iter().enumerate() {
        let b = py::num(py::idx(base, s)?)?;
        if *s == "hp" {
            lo[i] = py::add(b, N::I(75));
            hi[i] = py::add(py::add(b, N::I(32)), N::I(75));
        } else {
            lo[i] = py::trunc(py::mul(py::add(b, N::I(20)), N::F(0.9)))?;
            hi[i] = py::trunc(py::mul(py::add(py::add(b, N::I(32)), N::I(20)), N::F(1.1)))?;
        }
    }
    Ok((lo, hi))
}

fn mons(t: &Tables, obs4: &Value, out: &mut Pos, tok: &Tok, opp: &[Option<Details>]) -> R<()> {
    use L::{MON_CAT as MCOL, MON_NUM as MNUM, MOVE_CAT as VCOL, MOVE_NUM as VNUM};
    let preview = py::opt_truthy(py::get(obs4, "preview")?);
    let closed = rules(obs4)? == "closed";
    let mega_used = py::or_obj(py::get(obs4, "megaUsed")?);
    let revealed_opp = py::or_list(py::get(obs4, "revealed")?);
    for k in 0..L::N_TOKENS {
        let m = match tok.mons[k] {
            Some(m) => m,
            None => continue,
        };
        let own = k < 6;
        let own_details;
        let (d, rev): (&Details, &Value) = if own {
            own_details = Details {
                item: py::getn(m, "item")?,
                item_p: 1.0,
                ability: py::getn(m, "ability")?,
                ability_p: 1.0,
                guesses: Vec::new(),
            };
            (&own_details, py::or_obj(py::get(m, "revealed")?))
        } else {
            let d = opp[k - 6].as_ref().unwrap();
            let n = py::py_len(revealed_opp)?;
            let rev = if k - 6 < n {
                match revealed_opp {
                    Value::List(xs) => &xs[k - 6],
                    other => return Err(format!("revealed must be a list, not {}", py::type_name(other))),
                }
            } else {
                &py::NULL
            };
            if matches!(rev, Value::Null) {
                return Err("no revealed-so-far record for an opponent Pokémon".into());
            }
            (d, rev)
        };
        let cb = k * MC;
        let nb = k * MN;
        // names and their description rows
        out.mon_cat[cb + c!(MCOL, "species")] = t.did("species", Some(py::idx(m, "species")?))?;
        out.mon_cat[cb + c!(MCOL, "item")] = t.did("items", d.item)?;
        out.mon_cat[cb + c!(MCOL, "item_vec")] = t.desc_of("items", d.item)?;
        out.mon_cat[cb + c!(MCOL, "ability")] = t.did("abilities", d.ability)?;
        out.mon_cat[cb + c!(MCOL, "ability_vec")] = t.desc_of("abilities", d.ability)?;
        let (t1, t2) = types(t, py::get(m, "types")?)?;
        out.mon_cat[cb + c!(MCOL, "type1")] = t1;
        out.mon_cat[cb + c!(MCOL, "type2")] = t2;
        out.mon_cat[cb + c!(MCOL, "status")] = t.loc("status", Some(py::or_empty_str(py::get(m, "status")?)))?;
        out.mon_cat[cb + c!(MCOL, "state")] = t.loc_str("state", state(m, own, preview)?)?;
        out.mon_cat[cb + c!(MCOL, "seen")] = if own {
            t.loc_str("seen", "")?
        } else if preview {
            t.loc_str("seen", "unseen")?
        } else {
            t.loc("seen", py::getn(m, "seen")?)?
        };
        let pos = py::getn(m, "position")?;
        out.mon_cat[cb + c!(MCOL, "active_pos")] = match pos {
            None => t.loc_str("active_pos", "")?,
            Some(p) => t.loc_str("active_pos", py::ab(p)?)?,
        };
        out.mon_cat[cb + c!(MCOL, "side")] = t.loc_str("side", if own { "own" } else { "opp" })?;
        let known_item = d.item_p > 0.0;
        // a guessed item: the observer gave no Mega form for it, the dictionary does
        let guessed = !own && known_item && py::getn(m, "item")?.is_none();
        let made = match d.item {
            Some(Value::Str(s)) if guessed => t.stones.get(s.as_str()),
            _ => None,
        };
        let made_form = match made {
            Some(forms) if !py::opt_truthy(py::get(m, "isMega")?) => {
                forms.get(&t.did("species", Some(py::idx(m, "species")?))?)
            }
            _ => None,
        };
        let mf = if guessed { None } else { py::get(m, "megaForm")? };
        let mf_truthy = py::opt_truthy(mf);
        if !known_item {
            out.mon_cat[cb + c!(MCOL, "mega_species")] = 1;
            out.mon_cat[cb + c!(MCOL, "mega_ability")] = 1;
            out.mon_cat[cb + c!(MCOL, "mega_type1")] = 1;
            out.mon_cat[cb + c!(MCOL, "mega_type2")] = 1;
            out.mon_cat[cb + c!(MCOL, "mega_ability_vec")] = 0;
        } else if let Some(f) = made_form {
            out.mon_cat[cb + c!(MCOL, "mega_species")] = f.species;
            out.mon_cat[cb + c!(MCOL, "mega_type1")] = f.types.0;
            out.mon_cat[cb + c!(MCOL, "mega_type2")] = f.types.1;
            out.mon_cat[cb + c!(MCOL, "mega_ability")] = f.ability;
            out.mon_cat[cb + c!(MCOL, "mega_ability_vec")] = f.ability_vec;
        } else if mf_truthy {
            let mf = mf.unwrap();
            out.mon_cat[cb + c!(MCOL, "mega_species")] = t.did_str("species", &py::toid(Some(py::idx(mf, "species")?))?)?;
            let (a, b) = types(t, py::get(mf, "types")?)?;
            out.mon_cat[cb + c!(MCOL, "mega_type1")] = a;
            out.mon_cat[cb + c!(MCOL, "mega_type2")] = b;
            let ab = py::toid(py::get(mf, "ability")?)?;
            out.mon_cat[cb + c!(MCOL, "mega_ability")] = t.did_str("abilities", &ab)?;
            out.mon_cat[cb + c!(MCOL, "mega_ability_vec")] = t.desc_str("abilities", &ab)?;
        }
        // numbers
        let hp = py::get(m, "hpFrac")?;
        out.mon_num[nb + c!(MNUM, "hp_frac")] = f32of(match hp {
            Some(v) if py::truthy(v) => py::float_of(v)?,
            _ => 0.0,
        });
        let boosts = py::or_obj(py::get(m, "boosts")?);
        for (i, b) in BOOSTS.iter().enumerate() {
            let v = match py::get(boosts, b)? {
                None => N::I(0),
                Some(x) => py::num(x)?,
            };
            let v = py::pmax(N::I(-6), py::pmin(N::I(6), v));
            out.mon_num[nb + c!(MNUM, "boost_atk") + i] = f32of(py::div(v, N::F(6.0))?);
        }
        let base = py::or_obj(py::get(m, "baseStats")?);
        {
            let items = py::iter_items(base)?;
            let mut have = [false; 6];
            let mut equal = true;
            for x in items.iter() {
                match x {
                    Value::Str(s) => match STATS6.iter().position(|q| q == s) {
                        Some(i) => have[i] = true,
                        None => equal = false,
                    },
                    Value::List(_) | Value::Object(_) => return Err("unhashable type in baseStats".into()),
                    _ => equal = false,
                }
            }
            if !equal || have.iter().any(|h| !h) {
                return Err("base stats incomplete".into());
            }
        }
        let (lo, hi) = stat_range(base)?;
        for (i, s) in STATS6.iter().enumerate() {
            out.mon_num[nb + c!(MNUM, "base_hp") + i] = f32of(py::div(py::num(py::idx(base, s)?)?, N::F(BASE_SCALE))?);
            out.mon_num[nb + c!(MNUM, "range_lo_hp") + i] = f32of(min1(lo[i], STAT_SCALE)?);
            out.mon_num[nb + c!(MNUM, "range_hi_hp") + i] = f32of(min1(hi[i], STAT_SCALE)?);
        }
        if own {
            let stats = py::or_obj(py::get(m, "stats")?);
            if py::opt_truthy(py::get(m, "maxhp")?) {
                out.mon_num[nb + c!(MNUM, "own_stat_hp")] = f32of(min1(py::num(py::idx(m, "maxhp")?)?, STAT_SCALE)?);
            }
            for (i, s) in STATS6.iter().enumerate().skip(1) {
                if py::contains(stats, s)? {
                    out.mon_num[nb + c!(MNUM, "own_stat_hp") + i] = f32of(min1(py::num(py::idx(stats, s)?)?, STAT_SCALE)?);
                }
            }
        }
        out.mon_num[nb + c!(MNUM, "species_known")] = 1.0;
        out.mon_num[nb + c!(MNUM, "item_known")] = f32of(d.item_p);
        out.mon_num[nb + c!(MNUM, "ability_known")] = f32of(d.ability_p);
        out.mon_num[nb + c!(MNUM, "item_revealed")] = b2f(py::opt_truthy(py::get(rev, "item")?));
        out.mon_num[nb + c!(MNUM, "ability_revealed")] = b2f(py::opt_truthy(py::get(rev, "ability")?));
        out.mon_num[nb + c!(MNUM, "is_mega")] = b2f(py::opt_truthy(py::get(m, "isMega")?));
        if known_item {
            let stone = if guessed { made.is_some() } else { py::opt_truthy(py::get(m, "megaStone")?) };
            out.mon_num[nb + c!(MNUM, "mega_stone")] = b2f(stone);
            let can = if own {
                py::opt_truthy(py::get(m, "canMega")?)
            } else {
                stone
                    && (mf_truthy || made_form.is_some())
                    && !py::opt_truthy(py::get(m, "isMega")?)
                    && !py::opt_truthy(py::get(m, "fainted")?)
                    && !py::opt_truthy(py::get(mega_used, "opp")?)
            };
            out.mon_num[nb + c!(MNUM, "can_mega")] = b2f(can);
            if let Some(f) = made_form {
                for (i, b) in f.base.iter().enumerate() {
                    out.mon_num[nb + c!(MNUM, "mega_base_hp") + i] = f32of(b / BASE_SCALE);
                }
            } else if mf_truthy {
                let mb = py::idx(mf.unwrap(), "baseStats")?;
                for (i, s) in STATS6.iter().enumerate() {
                    out.mon_num[nb + c!(MNUM, "mega_base_hp") + i] = f32of(py::div(py::num(py::idx(mb, s)?)?, N::F(BASE_SCALE))?);
                }
            }
        }
        let vols = py::or_obj(py::get(m, "volatiles")?);
        for (i, v) in VOLATILES.iter().enumerate() {
            if py::contains(vols, v)? {
                out.mon_num[nb + c!(MNUM, "vol_substitute") + i] = if *v == "perish" {
                    f32of(min1(py::num(py::idx(vols, v)?)?, 3.0)?)
                } else {
                    1.0
                };
            }
        }
        // moves
        let mlist = py::iter_items(py::or_list(py::get(m, "moves")?))?;
        if mlist.len() + d.guesses.len() > L::N_MOVES {
            return Err("more than 4 moves".into());
        }
        // (id, the own move's entry, confidence)
        let mut slots: Vec<(Option<&str>, Option<&Value>, f64)> = Vec::with_capacity(L::N_MOVES);
        for mv in mlist.iter() {
            let id = match py::idx(mv, "id")? {
                Value::Null => None,
                Value::Str(s) => Some(s.as_str()),
                v @ (Value::List(_) | Value::Object(_)) => return Err(format!("unhashable type: '{}'", py::type_name(v))),
                v => return Err(format!("move {:?} is not in the dictionary", v)),
            };
            slots.push((id, Some(mv), 1.0));
        }
        slots.extend(d.guesses.iter().map(|(id, p)| (Some(*id), None, *p)));
        if !own && closed {
            while slots.len() < L::N_MOVES {
                slots.push((None, None, 0.0));
            }
        }
        let rmoves: &Value = if py::truthy(rev) { py::or_obj(py::get(rev, "moves")?) } else { &py::EMPTY_OBJ };
        out.moves_per_token[k] = slots.len() as u8;
        for (j, (mid, mv, p)) in slots.iter().enumerate() {
            out.move_mask[k * L::N_MOVES + j] = true;
            let vb = (k * L::N_MOVES + j) * VC;
            let xb = (k * L::N_MOVES + j) * VN;
            let mid = match *mid {
                None => {
                    out.move_cat[vb + c!(VCOL, "move")] = 1;
                    out.move_cat[vb + c!(VCOL, "type")] = 0;
                    out.move_cat[vb + c!(VCOL, "category")] = 0;
                    out.move_cat[vb + c!(VCOL, "target")] = 0;
                    out.move_cat[vb + c!(VCOL, "move_vec")] = 0;
                    continue;
                }
                Some(s) => s,
            };
            let mc = match t.moves.get(mid) {
                None => return Err(format!("move {:?} is not in the dictionary", mid)),
                Some(Err(e)) => return Err(e.clone()),
                Some(Ok(mc)) => mc,
            };
            out.move_cat[vb + c!(VCOL, "move")] = mc.id;
            out.move_cat[vb + c!(VCOL, "move_vec")] = mc.vec;
            out.move_cat[vb + c!(VCOL, "type")] = mc.type_id;
            out.move_cat[vb + c!(VCOL, "category")] = mc.category;
            out.move_cat[vb + c!(VCOL, "target")] = mc.target;
            for (ci, v) in &mc.nums {
                out.move_num[xb + ci] = f32of(*v);
            }
            if own {
                let mv = mv.unwrap();
                let pp = py::getn(mv, "pp")?;
                let maxpp = py::get(mv, "maxpp")?;
                out.move_num[xb + c!(VNUM, "pp_frac")] = f32of(match (pp, maxpp) {
                    (Some(pp), Some(mx)) if py::truthy(mx) => {
                        let r = py::div(py::num(pp)?, py::num(mx)?)?;
                        py::to_f(py::pmax(N::F(0.0), py::pmin(N::F(1.0), N::F(r))))
                    }
                    _ => 1.0,
                });
                out.move_num[xb + c!(VNUM, "disabled")] = b2f(py::opt_truthy(py::get(mv, "disabled")?));
            }
            out.move_num[xb + c!(VNUM, "revealed")] = b2f(py::opt_truthy(py::get(rmoves, mid)?));
            out.move_num[xb + c!(VNUM, "move_known")] = f32of(*p);
        }
    }
    Ok(())
}

fn field(t: &Tables, obs4: &Value, out: &mut Pos) -> R<()> {
    use L::{FIELD_CAT as FCOL, FIELD_NUM as FNUM};
    let f = py::or_obj(py::get(obs4, "field")?);
    out.field_cat[c!(FCOL, "weather")] = t.loc("weather", Some(py::or_empty_str(py::get(f, "weather")?)))?;
    out.field_cat[c!(FCOL, "terrain")] = t.loc("terrain", Some(py::or_empty_str(py::get(f, "terrain")?)))?;
    out.field_cat[c!(FCOL, "rules")] = t.loc_str("rules", rules(obs4)?)?;
    let fmt = match py::get(obs4, "format")? {
        Some(v) if py::truthy(v) => v.clone(),
        _ => Value::Str("gen9championsvgc2026regmd".into()),
    };
    out.field_cat[c!(FCOL, "regulation")] = match &fmt {
        Value::Str(s) => match t.ids["regulation"].get(s.as_str()) {
            Some(n) => *n,
            None => return Err(format!("regulation marker: {:?} is not the training format", s)),
        },
        v @ (Value::List(_) | Value::Object(_)) => return Err(format!("unhashable type: '{}'", py::type_name(v))),
        v => return Err(format!("regulation marker: {:?} is not the training format", v)),
    };
    out.field_cat[c!(FCOL, "mechanic")] =
        *t.ids["mechanic"].get("mega").ok_or("mechanic 'mega' is not live")?;
    let turn = match py::get(obs4, "turn")? {
        Some(v) if py::truthy(v) => py::num(v)?,
        _ => N::I(0),
    };
    out.field_num[c!(FNUM, "turn")] = f32of(min1(py::pmax(N::I(0), turn), 150.0)?);
    out.field_num[c!(FNUM, "preview")] = b2f(py::opt_truthy(py::get(obs4, "preview")?));
    let pseudo = py::iter_items(py::or_list(py::get(f, "pseudo")?))?;
    for x in pseudo.iter() {
        if matches!(x, Value::List(_) | Value::Object(_)) {
            return Err("unhashable type in field.pseudo".into());
        }
    }
    for (p, name) in PSEUDO {
        let on = pseudo.iter().any(|x| py::eq_str(x, p));
        let i = L::FIELD_NUM.iter().position(|c| c.name == name).unwrap();
        out.field_num[i] = b2f(on);
    }
    let conds = py::or_obj(py::get(f, "conditions")?);
    for (si, s) in ["own", "opp"].iter().enumerate() {
        let cnd = py::or_obj(py::get(conds, s)?);
        for (ci, name) in SIDE_CONDITIONS.iter().enumerate() {
            if py::contains(cnd, name)? {
                let layers = match *name {
                    "spikes" => Some(3),
                    "toxicspikes" => Some(2),
                    _ => None,
                };
                let v = match layers {
                    Some(n) => min1(py::num(py::idx(cnd, name)?)?, n as f64)?,
                    None => 1.0,
                };
                // FIELD_NUM: 6 flags first, then (condition, own / opp) pairs
                out.field_num[6 + ci * 2 + si] = f32of(v);
            }
        }
    }
    // layered conditions divide by an int: min(1.0, c[name] / LAYERS[name]); min1 divides by the same value as a
    // float, which is the same double for any int count below 2^53
    let used = py::or_obj(py::get(obs4, "megaUsed")?);
    let avail = py::or_obj(py::get(obs4, "megaAvailable")?);
    let avail_known = py::or_obj(py::get(obs4, "megaAvailableKnown")?);
    out.field_num[c!(FNUM, "mega_used_own")] = b2f(py::opt_truthy(py::get(used, "own")?));
    out.field_num[c!(FNUM, "mega_used_opp")] = b2f(py::opt_truthy(py::get(used, "opp")?));
    out.field_num[c!(FNUM, "mega_available_own")] = b2f(py::opt_truthy(py::get(avail, "own")?));
    let opp_known = match py::get(avail_known, "opp")? {
        None => true,
        Some(v) => py::truthy(v),
    };
    out.field_num[c!(FNUM, "mega_available_opp_known")] = b2f(opp_known);
    out.field_num[c!(FNUM, "mega_available_opp")] = if opp_known { b2f(py::opt_truthy(py::get(avail, "opp")?)) } else { 0.0 };
    Ok(())
}

// ------------------------------------------------------------------------------------------------ facts
type Pairs<'a> = Vec<(&'a str, &'a Value)>;

fn pget<'a>(f: &Pairs<'a>, k: &str) -> Option<&'a Value> {
    f.iter().find(|(kk, _)| *kk == k).map(|(_, v)| *v)
}

fn pidx<'a>(f: &Pairs<'a>, k: &str) -> R<&'a Value> {
    pget(f, k).ok_or_else(|| format!("KeyError: {:?}", k))
}

struct Row<'a> {
    gi: usize,
    group: &'a str,
    att: usize,
    tgt: usize,
    mv: String,
    target_status: &'a Value,
    whatif: &'static str,
    whatif_pos: &'static str,
    f: Pairs<'a>,
    known: f64,
    move_known: f64,
    key: String,
}

enum RefErr {
    /// EncodeError (facts.py catches it for Illusion)
    Encode(String),
    /// any other exception
    Other(String),
}

fn fact_ref(r: &Value, side: &str, tok: &Tok) -> Result<usize, RefErr> {
    let s = match r {
        Value::Str(s) => s,
        _ => return Err(RefErr::Encode(format!("fact reference {:?} not understood", r))),
    };
    let ch: Vec<char> = s.chars().take(4).collect();
    let head: String = ch.iter().take(2).collect();
    if s.chars().count() < 3 || (head != "p1" && head != "p2") {
        return Err(RefErr::Encode(format!("fact reference {:?} not understood", s)));
    }
    let own = head == side;
    let found = if ch[2] == ':' {
        let rest: String = s.chars().skip(3).collect();
        let idx = py::int_of_str(&rest).map_err(RefErr::Other)?;
        let table = if own { &tok.own_sheet } else { &tok.opp_sheet };
        table.get(&NKey::I(idx)).copied()
    } else {
        let i = match ch[2] {
            'a' => 0,
            'b' => 1,
            _ => return Err(RefErr::Other(format!("ValueError: substring not found: {:?}", s))),
        };
        let table = if own { &tok.own_pos } else { &tok.opp_pos };
        pos_get(table, i)
    };
    found.ok_or_else(|| RefErr::Encode(format!("fact reference {:?} names no Pokémon in the observation", s)))
}

fn opp_unrevealed(m: &Value) -> R<bool> {
    Ok(py::getn(m, "item")?.is_none() || py::getn(m, "ability")?.is_none())
}

fn group_index(g: &str) -> Option<usize> {
    L::vocab("fact_group").iter().position(|x| *x == g)
}

/// facts.rows: the kept rows in canonical order, and the Illusion count.
fn fact_rows<'a>(obs4: &'a Value, tok: &Tok<'a>, opp: &[Option<Details>]) -> R<(Vec<Row<'a>>, Option<usize>)> {
    let facts = match py::get(obs4, "facts")? {
        Some(f) if py::truthy(f) => f,
        _ => return Ok((Vec::new(), None)),
    };
    let side = match py::idx(obs4, "side")? {
        Value::Str(s) => s.as_str(),
        _ => return Err("obs4.side".into()),
    };
    let closed = rules(obs4)? == "closed";
    let mut revealed_moves: Vec<Vec<&str>> = vec![Vec::new(); L::N_TOKENS];
    for k in 6..L::N_TOKENS {
        if let Some(m) = tok.mons[k] {
            // mons() has already refused a move list that is not a list, and a non-null id that is not a str
            if let Value::List(xs) = py::or_list(py::get(m, "moves")?) {
                for mv in xs {
                    if let Value::Str(s) = py::idx(mv, "id")? {
                        revealed_moves[k].push(s.as_str());
                    }
                }
            }
        }
    }
    // with beliefs: the confidence of each opponent's item and ability, and the lowest of those on the field
    let mut guessing = false;
    let mut on_field = 1.0f64;
    if closed {
        for m in tok.mons[6..].iter().flatten() {
            guessing |= has_belief(m)?;
        }
    }
    let lowest = |k: usize| -> f64 {
        opp[k - 6].as_ref().map_or(1.0, |d| d.item_p.min(d.ability_p))
    };
    if guessing {
        for k in 6..L::N_TOKENS {
            if let Some(m) = tok.mons[k] {
                if py::getn(m, "position")?.is_some() {
                    on_field = on_field.min(lowest(k));
                }
            }
        }
    }
    let mut field_unrevealed = false;
    if closed {
        for k in 6..L::N_TOKENS {
            if let Some(m) = tok.mons[k] {
                if py::getn(m, "position")?.is_some() && opp_unrevealed(m)? {
                    field_unrevealed = true;
                    break;
                }
            }
        }
    }
    // _decoded
    let fields = py::get(facts, "fields")?;
    let groups = py::or_obj(py::get(facts, "groups")?);
    let groups = match groups {
        Value::Object(kv) => kv,
        other => return Err(format!("'{}' object has no attribute 'items'", py::type_name(other))),
    };
    let mut out: Vec<Row<'a>> = Vec::new();
    let mut dropped = 0usize;
    for (g, lst) in groups {
        let gi = group_index(g).ok_or_else(|| format!("unknown fact group {:?}", g))?;
        let lst = py::or_list(Some(lst));
        let items = match lst {
            Value::List(xs) => xs,
            other => return Err(format!("fact group {} is a {}", g, py::type_name(other))),
        };
        for r in items {
            let f: Pairs<'a> = match r {
                Value::Object(kv) => kv.iter().map(|(k, v)| (k.as_str(), v)).collect(),
                Value::List(vals) => {
                    let names = match fields {
                        Some(Value::List(n)) if !n.is_empty() => n,
                        _ => return Err("fact row does not match the wire fields".into()),
                    };
                    if vals.len() != names.len() {
                        return Err("fact row does not match the wire fields".into());
                    }
                    let mut p: Pairs<'a> = Vec::with_capacity(names.len());
                    for (n, v) in names.iter().zip(vals.iter()) {
                        let n = match n {
                            Value::Str(s) => s.as_str(),
                            _ => return Err("a wire field name that is not a str".into()),
                        };
                        if let Some(slot) = p.iter_mut().find(|(k, _)| *k == n) {
                            slot.1 = v;
                        } else {
                            p.push((n, v));
                        }
                    }
                    p
                }
                other => return Err(format!("a fact row that is a {}", py::type_name(other))),
            };
            let a = fact_ref(pidx(&f, "attacker")?, side, tok);
            let refs = match a {
                Ok(att) => fact_ref(pidx(&f, "target")?, side, tok).map(|tgt| (att, tgt)),
                Err(e) => Err(e),
            };
            let (att, tgt) = match refs {
                Ok(x) => x,
                Err(RefErr::Other(e)) => return Err(e),
                Err(RefErr::Encode(e)) => {
                    let nc = pget(&f, "notComputed");
                    let illusion = match nc {
                        Some(v @ Value::Object(_)) => matches!(py::get(v, "cause")?, Some(c) if py::eq_str(c, "illusion")),
                        _ => false,
                    };
                    if illusion {
                        dropped += 1;
                        continue;
                    }
                    return Err(e);
                }
            };
            let mv = py::toid(Some(pidx(&f, "move")?))?;
            let wi = if g == "preview" { None } else { pget(&f, "whatIf") };
            let wi_t = py::opt_truthy(wi);
            let whatif = if !wi_t {
                ""
            } else if py::opt_truthy(py::get(wi.unwrap(), "mega")?) {
                "mega"
            } else {
                "place"
            };
            let wpos = if !wi_t { "" } else { py::ab(py::idx(wi.unwrap(), "pos")?)? };
            let mut placed = None;
            if closed {
                let shown = att < 6 || revealed_moves[att].iter().any(|x| *x == mv);
                if !guessing && !shown {
                    continue;
                }
                if wi_t {
                    let w = wi.unwrap();
                    if py::opt_truthy(py::get(w, "mega")?) && !matches!(py::get(w, "side")?, Some(s) if py::eq_str(s, side)) {
                        let ix = py::idx(w, "index")?;
                        placed = match ix {
                            Value::Int(_) | Value::Bool(_) | Value::Float(_) => tok.opp_sheet.get(&py::nkey(py::num(ix)?)).copied(),
                            Value::List(_) | Value::Object(_) => return Err("unhashable whatIf index".into()),
                            _ => None,
                        };
                        match placed {
                            _ if guessing => {}
                            None => continue,
                            Some(p) => {
                                if py::getn(tok.mons[p].unwrap(), "item")?.is_none() {
                                    continue;
                                }
                            }
                        }
                    }
                }
            }
            let mut known = 1.0f64;
            let mut move_known = 1.0f64;
            if guessing {
                if att >= 6 && !revealed_moves[att].iter().any(|x| *x == mv) {
                    let g = opp[att - 6].as_ref().and_then(|d| d.guesses.iter().find(|(id, _)| *id == mv));
                    move_known = g.map_or(0.0, |(_, p)| *p);
                }
                known = move_known.min(on_field);
                for x in [Some(att), Some(tgt), placed].into_iter().flatten().filter(|x| *x >= 6) {
                    known = known.min(lowest(x));
                }
            } else if closed {
                let mut inv = false;
                for x in [att, tgt] {
                    if x >= 6 && opp_unrevealed(tok.mons[x].unwrap())? {
                        inv = true;
                    }
                }
                if field_unrevealed || inv {
                    known = 0.0;
                }
            }
            // the sort key's last part: json.dumps(the row without attacker, target, whatIf, sort_keys=True)
            let mut vals: Vec<(&str, &Value)> =
                f.iter().filter(|(k, _)| !matches!(*k, "attacker" | "target" | "whatIf")).copied().collect();
            let mut key = String::with_capacity(256);
            pyjson::dumps_pairs_into(&mut key, &mut vals);
            out.push(Row {
                gi,
                group: g.as_str(),
                att,
                tgt,
                mv,
                target_status: py::or_empty_str(pget(&f, "targetStatus")),
                whatif,
                whatif_pos: wpos,
                f,
                known,
                move_known,
                key,
            });
        }
    }
    out.sort_by(|a, b| {
        (a.gi, a.att, a.tgt, &a.mv, a.whatif, a.whatif_pos, &a.key).cmp(&(b.gi, b.att, b.tgt, &b.mv, b.whatif, b.whatif_pos, &b.key))
    });
    if out.len() > L::N_FACTS {
        return Err(format!("{} facts, more than the {} slots", out.len(), L::N_FACTS));
    }
    Ok((out, Some(dropped)))
}

fn hp_bounds(tok: &Tok, t: usize) -> R<(f64, f64)> {
    let m = tok.mons[t].unwrap();
    if t < 6 {
        let mut hp = py::get(m, "maxhp")?;
        if !py::opt_truthy(hp) {
            let stats = py::or_obj(py::get(m, "stats")?);
            hp = py::get(stats, "hp")?;
        }
        match hp {
            Some(h) if py::truthy(h) => {
                let x = py::float_of(h)?;
                Ok((x, x))
            }
            _ => Err("no max HP".into()),
        }
    } else {
        let b = py::num(py::idx(py::idx(m, "baseStats")?, "hp")?)?;
        Ok((py::to_f(py::add(b, N::I(75))), py::to_f(py::add(b, N::I(107)))))
    }
}

fn sat(x: f64) -> f64 {
    py::to_f(py::pmax(N::F(0.0), py::pmin(N::F(L::SAT), N::F(x))))
}

fn clamp01(x: f64) -> f64 {
    py::to_f(py::pmax(N::F(0.0), py::pmin(N::F(1.0), N::F(x))))
}

fn fact_fill(t: &Tables, rows: &[Row], tok: &Tok, out: &mut Pos) -> R<()> {
    use L::{FACT_CAT as FCOL, FACT_NUM as FNUM};
    for (i, r) in rows.iter().enumerate() {
        out.fact_mask[i] = true;
        let cb = i * FC;
        let nb = i * FN;
        out.fact_cat[cb + c!(FCOL, "group")] = t.loc_str("fact_group", r.group)?;
        out.fact_cat[cb + c!(FCOL, "attacker")] = r.att as i64 + 1;
        out.fact_cat[cb + c!(FCOL, "target")] = r.tgt as i64 + 1;
        if r.move_known > 0.0 {
            out.fact_cat[cb + c!(FCOL, "move")] = t.did_str("moves", &r.mv)?;
            out.fact_cat[cb + c!(FCOL, "move_vec")] = t.desc_str("moves", &r.mv)?;
        } else {
            out.fact_cat[cb + c!(FCOL, "move")] = t.did("moves", None)?;
        }
        out.fact_cat[cb + c!(FCOL, "target_status")] = t.loc("target_status", Some(r.target_status))?;
        out.fact_cat[cb + c!(FCOL, "whatif")] = t.loc_str("whatif", r.whatif)?;
        out.fact_cat[cb + c!(FCOL, "whatif_pos")] = t.loc_str("active_pos", r.whatif_pos)?;
        out.fact_num[nb + c!(FNUM, "move_known")] = f32of(r.move_known);
        out.fact_num[nb + c!(FNUM, "known")] = f32of(r.known);
        if r.known <= 0.0 {
            continue;
        }
        let f = &r.f;
        let nc = py::opt_truthy(pget(f, "notComputed"));
        out.fact_num[nb + c!(FNUM, "not_computed")] = b2f(nc);
        if nc {
            continue;
        }
        out.fact_cat[cb + c!(FCOL, "kind")] = t.loc("fact_kind", Some(py::or_empty_str(pget(f, "kind"))))?;
        let (lo_hp, hi_hp) = hp_bounds(tok, r.tgt)?;
        if let Some(rng) = pget(f, "range") {
            if py::truthy(rng) {
                let d = |k: &str, by: f64| -> R<f64> { Ok(sat(py::div(py::num(py::idx(rng, k)?)?, N::F(by))?)) };
                out.fact_num[nb + c!(FNUM, "dmg_lo")] = f32of(d("lo", hi_hp)?);
                out.fact_num[nb + c!(FNUM, "dmg_hi")] = f32of(d("hi", lo_hp)?);
                out.fact_num[nb + c!(FNUM, "crit_lo")] = f32of(d("critLo", hi_hp)?);
                out.fact_num[nb + c!(FNUM, "crit_hi")] = f32of(d("critHi", lo_hp)?);
                let dealt = py::get(rng, "dealt")?;
                if py::opt_truthy(dealt) && r.tgt < 6 {
                    let dealt = dealt.unwrap();
                    out.fact_num[nb + c!(FNUM, "dealt_known")] = 1.0;
                    out.fact_num[nb + c!(FNUM, "dealt_lo")] = f32of(sat(py::div(py::num(py::idx(dealt, "lo")?)?, N::F(hi_hp))?));
                    out.fact_num[nb + c!(FNUM, "dealt_hi")] = f32of(sat(py::div(py::num(py::idx(dealt, "hi")?)?, N::F(lo_hp))?));
                }
            }
        }
        out.fact_num[nb + c!(FNUM, "certain_ko")] = b2f(py::opt_truthy(pget(f, "certainKO")));
        out.fact_num[nb + c!(FNUM, "possible_ko")] = b2f(py::opt_truthy(pget(f, "possibleKO")));
        if let Some(prob @ Value::Object(_)) = pget(f, "prob") {
            if !py::opt_truthy(py::get(prob, "notComputed")?) && py::getn(prob, "certainKO")?.is_some() {
                out.fact_num[nb + c!(FNUM, "prob_known")] = 1.0;
                out.fact_num[nb + c!(FNUM, "p_certain_ko")] = f32of(clamp01(py::float_of(py::idx(prob, "certainKO")?)?));
                out.fact_num[nb + c!(FNUM, "p_possible_ko")] = f32of(clamp01(py::float_of(py::idx(prob, "possibleKO")?)?));
            }
        }
        match pget(f, "accuracy") {
            Some(Value::Bool(true)) => {
                out.fact_num[nb + c!(FNUM, "accuracy")] = 1.0;
                out.fact_num[nb + c!(FNUM, "always_hits")] = 1.0;
            }
            Some(a @ (Value::Int(_) | Value::Float(_))) => {
                out.fact_num[nb + c!(FNUM, "accuracy")] = f32of(clamp01(py::div(py::num(a)?, N::F(100.0))?));
            }
            _ => {}
        }
        if let Some(tm @ (Value::Int(_) | Value::Float(_))) = pget(f, "typeMod") {
            let x = py::float_of(tm)?;
            out.fact_num[nb + c!(FNUM, "type_mod")] = f32of(py::to_f(py::pmax(N::F(-4.0), py::pmin(N::F(4.0), N::F(x)))));
        }
        if let Some(fa @ Value::Object(_)) = pget(f, "faster") {
            if !py::opt_truthy(py::get(fa, "notComputed")?) && py::getn(fa, "faster")?.is_some() {
                out.fact_num[nb + c!(FNUM, "faster_known")] = 1.0;
                out.fact_num[nb + c!(FNUM, "p_faster")] = f32of(clamp01(py::float_of(py::idx(fa, "faster")?)?));
                out.fact_num[nb + c!(FNUM, "p_slower")] = f32of(clamp01(py::float_of(py::idx(fa, "slower")?)?));
            }
        }
        out.fact_num[nb + c!(FNUM, "multi_hit")] = b2f(py::opt_truthy(pget(f, "multiHit")));
    }
    out.n_facts = rows.len();
    Ok(())
}

// ------------------------------------------------------------------------------------------------ options
/// options.slot_name: the field slot's option name (its identity within the slot's list).
fn slot_name(s: &Value, tok: &Tok) -> R<String> {
    let ty = py::get(s, "type")?;
    if matches!(ty, Some(v) if py::eq_str(v, "move")) {
        let mut out = format!("move {}", py::toid(Some(py::idx(s, "id")?))?);
        if let Some(tg) = py::getn(s, "target")? {
            out.push(' ');
            out.push_str(&py::py_str(tg)?);
        }
        if py::opt_truthy(py::get(s, "mega")?) {
            out.push_str(" mega");
        }
        return Ok(out);
    }
    if matches!(ty, Some(v) if py::eq_str(v, "switch")) {
        let to = py::int_index(py::idx(s, "to")?)?;
        let name = &tok.names[py::seq_pos(to, L::N_TOKENS)?];
        let rest = name.split_once(':').map(|(_, r)| r).ok_or("IndexError: list index out of range")?;
        return Ok(format!("switch {}", rest));
    }
    if matches!(ty, Some(v) if py::eq_str(v, "pass")) {
        return Ok("pass".into());
    }
    Err(format!("unknown slot option {:?}", s))
}

const NOT_MOVES: [&str; 1] = ["recharge"];

/// options._target: (token + 1 or 0, target code)
fn target(s: &Value, pos: usize, tok: &Tok) -> R<(i64, &'static str)> {
    let loc = match py::getn(s, "target")? {
        None => return Ok((0, "auto")),
        Some(v) => py::num(v)?,
    };
    if py::lt(N::I(0), loc) {
        return Ok(match pos_get_n(&tok.opp_pos, py::add(loc, N::I(-1))) {
            Some(t) => (t as i64 + 1, "foe"),
            None => (0, "foe_empty"),
        });
    }
    let p = py::add(py::neg(loc), N::I(-1));
    let t = pos_get_n(&tok.own_pos, p);
    let is_self = matches!(py::pcmp(p, N::I(pos as i128)), Some(std::cmp::Ordering::Equal));
    if is_self {
        return Ok((t.map_or(0, |t| t as i64 + 1), "self"));
    }
    Ok(match t {
        Some(t) => (t as i64 + 1, "ally"),
        None => (0, "ally_empty"),
    })
}

/// options._links: the option's fact rows (1-based)
fn links(rows: &[Row], actor: usize, mv: &str, code: &str, target_tok: i64, tok: &Tok) -> Vec<i64> {
    let foes: Vec<usize> = match code {
        "foe" => vec![(target_tok - 1) as usize],
        "auto" => [0i128, 1].iter().filter_map(|p| pos_get(&tok.opp_pos, *p)).collect(),
        _ => return Vec::new(),
    };
    let mut out = Vec::new();
    for t in foes {
        for (i, r) in rows.iter().enumerate() {
            if r.group == "active" && r.whatif.is_empty() && r.att == actor && r.mv == mv && r.tgt == t {
                out.push(i as i64 + 1);
                break;
            }
        }
    }
    out
}

fn options(t: &Tables, obs4: &Value, opts: &Value, tok: &Tok, rows: &[Row], out: &mut Pos) -> R<()> {
    use L::{PREVIEW as PCOL, SOPT_CAT as SCOL, SOPT_NUM as SNUM};
    let preview = py::opt_truthy(py::get(obs4, "preview")?);
    let opts = match py::or_list(Some(opts)) {
        Value::List(xs) => xs,
        other => return Err(format!("options must be a list, not {}", py::type_name(other))),
    };
    if preview {
        if opts.len() > L::N_PREVIEW {
            return Err(format!("{} team-preview options, more than {}", opts.len(), L::N_PREVIEW));
        }
        for (i, o) in opts.iter().enumerate() {
            if !matches!(py::get(o, "kind")?, Some(v) if py::eq_str(v, "preview")) {
                return Err("a turn option at team preview".into());
            }
            let ints = |v: &Value| -> R<Vec<Value>> { Ok(py::iter_items(v)?.into_owned()) };
            let lead = ints(py::idx(o, "lead")?)?;
            let bring = ints(py::idx(o, "bring")?)?;
            let pyeq = |a: &Value, b: &Value| -> bool {
                match (py::num(a), py::num(b)) {
                    (Ok(x), Ok(y)) => py::pcmp(x, y) == Some(std::cmp::Ordering::Equal),
                    _ => a == b,
                }
            };
            let back: Vec<Value> = bring.iter().filter(|b| !lead.iter().any(|l| pyeq(l, b))).cloned().collect();
            if lead.len() != 2 || back.len() != 2 {
                return Err("team-preview option is not bring 4, lead 2".into());
            }
            out.preview_mask[i] = true;
            for (ci, b) in lead.iter().chain(back.iter()).enumerate() {
                let bi = py::int_index(b)?;
                let at = py::seq_pos(bi, L::N_TOKENS)?;
                if tok.mons[at].is_none() {
                    return Err("team-preview option names a Pokémon not in the observation".into());
                }
                out.preview_opt[i * PCOL.len() + ci] = (bi + 1) as i64;
            }
        }
        out.n_preview = opts.len();
        return Ok(());
    }
    if opts.len() > L::N_JOINT {
        return Err(format!("{} joint options, more than {}", opts.len(), L::N_JOINT));
    }
    let mut index: [Vec<String>; 2] = [Vec::new(), Vec::new()];
    let mut index_map: [HashMap<String, usize>; 2] = [HashMap::new(), HashMap::new()];
    for (j, o) in opts.iter().enumerate() {
        let slots = match py::get(o, "slots")? {
            Some(Value::List(xs)) if xs.len() == 2 => xs,
            Some(v) if py::truthy(v) && !matches!(v, Value::List(_)) => {
                return Err(format!("turn option slots is a {}", py::type_name(v)))
            }
            _ => return Err("turn option does not have two slots".into()),
        };
        let mut pair = [0usize; 2];
        for (pos, s) in slots.iter().enumerate() {
            let name = slot_name(s, tok)?;
            let k = match index_map[pos].get(&name) {
                Some(k) => *k,
                None => {
                    let k = index[pos].len();
                    if k >= L::N_SOPT {
                        return Err(format!("more than {} options for field slot {}", L::N_SOPT, pos));
                    }
                    index_map[pos].insert(name.clone(), k);
                    index[pos].push(name);
                    out.sopt_mask[pos * L::N_SOPT + k] = true;
                    let cb = (pos * L::N_SOPT + k) * SC;
                    let nb = (pos * L::N_SOPT + k) * SN;
                    let ty = py::idx(s, "type")?;
                    out.sopt_cat[cb + c!(SCOL, "kind")] = t.loc("opt_kind", Some(ty))?;
                    let actor = pos_get(&tok.own_pos, pos as i128);
                    out.sopt_cat[cb + c!(SCOL, "actor")] = actor.map_or(0, |a| a as i64 + 1);
                    if py::eq_str(ty, "move") {
                        let actor = actor.ok_or_else(|| format!("a move option for empty field slot {}", pos))?;
                        let mid = py::toid(Some(py::idx(s, "id")?))?;
                        let key = if NOT_MOVES.contains(&mid.as_str()) { "" } else { mid.as_str() };
                        out.sopt_cat[cb + c!(SCOL, "move")] = t.did_str("moves", key)?;
                        out.sopt_cat[cb + c!(SCOL, "move_vec")] = t.desc_str("moves", key)?;
                        let (tg, code) = target(s, pos, tok)?;
                        out.sopt_cat[cb + c!(SCOL, "target")] = tg;
                        out.sopt_cat[cb + c!(SCOL, "target_code")] = t.loc_str("target_code", code)?;
                        let ls = links(rows, actor, &mid, code, tg, tok);
                        for (li, v) in ls.iter().take(2).enumerate() {
                            out.sopt_cat[cb + c!(SCOL, "fact_link1") + li] = *v;
                        }
                        out.sopt_num[nb + c!(SNUM, "mega")] = b2f(py::opt_truthy(py::get(s, "mega")?));
                    } else if py::eq_str(ty, "switch") {
                        let to = py::int_index(py::idx(s, "to")?)?;
                        if !(0..6).contains(&to) || tok.mons[to as usize].is_none() {
                            return Err(format!("switch to Pokémon {}, not in the observation", to));
                        }
                        out.sopt_cat[cb + c!(SCOL, "switch_in")] = to as i64 + 1;
                    }
                    k
                }
            };
            pair[pos] = k;
        }
        out.joint_mask[j] = true;
        out.joint[j * 2] = pair[0] as i64;
        out.joint[j * 2 + 1] = pair[1] as i64;
    }
    out.n_sopt = [index[0].len(), index[1].len()];
    out.n_joint = opts.len();
    Ok(())
}

// ------------------------------------------------------------------------------------------------ history
fn hnum_check(value: f64, c: &L::Col) -> R<f64> {
    let (lo, hi) = c.range.unwrap();
    if !(lo <= value && value <= hi) {
        return Err(format!("history: {} = {} is outside its declared range [{}, {}]", c.name, value, lo, hi));
    }
    Ok(value)
}

/// history._num(value, name): float(value) checked against the declared range
fn hnum(v: &Value, cols: &[L::Col], name: &str) -> R<f64> {
    let c = &cols[col(cols, name)];
    hnum_check(py::float_of(v)?, c)
}

fn history(t: &Tables, obs4: &Value, tok: &Tok, out: &mut Pos) -> R<()> {
    use L::{HIST_ACT_CAT as AC, HIST_ACT_NUM as AN, HIST_FIELD_NUM as HF, HIST_MON_CAT as HC, HIST_MON_NUM as HN};
    let snap = py::or_obj(py::get(obs4, "history")?);
    let token = |key: &Value| -> R<usize> {
        match key {
            Value::Str(s) => tok.by_key.get(s.as_str()).copied().ok_or_else(|| format!("history: {:?} has no token", s)),
            Value::List(_) | Value::Object(_) => Err("unhashable history key".into()),
            other => Err(format!("history: {:?} has no token in this decision", other)),
        }
    };
    let move_id = |v: Option<&Value>| -> R<i64> {
        match v {
            Some(x) if py::truthy(x) => t.id_or_unknown("moves", x),
            _ => Ok(0),
        }
    };
    // ---- the last 2 turns
    let none2 = Value::List(vec![Value::Null, Value::Null]);
    let last = match py::get(snap, "last")? {
        Some(v) if py::truthy(v) => v,
        _ => &none2,
    };
    let last = match last {
        Value::List(xs) => xs,
        other => return Err(format!("history: last is a {}", py::type_name(other))),
    };
    if last.len() != 2 {
        return Err(format!("history: {} remembered turns, expected 2", last.len()));
    }
    for (k, turn) in last.iter().enumerate() {
        if matches!(turn, Value::Null) {
            continue;
        }
        out.hist_turn_num[k] = 1.0;
        let first = py::or_empty_str(py::get(turn, "first")?);
        let fi = match first {
            Value::Str(s) => L::SLOT_VOCAB.iter().position(|x| x == s),
            _ => None,
        };
        out.hist_turn_cat[k] = fi.ok_or_else(|| format!("history: bad first mover {:?}", first))? as i64;
        let actions = py::idx(turn, "actions")?;
        for (j, slot) in L::SLOT_ORDER.iter().enumerate() {
            let (side, x) = slot.split_once(':').unwrap();
            let a = py::idx(py::idx(actions, side)?, x)?;
            let kind = py::idx(a, "kind")?;
            let ki = match kind {
                Value::Str(s) => L::KIND_VOCAB.iter().position(|x| x == s),
                _ => None,
            }
            .ok_or_else(|| format!("history: bad action kind {:?}", kind))?;
            let target = py::or_empty_str(py::get(a, "target")?);
            let ti = match target {
                Value::Str(s) => L::SLOT_VOCAB.iter().position(|x| x == s),
                _ => None,
            }
            .ok_or_else(|| format!("history: bad target {:?}", target))?;
            let cb = (k * 4 + j) * AC.len();
            out.hist_act_cat[cb + c!(AC, "act_kind")] = ki as i64;
            out.hist_act_cat[cb + c!(AC, "act_move")] = move_id(py::get(a, "move")?)?;
            out.hist_act_cat[cb + c!(AC, "act_target")] = ti as i64;
            out.hist_act_cat[cb + c!(AC, "act_actor")] = match py::get(a, "actor")? {
                Some(v) if py::truthy(v) => token(py::idx(a, "actor")?)? as i64 + 1,
                _ => 0,
            };
            let nb = (k * 4 + j) * AN.len();
            out.hist_act_num[nb + c!(AN, "act_mega")] = b2f(py::opt_truthy(py::get(a, "mega")?));
            for d in py::iter_items(py::or_list(py::get(a, "damage")?))?.iter() {
                let dt = py::idx(d, "target")?;
                let si = match dt {
                    Value::Str(s) => L::SLOT_ORDER.iter().position(|x| x == s),
                    _ => None,
                }
                .ok_or_else(|| format!("history: bad damage target {:?}", dt))?;
                let name = ["act_dmg_own_a", "act_dmg_own_b", "act_dmg_opp_a", "act_dmg_opp_b"][si];
                let pct = py::div(py::num(py::idx(d, "pct")?)?, N::F(100.0))?;
                out.hist_act_num[nb + col(AN, name)] = f32of(hnum_check(pct, &AN[col(AN, name)])?);
            }
        }
    }
    // ---- per-Pokémon counters
    for i in 0..L::N_TOKENS {
        out.hist_mon_num[i * HN.len() + c!(HN, "lock_choice_known")] = 1.0;
    }
    let mons = py::or_obj(py::get(snap, "mons")?);
    let mons = match mons {
        Value::Object(kv) => kv,
        other => return Err(format!("'{}' object has no attribute 'items'", py::type_name(other))),
    };
    for (key, m) in mons {
        let i = tok.by_key.get(key.as_str()).copied().ok_or_else(|| format!("history: {:?} has no token", key))?;
        let cb = i * HC.len();
        let nb = i * HN.len();
        let locks = py::or_obj(py::get(m, "locks")?);
        let ps = match py::get(m, "protectStreak")? {
            None => Value::Int(0),
            Some(v) => v.clone(),
        };
        out.hist_mon_num[nb + c!(HN, "protect_streak")] = f32of(hnum(&ps, HN, "protect_streak")?);
        out.hist_mon_num[nb + c!(HN, "first_turn")] = b2f(py::opt_truthy(py::get(m, "firstTurn")?));
        out.hist_mon_cat[cb + c!(HC, "last_move")] = move_id(py::get(m, "lastMove")?)?;
        let choice_known = match py::get(locks, "choiceKnown")? {
            None => true,
            Some(v) => py::truthy(v),
        };
        if choice_known {
            out.hist_mon_num[nb + c!(HN, "lock_choice_known")] = 1.0;
            let ch = py::or_obj(py::get(locks, "choice")?);
            out.hist_mon_cat[cb + c!(HC, "lock_choice_move")] = move_id(py::get(ch, "move")?)?;
        } else {
            out.hist_mon_num[nb + c!(HN, "lock_choice_known")] = 0.0;
            out.hist_mon_cat[cb + c!(HC, "lock_choice_move")] = HC[c!(HC, "lock_choice_move")].unknown.unwrap();
        }
        for (lock, mcol, ncol) in [("encore", "lock_encore_move", "lock_encore_turns_left"),
                                   ("disable", "lock_disable_move", "lock_disable_turns_left")] {
            let e = py::get(locks, lock)?;
            if py::opt_truthy(e) {
                let e = e.unwrap();
                out.hist_mon_cat[cb + col(HC, mcol)] = move_id(py::get(e, "move")?)?;
                out.hist_mon_num[nb + col(HN, ncol)] = f32of(hnum(py::idx(e, "turnsLeft")?, HN, ncol)?);
            }
        }
        if py::opt_truthy(py::get(locks, "taunt")?) {
            let left = py::idx(py::idx(locks, "taunt")?, "turnsLeft")?;
            out.hist_mon_num[nb + c!(HN, "lock_taunt_turns_left")] = f32of(hnum(left, HN, "lock_taunt_turns_left")?);
        }
        let r = py::get(locks, "rampage")?;
        if py::opt_truthy(r) {
            let r = r.unwrap();
            out.hist_mon_cat[cb + c!(HC, "lock_rampage_move")] = move_id(py::get(r, "move")?)?;
            if py::getn(r, "turnsLeft")?.is_some() {
                out.hist_mon_num[nb + c!(HN, "lock_rampage_turns_left")] =
                    f32of(hnum(py::idx(r, "turnsLeft")?, HN, "lock_rampage_turns_left")?);
                out.hist_mon_num[nb + c!(HN, "lock_rampage_turns_shown")] = 1.0;
            }
        }
    }
    // ---- field timers
    let fld = py::or_obj(py::get(snap, "field")?);
    let mut timer = |tv: Option<&Value>, left: &str, known: Option<&str>| -> R<()> {
        let tv = py::or_obj(tv);
        let is_known = match py::get(tv, "known")? {
            None => true,
            Some(v) => py::truthy(v),
        };
        match known {
            Some(k) => out.hist_field_num[col(HF, k)] = b2f(is_known),
            None => {
                if !is_known {
                    return Err(format!("history: {} has no known/unknown marker but is unknown", left));
                }
            }
        }
        let lc = &HF[col(HF, left)];
        if !is_known {
            out.hist_field_num[col(HF, left)] = lc.unknown.unwrap() as f32;
        } else if py::opt_truthy(py::get(tv, "turnsLeft")?) {
            out.hist_field_num[col(HF, left)] = f32of(hnum_check(py::float_of(py::idx(tv, "turnsLeft")?)?, lc)?);
        }
        Ok(())
    };
    timer(py::get(fld, "weather")?, "weather_turns_left", Some("weather_turns_known"))?;
    timer(py::get(fld, "terrain")?, "terrain_turns_left", Some("terrain_turns_known"))?;
    timer(py::get(fld, "trickRoom")?, "trick_room_turns_left", None)?;
    for rel in ["own", "opp"] {
        let tw = py::or_obj(py::get(fld, "tailwind")?);
        timer(py::get(tw, rel)?, &format!("{}_tailwind_turns_left", rel), None)?;
        let screens = py::or_obj(py::get(py::or_obj(py::get(fld, "screens")?), rel)?);
        for s in ["reflect", "lightscreen", "auroraveil"] {
            let known = format!("opp_{}_turns_known", s);
            timer(py::get(screens, s)?, &format!("{}_{}_turns_left", rel, s), if rel == "opp" { Some(&known) } else { None })?;
        }
    }
    Ok(())
}

// ------------------------------------------------------------------------------------------------ names
fn mask_names(t: &Tables, out: &mut Pos) {
    for (tensor, c) in &t.name_id_cols {
        let width = L::tensor(tensor).cols.len();
        let a = out.cat_mut(tensor);
        let mut i = *c;
        while i < a.len() {
            if a[i] != 0 {
                a[i] = crate::names::HIDDEN as i64;
            }
            i += width;
        }
    }
    out.hidden = true;
}

// ------------------------------------------------------------------------------------------------ Encoder4.encode
/// Encodes one decision from the texts the worker gives (obs4, options, and the facts text, which replaces obs4's own
/// `facts` as Python's `obs4["facts"] = json.loads(facts)` does).
pub fn encode_pos(t: &Tables, obs4: &str, opts: &str, facts: Option<&str>, hide_names: bool) -> R<Pos> {
    let mut obs4 = pyjson::parse(obs4)?;
    let opts = pyjson::parse(opts)?;
    if let Some(ft) = facts {
        let fv = pyjson::parse(ft)?;
        match &mut obs4 {
            Value::Object(kv) => {
                if let Some(slot) = kv.iter_mut().find(|(k, _)| k == "facts") {
                    slot.1 = fv;
                } else {
                    kv.push(("facts".into(), fv));
                }
            }
            other => return Err(format!("'{}' object does not support item assignment", py::type_name(other))),
        }
    }
    encode_value(t, &obs4, &opts, hide_names)
}

/// Encoder4.encode(obs4, opts, hide_names=...) on parsed values.
pub fn encode_value(t: &Tables, obs4: &Value, opts: &Value, hide_names: bool) -> R<Pos> {
    if !matches!(obs4, Value::Object(_)) || !py::eq_one(py::get(obs4, "v")?) {
        return Err("not a version-1 obs4".into());
    }
    match py::get(obs4, "side")? {
        Some(v) if py::eq_str(v, "p1") || py::eq_str(v, "p2") => {}
        s => return Err(format!("obs4.side {:?}", s)),
    }
    let mut out = Pos::blank();
    let tok = tokens(obs4)?;
    let mut opp = Vec::with_capacity(6);
    for m in &tok.mons[6..] {
        opp.push(match m {
            Some(m) => Some(details(obs4, m)?),
            None => None,
        });
    }
    mons(t, obs4, &mut out, &tok, &opp)?;
    field(t, obs4, &mut out)?;
    let (rows, dropped) = fact_rows(obs4, &tok, &opp)?;
    out.dropped_illusion = dropped.unwrap_or(0);
    fact_fill(t, &rows, &tok, &mut out)?;
    options(t, obs4, opts, &tok, &rows, &mut out)?;
    history(t, obs4, &tok, &mut out)?;
    if hide_names {
        mask_names(t, &mut out);
    }
    Ok(out)
}
