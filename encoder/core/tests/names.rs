//! Name hiding's per-game draw equals vespasian/encoder/names.py bit for bit (check 4.24 through the Rust path):
//! every line of encoder/fixtures/hides.tsv (written by the Python answer key). Written before the code.

use std::fs;
use std::path::PathBuf;
use vespasian_encoder::names::{check_purpose, hides_names};

#[test]
fn hides_names_equals_python_for_every_fixture_seed() {
    let p = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../fixtures/hides.tsv");
    let text = fs::read_to_string(p).unwrap();
    let mut bad = Vec::new();
    let mut n = 0;
    let mut hidden = 0;
    for line in text.lines() {
        let c: Vec<&str> = line.split('\t').collect();
        let seed: i128 = c[0].parse().unwrap();
        let seed64 = seed as u64; // Python: (int(seed) ^ SALT) & (2^64 - 1), i.e. two's complement
        let got = match hides_names(seed64, c[1]) {
            Ok(true) => "1",
            Ok(false) => "0",
            Err(_) => "ValueError",
        };
        if got != c[2] {
            bad.push(format!("{line} -> {got}"));
        }
        if c[1] == "training" && got == "1" {
            hidden += 1;
        }
        n += 1;
    }
    assert!(n > 20_000);
    assert!(hidden > 1_000, "{hidden} training games hidden");
    assert!(bad.is_empty(), "{} of {} differ; first: {:?}", bad.len(), n, &bad[..bad.len().min(5)]);
}

#[test]
fn evaluation_never_hides_and_a_request_to_is_refused() {
    assert!(check_purpose("evaluation", true).is_err());
    assert!(check_purpose("evaluation", false).is_ok());
    assert!(check_purpose("training", true).is_ok());
    assert!(check_purpose("other", false).is_err());
}
