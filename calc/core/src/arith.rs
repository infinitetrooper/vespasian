//! Showdown's integer arithmetic, ported exactly from the pinned commit (sources: sim/dex.ts `trunc`;
//! sim/battle.ts `chainModify`, `modify`, `randomizer`, `clampIntRange`; runEvent's final `modify` by the
//! event's modifier). Showdown computes these in JavaScript doubles and truncates with `>>> 0` (unsigned
//! 32-bit) and `>>` (signed 32-bit); every function here does the same double arithmetic in the same order,
//! so results are equal bit for bit, overflow included. Checked against Showdown's own functions on a fixed
//! grid (calc/core/tests/arith.rs, expected values written by engine/tools/calc_gen.js, never typed by hand).

/// JavaScript ToUint32 of a double (NaN and infinities give 0): `to_uint32_ref` without the floating-point remainder
/// (a call into the C library) for the sizes the formula gives.
#[inline]
pub fn to_uint32(x: f64) -> u32 {
    // 0 <= x < 2^32: trunc(x) mod 2^32 is trunc(x), and the cast truncates toward zero
    if x >= 0.0 && x < 4294967296.0 {
        return x as u32;
    }
    // |x| < 2^53: trunc(x) is exact as an i64, so the whole-number remainder is the same
    if x.abs() < 9007199254740992.0 {
        return (x as i64).rem_euclid(1 << 32) as u32;
    }
    to_uint32_ref(x)
}

/// ToUint32 as ECMA-262 defines it: the definition `to_uint32`'s fast paths are tested against
/// (calc/core/tests/arith.rs).
pub fn to_uint32_ref(x: f64) -> u32 {
    if !x.is_finite() {
        return 0;
    }
    x.trunc().rem_euclid(4294967296.0) as u32
}

/// JavaScript ToInt32 of a double.
pub fn to_int32(x: f64) -> i32 {
    to_uint32(x) as i32
}

/// Showdown's `trunc(num, bits = 0)`: `bits ? (num >>> 0) % 2 ** bits : num >>> 0`, for a double.
pub fn trunc_f(num: f64, bits: u32) -> i64 {
    let u = to_uint32(num) as i64;
    if bits == 0 {
        u
    } else {
        u % (1i64 << bits)
    }
}

/// Showdown's `trunc` for an integer value.
pub fn trunc(num: i64, bits: u32) -> i64 {
    trunc_f(num as f64, bits)
}

/// The 4096-based modifier `trunc(numerator * 4096 / denominator)`, as Showdown computes it.
pub fn modifier_f(numerator: f64, denominator: f64) -> i64 {
    trunc_f(numerator * 4096.0 / denominator, 0)
}

/// Showdown's `modify(value, numerator, denominator)` with the numerator and denominator as doubles
/// (Showdown handlers pass decimals such as 1.3 as well as [n, d] pairs).
pub fn modify_f(value: i64, numerator: f64, denominator: f64) -> i64 {
    let m = modifier_f(numerator, denominator) as f64;
    let a = trunc_f(value as f64 * m, 0) as f64;
    trunc_f((a + 2048.0 - 1.0) / 4096.0, 0)
}

/// Showdown's `modify(value, [numerator, denominator])`.
pub fn modify(value: i64, numerator: i64, denominator: i64) -> i64 {
    modify_f(value, numerator as f64, denominator as f64)
}

/// One event's modifier chain (Showdown's `this.event.modifier`, starting at 1, and `chainModify`).
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Chain {
    pub modifier: f64,
}

impl Default for Chain {
    fn default() -> Self {
        Chain { modifier: 1.0 }
    }
}

impl Chain {
    pub fn new() -> Self {
        Self::default()
    }

    /// `chainModify(numerator, denominator)` with doubles (e.g. `chainModify(1.5)` is `chain_f(1.5, 1.0)`).
    pub fn chain_f(&mut self, numerator: f64, denominator: f64) {
        let previous = trunc_f(self.modifier * 4096.0, 0) as f64;
        let next = trunc_f(numerator * 4096.0 / denominator, 0) as f64;
        self.modifier = (to_int32(previous * next + 2048.0) >> 12) as f64 / 4096.0;
    }

    /// `chainModify([numerator, denominator])`.
    pub fn chain(&mut self, numerator: i64, denominator: i64) {
        self.chain_f(numerator as f64, denominator as f64)
    }

    /// What runEvent does with the chain at the end: `modify(relayVar, this.event.modifier)`, applied only
    /// when the relay value is a non-negative integer (it always is here).
    pub fn apply(&self, value: i64) -> i64 {
        if value < 0 {
            return value;
        }
        modify_f(value, self.modifier, 1.0)
    }
}

/// Chains `mods` (each `[numerator, denominator]`) in order in one event and applies them to `value`.
pub fn apply_chain(value: i64, mods: &[(i64, i64)]) -> i64 {
    let mut c = Chain::new();
    for &(n, d) in mods {
        c.chain(n, d);
    }
    c.apply(value)
}

/// Showdown's `randomizer(baseDamage)` with its `random(16)` answering `15 - roll_index`, so roll_index i is
/// the roll whose multiplier is 85 + i percent (decisions.md, "Phase 3 roll order in comparisons").
pub fn randomizer(base_damage: i64, roll_index: u8) -> i64 {
    assert!(roll_index < 16, "roll index {} out of range", roll_index);
    let r = 15 - roll_index as i64;
    let a = trunc_f(base_damage as f64 * (100 - r) as f64, 0) as f64;
    trunc_f(a / 100.0, 0)
}

/// Showdown's `clampIntRange(num, min?, max?)` for an integer.
pub fn clamp_int_range(num: i64, min: Option<i64>, max: Option<i64>) -> i64 {
    let mut n = num;
    if let Some(lo) = min {
        if n < lo {
            n = lo;
        }
    }
    if let Some(hi) = max {
        if n > hi {
            n = hi;
        }
    }
    n
}
