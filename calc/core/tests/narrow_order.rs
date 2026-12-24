//! hidden.rs `narrow_order` against the walk it stands for (engine/src/calc/narrow.js observeOrder with
//! engine/src/calc/speedsource.js orderKeys), written here over `speeds_guesses`' own answers: on every scenario's input,
//! for both sides' slots, either Pokémon first, moves in the move slots and not, and on the same inputs changed to give
//! the rare answers (no stats, a possibly disguised side, a fainted or an empty slot, a move with no priority, Trick Room).

use serde_json::Value;
use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};
use vespasian_calc::hidden::{narrow_order, narrow_order_packed, speeds_guesses, SeenOrder};
use vespasian_calc::input::{decode, ids, Input, PseudoWeather};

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

/// Every scenario's packed input: (file, ints, strings).
fn scenarios() -> Vec<(String, Vec<i32>, Vec<String>)> {
    let mut all = Vec::new();
    files(&PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../scenarios"), &mut all);
    all.sort();
    all.iter().filter_map(|f| {
        let s: Value = serde_json::from_str(&fs::read_to_string(f).unwrap()).unwrap();
        let ints = s["packed"]["input"].as_array()?.iter().map(|x| x.as_i64().unwrap() as i32).collect();
        let strings = s["packed"]["strings"].as_array().map_or(Vec::new(), |a| a.iter().map(|x| x.as_str().unwrap().to_string()).collect());
        Some((f.display().to_string(), ints, strings))
    }).collect()
}

/// The buckets' members by Speed: a Speed in two buckets, one twice in a bucket, a bucket of one member, one of none.
const BUCKETS: &[&[i32]] = &[&[50, 90, 130], &[130, 130, 60], &[200], &[], &[1, 100, 400]];

fn members() -> (Vec<u32>, Vec<i32>) {
    let lens = BUCKETS.iter().map(|b| b.len() as u32).collect();
    let flat = BUCKETS.iter().flat_map(|b| b.iter().flat_map(|&spe| [150, 100, 90, 80, 70, spe])).collect();
    (lens, flat)
}

fn name(slot: (usize, usize)) -> String {
    format!("p{}{}", slot.0 + 1, ["a", "b"][slot.1])
}

/// orderKeys' action speed for a slot, None for its 'not computed'.
fn key(answer: &Value, slot: (usize, usize), queued: &str) -> Option<i64> {
    let speed = answer["speeds"].get(name(slot))?.get("actionSpeed")?.as_i64()?;
    answer["priority"].get(name(slot))?.get(queued)?;
    Some(speed)
}

fn walk(input: &Input, extra: &[String], seen: &SeenOrder, remaining: &[u32]) -> Result<(u32, Vec<bool>), String> {
    let mut asked: BTreeMap<i32, bool> = BTreeMap::new();
    let mut kept = Vec::new();
    for &b in remaining {
        let mut keep = false;
        for &spe in BUCKETS[b as usize] {
            if !asked.contains_key(&spe) {
                let text = speeds_guesses(input.clone(), extra, seen.hidden_slot.0, seen.hidden_index, &[[150, 100, 90, 80, 70, spe]])
                    .map_err(|e| e.to_string())?;
                let answer = &serde_json::from_str::<Value>(&text).unwrap()[0];
                let keys = (key(answer, seen.hidden_slot, seen.hidden_move), key(answer, seen.my_slot, seen.my_move));
                asked.insert(spe, match keys {
                    (Some(h), Some(m)) => if seen.hidden_first { h >= m } else { m >= h },
                    _ => true,
                });
            }
            if asked[&spe] {
                keep = true;
                break;
            }
        }
        kept.push(keep);
    }
    Ok((asked.len() as u32, kept))
}

/// Every question about one input: how many ruled a bucket out, ruled none out, were refused.
fn check(input: &Input, extra: &[String], what: &str) -> [usize; 3] {
    let (lens, flat) = members();
    let orders: [&[u32]; 3] = [&[0, 1, 2, 3, 4], &[4, 1, 0], &[2]];
    let sides = [&input.sides.p1, &input.sides.p2];
    let shown = |(s, p): (usize, usize)| sides[s].active.get(p).copied().flatten().map(|k| k as usize);
    let queued = |slot: (usize, usize)| {
        shown(slot).and_then(|k| sides[slot.0].mons[k].moves.first()).map_or("tackle", |mv| mv.text(extra))
    };
    let mut n = [0; 3];
    for (h, m) in [(1, 0), (0, 1)].into_iter().flat_map(|(hs, ms)| [(0, 0), (1, 0), (0, 1), (1, 1)].map(|(hp, mp)| ((hs, hp), (ms, mp)))) {
        let (index, last) = (shown(h).unwrap_or(0), sides[h.0].mons.len());
        for (hidden_index, hidden_move, my_move) in [(index, queued(h), queued(m)), (index, "nosuchmove", queued(m)),
            (index, queued(h), "struggle"), (last - 1, queued(h), queued(m)), (last, queued(h), queued(m))] {
            for hidden_first in [true, false] {
                let seen = SeenOrder { hidden_slot: h, hidden_move, hidden_index, my_slot: m, my_move, hidden_first };
                let remaining = orders[n.iter().sum::<usize>() % 3];
                let got = narrow_order(input.clone(), extra, &seen, &lens, &flat, remaining).map_err(|e| e.to_string());
                assert_eq!(got, walk(input, extra, &seen, remaining), "{what} {} {}", name(h), name(m));
                n[match got {
                    Err(_) => 2,
                    Ok((_, kept)) => kept.iter().all(|&k| k) as usize,
                }] += 1;
            }
        }
    }
    n
}

#[test]
fn the_walk_is_the_one_over_speeds_guesses() {
    // per kind of input: the answers that ruled a bucket out, ruled none out, were refused
    let mut n: BTreeMap<&str, [usize; 3]> = BTreeMap::new();
    for (i, (file, ints, extra)) in scenarios().into_iter().enumerate() {
        let Ok(input) = decode(&ints, &extra) else { continue };
        let mut changed = input.clone();
        let sides = &mut changed.sides;
        let kind = match i % 7 {
            0 => { sides.p1.mons.iter_mut().chain(sides.p2.mons.iter_mut()).for_each(|m| m.stats = None); "no stats" }
            1 => { sides.p2.illusion = true; "disguised" }
            2 => { sides.p2.active[0] = None; "empty slot" }
            3 => { sides.p1.mons.iter_mut().for_each(|m| m.fainted = true); "fainted" }
            4 => { sides.p1.mons.iter_mut().for_each(|m| m.moves.push(ids::PIKACHU)); "a move without a priority" }
            5 => { sides.p2.mons.iter_mut().for_each(|m| m.item = ids::QUICKCLAW); "random priority" }
            _ => { changed.field.pseudo_weather.push(PseudoWeather { id: ids::TRICKROOM, turns: Some(3) }); "Trick Room" }
        };
        for (kind, input) in [("as it is", &input), (kind, &changed)] {
            let got = check(input, &extra, &format!("{file} ({kind})"));
            let sum = n.entry(kind).or_default();
            for (a, b) in sum.iter_mut().zip(got) {
                *a += b;
            }
        }
    }
    assert_eq!(n.len(), 8, "{n:?}");
    for (kind, [ruled_out, kept, refused]) in &n {
        assert!(*kept > 100 && *refused > 100, "{kind}: {n:?}");
        assert!(*ruled_out > 100 || ["no stats", "disguised", "fainted", "a move without a priority"].contains(kind), "{kind}: {n:?}");
    }
}

#[test]
fn members_that_do_not_fit_are_refused() {
    let (_, ints, extra) = scenarios().swap_remove(0);
    let seen = SeenOrder { hidden_slot: (1, 0), hidden_move: "protect", hidden_index: 0, my_slot: (0, 0), my_move: "protect", hidden_first: true };
    let ask = |lens: &[u32], flat: &[i32], remaining: &[u32]| {
        narrow_order_packed(&ints, &extra, &seen, lens, flat, remaining).map_err(|e| e.to_string())
    };
    let six = [150, 100, 90, 80, 70, 60];
    assert!(ask(&[1], &six, &[0]).is_ok());
    assert!(ask(&[1], &six[..3], &[0]).unwrap_err().contains("not a multiple of 6"));
    assert!(ask(&[2], &six, &[0]).unwrap_err().contains("fewer members"));
    assert!(ask(&[1], &six, &[1]).unwrap_err().contains("no bucket 1"));
}
