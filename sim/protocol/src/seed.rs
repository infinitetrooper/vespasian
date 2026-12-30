//! Showdown's seed strings.

use pikapro::Seed;

/// The seed Showdown's `new PRNG(text)` starts from, for its current form
/// `sodium,<up to 64 hex digits>` (the rest of the key is 0). `None` for
/// anything else.
pub fn parse_seed(text: &str) -> Option<Seed> {
    let hex = text.strip_prefix("sodium,")?;
    if hex.len() > 64 || !hex.bytes().all(|b| b.is_ascii_hexdigit()) {
        return None;
    }
    let mut key = [0u8; 32];
    for (i, digit) in hex.chars().enumerate() {
        let digit = digit.to_digit(16)? as u8;
        key[i / 2] |= if i % 2 == 0 { digit << 4 } else { digit };
    }
    Some(Seed::Sodium(key))
}
