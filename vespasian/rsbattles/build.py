"""Builds the library of V3's games.

    python -m vespasian.rsbattles.build

cargo build --release --locked --offline on the battles/ workspace, as vespasian.rsinputs.build does for the inputs builder. Places the
library at battles/target/release/vespasian_battles.so (a new file, so a process that has the old one loaded is not disturbed) and
loads it, which checks its build hash.

build_hash(root) -> 64 hex characters: battles/c/build.rs embeds the same (inputs/node/hash.rs says what is hashed)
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
    subprocess.run(["cargo", "build", "--release", "--locked", "--offline", "-p", "vespasian_battles_c"], cwd=ROOT / "battles",
                   env=env, check=True)
    new = LIBRARY.with_name(LIBRARY.name + ".tmp")
    shutil.copy2(LIBRARY.with_name("libvespasian_battles_c" + (".dylib" if sys.platform == "darwin" else ".so")), new)
    os.replace(new, LIBRARY)
    library()
    print(f"built {LIBRARY}")


if __name__ == "__main__":
    build()
