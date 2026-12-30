//! What several test files need.

/// The recorded games, unpacked from `fixtures.tar.xz` once per test file.
pub fn unpacked() -> std::path::PathBuf {
    static DIR: std::sync::OnceLock<std::path::PathBuf> = std::sync::OnceLock::new();
    DIR.get_or_init(|| {
        let dir = std::path::Path::new(env!("CARGO_TARGET_TMPDIR")).join("fixtures");
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).expect("a directory for the fixtures");
        let archive = concat!(env!("CARGO_MANIFEST_DIR"), "/fixtures.tar.xz");
        let tar = std::process::Command::new("tar").args(["-xJf", archive, "-C"]).arg(&dir).status();
        assert!(tar.is_ok_and(|s| s.success()), "tar could not unpack {archive}");
        dir
    })
    .clone()
}
