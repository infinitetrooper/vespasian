//! Battles that start in the middle play on as the battle they were taken
//! from. After samhippie/sr-randbats9's `setupcheck` (MIT).

mod common;

use pikapro::{Battle, BattleOptions, BattleRng, BattleState, Seed, SideId};
use pikapro_check::{Scenario, fixture, try_new_battle};

/// At every decision of every recorded game, builds the battle again (between
/// turns with `from_setup`, inside one with `with_state`) and plays both on
/// with the same luck and random choices: two decisions, or to the end every
/// 16th time.
#[test]
fn battles_built_in_the_middle_play_on_the_same() {
    let paths = fixture::check_manifest(&common::unpacked(), "txt").unwrap_or_else(|e| panic!("{e}"));
    let threads = std::thread::available_parallelism().map_or(1, usize::from);
    let done: Vec<Checked> = std::thread::scope(|scope| {
        let run = |t: usize| {
            let paths = &paths;
            scope.spawn(move || {
                let mut out = Checked::default();
                for (g, path) in paths.iter().enumerate().filter(|(g, _)| g % threads == t) {
                    let text = std::fs::read_to_string(path).expect("readable fixture");
                    let (scenario, _) = fixture::parse(&text).unwrap_or_else(|e| panic!("{}: {e}", path.display()));
                    check(&scenario, g as u64, &path.file_name().unwrap().to_string_lossy(), &mut out);
                }
                out
            })
        };
        let all: Vec<_> = (0..threads).map(run).collect();
        all.into_iter().map(|t| t.join().expect("no panic")).collect()
    });
    let sum = |f: fn(&Checked) -> usize| done.iter().map(f).sum::<usize>();
    let bad: Vec<&String> = done.iter().flat_map(|d| &d.bad).collect();
    println!("{} between turns, {} inside one", sum(|d| d.between), sum(|d| d.inside));
    assert!(sum(|d| d.between) > 10_000 && sum(|d| d.inside) > 200, "too few positions");
    assert!(
        bad.is_empty(),
        "{} differ:\n{}",
        bad.len(),
        bad.iter().take(12).map(|s| format!("{s}\n")).collect::<String>()
    );
}

#[derive(Default)]
struct Checked {
    between: usize,
    inside: usize,
    bad: Vec<String>,
}

fn check(s: &Scenario, g: u64, name: &str, out: &mut Checked) {
    let mut battle = try_new_battle(&s.format, &s.teams, s.seed).expect("valid teams");
    let names = s.name_table();
    let mut k = 0;
    for (side, text) in &s.choices {
        let choice = pikapro_protocol::parse_choice_for(&battle, *side, text, &names[side.index()]).expect("a choice");
        let progress = battle.submit(*side, choice).expect("a legal choice");
        if progress != pikapro::Progress::Resolved || battle.is_over() {
            continue;
        }
        k += 1;
        let seed = Seed::fast(g << 20 | k);
        let built = match battle.setup() {
            Some(setup) => {
                out.between += 1;
                let built =
                    Battle::from_setup(battle.format().clone(), &setup, BattleOptions::new(seed).with_rng_trace())
                        .expect("a position");
                if built.setup() != Some(setup) {
                    out.bad.push(format!("{name} turn {}: not the state given", battle.turn()));
                }
                built
            }
            None => {
                out.inside += 1;
                battle.with_state(*battle.state(), seed)
            }
        };
        let most = if k % 16 == 0 { usize::MAX } else { 2 };
        if let Some(why) = play_on(battle.fork(seed), built, g << 20 | k, most) {
            out.bad.push(format!("{name} turn {}: {why}", battle.turn()));
        }
    }
}

/// Plays both on with the same random choices; says where they part.
fn play_on(mut x: Battle, mut y: Battle, seed: u64, most: usize) -> Option<String> {
    x.drain_events().for_each(drop);
    y.drain_events().for_each(drop);
    let mut policy = BattleRng::new(Seed::fast(!seed));
    for k in 0..most {
        if x.is_over() {
            break;
        }
        for side in SideId::BOTH {
            if x.request_data(side) != y.request_data(side)
                || x.legal_actions(side).joint() != y.legal_actions(side).joint()
            {
                return Some(format!("other requests {k} decisions on"));
            }
        }
        for side in SideId::BOTH {
            if !x.legal_actions(side).is_waiting() {
                let choice = x.legal_actions(side).sample(&mut policy);
                assert_eq!(x.submit(side, choice), y.submit(side, choice));
            }
        }
        if x.drain_events().ne(y.drain_events()) || ranked(x.state()) != ranked(y.state()) || x.result() != y.result() {
            return Some(format!("they part {k} decisions on, in turn {}", x.turn()));
        }
    }
    None
}

/// The state with the numbers that only order the abilities' and items'
/// starts made ranks: a setup doesn't carry the count of those before.
fn ranked(s: &BattleState) -> BattleState {
    let mut s = *s;
    let orders = |s: &BattleState| -> Vec<u16> {
        let mons = s.sides.iter().flat_map(|x| x.team.iter());
        mons.flat_map(|m| [m.volatile_counters.ability_order, m.volatile_counters.item_order]).chain([0]).collect()
    };
    let mut all = orders(&s);
    all.sort_unstable();
    all.dedup();
    let rank = |x: u16| all.binary_search(&x).expect("listed") as u16;
    for m in s.sides.iter_mut().flat_map(|x| x.team.iter_mut()) {
        let c = &mut m.volatile_counters;
        (c.ability_order, c.item_order) = (rank(c.ability_order), rank(c.item_order));
        c.item_gone = None; // (read only by the event in which the item goes)
    }
    s
}
