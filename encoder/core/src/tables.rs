//! The static tables, read once per process (docs/verification/phase-4.md, "Rust encoder"):
//!   vespasian/encoder/schema.json    every tensor and column; its schema_version must equal SCHEMA_VERSION, its
//!                                    dictionary_sha256 the dictionary's, and its tensors and fields exactly the
//!                                    layout this crate writes (layout.rs: no field missing, none extra, same columns,
//!                                    kinds, vocabularies, name-ID flags, shapes and dtypes; the history's ranges and
//!                                    unknown values)
//!   data/dictionary.json (+ .sha256) IDs and move properties (vespasian/dictionary)
//!   data/desc-vectors.json (+ data/desc-vectors.sha256, which also covers desc-vectors.npy)   the description rows'
//!                                    (category, key); only the row numbers are needed, never the vectors
//! Tables::load(root) refuses (Err) on any mismatch, before a game is played.

use crate::layout::{self as L, Col, Dt};
use crate::py::{self, N, R};
use crate::pyjson::{self, Value};
use crate::SCHEMA_VERSION;
use sha2::{Digest, Sha256};
use std::collections::HashMap;
use std::fs;
use std::path::Path;

pub struct Tables {
    /// sha256 hex of vespasian/encoder/schema.json's bytes (sent in the worker's hello; its first 8 bytes in every
    /// wire block)
    pub schema_sha256: String,
    pub dictionary_sha256: String,
    pub schema_id: [u8; 8],
    pub(crate) reserved_none: i64,
    pub(crate) reserved_unknown: i64,
    /// dictionary IDs per category (entries, then aliases), as vespasian.dictionary.Dictionary._ids
    pub(crate) ids: HashMap<&'static str, HashMap<String, i64>>,
    /// description rows: (category, key) -> row + 1
    pub(crate) desc: HashMap<&'static str, HashMap<String, i64>>,
    /// every move entry's columns (or the error the Python encoder would raise when encoding it)
    pub(crate) moves: HashMap<String, Result<MoveCols, String>>,
    /// every Mega Stone's key -> what it makes of each species (dictionary ID) that is not Mega (board.Ctx.is_stone,
    /// mega_form): the Mega columns of a guessed item
    pub(crate) stones: HashMap<String, HashMap<i64, MegaCols>>,
    /// local vocabularies: value -> index
    pub(crate) vocab_index: HashMap<&'static str, HashMap<&'static str, i64>>,
    /// (tensor, column) pairs whose column is a name ID (name hiding)
    pub(crate) name_id_cols: Vec<(&'static str, usize)>,
}

/// The columns board.py's `mons` derives from a move's dictionary entry (identical for every use of the move).
#[derive(Clone, Debug)]
pub struct MoveCols {
    pub id: i64,
    pub vec: i64,
    pub type_id: i64,
    pub category: i64,
    pub target: i64,
    /// (column of move_num, value) in board.py's order of assignment
    pub nums: Vec<(usize, f64)>,
}

/// The columns board.py's `mons` derives from a Mega form.
#[derive(Clone, Debug)]
pub struct MegaCols {
    pub species: i64,
    pub types: (i64, i64),
    pub ability: i64,
    pub ability_vec: i64,
    pub base: [f64; 6],
}

fn hex(b: &[u8]) -> String {
    b.iter().map(|x| format!("{:02x}", x)).collect()
}

fn read(root: &Path, rel: &str) -> R<Vec<u8>> {
    fs::read(root.join(rel)).map_err(|e| format!("{}: {}", rel, e))
}

/// vespasian.dictionary.read_checked: "<sha256>  <name>" in <name>.sha256.
fn read_checked(root: &Path, rel: &str) -> R<(Vec<u8>, String)> {
    let body = read(root, rel)?;
    let line = String::from_utf8(read(root, &format!("{}.sha256", rel))?).map_err(|_| format!("{}.sha256: not text", rel))?;
    let name = Path::new(rel).file_name().unwrap().to_string_lossy().to_string();
    let (want, fname) = line.trim().split_once("  ").unwrap_or((line.trim(), ""));
    let got = hex(&Sha256::digest(&body));
    if fname != name || got != want {
        return Err(format!("{}: checksum does not match", rel));
    }
    Ok((body, got))
}

fn parse_json(body: &[u8], what: &str) -> R<Value> {
    let text = std::str::from_utf8(body).map_err(|_| format!("{}: not UTF-8", what))?;
    pyjson::parse(text).map_err(|e| format!("{}: {}", what, e))
}

fn s_of(v: &Value) -> Option<&str> {
    match v {
        Value::Str(s) => Some(s),
        _ => None,
    }
}

fn i_of(v: &Value) -> Option<i64> {
    match v {
        Value::Int(i) => i64::try_from(*i).ok(),
        _ => None,
    }
}

fn f_of(v: &Value) -> Option<f64> {
    match v {
        Value::Int(i) => Some(*i as f64),
        Value::Float(x) => Some(*x),
        _ => None,
    }
}

fn field<'a>(v: &'a Value, k: &str) -> R<&'a Value> {
    py::idx(v, k).map_err(|e| format!("schema.json: {}", e))
}

// ------------------------------------------------------------------------------------------------ the schema check
fn check_schema(sch: &Value, dict_sha: &str) -> R<()> {
    let bad = |what: String| Err(format!("schema.json differs from the layout this encoder writes: {}", what));
    if i_of(field(sch, "schema_version")?) != Some(SCHEMA_VERSION as i64) {
        return bad(format!("schema_version is not {}", SCHEMA_VERSION));
    }
    if s_of(field(sch, "dictionary_sha256")?) != Some(dict_sha) {
        return Err("schema.json was built for another dictionary (dictionary_sha256)".into());
    }
    let c = field(sch, "constants")?;
    for (k, want) in [("tokens", L::N_TOKENS), ("moves", L::N_MOVES), ("facts", L::N_FACTS), ("slot_options", L::N_SOPT),
                      ("joint_options", L::N_JOINT), ("preview_options", L::N_PREVIEW)] {
        if i_of(field(c, k)?) != Some(want as i64) {
            return bad(format!("constant {}", k));
        }
    }
    if f_of(field(c, "damage_saturation")?) != Some(L::SAT) {
        return bad("constant damage_saturation".into());
    }
    // tensors
    let tensors = match field(sch, "tensors")? {
        Value::Object(kv) => kv,
        _ => return bad("tensors".into()),
    };
    if tensors.len() != L::TENSORS.len() {
        return bad(format!("{} tensors, the encoder writes {}", tensors.len(), L::TENSORS.len()));
    }
    for t in L::TENSORS {
        let s = match py::obj_lookup(tensors, t.name) {
            Some(s) => s,
            None => return bad(format!("tensor {} missing", t.name)),
        };
        let shape: Option<Vec<usize>> = match field(s, "shape")? {
            Value::List(xs) => xs.iter().map(|x| i_of(x).map(|i| i as usize)).collect(),
            _ => None,
        };
        if shape.as_deref() != Some(t.shape) {
            return bad(format!("tensor {} shape", t.name));
        }
        let dt = match t.dt {
            Dt::I64 => "int64",
            Dt::F32 => "float32",
            Dt::Bool => "bool",
        };
        if s_of(field(s, "dtype")?) != Some(dt) {
            return bad(format!("tensor {} dtype", t.name));
        }
        let is_mask = matches!(py::get(s, "mask")?, Some(Value::Bool(true)));
        if is_mask != (t.dt == Dt::Bool) {
            return bad(format!("tensor {} mask flag", t.name));
        }
        if py::get(s, "rows_mask")?.and_then(s_of) != t.rows_mask {
            return bad(format!("tensor {} rows_mask", t.name));
        }
        if !is_mask && py::get(s, "group")?.and_then(s_of) != Some(t.group) {
            return bad(format!("tensor {} group", t.name));
        }
    }
    // vocabularies
    let vocabs = field(sch, "vocabs")?;
    for (name, vals) in L::VOCABS {
        let ok = match field(vocabs, name)? {
            Value::List(xs) => xs.len() == vals.len() && xs.iter().zip(vals.iter()).all(|(x, v)| s_of(x) == Some(v)),
            _ => false,
        };
        if !ok {
            return bad(format!("vocabulary {}", name));
        }
    }
    for (name, n) in L::INDEX_VOCABS {
        if i_of(field(field(vocabs, name)?, "size")?) != Some(*n as i64) {
            return bad(format!("vocabulary {}", name));
        }
    }
    for name in L::DICT_VOCABS {
        if s_of(field(field(vocabs, name)?, "dictionary")?) != Some(name) {
            return bad(format!("vocabulary {}", name));
        }
    }
    if let Value::Object(kv) = vocabs {
        let known = L::VOCABS.len() + L::INDEX_VOCABS.len() + L::DICT_VOCABS.len() + 1; // + desc_vectors
        if kv.len() != known || py::obj_lookup(kv, "desc_vectors").is_none() {
            return bad("the vocabularies listed".into());
        }
    }
    // fields: exactly the layout's columns
    let fields = match field(sch, "fields")? {
        Value::List(xs) => xs,
        _ => return bad("fields".into()),
    };
    let n_cols: usize = L::TENSORS.iter().map(|t| t.cols.len()).sum();
    if fields.len() != n_cols {
        return bad(format!("{} fields, the encoder writes {}", fields.len(), n_cols));
    }
    let mut seen = std::collections::HashSet::new();
    for f in fields {
        let tname = s_of(field(f, "tensor")?).unwrap_or("");
        let name = s_of(field(f, "name")?).unwrap_or("");
        let column = i_of(field(f, "column")?).unwrap_or(-1);
        let t = match L::TENSORS.iter().find(|t| t.name == tname) {
            Some(t) => t,
            None => return bad(format!("field {} of unknown tensor {}", name, tname)),
        };
        let c: &Col = match t.cols.iter().position(|c| c.name == name) {
            Some(i) if i as i64 == column => &t.cols[i],
            _ => return bad(format!("field {}.{} at column {} is not one this encoder writes there", tname, name, column)),
        };
        if !seen.insert((tname.to_string(), name.to_string())) {
            return bad(format!("field {}.{} listed twice", tname, name));
        }
        if s_of(field(f, "kind")?) != Some(c.kind) {
            return bad(format!("field {}.{} kind", tname, name));
        }
        if !matches!(field(f, "name_id")?, Value::Bool(b) if *b == c.name_id) {
            return bad(format!("field {}.{} name_id", tname, name));
        }
        if c.kind == "cat" {
            let v = field(f, "vocab")?;
            let ok = match c.vocab {
                "@slot" => list_eq(v, L::SLOT_VOCAB),
                "@kind" => list_eq(v, L::KIND_VOCAB),
                "@token" => list_eq(v, L::TOKEN_VOCAB),
                name => s_of(v) == Some(name),
            };
            if !ok {
                return bad(format!("field {}.{} vocabulary", tname, name));
            }
        }
        if t.group == "history" {
            if let Some((lo, hi)) = c.range {
                let r = match field(f, "range")? {
                    Value::List(xs) if xs.len() == 2 => (f_of(&xs[0]), f_of(&xs[1])),
                    _ => (None, None),
                };
                if r != (Some(lo), Some(hi)) {
                    return bad(format!("field {}.{} range", tname, name));
                }
            }
            let u = field(f, "unknown_value")?;
            let ok = match c.unknown {
                None => matches!(u, Value::Null),
                Some(x) => i_of(u) == Some(x),
            };
            if !ok {
                return bad(format!("field {}.{} unknown_value", tname, name));
            }
        }
    }
    Ok(())
}

fn list_eq(v: &Value, want: &[&str]) -> bool {
    match v {
        Value::List(xs) => xs.len() == want.len() && xs.iter().zip(want).all(|(x, w)| s_of(x) == Some(w)),
        _ => false,
    }
}

// ------------------------------------------------------------------------------------------------ the move columns
impl Tables {
    /// Dictionary ID: None = unknown (1), "" = none (0); a key not in the dictionary is refused (board.Ctx.did).
    pub(crate) fn did(&self, category: &str, key: Option<&Value>) -> R<i64> {
        match key {
            None | Some(Value::Null) => Ok(self.reserved_unknown),
            Some(Value::Str(s)) => self.did_str(category, s),
            Some(other) => match other {
                Value::List(_) | Value::Object(_) => Err(format!("unhashable type: '{}'", py::type_name(other))),
                _ => Err(format!("{} {:?} is not in the dictionary", category, other)),
            },
        }
    }

    pub(crate) fn did_str(&self, category: &str, key: &str) -> R<i64> {
        if key.is_empty() {
            return Ok(self.reserved_none);
        }
        let n = self.ids[category].get(key).copied().unwrap_or(1);
        if n == self.reserved_unknown {
            return Err(format!("{} {:?} is not in the dictionary", category, key));
        }
        Ok(n)
    }

    /// The dictionary's plain id(): an unknown key gives 1 (history.py's _move_id).
    pub(crate) fn id_or_unknown(&self, category: &str, key: &Value) -> R<i64> {
        match key {
            Value::Str(s) => Ok(self.ids[category].get(s.as_str()).copied().unwrap_or(1)),
            Value::List(_) | Value::Object(_) => Err(format!("unhashable type: '{}'", py::type_name(key))),
            _ => Ok(1),
        }
    }

    /// Description row + 1 (0 when the key is falsy); a key without a row is refused (board.Ctx.desc).
    pub(crate) fn desc_of(&self, category: &str, key: Option<&Value>) -> R<i64> {
        match key {
            Some(k) if py::truthy(k) => match k {
                Value::Str(s) => self.desc_str(category, s),
                Value::List(_) | Value::Object(_) => Err(format!("unhashable type: '{}'", py::type_name(k))),
                _ => Err(format!("no description row for {} {:?}", category, k)),
            },
            _ => Ok(0),
        }
    }

    pub(crate) fn desc_str(&self, category: &str, key: &str) -> R<i64> {
        if key.is_empty() {
            return Ok(0);
        }
        self.desc
            .get(category)
            .and_then(|m| m.get(key))
            .copied()
            .ok_or_else(|| format!("no description row for {} {:?}", category, key))
    }

    /// A local vocabulary index (board.Ctx.loc): None -> "".
    pub(crate) fn loc(&self, vocab: &str, value: Option<&Value>) -> R<i64> {
        let s = match value {
            None | Some(Value::Null) => "",
            Some(Value::Str(s)) => s.as_str(),
            Some(v @ (Value::List(_) | Value::Object(_))) => {
                return Err(format!("unhashable type: '{}'", py::type_name(v)))
            }
            Some(v) => return Err(format!("{:?} is not in the {} vocabulary", v, vocab)),
        };
        self.loc_str(vocab, s)
    }

    pub(crate) fn loc_str(&self, vocab: &str, s: &str) -> R<i64> {
        self.vocab_index[vocab].get(s).copied().ok_or_else(|| format!("{:?} is not in the {} vocabulary", s, vocab))
    }

    fn mega_cols(&self, f: &Value) -> R<MegaCols> {
        let mut types = [0i64; 2];
        for (i, x) in py::iter_items(py::idx(f, "types")?)?.iter().take(2).enumerate() {
            types[i] = self.did_str("types", &py::toid(Some(x))?)?;
        }
        let ability = py::toid(Some(py::idx(f, "ability")?))?;
        let mut base = [0.0; 6];
        for (b, s) in base.iter_mut().zip(["hp", "atk", "def", "spa", "spd", "spe"]) {
            *b = py::float_of(py::idx(py::idx(f, "baseStats")?, s)?)?;
        }
        Ok(MegaCols {
            species: self.did_str("species", &py::toid(Some(py::idx(f, "species")?))?)?,
            types: (types[0], types[1]),
            ability: self.did_str("abilities", &ability)?,
            ability_vec: self.desc_str("abilities", &ability)?,
            base,
        })
    }

    /// board.Ctx.mega_form for every stone and species: the form listed for the species' name, else for its base's.
    fn stone_table(&self, cats: &Value) -> R<HashMap<String, HashMap<i64, MegaCols>>> {
        let mut out = HashMap::new();
        for item in py::iter_items(py::idx(py::idx(cats, "items")?, "entries")?)?.iter() {
            if !py::opt_truthy(py::get(item, "megaStone")?) {
                continue;
            }
            let mut forms = HashMap::new();
            for f in py::iter_items(py::or_list(py::get(item, "mega_forms")?))?.iter() {
                let from = s_of(py::idx(f, "from")?).ok_or("dictionary: a Mega form from no species")?;
                forms.insert(from.to_string(), self.mega_cols(f)?);
            }
            let mut by_species = HashMap::new();
            for s in py::iter_items(py::idx(py::idx(cats, "species")?, "entries")?)?.iter() {
                let name = |k: &str| -> R<Option<&MegaCols>> { Ok(s_of(py::idx(s, k)?).and_then(|n| forms.get(n))) };
                if let Some(f) = name("name")?.or(name("baseSpecies")?) {
                    by_species.insert(i_of(py::idx(s, "n")?).ok_or("dictionary: an id that is not an int")?, f.clone());
                }
            }
            let key = s_of(py::idx(item, "key")?).ok_or("dictionary: a key that is not a str")?;
            out.insert(key.to_string(), by_species);
        }
        Ok(out)
    }

    fn move_cols(&self, key: &str, e: &Value) -> R<MoveCols> {
        use crate::layout::{col, MOVE_NUM as MN};
        let id = self.did_str("moves", key)?;
        let vec = self.desc_str("moves", key)?;
        let type_id = self.did_str("types", &py::toid(Some(py::idx(e, "type")?))?)?;
        let category = self.loc("category", Some(py::idx(e, "category")?))?;
        let target = self.loc("move_target", Some(py::idx(e, "target")?))?;
        let acc = py::idx(e, "accuracy")?;
        let one = N::F(1.0);
        let mut nums = Vec::with_capacity(24);
        let bp = py::num(py::or_zero(py::get(e, "basePower")?))?;
        nums.push((col(MN, "power"), py::to_f(py::pmin(one, N::F(py::div(bp, N::F(250.0))?)))));
        let is_true = matches!(acc, Value::Bool(true));
        nums.push((col(MN, "accuracy"), if is_true { 1.0 } else { py::float_of(acc)? / 100.0 }));
        nums.push((col(MN, "always_hits"), if is_true { 1.0 } else { 0.0 }));
        let pr = py::num(py::or_zero(py::get(e, "priority")?))?;
        nums.push((col(MN, "priority"), py::div(py::pmax(N::I(-7), py::pmin(N::I(7), pr)), N::F(7.0))?));
        let cr = py::num(py::or_zero(py::get(e, "critRatio")?))?;
        nums.push((col(MN, "crit_ratio"), py::to_f(py::pmin(one, N::F(py::div(cr, N::F(4.0))?)))));
        if let Some(mh) = py::get(e, "multihit")? {
            if py::truthy(mh) {
                let (lo, hi) = match mh {
                    Value::Int(_) | Value::Bool(_) => (py::num(mh)?, py::num(mh)?),
                    _ => (py::num(seq_item(mh, 0)?)?, py::num(seq_item(mh, 1)?)?),
                };
                nums.push((col(MN, "multihit_min"), py::to_f(py::pmin(one, N::F(py::div(lo, N::F(10.0))?)))));
                nums.push((col(MN, "multihit_max"), py::to_f(py::pmin(one, N::F(py::div(hi, N::F(10.0))?)))));
            }
        }
        for (k, c) in [("drain", "drain"), ("recoil", "recoil"), ("heal", "heal")] {
            let fr = frac(py::get(e, k)?)?;
            nums.push((col(MN, c), py::to_f(py::pmin(one, N::F(fr)))));
        }
        let sec = py::or_list(py::get(e, "secondaries")?);
        let mut best: Option<N> = None;
        for s in py::iter_items(sec)?.iter() {
            let ch = py::num(py::or_zero(py::get(s, "chance")?))?;
            let v = py::pmin(N::I(100), ch);
            best = Some(match best {
                None => v,
                Some(b) => py::pmax(b, v),
            });
        }
        nums.push((col(MN, "secondary_chance"), py::div(best.unwrap_or(N::I(0)), N::F(100.0))?));
        for (k, c) in [("selfSwitch", "self_switch"), ("breaksProtect", "breaks_protect"), ("ignoreAbility", "ignore_ability")] {
            nums.push((col(MN, c), if py::opt_truthy(py::get(e, k)?) { 1.0 } else { 0.0 }));
        }
        let flags = py::or_obj(py::get(e, "flags")?);
        for (k, c) in [("contact", "flag_contact"), ("sound", "flag_sound"), ("punch", "flag_punch"), ("bite", "flag_bite"),
                       ("slicing", "flag_slicing"), ("bullet", "flag_bullet"), ("pulse", "flag_pulse"), ("wind", "flag_wind"),
                       ("protect", "flag_protect"), ("powder", "flag_powder")] {
            nums.push((col(MN, c), if py::opt_truthy(py::get(flags, k)?) { 1.0 } else { 0.0 }));
        }
        Ok(MoveCols { id, vec, type_id, category, target, nums })
    }
}

/// x[i] of a list (mh[0], mh[1]); a str's characters or a dict's int keys would also index in Python, but no
/// dictionary entry has them.
fn seq_item(v: &Value, i: usize) -> R<&Value> {
    match v {
        Value::List(xs) => xs.get(i).ok_or_else(|| "IndexError: list index out of range".to_string()),
        other => Err(format!("'{}' object is not subscriptable by int", py::type_name(other))),
    }
}

/// board._frac: x[0] / x[1] for a two-item list with a truthy divisor, else float(x or 0).
fn frac(x: Option<&Value>) -> R<f64> {
    if let Some(Value::List(xs)) = x {
        if xs.len() == 2 && py::truthy(&xs[1]) {
            return py::div(py::num(&xs[0])?, py::num(&xs[1])?);
        }
    }
    match x {
        Some(v) if py::truthy(v) => py::float_of(v),
        _ => Ok(0.0),
    }
}

impl Tables {
    pub fn load(root: &Path) -> Result<Tables, String> {
        // the dictionary
        let (dict_body, dict_sha) = read_checked(root, "data/dictionary.json")?;
        let raw = parse_json(&dict_body, "data/dictionary.json")?;
        if !matches!(py::get(&raw, "kind")?, Some(v) if py::eq_str(v, "vespasian-dictionary")) {
            return Err("data/dictionary.json: not a dictionary file".into());
        }
        py::idx(&raw, "dictionary_version")?;
        py::idx(&raw, "layout_version")?;
        let reserved = py::idx(&raw, "reserved")?;
        let res = |k: &str| -> R<i64> { i_of(py::idx(reserved, k)?).ok_or_else(|| format!("reserved {} is not an int", k)) };
        let reserved_none = res("none")?;
        let reserved_unknown = res("unknown")?;
        let cats = py::idx(&raw, "categories")?;
        let mut ids: HashMap<&'static str, HashMap<String, i64>> = HashMap::new();
        for cat in L::DICT_VOCABS {
            let c = py::idx(cats, cat)?;
            let mut m = HashMap::new();
            for e in py::iter_items(py::idx(c, "entries")?)?.iter() {
                let key = s_of(py::idx(e, "key")?).ok_or("dictionary: a key that is not a str")?;
                let n = i_of(py::idx(e, "n")?).ok_or("dictionary: an id that is not an int")?;
                m.insert(key.to_string(), n);
            }
            if let Some(Value::Object(al)) = py::get(c, "aliases")? {
                for (alias, base) in al {
                    let b = s_of(base).ok_or("dictionary: an alias base that is not a str")?;
                    let n = *m.get(b).ok_or_else(|| format!("dictionary: alias {} of missing {}", alias, b))?;
                    m.insert(alias.to_string(), n);
                }
            }
            ids.insert(cat, m);
        }
        // the description rows (vespasian/dictionary/vectors.py load)
        let sums_text = String::from_utf8(read(root, "data/desc-vectors.sha256")?).map_err(|_| "desc-vectors.sha256: not text")?;
        let mut sums: HashMap<String, String> = HashMap::new();
        for line in sums_text.lines() {
            let (h, name) = line.split_once("  ").unwrap_or((line, ""));
            sums.insert(name.to_string(), h.to_string());
        }
        let mut blobs = HashMap::new();
        for name in ["desc-vectors.npy", "desc-vectors.json"] {
            let body = read(root, &format!("data/{}", name))?;
            if Some(&hex(&Sha256::digest(&body))) != sums.get(name) {
                return Err(format!("data/{}: checksum does not match", name));
            }
            blobs.insert(name, body);
        }
        let meta = parse_json(&blobs["desc-vectors.json"], "data/desc-vectors.json")?;
        if s_of(py::idx(&meta, "dictionary_sha256")?) != Some(dict_sha.as_str()) {
            return Err("the description vectors were built from a different dictionary".into());
        }
        if s_of(py::idx(&meta, "npy_sha256")?).map(str::to_string) != sums.get("desc-vectors.npy").cloned() {
            return Err("npy_sha256 in the description metadata does not match".into());
        }
        let rows = py::idx(&meta, "rows")?;
        let mut desc: HashMap<&'static str, HashMap<String, i64>> = HashMap::new();
        for (i, r) in py::iter_items(rows)?.iter().enumerate() {
            let c = s_of(py::idx(r, "category")?).ok_or("description row: category is not a str")?;
            let k = s_of(py::idx(r, "key")?).ok_or("description row: key is not a str")?;
            let cat: &'static str = match c {
                "moves" => "moves",
                "items" => "items",
                "abilities" => "abilities",
                "species" => "species",
                _ => continue, // a category the encoder never looks up
            };
            desc.entry(cat).or_default().insert(k.to_string(), i as i64 + 1);
        }
        // the schema
        let schema_body = read(root, "vespasian/encoder/schema.json")?;
        let schema = parse_json(&schema_body, "vespasian/encoder/schema.json")?;
        check_schema(&schema, &dict_sha)?;
        for (name, vals) in L::VOCABS {
            if vals.len() >= 65_536 {
                return Err(format!("vocabulary {} does not fit the wire block's u16", name));
            }
        }
        for cat in L::DICT_VOCABS {
            if ids[cat].values().any(|n| !(0..65_536).contains(n)) {
                return Err(format!("dictionary {}: an ID does not fit the wire block's u16", cat));
            }
        }
        if py::iter_items(rows)?.len() + 1 >= 65_536 {
            return Err("description rows do not fit the wire block's u16".into());
        }
        let schema_digest = Sha256::digest(&schema_body);
        let mut schema_id = [0u8; 8];
        schema_id.copy_from_slice(&schema_digest[..8]);
        let mut vocab_index = HashMap::new();
        for (name, vals) in L::VOCABS {
            vocab_index.insert(*name, vals.iter().enumerate().map(|(i, v)| (*v, i as i64)).collect());
        }
        let mut name_id_cols = Vec::new();
        for t in L::TENSORS {
            for (i, c) in t.cols.iter().enumerate() {
                if c.name_id {
                    name_id_cols.push((t.name, i));
                }
            }
        }
        let mut tables = Tables {
            schema_sha256: hex(&schema_digest),
            dictionary_sha256: dict_sha,
            schema_id,
            reserved_none,
            reserved_unknown,
            ids,
            desc,
            moves: HashMap::new(),
            stones: HashMap::new(),
            vocab_index,
            name_id_cols,
        };
        // every move entry's columns, computed once (ctx.entries["moves"]: the last entry of a key wins)
        let mut entries: Vec<(String, Value)> = Vec::new();
        for e in py::iter_items(py::idx(py::idx(cats, "moves")?, "entries")?)?.iter() {
            let key = s_of(py::idx(e, "key")?).unwrap().to_string();
            if let Some(slot) = entries.iter_mut().find(|(k, _)| *k == key) {
                slot.1 = e.clone();
            } else {
                entries.push((key, e.clone()));
            }
        }
        let mut moves = HashMap::new();
        for (key, e) in &entries {
            moves.insert(key.clone(), tables.move_cols(key, e));
        }
        tables.moves = moves;
        tables.stones = tables.stone_table(cats)?;
        Ok(tables)
    }
}
