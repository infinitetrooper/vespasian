//! The static tables, read once per process (docs/verification/phase-4.md, "Rust encoder"):
//!   vespasian/encoder/schema.json    every tensor and column; its schema_version must equal SCHEMA_VERSION, its
//!                                    dictionary_sha256 the dictionary's, and its tensors and fields exactly the
//!                                    layout this crate writes (no field missing, none extra, same shapes and dtypes)
//!   data/dictionary.json (+ .sha256) IDs and move properties (vespasian/dictionary)
//!   data/desc-vectors.json (+ data/desc-vectors.sha256)   the description-vector rows' (category, key); only the
//!                                    row numbers are needed, never the vectors
//! Tables::load(root) refuses (Err) on any mismatch, before a game is played.

use crate::NOT_BUILT;
use std::path::Path;

pub struct Tables {
    /// sha256 hex of vespasian/encoder/schema.json's bytes (sent in the worker's hello; its first 8 bytes in every
    /// wire block)
    pub schema_sha256: String,
    pub dictionary_sha256: String,
}

impl Tables {
    pub fn load(_root: &Path) -> Result<Tables, String> {
        Err(NOT_BUILT.to_string())
    }
}
