//! The core damage formula, ported from the pinned Showdown commit (24c80eefdadc02bbcac1d3a3e69c9f89dad244f7):
//! `BattleActions.getDamage` (sim/battle-actions.ts) and the Champions mod's `modifyDamage`
//! (data/mods/champions/scripts.ts, numerically the same as sim/battle-actions.ts's), with the pieces of
//! sim/pokemon.ts they call (`runImmunity`, `isGrounded`, `hasType`, `getTypes`, `runEffectiveness`,
//! `calculateStat`), sim/dex.ts's `getImmunity` / `getEffectiveness`, sim/battle.ts's `getCategory`, `modify`,
//! `randomizer`, `clampIntRange`, the spread flag set from the real target count (the Champions
//! `getMoveTargets` and sim/battle-actions.ts `trySpreadMoveHit`), and `hitStepAccuracy`'s accuracy.
//!
//! U4 ported the formula for attacks with no handler-table row present: every row that is present (rows.rs) and
//! not ported marks the answer 'not computed' with that row as the cause [C12], so no value is ever given for an
//! attack whose handlers are not ported. The handler units (U5-U8) port the rows into this formula at the events
//! Showdown runs them (U5: the conditions, through `Ctx` and handlers/mod.rs's events; see
//! handlers/conditions.rs). A row whose every event is about speed or order only (paralysis, Tailwind, Trick
//! Room, ...) does not block a damage answer unless the move's own port reads speed: Showdown runs those
//! handlers only through getStat('spe') / getActionSpeed, which no damage computation reaches otherwise.
//!
//! JavaScript arithmetic is reproduced exactly: every intermediate is a double, truncated where Showdown
//! truncates (`trunc` = `>>> 0`), and the 4096-based `modify` is arith.rs's port.
//!
//! The answer's lists: index i is the roll whose multiplier is 85 + i percent (Showdown's `random(16)` answering
//! 15 - i), without a critical hit (`rolls`) and with one forced (`crit_rolls`).

use crate::arith::{clamp_int_range, floor, modifier_f, modify_by, modify_f, randomizer, trunc, trunc_f, Chain};
use crate::battle::{self, has_hp, has_type, types_of};
use crate::dex::{self, MoveData, PHYSICAL, STATUS};
use crate::events::{Factor, Key, Steady};
use crate::handlers::abilities::{self, BoostId, StatUser};
use crate::handlers::items::{self, Focus};
use crate::handlers::{self, conditions, moves, Ev, H};
use crate::input::{opt_sym, ty, type_idx, Input, InputError, Mon, Stats, Sym};
use crate::planted::on as plant;
use crate::rows::{self, RowKind};
use crate::{Accuracy, DamageOut, Kind, Request, Rolls};

pub use crate::battle::{active_mon, side};

/// A stat other than HP.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum StatId {
    Atk,
    Def,
    Spa,
    Spd,
    Spe,
}

/// The move being used, as Showdown's ActiveMove carries it through the computation (U5): its id and data,
/// and the fields handlers may change (type, category, flags, ignoreAbility, infiltrates, an offensive stat
/// override).
#[derive(Clone, Debug)]
pub struct ActiveMove {
    pub id: Sym,
    pub data: &'static MoveData,
    pub type_idx: i32,
    pub category: u8,
    pub flags: u64,
    pub ignore_ability: bool,
    pub infiltrates: bool,
    pub override_offensive_stat: Option<StatId>,
    /// the fields the ability handlers set (U7: typeChangerBoosted, hasSheerForce, ignoreEvasion, Scrappy's
    /// ignoreImmunity, Parental Bond's multihitType, Flash Fire's accuracy = true)
    pub abil: abilities::MoveState,
    /// (U8) the ActiveMove's basePower, accuracy (-1 for `true`) and target (index into dex::TARGETS), which move
    /// handlers change before damage (Weather Ball, Terrain Pulse, Fling, Pollen Puff; Thunder, Hurricane,
    /// Blizzard; Expanding Force); the move's data extras (moves::MoveExtra) when it has any
    pub base_power: i64,
    pub accuracy: i32,
    pub target: u8,
    pub extra: Option<&'static moves::MoveExtra>,
}

/// One damage computation in progress (U5): the input, who attacks whom, the move, the attacker's status after
/// ModifyMove (Freeze thaws), and whether this value is a critical hit. Added in U7: `attacker` / `target` are the
/// Pokémon as the move's preparation left them (Stance Change's forme, Protean's type, a TryHit heal or stat
/// raise), the hit number (move.hit) and the stored type effectiveness (moveHit.typeMod, which modifyDamage stores
/// before the ModifyDamage event).
pub struct Ctx<'a> {
    pub input: &'a Input,
    pub att: (usize, usize),
    pub tgt: (usize, usize),
    pub attacker: &'a Mon,
    pub target: &'a Mon,
    pub mv: ActiveMove,
    pub att_status: Sym,
    pub crit: bool,
    /// which hit of a multi-hit move (Showdown's move.hit, 1-based; 1 otherwise) (U7, U8)
    pub hit: i32,
    /// the clamped type-effectiveness exponent modifyDamage stores for the hit (`target.getMoveHitData(move)
    /// .typeMod`), set before the rolls; the ModifyDamage handlers read it (U6: Expert Belt, the resist berries)
    pub type_mod: i64,
}

/// The cause when a side other than the viewer's may hold a disguised Pokémon (3.12c, C12).
pub const CAUSE_ILLUSION: &str = "a possibly disguised Pokemon (Illusion) on the opponent's side [C12]";
/// The cause when the attacker's or the target's stats are not in the input (an opponent's hidden spread; the
/// probability unit computes those facts over the spread guesses).
pub const CAUSE_STATS_UNKNOWN: &str = "the attacker's or the target's stats are not known (hidden spread)";

fn tr(x: f64) -> f64 {
    trunc_f(x, 0) as f64
}

/// The blocking rule for one damage computation: rows about speed only are skipped unless the move reads speed.
struct Rows {
    speed_matters: bool,
}

impl Rows {
    fn blocking(&self, kind: RowKind, id: Sym) -> Option<String> {
        if !rows::may_block(kind, id, self.speed_matters) {
            return None;
        }
        rows::blocking_cause(kind, id)
    }

    fn condition(&self, id: Sym) -> Option<String> {
        if !rows::may_block_condition(id, self.speed_matters) {
            return None;
        }
        for kind in [RowKind::Condition, RowKind::Move, RowKind::Ability, RowKind::Item] {
            if let Some(c) = self.blocking(kind, id) {
                return Some(c);
            }
        }
        None
    }
}

/// The first row present in this computation that is neither ported nor reviewed as not affecting it, as the
/// 'not computed' cause. Looks at the move, then every Pokémon on the field (attacker, target, then the others):
/// ability, item, status, volatiles and species condition; then the field (weather, terrain, pseudo-weathers) and
/// both sides' conditions.
fn blocking_row(input: &Input, req: &Request, clear: bool) -> Option<String> {
    let speed_matters = rows::move_reads_speed(req.move_id);
    let rows = Rows { speed_matters };
    if let Some(c) = rows.blocking(RowKind::Move, req.move_id) {
        return Some(c);
    }
    if clear {
        return None;
    }
    present_row(input, req, &rows)
}

/// Whether no row on this input blocks a computation, whatever the move and even if speed matters.
pub fn rows_clear(input: &Input) -> bool {
    present_row(input, &Request { attacker: (0, 0), target: (0, 0), move_id: Sym::EMPTY, hit: 1 }, &Rows { speed_matters: true }).is_none()
}

/// `blocking_row` but for the move.
fn present_row(input: &Input, req: &Request, rows: &Rows) -> Option<String> {
    let first = [Some(req.attacker), if req.target == req.attacker { None } else { Some(req.target) }];
    let others = battle::slots(input).filter(|x| *x != req.attacker && *x != req.target);
    for (s, pos) in first.into_iter().flatten().chain(others) {
        let m = match active_mon(input, s, pos) {
            Some(m) => m,
            None => continue,
        };
        if let Some(c) = rows.blocking(RowKind::Ability, m.ability) {
            return Some(c);
        }
        if let Some(c) = rows.blocking(RowKind::Item, m.item) {
            return Some(c);
        }
        if let Some(c) = rows.condition(m.status) {
            return Some(c);
        }
        for v in &m.volatiles {
            if let Some(c) = rows.condition(v.id) {
                return Some(c);
            }
        }
        for sp in [m.species_id, m.base_species_id] {
            if let Some(c) = rows.blocking(RowKind::Condition, sp) {
                return Some(c);
            }
        }
    }
    let f = &input.field;
    for id in [f.weather, f.terrain] {
        if let Some(c) = rows.condition(id) {
            return Some(c);
        }
    }
    for p in &f.pseudo_weather {
        if let Some(c) = rows.condition(p.id) {
            return Some(c);
        }
    }
    for s in 0..2 {
        for c in &side(input, s).conditions {
            if let Some(c) = rows.condition(c.id) {
                return Some(c);
            }
        }
    }
    None
}

/// `Pokemon.runImmunity(move)` for the move's type: no NegateImmunity handler is ported (each one is a row), so
/// Ground goes through `isGrounded` (Gravity grounds everyone; Flying-type targets are not grounded) and every
/// other type through `Dex.getImmunity` (a defending type that takes no damage from it).
/// `immune` for the move ports (Substitute's own getDamage, U8).
pub fn immune_pub(ctx: &Ctx) -> bool {
    immune(ctx)
}

fn immune(ctx: &Ctx) -> bool {
    if plant(17) {
        return false;
    }
    let mv = &ctx.mv;
    if mv.data.ignore_immunity {
        return false; // runImmunity: move.ignoreImmunity === true returns true (status moves by default)
    }
    if abilities::ignores_immunity(ctx) {
        return false; // Scrappy's move.ignoreImmunity[type] (U7)
    }
    if mv.type_idx < 0 {
        return false; // '???': runImmunity returns true
    }
    let target = ctx.target;
    if mv.type_idx == type_idx!("Ground") {
        if plant(18) {
            return false;
        }
        if plant(39) && battle::has_pseudo_weather(ctx.input, crate::input::ids::GRAVITY) {
            let flying = ty!("Flying");
            return has_type(target, flying);
        }
        // notImmune = isGrounded(negateImmunity = false); Levitate's null is falsy
        let suppressing = ctx.mv.ignore_ability;
        return battle::is_grounded(ctx.input, target, false, suppressing) != Some(true);
    }
    for t in types_of(target, true, plant(22)) {
        if let Some(d) = dex::type_index(t) {
            if dex::DAMAGE_TAKEN[d][mv.type_idx as usize] == 3 {
                return true;
            }
        }
    }
    false
}

/// `Pokemon.runEffectiveness(move)`: per defending type, `Dex.getEffectiveness` (+1 weak, -1 resists, 0
/// otherwise or for a type the chart does not list), then the Effectiveness event (Delta Stream), summed.
fn effectiveness(ctx: &Ctx) -> Result<i64, String> {
    let mv = &ctx.mv;
    let mut total = 0;
    // which handlers are present does not depend on the type
    let handlers = handlers::listeners(ctx, Ev::Effectiveness(Sym::EMPTY))?;
    for t in types_of(ctx.target, true, plant(22)) {
        let mut type_mod = 0;
        if mv.type_idx >= 0 {
            if let Some(d) = dex::type_index(t) {
                type_mod = match dex::DAMAGE_TAKEN[d][mv.type_idx as usize] {
                    1 => 1,
                    2 => -1,
                    _ => 0,
                };
            }
        }
        // the move's own onEffectiveness (singleEvent, U8: Flying Press, Freeze-Dry), then the Effectiveness event
        let type_mod = moves::effectiveness_single(ctx, t, type_mod);
        let ev = Ev::Effectiveness(t);
        total += crate::events::run_numeric(&handlers, type_mod, |h, v, c| handlers::apply(ctx, ev, h, v, c))?;
    }
    Ok(if plant(11) { -total } else { total })
}

/// `Pokemon.runImmunity(move)` on the target as this computation sees it (Disguise's handlers ask it; U7).
pub fn immune_to_move(ctx: &Ctx) -> bool {
    immune(ctx)
}

/// The attack or defence number of one hit: `Pokemon.calculateStat(stat, boost, 1)`, of the attacker or of the target.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct StatNumber {
    /// whose stat: the target's (the defence, and Foul Play's attack), else the attacker's
    pub of_target: bool,
    /// the stored stat read: Wonder Room swaps the stored Def and Sp. Def before anything else
    pub stored: StatId,
    /// after the critical hit's rule and the ModifyBoost event (Unaware, U7)
    boost: i32,
    /// what `calculate_stat` gave for this hit
    value: i64,
}

impl StatNumber {
    fn new(ctx: &Ctx, stats: &Stats, of_target: bool, stat: StatId, boost: i32) -> Self {
        let stored = match stat {
            StatId::Def if conditions::wonder_room_swap(ctx.input) => StatId::Spd,
            StatId::Spd if conditions::wonder_room_swap(ctx.input) => StatId::Def,
            s => s,
        };
        crate::track::note(stats, stored); // (U11) for the hidden-spread guesses (track.rs)
        StatNumber { of_target, stored, boost, value: calculate_stat(stats, stored, boost) }
    }

    /// The number when the target (or the attacker) has these stats instead.
    fn with(&self, of_target: bool, stats: &Stats) -> i64 {
        if self.of_target == of_target { calculate_stat(stats, self.stored, self.boost) } else { self.value }
    }
}

fn calculate_stat(stats: &Stats, stored: StatId, boost: i32) -> i64 {
    let stored = match stored {
        StatId::Atk => stats.atk,
        StatId::Def => stats.def,
        StatId::Spa => stats.spa,
        StatId::Spd => stats.spd,
        StatId::Spe => stats.spe,
    } as i64;
    const TABLE: [f64; 7] = [1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0];
    let mut b = boost.clamp(-6, 6);
    if plant(15) && b > 0 && b < 6 {
        b += 1;
    }
    let value = if b >= 0 {
        floor(stored as f64 * TABLE[b as usize])
    } else if plant(16) {
        floor(stored as f64 * TABLE[(-b) as usize])
    } else {
        floor(stored as f64 / TABLE[(-b) as usize])
    };
    modify_f(value, 1.0, 1.0)
}

/// `Pokemon.getStat(stat, unboosted, unmodified)` for Atk, Def, Sp. Atk and Sp. Def with `unmodified` (Shell
/// Side Arm, U8): the stored stat itself (Wonder Room does not swap it here: "Download ignores Wonder Room's
/// effect"), with the other defense's stage under Wonder Room, and no ModifyBoost event; no `modify` either.
/// Speed goes to the speed port (U9); stat modifiers (unmodified = false) for the other stats are not ported (an error).
pub fn get_stat(ctx: &Ctx, holder: &Mon, stat: StatId, unboosted: bool, unmodified: bool) -> Result<i64, String> {
    if stat == StatId::Spe {
        // U9: Speed is the speed port's (speed.rs), for the attacker or the target as the move's preparation left
        // them; only the full getStat('spe') (boosts and modifiers) is ported
        if unboosted || unmodified {
            return Err("getStat('spe') without boosts or modifiers is not ported (no move port reads it)".to_string());
        }
        let s = if std::ptr::eq(holder, ctx.attacker) {
            ctx.att.0
        } else if std::ptr::eq(holder, ctx.target) {
            ctx.tgt.0
        } else {
            return Err("getStat('spe') of a Pokemon other than the attacker or the target is not ported".to_string());
        };
        return crate::speed::stat_of(ctx.input, s, holder, true);
    }
    if !unmodified {
        return Err("getStat with stat modifiers is not ported yet (no move port reads it)".to_string());
    }
    let stats = holder.stats.as_ref().ok_or_else(|| CAUSE_STATS_UNKNOWN.to_string())?;
    crate::track::note_other(stats, stat); // (U11) see track.rs
    let stored = match stat {
        StatId::Atk => stats.atk,
        StatId::Def => stats.def,
        StatId::Spa => stats.spa,
        StatId::Spd => stats.spd,
        StatId::Spe => stats.spe,
    } as f64;
    let boost_stat = if conditions::wonder_room_swap(ctx.input) {
        match stat {
            StatId::Def => StatId::Spd,
            StatId::Spd => StatId::Def,
            s => s,
        }
    } else {
        stat
    };
    if unboosted {
        return Ok(stored as i64);
    }
    const TABLE: [f64; 7] = [1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0];
    let b = moves::boost_of(holder, boost_stat).clamp(-6, 6);
    Ok(if b >= 0 { (stored * TABLE[b as usize]).floor() } else { (stored / TABLE[(-b) as usize]).floor() } as i64)
}

/// Whether the move hits more than one target (the spread flag): the Champions `getMoveTargets` target count
/// for the move's target type (a commanding Pokémon is left out), more than one and no smartTarget.
fn spread_hit(ctx: &Ctx) -> bool {
    let input = ctx.input;
    let (s, pos) = ctx.att;
    let foes_alive = (0..side(input, 1 - s).active.len())
        .filter_map(|p| active_mon(input, 1 - s, p))
        .filter(|m| has_hp(m) && !conditions::commanding(m))
        .count();
    if ctx.mv.extra.map_or(false, |e| e.smart_target) {
        return false; // `targets.length > 1 && !move.smartTarget` (U8)
    }
    let count = match dex::TARGETS[ctx.mv.target as usize] {
        "allAdjacentFoes" => foes_alive,
        "allAdjacent" => {
            let allies = (0..side(input, s).active.len())
                .filter(|&p| p != pos)
                .filter_map(|p| active_mon(input, s, p))
                .filter(|m| has_hp(m) && !m.fainted && !conditions::commanding(m))
                .count();
            allies + foes_alive
        }
        _ => 1,
    };
    count > 1
}

/// `hitStepAccuracy`'s accuracy for one target: the one-hit-KO branch (U8: `moves::ohko_accuracy`), else the
/// move's accuracy through the ModifyAccuracy event (Gravity), then the attacker's accuracy and the target's
/// evasion stages (unless the move ignores evasion, U8); no roll (`true`) for a move that always hits, Toxic used by
/// a Poison type (U8) and a status move that targets its user; else the Accuracy event (U8: `moves::accuracy_event`).
fn accuracy(ctx: &Ctx) -> Result<Accuracy, String> {
    let mv = &ctx.mv;
    let acc: Option<f64> = if let Some(o) = moves::ohko_accuracy(ctx) {
        match o {
            None => return Ok(Accuracy::NeverHits),
            Some(a) => Some(a as f64),
        }
    } else if mv.accuracy < 0 || mv.abil.accuracy_true {
        // move.accuracy true (the data's, or Flash Fire's TryHit, U7): the ModifyAccuracy handlers leave a
        // non-number alone, no stages apply, and every Accuracy handler keeps true
        None
    } else {
        let acc = handlers::run(ctx, Ev::ModifyAccuracy, mv.accuracy as i64)? as f64;
        // the ModifyBoost event on the attacker's stages, then on the target's unless move.ignoreEvasion (Unaware;
        // Keen Eye and Illuminate set ignoreEvasion, U7; Darkest Lariat and Sacred Sword have it in their data, U8)
        let acc_boost = abilities::modify_boost(ctx, StatUser::Attacker, BoostId::Accuracy, ctx.attacker.boosts.accuracy);
        let mut boost = clamp_int_range(acc_boost as i64, Some(-6), Some(6));
        if !plant(19) && !mv.abil.ignore_evasion && !mv.extra.map_or(false, |e| e.ignore_evasion) {
            let evasion = abilities::modify_boost(ctx, StatUser::Target, BoostId::Evasion, ctx.target.boosts.evasion);
            boost = clamp_int_range(boost - evasion as i64, Some(-6), Some(6));
        }
        Some(if boost > 0 {
            tr(acc * (3 + boost) as f64 / 3.0)
        } else if boost < 0 {
            tr(acc * 3.0 / (3 - boost) as f64)
        } else {
            acc
        })
    };
    let toxic = mv.id == crate::input::ids::TOXIC
        && has_type(ctx.attacker, ty!("Poison"));
    let self_status = dex::TARGETS[mv.target as usize] == "self" && mv.category == STATUS
        && !battle::is_semi_invulnerable(ctx.target);
    if toxic || self_status {
        return Ok(Accuracy::AlwaysHits);
    }
    // the Accuracy event: every handler returns true or nothing (No Guard, U7; Glaive Rush, Minimize, Lock-On, U8)
    if acc.is_some() && abilities::accuracy_event(ctx) {
        return Ok(Accuracy::AlwaysHits);
    }
    moves::accuracy_event(ctx, acc)
}

/// The WeatherModifyDamage priority event's modifier: Mega Sol (priority 1, the attacker's ability) stops it with
/// Sunny Day's handler; otherwise the weather's own (U7).
fn weather_modifier(ctx: &Ctx) -> Option<i64> {
    let chain = match abilities::mega_sol_weather(ctx) {
        Some(c) if !plant(321) => Some(c),
        _ => conditions::weather_modify_damage(ctx),
    };
    chain.map(|c| c.modifier_4096())
}

/// `runEvent('CriticalHit', target, null, move)` once the critical hit is forced: false stops it (U7).
fn critical_hit_event(ctx: &Ctx) -> bool {
    abilities::critical_hit(ctx)
}

/// The ModifyBoost key of a stat calculateStat reads (never speed here).
fn boost_id(stat: StatId) -> BoostId {
    match stat {
        StatId::Atk => BoostId::Atk,
        StatId::Def => BoostId::Def,
        StatId::Spa => BoostId::Spa,
        StatId::Spd | StatId::Spe => BoostId::Spd,
    }
}

/// One numeric event of a hit, for any number of values (one per critical-hit state, or one per roll).
enum Event {
    /// every handler does the same to every value
    Steady(Steady),
    /// the handlers run on each value, in every order they can run in
    Ordered(Vec<(Key, H)>, Vec<Vec<usize>>),
}

impl Event {
    fn new(ctx: &Ctx, ev: Ev) -> Result<Self, String> {
        let handlers = handlers::listeners(ctx, ev)?;
        let steady = handlers.iter().all(|(_, h)| h.steady());
        let run = |h: &H, v, c: &mut Chain| handlers::apply(ctx, ev, h, v, c);
        if steady && handlers.len() <= 1 {
            // the only order there is (nearly every event): no lists to build
            if let Some(s) = Steady::new(&handlers, &[&[0][..handlers.len()]], run) {
                return Ok(Event::Steady(s));
            }
        }
        let orders = if handlers.is_empty() { Vec::new() } else { crate::events::handler_orders(&handlers)? };
        let steady = if steady { Steady::new(&handlers, &orders, run) } else { None };
        Ok(match steady {
            Some(s) => Event::Steady(s),
            None => Event::Ordered(handlers, orders),
        })
    }

    fn apply(&self, ctx: &Ctx, ev: Ev, value: i64) -> Result<i64, String> {
        match self {
            Event::Steady(s) => s.apply(value),
            Event::Ordered(handlers, orders) => {
                crate::events::run_ordered(handlers, orders, value, |h, v, c| handlers::apply(ctx, ev, h, v, c))
            }
        }
    }

    fn factor(&self) -> Option<Factor> {
        match self {
            Event::Steady(s) => s.only(),
            Event::Ordered(..) => None,
        }
    }
}

/// The steps of getDamage and modifyDamage for one critical-hit state that read neither the attack and defence numbers
/// nor the roll: everything but the two stats, their events and the ModifyDamage event. The full computation
/// (`values`) and its repeats with other stats (`Formula`) both run them.
#[derive(Clone, Copy, Debug, PartialEq)]
struct Steps {
    /// the level's factor times the base power (after the BasePower event)
    power: f64,
    crit: bool,
    /// the modifier of the spread reduction, or of Parental Bond's second hit
    reduction: Option<i64>,
    spread_hit: bool,
    weather: Option<i64>,
    /// the same-type bonus as `modify_by` takes it (None: the move's type is '???')
    stab: Option<i64>,
    type_mod: i64,
    burn: bool,
    bypass_protect: bool,
    helping_hand: bool,
}

impl Steps {
    /// `power`: the base power after the BasePower event.
    fn new(ctx: &Ctx, power: i64, spread_hit: bool) -> Self {
        let level_factor = tr(2.0 * ctx.attacker.level as f64 / 5.0 + 2.0);
        let reduction = if spread_hit && !plant(6) && !plant(7) {
            Some(modifier_f(if plant(24) { 0.5 } else { 0.75 }, 1.0))
        } else if !spread_hit && ctx.mv.abil.parental_bond && ctx.hit > 1 {
            // Parental Bond's second hit (move.multihitType 'parentalbond', move.hit > 1; U7)
            Some(modifier_f(0.25, 1.0))
        } else {
            None
        };
        let stab = if ctx.mv.type_idx >= 0 {
            let ty = dex::type_sym(ctx.mv.type_idx as usize);
            let same = types_of(ctx.attacker, true, plant(22)).any(|t| t == ty) && !plant(9);
            let s = if !same { 1.0 } else if plant(8) { 2.0 } else { 1.5 };
            // the ModifySTAB event (Adaptability, U7)
            Some(modifier_f(abilities::modify_stab(ctx, s), 1.0))
        } else {
            None
        };
        Steps {
            power: level_factor * power as f64,
            crit: ctx.crit,
            reduction,
            spread_hit,
            weather: weather_modifier(ctx),
            stab,
            type_mod: ctx.type_mod,
            burn: conditions::burn(ctx),
            bypass_protect: conditions::bypass_protect(ctx),
            helping_hand: battle::has_volatile(ctx.attacker, crate::input::ids::HELPINGHAND),
        }
    }

    fn weather(&self, d: i64) -> i64 {
        self.weather.map_or(d, |m| modify_by(d, m))
    }

    /// The value before the randomizer: getDamage's base damage, then modifyDamage's spread reduction, weather and
    /// critical hit. `attack` and `defense` are the numbers after their events.
    fn before_roll(&self, attack: i64, defense: i64) -> i64 {
        let product = tr(self.power * attack as f64);
        let defense = defense as f64;
        let over_def = if plant(21) { (product / defense).ceil() } else { tr(product / defense) };
        let base_damage = if plant(14) { (over_def / 50.0).ceil() } else { tr(over_def / 50.0) };
        let mut d = if plant(13) { base_damage } else { base_damage + 2.0 } as i64;
        if let Some(m) = self.reduction {
            d = modify_by(d, m);
        }
        if !plant(28) {
            d = self.weather(d);
        }
        if self.crit && !plant(2) && !plant(23) {
            d = trunc_f(d as f64 * self.crit_multiplier(), 0);
        }
        d
    }

    fn crit_multiplier(&self) -> f64 {
        if plant(3) { 2.0 } else { 1.5 }
    }

    /// The value after the randomizer.
    fn randomized(&self, before: i64, roll: u8) -> i64 {
        let d = match self.stab {
            Some(s) if plant(10) => modify_by(before, s),
            _ => before,
        };
        randomizer(d, if plant(1) && roll < 15 { roll + 1 } else { roll })
    }

    /// From the randomizer to the ModifyDamage event.
    fn to_event(&self, randomized: i64) -> i64 {
        let mut d = randomized;
        if self.crit && plant(23) {
            d = trunc_f(d as f64 * self.crit_multiplier(), 0);
        }
        if self.spread_hit && plant(7) {
            d = modify_f(d, 0.75, 1.0);
        }
        if plant(28) {
            d = self.weather(d);
        }
        // each step doubles the value, or halves it and truncates
        let apply_type = |d: i64| if self.type_mod >= 0 { d << self.type_mod } else { trunc(d, 0) >> -self.type_mod };
        if plant(12) {
            d = apply_type(d);
        }
        if !plant(10) {
            if let Some(s) = self.stab {
                d = modify_by(d, s);
            }
        }
        if !plant(12) {
            d = apply_type(d);
        }
        if self.burn {
            d = modify_f(d, 0.5, 1.0);
        }
        if plant(38) && self.helping_hand {
            d = modify_f(d, 1.5, 1.0);
        }
        d
    }

    /// From the ModifyDamage event to the end: the Champions bypassProtect reduction (conditions::bypass_protect), at
    /// least 1, 16 bits.
    fn from_event(&self, mut d: i64) -> i64 {
        if self.bypass_protect {
            d = modify_f(d, 0.25, 1.0);
        }
        if d == 0 && !plant(20) {
            return 1;
        }
        trunc(d, 16)
    }

    /// Each roll's value. Nothing after the randomizer reads the roll itself, so rolls next to each other that the
    /// randomizer gives the same value (a small hit) share one result.
    fn all_rolls(&self, before: i64, event: impl Fn(i64) -> Result<i64, String>) -> Result<Rolls, String> {
        let mut out = [0; 16];
        let mut last = None;
        for roll in 0..16u8 {
            let r = self.randomized(before, roll);
            let v = match last {
                Some((l, v)) if l == r => v,
                _ => self.from_event(event(self.to_event(r))?),
            };
            last = Some((r, v));
            out[roll as usize] = v;
        }
        Ok(Rolls::of(out))
    }
}

/// One critical-hit state of a computed hit, ready to be repeated with other stats of the attacker or the target. Only
/// a hit whose three events (on the attack, the defence and the damage) do the same to every value has one: then
/// nothing else in the hit reads the two numbers, and no value can make it an error.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Formula {
    steps: Steps,
    pub attack: StatNumber,
    pub defense: StatNumber,
    attack_event: Factor,
    defense_event: Factor,
    damage_event: Factor,
    /// up to this value before the randomizer, a higher roll never gives a lower value (nothing reaches 16 bits)
    rising: f64,
}

/// Both critical-hit states of a computed hit (without, with), and its damage step on the target's HP and max HP.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Formulas {
    pub states: [Formula; 2],
    pub plan: DealtPlan,
    pub target_hp: (Option<i32>, Option<i32>),
}

impl Formula {
    fn new(steps: Steps, attack: StatNumber, defense: StatNumber, events: [&Event; 3]) -> Option<Self> {
        let [attack_event, defense_event, damage_event] = [events[0].factor()?, events[1].factor()?, events[2].factor()?];
        let stab = steps.stab.map_or(1.0, |s| s as f64 / 4096.0);
        // the steps after the randomizer never raise a value by more than this, their rounding aside (the rest of the
        // 16 bits is for it, and for the planted steps moved there)
        let most = stab.max(1.0) * (1i64 << steps.type_mod.max(0)) as f64 * damage_event.most();
        Some(Formula { steps, attack, defense, attack_event, defense_event, damage_event, rising: 16384.0 / most })
    }

    fn before_roll(&self, of_target: bool, stats: &Stats) -> i64 {
        let attack = self.attack_event.apply(self.attack.with(of_target, stats));
        let defense = self.defense_event.apply(self.defense.with(of_target, stats));
        self.steps.before_roll(attack, defense)
    }

    fn after_roll(&self, before: i64) -> Rolls {
        self.steps.all_rolls(before, |d| Ok(self.damage_event.apply(d))).expect("no value is an error")
    }

    /// The hit's 16 values when its target (`of_target`) or its attacker has these stats.
    pub fn rolls(&self, of_target: bool, stats: &Stats) -> Rolls {
        self.after_roll(self.before_roll(of_target, stats))
    }

    /// The lowest and the highest value over every spread of the Pokémon whose stats are these at the least and at the most:
    /// a stronger attack, a weaker defence and a higher roll never give less. None when that can't be told from the two.
    pub fn span(&self, of_target: bool, low: &Stats, high: &Stats) -> Option<[i64; 2]> {
        if self.attack.of_target == self.defense.of_target && self.attack.stored == self.defense.stored {
            return None;
        }
        let before = |attack: &Stats, defense: &Stats| {
            let attack = self.attack_event.apply(self.attack.with(of_target, attack));
            let defense = self.defense_event.apply(self.defense.with(of_target, defense));
            // (a product of 32 bits or more is cut)
            (self.steps.power * attack as f64 <= u32::MAX as f64).then(|| self.steps.before_roll(attack, defense))
        };
        let (least, most) = (before(low, high)?, before(high, low)?);
        (most as f64 <= self.rising).then(|| [self.at_roll(least, 0), self.at_roll(most, 15)])
    }

    fn at_roll(&self, before: i64, roll: u8) -> i64 {
        self.steps.from_event(self.damage_event.apply(self.steps.to_event(self.steps.randomized(before, roll))))
    }

    /// The lowest and the highest of them.
    pub fn ends(&self, of_target: bool, stats: &Stats) -> [i64; 2] {
        let before = self.before_roll(of_target, stats);
        if before as f64 > self.rising {
            let all = self.after_roll(before);
            return [all.iter().copied().min().unwrap(), all.iter().copied().max().unwrap()];
        }
        [0, 15].map(|roll| self.at_roll(before, roll))
    }
}

fn answer(kind: Kind, acc: Option<Accuracy>) -> DamageOut {
    DamageOut {
        kind,
        rolls: Rolls::NONE,
        crit_rolls: Rolls::NONE,
        type_mod: None,
        accuracy: acc,
        not_computed: None,
        dealt: Rolls::NONE,
        crit_dealt: Rolls::NONE,
        dealt_plan: None,
        formulas: None,
    }
}

/// One damage answer (see lib.rs `damage_packed`).
pub fn damage(input: &Input, extra: &[String], req: &Request) -> Result<DamageOut, InputError> {
    timed(input, extra, req, false, false)
}

/// `damage` for a caller that repeats the hit with other stats (hidden.rs): an answer with `formulas` leaves its lists
/// of values out.
/// `clear`: `rows_clear` of this input, asked once for its many hits.
pub fn damage_formulas(input: &Input, extra: &[String], req: &Request, clear: bool) -> Result<DamageOut, InputError> {
    timed(input, extra, req, true, clear)
}

fn timed(input: &Input, extra: &[String], req: &Request, formulas_only: bool, clear: bool) -> Result<DamageOut, InputError> {
    if !cost::on() {
        return damage_inner(input, extra, req, formulas_only, clear);
    }
    let t0 = std::time::Instant::now();
    let out = damage_inner(input, extra, req, formulas_only, clear);
    cost::add_damage(t0.elapsed().as_nanos() as u64);
    out
}

/// (U12, check 3.7) Time counters for the cost split the plan asks for (modifiers vs the batched rolls). Off unless
/// the bench switches them on (`set`); they only read the clock and never change a value.
pub mod cost {
    use std::sync::atomic::{AtomicBool, AtomicU64, Ordering::Relaxed};
    static ON: AtomicBool = AtomicBool::new(false);
    static DAMAGE_NS: AtomicU64 = AtomicU64::new(0);
    static ROLLS_NS: AtomicU64 = AtomicU64::new(0);
    static EVALS: AtomicU64 = AtomicU64::new(0);
    pub fn on() -> bool {
        ON.load(Relaxed)
    }
    pub fn set(v: bool) {
        ON.store(v, Relaxed);
    }
    pub fn add_damage(ns: u64) {
        DAMAGE_NS.fetch_add(ns, Relaxed);
        EVALS.fetch_add(1, Relaxed);
    }
    pub fn add_rolls(ns: u64) {
        ROLLS_NS.fetch_add(ns, Relaxed);
    }
    /// [nanoseconds in damage computations, of which in the roll loops and the values after the damage step,
    /// computations] since the last take; resets them.
    pub fn take() -> [u64; 3] {
        [DAMAGE_NS.swap(0, Relaxed), ROLLS_NS.swap(0, Relaxed), EVALS.swap(0, Relaxed)]
    }
}

fn damage_inner(input: &Input, extra: &[String], req: &Request, formulas_only: bool, clear: bool) -> Result<DamageOut, InputError> {
    let attacker = active_mon(input, req.attacker.0, req.attacker.1)
        .ok_or_else(|| InputError(format!("request attacker slot {:?} is empty", req.attacker)))?;
    let target = active_mon(input, req.target.0, req.target.1)
        .ok_or_else(|| InputError(format!("request target slot {:?} is empty", req.target)))?;
    let mv = dex::move_data(req.move_id)
        .ok_or_else(|| InputError(format!("move {} is not in the pinned data", req.move_id.text(extra))))?;

    // the viewer's opponent may hold a disguised Pokémon: the player cannot know what it is [C12]. Every fact is
    // then 'not computed', a hit between the viewer's own Pokémon too (changed after formal run 2, 3.2 seed
    // 2952512504, game cg36: Zoroark-Hisui shown as an Alakazam that had fainted in the other slot, so the state
    // reader's input held one live "Alakazam" in both slots and Icy Wind into the attacker's own ally took the
    // spread 0.75x that Showdown, with one foe standing, does not apply). The opponent's side reaches a hit between
    // the viewer's own Pokémon through the number of foes standing (spread moves) and through the foes' abilities
    // and items (Fairy Aura, the Ruin abilities, Cloud Nine, Unnerve...), and a disguise shows the imitated
    // Pokémon's. The production fact path (facts.rs) never asks for such a hit and marks every fact under the
    // flag already; this makes the calculator's own answer say the same.
    let viewer = input.side.text(extra);
    let opp = if viewer == "p1" { 1 } else if viewer == "p2" { 0 } else {
        return Err(InputError(format!("input side {}", viewer)));
    };
    if side(input, opp).illusion {
        return Ok(DamageOut::not_computed(CAUSE_ILLUSION));
    }
    if let Some(cause) = blocking_row(input, req, clear) {
        return Ok(DamageOut::not_computed(&cause));
    }
    let mv0 = ActiveMove {
        id: req.move_id,
        data: mv,
        type_idx: mv.type_idx,
        category: mv.category,
        flags: mv.flags,
        ignore_ability: false,
        infiltrates: false,
        override_offensive_stat: None,
        abil: abilities::MoveState::default(),
        base_power: mv.base_power as i64,
        accuracy: mv.accuracy,
        target: mv.target,
        extra: moves::extra(req.move_id),
    };
    // prepareMove (the reference's, candidate A's), step by step; each step that changes the attacker or the
    // target hands a changed copy to the next (U7; the move steps U8; put in one order at the U6-U8 merge)
    // 1. the move's own singleEvent ModifyType and ModifyMove (U8); runEvent('ModifyType'): the attacker's
    //    abilities (priority -1 and up), then Electrify's volatile (priority -2); runEvent('ModifyMove'): the
    //    conditions, Throat Chop's volatile, then the attacker's abilities
    let (formed, moved, changed, hit);
    let mut ctx = Ctx { input, att: req.attacker, tgt: req.target, attacker, target, mv: mv0, att_status: attacker.status, crit: false,
        hit: req.hit, type_mod: 0 };
    ctx.mv.override_offensive_stat = moves::offensive_stat(&ctx);
    if let Err(cause) = moves::modify_type_and_move(&mut ctx) {
        return Ok(DamageOut::not_computed(&cause));
    }
    abilities::modify_type(&mut ctx);
    moves::modify_type_event(&mut ctx);
    if !conditions::modify_move(&mut ctx) || !moves::modify_move_event(&mut ctx) {
        return Ok(answer(Kind::Cannot, Some(Accuracy::NeverHits)));
    }
    formed = match abilities::modify_move(&mut ctx) {
        Ok(a) => a,
        Err(cause) => return Ok(DamageOut::not_computed(&cause)),
    };
    ctx.attacker = formed.as_deref().unwrap_or(ctx.attacker);
    //    then the move's own singleEvent TryMove (Electro Shot in rain raises its user's Sp. Atk before it hits; the
    //    second turn of Fly, Dig, Dive, Bounce and Phantom Force ends its user's semi-invulnerability)
    moved = moves::try_move(&ctx);
    ctx.attacker = moved.as_deref().unwrap_or(ctx.attacker);
    // 2. the spread flag (getMoveTargets), then the move's own singleEvent PrepareHit (Fling, U8), then
    //    runEvent('PrepareHit') (Protean, Libero, Parental Bond)
    let spread = spread_hit(&ctx);
    moves::prepare_hit(&mut ctx);
    changed = abilities::prepare_hit(&mut ctx, spread);
    ctx.attacker = changed.as_deref().unwrap_or(ctx.attacker);
    // 3. runEvent('TryHit', [target], attacker, move): Quick Guard, Wide Guard, Psychic Terrain (4), the Protect
    //    family (3: its effects on a contact attacker, U8), the abilities (1, 0, U7; not run once a handler above
    //    stopped the event); the result is ignored, its side effects stay
    let mut shielded = match moves::try_hit_protect(&ctx) {
        Ok(x) => x,
        Err(cause) => return Ok(DamageOut::not_computed(&cause)),
    };
    // the move's other targets run the same TryHit event (one runEvent over every target; found by the U6-U8
    // merge's full check, real games seed 904 / 907 / 908)
    if spread {
        if let Err(cause) = other_targets_try_hit(&mut ctx, &mut shielded) {
            return Ok(DamageOut::not_computed(&cause));
        }
    }
    hit = match abilities::try_hit(&mut ctx) {
        Ok(t) => t,
        Err(cause) => return Ok(DamageOut::not_computed(&cause)),
    };
    // a target changed by its own TryHit (a heal, a stat raise) stays in the battle a shield's effect changed
    if let (Some(inp), Some(t)) = (shielded.as_mut(), hit.as_deref()) {
        if let Some(m) = active_slot_mut(inp, req.target) {
            *m = t.clone();
        }
    }
    ctx.target = hit.as_deref().unwrap_or(ctx.target);
    match compute(&mut ctx, spread, shielded, formulas_only) {
        Ok(out) => Ok(out),
        Err(cause) => Ok(DamageOut::not_computed(&cause)),
    }
}

/// The cause when protections on two targets of one spread move both act on the attacker.
pub const CAUSE_PROTECT_TWO_TARGETS: &str = "protections with an effect on the attacker (King's Shield, Spiky Shield, Baneful Bunker) on two \
     targets of one spread move (the order of their effects is Showdown's speed sort)";

/// Added at the U6-U8 merge. hitStepTryHitEvent runs runEvent('TryHit', targets, ...) once over every target that
/// passed hitStepInvulnerabilityEvent, before any accuracy check. Another target's handlers reach this target's
/// facts in three ways: Flash Fire sets `move.accuracy = true` on the shared move (this target's accuracy is then
/// true too); a protection of the Protect family with an effect on a contact attacker changes the attacker (Atk -1,
/// 1/8 of its HP, poison); Magic Bounce reflects a move that can change the attacker (CAUSE_MAGIC_BOUNCE). Every
/// other TryHit handler changes only its own holder. Effects on different targets commute (each target's chain is
/// separate), except two protections acting on the attacker (CAUSE_PROTECT_TWO_TARGETS).
/// The targets: getMoveTargets (allAdjacentFoes: the foes; allAdjacent: the foes and the ally) standing, not
/// Commanding, and not semi-invulnerable unless No Guard (attacker or target) lets the move reach it (no spread
/// move with a Fire type, contact or a reflectable status reaches Dig / Dive / Fly / Bounce / Phantom Force
/// otherwise).
fn other_targets_try_hit(c3: &mut Ctx, shielded: &mut Option<Input>) -> Result<(), String> {
    let input = c3.input;
    let (s, pos) = c3.att;
    let mut slots: Vec<(usize, usize)> = (0..side(input, 1 - s).active.len()).map(|p| (1 - s, p)).collect();
    if dex::TARGETS[c3.mv.target as usize] == "allAdjacent" {
        slots.extend((0..side(input, s).active.len()).filter(|&p| p != pos).map(|p| (s, p)));
    } else if dex::TARGETS[c3.mv.target as usize] != "allAdjacentFoes" {
        return Ok(());
    }
    let noguard = crate::input::ids::NOGUARD;
    for slot in slots {
        if slot == c3.tgt {
            continue;
        }
        let m = match active_mon(input, slot.0, slot.1) {
            Some(m) => m,
            None => continue,
        };
        if !has_hp(m) || m.fainted || conditions::commanding(m) {
            continue;
        }
        if battle::is_semi_invulnerable(m) && !battle::has_ability(c3.attacker, noguard) && !battle::has_ability(m, noguard) {
            continue;
        }
        let mut c = Ctx {
            input,
            att: c3.att,
            tgt: slot,
            attacker: c3.attacker,
            target: m,
            mv: c3.mv.clone(),
            att_status: c3.att_status,
            crit: false,
            hit: c3.hit,
            type_mod: 0,
        };
        if let Some(inp) = moves::try_hit_protect(&c)? {
            if shielded.is_some() {
                return Err(CAUSE_PROTECT_TWO_TARGETS.to_string());
            }
            *shielded = Some(inp);
        }
        // its abilities' TryHit: only Flash Fire's move.accuracy and Magic Bounce's reflection reach this target
        abilities::try_hit(&mut c)?;
        if c.mv.abil.accuracy_true && !plant(901) {
            c3.mv.abil.accuracy_true = true;
        }
    }
    Ok(())
}

/// A copy of the battle as this computation sees it (merge of U7 and U8): the input with the attacker and the
/// target as the move's preparation left them (Stance Change's forme, Protean's types, a TryHit heal or stat raise)
/// and the attacker's status after ModifyMove (a thawed attacker). The move steps that change the battle (U8:
/// a shield's effect, screens broken, Uproar, Substitute) start from it.
pub fn input_of(ctx: &Ctx) -> Input {
    let mut inp = ctx.input.clone();
    if let Some(m) = active_slot_mut(&mut inp, ctx.tgt) {
        *m = ctx.target.clone();
    }
    if let Some(m) = active_slot_mut(&mut inp, ctx.att) {
        *m = ctx.attacker.clone();
        m.status = ctx.att_status;
    }
    inp
}

fn active_slot_mut(input: &mut Input, slot: (usize, usize)) -> Option<&mut Mon> {
    let sd = if slot.0 == 0 { &mut input.sides.p1 } else { &mut input.sides.p2 };
    let idx = (*sd.active.get(slot.1)?)?;
    sd.mons.get_mut(idx as usize)
}

/// The computation after the 'not computed' checks and the TryHit event; Err(cause) marks the answer 'not
/// computed' [C12]. `shielded`: the battle as a Protect-family shield left it (U8).
fn compute(ctx: &mut Ctx, spread: bool, shielded: Option<Input>, formulas_only: bool) -> Result<DamageOut, String> {
    // hitStepAccuracy reads the battle as the TryHit event left it, a shield's effect on the attacker included:
    // Spiky Shield's 1/8 can take the attacker to 0 HP, and Showdown's Side.allies (behind findEventHandlers'
    // onAny / onFoe / onAlly lookups) keeps only Pokémon with HP, so its No Guard (onAnyAccuracy) and Unaware
    // (onAnyModifyBoost on the target's evasion) no longer act. Its Attack stage and status reach nothing accuracy
    // reads. (Found by formal run formal-r5, 3.14a seed 554975074, situation 738252: the accuracy was read on the
    // battle before the shield's effect; in a spread move another foe's shield does this in Showdown's real order.)
    let acc = match shielded.as_ref() {
        None => accuracy(ctx)?,
        Some(inp) => {
            let attacker = active_mon(inp, ctx.att.0, ctx.att.1).ok_or_else(|| "the attacker left the field".to_string())?;
            let target = active_mon(inp, ctx.tgt.0, ctx.tgt.1).ok_or_else(|| "the target left the field".to_string())?;
            let c = Ctx {
                input: inp,
                att: ctx.att,
                tgt: ctx.tgt,
                attacker,
                target,
                mv: ctx.mv.clone(),
                att_status: attacker.status,
                crit: false,
                hit: ctx.hit,
                type_mod: 0,
            };
            accuracy(&c)?
        }
    };
    // the move's own TryHit and TryPrimaryHit (U8): the battle before getDamage
    match moves::after_try_hit(ctx, shielded)? {
        None => values(ctx, acc, spread, formulas_only),
        Some(changed) => {
            let input = &changed.input;
            let attacker = active_mon(input, ctx.att.0, ctx.att.1).ok_or_else(|| "the attacker left the field".to_string())?;
            let target = active_mon(input, ctx.tgt.0, ctx.tgt.1).ok_or_else(|| "the target left the field".to_string())?;
            let mut ctx2 = Ctx {
                input,
                att: ctx.att,
                tgt: ctx.tgt,
                attacker,
                target,
                mv: ctx.mv.clone(),
                att_status: attacker.status,
                crit: false,
                hit: ctx.hit,
                type_mod: 0,
            };
            values(&mut ctx2, acc, spread, formulas_only)
        }
    }
}

/// getDamage from runImmunity on (and modifyDamage), every roll without and with a critical hit, and the values
/// after the Damage event and the HP cap (U8).
fn values(ctx: &mut Ctx, acc: Accuracy, spread: bool, formulas_only: bool) -> Result<DamageOut, String> {
    if immune(ctx) {
        return Ok(answer(Kind::Immune, Some(acc)));
    }
    // one-hit KO, damage callbacks and level damage (U8): one value for every roll, no type multiplier
    if let Some(v) = moves::fixed_damage(ctx)? {
        let rolls = Rolls::of([v; 16]);
        let plan = DealtPlan::new(ctx, false);
        let (dealt, crit_dealt) = dealt_lists(ctx, &plan, &rolls, &rolls)?;
        return Ok(DamageOut {
            kind: Kind::Damage,
            rolls: rolls.clone(),
            crit_rolls: rolls,
            type_mod: None,
            accuracy: Some(acc),
            not_computed: None,
            dealt,
            crit_dealt,
            dealt_plan: Some(plan),
            formulas: None,
        });
    }
    // the base power and the base-power callback (U8): 0 gives undefined, false gives false
    let base_power = match moves::base_power(ctx)? {
        moves::BasePower::Value(v) => v,
        moves::BasePower::Zero => return Ok(answer(Kind::NoDamage, Some(acc))),
        moves::BasePower::False => return Ok(answer(Kind::Immune, Some(acc))),
    };
    let off_mon = if ctx.mv.extra.map_or(false, |e| e.offensive_pokemon_target) { ctx.target } else { ctx.attacker };
    let (a_stats, t_stats) = match (&off_mon.stats, &ctx.target.stats) {
        (Some(a), Some(t)) => (a, t),
        _ => return Err(CAUSE_STATS_UNKNOWN.to_string()),
    };
    if ctx.attacker.stats.is_none() {
        return Err(CAUSE_STATS_UNKNOWN.to_string());
    }
    let type_mod = clamp_int_range(effectiveness(ctx)?, Some(-6), Some(6));
    ctx.type_mod = type_mod;
    // Substitute's own hit may break it before the value's getDamage (U6-U8 merge)
    if moves::sub_break_matters(ctx) {
        return Err(moves::CAUSE_SUB_BREAK.to_string());
    }
    // the base power, after the base-power callback (U8), then through the BasePower event
    let base_power = handlers::run(ctx, Ev::BasePower, clamp_int_range(base_power, Some(1), None))?;
    if base_power == 0 {
        // getDamage would return 0 for every roll (no modifyDamage)
        return Err("the BasePower event gave 0 (no ported handler does; unexpected)".to_string());
    }
    let base_power = clamp_int_range(base_power, Some(1), None);
    // the stat overrides (U8): Foul Play's offensive Pokémon (the target), Body Press's offensive stat (Defense),
    // Psyshock's defensive stat (Defense); ignoreDefensive (Darkest Lariat, Sacred Sword)
    let physical = ctx.mv.category == PHYSICAL;
    let foul_play = ctx.mv.extra.map_or(false, |e| e.offensive_pokemon_target) && !plant(807);
    let atk_stat = ctx.mv.override_offensive_stat.unwrap_or(if physical { StatId::Atk } else { StatId::Spa });
    let def_stat = moves::defensive_stat(ctx).unwrap_or(if physical { StatId::Def } else { StatId::Spd });
    // Modify<Stat> events: the attack by the category's stat, the defense by the defense stat used
    // `attackStat = (category === 'Physical' ? 'atk' : 'spa')` with category = battle.getCategory(move) (the
    // ActiveMove's category), whatever stat the override used
    let atk_ev = if physical { Ev::ModifyAtk } else { Ev::ModifySpA };
    let def_ev = if def_stat == StatId::Def { Ev::ModifyDef } else { Ev::ModifySpD };
    // their handlers do not read the critical hit, so both states share them
    let mut stat_events: Option<(Event, Event)> = None;
    // the steps differ by the critical hit alone, and the ModifyDamage event seldom at all
    let (mut first, mut damage_event): (Option<Steps>, Option<Event>) = (None, None);
    let mut numbers: Option<(StatNumber, StatNumber, (i32, i32))> = None;
    let (mut lists, mut formulas) = ([Rolls::NONE, Rolls::NONE], [None::<Formula>; 2]);
    for state in 0..2 {
        // getDamage: the critical hit forced (move.willCrit), then runEvent('CriticalHit') (U7)
        ctx.crit = false;
        ctx.crit = state == 1 && critical_hit_event(ctx);
        if state == 1 && !ctx.crit {
            (lists[1], formulas[1]) = (lists[0].clone(), formulas[0]); // no critical hit after all: the same computation
            continue;
        }
        let mut atk_boost = moves::boost_of(if foul_play { ctx.target } else { ctx.attacker }, atk_stat);
        let mut def_boost = moves::boost_of(ctx.target, def_stat);
        // a critical hit ignores the attacker's negative and the target's positive stages
        if ctx.crit && atk_boost < 0 && !plant(4) {
            atk_boost = 0;
        }
        if ctx.crit && def_boost > 0 && !plant(5) {
            def_boost = 0;
        }
        if ctx.mv.extra.map_or(false, |e| e.ignore_defensive) && !plant(809) {
            def_boost = 0;
        }
        // calculateStat's ModifyBoost event, on the boost of the stat used, for the attacker's stat (statUser: the
        // move's user, also for Foul Play) and the target's (statUser: the target) (Unaware, U7; the stat overrides, U8)
        atk_boost = abilities::modify_boost(ctx, StatUser::Attacker, boost_id(atk_stat), atk_boost);
        def_boost = abilities::modify_boost(ctx, StatUser::Target, boost_id(def_stat), def_boost);
        // (both states' numbers are the same when their stages are)
        let (attack, defense) = match numbers {
            Some((a, d, boosts)) if boosts == (atk_boost, def_boost) => (a, d),
            _ => (StatNumber::new(ctx, if foul_play { t_stats } else { a_stats }, foul_play, atk_stat, atk_boost),
                StatNumber::new(ctx, t_stats, true, def_stat, def_boost)),
        };
        numbers = Some((attack, defense, (atk_boost, def_boost)));
        // (a formula has no use for the values, and an event that could be an error has no formula)
        let value = |event: &Event, ev: Ev, number: &StatNumber| if formulas_only { Ok(0) } else { event.apply(ctx, ev, number.value) };
        let (atk_event, def_event, atk_value) = match &stat_events {
            Some((a, d)) => (a, d, value(a, atk_ev, &attack)?),
            None => {
                let a = Event::new(ctx, atk_ev)?;
                if formulas_only && a.factor().is_none() {
                    return values(ctx, acc, spread, false);
                }
                let v = value(&a, atk_ev, &attack)?;
                let (a, d) = stat_events.insert((a, Event::new(ctx, def_ev)?));
                (&*a, &*d, v)
            }
        };
        let def_value = value(def_event, def_ev, &defense)?;
        let steps = match first {
            Some(plain) => Steps { crit: ctx.crit, ..plain },
            None => Steps::new(ctx, base_power, spread),
        };
        first = Some(steps);
        if state == 0 || damage_event_reads_crit(ctx) {
            damage_event = Some(Event::new(ctx, Ev::ModifyDamage)?);
        }
        let damage_event = damage_event.as_ref().expect("the first state made it");
        formulas[state] = Formula::new(steps, attack, defense, [atk_event, def_event, damage_event]);
        if formulas_only {
            if formulas[state].is_none() {
                return values(ctx, acc, spread, false);
            }
            continue;
        }
        let t0 = if cost::on() { Some(std::time::Instant::now()) } else { None };
        lists[state] = steps.all_rolls(steps.before_roll(atk_value, def_value), |d| damage_event.apply(ctx, Ev::ModifyDamage, d))?;
        if let Some(t0) = t0 {
            cost::add_rolls(t0.elapsed().as_nanos() as u64);
        }
    }
    let [rolls, crit_rolls] = lists;
    let plan = DealtPlan::new(ctx, true);
    let formulas = match formulas {
        [Some(plain), Some(crit)] => Some(Box::new(Formulas { states: [plain, crit], plan, target_hp: (ctx.target.hp, ctx.target.maxhp) })),
        _ => None,
    };
    if formulas_only {
        return Ok(DamageOut { type_mod: Some(type_mod as i32), dealt_plan: Some(plan), formulas, ..answer(Kind::Damage, Some(acc)) });
    }
    let t0 = if cost::on() { Some(std::time::Instant::now()) } else { None };
    let (dealt, crit_dealt) = dealt_lists(ctx, &plan, &rolls, &crit_rolls)?;
    if let Some(t0) = t0 {
        cost::add_rolls(t0.elapsed().as_nanos() as u64);
    }
    Ok(DamageOut {
        kind: Kind::Damage,
        rolls,
        crit_rolls,
        type_mod: Some(type_mod as i32),
        accuracy: Some(acc),
        not_computed: None,
        dealt,
        crit_dealt,
        dealt_plan: Some(plan),
        formulas,
    })
}

/// Whether a handler of the ModifyDamage event may ask for the critical hit: the screens and Sniper.
fn damage_event_reads_crit(ctx: &Ctx) -> bool {
    let screens = [crate::input::ids::REFLECT, crate::input::ids::LIGHTSCREEN, crate::input::ids::AURORAVEIL];
    ctx.attacker.ability == crate::input::ids::SNIPER
        || (0..2).any(|s| side(ctx.input, s).conditions.iter().any(|c| screens.contains(&c.id)))
}

/// The values after Showdown's Battle.spreadDamage (U8, check 3.2c), or empty lists when the target's exact HP is
/// not in the input (DealtPlan).
fn dealt_lists(ctx: &Ctx, plan: &DealtPlan, rolls: &Rolls, crit_rolls: &Rolls) -> Result<(Rolls, Rolls), String> {
    let hp = (ctx.target.hp, ctx.target.maxhp);
    Ok((plan.dealt_at(rolls, hp)?, plan.dealt_at(crit_rolls, hp)?))
}

/// Showdown's damage step (Battle.spreadDamage) for one computed hit, for any HP of the target: a value other than 0
/// is raised to 1, the Damage event may lower it, and Pokemon.damage caps it at the HP left. Joined at the U6-U8 merge:
/// - before the Damage step, a resist berry or Chilan Berry eaten in modifyDamage (U6, `items::berry_eaten`) runs the
///   EatItem event (Cheek Pouch heals a third of the max HP, which raises the HP the step and the cap see) and the
///   AfterUseItem event (Symbiosis: `items::symbiosis_after_berry`);
/// - the Damage event in Showdown's priority order, a falsy result ending it: Disguise (1, U7), Endure (-10, U8),
///   Sturdy (-30, U7), Focus Sash (-40, U6; Focus Band's row is 'not computed').
///
/// The fields are everything the step reads besides the values, the HP and the max HP, and none of them depends on the
/// HP. So for a target whose exact HP is hidden, one computation gives the values for every HP its shown percentage
/// allows (hidden.rs), unless something before the step read the exact HP (track.rs `Reads::exact_hp`).
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct DealtPlan {
    berry_eaten: bool,
    /// Cheek Pouch heals after the berry (not stopped by Heal Block)
    cheek_pouch: bool,
    /// what an ally's Symbiosis hands over after the berry
    symbiosis: Focus,
    disguise: bool,
    endure: bool,
    sturdy: bool,
    focus: Focus,
}

impl DealtPlan {
    /// `berry_possible`: modifyDamage ran.
    fn new(ctx: &Ctx, berry_possible: bool) -> Self {
        let t = ctx.target;
        let berry_eaten = berry_possible && items::berry_eaten(ctx);
        // EatItem: Cheek Pouch's `this.heal(pokemon.baseMaxhp / 3)`; the TryHeal event: Heal Block's volatile stops it,
        // Ripen and Big Root do not act on it
        let cheek_pouch = berry_eaten
            && battle::has_ability(t, crate::input::ids::CHEEKPOUCH)
            && !opt_sym!("healblock").map_or(false, |h| battle::has_volatile(t, h))
            && !plant(904);
        let (disguise, sturdy) = abilities::damage_event(ctx);
        DealtPlan {
            berry_eaten,
            cheek_pouch,
            symbiosis: if berry_eaten { items::symbiosis_after_berry(ctx) } else { Focus::None },
            disguise,
            endure: moves::damage_event(ctx),
            sturdy,
            focus: items::damage_step(ctx.input, t),
        }
    }

    /// Whether the Damage event has a handler here.
    fn acts(&self) -> bool {
        self.disguise || self.endure || self.sturdy || self.focus != Focus::None
    }

    /// The values after the damage step on a target with this HP and max HP, as the input has them: empty without the HP.
    /// An error never depends on the values, so one list's is the other's.
    pub fn dealt_at(&self, rolls: &Rolls, (hp, maxhp): (Option<i32>, Option<i32>)) -> Result<Rolls, String> {
        let Some(hp) = hp else { return Ok(Rolls::NONE) };
        let mut out = rolls.clone();
        self.deal(&mut out, hp as i64, maxhp.map(i64::from))?;
        Ok(out)
    }

    /// Turns values before the damage step into the ones after it, on a target with `hp0` HP (`maxhp0`: None when the
    /// input does not have it).
    pub fn deal(&self, values: &mut [i64], hp0: i64, maxhp0: Option<i64>) -> Result<(), String> {
        let maxhp = maxhp0.unwrap_or(hp0);
        let mut hp = hp0;
        if self.berry_eaten {
            // Battle.heal: at least 1, trunc; no heal at 0 or full HP
            if self.cheek_pouch && hp > 0 && hp < maxhp {
                let third = maxhp as f64 / 3.0;
                let amount = trunc_f(if third <= 1.0 { 1.0 } else { third }, 0);
                hp = (hp + amount).min(maxhp);
            }
            // AfterUseItem: Symbiosis on a standing ally of the target hands its item over (U6's row)
            if self.symbiosis == Focus::Band || (self.symbiosis == Focus::Sash && hp >= maxhp) {
                return Err(items::CAUSE_SYMBIOSIS_BERRY.to_string());
            }
        }
        // nothing on the target acts on the damage: only the raise to 1 and the cap are left
        if hp > 0 && !self.acts() && !plant(820) {
            for v in values {
                *v = if *v == 0 { 0 } else { (*v).max(1).min(hp) };
            }
            return Ok(());
        }
        let one = |v: i64| -> Result<i64, String> {
            if hp <= 0 {
                return Ok(0);
            }
            let mut d = if v != 0 { v.max(1) } else { 0 };
            // Disguise (priority 1) gives 0 whatever came before; Endure, then Sturdy
            if self.disguise {
                return Ok(0);
            }
            if self.endure && d >= hp {
                d = hp - 1;
            }
            if self.sturdy && hp == maxhp && d >= hp {
                d = hp - 1;
            }
            if d != 0 {
                match self.focus {
                    Focus::None => {}
                    Focus::Sash => d = items::sash(d, hp0, maxhp0.ok_or_else(|| CAUSE_STATS_UNKNOWN.to_string())?),
                    Focus::Band => return Err(items::CAUSE_FOCUS_BAND.to_string()),
                }
            }
            if d != 0 {
                d = d.max(1);
            }
            if d <= 0 {
                return Ok(0);
            }
            Ok(if plant(820) { d } else { d.min(hp) })
        };
        for v in values {
            *v = one(*v)?;
        }
        Ok(())
    }
}
