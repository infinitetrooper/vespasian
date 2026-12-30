//! Many games at once, on several threads. What comes back does not depend on the number of threads: every game is played by one
//! thread at a time, and the results are put together in the order the games were named.
//!
//! The threads live as long as the pool, and a game stays with one of them, which plays another's only when it has none of its own
//! left. A game that moves around is slower: what one thread allocated another then frees, and the allocator makes them wait.

use crate::game::{Ask, End, Game, Spec};
use crate::record::Numbers;
use serde_json::json;
use std::collections::HashMap;
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::mpsc::{channel, Receiver, Sender};
use std::sync::{Arc, Mutex, PoisonError};
use std::thread::JoinHandle;
use vespasian_inputs::Shared;

/// The model's answer to a decision: choice number `choice`. A game that is learned from needs its numbers.
#[derive(Clone, Copy, Debug)]
pub struct Answer {
    pub game: u64,
    pub q: u32,
    pub choice: u32,
    pub numbers: Option<Numbers>,
}

/// One decision of a batch; its block is the next `ask.len` bytes of the batch's.
#[derive(Debug)]
pub struct Row {
    pub game: u64,
    pub hidden: bool,
    pub ask: Ask,
}

/// What came of one `step`.
#[derive(Default)]
pub struct Batch {
    pub rows: Vec<Row>,
    pub blocks: Vec<u8>,
    /// the games that ended
    pub ends: Vec<End>,
    /// choices that were the only one, made without the model
    pub forced: u64,
}

pub struct Pool {
    shared: Arc<Shared>,
    /// each game, and the thread it stays with
    games: HashMap<u64, (Box<Game>, usize)>,
    /// the turns that ended games kept, until a game starts from them
    saved: HashMap<u64, Box<Game>>,
    /// how many games were started
    started: usize,
    /// the threads besides the caller's own, which is number 0
    helpers: Vec<Helper>,
    finished: Receiver<()>,
}

struct Helper {
    tasks: Sender<Arc<Step>>,
    thread: JoinHandle<()>,
}

/// What the threads do together in one `step`.
struct Step {
    shared: Arc<Shared>,
    work: Vec<Mutex<Work>>,
    /// for each thread, its games' places in `work`, and how many of them were taken
    lists: Vec<(Vec<usize>, AtomicUsize)>,
}

impl Step {
    fn run(&self, thread: usize) {
        for k in 0..self.lists.len() {
            let (list, taken) = &self.lists[(thread + k) % self.lists.len()];
            while let Some(i) = list.get(taken.fetch_add(1, Ordering::Relaxed)) {
                let mut item = self.work[*i].lock().unwrap_or_else(PoisonError::into_inner);
                let todo = std::mem::replace(&mut *item, Work::Done { game: None, end: None, forced: 0 });
                *item = play(&self.shared, todo);
            }
        }
    }
}

/// One game's part of a step.
enum Work {
    New(Spec),
    /// from a turn that another game kept
    From(Box<Game>, Spec),
    On(Box<Game>, Vec<Answer>),
    Done { game: Option<Box<Game>>, end: Option<End>, forced: u32 },
}

impl Pool {
    /// `last`: what each of the pool's own threads does before it ends.
    pub fn new(shared: Arc<Shared>, threads: usize, last: fn()) -> Pool {
        let (done, finished) = channel();
        let helper = |number| {
            let (tasks, orders) = channel::<Arc<Step>>();
            let done = done.clone();
            let thread = std::thread::spawn(move || {
                for step in orders {
                    step.run(number);
                    drop(step); // (the caller takes it apart once every thread is done)
                    if done.send(()).is_err() {
                        break;
                    }
                }
                last();
            });
            Helper { tasks, thread }
        };
        Pool { shared, games: HashMap::new(), saved: HashMap::new(), started: 0, helpers: (1..threads).map(helper).collect(), finished }
    }

    /// How many games are being played.
    pub fn len(&self) -> usize {
        self.games.len()
    }

    pub fn is_empty(&self) -> bool {
        self.games.is_empty()
    }

    /// Gives the answers, starts the new games, and plays each of these games on until it waits for the model or ends. Answers may
    /// be to any of the decisions that wait. One that fits none of them is the caller's mistake, and nothing is played.
    pub fn step(&mut self, answers: &[Answer], new: Vec<Spec>) -> Result<Batch, String> {
        let mut at: HashMap<u64, usize> = HashMap::with_capacity(answers.len());
        let mut answered: Vec<(u64, Vec<Answer>)> = Vec::with_capacity(answers.len());
        for a in answers {
            let (game, _) = self.games.get(&a.game).ok_or_else(|| format!("an answer to game {}, which is not being played", a.game))?;
            let i = *at.entry(a.game).or_insert_with(|| {
                answered.push((a.game, Vec::with_capacity(2)));
                answered.len() - 1
            });
            if answered[i].1.iter().any(|b| b.q == a.q) {
                return Err(format!("two answers to decision {} of game {}", a.q, a.game));
            }
            game.check(a.q, a.choice as usize).map_err(|e| format!("game {}: {e}", a.game))?;
            answered[i].1.push(*a);
        }
        let mut ids: Vec<u64> = new.iter().map(|s| s.id).collect();
        ids.sort_unstable();
        if let Some(id) = ids.iter().find(|id| self.games.contains_key(id)).or(ids.windows(2).find(|w| w[0] == w[1]).map(|w| &w[0])) {
            return Err(format!("game {id} is being played already"));
        }
        let mut from: Vec<u64> = new.iter().filter_map(|s| s.from_turn_of).collect();
        from.sort_unstable();
        if let Some(id) = from.iter().find(|id| !self.saved.contains_key(id)).or(from.windows(2).find(|w| w[0] == w[1]).map(|w| &w[0])) {
            return Err(format!("game {id} kept no turn that a game can start from, or it is taken"));
        }
        if let Some(s) = new.iter().find(|s| s.from_turn_of.is_some() && (s.record || s.keep_turn)) {
            return Err(format!("game {} starts in the middle of another: it has no replay record, and keeps no turn", s.id));
        }

        let threads = self.helpers.len() + 1;
        let mut lists = vec![Vec::new(); threads];
        let mut work: Vec<Mutex<Work>> = Vec::with_capacity(answered.len() + new.len());
        let mut homes = Vec::with_capacity(answered.len() + new.len());
        for (id, list) in answered {
            let Some((game, home)) = self.games.remove(&id) else { continue };
            lists[home].push(work.len());
            homes.push(home);
            work.push(Mutex::new(Work::On(game, list)));
        }
        for spec in new {
            let home = self.started % threads;
            self.started += 1;
            lists[home].push(work.len());
            homes.push(home);
            let saved = spec.from_turn_of.and_then(|id| self.saved.remove(&id));
            work.push(Mutex::new(match saved {
                Some(turn) => Work::From(turn, spec),
                None => Work::New(spec),
            }));
        }
        let lists = lists.into_iter().map(|l| (l, AtomicUsize::new(0))).collect();
        let step = Arc::new(Step { shared: Arc::clone(&self.shared), work, lists });
        for helper in &self.helpers {
            helper.tasks.send(Arc::clone(&step)).map_err(|_| "a thread of the pool is gone")?;
        }
        step.run(0);
        for _ in &self.helpers {
            self.finished.recv().map_err(|_| "a thread of the pool is gone")?;
        }
        let work = Arc::into_inner(step).ok_or("a thread of the pool is still playing")?.work;

        let work: Vec<Work> = work.into_iter().map(|item| item.into_inner().unwrap_or_else(PoisonError::into_inner)).collect();
        let bytes = work.iter().map(|w| if let Work::Done { game: Some(game), .. } = w { game.blocks.len() } else { 0 }).sum();
        let mut batch = Batch { blocks: Vec::with_capacity(bytes), ..Batch::default() };
        for (item, home) in work.into_iter().zip(homes) {
            let Work::Done { game, end, forced } = item else { continue };
            batch.forced += u64::from(forced);
            if let Some(mut end) = end {
                self.saved.extend(end.saved.take().map(|turn| (turn.id, turn)));
                batch.ends.push(end);
            }
            if let Some(mut game) = game {
                batch.blocks.append(&mut game.blocks);
                let (id, hidden) = (game.id, game.hidden);
                batch.rows.extend(game.asks.drain(..).map(|ask| Row { game: id, hidden, ask }));
                self.games.insert(id, (game, home));
            }
        }
        Ok(batch)
    }
}

impl Drop for Pool {
    fn drop(&mut self) {
        for Helper { tasks, thread } in self.helpers.drain(..) {
            drop(tasks);
            let _ = thread.join();
        }
    }
}

/// Plays one game on. A game that fails, or whose battle panics (the engine does when it lacks a rule), ends as a crash.
fn play(shared: &Arc<Shared>, work: Work) -> Work {
    let (id, mut game) = match &work {
        Work::New(spec) | Work::From(_, spec) => (spec.id, None),
        Work::On(game, _) => (game.id, None),
        Work::Done { .. } => return work,
    };
    let played = catch_unwind(AssertUnwindSafe(|| -> Result<Option<End>, String> {
        let game: &mut Box<Game> = match work {
            Work::New(spec) => game.insert(Box::new(Game::new(shared, spec)?)),
            Work::From(turn, spec) => game.insert(Box::new(Game::from_turn(*turn, &spec)?)),
            Work::On(on, answers) => {
                let on = game.insert(on);
                for a in answers {
                    on.answer(a.q, a.choice as usize, a.numbers)?;
                }
                on
            }
            Work::Done { .. } => return Ok(None),
        };
        game.play()
    }));
    let forced = game.as_mut().map_or(0, |g| std::mem::take(&mut g.forced));
    let why = match played {
        Ok(Ok(None)) => return Work::Done { game, end: None, forced },
        Ok(Ok(end)) => return Work::Done { game: None, end, forced },
        Ok(Err(why)) => why,
        Err(panic) => format!("panicked: {}", panic.downcast_ref::<String>().map(String::as_str).or(panic.downcast_ref::<&str>().copied())
            .unwrap_or("?")),
    };
    let mut frame = match &game {
        Some(game) => game.end("crash", None, 0),
        None => json!({"t": "end", "g": id.to_string(), "reason": "crash", "result": null, "decisions": 0, "trace": []}),
    };
    frame["error"] = json!(why);
    Work::Done { game: None, end: Some(End { frame, records: Vec::new(), saved: None }), forced }
}
