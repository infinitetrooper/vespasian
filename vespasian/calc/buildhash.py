"""The calculator's build hash (check 3.21; decisions.md, "Phase 3 Rust layout").

The same value is computed by engine/src/calc/buildhash.js and embedded in the addon by calc/node/build.rs:
sha256 over, for every hashed file in path order, "<relative path>\\0<sha256 hex of its contents>\\n".

hashed_files(root) -> list[Path]   every file the build hash covers, sorted: under calc/ every Cargo.toml,
                                   Cargo.lock and build.rs, every .rs under calc/core/src and calc/node/src, and the
                                   generated inputs compiled in (calc/data/dex.json, calc/data/layout.json,
                                   calc/data/handler-status.json, calc/data/handler-rows.json); never calc/target/, calc/scenarios/,
                                   calc/fixtures/, calc/core/tests/ or calc/manifest.json
build_hash(root) -> str            64 hex characters
planted_hash(h) -> str             the hash the planted addon (3.13b) embeds: sha256("planted:" + h)
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

SKIP_DIRS = {"calc/target", "calc/scenarios", "calc/fixtures", "calc/core/tests"}
DATA_FILES = {"calc/data/dex.json", "calc/data/layout.json", "calc/data/handler-status.json",
              "calc/data/handler-rows.json"}


def _keep(rel: str, name: str) -> bool:
    return (name in ("Cargo.toml", "Cargo.lock", "build.rs")
            or (rel.endswith(".rs") and (rel.startswith("calc/core/src/") or rel.startswith("calc/node/src/")))
            or rel in DATA_FILES)


def hashed_files(root) -> list[Path]:
    root = Path(root)
    calc = root / "calc"
    out: list[str] = []
    if not calc.is_dir():
        return []
    for dirpath, dirnames, filenames in os.walk(calc):
        reldir = Path(dirpath).relative_to(root).as_posix()
        dirnames[:] = sorted(d for d in dirnames if f"{reldir}/{d}" not in SKIP_DIRS)
        for name in filenames:
            rel = f"{reldir}/{name}"
            if _keep(rel, name):
                out.append(rel)
    return [root / rel for rel in sorted(out)]


def build_hash(root) -> str:
    root = Path(root)
    h = hashlib.sha256()
    for p in hashed_files(root):
        rel = p.relative_to(root).as_posix()
        h.update(f"{rel}\0{hashlib.sha256(p.read_bytes()).hexdigest()}\n".encode())
    return h.hexdigest()


def planted_hash(h: str) -> str:
    return hashlib.sha256(f"planted:{h}".encode()).hexdigest()
