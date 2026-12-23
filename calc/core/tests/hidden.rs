//! hidden.rs `band` (the HPs one shown percentage and mark allow) against the definition `shown`, for every max HP a
//! Pokémon can have and more.

use vespasian_calc::hidden::{band, shown};

#[test]
fn band_is_every_hp_shown_as_the_percentage_and_mark() {
    let mut hps = 0;
    for maxhp in 0..=900i64 {
        let all: Vec<(i64, (i64, u8))> = (1..=maxhp).map(|h| (h, shown(h, maxhp))).collect();
        for pct in -1..=101 {
            for mark in 0..=4u8 {
                let want: Vec<i64> = all.iter().filter(|x| x.1 == (pct, mark)).map(|x| x.0).collect();
                hps += want.len() as i64;
                assert_eq!(band(maxhp, pct, mark).collect::<Vec<_>>(), want, "{pct}% (mark {mark}) of {maxhp}");
            }
        }
    }
    assert_eq!(hps, 900 * 901 / 2, "every HP is in exactly one band");
}
