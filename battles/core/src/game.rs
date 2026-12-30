//! One battle and its two players: engine/src/game.js, and what engine/src/worker.js does with it in match mode. A decision with one
//! legal choice is answered here; every other one waits for the model.

use pikapro::request::RequestKind;
use pikapro::setup::Change;
use pikapro::{Battle, BattleOptions, Format, Progress, SideId};
use pikapro_protocol::{pack_team, parse_seed, unpack_team, BattleInfo, Perspective, Players, Renderer};
use serde_json::{json, Value};
use crate::record::{self, Kept, Numbers, Played};
use std::sync::Arc;
use vespasian_encoder::names::hides_names;
use vespasian_inputs::{request::Request, Player, Shared};

const FORMAT_ID: &str = "gen9championsvgc2026regmd";
/// A game still running after this many turns is a draw.
const TURN_CAP: u16 = 150;
/// A game with more choices than this is stuck.
const MAX_CHOICES: usize = 20_000;
/// One game in this many is played out although it is decided, so the model goes on seeing endings and its estimate of them is tested.
const PLAYED_OUT: u64 = 5;
/// A turn that both players give one of them this chance to win isn't kept to start another game from.
const LOST: f64 = 0.95;
/// The first turn that can be kept: the one before it is only the start of a game.
const KEEP_FROM: u16 = 2;
const SIDES: [SideId; 2] = [SideId::P1, SideId::P2];
const NAMES: [&str; 2] = ["p1", "p2"];

#[derive(Clone, Debug)]
pub struct Spec {
    /// told apart by this; the caller's own number
    pub id: u64,
    pub seed: u32,
    /// packed; not used with `from_turn_of`
    pub teams: [String; 2],
    /// the opponent's sheet is hidden, and what it hides is guessed
    pub closed: bool,
    /// a training game hides names in a quarter of the games
    pub training: bool,
    /// the order of the teams and of their moves is drawn from the seed
    pub shuffle: bool,
    /// its replay record comes with its end
    pub record: bool,
    /// whose choices are learned from: the game then keeps what a record needs, and its end comes with one for each of these sides
    /// (record.rs), and without the trace unless `record`
    pub learn: [bool; 2],
    /// the smoothing of those records' advantages
    pub lam: f64,
    /// and of their returns, what the win estimate is trained towards
    pub lam_value: f64,
    /// both players' win estimates agreeing by this much at the start of a turn end the game, with each side's own estimate as its
    /// result; 0 never. A game with a replay record and one in `PLAYED_OUT` are played to their end
    pub decided: f64,
    /// one of its turns, any with the same chance, is kept to start another game from (`End::saved`)
    pub keep_turn: bool,
    /// starts from the turn that this ended game kept, with its teams, sheets and what both players know, but luck of its own and, in half
    /// of the games, one change that both players see (`change`)
    pub from_turn_of: Option<u64>,
}

/// A decision that waits for the model.
#[derive(Clone, Debug)]
pub struct Ask {
    pub side: usize,
    /// 0 a turn, 1 a forced switch, 2 team preview
    pub kind: u8,
    /// counts what is asked of either player at the same moment as one
    pub round: u32,
    /// the number of this decision in its game, from 1
    pub q: u32,
    /// how many choices it has
    pub n: u32,
    /// which Pokémon has which of the 12 places
    pub places: Vec<String>,
    /// how long its block is
    pub len: usize,
}

/// One choice that was sent to the battle.
#[derive(Clone)]
struct Step {
    side: usize,
    round: u32,
    choice: String,
    outcome: &'static str,
    /// the decision and the answer, unless there was one choice only
    answered: Option<(u32, usize)>,
}

/// How a game ended.
pub struct End {
    /// engine/src/worker.js's end frame; a finished game that is learned from has `records`, [side, steps, bytes] for each of `records`,
    /// `tainted` when the model failed at one of its choices (it then has none), and `unwritable`, the reason, when one can't be made
    pub frame: Value,
    pub records: Vec<u8>,
    /// the turn it kept (`Spec::keep_turn`), as it was before either player chose
    pub saved: Option<Box<Game>>,
}

#[derive(Clone)]
pub struct Game {
    pub id: u64,
    pub hidden: bool,
    seed: u32,
    record: bool,
    learn: [bool; 2],
    lam: f64,
    lam_value: f64,
    /// `Spec::decided`, 0 when this game is played out
    decided: f64,
    /// each player's latest win estimate
    estimates: [f64; 2],
    /// the game was ended as decided, for this player
    ahead: Option<usize>,
    /// every decision so far, number q at q - 1, when the game is learned from
    kept: Vec<Kept>,
    teams: [String; 2],
    battle: Battle,
    shown: [Renderer; 2],
    choices: Players,
    players: [Player; 2],
    /// the player owes a choice
    owes: [bool; 2],
    /// the decision it waits for the model with
    waits: [Option<u32>; 2],
    /// what the battle has turned down of the choice it owes
    refused: [Vec<String>; 2],
    round: u32,
    q: u32,
    steps: Vec<Step>,
    /// turns that could be kept so far, when one is
    keep: Option<u64>,
    /// the turn being played could be kept, unless it turns out to be lost
    keepable: bool,
    /// both players giving the same one this much makes a turn lost: LOST, or less where games end earlier
    lost: f64,
    /// the turn being played, when it is the one to keep unless it turns out to be lost, and the one kept so far
    candidate: Option<Box<Game>>,
    saved: Option<Box<Game>>,
    /// choices made here since the pool last asked
    pub forced: u32,
    pub asks: Vec<Ask>,
    /// the blocks of `asks`, one after another
    pub blocks: Vec<u8>,
}

/// The end of a game, or None while it waits for the model.
pub type Outcome = Result<Option<End>, String>;

impl Game {
    pub fn new(shared: &Arc<Shared>, spec: Spec) -> Result<Game, String> {
        let mut teams = if spec.shuffle { crate::shuffle::teams(&spec.teams, spec.seed) } else { spec.teams };
        let format = Format::champions_vgc();
        let read = |i: usize| unpack_team(&teams[i], &format).map_err(|e| format!("the team of {}: {e}", NAMES[i]));
        let sheets = [read(0)?, read(1)?];
        if spec.shuffle {
            teams = [0, 1].map(|i| pack_team(&sheets[i], &format)); // (as Showdown packs what it has unpacked)
        }
        let seed = parse_seed(&seed_text(spec.seed)).ok_or("a seed that can't be read")?;
        let battle = Battle::new(format.clone(), sheets.clone().map(|s| s.team), BattleOptions::new(seed)).map_err(|e| e.to_string())?;
        let mut info = BattleInfo::for_format(&format);
        for (player, name) in info.players.iter_mut().zip(["P1", "P2"]) {
            player.name = name.into();
        }
        let both = [&sheets[0], &sheets[1]];
        let shown = SIDES.map(|side| Renderer::new(&format, Perspective::Player(side)).with_info(info.clone()).with_sheets(both, &format)
            .with_open_sheets(both, &battle));
        let hidden = hides_names(u64::from(spec.seed), if spec.training { "training" } else { "evaluation" })?;
        let player = |i: usize| Player::new(shared.clone(), i, &teams[i], spec.closed, hidden);
        let mut game = Game { id: spec.id, hidden, seed: spec.seed, record: spec.record, learn: spec.learn, lam: spec.lam, lam_value: spec.lam_value,
            decided: if spec.record || plays_out(spec.seed) { 0.0 } else { spec.decided }, estimates: [f64::NAN; 2], ahead: None,
            kept: Vec::new(), players: [player(0)?, player(1)?], teams, shown,
            choices: Players::new(sheets.each_ref().map(|s| s.nicknames(&format))), battle, owes: [false; 2], waits: [None; 2],
            refused: Default::default(), round: 0, q: 0, steps: Vec::new(), forced: 0, asks: Vec::new(), blocks: Vec::new(),
            keep: spec.keep_turn.then_some(0), keepable: false, lost: if spec.decided > 0.0 { LOST.min(spec.decided) } else { LOST }, candidate: None, saved: None };
        for i in 0..2 {
            for line in game.shown[i].header() {
                game.players[i].line(&line)?;
            }
        }
        game.moved_on()?;
        Ok(game)
    }

    /// A game that goes on from the turn `saved` stands at (`Spec::from_turn_of`).
    pub fn from_turn(saved: Game, spec: &Spec) -> Result<Game, String> {
        let seed = parse_seed(&seed_text(spec.seed)).ok_or("a seed that can't be read")?;
        let mut game = Game { id: spec.id, seed: spec.seed, record: false, learn: spec.learn, lam: spec.lam, lam_value: spec.lam_value,
            decided: if plays_out(spec.seed) { 0.0 } else { spec.decided }, battle: saved.battle.restart(seed, change(spec.seed)), ..saved };
        game.moved_on()?;
        for player in &mut game.players {
            player.turn_not_begun(); // (the change's lines came after the turn's own)
        }
        Ok(game)
    }

    /// At the start of a turn that could be kept: keeps it with a chance of 1 in as many as there were, so each has the same.
    fn keep_turn(&mut self) {
        let turns = self.battle.turn() >= KEEP_FROM && self.owes == [true; 2] && self.waits == [None; 2] && self.refused.iter().all(Vec::is_empty)
            && SIDES.iter().all(|s| matches!(self.battle.request_data(*s).kind, RequestKind::Move { .. }));
        let Some(so_far) = self.keep.as_mut().filter(|_| turns) else { return };
        self.keepable = true;
        let nth = *so_far + 1;
        if draw(self.seed, nth) % nth != 0 {
            return;
        }
        // (what is only for this game's own end stays here)
        let own = (std::mem::take(&mut self.kept), std::mem::take(&mut self.steps), std::mem::take(&mut self.saved), self.keep.take());
        self.candidate = None;
        let turn = Game { keepable: false, asks: Vec::new(), blocks: Vec::new(), q: 0, forced: 0, ..self.clone() };
        (self.kept, self.steps, self.saved, self.keep) = own;
        self.candidate = Some(Box::new(turn));
    }

    /// Who both players' estimates of this turn say wins, with at least this chance.
    fn agreed(&self, chance: f64) -> Option<usize> {
        (0..2).find(|w| self.estimates[*w] >= chance && self.estimates[1 - w] <= 1.0 - chance)
    }

    /// Every player who was asked this turn (one with a single choice isn't) gives the same one at least `lost`.
    /// Not known when neither was: such a turn can be kept.
    fn lost_turn(&self) -> bool {
        let says = |i: usize, w: usize| if i == w { self.estimates[i] >= self.lost } else { self.estimates[i] <= 1.0 - self.lost };
        self.estimates.iter().any(|e| !e.is_nan()) && (0..2).any(|w| (0..2).all(|i| self.estimates[i].is_nan() || says(i, w)))
    }

    /// The battle has gone on: both players read what they are shown of it, and new choices are owed.
    fn moved_on(&mut self) -> Result<(), String> {
        let events: Vec<_> = self.battle.drain_events().collect();
        for (i, side) in SIDES.into_iter().enumerate() {
            let sheet = format!("|showteam|{}|", NAMES[1 - i]);
            for line in self.shown[i].log(&events) {
                match line.strip_prefix(&sheet) {
                    Some(team) => self.players[i].line(&(sheet.clone() + &without_natures(team)))?,
                    None => self.players[i].line(&line)?,
                }
            }
            self.owes[i] = !self.battle.is_over() && self.battle.request_data(side).kind != RequestKind::Wait;
        }
        self.round += 1;
        if self.keepable && !self.lost_turn() {
            self.saved = self.candidate.take().or(self.saved.take());
            self.keep = self.keep.map(|n| n + 1);
        }
        (self.keepable, self.candidate) = (false, None);
        self.estimates = [f64::NAN; 2]; // (a player with a single choice is not asked, and an older estimate must not end the game)
        Ok(())
    }

    /// Plays on until both players wait for the model, or the game ends.
    pub fn play(&mut self) -> Outcome {
        'on: loop {
            if self.ahead.is_some() {
                return Ok(Some(self.finish("decided", self.ahead, self.battle.turn())));
            }
            if self.battle.is_over() {
                let result = self.battle.result().ok_or("a battle that is over without a result")?;
                let reason = if result.winner.is_some() { "win" } else { "tie" };
                return Ok(Some(self.finish(reason, result.winner.map(SideId::index), self.battle.turn())));
            }
            if self.battle.turn() > TURN_CAP {
                return Ok(Some(self.finish("turncap", None, TURN_CAP)));
            }
            if self.steps.len() > MAX_CHOICES {
                return Ok(Some(End { frame: self.end("hang", None, self.battle.turn()), records: Vec::new(), saved: None }));
            }
            if self.owes == [false; 2] {
                return Err("nobody owes a choice".into());
            }
            self.keep_turn();
            for i in 0..2 {
                if self.owes[i] && self.waits[i].is_none() && !self.ask(i)? {
                    self.choose(i, 0, None)?;
                    self.forced += 1;
                    continue 'on; // the battle may have moved on
                }
            }
            return Ok(None);
        }
    }

    /// Asks a player for the choice it owes; false when there is only one.
    fn ask(&mut self, i: usize) -> Result<bool, String> {
        let mut text = String::with_capacity(2048);
        self.shown[i].write_request(&self.choices.request(&self.battle, SIDES[i]), &mut text);
        let refused: Vec<&str> = self.refused[i].iter().map(String::as_str).collect();
        let request = Request::parse(&text)?;
        let kind = if request.team_preview { 2 } else { u8::from(request.force_switch.is_some()) };
        let n = self.players[i].ask(request, &refused)?.len();
        if n < 2 {
            return if n == 1 { Ok(false) } else { Err(format!("{} has no legal choice", NAMES[i])) };
        }
        let from = self.blocks.len();
        let places = self.players[i].rows(&mut self.blocks)?;
        self.q += 1;
        self.waits[i] = Some(self.q);
        if self.learn != [false; 2] {
            self.kept.push(Kept { side: i, round: self.round, n: n as u32, places: places.clone(), block: self.blocks[from..].to_vec(), numbers: None });
        }
        self.asks.push(Ask { side: i, kind, round: self.round, q: self.q, n: n as u32, places, len: self.blocks.len() - from });
        Ok(true)
    }

    /// Whose decision `q` is, if choice number `a` can be the answer to it.
    pub fn check(&self, q: u32, a: usize) -> Result<usize, String> {
        let i = (0..2).find(|i| self.waits[*i] == Some(q)).ok_or_else(|| format!("decision {q} waits for no answer"))?;
        let n = self.players[i].choices().len();
        if a < n { Ok(i) } else { Err(format!("answer {a} to a decision with {n} choices")) }
    }

    /// The model's answer to decision `q`: its choice number `a`, with its numbers when the game is learned from.
    pub fn answer(&mut self, q: u32, a: usize, numbers: Option<Numbers>) -> Result<(), String> {
        let i = self.check(q, a)?;
        if let Some(kept) = self.kept.get_mut(q as usize - 1) {
            kept.numbers = numbers;
        }
        self.waits[i] = None;
        self.estimates[i] = numbers.map_or(f64::NAN, |x| x.value);
        if self.decided > 0.0 && self.waits == [None; 2] && matches!(self.battle.request_data(SIDES[i]).kind, RequestKind::Move { .. }) {
            self.ahead = self.agreed(self.decided);
            if self.ahead.is_some() {
                return Ok(()); // (the choices of this turn are not made)
            }
        }
        self.choose(i, a, Some((q, a)))
    }

    fn choose(&mut self, i: usize, a: usize, answered: Option<(u32, usize)>) -> Result<(), String> {
        let choice = self.players[i].choices().choice(a);
        self.players[i].chose(a);
        let mut step = Step { side: i, round: self.round, choice, outcome: "accepted", answered };
        match self.choices.choose(&mut self.battle, SIDES[i], &step.choice) {
            Ok(progress) => {
                self.steps.push(step);
                self.owes[i] = false;
                self.refused[i].clear();
                if progress == Progress::Resolved {
                    self.moved_on()?;
                }
            }
            Err(why) => {
                step.outcome = if why.unavailable { "unavailable" } else { "invalid" };
                self.refused[i].push(step.choice.clone());
                self.steps.push(step);
            }
        }
        Ok(())
    }

    /// The end of a game with a result.
    fn finish(&mut self, reason: &str, winner: Option<usize>, turns: u16) -> End {
        let (mut frame, mut records) = (self.end(reason, winner, turns), Vec::new());
        if self.learn != [false; 2] {
            let mut list = Vec::new();
            if self.kept.iter().any(|k| k.numbers.is_some_and(|x| !x.finite())) {
                frame["tainted"] = json!(true);
            } else {
                // (a decided game's last turn was never played: its estimates are the result of what came before)
                let played: Vec<Played> = self.steps.iter().filter(|s| s.outcome == "accepted" && (self.ahead.is_none() || s.round < self.round))
                    .filter_map(|s| s.answered.map(|(q, choice)| Played { kept: q as usize - 1, choice })).collect();
                for i in (0..2).filter(|i| self.learn[*i]) {
                    let result = winner.map_or(0.5, |w| f64::from(u8::from(w == i)));
                    let (from, reward) = (records.len(), if self.ahead.is_some() { self.estimates[i] } else { result });
                    match record::write(&self.kept, &played, i, reward, [self.lam, self.lam_value], &mut records) {
                        Ok(0) => {}
                        Ok(steps) => list.push(json!([NAMES[i], steps, records.len() - from])),
                        Err(why) => frame["unwritable"] = json!(why),
                    }
                }
            }
            frame["records"] = json!(list);
        }
        if self.saved.is_some() {
            frame["saved"] = json!(true);
        }
        End { frame, records, saved: self.saved.take() }
    }

    /// Every choice that was sent to the battle.
    fn trace(&self) -> Vec<Value> {
        self.steps.iter().map(|s| {
            let mut e = json!({"s": NAMES[s.side], "rq": s.round, "choice": s.choice, "outcome": s.outcome, "forced": s.answered.is_none(),
                "q": s.answered.map(|a| a.0)});
            if let Some((_, a)) = s.answered {
                e["a"] = json!(a);
            }
            e
        }).collect()
    }

    /// What worker.js says of an ended game. A game without a result has reason 'crash' or 'hang'.
    pub fn end(&self, reason: &str, winner: Option<usize>, turns: u16) -> Value {
        let result = matches!(reason, "win" | "tie" | "turncap" | "decided")
            .then(|| json!({"winner": winner.map(|w| NAMES[w]), "draw": winner.is_none(), "turns": turns}));
        let id = self.id.to_string();
        let mut end = json!({"t": "end", "g": id, "reason": reason, "result": result, "decisions": self.steps.len()});
        if self.record || self.learn == [false; 2] {
            end["trace"] = json!(self.trace());
        }
        if self.record {
            let choices: Vec<Value> = self.steps.iter().map(|s| json!({"side": NAMES[s.side], "choice": s.choice, "outcome": s.outcome})).collect();
            let score = |i: usize| winner.map_or(0.5, |w| f64::from(u8::from(w == i)));
            let result = result.map(|_| json!({"winner": winner.map(|w| NAMES[w]), "draw": winner.is_none(), "reason": reason,
                "score": {"p1": score(0), "p2": score(1)}, "turns": turns}));
            end["record"] = json!({"gameId": id, "formatid": FORMAT_ID, "seed": seed_text(self.seed), "turnCap": TURN_CAP,
                "teams": {"p1": self.teams[0], "p2": self.teams[1]}, "choices": choices, "result": result});
        }
        end
    }
}

/// Whether the game with this seed is played out even when it is decided.
fn plays_out(seed: u32) -> bool {
    (u64::from(seed).wrapping_mul(0x9E37_79B9_7F4A_7C15) >> 32) % PLAYED_OUT == 0
}

/// A number that depends on a game's seed and `i` alone.
fn draw(seed: u32, i: u64) -> u64 {
    let mut x = (u64::from(seed) << 32 | i).wrapping_add(0x9E37_79B9_7F4A_7C15);
    x = (x ^ (x >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
    x = (x ^ (x >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
    x ^ (x >> 31)
}

/// What is changed of the turn that the game with this seed starts from: in half of the games nothing, else Trick Room comes up, a
/// Tailwind on either side, or everyone on the field has half its HP left.
fn change(seed: u32) -> Option<Change> {
    match draw(seed, 0) % 12 {
        0 | 1 => Some(Change::TrickRoom),
        2 => Some(Change::Tailwind(SideId::P1)),
        3 => Some(Change::Tailwind(SideId::P2)),
        4 | 5 => Some(Change::HalfHp),
        _ => None,
    }
}

/// A game's seed as Showdown takes it.
fn seed_text(seed: u32) -> String {
    format!("sodium,{seed:032x}")
}

/// The place of the nature in a packed set.
const NATURE: usize = 5;

/// An open sheet as the opponent is shown it.
fn without_natures(team: &str) -> String {
    team.split(']').map(|set| set.split('|').enumerate().map(|(i, x)| if i == NATURE { "" } else { x }).collect::<Vec<_>>().join("|"))
        .collect::<Vec<_>>().join("]")
}
