//! Check 3.17b support (written before the code): Showdown's integer arithmetic, ported in
//! `vespasian_calc::arith`, gives exactly the results Showdown's own functions give.
//!
//! The expected values are not typed by hand: `engine/tools/calc_gen.js` runs the pinned Showdown's own
//! `battle.trunc`, `battle.modify`, `battle.chainModify` (through a real event) and `battle.randomizer`
//! (with its random draw forced) over a fixed grid of inputs and writes `calc/fixtures/arith.json`:
//!   {"showdown_commit": "...",
//!    "trunc":      [[value, bits, result], ...],          // bits 0 = Showdown's default
//!    "modify":     [[value, numerator, denominator, result], ...],
//!    "chain":      [[[[num, den], ...], value, result], ...],   // modifiers chained, then applied
//!    "randomizer": [[base_damage, roll_index, result], ...]}    // roll_index i = roll 85 + i %

use std::fs;
use std::path::PathBuf;

use vespasian_calc::arith;

fn fixture() -> serde_json::Value {
    let p = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../fixtures/arith.json");
    serde_json::from_str(&fs::read_to_string(&p).expect("calc/fixtures/arith.json")).expect("valid JSON")
}

fn i(v: &serde_json::Value) -> i64 {
    v.as_i64().expect("integer")
}

#[test]
fn fixture_is_from_the_pinned_showdown() {
    assert_eq!(fixture()["showdown_commit"], "24c80eefdadc02bbcac1d3a3e69c9f89dad244f7");
}

#[test]
fn trunc_matches_showdown() {
    let f = fixture();
    let cases = f["trunc"].as_array().unwrap();
    assert!(!cases.is_empty());
    for c in cases {
        let c = c.as_array().unwrap();
        assert_eq!(arith::trunc(i(&c[0]), i(&c[1]) as u32), i(&c[2]), "trunc({}, {})", c[0], c[1]);
    }
}

#[test]
fn modify_matches_showdown() {
    let f = fixture();
    let cases = f["modify"].as_array().unwrap();
    assert!(cases.len() >= 100);
    for c in cases {
        let c = c.as_array().unwrap();
        assert_eq!(arith::modify(i(&c[0]), i(&c[1]), i(&c[2])), i(&c[3]), "modify({}, {}/{})", c[0], c[1], c[2]);
    }
}

#[test]
fn chain_modify_matches_showdown() {
    let f = fixture();
    let cases = f["chain"].as_array().unwrap();
    assert!(cases.len() >= 100);
    for c in cases {
        let c = c.as_array().unwrap();
        let mods: Vec<(i64, i64)> = c[0]
            .as_array()
            .unwrap()
            .iter()
            .map(|m| (i(&m[0]), i(&m[1])))
            .collect();
        assert_eq!(arith::apply_chain(i(&c[1]), &mods), i(&c[2]), "chain {:?} on {}", mods, c[1]);
    }
}

#[test]
fn randomizer_matches_showdown() {
    let f = fixture();
    let cases = f["randomizer"].as_array().unwrap();
    assert!(cases.len() >= 16);
    for c in cases {
        let c = c.as_array().unwrap();
        assert_eq!(arith::randomizer(i(&c[0]), i(&c[1]) as u8), i(&c[2]), "roll {} of {}", c[1], c[0]);
    }
}

// Added in U3 (the plan allows adding checks): Showdown handlers also pass decimals (chainModify(1.5),
// modify(x, 0.75)), and clampIntRange bounds base power, crit ratio and the type multiplier.
//   "modifyDecimal": [[value, decimal, result], ...]          battle.modify(value, decimal)
//   "chainDecimal":  [[[decimal, ...], value, result], ...]    chainModify(decimal) in one real event
//   "clamp":         [[value, min | null, max | null, result], ...]

fn f(v: &serde_json::Value) -> f64 {
    v.as_f64().expect("number")
}

#[test]
fn decimal_modify_matches_showdown() {
    let fx = fixture();
    let cases = fx["modifyDecimal"].as_array().unwrap();
    assert!(cases.len() >= 100);
    for c in cases {
        let c = c.as_array().unwrap();
        assert_eq!(arith::modify_f(i(&c[0]), f(&c[1]), 1.0), i(&c[2]), "modify({}, {})", c[0], c[1]);
    }
}

#[test]
fn decimal_chain_modify_matches_showdown() {
    let fx = fixture();
    let cases = fx["chainDecimal"].as_array().unwrap();
    assert!(cases.len() >= 100);
    for c in cases {
        let c = c.as_array().unwrap();
        let mut chain = arith::Chain::new();
        for m in c[0].as_array().unwrap() {
            chain.chain_f(f(m), 1.0);
        }
        assert_eq!(chain.apply(i(&c[1])), i(&c[2]), "chain {} on {}", c[0], c[1]);
    }
}

#[test]
fn clamp_int_range_matches_showdown() {
    let fx = fixture();
    let cases = fx["clamp"].as_array().unwrap();
    assert!(!cases.is_empty());
    for c in cases {
        let c = c.as_array().unwrap();
        let lo = c[1].as_i64();
        let hi = c[2].as_i64();
        assert_eq!(arith::clamp_int_range(i(&c[0]), lo, hi), i(&c[3]), "clamp({}, {}, {})", c[0], c[1], c[2]);
    }
}

/// The fast paths of `to_uint32` against its definition (`to_uint32_ref`): the edges of each path, whole and
/// fractional values around every power of two, and random doubles of every size (fixed xorshift seed).
#[test]
fn to_uint32_fast_paths_equal_the_definition() {
    let check = |x: f64| {
        assert_eq!(arith::to_uint32(x), arith::to_uint32_ref(x), "to_uint32({x:?}), bits {:#018x}", x.to_bits());
    };
    let mut edges = vec![0.0, f64::MIN_POSITIVE, f64::from_bits(1), f64::EPSILON, f64::MAX, f64::INFINITY, f64::NAN];
    for p in 0..=80 {
        let v = 2f64.powi(p);
        for d in [-2.0, -1.5, -1.0, -0.5, 0.0, 0.5, 1.0, 1.5, 2.0] {
            edges.push(v + d);
        }
        edges.push(f64::from_bits(v.to_bits() - 1));
        edges.push(f64::from_bits(v.to_bits() + 1));
    }
    for x in edges {
        check(x);
        check(-x);
    }
    let mut s: u64 = 0x9e37_79b9_7f4a_7c15;
    let mut next = || {
        s ^= s << 13;
        s ^= s >> 7;
        s ^= s << 17;
        s
    };
    for _ in 0..2_000_000 {
        let r = next();
        check(f64::from_bits(r)); // any double
        check((r >> 11) as f64 / 4096.0); // the sizes and fractions the formula gives
        check(-((r >> 20) as f64) / 100.0);
    }
}

/// `modify_by` and `randomizer` in whole numbers against Showdown's double arithmetic (`*_ref`): every damage value and
/// modifier size the formula gives, the edges of the exact range, and random values of every size (fixed xorshift seed).
#[test]
fn whole_number_paths_equal_the_double_arithmetic() {
    let edges = [0i64, 1, 2, 99, 100, 101, 2047, 2048, 2049, 4095, 4096, 4097, 65535, 65536, (1 << 21) - 1, 1 << 21,
        (1 << 31) - 1, 1 << 31, (1 << 32) - 1, 1 << 32, 1 << 40, 1 << 53, -1, -4096];
    for value in (0..=2000).chain(edges) {
        for m in (0..=8192).step_by(41).chain([2732, 3072, 4915, 5324, 5325, 6144, 7372]).chain(edges) {
            assert_eq!(arith::modify_by(value, m), arith::modify_by_ref(value, m), "{value} by {m}/4096");
        }
    }
    for base in (0..=20000).chain(edges) {
        for roll in 0..16 {
            assert_eq!(arith::randomizer(base, roll), arith::randomizer_ref(base, roll), "roll {roll} of {base}");
        }
    }
    let mut x = 0x9e37_79b9_7f4a_7c15u64;
    let mut next = || {
        x ^= x << 13;
        x ^= x >> 7;
        x ^= x << 17;
        x
    };
    for _ in 0..2_000_000 {
        let (value, m) = ((next() >> (next() % 54 + 10)) as i64, (next() >> (next() % 40 + 24)) as i64);
        assert_eq!(arith::modify_by(value, m), arith::modify_by_ref(value, m), "{value} by {m}/4096");
        let roll = (next() % 16) as u8;
        assert_eq!(arith::randomizer(value, roll), arith::randomizer_ref(value, roll), "roll {roll} of {value}");
    }
}
