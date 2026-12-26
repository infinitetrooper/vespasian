"""The third focused basis (vespasian/calc/focused.py SHOWDOWN_BASIS): the calculator's build stays, Showdown moves from 24c80ee to
54ec6f0. What it shares with the earlier ones is tested in test_manifest_focused.py and test_speed_recheck.py; here: what is
its own.

  - it is one step, from one Showdown commit to another, on one build
  - showdown-games: two whole Showdown commits, enough games and teams, no difference, each part with its own seed
  - showdown-control: the planted change must be caught
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from vespasian.calc import focused
from vespasian.calc.seeds import derive
from vespasian.config import FROZEN
from vespasian.verify import phase3_focused as pf

ROOT = Path(__file__).resolve().parents[2]
B = focused.SHOWDOWN_BASIS
A = focused.APPROVED[B]


def test_it_is_one_showdown_step_on_the_approved_build():
    assert A["from_build"] == A["to_build"] == focused.APPROVED[focused.SPEED_BASIS]["to_build"]
    assert (A["from_showdown"][:7], A["to_showdown"]) == ("24c80ee", FROZEN["showdown_commit"])
    assert set(A["checks"]) == {"showdown-games", "showdown-control", "oldnew-games", "oldnew-diff", *focused.APPROVED[focused.BASIS]["checks"]}
    assert set(focused.JUDGES[B]) == set(A["checks"])
    assert all((ROOT / f).exists() for f in focused.reviewed_files(B))
    assert pf.BASES["showdown"] == (B, ROOT / "docs/verification/phase-3-showdown-2026-12-24")


def test_the_parts_ask_for_at_least_the_marks():
    parts = [a for _, a in pf.SAMES["showdown-games"].values()]
    n = lambda a, k: int(a[a.index(k) + 1])  # noqa: E731
    assert sum(n(a, "--games") for a in parts) >= focused.SAME_GAMES == 2000
    assert sum(n(a, "--teams") for a in parts) >= focused.SAME_TEAMS == 20_000
    assert {a[a.index("--source") + 1] for a in parts} == {"v1", "legal"} and not any("--plant" in a for a in parts)


def _ev(check: str) -> dict:
    plant, parts = check == "showdown-control", []
    for name, (_, args) in pf.SAMES[check].items():
        opt = {args[i][2:]: args[i + 1] for i in range(0, len(args), 2)}
        parts.append({"name": name, "seed": derive(9, name), "source": opt["source"], "games": int(opt["games"]), "plant": int(plant),
                      "passed": not plant, "where": {"game": 3} if plant else None, "oldShowdown": A["from_showdown"],
                      "newShowdown": A["to_showdown"], "totals": {"games": int(opt["games"]), "teams": int(opt.get("teams", 0))}})
    return {"check": check, "build": A["to_build"], "old_commit": A["old_commit"], "seed": 9, "parts": parts}


def _judge(check: str, ev: dict):
    return focused.judge(B, check, json.dumps(ev).encode(), A["to_build"], ROOT, seed=9)


@pytest.mark.parametrize("check", ["showdown-games", "showdown-control"])
def test_good_evidence_passes(check):
    assert _judge(check, _ev(check)) is None


@pytest.mark.parametrize("change, why", [
    (lambda e: e["parts"][0].update(passed=False, where={"game": 1}), "a difference"),
    (lambda e: e["parts"][0]["totals"].update(games=499), "a difference"),
    (lambda e: e["parts"][0].update(plant=1), "plant"),
    (lambda e: e["parts"][0].update(newShowdown=A["from_showdown"]), "compared Showdown"),
    (lambda e: e["parts"][0].update(seed=1), "seed"),
    (lambda e: e["parts"].pop(), "games"),
    (lambda e: [p.update(source="v1") for p in e["parts"]], "games"),
    (lambda e: e["parts"][0]["totals"].update(teams=10), "teams"),
    (lambda e: e.update(old_commit="f" * 40), "old checkout"),
    (lambda e: e.update(build="f" * 64), "build"),
    (lambda e: e.update(parts=[]), "no parts"),
])
def test_each_fault_is_refused(change, why):
    ev = copy.deepcopy(_ev("showdown-games"))
    change(ev)
    assert why in (_judge("showdown-games", ev) or "")


def test_a_control_that_finds_nothing_is_refused():
    ev = _ev("showdown-control")
    ev["parts"][0].update(passed=True, where=None)
    assert "not caught" in _judge("showdown-control", ev)


def test_it_only_replaces_the_manifest_of_the_old_showdown():
    rec = {"format": focused.FORMAT, "basis": B, "build_hash": A["to_build"]}
    now = {"build_hash": A["from_build"], "showdown_commit": A["to_showdown"]}
    assert "covers one step" in focused.refusal(rec, A["to_build"], now, ROOT)
    assert "covers one step" not in focused.refusal(rec, A["to_build"], {**now, "showdown_commit": A["from_showdown"]}, ROOT)
