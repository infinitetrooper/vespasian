//! `Battle::with_guesses` at every decision of the recorded games: the true
//! sets change nothing, and any other guess keeps what has been shown and
//! plays on.

mod common;

use pikapro::data::Stat;
use pikapro::data::gen9::moves;
use pikapro::state::Volatiles;
use pikapro::{Battle, BattleOptions, BattleRng, GuessError, PokemonSet, PokemonState, Seed, SetGuess, SideId, Team};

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
    common::at_every_decision(|s, battle, seed| {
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

#[test]
fn any_other_guess_keeps_what_was_shown_and_plays_on() {
    let (kept, refused) = (std::sync::atomic::AtomicUsize::new(0), std::sync::atomic::AtomicUsize::new(0));
    let count = |n: &std::sync::atomic::AtomicUsize| n.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
    common::at_every_decision(|s, battle, seed| {
        // Every fourth decision.
        if !seed.is_multiple_of(4) || battle.is_over() {
            return Ok(());
        }
        let mut rng = BattleRng::new(Seed::fast(!seed));
        let side = SideId::BOTH[rng.random(2) as usize];
        let mut guesses = Vec::new();
        for m in &battle.state().side(side).team {
            let mut guess = common::any_guess(&s.format, m, &mut rng);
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
