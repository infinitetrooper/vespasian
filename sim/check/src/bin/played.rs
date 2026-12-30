//! Compares played games with Showdown (`pikapro_check::played`):
//!
//! `cargo run --profile checked -p pikapro-check --bin played -- FILE...`
//! with files of one game a line. Every game must have been played to its
//! end.

fn main() {
    let read = |path: String| {
        let text = std::fs::read_to_string(&path).unwrap_or_else(|e| panic!("{path}: {e}"));
        assert!(!text.is_empty(), "{path} is empty");
        text
    };
    let texts: Vec<String> = std::env::args().skip(1).map(read).collect();
    let games: Vec<String> = texts.iter().flat_map(|t| t.lines()).map(str::to_string).collect();
    let report = pikapro_check::played::compare(&games);
    println!("{report}");
    std::process::exit(i32::from(!report.different.is_empty() || games.is_empty() || report.finished < games.len()));
}
