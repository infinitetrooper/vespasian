"""Progress lines for long Phase 3 runs (check 3.0c; standing rule "Long runs are watched, not just waited
on"). Long runs append one JSON line at least every 60 s to runs/phase-3/progress.jsonl, so an outside watcher
can see a run moving and spot mismatches or errors as they appear. engine/src/calc/progress.js writes the same
lines from the Node harnesses.

    FIELDS = ("time", "check", "run_seed", "done", "target", "mismatches", "errors", "rate_per_s", "build_hash")
    ProgressWriter(path, check, run_seed, target, build_hash, every_s=60, clock=time.time, stop_file=None)
        .update(done, mismatches=0, errors=0, situations=None)
                                                appends a line if none was written yet, or every_s seconds have
                                                passed since the last one; `situations` (optional) is written as
                                                its own field (compared situations so far)
        stop_file (checkpoint stop, user decision 2026-12-16; engine/src/calc/progress.js does the same): once
        that file exists (looked for at most once a second), the next update appends a line at once (with
        "stopped_at_checkpoint": true) and sets .stopped = {check, done, mismatches, errors, reason}; the caller
        ends its run there. A mismatch or error never stops a writer by itself.
        .close(done, mismatches=0, errors=0, situations=None)    always appends a final line
    read(path, check=None) -> list[dict]
    watched(path, check, started, ended, max_gap_s=300, run_seed=None) -> (ok, reasons)
        ok only if there is a line, the first is within max_gap_s of `started`, no two consecutive lines are
        more than max_gap_s apart, and the last is within max_gap_s of `ended`.
time is seconds since the epoch; rate_per_s is `done` per second since the writer was made.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

FIELDS = ("time", "check", "run_seed", "done", "target", "mismatches", "errors", "rate_per_s", "build_hash")


class ProgressWriter:
    def __init__(self, path, check, run_seed, target, build_hash, every_s=60, clock=time.time, stop_file=None):
        self.path = Path(path)
        self.check = check
        self.run_seed = run_seed
        self.target = target
        self.build_hash = build_hash
        self.every_s = every_s
        self.clock = clock
        self.started = clock()
        self.last = None
        self.stop_file = Path(stop_file) if stop_file else None
        self._stop_checked = None
        self.stopped = None
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _write(self, done, mismatches, errors, extra=None, situations=None) -> dict:
        now = self.clock()
        elapsed = now - self.started
        line = {"time": now, "check": self.check, "run_seed": self.run_seed, "done": done, "target": self.target,
                "mismatches": mismatches, "errors": errors, "rate_per_s": done / elapsed if elapsed > 0 else 0.0,
                "build_hash": self.build_hash}
        if situations is not None:
            line["situations"] = situations
        line.update(extra or {})
        with self.path.open("a") as f:
            f.write(json.dumps(line) + "\n")
        self.last = now
        return line

    def _stop_asked(self) -> bool:
        if self.stop_file is None:
            return False
        now = self.clock()
        if self._stop_checked is not None and now - self._stop_checked < 1:
            return False
        self._stop_checked = now
        return self.stop_file.exists()

    def update(self, done, mismatches=0, errors=0, situations=None):
        if self.stopped is None and self._stop_asked():
            self.stopped = {"check": self.check, "done": done, "mismatches": mismatches, "errors": errors,
                            "reason": f"stop file {self.stop_file}"}
            return self._write(done, mismatches, errors, {"stopped_at_checkpoint": True}, situations)
        if self.last is None or self.clock() - self.last >= self.every_s:
            return self._write(done, mismatches, errors, None, situations)
        return None

    def close(self, done, mismatches=0, errors=0, situations=None) -> dict:
        return self._write(done, mismatches, errors, None, situations)


def read(path, check=None) -> list[dict]:
    p = Path(path)
    if not p.exists():
        return []
    out = []
    for raw in p.read_text().splitlines():
        if not raw.strip():
            continue
        x = json.loads(raw)
        if check is None or x.get("check") == check:
            out.append(x)
    return out


def watched(path, check, started, ended, max_gap_s=300, run_seed=None):
    lines = read(path, check)
    if run_seed is not None:
        lines = [x for x in lines if x.get("run_seed") == run_seed]
    reasons = []
    if not lines:
        return False, [f"no progress line for {check}"]
    for x in lines:
        missing = [k for k in FIELDS if k not in x]
        if missing:
            reasons.append(f"a line lacks {missing}")
            break
    times = [float(x["time"]) for x in lines]
    if times[0] - started > max_gap_s:
        reasons.append(f"first line {times[0] - started:.0f} s after the start (more than {max_gap_s} s)")
    for a, b in zip(times, times[1:]):
        if b - a > max_gap_s:
            reasons.append(f"gap of {b - a:.0f} s between lines at {a:.0f} and {b:.0f} (more than {max_gap_s} s)")
    if ended - times[-1] > max_gap_s:
        reasons.append(f"last line {ended - times[-1]:.0f} s before the end (more than {max_gap_s} s)")
    return not reasons, reasons
