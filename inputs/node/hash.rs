/// The build hash of the sources in `tops`: sha256 over, for every hashed file in path order, "<relative path>\0<sha256 hex of its
/// contents>\n". Hashed: the Rust sources, the .json files of data/, and Cargo's files. Cargo builds again when one changes.
fn build_hash(root: &std::path::Path, tops: &[&str]) -> String {
    use sha2::{Digest, Sha256};
    const SKIP: [&str; 6] = ["target", "tests", "fixtures", ".cargo", "check", "tools"];

    fn hex(bytes: &[u8]) -> String {
        bytes.iter().map(|b| format!("{b:02x}")).collect()
    }

    fn walk(root: &std::path::Path, dir: &std::path::Path, out: &mut Vec<String>) {
        for p in std::fs::read_dir(dir).expect("a source folder").map(|e| e.unwrap().path()) {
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

    let mut files = Vec::new();
    for top in tops {
        walk(root, &root.join(top), &mut files);
    }
    files.sort();
    let mut h = Sha256::new();
    for rel in &files {
        let body = std::fs::read(root.join(rel)).expect("a source file");
        h.update(format!("{rel}\0{}\n", hex(&Sha256::digest(&body))).as_bytes());
        println!("cargo:rerun-if-changed={}", root.join(rel).display());
    }
    hex(&h.finalize())
}
