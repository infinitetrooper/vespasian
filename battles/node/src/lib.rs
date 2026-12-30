//! The napi-rs binding of look-ahead's simulated turns. Loaded through engine/src/lookahead/rust.js, which checks the build hash and
//! says what each call takes.

use napi::bindgen_prelude::*;
use napi_derive::napi;
use std::path::Path;
use std::sync::Arc;
use vespasian_battles::look;
use vespasian_inputs::{request::Request, Shared};

fn err(e: impl ToString) -> Error {
    Error::from_reason(e.to_string())
}

#[napi]
pub fn build_hash() -> String {
    env!("VESPASIAN_BATTLES_BUILD_HASH").to_string()
}

#[napi]
pub struct Engine {
    shared: Arc<Shared>,
}

#[napi]
impl Engine {
    #[napi(constructor)]
    pub fn new(root: String, buckets: String, sets: String) -> Result<Self> {
        Ok(Engine { shared: Arc::new(Shared::load(Path::new(&root), &buckets, &sets).map_err(err)?) })
    }

    #[napi]
    pub fn player(&self, side: u32, team: String, closed: bool, hide_names: bool) -> Result<Player> {
        let player = vespasian_inputs::Player::new(self.shared.clone(), side as usize, &team, closed, hide_names).map_err(err)?;
        Ok(Player { player, hide_names, places: Vec::new() })
    }

    #[napi]
    pub fn preview(&self, teams: Vec<String>, seed: String, me: &Player) -> Result<World> {
        let teams: [String; 2] = teams.try_into().map_err(|_| err("two teams"))?;
        let world = look::World::preview(&self.shared, &teams, &seed, &me.player, me.hide_names).map_err(err)?;
        Ok(World { world })
    }
}

/// A real player of a real game: what it has been shown and asked.
#[napi]
pub struct Player {
    player: vespasian_inputs::Player,
    hide_names: bool,
    places: Vec<String>,
}

#[napi]
impl Player {
    #[napi]
    pub fn lines(&mut self, lines: Vec<String>) -> Result<()> {
        lines.iter().try_for_each(|line| self.player.line(line)).map_err(err)
    }

    /// How many choices there are.
    #[napi]
    pub fn ask(&mut self, request: String, refused: Vec<String>) -> Result<u32> {
        let refused: Vec<&str> = refused.iter().map(String::as_str).collect();
        Ok(self.player.ask(Request::parse(&request).map_err(err)?, &refused).map_err(err)?.len() as u32)
    }

    #[napi]
    pub fn rows(&mut self) -> Result<Buffer> {
        let mut out = Vec::with_capacity(24_576);
        self.places = self.player.rows(&mut out).map_err(err)?;
        Ok(out.into())
    }

    #[napi]
    pub fn chose(&mut self, i: u32) {
        self.player.chose(i as usize);
    }

    /// The world of a turn's choices, as this player imagines it.
    #[napi]
    pub fn world(&self, text: String, seed: String) -> Result<World> {
        Ok(World { world: look::World::turn(&text, &seed, &self.player).map_err(err)? })
    }
}

#[napi(object)]
pub struct Position {
    pub choices: Vec<String>,
    pub places: Vec<String>,
    pub block: Buffer,
}

fn position(world: &mut look::World, side: u32) -> Result<Position> {
    let mut block = Vec::with_capacity(24_576);
    let p = world.position(side as usize, &mut block).map_err(err)?;
    Ok(Position { choices: p.choices, places: p.places, block: block.into() })
}

#[napi]
pub struct World {
    world: look::World,
}

#[napi]
impl World {
    #[napi]
    pub fn position(&mut self, side: u32) -> Result<Position> {
        position(&mut self.world, side)
    }

    #[napi]
    pub fn choices(&mut self, side: u32) -> Result<Vec<String>> {
        self.world.choices(side as usize).map_err(err)
    }

    /// `lines`: keep what both players are shown, for `Cell.lines`.
    #[napi]
    pub fn cell(&self, seed: u32, lines: bool) -> Cell {
        let mut cell = self.world.cell(seed);
        cell.lines = lines.then(Default::default);
        Cell { cell }
    }
}

#[napi]
pub struct Cell {
    cell: look::Cell,
}

#[napi]
impl Cell {
    /// null: both sides owe a move. Else the score of each side, or an empty list when a choice was refused.
    #[napi]
    pub fn play(&mut self, p1: String, p2: String) -> Result<Option<Vec<f64>>> {
        Ok(match self.cell.play([&p1, &p2]).map_err(err)? {
            look::Turn::Move => None,
            look::Turn::Ended(score) => Some(score.to_vec()),
            look::Turn::Refused => Some(Vec::new()),
        })
    }

    #[napi]
    pub fn position(&mut self, side: u32) -> Result<Position> {
        position(&mut self.cell.world, side)
    }

    /// The next number of the cell's own luck, from 0 to below 1.
    #[napi]
    pub fn draw(&mut self) -> f64 {
        self.cell.rng.float()
    }

    #[napi]
    pub fn lines(&self, side: u32) -> Vec<String> {
        self.cell.lines.as_ref().map(|l| l[side as usize].clone()).unwrap_or_default()
    }
}
