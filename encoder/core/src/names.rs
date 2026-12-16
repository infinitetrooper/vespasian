//! Name hiding's per-game draw (check 4.24): vespasian/encoder/names.py `hides_names`, bit for bit.
//!   hides_names(game_seed, purpose) -> Result<bool>   'training': splitmix64's finaliser of (seed ^ "NAMEHIDE"),
//!       its top 53 bits below 0.25 * 2^53; 'evaluation': always false; anything else is refused.
//!   check_purpose(purpose, hide) -> Result<()>        refuses hiding names in an evaluation game (4.24c)
//! The seed is the game seed as a 64-bit two's-complement value (Python masks any int with 2^64 - 1).

pub const NAME_HIDDEN_SHARE: f64 = 0.25;
/// The dictionary's reserved "name hidden" ID.
pub const HIDDEN: u16 = 2;
const SALT: u64 = 0x4E41_4D45_4849_4445; // "NAMEHIDE"
const PURPOSES: [&str; 2] = ["training", "evaluation"];

fn mix64(x: u64) -> u64 {
    let mut x = x.wrapping_add(0x9E37_79B9_7F4A_7C15);
    x = (x ^ (x >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
    x = (x ^ (x >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
    x ^ (x >> 31)
}

pub fn hides_names(game_seed: u64, purpose: &str) -> Result<bool, String> {
    if !PURPOSES.contains(&purpose) {
        return Err(format!("hides_names: purpose must be training or evaluation, not {:?}", purpose));
    }
    if purpose == "evaluation" {
        return Ok(false);
    }
    let u = mix64(game_seed ^ SALT) >> 11; // 53 uniform bits
    // int(NAME_HIDDEN_SHARE * (1 << 53)) = 2^51
    Ok(u < (NAME_HIDDEN_SHARE * (1u64 << 53) as f64) as u64)
}

pub fn check_purpose(purpose: &str, hide: bool) -> Result<(), String> {
    if !PURPOSES.contains(&purpose) {
        return Err(format!("check_purpose: purpose must be training or evaluation, not {:?}", purpose));
    }
    if purpose == "evaluation" && hide {
        return Err("names are never hidden in an evaluation game (4.24)".into());
    }
    Ok(())
}
