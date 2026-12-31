//! Battles that start in the middle: [`Battle::from_setup`] and
//! [`Battle::with_state`]. From samhippie/sr-randbats9 (MIT, see
//! `THIRD_PARTY_NOTICES.md`).
//!
//! A [`Setup`] is a battle between two of its turns (or at the replacements
//! that end one), where the action queue is empty: its state, what it asks
//! for, and the last move used. That is all the rest of the battle depends
//! on, which `sim/check/tests/setup.rs` tests: a battle built from the setup of another
//! plays on exactly as that one does.
//!
//! In the middle of a turn (a U-turn's replacement) the queue holds actions
//! already chosen, and no setup describes it: [`Battle::with_state`] changes
//! the state of a battle that stands there.

use crate::battle::{Battle, BattleOptions};
use crate::event::{BattleEvent, EventLog};
use crate::format::Format;
use crate::legal::LegalActions;
use crate::request::Request;
use crate::resolve;
use crate::rng::{BattleRng, Seed};
use crate::state::{BattleState, Position, SideId};
use crate::util::StackVec;

/// A battle between two turns, or at the replacements after one.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Setup {
    /// Both sides and the field.
    pub state: BattleState,
    /// What each side is asked: [`Request::Move`] of both, or
    /// [`Request::ForceSwitch`] of the sides that replace a fainted Pokémon
    /// and [`Request::Wait`] of the other.
    pub requests: [Request; 2],
    /// Showdown's `battle.lastMove`: the last move anyone used (Copycat).
    pub last_move: Option<pikapro_data::MoveId>,
}

/// Why no battle can start from a [`Setup`].
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum SetupError {
    /// The requests are not two moves, or replacements and waits.
    Requests,
    /// A side's active slots don't hold its first Pokémon, or a Pokémon asked
    /// for a move has fainted.
    Active(SideId),
}

/// What [`Battle::restart`] can change of a battle: things both players see.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Change {
    /// Trick Room comes up.
    TrickRoom,
    /// Tailwind comes up on this side.
    Tailwind(SideId),
    /// Every Pokémon on the field has half of its HP left.
    HalfHp,
}

impl core::fmt::Display for SetupError {
    fn fmt(&self, f: &mut core::fmt::Formatter<'_>) -> core::fmt::Result {
        match self {
            SetupError::Requests => write!(f, "the requests are not those of a turn's start or end"),
            SetupError::Active(side) => write!(f, "{side:?}'s active slots don't fit its team or its request"),
        }
    }
}

impl std::error::Error for SetupError {}

impl Battle {
    /// The battle as a [`Setup`]; `None` when it is over or stands in the
    /// middle of a turn, with actions still queued.
    pub fn setup(&self) -> Option<Setup> {
        let waits = self.pending.iter().all(Option::is_none);
        (!self.is_over() && self.queue.is_empty() && waits && self.turn() > 0).then_some(Setup {
            state: self.state,
            requests: self.requests,
            last_move: self.order.last_move,
        })
    }

    /// A battle that stands at `setup`, its luck from `options`.
    ///
    /// What follows from the rest of the state is worked out again, whatever
    /// the setup says: which moves are disabled and who is trapped at the
    /// start of a turn. So a changed ability or move needs no other change.
    /// Everything else is taken as it is.
    ///
    /// # Errors
    ///
    /// A [`SetupError`] when the requests are none a battle makes between
    /// turns, or don't fit the Pokémon in the slots.
    pub fn from_setup(format: Format, setup: &Setup, options: BattleOptions) -> Result<Battle, SetupError> {
        let moves = setup.requests == [Request::Move; 2];
        let replaces = |r: &Request| matches!(r, Request::ForceSwitch { .. });
        if !moves
            && !(setup.requests.iter().any(replaces)
                && setup.requests.iter().all(|r| replaces(r) || *r == Request::Wait))
        {
            return Err(SetupError::Requests);
        }
        for side in SideId::BOTH {
            let s = setup.state.side(side);
            let slots = &s.active[..format.active_per_side()];
            let first = slots.iter().enumerate().all(|(i, a)| a.is_none_or(|a| a as usize == i && i < s.team.len()));
            // In a slot's request to move, someone to do it.
            let able = (0..slots.len()).any(|i| s.active(i).is_some_and(|m| !m.is_fainted()));
            if s.team.is_empty() || !first || moves && !able {
                return Err(SetupError::Active(side));
            }
        }
        let mut battle = Battle {
            rng: BattleRng::new(Seed::fast(0)),
            seed: options.seed,
            state: setup.state,
            requests: setup.requests,
            pending: [None; 2],
            log: EventLog::new(false),
            result: None,
            faint_queue: StackVec::new(),
            queue: resolve::Queue::default(),
            // A new turn starts with the next choices, unless this one goes on.
            mid_turn: !moves,
            active_move: None,
            order: resolve::OrderState { last_move: setup.last_move, ..resolve::OrderState::default() },
            move_state: resolve::MoveState::default(),
            event_filter: 0,
            prefixed_filter: 0,
            masks_cache: resolve::events::Masks::NONE,
            masks_cached: resolve::events::Cached::No,
            conditions_version: 0,
            masks_memo: resolve::events::MasksMemo::EMPTY,
            handler_sorts: 0,
            handler_calls: 0,
            fresh_speeds: 0,
            legal: [LegalActions::default(); 2],
            format,
        };
        battle.restated();
        battle.rng = options.rng();
        battle.log = EventLog::new(options.log_events);
        Ok(battle)
    }

    /// This battle with its state replaced, its luck from `seed`: for
    /// changing what a player can't see. Everything else goes on, the queued
    /// actions of a turn half played included, so `state` must keep each
    /// Pokémon's side, place in the team and move slots' meaning for them.
    /// Disabled moves and trapping are worked out again, as in
    /// [`Battle::from_setup`].
    pub fn with_state(&self, state: BattleState, seed: Seed) -> Battle {
        let mut battle = self.fork(seed);
        let rng = core::mem::replace(&mut battle.rng, BattleRng::new(Seed::fast(0)));
        let log = core::mem::replace(&mut battle.log, EventLog::new(false));
        let filters = (battle.event_filter, battle.prefixed_filter);
        battle.state = state;
        battle.conditions_changed();
        battle.masks_memo = resolve::events::MasksMemo::EMPTY;
        battle.masks_cached = resolve::events::Cached::No;
        battle.fresh_speeds = 0;
        battle.restated();
        battle.event_filter |= filters.0;
        battle.prefixed_filter |= filters.1;
        battle.rng = rng;
        battle.log = log;
        battle
    }

    /// This battle from here with new luck, and with `change` made to it. For
    /// starting a game in the middle of another. The change goes the way a
    /// move's effect does, so both players are told of it (in the events)
    /// and abilities answer to it. Nothing is changed where it can't be:
    /// Trick Room or that side's Tailwind is up already, or nobody stands.
    ///
    /// Only between turns: both players owe a move.
    pub fn restart(&self, seed: Seed, change: Option<Change>) -> Battle {
        let mut battle = self.with_state(self.state, seed);
        debug_assert_eq!(battle.requests, [Request::Move; 2]);
        let standing: StackVec<Position, 4> = SideId::BOTH.into_iter()
            .flat_map(|side| (0..battle.format.active_per_side()).map(move |slot| Position::new(side, slot as u8)))
            .filter(|p| battle.state.at(*p).is_some_and(|m| m.hp > 0)).collect();
        match change {
            Some(Change::TrickRoom) if battle.state.field.trick_room_turns == 0 => {
                if let Some(source) = standing.iter().next() {
                    resolve::add_pseudo_weather(&mut battle, "trickroom", *source);
                }
            }
            Some(Change::Tailwind(side)) => {
                if let Some(source) = standing.iter().find(|p| p.side == side) {
                    resolve::add_side_condition(&mut battle, side, "tailwind", *source);
                }
            }
            Some(Change::HalfHp) => {
                for pos in standing.iter().copied() {
                    let Some(mon) = battle.state.at_mut(pos) else { continue };
                    mon.hp = resolve::hp_fraction(u32::from(mon.hp), 1, 2) as u16;
                    let (hp, max_hp, status) = (mon.hp, mon.max_hp(), mon.status);
                    let target = resolve::actor(&battle, pos);
                    battle.emit(BattleEvent::SetHp { target, hp, max_hp, status, silent: true });
                }
            }
            _ => {}
        }
        battle.restated();
        battle
    }

    /// After the state was set: everything worked out from it.
    fn restated(&mut self) {
        (self.event_filter, self.prefixed_filter) = resolve::events::filters(self);
        let states = self.state.sides.iter().flat_map(|s| s.team.iter());
        let last = states.map(|m| m.volatile_counters.ability_order.max(m.volatile_counters.item_order)).max();
        self.order.effect_order = self.order.effect_order.max(last.unwrap_or(0));
        if self.requests == [Request::Move; 2] {
            resolve::choosable(self);
        }
        self.refresh_legal();
    }
}
