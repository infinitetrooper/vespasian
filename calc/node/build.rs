//! Build script of the napi-rs binding. It embeds the calculator's build hash (check 3.21) in the addon:
//! the same value vespasian/calc/buildhash.py and engine/src/calc/buildhash.js compute from the source tree.
//!
//! Build hash = sha256 over, for every hashed file in path order, "<relative path>\0<sha256 hex of its
//! contents>\n". Hashed files (all under calc/): every Cargo.toml, Cargo.lock and build.rs; every .rs file under
//! calc/core/src and calc/node/src; the generated inputs compiled in (calc/data/dex.json, calc/data/layout.json,
//! calc/data/handler-status.json, calc/data/handler-rows.json). Never calc/target/, calc/scenarios/, calc/fixtures/, calc/core/tests/ or
//! calc/manifest.json. The addon built with the `planted` feature (3.13b) embeds sha256("planted:" + hash),
//! so it can never pass for the production build.

use sha2::{Digest, Sha256};
use std::fs;
use std::path::{Path, PathBuf};

const SKIP_DIRS: [&str; 4] = ["calc/target", "calc/scenarios", "calc/fixtures", "calc/core/tests"];
const DATA_FILES: [&str; 4] = [
    "calc/data/dex.json",
    "calc/data/layout.json",
    "calc/data/handler-status.json",
    "calc/data/handler-rows.json",
];

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{:02x}", b)).collect()
}

fn walk(root: &Path, dir: &Path, out: &mut Vec<String>) {
    let mut entries: Vec<PathBuf> = fs::read_dir(dir).expect("read calc/").map(|e| e.unwrap().path()).collect();
    entries.sort();
    for p in entries {
        let rel = p.strip_prefix(root).unwrap().to_string_lossy().replace('\\', "/");
        if p.is_dir() {
            if !SKIP_DIRS.contains(&rel.as_str()) {
                walk(root, &p, out);
            }
            continue;
        }
        let name = p.file_name().unwrap().to_string_lossy().to_string();
        let keep = name == "Cargo.toml"
            || name == "Cargo.lock"
            || name == "build.rs"
            || (rel.ends_with(".rs") && (rel.starts_with("calc/core/src/") || rel.starts_with("calc/node/src/")))
            || DATA_FILES.contains(&rel.as_str());
        if keep {
            out.push(rel);
        }
    }
}

fn main() {
    napi_build::setup();
    let root = PathBuf::from(std::env::var("CARGO_MANIFEST_DIR").unwrap()).join("../..").canonicalize().unwrap();
    let mut files = Vec::new();
    walk(&root, &root.join("calc"), &mut files);
    files.sort();
    let mut h = Sha256::new();
    for rel in &files {
        let content = fs::read(root.join(rel)).expect("read a hashed file");
        h.update(rel.as_bytes());
        h.update(b"\0");
        h.update(hex(&Sha256::digest(&content)).as_bytes());
        h.update(b"\n");
        println!("cargo:rerun-if-changed={}", root.join(rel).display());
    }
    let mut hash = hex(&h.finalize());
    if std::env::var("CARGO_FEATURE_PLANTED").is_ok() {
        hash = hex(&Sha256::digest(format!("planted:{}", hash).as_bytes()));
    }
    for d in ["calc/core/src", "calc/node/src", "calc/data", "calc/core", "calc/node"] {
        println!("cargo:rerun-if-changed={}", root.join(d).display());
    }
    println!("cargo:rustc-env=VESPASIAN_BUILD_HASH={}", hash);
    println!("cargo:rustc-env=VESPASIAN_HASHED_FILES={}", files.len());
}
