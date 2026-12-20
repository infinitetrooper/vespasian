"""Checks 8.4a / 8.4c leave out the accepted Illusion residue, and 8.2b's development count (written before the code).

User decision 2026-12-20 (docs/decisions.md "The leak fix: leftover Illusion cases accepted ..."): the positions where
Showdown's battle object no longer holds what the player was shown of an opponent's Illusion user are accepted and left
out of 8.4c's (and 8.4a's) count. bot_inputs.js recognises them (engine/test/bot_inputs_residue.test.js) and reports
`residue` and `residueByEvent`; the check judges positions - residue, all of which must be identical, and reports how
many were left out. Any other difference still fails.
"""
from __future__ import annotations

from pathlib import Path

from vespasian.verify import phase8


def _p8(tmp_path: Path, formal: bool = False) -> phase8.Phase8:
    return phase8.Phase8(tmp_path, 12345, formal=formal)


def _engine_report(positions, identical, residue, other=0):
    return {"check": "8.4c", "games": 3, "positions": positions, "identical": identical, "residue": residue,
            "residueByEvent": {"left-disguised": residue, "shown-then-disguised": 0, "imitates-partner": 0},
            "residueExamples": [], "byCause": {"illusion": 0, "unshown-queued-move": 0, "both": 0, "other": other},
            "illusionPositions": 5, "narrowingErrors": 0, "ordersUnknown": 0, "differences": [], "otherDifferences": []}


def test_8_4c_leaves_the_residue_out_and_reports_it(tmp_path, monkeypatch):
    p = _p8(tmp_path)
    n = p.n["engine_positions"]
    gen, ill = n - n // 4, n // 4
    reps = iter([[_engine_report(gen, gen, 0)], [_engine_report(ill + 4, ill, 4)]])
    monkeypatch.setattr(phase8, "_node", lambda args, timeout=3600: next(reps))
    r = p.c_8_4c()
    assert r["ok"], r
    assert r["measured"]["left_out_residue"] == 4
    assert r["measured"]["left_out_by_event"]["left-disguised"] == 4
    assert r["measured"]["judged"] == n


def test_8_4c_any_other_difference_still_fails(tmp_path, monkeypatch):
    p = _p8(tmp_path)
    n = p.n["engine_positions"]
    gen, ill = n - n // 4, n // 4
    reps = iter([[_engine_report(gen, gen - 1, 0, other=1)], [_engine_report(ill + 4, ill, 4)]])
    monkeypatch.setattr(phase8, "_node", lambda args, timeout=3600: next(reps))
    assert not p.c_8_4c()["ok"]


def test_8_4c_judged_positions_must_reach_the_count(tmp_path, monkeypatch):
    p = _p8(tmp_path)
    n = p.n["engine_positions"]
    gen, ill = n - n // 4, n // 4
    reps = iter([[_engine_report(gen, gen, 0)], [_engine_report(ill, ill - 4, 4)]])  # only ill - 4 judged
    monkeypatch.setattr(phase8, "_node", lambda args, timeout=3600: next(reps))
    assert not p.c_8_4c()["ok"]


def _server_games(monkeypatch, p, reports):
    games = [{"room": f"room{i}", "ended": "win"} for i in range(len(reports))]
    monkeypatch.setattr(p, "main_games", lambda: {"games": games, "games_dir": str(p.out), "saved": {},
                                                  "server_logs": {g["room"]: "log.json" for g in games}})
    it = iter([[x] for x in reports])
    monkeypatch.setattr(phase8, "_node", lambda args, timeout=3600: next(it))


def _server_report(positions, identical, residue, other=0):
    return {"check": "8.4a", "rules": "open", "positions": positions, "identical": identical, "residue": residue,
            "residueByEvent": {"left-disguised": 0, "shown-then-disguised": 0, "imitates-partner": residue},
            "byCause": {"illusion": 0, "unshown-queued-move": 0, "both": 0, "other": other}, "replayErrors": 0,
            "recordsLeft": 0, "differences": []}


def test_8_4a_leaves_the_residue_out_and_reports_it(tmp_path, monkeypatch):
    p = _p8(tmp_path)
    _server_games(monkeypatch, p, [_server_report(30, 30, 0), _server_report(25, 22, 3)])
    r = p.c_8_4a()
    assert r["ok"], r
    assert r["measured"]["left_out_residue"] == 3
    assert r["measured"]["left_out_by_event"]["imitates-partner"] == 3
    assert r["measured"]["judged"] == 52


def test_8_4a_any_other_difference_still_fails(tmp_path, monkeypatch):
    p = _p8(tmp_path)
    _server_games(monkeypatch, p, [_server_report(30, 29, 0, other=1), _server_report(25, 22, 3)])
    assert not p.c_8_4a()["ok"]


def test_8_2b_development_game_count_is_about_12_and_formal_unchanged():
    # decisions.md "Hunt 2026-12-20 follow-ups ... 8.2b's development count raised after the leak fix"
    assert phase8.DEV["games"] == 12
    assert phase8.FORMAL["games"] == phase8.T["8.2a"]["games"] == 20
