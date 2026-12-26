"""`python -m vespasian.verify fast --list`: the fast suite is pytest and node --test engine/test. Phases 3 and 4 have their
own tests (tests/phase3/test_verify_cli.py, tests/phase4/test_verify_cli4.py)."""
from __future__ import annotations

import os
import subprocess
import sys


def _run(root, *args):
    env = dict(os.environ)
    return subprocess.run([sys.executable, "-m", "vespasian.verify", *args], cwd=root, capture_output=True,
                          text=True, env=env, timeout=600)


def test_fast_suite_lists_all_earlier_phases(root):
    r = _run(root, "fast", "--list")
    assert r.returncode == 0, r.stderr
    out = r.stdout
    assert "pytest" in out and "node --test engine/test" in out
