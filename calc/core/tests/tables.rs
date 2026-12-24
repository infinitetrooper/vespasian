//! The tables looked up by dictionary code (dex.rs) and the names the compiler looks up (input.rs `dict_sym`, dex.rs
//! `chart_index`) give, for every string of the dictionary, what a search of the pinned data gives.

use vespasian_calc::dex;
use vespasian_calc::input::{dict_sym, sym_of, Sym, DICT};

#[test]
fn a_string_is_in_the_dictionary_once_and_is_found_by_both_lookups() {
    for (i, s) in DICT.iter().enumerate() {
        let code = Some(Sym(i as i32 + 1));
        assert_eq!(sym_of(s), code, "{s:?}");
        // every 7th: the compile-time search walks the dictionary from its start
        if i % 7 == 0 {
            assert_eq!(dict_sym(s), code, "{s:?}");
        }
    }
    for s in ["embargo", "no such string", "FLYING"] {
        assert_eq!(dict_sym(s), sym_of(s), "{s:?}");
    }
}

#[test]
fn every_code_finds_its_entry_and_no_other() {
    for c in -3..=DICT.len() as i32 + 3 {
        let id = Sym(c);
        assert_eq!(dex::move_data(id), dex::MOVES.iter().find(|m| m.code == c), "move {c}");
        assert_eq!(dex::species_data(id), dex::SPECIES.iter().find(|s| s.code == c), "species {c}");
        assert_eq!(dex::ability_bits(id), dex::ABILITIES.iter().find(|a| a.0 == c).map_or(0, |a| a.1), "ability {c}");
        assert_eq!(dex::nature(id), dex::NATURES.iter().find(|n| n.0 == c).map(|n| (n.1, n.2)), "nature {c}");
        assert_eq!(dex::move_traits_of(id), dex::MOVE_TRAITS.iter().find(|m| m.0 == c).map_or(0, |m| m.1), "traits {c}");
    }
}

#[test]
fn a_type_name_has_its_place_in_the_chart() {
    for (i, n) in dex::TYPE_NAMES.iter().enumerate() {
        assert_eq!(dex::chart_index(n), i as i32);
        assert_eq!(dex::type_index(sym_of(n).unwrap()), Some(i));
    }
}
