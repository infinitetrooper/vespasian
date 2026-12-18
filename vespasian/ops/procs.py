"""Heartbeat, process roles and the "is this a process we started?" guard used before every kill (check 7.3).

A long training run is several processes: the run's main process (with Phase 5's trainer it is the inference process,
where the actor answers every training decision, and the gate runner), the learner's own process (the trainer) and
the Node workers. This module holds the small pieces the
supervisor, the kill matrix and `status` share:

  - the exit codes of the run command: 0 finished, 3 stopped on purpose (never restarted), anything else a crash;
  - heartbeat.json: the run says "I am alive, in this phase, at this many updates" (written atomically, so a reader
    never sees half a file);
  - roles.json: which pids play which role (written atomically);
  - alive / ancestors / is_descendant: questions about processes, answered from `ps`;
  - kill_descendant: the only way the kill matrix kills anything. It refuses (raising NotOurs, sending nothing)
    unless the target is a live process that descends from the given ancestor (the harness's own child), so a test
    can never hit a process it did not start (Phase 3's formal run, other agents' processes).
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import time
from pathlib import Path

from vespasian.verify.thresholds7 import THRESHOLDS

EXIT_OK = 0
EXIT_STOP = 3
ROLES = tuple(THRESHOLDS["7.3"]["roles"])
PHASES = ("start", "train", "gate", "paused", "stopped")


class NotOurs(RuntimeError):
    """A kill was asked for a process that is not a live descendant of the given ancestor; nothing was sent."""


def atomic_json(path, obj) -> Path:
    """Write obj as JSON to path through a temporary file in the same folder, flush, fsync and rename."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp{os.getpid()}")
    try:
        with open(tmp, "w") as fh:
            json.dump(obj, fh)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise
    return path


def _read_json(path):
    try:
        return json.loads(Path(path).read_text())
    except FileNotFoundError:
        return None
    except json.JSONDecodeError:
        return None          # cannot happen with atomic writers; treated as "no file yet"


class Heartbeat:
    """heartbeat.json: {"pid", "session", "time", "phase", **fields}, rewritten atomically on every beat."""

    def __init__(self, path, session: str, clock=time.time):
        self.path = Path(path)
        self.session = str(session)
        self.clock = clock

    def beat(self, phase: str, **fields) -> dict:
        if phase not in PHASES:
            raise ValueError(f"unknown heartbeat phase {phase!r} (one of {PHASES})")
        d = {"pid": os.getpid(), "session": self.session, "time": float(self.clock()), "phase": phase, **fields}
        atomic_json(self.path, d)
        return d


def read_heartbeat(path) -> dict | None:
    return _read_json(path)


class Roles:
    """roles.json: {"node_worker": [pids], "inference": [pid], "trainer": [pid], "gate_runner": [pid], "time"}."""

    def __init__(self, path, clock=time.time):
        self.path = Path(path)
        self.clock = clock

    def set(self, role: str, pids) -> None:
        if role not in ROLES:
            raise ValueError(f"unknown process role {role!r} (one of {ROLES})")
        d = _read_json(self.path) or {}
        d[role] = [int(p) for p in pids]
        d["time"] = float(self.clock())
        atomic_json(self.path, d)

    def read(self) -> dict:
        d = _read_json(self.path) or {}
        return {r: [int(p) for p in d.get(r, [])] for r in ROLES if r in d}


def _ps(field: str, pid: int) -> str | None:
    """One field of one process from `ps`, or None when there is no such process."""
    try:
        out = subprocess.run(["ps", "-o", f"{field}=", "-p", str(int(pid))], capture_output=True, text=True,
                             timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    s = out.stdout.strip()
    return s or None


def alive(pid) -> bool:
    """True when pid is a running process: False when it does not exist or is a zombie (exited, not yet reaped)."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)                     # signal 0: an existence probe, nothing is delivered
    except ProcessLookupError:
        return False
    except PermissionError:
        pass                                # exists, owned by someone else
    stat = _ps("stat", pid)
    if stat is None:
        return False
    return not stat.startswith("Z")


def ancestors(pid) -> list:
    """[parent, grandparent, ...] of pid, ending at 1 (launchd); [] when pid does not exist."""
    out: list = []
    seen = {int(pid)}
    cur = int(pid)
    for _ in range(256):
        s = _ps("ppid", cur)
        if s is None:
            break
        try:
            ppid = int(s)
        except ValueError:
            break
        if ppid <= 0 or ppid in seen:
            break
        out.append(ppid)
        if ppid == 1:
            break
        seen.add(ppid)
        cur = ppid
    return out


def is_descendant(pid, ancestor) -> bool:
    """True when pid is a live process whose chain of parents contains ancestor."""
    try:
        pid, ancestor = int(pid), int(ancestor)
    except (TypeError, ValueError):
        return False
    if pid == ancestor or pid <= 1 or not alive(pid):
        return False
    return ancestor in ancestors(pid)


def kill_descendant(pid, ancestor, sig=signal.SIGKILL) -> None:
    """Send sig to pid only if it is a live descendant of ancestor; otherwise raise NotOurs and send nothing."""
    if not is_descendant(pid, ancestor):
        raise NotOurs(f"pid {pid} is not a live descendant of {ancestor}; nothing was sent")
    os.kill(int(pid), sig)
