//! V3's game side: from what one player is shown of a battle to the model's input rows, in one path of typed Rust. Nothing is
//! written as JSON on the way. The rows are the block today's encoder writes (encoder/core/src/wire.rs), byte for byte.
//!
//!   reader     the calculator's input, rebuilt from the player's lines and requests, and what they show of a hidden team
//!   reader::seen, narrow    the hits and move orders the player saw, and the spreads of the opponent they leave
//!   belief     with closed sheets, what the opponent's hidden items, abilities and moves most likely are
//!   observer, encode        the model's rows
//!   player     all of it for one player of one game: `Player`
//!
//! What it asks of a battle engine is small, so any engine can stand behind it: the player's lines (Showdown's battle text as
//! that player is shown it) and its requests. `Shared::load` once per process, a `Player` per player and game.
//! docs/inputs.md says how it is checked.

pub mod belief;
mod direct;
pub mod encode;
pub mod history;
pub mod ids;
pub mod legal;
pub mod narrow;
pub mod observer;
pub mod player;
pub mod reader;
pub mod request;
pub mod revealed;
pub mod rows;
pub mod text;
pub mod tracker;

pub use player::{Player, Shared};

/// What a closed-sheet player knows and guesses of the opponent's team, by sheet entry.
pub struct Believed {
    /// the |showteam| lines the observer starts from at team preview: the player's own sheet and what preview shows of the other
    pub sheets: [String; 2],
    pub opp: Vec<OppKnown>,
}

/// One Pokémon of the opponent. A None is not known.
pub struct OppKnown {
    /// of its set, as far as shown
    pub shown: reader::Entered,
    /// what it holds and has now
    pub now_item: Option<ids::Sym>,
    pub now_ability: Option<ids::Sym>,
    pub guess: belief::Belief,
}
