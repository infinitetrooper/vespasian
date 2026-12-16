//! JSON read with Python's json semantics and Python's json.dumps(sort_keys=True) (the fact rows' sort key):
//! every line of encoder/fixtures/pyjson.tsv and floats.tsv, written by the Python answer key
//! (tests/phase4/rsenc_fixtures.py). Written before the code: fails until vespasian_encoder::pyjson is written.

use std::fs;
use std::path::PathBuf;
use vespasian_encoder::pyjson::{dumps_sorted, float_repr, parse, Value};

fn fixture(name: &str) -> String {
    let p = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../fixtures").join(name);
    fs::read_to_string(&p).unwrap_or_else(|e| panic!("{}: {}", p.display(), e))
}

/// The kind tree tests/phase4/rsenc_fixtures.py writes (_kinds): i, f, b, n, s, [..], {"key":..} in key order.
fn kinds(v: &Value) -> String {
    match v {
        Value::Null => "n".into(),
        Value::Bool(_) => "b".into(),
        Value::Int(_) => "i".into(),
        Value::Float(_) => "f".into(),
        Value::Str(_) => "s".into(),
        Value::List(xs) => format!("[{}]", xs.iter().map(kinds).collect::<Vec<_>>().join(",")),
        Value::Object(kv) => format!(
            "{{{}}}",
            kv.iter().map(|(k, x)| format!("{}:{}", dumps_sorted(&Value::Str(k.clone())), kinds(x))).collect::<Vec<_>>().join(",")
        ),
    }
}

#[test]
fn parse_and_dumps_equal_python_on_every_fixture_line() {
    let text = fixture("pyjson.tsv");
    let mut n = 0;
    let mut bad = Vec::new();
    for line in text.lines() {
        let cols: Vec<&str> = line.split('\t').collect();
        assert_eq!(cols.len(), 3, "fixture line has 3 columns: {line}");
        let v = match parse(cols[0]) {
            Ok(v) => v,
            Err(e) => {
                bad.push(format!("parse failed: {e}: {}", cols[0]));
                continue;
            }
        };
        if dumps_sorted(&v) != cols[1] {
            bad.push(format!("dumps: {} -> {} (Python {})", cols[0], dumps_sorted(&v), cols[1]));
        }
        if kinds(&v) != cols[2] {
            bad.push(format!("kinds: {} -> {} (Python {})", cols[0], kinds(&v), cols[2]));
        }
        n += 1;
    }
    assert!(n >= 1500, "{n} fixture lines");
    assert!(bad.is_empty(), "{} of {} lines differ; first: {:?}", bad.len(), n, &bad[..bad.len().min(5)]);
}

#[test]
fn float_repr_equals_python_repr() {
    let text = fixture("floats.tsv");
    let mut bad = Vec::new();
    let mut n = 0;
    for line in text.lines() {
        let (bits, want) = line.split_once('\t').expect("two columns");
        let x = f64::from_bits(u64::from_str_radix(bits, 16).unwrap());
        let got = float_repr(x);
        if got != want {
            bad.push(format!("{bits}: {got} (Python {want})"));
        }
        n += 1;
    }
    assert!(n >= 8000);
    assert!(bad.is_empty(), "{} of {} differ; first: {:?}", bad.len(), n, &bad[..bad.len().min(5)]);
}

#[test]
fn ints_and_floats_are_told_apart_like_python() {
    assert_eq!(parse("5").unwrap(), Value::Int(5));
    assert_eq!(parse("5.0").unwrap(), Value::Float(5.0));
    assert_eq!(parse("5e0").unwrap(), Value::Float(5.0));
    assert_eq!(parse("-0").unwrap(), Value::Int(0));
    assert_eq!(parse("1e+21").unwrap(), Value::Float(1e21));
}

#[test]
fn key_order_kept_and_a_repeated_key_keeps_its_first_place_and_last_value() {
    let v = parse(r#"{"b":1,"a":2,"b":3}"#).unwrap();
    assert_eq!(v, Value::Object(vec![("b".into(), Value::Int(3)), ("a".into(), Value::Int(2))]));
}

#[test]
fn malformed_json_is_refused() {
    for t in ["", "{", "[1,]", "{\"a\":}", "nul", "01", "1.", ".5", "\"\\x\"", "[1] 2", "NaN"] {
        assert!(parse(t).is_err(), "accepted {t:?}");
    }
}
