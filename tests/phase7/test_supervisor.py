"""Check 7.4: the supervisor restarts with back-off and stops with an alert after 5 crashes in 10 minutes
(vespasian/ops/supervisor.py). Part B. Written before the code.

Interface:
    supervisor.BACKOFF_S, WINDOW_S, MAX_CRASHES     from thresholds7 "7.4" ((5, 10, 20, 40, 60), 600, 5)
    supervisor.EXIT_CRASH_LOOP = 5                  the supervisor's own exit code after a crash loop
    procs.EXIT_OK = 0, procs.EXIT_STOP = 3          the run's exit codes (0 finished; 3 stopped on purpose)
    supervisor.Supervisor(argv, run_dir, *, alert, env=None, clock=time.monotonic, sleep=time.sleep,
                          backoff_s=BACKOFF_S, window_s=WINDOW_S, max_crashes=MAX_CRASHES, launch=None,
                          killpg=os.killpg)
        alert(kind, message, **data): how a crash loop is reported (the after step passes alerts.write_alert bound to
            run_dir/alerts; this part never imports alerts.py)
        launch(argv, env) -> a Popen-like object (pid, wait(), poll(), returncode); default: subprocess.Popen with
            start_new_session=True, so the run and everything it starts share one process group (pgid = pid)
        .run() -> exit code
            starts the child; when it exits: killpg(child pid, SIGKILL) removes anything left in its group (only that
            group); exit 0 -> returns 0 (no restart); exit 3 (EXIT_STOP) -> returns 3 (no restart, no alert: the run
            wrote its own); anything else (a non-zero code or a signal) is a crash: its time (clock) is recorded; if
            the crashes inside the last window_s number max_crashes, alert("crash_loop", ...) is called once and
            run() returns EXIT_CRASH_LOOP without restarting; otherwise sleep(backoff_s[n - 1]) (n = crashes inside
            the window, capped at the last value) and start again.
            When called in the main thread it handles SIGTERM / SIGINT by calling stop().
        .stop(grace_s=60) the child's group gets SIGTERM, then SIGKILL after grace_s; run() then returns 0
        .events   [{"event": "start" | "exit" | "crash" | "restart" | "crash_loop" | "stopped", "time", "pid",
                    "code", "delay_s", "crashes_in_window"}]; each also appended to run_dir/supervisor.jsonl
"""
from __future__ import annotations

import json
import os
import signal
import sys
import threading
import time

import pytest


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class FakeProc:
    def __init__(self, pid, code, clock, runs_s):
        self.pid, self._code, self.clock, self.runs_s = pid, code, clock, runs_s
        self.returncode = None

    def wait(self, timeout=None):
        self.clock.t += self.runs_s
        self.returncode = self._code
        return self._code

    def poll(self):
        return self.returncode


class Launcher:
    def __init__(self, codes, clock, runs_s=1.0):
        self.codes, self.clock, self.runs_s = list(codes), clock, runs_s
        self.started = []

    def __call__(self, argv, env=None):
        pid = 90_000 + len(self.started)
        self.started.append(pid)
        return FakeProc(pid, self.codes.pop(0), self.clock, self.runs_s)


def _sup(tmp_path, codes, runs_s=1.0):
    from vespasian.ops import supervisor

    clock = Clock()
    sleeps, alerts, killed = [], [], []

    def sleep(s):
        sleeps.append(s)
        clock.t += s

    launch = Launcher(codes, clock, runs_s)
    sup = supervisor.Supervisor(["run"], tmp_path, alert=lambda kind, message, **d: alerts.append((kind, message, d)),
                                clock=clock, sleep=sleep, launch=launch,
                                killpg=lambda pgid, sig: killed.append((pgid, sig)))
    return sup, launch, sleeps, alerts, killed


def test_back_off_then_stop_after_5_crashes_in_10_minutes(tmp_path):
    from vespasian.ops import supervisor

    sup, launch, sleeps, alerts, killed = _sup(tmp_path, [1, 1, 1, 1, 1, 0])
    assert sup.run() == supervisor.EXIT_CRASH_LOOP
    assert sleeps == [5, 10, 20, 40]
    assert len(launch.started) == 5
    assert len(alerts) == 1 and alerts[0][0] == "crash_loop"
    assert [k[0] for k in killed] == launch.started and all(k[1] == signal.SIGKILL for k in killed)
    lines = [json.loads(x) for x in (tmp_path / "supervisor.jsonl").read_text().splitlines()]
    assert [e["event"] for e in lines].count("crash") == 5 and lines[-1]["event"] == "crash_loop"


def test_crashes_spread_over_more_than_10_minutes_do_not_stop_it(tmp_path):
    sup, launch, sleeps, alerts, _ = _sup(tmp_path, [1, 1, 1, 1, 1, 1, 0], runs_s=200.0)
    assert sup.run() == 0
    assert alerts == [] and len(launch.started) == 7
    assert max(sleeps) <= 20


def test_a_signal_death_is_a_crash(tmp_path):
    sup, launch, sleeps, alerts, _ = _sup(tmp_path, [-9, 0])
    assert sup.run() == 0 and sleeps == [5] and len(launch.started) == 2


def test_a_finished_or_stopped_run_is_not_restarted(tmp_path):
    from vespasian.ops import procs

    sup, launch, sleeps, alerts, _ = _sup(tmp_path, [0])
    assert sup.run() == procs.EXIT_OK and len(launch.started) == 1 and sleeps == []
    sup, launch, sleeps, alerts, _ = _sup(tmp_path / "b", [procs.EXIT_STOP])
    assert sup.run() == procs.EXIT_STOP and len(launch.started) == 1 and sleeps == [] and alerts == []


def test_the_back_off_is_capped_at_its_last_value(tmp_path):
    from vespasian.ops import supervisor

    clock = Clock()
    sleeps = []

    def sleep(s):
        sleeps.append(s)
        clock.t += s

    launch = Launcher([1] * 8 + [0], clock, runs_s=1.0)
    sup = supervisor.Supervisor(["run"], tmp_path, alert=lambda *a, **k: None, clock=clock, sleep=sleep,
                                launch=launch, killpg=lambda *a: None, max_crashes=100)
    assert sup.run() == 0
    assert sleeps == [5, 10, 20, 40, 60, 60, 60, 60]


def test_a_real_crashing_child_and_its_own_children_are_cleaned_up(tmp_path):
    """A deliberately crashing child (it starts a grandchild that would sleep 60 s, then exits 1): 5 crashes in
    10 minutes -> the supervisor stops and the alert is written; every grandchild is gone afterwards (its process
    group was killed). The back-off is scaled down so the test takes seconds."""
    from vespasian.ops import supervisor

    pidfile = tmp_path / "grandchildren.txt"
    code = ("import subprocess, sys, time\n"
            "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
            "open(sys.argv[1], 'a').write(f'{p.pid}\\n')\n"
            "time.sleep(0.2)\n"
            "sys.exit(1)\n")
    written = []

    def alert(kind, message, **data):
        p = tmp_path / "alerts" / f"alert-{kind}.json"
        p.parent.mkdir(exist_ok=True)
        p.write_text(json.dumps({"kind": kind, "message": message}))
        written.append(p)

    sup = supervisor.Supervisor([sys.executable, "-c", code, str(pidfile)], tmp_path, alert=alert,
                                backoff_s=(0.05, 0.1, 0.2, 0.4, 0.6))
    t0 = time.monotonic()
    assert sup.run() == supervisor.EXIT_CRASH_LOOP
    assert time.monotonic() - t0 < 60
    assert [p.name for p in written] == ["alert-crash_loop.json"]
    pids = [int(x) for x in pidfile.read_text().split()]
    assert len(pids) == 5
    time.sleep(0.5)
    for pid in pids:
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)                     # probing (signal 0) a process this test started


def test_stop_ends_a_running_child_and_returns_zero(tmp_path):
    from vespasian.ops import supervisor

    sup = supervisor.Supervisor([sys.executable, "-c", "import time; time.sleep(120)"], tmp_path,
                                alert=lambda *a, **k: None)
    out = {}
    th = threading.Thread(target=lambda: out.setdefault("code", sup.run()))
    th.start()
    deadline = time.monotonic() + 30
    while not any(e["event"] == "start" for e in sup.events) and time.monotonic() < deadline:
        time.sleep(0.05)
    child = [e["pid"] for e in sup.events if e["event"] == "start"][0]
    sup.stop(grace_s=5)
    th.join(timeout=30)
    assert out.get("code") == 0
    with pytest.raises(ProcessLookupError):
        os.kill(child, 0)
    assert sup.events[-1]["event"] == "stopped"


def test_the_supervisor_never_signals_outside_its_child_group(tmp_path):
    """Every killpg the supervisor makes names the pid of a child it launched (its own process group)."""
    sup, launch, _, _, killed = _sup(tmp_path, [1, 1, 0])
    sup.run()
    assert {k[0] for k in killed} <= set(launch.started)


def test_stop_during_the_back_off_wait_ends_without_another_start(tmp_path):
    """A stop that arrives while the supervisor waits to restart a crashed run ends it at once: no new start."""
    from vespasian.ops import supervisor

    sup = supervisor.Supervisor([sys.executable, "-c", "import sys; sys.exit(1)"], tmp_path,
                                alert=lambda *a, **k: None, backoff_s=(30,))
    out = {}
    th = threading.Thread(target=lambda: out.setdefault("code", sup.run()))
    th.start()
    deadline = time.monotonic() + 30
    while not any(e["event"] == "restart" for e in sup.events) and time.monotonic() < deadline:
        time.sleep(0.05)
    t0 = time.monotonic()
    sup.stop(grace_s=5)
    th.join(timeout=20)
    assert out.get("code") == 0 and time.monotonic() - t0 < 10
    assert [e["event"] for e in sup.events].count("start") == 1 and sup.events[-1]["event"] == "stopped"


STANDS_STILL = """
import json, os, pathlib, sys, time
d = pathlib.Path(sys.argv[1]); first = not (d / "ran").exists(); (d / "ran").touch()
for i in range(1000):
    if not first and i == 25: sys.exit(0)                       # the second start works, longer than the limit, and ends
    h = {"pid": os.getpid(), "phase": "train", "updates": min(i, 5) if first else i, "time": time.time()}
    (d / "h.tmp").write_text(json.dumps(h)); os.replace(d / "h.tmp", d / "heartbeat.json")
    time.sleep(0.1)
"""


def test_a_run_that_stands_still_while_its_heartbeat_goes_on_is_killed_and_started_again(tmp_path):
    from vespasian.ops import supervisor

    sup = supervisor.Supervisor([sys.executable, "-c", STANDS_STILL, str(tmp_path)], tmp_path, alert=lambda *a, **k: None,
                                backoff_s=(0.01,), stall_s=1.5, stall_poll_s=0.1)
    assert sup.run() == 0
    assert [e["event"] for e in sup.events] == ["start", "stalled", "crash", "restart", "start", "exit"]
    assert sup.events[1]["last"][2] == 5 and sup.events[2]["code"] == -signal.SIGKILL


def test_the_shared_memory_of_a_killed_run_is_freed_at_once(tmp_path):
    from multiprocessing import shared_memory

    from vespasian.ops import supervisor

    code = ("import json, os, pathlib, signal, sys\nfrom multiprocessing import shared_memory\n"
            "d = pathlib.Path(sys.argv[1]) / 'trainer'\n"
            "if d.exists(): sys.exit(0)\n"
            "d.mkdir(); s = shared_memory.SharedMemory(create=True, size=1 << 20)\n"
            "(d / 'ring.json').write_text(json.dumps({'name': s.name}))\n"
            "os.killpg(0, signal.SIGKILL)\n")
    sup = supervisor.Supervisor([sys.executable, "-c", code, str(tmp_path)], tmp_path, alert=lambda *a, **k: None, backoff_s=(0.01,))
    assert sup.run() == 0
    assert [e["event"] for e in sup.events] == ["start", "memory_freed", "crash", "restart", "start", "exit"]
    with pytest.raises(FileNotFoundError):
        shared_memory.SharedMemory(name=sup.events[1]["name"], track=False)
