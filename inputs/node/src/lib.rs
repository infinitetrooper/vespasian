//! The napi-rs binding of V3's inputs builder. Loaded through engine/src/inputs, which checks the build hash and says what
//! each call takes. It holds a copy of the calculator of its own: `loadBuckets` and `loadFactData` give it the calculator's
//! data, as they do calc/node.

use napi::bindgen_prelude::*;
use napi_derive::napi;
use std::path::Path;
use std::sync::Arc;
use std::time::Instant;
use vespasian_calc::{facts, hidden, input};
use vespasian_inputs::{request::Request, Believed, FactsIn, OppKnown, Rules, Shared};

fn err(e: impl ToString) -> Error {
    Error::from_reason(e.to_string())
}

#[napi]
pub fn build_hash() -> String {
    env!("VESPASIAN_INPUTS_BUILD_HASH").to_string()
}

#[napi]
pub fn load_buckets(json: String) -> Result<u32> {
    hidden::load_table(&json).map(|n| n as u32).map_err(err)
}

#[napi]
pub fn load_fact_data(json: String, names: Vec<String>, offsets: Vec<u32>, weights: Float64Array) -> Result<()> {
    facts::load_data(&json, &names, &offsets, &weights).map_err(err)
}

#[napi]
pub struct Inputs {
    shared: Arc<Shared>,
}

#[napi]
impl Inputs {
    #[napi(constructor)]
    pub fn new(root: String) -> Result<Self> {
        Ok(Inputs { shared: Arc::new(Shared::load(Path::new(&root)).map_err(err)?) })
    }

    #[napi]
    pub fn seat(&self, side: u32, closed: bool, hide_names: bool) -> Seat {
        let rules = if closed { Rules::Closed } else { Rules::Open };
        Seat { seat: vespasian_inputs::Seat::new(self.shared.clone(), side as usize, rules, hide_names), request: Request::default(),
            places: Vec::new(), took: [0.0; 2] }
    }
}

/// The calculator's packed input (engine/src/calc/pack.js), the team size, and the opponent's rows ('' for none).
#[napi(object)]
pub struct PackedFacts {
    pub ints: Int32Array,
    pub strings: Vec<String>,
    pub team_size: i32,
    pub rows: Vec<String>,
}

/// Two moves seen one after the other (calc/node's `narrow_order`): slots = [hidden side, position, my side, position].
#[napi(object)]
pub struct Order {
    pub slots: Vec<u32>,
    pub hidden_index: u32,
    pub hidden_move: String,
    pub my_move: String,
    pub hidden_first: bool,
}

#[napi(object)]
pub struct Guess {
    pub id: String,
    pub p: f64,
}

#[napi(object)]
pub struct Known {
    pub species: String,
    pub item: Option<String>,
    pub ability: Option<String>,
    pub moves: Vec<String>,
    pub now_item: Option<String>,
    pub now_ability: Option<String>,
    pub guessed_item: Option<Guess>,
    pub guessed_ability: Option<Guess>,
    pub guessed_moves: Vec<Guess>,
}

#[napi(object)]
pub struct Beliefs {
    pub sheets: Vec<String>,
    pub opp: Vec<Known>,
}

#[napi]
pub struct Seat {
    seat: vespasian_inputs::Seat,
    request: Request,
    places: Vec<String>,
    took: [f64; 2],
}

#[napi]
impl Seat {
    #[napi]
    pub fn lines(&mut self, text: String) {
        self.seat.lines(&text);
    }

    /// How many choices there are.
    #[napi]
    pub fn legal(&mut self, request: String, refused: Vec<String>) -> Result<u32> {
        let start = Instant::now();
        self.request = Request::parse(&request).map_err(err)?;
        let refused: Vec<&str> = refused.iter().map(String::as_str).collect();
        let n = self.seat.legal(&self.request, &refused).map_err(err)?.len() as u32;
        self.took[0] += start.elapsed().as_nanos() as f64;
        Ok(n)
    }

    #[napi]
    pub fn choice(&self, i: u32) -> Option<String> {
        let legal = self.seat.choices();
        ((i as usize) < legal.len()).then(|| legal.choice(i as usize))
    }

    #[napi]
    pub fn encode(&mut self, facts: Option<PackedFacts>, beliefs: Option<Beliefs>) -> Result<Buffer> {
        let start = Instant::now();
        let typed = facts.as_ref().map(|f| f.typed()).transpose()?;
        let facts = typed.as_ref().zip(facts.as_ref())
            .map(|((input, rows), f)| FactsIn { input, extra: &f.strings, team_size: f.team_size, rows });
        let opp: Vec<OppKnown> = beliefs.iter().flat_map(|b| &b.opp).map(Known::view).collect();
        let sheets = beliefs.as_ref().map(|b| <[&str; 2]>::try_from(b.sheets.iter().map(String::as_str).collect::<Vec<_>>())
            .map_err(|_| err("beliefs start from two sheets"))).transpose()?;
        let believed = sheets.map(|sheets| Believed { sheets, opp: &opp });
        let mut out = Vec::with_capacity(24_576);
        self.places = self.seat.encode(&self.request, facts, believed.as_ref(), &mut out).map_err(err)?;
        self.took[0] += start.elapsed().as_nanos() as f64;
        Ok(out.into())
    }

    /// Which Pokémon has which of the 12 places of the rows written last.
    #[napi]
    pub fn places(&self) -> Vec<String> {
        self.places.clone()
    }

    /// `ints`, `strings`: the packed input; `request`, `seen`: engine/src/calc/pack.js packRequest and narrow.js observeHit.
    #[napi]
    pub fn hit(&mut self, ints: Int32Array, strings: Vec<String>, request: Int32Array, seen: Vec<i32>) -> Result<()> {
        let input = input::decode(&ints, &strings).map_err(err)?;
        let hit = vespasian_calc::decode_request(&request, &strings).map_err(err)?;
        self.seat.narrowing.hit(&input, &strings, &hit, hidden::decode_observation(&seen).map_err(err)?).map_err(err)
    }

    #[napi]
    pub fn order(&mut self, ints: Int32Array, strings: Vec<String>, seen: Order) -> Result<()> {
        let input = input::decode(&ints, &strings).map_err(err)?;
        let &[hs, hp, ms, mp] = seen.slots.as_slice() else { return Err(err("order: slots needs 4 numbers")) };
        let seen = hidden::SeenOrder { hidden_slot: (hs as usize, hp as usize), hidden_move: &seen.hidden_move,
            hidden_index: seen.hidden_index as usize, my_slot: (ms as usize, mp as usize), my_move: &seen.my_move, hidden_first: seen.hidden_first };
        self.seat.narrowing.order(&input, &strings, &seen).map_err(err)
    }

    #[napi]
    pub fn reset(&mut self, k: u32) -> Result<()> {
        self.seat.narrowing.reset(k as usize).map_err(err)
    }

    /// Nanoseconds spent in `legal` and `encode` since the last take, and how many of them in the calculator.
    #[napi]
    pub fn take(&mut self) -> Vec<f64> {
        self.took[1] = std::mem::take(&mut self.seat.facts_time).as_nanos() as f64;
        std::mem::take(&mut self.took).to_vec()
    }
}

impl PackedFacts {
    fn typed(&self) -> Result<(input::Input, Vec<Option<String>>)> {
        let rows = self.rows.iter().map(|r| (!r.is_empty()).then(|| r.clone())).collect();
        Ok((input::decode(&self.ints, &self.strings).map_err(err)?, rows))
    }
}

impl Known {
    fn view(&self) -> OppKnown<'_> {
        fn guess(g: &Option<Guess>) -> Option<(&str, f64)> {
            g.as_ref().map(|g| (g.id.as_str(), g.p))
        }
        OppKnown { species: &self.species, item: self.item.as_deref(), ability: self.ability.as_deref(),
            moves: self.moves.iter().map(String::as_str).collect(), now_item: self.now_item.as_deref(), now_ability: self.now_ability.as_deref(),
            guessed_item: guess(&self.guessed_item), guessed_ability: guess(&self.guessed_ability),
            guessed_moves: self.guessed_moves.iter().map(|g| (g.id.as_str(), g.p)).collect() }
    }
}
