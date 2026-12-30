//! `Battle::with_guesses` at every decision of the recorded games: the true
//! sets change nothing, and any other guess keeps what has been shown and
//! plays on.

mod common;

use pikapro::data::gen9::moves;
use pikapro::data::{AbilityId, ItemId, MoveId, Nature, Stat, Stats};
use pikapro::state::Volatiles;
use pikapro::util::StackVec;
use pikapro::{
    Battle, BattleOptions, BattleRng, Format, GuessError, Investment, PokemonSet, PokemonState, Seed, SetGuess, SideId,
    StatSystem, Team,
};
use pikapro_check::{Scenario, fixture, try_new_battle};

/// Runs `f` at every decision of every recorded game.
fn at_every_decision(f: impl Fn(&Scenario, &Battle, u64) -> Result<(), String> + Sync) {
    let paths = fixture::check_manifest(&common::unpacked(), "txt").unwrap_or_else(|e| panic!("{e}"));
    let threads = std::thread::available_parallelism().map_or(1, usize::from);
    let bad: Vec<String> = std::thread::scope(|scope| {
        let run = |t: usize| {
            let (paths, f) = (&paths, &f);
            scope.spawn(move || {
                let mut bad = Vec::new();
                for (g, path) in paths.iter().enumerate().filter(|(g, _)| g % threads == t) {
                    let text = std::fs::read_to_string(path).expect("readable fixture");
                    let (s, _) = fixture::parse(&text).unwrap_or_else(|e| panic!("{}: {e}", path.display()));
                    let mut battle = try_new_battle(&s.format, &s.teams, s.seed).expect("valid teams");
                    battle.set_logging(false);
                    let names = s.name_table();
                    for (k, (side, text)) in s.choices.iter().enumerate() {
                        if let Err(e) = f(&s, &battle, (g as u64) << 20 | k as u64) {
                            bad.push(format!("{} turn {}: {e}\n", path.display(), battle.turn()));
                        }
                        let choice = pikapro_protocol::parse_choice_for(&battle, *side, text, &names[side.index()]);
                        battle.submit(*side, choice.expect("a choice")).expect("a legal choice");
                    }
                }
                bad
            })
        };
        let all: Vec<_> = (0..threads).map(run).collect();
        all.into_iter().flat_map(|t| t.join().expect("no panic")).collect()
    });
    assert!(bad.is_empty(), "{} differ:\n{}", bad.len(), bad[..bad.len().min(12)].concat());
}

fn guess_of(set: &PokemonSet, mon: &PokemonState) -> SetGuess {
    SetGuess {
        ability: Some(set.ability),
        item: Some(mon.item),
        // Sketch changes the set itself.
        moves: (!set.moves.contains(&moves::SKETCH)).then_some(set.moves),
        spread: Some((set.nature, set.investment)),
    }
}

#[test]
fn the_true_sets_change_nothing() {
    at_every_decision(|s, battle, seed| {
        for side in SideId::BOTH {
            let sets = &s.teams[side.index()].sets;
            let mut guesses: Vec<(u8, SetGuess)> =
                battle.state().side(side).team.iter().map(|m| (m.id, guess_of(&sets[m.id as usize], m))).collect();
            for (id, guess) in &mut guesses {
                // (Power Split and the like: the spread stays as it is.)
                if battle.with_guesses(side, &[(*id, *guess)], Seed::fast(seed)).err() == Some(GuessError::StatsChanged)
                {
                    guess.spread = None;
                }
            }
            let guessed = battle.with_guesses(side, &guesses, Seed::fast(seed)).map_err(|e| e.to_string())?;
            let same = battle.with_state(*battle.state(), Seed::fast(seed));
            if guessed.state() != same.state() {
                let (a, b) = (format!("{:#?}", same.state()), format!("{:#?}", guessed.state()));
                let first = a.lines().zip(b.lines()).find(|(a, b)| a != b);
                return Err(format!("{side:?}: another state: {first:?}"));
            }
        }
        Ok(())
    });
}

/// What a viewer sees of a Pokémon's HP.
fn shown_hp(m: &PokemonState) -> u32 {
    let percent = (100 * m.hp as u32).div_ceil(m.max_hp() as u32);
    if percent == 100 && m.hp < m.max_hp() { 99 } else { percent }
}

/// A random set for `mon` that agrees with what it has shown.
fn any_guess(format: &Format, mon: &PokemonState, rng: &mut BattleRng) -> SetGuess {
    let dex = format.dex;
    let standard: Vec<MoveId> =
        (0..dex.moves.len() as u16).map(MoveId).filter(|&m| dex.move_(m).nonstandard.is_none()).collect();
    let items: Vec<ItemId> =
        (0..dex.items.len() as u16).map(ItemId).filter(|&i| dex.item(i).nonstandard.is_none()).collect();
    let abilities: Vec<AbilityId> =
        (1..dex.abilities.len() as u16).map(AbilityId).filter(|&a| dex.ability(a).nonstandard.is_none()).collect();
    let own = mon.volatile_counters.transform.map_or(mon.moves, |t| t.moves);
    let mimic = mon.volatiles.has(Volatiles::MIMIC).then_some(mon.volatile_counters.mimic_slot as usize);
    let mut moves = StackVec::new();
    for (i, slot) in own.iter().enumerate() {
        if mimic == Some(i) {
            moves.push(mon.volatile_counters.mimic_original.id);
        } else if slot.pp < slot.max_pp || mon.record.used_moves & 1 << i != 0 || mon.last_move == Some(slot.id) {
            moves.push(slot.id);
        }
    }
    while moves.len() < 4 {
        let m = *rng.sample(&standard);
        if !moves.contains(&m) {
            moves.push(m);
        }
    }
    rng.shuffle(&mut moves);
    let investment = match format.stat_system {
        StatSystem::StatPoints => Investment::StatPoints(Stats([0; 6].map(|_| rng.random(12) as u8))),
        StatSystem::EffortValues => {
            let evs = Stats([0; 6].map(|_| rng.random(86) as u8));
            Investment::Evs { evs, ivs: Stats([0; 6].map(|_| rng.random(32) as u8)) }
        }
    };
    let mega = mon.base_species != mon.set_species;
    SetGuess {
        ability: Some(*rng.sample(&abilities)),
        item: (!mega && mon.item.is_some()).then(|| Some(*rng.sample(&items))),
        moves: Some(moves),
        spread: Some((*rng.sample(&Nature::ALL), investment)),
    }
}

#[test]
fn any_other_guess_keeps_what_was_shown_and_plays_on() {
    let (kept, refused) = (std::sync::atomic::AtomicUsize::new(0), std::sync::atomic::AtomicUsize::new(0));
    let count = |n: &std::sync::atomic::AtomicUsize| n.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
    at_every_decision(|s, battle, seed| {
        // Every fourth decision.
        if !seed.is_multiple_of(4) || battle.is_over() {
            return Ok(());
        }
        let mut rng = BattleRng::new(Seed::fast(!seed));
        let side = SideId::BOTH[rng.random(2) as usize];
        let mut guesses = Vec::new();
        for m in &battle.state().side(side).team {
            let mut guess = any_guess(&s.format, m, &mut rng);
            match battle.with_guesses(side, &[(m.id, guess)], Seed::fast(seed)) {
                Ok(_) => {
                    count(&kept);
                }
                // A move still queued, or stats a move changed.
                Err(GuessError::Move(_)) => guess.moves = None,
                Err(GuessError::StatsChanged) => guess.spread = None,
                Err(GuessError::MegaStone) => return Err("took a Mega Stone away".into()),
                Err(e) => return Err(e.to_string()),
            }
            if guess.moves.is_none() || guess.spread.is_none() {
                count(&refused);
            }
            guesses.push((m.id, guess));
        }
        let guessed = battle.with_guesses(side, &guesses, Seed::fast(seed)).map_err(|e| e.to_string())?;
        if guessed.state().side(side.foe())
            != battle.with_state(*battle.state(), Seed::fast(seed)).state().side(side.foe())
            && !(0..2).any(|i| battle.state().side(side.foe()).active(i).is_some())
        {
            return Err("the other side changed".into());
        }
        for ((a, b), (_, guess)) in
            battle.state().side(side).team.iter().zip(&guessed.state().side(side).team).zip(&guesses)
        {
            let lock = |v: Volatiles| {
                let mut v = v;
                v.clear(Volatiles::CHOICE_LOCK);
                v
            };
            // (With fewer than 100 max HP not every percentage exists.)
            let hp = shown_hp(a) == shown_hp(b) || b.max_hp() < 100 && (a.hp == 0) == (b.hp == 0);
            let same = (a.species, a.status, a.boosts, a.types, lock(a.volatiles), a.last_move)
                == (b.species, b.status, b.boosts, b.types, lock(b.volatiles), b.last_move);
            if !hp || !same {
                return Err(format!("{} looks different", s.format.dex.species(a.species).name));
            }
            for slot in a.moves.iter().filter(|m| m.pp < m.max_pp) {
                if !b.moves.iter().any(|m| (m.id, m.pp, m.max_pp) == (slot.id, slot.pp, slot.max_pp)) {
                    return Err("lost a used move".into());
                }
            }
            // The stats are those a battle gives the set.
            if let (Some((nature, investment)), true) = (guess.spread, a.base_species == a.set_species) {
                let set = PokemonSet { level: a.level, nature, investment, ..PokemonSet::new(a.set_species) };
                let set = set.with_moves(&[a.moves[0].id]);
                let mut format = s.format.clone();
                (format.team_size, format.team_preview) = ((1, 6), pikapro::TeamPreview::None);
                format.clauses.species = false;
                let team = Team::new(vec![set; 2]);
                let fresh = Battle::new(format, [team.clone(), team], BattleOptions::new(Seed::fast(0)));
                let fresh = fresh.map_err(|e| e.to_string())?;
                if fresh.state().side(side).team[0].set_stats != b.set_stats
                    || b.stats[Stat::Hp] != b.set_stats[Stat::Hp]
                {
                    return Err("other stats than the set's".into());
                }
            }
        }
        // It plays on.
        let mut b = guessed;
        for _ in 0..3 {
            for side in SideId::BOTH {
                if !b.is_over() && !b.legal_actions(side).is_waiting() {
                    let choice = b.legal_actions(side).sample(&mut rng);
                    b.submit(side, choice).map_err(|e| format!("{e:?}"))?;
                }
            }
        }
        Ok(())
    });
    println!("{kept:?} guesses kept, {refused:?} refused in part");
    assert!(kept.into_inner() > 50_000 && refused.into_inner() < 5_000);
}
