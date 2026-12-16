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
//!
//! Where this reader is stricter than Python's (each never written by JavaScript's JSON.stringify or Python's
//! json.dumps of the observer's output, so never met by the encoder): NaN / Infinity literals, a lone UTF-16
//! surrogate in a \u escape, and an integer outside +-2^127 are refused (Python reads them). Ints are kept as i128,
//! so every integer JSON.stringify writes as digits (|x| < 1e21) is exact.

use std::fmt::Write;

/// A JSON string: up to 22 bytes kept inline (no allocation; nearly every key and name the observer writes), longer
/// ones on the heap. Reads as a &str (Deref). Parsing a position allocates far less this way (check 4.28's timing:
/// most of the parse time was malloc / free of small strings).
#[derive(Clone)]
pub enum SStr {
    Inline(u8, [u8; SStr::INLINE]),
    Heap(Box<str>),
}

impl SStr {
    pub const INLINE: usize = 22;
    pub const EMPTY: SStr = SStr::Inline(0, [0; SStr::INLINE]);

    pub fn new(s: &str) -> SStr {
        if s.len() <= SStr::INLINE {
            let mut b = [0u8; SStr::INLINE];
            b[..s.len()].copy_from_slice(s.as_bytes());
            SStr::Inline(s.len() as u8, b)
        } else {
            SStr::Heap(s.into())
        }
    }

    #[inline]
    pub fn as_str(&self) -> &str {
        match self {
            // SAFETY: the bytes were copied from a &str (SStr::new), so they are valid UTF-8
            SStr::Inline(n, b) => unsafe { std::str::from_utf8_unchecked(&b[..*n as usize]) },
            SStr::Heap(s) => s,
        }
    }
}

impl std::ops::Deref for SStr {
    type Target = str;
    #[inline]
    fn deref(&self) -> &str {
        self.as_str()
    }
}

impl std::fmt::Debug for SStr {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        std::fmt::Debug::fmt(self.as_str(), f)
    }
}

impl std::fmt::Display for SStr {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(self.as_str())
    }
}

impl PartialEq for SStr {
    fn eq(&self, o: &SStr) -> bool {
        self.as_str() == o.as_str()
    }
}
impl Eq for SStr {}
impl PartialEq<str> for SStr {
    fn eq(&self, o: &str) -> bool {
        self.as_str() == o
    }
}
impl PartialEq<&str> for SStr {
    fn eq(&self, o: &&str) -> bool {
        self.as_str() == *o
    }
}
impl PartialEq<String> for SStr {
    fn eq(&self, o: &String) -> bool {
        self.as_str() == o.as_str()
    }
}
impl PartialEq<SStr> for str {
    fn eq(&self, o: &SStr) -> bool {
        self == o.as_str()
    }
}
impl PartialEq<SStr> for &str {
    fn eq(&self, o: &SStr) -> bool {
        *self == o.as_str()
    }
}
impl From<&str> for SStr {
    fn from(s: &str) -> SStr {
        SStr::new(s)
    }
}
impl From<String> for SStr {
    fn from(s: String) -> SStr {
        if s.len() <= SStr::INLINE {
            SStr::new(&s)
        } else {
            SStr::Heap(s.into_boxed_str())
        }
    }
}
impl std::borrow::Borrow<str> for SStr {
    fn borrow(&self) -> &str {
        self.as_str()
    }
}

#[derive(Debug, Clone, PartialEq)]
pub enum Value {
    Null,
    Bool(bool),
    Int(i128),
    Float(f64),
    Str(SStr),
    List(Vec<Value>),
    Object(Vec<(SStr, Value)>),
}

struct Parser<'a> {
    s: &'a [u8],
    i: usize,
    /// scratch stacks: a container's items are gathered here and moved into one exactly-sized Vec at its end
    vals: Vec<Value>,
    kvs: Vec<(SStr, Value)>,
}

const MAX_DEPTH: usize = 512;

impl<'a> Parser<'a> {
    fn err<T>(&self, what: &str) -> Result<T, String> {
        Err(format!("JSON: {} at byte {}", what, self.i))
    }

    fn ws(&mut self) {
        while self.i < self.s.len() {
            match self.s[self.i] {
                b' ' | b'\t' | b'\n' | b'\r' => self.i += 1,
                _ => break,
            }
        }
    }

    fn value(&mut self, depth: usize) -> Result<Value, String> {
        if depth > MAX_DEPTH {
            return self.err("nested too deeply");
        }
        self.ws();
        if self.i >= self.s.len() {
            return self.err("expecting a value");
        }
        match self.s[self.i] {
            b'{' => self.object(depth),
            b'[' => self.list(depth),
            b'"' => Ok(Value::Str(self.string()?)),
            b'n' => self.lit(b"null", Value::Null),
            b't' => self.lit(b"true", Value::Bool(true)),
            b'f' => self.lit(b"false", Value::Bool(false)),
            b'-' | b'0'..=b'9' => self.number(),
            _ => self.err("expecting a value"),
        }
    }

    fn lit(&mut self, word: &[u8], v: Value) -> Result<Value, String> {
        if self.s[self.i..].starts_with(word) {
            self.i += word.len();
            Ok(v)
        } else {
            self.err("expecting a value")
        }
    }

    fn number(&mut self) -> Result<Value, String> {
        let start = self.i;
        let s = self.s;
        let mut i = self.i;
        if s[i] == b'-' {
            i += 1;
        }
        if i >= s.len() || !s[i].is_ascii_digit() {
            return self.err("expecting a value");
        }
        if s[i] == b'0' {
            i += 1;
        } else {
            while i < s.len() && s[i].is_ascii_digit() {
                i += 1;
            }
        }
        let mut float = false;
        // Python's NUMBER_RE: (-?(?:0|[1-9]\d*))(\.\d+)?([eE][-+]?\d+)? ; a '.' or 'e' not followed by digits is not
        // part of the number (and then fails as extra data)
        if i < s.len() && s[i] == b'.' && i + 1 < s.len() && s[i + 1].is_ascii_digit() {
            i += 1;
            while i < s.len() && s[i].is_ascii_digit() {
                i += 1;
            }
            float = true;
        }
        if i < s.len() && (s[i] == b'e' || s[i] == b'E') {
            let mut j = i + 1;
            if j < s.len() && (s[j] == b'+' || s[j] == b'-') {
                j += 1;
            }
            if j < s.len() && s[j].is_ascii_digit() {
                while j < s.len() && s[j].is_ascii_digit() {
                    j += 1;
                }
                i = j;
                float = true;
            }
        }
        self.i = i;
        let text = std::str::from_utf8(&s[start..i]).unwrap();
        if float {
            match text.parse::<f64>() {
                Ok(x) => Ok(Value::Float(x)),
                Err(_) => self.err("bad number"),
            }
        } else {
            match text.parse::<i128>() {
                Ok(x) => Ok(Value::Int(x)),
                Err(_) => self.err("integer out of range"),
            }
        }
    }

    fn hex4(&mut self) -> Result<u32, String> {
        if self.i + 4 > self.s.len() {
            return self.err("invalid \\uXXXX escape");
        }
        let mut v = 0u32;
        for k in 0..4 {
            let c = self.s[self.i + k];
            let d = match c {
                b'0'..=b'9' => c - b'0',
                b'a'..=b'f' => c - b'a' + 10,
                b'A'..=b'F' => c - b'A' + 10,
                _ => return self.err("invalid \\uXXXX escape"),
            };
            v = v * 16 + d as u32;
        }
        self.i += 4;
        Ok(v)
    }

    fn string(&mut self) -> Result<SStr, String> {
        self.i += 1; // the opening quote
        let s = self.s;
        // the common case: no escape, one run of plain bytes up to the closing quote (no allocation when short)
        {
            let start = self.i;
            let mut j = start;
            while j < s.len() {
                let c = s[j];
                if c == b'"' || c == b'\\' || c < 0x20 {
                    break;
                }
                j += 1;
            }
            if j < s.len() && s[j] == b'"' {
                let text = std::str::from_utf8(&s[start..j]).map_err(|_| "JSON: invalid UTF-8".to_string())?;
                self.i = j + 1;
                return Ok(SStr::new(text));
            }
        }
        let mut out = String::new();
        loop {
            // copy a run of plain bytes at once
            let start = self.i;
            while self.i < s.len() {
                let c = s[self.i];
                if c == b'"' || c == b'\\' || c < 0x20 {
                    break;
                }
                self.i += 1;
            }
            if self.i > start {
                out.push_str(std::str::from_utf8(&s[start..self.i]).map_err(|_| "JSON: invalid UTF-8".to_string())?);
            }
            if self.i >= s.len() {
                return self.err("unterminated string");
            }
            let c = s[self.i];
            if c == b'"' {
                self.i += 1;
                return Ok(SStr::from(out));
            }
            if c < 0x20 {
                return self.err("invalid control character in a string");
            }
            // backslash
            self.i += 1;
            if self.i >= s.len() {
                return self.err("unterminated string");
            }
            let e = s[self.i];
            self.i += 1;
            match e {
                b'"' => out.push('"'),
                b'\\' => out.push('\\'),
                b'/' => out.push('/'),
                b'b' => out.push('\u{8}'),
                b'f' => out.push('\u{c}'),
                b'n' => out.push('\n'),
                b'r' => out.push('\r'),
                b't' => out.push('\t'),
                b'u' => {
                    let u = self.hex4()?;
                    if (0xD800..0xDC00).contains(&u) {
                        // a high surrogate: Python joins it with a following \u low surrogate
                        if self.i + 6 <= s.len() && s[self.i] == b'\\' && s[self.i + 1] == b'u' {
                            let save = self.i;
                            self.i += 2;
                            let lo = self.hex4()?;
                            if (0xDC00..0xE000).contains(&lo) {
                                let cp = 0x10000 + ((u - 0xD800) << 10) + (lo - 0xDC00);
                                out.push(char::from_u32(cp).unwrap());
                                continue;
                            }
                            self.i = save;
                        }
                        return self.err("a lone surrogate in a \\u escape");
                    }
                    if (0xDC00..0xE000).contains(&u) {
                        return self.err("a lone surrogate in a \\u escape");
                    }
                    out.push(char::from_u32(u).unwrap());
                }
                _ => {
                    self.i -= 1;
                    return self.err("invalid \\escape");
                }
            }
        }
    }

    fn list(&mut self, depth: usize) -> Result<Value, String> {
        self.i += 1;
        self.ws();
        if self.i < self.s.len() && self.s[self.i] == b']' {
            self.i += 1;
            return Ok(Value::List(Vec::new()));
        }
        let base = self.vals.len();
        loop {
            let v = self.value(depth + 1)?;
            self.vals.push(v);
            self.ws();
            if self.i >= self.s.len() {
                return self.err("expecting ',' or ']'");
            }
            match self.s[self.i] {
                b',' => {
                    self.i += 1;
                }
                b']' => {
                    self.i += 1;
                    return Ok(Value::List(self.vals.drain(base..).collect()));
                }
                _ => return self.err("expecting ',' or ']'"),
            }
        }
    }

    fn object(&mut self, depth: usize) -> Result<Value, String> {
        self.i += 1;
        self.ws();
        if self.i < self.s.len() && self.s[self.i] == b'}' {
            self.i += 1;
            return Ok(Value::Object(Vec::new()));
        }
        let base = self.kvs.len();
        loop {
            self.ws();
            if self.i >= self.s.len() || self.s[self.i] != b'"' {
                return self.err("expecting a property name in double quotes");
            }
            let k = self.string()?;
            self.ws();
            if self.i >= self.s.len() || self.s[self.i] != b':' {
                return self.err("expecting ':'");
            }
            self.i += 1;
            let v = self.value(depth + 1)?;
            // Python dict: a repeated key keeps its first place and takes the last value
            if let Some(slot) = self.kvs[base..].iter_mut().find(|(kk, _)| *kk == k) {
                slot.1 = v;
            } else {
                self.kvs.push((k, v));
            }
            self.ws();
            if self.i >= self.s.len() {
                return self.err("expecting ',' or '}'");
            }
            match self.s[self.i] {
                b',' => {
                    self.i += 1;
                }
                b'}' => {
                    self.i += 1;
                    return Ok(Value::Object(self.kvs.drain(base..).collect()));
                }
                _ => return self.err("expecting ',' or '}'"),
            }
        }
    }
}

/// json.loads(text) with the exceptions named in the module comment.
pub fn parse(text: &str) -> Result<Value, String> {
    let mut p = Parser { s: text.as_bytes(), i: 0, vals: Vec::with_capacity(64), kvs: Vec::with_capacity(64) };
    let v = p.value(0)?;
    p.ws();
    if p.i != p.s.len() {
        return p.err("extra data");
    }
    Ok(v)
}

/// Python's repr(float): the shortest digits that read back to the same double; exponent form when the decimal
/// exponent is below -4 or at least 16 ('1e-05', '1.5e+16'), otherwise positional with at least one digit after
/// the point ('100.0', '0.0001').
pub fn float_repr(x: f64) -> String {
    if x.is_nan() {
        return "nan".into();
    }
    if x.is_infinite() {
        return if x > 0.0 { "inf".into() } else { "-inf".into() };
    }
    if x == 0.0 {
        return if x.is_sign_negative() { "-0.0".into() } else { "0.0".into() };
    }
    // Rust's {:e} writes the shortest round-trip digits (the same digits as Python's repr): "d.ddde<exp>"
    let e = format!("{:e}", x);
    let (neg, body) = match e.strip_prefix('-') {
        Some(b) => (true, b),
        None => (false, e.as_str()),
    };
    let (mant, exp) = body.split_once('e').unwrap();
    let exp: i32 = exp.parse().unwrap();
    let digits: String = mant.chars().filter(|c| *c != '.').collect();
    let decpt = exp + 1; // value = 0.<digits> * 10^decpt
    let mut out = String::with_capacity(24);
    if neg {
        out.push('-');
    }
    if decpt <= -4 || decpt > 16 {
        out.push_str(&digits[..1]);
        if digits.len() > 1 {
            out.push('.');
            out.push_str(&digits[1..]);
        }
        let e = decpt - 1;
        let _ = write!(out, "e{}{:02}", if e < 0 { '-' } else { '+' }, e.abs());
    } else if decpt <= 0 {
        out.push_str("0.");
        for _ in 0..(-decpt) {
            out.push('0');
        }
        out.push_str(&digits);
    } else {
        let d = decpt as usize;
        if d < digits.len() {
            out.push_str(&digits[..d]);
            out.push('.');
            out.push_str(&digits[d..]);
        } else {
            out.push_str(&digits);
            for _ in 0..(d - digits.len()) {
                out.push('0');
            }
            out.push_str(".0");
        }
    }
    out
}

/// A float as json.dumps writes it (repr, but NaN / Infinity / -Infinity for the non-finite).
fn json_float(out: &mut String, x: f64) {
    if x.is_nan() {
        out.push_str("NaN");
    } else if x.is_infinite() {
        out.push_str(if x > 0.0 { "Infinity" } else { "-Infinity" });
    } else {
        out.push_str(&float_repr(x));
    }
}

/// A string as json.dumps writes it with ensure_ascii: every character outside ' '..'~' escaped.
pub fn json_str(out: &mut String, s: &str) {
    out.push('"');
    for ch in s.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            '\u{8}' => out.push_str("\\b"),
            '\u{c}' => out.push_str("\\f"),
            ' '..='~' => out.push(ch),
            _ => {
                let c = ch as u32;
                if c >= 0x10000 {
                    let v = c - 0x10000;
                    let _ = write!(out, "\\u{:04x}\\u{:04x}", 0xD800 + (v >> 10), 0xDC00 + (v & 0x3FF));
                } else {
                    let _ = write!(out, "\\u{:04x}", c);
                }
            }
        }
    }
    out.push('"');
}

/// json.dumps(v, sort_keys=True) appended to out.
pub fn dumps_into(out: &mut String, v: &Value) {
    match v {
        Value::Null => out.push_str("null"),
        Value::Bool(true) => out.push_str("true"),
        Value::Bool(false) => out.push_str("false"),
        Value::Int(i) => {
            let _ = write!(out, "{}", i);
        }
        Value::Float(x) => json_float(out, *x),
        Value::Str(s) => json_str(out, s),
        Value::List(xs) => {
            out.push('[');
            for (k, x) in xs.iter().enumerate() {
                if k > 0 {
                    out.push_str(", ");
                }
                dumps_into(out, x);
            }
            out.push(']');
        }
        Value::Object(kv) => {
            let mut refs: Vec<(&str, &Value)> = kv.iter().map(|(k, v)| (k.as_str(), v)).collect();
            dumps_pairs_into(out, &mut refs);
        }
    }
}

/// json.dumps of a dict given as (key, value) pairs with distinct keys, sort_keys=True (sorts `pairs` in place).
pub fn dumps_pairs_into(out: &mut String, pairs: &mut [(&str, &Value)]) {
    // Python sorts str keys by code point; UTF-8 byte order is the same order
    pairs.sort_by(|a, b| a.0.cmp(b.0));
    out.push('{');
    for (k, (key, x)) in pairs.iter().enumerate() {
        if k > 0 {
            out.push_str(", ");
        }
        json_str(out, key);
        out.push_str(": ");
        dumps_into(out, x);
    }
    out.push('}');
}

/// json.dumps(v, sort_keys=True).
pub fn dumps_sorted(v: &Value) -> String {
    let mut out = String::new();
    dumps_into(&mut out, v);
    out
}
