//! Name hiding's per-game draw (check 4.24): vespasian/encoder/names.py `hides_names`, bit for bit.
//!   hides_names(game_seed, purpose) -> Result<bool>   'training': splitmix64's finaliser of (seed ^ "NAMEHIDE"),
//!       its top 53 bits below 0.25 * 2^53; 'evaluation': always false; anything else is refused.
//!   check_purpose(purpose, hide) -> Result<()>        refuses hiding names in an evaluation game (4.24c)
//! The seed is the game seed as a 64-bit two's-complement value (Python masks any int with 2^64 - 1).

use crate::NOT_BUILT;

pub const NAME_HIDDEN_SHARE: f64 = 0.25;
/// The dictionary's reserved "name hidden" ID.
pub const HIDDEN: u16 = 2;

pub fn hides_names(_game_seed: u64, _purpose: &str) -> Result<bool, String> {
    Err(NOT_BUILT.to_string())
}

pub fn check_purpose(_purpose: &str, _hide: bool) -> Result<(), String> {
    Err(NOT_BUILT.to_string())
}
