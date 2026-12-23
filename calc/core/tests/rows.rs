//! The per-code tables of rows.rs (`may_block`, `may_block_condition`, `move_reads_speed`) give, for every code of the
//! dictionary, exactly what the definitions they are filled from give (`blocking_cause`, `is_speed_only`,
//! `move_reads_speed_ref`).

use vespasian_calc::input::{Sym, DICT};
use vespasian_calc::rows::{self, RowKind};

const KINDS: [RowKind; 4] = [RowKind::Condition, RowKind::Item, RowKind::Ability, RowKind::Move];

fn blocks(kind: RowKind, id: Sym, speed_matters: bool) -> bool {
    (speed_matters || !rows::is_speed_only(kind, id)) && rows::blocking_cause(kind, id).is_some()
}

#[test]
fn the_tables_equal_the_definitions_for_every_code() {
    let (mut blocked, mut speed_only, mut reads) = (0, 0, 0);
    for code in 0..=DICT.len() as i32 {
        let id = Sym(code);
        for speed_matters in [false, true] {
            let mut any = false;
            for kind in KINDS {
                let want = blocks(kind, id, speed_matters);
                assert_eq!(rows::may_block(kind, id, speed_matters), want, "{kind:?} {} {speed_matters}", id.text(&[]));
                any |= want;
                blocked += want as usize;
                speed_only += rows::is_speed_only(kind, id) as usize;
            }
            assert_eq!(rows::may_block_condition(id, speed_matters), any, "condition {} {speed_matters}", id.text(&[]));
        }
        assert_eq!(rows::move_reads_speed(id), rows::move_reads_speed_ref(id), "move {}", id.text(&[]));
        reads += rows::move_reads_speed(id) as usize;
    }
    assert!(blocked > 0 && speed_only > 0 && reads > 0, "{blocked} blocked, {speed_only} speed only, {reads} read speed");
    // an extra string of the input has no row
    assert!(!rows::may_block(RowKind::Item, Sym(-1), true) && !rows::may_block_condition(Sym(-1), true));
}
