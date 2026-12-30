//! Filling in what a player can't see of the other side, for look-ahead:
//! [`Battle::with_guesses`].

use pikapro_data::gen9::{abilities, items};
use pikapro_data::{AbilityId, ItemId, MoveId, Nature, SpeciesId, Stat, Stats};

use crate::battle::{Battle, move_max_pp};
use crate::format::{Format, Gimmick, Mechanics, StatSystem};
use crate::resolve;
use crate::rng::Seed;
use crate::state::{AbilityState, ItemState, MAX_MOVES, MoveSlot, PokemonState, SideId, Volatiles};
use crate::stats::{calc_stat, hp_shown};
use crate::team::{Investment, PokemonSet, SetError};
use crate::util::StackVec;

/// The hidden parts of a set, as guessed. `None` leaves a part as it is.
/// That is right only for what the player has seen (an ability that
/// announced itself, an item shown or lost, everything on an open team
/// sheet): the battle a guess goes into may be the real one, and then what
/// is left alone is the truth.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct SetGuess {
    /// The set's ability. A Mega Evolved Pokémon keeps its Mega's, and one
    /// whose ability a move changed keeps that until it switches out.
    pub ability: Option<AbilityId>,
    /// What it holds now (`Some(None)`: nothing).
    pub item: Option<Option<ItemId>>,
    /// The set's moves. Those it has used must be among them.
    pub moves: Option<StackVec<MoveId, MAX_MOVES>>,
    /// The nature, and the EVs and IVs or Stat Points.
    pub spread: Option<(Nature, Investment)>,
}

/// Why a [`SetGuess`] can't be the truth.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum GuessError {
    /// The side has no Pokémon with this [`PokemonState::id`].
    UnknownPokemon(u8),
    /// The guess is not a set the format could have.
    Set(SetError),
    /// The guessed moves lack one it has used or is about to use.
    Move(MoveId),
    /// Too few moves to fill the slots before one it has used.
    TooFewMoves,
    /// It has Mega Evolved, and the guess takes its Mega Stone away.
    MegaStone,
    /// A move changed its stats (Power Split, Speed Swap), so they don't
    /// follow from a spread.
    StatsChanged,
}

impl core::fmt::Display for GuessError {
    fn fmt(&self, f: &mut core::fmt::Formatter<'_>) -> core::fmt::Result {
        match self {
            GuessError::UnknownPokemon(id) => write!(f, "the side has no Pokémon {id}"),
            GuessError::Set(e) => write!(f, "{e}"),
            GuessError::Move(m) => write!(f, "the guess lacks move {}, which the Pokémon has used", m.0),
            GuessError::TooFewMoves => write!(f, "the guess has too few moves"),
            GuessError::MegaStone => write!(f, "a Mega Evolved Pokémon holds its Mega Stone"),
            GuessError::StatsChanged => write!(f, "a move changed the Pokémon's stats"),
        }
    }
}

impl std::error::Error for GuessError {}

impl Battle {
    /// This battle with the sets of `side`'s Pokémon replaced by guesses
    /// (each with its [`PokemonState::id`]) and its luck from `seed`.
    ///
    /// All that has been shown stays: HP as shown (the percentage), status,
    /// boosts, PP used, Mega Evolution, Transform, and every lasting effect.
    /// What follows from the set is worked out again: stats, whether it can
    /// Mega Evolve, a Choice item's lock, and what each side may choose.
    ///
    /// In the middle of a turn the moves already chosen are still queued,
    /// and those are the real ones.
    ///
    /// # Errors
    ///
    /// A [`GuessError`] when a guess is no set the format could have, or
    /// lacks a move that was used or the stone of a Mega Evolution. What was
    /// only told (an ability announced, an item knocked off, a move Taunt
    /// stopped) isn't in the battle's state: the caller doesn't guess it.
    pub fn with_guesses(&self, side: SideId, guesses: &[(u8, SetGuess)], seed: Seed) -> Result<Battle, GuessError> {
        let mut state = self.state;
        for (id, guess) in guesses {
            let at = state.side(side).position_of(*id).ok_or(GuessError::UnknownPokemon(*id))?;
            self.guess(side, &mut state.side_mut(side).team[at], guess)?;
        }
        let mut battle = self.with_state(state, seed);
        for (at, before) in self.state.side(side).team.iter().enumerate() {
            let now = &battle.state.side(side).team[at];
            if (now.stats, now.ability, now.item) != (before.stats, before.ability, before.item) {
                resolve::guessed_speed(&mut battle, side, before.id);
            }
        }
        Ok(battle)
    }

    fn guess(&self, side: SideId, mon: &mut PokemonState, guess: &SetGuess) -> Result<(), GuessError> {
        let unspent = match self.format.stat_system {
            StatSystem::EffortValues => Investment::default(),
            StatSystem::StatPoints => Investment::StatPoints(Stats::splat(0)),
        };
        let set = PokemonSet {
            level: mon.level,
            ability: guess.ability.unwrap_or(mon.set_ability),
            item: guess.item.unwrap_or(mon.item),
            moves: guess.moves.unwrap_or(mon.moves.iter().map(|m| m.id).collect()),
            nature: guess.spread.map_or(mon.nature, |s| s.0),
            investment: guess.spread.map_or(unspent, |s| s.1),
            ..PokemonSet::new(mon.set_species)
        };
        set.check(&self.format).map_err(GuessError::Set)?;
        if let Some(spread) = guess.spread {
            guess_spread(&self.format, mon, spread)?;
        }
        if let Some(ability) = guess.ability {
            guess_ability(mon, ability);
        }
        if let Some(item) = guess.item {
            guess_item(self, side, mon, item)?;
        }
        if let Some(moves) = &guess.moves {
            guess_moves(self, side, mon, moves)?;
        }
        Ok(())
    }
}

fn guess_spread(
    format: &Format,
    mon: &mut PokemonState,
    (nature, investment): (Nature, Investment),
) -> Result<(), GuessError> {
    let stats_of = |mon: &PokemonState, species: SpeciesId| {
        let base = &format.dex.species(species).base_stats;
        let mut stats = Stats::splat(0);
        for s in Stat::ALL {
            stats[s] = calc_stat(s, base[s], mon.ivs[s], mon.evs[s], mon.level, mon.nature);
        }
        stats
    };
    // A transformed Pokémon has its target's stats but its own HP.
    let own = mon.volatile_counters.transform.map(|t| t.own_species);
    let shown = own.unwrap_or(mon.species);
    let current = mon.volatile_counters.transform.map_or(mon.stats, |t| t.stats);
    if current != stats_of(mon, shown) || mon.set_stats != stats_of(mon, mon.base_species) {
        return Err(GuessError::StatsChanged);
    }
    (mon.nature, (mon.evs, mon.ivs)) = (nature, investment.effective());
    mon.set_stats = stats_of(mon, mon.base_species);
    let stats = stats_of(mon, shown);
    let max = mon.stats[Stat::Hp];
    match &mut mon.volatile_counters.transform {
        Some(t) => {
            t.stats = stats;
            mon.stats[Stat::Hp] = stats[Stat::Hp];
        }
        None => mon.stats = stats,
    }
    mon.hp = same_shown_hp(format.mechanics, mon.hp, max, stats[Stat::Hp]);
    Ok(())
}

/// The HP out of `new` that shows as `hp` out of `max` does ([`hp_shown`]),
/// nearest to the same fraction.
fn same_shown_hp(mechanics: Mechanics, hp: u16, max: u16, new: u16) -> u16 {
    let (percent, hint) = hp_shown(mechanics, hp, max);
    let near = (hp as u32 * new as u32 + max as u32 / 2) / max as u32;
    // Not every max HP can show the same (below 100 some percentages are
    // missing, and only an even one has an exact half): then the nearest.
    let all = (0..=new).filter(|&h| (h == 0) == (hp == 0));
    let far = |h: u16| {
        let (p, c) = hp_shown(mechanics, h, new);
        (p.abs_diff(percent), c != hint, (h as u32).abs_diff(near))
    };
    all.min_by_key(|&h| far(h)).unwrap_or(new)
}

fn guess_ability(mon: &mut PokemonState, ability: AbilityId) {
    if mon.base_ability == mon.set_ability {
        if mon.ability == mon.base_ability && mon.ability != ability {
            mon.ability = ability;
            mon.volatile_counters.ability_state =
                AbilityState { gluttony: ability == abilities::GLUTTONY, ..AbilityState::default() };
        }
        mon.base_ability = ability;
    }
    mon.set_ability = ability;
}

fn guess_item(battle: &Battle, side: SideId, mon: &mut PokemonState, item: Option<ItemId>) -> Result<(), GuessError> {
    if mon.item == item {
        return Ok(());
    }
    let mega = |i: ItemId| battle.format.dex.item(i).mega.iter().any(|&(_, into)| into == mon.base_species);
    if mon.item.is_some_and(mega) {
        return Err(GuessError::MegaStone);
    }
    mon.item = item;
    mon.volatile_counters.item_state = ItemState::default();
    if !battle.state.side(side).gimmicks_used.contains(Gimmick::MegaEvolve) {
        mon.can_mega_evo = resolve::mega::can_mega_evo(&battle.format, mon.set_species, item);
    }
    // A Choice item has locked it into the move it used last.
    mon.volatiles.clear(Volatiles::CHOICE_LOCK);
    if let (Some(items::CHOICE_BAND | items::CHOICE_SCARF | items::CHOICE_SPECS), Some(last)) = (item, mon.last_move) {
        mon.volatiles.set(Volatiles::CHOICE_LOCK);
        mon.volatile_counters.choice_lock = last;
    }
    Ok(())
}

fn guess_moves(
    battle: &Battle,
    side: SideId,
    mon: &mut PokemonState,
    moves: &StackVec<MoveId, MAX_MOVES>,
) -> Result<(), GuessError> {
    let (id, last) = (mon.id, mon.last_move);
    let mimic = mon.volatiles.has(Volatiles::MIMIC).then_some(mon.volatile_counters.mimic_slot as usize);
    // While transformed, its own slots wait behind the target's.
    let (slots, used) = match &mut mon.volatile_counters.transform {
        Some(t) => (&mut t.moves, mon.record.base_used_moves),
        None => (&mut mon.moves, mon.record.used_moves),
    };
    let kept = |i: usize, slot: &MoveSlot| {
        slot.pp < slot.max_pp
            || used & 1 << i != 0
            || last == Some(slot.id)
            || resolve::queued_move(battle, side, id, slot.id)
    };
    // The moves it has shown stay in their slots, so what refers to a slot
    // still holds; the others go, and the rest of the guess fills in.
    let own = |i: usize, slot: &MoveSlot| {
        if mimic == Some(i) { mon.volatile_counters.mimic_original.id } else { slot.id }
    };
    let mut new = moves.iter().copied().filter(|m| !slots.iter().enumerate().any(|(i, s)| own(i, s) == *m));
    let fresh = |id: MoveId| {
        let pp = move_max_pp(battle.format.mechanics, battle.format.dex.move_(id));
        MoveSlot { id, pp, max_pp: pp, disabled: false, target: None }
    };
    let mut out = StackVec::<MoveSlot, MAX_MOVES>::new();
    let mut short = false;
    for (i, slot) in slots.iter().enumerate() {
        if moves.contains(&own(i, slot)) {
            if short {
                return Err(GuessError::TooFewMoves);
            }
            out.push(*slot);
        } else if mimic == Some(i) || kept(i, slot) {
            return Err(GuessError::Move(own(i, slot)));
        } else if let Some(m) = new.next() {
            out.push(fresh(m));
        } else {
            short = true;
        }
    }
    for m in new {
        out.push(fresh(m));
    }
    *slots = out;
    Ok(())
}
