//! Embeds the build hash of the library: over the sources of battles/ and of all it is built on. vespasian/rsbattles works out the same
//! from the tree, and refuses a library of other sources.

include!("../../inputs/node/hash.rs");

fn main() {
    let root = std::path::PathBuf::from(std::env::var("CARGO_MANIFEST_DIR").unwrap()).join("../..").canonicalize().unwrap();
    println!("cargo:rustc-env=VESPASIAN_BATTLES_BUILD_HASH={}", build_hash(&root, &["battles", "calc", "encoder", "inputs", "sim"]));
}
