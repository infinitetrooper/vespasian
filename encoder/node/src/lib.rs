//! The napi-rs binding of the Phase 4 Rust encoder (loaded only through engine/src/encoder4, which checks the build
//! hash and the tables before handing out a handle; docs/verification/phase-4.md, "Rust encoder").
//!   buildHash() -> string
//!   new Encoder(root) -> handle       reads the tables once (vespasian_encoder::tables::Tables::load)
//!   encoder.info() -> JSON text       {schemaSha256, schemaVersion, wireVersion, dictionarySha256, buildHash}
//!   encoder.encode(obs4Json, optsJson, factsJson | null, hideNames) -> Buffer   the wire block
//!   encoder.encodeTimed(...) -> Buffer   the same, adding the call's nanoseconds to the counters (encodeTake)
//!   encoder.encodeTake() -> [calls, ns]  the counters since the last take
//!   hidesNames(gameSeed: decimal string, any 64-bit two's-complement integer, purpose) -> bool

use napi::bindgen_prelude::*;
use napi_derive::napi;
use std::cell::Cell;
use std::path::Path;
use std::time::Instant;
use vespasian_encoder::{names, tables::Tables, wire, SCHEMA_VERSION};

#[napi]
pub fn build_hash() -> String {
    env!("VESPASIAN_ENCODER_BUILD_HASH").to_string()
}

#[napi]
pub struct Encoder {
    tables: Tables,
    calls: Cell<f64>,
    ns: Cell<f64>,
}

#[napi]
impl Encoder {
    #[napi(constructor)]
    pub fn new(root: String) -> Result<Self> {
        let tables = Tables::load(Path::new(&root)).map_err(Error::from_reason)?;
        Ok(Encoder { tables, calls: Cell::new(0.0), ns: Cell::new(0.0) })
    }

    #[napi]
    pub fn info(&self) -> String {
        format!(
            "{{\"schemaSha256\":\"{}\",\"schemaVersion\":{},\"wireVersion\":{},\"dictionarySha256\":\"{}\",\"buildHash\":\"{}\"}}",
            self.tables.schema_sha256,
            SCHEMA_VERSION,
            wire::WIRE_VERSION,
            self.tables.dictionary_sha256,
            env!("VESPASIAN_ENCODER_BUILD_HASH")
        )
    }

    #[napi]
    pub fn encode(&self, obs4: String, opts: String, facts: Option<String>, hide_names: bool) -> Result<Buffer> {
        vespasian_encoder::encode(&self.tables, &obs4, &opts, facts.as_deref(), hide_names)
            .map(Buffer::from)
            .map_err(|e| Error::from_reason(e.0))
    }

    #[napi]
    pub fn encode_timed(&self, obs4: String, opts: String, facts: Option<String>, hide_names: bool) -> Result<Buffer> {
        let t = Instant::now();
        let r = self.encode(obs4, opts, facts, hide_names);
        self.calls.set(self.calls.get() + 1.0);
        self.ns.set(self.ns.get() + t.elapsed().as_nanos() as f64);
        r
    }

    #[napi]
    pub fn encode_take(&self) -> Vec<f64> {
        let out = vec![self.calls.get(), self.ns.get()];
        self.calls.set(0.0);
        self.ns.set(0.0);
        out
    }
}

#[napi]
pub fn hides_names(game_seed: String, purpose: String) -> Result<bool> {
    let s: i128 = game_seed
        .trim()
        .parse()
        .map_err(|_| Error::from_reason(format!("hidesNames: game seed {:?} is not an integer", game_seed)))?;
    // Python: (int(seed) ^ SALT) & (2^64 - 1): the seed's low 64 bits, two's complement
    names::hides_names(s as u64, &purpose).map_err(Error::from_reason)
}
