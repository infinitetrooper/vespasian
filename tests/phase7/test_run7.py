"""The run command and the supervisor's command line (the after step "run"; docs/verification/phase-7.md, "Code
layout"). Written before vespasian/ops/run.py.

    python -m vespasian.ops.run RUN_DIR [--override REASON]
        reads RUN_DIR/run-config.json (runcfg.load), refuses caching "on" (audit.assert_no_cache), refuses K = null,
        refuses to start while the disk guard reports a reason; builds the trainer (Phase 5's, league/trainer5.py; the scripted
        trainer in a configuration marked "dev": true that asks for it) and the League with a RollingStore and the
        configuration hash; wires the loop hooks (heartbeat, roles, metrics and sampler, throughput alert, disk guard,
        discarded-games, draw-rate and not-a-number alerts, sampled full game logs) and writes start-record.json from
        the live bridge settings. Exit 0 finished, 3 stopped on purpose (plateau, disk, a stop alert, a refusal),
        anything else a crash.
    run.dev_config(run_seed, k_updates=..., **dev_run) -> a run configuration marked "dev": true with a "dev_run"
        block (trainer, player, gate_script, max_checks, scripted knobs, sample_every_s)
    run.Run(run_dir, override=None) -> .league (built, resumed if the folder holds a checkpoint), .go() -> exit code
    run.main(argv) -> exit code (the command line; refusals print "refused: ..." and give 3)
    Injections (only in a "dev": true configuration), files in RUN_DIR/inject/:
        disk.json {"project_bytes"?, "free_bytes"?, "after_updates"?}    the disk guard's measurements
        alerts.json [{"kind", "message", "after_updates"}]               an alert found during the run
        crash.json {}                                                    exit 1 at start (a crashing run)
    python -m vespasian.ops.supervisor RUN_DIR   (supervisor.build(run_dir, **kw) -> Supervisor; its alert writes
        RUN_DIR/alerts files)
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SEED = 7727


def _cfg(rd: Path, **dev_run):
    from vespasian.ops import run, runcfg

    k = dev_run.pop("k_updates", 2)
    seed = dev_run.pop("run_seed", SEED)
    cfg = run.dev_config(seed, k_updates=k, **dev_run)
    rd.mkdir(parents=True, exist_ok=True)
    runcfg.write(rd / "run-config.json", cfg)
    return cfg


def _inject(rd: Path, name: str, obj) -> None:
    (rd / "inject").mkdir(parents=True, exist_ok=True)
    (rd / "inject" / f"{name}.json").write_text(json.dumps(obj))


def _alerts(rd: Path) -> list:
    from vespasian.ops import alerts

    return alerts.read_alerts(rd / "alerts")


def _files(rd: Path) -> set:
    return {p.relative_to(rd).as_posix() for p in rd.rglob("*") if p.is_file()}


def _go(rd: Path, **kw) -> int:
    from vespasian.ops import run

    return run.Run(rd, **kw).go()


# ---------------------------------------------------------------------------------------------------- refusals
def test_caching_on_is_refused_naming_3_18(tmp_path, capsys):
    from vespasian.ops import run, runcfg

    rd = tmp_path / "run"
    cfg = _cfg(rd, trainer="scripted", player="scripted", max_checks=1)
    cfg["caching"] = "on"
    runcfg.write(rd / "run-config.json", cfg)
    assert run.main([str(rd)]) == 3
    err = capsys.readouterr().err
    assert "refused" in err and "3.18" in err
    assert not (rd / "rolling").exists()


def test_k_null_and_dev_options_in_a_real_config_are_refused(tmp_path, capsys):
    from vespasian.ops import run, runcfg

    rd = tmp_path / "run"
    cfg = _cfg(rd, trainer="scripted", player="scripted", max_checks=1)
    cfg["k_updates"] = None
    runcfg.write(rd / "run-config.json", cfg)
    assert run.main([str(rd)]) == 3
    assert "K" in capsys.readouterr().err
    real = runcfg.template(run_seed=5, k_updates=4)
    real["dev_run"] = {"trainer": "scripted"}
    (rd / "run-config.json").write_text(json.dumps(real))
    assert run.main([str(rd)]) == 3
    assert "dev" in capsys.readouterr().err


def test_caching_off_is_checked_at_start_and_shown_by_status(tmp_path):
    from vespasian.ops import status

    rd = tmp_path / "run"
    _cfg(rd, trainer="scripted", player="scripted", max_checks=1)
    assert _go(rd) == 0
    assert not [m for m in sys.modules if m.startswith("vespasian.") and "cache" in m and m != "vespasian.ops.audit"]
    d = status.status(rd)
    assert d["caching"] == "off"
    assert "caching: off" in status.render(d)


# ---------------------------------------------------------------------------------------------------- 7.7a
def test_7_7a_retention_on_the_real_loop_with_50_snapshots_and_10_promotions(tmp_path):
    """The real loop (scripted trainer and player): 50 checks (snapshots), 10 promotions. Afterwards prune leaves
    exactly the files A13 keeps, computed here independently of disk.py, and disk.expected_files agrees."""
    from vespasian.ops import disk

    promote = (4, 8, 12, 16, 20, 24, 28, 32, 36, 40)    # then 10 failures: no plateau stop
    # a run seed under which at least one of the scripted run's training games is drawn for a full log
    games = 50 * 2 * 3
    seed = next(s for s in range(1, 10_000) if any(disk.keep_full_log(s, g) for g in range(games)))
    rd = tmp_path / "run"
    _cfg(rd, run_seed=seed, k_updates=2, trainer="scripted", player="scripted", max_checks=50,
         gate_script={str(c): 0.6 for c in promote}, gate_pairs=11)
    assert _go(rd) == 0
    league = json.loads((rd / "league.json").read_text())
    assert len(league["checks"]) == 50
    assert [r["version"] for r in league["records"]] == list(range(11))
    best = league["best"]
    assert best == 10
    # planted files A13 does not keep: a failed snapshot left behind, the old best's optimiser state, a gate log
    # past the first 20, an unselected training log, an empty worker log
    unselected = next(g for g in range(games) if not disk.keep_full_log(seed, g))
    planted = ["checks/check-0003.pt", "iterations/I9.pt.optim.pt", "gamelogs/gate/check-0001/game-0020.log",
               f"gamelogs/train/game-{unselected:09d}.log", "workers/empty.log"]
    for p in planted:
        (rd / p).parent.mkdir(parents=True, exist_ok=True)
        (rd / p).write_bytes(b"" if p.endswith("empty.log") else b"x")
    out = disk.prune(rd)
    assert sorted(out["deleted"]) == sorted(planted)
    have = _files(rd)
    # ---- the independent list
    keep = {f"iterations/I{v}.pt" for v in range(11)} | {f"iterations/I{best}.pt.optim.pt"}
    gate_logs = {f"gamelogs/gate/check-{c:04d}/game-{i:04d}.log" for c in range(1, 51) for i in range(20)}
    train_logs = {f"gamelogs/train/game-{g:09d}.log" for g in range(games) if disk.keep_full_log(seed, g)}
    assert train_logs
    rolling = {f for f in have if f.startswith("rolling/")}
    assert len([f for f in rolling if f.endswith(".pt")]) == 3 and len(rolling) == 6
    results = {f for f in have if f.startswith(("metrics/", "reports/", "alerts/"))}
    assert {"metrics/gate_results.jsonl", "metrics/yardstick_win_rates.jsonl", "metrics/rating.jsonl",
            "metrics/losses.jsonl"} <= results
    top = {"league.json", "games.jsonl", "ratings.json", "run-config.json", "run-history.json", "heartbeat.json",
           "roles.json", "start-record.json", "pids.jsonl", "disk-samples.jsonl", "run.log"}
    expect = keep | gate_logs | train_logs | rolling | results | {f for f in top if (rd / f).exists()}
    assert {"league.json", "games.jsonl", "run-config.json", "run-history.json"} <= expect
    assert have == expect, (sorted(have - expect), sorted(expect - have))
    assert disk.expected_files(rd) == expect
    # every check's gate logs are the first 20 games of its schedule against the best, with the replay record
    g = json.loads((rd / "gamelogs/gate/check-0007/game-0003.log").read_text())
    assert g["check"] == 7 and g["game"] == 3 and g["opponent"] == f"I{g['best']}" and "replay" in g


# ---------------------------------------------------------------------------------------------------- 7.7b / 7.7c
@pytest.mark.parametrize("kind,inject", [("disk_cap", {"project_bytes": 50 * 10**9}),
                                         ("low_disk", {"free_bytes": 10 * 10**9 - 1})])
def test_7_7bc_disk_pause_is_clean_and_resumable(tmp_path, kind, inject):
    from vespasian.ops import resume, run

    rd = tmp_path / "run"
    _cfg(rd, k_updates=3, trainer="scripted", player="scripted", max_checks=8, witness=True,
         gate_script={"2": 0.6, "5": 0.6})
    _inject(rd, "disk", dict(inject, after_updates=10))
    assert _go(rd) == 3
    al = [a for a in _alerts(rd) if a["kind"] == kind]
    assert len(al) == 1 and al[0]["stop"]
    before = _files(rd)
    league = json.loads((rd / "league.json").read_text())
    assert league["checks"] and len(league["checks"]) < 8
    assert any(e["event"] == "pause" and e["reason"] == kind for e in league["events"])
    # a restart while still over the limit is refused (exit 3; the only new file is the refused resume's own
    # alert, added 2026-12-22)
    assert run.main([str(rd)]) == 3
    assert len([a for a in _alerts(rd) if a["kind"] == kind]) == 1
    new = sorted(_files(rd) - before)
    assert before <= _files(rd) and len(new) == 1 and new[0].startswith("alerts/alert-resume_refused-")
    # the limit cleared: it resumes with every field restored (7.2a's comparison), then finishes
    (rd / "inject" / "disk.json").unlink()
    r = run.Run(rd)
    seq = r.league.resumed_from["seq"]
    witness = json.loads((rd / "rolling" / f"witness-{seq:08d}.json").read_text())
    assert resume.compare(witness, resume.fields_of(r.league)) == []
    assert r.go() == 0
    after = json.loads((rd / "league.json").read_text())
    assert len(after["checks"]) == 8
    vs = [x["version"] for x in after["records"]]
    assert vs == list(range(len(vs)))
    assert {f for f in before if f.startswith(("iterations/", "alerts/", "metrics/"))} <= _files(rd)


# ---------------------------------------------------------------------------------------------------- 7.5a
def test_7_5a_alerts_that_do_not_stop_the_run(tmp_path):
    """throughput drop, draw rate above 1%, discarded games above 0.1%, the 3rd not-a-number in a day: each one alert
    file, shown by status; the run finishes (exit 0)."""
    from vespasian.ops import status

    rd = tmp_path / "run"
    _cfg(rd, k_updates=50, trainer="scripted", player="scripted", max_checks=5,
         gate_script={str(c): 0.6 for c in range(1, 6)},
         scripted={"nan_at_updates": [9, 23, 41], "discard_every": 100, "slow_after_update": 200,
                   "slow_factor": 0.25})
    assert _go(rd) == 0
    kinds = [a["kind"] for a in _alerts(rd)]
    for k in ("throughput_drop", "draw_rate", "discarded_games", "nan_guard"):
        assert kinds.count(k) == 1, (k, kinds)
    text = status.render(status.status(rd))
    for k in ("throughput_drop", "draw_rate", "discarded_games", "nan_guard"):
        assert k in text


@pytest.mark.parametrize("kind", ["disk_cap", "low_disk", "plateau", "cache_difference"])
def test_7_5a_stop_alerts_exit_3_and_show_in_status(tmp_path, kind):
    from vespasian.ops import status

    rd = tmp_path / "run"
    script = {}
    if kind == "plateau":
        script = {str(c): 0.5 for c in range(1, 20)}
    elif kind == "cache_difference":
        script = {str(c): 0.6 for c in (4, 8, 12, 16)}      # promotions, so the resumed run reaches check 16
    _cfg(rd, k_updates=2, trainer="scripted", player="scripted", max_checks=16, gate_script=script)
    if kind == "disk_cap":
        _inject(rd, "disk", {"project_bytes": 60 * 10**9, "after_updates": 4})
    elif kind == "low_disk":
        _inject(rd, "disk", {"free_bytes": 10**9, "after_updates": 4})
    elif kind == "cache_difference":
        _inject(rd, "alerts", [{"kind": "cache_difference", "message": "planted: a cached fact differs",
                                "after_updates": 5}])
    assert _go(rd) == 3
    mine = [a for a in _alerts(rd) if a["kind"] == kind]
    assert len(mine) == 1 and mine[0]["stop"] is True
    d = status.status(rd)
    assert kind in status.render(d)
    league = json.loads((rd / "league.json").read_text())
    if kind == "plateau":
        assert league["state"]["stopped"] is not None
        assert _go(rd) == 3                           # a stopped run is not started again
        assert len([a for a in _alerts(rd) if a["kind"] == kind]) == 1
    else:
        assert any(e["event"] == "pause" and e["reason"] == kind for e in league["events"])
    if kind == "cache_difference":
        # resumable: started again by hand it resumes from its checkpoint and plays on, with no new alert
        stopped_at = len(league["checks"])
        assert _go(rd) == 0
        assert len(json.loads((rd / "league.json").read_text())["checks"]) == 16 > stopped_at
        assert len([a for a in _alerts(rd) if a["kind"] == kind]) == 1


def test_7_5a_crash_loop_through_the_supervisor(tmp_path):
    """A run that crashes at once, under the supervisor (its back-off waits skipped): after the 5th crash in 10
    minutes one crash_loop alert file, exit 5, shown by status."""
    from vespasian.ops import status, supervisor

    rd = tmp_path / "run"
    _cfg(rd, trainer="scripted", player="scripted", max_checks=1)
    _inject(rd, "crash", {})
    waits = []
    sup = supervisor.build(rd, sleep=waits.append)
    assert sup.run() == supervisor.EXIT_CRASH_LOOP
    assert waits == [5, 10, 20, 40]
    mine = [a for a in _alerts(rd) if a["kind"] == "crash_loop"]
    assert len(mine) == 1 and mine[0]["stop"]
    assert "crash_loop" in status.render(status.status(rd))


def test_supervisor_command_line_runs_a_run_to_its_end(tmp_path):
    rd = tmp_path / "run"
    _cfg(rd, trainer="scripted", player="scripted", max_checks=2)
    p = subprocess.run([sys.executable, "-m", "vespasian.ops.supervisor", str(rd)], cwd=ROOT, capture_output=True,
                       text=True, timeout=300)
    assert p.returncode == 0, p.stderr[-3000:]
    ev = [json.loads(x)["event"] for x in (rd / "supervisor.jsonl").read_text().splitlines()]
    assert ev == ["start", "exit"]
    assert json.loads((rd / "league.json").read_text())["state"]["checks"] == 2


# ---------------------------------------------------------------------------------------------------- 7.2d
def test_7_2d_metric_steps_continue_without_a_gap_across_a_kill(tmp_path):
    from vespasian.ops import monitor, procs

    rd = tmp_path / "run"
    _cfg(rd, k_updates=5, trainer="scripted", player="scripted", max_checks=10,
         gate_script={"2": 0.6, "4": 0.6}, scripted={"update_sleep_s": 0.05})
    p = subprocess.Popen([sys.executable, "-m", "vespasian.ops.run", str(rd)], cwd=ROOT, start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 240
        while True:
            hb = procs.read_heartbeat(rd / "heartbeat.json") or {}
            if int(hb.get("updates") or 0) >= 23 and hb.get("pid") == p.pid:
                break
            assert p.poll() is None, "the run ended before the kill"
            assert time.monotonic() < deadline, "the run did not reach 23 updates"
            time.sleep(0.02)
        os.killpg(p.pid, signal.SIGKILL)              # this test's own child's process group
    finally:
        if p.poll() is None:
            os.killpg(p.pid, signal.SIGKILL)
        p.wait()
    killed_session = hb["session"]
    assert _go(rd) == 0
    for series in ("losses", "opp_pred_accuracy"):
        rows = monitor.read_series(rd, series)
        steps = [r["step"] for r in rows]
        assert steps == list(range(1, 51)), (series, steps)
        assert monitor.gaps(rows, kind="step") == []
        logged = [json.loads(x) for x in (rd / "metrics" / f"{series}.jsonl").read_text().splitlines() if x.strip()]
        sessions = {x["session"] for x in logged}
        assert len(sessions) == 2 and killed_session in sessions
        # the resumed session starts right after the checkpoint it resumed from: its first step follows a step the
        # killed session logged, so nothing is missing between the two
        first_new = min(x["step"] for x in logged if x["session"] != killed_session)
        assert first_new - 1 in {x["step"] for x in logged if x["session"] == killed_session} or first_new == 1


# ---------------------------------------------------------------------------------------------------- 7.8c
def test_7_8c_start_record_and_heartbeat_and_roles(tmp_path):
    from vespasian.config import FROZEN
    from vespasian.ops import procs

    rd = tmp_path / "run"
    _cfg(rd, trainer="scripted", player="scripted", max_checks=2)
    assert _go(rd) == 0
    rec = json.loads((rd / "start-record.json").read_text())
    assert rec["equal"] is True and rec["mismatches"] == []
    for k in ("workers", "transport", "operating_point"):
        assert rec["actual"][k] == FROZEN[k]
    hb = procs.read_heartbeat(rd / "heartbeat.json")
    assert hb["phase"] == "stopped" and hb["updates"] == 4
    roles = json.loads((rd / "roles.json").read_text())
    for r in ("inference", "trainer", "gate_runner"):
        assert roles[r] == [os.getpid()]
    pids = [json.loads(x) for x in (rd / "pids.jsonl").read_text().splitlines()]
    assert any(x["pid"] == os.getpid() for x in pids)
