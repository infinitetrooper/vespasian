//! The napi-rs binding of the Phase 4 Rust encoder (loaded only through engine/src/encoder4, which checks the build
//! hash and the tables before handing out a handle). STATUS: interface only; every call fails until the encoder is
//! written (docs/verification/phase-4.md, "Rust encoder").
//!   buildHash() -> string
//!   new Encoder(root) -> handle       reads the tables once (vespasian_encoder::tables::Tables::load)
//!   encoder.info() -> JSON text       {schemaSha256, schemaVersion, wireVersion, dictionarySha256, buildHash}
//!   encoder.encode(obs4Json, optsJson, factsJson | null, hideNames) -> Buffer   the wire block
//!   hidesNames(gameSeed: decimal string, any 64-bit two's-complement integer, purpose) -> bool

use napi::bindgen_prelude::*;
use napi_derive::napi;
use std::path::Path;
use vespasian_encoder::{tables::Tables, NOT_BUILT};

#[napi]
pub fn build_hash() -> String {
    env!("VESPASIAN_ENCODER_BUILD_HASH").to_string()
}

#[napi]
pub struct Encoder {
    tables: Tables,
}

#[napi]
impl Encoder {
    #[napi(constructor)]
    pub fn new(root: String) -> Result<Self> {
        let tables = Tables::load(Path::new(&root)).map_err(Error::from_reason)?;
        Ok(Encoder { tables })
    }

    #[napi]
    pub fn info(&self) -> String {
        format!(
            "{{\"schemaSha256\":\"{}\",\"dictionarySha256\":\"{}\"}}",
            self.tables.schema_sha256, self.tables.dictionary_sha256
        )
    }

    #[napi]
    pub fn encode(&self, obs4: String, opts: String, facts: Option<String>, hide_names: bool) -> Result<Buffer> {
        vespasian_encoder::encode(&self.tables, &obs4, &opts, facts.as_deref(), hide_names)
            .map(Buffer::from)
            .map_err(|e| Error::from_reason(e.0))
    }
}

#[napi]
pub fn hides_names(_game_seed: String, _purpose: String) -> Result<bool> {
    Err(Error::from_reason(NOT_BUILT))
}
