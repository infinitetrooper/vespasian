"""Rust is used as agreed (check 3.20; implementation-plan.md, Phase 3, "Rust on this Mac").

The project uses the Rust the user installed laptop-wide with Homebrew (rustc and cargo on the PATH), never
installs, upgrades, removes or replaces it, pins no toolchain, and keeps crates and build output inside the project.

    FORBIDDEN                   thresholds3's 3.20b list ("rustup", "brew install rust", ...)
    EXCLUDE                     files allowed to name the patterns: this scanner, the thresholds file and their tests
    forbidden_hits(root) -> list[(relative path, pattern)]
                                over the project's scripts and config (*.sh, *.py, *.js, *.rs, *.toml, *.json,
                                Makefile, .npmrc, .cargo/config*), skipping node_modules, .venv, .cache, runs,
                                tmp, calc/target and EXCLUDE (case-insensitive); any file named rust-toolchain or
                                rust-toolchain.toml anywhere in the project (outside the skipped folders) is a hit
                                by itself
    cargo_env(root) -> dict     {"CARGO_HOME": root/.cache/cargo, "CARGO_TARGET_DIR": root/calc/target}
    build_env(root) -> dict     the process environment with cargo_env applied (for running cargo)
    home_cargo_listing() -> list[str] | None   sorted listing of ~/.cargo, recursive (None if it does not exist);
                                reads only, never creates it
    rust_versions() -> {"rustc", "cargo", "rustc_path", "cargo_path"}   from the PATH (`--version` output)
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from vespasian.verify.thresholds3 import FORBIDDEN_RUST

FORBIDDEN = tuple(FORBIDDEN_RUST)
EXCLUDE = frozenset({
    "vespasian/calc/hygiene.py",
    "vespasian/verify/thresholds3.py",
    "tests/phase3/test_hygiene.py",
    "tests/phase3/test_thresholds.py",
    # a test's own output, kept as evidence: it quotes this check's finding in a cloud machine's build folder
    "docs/verification/phase-3-showdown-2026-12-24/calc-fast-tests-1.json",
    "get/md-v1.sh",         # for other people's computers: they get Rust into their own folder when there is none
    "get/md-v2.sh",
})
SKIP_DIRS = frozenset({"node_modules", ".venv", ".cache", "runs", ".git", ".pnpm-store", "__pycache__",
                       ".pytest_cache", ".ruff_cache", ".mypy_cache"})
SKIP_PATHS = frozenset({"tmp", *(f"{x}/target" for x in ("calc", "encoder", "inputs", "sim", "battles", "chooser"))})      # tests' files, and build output
SUFFIXES = frozenset({".sh", ".py", ".js", ".rs", ".toml", ".json"})
NAMES = frozenset({"Makefile", ".npmrc"})
TOOLCHAIN_FILES = frozenset({"rust-toolchain", "rust-toolchain.toml"})


def _scanned(rel: str, name: str) -> bool:
    if name in NAMES or Path(name).suffix in SUFFIXES:
        return True
    parts = rel.split("/")
    return len(parts) >= 2 and parts[-2] == ".cargo" and name.startswith("config")


def forbidden_hits(root) -> list[tuple[str, str]]:
    root = Path(root)
    hits: list[tuple[str, str]] = []
    for dirpath, dirnames, filenames in os.walk(root):
        reldir = Path(dirpath).relative_to(root).as_posix()
        reldir = "" if reldir == "." else reldir
        dirnames[:] = sorted(d for d in dirnames
                             if d not in SKIP_DIRS and (f"{reldir}/{d}" if reldir else d) not in SKIP_PATHS)
        for name in sorted(filenames):
            rel = f"{reldir}/{name}" if reldir else name
            if name in TOOLCHAIN_FILES:
                hits.append((rel, "rust-toolchain"))
                continue
            if rel in EXCLUDE or not _scanned(rel, name):
                continue
            try:
                text = (Path(dirpath) / name).read_text(errors="replace").lower()
            except OSError:
                continue
            for pattern in FORBIDDEN:
                if pattern.lower() in text:
                    hits.append((rel, pattern))
    return hits


def cargo_env(root) -> dict:
    root = Path(root)
    return {"CARGO_HOME": str(root / ".cache" / "cargo"), "CARGO_TARGET_DIR": str(root / "calc" / "target")}


def build_env(root) -> dict:
    env = dict(os.environ)
    env.update(cargo_env(root))
    return env


def home_cargo_listing() -> list[str] | None:
    home = Path.home() / ".cargo"
    if not home.exists():
        return None
    out = []
    for dirpath, dirnames, filenames in os.walk(home):
        dirnames.sort()
        for name in sorted(dirnames) + sorted(filenames):
            out.append((Path(dirpath) / name).relative_to(home).as_posix())
    return sorted(out)


def _version(tool: str) -> tuple[str, str]:
    path = shutil.which(tool)
    if path is None:
        raise RuntimeError(f"{tool} is not on the PATH (the project uses the Homebrew Rust the user installed)")
    out = subprocess.run([path, "--version"], capture_output=True, text=True, check=True).stdout.strip()
    return out, path


def rust_versions() -> dict:
    rustc, rustc_path = _version("rustc")
    cargo, cargo_path = _version("cargo")
    return {"rustc": rustc, "cargo": cargo, "rustc_path": rustc_path, "cargo_path": cargo_path}
