"""Progress lines for long Phase 3 runs (check 3.0c; standing rule "Long runs are watched, not just waited
on"). Long runs append one JSON line at least every 60 s to runs/phase-3/progress.jsonl, so an outside watcher
can see a run moving and spot mismatches or errors as they appear. engine/src/calc/progress.js writes the same
lines from the Node harnesses.

    FIELDS = ("time", "check", "run_seed", "done", "target", "mismatches", "errors", "rate_per_s", "build_hash")
    ProgressWriter(path, check, run_seed, target, build_hash, every_s=60, clock=time.time)
        .update(done, mismatches=0, errors=0)   appends a line if none was written yet, or every_s seconds have
                                                passed since the last one
        .close(done, mismatches=0, errors=0)    always appends a final line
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
    def __init__(self, path, check, run_seed, target, build_hash, every_s=60, clock=time.time):
        self.path = Path(path)
        self.check = check
        self.run_seed = run_seed
        self.target = target
        self.build_hash = build_hash
        self.every_s = every_s
        self.clock = clock
        self.started = clock()
        self.last = None
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _write(self, done, mismatches, errors) -> dict:
        now = self.clock()
        elapsed = now - self.started
        line = {"time": now, "check": self.check, "run_seed": self.run_seed, "done": done, "target": self.target,
                "mismatches": mismatches, "errors": errors, "rate_per_s": done / elapsed if elapsed > 0 else 0.0,
                "build_hash": self.build_hash}
        with self.path.open("a") as f:
            f.write(json.dumps(line) + "\n")
        self.last = now
        return line

    def update(self, done, mismatches=0, errors=0):
        if self.last is None or self.clock() - self.last >= self.every_s:
            return self._write(done, mismatches, errors)
        return None

    def close(self, done, mismatches=0, errors=0) -> dict:
        return self._write(done, mismatches, errors)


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
