//! Plays every recorded game again on both simulators and rewrites the ones
//! that agree, for a new Showdown pin or a new scripted game:
//!
//! `cargo run --release -p pikapro-check --bin rerecord [SCENARIO.txt...]`
//!
//! It unpacks `check/fixtures.tar.xz`, adds the scenario files given (a
//! fixture without `expect` lines), compares every line, draw, and request,
//! and packs the archive again. If any game differs it says where and leaves
//! the archive as it was.

use std::path::{Path, PathBuf};
use std::process::{Command, ExitCode};
use std::sync::atomic::{AtomicUsize, Ordering};

use pikapro_check::*;

fn main() -> ExitCode {
    let archive = concat!(env!("CARGO_MANIFEST_DIR"), "/fixtures.tar.xz");
    let dir = std::env::temp_dir().join(format!("pikapro-rerecord-{}", std::process::id()));
    std::fs::create_dir_all(&dir).expect("a temporary directory");
    let done = run(archive, &dir);
    std::fs::remove_dir_all(&dir).expect("the temporary directory goes");
    match done {
        Ok(n) => {
            println!("{n} games agree; {archive} rewritten");
            ExitCode::SUCCESS
        }
        Err(e) => {
            println!("{e}\n{archive} unchanged");
            ExitCode::FAILURE
        }
    }
}

fn tar(args: &[&str]) -> Result<(), String> {
    let ok = Command::new("tar").args(args).status().is_ok_and(|s| s.success());
    if ok { Ok(()) } else { Err(format!("tar {args:?} failed")) }
}

fn run(archive: &str, dir: &Path) -> Result<usize, String> {
    let at = dir.to_str().expect("a UTF-8 path");
    tar(&["-xJf", archive, "-C", at])?;
    let mut manifest = std::fs::read_to_string(dir.join(fixture::MANIFEST)).map_err(|e| e.to_string())?;
    for new in std::env::args().skip(1).map(PathBuf::from) {
        let name = new.file_name().ok_or("not a file")?.to_string_lossy().into_owned();
        if !manifest.lines().any(|l| l == name) {
            manifest += &format!("{name}\n");
        }
        std::fs::copy(&new, dir.join(&name)).map_err(|e| format!("{name}: {e}"))?;
    }
    std::fs::write(dir.join(fixture::MANIFEST), &manifest).map_err(|e| e.to_string())?;
    let paths = fixture::check_manifest(dir, "txt")?;
    let next = AtomicUsize::new(0);
    let failures = std::sync::Mutex::new(Vec::new());
    std::thread::scope(|s| {
        for _ in 0..std::thread::available_parallelism().map_or(1, usize::from) {
            s.spawn(|| {
                let mut showdown = Showdown::start().expect("node starts");
                while let Some(path) = paths.get(next.fetch_add(1, Ordering::Relaxed)) {
                    if let Err(e) = one(&mut showdown, path) {
                        let name = path.file_name().unwrap_or_default().to_string_lossy();
                        failures.lock().expect("no panic held it").push(format!("{name}: {e}"));
                    }
                }
            });
        }
    });
    let failures = failures.into_inner().expect("no panic held it");
    if !failures.is_empty() {
        return Err(format!("{} of {} games differ:\n{}", failures.len(), paths.len(), failures.join("\n")));
    }
    tar(&["-cJf", archive, "-C", at, "."])?;
    Ok(paths.len())
}

/// Checks one game against Showdown and rewrites it.
fn one(showdown: &mut Showdown, path: &Path) -> Result<(), String> {
    let text = std::fs::read_to_string(path).map_err(|e| e.to_string())?;
    let (s, _) = fixture::parse(&text)?;
    let replayed = try_replay(&s, true)?;
    if let Some(d) = silent_replay_differs(&s, &replayed) {
        return Err(d);
    }
    let ours = render_raw(&s, &replayed);
    let (theirs, stopped) = showdown.play(&s).map_err(|e| e.to_string())?;
    if let Some(d) = compare(&ours, &theirs, true) {
        return Err(format!("line {}:\n{d}", d.index));
    }
    if let Some(why) = stopped {
        return Err(format!("Showdown stopped: {why}"));
    }
    let expected = normalize(&theirs, true);
    if let Some((p, d)) = check_replay_channels(&s, &replayed, &expected, true) {
        return Err(format!("{p:?} log, line {}:\n{d}", d.index));
    }
    if let Some(d) = compare_requests(&ours, &theirs) {
        return Err(d.to_string());
    }
    let mut out = fixture::write(&s, &expected);
    if !fixture::parse_requests(&text).is_empty() || !text.contains("\nexpect") {
        out += &fixture::write_requests(&requests(&theirs));
    }
    std::fs::write(path, out).map_err(|e| e.to_string())
}
