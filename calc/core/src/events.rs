//! Showdown's event machinery for numeric events, ported from the pinned commit (sim/battle.ts `runEvent`,
//! `resolvePriority`, `comparePriority`, `speedSort`, `chainModify`) (added in U5).
//!
//! A numeric event (BasePower, ModifyAtk, ModifyDamage, Effectiveness, ModifyAccuracy, ...) runs its handlers in
//! Showdown's order. Each handler may leave the value alone, chain a modifier (`chainModify`), or return a new
//! value; a falsy value (0) ends the event early; at the end a non-negative whole value is modified by the
//! chained modifier. The order is Showdown's `comparePriority`:
//!   1. `<callback>Order`, low to high (none sorts last);
//!   2. `<callback>Priority`, high to low;
//!   3. speed, high to low: the holding Pokémon's `pokemon.speed` for a Pokémon's handler, 0 (none) for a side's
//!      or the field's;
//!   4. subOrder, low to high (Showdown's effect-type order: a Pokémon's volatile 2, side condition 4, field
//!      condition and weather 5, ability 7, item 8; a status 0);
//!   (5. effectOrder only matters for SwitchIn and RedirectTarget events, not computed here.)
//! Showdown shuffles handlers that tie at random (`speedSort`). `pokemon.speed` is not in the calculator's input,
//! so the relative order of a Pokémon's handler and any other handler with the same order and priority is not
//! known either. In both cases every possible order of the tied handlers is computed; if they all give the same
//! value it is exact, and otherwise the fact is 'not computed' with the cause [C12] (Showdown's own result
//! depends on a random draw or on a value the calculator does not have).

use crate::arith::{modify_by, Chain};

/// What a handler returns (Showdown: undefined, or a value).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Ret {
    /// `undefined`: the value is unchanged (the handler may have chained a modifier)
    Same,
    /// a new value (0 is falsy and ends the event)
    Value(i64),
}

/// A handler's sort key (see the module comment).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Key {
    /// `<callback>Order` (None: Showdown's `false`, sorted after every order)
    pub order: Option<i64>,
    pub priority: i64,
    /// the holder is a Pokémon (its speed decides among equal priorities; not in the input)
    pub pokemon: bool,
    pub sub_order: i64,
}

impl Key {
    pub fn new(priority: i64, pokemon: bool, sub_order: i64) -> Self {
        Key { order: None, priority, pokemon, sub_order }
    }
}

/// Effect-type sub-orders (sim/battle.ts resolvePriority).
pub const SUB_VOLATILE: i64 = 2;
pub const SUB_SIDE: i64 = 4;
pub const SUB_FIELD: i64 = 5;
pub const SUB_STATUS: i64 = 0;
pub const SUB_ABILITY: i64 = 7;
pub const SUB_ITEM: i64 = 8;

/// The most orders of tied handlers tried before the fact is marked 'not computed'.
const MAX_ORDERS: usize = 720;

/// The cause when tied handlers' order changes the value.
pub const CAUSE_TIE: &str = "handlers that Showdown orders at random (or by a speed not in the input) give different values in different orders";

fn order_value(k: &Key) -> i64 {
    match k.order {
        Some(o) if o != 0 => o,
        _ => 4294967296,
    }
}

/// Groups of handler indices in Showdown's order; the order inside a group of more than one is not known.
fn groups(keys: &[Key]) -> Vec<Vec<usize>> {
    let mut idx: Vec<usize> = (0..keys.len()).collect();
    // order low to high, priority high to low (both always known)
    idx.sort_by(|&a, &b| {
        order_value(&keys[a]).cmp(&order_value(&keys[b])).then(keys[b].priority.cmp(&keys[a].priority))
    });
    let mut out: Vec<Vec<usize>> = Vec::new();
    let mut i = 0;
    while i < idx.len() {
        let mut j = i + 1;
        while j < idx.len()
            && order_value(&keys[idx[j]]) == order_value(&keys[idx[i]])
            && keys[idx[j]].priority == keys[idx[i]].priority
        {
            j += 1;
        }
        let band: Vec<usize> = idx[i..j].to_vec();
        if band.iter().any(|&x| keys[x].pokemon) {
            // a Pokémon's speed (not in the input) decides: the whole band's order is unknown
            out.push(band);
        } else {
            // side and field handlers: speed 0 for all, then subOrder; equal subOrders tie
            let mut b = band;
            b.sort_by(|&x, &y| keys[x].sub_order.cmp(&keys[y].sub_order));
            let mut k = 0;
            while k < b.len() {
                let mut l = k + 1;
                while l < b.len() && keys[b[l]].sub_order == keys[b[k]].sub_order {
                    l += 1;
                }
                out.push(b[k..l].to_vec());
                k = l;
            }
        }
        i = j;
    }
    out
}

fn permutations(v: &[usize]) -> Vec<Vec<usize>> {
    if v.len() <= 1 {
        return vec![v.to_vec()];
    }
    let mut out = Vec::new();
    for i in 0..v.len() {
        let mut rest = v.to_vec();
        let x = rest.remove(i);
        for mut p in permutations(&rest) {
            p.insert(0, x);
            out.push(p);
        }
    }
    out
}

/// Every order Showdown could run the handlers in (one when nothing ties), or None if there are too many.
pub fn orders(keys: &[Key]) -> Option<Vec<Vec<usize>>> {
    let gs = groups(keys);
    let mut total: usize = 1;
    for g in &gs {
        let mut f = 1usize;
        for n in 1..=g.len() {
            f = f.saturating_mul(n);
        }
        total = total.saturating_mul(f);
        if total > MAX_ORDERS {
            return None;
        }
    }
    let mut out: Vec<Vec<usize>> = vec![Vec::new()];
    for g in &gs {
        let perms = permutations(g);
        let mut next = Vec::with_capacity(out.len() * perms.len());
        for o in &out {
            for p in &perms {
                let mut x = o.clone();
                x.extend_from_slice(p);
                next.push(x);
            }
        }
        out = next;
    }
    Some(out)
}

/// Runs one numeric event: `relay` through the handlers in Showdown's order, then the chained modifier.
/// `apply(handler, relay, chain)` runs one handler. Err(cause) when tied handlers' order changes the value.
pub fn run_numeric<H>(
    handlers: &[(Key, H)],
    relay: i64,
    apply: impl Fn(&H, i64, &mut Chain) -> Ret,
) -> Result<i64, String> {
    match handlers {
        [] => Ok(Chain::new().apply(relay)),
        // one handler has one order
        [_] => Ok(run_order(handlers, &[0], relay, &apply)),
        _ => run_ordered(handlers, &handler_orders(handlers)?, relay, apply),
    }
}

/// Every order the handlers can run in (`orders` on their keys), or Err(CAUSE_TIE) when there are too many.
/// (U12) Split out of run_numeric so a caller that runs the same handlers on many values (the 16 rolls) works the
/// orders out once.
pub fn handler_orders<H>(handlers: &[(Key, H)]) -> Result<Vec<Vec<usize>>, String> {
    if handlers.len() == 1 {
        return Ok(vec![vec![0]]);
    }
    let keys: Vec<Key> = handlers.iter().map(|h| h.0).collect();
    orders(&keys).ok_or_else(|| CAUSE_TIE.to_string())
}

/// The event's value with the handlers in one order.
fn run_order<H>(handlers: &[(Key, H)], order: &[usize], relay: i64, apply: &impl Fn(&H, i64, &mut Chain) -> Ret) -> i64 {
    let mut chain = Chain::new();
    let mut value = relay;
    for &i in order {
        match apply(&handlers[i].1, value, &mut chain) {
            Ret::Same => {}
            Ret::Value(v) => {
                value = v;
                if v == 0 {
                    break;
                }
            }
        }
    }
    chain.apply(value)
}

/// What an event does to any value, once its handlers have run in one order: the one handler that returns
/// `this.modify(value, x)` (Hustle, a sandstorm, snow), if there is one, then the chained modifiers.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Factor {
    scale: Option<i64>,
    chain: i64,
}

impl Factor {
    #[inline]
    pub fn apply(&self, value: i64) -> i64 {
        modify_by(self.scale.map_or(value, |s| modify_by(value, s)), self.chain)
    }

    /// The most it raises a value by, its rounding aside: a multiplier of 1 or more.
    pub fn most(&self) -> f64 {
        (self.scale.map_or(1.0, |s| s as f64 / 4096.0) * self.chain as f64 / 4096.0).max(1.0)
    }
}

/// One numeric event whose handlers do the same to every value (`H::steady`): worked out once, for many values.
#[derive(Debug)]
pub struct Steady {
    /// what the event does in the first order, and in the other orders that differ from it (seldom any)
    first: Factor,
    others: Vec<Factor>,
}

impl Steady {
    /// `all`: the handlers' `handler_orders`. None when two handlers return a value of their own (which one rounds
    /// first could matter).
    pub fn new<H>(handlers: &[(Key, H)], all: &[impl AsRef<[usize]>], apply: impl Fn(&H, i64, &mut Chain) -> Ret) -> Option<Self> {
        let factor = |order: &[usize]| {
            let mut chain = Chain::new();
            let mut scale = None;
            for &i in order {
                // `modify` of 4096 by x is x's own modifier
                if let Ret::Value(v) = apply(&handlers[i].1, 4096, &mut chain) {
                    if scale.replace(v).is_some() {
                        return None;
                    }
                }
            }
            Some(Factor { scale, chain: chain.modifier_4096() })
        };
        let first = factor(all.first().map_or(&[], |o| o.as_ref()))?;
        let mut others = Vec::new();
        for o in all.iter().skip(1) {
            let f = factor(o.as_ref())?;
            if f != first {
                others.push(f);
            }
        }
        Some(Steady { first, others })
    }

    /// What run_ordered gives for a value (0 or more) and the same handlers.
    #[inline]
    pub fn apply(&self, value: i64) -> Result<i64, String> {
        let out = self.first.apply(value);
        if self.others.iter().any(|f| f.apply(value) != out) {
            return Err(CAUSE_TIE.to_string());
        }
        Ok(out)
    }

    /// The factor, when every order has the same one: no value can then be an error.
    pub fn only(&self) -> Option<Factor> {
        self.others.is_empty().then_some(self.first)
    }
}

/// run_numeric with the orders already worked out (`handler_orders` of the same handlers; empty handlers need
/// none). The same result as run_numeric(handlers, relay, apply).
pub fn run_ordered<H>(
    handlers: &[(Key, H)],
    all: &[Vec<usize>],
    relay: i64,
    apply: impl Fn(&H, i64, &mut Chain) -> Ret,
) -> Result<i64, String> {
    if handlers.is_empty() {
        return Ok(Chain::new().apply(relay));
    }
    let mut result: Option<i64> = None;
    for order in all {
        let out = run_order(handlers, order, relay, &apply);
        match result {
            None => result = Some(out),
            Some(r) if r != out => return Err(CAUSE_TIE.to_string()),
            _ => {}
        }
    }
    Ok(result.expect("at least one order"))
}
