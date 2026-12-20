"""Added in U3: the one build command (3.20a, 3.21) and the port list on the real table (3.19d).

vespasian/calc/build.py: build(root, planted=False) runs `cargo build --release --locked` with the project's
CARGO_HOME and CARGO_TARGET_DIR and places calc/target/release/vespasian_calc.node, refusing to place an addon
whose embedded build hash is not the source tree's.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def test_the_build_command_is_the_agreed_one():
    from vespasian.calc.build import COMMAND
    from vespasian.verify.thresholds3 import THRESHOLDS

    assert " ".join(COMMAND) == THRESHOLDS["3.20a"]["command"]


def test_build_refuses_without_the_generated_inputs(tmp_path):
    from vespasian.calc.build import BuildError, build

    (tmp_path / "calc" / "data").mkdir(parents=True)
    with pytest.raises(BuildError, match="calc_gen.js inputs"):
        build(tmp_path)


def test_the_built_addon_is_the_source_tree_build():
    from vespasian.calc.buildhash import build_hash

    addon = ROOT / "calc" / "target" / "release" / "vespasian_calc.node"
    assert addon.exists(), "build it with python -m vespasian.calc.build"
    code = "process.stdout.write(require(process.argv[1]).buildHash())"
    out = subprocess.run([shutil.which("node"), "-e", code, str(addon)], capture_output=True, text=True,
                         check=True).stdout
    assert out == build_hash(ROOT)


def test_the_port_list_names_every_ported_rows_file_and_the_core_formula():
    from vespasian.calc.manifest import missing_sources

    table = json.loads((ROOT / "calc" / "data" / "handler-table.json").read_text())
    sources = json.loads((ROOT / "calc" / "data" / "sources.json").read_text())
    assert missing_sources(table["rows"], sources) == []
    assert "sim/battle-actions.ts" in sources["files"]
    assert "data/mods/champions/scripts.ts" in sources["files"]
