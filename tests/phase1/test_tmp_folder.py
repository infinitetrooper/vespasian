"""Tests write their temporary files in the repo's git-ignored tmp/ folder and leave nothing there (decisions.md,
31 December 2026)."""
from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TMP = ROOT / "tmp"
HELPER = ROOT / "engine" / "test" / "helpers" / "tmp.js"


def test_pytest_and_what_it_starts_use_the_repos_tmp(tmp_path):
    assert tmp_path.resolve().is_relative_to(TMP)
    assert Path(tempfile.gettempdir()).is_relative_to(TMP)
    assert Path(os.environ["TMPDIR"]).is_relative_to(TMP)


def test_every_node_test_that_asks_for_a_temporary_folder_uses_the_helper():
    files = [p for d in ("engine/test", "showdown-live/tests", "tests/teambuilder/node") for p in (ROOT / d).rglob("*.js")]
    using = [p for p in files if "tmpdir()" in p.read_text() and p != HELPER]
    assert using
    assert [str(p) for p in using if "helpers/tmp')" not in p.read_text()] == []


def test_the_node_helpers_folder_goes_when_the_process_ends():
    code = (f"const {{dir}} = require({str(HELPER)!r}); const os = require('os');"
            "require('fs').writeFileSync(dir + '/x', ''); console.log(os.tmpdir());"
            "process.on('exit', () => {require('fs').mkdirSync(dir, {recursive: true}); require('fs').writeFileSync(dir + '/late', '');});"
            "if (process.argv[1] === 'fail') throw new Error('a failing test');")
    for arg, ok in (("", True), ("fail", False)):
        r = subprocess.run(["node", "-e", code, arg], capture_output=True, text=True)
        assert (r.returncode == 0) is ok
        made = Path(r.stdout.strip())
        assert made.parent == TMP and not made.exists()
