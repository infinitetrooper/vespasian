//! Games our own bot played, compared with Showdown: every line and request
//! each player was sent, how every choice went, and who won on which turn.
//! A game is a line of text, as `sim/tools/games.mjs` reads it.

use std::io::{BufRead as _, BufReader, Write as _};
use std::process::{Child, ChildStdout, Command, Stdio};
use std::sync::atomic::{AtomicUsize, Ordering};

use pikapro::{Battle, BattleOptions, Format, SideId};
use pikapro_protocol::{Perspective, Players, Renderer, parse_seed, side_id, unpack_team};

use crate::panic_message;

/// Our trainer's own cap: a game that reaches turn 151 is a tie.
const TURN_CAP: u16 = 150;

/// What [`compare`] found.
#[derive(Debug, Default)]
pub struct Report {
    pub games: usize,
    /// Those with a winner or a tie at their end.
    pub finished: usize,
    /// Those stopped at the turn cap.
    pub capped: usize,
    pub choices: usize,
    /// The choices Showdown refused.
    pub refused: usize,
    /// The lines compared, requests included.
    pub lines: usize,
    /// The first difference of each game that has one.
    pub different: Vec<String>,
}

impl core::fmt::Display for Report {
    fn fmt(&self, f: &mut core::fmt::Formatter<'_>) -> core::fmt::Result {
        for d in self.different.iter().take(10) {
            writeln!(f, "{d}")?;
        }
        let Report { games, finished, capped, choices, refused, lines, different } = self;
        write!(
            f,
            "{games} games ({finished} finished, {capped} at the turn cap), {choices} choices ({refused} refused), \
             {lines} lines: {} games differ",
            different.len()
        )
    }
}

/// Plays each game here and on Showdown, on every core.
pub fn compare(games: &[String]) -> Report {
    let next = AtomicUsize::new(0);
    let threads = std::thread::available_parallelism().map_or(1, usize::from);
    std::thread::scope(|scope| {
        let work = || {
            let mut showdown = Showdown::start();
            let mut report = Report::default();
            loop {
                let at = next.fetch_add(1, Ordering::Relaxed);
                let Some(game) = games.get(at) else { return report };
                let theirs = showdown.play(game);
                let ours = std::panic::catch_unwind(|| play(game))
                    .unwrap_or_else(|e| vec![format!("the engine stopped: {}", panic_message(&*e))]);
                let end = theirs.last().map_or("", String::as_str);
                report.games += 1;
                report.finished += usize::from(end != "not over");
                report.capped += usize::from(end == format!("null {TURN_CAP}"));
                report.choices += game.split('\t').count() - 3;
                report.refused += theirs
                    .iter()
                    .filter(|l| l.contains(" [Unavailable choice]") || l.contains(" [Invalid choice]"))
                    .count();
                report.lines += theirs.len();
                if let Some(i) = (0..ours.len().max(theirs.len())).find(|&i| ours.get(i) != theirs.get(i)) {
                    let of = |l: &[String]| l.get(i).cloned().unwrap_or("<end>".into());
                    let (ours, theirs) = (of(&ours), of(&theirs));
                    report.different.push(format!("game {at} line {i}\n  ours     {ours}\n  showdown {theirs}"));
                }
            }
        };
        let all: Vec<_> = (0..threads).map(|_| scope.spawn(work)).collect();
        all.into_iter().map(|t| t.join().expect("a comparing thread")).fold(Report::default(), |mut a, b| {
            a.games += b.games;
            a.finished += b.finished;
            a.capped += b.capped;
            a.choices += b.choices;
            a.refused += b.refused;
            a.lines += b.lines;
            a.different.extend(b.different);
            a
        })
    })
}

/// The game on the engine, told as `sim/tools/games.mjs` tells it.
fn play(game: &str) -> Vec<String> {
    let format = Format::champions_vgc();
    let mut fields = game.split('\t');
    let mut field = || fields.next().expect("a seed and two teams");
    let seed = parse_seed(field()).expect("a sodium seed");
    let sheets = [field(), field()].map(|t| unpack_team(t, &format).expect("a team"));
    let teams = [sheets[0].team.clone(), sheets[1].team.clone()];
    let mut battle = Battle::new(format.clone(), teams, BattleOptions::new(seed)).expect("valid teams");
    let mut players = Players::new([sheets[0].nicknames(&format), sheets[1].nicknames(&format)]);
    let renderers = SideId::BOTH.map(|side| {
        let mut r = Renderer::new(&format, Perspective::Player(side))
            .with_sheets([&sheets[0], &sheets[1]], &format)
            .with_open_sheets([&sheets[0], &sheets[1]], &battle);
        (r.info.players[0].name, r.info.players[1].name) = ("P1".into(), "P2".into());
        r
    });

    let mut out = Vec::new();
    let mut tell = |battle: &mut Battle, players: &Players, choice: Option<String>| {
        let start = choice.is_none();
        out.extend(choice);
        for (side, r) in SideId::BOTH.into_iter().zip(&renderers) {
            let header = if start { r.header() } else { Vec::new() };
            let lines = header.into_iter().chain(r.log(battle.events())).filter(|l| !l.starts_with("|t:|"));
            out.extend(lines.map(|l| format!("{} {l}", side_id(side))));
        }
        battle.drain_events().for_each(drop);
        for (side, r) in SideId::BOTH.into_iter().zip(&renderers) {
            if !battle.is_over() {
                out.push(format!("{} request {}", side_id(side), players.request_json(battle, side, r)));
            }
        }
    };
    tell(&mut battle, &players, None);
    for text in fields {
        let (name, input) = text.split_once(' ').expect("a side and its choice");
        let side = if name == "p1" { SideId::P1 } else { SideId::P2 };
        let went = match players.choose(&mut battle, side, input) {
            Ok(_) => "accepted".to_string(),
            Err(e) => e.to_string(),
        };
        if !battle.is_over() && battle.turn() > TURN_CAP {
            battle.tie();
        }
        tell(&mut battle, &players, Some(format!("{name} {went}")));
    }
    out.push(match battle.result() {
        Some(r) => format!("{} {}", r.winner.map_or("null", side_id), r.turns.min(TURN_CAP)),
        None => "not over".into(),
    });
    out
}

/// A `sim/tools/games.mjs` that stays open.
struct Showdown {
    child: Child,
    answers: BufReader<ChildStdout>,
}

impl Showdown {
    fn start() -> Showdown {
        let tool = concat!(env!("CARGO_MANIFEST_DIR"), "/../tools/games.mjs");
        let mut child =
            Command::new("node").arg(tool).stdin(Stdio::piped()).stdout(Stdio::piped()).spawn().expect("node runs");
        let answers = BufReader::new(child.stdout.take().expect("piped"));
        Showdown { child, answers }
    }

    fn play(&mut self, game: &str) -> Vec<String> {
        writeln!(self.child.stdin.as_mut().expect("piped"), "{game}").expect("node reads");
        let mut line = || {
            let mut line = String::new();
            assert!(self.answers.read_line(&mut line).expect("node answers") > 0, "node stopped at {game}");
            line.truncate(line.trim_end_matches('\n').len());
            line
        };
        let count: usize = line().parse().expect("a count");
        (0..count).map(|_| line()).collect()
    }
}

impl Drop for Showdown {
    fn drop(&mut self) {
        drop(self.child.stdin.take());
        let _ = self.child.wait();
    }
}
