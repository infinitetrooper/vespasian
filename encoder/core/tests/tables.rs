//! The static tables are read once and checked (docs/verification/phase-4.md, "Rust encoder", schema and tables).
//! Written before the code: fails until vespasian_encoder::tables is written.

use sha2::{Digest, Sha256};
use std::fs;
use std::path::{Path, PathBuf};
use vespasian_encoder::tables::Tables;

fn root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../..").canonicalize().unwrap()
}

fn hex(b: &[u8]) -> String {
    b.iter().map(|x| format!("{:02x}", x)).collect()
}

/// A copy of the files Tables::load reads, under a temporary root, with `edit` applied to one of them.
fn copy_root(tag: &str, rel: &str, edit: impl Fn(String) -> String) -> PathBuf {
    let dst = std::env::temp_dir().join(format!("vespasian-encoder-tables-{}-{}", tag, std::process::id()));
    let _ = fs::remove_dir_all(&dst);
    for f in [
        "vespasian/encoder/schema.json",
        "data/dictionary.json",
        "data/dictionary.json.sha256",
        "data/desc-vectors.json",
        "data/desc-vectors.npy",
        "data/desc-vectors.sha256",
    ] {
        let to = dst.join(f);
        fs::create_dir_all(to.parent().unwrap()).unwrap();
        let body = fs::read(root().join(f)).unwrap();
        if f == rel {
            fs::write(&to, edit(String::from_utf8(body).unwrap())).unwrap();
        } else {
            fs::write(&to, body).unwrap();
        }
    }
    dst
}

#[test]
fn loads_the_committed_tables_and_reports_their_checksums() {
    let t = Tables::load(&root()).expect("the committed tables load");
    let schema = fs::read(root().join("vespasian/encoder/schema.json")).unwrap();
    assert_eq!(t.schema_sha256, hex(&Sha256::digest(&schema)));
    let dict = fs::read(root().join("data/dictionary.json")).unwrap();
    assert_eq!(t.dictionary_sha256, hex(&Sha256::digest(&dict)));
}

fn refused(dir: &Path, what: &str) {
    match Tables::load(dir) {
        Ok(_) => panic!("{what}: loaded"),
        Err(e) => assert!(!e.contains("not built yet"), "{what}: refused only because the encoder is not built: {e}"),
    }
}

#[test]
fn refuses_another_schema_version() {
    let d = copy_root("version", "vespasian/encoder/schema.json", |s| {
        assert!(s.contains("\"schema_version\": 2"));
        s.replace("\"schema_version\": 2", "\"schema_version\": 1")
    });
    refused(&d, "schema_version 1");
}

#[test]
fn refuses_a_schema_with_a_field_it_does_not_write() {
    let d = copy_root("field", "vespasian/encoder/schema.json", |s| s.replacen("\"name\": \"hp_frac\"", "\"name\": \"hp_frac_new\"", 1));
    refused(&d, "a renamed field");
}

#[test]
fn refuses_a_dictionary_that_fails_its_checksum() {
    let d = copy_root("dict", "data/dictionary.json", |s| s.replacen("\"aerialace\"", "\"aerialacf\"", 1));
    refused(&d, "a tampered dictionary");
}

#[test]
fn refuses_description_rows_built_from_another_dictionary() {
    let d = copy_root("vec", "data/desc-vectors.json", |s| s.replacen("accelerock", "accelerocj", 1));
    refused(&d, "tampered description rows");
}
