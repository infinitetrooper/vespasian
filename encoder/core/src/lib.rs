//! Vespasian's Phase 4 observation encoder in Rust (decisions.md, "Phase 4 encoder in Rust, inside the game
//! workers": a user decision of 2026-12-16). It runs inside each Node game worker, next to the fact calculator, and
//! sends Python finished arrays. The Python encoder (vespasian/encoder) is the ANSWER KEY: for every position this
//! encoder must give byte-identical arrays (every tensor and mask, open and closed sheets, name hiding included).
//! Design: docs/verification/phase-4.md, section "Rust encoder". Check 4.28.
//!
//! Public API:
//!   Tables::load(root) -> Tables          reads, once per process, vespasian/encoder/schema.json, data/dictionary.json
//!                                         (+ .sha256) and data/desc-vectors.json (+ desc-vectors.sha256); checks the
//!                                         schema version, the layout this crate writes, every checksum and the
//!                                         dictionary link; refuses anything else
//!   encode(&tables, obs4, opts, facts, hide_names) -> wire block (Vec<u8>)   one decision; obs4 / opts / facts are
//!                                         the JSON texts Python would parse (facts None: obs4's own `facts`)
//!   encode_pos(...) -> enc::Pos           the same, as arrays (tests)
//!   hides_names(game_seed, purpose) -> bool   vespasian/encoder/names.py's draw, bit for bit
//!   pyjson::{parse, dumps_sorted, float_repr}  JSON read with Python's json semantics (int vs float, key order),
//!                                         and Python's json.dumps(sort_keys=True) text (the fact rows' sort key)
//!   wire::{WIRE_VERSION, MAGIC, HEADER_LEN}   the compact block's layout (vespasian/rsenc/wire.py reads it)
//! Modules: py (Python's semantics on parsed JSON), layout (the tensors and columns), tables, enc (the encoder:
//! board, field, facts, options, history, name mask), wire.

pub mod enc;
pub mod layout;
pub mod names;
pub mod py;
pub mod pyjson;
pub mod tables;
pub mod wire;

/// The schema version this crate writes (vespasian/encoder/schema.py SCHEMA_VERSION).
pub const SCHEMA_VERSION: u32 = 1;

/// Why a position was not encoded: the Python encoder raises EncodeError (or another exception) for the same
/// position; the identity check counts a refusal on one side only as a difference.
#[derive(Debug, Clone, PartialEq)]
pub struct EncodeError(pub String);

impl std::fmt::Display for EncodeError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(&self.0)
    }
}

/// Encodes one decision into the wire block (docs/verification/phase-4.md, "Rust encoder", wire format).
pub fn encode(
    tables: &tables::Tables,
    obs4: &str,
    opts: &str,
    facts: Option<&str>,
    hide_names: bool,
) -> Result<Vec<u8>, EncodeError> {
    let pos = enc::encode_pos(tables, obs4, opts, facts, hide_names).map_err(EncodeError)?;
    wire::write(tables, &pos).map_err(EncodeError)
}

/// The same decision as arrays (tests and tools).
pub fn encode_pos(
    tables: &tables::Tables,
    obs4: &str,
    opts: &str,
    facts: Option<&str>,
    hide_names: bool,
) -> Result<enc::Pos, EncodeError> {
    enc::encode_pos(tables, obs4, opts, facts, hide_names).map_err(EncodeError)
}
