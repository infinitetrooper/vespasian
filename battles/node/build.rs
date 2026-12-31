//! Embeds the build hash of the add-on: over the same sources as the library's (battles/c/build.rs).

include!("../../inputs/node/hash.rs");

fn main() {
    napi_build::setup();
    let root = std::path::PathBuf::from(std::env::var("CARGO_MANIFEST_DIR").unwrap()).join("../..").canonicalize().unwrap();
    println!("cargo:rustc-env=VESPASIAN_BATTLES_BUILD_HASH={}", build_hash(&root, &["battles", "calc", "encoder", "inputs", "sim"]));
}
