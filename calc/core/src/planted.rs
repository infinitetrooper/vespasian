//! Planted errors for check 3.13b (decisions.md, "Phase 3 planted errors"). Compiled in only with the cargo
//! feature `planted`, into the separate planted addon; in the production build `on()` is the constant `false`
//! and every plant point compiles away.
//!
//! Each plant is one deliberately wrong variant of the calculator, switched on alone by its number
//! (`set(id)`; 0 = none). The harness (engine/src/harness/calc_planted.js) switches each on in turn and requires
//! the suite to report a mismatch. Each unit adds plants for what it ports.

/// Every plant: (number, description). Numbers are never reused.
pub static PLANTS: &[(u32, &str)] = &[
    (1, "one roll off by 1: roll index i is computed as the roll of index i + 1 (the highest stays)"),
    (2, "a critical hit ignored: no 1.5x critical-hit multiplier"),
    (3, "critical hit multiplier 2x instead of 1.5x"),
    (4, "a critical hit does not ignore the attacker's negative attack boosts"),
    (5, "a critical hit does not ignore the target's positive defense boosts"),
    (6, "spread reduction skipped"),
    (7, "a rounding step moved: spread reduction applied after the damage roll instead of before"),
    (8, "same-type bonus 2x instead of 1.5x"),
    (9, "same-type bonus skipped"),
    (10, "two modifiers swapped: same-type bonus applied before the damage roll"),
    (11, "super-effective and resisted swapped"),
    (12, "two modifiers swapped: type effectiveness applied before the same-type bonus"),
    (13, "the +2 of the base damage formula left out"),
    (14, "a rounding step moved: the base damage's division by 50 rounds up"),
    (15, "a boost stage off by one: +n uses the multiplier of +(n + 1)"),
    (16, "negative boosts multiply (by the positive table) instead of divide"),
    (17, "type immunity ignored (immune targets take damage)"),
    (18, "a Flying-type target is not immune to Ground moves"),
    (19, "accuracy ignores the target's evasion boosts"),
    (20, "the minimum of 1 dropped: a computed 0 stays 0"),
    (21, "a rounding step moved: the base damage's division by the defense rounds up"),
    (22, "the same-type bonus ignores an added type (Forest's Curse, Trick-or-Treat)"),
    (23, "a rounding step moved: the critical-hit multiplier applied after the damage roll"),
    (24, "spread reduction 0.5x instead of 0.75x"),
    // U5: conditions
    (25, "burn ignored: a burned attacker's physical move is not halved"),
    (26, "burn halves special moves too"),
    (27, "weather boost and weaken swapped (rain: Water 0.5x, Fire 1.5x; sun the other way)"),
    (28, "a rounding step moved: the weather modifier applied after the damage roll"),
    (29, "Sandstorm's 1.5x Sp. Def for Rock types missing"),
    (30, "Snowscape's 1.5x Defense given to an Ice-type attacker instead of the target"),
    (31, "screens 0.5x instead of 2732/4096 in doubles"),
    (32, "screens applied on a critical hit"),
    (33, "terrain boost 1.5x instead of 5325/4096"),
    (34, "terrain boosts an attacker that is not grounded (a Flying type or Levitate)"),
    (35, "Grassy Terrain does not halve Earthquake / Bulldoze"),
    (36, "Misty Terrain does not halve Dragon moves into a grounded target"),
    (37, "Helping Hand ignored"),
    (38, "Helping Hand applied as a final damage modifier instead of a base-power modifier"),
    (39, "Gravity does not ground Flying types (they stay immune to Ground moves)"),
    (40, "Gravity's accuracy boost missing"),
    (41, "Wonder Room ignored (Defense and Sp. Def not swapped)"),
    (42, "Delta Stream ignored (Flying types keep their weaknesses)"),
    (43, "Gem boost 1.5x instead of 5325/4096"),
    (44, "Charge ignored"),
    (45, "the 0.25x of a move let through Quick Guard / Wide Guard by Unseen Fist or Piercing Drill skipped"),
    // U6: items (numbers 601-699, so the handler units built at the same time never share a number)
    (601, "a Normal Gem used in the move does not give the Gem's base-power boost"),
    (602, "type-boosting items 4505/4096 (the Muscle Band value) instead of 4915/4096"),
    (603, "resist berries act on a hit that is not super effective"),
    (604, "Unnerve does not stop a foe's berry"),
    (605, "Assault Vest's 1.5x Sp. Def missing"),
    (606, "Expert Belt boosts every hit, not only super-effective ones"),
    (607, "Wide Lens's accuracy boost missing"),
    (608, "Iron Ball does not make a Flying holder take Ground moves neutrally"),
    (609, "Light Ball doubles the attack of any holder, not only Pikachu"),
    (610, "the Metronome item's boost table off by one: a count of n boosts as n + 1"),
    // U7 (abilities): numbers from 301 (the item and move units, built at the same time, use their own ranges)
    (301, "Technician's threshold off by one: a 60 base power move is not boosted (< 60 instead of <= 60)"),
    (302, "an -ate ability (Pixilate, Aerilate, Refrigerate, Dragonize) changes the type without its 4915/4096 boost"),
    (303, "Mold Breaker does not suppress the target's breakable abilities"),
    (304, "Unaware ignored (the stat stages are used)"),
    (305, "Multiscale halves the damage at any HP, not only at full HP"),
    (306, "Filter / Solid Rock reduce damage that is not super effective too"),
    (307, "Adaptability ignored (same-type bonus 1.5x)"),
    (308, "Huge Power / Pure Power / Guts also raise Sp. Atk"),
    (309, "Thick Fat ignored"),
    (310, "Battle Armor / Shell Armor / Disguise do not stop a critical hit"),
    (311, "Friend Guard also reduces the damage its holder takes"),
    (312, "Protean / Libero ignored (the attacker keeps its types)"),
    (313, "Parental Bond's second hit not recognised (no 0.25x)"),
    (314, "Flash Fire's TryHit does not make the move always hit"),
    (315, "Stance Change ignored (Aegislash keeps its Shield forme stats)"),
    (316, "Guts' Attack boost ignored"),
    (317, "Hustle's accuracy penalty skipped"),
    (318, "Sheer Force boosts every move, not only moves with secondary effects"),
    (319, "Fur Coat 1.5x instead of 2x"),
    (320, "Supreme Overlord counts one more fainted ally than it has"),
    (321, "Mega Sol ignored (the field's weather decides the weather modifier)"),
    // U8: moves (numbered from 801 so the units built side by side do not collide)
    (801, "Roost does not remove the Flying type"),
    (802, "Knock Off's 1.5x also for a Mega Stone its holder cannot lose"),
    (803, "Triple Axel's power stays 20 on every hit"),
    (804, "Flail / Reversal use 64ths of HP instead of 48ths"),
    (805, "Grass Knot / Low Kick read the weight in kilograms instead of hectograms"),
    (806, "Body Press uses Attack (its offensive stat override ignored)"),
    (807, "Foul Play uses the attacker's own Attack"),
    (808, "Psyshock hits Sp. Def (its defensive stat override ignored)"),
    (809, "Darkest Lariat / Sacred Sword keep the target's defense stages"),
    (810, "Seismic Toss / Night Shade use the target's level"),
    (811, "Super Fang rounds half the HP up"),
    (812, "a one-hit-KO move's accuracy ignores the level difference"),
    (813, "Weather Ball changes type in weather but its power is not doubled"),
    (814, "Facade's 2x for a statused user skipped"),
    (815, "Hex / Infernal Parade not doubled on a statused target"),
    (816, "Brick Break / Psychic Fangs / Raging Bull leave the screens up"),
    (817, "Flying Press ignores its Flying matchup"),
    (818, "Freeze-Dry not super effective on Water"),
    (819, "Endure ignored in the values after the Damage event"),
    (820, "the values after the Damage event not capped at the HP left"),
    (821, "Glaive Rush's volatile ignored (no 2x damage, no sure hit)"),
    (822, "King's Shield's Attack drop on a contact attacker skipped"),
    (823, "Expanding Force does not spread in Psychic Terrain"),
    (824, "Electro Shot's own Sp. Atk raise before its hit in rain missing"),
    (825, "Acrobatics doubled even with an item"),
    (826, "Stored Power / Power Trip count raised stats instead of adding the stages"),
    (827, "Eruption / Water Spout / Dragon Energy round the power up"),
    (828, "Spiky Shield's damage to a contact attacker skipped"),
    (829, "the user of Fly / Dig / Dive / Bounce / Phantom Force still semi-invulnerable when it hits"),
    // the U6-U8 merge (numbered from 901)
    (901, "another target's Flash Fire ignored: a spread Fire move's accuracy is not made true by it"),
    (902, "King's Shield's Attack drop does not set statsLoweredThisTurn (Lash Out not doubled)"),
    (903, "Parental Bond acts on Beat Up"),
    (904, "Cheek Pouch's heal after a berry eaten in the hit missing from the dealt values"),
    (905, "Heavy Metal / Light Metal not applied to the weight the weight-based moves read"),
];

#[cfg(feature = "planted")]
mod imp {
    use std::sync::atomic::{AtomicU32, Ordering};
    static ACTIVE: AtomicU32 = AtomicU32::new(0);

    pub fn set(id: u32) -> Result<(), String> {
        if id != 0 && !super::PLANTS.iter().any(|p| p.0 == id) {
            return Err(format!("no plant {}", id));
        }
        ACTIVE.store(id, Ordering::SeqCst);
        Ok(())
    }

    pub fn active() -> u32 {
        ACTIVE.load(Ordering::SeqCst)
    }

    #[inline]
    pub fn on(id: u32) -> bool {
        ACTIVE.load(Ordering::Relaxed) == id
    }
}

#[cfg(not(feature = "planted"))]
mod imp {
    pub fn set(_id: u32) -> Result<(), String> {
        Err("this build has no planted errors (the production build never has)".to_string())
    }

    pub fn active() -> u32 {
        0
    }

    #[inline(always)]
    pub fn on(_id: u32) -> bool {
        false
    }
}

pub use imp::{active, on, set};

/// The plants compiled into this build as JSON `[[number, description], ...]` (empty without the feature).
pub fn plants_json() -> String {
    if !cfg!(feature = "planted") {
        return "[]".to_string();
    }
    serde_json::Value::Array(PLANTS.iter().map(|(n, d)| serde_json::json!([n, d])).collect()).to_string()
}
