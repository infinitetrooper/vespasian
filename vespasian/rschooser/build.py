"""Builds the move chooser's library: python -m vespasian.rschooser.build

cargo build --release --locked --offline on chooser/, which needs no crates. Places the library at vespasian_chooser.so (a new
file, so a process that has the old one loaded is not disturbed) and loads it.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys

from vespasian.rschooser.chooser import LIBRARY, ROOT, library


def build() -> None:
    subprocess.run(["cargo", "build", "--release", "--locked", "--offline"], cwd=ROOT / "chooser", check=True,
                   env={**os.environ, "CARGO_TARGET_DIR": str(ROOT / "chooser/target")})
    new = LIBRARY.with_name(LIBRARY.name + ".tmp")
    shutil.copy2(LIBRARY.with_name("libvespasian_chooser" + (".dylib" if sys.platform == "darwin" else ".so")), new)
    os.replace(new, LIBRARY)
    library()
    print(f"built {LIBRARY}")


if __name__ == "__main__":
    build()
