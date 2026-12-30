//! The calculator's input: the state reader's output (engine/src/calc/state.js), packed into whole numbers by
//! engine/src/calc/pack.js and decoded here. The structs and the decoder are generated at build time from
//! calc/data/layout.json (the reader's SCHEMA and the string dictionary), so the Node and Rust sides read the
//! same layout; a layout that differs from the one the binding packs with is refused at load (binding.js).
//!
//! Packing (pack.js): integers as themselves, null as -2^31, booleans 0/1, strings as 0 (''), 1 + their index
//! in the dictionary, or -(1 + k) for the k-th string of the per-input list; lists as a count then the items;
//! a nullable value as 0 (null) or 1 then the value; an object's fields in schema order.

use std::sync::Arc;
use serde_json::Value;

pub const NULL_INT: i32 = i32::MIN;

/// A string of the input: its dictionary code (> 0), 0 for '', or -(1 + k) for the input's k-th extra string.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub struct Sym(pub i32);

impl Sym {
    pub const EMPTY: Sym = Sym(0);

    pub fn is_empty(self) -> bool {
        self.0 == 0
    }

    /// The string, given the input's extra strings.
    pub fn text<'a>(self, extra: &'a [String]) -> &'a str {
        if self.0 == 0 {
            ""
        } else if self.0 > 0 {
            DICT[(self.0 - 1) as usize]
        } else {
            extra[(-self.0 - 1) as usize].as_str()
        }
    }

    pub fn to_json(&self, extra: &[String]) -> Value {
        Value::String(self.text(extra).to_string())
    }
}

/// The dictionary code of a string, if it is in the dictionary.
pub fn sym_of(s: &str) -> Option<Sym> {
    use std::collections::HashMap;
    use std::sync::OnceLock;
    // (U12) a plain multiply-and-rotate hash (FxHash's) instead of the standard library's SipHash: the same map
    // and the same answers, found faster (handlers look names up on every computation)
    static INDEX: OnceLock<HashMap<&'static str, i32, FxBuild>> = OnceLock::new();
    let index = INDEX.get_or_init(|| DICT.iter().enumerate().map(|(i, s)| (*s, i as i32 + 1)).collect());
    if s.is_empty() {
        return Some(Sym::EMPTY);
    }
    index.get(s).map(|&c| Sym(c))
}

/// `sym_of` for a string known when the calculator is built (`opt_sym!`, `ty!`): the same answer, looked up by the
/// compiler. Two equal strings are never both in the dictionary (calc/core/tests/input.rs).
pub const fn dict_sym(s: &str) -> Option<Sym> {
    let mut i = 0;
    while i < DICT.len() {
        if same_text(DICT[i], s) {
            return Some(Sym(i as i32 + 1));
        }
        i += 1;
    }
    None
}

/// `a == b` where the compiler can work it out.
pub const fn same_text(a: &str, b: &str) -> bool {
    let (a, b) = (a.as_bytes(), b.as_bytes());
    if a.len() != b.len() {
        return false;
    }
    let mut i = 0;
    while i < a.len() {
        if a[i] != b[i] {
            return false;
        }
        i += 1;
    }
    true
}

/// `battle::opt_sym` of a string written in the code: None when the pinned data has no such id.
macro_rules! opt_sym {
    ($s:literal) => {
        const { $crate::input::dict_sym($s) }
    };
}

/// The code of a type's name written in the code; a name the dictionary lacks does not build.
macro_rules! ty {
    ($name:literal) => {
        const {
            match $crate::input::dict_sym($name) {
                Some(x) => x,
                None => panic!("the type is not in the dictionary"),
            }
        }
    };
}

/// The type chart index of a type's name written in the code (as `ActiveMove::type_idx` has it).
macro_rules! type_idx {
    ($name:literal) => {
        const { $crate::dex::chart_index($name) }
    };
}

pub(crate) use {opt_sym, ty, type_idx};

/// FxHash (rustc's): fast, not keyed; for maps whose order nothing reads and whose keys no player chooses.
#[derive(Default, Clone, Copy)]
pub struct FxHasher(u64);

impl std::hash::Hasher for FxHasher {
    fn write(&mut self, bytes: &[u8]) {
        const K: u64 = 0x51_7c_c1_b7_27_22_0a_95;
        let mut add = |x: u64| self.0 = (self.0.rotate_left(5) ^ x).wrapping_mul(K);
        let words = bytes.chunks_exact(8);
        let rest = words.remainder();
        words.for_each(|w| add(u64::from_le_bytes([w[0], w[1], w[2], w[3], w[4], w[5], w[6], w[7]])));
        if !rest.is_empty() {
            add(rest.iter().rev().fold(0, |x, &b| x << 8 | b as u64));
        }
    }
    fn write_u8(&mut self, i: u8) {
        self.write(&[i]);
    }
    fn finish(&self) -> u64 {
        self.0
    }
}

pub type FxBuild = std::hash::BuildHasherDefault<FxHasher>;

#[derive(Clone, Debug, PartialEq)]
pub struct InputError(pub String);

impl std::fmt::Display for InputError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "packed input: {}", self.0)
    }
}

impl std::error::Error for InputError {}

/// Reads packed integers in order; every malformed value is an error, never a guess.
pub struct Reader<'a> {
    ints: &'a [i32],
    pos: usize,
    extra: usize,
}

impl<'a> Reader<'a> {
    pub fn new(ints: &'a [i32], extra_strings: usize) -> Self {
        Reader { ints, pos: 0, extra: extra_strings }
    }

    pub fn int(&mut self) -> Result<i32, InputError> {
        let v = *self.ints.get(self.pos).ok_or_else(|| InputError(format!("ran out of ints at {}", self.pos)))?;
        self.pos += 1;
        Ok(v)
    }

    pub fn opt_int(&mut self) -> Result<Option<i32>, InputError> {
        let v = self.int()?;
        Ok(if v == NULL_INT { None } else { Some(v) })
    }

    pub fn boolean(&mut self) -> Result<bool, InputError> {
        match self.int()? {
            0 => Ok(false),
            1 => Ok(true),
            v => Err(InputError(format!("boolean {} at {}", v, self.pos - 1))),
        }
    }

    pub fn count(&mut self) -> Result<usize, InputError> {
        let v = self.int()?;
        if v < 0 || v as usize > self.ints.len() - self.pos {
            return Err(InputError(format!("list count {} at {}", v, self.pos - 1)));
        }
        Ok(v as usize)
    }

    pub fn sym(&mut self) -> Result<Sym, InputError> {
        let v = self.int()?;
        if v > DICT.len() as i32 || (v < 0 && (-(v as i64) - 1) as usize >= self.extra) {
            return Err(InputError(format!("string code {} at {}", v, self.pos - 1)));
        }
        Ok(Sym(v))
    }

    pub fn done(&self) -> Result<(), InputError> {
        if self.pos != self.ints.len() {
            return Err(InputError(format!("{} ints left over", self.ints.len() - self.pos)));
        }
        Ok(())
    }
}

include!(concat!(env!("OUT_DIR"), "/input_gen.rs"));

/// A side's Pokémon, used as a list of them. A copy of a battle shares them, and copies one only when it is changed: the
/// what-ifs and the spread guesses copy the battle for every change of one or two Pokémon.
#[derive(Clone, Debug, PartialEq)]
pub struct Mons(Vec<Arc<Mon>>);

impl From<Vec<Mon>> for Mons {
    fn from(mons: Vec<Mon>) -> Self {
        Mons(mons.into_iter().map(Arc::new).collect())
    }
}

impl Mons {
    pub fn len(&self) -> usize {
        self.0.len()
    }

    pub fn iter(&self) -> impl ExactSizeIterator<Item = &Mon> + Clone {
        self.0.iter().map(|m| &**m)
    }

    pub fn iter_mut(&mut self) -> impl Iterator<Item = &mut Mon> {
        self.0.iter_mut().map(Arc::make_mut)
    }

    pub fn get(&self, k: usize) -> Option<&Mon> {
        self.0.get(k).map(|m| &**m)
    }

    pub fn get_mut(&mut self, k: usize) -> Option<&mut Mon> {
        self.0.get_mut(k).map(Arc::make_mut)
    }
}

impl std::ops::Index<usize> for Mons {
    type Output = Mon;
    fn index(&self, k: usize) -> &Mon {
        &self.0[k]
    }
}

impl std::ops::IndexMut<usize> for Mons {
    fn index_mut(&mut self, k: usize) -> &mut Mon {
        Arc::make_mut(&mut self.0[k])
    }
}

/// Decodes a whole packed input (every int must be used).
pub fn decode(ints: &[i32], extra: &[String]) -> Result<Input, InputError> {
    let mut r = Reader::new(ints, extra.len());
    let input = Input::decode(&mut r)?;
    r.done()?;
    Ok(input)
}
