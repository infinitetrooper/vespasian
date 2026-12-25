//! The speed answers under many guesses are written as text directly (speed.rs `speeds_text`, hidden.rs
//! `speeds_guesses`): byte for byte the text of `speeds`' answer for the input with each guess set, on every scenario's
//! input and on the same inputs changed to give the answers scenarios seldom have (a 'not computed' slot, a random or a
//! fractional priority, a possibly disguised side, a move named twice, an id that is no move).

use std::fs;
use std::path::{Path, PathBuf};
use vespasian_calc::input::{decode, ids, Input};
use vespasian_calc::{hidden, json_text, speed};

fn files(dir: &Path, out: &mut Vec<PathBuf>) {
    for e in fs::read_dir(dir).expect("calc/scenarios exists") {
        let p = e.unwrap().path();
        if p.is_dir() {
            files(&p, out);
        } else if p.extension().map_or(false, |x| x == "json") {
            out.push(p);
        }
    }
}

fn check(input: &Input, extra: &[String]) -> usize {
    let mut n = 0;
    for side in 0..2 {
        let mons = if side == 0 { input.sides.p1.mons.len() } else { input.sides.p2.mons.len() };
        for index in 0..mons {
            let guesses: Vec<[i32; 6]> =
                [90, 120, 90, 57, 120, 200].iter().enumerate().map(|(i, &spe)| [150, 100 + i as i32, 90, 80, 70, spe]).collect();
            let want: Vec<String> = guesses.iter().map(|g| {
                let mut with = input.clone();
                let m = if side == 0 { &mut with.sides.p1.mons[index] } else { &mut with.sides.p2.mons[index] };
                m.stats = Some(hidden::stats_of(g));
                json_text(&speed::speeds(&with, extra).expect("an input side"))
            }).collect();
            let got = hidden::speeds_guesses(input.clone(), extra, side, index, &guesses).expect("an input side");
            assert_eq!(got, format!("[{}]", want.join(",")));
            n += 1;
        }
    }
    n
}

#[test]
fn the_text_is_the_answers_text() {
    let mut all = Vec::new();
    files(&PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../scenarios"), &mut all);
    all.sort();
    let mut n = 0;
    let mut texts = String::new();
    for (i, f) in all.iter().enumerate() {
        let s: serde_json::Value = serde_json::from_str(&fs::read_to_string(f).unwrap()).unwrap();
        let ints: Vec<i32> = match s["packed"]["input"].as_array() {
            Some(a) => a.iter().map(|x| x.as_i64().unwrap() as i32).collect(),
            None => continue,
        };
        let extra: Vec<String> =
            s["packed"]["strings"].as_array().map_or(Vec::new(), |a| a.iter().map(|x| x.as_str().unwrap().to_string()).collect());
        let Ok(mut input) = decode(&ints, &extra) else { continue };
        n += check(&input, &extra);
        // the rare answers, in turn
        for m in input.sides.p1.mons.iter_mut().chain(input.sides.p2.mons.iter_mut()) {
            match i % 6 {
                0 => m.stats = None,
                1 => m.ability = ids::STALL,
                2 => m.ability = ids::QUICKDRAW,
                3 => m.item = ids::QUICKCLAW,
                4 => m.moves = vec![ids::PROTECT, ids::GRASSYGLIDE, ids::BRAVEBIRD, ids::PROTECT, vespasian_calc::input::Sym::EMPTY],
                _ => m.moves.push(ids::PIKACHU),
            }
        }
        if i % 5 == 0 {
            input.sides.p2.illusion = true;
        }
        n += check(&input, &extra);
        texts.push_str(&json_text(&speed::speeds(&input, &extra).unwrap()));
    }
    assert!(n > 1000, "{n} calls compared");
    for part in ["notComputed", "random", "-0.1", "\"order\":[]", "Illusion", "not in the pinned data"] {
        assert!(texts.contains(part), "no answer had {part}");
    }
}
