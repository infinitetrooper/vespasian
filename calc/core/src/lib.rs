//! Vespasian's fact calculator (implementation-plan.md, Phase 3; decisions.md, "Made during build", rows
//! "Phase 3 ..."): a port of the pinned Showdown commit's own damage and speed code, verified exact against
//! Showdown's own damage function. Pure Rust, no Node; the napi-rs binding is calc/node.
//!
//! Public API (the binding and the plain Rust tests use the same functions, 3.17b):
//!   damage_packed(input, request) -> DamageOut       one attacker, move and target: 16 rolls and 16 critical
//!                                                    rolls (index i = roll 85 + i %), kind, type multiplier,
//!                                                    accuracy, and the 'not computed' marker [C12]
//!   speeds_packed(input) -> SpeedOut                 effective speeds, order and move priorities (speed.rs, U9)
//! Every answer carries the 'not computed' marker (3.12a): `not_computed` is None for an exact answer and
//! Some(cause) otherwise; a marked answer carries no values.

pub mod arith;
pub mod battle;
pub mod damage;
pub mod dex;
pub mod events;
pub mod handlers;
pub mod input;
pub mod planted;
pub mod rows;
pub mod speed;
pub mod status;
// (U11) hidden spreads: guesses, the guaranteed range, bucket values, narrowing; stat-read tracking
pub mod hidden;
pub mod track;
// (U12) the whole fact assembly of one decision, and its what-ifs
pub mod facts;
pub mod whatif;

use input::{InputError, Sym};
use serde_json::Value;

/// Whether this build has the planted errors of check 3.13b compiled in (feature `planted`; never in the
/// production addon).
pub const PLANTED: bool = cfg!(feature = "planted");

/// The cause given while the speed code is not ported.
pub const CAUSE_SPEED_NOT_PORTED: &str = "speed code not ported yet";

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    /// getDamage returned a number for all 32 values (0 included)
    Damage,
    /// getDamage returned false (type or ability immunity, a failing base-power callback)
    Immune,
    /// getDamage returned undefined or null
    NoDamage,
    /// an effect stops the move being used at all (ModifyType / ModifyMove returned false)
    Cannot,
    /// no values: the answer is marked 'not computed'
    NotComputed,
}

impl Kind {
    pub fn as_str(self) -> &'static str {
        match self {
            Kind::Damage => "damage",
            Kind::Immune => "immune",
            Kind::NoDamage => "nodamage",
            Kind::Cannot => "cannot",
            Kind::NotComputed => "not_computed",
        }
    }
}

/// The accuracy Showdown's hitStepAccuracy passes to its roll: a number, or no roll (hits / misses).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Accuracy {
    Percent(i32),
    AlwaysHits,
    NeverHits,
}

/// The values of the 16 rolls (or none). Read as a slice.
#[derive(Clone)]
pub struct Rolls(Option<Box<[i64; 16]>>);

impl Rolls {
    /// 16 values, by roll.
    pub fn of(values: [i64; 16]) -> Self {
        Rolls(Some(Box::new(values)))
    }

    pub const NONE: Rolls = Rolls(None);
}

impl std::ops::Deref for Rolls {
    type Target = [i64];
    fn deref(&self) -> &[i64] {
        self.0.as_ref().map_or(&[], |v| &v[..])
    }
}

impl std::ops::DerefMut for Rolls {
    fn deref_mut(&mut self) -> &mut [i64] {
        self.0.as_mut().map_or(&mut [], |v| &mut v[..])
    }
}

impl PartialEq for Rolls {
    fn eq(&self, other: &Rolls) -> bool {
        **self == **other
    }
}

impl std::fmt::Debug for Rolls {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        (**self).fmt(f)
    }
}

/// One damage answer.
#[derive(Clone, Debug, PartialEq)]
pub struct DamageOut {
    pub kind: Kind,
    /// 16 values for kind Damage, else empty
    pub rolls: Rolls,
    /// 16 critical-hit values for kind Damage, else empty
    pub crit_rolls: Rolls,
    pub type_mod: Option<i32>,
    pub accuracy: Option<Accuracy>,
    /// None: exact. Some(cause): 'not computed' [C12]; no values are given.
    pub not_computed: Option<String>,
    /// (U8) The 16 values after Showdown's Battle.spreadDamage (the Damage event, then the target's HP cap) for kind
    /// Damage when the target's exact HP is in the input, else empty; `crit_dealt` likewise (check 3.2c).
    pub dealt: Rolls,
    pub crit_dealt: Rolls,
    /// The damage step of this hit, for kind Damage: gives `dealt` and `crit_dealt` for another HP of the target from
    /// the same rolls (hidden.rs; not part of the answer the binding gives).
    pub dealt_plan: Option<damage::DealtPlan>,
    /// The hit without and with a critical hit, ready to be repeated with other stats (hidden.rs; not part of the answer
    /// either). None when it cannot be (damage.rs `Formula`).
    pub formulas: Option<Box<damage::Formulas>>,
}

impl DamageOut {
    pub fn not_computed(cause: &str) -> Self {
        DamageOut {
            kind: Kind::NotComputed,
            rolls: Rolls::NONE,
            crit_rolls: Rolls::NONE,
            type_mod: None,
            accuracy: None,
            not_computed: Some(cause.to_string()),
            dealt: Rolls::NONE,
            crit_dealt: Rolls::NONE,
            dealt_plan: None,
            formulas: None,
        }
    }

    pub fn kind_str(&self) -> &'static str {
        self.kind.as_str()
    }
}

/// The request: which active Pokémon attacks which with which move, and which hit of a multi-hit move.
/// Packed (engine/src/calc/pack.js packRequest) as
/// [attacker side (0 = p1, 1 = p2), attacker position, target side, target position, move code, hit].
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Request {
    pub attacker: (usize, usize),
    pub target: (usize, usize),
    pub move_id: Sym,
    pub hit: i32,
}

pub const REQUEST_LEN: usize = 6;

pub fn decode_request(ints: &[i32], extra: &[String]) -> Result<Request, InputError> {
    if ints.len() != REQUEST_LEN {
        return Err(InputError(format!("request has {} ints, not {}", ints.len(), REQUEST_LEN)));
    }
    let side = |v: i32| -> Result<usize, InputError> {
        if v == 0 || v == 1 {
            Ok(v as usize)
        } else {
            Err(InputError(format!("request side {}", v)))
        }
    };
    let pos = |v: i32| -> Result<usize, InputError> {
        if (0..=5).contains(&v) {
            Ok(v as usize)
        } else {
            Err(InputError(format!("request position {}", v)))
        }
    };
    let mut r = input::Reader::new(&ints[4..5], extra.len());
    let move_id = r.sym()?;
    if move_id.is_empty() {
        return Err(InputError("request has no move".into()));
    }
    if ints[5] < 1 {
        return Err(InputError(format!("request hit {}", ints[5])));
    }
    Ok(Request {
        attacker: (side(ints[0])?, pos(ints[1])?),
        target: (side(ints[2])?, pos(ints[3])?),
        move_id,
        hit: ints[5],
    })
}

/// One damage answer from packed input; a malformed input or request is an error, never a guess.
pub fn try_damage_packed(input: &[i32], extra: &[String], request: &[i32]) -> Result<DamageOut, InputError> {
    let state = input::decode(input, extra)?;
    let req = decode_request(request, extra)?;
    damage::damage(&state, extra, &req)
}

/// One damage answer from packed input with no extra strings (the scenario tests' form). Panics on a
/// malformed input.
pub fn damage_packed(input: &[i32], request: &[i32]) -> DamageOut {
    try_damage_packed(input, &[], request).expect("a well-formed packed input and request")
}

/// Effective speeds and order (filled by the speed unit).
#[derive(Clone, Debug, PartialEq)]
pub struct SpeedOut {
    pub not_computed: Option<String>,
    pub json: Value,
}

impl SpeedOut {
    pub fn to_json(&self) -> Value {
        match &self.not_computed {
            Some(c) => serde_json::json!({"notComputed": {"cause": c}}),
            None => self.json.clone(),
        }
    }
}

pub fn try_speeds_packed(input: &[i32], extra: &[String]) -> Result<SpeedOut, InputError> {
    let state = input::decode(input, extra)?;
    // U9: per-slot 'not computed' markers are inside the answer (speed.rs); the answer as a whole is computed
    Ok(SpeedOut { not_computed: None, json: speed::speeds(&state, extra)? })
}

pub fn speeds_packed(input: &[i32]) -> SpeedOut {
    try_speeds_packed(input, &[]).expect("a well-formed packed input")
}

/// (U12) The compact JSON text of a value: the same text as `Value`'s `Display` (`v.to_string()`), written through
/// serde_json's writer directly instead of the formatting machinery (faster; serde_json documents both as the
/// compact form).
pub fn json_text(v: &Value) -> String {
    serde_json::to_string(v).expect("a serde_json Value always serializes")
}
