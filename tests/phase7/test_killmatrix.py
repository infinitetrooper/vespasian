"""Check 7.3's harness: kill -9 of each process role in turn, the recovery time, and "an interrupted gate check
restarts from zero; no game is counted twice" (vespasian/ops/killmatrix.py). Part B. Written before the code.

Here it runs against a fake run (tests/phase7/fakerun7.py) under the real supervisor; the after step runs it against
the real run command (vespasian/ops/run.py) and `verify phase-7` runs the plan's 5 trials per role.

Interface:
    killmatrix.ROLES = thresholds7 "7.3" roles
    killmatrix.run_trial(role, run_dir, start, *, seed, timeout_s=300, settle=None) -> {"role", "killed_pid", "recovery_s", "ok",
            "session_before", "session_after", "leftover_pids", "error"}
        start() -> a Popen of the supervisor (the harness's own child; the caller builds the command)
        1. waits until the run is working: for "gate_runner" a heartbeat in phase "gate" with eval_done >= 1;
           otherwise a heartbeat in phase "train" whose updates advanced between two beats
        2. picks the target from roles.json[role] (node_worker: one chosen with random.Random(seed)); refuses
           (ok False, error) unless procs.is_descendant(target, supervisor pid)
        3. SIGKILL through procs.kill_descendant; the clock starts
        4. recovered: node_worker -> roles.json lists a node_worker pid that was not there at the kill and the
           heartbeat's updates + eval_done advanced after the kill; other roles -> a heartbeat from a new session in
           phase "train" or "gate" whose updates + eval_done advanced past that session's first heartbeat
        5. if settle is given, waits (within timeout_s) until settle(run_dir) is true (e.g. the replayed check has
           committed), then stops the supervisor (SIGTERM to its pid; it stops its run), waits for it, and lists every pid named in
           roles.json during the trial that is still alive (leftover_pids; must be empty)
        ok = recovered within timeout_s and no leftover pid (the 60 s mark is judged by judge())
    killmatrix.judge(trials, per_role=5, max_recovery_s=60) -> {"ok", "roles": {role: {"trials", "ok",
            "max_recovery_s"}}, "missing": [roles with fewer than per_role trials]}
    killmatrix.gate_integrity(run_dir) -> {"ok", "checks", "double_counted", "mismatched", "eval_games_ok"}
        for every committed check in league.json: the games.jsonl gate lines with its (check, session, attempt) are,
        per opponent, exactly game indices 0..n-1 once each, n = the recorded games; lines of other attempts are
        never counted; league.json's eval_games["gate"] equals the sum over committed checks
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FAKE = ROOT / "tests" / "phase7" / "fakerun7.py"

LAUNCHER = """
import json, sys
from pathlib import Path
from vespasian.ops import supervisor
run_dir = Path(sys.argv[1])
def alert(kind, message, **data):
    d = run_dir / "alerts"; d.mkdir(exist_ok=True)
    (d / f"alert-{kind}.json").write_text(json.dumps({"kind": kind, "message": message}))
sup = supervisor.Supervisor([sys.executable, sys.argv[2], str(run_dir)], run_dir, alert=alert,
                            backoff_s=(0.5, 1, 2, 4, 6))
sys.exit(sup.run())
"""


def _start(run_dir):
    def start():
        return subprocess.Popen([sys.executable, "-c", LAUNCHER, str(run_dir), str(FAKE)], cwd=ROOT,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return start


@pytest.mark.parametrize("role", ["node_worker", "inference", "trainer", "gate_runner"])
def test_each_role_is_killed_and_the_run_recovers(tmp_path, role):
    from vespasian.ops import killmatrix

    run_dir = tmp_path / "run"
    r = killmatrix.run_trial(role, run_dir, _start(run_dir), seed=3, timeout_s=120)
    assert r["ok"], r
    assert r["recovery_s"] < 60 and r["leftover_pids"] == []
    if role == "node_worker":
        assert r["session_after"] == r["session_before"]
    else:
        assert r["session_after"] != r["session_before"]


def test_a_gate_check_interrupted_by_a_kill_restarts_from_zero_and_counts_once(tmp_path):
    from vespasian.ops import killmatrix

    run_dir = tmp_path / "run"
    def replayed_and_committed(rd):
        p = Path(rd) / "league.json"
        return p.exists() and any(c["attempt"] > 1 for c in json.loads(p.read_text())["checks"])

    r = killmatrix.run_trial("gate_runner", run_dir, _start(run_dir), seed=4, timeout_s=120,
                             settle=replayed_and_committed)
    assert r["ok"], r
    g = killmatrix.gate_integrity(run_dir)
    assert g["double_counted"] == 0 and g["mismatched"] == [] and g["eval_games_ok"], g
    lines = [json.loads(x) for x in (run_dir / "games.jsonl").read_text().splitlines()]
    league = json.loads((run_dir / "league.json").read_text())
    attempts = {(x["check"], x["attempt"]) for x in lines}
    replayed = [c for c in league["checks"] if c["attempt"] > 1]
    assert replayed, "the killed check was replayed with a new attempt"
    for c in replayed:
        assert (c["check"], c["attempt"] - 1) in attempts      # the interrupted attempt's games stay in the log...
        mine = [x for x in lines if x["check"] == c["check"] and x["attempt"] == c["attempt"]]
        assert sorted(x["game"] for x in mine) == list(range(20))  # ...but only the committed attempt counts


def test_gate_integrity_catches_a_double_count(tmp_path):
    from vespasian.ops import killmatrix

    rd = tmp_path
    (rd / "league.json").write_text(json.dumps({
        "checks": [{"check": 1, "session": "s", "attempt": 2, "vs_best": {"opponent": 0, "games": 2}, "vs_older": []}],
        "eval_games": {"gate": 2}}))
    lines = [{"check": 1, "session": "s", "attempt": 1, "purpose": "gate", "b": "I0", "game": 0},
             {"check": 1, "session": "s", "attempt": 2, "purpose": "gate", "b": "I0", "game": 0},
             {"check": 1, "session": "s", "attempt": 2, "purpose": "gate", "b": "I0", "game": 1}]
    (rd / "games.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines))
    assert killmatrix.gate_integrity(rd)["ok"] is True
    with open(rd / "games.jsonl", "a") as fh:
        fh.write(json.dumps(lines[2]) + "\n")
    g = killmatrix.gate_integrity(rd)
    assert g["ok"] is False and g["double_counted"] == 1
    (rd / "league.json").write_text(json.dumps({
        "checks": [{"check": 1, "session": "s", "attempt": 2, "vs_best": {"opponent": 0, "games": 2}, "vs_older": []}],
        "eval_games": {"gate": 4}}))
    (rd / "games.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines))
    assert killmatrix.gate_integrity(rd)["eval_games_ok"] is False


def test_judge_needs_every_role_five_times_within_60_s():
    from vespasian.ops import killmatrix

    ok = [{"role": r, "ok": True, "recovery_s": 10.0} for r in killmatrix.ROLES for _ in range(5)]
    assert killmatrix.judge(ok)["ok"] is True
    slow = ok[:-1] + [{"role": "gate_runner", "ok": True, "recovery_s": 60.5}]
    j = killmatrix.judge(slow)
    assert j["ok"] is False and j["roles"]["gate_runner"]["ok"] is False
    short = [t for t in ok if not (t["role"] == "trainer")][:]
    j = killmatrix.judge(short)
    assert j["ok"] is False and j["missing"] == ["trainer"]
    failed = ok[:-1] + [{"role": "gate_runner", "ok": False, "recovery_s": None}]
    assert killmatrix.judge(failed)["ok"] is False


def test_gate_integrity_flags_a_game_against_an_opponent_the_record_does_not_name(tmp_path):
    from vespasian.ops import killmatrix

    (tmp_path / "league.json").write_text(json.dumps({
        "checks": [{"check": 1, "session": "s", "attempt": 1, "vs_best": {"opponent": 0, "games": 1}, "vs_older": []}],
        "eval_games": {"gate": 1}}))
    lines = [{"check": 1, "session": "s", "attempt": 1, "purpose": "gate", "b": "I0", "game": 0},
             {"check": 1, "session": "s", "attempt": 1, "purpose": "gate", "b": "V7", "game": 0}]
    (tmp_path / "games.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines))
    g = killmatrix.gate_integrity(tmp_path)
    assert g["ok"] is False and g["mismatched"] == [1] and g["double_counted"] == 0


def test_a_kill_is_refused_for_a_process_outside_the_harness(tmp_path):
    """The harness's only kill path refuses the test runner's own parent (never ours to kill) and sends nothing."""
    import os

    from vespasian.ops import procs

    with pytest.raises(procs.NotOurs):
        procs.kill_descendant(os.getppid(), os.getpid())
