"""Check 1.8a scoring and 1.8c draw/cap-rate alert [C2].

Contract (vespasian/results.py):
    score(result) -> {"p1": float, "p2": float}; result = {"winner": "p1"|"p2"|None, "reason": "win"|"tie"|"turncap"}.
        A win is 1/0; a tie or a capped game is 0.5 each.
    DrawMonitor(alert_dir, threshold=0.01): .add(result); .check() -> bool (True when an alert was written).
        Alert when (ties + capped games) / games is strictly above the threshold: a file
        draw-rate-alert-*.json in alert_dir with {games, draws, rate, threshold, at}. Never raises and never
        stops the run, even if the alert cannot be written.
"""
from __future__ import annotations

import json

import pytest


def test_scores():
    from vespasian.results import score

    assert score({"winner": "p1", "reason": "win"}) == {"p1": 1.0, "p2": 0.0}
    assert score({"winner": "p2", "reason": "win"}) == {"p1": 0.0, "p2": 1.0}
    assert score({"winner": None, "reason": "tie"}) == {"p1": 0.5, "p2": 0.5}
    assert score({"winner": None, "reason": "turncap"}) == {"p1": 0.5, "p2": 0.5}


def test_score_rejects_inconsistent_results():
    from vespasian.results import score

    with pytest.raises(ValueError):
        score({"winner": "p1", "reason": "turncap"})
    with pytest.raises(ValueError):
        score({"winner": None, "reason": "win"})


def _feed(mon, games, draws):
    for i in range(games):
        mon.add({"winner": None, "reason": "turncap"} if i < draws else {"winner": "p1", "reason": "win"})


def test_alert_written_above_one_percent_and_nothing_stops(tmp_path):
    from vespasian.results import DrawMonitor

    mon = DrawMonitor(tmp_path)
    _feed(mon, 100, 2)
    assert mon.check() is True
    alerts = list(tmp_path.glob("draw-rate-alert-*.json"))
    assert len(alerts) == 1
    a = json.loads(alerts[0].read_text())
    assert a["games"] == 100 and a["draws"] == 2 and a["rate"] == 0.02 and a["threshold"] == 0.01
    _feed(mon, 10, 0)  # the run continues
    mon.check()


def test_no_alert_at_exactly_one_percent(tmp_path):
    from vespasian.results import DrawMonitor

    mon = DrawMonitor(tmp_path)
    _feed(mon, 100, 1)
    assert mon.check() is False
    assert not list(tmp_path.glob("draw-rate-alert-*.json"))


def test_unwritable_alert_dir_does_not_raise(tmp_path):
    from vespasian.results import DrawMonitor

    blocker = tmp_path / "file"
    blocker.write_text("x")
    mon = DrawMonitor(blocker / "sub")  # cannot be created
    _feed(mon, 10, 5)
    mon.check()  # must not raise
