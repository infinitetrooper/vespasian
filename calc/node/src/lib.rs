//! The napi-rs binding of the fact calculator (decisions.md, "Phase 3 binding: napi-rs native addon").
//! Loaded only through engine/src/calc/binding.js, which checks the build hash, the input layout and the
//! Showdown manifest before handing out a handle. Every function takes the packed input of
//! engine/src/calc/pack.js (an Int32Array plus the input's extra strings) and never touches a battle.

use napi::bindgen_prelude::*;
use napi_derive::napi;

/// The build hash embedded at build time (calc/node/build.rs; check 3.21).
#[napi]
pub fn build_hash() -> String {
    env!("VESPASIAN_BUILD_HASH").to_string()
}

/// Whether the planted errors of 3.13b are compiled in (never in the production addon).
#[napi]
pub fn planted() -> bool {
    vespasian_calc::PLANTED
}

/// The planted errors compiled into this addon, as JSON [[number, description], ...] (empty in production).
#[napi]
pub fn plants() -> String {
    vespasian_calc::planted::plants_json()
}

/// Switches one planted error on (0 = none). Refused by the production addon, which has none (3.13b).
#[napi]
pub fn set_plant(id: u32) -> Result<()> {
    vespasian_calc::planted::set(id).map_err(Error::from_reason)
}

/// The input layout this addon decodes: {version, dictSha256, schema}.
#[napi]
pub fn layout() -> String {
    serde_json_layout()
}

fn serde_json_layout() -> String {
    format!(
        "{{\"version\":{},\"dictSha256\":\"{}\",\"schema\":{}}}",
        vespasian_calc::input::LAYOUT_VERSION,
        vespasian_calc::input::DICT_SHA256,
        vespasian_calc::input::SCHEMA_JSON
    )
}

/// The ported-handler registry as JSON (read by the handler-table generator).
#[napi]
pub fn registry() -> String {
    vespasian_calc::handlers::registry_json().to_string()
}

/// The packed input decoded by the Rust side, as JSON (tests: Rust reads exactly what the reader wrote).
#[napi]
pub fn decode_input(input: Int32Array, strings: Vec<String>) -> Result<String> {
    vespasian_calc::input::decode(&input, &strings)
        .map(|x| x.to_json(&strings).to_string())
        .map_err(|e| Error::from_reason(e.to_string()))
}

#[napi(object)]
pub struct DamageResult {
    pub kind: String,
    pub rolls: Option<Vec<i64>>,
    pub crit_rolls: Option<Vec<i64>>,
    pub type_mod: Option<i32>,
    /// 'percent' | 'always' | 'never' | 'none'
    pub accuracy_kind: String,
    pub accuracy: Option<i32>,
    pub not_computed: Option<String>,
    /// (U8) the values after the Damage event and the HP cap (null when the target's exact HP is not known)
    pub dealt: Option<Vec<i64>>,
    pub crit_dealt: Option<Vec<i64>>,
}

/// One damage answer (see vespasian_calc::damage_packed).
#[napi]
pub fn damage(input: Int32Array, strings: Vec<String>, request: Int32Array) -> Result<DamageResult> {
    let out = vespasian_calc::try_damage_packed(&input, &strings, &request)
        .map_err(|e| Error::from_reason(e.to_string()))?;
    let listed = out.kind == vespasian_calc::Kind::Damage;
    let (accuracy_kind, accuracy) = match out.accuracy {
        Some(vespasian_calc::Accuracy::Percent(p)) => ("percent", Some(p)),
        Some(vespasian_calc::Accuracy::AlwaysHits) => ("always", None),
        Some(vespasian_calc::Accuracy::NeverHits) => ("never", None),
        None => ("none", None),
    };
    Ok(DamageResult {
        kind: out.kind_str().to_string(),
        rolls: if listed { Some(out.rolls.to_vec()) } else { None },
        crit_rolls: if listed { Some(out.crit_rolls.to_vec()) } else { None },
        type_mod: out.type_mod,
        accuracy_kind: accuracy_kind.to_string(),
        accuracy,
        not_computed: out.not_computed,
        dealt: if listed && !out.dealt.is_empty() { Some(out.dealt.to_vec()) } else { None },
        crit_dealt: if listed && !out.crit_dealt.is_empty() { Some(out.crit_dealt.to_vec()) } else { None },
    })
}

/// Effective speeds and order as JSON (see vespasian_calc::speeds_packed).
#[napi]
pub fn speeds(input: Int32Array, strings: Vec<String>) -> Result<String> {
    vespasian_calc::try_speeds_packed(&input, &strings)
        .map(|o| vespasian_calc::json_text(&o.to_json()))
        .map_err(|e| Error::from_reason(e.to_string()))
}

// ---------------------------------------------------------------------------------------------------------
// (U11) Hidden spreads [C11]: the bucket table, the guaranteed range, the bucket values and narrowing
// (vespasian_calc::hidden; engine/src/calc/odds.js and narrow.js call these through binding.js).

/// Loads the bucket table (data/bucket-table.json.gz's JSON text); returns its row count.
#[napi]
pub fn load_buckets(json: String) -> Result<u32> {
    vespasian_calc::hidden::load_table(&json).map(|n| n as u32).map_err(Error::from_reason)
}

/// The hidden Pokémon of a pair, its guaranteed range and its bucket values, as JSON.
#[napi]
pub fn hidden_pair(input: Int32Array, strings: Vec<String>, request: Int32Array, row: Option<String>, which: Vec<u32>,
    with_range: bool, with_band: bool) -> Result<String> {
    let which: Vec<usize> = which.into_iter().map(|x| x as usize).collect();
    vespasian_calc::hidden::hidden_pair_packed(&input, &strings, &request, row.as_deref(), &which, with_range, with_band)
        .map(|v| vespasian_calc::json_text(&v))
        .map_err(|e| Error::from_reason(e.to_string()))
}

/// Which remaining buckets keep a member consistent with one observed hit, as JSON.
#[napi]
pub fn narrow_hit(input: Int32Array, strings: Vec<String>, request: Int32Array, row: String, remaining: Vec<u32>,
    observation: Vec<i32>) -> Result<String> {
    let remaining: Vec<usize> = remaining.into_iter().map(|x| x as usize).collect();
    vespasian_calc::hidden::narrow_hit_packed(&input, &strings, &request, &row, &remaining, &observation)
        .map(|v| vespasian_calc::json_text(&v))
        .map_err(|e| Error::from_reason(e.to_string()))
}

/// The members of a row's buckets as stats of a species, as JSON.
#[napi]
pub fn bucket_member_stats(row: String, species: String) -> Result<String> {
    let sym = vespasian_calc::battle::opt_sym(&species).ok_or_else(|| Error::from_reason(format!("unknown species {species}")))?;
    vespasian_calc::hidden::member_stats_json(&row, sym).map(|v| vespasian_calc::json_text(&v)).map_err(Error::from_reason)
}

/// The stats (hp atk def spa spd spe) of a species with a spread, or null.
#[napi]
pub fn spread_stats(species: String, nature: String, sp: Vec<i32>) -> Option<Vec<i32>> {
    vespasian_calc::hidden::spread_stats_text(&species, &nature, &sp)
}

/// (U12) The speed answers (as `speeds`) of the input with one Pokémon's stats set to each guess in turn, as a JSON
/// list: side 0 = p1, index = sheet index, stats = 6 numbers (hp atk def spa spd spe) per guess.
#[napi]
pub fn speeds_guesses(input: Int32Array, strings: Vec<String>, side: u32, index: u32, stats: Vec<i32>) -> Result<String> {
    vespasian_calc::hidden::speeds_guesses_packed(&input, &strings, side as usize, index as usize, &stats)
        .map_err(|e| Error::from_reason(e.to_string()))
}

/// Which remaining buckets keep a member consistent with one observed move order
/// (vespasian_calc::hidden::narrow_order_packed): [the number of distinct Speeds asked, then 1 or 0 per remaining bucket].
/// slots = [hidden side, hidden position, my side, my position] (side 0 = p1), hiddenIndex = the hidden Pokémon's sheet
/// index, lens = the number of members of each bucket of its row, stats = 6 numbers per member.
#[napi]
#[allow(clippy::too_many_arguments)]
pub fn narrow_order(input: Int32Array, strings: Vec<String>, slots: Vec<u32>, hidden_index: u32, hidden_move: String,
    my_move: String, hidden_first: bool, lens: Uint32Array, stats: Int32Array, remaining: Vec<u32>) -> Result<Vec<u32>> {
    let &[hs, hp, ms, mp] = slots.as_slice() else { return Err(Error::from_reason("narrow_order: slots needs 4 numbers")) };
    let seen = vespasian_calc::hidden::SeenOrder {
        hidden_slot: (hs as usize, hp as usize),
        hidden_move: &hidden_move,
        hidden_index: hidden_index as usize,
        my_slot: (ms as usize, mp as usize),
        my_move: &my_move,
        hidden_first,
    };
    let (speeds, kept) = vespasian_calc::hidden::narrow_order_packed(&input, &strings, &seen, &lens, &stats, &remaining)
        .map_err(|e| Error::from_reason(e.to_string()))?;
    Ok(std::iter::once(speeds).chain(kept.into_iter().map(u32::from)).collect())
}

/// (U12, check 3.7) Switches the cost counters on or off (they only read the clock; values never change).
#[napi]
pub fn cost_counters(on: bool) {
    vespasian_calc::damage::cost::set(on);
}

/// (U12) [ns in damage computations, ns of it in the roll loops and the values after the damage step,
/// computations] since the last call; resets them.
#[napi]
pub fn cost_take() -> Vec<f64> {
    vespasian_calc::damage::cost::take().iter().map(|&x| x as f64).collect()
}

// ---------------------------------------------------------------------------------------------------------
// (U12, check 3.7) The whole fact assembly of one decision in one call (vespasian_calc::facts;
// engine/src/calc/index.js factsFromInput and engine/src/calc/factdata.js call these through binding.js).

/// Loads the fact data once per process: the Dex part as JSON, and the bucket weights as JavaScript parsed them.
#[napi]
pub fn load_fact_data(json: String, names: Vec<String>, offsets: Vec<u32>, weights: Float64Array) -> Result<()> {
    vespasian_calc::facts::load_data(&json, &names, &offsets, &weights).map_err(Error::from_reason)
}

fn fact_opts(team_size: i32, rows: Vec<String>, rem_lens: Vec<i32>, rem_flat: Vec<u32>, ko_only: bool)
    -> Result<vespasian_calc::facts::Opts> {
    let mut remaining = Vec::with_capacity(rem_lens.len());
    let mut at = 0usize;
    for n in rem_lens {
        if n < 0 {
            remaining.push(None);
            continue;
        }
        let n = n as usize;
        if at + n > rem_flat.len() {
            return Err(Error::from_reason("facts: the remaining buckets do not match their lengths"));
        }
        remaining.push(Some(rem_flat[at..at + n].iter().map(|&x| x as usize).collect()));
        at += n;
    }
    if at != rem_flat.len() {
        return Err(Error::from_reason("facts: the remaining buckets do not match their lengths"));
    }
    Ok(vespasian_calc::facts::Opts {
        team_size,
        rows: rows.into_iter().map(|r| if r.is_empty() { None } else { Some(r) }).collect(),
        remaining,
        ko_only,
    })
}

#[napi(object)]
pub struct FactsResult {
    /// the decide frame's `facts` (engine/src/calc/wire.js encodeFacts' output) as JSON text
    pub text: String,
    pub rows: u32,
    pub not_computed: u32,
    pub illusion: u32,
}

/// Every fact of the viewer's view of one decision (vespasian_calc::facts::facts). rows: the usage row of each of
/// the opponent's sheet entries ('' for none); remLens: the number of remaining buckets of each (-1: no narrowing),
/// remFlat: the buckets one after the other.
#[napi]
#[allow(clippy::too_many_arguments)]
pub fn facts(input: Int32Array, strings: Vec<String>, team_size: i32, rows: Vec<String>, rem_lens: Vec<i32>,
    rem_flat: Vec<u32>, ko_only: bool) -> Result<FactsResult> {
    let opts = fact_opts(team_size, rows, rem_lens, rem_flat, ko_only)?;
    let state = vespasian_calc::input::decode(&input, &strings).map_err(|e| Error::from_reason(e.to_string()))?;
    let o = vespasian_calc::facts::facts(&state, &strings, &opts).map_err(Error::from_reason)?;
    Ok(FactsResult { text: o.text, rows: o.rows, not_computed: o.not_computed, illusion: o.illusion })
}

/// One pair's fact (index.js pairFact for the harnesses) as JSON text of its marker and value fields.
#[napi]
#[allow(clippy::too_many_arguments)]
pub fn fact_pair(input: Int32Array, strings: Vec<String>, request: Int32Array, team_size: i32, rows: Vec<String>,
    rem_lens: Vec<i32>, rem_flat: Vec<u32>, ko_only: bool) -> Result<String> {
    let opts = fact_opts(team_size, rows, rem_lens, rem_flat, ko_only)?;
    let state = vespasian_calc::input::decode(&input, &strings).map_err(|e| Error::from_reason(e.to_string()))?;
    let req = vespasian_calc::decode_request(&request, &strings).map_err(|e| Error::from_reason(e.to_string()))?;
    vespasian_calc::facts::pair_fact_text(&state, &strings, req.attacker, req.target, req.move_id, &opts)
        .map_err(Error::from_reason)
}

/// A what-if's input (index.js applyWhatIf), as JSON: {"input": input} or {"notComputed": {"cause"}}.
/// whatIf: [side, index, pos, mega, other side (-1 none), other index, other pos].
#[napi]
pub fn what_if_input(input: Int32Array, strings: Vec<String>, what_if: Vec<i32>) -> Result<String> {
    let state = vespasian_calc::input::decode(&input, &strings).map_err(|e| Error::from_reason(e.to_string()))?;
    let w = vespasian_calc::facts::decode_what_if(&what_if).map_err(Error::from_reason)?;
    vespasian_calc::facts::what_if_json(&state, &strings, &w).map_err(Error::from_reason)
}

/// index.js koFlags with exact values: [certainKO, possibleKO].
#[napi]
pub fn ko_exact(damaging: bool, multi: bool, dealt: Vec<i64>, crit_dealt: Vec<i64>, hp: f64) -> Vec<bool> {
    let (c, p) = vespasian_calc::facts::ko_exact(damaging, multi, &dealt, &crit_dealt, hp);
    vec![c, p]
}

/// (U12, tests) The doubles written as the fact frame writes them (facts.rs js_number), as a JSON list: the tests
/// compare it with JSON.stringify of the same doubles.
#[napi]
pub fn js_numbers_text(values: Float64Array) -> String {
    let mut out = String::from("[");
    for (i, x) in values.iter().enumerate() {
        if i > 0 {
            out.push(',');
        }
        vespasian_calc::facts::js_number(&mut out, *x);
    }
    out.push(']');
    out
}
