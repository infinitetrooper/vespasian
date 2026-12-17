"""Heartbeat, process roles and the "is this a process we started?" guard used before every kill (7.3)
(vespasian/ops/procs.py). Part B. Written before the code.

Interface:
    procs.EXIT_OK = 0, procs.EXIT_STOP = 3
    procs.ROLES = thresholds7 "7.3" roles ("node_worker", "inference", "trainer", "gate_runner")
    procs.Heartbeat(path, session, clock=time.time)
        .beat(phase, **fields) atomically writes {"pid": os.getpid(), "session", "time", "phase", **fields}
        phases: "start", "train", "gate", "paused", "stopped"
    procs.read_heartbeat(path) -> dict | None   (None when missing; never a half-written file)
    procs.Roles(path)  .set(role, pids) (atomic; an unknown role raises ValueError)  .read() -> {role: [pids]}
    procs.alive(pid) -> bool   False for a pid that does not exist and for a zombie (exited, not yet reaped)
    procs.ancestors(pid) -> [ppid, ppid's ppid, ...] up to 1 (from `ps -o ppid= -p <pid>`)
    procs.is_descendant(pid, ancestor) -> bool
    procs.NotOurs (RuntimeError)
    procs.kill_descendant(pid, ancestor, sig=signal.SIGKILL) -> None: raises NotOurs, sending nothing, unless pid is
        a live descendant of ancestor
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time

import pytest


def test_heartbeat_round_trip(tmp_path):
    from vespasian.ops import procs

    hb = procs.Heartbeat(tmp_path / "heartbeat.json", session="s1", clock=lambda: 123.0)
    assert procs.read_heartbeat(tmp_path / "heartbeat.json") is None
    hb.beat("train", updates=5, eval_done=0)
    d = procs.read_heartbeat(tmp_path / "heartbeat.json")
    assert d == {"pid": os.getpid(), "session": "s1", "time": 123.0, "phase": "train", "updates": 5, "eval_done": 0}
    hb.beat("gate", updates=5, eval_done=3)
    assert procs.read_heartbeat(tmp_path / "heartbeat.json")["eval_done"] == 3
    assert not list(tmp_path.glob("*.tmp*"))
    with pytest.raises(ValueError):
        hb.beat("sleeping")


def test_roles(tmp_path):
    from vespasian.ops import procs

    r = procs.Roles(tmp_path / "roles.json")
    r.set("node_worker", [11, 12])
    r.set("trainer", [os.getpid()])
    got = r.read()
    assert got["node_worker"] == [11, 12] and got["trainer"] == [os.getpid()]
    assert set(procs.ROLES) == {"node_worker", "inference", "trainer", "gate_runner"}
    with pytest.raises(ValueError):
        r.set("helper", [1])
    assert json.loads((tmp_path / "roles.json").read_text())["node_worker"] == [11, 12]


def test_descendants_are_recognised_and_others_refused(tmp_path):
    from vespasian.ops import procs

    code = ("import subprocess, sys, time\n"
            "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
            "print(p.pid, flush=True)\n"
            "time.sleep(30)\n")
    child = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    grandchild = int(child.stdout.readline())
    # an orphan this test started: its parent exits at once, so it is re-parented away from us. Its output goes to
    # /dev/null: if it inherited the capture pipe, subprocess.run would wait for the orphan's 30 s sleep to end.
    orphan_starter = subprocess.run(
        [sys.executable, "-c", "import subprocess, sys; p = subprocess.Popen([sys.executable, '-c', "
                               "'import time; time.sleep(30)'], start_new_session=True, "
                               "stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); print(p.pid)"],
        capture_output=True, text=True, timeout=60)
    orphan = int(orphan_starter.stdout.strip())
    try:
        me = os.getpid()
        assert procs.alive(child.pid) and procs.alive(grandchild)
        assert procs.is_descendant(child.pid, me) and procs.is_descendant(grandchild, me)
        assert procs.is_descendant(grandchild, child.pid)
        assert not procs.is_descendant(os.getppid(), me)
        assert not procs.is_descendant(1, me)
        assert not procs.is_descendant(orphan, me)
        with pytest.raises(procs.NotOurs):
            procs.kill_descendant(orphan, me)
        assert procs.alive(orphan), "a refused kill sends nothing"
        procs.kill_descendant(grandchild, me)
        deadline = time.monotonic() + 10
        while procs.alive(grandchild) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not procs.alive(grandchild)
        assert child.pid in [child.pid] and procs.ancestors(child.pid)[0] == me
    finally:
        for pid in (orphan, grandchild):
            try:
                os.kill(pid, signal.SIGKILL)          # processes this test started, by their own pids
            except ProcessLookupError:
                pass
        child.kill()
        child.wait()
    assert not procs.is_descendant(999_999, os.getpid())


def test_alive_is_false_for_a_reaped_child():
    from vespasian.ops import procs

    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    assert not procs.alive(p.pid)
