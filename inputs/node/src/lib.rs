//! The napi-rs binding of V3's inputs builder, for the comparisons with today's code (engine/src/harness/reader_identity.js and
//! inputs_identity.js). Loaded through engine/src/inputs, which checks the build hash and says what each call takes.

use napi::bindgen_prelude::*;
use napi_derive::napi;
use serde_json::{json, Value};
use std::path::Path;
use std::sync::Arc;
use std::time::Instant;
use vespasian_inputs::{request::Request, Shared};

fn err(e: impl ToString) -> Error {
    Error::from_reason(e.to_string())
}

#[napi]
pub fn build_hash() -> String {
    env!("VESPASIAN_INPUTS_BUILD_HASH").to_string()
}

#[napi]
pub struct Inputs {
    shared: Arc<Shared>,
}

#[napi]
impl Inputs {
    #[napi(constructor)]
    pub fn new(root: String, buckets: String, sets: String) -> Result<Self> {
        Ok(Inputs { shared: Arc::new(Shared::load(Path::new(&root), &buckets, &sets).map_err(err)?) })
    }

    #[napi]
    pub fn player(&self, side: u32, team: String, closed: bool, hide_names: bool) -> Result<Player> {
        let player = vespasian_inputs::Player::new(self.shared.clone(), side as usize, &team, closed, hide_names).map_err(err)?;
        Ok(Player { player, places: Vec::new(), took: 0.0 })
    }
}

#[napi]
pub struct Player {
    player: vespasian_inputs::Player,
    places: Vec<String>,
    took: f64,
}

#[napi]
impl Player {
    #[napi]
    pub fn lines(&mut self, lines: Vec<String>) -> Result<()> {
        let start = Instant::now();
        lines.iter().try_for_each(|line| self.player.line(line)).map_err(err)?;
        self.took += start.elapsed().as_nanos() as f64;
        Ok(())
    }

    /// How many choices there are.
    #[napi]
    pub fn ask(&mut self, request: String, refused: Vec<String>) -> Result<u32> {
        let start = Instant::now();
        let refused: Vec<&str> = refused.iter().map(String::as_str).collect();
        let n = self.player.ask(Request::parse(&request).map_err(err)?, &refused).map_err(err)?.len() as u32;
        self.took += start.elapsed().as_nanos() as f64;
        Ok(n)
    }

    #[napi]
    pub fn choice(&self, i: u32) -> Option<String> {
        let legal = self.player.choices();
        ((i as usize) < legal.len()).then(|| legal.choice(i as usize))
    }

    #[napi]
    pub fn rows(&mut self) -> Result<Buffer> {
        let start = Instant::now();
        let mut out = Vec::with_capacity(24_576);
        self.places = self.player.rows(&mut out).map_err(err)?;
        self.took += start.elapsed().as_nanos() as f64;
        Ok(out.into())
    }

    /// Which Pokémon has which of the 12 places of the rows written last.
    #[napi]
    pub fn places(&self) -> Vec<String> {
        self.places.clone()
    }

    #[napi]
    pub fn chose(&mut self, i: u32) {
        self.player.chose(i as usize);
    }

    /// The buckets left of each of the opponent's entries, as JSON.
    #[napi]
    pub fn left(&self) -> String {
        json!(self.player.left()).to_string()
    }

    #[napi]
    pub fn errors(&self) -> u32 {
        self.player.errors()
    }

    /// The calculator's input as it is now, as ProtocolState.input() gives it: null for what is hidden.
    #[napi]
    pub fn view(&mut self) -> String {
        let (view, extra) = self.player.view();
        let mut v = view.input.to_json(extra);
        let foe = if v["side"] == "p1" { "p2" } else { "p1" };
        for (m, h) in v["sides"][foe]["mons"].as_array_mut().into_iter().flatten().zip(&view.hidden) {
            for (name, hidden) in [("sheetItem", h.sheet_item), ("item", h.item), ("sheetAbility", h.sheet_ability), ("ability", h.ability),
                ("baseAbility", h.base_ability)] {
                if hidden {
                    m[name] = Value::Null;
                }
            }
            m["hidden"] = json!({"lostItem": h.lost_item, "metronome": h.metronome.as_ref().map(|x| x.to_json(extra))});
        }
        v.to_string()
    }

    /// Nanoseconds spent since the last take, and how many of them in the calculator.
    #[napi]
    pub fn take(&mut self) -> Vec<f64> {
        vec![std::mem::take(&mut self.took), std::mem::take(&mut self.player.facts_time).as_nanos() as f64]
    }
}
