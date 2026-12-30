//! V3's inputs builder: from what one player sees of a battle to the model's input rows, in one path of typed Rust. Nothing
//! is written as JSON on the way. The rows are the block today's encoder writes (encoder/core/src/wire.rs), byte for byte.
//!
//! What it asks of a battle engine is small, so any engine can stand behind it:
//!   the player's lines    `Seat::lines`: Showdown's battle text as that player is shown it
//!   the player's request  `request::Request`, filled in or read from Showdown's JSON
//!   the calculator's input  `vespasian_calc::input::Input` and its options (`FactsIn`), for the damage and speed facts
//! With closed sheets and beliefs, the caller also gives what it knows and guesses of the opponent's team (`Believed`).
//!
//! What the player sees of the opponent's damage and speed goes to `Seat::narrowing` (`hit`, `order`) as it is seen.
//!
//! `Shared::load` once per process, a `Seat` per player and game. At a decision: `lines`, `legal`, and, where there is more
//! than one choice, `encode`. docs/inputs.md says how it is checked.

mod direct;
pub mod encode;
pub mod history;
pub mod ids;
pub mod legal;
pub mod narrow;
pub mod observer;
pub mod request;
pub mod revealed;
pub mod rows;
pub mod text;
pub mod tracker;

use encode::Encoder;
use ids::{Dex, Ids};
use legal::Legal;
use narrow::Narrowing;
use observer::Observer;
use request::Request;
use std::path::Path;
use std::sync::Arc;
use std::time::{Duration, Instant};
use vespasian_calc::{facts, input::Input};

/// What every game of a process shares.
pub struct Shared {
    dex: Arc<Dex>,
    encoder: Encoder,
}

impl Shared {
    /// `root`: the repository, for the dictionary and the schema.
    pub fn load(root: &Path) -> Result<Shared, String> {
        let dex = Arc::new(Dex::load()?);
        let rows = rows::Rows::load(root, &dex)?;
        Ok(Shared { encoder: Encoder::new(rows, &mut Ids::new(dex.clone())), dex })
    }
}

/// The calculator's typed state of the position.
pub struct FactsIn<'a> {
    pub input: &'a Input,
    pub extra: &'a [String],
    /// how many Pokémon each player brings
    pub team_size: i32,
    /// per sheet entry of the opponent, its row of the bucket table (None: no usage statistics for it)
    pub rows: &'a [Option<String>],
}

/// What a closed-sheet player knows and guesses of the opponent's team, by sheet entry (the caller's belief tracker).
pub struct Believed<'a> {
    /// the |showteam| lines the reader starts from at team preview: the player's own sheet and what preview shows of the other
    pub sheets: [&'a str; 2],
    pub opp: &'a [OppKnown<'a>],
}

/// One Pokémon of the opponent. Names are ids; a None is not known.
#[derive(Default)]
pub struct OppKnown<'a> {
    pub species: &'a str,
    /// of its set, as far as shown
    pub item: Option<&'a str>,
    pub ability: Option<&'a str>,
    pub moves: Vec<&'a str>,
    /// what it holds and has now
    pub now_item: Option<&'a str>,
    pub now_ability: Option<&'a str>,
    /// guesses for what is not shown, with their chances
    pub guessed_item: Option<(&'a str, f64)>,
    pub guessed_ability: Option<(&'a str, f64)>,
    pub guessed_moves: Vec<(&'a str, f64)>,
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Rules {
    Open,
    Closed,
}

/// One player of one game.
pub struct Seat {
    shared: Arc<Shared>,
    ids: Ids,
    observer: Observer,
    hide_names: bool,
    /// lines not read yet (they are read at a decision)
    new: String,
    /// the sheets `Believed` starts from have been read
    sheets_read: bool,
    legal: Legal,
    /// what the player has worked out of the opponent's spreads
    pub narrowing: Narrowing,
    /// how long the calculator took, of all `encode` calls
    pub facts_time: Duration,
}

impl Seat {
    /// `side`: 0 for p1, 1 for p2.
    pub fn new(shared: Arc<Shared>, side: usize, rules: Rules, hide_names: bool) -> Seat {
        Seat { ids: Ids::new(shared.dex.clone()), observer: Observer::new(side, rules == Rules::Closed), shared, hide_names,
            new: String::new(), sheets_read: false, legal: Legal::Wait, narrowing: Narrowing::default(),
            facts_time: Duration::ZERO }
    }

    /// New lines of the battle as this player is shown them, each ending in a line break.
    pub fn lines(&mut self, text: &str) {
        self.new.push_str(text);
        if !text.is_empty() && !text.ends_with('\n') {
            self.new.push('\n');
        }
    }

    /// The legal choices of `request`, without the texts that were `refused`.
    pub fn legal(&mut self, request: &Request, refused: &[&str]) -> Result<&Legal, String> {
        self.legal = Legal::of(request, refused, &mut self.ids)?;
        Ok(&self.legal)
    }

    /// What `legal` gave last.
    pub fn choices(&self) -> &Legal {
        &self.legal
    }

    /// Writes the input rows of the decision `legal` was last asked about to `out`, and says which Pokémon has which of the 12
    /// places: 'own:<species>', 'opp:<species>', '' for none.
    pub fn encode(&mut self, request: &Request, facts: Option<FactsIn>, believed: Option<&Believed>, out: &mut Vec<u8>)
        -> Result<Vec<String>, String> {
        let start = Instant::now();
        let facts = facts.map(|f| {
            self.narrowing.begin(f.rows)?;
            let opts = facts::Opts { team_size: f.team_size, rows: f.rows.to_vec(), remaining: self.narrowing.left(), ko_only: false };
            facts::compute(f.input, f.extra, &opts)
        }).transpose()?;
        self.facts_time += start.elapsed();

        if let Some(b) = believed.filter(|_| self.sheets_read) {
            self.observer.show_sheet(b, false, &mut self.ids)?;
        }
        let new = std::mem::take(&mut self.new);
        for line in new.lines() {
            self.observer.line(line, &mut self.ids)?;
            if let Some(b) = believed.filter(|_| !self.sheets_read && line.starts_with("|teampreview")) {
                for sheet in b.sheets {
                    self.observer.line(sheet, &mut self.ids)?;
                }
                self.sheets_read = true;
            }
        }
        if let Some(b) = believed.filter(|_| self.sheets_read) {
            self.observer.show_sheet(b, true, &mut self.ids)?;
        }
        let obs = self.observer.observe(request, believed, &mut self.ids);
        self.shared.encoder.encode(&self.observer, &obs, &self.legal, facts.as_ref(), self.hide_names, &self.ids, out)?;
        let mut places = Vec::with_capacity(12);
        for (side, list) in [("own", &obs.own), ("opp", &obs.opp)] {
            places.extend((0..observer::TEAM).map(|i| list.get(i).map_or(String::new(), |m| format!("{side}:{}", self.ids.text(m.key)))));
        }
        Ok(places)
    }
}
