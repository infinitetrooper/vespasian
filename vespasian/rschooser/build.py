"""Builds the move chooser's library: python -m vespasian.rschooser.build

cargo build --release --locked --offline on chooser/, which needs no crates. Places the library at vespasian_chooser.so (a new
file, so a process that has the old one loaded is not disturbed) and loads it, which checks its build hash.

build_hash(root) -> 64 hex characters over the sources; the library carries the one it was built with
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

from vespasian.rschooser.chooser import LIBRARY, ROOT, library


def build_hash(root=ROOT) -> str:
    top = Path(root) / "chooser"
    files = sorted([top / "Cargo.lock", top / "Cargo.toml", top / "build.rs", *(p for p in (top / "src").rglob("*") if p.suffix in (".rs", ".c"))])
    return hashlib.sha256("".join(f"{p.relative_to(top).as_posix()}\0{hashlib.sha256(p.read_bytes()).hexdigest()}\n" for p in files).encode()).hexdigest()


def build() -> None:
    subprocess.run(["cargo", "build", "--release", "--locked", "--offline"], cwd=ROOT / "chooser", check=True,
                   env={**os.environ, "CARGO_TARGET_DIR": str(ROOT / "chooser/target"), "VESPASIAN_CHOOSER_BUILD_HASH": build_hash()})
    new = LIBRARY.with_name(LIBRARY.name + ".tmp")
    shutil.copy2(LIBRARY.with_name("libvespasian_chooser" + (".dylib" if sys.platform == "darwin" else ".so")), new)
    os.replace(new, LIBRARY)
    library()
    print(f"built {LIBRARY}")


if __name__ == "__main__":
    build()
