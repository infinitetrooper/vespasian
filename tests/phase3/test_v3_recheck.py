"""The fourth and fifth focused bases (vespasian/calc/focused.py V3_BASIS, V3_LESS_BASIS): V3's calculator, then the same doing less work.
Their checks, marks and judges are SPEED_BASIS's, tested in test_speed_recheck.py; here: what is their own.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from vespasian.calc import focused
from vespasian.verify import phase3_focused as pf

ROOT = Path(__file__).resolve().parents[2]
SPEED = focused.APPROVED[focused.SPEED_BASIS]
STEPS = [("v3", focused.V3_BASIS, focused.SPEED_BASIS, "phase-3-v3-calculator-2026-12-30"),
         ("v3-less", focused.V3_LESS_BASIS, focused.V3_BASIS, "phase-3-v3-less-work-2026-12-31")]


@pytest.mark.parametrize("name,b,before,directory", STEPS)
def test_it_is_one_step_from_the_approved_build_with_the_same_checks(name, b, before, directory):
    a = focused.APPROVED[b]
    assert a["from_build"] == focused.APPROVED[before]["to_build"] != a["to_build"]
    assert set(a["checks"]) == set(SPEED["checks"]) == set(focused.JUDGES[b])
    assert focused.reviewed_files(b) == focused.reviewed_files(focused.SPEED_BASIS)
    assert pf.BASES[name] == (b, ROOT / "docs/verification" / directory)
    # the name says it waits for as long as it does
    assert ("waiting" in b) == (a["reviewed_commit"] is None)


@pytest.mark.parametrize("b", [s[1] for s in STEPS])
def test_only_the_two_named_machine_tests_are_left_out(b):
    a = focused.APPROVED[b]
    assert a["left_out"] == focused.APPROVED[focused.SHOWDOWN_BASIS]["left_out"]
    suites = [{"name": n, "returncode": 0, "pass": 5, "fail": 0, "skipped": 0, "skipped_names": []} for n in focused.FAST_SUITES]
    ev = {"check": "calc-fast-tests", "build": a["to_build"], "build_after": a["to_build"], "suites": suites}
    judge = lambda e: focused.judge(b, "calc-fast-tests", json.dumps(e).encode(), a["to_build"], ROOT)  # noqa: E731
    assert judge({**ev, "left_out": list(a["left_out"])}) is None
    assert "left out" in judge(ev)
