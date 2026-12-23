//! hidden.rs: `band` (the HPs one shown percentage and mark allow) against the definition `shown`, for every max HP a
//! Pokémon can have and more; `stat_value` against the double arithmetic.

use vespasian_calc::hidden::{band, shown, stat_value};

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

/// The stat formula in whole numbers against Showdown's own doubles (`tr(tr(stat * 110, 16) / 100)`), for every base stat
/// and more Stat Points than a spread can hold.
#[test]
fn a_stat_is_the_double_formula_s() {
    use vespasian_calc::arith::trunc_f;
    for base in 0..=255 {
        for sp in 0..=66 {
            let s = (base + sp + 20) as f64;
            let by = |percent: f64| trunc_f(trunc_f(s * percent, 16) as f64 / 100.0, 0) as i32;
            for i in 1..6usize {
                assert_eq!(stat_value(base, sp, i, i as i8, -1), by(110.0));
                assert_eq!(stat_value(base, sp, i, -1, i as i8), by(90.0));
                assert_eq!(stat_value(base, sp, i, (i % 5 + 1) as i8, -1), s as i32);
            }
            assert_eq!(stat_value(base, sp, 0, -1, -1), base + sp + 75);
        }
    }
}
