//! Build script of the encoder's napi-rs binding. Embeds the encoder's build hash: sha256 over, for every hashed
//! file in path order, "<relative path>\0<sha256 hex of its contents>\n"; hashed: every Cargo.toml, Cargo.lock and
//! build.rs under encoder/, every .rs under encoder/core/src and encoder/node/src (never encoder/target,
//! encoder/core/tests or encoder/fixtures). engine/src/encoder4 computes the same from the tree and refuses a stale
//! addon. Nothing under calc/ is read: Phase 3's calculator build hash is untouched by the encoder.

use sha2::{Digest, Sha256};
use std::fs;
use std::path::{Path, PathBuf};

const SKIP_DIRS: [&str; 4] = ["encoder/target", "encoder/core/tests", "encoder/fixtures", "encoder/.cargo"];

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{:02x}", b)).collect()
}

fn walk(root: &Path, dir: &Path, out: &mut Vec<String>) {
    let mut entries: Vec<PathBuf> = fs::read_dir(dir).expect("read encoder/").map(|e| e.unwrap().path()).collect();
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
            || (name.ends_with(".rs") && (rel.starts_with("encoder/core/src/") || rel.starts_with("encoder/node/src/")));
        if keep {
            out.push(rel);
        }
    }
}

fn main() {
    napi_build::setup();
    let manifest = PathBuf::from(std::env::var("CARGO_MANIFEST_DIR").unwrap());
    let root = manifest.parent().unwrap().parent().unwrap().to_path_buf();
    let mut files = Vec::new();
    walk(&root, &root.join("encoder"), &mut files);
    files.sort(); // the same order as engine/src/encoder4/buildhash.js (a plain sort of the relative paths)
    let mut h = Sha256::new();
    for rel in &files {
        let body = fs::read(root.join(rel)).expect("read hashed file");
        h.update(format!("{}\0{}\n", rel, hex(&Sha256::digest(&body))).as_bytes());
        println!("cargo:rerun-if-changed={}", root.join(rel).display());
    }
    println!("cargo:rustc-env=VESPASIAN_ENCODER_BUILD_HASH={}", hex(&h.finalize()));
}
