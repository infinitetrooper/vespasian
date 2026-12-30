"""Builds the add-on of V3's inputs builder.

    python -m vespasian.rsinputs.build

cargo build --release --locked --offline on the inputs/ workspace, as vespasian.rsenc.build does for the encoder: CARGO_HOME
when set, else .cache/cargo. Places the add-on at inputs/target/release/vespasian_inputs.node (a new file, so a process that
has the old one loaded is not disturbed) and has engine/src/inputs load it, which checks its build hash.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys

from vespasian.rsenc.build import ROOT

ADDON = ROOT / "inputs/target/release/vespasian_inputs.node"


def build() -> None:
    env = {**os.environ, "CARGO_HOME": os.environ.get("CARGO_HOME") or str(ROOT / ".cache/cargo"),
           "CARGO_TARGET_DIR": str(ROOT / "inputs/target")}
    subprocess.run(["cargo", "build", "--release", "--locked", "--offline", "-p", "vespasian_inputs_node"], cwd=ROOT / "inputs",
                   env=env, check=True)
    library = "libvespasian_inputs_node" + (".dylib" if sys.platform == "darwin" else ".so")
    new = ADDON.with_name(ADDON.name + ".tmp")
    shutil.copy2(ADDON.with_name(library), new)
    os.replace(new, ADDON)
    pack = "data/packs/md-v2"
    subprocess.run(["node", "-e", f"require('./engine/src/inputs').load({{buckets: '{pack}/buckets.json.gz', sets: '{pack}/sets.json.gz'}})"],
                   cwd=ROOT, check=True)
    print(f"built {ADDON}")


if __name__ == "__main__":
    build()
