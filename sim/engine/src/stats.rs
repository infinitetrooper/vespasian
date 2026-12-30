//! Stat formulas (Gen 3+). Pure integer functions.

use crate::format::Mechanics;
use pikapro_data::{Nature, Stat};

/// Computes a permanent stat from base stat, IV, EV, level and nature.
///
/// HP:     `floor((2B + IV + floor(EV/4)) * L / 100) + L + 10`
/// Others: `floor((floor((2B + IV + floor(EV/4)) * L / 100) + 5) * nature)`
pub fn calc_stat(stat: Stat, base: u8, iv: u8, ev: u8, level: u8, nature: Nature) -> u16 {
    let core = (2 * base as u32 + iv as u32 + ev as u32 / 4) * level as u32 / 100;
    if stat == Stat::Hp {
        // Shedinja's base HP of 1 always yields 1 HP.
        if base == 1 { 1 } else { (core + level as u32 + 10) as u16 }
    } else {
        ((core + 5) * nature.multiplier_tenths(stat) as u32 / 10) as u16
    }
}

/// Converts Champions Stat Points to the EV-equivalent used by the stat
/// formula: the first point is worth 4 EVs, each further point 8, so 32 SP
/// equals 252 EVs.
///
/// The stat formula's `floor(EV / 4)` of this is `2 * sp - 1` for `sp >= 1`:
/// the Champions mod's `statModify` term `max(2 * evs - 1, 0)`, where its
/// `evs` are Stat Points (`data/mods/champions/scripts.ts`).
pub const fn stat_points_to_evs(sp: u8) -> u8 {
    if sp == 0 {
        0
    } else {
        let evs = 4 + 8 * (sp as u16 - 1);
        if evs > 252 { 252 } else { evs as u8 }
    }
}

/// Applies a stat stage (-6..=6) to a stat, as Showdown does:
/// positive stages multiply by `(2+n)/2`, negative divide by `(2+n)/2`.
#[inline]
pub fn apply_stage(value: u16, stage: i8) -> u16 {
    let v = value as u32;
    let n = stage.clamp(-6, 6);
    if n >= 0 { (v * (2 + n as u32) / 2) as u16 } else { (v * 2 / (2 + (-n) as u32)) as u16 }
}

/// Multiplies `value` by `modifier / 4096` with Showdown's rounding
/// (`modify` / pokeRound: halves round down).
#[inline]
pub fn modify(value: u32, modifier: u32) -> u32 {
    (value * modifier + 2047) / 4096
}

/// The colour hint the Champions health bar adds to a percentage on one
/// of its colour boundaries (`20/100y`), so that a client colours the bar
/// as the exact HP would: green above 50%, yellow above 20%, red below.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Hash)]
pub enum HpHint {
    /// No hint: the percentage alone says the colour.
    #[default]
    None,
    /// `g`: shown as 50%, but above half.
    Green,
    /// `y`: shown as 50% at exactly half or less, or as 20% but above a
    /// fifth.
    Yellow,
    /// `r`: shown as 20% at exactly a fifth or less.
    Red,
}

impl HpHint {
    /// The suffix the protocol writes after `/100` (empty for none).
    pub fn suffix(self) -> &'static str {
        match self {
            HpHint::None => "",
            HpHint::Green => "g",
            HpHint::Yellow => "y",
            HpHint::Red => "r",
        }
    }
}

/// HP as everyone but its owner sees it (the shared line of an HP report,
/// Showdown's `getHealth` without `reportExactHP`): a percentage in
/// `0..=100` and, under Champions mechanics, the health bar's colour hint.
///
/// * Scarlet/Violet (Gen 7+): `ceil(100 * hp / max)`, but never 100 while
///   hurt (99).
/// * Champions: `floor(100 * hp / max)`, at least 1 while standing, with a
///   [`HpHint`] at 20% and 50%.
///
/// A fainted Pokémon (`hp == 0`) is `(0, None)`; the protocol writes it as
/// `0 fnt` without calling this. HP past `max_hp` counts as `max_hp`, so
/// the percentage stays in `0..=100` whatever the input.
pub fn hp_shown(mechanics: Mechanics, hp: u16, max_hp: u16) -> (u8, HpHint) {
    if hp == 0 || max_hp == 0 {
        return (0, HpHint::None);
    }
    // HP past the max (none the engine reports) shows as full.
    let (hp, max) = (hp.min(max_hp) as u32, max_hp as u32);
    match mechanics {
        Mechanics::ScarletViolet => {
            let pct = (100 * hp).div_ceil(max);
            let pct = if pct == 100 && hp < max { 99 } else { pct };
            (pct as u8, HpHint::None)
        }
        Mechanics::Champions => {
            let pct = (100 * hp / max).max(1);
            let hint = match pct {
                20 if hp * 5 > max => HpHint::Yellow,
                20 => HpHint::Red,
                50 if hp * 2 > max => HpHint::Green,
                50 => HpHint::Yellow,
                _ => HpHint::None,
            };
            (pct as u8, hint)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn known_stats() {
        // Incineroar, level 50, 31 IV, 252 HP EVs: 202 HP.
        assert_eq!(calc_stat(Stat::Hp, 95, 31, 252, 50, Nature::Careful), 202);
        // Garchomp, level 50, 31 IV, 252 Spe EVs, Jolly: 169 Spe.
        assert_eq!(calc_stat(Stat::Spe, 102, 31, 252, 50, Nature::Jolly), 169);
        // Level 100, neutral nature, 0 EV/IV Pikachu speed: 2*90*1 + 5 = 185.
        assert_eq!(calc_stat(Stat::Spe, 90, 0, 0, 100, Nature::Hardy), 185);
    }

    #[test]
    fn stat_points() {
        assert_eq!(stat_points_to_evs(0), 0);
        assert_eq!(stat_points_to_evs(1), 4);
        assert_eq!(stat_points_to_evs(2), 12);
        assert_eq!(stat_points_to_evs(32), 252);
    }

    #[test]
    fn stages_and_modify() {
        assert_eq!(apply_stage(100, 1), 150);
        assert_eq!(apply_stage(100, -1), 66);
        assert_eq!(apply_stage(100, 6), 400);
        assert_eq!(apply_stage(100, -6), 25);
        assert_eq!(modify(100, 3072), 75); // spread 0.75x
        assert_eq!(modify(3, 6144), 4); // 4.5 rounds down
        assert_eq!(modify(5, 6144), 7); // 7.5 rounds down
    }
}
