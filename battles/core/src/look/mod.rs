//! Look-ahead's simulated turns (engine/src/lookahead/expand.js, step for step). A `World` is one battle a player imagines: the
//! hidden details are guesses, and nothing here has seen the real battle. A `Cell` is one course of it: both sides' choices are
//! entered, the turn is played, and each player that is followed reads what it would be shown.
//!
//!   world     a battle that stands at a turn's choices, from its text
//!   rng       engine/src/rng.js

pub mod rng;
pub mod world;

use crate::game::{renderers, tell, SIDES, TURN_CAP};
use pikapro::request::RequestKind;
use pikapro::{Battle, BattleEvent, BattleOptions, Format, Progress};
use pikapro_protocol::{parse_seed, unpack_team, Players, Renderer};
use rng::Rng;
use std::sync::Arc;
use vespasian_inputs::{legal::Legal, request::Request, Player, Shared};

/// Replacements in one turn: far above what a turn can need.
const MAX_FORCED: usize = 40;

#[derive(Clone)]
pub struct World {
    battle: Battle,
    shown: Arc<[Renderer; 2]>,
    choices: Players,
    /// the players that are followed: always the one that looks ahead
    seats: [Option<Player>; 2],
}

/// How a simulated turn ended.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Turn {
    /// both sides owe a choice for their next turn
    Move,
    /// the game is over, or past the turn cap: the score of each side
    Ended([f64; 2]),
    /// a choice was not accepted: the cell is of no use
    Refused,
}

impl World {
    /// A turn's choices: the battle of `text` (engine/src/lookahead/translate.js), as `me` would see it go on.
    pub fn turn(text: &str, seed: &str, me: &Player) -> Result<World, String> {
        let text: world::Text = serde_json::from_str(text).map_err(|e| format!("text:{e}"))?;
        let format = Format::champions_vgc();
        let (battle, sheets) = world::build(&text, seed, &format)?;
        let mut seats = [None, None];
        seats[me.side()] = Some(me.imagine());
        Ok(World { battle, shown: Arc::new(renderers(&format, sheets.each_ref())),
            choices: Players::new(sheets.each_ref().map(|s| s.nicknames(&format))), seats })
    }

    /// Team preview with open sheets, from both teams as `me` imagines them. The opponent is followed too.
    pub fn preview(shared: &Arc<Shared>, teams: &[String; 2], seed: &str, me: &Player, hide_names: bool) -> Result<World, String> {
        let format = Format::champions_vgc();
        let read = |i: usize| unpack_team(&teams[i], &format).map_err(|e| format!("team:{e}"));
        let sheets = [read(0)?, read(1)?];
        let options = BattleOptions::new(parse_seed(seed).ok_or("seed")?);
        let mut battle = Battle::new(format.clone(), sheets.each_ref().map(|s| s.team.clone()), options).map_err(|e| format!("team:{e}"))?;
        let both = sheets.each_ref();
        let shown = renderers(&format, both).map(|r| r.with_open_sheets(both, &battle));
        let (mine, opp) = (me.side(), 1 - me.side());
        let mut theirs = Player::new(shared.clone(), opp, &teams[opp], false, hide_names)?;
        for line in shown[opp].header() {
            theirs.line(&line)?;
        }
        let events: Vec<BattleEvent> = battle.drain_events().collect();
        tell(&mut theirs, &shown[opp], &events)?;
        let mut seats = [None, None];
        (seats[mine], seats[opp]) = (Some(me.imagine()), Some(theirs.imagine()));
        let mut world = World { battle, shown: Arc::new(shown), choices: Players::new(both.map(|s| s.nicknames(&format))), seats };
        world.position(opp, &mut Vec::new())?; // (it knows the stats of the Pokémon it leaves behind from this request)
        Ok(world)
    }

    /// One course of this world; `seed`: of the replacements drawn on the way.
    pub fn cell(&self, seed: u32) -> Cell {
        Cell { world: self.clone(), rng: Rng::new(seed), lines: None }
    }

    fn request(&self, side: usize) -> Result<Request, String> {
        let mut text = String::with_capacity(2048);
        self.shown[side].write_request(&self.choices.request(&self.battle, SIDES[side]), &mut text);
        Request::parse(&text)
    }

    /// The choices of `side`, as texts, and the model's rows for them.
    pub fn position(&mut self, side: usize, out: &mut Vec<u8>) -> Result<Position, String> {
        let request = self.request(side)?;
        let player = self.seats[side].as_mut().ok_or("nobody follows that side")?;
        let legal = player.ask(request, &[])?;
        let choices = (0..legal.len()).map(|i| legal.choice(i)).collect();
        Ok(Position { places: player.rows(out)?, choices })
    }

    /// The choices of `side`, as texts.
    pub fn choices(&mut self, side: usize) -> Result<Vec<String>, String> {
        let request = self.request(side)?;
        let legal = self.list(&request)?;
        Ok((0..legal.len()).map(|i| legal.choice(i)).collect())
    }

    fn list(&mut self, request: &Request) -> Result<Legal, String> {
        self.seats.iter_mut().flatten().next().ok_or("nobody looks ahead")?.list(request)
    }
}

pub struct Position {
    pub choices: Vec<String>,
    /// which Pokémon has which of the 12 places
    pub places: Vec<String>,
}

pub struct Cell {
    pub world: World,
    pub rng: Rng,
    /// for the comparison with Showdown: p1's and p2's lines of every turn so far
    pub lines: Option<[Vec<String>; 2]>,
}

impl Cell {
    /// Enters both choices and plays on until both sides owe a move again. A replacement on the way is drawn among the legal ones.
    pub fn play(&mut self, choices: [&str; 2]) -> Result<Turn, String> {
        let World { battle, choices: players, .. } = &mut self.world;
        let mut resolved = false;
        for (side, choice) in SIDES.into_iter().zip(choices) {
            match players.choose(battle, side, choice) {
                Ok(progress) => resolved = progress == Progress::Resolved,
                Err(_) => return Ok(Turn::Refused),
            }
        }
        for _ in 0..=MAX_FORCED {
            if !resolved {
                return Ok(Turn::Refused);
            }
            let owes = SIDES.map(|s| matches!(self.world.battle.request_data(s).kind, RequestKind::ForceSwitch { .. }));
            if self.world.battle.is_over() || owes == [false; 2] {
                return self.told();
            }
            for side in (0..2).filter(|s| owes[*s]) {
                match self.replace(side)? {
                    Some(progress) => resolved = progress == Progress::Resolved,
                    None => return Ok(Turn::Refused),
                }
            }
        }
        Ok(Turn::Refused)
    }

    /// A replacement by a draw among the legal ones.
    fn replace(&mut self, side: usize) -> Result<Option<Progress>, String> {
        let request = self.world.request(side)?;
        let legal = self.world.list(&request)?;
        let mut left: Vec<usize> = (0..legal.len()).collect();
        while !left.is_empty() {
            let choice = legal.choice(left.remove(self.rng.below(left.len())));
            if let Ok(progress) = self.world.choices.choose(&mut self.world.battle, SIDES[side], &choice) {
                return Ok(Some(progress));
            }
        }
        Ok(None)
    }

    /// The turn is over: the players that are followed read it.
    fn told(&mut self) -> Result<Turn, String> {
        let World { battle, shown, seats, .. } = &mut self.world;
        let events: Vec<BattleEvent> = battle.drain_events().collect();
        if let Some(lines) = &mut self.lines {
            for (list, shown) in lines.iter_mut().zip(shown.iter()) {
                list.extend(shown.log(&events));
            }
        }
        if battle.is_over() {
            let winner = battle.result().and_then(|r| r.winner);
            return Ok(Turn::Ended(SIDES.map(|s| winner.map_or(0.5, |w| f64::from(u8::from(w == s))))));
        }
        if battle.turn() > TURN_CAP {
            return Ok(Turn::Ended([0.5; 2]));
        }
        for (i, player) in seats.iter_mut().enumerate() {
            if let Some(player) = player {
                tell(player, &shown[i], &events)?;
            }
        }
        Ok(Turn::Move)
    }
}
