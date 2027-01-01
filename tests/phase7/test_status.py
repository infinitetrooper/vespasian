"""Checks 7.5a (alerts shown by `status`) and 7.8b (`status` shows every item and fits one screen)
(vespasian/ops/status.py). Part C. Written before the code.

The run folder here is made by Phase 6's real loop (scripted trainer and player, no engine), plus the files the run
command adds (docs/verification/phase-7.md, "Contracts between the parts").

Interface:
    status.ITEMS = thresholds7 "7.8" status_items
    status.status(run_dir, now=time.time) -> {
        "run_dir", "version" (the best version), "rating" (the best's rating), "last_gate" ({"check", "rate" (vs the
        best), "promoted", "attempt"} from league.json's last check record, or None), "plateau_count" (failed checks in a row), "learning_rate" ({"lr" (the rate the next update uses: the last update's
        lr_next while the session that logged it is alive and nothing newer is saved, else league.json's trainer lr, which
        a rollback or a restart goes back to), "last_update", "change", "kl" (the last update's), "target_kl", "lr_min",
        "lr_max"}; None when neither file has a rate), "rollbacks",
        "throughput" ({"games_per_s", "games"}: the training games in league.json over its run_time_s, or None),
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
    with open(rd / "metrics" / "losses.jsonl", "w") as fh:
        for i, (a, b, ch, kl) in enumerate(((4.5e-5, 3e-5, "down", 0.05), (3e-5, 2e-5, "down", 0.0412)), start=19):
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
    assert d["learning_rate"] == {"lr": 2e-5, "last_update": 20, "change": "down", "kl": 0.0412, "target_kl": 0.015, "lr_min": 1e-5,
                                  "lr_max": 1e-3}
    assert d["rollbacks"] == league["state"]["rollbacks"] == 2
    assert d["last_gate"]["check"] == league["checks"][-1]["check"] == 9
    games = league["trainer"]["games"]
    assert games > 0 and d["throughput"] == {"games_per_s": games / league["run_time_s"], "games": games}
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
    for word in ("best iteration: i2", "rating", "gate", "plateau", "learning rate", "last update 20: kl 0.0412", "target 0.015", "floor 1e-05", "rollback", "games learned a second", "report", "alert"):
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


# ---------------------------------------------------------------------------------- the rate the next update will use
def _rate_folder(rd, *, row_session="s", hb_session="s", pid=None, saved_updates=10, step=12):
    import os

    (rd / "metrics").mkdir(parents=True)
    (rd / "league.json").write_text(json.dumps({"trainer": {"lr": 1e-4, "updates": saved_updates}, "state": {}}))
    (rd / "heartbeat.json").write_text(json.dumps({"pid": os.getpid() if pid is None else pid, "session": hb_session,
                                                   "time": 1.0}))
    (rd / "metrics" / "losses.jsonl").write_text(json.dumps({"series": "losses", "step": step, "session": row_session,
                                                              "t": 1.0, "value": {"approx_kl": 0.02, "lr": 3e-4,
                                                                                  "lr_next": 2e-4, "lr_change": "down"}}) + "\n")


def test_the_status_rate_is_the_live_one(tmp_path):
    """Review finding 2026-12-22: after a rollback or a kill the last losses row's rate is no longer the live one."""
    from vespasian.ops import status

    def lr(name, **kw):
        _rate_folder(tmp_path / name, **kw)
        return status.status(tmp_path / name)["learning_rate"]

    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    assert lr("training")["lr"] == 2e-4                                    # updates since the last save, the run alive
    assert lr("rolled-back", saved_updates=12)["lr"] == 1e-4               # league.json is as new as the last update
    assert lr("killed", pid=p.pid)["lr"] == 1e-4                           # a restart goes back to the checkpoint
    d = lr("resumed", hb_session="s2")                                     # restarted, no update of its own yet
    assert d["lr"] == 1e-4 and d["kl"] == 0.02 and d["last_update"] == 12
    text = status.render(status.status(tmp_path / "resumed"))
    assert "next update: 0.0001" in text and "last update 12: KL 0.0200" in text


def test_status_after_a_real_rollback_shows_the_restored_rate(tmp_path):
    from vespasian.ops import run, runcfg, status

    cfg = run.dev_config(77, k_updates=5, trainer="scripted", player="scripted", gate_script={"1": 0.6, "2": 0.4, "3": 0.4})
    runcfg.write(tmp_path / "run-config.json", cfg)
    r = run.Run(tmp_path, limits={"max_checks": 3})
    assert r.go() == 0 and r.league.checks[-1]["actions"] == ["rollback"]
    assert r.trainer.last_losses["lr_next"] != r.trainer.lr                # the learner had moved on before it
    assert status.status(tmp_path)["learning_rate"]["lr"] == r.trainer.lr


@pytest.mark.parametrize("trainer,games,said", [
    ({}, 20_000_000, None),                                                                  # V1, V2
    ({"rust_game_threads": 2}, 9_999_999, "due at 10,000,000 games, now 9,999,999"),
    ({"rust_game_threads": 2}, 10_000_000, "DUE. Steps: docs/v2-runbook.md, \"Ending decided games early\""),
    ({"rust_game_threads": 2, "end_decided": 0.95}, 10_000_000, "on, at 95%")])
def test_it_says_when_decided_games_may_end_early(tmp_path, trainer, games, said):
    from vespasian.ops import status

    (tmp_path / "run-config.json").write_text(json.dumps({"trainer": trainer}))
    (tmp_path / "league.json").write_text(json.dumps({"trainer": {"games": games}, "run_time_s": 9.0}))
    line = [x for x in status.render(status.status(tmp_path)).splitlines() if x.startswith("Ending decided")]
    assert line == ([] if said is None else [f"Ending decided games early: {said}"])


@pytest.mark.parametrize("ppo,games,said", [
    ({"lr_schedule": "adaptive", "lr": 3e-4}, 2_000_000, None),                              # V1, V2
    ({"lr_schedule": "fixed", "lr": 3e-4}, None, "due at 1,000,000 games, now 0"),
    ({"lr_schedule": "fixed", "lr": 3e-4}, 999_999, "due at 1,000,000 games, now 999,999"),
    ({"lr_schedule": "fixed", "lr": 3e-4}, 1_000_000, "DUE. Steps: docs/v2-runbook.md, \"V3's second stage\""),
    ({"lr_schedule": "fixed", "lr": 1e-4}, 2_000_000, "on")])
def test_it_says_when_v3s_second_stage_is_due(tmp_path, ppo, games, said):
    from vespasian.ops import status

    (tmp_path / "run-config.json").write_text(json.dumps({"ppo": ppo}))
    (tmp_path / "league.json").write_text(json.dumps({"trainer": {"games": games}, "run_time_s": 9.0}))
    line = [x for x in status.render(status.status(tmp_path)).splitlines() if x.startswith("Second stage")]
    assert line == ([] if said is None else [f"Second stage: {said}"])
