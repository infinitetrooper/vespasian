"""The `verify phase-3` entry point (written before the code).

    python -m vespasian.verify phase-3 --list            every check id, in report order
    python -m vespasian.verify phase-3                   FORMAL: every check at its formal count, fresh seeds
                                                         -> runs/phase-3/verify.json (build hash per row)
    python -m vespasian.verify phase-3 --dev             development counts and seeds -> runs/phase-3/dev/
    python -m vespasian.verify phase-3 --only a,b        some checks (merged); unknown id -> exit 2
    python -m vespasian.verify phase-3 --write-manifest  writes calc/manifest.json only after a passing formal call
    python -m vespasian.verify phase-3 --exit-check      runs/phase-3/ gone and git status clean
    python -m vespasian.verify phase-3-bot               check 3.8, only after every other formal check passed
    python -m vespasian.verify fast                      the fast suite, now with the cargo suite
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def run(*args):
    return subprocess.run([sys.executable, "-m", "vespasian.verify", *args], cwd=ROOT, capture_output=True, text=True)


def report_ids():
    text = (ROOT / "docs" / "verification" / "phase-3.md").read_text()
    section = text.split("## Every check", 1)[1].split("\n## ", 1)[0]
    return re.findall(r"^\| (3\.\d+[a-z]?|reg|exit) \|", section, flags=re.M)


def test_list_gives_the_report_ids_in_order():
    r = run("phase-3", "--list")
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == report_ids()


def test_unknown_check_id_is_refused():
    r = run("phase-3", "--only", "3.99z")
    assert r.returncode == 2
    assert "unknown check id" in r.stderr


def test_options_exist():
    r = run("phase-3", "--help")
    assert r.returncode == 0
    for opt in ("--dev", "--only", "--list", "--out", "--seed", "--write-manifest", "--exit-check"):
        assert opt in r.stdout, opt
    r = run("phase-3-bot", "--help")
    assert r.returncode == 0


def test_fast_suite_includes_the_cargo_tests():
    from vespasian.verify import fast

    names = [s[0] for s in fast.SUITES]
    assert "cargo" in names
    cmd = dict((s[0], s[2]) for s in fast.SUITES)["cargo"]
    assert "test" in cmd and "--locked" in cmd
