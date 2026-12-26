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
import subprocess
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
    return focused.judge(B, check, json.dumps(ev).encode(), A["to_build"], ROOT, seed=ev.get("seed"))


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


@pytest.mark.parametrize("same, why", [(False, "are the same build"), (True, None)])
def test_the_diff_part_takes_one_build_only_when_told(tmp_path, same, why):
    old = tmp_path / "vespasian_calc.node"
    old.write_bytes((ROOT / "calc/target/release/vespasian_calc.node").read_bytes())
    part = lambda: pf._one_part("damage-0", pf.SPEED, ["--part", "damage", "--n", "20", "--guesses", "5"], 3,  # noqa: E731
                                {"tree": tmp_path, "addon": old, "same_build": same})
    if why:
        with pytest.raises(RuntimeError, match=why):
            part()
        return
    r = part()
    assert r["showdown"]["n"] == 20 and r["showdown"]["mismatches"] == 0 and r["mismatches"] == 0 and r["oldBuild"] == r["newBuild"]


def test_the_old_checkout_must_be_the_named_commit_with_no_changes(tmp_path, monkeypatch):
    git = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-C", str(tmp_path), *a],  # noqa: E731
                                    check=True, capture_output=True, text=True).stdout.strip()
    with pytest.raises(pf.Refused, match="--old-tree"):
        pf.old_checkout(B, None)
    git("init", "-q")
    (tmp_path / "f").write_text("a")
    git("add", "f")
    git("commit", "-qm", "x")
    head = git("rev-parse", "HEAD")
    monkeypatch.setitem(focused.APPROVED, B, {**A, "old_commit": "f" * 40})
    with pytest.raises(pf.Refused, match=f"is at {head}, not at"):
        pf.old_checkout(B, tmp_path)
    monkeypatch.setitem(focused.APPROVED, B, {**A, "old_commit": head})
    (tmp_path / "f").write_text("b")
    with pytest.raises(pf.Refused, match="with changes"):
        pf.old_checkout(B, tmp_path)
    (tmp_path / "f").write_text("a")
    with pytest.raises(pf.Refused, match="has Showdown and calculator"):  # no engine in it
        pf.old_checkout(B, tmp_path)


def test_only_the_two_named_machine_tests_may_be_left_out():
    suite = lambda n: {"name": n, "returncode": 0, "pass": 5, "fail": 0, "skipped": 0, "skipped_names": []}  # noqa: E731
    ev = {"check": "calc-fast-tests", "build": A["to_build"], "build_after": A["to_build"], "suites": [suite(n) for n in focused.FAST_SUITES]}
    named = {**ev, "left_out": list(A["left_out"])}
    assert len(A["left_out"]) == 2 and all(t.startswith("tests/phase3/test_hygiene.py::") for t in A["left_out"])
    assert _judge("calc-fast-tests", named) is None
    assert "left out" in _judge("calc-fast-tests", ev)
    assert "left out" in _judge("calc-fast-tests", {**named, "left_out": [*A["left_out"], "tests/phase3/test_x.py::test_y"]})
    for other in (focused.BASIS, focused.SPEED_BASIS):  # the earlier two leave nothing out
        assert "left out" in focused.judge(other, "calc-fast-tests", json.dumps(named).encode(), A["to_build"], ROOT)
