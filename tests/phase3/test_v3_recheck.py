"""The fourth focused basis (vespasian/calc/focused.py V3_BASIS): V3's calculator in place of 609b198a.... Its checks, marks and
judges are SPEED_BASIS's, tested in test_speed_recheck.py; here: what is its own.
"""
from __future__ import annotations

import json
from pathlib import Path

from vespasian.calc import focused
from vespasian.verify import phase3_focused as pf

ROOT = Path(__file__).resolve().parents[2]
B = focused.V3_BASIS
A, SPEED = focused.APPROVED[B], focused.APPROVED[focused.SPEED_BASIS]


def test_it_is_one_step_from_the_approved_build_with_the_same_checks():
    assert A["from_build"] == SPEED["to_build"] != A["to_build"]
    assert set(A["checks"]) == set(SPEED["checks"]) == set(focused.JUDGES[B])
    assert focused.reviewed_files(B) == focused.reviewed_files(focused.SPEED_BASIS)
    assert pf.BASES["v3"] == (B, ROOT / "docs/verification/phase-3-v3-calculator-2026-12-30")
    # the name says it waits for as long as it does
    assert ("waiting" in B) == (A["reviewed_commit"] is None)


def test_only_the_two_named_machine_tests_are_left_out():
    assert A["left_out"] == focused.APPROVED[focused.SHOWDOWN_BASIS]["left_out"]
    suites = [{"name": n, "returncode": 0, "pass": 5, "fail": 0, "skipped": 0, "skipped_names": []} for n in focused.FAST_SUITES]
    ev = {"check": "calc-fast-tests", "build": A["to_build"], "build_after": A["to_build"], "suites": suites}
    judge = lambda e: focused.judge(B, "calc-fast-tests", json.dumps(e).encode(), A["to_build"], ROOT)  # noqa: E731
    assert judge({**ev, "left_out": list(A["left_out"])}) is None
    assert "left out" in judge(ev)
