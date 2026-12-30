//! One player of one game.

use crate::belief::{Belief, Odds};
use crate::encode::Encoder;
use crate::ids::{Dex, Ids, Sym};
use crate::legal::{Legal, Slot};
use crate::narrow::{Narrowing, Rows};
use crate::observer::{self, Observer};
use crate::reader::out::View;
use crate::reader::seen::Seen;
use crate::reader::Reader;
use crate::request::Request;
use crate::text::Parts;
use crate::{rows, Believed, OppKnown};
use std::borrow::Cow;
use std::path::Path;
use std::sync::Arc;
use std::time::{Duration, Instant};
use vespasian_calc::{facts, input::Input};

/// VGC: each player brings four.
const TEAM_SIZE: i32 = 4;

/// What every game of a process shares.
pub struct Shared {
    dex: Arc<Dex>,
    encoder: Encoder,
    rows: Rows,
    odds: Odds,
}

impl Shared {
    /// `root`: the repository, for the dictionary and the schema. `buckets`, `sets`: the team pack's bucket table and set odds,
    /// as JSON.
    pub fn load(root: &Path, buckets: &str, sets: &str) -> Result<Shared, String> {
        let dex = Arc::new(Dex::load()?);
        let encoder = Encoder::new(rows::Rows::load(root, &dex)?, &mut Ids::new(dex.clone()));
        Ok(Shared { encoder, rows: Rows::load(buckets, &dex)?, odds: Odds::load(sets, &dex)?, dex })
    }
}

/// What the player has worked out and believes of the opponent's team.
#[derive(Clone)]
pub struct Knowledge {
    shared: Arc<Shared>,
    pub narrowing: Narrowing,
    /// by sheet entry (none with open sheets)
    beliefs: Vec<Belief>,
    /// the species they are about
    species: Vec<Sym>,
    /// the reader's version they are made of
    read_at: Option<u32>,
    /// the lines are imagined ones: they teach nothing of the hidden spreads
    imagined: bool,
}

impl Knowledge {
    pub(crate) fn begin(&mut self, r: &Reader) -> Result<(), String> {
        self.narrowing.begin(&self.shared.rows, r.sheet())
    }

    /// The beliefs as the reader stands. What was worked out of an entry goes when its believed species, item or ability changes.
    pub(crate) fn beliefs(&mut self, r: &Reader) -> &[Belief] {
        if r.closed && self.read_at != Some(r.shown_version()) {
            self.read_at = Some(r.shown_version());
            let species: Vec<Sym> = r.sheet().collect();
            let shown: Vec<_> = (0..species.len()).map(|k| r.shown(k)).collect();
            let new = self.shared.odds.team(&self.shared.dex, &shown);
            let old = std::mem::replace(&mut self.beliefs, new);
            let was = std::mem::replace(&mut self.species, species);
            for (k, (old, new)) in old.iter().zip(&self.beliefs).enumerate() {
                if !self.imagined && (old.item, old.ability, was[k]) != (new.item, new.ability, self.species[k]) {
                    // (its row was there before)
                    let _ = self.narrowing.reset(k, &self.shared.rows, self.species[k]);
                }
            }
        }
        &self.beliefs
    }

    /// The input of `view` as it is believed now.
    pub(crate) fn believed<'a>(&mut self, r: &mut Reader, view: &'a View) -> Cow<'a, Input> {
        if !r.closed {
            return Cow::Borrowed(&view.input);
        }
        self.beliefs(r);
        Cow::Owned(r.believed(view, &self.beliefs))
    }
}

#[derive(Clone)]
pub struct Player {
    shared: Arc<Shared>,
    reader: Reader,
    seen: Seen,
    knowledge: Knowledge,
    observer: Observer,
    hide_names: bool,
    team: String,
    /// lines the observer has not read yet (it reads them at a decision)
    new: String,
    /// closed sheets: the observer has the sheets it starts from
    sheets_read: bool,
    request: Request,
    legal: Legal,
    /// how long the calculator took, of all `rows` calls
    pub facts_time: Duration,
}

impl Player {
    /// `side`: 0 for p1, 1 for p2. `team`: the player's own team, packed. With `closed` sheets the hidden details of the
    /// opponent's team are guessed.
    pub fn new(shared: Arc<Shared>, side: usize, team: &str, closed: bool, hide_names: bool) -> Result<Player, String> {
        let knowledge = Knowledge { shared: shared.clone(), narrowing: Narrowing::default(), beliefs: Vec::new(), species: Vec::new(), read_at: None, imagined: false };
        Ok(Player { reader: Reader::new(shared.dex.clone(), side, team, closed)?, seen: Seen::default(), knowledge,
            observer: Observer::new(side, closed), hide_names, team: team.to_string(), new: String::new(), sheets_read: false,
            request: Request::default(), legal: Legal::Wait, facts_time: Duration::ZERO, shared })
    }

    /// 0 for p1, 1 for p2.
    pub fn side(&self) -> usize {
        self.reader.me
    }

    /// The legal choices of any request, this player's or the other's.
    pub fn list(&mut self, request: &Request) -> Result<Legal, String> {
        Legal::of(request, &[], &mut self.reader.ids)
    }

    /// This player as it stands, to be shown an imagined course of the battle (look-ahead). What is left of the hidden spreads stays as
    /// it is, whatever the lines show.
    pub fn imagine(&self) -> Player {
        let mut player = self.clone();
        player.knowledge.imagined = true;
        player
    }

    /// One new line of the battle, as this player is shown it.
    pub fn line(&mut self, line: &str) -> Result<(), String> {
        if !line.starts_with('|') || (self.reader.closed && line.starts_with("|showteam|")) {
            return Ok(());
        }
        let p = Parts::of(line);
        let (r, k) = (&mut self.reader, &mut self.knowledge);
        let start = r.before(&p);
        if !k.imagined {
            if let Some(start) = start {
                self.seen.before(start, &p, r, k);
            }
            self.seen.line(line, &p, r, k);
        }
        r.line(line, &p)?;
        self.new.push_str(line);
        self.new.push('\n');
        Ok(())
    }

    /// The player is asked for a decision: its legal choices, without the texts that were `refused`.
    pub fn ask(&mut self, request: Request, refused: &[&str]) -> Result<&Legal, String> {
        if !self.knowledge.imagined {
            self.seen.finish(&mut self.reader, &mut self.knowledge); // a request comes after the action that asked for it
        }
        self.reader.request(&request);
        self.legal = Legal::of(&request, refused, &mut self.reader.ids)?;
        self.request = request;
        Ok(&self.legal)
    }

    /// What `ask` gave last, and what it was asked about.
    pub fn choices(&self) -> &Legal {
        &self.legal
    }
    pub fn request(&self) -> &Request {
        &self.request
    }

    /// Writes the input rows of the decision `ask` was last given to `out`, and says which Pokémon has which of the 12 places:
    /// 'own:<species>', 'opp:<species>', '' for none.
    pub fn rows(&mut self, out: &mut Vec<u8>) -> Result<Vec<String>, String> {
        let (r, k) = (&mut self.reader, &mut self.knowledge);
        let start = Instant::now();
        let view = r.view();
        let input = k.believed(r, &view);
        k.begin(r)?;
        let opts = facts::Opts { team_size: TEAM_SIZE, rows: k.narrowing.rows(), remaining: k.narrowing.left(), ko_only: false };
        let facts = facts::compute(&input, &r.extra, &opts)?;
        self.facts_time += start.elapsed();

        let believed = r.closed.then(|| Believed { sheets: r.preview_sheets(&self.team), opp: k.beliefs.iter().enumerate().map(|(i, b)| {
            let (now_item, now_ability) = r.now(i);
            OppKnown { shown: r.shown(i), now_item, now_ability, guess: b.clone() }
        }).collect() });
        if let Some(b) = believed.as_ref().filter(|_| self.sheets_read) {
            self.observer.show_sheet(b, false, &r.ids)?;
        }
        for line in std::mem::take(&mut self.new).lines() {
            self.observer.line(line, &mut r.ids)?;
            if let Some(b) = believed.as_ref().filter(|_| !self.sheets_read && line.starts_with("|teampreview")) {
                for sheet in &b.sheets {
                    self.observer.line(sheet, &mut r.ids)?;
                }
                self.sheets_read = true;
            }
        }
        if let Some(b) = believed.as_ref().filter(|_| self.sheets_read) {
            self.observer.show_sheet(b, true, &r.ids)?;
        }
        let obs = self.observer.observe(&self.request, believed.as_ref(), &mut r.ids);
        self.shared.encoder.encode(&self.observer, &obs, &self.legal, Some(&facts), self.hide_names, &r.ids, out)?;
        let mut places = Vec::with_capacity(2 * observer::TEAM);
        for (side, list) in [("own", &obs.own), ("opp", &obs.opp)] {
            places.extend((0..observer::TEAM).map(|i| list.get(i).map_or(String::new(), |m| format!("{side}:{}", r.ids.text(m.key)))));
        }
        Ok(places)
    }

    /// The player makes the `i`-th of its legal choices (told before the battle is, and if the battle then turns it down too): which
    /// of its Pokémon come in (an Illusion user is shown as another), and its queued moves.
    pub fn chose(&mut self, i: usize) {
        let (me, foe) = (self.reader.me, self.reader.foe);
        match &self.legal {
            Legal::Wait => {}
            Legal::Preview(orders) => {
                if let Some(order) = orders.get(i) {
                    for (pos, to) in order.iter().take(2).enumerate() {
                        self.reader.sends(pos, *to as usize, &self.request);
                    }
                }
            }
            Legal::Turn { slots, joint } => {
                let Some(pair) = joint.get(i) else { return };
                let asked = self.request.active.as_ref().map(Vec::len).or(self.request.force_switch.as_ref().map(Vec::len)).unwrap_or(0);
                for pos in 0..asked.min(2) {
                    match slots[pos][pair[pos] as usize] {
                        Slot::Pass => {}
                        Slot::Switch(to) => self.reader.sends(pos, to, &self.request),
                        Slot::Move { id, target, .. } => {
                            let at = match target {
                                0 => None,
                                t if t < 0 => Some((me, (-t - 1) as usize)),
                                t => Some((foe, (t - 1) as usize)),
                            };
                            self.reader.chose(pos, id, at);
                            self.seen.chose(pos, id);
                        }
                    }
                }
            }
        }
    }

    /// The buckets left of each of the opponent's entries.
    pub fn left(&self) -> Vec<Option<Vec<usize>>> {
        self.knowledge.narrowing.left()
    }

    /// The observations of hits and orders that could not be made.
    pub fn errors(&self) -> u32 {
        self.seen.errors
    }

    /// The calculator's input as it is now, before any guess (for the comparison with engine/src/bot/protocol_state.js).
    pub fn view(&mut self) -> (View, &[String]) {
        let view = self.reader.view();
        (view, &self.reader.extra)
    }
}
