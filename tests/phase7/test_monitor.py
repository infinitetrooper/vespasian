"""Check 7.8: monitoring (vespasian/ops/monitor.py): every series is logged with no gaps, the start record shows
the frozen settings, and the 15-minute smoke run's judgement. Part C. Written before the code.

Interface:
    monitor.SERIES = thresholds7 "7.8" series
    monitor.STEP_KEY = {"losses": "update", "opp_pred_accuracy": "update", "gate_results": "check",
                        "yardstick_win_rates": "check", "rating": "version", every other series: "time"}
    monitor.Metrics(run_dir, session)
        .log(series, step, value) appends {"series", "step", "session", "t", "value"} to metrics/<series>.jsonl
        (one line, flushed; an unknown series raises ValueError)
    monitor.read_series(run_dir, series) -> [{"step", "session", "t", "value"}] sorted by step; when a step was
        logged by more than one session (a resumed run replays from its checkpoint), the latest session's line
        wins (session order = order of first appearance in the file)
    monitor.gaps(rows, every=1) -> [missing steps] between the first and last step, for update-, check- and
        version-keyed series; for time-keyed series: [(t0, t1)] gaps longer than 2 * every seconds
    monitor.Sampler(metrics, *, pids, every_s=60, thermal=envlog's thermal reader, decisions=callable -> total
                    decisions, games=callable -> total games, draws_capped=callable -> (draws, capped, games),
                    clock=time.time)
        .tick() -> None: at most once every every_s, logs memory (summed resident bytes of pids() - the run's own
        processes, from `ps -o rss=`), thermal, decisions_per_s (since the last tick), games_per_day (projected
        from the last tick) and draw_cap_rate
    monitor.start_record(run_dir, cfg, actual) -> dict, also written to start-record.json:
        {"frozen": cfg["frozen"], "actual": actual, "equal": bool, "mismatches": [names], "time"}
        actual = what the run really uses ({"format_id", "showdown_commit", "workers", "transport",
        "operating_point", "ppo_passes", "turn_cap", "draw_value"}, read from the live objects by the caller)
    monitor.judge_7_8(run_dir, run_s, sample_every_s=60) -> {"ok", "series": {name: {"rows", "gaps"}},
        "missing": [series with no rows], "start_record_equal"}:
        ok when every series has rows, no update/check/version gaps, no time gap over 2 samples, and the start
        record is equal. Series that need a gate check or a promotion (gate_results, yardstick_win_rates, rating)
        need at least one row: the smoke run's configuration makes the first check land inside 15 minutes.
"""
from __future__ import annotations

import json

import pytest


def test_log_and_read_with_a_resume(tmp_path):
    from vespasian.ops import monitor

    a = monitor.Metrics(tmp_path, "s1")
    for step in range(1, 11):
        a.log("losses", step, {"policy": 1.0 / step})
    b = monitor.Metrics(tmp_path, "s2")
    for step in range(7, 13):                          # resumed from step 6
        b.log("losses", step, {"policy": 2.0 / step})
    rows = monitor.read_series(tmp_path, "losses")
    assert [r["step"] for r in rows] == list(range(1, 13))
    assert [r["session"] for r in rows] == ["s1"] * 6 + ["s2"] * 6
    assert monitor.gaps(rows) == []
    with pytest.raises(ValueError):
        a.log("weather", 1, 0)


def test_gaps_are_found():
    from vespasian.ops import monitor

    rows = [{"step": s, "session": "s", "t": float(s), "value": 0} for s in (1, 2, 3, 6, 7)]
    assert monitor.gaps(rows) == [4, 5]
    timed = [{"step": t, "session": "s", "t": t, "value": 0} for t in (0.0, 60.0, 120.0, 400.0, 460.0)]
    assert monitor.gaps(timed, every=60) == [(120.0, 400.0)]


def test_every_series_has_a_step_key():
    from vespasian.ops import monitor
    from vespasian.verify.thresholds7 import THRESHOLDS as T

    assert monitor.SERIES == T["7.8"]["series"]
    assert set(monitor.STEP_KEY) == set(monitor.SERIES)
    assert monitor.STEP_KEY["losses"] == "update" and monitor.STEP_KEY["gate_results"] == "check"
    assert monitor.STEP_KEY["rating"] == "version" and monitor.STEP_KEY["memory"] == "time"


def test_the_sampler_logs_every_time_series(tmp_path):
    import os

    from vespasian.ops import monitor

    clock = {"t": 1000.0}
    total = {"d": 0, "g": 0}
    m = monitor.Metrics(tmp_path, "s1")
    s = monitor.Sampler(m, pids=lambda: [os.getpid()], every_s=60, thermal=lambda: 0,
                        decisions=lambda: total["d"], games=lambda: total["g"],
                        draws_capped=lambda: (1, 0, max(total["g"], 1)), clock=lambda: clock["t"])
    for i in range(6):
        total["d"] += 48_000
        total["g"] += 30
        clock["t"] += 60.0
        s.tick()
        s.tick()                                       # a second tick in the same minute logs nothing
    for name in ("memory", "thermal", "decisions_per_s", "games_per_day", "draw_cap_rate"):
        rows = monitor.read_series(tmp_path, name)
        assert len(rows) >= 5, name
        assert monitor.gaps(rows, every=60) == [], name
    dps = [r["value"] for r in monitor.read_series(tmp_path, "decisions_per_s")][1:]
    assert all(abs(v - 800.0) < 1e-6 for v in dps)
    assert all(r["value"] > 10_000_000 for r in monitor.read_series(tmp_path, "memory"))


def test_the_start_record_shows_a_mismatch_by_name(tmp_path):
    from vespasian.config import FROZEN
    from vespasian.ops import monitor

    cfg = {"frozen": dict(FROZEN)}
    actual = {k: FROZEN[k] for k in ("format_id", "showdown_commit", "workers", "transport", "operating_point",
                                     "ppo_passes", "turn_cap", "draw_value") if k in FROZEN}
    r = monitor.start_record(tmp_path, cfg, actual)
    assert r["equal"] is True and r["mismatches"] == []
    assert json.loads((tmp_path / "start-record.json").read_text())["equal"] is True
    r = monitor.start_record(tmp_path, cfg, dict(actual, workers=4))
    assert r["equal"] is False and r["mismatches"] == ["workers"]


def test_judge_7_8(tmp_path):
    from vespasian.config import FROZEN
    from vespasian.ops import monitor

    m = monitor.Metrics(tmp_path, "s1")
    for name in monitor.SERIES:
        key = monitor.STEP_KEY[name]
        for i in range(1, 16):
            step = i * 60.0 if key == "time" else i
            m.log(name, step, 1.0)
    actual = {k: FROZEN[k] for k in ("format_id", "showdown_commit", "workers", "transport", "operating_point",
                                     "ppo_passes", "turn_cap", "draw_value") if k in FROZEN}
    monitor.start_record(tmp_path, {"frozen": dict(FROZEN)}, actual)
    j = monitor.judge_7_8(tmp_path, run_s=900)
    assert j["ok"] is True and j["missing"] == [] and j["start_record_equal"] is True
    (tmp_path / "metrics" / "thermal.jsonl").unlink()
    j = monitor.judge_7_8(tmp_path, run_s=900)
    assert j["ok"] is False and j["missing"] == ["thermal"]
