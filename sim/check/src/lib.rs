//! Comparison with Pokémon Showdown, copied from pikapro-engine's
//! `pikapro-conformance` and cut to what replays recorded games.
//!
//! A [`Scenario`] is a battle's whole input: format, seed, teams, choices.
//! [`replay`] plays it here, [`Showdown::play`] on the pinned
//! Showdown (`sim/tools/oracle.mjs`), and [`compare`] finds the first line
//! that differs. Both draw from the same random stream, so a difference in
//! the order of draws shows up too.

pub mod fixture;
pub mod played;

use std::fmt::Write as _;
use std::io::{BufRead as _, BufReader, Write as _};
use std::process::{Child, ChildStdout, Command, Stdio};

use pikapro::{Battle, BattleOptions, Choice, Format, Seed, SideId, Team};
use pikapro_protocol::{Perspective, Renderer, SetExtras, TeamSheet, export_sheet, extract_channel};

#[derive(Clone, Debug)]
pub struct Scenario {
    pub format: Format,
    pub seed: [u16; 4],
    pub teams: [Team; 2],
    /// `(side, choice string)` in submission order, as pikapro saw them.
    pub choices: Vec<(SideId, String)>,
    /// Each side's nicknames as written (`SetExtras::name`) by set
    /// index, empty for none. The teams sent to Showdown carry them
    /// (`Nick (Species)`); [`Scenario::name_table`] is what the renderer and
    /// the choice parser take.
    pub nicknames: [Vec<String>; 2],
    /// Which sets are shiny (`, shiny` in details), by set index.
    pub shiny: [Vec<bool>; 2],
}

impl Scenario {
    /// A side's team with its nicknames.
    pub fn sheet(&self, side: SideId) -> TeamSheet {
        let (names, shiny) = (&self.nicknames[side.index()], &self.shiny[side.index()]);
        let extras = (0..self.teams[side.index()].sets.len())
            .map(|i| SetExtras {
                name: names.get(i).cloned().unwrap_or_default(),
                shiny: shiny.get(i).copied().unwrap_or(false),
                ..SetExtras::default()
            })
            .collect();
        TeamSheet { team: self.teams[side.index()].clone(), extras }
    }

    /// The names each side's Pokémon go by, by `PokemonState::id` (empty:
    /// the base species'), as `TeamSheet::nicknames` gives them.
    pub fn name_table(&self) -> [Vec<String>; 2] {
        SideId::BOTH.map(|side| self.sheet(side).nicknames(&self.format))
    }
}

/// The Showdown format id that mirrors a pikapro format, if there is one.
pub fn showdown_format(format: &Format) -> Option<&'static str> {
    // Champions: the format's regulation's.
    if let Some((r, kind)) = format.regulation_format() {
        return Some(r.showdown_id(kind));
    }
    Some(match format.id {
        "gen9singles" => "gen9customgame@@@!Team Preview",
        "gen9doubles" => "gen9doublescustomgame@@@!Team Preview",
        "gen9vgc" => "gen9doublescustomgame@@@Picked Team Size = 4,Adjust Level Down = 50",
        "gen9ou" => "gen9ou",
        "gen9randombattle" => "gen9randombattle",
        "gen9randomdoublesbattle" => "gen9randomdoublesbattle",
        _ => return None,
    })
}

/// Species whose behaviour pikapro implements completely when they have
/// no ability and no item: every standard species in the format's dex,
/// except formes that need an item pikapro lacks or only exist in battle.
/// (Ogerpon's and Terapagos's forced Tera types and Tera formes are

/// Showdown: its simulator, the oracle, never runs the team validator, so
/// a fuzzed team with two formes of one species plays as drawn.
pub fn oracle_format(format: &Format) -> Format {
    Format { clauses: pikapro::Clauses::default(), ..format.clone() }
}

/// The battle the oracle is compared with: [`oracle_format`], Showdown's
/// Gen 5 stream from `seed`, the draws traced.
/// The battle a scenario starts, or why its teams are refused.
pub fn try_new_battle(format: &Format, teams: &[Team; 2], seed: [u16; 4]) -> Result<Battle, pikapro::TeamError> {
    let options = BattleOptions::new(Seed::ShowdownGen5(seed)).with_rng_trace();
    Battle::new(oracle_format(format), teams.clone(), options)
}

/// A replayed scenario.
#[derive(Debug)]
pub struct Replay {
    pub battle: Battle,
    /// Where the events of each resolution end: Showdown's `update`
    /// chunks, the first being `Battle::new`'s. A slice is rendered on its
    /// own, as Showdown never amends a line it has sent.
    pub chunk_ends: Vec<usize>,
    /// The requests sent after each chunk (`|request|<side>|<JSON>`),
    /// if asked for.
    pub requests: Vec<Vec<String>>,
}

impl Replay {
    /// The events of each chunk.
    pub fn chunks(&self) -> impl Iterator<Item = &[pikapro::BattleEvent]> {
        let events = self.battle.events();
        let starts = core::iter::once(0).chain(self.chunk_ends.iter().copied());
        starts.zip(self.chunk_ends.iter().copied()).map(move |(a, b)| &events[a..b])
    }
}

/// Replays a scenario on pikapro, with the requests sent after each
/// resolution if `requests`. Panics if pikapro rejects the teams or a
/// recorded choice ([`try_replay`] reports it instead).
pub fn replay(s: &Scenario, requests: bool) -> Replay {
    try_replay(s, requests).unwrap_or_else(|e| panic!("{e}"))
}

/// [`replay`], or why pikapro can't replay the scenario: invalid teams,
/// or a recorded choice it can't read or rejects (a fixture recorded
/// before a change made that choice illegal). Doesn't panic for those, so
/// callers can report them under `panic = "abort"` (the release profile).
pub fn try_replay(s: &Scenario, requests: bool) -> Result<Replay, String> {
    let mut battle = try_new_battle(&s.format, &s.teams, s.seed).map_err(|e| format!("invalid teams: {e}"))?;
    let json = renderer(s, Perspective::Omniscient);
    let names = s.name_table();
    let send = |b: &Battle| -> Vec<String> {
        if !requests || b.is_over() {
            return Vec::new();
        }
        SideId::BOTH
            .iter()
            .map(|&side| {
                format!("|request|{}|{}", pikapro_protocol::side_id(side), json.request_json(&b.request_data(side)))
            })
            .collect()
    };
    let mut chunk_ends = vec![battle.events().len()];
    let mut sent = vec![send(&battle)];
    for (side, text) in &s.choices {
        // As Showdown's `side.choose` reads it (with the names).
        let choice: Choice = pikapro_protocol::parse_choice_for(&battle, *side, text, &names[side.index()])
            .map_err(|e| format!("recorded choice {text:?}: {e}"))?;
        let progress =
            battle.submit(*side, choice).map_err(|e| format!("recorded choice {text:?} is illegal: {e:?}"))?;
        if progress == pikapro::Progress::Resolved {
            chunk_ends.push(battle.events().len());
            sent.push(send(&battle));
        }
    }
    Ok(Replay { battle, chunk_ends, requests: sent })
}

/// The silent-replay check: replays `s` twice more, once as [`replay`]
/// does (events and RNG trace on) and once with events off
/// (`BattleOptions::without_events`: no log, no trace), and requires
/// both to read and accept every choice alike and to reach the same
/// `BattleState` after each one; the logged one must also end where
/// `replayed` (the first replay) ended. Returns the first difference.
/// Anything the engine does only when it logs (or traces) and that
/// changes the battle shows up here, even where the log matches
/// Showdown's.
pub fn silent_replay_differs(s: &Scenario, replayed: &Replay) -> Option<String> {
    let new = |events: bool| {
        let options = BattleOptions::new(Seed::ShowdownGen5(s.seed));
        let options = if events { options.with_rng_trace() } else { options.without_events() };
        Battle::new(oracle_format(&s.format), s.teams.clone(), options).ok()
    };
    let (mut logged, mut silent) = (new(true)?, new(false)?);
    if logged.state() != silent.state() {
        return Some("silent replay: the states differ after Battle::new".into());
    }
    let names = s.name_table();
    for (k, (side, text)) in s.choices.iter().enumerate() {
        let names = &names[side.index()];
        // The first replay read and accepted every choice.
        let c1 = pikapro_protocol::parse_choice_for(&logged, *side, text, names).ok()?;
        let c2 = match pikapro_protocol::parse_choice_for(&silent, *side, text, names) {
            Ok(c) => c,
            Err(e) => return Some(format!("silent replay: choice {k} {text:?} unreadable: {e}")),
        };
        let p1 = logged.submit(*side, c1).ok()?;
        let p2 = match silent.submit(*side, c2) {
            Ok(p) => p,
            Err(e) => return Some(format!("silent replay: choice {k} {text:?} rejected: {e:?}")),
        };
        if p1 != p2 || logged.state() != silent.state() {
            let turn = logged.state().turn;
            return Some(format!("silent replay: the states differ after choice {k} ({side:?} {text:?}), turn {turn}"));
        }
    }
    if logged.state() != replayed.battle.state() {
        return Some("silent replay: a second logged replay ends in another state".into());
    }
    None
}

/// A caught panic's message (`std::panic::catch_unwind`'s payload).
pub fn panic_message(payload: &(dyn std::any::Any + Send)) -> String {
    payload
        .downcast_ref::<String>()
        .cloned()
        .or_else(|| payload.downcast_ref::<&str>().map(|s| s.to_string()))
        .unwrap_or_default()
}

/// The raw log of a replay: the header, then each chunk and the requests
/// sent after it (if the replay kept them).
pub fn render_raw(s: &Scenario, replay: &Replay) -> Vec<String> {
    let renderer = renderer(s, Perspective::Omniscient);
    let mut raw = renderer.header();
    for (chunk, requests) in replay.chunks().zip(&replay.requests) {
        raw.extend(renderer.raw(chunk));
        raw.extend(requests.iter().cloned());
    }
    raw
}

/// The scenario's renderer for a perspective (its format's Showdown
/// header, the scenario's nicknames).
pub fn renderer(s: &Scenario, perspective: Perspective) -> Renderer {
    Renderer::new(&s.format, perspective).with_nicknames(s.name_table()).with_shiny(s.shiny.clone())
}

/// The four channels Showdown's `getPlayerStreams` sends.
pub const PERSPECTIVES: [Perspective; 4] =
    [Perspective::Omniscient, Perspective::Spectator, Perspective::Player(SideId::P1), Perspective::Player(SideId::P2)];

/// Checks each perspective's log from `Renderer::log` of a replayed
/// scenario against the channel Showdown's `extractChannelMessages` takes
/// from the (normalised) raw log `expected`. Returns the first difference.
pub fn check_replay_channels(
    s: &Scenario,
    replay: &Replay,
    expected: &[String],
    rng: bool,
) -> Option<(Perspective, Divergence)> {
    for perspective in PERSPECTIVES {
        let renderer = renderer(s, perspective);
        let mut ours = renderer.header();
        for chunk in replay.chunks() {
            ours.extend(renderer.log(chunk));
        }
        let ours = normalize(&ours, rng);
        let theirs = extract_channel(expected, perspective);
        if let Some(d) = first_divergence(&ours, &theirs) {
            return Some((perspective, d));
        }
    }
    None
}

/// The pinned Showdown in a Node process of its own (`sim/tools/oracle.mjs`),
/// for as many battles as it is asked.
#[derive(Debug)]
pub struct Showdown {
    child: Child,
    out: BufReader<ChildStdout>,
}

impl Showdown {
    /// # Errors
    ///
    /// When Node doesn't start.
    pub fn start() -> std::io::Result<Showdown> {
        let mut child = Command::new("node")
            .arg(concat!(env!("CARGO_MANIFEST_DIR"), "/../tools/oracle.mjs"))
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()?;
        let out = BufReader::new(child.stdout.take().expect("piped"));
        Ok(Showdown { child, out })
    }

    /// Plays the scenario and returns Showdown's raw log, with every draw as
    /// `|rng|...` and every request as `|request|<side>|<JSON>`, and what
    /// stopped it, if a choice was refused or crashed it.
    ///
    /// # Errors
    ///
    /// When there is no Showdown format for the scenario's, or Node ended.
    pub fn play(&mut self, s: &Scenario) -> std::io::Result<(Vec<String>, Option<String>)> {
        let formatid = showdown_format(&s.format)
            .ok_or_else(|| std::io::Error::other(format!("no Showdown format for {}", s.format.id)))?;
        writeln!(self.child.stdin.as_mut().expect("piped"), "{}", scenario_json(s, formatid))?;
        let mut line = String::new();
        self.out.read_line(&mut line)?;
        let (log, error) = line
            .trim_end()
            .strip_prefix("{\"log\":[")
            .and_then(|l| l.strip_suffix('}'))
            .and_then(|l| l.rsplit_once("],\"error\":"))
            .ok_or_else(|| std::io::Error::other(format!("Showdown's process ended: {line:.200}")))?;
        Ok((json_strings(log), json_strings(error).pop()))
    }
}

impl Drop for Showdown {
    fn drop(&mut self) {
        drop(self.child.stdin.take());
        let _ = self.child.wait();
    }
}

/// The strings of a JSON list of strings, without its brackets.
fn json_strings(text: &str) -> Vec<String> {
    let mut out = Vec::new();
    let mut chars = text.chars();
    while chars.by_ref().any(|c| c == '"') {
        let mut s = String::new();
        while let Some(c) = chars.next().filter(|&c| c != '"') {
            s.push(match c {
                '\\' => match chars.next() {
                    Some('n') => '\n',
                    Some('t') => '\t',
                    Some('u') => {
                        let hex: String = chars.by_ref().take(4).collect();
                        u32::from_str_radix(&hex, 16).ok().and_then(char::from_u32).unwrap_or('\u{fffd}')
                    }
                    Some(c) => c,
                    None => break,
                },
                c => c,
            });
        }
        out.push(s);
    }
    out
}

/// The oracle's JSON input for a scenario.
pub fn scenario_json(s: &Scenario, formatid: &str) -> String {
    let choices: Vec<String> =
        s.choices.iter().map(|(side, text)| format!("{} {text}", pikapro_protocol::side_id(*side))).collect();
    // Showdown's Champions mod reads Stat Points from the EV field.
    // With the nicknames (`Nick (Species)`).
    let team = |side: SideId| export_sheet(&s.sheet(side), &s.format);
    let seed: String = s.seed.iter().map(|w| format!("{w:04x}")).collect();
    let teams = format!("\"teams\":[{},{}]", quote(&team(SideId::P1)), quote(&team(SideId::P2)));
    let mut json = String::new();
    let _ = write!(
        json,
        "{{\"formatid\":{},\"seed\":{},{teams},\"choices\":[{}]}}",
        quote(formatid),
        quote(&format!("gen5,{seed}")),
        choices.iter().map(|c| quote(c)).collect::<Vec<_>>().join(",")
    );
    json
}

use pikapro_protocol::json_string as quote;

/// Lines left out of the comparison: Showdown's `|debug|` lines,
/// which it writes only in debug formats (the custom games three presets
/// are checked against) and which trace its implementation (handlers
/// suppressed, damage modifiers), not the battle; the requests interleaved
/// into the logs, which [`compare_requests`] checks.
const NOT_COMPARED: &[&str] = &["debug", "request"];

/// Brings a raw log to the compared form: every line, `|split|` blocks
/// included, except `NOT_COMPARED`; `|t:|` timestamps without their time
/// (core has no clock).
///
/// With `rng`, RNG trace lines are kept and brought to one form,
/// `|rng|<bound>|<result>`: pikapro's `random(n)` and Showdown's
/// `random(n)` / `random(from, to)` (as `to - from` and `result - from`).
pub fn normalize(lines: &[String], rng: bool) -> Vec<String> {
    lines
        .iter()
        .filter_map(|line| {
            let fields: Vec<&str> = line.split('|').collect();
            let cmd = fields.get(1).copied().unwrap_or("");
            if cmd == "rng" {
                return if rng { Some(normalize_rng(&fields)) } else { None };
            }
            if NOT_COMPARED.contains(&cmd) {
                return None;
            }
            if cmd == "t:" {
                return Some("|t:|".into());
            }
            Some(line.clone())
        })
        .collect()
}

fn normalize_rng(fields: &[&str]) -> String {
    // Ours: ["", "rng", bound, result]
    if fields.len() == 4 {
        return fields.join("|");
    }
    // Oracle: ["", "rng", "random", args, result]
    let args: Vec<u64> = fields.get(3).unwrap_or(&"").split(',').filter_map(|a| a.parse().ok()).collect();
    let result: u64 = fields.get(4).and_then(|r| r.parse().ok()).unwrap_or(0);
    match args[..] {
        [n] => format!("|rng|{n}|{result}"),
        [from, to] => format!("|rng|{}|{}", to - from, result - from),
        _ => format!("|rng|?|{result}"),
    }
}

/// The first point where two normalised logs disagree.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Divergence {
    pub index: usize,
    pub ours: Option<String>,
    pub theirs: Option<String>,
    /// Up to 8 agreeing lines before the divergence.
    pub context: Vec<String>,
}

impl std::fmt::Display for Divergence {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        for line in &self.context {
            writeln!(f, "      {line}")?;
        }
        writeln!(f, "  ours  {}", self.ours.as_deref().unwrap_or("<end of log>"))?;
        write!(f, "  sd    {}", self.theirs.as_deref().unwrap_or("<end of log>"))
    }
}

/// Compares two raw logs after [`normalize`]. With `rng`, RNG draws must
/// match too (requires a traced oracle run; pikapro's side always traces).
pub fn compare(ours: &[String], theirs: &[String], rng: bool) -> Option<Divergence> {
    first_divergence(&normalize(ours, rng), &normalize(theirs, rng))
}

/// The first line where two normalised logs differ.
pub fn first_divergence(a: &[String], b: &[String]) -> Option<Divergence> {
    let index = (0..a.len().max(b.len())).find(|&i| a.get(i) != b.get(i))?;
    Some(Divergence {
        index,
        ours: a.get(index).cloned(),
        theirs: b.get(index).cloned(),
        context: a[index.saturating_sub(8)..index].to_vec(),
    })
}

// ---------------------------------------------------------------------------
// Requests.

/// A request of a log (see [`requests`]).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SentRequest {
    /// `p1` or `p2`.
    pub side: String,
    /// The JSON.
    pub json: String,
    /// The last compared log line before it (`|turn|3`, ...): where it was
    /// sent, which [`compare_requests`] checks. Fixtures don't store it.
    pub after: String,
}

/// The requests interleaved into a log, in order.
pub fn requests(lines: &[String]) -> Vec<SentRequest> {
    let mut after = String::new();
    let mut out = Vec::new();
    for line in lines {
        if let Some(rest) = line.strip_prefix("|request|") {
            let (side, json) = rest.split_once('|').unwrap_or(("", rest));
            out.push(SentRequest { side: side.into(), json: json.into(), after: after.clone() });
        } else if let Some(l) = normalize(std::slice::from_ref(line), false).pop() {
            // The raw log's blank and `|split|` lines say nothing.
            if !l.is_empty() && !l.starts_with("|split|") {
                after = l;
            }
        }
    }
    out
}

/// The first request that differs between two logs.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RequestDivergence {
    /// Which request (0-based, both sides counted).
    pub index: usize,
    pub ours: Option<SentRequest>,
    pub theirs: Option<SentRequest>,
}

impl std::fmt::Display for RequestDivergence {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        let (Some(ours), Some(theirs)) = (&self.ours, &self.theirs) else {
            let (who, r) = match (&self.ours, &self.theirs) {
                (Some(r), None) => ("only ours", r),
                (None, Some(r)) => ("only Showdown's", r),
                _ => return write!(f, "request {}: none", self.index),
            };
            return write!(f, "request {} ({who}): {} after {}\n  {}", self.index, r.side, r.after, r.json);
        };
        if ours.side == theirs.side && ours.json == theirs.json {
            return write!(
                f,
                "request {} ({}) is sent after {} here, after {} in Showdown's log",
                self.index, ours.side, ours.after, theirs.after
            );
        }
        let at = ours.json.bytes().zip(theirs.json.bytes()).take_while(|(a, b)| a == b).count();
        let after = if theirs.after.is_empty() { &ours.after } else { &theirs.after };
        writeln!(
            f,
            "request {} ({} / {}, after {after}) differs at {}:",
            self.index,
            ours.side,
            theirs.side,
            json_path(&theirs.json, at)
        )?;
        writeln!(f, "  ours  {}", excerpt(&ours.json, at))?;
        write!(f, "  sd    {}", excerpt(&theirs.json, at))
    }
}

/// Compares the requests of two logs (see [`requests`]).
/// Each request must also be sent at the same point of the log (after the
/// same line).
pub fn compare_requests(ours: &[String], theirs: &[String]) -> Option<RequestDivergence> {
    compare_requests_by(&requests(ours), &requests(theirs), true)
}

/// Compares two lists of requests: side and JSON, not where each was
/// sent (fixtures don't store it).
pub fn compare_request_lists(ours: &[SentRequest], theirs: &[SentRequest]) -> Option<RequestDivergence> {
    compare_requests_by(ours, theirs, false)
}

fn compare_requests_by(ours: &[SentRequest], theirs: &[SentRequest], placed: bool) -> Option<RequestDivergence> {
    let same =
        |a: &SentRequest, b: &SentRequest| a.side == b.side && a.json == b.json && (!placed || a.after == b.after);
    let index = (0..ours.len().max(theirs.len())).find(|&i| match (ours.get(i), theirs.get(i)) {
        (Some(a), Some(b)) => !same(a, b),
        _ => true,
    })?;
    Some(RequestDivergence { index, ours: ours.get(index).cloned(), theirs: theirs.get(index).cloned() })
}

/// Up to 70 bytes of `s` on each side of byte `at`, with `⟨` marking it.
fn excerpt(s: &str, at: usize) -> String {
    let floor = |mut i: usize| {
        while !s.is_char_boundary(i) {
            i -= 1;
        }
        i
    };
    let (start, at, end) = (floor(at.saturating_sub(70)), floor(at.min(s.len())), floor((at + 70).min(s.len())));
    format!(
        "{}{}⟨{}{}",
        if start > 0 { "…" } else { "" },
        &s[start..at],
        &s[at..end],
        if end < s.len() { "…" } else { "" }
    )
}

/// The JSON path (`side.pokemon[2].condition`) of the value at byte `at`.
fn json_path(s: &str, at: usize) -> String {
    enum Frame {
        Object(String),
        Array(usize),
    }
    let bytes = s.as_bytes();
    let mut stack: Vec<Frame> = Vec::new();
    let mut key_next = false;
    let mut i = 0;
    while i < at.min(bytes.len()) {
        match bytes[i] {
            b'{' => {
                stack.push(Frame::Object(String::new()));
                key_next = true;
            }
            b'[' => stack.push(Frame::Array(0)),
            b'}' | b']' => {
                stack.pop();
            }
            b',' => match stack.last_mut() {
                Some(Frame::Array(n)) => *n += 1,
                Some(Frame::Object(_)) => key_next = true,
                None => {}
            },
            b'"' => {
                let mut j = i + 1;
                while j < bytes.len() && bytes[j] != b'"' {
                    j += if bytes[j] == b'\\' { 2 } else { 1 };
                }
                if key_next {
                    if let Some(Frame::Object(key)) = stack.last_mut() {
                        *key = s[i + 1..j.min(s.len())].to_string();
                    }
                    key_next = false;
                }
                i = j;
            }
            _ => {}
        }
        i += 1;
    }
    let mut path = String::new();
    for frame in &stack {
        match frame {
            Frame::Object(key) => {
                if !path.is_empty() {
                    path.push('.');
                }
                path.push_str(key);
            }
            Frame::Array(n) => {
                let _ = write!(path, "[{n}]");
            }
        }
    }
    if path.is_empty() { "the top".into() } else { path }
}
