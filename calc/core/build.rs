//! Build script of the calculator core. Generates, from the committed generated inputs (written by
//! engine/tools/calc_gen.js from the pinned Showdown and the state reader's schema; never typed by hand):
//!   - input_gen.rs   the packed input's structs and decoder (calc/data/layout.json: the state reader's SCHEMA
//!                    and the string dictionary), the dictionary itself, and one constant per lowercase id
//!   - status_gen.rs  the reviewed statuses of calc/data/handler-status.json (not computed + cause, not
//!                    affecting + reason)
//!   - dex_gen.rs     from calc/data/dex.json (the pinned Champions data): the type chart and the move data the
//!                    core formula reads (U4); move flags and the ability data the condition handlers read (U5);
//!                    species base stats, types and weight, natures and the move data fields ability handlers read (U7)
//!   - rows_gen.rs    from calc/data/handler-rows.json: every handler-table row's kind and dictionary code, so the
//!                    calculator can mark 'not computed' any computation where a row it has not ported is present
//!                    (U4) [C12]
//! The dictionary's sha256 must equal the one recorded in layout.json (and so engine/src/calc/pack.js's).

use serde_json::Value;
use sha2::{Digest, Sha256};
use std::collections::BTreeMap;
use std::fmt::Write as _;
use std::fs;
use std::path::PathBuf;

const KEYWORDS: [&str; 12] = ["move", "type", "ref", "box", "fn", "impl", "match", "mod", "self", "use", "where", "in"];

/// Nicer names for the schema's objects (by "<parent struct>.<key>"; list items get "[]").
fn override_name(parent: &str, key: &str) -> Option<&'static str> {
    Some(match (parent, key) {
        ("Input", "field") => "Field",
        ("Input", "sides") => "Sides",
        ("Sides", "p1") | ("Sides", "p2") => "Side",
        ("Side", "mons[]") => "Mon",
        ("Side", "conditions[]") => "SideCondition",
        ("Field", "pseudoWeather[]") => "PseudoWeather",
        ("Mon", "boosts") => "Boosts",
        ("Mon", "volatiles[]") => "Volatile",
        ("Mon", "attackedBy[]") => "AttackedBy",
        ("Mon", "stats") => "Stats",
        ("Mon", "spread") => "Spread",
        ("Spread", "evs") | ("Spread", "ivs") => "StatTable",
        _ => return None,
    })
}

fn camel(s: &str) -> String {
    let mut out = String::new();
    let mut up = true;
    for c in s.chars() {
        if c.is_ascii_alphanumeric() {
            if up {
                out.extend(c.to_uppercase());
                up = false;
            } else {
                out.push(c);
            }
        } else {
            up = true;
        }
    }
    out
}

fn snake(s: &str) -> String {
    let mut out = String::new();
    for c in s.chars() {
        if c.is_ascii_uppercase() {
            out.push('_');
            out.push(c.to_ascii_lowercase());
        } else {
            out.push(c);
        }
    }
    if KEYWORDS.contains(&out.as_str()) {
        format!("r#{}", out)
    } else {
        out
    }
}

struct Gen {
    /// shape (canonical JSON) -> struct name
    by_shape: BTreeMap<String, String>,
    /// struct name -> fields (json key, rust field, rust type, decode expr, to_json expr)
    structs: Vec<(String, Vec<(String, String, String, String, String)>)>,
}

impl Gen {
    /// Returns (rust type, decode expression over `r`, to_json expression over `v` with strings `s`).
    fn ty(&mut self, t: &Value, parent: &str, key: &str) -> (String, String, String) {
        if let Some(s) = t.as_str() {
            return match s {
                "str" => ("Sym".into(), "r.sym()?".into(), "v.to_json(s)".into()),
                "int" => ("i32".into(), "r.int()?".into(), "Value::from(*v)".into()),
                "int?" => ("Option<i32>".into(), "r.opt_int()?".into(), "v.map(Value::from).unwrap_or(Value::Null)".into()),
                "bool" => ("bool".into(), "r.boolean()?".into(), "Value::from(*v)".into()),
                other => panic!("layout.json: unknown leaf type {}", other),
            };
        }
        let o = t.as_object().expect("layout.json: a type is a string or an object");
        if let Some(inner) = o.get("nullable") {
            let (ty, dec, _) = self.ty(inner, parent, key);
            let tj = self.to_json_of(inner, "x");
            return (
                format!("Option<{}>", ty),
                format!("if !r.boolean()? {{ None }} else {{ Some({}) }}", dec),
                format!("match v {{ None => Value::Null, Some(x) => {} }}", tj),
            );
        }
        if let Some(inner) = o.get("list") {
            let (ty, dec, _) = self.ty(inner, parent, &format!("{}[]", key));
            let tj = self.to_json_of(inner, "x");
            // a side's Pokémon are shared between copies of a battle (input.rs `Mons`)
            let (list, end) = if (parent, key) == ("Side", "mons") { ("Mons".into(), "xs.into()") } else { (format!("Vec<{}>", ty), "xs") };
            return (
                list,
                format!("{{ let n = r.count()?; let mut xs = Vec::with_capacity(n); for _ in 0..n {{ xs.push({}); }} {} }}", dec, end),
                format!("Value::Array(v.iter().map(|x| {}).collect())", tj),
            );
        }
        if let Some(fields) = o.get("obj") {
            let name = self.object(fields, parent, key);
            return (name.clone(), format!("{}::decode(r)?", name), "v.to_json(s)".into());
        }
        panic!("layout.json: unknown type {}", t);
    }

    fn to_json_of(&mut self, t: &Value, var: &str) -> String {
        match t.as_str() {
            Some("str") | None => format!("{}.to_json(s)", var),
            Some("int") | Some("bool") => format!("Value::from(*{})", var),
            Some("int?") => format!("{}.map(Value::from).unwrap_or(Value::Null)", var),
            Some(other) => panic!("layout.json: unknown leaf type {}", other),
        }
    }

    fn object(&mut self, fields: &Value, parent: &str, key: &str) -> String {
        let shape = fields.to_string();
        if let Some(n) = self.by_shape.get(&shape) {
            return n.clone();
        }
        let name = if parent.is_empty() {
            "Input".to_string()
        } else {
            override_name(parent, key)
                .map(|s| s.to_string())
                .unwrap_or_else(|| format!("{}{}", parent, camel(&key.replace("[]", "Item"))))
        };
        self.by_shape.insert(shape, name.clone());
        let mut fs_out = Vec::new();
        for f in fields.as_array().expect("obj fields") {
            let k = f[0].as_str().expect("field key").to_string();
            let (ty, dec, tj) = self.ty(&f[1], &name, &k);
            fs_out.push((k.clone(), snake(&k), ty, dec, tj));
        }
        self.structs.push((name.clone(), fs_out));
        name
    }
}

fn main() {
    let dir = PathBuf::from(std::env::var("CARGO_MANIFEST_DIR").unwrap());
    let data = dir.join("../data");
    let layout_path = data.join("layout.json");
    let status_path = data.join("handler-status.json");
    let dex_path = data.join("dex.json");
    let rows_path = data.join("handler-rows.json");
    println!("cargo:rerun-if-changed={}", layout_path.display());
    println!("cargo:rerun-if-changed={}", status_path.display());
    println!("cargo:rerun-if-changed={}", dex_path.display());
    println!("cargo:rerun-if-changed={}", rows_path.display());
    let out = PathBuf::from(std::env::var("OUT_DIR").unwrap());

    // ---- input_gen.rs -------------------------------------------------------------------------------
    let layout: Value = serde_json::from_str(&fs::read_to_string(&layout_path).expect(
        "calc/data/layout.json is missing: run `node engine/tools/calc_gen.js inputs` first",
    ))
    .expect("layout.json is JSON");
    let dict: Vec<String> = layout["dict"].as_array().expect("layout.dict").iter().map(|x| x.as_str().unwrap().to_string()).collect();
    let sha = Sha256::digest(dict.join("\n").as_bytes());
    let sha_hex: String = sha.iter().map(|b| format!("{:02x}", b)).collect();
    assert_eq!(
        sha_hex,
        layout["dictSha256"].as_str().unwrap(),
        "layout.json: the dictionary's sha256 is not the one recorded"
    );
    assert_eq!(dict.len() as u64, layout["dictSize"].as_u64().unwrap(), "layout.json: dictSize");
    let null_int = layout["nullInt"].as_i64().unwrap();
    assert_eq!(null_int, i32::MIN as i64, "layout.json: nullInt is -2^31");

    let mut g = Gen { by_shape: BTreeMap::new(), structs: Vec::new() };
    let schema = &layout["schema"];
    g.object(&schema["obj"], "", "");

    let mut code = String::new();
    writeln!(code, "// Generated by calc/core/build.rs from calc/data/layout.json. Do not edit.").unwrap();
    writeln!(code, "pub const LAYOUT_VERSION: i64 = {};", layout["version"].as_i64().unwrap()).unwrap();
    writeln!(code, "pub const DICT_SHA256: &str = {:?};", sha_hex).unwrap();
    writeln!(code, "pub const SCHEMA_JSON: &str = {:?};", schema.to_string()).unwrap();
    writeln!(code, "pub static DICT: [&str; {}] = [", dict.len()).unwrap();
    for s in &dict {
        writeln!(code, "    {:?},", s).unwrap();
    }
    writeln!(code, "];").unwrap();
    writeln!(code, "/// One constant per lowercase id in the dictionary (its code).").unwrap();
    writeln!(code, "pub mod ids {{\n    use super::Sym;").unwrap();
    for (i, s) in dict.iter().enumerate() {
        if !s.is_empty() && s.chars().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit()) {
            let mut name = s.to_ascii_uppercase();
            if name.chars().next().unwrap().is_ascii_digit() {
                name = format!("N{}", name);
            }
            writeln!(code, "    pub const {}: Sym = Sym({});", name, i + 1).unwrap();
        }
    }
    writeln!(code, "}}").unwrap();
    for (name, fields) in &g.structs {
        writeln!(code, "#[derive(Clone, Debug, PartialEq)]\npub struct {} {{", name).unwrap();
        for (_, f, ty, _, _) in fields {
            writeln!(code, "    pub {}: {},", f, ty).unwrap();
        }
        writeln!(code, "}}\nimpl {} {{", name).unwrap();
        writeln!(code, "    pub fn decode(r: &mut Reader) -> Result<Self, InputError> {{").unwrap();
        for (_, f, _, dec, _) in fields {
            writeln!(code, "        let {} = {};", f, dec).unwrap();
        }
        let names: Vec<&str> = fields.iter().map(|x| x.1.as_str()).collect();
        writeln!(code, "        Ok({} {{ {} }})\n    }}", name, names.join(", ")).unwrap();
        writeln!(code, "    pub fn to_json(&self, s: &[String]) -> Value {{\n        let mut m = serde_json::Map::new();").unwrap();
        for (k, f, _, _, tj) in fields {
            writeln!(code, "        {{ let v = &self.{}; m.insert({:?}.to_string(), {}); }}", f, k, tj).unwrap();
        }
        writeln!(code, "        let _ = s;\n        Value::Object(m)\n    }}\n}}").unwrap();
    }
    fs::write(out.join("input_gen.rs"), code).unwrap();

    // ---- status_gen.rs ------------------------------------------------------------------------------
    let status: Value = serde_json::from_str(&fs::read_to_string(&status_path).expect(
        "calc/data/handler-status.json is missing: run `node engine/tools/calc_gen.js inputs` first",
    ))
    .expect("handler-status.json is JSON");
    let mut code = String::new();
    writeln!(code, "// Generated by calc/core/build.rs from calc/data/handler-status.json. Do not edit.").unwrap();
    writeln!(code, "pub static STATUS: &[ReviewedStatus] = &[").unwrap();
    let rows = status["rows"].as_object().expect("handler-status.json: rows");
    for (key, v) in rows {
        let (kind, id) = key.split_once(':').expect("handler-status.json: a key is kind:id");
        let st = v["status"].as_str().expect("status");
        let text = match st {
            "not_computed" => v["cause"].as_str().expect("a not_computed row has a cause"),
            "not_affecting" => v["reason"].as_str().expect("a not_affecting row has a reason"),
            other => panic!("handler-status.json: {} has status {}", key, other),
        };
        assert!(!text.is_empty(), "handler-status.json: {} needs a cause or reason", key);
        writeln!(code, "    ReviewedStatus {{ kind: {:?}, id: {:?}, status: {:?}, text: {:?} }},", kind, id, st, text).unwrap();
    }
    writeln!(code, "];").unwrap();
    fs::write(out.join("status_gen.rs"), code).unwrap();

    // ---- dex_gen.rs ---------------------------------------------------------------------------------
    let code_of: BTreeMap<&str, usize> = dict.iter().enumerate().map(|(i, x)| (x.as_str(), i + 1)).collect();
    let dex: Value = serde_json::from_str(&fs::read_to_string(&dex_path).expect(
        "calc/data/dex.json is missing: run `node engine/tools/calc_gen.js inputs` first",
    ))
    .expect("dex.json is JSON");
    let chart = dex["typechart"].as_object().expect("dex.typechart");
    // type names: the type chart's entries (ids) named as Showdown names them (first letter upper case)
    let type_names: Vec<String> = chart
        .keys()
        .map(|k| {
            let mut c = k.chars();
            let f = c.next().unwrap().to_ascii_uppercase();
            format!("{}{}", f, c.as_str())
        })
        .collect();
    for n in &type_names {
        assert!(code_of.contains_key(n.as_str()), "type {} is not in the dictionary", n);
        for (_, e) in chart {
            assert!(e["damageTaken"].get(n).is_some(), "type chart: damageTaken has no {}", n);
        }
    }
    let mut code = String::new();
    writeln!(code, "// Generated by calc/core/build.rs from calc/data/dex.json. Do not edit.").unwrap();
    writeln!(code, "pub const N_TYPES: usize = {};", type_names.len()).unwrap();
    writeln!(code, "pub static TYPE_NAMES: [&str; {}] = {:?};", type_names.len(), type_names).unwrap();
    let type_codes: Vec<usize> = type_names.iter().map(|n| code_of[n.as_str()]).collect();
    writeln!(code, "/// The dictionary code of each type name.").unwrap();
    writeln!(code, "pub static TYPE_CODES: [i32; {}] = {:?};", type_names.len(), type_codes).unwrap();
    writeln!(code, "/// DAMAGE_TAKEN[defending type][attacking type]: Showdown's damageTaken (0 normal, 1 weak, 2 resists, 3 immune).").unwrap();
    writeln!(code, "pub static DAMAGE_TAKEN: [[u8; {}]; {}] = [", type_names.len(), type_names.len()).unwrap();
    for (_, e) in chart {
        let row: Vec<u64> = type_names.iter().map(|n| e["damageTaken"][n.as_str()].as_u64().expect("damageTaken is a number")).collect();
        writeln!(code, "    {:?},", row).unwrap();
    }
    writeln!(code, "];").unwrap();
    // move flags (data/moves.ts `flags`): one bit per flag name the pinned data uses, in name order (U5)
    let mut flag_names: Vec<String> = Vec::new();
    for (_, m) in dex["moves"].as_object().expect("dex.moves") {
        if let Some(f) = m["flags"].as_object() {
            for k in f.keys() {
                if !flag_names.contains(k) {
                    flag_names.push(k.clone());
                }
            }
        }
    }
    flag_names.sort();
    assert!(flag_names.len() <= 64, "more than 64 move flags");
    writeln!(code, "/// Move flags (data/moves.ts `flags`), one bit each (MoveData.flags).").unwrap();
    writeln!(code, "pub mod move_flags {{").unwrap();
    for (i, f) in flag_names.iter().enumerate() {
        writeln!(code, "    pub const {}: u64 = 1 << {};", f.to_ascii_uppercase(), i).unwrap();
    }
    writeln!(code, "}}").unwrap();
    // abilities: the data fields the ported handlers read (data/abilities.ts `flags`, `suppressWeather`) (U5)
    let mut ab_flag_names: Vec<String> = Vec::new();
    for (_, a) in dex["abilities"].as_object().expect("dex.abilities") {
        if let Some(f) = a["flags"].as_object() {
            for k in f.keys() {
                if !ab_flag_names.contains(k) {
                    ab_flag_names.push(k.clone());
                }
            }
        }
    }
    ab_flag_names.sort();
    assert!(ab_flag_names.len() <= 31, "more than 31 ability flags");
    writeln!(code, "/// Ability flags (data/abilities.ts `flags`), one bit each; bit 31 is `suppressWeather`.").unwrap();
    writeln!(code, "pub mod ability_flags {{").unwrap();
    for (i, f) in ab_flag_names.iter().enumerate() {
        writeln!(code, "    pub const {}: u32 = 1 << {};", f.to_ascii_uppercase(), i).unwrap();
    }
    writeln!(code, "    pub const SUPPRESS_WEATHER: u32 = 1 << 31;").unwrap();
    writeln!(code, "}}").unwrap();
    let mut abilities: Vec<(usize, u32)> = Vec::new();
    for (id, a) in dex["abilities"].as_object().expect("dex.abilities") {
        let c = *code_of.get(id.as_str()).unwrap_or_else(|| panic!("ability {} is not in the dictionary", id));
        let mut bits: u32 = 0;
        if let Some(f) = a["flags"].as_object() {
            for (k, v) in f {
                if v.as_i64().unwrap_or(0) != 0 || v.as_bool().unwrap_or(false) {
                    bits |= 1 << ab_flag_names.iter().position(|x| x == k).unwrap();
                }
            }
        }
        if a["suppressWeather"].as_bool().unwrap_or(false) {
            bits |= 1 << 31;
        }
        abilities.push((c, bits));
    }
    abilities.sort();
    writeln!(code, "/// (dictionary code, ability flag bits) of every ability in the pinned data, sorted by code.").unwrap();
    writeln!(code, "pub static ABILITIES: [(i32, u32); {}] = {:?};", abilities.len(), abilities).unwrap();
    // moves, sorted by dictionary code
    let targets = [
        "normal", "any", "adjacentFoe", "adjacentAlly", "adjacentAllyOrSelf", "allAdjacentFoes", "allAdjacent",
        "randomNormal", "self", "all", "allies", "allySide", "foeSide", "allyTeam", "scripted",
    ];
    let mut moves: Vec<(usize, String)> = Vec::new();
    for (id, m) in dex["moves"].as_object().expect("dex.moves") {
        let c = *code_of.get(id.as_str()).unwrap_or_else(|| panic!("move {} is not in the dictionary", id));
        let bp = m["basePower"].as_i64().expect("basePower");
        let ty = m["type"].as_str().expect("type");
        let ty_idx = type_names.iter().position(|n| n == ty).map(|i| i as i64).unwrap_or(-1);
        let cat = match m["category"].as_str().expect("category") {
            "Physical" => 0,
            "Special" => 1,
            "Status" => 2,
            other => panic!("move {}: category {}", id, other),
        };
        let acc = match &m["accuracy"] {
            Value::Bool(true) => -1,
            Value::Number(n) => n.as_i64().unwrap(),
            other => panic!("move {}: accuracy {}", id, other),
        };
        let tg = m["target"].as_str().expect("target");
        let tg_idx = targets.iter().position(|t| *t == tg).unwrap_or_else(|| panic!("move {}: target {}", id, tg));
        let prio = m["priority"].as_i64().unwrap_or(0);
        // dex-moves.ts: ignoreImmunity = data.ignoreImmunity if given, else category === 'Status'. An object
        // value ({Type: true}) is not in the pinned Champions data; a new pin with one stops the build here.
        let ign = match &m["ignoreImmunity"] {
            Value::Null => cat == 2,
            Value::Bool(b) => *b,
            other => panic!("move {}: ignoreImmunity {} (only true / false is ported)", id, other),
        };
        let mut fl: u64 = 0;
        if let Some(f) = m["flags"].as_object() {
            for (k, v) in f {
                if v.as_i64().unwrap_or(0) != 0 || v.as_bool().unwrap_or(false) {
                    fl |= 1 << flag_names.iter().position(|x| x == k).unwrap();
                }
            }
        }
        moves.push((
            c,
            format!(
                "MoveData {{ code: {}, base_power: {}, type_idx: {}, category: {}, accuracy: {}, target: {}, priority: {}, ignore_immunity: {}, flags: {} }}",
                c, bp, ty_idx, cat, acc, tg_idx, prio, ign, fl
            ),
        ));
    }
    moves.sort();
    writeln!(code, "/// Move targets, by index (MoveData.target).").unwrap();
    writeln!(code, "pub static TARGETS: [&str; {}] = {:?};", targets.len(), targets).unwrap();
    writeln!(code, "pub static MOVES: [MoveData; {}] = [", moves.len()).unwrap();
    for (_, m) in &moves {
        writeln!(code, "    {},", m).unwrap();
    }
    writeln!(code, "];").unwrap();
    // ---- added in U7 (abilities) ----
    // species (data/pokedex.ts): base stats and types, which a forme change during the move (Stance Change's
    // Aegislash -> Aegislash-Blade) sets (Pokemon.setSpecies -> Battle.spreadModify / setType)
    let stat_keys = ["hp", "atk", "def", "spa", "spd", "spe"];
    let mut species_rows: Vec<(usize, String)> = Vec::new();
    for (id, s) in dex["species"].as_object().expect("dex.species") {
        if s.get("baseStats").is_none() {
            continue; // a cosmetic forme's entry (its data is its base species')
        }
        let c = *code_of.get(id.as_str()).unwrap_or_else(|| panic!("species {} is not in the dictionary", id));
        let bs: Vec<i64> = stat_keys.iter().map(|k| s["baseStats"][*k].as_i64().expect("baseStats")).collect();
        let types: Vec<usize> = s["types"]
            .as_array()
            .expect("species types")
            .iter()
            .map(|t| *code_of.get(t.as_str().unwrap()).unwrap_or_else(|| panic!("type {} not in the dictionary", t)))
            .collect();
        assert!(!types.is_empty() && types.len() <= 2, "species {}: {} types", id, types.len());
        let t2 = if types.len() > 1 { types[1] } else { 0 };
        // Species.weighthg = weightkg * 10 (sim/dex-species.ts)
        let weighthg = (s["weightkg"].as_f64().expect("weightkg") * 10.0).round() as i64;
        species_rows.push((
            c,
            format!("SpeciesData {{ code: {}, base: {:?}, types: [{}, {}], weighthg: {} }}", c, bs, types[0], t2, weighthg),
        ));
    }
    species_rows.sort();
    // ---- added in U11 (hidden spreads) ----
    // cosmetic formes (Vivillon-Marine, ...): their entry has no data of its own; Showdown gives them their base
    // species' data (sim/dex-species.ts), so a spread guess uses the base species' base stats (hidden.rs)
    let mut cosmetic: Vec<(usize, usize)> = Vec::new();
    for (id, s) in dex["species"].as_object().expect("dex.species") {
        if s.get("isCosmeticForme").and_then(|v| v.as_bool()) != Some(true) {
            continue;
        }
        let base: String = s["baseSpecies"].as_str().expect("baseSpecies").to_lowercase().chars()
            .filter(|ch| ch.is_ascii_alphanumeric()).collect();
        let c = *code_of.get(id.as_str()).unwrap_or_else(|| panic!("species {} is not in the dictionary", id));
        let b = *code_of.get(base.as_str()).unwrap_or_else(|| panic!("species {} is not in the dictionary", base));
        cosmetic.push((c, b));
    }
    cosmetic.sort();
    writeln!(code, "/// Cosmetic formes: (forme's code, base species' code) (U11).").unwrap();
    writeln!(code, "pub static COSMETIC_FORMES: [(usize, usize); {}] = {:?};", cosmetic.len(), cosmetic).unwrap();
    writeln!(code, "/// Every species in the pinned data: base stats (hp, atk, def, spa, spd, spe), types (0 = none) and weight, by code (U7).").unwrap();
    writeln!(code, "pub static SPECIES: [SpeciesData; {}] = [", species_rows.len()).unwrap();
    for (_, s) in &species_rows {
        writeln!(code, "    {},", s).unwrap();
    }
    writeln!(code, "];").unwrap();
    // natures (data/natures.ts): (name's code, plus stat index, minus stat index; -1 for none), stat index as above
    let mut nature_rows: Vec<(usize, i64, i64)> = Vec::new();
    for (_, n) in dex["natures"].as_object().expect("dex.natures") {
        let name = n["name"].as_str().expect("nature name");
        let c = *code_of.get(name).unwrap_or_else(|| panic!("nature {} is not in the dictionary", name));
        let idx = |k: &str| n[k].as_str().map(|s| stat_keys.iter().position(|x| *x == s).expect("nature stat") as i64).unwrap_or(-1);
        nature_rows.push((c, idx("plus"), idx("minus")));
        // a set may name it by its id (Dex.natures.get takes either)
        let id = name.to_ascii_lowercase();
        if let Some(&ci) = code_of.get(id.as_str()) {
            if ci != c {
                nature_rows.push((ci, idx("plus"), idx("minus")));
            }
        }
    }
    nature_rows.sort();
    writeln!(code, "/// Natures: (name's code, raised stat index, lowered stat index; -1 none), stat order hp atk def spa spd spe (U7).").unwrap();
    writeln!(code, "pub static NATURES: [(i32, i8, i8); {}] = {:?};", nature_rows.len(), nature_rows).unwrap();
    // move data fields the ability handlers read (data/moves.ts): bits of `move_traits`
    let trait_names = ["SECONDARIES", "SHEER_FORCE_BOOST", "RECOIL", "CRASH_DAMAGE", "MULTIHIT", "OHKO", "CALLS_MOVE"];
    writeln!(code, "/// Move data fields the ability handlers read (U7), one bit each (`move_traits_of`).").unwrap();
    writeln!(code, "pub mod move_traits {{").unwrap();
    for (i, t) in trait_names.iter().enumerate() {
        writeln!(code, "    pub const {}: u32 = 1 << {};", t, i).unwrap();
    }
    writeln!(code, "}}").unwrap();
    let mut trait_rows: Vec<(usize, u32)> = Vec::new();
    for (id, m) in dex["moves"].as_object().expect("dex.moves") {
        let c = code_of[id.as_str()];
        let truthy = |v: &Value| match v {
            Value::Null => false,
            Value::Bool(b) => *b,
            Value::Number(n) => n.as_f64().unwrap_or(0.0) != 0.0,
            Value::String(s) => !s.is_empty(),
            _ => true,
        };
        let mut bits = 0u32;
        // Dex Move: secondaries = data.secondaries || (data.secondary && [data.secondary]) (an empty list is truthy)
        if truthy(&m["secondaries"]) || truthy(&m["secondary"]) {
            bits |= 1 << 0;
        }
        for (i, k) in ["hasSheerForceBoost", "recoil", "hasCrashDamage", "multihit", "ohko", "callsMove"].iter().enumerate() {
            if truthy(&m[*k]) {
                bits |= 1 << (i + 1);
            }
        }
        if bits != 0 {
            trait_rows.push((c, bits));
        }
    }
    trait_rows.sort();
    writeln!(code, "/// (move code, move_traits bits) for every move with a trait bit set, sorted by code (U7).").unwrap();
    writeln!(code, "pub static MOVE_TRAITS: [(i32, u32); {}] = {:?};", trait_rows.len(), trait_rows).unwrap();
    fs::write(out.join("dex_gen.rs"), code).unwrap();

    // ---- rows_gen.rs --------------------------------------------------------------------------------
    let rows: Value = serde_json::from_str(&fs::read_to_string(&rows_path).expect(
        "calc/data/handler-rows.json is missing: run `node engine/tools/calc_gen.js inputs` first",
    ))
    .expect("handler-rows.json is JSON");
    // the events that change only speed and action order (the same list as the differential generator's
    // SPEED_ONLY, engine/src/calc/gen/differential.js) (U5)
    const SPEED_EVENTS: [&str; 4] = ["onModifySpe", "onFractionalPriority", "onModifyPriority", "code:getActionSpeed"];
    let mut by_kind: BTreeMap<&str, Vec<(usize, String)>> = BTreeMap::new();
    let mut speed_only: BTreeMap<&str, Vec<usize>> = BTreeMap::new();
    for r in rows["rows"].as_array().expect("handler-rows.json: rows") {
        let kind = r["kind"].as_str().expect("row kind");
        let id = r["id"].as_str().expect("row id").to_string();
        let c = *code_of.get(id.as_str()).unwrap_or_else(|| panic!("handler row {}:{} is not in the dictionary", kind, id));
        let events = r["events"].as_array().expect("row events");
        // Rows reviewed as speed-only although one event is not a speed event (made at the U6-U8 merge):
        // Unburden's onAfterUseItem (added by U6's item-use events) only adds its own volatile, whose one handler is
        // onModifySpe; nothing in a damage computation reads that volatile.
        const SPEED_ONLY_REVIEWED: [(&str, &str, &str); 1] = [("ability", "unburden", "onAfterUseItem")];
        let only_speed = !events.is_empty()
            && events.iter().all(|e| {
                let e = e.as_str().expect("event");
                SPEED_EVENTS.contains(&e.strip_prefix("condition.").unwrap_or(e))
                    || SPEED_ONLY_REVIEWED.iter().any(|&(k, i, ev)| k == kind && i == id && ev == e)
            });
        if only_speed {
            speed_only.entry(kind).or_default().push(c);
        }
        by_kind.entry(kind).or_default().push((c, id));
    }
    let mut code = String::new();
    writeln!(code, "// Generated by calc/core/build.rs from calc/data/handler-rows.json. Do not edit.").unwrap();
    for kind in ["condition", "item", "ability", "move"] {
        let mut v = by_kind.remove(kind).unwrap_or_default();
        v.sort();
        writeln!(code, "/// Dictionary codes of the {} rows, sorted.", kind).unwrap();
        writeln!(
            code,
            "pub static ROWS_{}: [i32; {}] = {:?};",
            kind.to_ascii_uppercase(),
            v.len(),
            v.iter().map(|x| x.0).collect::<Vec<_>>()
        )
        .unwrap();
        let mut sp = speed_only.remove(kind).unwrap_or_default();
        sp.sort();
        writeln!(code, "/// Dictionary codes of the {} rows whose every event is about speed or order only, sorted.", kind).unwrap();
        writeln!(code, "pub static SPEED_ONLY_{}: [i32; {}] = {:?};", kind.to_ascii_uppercase(), sp.len(), sp).unwrap();
    }
    assert!(by_kind.is_empty(), "handler-rows.json: unknown kinds {:?}", by_kind.keys().collect::<Vec<_>>());
    fs::write(out.join("rows_gen.rs"), code).unwrap();

    // ---- moves_gen.rs (U8) --------------------------------------------------------------------------
    gen_moves(&dex, &code_of, &out);
}

/// moves_gen.rs (added in U8) from calc/data/dex.json: the move data fields the move ports read that MoveData does
/// not carry (multi-hit, one-hit KO, fixed damage, the stat overrides, ignoreDefensive / ignoreEvasion, recoil and
/// drain), each species' base Attack and base species (Beat Up, the Mega Stones' TakeItem), each item's Fling
/// power (sim/dex-items.ts: data.fling, 10 for a berry, 80 for a Mega Stone) and each Mega Stone's species map.
fn gen_moves(dex: &Value, code_of: &BTreeMap<&str, usize>, out: &PathBuf) {
    fn id(s: &str) -> String {
        s.chars().filter(|c| c.is_ascii_alphanumeric()).map(|c| c.to_ascii_lowercase()).collect()
    }
    let code = |s: &str| -> usize { *code_of.get(s).unwrap_or_else(|| panic!("{} is not in the dictionary", s)) };
    let stat = |v: &Value, what: &str| -> u8 {
        match v.as_str() {
            None => 0,
            Some("atk") => 1,
            Some("def") => 2,
            Some("spa") => 3,
            Some("spd") => 4,
            Some(other) => panic!("{}: {}", what, other),
        }
    };
    let mut c = String::new();
    writeln!(c, "// Generated by calc/core/build.rs from calc/data/dex.json (U8). Do not edit.").unwrap();
    let mut extra: Vec<(usize, String)> = Vec::new();
    let mut recoil: Vec<usize> = Vec::new();
    for (mid, m) in dex["moves"].as_object().expect("dex.moves") {
        let mc = code(mid);
        let (hmin, hmax) = match &m["multihit"] {
            Value::Null => (0, 0),
            Value::Number(n) => (n.as_i64().unwrap(), n.as_i64().unwrap()),
            Value::Array(a) => (a[0].as_i64().unwrap(), a[1].as_i64().unwrap()),
            other => panic!("move {}: multihit {}", mid, other),
        };
        let ohko = match &m["ohko"] {
            Value::Null => 0,
            Value::Bool(true) => 1,
            Value::String(t) if t == "Ice" => 2,
            other => panic!("move {}: ohko {} (only true / 'Ice' is ported)", mid, other),
        };
        let level = match &m["damage"] {
            Value::Null => false,
            Value::String(t) if t == "level" => true,
            other => panic!("move {}: damage {} (only 'level' is ported)", mid, other),
        };
        let off_target = match m["overrideOffensivePokemon"].as_str() {
            None => false,
            Some("target") => true,
            Some(o) => panic!("move {}: overrideOffensivePokemon {}", mid, o),
        };
        for f in ["overrideDefensivePokemon", "ignoreOffensive", "ignoreNegativeOffensive", "ignorePositiveDefensive",
            "ignoreAccuracy", "alwaysHit", "forceSTAB"] {
            assert!(m[f].is_null(), "move {}: {} is not ported", mid, f);
        }
        let b = |f: &str| m[f].as_bool().unwrap_or(false);
        let any = hmin > 0 || ohko > 0 || level || off_target || !m["overrideOffensiveStat"].is_null()
            || !m["overrideDefensiveStat"].is_null() || b("ignoreDefensive") || b("ignoreEvasion") || b("smartTarget")
            || b("multiaccuracy");
        if any {
            extra.push((mc, format!(
                "MoveExtra {{ code: {}, hits: ({}, {}), ohko: {}, level_damage: {}, offensive_pokemon_target: {}, offensive_stat: {}, defensive_stat: {}, ignore_defensive: {}, ignore_evasion: {}, smart_target: {}, multiaccuracy: {} }}",
                mc, hmin, hmax, ohko, level, off_target, stat(&m["overrideOffensiveStat"], mid), stat(&m["overrideDefensiveStat"], mid),
                b("ignoreDefensive"), b("ignoreEvasion"), b("smartTarget"), b("multiaccuracy"))));
        }
        if !m["recoil"].is_null() || !m["drain"].is_null() || b("mindBlownRecoil") || b("chloroblastRecoil") || b("struggleRecoil") {
            recoil.push(mc);
        }
    }
    extra.sort();
    recoil.sort();
    writeln!(c, "pub static MOVE_EXTRA: [MoveExtra; {}] = [", extra.len()).unwrap();
    for (_, e) in &extra {
        writeln!(c, "    {},", e).unwrap();
    }
    writeln!(c, "];").unwrap();
    writeln!(c, "/// Moves that change the user's HP after hitting a Substitute (recoil, drain, Mind Blown / Chloroblast / Struggle recoil).").unwrap();
    writeln!(c, "pub static RECOIL_OR_DRAIN: [i32; {}] = {:?};", recoil.len(), recoil).unwrap();
    // species: (code, base Attack, base species code)
    let mut sp: Vec<(usize, i64, usize)> = Vec::new();
    for (sid, s) in dex["species"].as_object().expect("dex.species") {
        let base = s["baseSpecies"].as_str().map(id).unwrap_or_else(|| sid.clone());
        // a cosmetic forme (Alcremie-Caramel-Swirl, ...) has no stats of its own: Showdown's dex gives it its base
        // species' stats
        let atk = s["baseStats"]["atk"].as_i64().or_else(|| dex["species"][base.as_str()]["baseStats"]["atk"].as_i64())
            .unwrap_or_else(|| panic!("species {}: baseStats.atk", sid));
        sp.push((code(sid), atk, code(&base)));
    }
    sp.sort();
    writeln!(c, "/// (species code, base Attack, base species code), sorted by code.").unwrap();
    writeln!(c, "pub static SPECIES: [(i32, i32, i32); {}] = {:?};", sp.len(), sp).unwrap();
    // items: Fling power and Mega Stone maps
    let mut fling: Vec<(usize, i64)> = Vec::new();
    let mut mega: Vec<(usize, Vec<(usize, usize)>)> = Vec::new();
    for (iid, it) in dex["items"].as_object().expect("dex.items") {
        let ic = code(iid);
        let mut bp = it["fling"]["basePower"].as_i64();
        if it["isBerry"].as_bool().unwrap_or(false) {
            bp = Some(10);
        }
        if let Some(ms) = it["megaStone"].as_object() {
            bp = Some(80);
            let mut pairs: Vec<(usize, usize)> = ms.iter().map(|(k, v)| (code(&id(k)), code(&id(v.as_str().unwrap())))).collect();
            pairs.sort();
            mega.push((ic, pairs));
        }
        if let Some(bp) = bp {
            fling.push((ic, bp));
        }
    }
    fling.sort();
    mega.sort();
    writeln!(c, "/// (item code, Fling base power), sorted by code.").unwrap();
    writeln!(c, "pub static FLING: [(i32, i32); {}] = {:?};", fling.len(), fling).unwrap();
    writeln!(c, "/// (Mega Stone code, its megaStone map as (species code, Mega species code) pairs), sorted by code.").unwrap();
    writeln!(c, "pub static MEGA_STONES: [(i32, &[(i32, i32)]); {}] = [", mega.len()).unwrap();
    for (ic, pairs) in &mega {
        writeln!(c, "    ({}, &{:?}),", ic, pairs).unwrap();
    }
    writeln!(c, "];").unwrap();
    fs::write(out.join("moves_gen.rs"), c).unwrap();
}
