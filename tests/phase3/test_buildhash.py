"""Check 3.21 (written before the code): the build hash is the calculator's source checksum plus Cargo.lock.

vespasian/calc/buildhash.py:
    hashed_files(root) -> list[Path]   every file the build hash covers, sorted: under calc/ the Cargo.toml
                                       files, Cargo.lock, build.rs, every .rs under core/src and node/src, and
                                       the generated inputs compiled in (calc/data/dex.json, calc/data/layout.json,
                                       calc/data/handler-status.json); never calc/target/, calc/scenarios/,
                                       calc/fixtures/, calc/core/tests/ or calc/manifest.json
    build_hash(root) -> str            64 hex characters: sha256 over (relative path, sha256 of contents)
The Node side (engine/src/calc/buildhash.js) computes the same value, and the addon embeds it at build time.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def make_tree(tmp: Path) -> Path:
    files = {
        "calc/Cargo.toml": "[workspace]\nmembers = [\"core\", \"node\"]\n",
        "calc/Cargo.lock": "version = 4\n",
        "calc/core/Cargo.toml": "[package]\nname = \"vespasian_calc\"\n",
        "calc/core/src/lib.rs": "pub fn f() -> i32 { 1 }\n",
        "calc/core/src/damage.rs": "// damage\n",
        "calc/node/Cargo.toml": "[package]\nname = \"vespasian_calc_node\"\n",
        "calc/node/build.rs": "fn main() {}\n",
        "calc/node/src/lib.rs": "// binding\n",
        "calc/data/dex.json": "{}\n",
        "calc/data/layout.json": "{}\n",
        "calc/data/handler-status.json": "{}\n",
        "calc/scenarios/weather/a.json": "{}\n",
        "calc/fixtures/arith.json": "{}\n",
        "calc/core/tests/scenarios.rs": "// test\n",
        "calc/target/release/x.node": "binary\n",
        "calc/manifest.json": "{}\n",
    }
    for rel, text in files.items():
        p = tmp / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return tmp


def test_hashed_files_cover_sources_and_lock_and_skip_the_rest(tmp_path):
    from vespasian.calc.buildhash import hashed_files

    root = make_tree(tmp_path)
    rel = {p.relative_to(root).as_posix() for p in hashed_files(root)}
    for must in ("calc/Cargo.toml", "calc/Cargo.lock", "calc/core/Cargo.toml", "calc/core/src/lib.rs",
                 "calc/core/src/damage.rs", "calc/node/build.rs", "calc/node/src/lib.rs", "calc/data/dex.json",
                 "calc/data/layout.json", "calc/data/handler-status.json"):
        assert must in rel, must
    for never in ("calc/target/release/x.node", "calc/scenarios/weather/a.json", "calc/fixtures/arith.json",
                  "calc/core/tests/scenarios.rs", "calc/manifest.json"):
        assert never not in rel, never


def test_hash_changes_with_code_and_lock_but_not_with_build_output(tmp_path):
    from vespasian.calc.buildhash import build_hash

    root = make_tree(tmp_path)
    h0 = build_hash(root)
    assert len(h0) == 64 and all(c in "0123456789abcdef" for c in h0)
    assert build_hash(root) == h0
    (root / "calc/target/release/x.node").write_text("rebuilt\n")
    (root / "calc/scenarios/weather/a.json").write_text("{\"x\": 1}\n")
    assert build_hash(root) == h0
    (root / "calc/core/src/damage.rs").write_text("// damage, changed\n")
    h1 = build_hash(root)
    assert h1 != h0
    (root / "calc/Cargo.lock").write_text("version = 4\n# changed\n")
    assert build_hash(root) != h1


def test_node_computes_the_same_hash(tmp_path):
    from vespasian.calc.buildhash import build_hash

    root = make_tree(tmp_path)
    node = shutil.which("node")
    code = ("process.stdout.write(require(process.argv[1]).buildHash(process.argv[2]))")
    out = subprocess.run([node, "-e", code, str(ROOT / "engine/src/calc/buildhash.js"), str(root)],
                         capture_output=True, text=True, check=True).stdout
    assert out == build_hash(root)


def test_the_real_tree_has_a_hash():
    from vespasian.calc.buildhash import build_hash, hashed_files

    files = [p.relative_to(ROOT).as_posix() for p in hashed_files(ROOT)]
    assert "calc/Cargo.lock" in files
    assert len(build_hash(ROOT)) == 64
    json.dumps(files)
