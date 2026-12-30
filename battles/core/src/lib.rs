//! V3's games. A `Pool` plays many battles at once: it is given the model's answers and new games, plays every game on until it
//! needs an answer again, and hands back the input rows of all those decisions in one piece.
//!
//!   shuffle   the per-game order of teams and moves (engine/src/shuffle.js, draw for draw)
//!   game      one battle with its two players, by the rules of engine/src/game.js and worker.js
//!   pool      many of them, on several threads
//!
//! A player is told only its own request and the battle as a `Renderer` for its side shows it: nothing here reads the battle's
//! state. docs/battles.md says how it is checked.

pub mod game;
pub mod pool;
pub mod shuffle;

pub use game::{Game, Spec};
pub use pool::{Answer, Batch, Pool};
