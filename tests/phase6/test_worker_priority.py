"""Training's game workers on macOS run under `taskpolicy -c utility` (docs/decisions.md, 2026-12-27, amending B8).

  trainer5.worker_prefix() -> what goes in front of `node`: (taskpolicy's path, "-c", "utility") on macOS, () elsewhere and
      on a Mac without taskpolicy, which it says on stderr
  BridgeServer(..., worker_prefix=()) puts it there for every worker, a replacement included
Only Trainer5's own bridge gets one. taskpolicy itself is only on a Mac: the real runs here use `nice -n 0`, which also
becomes the program it starts, in the same process.
"""
from __future__ import annotations

import ast
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.phase2.test_bridge_match import Pol, Sched
from vespasian.bridge import server
from vespasian.config import run_config
from vespasian.league import trainer5

ROOT = Path(__file__).resolve().parents[2]
PREFIX = ("nice", "-n", "0")


# ---- what goes in front of node
def test_on_a_mac_it_is_the_utility_clamp(monkeypatch, tmp_path, capsys):
    tool = tmp_path / "taskpolicy"
    tool.write_text("#!/bin/sh\n")
    tool.chmod(0o755)
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setenv("PATH", str(tmp_path))
    assert trainer5.worker_prefix() == (str(tool), "-c", "utility")
    assert capsys.readouterr().err == ""


def test_on_a_mac_it_also_looks_where_macos_keeps_it(monkeypatch):
    looked = []
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setenv("PATH", "/somewhere")
    monkeypatch.setattr(shutil, "which", lambda name, path=None: looked.append((name, path.split(os.pathsep)))
                        or "/usr/sbin/taskpolicy")
    assert trainer5.worker_prefix() == ("/usr/sbin/taskpolicy", "-c", "utility")
    assert looked == [("taskpolicy", ["/somewhere", "/usr/sbin", "/usr/bin"])]


def test_a_mac_without_taskpolicy_trains_as_before_and_says_so(monkeypatch, capsys):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(shutil, "which", lambda name, path=None: None)
    assert trainer5.worker_prefix() == ()
    said = capsys.readouterr().err
    assert said.startswith("[workers] ") and "taskpolicy" in said and said.count("\n") == 1


def test_elsewhere_nothing_goes_in_front(monkeypatch, capsys):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(shutil, "which", lambda *a, **k: pytest.fail("looked for taskpolicy"))
    assert trainer5.worker_prefix() == () and capsys.readouterr().err == ""


# ---- the bridge's command line
def command(monkeypatch, **kw) -> list:
    """The command line of worker 0, which is not started."""
    seen = []
    with monkeypatch.context() as m:
        m.setattr(server.subprocess, "Popen", lambda argv, **k: seen.append(argv) or SimpleNamespace(pid=1))
        m.delenv("VESPASIAN_EVENT_SHORTCUT", raising=False)
        srv = server.BridgeServer(run_config(seed=1), **kw)
        srv.port = 4242
        srv._spawn(srv.slots[0])
    return seen[0]


def test_without_a_prefix_the_command_is_what_it_was(monkeypatch):
    cfg = ('{"mode": "play", "worker": 0, "gen": 0, "host": "127.0.0.1", "port": 4242, "seed": %d, "games": 32, '
           '"teams": 100, "statsEveryMs": 1000, "eventShortcut": "on"}' % server.worker_seed(1, 0, 0))
    assert command(monkeypatch) == ["node", str(ROOT / "engine/src/worker.js"), cfg]


def test_the_prefix_stands_before_node_and_changes_nothing_else(monkeypatch):
    assert command(monkeypatch, worker_prefix=PREFIX) == [*PREFIX, *command(monkeypatch)]


# ---- real workers
def ps(pid: int) -> str:
    return subprocess.run(["ps", "-ww", "-o", "args=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()


def is_worker(pid: int, gen: int) -> bool:
    """The process number is the worker's own, not that of a program that waits for it."""
    argv = ps(pid)
    return argv.startswith(f"node {server.WORKER_JS} ") and json.loads(argv.split(" ", 2)[2])["gen"] == gen


def test_games_are_played_to_the_end_and_a_killed_worker_is_replaced(monkeypatch, tmp_path):
    from vespasian.thin.teams import load_fixed_teams

    started, real = [], subprocess.Popen

    def popen(argv, **kw):
        started.append(argv)
        return real(argv, **kw)

    monkeypatch.setattr(server.subprocess, "Popen", popen)
    sched, pol = Sched([t["packed"] for t in load_fixed_teams()], [{"p1": "py", "p2": "py"}] * 24), Pol()
    srv = server.BridgeServer(run_config(seed=7), mode="match", batch_policy=pol, scheduler=sched, games_per_worker=1,
                              log_dir=tmp_path, worker_prefix=PREFIX)
    with srv:
        srv.wait_ready()
        assert all(is_worker(s.pid, 0) for s in srv.slots)
        srv.go()
        srv.run_until(lambda: srv.slots[3].open_games, timeout_s=60)
        first = srv.kill_worker(3)
        srv.run_until(lambda: len(sched.ended) == 24 and srv.slots[3].ready, timeout_s=240)
        slot = srv.slots[3]
        assert slot.gen == 1 and slot.pid != first and is_worker(slot.pid, 1)
        pids = [first, *srv.worker_pids()]
        procs = [s.proc for s in srv.slots]
    assert len(pids) == 9 and not any(ps(p) for p in pids)                     # none is left, and each ended by itself
    assert [p.returncode for p in procs] == [0] * 8
    ends = [e["reason"] for e in sched.ended]
    assert ends.count("crash") == 1 and all(r in ("win", "tie", "turncap", "crash") for r in ends)
    workers = [a for a in started if str(server.WORKER_JS) in a]
    assert len(workers) == 9 and all(a[:4] == [*PREFIX, "node"] for a in workers)
    assert (srv.c["deaths"], srv.c["respawns"]) == (1, 1)
    logs = {p.name for p in tmp_path.glob("*.stderr.log")}
    assert logs == {f"worker{i}.gen0.stderr.log" for i in range(8)} | {"worker3.gen1.stderr.log"}


# ---- who has a prefix
def test_the_trainer_starts_its_workers_with_it_after_every_pause(monkeypatch, tmp_path):
    """And the run's own search for its workers (ops/run.py, by "worker.js" on their command lines) finds them all."""
    from vespasian.league import model_api
    from vespasian.ops.run import Run
    from vespasian.train.ppo import PPOConfig

    asked = []
    monkeypatch.setattr(trainer5, "worker_prefix", lambda: asked.append(1) or PREFIX)
    tr = trainer5.Trainer5(tmp_path, 6071, model_config=model_api.tiny_config(), pool="top25", max_in_flight=4,
                           device="cpu", ppo=PPOConfig(lr=3e-4, entropy_coef=0.01, batch_size=96, gae_lambda=0.95))
    try:
        for _ in range(2):
            tr.resume()
            assert tr.srv.worker_prefix == PREFIX
            pids = tr.srv.worker_pids()
            assert len(pids) == 8 and all(is_worker(p, 0) for p in pids)
            assert Run._scan_workers(SimpleNamespace(_node_workers=[])) == sorted(pids)
            assert tr.train_updates(1)["updates"] == 1
            tr.pause()
            assert not any(ps(p) for p in pids)
    finally:
        tr.close()
    assert len(asked) == 1                                    # so a Mac without taskpolicy says it once, not at every pause


def test_no_other_bridge_has_one():
    """Self-tests, the soak, the team builder and the speed checks were not measured: they start their workers as before."""
    made = {}
    for p in sorted([*(ROOT / "vespasian").rglob("*.py"), *(ROOT / "showdown-live").rglob("*.py")]):
        if "node_modules" in p.parts:
            continue
        for n in ast.walk(ast.parse(p.read_text())):
            if isinstance(n, ast.Call) and getattr(n.func, "id", getattr(n.func, "attr", "")) == "BridgeServer":
                made.setdefault(p.relative_to(ROOT).as_posix(), []).append("worker_prefix" in {k.arg for k in n.keywords})
    assert made.pop("vespasian/league/trainer5.py") == [True]
    assert {"vespasian/league/play.py", "vespasian/v2/soak.py", "vespasian/teambuilder/games.py",
            "vespasian/bench/throughput.py"} <= set(made)
    assert not any(any(v) for v in made.values())
