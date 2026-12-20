"""The calculator's one build command (decisions.md, "Phase 3 Rust layout"; checks 3.20a, 3.20c, 3.21).

    python -m vespasian.calc.build [--planted] [--stage] [--json]

Runs `cargo build --release --locked` on the calc/ workspace with the Homebrew cargo on the PATH,
CARGO_HOME=.cache/cargo and CARGO_TARGET_DIR=calc/target (everything stays in the project; nothing is installed),
then places the addon at calc/target/release/vespasian_calc.node (with --planted: the planted-errors addon of
3.13b, built with the cargo feature `planted`, at calc/target/release/vespasian_calc_planted.node). The addon's
embedded build hash is checked against the source tree's (vespasian/calc/buildhash.py) before it is placed.
The generated inputs (calc/data/dex.json, layout.json, handler-status.json, handler-rows.json) must exist: run
`node engine/tools/calc_gen.js inputs` first after a change to the state reader or Showdown.

With --stage (place=False) the addon is left at a staging path next to its place (vespasian_calc.staged.node,
vespasian_calc_planted.staged.node), its embedded hash checked there, and not moved into place: the bug hunt's
landing tool (vespasian/verify/hunt_land.py) moves it into place in one rename once both builds have succeeded.

build(root=ROOT, planted=False, place=True) -> {"addon", "staged", "build_hash", "embedded_hash", "rustc", "cargo",
                                                "rustc_path", "cargo_path", "seconds", "command"}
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

from vespasian.calc.buildhash import build_hash, planted_hash
from vespasian.calc.hygiene import build_env, rust_versions

ROOT = Path(__file__).resolve().parents[2]
COMMAND = ["cargo", "build", "--release", "--locked"]
ADDON = "calc/target/release/vespasian_calc.node"
PLANTED_ADDON = "calc/target/release/vespasian_calc_planted.node"
DYLIB = {"darwin": "libvespasian_calc_node.dylib", "linux": "libvespasian_calc_node.so"}


class BuildError(RuntimeError):
    pass


def _embedded_hash(addon: Path) -> str:
    code = "process.stdout.write(require(process.argv[1]).buildHash())"
    p = subprocess.run(["node", "-e", code, str(addon)], capture_output=True, text=True)
    if p.returncode != 0:
        raise BuildError(f"the built addon {addon} could not be loaded: {p.stderr.strip()}")
    return p.stdout.strip()


def staged_path(dest: Path) -> Path:
    """The staging path of an addon: the same folder, `.staged.node` (Node loads a file as an addon by its .node
    ending)."""
    dest = Path(dest)
    return dest.with_name(dest.name[: -len(".node")] + ".staged.node")


def build(root=ROOT, planted: bool = False, place: bool = True) -> dict:
    root = Path(root)
    for rel in ("calc/data/dex.json", "calc/data/layout.json", "calc/data/handler-status.json",
                "calc/data/handler-rows.json"):
        if not (root / rel).exists():
            raise BuildError(f"{rel} is missing: run `node engine/tools/calc_gen.js inputs` first")
    versions = rust_versions()
    cmd = list(COMMAND) + (["-p", "vespasian_calc_node", "--features", "planted"] if planted else [])
    t0 = time.monotonic()
    p = subprocess.run(cmd, cwd=root / "calc", env=build_env(root))
    if p.returncode != 0:
        raise BuildError(f"{' '.join(cmd)} failed with exit code {p.returncode}")
    built = root / "calc" / "target" / "release" / DYLIB.get(sys.platform, "libvespasian_calc_node.so")
    if not built.exists():
        raise BuildError(f"cargo finished but {built} does not exist")
    dest = root / (PLANTED_ADDON if planted else ADDON)
    target = dest if place else staged_path(dest)
    tmp = target.with_name(target.name + ".tmp")
    shutil.copy2(built, tmp)
    # A new file (not an overwrite in place), so a process that has the old addon loaded is not disturbed.
    os.replace(tmp, target)
    source = build_hash(root)
    want = planted_hash(source) if planted else source
    embedded = _embedded_hash(target)
    if embedded != want:
        if not place:
            target.unlink(missing_ok=True)
        raise BuildError(f"the addon's embedded build hash {embedded} is not the source tree's {want}")
    return {"addon": str(dest), "staged": None if place else str(target), "build_hash": want,
            "embedded_hash": embedded, "planted": planted, "seconds": round(time.monotonic() - t0, 1),
            "command": " ".join(cmd), **versions}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m vespasian.calc.build", description=__doc__.split("\n\n")[0])
    ap.add_argument("--planted", action="store_true", help="build the planted-errors addon of check 3.13b")
    ap.add_argument("--stage", action="store_true", help="leave the addon at its staging path, not in place")
    ap.add_argument("--json", action="store_true", help="print the result as JSON")
    args = ap.parse_args(argv)
    try:
        res = build(planted=args.planted, place=not args.stage)
    except BuildError as e:
        print(f"build failed: {e}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(res, indent=1))
    else:
        print(f"built {res['staged'] or res['addon']} (build {res['build_hash'][:16]}..., {res['rustc']}, "
              f"{res['seconds']} s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
