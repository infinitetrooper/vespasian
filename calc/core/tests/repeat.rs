//! The guesses of a hidden Pokémon's spread share one computed hit (hidden.rs `Template`, damage.rs `Formula`). Here every
//! damage scenario is asked again with its target hidden, and with its attacker hidden, and every shared answer has to be
//! the one a computation of its own gives: the bucket values at every HP the shown percentage allows, the guaranteed
//! range, and the knockouts.

use std::fs;
use std::path::{Path, PathBuf};
use vespasian_calc::hidden::{self, Guesser, Guesses, Hidden, Kos, Memo, Role};
use vespasian_calc::input::{decode, Input, Mon};
use vespasian_calc::{damage, decode_request, DamageOut, Kind, Request};

const ROW: &str = "test";

fn load_table() {
    // spreads far apart, and some that agree on the stats a hit reads
    let spreads = ["Adamant:0/32/0/0/0/32", "Modest:32/0/0/32/0/2", "Bold:32/0/32/0/2/0", "Calm:32/0/2/0/32/0", "Serious:0/0/0/0/0/0",
        "Jolly:2/32/0/0/0/32", "Timid:2/0/0/32/0/32", "Quiet:32/0/0/32/2/0", "Lonely:11/11/11/11/11/11"];
    let rows: Vec<_> = spreads.iter().map(|s| serde_json::json!({"weight": 1.0, "rep": s, "members": [s]})).collect();
    hidden::load_table(&serde_json::json!({"stats_table_sha256": "test", "rows": {ROW: rows}}).to_string()).unwrap();
}

fn scenarios(dir: &Path, out: &mut Vec<(String, Input, Request)>) {
    let mut paths: Vec<PathBuf> = fs::read_dir(dir).unwrap().map(|e| e.unwrap().path()).collect();
    paths.sort();
    for p in paths {
        if p.is_dir() {
            if !["speed", "narrowing"].contains(&p.file_name().unwrap().to_str().unwrap()) {
                scenarios(&p, out);
            }
            continue;
        }
        let s: serde_json::Value = serde_json::from_str(&fs::read_to_string(&p).unwrap()).unwrap();
        let ints = |key: &str| s["packed"][key].as_array().unwrap().iter().map(|x| x.as_i64().unwrap() as i32).collect::<Vec<_>>();
        out.push((s["name"].as_str().unwrap().to_string(), decode(&ints("input"), &[]).unwrap(), decode_request(&ints("request"), &[]).unwrap()));
    }
}

fn mon_mut(input: &mut Input, slot: (usize, usize)) -> &mut Mon {
    let side = if slot.0 == 0 { &mut input.sides.p1 } else { &mut input.sides.p2 };
    let k = side.active[slot.1].unwrap() as usize;
    &mut side.mons[k]
}

/// The battle as the other player sees it: the Pokémon in `slot` without its stats, spread and exact HP.
fn hide(input: &Input, slot: (usize, usize)) -> Input {
    use vespasian_calc::input::{ids, Sym};
    let mut input = input.clone();
    input.side = if slot.0 == 0 { ids::P2 } else { ids::P1 };
    let m = mon_mut(&mut input, slot);
    if let (Some(hp), Some(maxhp)) = (m.hp, m.maxhp) {
        let (pct, mark) = hidden::shown(hp as i64, maxhp as i64);
        m.hp_percent = Some(pct as i32);
        m.hp_mark = [Sym::EMPTY, ids::Y, ids::R, ids::G][mark as usize];
    }
    (m.stats, m.spread, m.hp, m.maxhp) = (None, None, None, None);
    input
}

type Lists = (Kind, Option<String>, Vec<i64>, Vec<i64>, Vec<i64>, Vec<i64>, Option<i32>, Option<vespasian_calc::Accuracy>);

fn lists(o: &DamageOut) -> Lists {
    (o.kind, o.not_computed.clone(), o.rolls.to_vec(), o.crit_rolls.to_vec(), o.dealt.to_vec(), o.crit_dealt.to_vec(), o.type_mod, o.accuracy)
}

#[derive(Default)]
struct Seen {
    repeated: usize,
    ranges: usize,
    powers: usize,
    kos: usize,
}

fn check(name: &str, input: &Input, req: &Request, h: Hidden, seen: &mut Seen) {
    let table = hidden::table().unwrap();
    let buckets = &table.rows[ROW];
    let all: Vec<usize> = (0..buckets.len()).collect();
    let mut alone = Guesser::new(input, h);
    if alone.blocker.is_some() {
        return;
    }
    let reps: Vec<[i32; 6]> = buckets.iter().map(|b| alone.stats_for(&b.members[b.rep]).unwrap()).collect();
    let mut guess = |b: usize, hp: Option<(i64, i64)>| {
        let rep = &buckets[b].members[buckets[b].rep];
        alone.set(rep.nature, &rep.sp, &reps[b], hp);
        let out = damage::damage(&alone.input, &[], req).unwrap();
        (lists(&out), out.formulas.is_some())
    };

    // the bucket values, after the range as the facts ask for them
    let (mut g, mut memo) = (Guesser::new(input, h), Memo::new());
    let range = hidden::range_with(&mut g, &[], req, &mut memo);
    let values = hidden::bucket_values_with(&mut g, &[], req, ROW, &all, true, &mut memo).unwrap();
    // what the knockouts should be: index.js koStatements on the values computed one by one
    let mut kos: Result<Vec<(bool, bool)>, String> = Ok(Vec::new());
    let mut stopped = None;
    let shown = {
        let mut hidden = input.clone();
        let m = mon_mut(&mut hidden, if h.role == Role::Attacker { req.attacker } else { req.target }).clone();
        (m.hp_percent.unwrap_or(0) as i64, hidden::mark_code(m.hp_mark))
    };
    let mut hit_input = input.clone();
    let target_hp = mon_mut(&mut hit_input, req.target).hp;
    for b in 0..buckets.len() {
        let (want, repeats) = guess(b, None);
        seen.repeated += repeats as usize;
        let at: Vec<(i64, Lists)> = if h.role == Role::Target && want.0 == Kind::Damage {
            let maxhp = reps[b][0] as i64;
            hidden::band(maxhp, shown.0, shown.1).map(|hp| (hp, guess(b, Some((hp, maxhp))).0)).collect()
        } else {
            Vec::new()
        };
        if let Some(cause) = at.iter().find_map(|(_, l)| l.1.clone()) {
            stopped.get_or_insert(cause);
        }
        if stopped.is_none() {
            let got = values[b].as_ref().unwrap();
            assert_eq!(lists(&got.out), want, "{name}: bucket {b} of the hidden {:?}", h.role);
            let band: Vec<_> = got.band.iter().map(|(hp, d, c)| (*hp, d.to_vec(), c.to_vec())).collect();
            let alone: Vec<_> = at.iter().map(|(hp, l)| (*hp, l.4.clone(), l.5.clone())).collect();
            assert_eq!(band, alone, "{name}: bucket {b} at each HP");
        }
        let ko = |dealt: &[i64], hp: i64| (dealt.iter().all(|&v| v >= hp), dealt.iter().any(|&v| v >= hp));
        let none = || Err("a bucket representative has no values after the damage step".to_string());
        let one = match (&want.1, want.0, h.role) {
            (Some(c), _, _) => Err(c.clone()),
            (None, kind, _) if kind != Kind::Damage => Ok((false, false)),
            (None, _, Role::Attacker) => target_hp.filter(|_| !want.4.is_empty()).map_or_else(none, |hp| Ok(ko(&want.4, hp as i64))),
            (None, _, Role::Target) if at.is_empty() => none(),
            (None, _, Role::Target) => {
                let each = || at.iter().map(|(hp, l)| ko(&l.4, *hp));
                Ok((each().all(|x| x.0), each().any(|x| x.1)))
            }
        };
        kos = kos.and_then(|mut list| one.map(|x| { list.push(x); list }));
    }
    if let Some(cause) = stopped {
        assert_eq!(values.len(), 1);
        assert_eq!(values[0].as_ref().err(), Some(&cause), "{name}");
        kos = Err(cause);
    }
    let (mut g, mut memo) = (Guesser::new(input, h), Memo::new());
    let species = hidden::stats_species(&(if h.side == 0 { &input.sides.p1 } else { &input.sides.p2 }).mons[h.index]);
    let guesses = Guesses::new(ROW, table.row_stats(ROW, species).unwrap(), all.clone().into()).unwrap();
    assert_eq!(hidden::range_with(&mut g, &[], req, &mut memo), range, "{name}: the same range again");
    assert_eq!(hidden::bucket_kos(&mut g, &[], req, Ok(&guesses), &range, &mut memo).map(|k| match k {
        Kos::Same(ko) => vec![ko; all.len()],
        Kos::Each(list) => list,
    }), kos, "{name}: knockouts, hidden {:?}", h.role);
    seen.kos += kos.is_ok() as usize;

    // a range found at the corners holds the lowest and the highest value of all 32 corners of the five stats
    let Ok(range) = range else { return };
    if range.kind != Kind::Damage || range.method.every_value {
        return;
    }
    // a power from the hidden HP: also at every HP the shown percentage allows
    let hps: Vec<Option<(i64, i64)>> = if range.method.every_hp {
        let (least, most) = guess_corners(&g)[0];
        (least..=most).flat_map(|m| hidden::band(m as i64, shown.0, shown.1).map(move |hp| Some((hp, m as i64)))).collect()
    } else {
        vec![None]
    };
    let lows = guess_corners(&g);
    let mut found: Option<[(i64, i64); 4]> = None;
    for corner in 0..32 {
        let mut s = lows.map(|x| x.0);
        for i in 0..5 {
            if corner & (1 << i) != 0 {
                s[i + 1] = lows[i + 1].1;
            }
        }
        for hp in &hps {
            g.set(vespasian_calc::input::sym_of("Serious").unwrap(), &[0; 6], &s, *hp);
            let out = damage::damage(&g.input, &[], req).unwrap();
            let ends = [&out.rolls, &out.crit_rolls, &out.dealt, &out.crit_dealt]
                .map(|l| (l.iter().copied().min().unwrap_or(i64::MAX), l.iter().copied().max().unwrap_or(i64::MIN)));
            found = Some(found.map_or(ends, |f| [0, 1, 2, 3].map(|i| (f[i].0.min(ends[i].0), f[i].1.max(ends[i].1)))));
        }
    }
    let f = found.unwrap();
    assert_eq!([(range.lo, range.hi), (range.crit_lo, range.crit_hi)], [f[0], f[1]], "{name}: range, hidden {:?}", h.role);
    if let Some((lo, hi, crit_lo, crit_hi)) = range.dealt {
        assert_eq!([(lo, hi), (crit_lo, crit_hi)], [f[2], f[3]], "{name}: range after the damage step");
    }
    seen.ranges += 1;
    seen.powers += range.method.every_hp as usize;
}

/// Each stat's lowest and highest legal value (hp atk def spa spd spe) for the Guesser's Pokémon.
fn guess_corners(g: &Guesser) -> [(i32, i32); 6] {
    let side = if g.hidden.side == 0 { &g.input.sides.p1 } else { &g.input.sides.p2 };
    let base = vespasian_calc::dex::species_data(hidden::stats_species(&side.mons[g.hidden.index])).unwrap().base;
    [0, 1, 2, 3, 4, 5].map(|i| hidden::legal_extremes(base[i], i))
}

#[test]
fn a_shared_hit_gives_what_each_guess_gives_alone() {
    load_table();
    let mut list = Vec::new();
    scenarios(&PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../scenarios"), &mut list);
    let mut seen = Seen::default();
    for (name, input, req) in &list {
        for slot in [req.target, req.attacker] {
            let mut hidden = hide(input, slot);
            if req.target.0 == req.attacker.0 {
                continue; // no player sees a hit between two of the opponent's Pokémon
            }
            let Ok(Some(h)) = hidden::find_hidden(&hidden, req) else { continue };
            check(name, &hidden, req, h, &mut seen);
            // the hidden Pokémon's partner in the hit has exactly one guess's stats: that guess is told apart
            let reps = Guesser::new(&hidden, h).stats_for(&hidden::table().unwrap().rows[ROW][0].members[0]);
            let other = if slot == req.target { req.attacker } else { req.target };
            if let Some(rep) = reps {
                mon_mut(&mut hidden, other).stats = Some(hidden::stats_of(&rep));
                check(name, &hidden, req, h, &mut seen);
            }
        }
    }
    assert!(seen.repeated > 5000 && seen.ranges > 500 && seen.kos > 500 && seen.powers > 0, "{} guesses that repeat a hit, {} ranges, {} of them over powers, {} knockouts",
        seen.repeated, seen.ranges, seen.powers, seen.kos);
}

/// The lowest and the highest roll stand for all 16, also for a hit so large that 16 bits cut its higher rolls.
#[test]
fn the_ends_of_a_hit_are_its_lowest_and_highest_roll() {
    use vespasian_calc::input::Stats;
    let mut list = Vec::new();
    scenarios(&PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../scenarios"), &mut list);
    let (mut hits, mut cut) = (0, 0);
    for (name, input, req) in &list {
        for (slot, of_target) in [(req.target, true), (req.attacker, false)] {
            let mut input = input.clone();
            let Some(formulas) = damage::damage(&input, &[], req).unwrap().formulas else { continue };
            for x in [1, 40, 130, 400, 5000, 60000, 2_000_000] {
                // a strong attack on a weak defence, and the other way round
                for stats in [Stats { atk: x, def: 1, spa: x, spd: 1, spe: 100 }, Stats { atk: 90, def: x, spa: 90, spd: x, spe: 100 }] {
                    let m = mon_mut(&mut input, slot);
                    m.stats = Some(stats.clone());
                    let each = formulas.states.map(|f| (f.rolls(of_target, &stats), f.ends(of_target, &stats)));
                    for (rolls, ends) in &each {
                        assert_eq!(*ends, [*rolls.iter().min().unwrap(), *rolls.iter().max().unwrap()], "{name}: {stats:?}");
                        cut += (rolls[0] > rolls[15]) as usize;
                    }
                    // a move that reads those stats for something else as well (Gyro Ball, Shell Side Arm) is another hit
                    vespasian_calc::track::begin(&stats);
                    let out = damage::damage(&input, &[], req).unwrap();
                    if vespasian_calc::track::end().mask & vespasian_calc::track::OTHER == 0 {
                        assert_eq!((&out.rolls, &out.crit_rolls), (&each[0].0, &each[1].0), "{name}: {stats:?}");
                        hits += 1;
                    }
                }
            }
        }
    }
    assert!(hits > 3000 && cut > 50, "{hits} hits, {cut} cut to 16 bits");
}

#[test]
fn a_rows_stats_are_kept_for_a_few_species_only() {
    load_table();
    let table = hidden::table().unwrap();
    let of = |name: &str| table.row_stats(ROW, vespasian_calc::input::sym_of(name).unwrap()).unwrap();
    let first = of("pikachu");
    assert!(std::sync::Arc::ptr_eq(&first, &of("pikachu")));
    let others = ["garchomp", "incineroar", "tyranitar", "gengar", "charizard", "venusaur", "blastoise"];
    assert!(others.len() > hidden::SPECIES_KEPT);
    others.map(of);
    let again = of("pikachu");
    assert!(!std::sync::Arc::ptr_eq(&first, &again), "pikachu's stats were let go");
    assert_eq!((&first.reps, &first.different), (&again.reps, &again.different));
}
