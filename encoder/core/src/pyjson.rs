//! JSON with Python's json-module semantics, so the Rust encoder reads exactly what vespasian/encoder reads:
//!   parse(text) -> Value        a number with a fraction or an exponent is a float, otherwise an int (Python's
//!                               json.loads); object key order is kept; a repeated key keeps its first position and
//!                               its last value (Python dict semantics); strings decoded with \u escapes and
//!                               surrogate pairs
//!   dumps_sorted(&Value) -> String   json.dumps(v, sort_keys=True): ", " and ": " separators, ensure_ascii escapes,
//!                               floats as Python's repr (1e-07, 1e+16, 0.1, -0.0), ints as digits, true/false/null
//!   float_repr(x) -> String     Python's repr(float)
//! (The fact rows' canonical order sorts by json.dumps(..., sort_keys=True) of the row's values: vespasian/encoder/
//! facts.py Row.sort_key.)

use crate::NOT_BUILT;

#[derive(Debug, Clone, PartialEq)]
pub enum Value {
    Null,
    Bool(bool),
    Int(i64),
    Float(f64),
    Str(String),
    List(Vec<Value>),
    Object(Vec<(String, Value)>),
}

pub fn parse(_text: &str) -> Result<Value, String> {
    Err(NOT_BUILT.to_string())
}

pub fn dumps_sorted(_v: &Value) -> String {
    panic!("{}", NOT_BUILT)
}

pub fn float_repr(_x: f64) -> String {
    panic!("{}", NOT_BUILT)
}
