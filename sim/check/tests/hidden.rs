//! What a player is sent doesn't depend on what the player can't know.
//!
//! At a third of the recorded games' decisions, the other side's hidden
//! parts (stat points, unshown moves, items, abilities) are changed. The
//! request must stay the same, letter by letter. Pokémon that have never come
//! out are changed too and the battle played on: every line and request must
//! stay the same until one of them comes out. The other side's choice must not
//! show either. That lines about Pokémon that are out tell only what
//! Showdown's do is checked line by line in `golden.rs` and `played.rs`.

mod common;

use std::sync::atomic::{AtomicUsize, Ordering};

use pikapro::state::Volatiles;
use pikapro::{Battle, BattleRng, PokemonState, Seed, SetGuess, SideId};
use pikapro_check::{Scenario, renderer};
use pikapro_protocol::{Perspective, Players};

/// What a player is shown: the lines since the last look, and the request.
type View = fn(&Scenario, &Battle, SideId) -> String;

fn sent(s: &Scenario, battle: &Battle, side: SideId) -> String {
    let r = renderer(s, Perspective::Player(side));
    let request = Players::default().request_json(battle, side, &r);
    format!("{}\n{request}", r.log(battle.events()).join("\n"))
}

/// Hidden parts of `mon` changed, within what its species can have.
///
/// Showdown's own requests give two things away, unless the viewer's Pokémon
/// is its last to choose for: a trapping ability (it is `trapped`), and an
/// active Imprison (the moves shared with its user are disabled). Those two
/// are left as they are.
fn change(s: &Scenario, mon: &PokemonState, rng: &mut BattleRng) -> SetGuess {
    let dex = s.format.dex;
    let abilities = &dex.species(mon.set_species).abilities;
    let own: Vec<_> = [Some(abilities.primary), abilities.secondary, abilities.hidden].into_iter().flatten().collect();
    let traps = |a| ["Shadow Tag", "Arena Trap", "Magnet Pull"].map(|n| dex.ability_by_name(n)).contains(&Some(a));
    let mut guess = common::any_guess(&s.format, mon, rng);
    guess.ability = Some(*rng.sample(&own)).filter(|&a| !traps(a) && !traps(mon.ability));
    guess.moves = guess.moves.filter(|_| !mon.volatiles.has(Volatiles::IMPRISON));
    guess
}

/// Looks at one decision in `every`. Returns how many changes were looked at,
/// how many decisions were played on, how many showed, and the first few.
fn leaks(view: View, every: u64) -> (usize, usize, usize, Vec<String>) {
    let (changed, played) = (AtomicUsize::new(0), AtomicUsize::new(0));
    let first = std::sync::Mutex::new(Vec::new());
    let leaked = AtomicUsize::new(0);
    common::at_every_decision(|s, battle, seed| {
        if !seed.is_multiple_of(every) || battle.is_over() {
            return Ok(());
        }
        let mut rng = BattleRng::new(Seed::fast(!seed));
        let leak = |what: String| {
            if leaked.fetch_add(1, Ordering::Relaxed) < 10 {
                first.lock().unwrap().push(what);
            }
        };
        for viewer in SideId::BOTH {
            let foe = viewer.foe();
            let mut same = battle.with_state(*battle.state(), Seed::fast(seed));
            same.drain_events().for_each(drop);
            // Each Pokémon the guess is possible for (not a move still
            // queued, not stats that a move changed).
            let mut all = Vec::new();
            for m in &battle.state().side(foe).team {
                let guess = change(s, m, &mut rng);
                if same.with_guesses(foe, &[(m.id, guess)], Seed::fast(seed)).is_ok() {
                    all.push((m.id, guess));
                }
            }
            let other = same.with_guesses(foe, &all, Seed::fast(seed)).expect("possible one by one");
            changed.fetch_add(1, Ordering::Relaxed);
            let (a, b) = (view(s, &same, viewer), view(s, &other, viewer));
            if a != b {
                leak(format!("turn {}, {viewer:?}:\n  {a}\n  {b}", battle.turn()));
            }

            // Nor does the other side's choice show (at team preview, whom
            // it brings), when this side still has to choose.
            if !same.legal_actions(viewer).is_waiting() && !same.legal_actions(foe).is_waiting() {
                let mut chosen = same.with_state(*same.state(), Seed::fast(seed));
                chosen.set_logging(true);
                chosen.submit(foe, same.legal_actions(foe).sample(&mut rng)).expect("legal");
                let c = view(s, &chosen, viewer);
                if a != c {
                    leak(format!("chosen, turn {}, {viewer:?}:\n  {a}\n  {c}", battle.turn()));
                }
            }

            let unseen = |b: &Battle, id: u8| {
                let side = b.state().side(foe);
                let at = side.position_of(id).expect("on the team");
                !side.is_active(at as u8) && side.team[at].volatile_counters.ability_order == 0
            };
            all.retain(|&(id, _)| unseen(&same, id));
            if all.is_empty() || battle.turn() == 0 {
                continue;
            }
            let mut other = same.with_guesses(foe, &all, Seed::fast(seed)).expect("possible");
            same.set_logging(true);
            other.set_logging(true);
            'play: for _ in 0..4 {
                for side in SideId::BOTH {
                    if same.is_over() || same.legal_actions(side).is_waiting() {
                        continue;
                    }
                    let choice = same.legal_actions(side).sample(&mut rng);
                    assert_eq!(same.submit(side, choice), other.submit(side, choice));
                    // One side's choice can bring a changed Pokémon out by
                    // itself (Roar after the other side's U-turn).
                    if same.is_over() || !all.iter().all(|&(id, _)| unseen(&same, id)) {
                        break 'play;
                    }
                }
                played.fetch_add(1, Ordering::Relaxed);
                let (a, b) = (view(s, &same, viewer), view(s, &other, viewer));
                if a != b {
                    leak(format!("playing on, turn {}, {viewer:?}:\n  {a}\n  {b}", same.turn()));
                    break;
                }
                same.drain_events().for_each(drop);
                other.drain_events().for_each(drop);
            }
        }
        Ok(())
    });
    (changed.into_inner(), played.into_inner(), leaked.into_inner(), first.into_inner().unwrap())
}

#[test]
fn a_player_is_sent_nothing_hidden() {
    let (changed, played, leaked, first) = leaks(sent, 3);
    println!("{changed} changes looked at, {played} decisions played on");
    assert!(changed > 20_000 && played > 10_000, "too few: {changed}, {played}");
    assert_eq!(leaked, 0, "{}", first.join("\n"));
}

/// The check finds planted leaks: at once, and only while playing on.
#[test]
fn a_leak_is_found() {
    let item: View = |s, b, side| {
        let item = b.state().side(side.foe()).active(0).and_then(|m| m.item);
        format!("{}{item:?}", sent(s, b, side))
    };
    let bench: View = |s, b, side| {
        let bench = b.state().side(side.foe()).team.last().filter(|_| !b.events().is_empty()).map(|m| m.stats);
        format!("{}{bench:?}", sent(s, b, side))
    };
    let request: View = |s, b, side| sent(s, b, side.foe());
    for (name, view) in [("the foe's item", item), ("the bench", bench), ("the foe's request", request)] {
        assert!(leaks(view, 30).2 > 100, "{name} went unseen");
    }
}
