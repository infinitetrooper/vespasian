//! Check 3.17b (written before the code): the scenario suite also passes as plain Rust tests, with
//! values identical to the ones the Node binding gives (engine/test/calc_scenarios.test.js runs the same
//! files through the binding; both compare against the same committed expected values, which come from
//! the reference, never typed by hand).
//!
//! Each damage scenario file (calc/scenarios/<category>/<name>.json) carries the calculator's packed input
//! and request exactly as the binding receives them:
//!   {"name", "category", "packed": {"input": [i32...], "request": [i32...]},
//!    "expected": {"kind": "damage"|"immune"|"nodamage", "rolls": [16]|null, "critRolls": [16]|null, ...}}
//! Speed scenarios (calc/scenarios/speed/) carry "expected": {"speeds": {...}, "order": [...]}.

use std::fs;
use std::path::{Path, PathBuf};

fn scenario_files(dir: &Path, out: &mut Vec<PathBuf>) {
    for e in fs::read_dir(dir).expect("calc/scenarios exists") {
        let p = e.unwrap().path();
        if p.is_dir() {
            scenario_files(&p, out);
        } else if p.extension().map_or(false, |x| x == "json") {
            out.push(p);
        }
    }
}

fn ints(v: &serde_json::Value) -> Vec<i32> {
    v.as_array().unwrap().iter().map(|x| x.as_i64().unwrap() as i32).collect()
}

fn type_mod_json(out: &vespasian_calc::DamageOut) -> serde_json::Value {
    match out.type_mod {
        Some(t) => serde_json::json!(t),
        None => serde_json::Value::Null,
    }
}

fn accuracy_json(out: &vespasian_calc::DamageOut) -> serde_json::Value {
    match out.accuracy {
        Some(vespasian_calc::Accuracy::Percent(p)) => serde_json::json!(p),
        Some(vespasian_calc::Accuracy::AlwaysHits) => serde_json::json!(true),
        Some(vespasian_calc::Accuracy::NeverHits) => serde_json::json!(false),
        None => serde_json::Value::Null,
    }
}

fn root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../scenarios")
}

#[test]
fn damage_scenarios_equal_the_reference_values() {
    let mut files = Vec::new();
    scenario_files(&root(), &mut files);
    let mut n = 0;
    let mut failed = Vec::new();
    for f in files.iter().filter(|p| !p.components().any(|c| c.as_os_str() == "speed" || c.as_os_str() == "narrowing")) {
        let s: serde_json::Value = serde_json::from_str(&fs::read_to_string(f).unwrap()).unwrap();
        let input = ints(&s["packed"]["input"]);
        let request = ints(&s["packed"]["request"]);
        let out = vespasian_calc::damage_packed(&input, &request);
        let exp = &s["expected"];
        let same = out.kind_str() == exp["kind"].as_str().unwrap()
            && (exp["rolls"].is_null() || out.rolls.iter().map(|&x| x as i64).collect::<Vec<_>>() == ints(&exp["rolls"]).iter().map(|&x| x as i64).collect::<Vec<_>>())
            && (exp["critRolls"].is_null() || out.crit_rolls.iter().map(|&x| x as i64).collect::<Vec<_>>() == ints(&exp["critRolls"]).iter().map(|&x| x as i64).collect::<Vec<_>>())
            // the type multiplier and the accuracy are compared as values too (plan: "along with the type
            // multiplier and accuracy"), mapped exactly as the binding maps them (calc/node/src/lib.rs)
            && type_mod_json(&out) == exp["typeMod"]
            && accuracy_json(&out) == exp["accuracy"];
        if !same {
            failed.push(s["name"].as_str().unwrap().to_string());
        }
        n += 1;
    }
    assert!(n >= 150, "{} damage scenarios", n);
    assert!(failed.is_empty(), "scenarios not equal to the reference: {:?}", failed);
}

#[test]
fn speed_scenarios_equal_the_reference_values() {
    let mut files = Vec::new();
    scenario_files(&root().join("speed"), &mut files);
    assert!(files.len() >= 7, "{} speed scenarios", files.len());
    for f in files {
        let s: serde_json::Value = serde_json::from_str(&fs::read_to_string(&f).unwrap()).unwrap();
        let out = vespasian_calc::speeds_packed(&ints(&s["packed"]["input"]));
        assert_eq!(out.to_json(), s["expected"], "{}", s["name"]);
    }
}
