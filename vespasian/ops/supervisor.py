"""The supervisor: starts the run, restarts it after a crash with back-off, and stops with an alert after 5 crashes
in 10 minutes (check 7.4, A11).

How it behaves (docs/verification/phase-7.md, reading 3):
  - the run is started in its own process group (start_new_session=True: its pid is its group id), so the run and
    everything it starts can be cleaned up together; after every exit the supervisor kills what is left of that one
    group, and nothing else;
  - exit 0 (finished) and exit 3 (stopped on purpose: plateau, disk pause, a stop alert, a refused configuration)
    are never restarted; any other exit code, or death by a signal, is a crash;
  - after a crash it waits 5, 10, 20, 40, then 60 s (capped), indexed by the number of crashes inside the last
    10 minutes, then starts the run again;
  - a run whose heartbeat shows no progress for 20 minutes (no update, decision, or self-test game, no other phase) is killed and
    counts as a crash. A process of it that was killed while it held a lock leaves the others waiting for ever, alive;
  - at the 5th crash inside 10 minutes it writes one "crash_loop" alert (through the alert callable it is given; the
    run command binds it to the alert files) and exits with EXIT_CRASH_LOOP (5), without restarting;
  - stop() (and SIGTERM / SIGINT to the supervisor, when run() is in the main thread) sends SIGTERM to the run's
    group, then SIGKILL after a grace period; run() then returns 0.
Every event is kept in .events and appended to run_dir/supervisor.jsonl.

The command line (`python -m vespasian.ops.supervisor RUN_DIR`) is added by the run step, which also binds the
alert callable to the run's alert folder. For a pinned run (ops/pin.py) it goes on as the supervisor of the run's own
copy of the code, wherever it was started from, so every restart runs the launched commit.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from vespasian.ops import procs
from vespasian.verify.thresholds7 import THRESHOLDS

BACKOFF_S = tuple(THRESHOLDS["7.4"]["backoff_s"])
WINDOW_S = THRESHOLDS["7.4"]["window_s"]
MAX_CRASHES = THRESHOLDS["7.4"]["max_crashes"]
EXIT_CRASH_LOOP = 5
DEFAULT_GRACE_S = 60.0
STALL_S = 1200.0              # a start takes about 3 minutes, an update seconds
STALL_POLL_S = 10.0
PROGRESS = ("pid", "phase", "updates", "decisions", "eval_done", "checks")


def default_launch(argv, env=None):
    """The run in its own session and process group (pgid = pid)."""
    return subprocess.Popen(list(argv), env=env, start_new_session=True)


class Supervisor:
    def __init__(self, argv, run_dir, *, alert, env=None, clock=time.monotonic, sleep=None,
                 backoff_s=BACKOFF_S, window_s=WINDOW_S, max_crashes=MAX_CRASHES, launch=None, killpg=os.killpg,
                 stall_s=STALL_S, stall_poll_s=STALL_POLL_S):
        if not backoff_s:
            raise ValueError("backoff_s needs at least one value")
        self.argv = list(argv)
        self.run_dir = Path(run_dir)
        self.alert = alert
        self.env = env
        self.clock = clock
        self._wake = threading.Event()
        self.sleep = sleep if sleep is not None else self._wake.wait
        self.backoff_s = tuple(backoff_s)
        self.window_s = float(window_s)
        self.max_crashes = int(max_crashes)
        self.launch = launch if launch is not None else default_launch
        self.killpg = killpg
        self.stall_s = float(stall_s)
        self.stall_poll_s = float(stall_poll_s)
        self.events: list = []
        self.crash_times: list = []
        self.child = None
        self._lock = threading.Lock()
        self._stopping = False
        self._timer = None

    # ---- events ---------------------------------------------------------------------------------------------
    def _event(self, event: str, **fields) -> dict:
        e = {"event": event, "time": float(self.clock()), "wall": time.time(), "pid": None, "code": None,
             "delay_s": None, "crashes_in_window": None}
        e.update(fields)
        self.events.append(e)
        try:
            self.run_dir.mkdir(parents=True, exist_ok=True)
            with open(self.run_dir / "supervisor.jsonl", "a") as fh:
                fh.write(json.dumps(e) + "\n")
                fh.flush()
        except OSError:
            pass                            # the in-memory list still has it; a full disk must not crash this
        return e

    def _kill_group(self, pgid: int, sig) -> None:
        try:
            self.killpg(int(pgid), sig)
        except (ProcessLookupError, PermissionError):
            pass                            # the group is already empty

    # ---- stopping -------------------------------------------------------------------------------------------
    def stop(self, grace_s: float = DEFAULT_GRACE_S) -> None:
        """SIGTERM to the run's group, SIGKILL after grace_s if the run has not exited; run() then returns 0."""
        with self._lock:
            self._stopping = True
            child = self.child
            if child is not None and child.poll() is None:
                self._kill_group(child.pid, signal.SIGTERM)
                if self._timer is None:
                    self._timer = threading.Timer(float(grace_s), self._force, args=(child,))
                    self._timer.daemon = True
                    self._timer.start()
        self._wake.set()

    def _force(self, child) -> None:
        with self._lock:
            if child is self.child and child.poll() is None:
                self._kill_group(child.pid, signal.SIGKILL)

    def _handle_signal(self, signum, frame) -> None:
        self.stop()

    def _progress(self):
        """What moves while the run works. The heartbeat's own time does not count: a thread writes it, also when the rest stands still."""
        try:
            h = json.loads((self.run_dir / "heartbeat.json").read_text())
            return tuple(h.get(k) for k in PROGRESS)
        except (OSError, ValueError, AttributeError):
            return None

    def _free_ring(self) -> None:
        """The shared memory of a run that was killed (1.2 GB for V3) stays taken until someone removes it by name."""
        from vespasian.selfplay import ring

        try:
            if name := ring.remove_stale(self.run_dir / "trainer" / "ring.json"):
                self._event("memory_freed", name=name)
        except OSError as e:
            self._event("memory_not_freed", error=repr(e))

    def _wait(self, child) -> int:
        """The run's exit code; a run that stands still is killed first."""
        last, since = self._progress(), float(self.clock())
        while True:
            try:
                return child.wait(timeout=self.stall_poll_s)
            except subprocess.TimeoutExpired:
                pass
            seen, now = self._progress(), float(self.clock())
            if seen is not None and seen != last:
                last, since = seen, now
            elif now - since >= self.stall_s:
                self._event("stalled", pid=child.pid, last=last, seconds=now - since)
                self._kill_group(child.pid, signal.SIGKILL)
                return child.wait()

    # ---- the loop -------------------------------------------------------------------------------------------
    def run(self) -> int:
        installed = {}
        if threading.current_thread() is threading.main_thread():
            for s in (signal.SIGTERM, signal.SIGINT):
                installed[s] = signal.signal(s, self._handle_signal)
        try:
            return self._run()
        finally:
            for s, h in installed.items():
                signal.signal(s, h)
            if self._timer is not None:
                self._timer.cancel()

    def _run(self) -> int:
        while True:
            with self._lock:
                if self._stopping:
                    self._event("stopped")
                    return procs.EXIT_OK
                child = self.launch(self.argv, self.env)
                self.child = child
            self._event("start", pid=child.pid)
            code = self._wait(child)
            self._kill_group(child.pid, signal.SIGKILL)       # anything the run left in its own group
            self._free_ring()
            with self._lock:
                stopping = self._stopping
                if self._timer is not None:
                    self._timer.cancel()
                    self._timer = None
            if stopping:
                self._event("exit", pid=child.pid, code=code)
                self._event("stopped", pid=child.pid, code=code)
                return procs.EXIT_OK
            if code in (procs.EXIT_OK, procs.EXIT_STOP):
                self._event("exit", pid=child.pid, code=code)
                return int(code)
            now = float(self.clock())
            self.crash_times.append(now)
            recent = [t for t in self.crash_times if now - t <= self.window_s]
            n = len(recent)
            self._event("crash", pid=child.pid, code=code, crashes_in_window=n)
            if n >= self.max_crashes:
                self._event("crash_loop", pid=child.pid, code=code, crashes_in_window=n)
                msg = (f"the run crashed {n} times within {self.window_s:g} s (last exit code {code}); "
                       f"the supervisor stopped and will not restart it")
                try:
                    self.alert("crash_loop", msg, crashes=n, window_s=self.window_s, last_code=code,
                               argv=self.argv)
                except Exception as e:                       # noqa: BLE001  (recorded, never silent)
                    self._event("alert_failed", pid=child.pid, code=code, error=repr(e))
                return EXIT_CRASH_LOOP
            delay = self.backoff_s[min(n, len(self.backoff_s)) - 1]
            self._event("restart", pid=child.pid, code=code, delay_s=delay, crashes_in_window=n)
            self.sleep(delay)


# ---------------------------------------------------------------------------------------------- command line
ROOT = Path(__file__).resolve().parents[2]


def build(run_dir, *, python: str = sys.executable, run_args=(), **kw) -> Supervisor:
    """The supervisor of one run folder: it starts `python -m vespasian.ops.run RUN_DIR [run_args...]` (from the
    project folder, in the run's own process group) and writes its alerts as files in RUN_DIR/alerts (7.5a).
    run_args: verify's run limits (--witness, --max-checks N, ...), passed to every run it starts (the Phase 9
    soak); the final run passes none."""
    from vespasian.ops import alerts, pin

    rd = Path(run_dir)

    def alert(kind, message, **data):
        return alerts.write_alert(rd / "alerts", kind, message, **data)

    def launch(argv, env=None):
        # a pinned run still works in the project folder: its records may name files relative to it (`runs/final/...`)
        if pin.project_root(ROOT) != ROOT:
            env = pin.environment(ROOT)
        return subprocess.Popen(list(argv), env=env, cwd=str(pin.project_root(ROOT)), start_new_session=True)

    kw.setdefault("launch", launch)
    return Supervisor([python, "-m", "vespasian.ops.run", str(rd), *[str(x) for x in run_args]], rd, alert=alert, **kw)


def parse_args(argv) -> tuple:
    """`RUN_DIR [-- RUN_ARGS...]` -> (run_dir, [run args])."""
    argv = list(argv)
    if "--" in argv:
        i = argv.index("--")
        head, tail = argv[:i], argv[i + 1:]
    else:
        head, tail = argv, []
    import argparse

    ap = argparse.ArgumentParser(prog="python -m vespasian.ops.supervisor",
                                 description="start a run, restart it after a crash with back-off, stop with an alert "
                                             "file after 5 crashes in 10 minutes (anything after -- goes to every run "
                                             "it starts)")
    ap.add_argument("run_dir")
    a = ap.parse_args(head)
    return a.run_dir, tail


def main(argv=None) -> int:
    from vespasian.ops import pin

    run_dir, run_args = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        pin.hand_over(run_dir, "vespasian.ops.supervisor", [run_dir, "--", *run_args], verify=True)
    except pin.PinError as e:
        print(f"refused: {e}", file=sys.stderr)
        return procs.EXIT_STOP
    return build(run_dir, run_args=run_args).run()


if __name__ == "__main__":
    sys.exit(main())
