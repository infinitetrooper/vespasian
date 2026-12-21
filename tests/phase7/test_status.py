"""Checks 7.5a (alerts shown by `status`) and 7.8b (`status` shows every item and fits one screen)
(vespasian/ops/status.py). Part C. Written before the code.

The run folder here is made by Phase 6's real loop (scripted trainer and player, no engine), plus the files the run
command adds (docs/verification/phase-7.md, "Contracts between the parts").

Interface:
    status.ITEMS = thresholds7 "7.8" status_items
    status.status(run_dir, now=time.time) -> {
        "run_dir", "version" (the best version), "rating" (the best's rating), "last_gate" ({"check", "rate" (vs the
        best), "promoted", "attempt"} from league.json's last check record, or None), "plateau_count" (failed checks in a row), "learning_rate" ({"lr" (the rate the next update uses), "change", "kl" (the last update's), "target_kl", "lr_min", "lr_max"}
        from metrics/losses.jsonl and run-config.json; None before the first update), "rollbacks",
        "throughput" ({"decisions_per_s", "t"} from the newest metrics/decisions_per_s.jsonl line, or None),
        "weekly_report" (the newest reports/report-week-NNN.md name, or None), "alerts" (alerts.read_alerts,
        newest first), "caching" ("off" from run-config.json; audit.status_line's wording is the after step's),
        "heartbeat" (heartbeat.json or None, with "age_s"), "stopped" (the league's stop reason or None)}
        Missing files give None, never an error (a run folder that has just started has almost nothing).
    status.render(d) -> str   at most 40 lines, none longer than 100 characters; one line per item; the alerts as
        one line each (kind, UTC time, message cut to fit), at most 10 shown plus "... and N more"
    python -m vespasian.ops.status RUN_DIR [--json]
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from tests.phase7.helpers7 import FakeClock, ScriptedPlayer, ScriptedTrainer7, gate_script, loop_config

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def run_dir(tmp_path_factory):
    from vespasian.league import loop
    from vespasian.ops import alerts

    rd = tmp_path_factory.mktemp("status") / "run"
    clock = FakeClock()
    tr = ScriptedTrainer7(seed=1, clock=clock)
    player = ScriptedPlayer(tr, gate=gate_script(12, promote=(1, 2), below45=(3, 4, 7, 8)))
    loop.League(rd, loop_config(k_updates=2), tr, player=player, clock=clock).run(checks=9)
    (rd / "run-config.json").write_text(json.dumps({"caching": "off", "run_seed": 1, "ppo": {
        "lr": 3e-4, "lr_schedule": "adaptive", "target_kl": 0.015, "lr_min": 1e-5, "lr_max": 1e-3}}))
    (rd / "metrics").mkdir()
    with open(rd / "metrics" / "decisions_per_s.jsonl", "w") as fh:
        for i, v in enumerate((790.0, 801.5, 812.25)):
            fh.write(json.dumps({"series": "decisions_per_s", "step": 60 * i, "session": "s", "t": 60.0 * i,
                                 "value": v}) + "\n")
    with open(rd / "metrics" / "losses.jsonl", "w") as fh:
        for i, (a, b, ch, kl) in enumerate(((4.5e-5, 3e-5, "down", 0.05), (3e-5, 2e-5, "down", 0.0412))):
            fh.write(json.dumps({"series": "losses", "step": i, "session": "s", "t": 60.0 * i, "value": {
                "policy": 0.1, "approx_kl": kl, "lr": a, "lr_next": b, "lr_change": ch}}) + "\n")
    (rd / "reports").mkdir(exist_ok=True)
    (rd / "reports" / "report-week-001.md").write_text("# week 1\n")
    (rd / "reports" / "report-week-002.md").write_text("# week 2\n")
    (rd / "heartbeat.json").write_text(json.dumps({"pid": 1, "session": "s", "time": 1000.0, "phase": "train",
                                                   "updates": 18, "eval_done": 0}))
    for i, k in enumerate(alerts.KINDS):
        alerts.write_alert(rd / "alerts", k, f"planted {k} " + "x" * 150, clock=lambda i=i: 1_800_000_000.0 + i)
    return rd


def test_every_item_is_reported(run_dir):
    from vespasian.ops import status
    from vespasian.verify.thresholds7 import THRESHOLDS as T

    league = json.loads((run_dir / "league.json").read_text())
    d = status.status(run_dir, now=lambda: 1060.0)
    assert set(T["7.8"]["status_items"]) <= set(d)
    assert d["version"] == league["best"] == 2
    assert d["plateau_count"] == league["state"]["consecutive_failures"] == 7
    assert d["learning_rate"] == {"lr": 2e-5, "change": "down", "kl": 0.0412, "target_kl": 0.015, "lr_min": 1e-5,
                                  "lr_max": 1e-3}
    assert d["rollbacks"] == league["state"]["rollbacks"] == 2
    assert d["last_gate"]["check"] == league["checks"][-1]["check"] == 9
    assert d["throughput"]["decisions_per_s"] == 812.25
    assert d["weekly_report"] == "report-week-002.md"
    assert d["caching"] == "off"
    assert d["heartbeat"]["age_s"] == 60.0
    from vespasian.ops import alerts

    assert [a["kind"] for a in d["alerts"]] == list(reversed(alerts.KINDS))


def test_render_fits_one_screen_and_shows_every_alert_kind(run_dir):
    from vespasian.ops import alerts, status
    from vespasian.verify.thresholds7 import THRESHOLDS as T

    text = status.render(status.status(run_dir))
    lines = text.splitlines()
    assert len(lines) <= T["7.8"]["status_max_lines"]
    assert max(len(x) for x in lines) <= T["7.8"]["status_max_width"]
    for k in alerts.KINDS:
        assert k in text, k
    assert "caching off" in text.lower() or "caching: off" in text.lower()
    for word in ("version", "rating", "gate", "plateau", "learning rate", "kl 0.0412", "target 0.015", "floor 1e-05", "rollback", "throughput", "report", "alert"):
        assert word in text.lower(), word


def test_many_alerts_are_summarised(tmp_path):
    from vespasian.ops import alerts, status

    for i in range(25):
        alerts.write_alert(tmp_path / "alerts", "plateau", f"n{i}", clock=lambda i=i: 1_800_000_000.0 + i)
    text = status.render(status.status(tmp_path))
    assert "... and 15 more" in text and len(text.splitlines()) <= 40


def test_an_almost_empty_folder_is_not_an_error(tmp_path):
    from vespasian.ops import status

    d = status.status(tmp_path)
    assert d["version"] is None and d["alerts"] == [] and d["throughput"] is None and d["heartbeat"] is None
    assert len(status.render(d).splitlines()) <= 40


def test_the_command_line(run_dir):
    p = subprocess.run([sys.executable, "-m", "vespasian.ops.status", str(run_dir)], cwd=ROOT, capture_output=True,
                       text=True, timeout=120)
    assert p.returncode == 0, p.stderr
    assert "crash_loop" in p.stdout
    j = subprocess.run([sys.executable, "-m", "vespasian.ops.status", str(run_dir), "--json"], cwd=ROOT,
                       capture_output=True, text=True, timeout=120)
    assert json.loads(j.stdout)["version"] == 2
