//! The players' ends of a battle: what each is asked, and what a refused
//! choice changes in it.
//!
//! A choice can be refused for something its request didn't show: the
//! Pokémon is trapped by an ability, or its move is disabled by Imprison.
//! Showdown then answers `[Unavailable choice]` and sends the request again
//! with that filled in. The battle itself doesn't change, so
//! [`Battle::request_data`] keeps giving the first request; [`Players`]
//! remembers the rest until both sides have chosen.

use pikapro::request::{ActiveRequest, MoveChoices, RequestData, RequestKind};
use pikapro::{Battle, MAX_ACTIVE, Progress, SideId, SlotAction};

use crate::choice::{ChoiceFlags, ChoiceMessage, ChoiceRejected, RequestUpdate, choose};
use crate::log::Renderer;

/// Both players of one battle (see the [module](self)).
#[derive(Clone, Debug, Default)]
pub struct Players {
    names: [Vec<String>; 2],
    learned: [Learned; 2],
}

/// What refused choices have told a side since its request.
#[derive(Clone, Copy, Debug, Default)]
struct Learned {
    /// The slots shown to be trapped.
    trapped: [bool; MAX_ACTIVE],
    /// The move slots (bits) shown to be disabled.
    disabled: [u8; MAX_ACTIVE],
    /// The move slots (bits) whose choice was refused.
    refused: [u8; MAX_ACTIVE],
    /// The slots whose `maybeLocked` and `maybeDisabled` are gone.
    not_maybe_locked: [bool; MAX_ACTIVE],
    not_maybe_disabled: [bool; MAX_ACTIVE],
    /// The request was sent again (`update: true`).
    updated: bool,
}

impl Players {
    /// The players of a new battle. `names` are the nicknames its choices
    /// may use, as for [`choose`].
    pub fn new(names: [Vec<String>; 2]) -> Players {
        Players { names, learned: [Learned::default(); 2] }
    }

    /// Showdown's `battle.choose(side, input)`: reads the choice, and
    /// submits it. A refused one leaves nothing pending, and changes
    /// [`Players::request`] when Showdown would send it again.
    ///
    /// # Errors
    ///
    /// The refusal, with Showdown's words.
    pub fn choose(&mut self, battle: &mut Battle, side: SideId, input: &str) -> Result<Progress, ChoiceRejected> {
        battle.clear_choice(side);
        let chosen = choose(battle, side, input, &self.names[side.index()], self.flags(battle, side));
        let mut refusal = None;
        for message in chosen.messages {
            match message {
                ChoiceMessage::Error { message, update } => {
                    let unavailable = update.is_some_and(|u| self.learn(battle, side, u));
                    // The last one is the side's `choice.error`.
                    refusal = Some(ChoiceRejected { unavailable, message });
                }
                ChoiceMessage::Resend { slot } => {
                    self.disabled_request(battle, side, slot as usize);
                    self.learned[side.index()].updated = true;
                }
            }
        }
        let choice = chosen.result.map_err(|e| refusal.unwrap_or(e))?;
        let progress =
            battle.submit(side, choice).map_err(|e| ChoiceRejected { unavailable: false, message: e.to_string() })?;
        if progress == Progress::Resolved {
            self.learned = [Learned::default(); 2];
        }
        Ok(progress)
    }

    /// What `side` is asked now, with all it has been told.
    pub fn request(&self, battle: &Battle, side: SideId) -> RequestData {
        let mut data = battle.request_data(side);
        let RequestKind::Move { active } = &mut data.kind else { return data };
        let learned = &self.learned[side.index()];
        for (slot, a) in active.iter_mut().enumerate() {
            let Some(a) = a else { continue };
            if learned.trapped[slot] {
                a.refused = !a.trapped;
                (a.maybe_trapped, a.trapped) = (false, true);
            }
            a.maybe_locked &= !learned.not_maybe_locked[slot];
            a.maybe_disabled &= !learned.not_maybe_disabled[slot];
            if let MoveChoices::Moves(moves) = &mut a.moves {
                for (k, m) in moves.iter_mut().enumerate() {
                    m.disabled |= learned.disabled[slot] & 1 << k != 0;
                    m.refused = learned.refused[slot] & 1 << k != 0;
                }
                if learned.disabled[slot] != 0 && moves.iter().all(|m| m.disabled) {
                    a.can_mega_evo = false;
                    a.can_terastallize = None;
                }
            }
        }
        data
    }

    /// [`Players::request`] as Showdown's JSON, with the `update` key of a
    /// request sent again.
    pub fn request_json(&self, battle: &Battle, side: SideId, renderer: &Renderer) -> String {
        let mut json = renderer.request_json(&self.request(battle, side));
        if self.learned[side.index()].updated {
            json.pop();
            json.push_str(",\"update\":true}");
        }
        json
    }

    /// `pokemon.maybeLocked` and `pokemon.maybeDisabled` as they are now
    /// (reading a choice sets `maybeLocked ||= maybeDisabled`).
    fn flags(&self, battle: &Battle, side: SideId) -> Option<ChoiceFlags> {
        let RequestKind::Move { active } = self.request(battle, side).kind else { return None };
        let of = |f: fn(&ActiveRequest) -> bool| {
            let mut out = [false; MAX_ACTIVE];
            for (o, a) in out.iter_mut().zip(active.iter()) {
                *o = a.as_ref().is_some_and(f);
            }
            out
        };
        Some(ChoiceFlags {
            maybe_locked: of(|a| a.maybe_locked || a.maybe_disabled),
            maybe_disabled: of(|a| a.maybe_disabled),
        })
    }

    /// `updateRequestForPokemon`: whether the refusal changed the request.
    fn learn(&mut self, battle: &Battle, side: SideId, update: RequestUpdate) -> bool {
        let before = self.request(battle, side);
        match update {
            RequestUpdate::Trapped { slot } => self.learned[side.index()].trapped[slot as usize] = true,
            RequestUpdate::Disabled { slot, move_index } => {
                self.disabled_request(battle, side, slot as usize);
                let learned = &mut self.learned[side.index()];
                learned.disabled[slot as usize] |= 1 << move_index;
                learned.refused[slot as usize] |= 1 << move_index;
            }
        }
        let changed = self.request(battle, side) != before;
        self.learned[side.index()].updated |= changed;
        changed
    }

    /// `side.updateDisabledRequest`: `maybeLocked` goes, and in doubles
    /// `maybeDisabled` too, for the moves the Pokémon really can't use.
    fn disabled_request(&mut self, battle: &Battle, side: SideId, slot: usize) {
        let RequestKind::Move { active } = self.request(battle, side).kind else { return };
        let Some(Some(a)) = active.get(slot) else { return };
        let learned = &mut self.learned[side.index()];
        learned.not_maybe_locked[slot] = true;
        if a.maybe_disabled && battle.format().active_per_side() > 1 {
            learned.not_maybe_disabled[slot] = true;
            if let MoveChoices::Moves(moves) = a.moves {
                let usable = battle.legal_actions(side).slot(slot).iter().fold(0u8, |bits, action| match action {
                    SlotAction::Move { index, .. } => bits | 1 << index,
                    _ => bits,
                });
                learned.disabled[slot] |= !usable & ((1 << moves.len()) - 1);
            }
        }
    }
}
