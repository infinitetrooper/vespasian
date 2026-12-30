//! Golden fixtures: a scenario plus Showdown's normalised log, stored as
//! text so conformance is checked by `cargo test` without Node.
//!
//! ```text
//! # comment
//! format gen9singles
//! seed 0001 0002 0003 0004
//! team p1
//! Garchomp
//! Ability: No Ability
//! - Earthquake
//! end
//! team p2
//! ...
//! end
//! choice p1 move 1
//! choice p2 switch 3
//! expect |start
//! expect |rng|100|89
//! ```
//!
//! Teams carry their nicknames (`Nick (Species)`). `expect`
//! lines are Showdown's raw log (`|split|` blocks included; `expect` alone
//! for an empty line) after [`normalize`](crate::normalize) with RNG draws
//! included. `request <side> <JSON>` lines, after them, are the
//! requests Showdown sent (see [`crate::requests`]); older fixtures have
//! none. Record new fixtures with
//! `cargo conformance --record the fixtures`, which
//! lists them in the directory's [`MANIFEST`] and never overwrites one.
//!
//! Every fixture says `genders drawn`: a set without a gender gets the
//! species' or a random one, as in Showdown.
//!
//! `team-size MIN MAX` after `format` explicitly relaxes the engine's
//! input-size constraint for simulator-only short-team probes. Showdown's
//! simulator accepts supplied teams without running its format validator.

use std::fmt::Write as _;

use pikapro::{Format, SideId};
use pikapro_protocol::{export_sheet, import_sheet};

use crate::Scenario;

pub fn write(s: &Scenario, expected: &[String]) -> String {
    let mut out = String::new();
    let _ = writeln!(out, "# Recorded from Pokémon Showdown by pikapro-check. Do not edit by hand.");
    let _ = writeln!(out, "format {}", s.format.lookup_id());
    // Supplied teams go straight to Showdown's simulator, which does not
    // enforce the validator's Min Team Size rule. Explicitly opt in when
    // probing short teams without changing a preset's public constraints.
    if Format::by_id(s.format.lookup_id()).is_some_and(|preset| preset.team_size != s.format.team_size) {
        let _ = writeln!(out, "team-size {} {}", s.format.team_size.0, s.format.team_size.1);
    }
    let _ = writeln!(out, "seed {}", s.seed.map(|w| format!("{w:04x}")).join(" "));
    let _ = writeln!(out, "{GENDERS_DRAWN}");
    for side in SideId::BOTH {
        let _ = writeln!(out, "team {}", pikapro_protocol::side_id(side));
        // With the nicknames (`Nick (Species)`).
        out.push_str(&export_sheet(&s.sheet(side), &s.format));
        out.push_str("end\n");
    }
    for (side, choice) in &s.choices {
        let _ = writeln!(out, "choice {} {choice}", pikapro_protocol::side_id(*side));
    }
    for line in expected {
        if line.is_empty() {
            let _ = writeln!(out, "expect");
        } else {
            let _ = writeln!(out, "expect {line}");
        }
    }
    out
}

const GENDERS_DRAWN: &str = "genders drawn";

pub fn parse(text: &str) -> Result<(Scenario, Vec<String>), String> {
    let mut format = None;
    let mut seed = None;
    let mut teams = [None, None];
    let mut choices = Vec::new();
    let mut nicknames = [Vec::new(), Vec::new()];
    let mut shiny = [Vec::new(), Vec::new()];
    let mut expected = Vec::new();
    let mut genders_drawn = false;
    let mut lines = text.lines().enumerate();
    while let Some((n, line)) = lines.next() {
        let err = |m: &str| format!("line {}: {m}", n + 1);
        if line.starts_with('#') || line.trim().is_empty() {
            continue;
        }
        let (key, rest) = line.split_once(' ').unwrap_or((line, ""));
        match key {
            "format" => format = Some(Format::by_id(rest).ok_or_else(|| err("unknown format"))?),
            "team-size" => {
                let f = format.as_mut().ok_or_else(|| err("team-size before format"))?;
                let sizes = rest
                    .split_whitespace()
                    .map(str::parse::<u8>)
                    .collect::<Result<Vec<_>, _>>()
                    .map_err(|_| err("team-size needs min and max in 1..=6"))?;
                if sizes.len() != 2 || sizes[0] == 0 || sizes[0] > sizes[1] || sizes[1] > 6 {
                    return Err(err("team-size needs min and max in 1..=6"));
                }
                f.team_size = (sizes[0], sizes[1]);
            }
            "seed" => {
                let words: Vec<u16> = rest.split(' ').filter_map(|w| u16::from_str_radix(w, 16).ok()).collect();
                seed = Some(<[u16; 4]>::try_from(words).map_err(|_| err("seed needs 4 hex words"))?);
            }
            "team" => {
                let format = format.as_ref().ok_or_else(|| err("team before format"))?;
                let mut body = String::new();
                for (_, l) in lines.by_ref() {
                    if l == "end" {
                        break;
                    }
                    body.push_str(l);
                    body.push('\n');
                }
                let sheet = import_sheet(&body, format).map_err(|e| err(&e.to_string()))?;
                let side = side(rest).ok_or_else(|| err("bad side"))?.index();
                nicknames[side] = sheet.extras.iter().map(|e| e.name.clone()).collect();
                shiny[side] = sheet.extras.iter().map(|e| e.shiny).collect();
                teams[side] = Some(sheet.team);
            }
            "choice" => {
                let (who, choice) = rest.split_once(' ').ok_or_else(|| err("bad choice"))?;
                choices.push((side(who).ok_or_else(|| err("bad side"))?, choice.to_string()));
            }
            "expect" => expected.push(rest.to_string()),
            "genders" if line == GENDERS_DRAWN => genders_drawn = true,
            // Read by `parse_requests`.
            "request" => {}
            _ => return Err(err("unknown key")),
        }
    }
    let [Some(t1), Some(t2)] = teams else { return Err("missing team".into()) };
    let format = format.ok_or("missing format")?;
    if !genders_drawn {
        return Err(format!("missing `{GENDERS_DRAWN}`"));
    }
    let seed = seed.ok_or("missing seed")?;
    let scenario = Scenario { format, seed, teams: [t1, t2], choices, nicknames, shiny };
    Ok((scenario, expected))
}

fn side(s: &str) -> Option<SideId> {
    match s {
        "p1" => Some(SideId::P1),
        "p2" => Some(SideId::P2),
        _ => None,
    }
}

// ---------------------------------------------------------------------------
// Requests.

/// The `request` lines for Showdown's requests.
pub fn write_requests(requests: &[crate::SentRequest]) -> String {
    let mut out = String::new();
    for r in requests {
        let _ = writeln!(out, "request {} {}", r.side, r.json);
    }
    out
}

/// The requests a fixture recorded (`after` is not recorded).
pub fn parse_requests(text: &str) -> Vec<crate::SentRequest> {
    text.lines()
        .filter_map(|line| line.strip_prefix("request "))
        .filter_map(|rest| rest.split_once(' '))
        .map(|(side, json)| crate::SentRequest { side: side.into(), json: json.into(), after: String::new() })
        .collect()
}

/// The file in a golden fixture directory that lists its fixtures, one
/// file name per line (in the order they were recorded). [`check_manifest`]
/// requires it to match the directory exactly, so a deleted fixture or an
/// unlisted new one fails `cargo test`; the `--record` flags add what they
/// write with [`record`]. Fixtures are never deleted: when a re-pin
/// replaces one, the manifest's diff shows it.
pub const MANIFEST: &str = "MANIFEST";

/// The fixtures in `dir` (files ending in `.ext`), sorted, after checking
/// them against its [`MANIFEST`]: the error names the listed fixtures that
/// are missing and the ones on disk that aren't listed.
pub fn check_manifest(dir: &std::path::Path, ext: &str) -> Result<Vec<std::path::PathBuf>, String> {
    use std::collections::BTreeSet;
    let manifest = dir.join(MANIFEST);
    let text = std::fs::read_to_string(&manifest).map_err(|e| format!("{}: {e}", manifest.display()))?;
    let listed: BTreeSet<&str> = text.lines().filter(|l| !l.is_empty()).collect();
    let mut paths: Vec<_> = std::fs::read_dir(dir)
        .map_err(|e| format!("{}: {e}", dir.display()))?
        .map(|e| e.expect("a directory entry").path())
        .filter(|p| p.is_file() && p.extension().is_some_and(|x| x == ext))
        .collect();
    paths.sort();
    let names: Vec<String> = paths.iter().map(|p| p.file_name().unwrap().to_string_lossy().into_owned()).collect();
    let on_disk: BTreeSet<&str> = names.iter().map(String::as_str).collect();
    let few = |set: Vec<&&str>| {
        let shown: Vec<&str> = set.iter().take(10).map(|s| **s).collect();
        match set.len() - shown.len() {
            0 => shown.join(", "),
            more => format!("{} and {more} more", shown.join(", ")),
        }
    };
    let missing: Vec<_> = listed.difference(&on_disk).collect();
    let unlisted: Vec<_> = on_disk.difference(&listed).collect();
    let mut problems = Vec::new();
    if !missing.is_empty() {
        problems.push(format!(
            "{} listed fixtures are missing (fixtures are never deleted): {}",
            missing.len(),
            few(missing)
        ));
    }
    if !unlisted.is_empty() {
        problems.push(format!(
            "{} fixtures aren't listed (`--record` lists what it writes; add others by hand): {}",
            unlisted.len(),
            few(unlisted)
        ));
    }
    if problems.is_empty() { Ok(paths) } else { Err(format!("{}: {}", manifest.display(), problems.join("; "))) }
}
