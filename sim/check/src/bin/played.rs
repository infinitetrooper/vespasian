//! Compares played games with Showdown (`pikapro_check::played`):
//!
//! `cargo run --profile checked -p pikapro-check --bin played -- FILE...`
//! with files of one game a line.

fn main() {
    let read = |path: String| std::fs::read_to_string(&path).unwrap_or_else(|e| panic!("{path}: {e}"));
    let texts: Vec<String> = std::env::args().skip(1).map(read).collect();
    let games: Vec<String> = texts.iter().flat_map(|t| t.lines()).map(str::to_string).collect();
    let report = pikapro_check::played::compare(&games);
    println!("{report}");
    std::process::exit(i32::from(!report.different.is_empty() || games.is_empty()));
}
