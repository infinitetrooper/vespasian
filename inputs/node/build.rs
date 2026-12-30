//! Embeds the build hash of the inputs builder's add-on: sha256 over, for every hashed file in path order,
//! "<relative path>\0<sha256 hex of its contents>\n". Hashed: the sources of inputs/ and of the two crates it is built on,
//! calc/ and encoder/, and their data (the .json files of data/). engine/src/inputs/buildhash.js works out the same from the tree, and an
//! add-on of other sources is refused.

use sha2::{Digest, Sha256};
use std::fs;
use std::path::{Path, PathBuf};

const TOPS: [&str; 3] = ["calc", "encoder", "inputs"];
const SKIP: [&str; 4] = ["target", "tests", "fixtures", ".cargo"];

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

fn walk(root: &Path, dir: &Path, out: &mut Vec<String>) {
    for p in fs::read_dir(dir).expect("a source folder").map(|e| e.unwrap().path()) {
        let name = p.file_name().unwrap().to_string_lossy().to_string();
        if p.is_dir() {
            if !SKIP.contains(&name.as_str()) {
                walk(root, &p, out);
            }
        } else if name.ends_with(".rs") || (name.ends_with(".json") && dir.ends_with("data")) || name == "Cargo.toml" || name == "Cargo.lock" {
            out.push(p.strip_prefix(root).unwrap().to_string_lossy().replace('\\', "/"));
        }
    }
}

fn main() {
    napi_build::setup();
    let manifest = PathBuf::from(std::env::var("CARGO_MANIFEST_DIR").unwrap());
    let root = manifest.parent().unwrap().parent().unwrap().to_path_buf();
    let mut files = Vec::new();
    for top in TOPS {
        walk(&root, &root.join(top), &mut files);
    }
    files.sort();
    let mut h = Sha256::new();
    for rel in &files {
        let body = fs::read(root.join(rel)).expect("a source file");
        h.update(format!("{rel}\0{}\n", hex(&Sha256::digest(&body))).as_bytes());
        println!("cargo:rerun-if-changed={}", root.join(rel).display());
    }
    println!("cargo:rustc-env=VESPASIAN_INPUTS_BUILD_HASH={}", hex(&h.finalize()));
}
