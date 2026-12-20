//! Added in U3: the packed-input decoder (generated from calc/data/layout.json) refuses malformed input
//! instead of guessing, and the request decoder checks every field. That the Rust side decodes exactly what the
//! state reader wrote is checked through the binding on real battles (engine/test/calc_binding.test.js).

use vespasian_calc::input::{self, sym_of, Sym, DICT};

#[test]
fn the_dictionary_is_the_layout_one_and_ids_resolve() {
    assert!(DICT.len() > 1000);
    let tr = sym_of("trickroom").expect("trickroom is in the dictionary");
    assert_eq!(tr, input::ids::TRICKROOM);
    assert_eq!(tr.text(&[]), "trickroom");
    assert_eq!(sym_of(""), Some(Sym::EMPTY));
    assert_eq!(sym_of("not a showdown id at all"), None);
    let extra = vec!["Nickname".to_string()];
    assert_eq!(Sym(-1).text(&extra), "Nickname");
}

#[test]
fn malformed_inputs_are_refused() {
    assert!(input::decode(&[], &[]).is_err(), "empty");
    assert!(input::decode(&[0; 3], &[]).is_err(), "too short");
    // a string code beyond the dictionary
    assert!(input::decode(&[DICT.len() as i32 + 5], &[]).is_err());
    // an extra-string code with no extra strings
    assert!(input::decode(&[-1], &[]).is_err());
}

#[test]
fn requests_are_checked() {
    let mv = input::ids::DRAGONCLAW.0;
    assert!(vespasian_calc::decode_request(&[0, 0, 1, 0, mv, 1], &[]).is_ok());
    assert!(vespasian_calc::decode_request(&[0, 0, 1, 0, mv], &[]).is_err(), "short");
    assert!(vespasian_calc::decode_request(&[2, 0, 1, 0, mv, 1], &[]).is_err(), "side 2");
    assert!(vespasian_calc::decode_request(&[0, 6, 1, 0, mv, 1], &[]).is_err(), "position 6");
    assert!(vespasian_calc::decode_request(&[0, 0, 1, 0, 0, 1], &[]).is_err(), "no move");
    assert!(vespasian_calc::decode_request(&[0, 0, 1, 0, mv, 0], &[]).is_err(), "hit 0");
}

#[test]
fn every_answer_carries_the_not_computed_marker_and_no_values_when_marked() {
    let out = vespasian_calc::DamageOut::not_computed("example cause");
    assert_eq!(out.not_computed.as_deref(), Some("example cause"));
    assert!(out.rolls.is_empty() && out.crit_rolls.is_empty() && out.type_mod.is_none() && out.accuracy.is_none());
}

#[test]
fn the_production_build_has_no_planted_errors() {
    assert_eq!(vespasian_calc::PLANTED, cfg!(feature = "planted"));
}
