//! `Battle::with_guesses`: what a guess may not contradict, and what follows
//! from one. (On whole games: `sim/check/tests/guesses.rs`.)

mod common;

use pikapro::data::gen9::{abilities as a, items as i, moves as m, species as s};
use pikapro::data::{MoveId, Nature, Stat, Stats};
use pikapro::state::Volatiles;
use pikapro::{Battle, GuessError, Investment, PokemonSet, Seed, SetError, SetGuess, SideId, SlotAction};

const P2: SideId = SideId::P2;

fn evs(stat: Stat, n: u8) -> Investment {
    let mut evs = Stats::splat(0);
    evs[stat] = n;
    Investment::Evs { evs, ivs: Stats::splat(31) }
}

/// Mew against a Snorlax with `moves`.
fn battle(moves: &[MoveId]) -> Battle {
    let mew = PokemonSet::new(s::MEW).with_moves(&[m::SPLASH, m::SEISMIC_TOSS]);
    let lax = PokemonSet::new(s::SNORLAX).with_moves(moves).with_ability(a::THICK_FAT).with_item(i::LEFTOVERS);
    common::singles(vec![mew.clone(), mew], vec![lax.clone(), lax], 1)
}

fn play(b: &mut Battle, p1: u8, p2: u8) {
    common::turn(b, choice(p1), choice(p2));
}

fn choice(index: u8) -> pikapro::Choice {
    pikapro::Choice::single(common::move_action(index))
}

fn guess(b: &Battle, guess: SetGuess) -> Result<Battle, GuessError> {
    let id = b.state().side(P2).team[0].id;
    b.with_guesses(P2, &[(id, guess)], Seed::fast(2))
}

fn moves(moves: &[MoveId]) -> SetGuess {
    SetGuess { moves: Some(moves.iter().copied().collect()), ..SetGuess::default() }
}

#[test]
fn a_guess_must_fit_what_was_shown() {
    let mut b = battle(&[m::SPLASH, m::TACKLE, m::REST]);
    play(&mut b, 0, 1);
    assert_eq!(
        b.with_guesses(P2, &[(9, SetGuess::default())], Seed::fast(2)).err(),
        Some(GuessError::UnknownPokemon(9))
    );
    assert_eq!(guess(&b, moves(&[m::SPLASH, m::REST])).err(), Some(GuessError::Move(m::TACKLE)));
    assert_eq!(guess(&b, moves(&[m::TACKLE])).err(), Some(GuessError::TooFewMoves));
    assert_eq!(guess(&b, moves(&[])).err(), Some(GuessError::Set(SetError::NoMoves)));
    let spread = SetGuess { spread: Some((Nature::Bold, evs(Stat::Hp, 253))), ..SetGuess::default() };
    assert_eq!(guess(&b, spread).err(), Some(GuessError::Set(SetError::Investment)));
}

#[test]
fn stats_a_move_changed_refuse_a_spread() {
    let mut b = battle(&[m::POWER_TRICK]);
    play(&mut b, 0, 0);
    let spread = SetGuess { spread: Some((Nature::Bold, evs(Stat::Def, 252))), ..SetGuess::default() };
    assert_eq!(guess(&b, spread).err(), Some(GuessError::StatsChanged));
}

#[test]
fn a_mega_keeps_its_stone() {
    let set = PokemonSet::new(s::CHARIZARD).with_moves(&[m::SPLASH]).with_ability(a::BLAZE);
    let set = PokemonSet { investment: Investment::StatPoints(Stats::splat(0)), ..set }.with_item(i::CHARIZARDITE_Y);
    let mut format = pikapro::Format::champions_vgc();
    (format.team_preview, format.team_size) = (pikapro::TeamPreview::None, (1, 6));
    format.clauses = pikapro::Clauses::default();
    let team = pikapro::Team::new(vec![set; 2]);
    let mut b = Battle::new(format, [team.clone(), team], pikapro::BattleOptions::new(Seed::fast(1))).unwrap();
    let id = b.state().side(P2).team[0].id;
    let leftovers = SetGuess { item: Some(Some(i::LEFTOVERS)), ..SetGuess::default() };
    let before = b.with_guesses(P2, &[(id, leftovers)], Seed::fast(2)).unwrap();
    assert_eq!(before.state().side(P2).team[0].can_mega_evo, None);

    let mega = SlotAction::Move { index: 0, target: None, gimmick: Some(pikapro::Gimmick::MegaEvolve) };
    let choice = pikapro::Choice::Actions([mega, common::move_action(0)]);
    b.submit(SideId::P1, choice).unwrap();
    b.submit(P2, choice).unwrap();
    assert_eq!(b.with_guesses(P2, &[(id, leftovers)], Seed::fast(2)).err(), Some(GuessError::MegaStone));
    // The set's ability is the one from before.
    let ability = SetGuess { ability: Some(a::SOLAR_POWER), ..SetGuess::default() };
    let after = b.with_guesses(P2, &[(id, ability)], Seed::fast(2)).unwrap();
    assert_eq!(after.state().side(P2).team[0].ability, a::DROUGHT);
}

#[test]
fn a_choice_item_locks_the_move_it_used() {
    let mut b = battle(&[m::SPLASH, m::TACKLE, m::REST]);
    let band = |item| SetGuess { item: Some(Some(item)), ..SetGuess::default() };
    let choices = |b: &Battle| {
        let moves = b.legal_actions(P2).slot(0).iter().filter(|x| matches!(x, SlotAction::Move { gimmick: None, .. }));
        moves.count()
    };
    // Not before it has moved.
    assert_eq!(choices(&guess(&b, band(i::CHOICE_BAND)).unwrap()), 3);
    play(&mut b, 0, 1);
    let banded = guess(&b, band(i::CHOICE_BAND)).unwrap();
    assert!(banded.state().side(P2).team[0].volatiles.has(Volatiles::CHOICE_LOCK));
    assert_eq!(choices(&banded), 1);
    assert_eq!(choices(&guess(&banded, band(i::LEFTOVERS)).unwrap()), 3);
}

#[test]
fn hp_shows_the_same_and_speed_follows_the_spread() {
    let mut b = battle(&[m::SPLASH]);
    play(&mut b, 1, 0);
    let before = b.state().side(P2).team[0];
    let hp = guess(&b, SetGuess { spread: Some((Nature::Hardy, evs(Stat::Hp, 252))), ..SetGuess::default() }).unwrap();
    let after = hp.state().side(P2).team[0];
    let percent = |m: &pikapro::PokemonState| (100 * m.hp as u32).div_ceil(m.max_hp() as u32);
    assert!(after.max_hp() == before.max_hp() + 63 && after.hp > before.hp);
    assert_eq!(percent(&after), percent(&before));
    let fast =
        guess(&b, SetGuess { spread: Some((Nature::Jolly, evs(Stat::Spe, 252))), ..SetGuess::default() }).unwrap();
    let fast = fast.state().side(P2).team[0];
    assert!(fast.speed > before.speed && fast.speed == i32::from(fast.stats[Stat::Spe]));
}
