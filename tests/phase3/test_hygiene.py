"""Checks 3.20a-d (written before the code): Rust is used as agreed.

vespasian/calc/hygiene.py:
    FORBIDDEN = thresholds3's 3.20b list ("rustup", "brew install rust", ...)
    EXCLUDE   = files allowed to name the patterns (the scanner itself, the thresholds file and their tests)
    forbidden_hits(root) -> list[(relative path, pattern)]   over the project's scripts and config (*.sh, *.py,
                 *.js, *.rs, *.toml, *.json, Makefile, .npmrc, .cargo/config*), skipping node_modules, .venv,
                 .cache, runs, calc/target and EXCLUDE; any file named rust-toolchain or rust-toolchain.toml
                 anywhere in the project is a hit by itself
    cargo_env(root) -> dict   {"CARGO_HOME": root/.cache/cargo, "CARGO_TARGET_DIR": root/calc/target}
    home_cargo_listing() -> list[str] | None   sorted listing of ~/.cargo (None if it doesn't exist)
    rust_versions() -> {"rustc": ..., "cargo": ..., "rustc_path": ..., "cargo_path": ...}   from the PATH
"""
from __future__ import annotations

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_the_project_has_no_forbidden_rust_commands_or_toolchain_files():
    from vespasian.calc.hygiene import forbidden_hits

    assert forbidden_hits(ROOT) == []


def test_the_scan_finds_planted_hits(tmp_path):
    from vespasian.calc.hygiene import forbidden_hits

    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "setup.sh").write_text("#!/bin/sh\nrustup default stable\n")
    (tmp_path / "tool.py").write_text("import os\nos.system('brew upgrade rust')\n")
    (tmp_path / "calc").mkdir()
    (tmp_path / "calc" / "rust-toolchain.toml").write_text("[toolchain]\nchannel = \"1.80\"\n")
    hits = forbidden_hits(tmp_path)
    paths = {h[0] for h in hits}
    assert "scripts/setup.sh" in paths
    assert "tool.py" in paths
    assert "calc/rust-toolchain.toml" in paths


def test_cargo_environment_stays_inside_the_project_and_build_output_is_ignored():
    from vespasian.calc.hygiene import cargo_env

    env = cargo_env(ROOT)
    assert Path(env["CARGO_HOME"]) == ROOT / ".cache" / "cargo"
    assert Path(env["CARGO_TARGET_DIR"]) == ROOT / "calc" / "target"
    r = subprocess.run(["git", "check-ignore", "-q", "calc/target/release/vespasian_calc.node"], cwd=ROOT)
    assert r.returncode == 0, "build output is git-ignored"
    r = subprocess.run(["git", "check-ignore", "-q", ".cache/cargo/registry/x"], cwd=ROOT)
    assert r.returncode == 0, "crates are git-ignored"


def test_rust_comes_from_homebrew_on_the_path_and_is_the_recorded_version():
    from vespasian.calc.hygiene import rust_versions
    from vespasian.verify.thresholds3 import THRESHOLDS

    v = rust_versions()
    assert v["rustc_path"].startswith("/opt/homebrew/")
    assert v["cargo_path"].startswith("/opt/homebrew/")
    assert v["rustc"] == THRESHOLDS["3.20d"]["rustc_version"]
    assert v["cargo"] == THRESHOLDS["3.20d"]["cargo_version"]


def test_home_cargo_listing_reads_without_creating():
    from vespasian.calc.hygiene import home_cargo_listing

    home = Path.home() / ".cargo"
    existed = home.exists()
    listing = home_cargo_listing()
    assert (listing is None) == (not existed)
    assert home.exists() == existed


def test_cargo_lock_is_committed():
    out = subprocess.run(["git", "ls-files", "calc/Cargo.lock"], cwd=ROOT, capture_output=True, text=True).stdout
    assert out.strip() == "calc/Cargo.lock"
