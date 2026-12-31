//! Games played through our own `engine/src/game.js`, choice by choice:
//! ordinary ones, some with every other choice refused (hidden traps,
//! Imprison, nonsense), some that reach the turn cap, one where Symbiosis
//! passes on Leftovers at the end of a turn, and one where Leech Seed drains for
//! a Pokémon that Revival Blessing has revived in its slot. Needs Node and
//! the installed Showdown.

#[test]
fn played_games_match_showdown() {
    let archive = concat!(env!("CARGO_MANIFEST_DIR"), "/played.tsv.xz");
    let xz = std::process::Command::new("xz").args(["-dc", archive]).output().expect("xz runs");
    assert!(xz.status.success(), "{archive} doesn't unpack");
    let games: Vec<String> = String::from_utf8(xz.stdout).expect("text").lines().map(str::to_string).collect();
    let report = pikapro_check::played::compare(&games);
    println!("{report}");
    assert!(report.different.is_empty(), "{report}");
    assert!(report.finished == 186 && report.capped >= 3 && report.refused > 3000, "too little covered: {report}");
}
