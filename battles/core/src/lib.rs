//! V3's games. A `Pool` plays many battles at once: it is given the model's answers and new games, plays every game on until it
//! needs an answer again, and hands back the input rows of all those decisions in one piece.
//!
//!   shuffle   the per-game order of teams and moves (engine/src/shuffle.js, draw for draw)
//!   game      one battle with its two players, by the rules of engine/src/game.js and worker.js
//!   record    a finished game as the learner reads it
//!   batch     many of those as the tensors of the learner's batch
//!   draw      a choice from the model's scores
//!   look      look-ahead's simulated turns, from a position a player imagines
//!   pool      many of them, on several threads
//!
//! A player is told only its own request and the battle as a `Renderer` for its side shows it: nothing here reads the battle's
//! state. docs/battles.md says how it is checked.

pub mod batch;
pub mod draw;
pub mod game;
pub mod look;
pub mod pool;
pub mod record;
pub mod shuffle;

pub use game::{Game, Spec};
pub use pool::{Answer, Batch, Pool};
pub use record::Numbers;
