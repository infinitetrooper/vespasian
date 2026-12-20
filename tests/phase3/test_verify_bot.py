"""`verify phase-3-bot` (check 3.8, U14): the bot switched to the verified calculator and frozen as yardstick v1.
Fast: the Node harness is replaced by a stand-in; only the judging and the row written are tested.

    judge_bot(rows, processes, threshold) -> (ok, measured, counts)
        rows: the harness's per-game rows (engine/src/harness/calc_bot.js), any order; the first `decisions` counted
        decisions in game order are judged: every one must agree with the rule (match 1.0), no v1 process may have
        loaded Smogon's calculator (0 calls), the version must be v1. The Phase 1 build's disagreement share over the
        same decisions is reported, information only.
    bot(out_dir) -> ({"3.8": row}, exit code): refusals as before; seed derived from the run seed by name
        ("3.8:games"), refused if used; the 3.8 row written into out_dir/verify.json (formal, build hash, seeds).
"""
from __future__ import annotations

import json

import pytest

from vespasian.calc import manifest as manifestlib
from vespasian.calc import seeds as seedlib
from vespasian.verify import phase3

T = phase3.T["3.8"]
H = "e" * 64


def _row(i, marks, p1=None, **kw):
    return {"i": i, "marks": marks, "phase1Marks": p1 if p1 is not None else "=" * len(marks), "judgedTies": 0,
            "illusionDecisions": 0, "disagreements": [], "phase1Examples": [], "turns": 5, "winner": "p1", **kw}


def _proc(**kw):
    return {"version": "v1", "calcMode": "verify", "buildHash": H, "plant": None,
            "v1": {"seconds": 1.0, "decisions": 0, "smogonLoaded": False, "referenceLoaded": False,
                   "stats": {"calcs": 10, "notComputed": 1, "megaNotComputed": 0}},
            "phase1": {"seconds": 1.0, "replayMismatches": 0}, **kw}


def test_3_8_is_built():
    assert "3.8" not in phase3.NOT_BUILT


def test_judge_takes_the_first_decisions_in_game_order():
    # game 1 (listed first) holds a disagreement, but it lies after the first 6 decisions in game order
    rows = [_row(1, "AAD", "=x="), _row(0, "AAAA", "x===")]
    ok, m, c = phase3.judge_bot(rows, [_proc()], {**T, "decisions": 6})
    assert ok is True
    assert c["decisions"] == 6 and c["agree"] == 6 and m["games_used"] == 2
    assert m["phase1"]["decisions"] == 6 and m["phase1"]["differ"] == 2
    assert m["phase1"]["share"] == pytest.approx(2 / 6)
    assert m["phase1"]["information_only"] is True


def test_judge_fails_on_one_disagreement_too_few_decisions_or_smogon():
    rows = [_row(0, "AAAD"), _row(1, "AAAA")]
    ok, m, c = phase3.judge_bot(rows, [_proc()], {**T, "decisions": 8})
    assert ok is False and c["agree"] == 7 and m["match_fraction"] == pytest.approx(7 / 8)
    ok, m, _ = phase3.judge_bot([_row(0, "AAA")], [_proc()], {**T, "decisions": 8})
    assert ok is False and m["decisions"] == 3
    ok, m, _ = phase3.judge_bot([_row(0, "AAAA")], [_proc(v1={**_proc()["v1"], "smogonLoaded": True})],
                                {**T, "decisions": 4})
    assert ok is False and m["smogon_calls"] is None
    ok, m, _ = phase3.judge_bot([_row(0, "AAAA")], [_proc(version="v0")], {**T, "decisions": 4})
    assert ok is False
    # the Phase 1 figure never decides the result
    ok, m, _ = phase3.judge_bot([_row(0, "AAAA", "xxxx")], [_proc()], {**T, "decisions": 4})
    assert ok is True and m["phase1"]["share"] == 1.0


def _passing_verify(tmp_path):
    rows = {c: {"status": "pass", "formal": True, "build_hash": H, "run_seed": 77} for c in manifestlib.REQUIRED_CHECKS}
    rows["3.8"] = phase3._blank("3.8")
    v = {"phase": 3, "formal": True, "full_call": False, "run_seed": 77, "checks": rows}
    (tmp_path / "verify.json").write_text(json.dumps(v))
    return v


def _stub(monkeypatch, tmp_path, seen):
    monkeypatch.setattr(phase3, "build_state", lambda: {"source_hash": H, "addon_hash": H})
    monkeypatch.setattr(phase3, "used_seeds", lambda: set())
    monkeypatch.setattr(phase3, "ATTEMPTS", tmp_path / "attempts.json")
    monkeypatch.setattr(phase3, "run_bot_tests", lambda: {"ok": True, "listed": [{"name": "3.8 x"}], "pass": 1, "fail": 0})

    def games(seed, start, stop, processes, plant=None, phase1=True, out=None):
        seen.append((seed, start, stop, processes, plant))
        if plant:
            return [_row(i, "D") for i in range(start, stop)], [_proc(plant=plant)]
        return [_row(i, "A" * 10) for i in range(start, stop)], [_proc()]

    monkeypatch.setattr(phase3, "run_bot_games", games)


def test_bot_writes_the_formal_3_8_row(tmp_path, monkeypatch):
    _passing_verify(tmp_path)
    seen = []
    _stub(monkeypatch, tmp_path, seen)
    res, code = phase3.bot(tmp_path)
    row = json.loads((tmp_path / "verify.json").read_text())["checks"]["3.8"]
    assert code == 0 and res["3.8"]["status"] == "pass" == row["status"]
    assert row["formal"] is True and row["build_hash"] == H and row["run_seed"] == 77
    assert not row.get("not_built")
    seed = seedlib.derive(77, "3.8:games")
    assert row["seeds"]["3.8:games"] == seed and row["seeds"]["run_seed"] == 77
    assert seen[0][0] == seed and seen[0][3] <= 8
    assert row["counts"]["decisions"] == T["decisions"] and row["counts"]["agree"] == T["decisions"]
    assert row["measured"]["phase1"]["information_only"] is True
    assert row["measured"]["smogon_calls"] == 0 and row["measured"]["version"] == "v1"
    assert row["measured"]["bot_tests"]["ok"] is True
    assert row["measured"]["planted_control"]["disagreements"] > 0      # the comparison can fail (information)
    att = json.loads((tmp_path / "attempts.json").read_text())
    assert att["checks"]["3.8"][0]["status"] == "pass"


def test_bot_fails_when_the_bot_tests_fail(tmp_path, monkeypatch):
    _passing_verify(tmp_path)
    _stub(monkeypatch, tmp_path, [])
    monkeypatch.setattr(phase3, "run_bot_tests", lambda: {"ok": False, "listed": [], "pass": 0, "fail": 1})
    res, code = phase3.bot(tmp_path)
    assert code == 1 and res["3.8"]["status"] == "fail"


def test_bot_refuses_a_used_seed(tmp_path, monkeypatch):
    _passing_verify(tmp_path)
    _stub(monkeypatch, tmp_path, [])
    monkeypatch.setattr(phase3, "used_seeds", lambda: {seedlib.derive(77, "3.8:games")})
    with pytest.raises(phase3.Refused, match="seed"):
        phase3.bot(tmp_path)
