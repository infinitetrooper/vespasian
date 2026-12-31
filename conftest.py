"""Tests write their temporary files in the repo's git-ignored tmp/ folder, never in the computer's own (decisions.md,
31 December 2026). pytest, the tests, and the processes they start get a new folder there as their temporary folder
(tempfile, tmp_path), and it is deleted with everything in it when pytest ends."""
from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

BASE = Path(__file__).resolve().parent / "tmp"
_state: dict = {}


def pytest_configure(config):
    BASE.mkdir(exist_ok=True)
    _state.update(env=os.environ.get("TMPDIR"), tempdir=tempfile.tempdir, dir=tempfile.mkdtemp(prefix="pytest-", dir=BASE))
    os.environ["TMPDIR"] = tempfile.tempdir = _state["dir"]


def pytest_unconfigure(config):
    if not _state:
        return
    shutil.rmtree(_state["dir"], ignore_errors=True)
    tempfile.tempdir = _state["tempdir"]
    if _state["env"] is None:
        os.environ.pop("TMPDIR", None)
    else:
        os.environ["TMPDIR"] = _state["env"]
    _state.clear()
