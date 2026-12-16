//! Python's semantics for the few operations vespasian/encoder applies to parsed JSON, so the Rust encoder computes
//! the same numbers and refuses the same inputs (a refusal is any exception the Python encoder would raise):
//! truthiness, dict.get / [] / `in`, iteration of list(...) / set(...), numbers (ints and floats compared exactly,
//! true division, min / max with Python's tie rule), str() of a scalar, toid and str indexing.
//!
//! Where the Python code could only reach a value no observer writes (a list or dict formatted with str(), a str
//! passed to float(), a Pokémon list given as a dict), these helpers refuse; the observer (engine/src/obs4) never
//! writes such a value, and check 4.28 counts a refusal on one side only as a difference.

use crate::pyjson::{float_repr, SStr, Value};
use std::cmp::Ordering;

pub type R<T> = Result<T, String>;

pub fn type_name(v: &Value) -> &'static str {
    match v {
        Value::Null => "NoneType",
        Value::Bool(_) => "bool",
        Value::Int(_) => "int",
        Value::Float(_) => "float",
        Value::Str(_) => "str",
        Value::List(_) => "list",
        Value::Object(_) => "dict",
    }
}

pub fn truthy(v: &Value) -> bool {
    match v {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Int(i) => *i != 0,
        Value::Float(x) => *x != 0.0,
        Value::Str(s) => !s.is_empty(),
        Value::List(x) => !x.is_empty(),
        Value::Object(x) => !x.is_empty(),
    }
}

pub fn opt_truthy(v: Option<&Value>) -> bool {
    v.map_or(false, truthy)
}

/// Some(v) unless v is None / null.
pub fn nn(v: Option<&Value>) -> Option<&Value> {
    match v {
        None | Some(Value::Null) => None,
        x => x,
    }
}

pub fn obj_lookup<'a>(kv: &'a [(SStr, Value)], key: &str) -> Option<&'a Value> {
    kv.iter().find(|(k, _)| k == key).map(|(_, v)| v)
}

/// d.get(key): d must be a dict. Missing -> None; a present null -> Some(Null).
pub fn get<'a>(d: &'a Value, key: &str) -> R<Option<&'a Value>> {
    match d {
        Value::Object(kv) => Ok(obj_lookup(kv, key)),
        other => Err(format!("'{}' object has no attribute 'get'", type_name(other))),
    }
}

/// d.get(key) with Python's None for a missing key or a null.
pub fn getn<'a>(d: &'a Value, key: &str) -> R<Option<&'a Value>> {
    Ok(nn(get(d, key)?))
}

/// d[key] for a str key.
pub fn idx<'a>(d: &'a Value, key: &str) -> R<&'a Value> {
    match d {
        Value::Object(kv) => obj_lookup(kv, key).ok_or_else(|| format!("KeyError: {:?}", key)),
        other => Err(format!("'{}' object is not subscriptable by str", type_name(other))),
    }
}

/// The empty dict `x or {}` falls back to.
pub static EMPTY_OBJ: Value = Value::Object(Vec::new());
pub static EMPTY_LIST: Value = Value::List(Vec::new());
pub static NULL: Value = Value::Null;
pub static ZERO: Value = Value::Int(0);
pub static EMPTY_STR: Value = Value::Str(SStr::EMPTY);

/// `x or {}`: the value itself when truthy, else an empty dict (the caller then uses it as a dict).
pub fn or_obj(v: Option<&Value>) -> &Value {
    match v {
        Some(x) if truthy(x) => x,
        _ => &EMPTY_OBJ,
    }
}

/// `x or 0`.
pub fn or_zero(v: Option<&Value>) -> &Value {
    match v {
        Some(x) if truthy(x) => x,
        _ => &ZERO,
    }
}

/// `x or ""`.
pub fn or_empty_str(v: Option<&Value>) -> &Value {
    match v {
        Some(x) if truthy(x) => x,
        _ => &EMPTY_STR,
    }
}

/// `x or []`.
pub fn or_list(v: Option<&Value>) -> &Value {
    match v {
        Some(x) if truthy(x) => x,
        _ => &EMPTY_LIST,
    }
}

/// `key in container` for a str key: dict keys, list elements, or a substring of a str.
pub fn contains(c: &Value, key: &str) -> R<bool> {
    match c {
        Value::Object(kv) => Ok(kv.iter().any(|(k, _)| k == key)),
        Value::List(xs) => Ok(xs.iter().any(|x| matches!(x, Value::Str(s) if s == key))),
        Value::Str(s) => Ok(s.contains(key)),
        other => Err(format!("argument of type '{}' is not iterable", type_name(other))),
    }
}

/// The items `for x in v` / `list(v)` / `set(v)` yields: a list's elements, a dict's keys, a str's characters.
pub fn iter_items(v: &Value) -> R<std::borrow::Cow<'_, [Value]>> {
    use std::borrow::Cow;
    match v {
        Value::List(xs) => Ok(Cow::Borrowed(xs.as_slice())),
        Value::Object(kv) => Ok(Cow::Owned(kv.iter().map(|(k, _)| Value::Str(k.clone())).collect())),
        Value::Str(s) => Ok(Cow::Owned(s.chars().map(|c| Value::Str(SStr::from(c.encode_utf8(&mut [0u8; 4]) as &str))).collect())),
        other => Err(format!("'{}' object is not iterable", type_name(other))),
    }
}

/// len(v).
pub fn py_len(v: &Value) -> R<usize> {
    match v {
        Value::List(xs) => Ok(xs.len()),
        Value::Object(kv) => Ok(kv.len()),
        Value::Str(s) => Ok(s.chars().count()),
        other => Err(format!("object of type '{}' has no len()", type_name(other))),
    }
}

// ------------------------------------------------------------------------------------------------ numbers
/// A Python number (bool counts as int).
#[derive(Debug, Clone, Copy)]
pub enum N {
    I(i128),
    F(f64),
}

pub fn num(v: &Value) -> R<N> {
    match v {
        Value::Int(i) => Ok(N::I(*i)),
        Value::Bool(b) => Ok(N::I(*b as i128)),
        Value::Float(x) => Ok(N::F(*x)),
        other => Err(format!("unsupported operand type '{}' for a number", type_name(other))),
    }
}

pub fn opt_num(v: Option<&Value>) -> R<N> {
    match v {
        Some(x) => num(x),
        None => Err("unsupported operand type 'NoneType' for a number".into()),
    }
}

/// float(x) of a number (an int is rounded to the nearest double).
pub fn to_f(a: N) -> f64 {
    match a {
        N::I(i) => i as f64,
        N::F(x) => x,
    }
}

/// float(v): numbers and bools only (a str would be parsed by Python; the observer never writes one here).
pub fn float_of(v: &Value) -> R<f64> {
    num(v).map(to_f)
}

/// Exact comparison of an int and a double (None if the double is NaN).
fn cmp_int_float(i: i128, f: f64) -> Option<Ordering> {
    if f.is_nan() {
        return None;
    }
    if f.is_infinite() {
        return Some(if f > 0.0 { Ordering::Less } else { Ordering::Greater });
    }
    if i.unsigned_abs() <= (1u128 << 53) {
        return (i as f64).partial_cmp(&f);
    }
    let t = f.trunc();
    if t.abs() >= 1.7e38 {
        return Some(if t > 0.0 { Ordering::Less } else { Ordering::Greater });
    }
    let ti = t as i128;
    match i.cmp(&ti) {
        Ordering::Equal => {
            let frac = f - t;
            Some(if frac > 0.0 {
                Ordering::Less
            } else if frac < 0.0 {
                Ordering::Greater
            } else {
                Ordering::Equal
            })
        }
        o => Some(o),
    }
}

pub fn pcmp(a: N, b: N) -> Option<Ordering> {
    match (a, b) {
        (N::I(x), N::I(y)) => Some(x.cmp(&y)),
        (N::F(x), N::F(y)) => x.partial_cmp(&y),
        (N::I(x), N::F(y)) => cmp_int_float(x, y),
        (N::F(x), N::I(y)) => cmp_int_float(y, x).map(Ordering::reverse),
    }
}

pub fn lt(a: N, b: N) -> bool {
    pcmp(a, b) == Some(Ordering::Less)
}

pub fn le(a: N, b: N) -> bool {
    matches!(pcmp(a, b), Some(Ordering::Less | Ordering::Equal))
}

/// Python's min(a, b): b replaces a only if b < a.
pub fn pmin(a: N, b: N) -> N {
    if lt(b, a) {
        b
    } else {
        a
    }
}

/// Python's max(a, b): b replaces a only if b > a.
pub fn pmax(a: N, b: N) -> N {
    if lt(a, b) {
        b
    } else {
        a
    }
}

pub fn add(a: N, b: N) -> N {
    match (a, b) {
        (N::I(x), N::I(y)) => N::I(x + y),
        _ => N::F(to_f(a) + to_f(b)),
    }
}

pub fn mul(a: N, b: N) -> N {
    match (a, b) {
        (N::I(x), N::I(y)) => N::I(x * y),
        _ => N::F(to_f(a) * to_f(b)),
    }
}

pub fn neg(a: N) -> N {
    match a {
        N::I(x) => N::I(-x),
        N::F(x) => N::F(-x),
    }
}

/// True division (Python raises ZeroDivisionError for a zero divisor, int or float).
pub fn div(a: N, b: N) -> R<f64> {
    let zero = match b {
        N::I(y) => y == 0,
        N::F(y) => y == 0.0,
    };
    if zero {
        return Err("ZeroDivisionError".into());
    }
    // ints below 2^53 convert exactly, so the double division is Python's correctly rounded int / int
    Ok(to_f(a) / to_f(b))
}

/// int(x) of a number: truncation toward zero.
pub fn trunc(a: N) -> R<N> {
    match a {
        N::I(_) => Ok(a),
        N::F(x) => {
            if !x.is_finite() {
                return Err("cannot convert float to integer".into());
            }
            Ok(N::I(x.trunc() as i128))
        }
    }
}

/// A Python dict key made from a number (an integral float equals its int: hash(2.0) == hash(2)).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum NKey {
    I(i128),
    F(u64),
}

pub fn nkey(a: N) -> NKey {
    match a {
        N::I(i) => NKey::I(i),
        N::F(x) => {
            if x.is_finite() && x == x.trunc() && x.abs() < 1.7e38 {
                NKey::I(x as i128)
            } else {
                NKey::F(x.to_bits())
            }
        }
    }
}

// ------------------------------------------------------------------------------------------------ strings
/// str(v) for a scalar (str, int, float, bool, None); lists and dicts are refused (see the module comment).
pub fn py_str(v: &Value) -> R<String> {
    match v {
        Value::Str(s) => Ok(s.to_string()),
        Value::Int(i) => Ok(i.to_string()),
        Value::Float(x) => Ok(float_repr(*x)),
        Value::Bool(true) => Ok("True".into()),
        Value::Bool(false) => Ok("False".into()),
        Value::Null => Ok("None".into()),
        other => Err(format!("str() of a {} is not supported", type_name(other))),
    }
}

/// board.toid: "".join(ch for ch in str(s or "").lower() if ch.isalnum())
pub fn toid(v: Option<&Value>) -> R<String> {
    let s = match v {
        Some(x) if truthy(x) => py_str(x)?,
        _ => return Ok(String::new()),
    };
    Ok(toid_str(&s))
}

pub fn toid_str(s: &str) -> String {
    if s.is_ascii() {
        return s.bytes().filter(|b| b.is_ascii_alphanumeric()).map(|b| b.to_ascii_lowercase() as char).collect();
    }
    let mut out = String::with_capacity(s.len());
    for c in s.chars().flat_map(|c| c.to_lowercase()) {
        if c.is_alphanumeric() {
            out.push(c);
        }
    }
    out
}

/// An int-like index (int or bool), as Python's sequence indexing accepts.
pub fn int_index(v: &Value) -> R<i128> {
    match v {
        Value::Int(i) => Ok(*i),
        Value::Bool(b) => Ok(*b as i128),
        other => Err(format!("indices must be integers, not {}", type_name(other))),
    }
}

/// seq[i] with Python's negative indexing: the position in a sequence of length n.
pub fn seq_pos(i: i128, n: usize) -> R<usize> {
    let n = n as i128;
    let j = if i < 0 { i + n } else { i };
    if j < 0 || j >= n {
        return Err("IndexError: index out of range".into());
    }
    Ok(j as usize)
}

/// "ab"[pos]
pub fn ab(v: &Value) -> R<&'static str> {
    let i = int_index(v)?;
    Ok(["a", "b"][seq_pos(i, 2)?])
}

/// int(s) of a str (Python: surrounding whitespace, a sign, digits with single underscores between them).
pub fn int_of_str(s: &str) -> R<i128> {
    let t = s.trim_matches(|c: char| c.is_whitespace());
    let bad = || format!("ValueError: invalid literal for int(): {:?}", s);
    let (neg, body) = if let Some(b) = t.strip_prefix('-') {
        (true, b)
    } else if let Some(b) = t.strip_prefix('+') {
        (false, b)
    } else {
        (false, t)
    };
    if body.is_empty() || body.starts_with('_') || body.ends_with('_') || body.contains("__") {
        return Err(bad());
    }
    let digits: String = body.chars().filter(|c| *c != '_').collect();
    if !digits.chars().all(|c| c.is_ascii_digit()) {
        return Err(bad());
    }
    let v: i128 = digits.parse().map_err(|_| bad())?;
    Ok(if neg { -v } else { v })
}

/// Python equality of a value with a str.
pub fn eq_str(v: &Value, s: &str) -> bool {
    matches!(v, Value::Str(x) if x == s)
}

/// Python equality of a value with the int 1 (1, 1.0 and True all equal 1).
pub fn eq_one(v: Option<&Value>) -> bool {
    match v {
        Some(Value::Int(1)) | Some(Value::Bool(true)) => true,
        Some(Value::Float(x)) => *x == 1.0,
        _ => false,
    }
}
