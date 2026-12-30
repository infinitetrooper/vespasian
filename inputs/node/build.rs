//! Embeds the build hash of the inputs builder's add-on: over the sources of inputs/ and of the two crates it is built on, calc/ and
//! encoder/. engine/src/inputs/buildhash.js works out the same from the tree, and an add-on of other sources is refused.

include!("hash.rs");

fn main() {
    napi_build::setup();
    let root = std::path::PathBuf::from(std::env::var("CARGO_MANIFEST_DIR").unwrap()).join("../..").canonicalize().unwrap();
    println!("cargo:rustc-env=VESPASIAN_INPUTS_BUILD_HASH={}", build_hash(&root, &["calc", "encoder", "inputs"]));
}
