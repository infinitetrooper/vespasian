//! Which hits and move orders the player saw, for the narrowing of the opponent's spreads: engine/src/bot/protocol_narrowing.js,
//! rule for rule (its header has the rules).
//! - a hit: a move's first HP line for a target, between one of the player's Pokémon and one of the opponent's;
//! - an order: two moves of equal priority, one of each player, committed as the turn ends unless its lines showed something that
//!   changes who moves when.
//!
//! An observation is made with what is believed when it is made. None is made of a transformed Pokémon, nor, with beliefs, of one
//! whose stats a move has changed. One that can't be made is counted and left out; it never stops the game.

use super::mon::Place;
use super::{Reader, Start};
use crate::ids::{group, Sym, Types};
use crate::player::Knowledge;
use crate::text::{after_move, ident, number, Parts};
use std::sync::Arc;
use vespasian_calc::input::{Input, Mon};
use vespasian_calc::{hidden, Request};

/// The start of a move action, for the observations made of it.
struct Begun {
    start: Start,
    active: Vec<Place>,
    /// the slots of the Pokémon whose stats a move had changed
    moved: Vec<Place>,
}

/// One line of the action, as far as it matters here.
#[derive(Clone)]
enum Fact {
    Hp { at: Place, damage: bool, hp: String, from: bool },
    Crit(Place),
    Substitute(Place),
    Move { at: Place, mv: Sym, from: bool },
}

#[derive(Clone)]
struct Pending {
    begun: Arc<Begun>,
    facts: Vec<Fact>,
    mv: Option<Sym>,
}

/// What a Pokémon's priority depends on besides its move, at one moment. None: hidden.
#[derive(Clone, Copy)]
struct Context {
    k: usize,
    ability: Option<Sym>,
    item: Option<Sym>,
    suppressed: bool,
    no_item: bool,
    hp_full: bool,
    types: Types,
    /// held to the ground, and held off it
    down: bool,
    up: bool,
    terrain: Sym,
}

/// The first of two Pokémon has moved, and the other one is yet to.
#[derive(Clone)]
struct Order {
    /// the second one's slot when the first moved, and now
    second: Place,
    second_now: Place,
    context: Context,
    tenths: i32,
    /// the move it had queued, where the player knows
    queued: Option<Sym>,
    encored: bool,
    first: Arc<Begun>,
    first_move: Option<Sym>,
    first_context: Context,
    first_tenths: i32,
    /// the first one is the opponent's
    hidden_first: bool,
    /// None: not settled; Some(None): it can't be used; or the second one's move
    seen: Option<Option<Sym>>,
}

/// One value for each of the four slots.
type Slots<T> = [[T; 2]; 2];

#[derive(Clone, Default)]
pub struct Seen {
    pending: Option<Pending>,
    orders: Vec<Order>,
    /// a move action has started this turn
    moving: bool,
    /// something that changes the order of moves was shown since
    excluded: bool,
    /// tenths of priority shown this turn (Quick Claw, Custap Berry, Quick Draw)
    tenths: Slots<i32>,
    /// the player's own queued moves
    own: [Option<Sym>; 2],
    /// the observations that could not be made
    pub errors: u32,
}

fn slot(s: &str) -> Option<Place> {
    let id = ident(s)?;
    Some((id.side, id.pos?))
}

fn mon(input: &Input, (s, x): Place) -> Option<&Mon> {
    let sd = if s == 0 { &input.sides.p1 } else { &input.sides.p2 };
    sd.mons.get((*sd.active.get(x)?)? as usize)
}

fn has_from(p: &Parts) -> bool {
    p.from(4).iter().any(|x| x.starts_with("[from]"))
}

/// '37/155 par' -> 37
fn exact(hp: &str) -> Option<i64> {
    if hp == "0" || hp.starts_with("0 ") {
        return Some(0);
    }
    let (now, max) = hp.split_once('/')?;
    if !max.starts_with(|c: char| c.is_ascii_digit()) { None } else { now.parse().ok() }
}

/// '54/100y' -> (54, 1)
fn shown(hp: &str) -> Option<(i64, u8)> {
    if hp == "0" || hp.starts_with("0 ") {
        return Some((0, 0));
    }
    let (now, rest) = hp.split_once("/100")?;
    let mark = match rest.as_bytes().first() {
        Some(b'y') => 1,
        Some(b'r') => 2,
        Some(b'g') => 3,
        _ => 0,
    };
    Some((now.parse().ok()?, mark))
}

impl Reader {
    fn context(&self, (s, x): Place) -> Option<Context> {
        let sd = &self.sides[s];
        let k = sd.active[x]?;
        let m = &self.pool[sd.mon(k)?];
        let known = &self.ids.dex.known;
        let (item, ability) = if self.closed && !sd.own { self.now(k) } else { (Some(m.item), Some(m.ability)) };
        let types = if m.vols.has(known.roost) { Types::of(m.types.list().iter().copied().filter(|t| *t != known.flying)) } else { m.types };
        Some(Context { k, ability, item, suppressed: m.vols.has(known.gastroacid),
            no_item: m.vols.has(known.embargo) || self.field.has(known.magicroom),
            hp_full: if sd.own { m.hp == m.maxhp && m.hp > 0 } else { m.pct == 100 }, types,
            down: self.field.has(known.gravity) || m.vols.has(known.ingrain) || m.vols.has(known.smackdown),
            up: m.vols.has(known.magnetrise) || m.vols.has(known.telekinesis), terrain: self.field.terrain })
    }

    /// A move's priority in tenths, as Showdown's queue has it: the move's own, what the Pokémon adds, and `tenths`. None: no such
    /// move.
    fn priority(&self, c: &Context, mv: Sym, tenths: i32) -> Option<i32> {
        let m = self.ids.dex.mov(mv)?;
        let known = &self.ids.dex.known;
        let has = c.ability.unwrap_or(Sym::NONE);
        let ability = if c.suppressed { Sym::NONE } else { has };
        let item = if has == known.klutz || c.no_item { Sym::NONE } else { c.item.unwrap_or(Sym::NONE) };
        let grounded = c.down || item == known.ironball
            || !(c.types.list().contains(&known.flying) || ability == known.levitate || item == known.airballoon || c.up);
        let mut p = m.priority;
        if (ability == known.galewings && m.kind == known.flying && c.hp_full) || (ability == known.prankster && m.status) {
            p += 1;
        }
        if ability == known.triage && m.heals {
            p += 3;
        }
        if m.id == known.grassyglide && c.terrain == known.grassyterrain && grounded {
            p += 1;
        }
        let slow = [ability == known.myceliummight && m.status, ability == known.stall, item == known.laggingtail || item == known.fullincense];
        Some(10 * p + tenths - slow.into_iter().filter(|x| *x).count() as i32)
    }
}

impl Seen {
    /// The player's own queued move.
    pub fn chose(&mut self, pos: usize, mv: Sym) {
        self.own[pos] = Some(mv);
    }

    fn guard(&mut self, r: Result<(), String>) {
        self.errors += r.is_err() as u32;
    }

    /// A move action has started; `p` is its first line, which the reader has not read yet.
    pub fn before(&mut self, start: Start, p: &Parts, r: &mut Reader, k: &mut Knowledge) {
        self.finish(r, k);
        let started = k.begin(r);
        self.guard(started);
        if !self.moving {
            (self.moving, self.excluded) = (true, false);
        }
        let there = (0..2).flat_map(|s| [(s, 0), (s, 1)]).filter_map(|at| Some((at, r.sides[at.0].mon(r.sides[at.0].active[at.1]?)?)));
        let there: Vec<_> = there.collect();
        let moved = there.iter().filter(|x| r.pool[x.1].stats_moved).map(|x| x.0).collect();
        let at = start.slot;
        let first_k = start.k;
        let mine = at.0 == r.me;
        let shown = Some(r.ids.id(p.at(3))).filter(|m| p.cmd() == "move" && m.some());
        let mv = shown.or(if mine { self.own[at.1] } else { None });
        let begun = Arc::new(Begun { start, active: there.iter().map(|x| x.0).collect(), moved });
        if let Some(first_context) = r.context(at) {
            for &second in begun.active.iter().filter(|y| y.0 != at.0 && r.will_act(**y)) {
                let Some(context) = r.context(second) else { continue };
                let queued = if second.0 == r.me { self.own[second.1] } else { None };
                self.orders.push(Order { second, second_now: second, context, tenths: self.tenths[second.0][second.1], queued, encored: false,
                    first: begun.clone(), first_move: mv, first_context: Context { k: first_k, ..first_context }, first_tenths: self.tenths[at.0][at.1],
                    hidden_first: !mine, seen: None });
            }
        }
        self.pending = Some(Pending { begun, facts: Vec::new(), mv });
    }

    /// Every line, before the reader reads it (and after an action it starts has begun).
    pub fn line(&mut self, line: &str, p: &Parts, r: &mut Reader, k: &mut Knowledge) {
        let cmd = p.cmd();
        match cmd {
            "" | "upkeep" | "turn" | "win" | "tie" | "switch" => {
                self.finish(r, k);
                if cmd == "turn" {
                    self.orders.clear();
                    self.moving = false;
                    self.tenths = Default::default();
                    self.own = [None; 2];
                }
            }
            _ => self.note(cmd, p, r),
        }
        match cmd {
            "-activate" if matches!(p.at(3), "item: Quick Claw" | "item: Custap Berry" | "ability: Quick Draw") => {
                if let Some((s, x)) = slot(p.at(2)) {
                    self.tenths[s][x] = 1;
                }
            }
            "-start" if after_move(p.at(3)) == "Encore" => {
                if let Some(at) = slot(p.at(2)) {
                    self.encored(at, p, r);
                }
            }
            "swap" => self.swapped(p, r.me),
            _ => {}
        }
        if self.moving && !self.excluded {
            let order_move = cmd == "move" && {
                let mv = r.ids.id(p.at(3));
                r.ids.dex.is(mv, group::ORDER_MOVES)
            };
            self.excluded = order_move || ["quickclaw", "custapberry", "quickdraw", "Quick Claw", "Custap Berry", "Quick Draw", "ability: Dancer"]
                .iter().any(|x| line.contains(x));
        }
        if cmd == "upkeep" {
            self.commit(r, k);
        }
    }

    /// Keeps what the action's line shows.
    fn note(&mut self, cmd: &str, p: &Parts, r: &mut Reader) {
        let Some(pending) = &mut self.pending else { return };
        let Some(at) = slot(p.at(2)) else { return };
        let substitute = after_move(p.at(3)) == "Substitute";
        pending.facts.push(match cmd {
            "-damage" | "-heal" | "-sethp" => Fact::Hp { at, damage: cmd == "-damage", hp: p.at(3).to_string(), from: has_from(p) },
            "-crit" => Fact::Crit(at),
            "-end" if substitute => Fact::Substitute(at),
            "-activate" if substitute && p.at(4) == "[damage]" => Fact::Substitute(at),
            "move" => Fact::Move { at, mv: r.ids.id(p.at(3)), from: has_from(p) },
            _ => return,
        });
    }

    /// Champions' Encore replaces a queued move with the encored one. An order whose second Pokémon is encored before it moves is
    /// used only if its move did not change, which the player knows of its own. From now on its own one's queued move is the
    /// encored one, unless it holds a Mental Herb (that keeps the action).
    fn encored(&mut self, at: Place, p: &Parts, r: &mut Reader) {
        for o in self.orders.iter_mut().filter(|o| o.second_now == at && o.seen.is_none()) {
            o.encored = true;
        }
        if at.0 == r.me && self.own[at.1].is_some() && r.will_act(at) {
            let herb = r.ids.dex.known.mentalherb;
            if let Some(m) = r.named(p.at(2)).map(|m| &r.pool[m]).filter(|m| m.last_move.some() && m.item != herb) {
                self.own[at.1] = Some(m.last_move);
            }
        }
    }

    /// Ally Switch: what was kept for each of the two slots goes with its Pokémon.
    fn swapped(&mut self, p: &Parts, me: usize) {
        let Some((s, _)) = slot(p.at(2)).filter(|at| number(p.at(3)) != at.1 as f64) else { return };
        self.tenths[s].swap(0, 1);
        if s == me {
            self.own.swap(0, 1);
        }
        for o in self.orders.iter_mut().filter(|o| o.second_now.0 == s) {
            o.second_now.1 = 1 - o.second_now.1;
        }
    }

    /// The action being read has ended.
    pub fn finish(&mut self, r: &mut Reader, k: &mut Knowledge) {
        let Some(mut pending) = self.pending.take() else { return };
        let at = pending.begun.start.slot;
        let moves: Vec<(Place, Sym, bool)> = pending.facts.iter().filter_map(|f| match f {
            Fact::Move { at, mv, from } => Some((*at, *mv, *from)),
            _ => None,
        }).collect();
        // the action's own move line gives its move when its opening line did not (Stance Change, confusion, waking up)
        if pending.mv.is_none() {
            pending.mv = moves.iter().find(|m| m.0 == at).map(|m| m.1).filter(|m| r.ids.dex.mov(*m).is_some());
            for o in self.orders.iter_mut().filter(|o| Arc::ptr_eq(&o.first, &pending.begun)) {
                o.first_move = pending.mv;
            }
        }
        let mv = moves.first().filter(|m| m.0 == at && !m.2 && r.ids.dex.mov(m.1).is_some() && pending.mv.is_none_or(|x| x == m.1)).map(|m| m.1)
            .filter(|_| moves.iter().filter(|m| m.0 == at).count() == 1);
        for o in self.orders.iter_mut().filter(|o| o.second_now == at && o.context.k == pending.begun.start.k && o.seen.is_none()) {
            let first = o.first_move.is_some_and(|m| r.ids.dex.mov(m).is_some()); // (else the first one's move was not shown)
            // the second must use the move it had queued when the first moved; an opponent's, before Encore changed it, is not shown
            let same = o.queued.map_or(!o.encored, |q| Some(q) == mv);
            o.seen = Some(mv.filter(|_| first && same));
        }
        if let Some(mv) = mv {
            self.hits(&pending, mv, r, k);
        }
    }

    fn commit(&mut self, r: &mut Reader, k: &mut Knowledge) {
        let orders = std::mem::take(&mut self.orders);
        if self.excluded {
            return;
        }
        for o in orders {
            let (Some(Some(second)), Some(first)) = (o.seen, o.first_move) else { continue };
            // only the Speed decided who moved first: the two had the same priority, with hidden abilities and items as believed now
            let (mut a, mut b) = (o.first_context, o.context);
            let hidden = if o.hidden_first { &mut a } else { &mut b };
            let index = hidden.k;
            if let Some(b) = k.beliefs(r).get(index) {
                hidden.ability = hidden.ability.or(Some(b.ability));
                hidden.item = hidden.item.or(Some(b.item));
            }
            if r.priority(&a, first, o.first_tenths) != r.priority(&b, second, o.tenths) {
                continue;
            }
            let start = &o.first.start;
            if !k.narrowing.known(index) || o.first.copied(&[start.slot, o.second], r.closed) {
                continue;
            }
            let believed = k.believed(r, &start.view);
            let (hidden, mine) = if o.hidden_first { ((start.slot, first), (o.second, second)) } else { ((o.second, second), (start.slot, first)) };
            let seen = hidden::SeenOrder { hidden_slot: hidden.0, hidden_move: r.ids.text(hidden.1), hidden_index: index, my_slot: mine.0,
                my_move: r.ids.text(mine.1), hidden_first: o.hidden_first };
            let done = k.narrowing.order(&believed, &r.extra, &seen);
            self.guard(done);
        }
    }

    fn hits(&mut self, pending: &Pending, mv: Sym, r: &mut Reader, k: &mut Knowledge) {
        let begun = &pending.begun;
        let at = begun.start.slot;
        let input = &begun.start.view.input;
        let multi = r.ids.dex.mov(mv).is_some_and(|m| m.multi);
        let first_hit = pending.facts.iter().position(|f| matches!(f, Fact::Hp { damage: true, from: false, .. }));
        for &target in begun.active.iter().filter(|t| t.0 != at.0) {
            let first = pending.facts.iter().enumerate().find_map(|(i, f)| match f {
                Fact::Hp { at, damage, hp, from } if *at == target => Some((i, *damage && !from, hp.as_str())),
                _ => None,
            });
            let Some((i, true, hp)) = first else { continue };
            // (a Substitute took an earlier hit of this move)
            if (multi && first_hit != Some(i)) || pending.facts[..i].iter().any(|f| matches!(f, Fact::Substitute(x) if *x == target)) {
                continue;
            }
            let crit = pending.facts[..i].iter().any(|f| matches!(f, Fact::Crit(x) if *x == target));
            let Some(before) = mon(input, target) else { continue };
            let mine = target.0 == r.me;
            let seen = if mine {
                let (Some(after), Some(now)) = (exact(hp), before.hp) else { continue };
                hidden::Observation::Exact { loss: now as i64 - after, crit }
            } else {
                let Some(after) = shown(hp) else { continue };
                let before = (before.hp_percent.unwrap_or(0) as i64, hidden::mark_code(before.hp_mark));
                hidden::Observation::Shown { before, after, crit }
            };
            // the hidden Pokémon is the one in its slot when the action ends
            let hidden = if mine { at } else { target };
            let Some(index) = r.sides[hidden.0].active[hidden.1] else { continue };
            if !k.narrowing.known(index) || begun.copied(&[at, target], r.closed) {
                continue;
            }
            let believed = k.believed(r, &begun.start.view);
            let request = Request { attacker: at, target, move_id: r.code(mv), hit: 1 };
            let done = k.narrowing.hit(&believed, &r.extra, &request, seen);
            self.guard(done);
        }
    }
}

impl Begun {
    /// One of these slots held a transformed Pokémon, whose stats are not those of its own spread; or, with closed sheets, one
    /// whose stats a move had changed.
    fn copied(&self, slots: &[Place], closed: bool) -> bool {
        slots.iter().any(|at| mon(&self.start.view.input, *at).is_some_and(|m| m.transformed || (closed && self.moved.contains(at))))
    }
}
