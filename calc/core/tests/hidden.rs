//! hidden.rs: `band` (the HPs one shown percentage and mark allow) against the approved search over `shown`, for every
//! max HP a Pokémon can have and more; `stat_value` against the double arithmetic.

use vespasian_calc::hidden::{band, shown, stat_value};

/// The approved calculator's search (build 731bab52526f). Its lower end is one below floor(pct * maxhp / 100), so at 1%
/// of 300 max HP or more it leaves out HP 1, although that HP is shown as 1%.
fn band_ref(maxhp: i64, pct: i64, mark: u8) -> Vec<i64> {
    if pct <= 0 || maxhp <= 0 {
        return Vec::new();
    }
    let lo = ((pct * maxhp) as f64 / 100.0).floor() as i64 - 1;
    let hi = (((pct + 1) * maxhp) as f64 / 100.0).ceil() as i64 + 1;
    (lo.max(1)..=hi.min(maxhp)).filter(|&h| shown(h, maxhp) == (pct, mark)).collect()
}

#[test]
fn band_is_the_approved_search_s() {
    for maxhp in 0..=900i64 {
        for pct in -1..=101 {
            for mark in 0..=4u8 {
                let want = band_ref(maxhp, pct, mark);
                assert_eq!(band(maxhp, pct, mark).collect::<Vec<_>>(), want, "{pct}% (mark {mark}) of {maxhp}");
            }
        }
    }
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
