"""The Rust encoder's one build command (decisions.md, "Phase 4 encoder in Rust, inside the game workers";
docs/verification/phase-4.md, "Rust encoder").

    python -m vespasian.rsenc.build [--json] [-j N]

Runs `cargo build --release --locked --offline -p vespasian_encoder_node` on the encoder/ workspace with the Homebrew
cargo on the PATH (nothing is installed), CARGO_HOME = $CARGO_HOME when set (a worktree shares the main checkout's
.cache/cargo), else .cache/cargo; the target folder is $VESPASIAN_ENCODER_TARGET_DIR when set, else encoder/target
(never calc/target: the calculator's build and build hash are untouched). Then places the add-on at
encoder/target/release/vespasian_encoder.node (a new file, so a process that has the old one loaded is not disturbed)
and checks its embedded build hash against the source tree's (engine/src/encoder4/buildhash.js).

build(root=ROOT, jobs=None) -> {"addon", "build_hash", "embedded_hash", "seconds", "command", "rustc", "cargo", ...}
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ADDON = "encoder/target/release/vespasian_encoder.node"
DYLIB = {"darwin": "libvespasian_encoder_node.dylib", "linux": "libvespasian_encoder_node.so"}


class BuildError(RuntimeError):
    pass


def env_for(root: Path) -> dict:
    env = dict(os.environ)
    env["CARGO_HOME"] = os.environ.get("CARGO_HOME") or str(root / ".cache" / "cargo")
    env["CARGO_TARGET_DIR"] = os.environ.get("VESPASIAN_ENCODER_TARGET_DIR") or str(root / "encoder" / "target")
    return env


def _node(code: str, *args) -> str:
    p = subprocess.run(["node", "-e", code, *map(str, args)], capture_output=True, text=True, cwd=ROOT)
    if p.returncode != 0:
        raise BuildError(p.stderr.strip())
    return p.stdout.strip()


def source_hash(root: Path) -> str:
    return _node("process.stdout.write(require(process.argv[1]).buildHash(process.argv[2]))",
                 root / "engine" / "src" / "encoder4" / "buildhash.js", root)


def build(root=ROOT, jobs: int | None = None) -> dict:
    from vespasian.calc.hygiene import rust_versions

    root = Path(root)
    versions = rust_versions()
    env = env_for(root)
    cmd = ["cargo", "build", "--release", "--locked", "--offline", "-p", "vespasian_encoder_node"]
    if jobs:
        cmd += ["-j", str(int(jobs))]
    t0 = time.monotonic()
    p = subprocess.run(cmd, cwd=root / "encoder", env=env)
    if p.returncode != 0:
        raise BuildError(f"{' '.join(cmd)} failed with exit code {p.returncode}")
    built = Path(env["CARGO_TARGET_DIR"]) / "release" / DYLIB.get(sys.platform, "libvespasian_encoder_node.so")
    if not built.exists():
        raise BuildError(f"cargo finished but {built} does not exist")
    dest = root / ADDON
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".tmp")
    shutil.copy2(built, tmp)
    os.replace(tmp, dest)
    want = source_hash(root)
    try:
        embedded = _node("process.stdout.write(require(process.argv[1]).buildHash())", dest)
    except BuildError as e:
        raise BuildError(f"the built add-on {dest} could not be loaded: {e}") from None
    if embedded != want:
        raise BuildError(f"the add-on's embedded build hash {embedded} is not the source tree's {want}")
    return {"addon": str(dest), "build_hash": want, "embedded_hash": embedded, "seconds": round(time.monotonic() - t0, 1),
            "command": " ".join(cmd), "cargo_home": env["CARGO_HOME"], "target_dir": env["CARGO_TARGET_DIR"],
            **versions}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m vespasian.rsenc.build", description=__doc__.split("\n\n")[0])
    ap.add_argument("--json", action="store_true", help="print the result as JSON")
    ap.add_argument("-j", "--jobs", type=int, default=None, help="cargo jobs (default: cargo's)")
    a = ap.parse_args(argv)
    try:
        res = build(jobs=a.jobs)
    except BuildError as e:
        print(f"build failed: {e}", file=sys.stderr)
        return 1
    if a.json:
        print(json.dumps(res, indent=1))
    else:
        print(f"built {res['addon']} (build {res['build_hash'][:16]}..., {res['rustc']}, {res['seconds']} s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
