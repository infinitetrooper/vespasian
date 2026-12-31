"""Builds the library of V3's games, and the Node add-on of look-ahead's simulated turns.

    python -m vespasian.rsbattles.build

cargo build --release --locked --offline on the battles/ workspace, as vespasian.rsinputs.build does for the inputs builder. Places the
library at battles/target/release/vespasian_battles.so and the add-on beside it as vespasian_battles.node (new files, so a process that
has the old ones loaded is not disturbed) and loads both, which checks their build hash.

build_hash(root) -> 64 hex characters: battles/c/build.rs and battles/node/build.rs embed the same (inputs/node/hash.rs says what is hashed)
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

from vespasian.rsenc.build import ROOT

LIBRARY = ROOT / "battles/target/release/vespasian_battles.so"
TOPS = ("battles", "calc", "encoder", "inputs", "sim")
ADDON = LIBRARY.with_suffix(".node")
SKIP = {"target", "tests", "fixtures", ".cargo", "check", "tools"}


def build_hash(root=ROOT) -> str:
    files = []
    for top in TOPS:
        for folder, folders, names in os.walk(Path(root) / top):
            folders[:] = [f for f in folders if f not in SKIP]
            data = os.path.basename(folder) == "data"
            files += [os.path.relpath(os.path.join(folder, n), root).replace(os.sep, "/") for n in names
                      if n.endswith(".rs") or (data and n.endswith(".json")) or n in ("Cargo.toml", "Cargo.lock")]
    h = hashlib.sha256()
    for rel in sorted(files):
        h.update(f"{rel}\0{hashlib.sha256((Path(root) / rel).read_bytes()).hexdigest()}\n".encode())
    return h.hexdigest()


def build() -> None:
    from vespasian.rsbattles.pool import library

    env = {**os.environ, "CARGO_HOME": os.environ.get("CARGO_HOME") or str(ROOT / ".cache/cargo"),
           "CARGO_TARGET_DIR": str(ROOT / "battles/target")}
    subprocess.run(["cargo", "build", "--release", "--locked", "--offline", "-p", "vespasian_battles_c",
                    "-p", "vespasian_battles_node"], cwd=ROOT / "battles",
                   env=env, check=True)
    suffix = ".dylib" if sys.platform == "darwin" else ".so"
    for crate, placed in (("c", LIBRARY), ("node", ADDON)):
        new = placed.with_name(placed.name + ".tmp")
        shutil.copy2(placed.with_name(f"libvespasian_battles_{crate}{suffix}"), new)
        os.replace(new, placed)
    library()
    pack = "data/packs/md-v2"
    subprocess.run(["node", "-e", f"require('./engine/src/lookahead/rust').load({{buckets: '{pack}/buckets.json.gz', "
                                  f"sets: '{pack}/sets.json.gz'}})"], cwd=ROOT, check=True)
    print(f"built {LIBRARY} and {ADDON.name}")


if __name__ == "__main__":
    build()
