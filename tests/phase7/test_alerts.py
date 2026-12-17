"""Check 7.5a: alerts are files, never pop-ups [A12, C26] (vespasian/ops/alerts.py). Part C. Written before the code.

Interface:
    alerts.FORMAT = "vespasian-alert/1"
    alerts.KINDS = thresholds7 "7.5" kinds; alerts.STOPS = its stops (the kinds that also stop the run)
    alerts.write_alert(alert_dir, kind, message, *, clock=time.time, **data) -> Path
        writes alert-<kind>-<UTC yyyymmddThhmmssffffffZ>-<pid>-<n>.json atomically (temporary file + rename):
        {"format", "kind", "stop": kind in STOPS, "time", "utc", "message", "data"}; an unknown kind raises
        ValueError; never prints, never opens a window, never calls another program
    alerts.read_alerts(alert_dir) -> [dict], newest first; also reads Phase 6's alert files (nan-guard-*.json ->
        kind "nan_guard", draw-rate-alert-*.json -> kind "draw_rate"); each dict has "kind", "stop", "time",
        "message", "path"; an unreadable file is returned as kind "unreadable" rather than skipped
    alerts.DiscardMonitor(alert_dir, threshold=0.001, clock=time.time)
        .check(finished, discarded) -> Path | None: writes one "discarded_games" alert when discarded /
            (finished + discarded) is strictly above the threshold; one alert until the share falls back to or
            below it
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def test_every_kind_writes_one_file_with_its_stop_flag(tmp_path):
    from vespasian.ops import alerts
    from vespasian.verify.thresholds7 import THRESHOLDS as T

    assert alerts.KINDS == T["7.5"]["kinds"] and alerts.STOPS == T["7.5"]["stops"]
    paths = [alerts.write_alert(tmp_path, k, f"test {k}", value=i) for i, k in enumerate(alerts.KINDS)]
    assert len(set(paths)) == len(alerts.KINDS)
    for p, k in zip(paths, alerts.KINDS):
        d = json.loads(p.read_text())
        assert d["format"] == alerts.FORMAT and d["kind"] == k and d["stop"] == (k in alerts.STOPS)
        assert d["message"] == f"test {k}" and "value" in d["data"] and d["utc"].endswith("Z")
        assert p.name.startswith(f"alert-{k}-")
    assert not [p for p in tmp_path.iterdir() if ".tmp" in p.name]
    with pytest.raises(ValueError):
        alerts.write_alert(tmp_path, "keep_awake", "no such kind")


def test_two_alerts_in_the_same_microsecond_do_not_collide(tmp_path):
    from vespasian.ops import alerts

    a = alerts.write_alert(tmp_path, "plateau", "one", clock=lambda: 1_800_000_000.0)
    b = alerts.write_alert(tmp_path, "plateau", "two", clock=lambda: 1_800_000_000.0)
    assert a != b and a.exists() and b.exists()


def test_read_alerts_includes_phase_6_files_newest_first(tmp_path):
    from vespasian.ops import alerts

    alerts.write_alert(tmp_path, "plateau", "old", clock=lambda: 100.0)
    (tmp_path / "nan-guard-200.json").write_text(json.dumps({"time": 200.0, "count": 3, "window_s": 86400}))
    (tmp_path / "draw-rate-alert-300.json").write_text(json.dumps({"time": 300.0, "rate": 0.02}))
    alerts.write_alert(tmp_path, "disk_cap", "new", clock=lambda: 400.0)
    (tmp_path / "alert-broken.json").write_text("{not json")
    got = alerts.read_alerts(tmp_path)
    kinds = [a["kind"] for a in got if a["kind"] != "unreadable"]
    assert kinds == ["disk_cap", "draw_rate", "nan_guard", "plateau"]
    assert [a["kind"] for a in got].count("unreadable") == 1
    assert next(a for a in got if a["kind"] == "disk_cap")["stop"] is True


def test_writing_an_alert_prints_nothing(tmp_path):
    code = ("import sys; from vespasian.ops import alerts; "
            "alerts.write_alert(sys.argv[1], 'crash_loop', 'five crashes', crashes=5)")
    p = subprocess.run([sys.executable, "-c", code, str(tmp_path)], cwd=ROOT, capture_output=True, text=True,
                       timeout=120)
    assert p.returncode == 0 and p.stdout == "" and p.stderr == ""
    assert len(list(tmp_path.glob("alert-crash_loop-*.json"))) == 1


def test_discarded_games_alert_above_one_in_a_thousand(tmp_path):
    from vespasian.ops import alerts

    m = alerts.DiscardMonitor(tmp_path)
    assert m.check(999, 1) is None                       # exactly 0.1%: not above
    p = m.check(9_980, 11)
    assert p is not None and json.loads(p.read_text())["kind"] == "discarded_games"
    assert m.check(10_000, 12) is None                   # still above: one alert per episode
    assert m.check(20_000, 12) is None                   # back below: re-armed
    assert m.check(20_000, 40) is not None
    assert len(list(tmp_path.glob("alert-discarded_games-*.json"))) == 2
