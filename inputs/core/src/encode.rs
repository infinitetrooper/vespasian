//! From one player's observation, legal choices and facts to the model's input rows: the block of encoder/core's wire.rs, with
//! every value worked out as encoder/core's enc.rs does (in f64, in its order, stored as f32) and refused where it refuses.

use crate::history::{Act, History, Key, Left};
use crate::ids::{Ids, Sym};
use crate::legal::{Legal, Slot};
use crate::observer::{MonView, Observation, Observer, Seen, MOVES, TEAM};
use crate::rows::{MegaRow, Rows, FIELD_CAT, MON_CAT, MON_NUM, MOVE_CAT, MOVE_NUM, UNKNOWN};
use crate::tracker::{Boosts, STATUS};
use vespasian_calc::facts::{Body, Facts, Faster, Label, Prob};
use vespasian_calc::input::DICT;
use vespasian_calc::{Accuracy, Kind};
use vespasian_encoder::layout::{self as L, col, Col};
use vespasian_encoder::names::HIDDEN;
use vespasian_encoder::wire;

const TOKENS: usize = L::N_TOKENS;
const FIELD_NUM: usize = L::FIELD_NUM.len();
const FACT_CAT: usize = L::FACT_CAT.len();
const FACT_NUM: usize = L::FACT_NUM.len();
const OPT_CAT: usize = L::SOPT_CAT.len();
const ACT_CAT: usize = L::HIST_ACT_CAT.len();
const ACT_NUM: usize = L::HIST_ACT_NUM.len();
const PAST_CAT: usize = L::HIST_MON_CAT.len();
const PAST_NUM: usize = L::HIST_MON_NUM.len();
const TIMES: usize = L::HIST_FIELD_NUM.len();

/// The place of a column, worked out by the compiler.
macro_rules! c {
    ($cols:ident, $name:literal) => {
        const { col(L::$cols, $name) }
    };
}

const STAT_SCALE: f64 = 400.0;
const BASE_SCALE: f64 = 255.0;

/// A Pokémon's place among the 12: the player's own 6, then the opponent's.
pub type Token = usize;

/// An opponent's item and ability, shown or guessed (None: not known), how sure they are, and the guessed moves, surest first.
struct Details {
    item: Option<Sym>,
    item_p: f64,
    ability: Option<Sym>,
    ability_p: f64,
    guesses: Vec<(Sym, f64)>,
}

impl Details {
    fn lowest(&self) -> f64 {
        self.item_p.min(self.ability_p)
    }
}

fn b(x: bool) -> f32 {
    x as u8 as f32
}

fn min1(x: f64, scale: f64) -> f32 {
    (x / scale).min(1.0) as f32
}

/// The encoder of one process: the numbers of names, and what it takes to read the calculator's.
pub struct Encoder {
    rows: Rows,
    /// the calculator's code of a name (less 1) -> its Sym
    names: Vec<Sym>,
}

/// One decision, being filled in.
struct Block<'a> {
    ids: &'a Ids,
    rows: &'a Rows,
    obs: &'a Observation,
    closed: bool,
    details: Vec<Details>,
    mon_cat: [[u16; MON_CAT]; TOKENS],
    mon_num: [[f32; MON_NUM]; TOKENS],
    move_cat: [[[u16; MOVE_CAT]; MOVES]; TOKENS],
    move_num: [[[f32; MOVE_NUM]; MOVES]; TOKENS],
    n_moves: [u8; TOKENS],
    field_cat: [u16; FIELD_CAT],
    field_num: [f32; FIELD_NUM],
    facts: Vec<Fact>,
    dropped: usize,
    options: [Vec<([u16; OPT_CAT], f32)>; 2],
    joint: Vec<[u16; 2]>,
    preview: Vec<[u16; 4]>,
    turn_cat: [u16; 2],
    turn_num: [f32; 2],
    act_cat: [[u16; ACT_CAT]; 8],
    act_num: [[f32; ACT_NUM]; 8],
    past_cat: [[u16; PAST_CAT]; TOKENS],
    past_num: [[f32; PAST_NUM]; TOKENS],
    times: [f32; TIMES],
}

/// A fact that is kept, in its place among the others by `order`.
#[derive(Clone)]
struct Fact {
    order: u64,
    active: bool,
    att: Token,
    tgt: Token,
    mov: Sym,
    cat: [u16; FACT_CAT],
    num: [f32; FACT_NUM],
}

impl Block<'_> {
    fn mon(&self, t: Token) -> Option<&MonView> {
        if t < TEAM { self.obs.own.get(t) } else { self.obs.opp.get(t - TEAM) }
    }

    fn at_slot(&self, rel: usize, pos: usize) -> Option<Token> {
        let list = if rel == 0 { &self.obs.own } else { &self.obs.opp };
        list.iter().position(|m| m.position == Some(pos)).map(|i| rel * TEAM + i)
    }

    fn at_sheet(&self, rel: usize, k: usize) -> Option<Token> {
        let list = if rel == 0 { &self.obs.own } else { &self.obs.opp };
        list.iter().rposition(|m| m.sheet == Some(k)).map(|i| rel * TEAM + i)
    }

    fn of_key(&self, k: Key) -> Result<Token, String> {
        let list = if k.rel == 0 { &self.obs.own } else { &self.obs.opp };
        list.iter().rposition(|m| m.key == k.species).map(|i| k.rel * TEAM + i)
            .ok_or_else(|| format!("history: {} has no place in this decision", self.ids.text(k.species)))
    }

    fn check(&self) -> Result<(), String> {
        for list in [&self.obs.own, &self.obs.opp] {
            if list.len() > TEAM {
                return Err("more than 6 Pokémon on a side".into());
            }
            for (i, m) in list.iter().enumerate() {
                if list[..i].iter().any(|x| x.name == m.name || (x.position.is_some() && x.position == m.position)) {
                    return Err(format!("two Pokémon of a side are {} or in its place", self.ids.text(m.name)));
                }
            }
        }
        Ok(())
    }

    fn details(&self, m: &MonView) -> Result<Details, String> {
        let mut d = Details { item: m.item, item_p: m.item.is_some() as u8 as f64, ability: m.ability,
            ability_p: m.ability.is_some() as u8 as f64, guesses: Vec::new() };
        if !self.closed && d.lowest() == 0.0 {
            return Err("open sheets but the observation leaves out a detail".into());
        }
        let Some(g) = &m.belief else { return Ok(d) };
        if !self.closed {
            return Err("open sheets but the observation carries a belief".into());
        }
        for p in g.item.iter().chain(&g.ability).chain(&g.moves).map(|x| x.1) {
            if !(0.0..=1.0).contains(&p) {
                return Err(format!("a guess with the chance {p}"));
            }
        }
        if let (None, Some((x, p))) = (d.item, g.item.filter(|x| x.1 > 0.0)) {
            (d.item, d.item_p) = (Some(x), p);
        }
        if let (None, Some((x, p))) = (d.ability, g.ability.filter(|x| x.1 > 0.0)) {
            (d.ability, d.ability_p) = (Some(x), p);
        }
        for &(id, p) in &g.moves {
            if m.moves.iter().any(|x| x.id == id) {
                continue;
            }
            if !id.some() || d.guesses.iter().any(|x| x.0 == id) {
                return Err(format!("a guessed move that is empty or named twice: {}", self.ids.text(id)));
            }
            d.guesses.push((id, p));
        }
        d.guesses.retain(|x| x.1 > 0.0);
        d.guesses.sort_by(|a, b| b.1.total_cmp(&a.1).then_with(|| self.ids.text(a.0).cmp(self.ids.text(b.0))));
        Ok(d)
    }

    fn types(&self, m: &[Sym]) -> Result<[u16; 2], String> {
        let mut out = [0; 2];
        for (i, t) in m.iter().enumerate() {
            let n = self.rows.type_of(*t, self.ids)?;
            if i < 2 {
                out[i] = n;
            }
        }
        Ok(out)
    }

    // ---------------------------------------------------------------- the Pokémon

    fn put_mon(&mut self, t: Token, m: &MonView, d: &Details, mega_used_opp: bool) -> Result<(), String> {
        let own = t < TEAM;
        let (rows, ids) = (self.rows, self.ids);
        let mut cat = [0u16; MON_CAT];
        let mut num = [0f32; MON_NUM];
        let species = rows.species(m.species, ids)?;
        cat[c!(MON_CAT, "species")] = species;
        [cat[c!(MON_CAT, "item")], cat[c!(MON_CAT, "item_vec")]] = rows.item(d.item, ids)?;
        [cat[c!(MON_CAT, "ability")], cat[c!(MON_CAT, "ability_vec")]] = rows.ability(d.ability, ids)?;
        [cat[c!(MON_CAT, "type1")], cat[c!(MON_CAT, "type2")]] = self.types(m.types.list())?;
        if m.status as usize >= STATUS.len() {
            return Err("a status the vocabulary lacks".into());
        }
        cat[c!(MON_CAT, "status")] = m.status as u16;
        cat[c!(MON_CAT, "state")] = match m {
            _ if self.obs.preview => 1,
            m if m.fainted => 4,
            m if m.position.is_some() => 2,
            _ if !own => 6,
            m => if m.brought { 3 } else { 5 },
        };
        cat[c!(MON_CAT, "seen")] = match m.seen {
            _ if own => 0,
            _ if self.obs.preview => 3,
            Seen::Field => 1,
            Seen::Brought => 2,
            Seen::Unseen => 3,
        };
        cat[c!(MON_CAT, "active_pos")] = m.position.map_or(0, |p| p as u16 + 1);
        cat[c!(MON_CAT, "side")] = if own { 1 } else { 2 };

        // a guessed item: the observer gave no Mega form for it, the dictionary does
        let known_item = d.item_p > 0.0;
        let guessed = !own && known_item && m.item.is_none();
        let made: Option<Option<&MegaRow>> = d.item.filter(|_| guessed).and_then(|x| rows.stone(x, species));
        let made_form = made.flatten().filter(|_| !m.mega);
        let shown_form = m.mega_form.filter(|_| !guessed);
        const MEGA: usize = col(L::MON_CAT, "mega_species"); // species, two types, ability, its description
        const MEGA_BASE: usize = col(L::MON_NUM, "mega_base_hp");
        if !known_item {
            cat[MEGA..MEGA + 5].copy_from_slice(&[UNKNOWN, UNKNOWN, UNKNOWN, UNKNOWN, 0]);
        } else if let Some(f) = made_form {
            cat[MEGA..MEGA + 5].copy_from_slice(&f.cat);
            num[MEGA_BASE..MEGA_BASE + 6].copy_from_slice(&f.base);
        } else if let Some(f) = shown_form {
            let form = *ids.dex.species(f).ok_or("a Mega form that is no species")?;
            let [t1, t2] = self.types(form.types.list())?;
            let [ability, text] = rows.ability(Some(form.ability()), ids)?;
            cat[MEGA..MEGA + 5].copy_from_slice(&[rows.species(f, ids)?, t1, t2, ability, text]);
            for (i, x) in form.stats.iter().enumerate() {
                num[MEGA_BASE + i] = (*x as f64 / BASE_SCALE) as f32;
            }
        }

        num[c!(MON_NUM, "hp_frac")] = m.hp_frac as f32;
        put_boosts(&mut num, &m.boosts);
        let base = ids.dex.species(m.form).ok_or("base stats incomplete")?.stats;
        for (i, x) in base.into_iter().enumerate() {
            let (lo, hi) = if i == 0 { (x + 75, x + 107) } else { (((x + 20) as f64 * 0.9) as i32, ((x + 52) as f64 * 1.1) as i32) };
            num[c!(MON_NUM, "base_hp") + i] = (x as f64 / BASE_SCALE) as f32;
            num[c!(MON_NUM, "range_lo_hp") + i] = min1(lo as f64, STAT_SCALE);
            num[c!(MON_NUM, "range_hi_hp") + i] = min1(hi as f64, STAT_SCALE);
        }
        if own {
            let hp = m.maxhp.filter(|x| *x != 0.0);
            for (i, x) in std::iter::once(hp).chain(m.stats.unwrap_or_default()).enumerate() {
                if let Some(x) = x {
                    num[c!(MON_NUM, "own_stat_hp") + i] = min1(x, STAT_SCALE);
                }
            }
        }
        num[c!(MON_NUM, "species_known")] = 1.0;
        num[c!(MON_NUM, "item_known")] = d.item_p as f32;
        num[c!(MON_NUM, "ability_known")] = d.ability_p as f32;
        num[c!(MON_NUM, "item_revealed")] = b(m.item_revealed);
        num[c!(MON_NUM, "ability_revealed")] = b(m.ability_revealed);
        num[c!(MON_NUM, "is_mega")] = b(m.mega);
        if known_item {
            let stone = if guessed { made.is_some() } else { m.stone };
            num[c!(MON_NUM, "mega_stone")] = b(stone);
            let form = shown_form.is_some() || made_form.is_some();
            num[c!(MON_NUM, "can_mega")] = b(if own { m.can_mega } else { stone && form && !m.mega && !m.fainted && !mega_used_opp });
        }
        put_volatiles(&mut num, &m.volatiles, ids);
        self.mon_cat[t] = cat;
        self.mon_num[t] = num;
        self.put_moves(t, m, d)
    }

    fn put_moves(&mut self, t: Token, m: &MonView, d: &Details) -> Result<(), String> {
        let own = t < TEAM;
        if m.moves.len() + d.guesses.len() > MOVES {
            return Err("more than 4 moves".into());
        }
        let shown = m.moves.iter().map(|x| (x.id, Some(x), 1.0));
        let all = shown.chain(d.guesses.iter().map(|(id, p)| (*id, None, *p)));
        let mut n = 0;
        for (j, (id, view, p)) in all.enumerate() {
            let row = if id.some() { self.rows.mov(id, self.ids)? } else { return Err("a move without a name".into()) };
            let mut num = row.num;
            if own {
                num[c!(MOVE_NUM, "pp_frac")] = match view.and_then(|x| x.pp) {
                    Some((pp, Some(max))) if max != 0.0 => (pp / max).clamp(0.0, 1.0) as f32,
                    _ => 1.0,
                };
                num[c!(MOVE_NUM, "disabled")] = b(view.is_some_and(|x| x.disabled));
            }
            num[c!(MOVE_NUM, "revealed")] = b(view.is_some_and(|x| x.revealed));
            num[c!(MOVE_NUM, "move_known")] = p as f32;
            self.move_cat[t][j] = row.cat;
            self.move_num[t][j] = num;
            n = j + 1;
        }
        if !own && self.closed {
            for row in &mut self.move_cat[t][n..] {
                row[c!(MOVE_CAT, "move")] = UNKNOWN;
            }
            n = MOVES;
        }
        self.n_moves[t] = n as u8;
        Ok(())
    }

    // ---------------------------------------------------------------- the field

    fn put_field(&mut self, o: &Observer) -> Result<(), String> {
        let k = &self.ids.dex.known;
        let place = |list: &[Sym], x: Sym, what: &str| match list.iter().position(|y| *y == x) {
            _ if !x.some() => Ok(0),
            Some(i) => Ok(i as u16 + 1),
            None => Err(format!("{} is not in the {what} vocabulary", self.ids.text(x))),
        };
        self.field_cat = self.rows.field;
        self.field_cat[c!(FIELD_CAT, "weather")] = place(&[k.sunnyday, k.raindance, k.sandstorm, k.snowscape, k.desolateland,
            k.primordialsea, k.deltastream], o.t.weather, "weather")?;
        self.field_cat[c!(FIELD_CAT, "terrain")] = place(&[k.electricterrain, k.grassyterrain, k.mistyterrain, k.psychicterrain],
            o.t.terrain, "terrain")?;
        self.field_cat[c!(FIELD_CAT, "rules")] = if self.closed { 2 } else { 1 };
        let num = &mut self.field_num;
        num[c!(FIELD_NUM, "turn")] = min1(self.obs.turn.max(0.0), 150.0);
        num[c!(FIELD_NUM, "preview")] = b(self.obs.preview);
        for (i, x) in [k.trickroom, k.gravity, k.magicroom, k.wonderroom].iter().enumerate() {
            num[c!(FIELD_NUM, "trick_room") + i] = b(o.t.pseudo.contains(x));
        }
        let conditions = [k.tailwind, k.reflect, k.lightscreen, k.auroraveil, k.safeguard, k.mist, k.stealthrock, k.spikes, k.toxicspikes,
            k.stickyweb];
        for (rel, side) in [o.side, o.foe].into_iter().enumerate() {
            let layers = |i: usize, most: f64| min1(if o.layers[side][i] == 0.0 { 1.0 } else { o.layers[side][i] }, most);
            for (i, x) in conditions.iter().enumerate().filter(|x| o.t.sides[side].conditions.contains(x.1)) {
                num[c!(FIELD_NUM, "tailwind_own") + i * 2 + rel] = match *x {
                    x if x == k.spikes => layers(0, 3.0),
                    x if x == k.toxicspikes => layers(1, 2.0),
                    _ => 1.0,
                };
            }
        }
        num[c!(FIELD_NUM, "mega_used_own")] = b(o.t.sides[o.side].mega_used);
        num[c!(FIELD_NUM, "mega_used_opp")] = b(o.t.sides[o.foe].mega_used);
        num[c!(FIELD_NUM, "mega_available_own")] = b(self.obs.mega_available[0]);
        num[c!(FIELD_NUM, "mega_available_opp")] = b(self.obs.mega_available_known && self.obs.mega_available[1]);
        num[c!(FIELD_NUM, "mega_available_opp_known")] = b(self.obs.mega_available_known);
        Ok(())
    }

    // ---------------------------------------------------------------- the facts

    fn put_facts(&mut self, f: &Facts, names: &[Sym]) -> Result<(), String> {
        let guessing = self.closed && self.obs.opp.iter().any(|m| m.belief.is_some());
        let hidden = |m: &MonView| m.item.is_none() || m.ability.is_none();
        let on_field = || self.obs.opp.iter().zip(&self.details).filter(|m| m.0.position.is_some());
        let surest = if guessing { on_field().map(|m| m.1.lowest()).fold(1.0, f64::min) } else { 1.0 };
        let field_hidden = self.closed && on_field().any(|m| hidden(m.0));
        let rel = |s: usize| (s != f.side) as usize;
        let token = |l: &Label| match *l {
            Label::Slot(s, pos) => self.at_slot(rel(s), pos),
            Label::Sheet(s, k) => self.at_sheet(rel(s), k),
        };
        let mut dropped = 0;
        let mut out: Vec<Fact> = Vec::with_capacity(f.groups.iter().flatten().map(Vec::len).sum());
        for (gi, group) in f.groups.iter().enumerate() {
            for fact in group.iter().flatten() {
                let id = &fact.id;
                let (Some(att), Some(tgt)) = (token(&id.attacker), token(&id.target)) else {
                    if matches!(&fact.body, Body::Marked(cause) if cause == "illusion") {
                        dropped += 1;
                        continue;
                    }
                    return Err(format!("a fact names no Pokémon in the observation: {:?} {:?}", id.attacker, id.target));
                };
                let mov = match id.mv.0 {
                    0 => Sym::NONE,
                    n => *names.get((n - 1) as usize).ok_or("a fact about a move the calculator has no name for")?,
                };
                let what_if = id.what_if.as_ref().filter(|_| id.group != "preview");
                let mut placed = None;
                let shown = att < TEAM || self.obs.opp[att - TEAM].moves.iter().any(|m| m.id == mov);
                if self.closed {
                    if !guessing && !shown {
                        continue;
                    }
                    if let Some(w) = what_if.filter(|w| w.mega && w.side != f.side) {
                        placed = self.at_sheet(1, w.index);
                        if !guessing && placed.is_none_or(|p| self.obs.opp[p - TEAM].item.is_none()) {
                            continue;
                        }
                    }
                }
                let (mut known, mut move_known) = (1.0f64, 1.0f64);
                let theirs = |t: Token| t.checked_sub(TEAM);
                if guessing {
                    if !shown {
                        move_known = self.details[att - TEAM].guesses.iter().find(|g| g.0 == mov).map_or(0.0, |g| g.1);
                    }
                    known = [Some(att), Some(tgt), placed].into_iter().flatten().filter_map(theirs)
                        .fold(move_known.min(surest), |x, i| x.min(self.details[i].lowest()));
                } else if self.closed && (field_hidden || [att, tgt].into_iter().filter_map(theirs).any(|i| hidden(&self.obs.opp[i]))) {
                    known = 0.0;
                }

                let mut cat = [0u16; FACT_CAT];
                let mut num = [0f32; FACT_NUM];
                cat[c!(FACT_CAT, "group")] = gi as u16 + 1;
                cat[c!(FACT_CAT, "attacker")] = att as u16 + 1;
                cat[c!(FACT_CAT, "target")] = tgt as u16 + 1;
                let row = if move_known > 0.0 { self.rows.mov(mov, self.ids)?.cat } else { [UNKNOWN, 0, 0, 0, 0] };
                [cat[c!(FACT_CAT, "move")], cat[c!(FACT_CAT, "move_vec")]] = [row[0], row[1]];
                cat[c!(FACT_CAT, "target_status")] = match id.target_status {
                    None => 0,
                    Some("seen") => 1,
                    Some("brought") => 2,
                    Some(_) => 3,
                };
                let (kind, pos) = what_if.map_or((0, 0), |w| (if w.mega { 2 } else { 1 }, w.pos as u16 + 1));
                cat[c!(FACT_CAT, "whatif")] = kind;
                cat[c!(FACT_CAT, "whatif_pos")] = pos;
                num[c!(FACT_NUM, "move_known")] = move_known as f32;
                num[c!(FACT_NUM, "known")] = known as f32;
                if known > 0.0 {
                    self.put_values(&fact.body, tgt, &mut cat, &mut num)?;
                }
                // group, attacker, target, move, then no what-if, 'mega', 'place', and its position
                let what = [0, 2, 1][kind as usize];
                let order = [(att as u64, 4), (tgt as u64, 4), (mov.0 as u64, 32), (what, 2), (pos as u64, 2)].iter()
                    .fold(gi as u64, |x, (v, bits)| x << bits | v);
                out.push(Fact { order, active: gi == 0 && kind == 0, att, tgt, mov, cat, num });
            }
        }
        out.sort_unstable_by_key(|x| x.order);
        if out.windows(2).any(|w| w[0].order == w[1].order) {
            return Err("two facts of one attacker, target, move and what-if".into());
        }
        if out.len() > L::N_FACTS {
            return Err(format!("{} facts, more than the {} slots", out.len(), L::N_FACTS));
        }
        self.facts = out;
        self.dropped = dropped;
        Ok(())
    }

    fn put_values(&self, body: &Body, tgt: Token, cat: &mut [u16; FACT_CAT], num: &mut [f32; FACT_NUM]) -> Result<(), String> {
        let v = match body {
            Body::Marked(_) => {
                num[c!(FACT_NUM, "not_computed")] = 1.0;
                return Ok(());
            }
            Body::Computed(v) => v,
        };
        cat[c!(FACT_CAT, "kind")] = match v.kind {
            Kind::Damage => 1,
            Kind::Immune => 2,
            Kind::NoDamage => 3,
            Kind::Cannot => 4,
            Kind::NotComputed => return Err("a computed fact that is not computed".into()),
        };
        let mon = self.mon(tgt).ok_or("a fact without a target")?;
        let (least, most) = if tgt < TEAM {
            let hp = mon.maxhp.filter(|x| *x != 0.0).ok_or("no max HP")?;
            (hp, hp)
        } else {
            let hp = self.ids.dex.species(mon.form).ok_or("no base HP")?.stats[0] as f64;
            (hp + 75.0, hp + 107.0)
        };
        let part = |x: i64, hp: f64| (x as f64 / hp).clamp(0.0, L::SAT) as f32;
        if let Some(r) = &v.range {
            num[c!(FACT_NUM, "dmg_lo")] = part(r.lo, most);
            num[c!(FACT_NUM, "dmg_hi")] = part(r.hi, least);
            num[c!(FACT_NUM, "crit_lo")] = part(r.crit_lo, most);
            num[c!(FACT_NUM, "crit_hi")] = part(r.crit_hi, least);
            if let Some((lo, hi, ..)) = r.dealt.filter(|_| tgt < TEAM) {
                num[c!(FACT_NUM, "dealt_known")] = 1.0;
                num[c!(FACT_NUM, "dealt_lo")] = part(lo, most);
                num[c!(FACT_NUM, "dealt_hi")] = part(hi, least);
            }
        }
        num[c!(FACT_NUM, "certain_ko")] = b(v.certain);
        num[c!(FACT_NUM, "possible_ko")] = b(v.possible);
        let odds = |x: f64| x.clamp(0.0, 1.0) as f32;
        let two = match v.prob {
            Prob::Exact(x, y) => Some((b(x), b(y))),
            Prob::Odds(x, y) => Some((odds(x), odds(y))),
            Prob::NotComputed(_) => None,
        };
        if let Some((certain, possible)) = two {
            num[c!(FACT_NUM, "prob_known")] = 1.0;
            num[c!(FACT_NUM, "p_certain_ko")] = certain;
            num[c!(FACT_NUM, "p_possible_ko")] = possible;
        }
        match v.accuracy {
            Some(Accuracy::AlwaysHits) => {
                num[c!(FACT_NUM, "accuracy")] = 1.0;
                num[c!(FACT_NUM, "always_hits")] = 1.0;
            }
            Some(Accuracy::Percent(p)) => num[c!(FACT_NUM, "accuracy")] = odds(p as f64 / 100.0),
            Some(Accuracy::NeverHits) | None => {}
        }
        num[c!(FACT_NUM, "type_mod")] = v.type_mod.unwrap_or(0).clamp(-4, 4) as f32;
        let two = match v.faster {
            Some(Faster::Exact(x, y)) => Some((b(x), b(y))),
            Some(Faster::Odds(x, y)) => Some((odds(x), odds(y))),
            Some(Faster::NotComputed(_)) | None => None,
        };
        if let Some((faster, slower)) = two {
            num[c!(FACT_NUM, "faster_known")] = 1.0;
            num[c!(FACT_NUM, "p_faster")] = faster;
            num[c!(FACT_NUM, "p_slower")] = slower;
        }
        num[c!(FACT_NUM, "multi_hit")] = b(v.multi);
        Ok(())
    }

    // ---------------------------------------------------------------- the options

    fn put_options(&mut self, legal: &Legal) -> Result<(), String> {
        match legal {
            Legal::Preview(list) if self.obs.preview => {
                if list.len() > L::N_PREVIEW {
                    return Err(format!("{} team-preview options, more than {}", list.len(), L::N_PREVIEW));
                }
                for four in list {
                    if four.iter().any(|p| *p as usize >= self.obs.own.len()) {
                        return Err("team-preview option names a Pokémon not in the observation".into());
                    }
                    self.preview.push(four.map(|p| p as u16 + 1));
                }
            }
            Legal::Turn { slots, joint } if !self.obs.preview => {
                if joint.len() > L::N_JOINT {
                    return Err(format!("{} joint options, more than {}", joint.len(), L::N_JOINT));
                }
                // each slot's options in the order the pairs first use them, two that read alike being one
                let mut row_of = [vec![None; slots[0].len()], vec![None; slots[1].len()]];
                let mut kept: [Vec<Slot>; 2] = Default::default();
                for pair in joint {
                    let mut out = [0; 2];
                    for x in 0..2 {
                        let i = pair[x] as usize;
                        let row = match row_of[x][i] {
                            Some(row) => row,
                            None => {
                                let s = slots[x][i];
                                let row = match kept[x].iter().position(|k| alike(*k, s)) {
                                    Some(row) => row,
                                    None => {
                                        if kept[x].len() >= L::N_SOPT {
                                            return Err(format!("more than {} options for field slot {x}", L::N_SOPT));
                                        }
                                        kept[x].push(s);
                                        let option = self.option(x, s)?;
                                        self.options[x].push(option);
                                        kept[x].len() - 1
                                    }
                                };
                                row_of[x][i] = Some(row);
                                row
                            }
                        };
                        out[x] = row as u16;
                    }
                    self.joint.push(out);
                }
            }
            _ => return Err("the choices are not of the kind the request asks for".into()),
        }
        Ok(())
    }

    fn option(&self, x: usize, s: Slot) -> Result<([u16; OPT_CAT], f32), String> {
        let mut cat = [0u16; OPT_CAT];
        let actor = self.at_slot(0, x);
        cat[c!(SOPT_CAT, "actor")] = actor.map_or(0, |a| a as u16 + 1);
        let mut is_mega = false;
        cat[c!(SOPT_CAT, "kind")] = match s {
            Slot::Move { id, target, mega, .. } => {
                let actor = actor.ok_or_else(|| format!("a move option for empty field slot {x}"))?;
                if id.some() && id != self.ids.dex.known.recharge {
                    let row = self.rows.mov(id, self.ids)?;
                    [cat[c!(SOPT_CAT, "move")], cat[c!(SOPT_CAT, "move_vec")]] = [row.cat[0], row.cat[1]];
                }
                let (at, code) = match target {
                    0 => (None, 1),
                    1.. => match self.at_slot(1, target as usize - 1) {
                        Some(t) => (Some(t), 2),
                        None => (None, 5),
                    },
                    _ => {
                        let pos = (-target - 1) as usize;
                        let t = self.at_slot(0, pos);
                        (t, if pos == x { 4 } else if t.is_some() { 3 } else { 6 })
                    }
                };
                cat[c!(SOPT_CAT, "target")] = at.map_or(0, |t| t as u16 + 1);
                cat[c!(SOPT_CAT, "target_code")] = code;
                let foes = match code {
                    1 => [self.at_slot(1, 0), self.at_slot(1, 1)],
                    2 => [at, None],
                    _ => [None, None],
                };
                let fact = |t: Token| self.facts.iter().position(|f| f.active && f.att == actor && f.tgt == t && f.mov == id);
                for (i, row) in foes.into_iter().flatten().filter_map(fact).enumerate() {
                    cat[c!(SOPT_CAT, "fact_link1") + i] = row as u16 + 1;
                }
                is_mega = mega.is_some();
                1
            }
            Slot::Switch(to) => {
                if to >= self.obs.own.len() {
                    return Err(format!("switch to Pokémon {to}, not in the observation"));
                }
                cat[c!(SOPT_CAT, "switch_in")] = to as u16 + 1;
                2
            }
            Slot::Pass => 3,
        };
        Ok((cat, b(is_mega)))
    }

    // ---------------------------------------------------------------- the last two turns, the counters, the timers

    fn put_history(&mut self, h: &History) -> Result<(), String> {
        for (k, turn) in h.last.iter().enumerate() {
            let Some(turn) = turn else { continue };
            self.turn_num[k] = 1.0;
            self.turn_cat[k] = turn.first.map_or(0, |s| s as u16 + 1);
            for (j, a) in turn.actions.iter().enumerate() {
                let kind = match a.kind {
                    Act::None => 0,
                    Act::Move => 1,
                    Act::Switch => 2,
                    Act::Cant => 3,
                };
                let actor = a.actor.map(|k| self.of_key(k.shown())).transpose()?;
                self.act_cat[k * 4 + j] = [kind, self.rows.past_move(a.mov), a.target.map_or(0, |s| s as u16 + 1),
                    actor.map_or(0, |t| t as u16 + 1)];
                let num = &mut self.act_num[k * 4 + j];
                num[0] = b(a.mega);
                for (s, pct) in a.damage.iter().enumerate() {
                    if let Some(pct) = pct {
                        num[c!(HIST_ACT_NUM, "act_dmg_own_a") + s] = ranged(pct / 100.0, &L::HIST_ACT_NUM[1 + s])?;
                    }
                }
            }
        }
        for num in &mut self.past_num {
            num[c!(HIST_MON_NUM, "lock_choice_known")] = 1.0;
        }
        for m in h.counters(self.ids) {
            let t = self.of_key(m.key)?;
            let rows = self.rows;
            let (cat, num) = (&mut self.past_cat[t], &mut self.past_num[t]);
            let ranged = |x: f64, i: usize| ranged(x, &L::HIST_MON_NUM[i]);
            let i = c!(HIST_MON_NUM, "protect_streak");
            num[i] = ranged(m.protect, i)?;
            num[c!(HIST_MON_NUM, "first_turn")] = b(m.first_turn);
            cat[c!(HIST_MON_CAT, "last_move")] = rows.past_move(m.last_move);
            num[c!(HIST_MON_NUM, "lock_choice_known")] = b(m.locks.choice.is_some());
            cat[c!(HIST_MON_CAT, "lock_choice_move")] = m.locks.choice.map_or(UNKNOWN, |x| rows.past_move(x));
            if let Some((mov, left)) = m.locks.encore {
                cat[c!(HIST_MON_CAT, "lock_encore_move")] = rows.past_move(mov);
                let i = c!(HIST_MON_NUM, "lock_encore_turns_left");
                num[i] = ranged(left, i)?;
            }
            if let Some((mov, left)) = m.locks.disable {
                cat[c!(HIST_MON_CAT, "lock_disable_move")] = rows.past_move(mov);
                let i = c!(HIST_MON_NUM, "lock_disable_turns_left");
                num[i] = ranged(left, i)?;
            }
            if let Some(left) = m.locks.taunt {
                let i = c!(HIST_MON_NUM, "lock_taunt_turns_left");
                num[i] = ranged(left, i)?;
            }
            if let Some((mov, last)) = m.locks.rampage {
                cat[c!(HIST_MON_CAT, "lock_rampage_move")] = rows.past_move(mov);
                num[c!(HIST_MON_NUM, "lock_rampage_turns_left")] = b(last); // its last turn is shown, or nothing is
                num[c!(HIST_MON_NUM, "lock_rampage_turns_shown")] = b(last);
            }
        }
        let mut time = |left: Left, i: usize, marked: bool| -> Result<(), String> {
            let c = &L::HIST_FIELD_NUM[i];
            match left {
                Some(x) => self.times[i] = ranged(x, c)?,
                None if !marked => return Err(format!("history: {} has no marker but is not known", c.name)),
                None => {}
            }
            if marked {
                self.times[i + 1] = b(left.is_some());
            }
            Ok(())
        };
        time(h.weather(), c!(HIST_FIELD_NUM, "weather_turns_left"), true)?;
        time(h.terrain(), c!(HIST_FIELD_NUM, "terrain_turns_left"), true)?;
        time(h.trick_room(), c!(HIST_FIELD_NUM, "trick_room_turns_left"), false)?;
        for rel in 0..2 {
            time(h.tailwind(rel), c!(HIST_FIELD_NUM, "own_tailwind_turns_left") + rel, false)?;
        }
        for i in 0..3 {
            time(Some(h.own_screen(i)), c!(HIST_FIELD_NUM, "own_reflect_turns_left") + i, false)?;
            time(h.screen(1, i), c!(HIST_FIELD_NUM, "opp_reflect_turns_left") + 2 * i, true)?;
        }
        Ok(())
    }

    // ---------------------------------------------------------------- names hidden, and the block

    fn hide_names(&mut self) {
        fn hide<const N: usize>(rows: impl IntoIterator<Item = impl std::ops::DerefMut<Target = [u16; N]>>, cols: &[Col]) {
            for mut row in rows {
                for (x, c) in row.iter_mut().zip(cols) {
                    if c.name_id && *x != 0 {
                        *x = HIDDEN as u16;
                    }
                }
            }
        }
        hide(&mut self.mon_cat, L::MON_CAT);
        hide(self.move_cat.iter_mut().flatten(), L::MOVE_CAT);
        hide(self.facts.iter_mut().map(|f| &mut f.cat), L::FACT_CAT);
        hide(self.options.iter_mut().flatten().map(|o| &mut o.0), L::SOPT_CAT);
        hide(&mut self.act_cat, L::HIST_ACT_CAT);
        hide(&mut self.past_cat, L::HIST_MON_CAT);
    }

    /// The block of wire.rs: its header, then the arrays in the order of their names.
    fn write(&self, hidden: bool, out: &mut Vec<u8>) {
        fn cat(out: &mut Vec<u8>, xs: &[u16]) {
            let from = out.len();
            out.resize(from + 2 * xs.len(), 0);
            out[from..].chunks_exact_mut(2).zip(xs).for_each(|(to, x)| to.copy_from_slice(&x.to_le_bytes()));
        }
        fn num(out: &mut Vec<u8>, xs: &[f32]) {
            let from = out.len();
            out.resize(from + 4 * xs.len(), 0);
            out[from..].chunks_exact_mut(4).zip(xs).for_each(|(to, x)| to.copy_from_slice(&x.to_le_bytes()));
        }
        out.extend_from_slice(wire::MAGIC);
        out.extend_from_slice(&wire::WIRE_VERSION.to_le_bytes());
        out.extend_from_slice(&(vespasian_encoder::SCHEMA_VERSION as u16).to_le_bytes());
        out.extend_from_slice(&self.rows.schema_id);
        out.extend_from_slice(&[hidden as u8, self.options[0].len() as u8, self.options[1].len() as u8, self.preview.len() as u8]);
        out.extend_from_slice(&(self.facts.len() as u16).to_le_bytes());
        out.extend_from_slice(&(self.joint.len() as u16).to_le_bytes());
        out.extend_from_slice(&(self.dropped.min(65_535) as u16).to_le_bytes());
        out.extend_from_slice(&self.n_moves);
        out.extend_from_slice(&[0, 0]);
        self.facts.iter().for_each(|f| cat(out, &f.cat));
        self.facts.iter().for_each(|f| num(out, &f.num));
        cat(out, &self.field_cat);
        num(out, &self.field_num);
        cat(out, self.act_cat.as_flattened());
        num(out, self.act_num.as_flattened());
        num(out, &self.times);
        cat(out, self.past_cat.as_flattened());
        num(out, self.past_num.as_flattened());
        cat(out, &self.turn_cat);
        num(out, &self.turn_num);
        cat(out, self.joint.as_flattened());
        cat(out, self.mon_cat.as_flattened());
        num(out, self.mon_num.as_flattened());
        cat(out, self.move_cat.as_flattened().as_flattened());
        num(out, self.move_num.as_flattened().as_flattened());
        cat(out, self.preview.as_flattened());
        self.options.iter().flatten().for_each(|o| cat(out, &o.0));
        self.options.iter().flatten().for_each(|o| num(out, &[o.1]));
    }
}

/// Whether the encoder's name of two options is the same.
fn alike(a: Slot, b: Slot) -> bool {
    match (a, b) {
        (Slot::Move { id: i, target: s, mega: m, .. }, Slot::Move { id: j, target: t, mega: n, .. }) =>
            i == j && s == t && m.is_some() == n.is_some(),
        _ => a == b,
    }
}

fn ranged(x: f64, c: &Col) -> Result<f32, String> {
    match c.range {
        Some((lo, hi)) if !(lo..=hi).contains(&x) => Err(format!("history: {} = {x} is outside its range [{lo}, {hi}]", c.name)),
        _ => Ok(x as f32),
    }
}

fn put_boosts(num: &mut [f32; MON_NUM], boosts: &Boosts) {
    for (i, x) in boosts.iter().enumerate() {
        num[c!(MON_NUM, "boost_atk") + i] = (*x as f64 / 6.0) as f32;
    }
}

fn put_volatiles(num: &mut [f32; MON_NUM], volatiles: &[Sym], ids: &Ids) {
    if volatiles.is_empty() {
        return;
    }
    let k = &ids.dex.known;
    let list = [k.substitute, k.confusion, k.taunt, k.encore, k.leechseed, k.yawn, k.disable, k.healblock, k.torment, k.focusenergy,
        k.saltcure];
    for v in volatiles {
        if let Some(i) = list.iter().position(|x| x == v) {
            num[c!(MON_NUM, "vol_substitute") + i] = 1.0;
        } else if let Some(n) = k.perish.iter().position(|x| x == v) {
            num[c!(MON_NUM, "vol_perish")] = min1(n as f64, 3.0);
        }
    }
}

impl Encoder {
    pub fn new(rows: Rows, ids: &mut Ids) -> Encoder {
        Encoder { rows, names: DICT.iter().map(|s| ids.id(s)).collect() }
    }

    /// Writes one decision's block to `out`.
    pub fn encode(&self, o: &Observer, obs: &Observation, legal: &Legal, facts: Option<&Facts>, hide_names: bool, ids: &Ids,
        out: &mut Vec<u8>) -> Result<(), String> {
        let mut x = Block { ids, rows: &self.rows, obs, closed: o.closed, details: Vec::with_capacity(TEAM), mon_cat: [[0; MON_CAT]; TOKENS],
            mon_num: [[0.0; MON_NUM]; TOKENS], move_cat: [[[0; MOVE_CAT]; MOVES]; TOKENS], move_num: [[[0.0; MOVE_NUM]; MOVES]; TOKENS],
            n_moves: [0; TOKENS], field_cat: [0; FIELD_CAT], field_num: [0.0; FIELD_NUM], facts: Vec::new(), dropped: 0,
            options: Default::default(), joint: Vec::with_capacity(legal.len()), preview: Vec::new(), turn_cat: [0; 2], turn_num: [0.0; 2],
            act_cat: [[0; ACT_CAT]; 8], act_num: [[0.0; ACT_NUM]; 8], past_cat: [[0; PAST_CAT]; TOKENS], past_num: [[0.0; PAST_NUM]; TOKENS],
            times: [0.0; TIMES] };
        x.check()?;
        for (i, m) in obs.own.iter().enumerate() {
            // (its own item and ability are always known)
            x.put_mon(i, m, &Details { item: m.item, item_p: 1.0, ability: m.ability, ability_p: 1.0, guesses: Vec::new() }, false)?;
        }
        for (i, m) in obs.opp.iter().enumerate() {
            let d = x.details(m)?;
            x.put_mon(TEAM + i, m, &d, o.t.sides[o.foe].mega_used)?;
            x.details.push(d);
        }
        x.put_field(o)?;
        if let Some(f) = facts {
            x.put_facts(f, &self.names)?;
        }
        x.put_options(legal)?;
        x.put_history(&o.history)?;
        if hide_names {
            x.hide_names();
        }
        x.write(hide_names, out);
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_arrays_are_written_in_the_encoders_order() {
        let names: Vec<_> = wire::tensor_order().iter().map(|t| t.name).collect();
        assert_eq!(names, ["fact_cat", "fact_num", "field_cat", "field_num", "hist_act_cat", "hist_act_num", "hist_field_num",
            "hist_mon_cat", "hist_mon_num", "hist_turn_cat", "hist_turn_num", "joint", "mon_cat", "mon_num", "move_cat", "move_num",
            "preview_opt", "sopt_cat", "sopt_num"]);
    }
}
