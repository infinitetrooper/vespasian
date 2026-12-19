"""The clean formal run's stop rule (user decision 2026-12-16, decisions.md row "Phase 3 clean formal run: stop at the
next 100,000 checkpoint"). It replaces the earlier "stop at the first mismatch" rule.

A formal `verify phase-3` call counts the situations it has compared so far, over every job of the call, from the
jobs' own progress lines (a line's `situations` field where it has one, e.g. the real-game runs count attacks,
otherwise its `done`). Checkpoints fall at every 100,000 situations.
  - A failure (a progress line of this call showing a mismatch or an error, or a check recorded as fail or error)
    arms the stop. The run goes on to the next checkpoint after that moment, so a few more problems are gathered,
    and stops there.
  - A capped quantity (3.12d's 'not computed' share, cap 1%) stops the run when, at a checkpoint, it is above 1.5x
    its cap. Between 1x and 1.5x it never stops the run by itself (the share may still settle; the check judges it
    at the end as always).
  - To stop, the stop file is written (JSON: checkpoint, total, reasons, time). Every harness looks for it at its
    progress updates (engine/src/calc/progress.js, VESPASIAN_STOP_FILE), leaves its loop and prints its normal
    summary, with its examples, for the part it ran; `verify phase-3` starts no new job and runs no further check.
If the call ends before the next checkpoint, it simply ends.

    Checkpoints(progress, stop_file, every=100_000, cap_factor=1.5)
        .track(check, seed)        a progress key (check name, seed) of this call's jobs
        .arm(reason)               a failure: stop at the next checkpoint
        .cap(name, value, cap)     the latest value of a capped quantity
        .poll() -> dict | None     reads new progress lines; the stop record once the run is to stop
        .total                     situations so far; .armed (reasons); .stop_at; .stopped
        .start(poll_s=5) / .close()  a thread that polls
"""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

EVERY = 100_000
CAP_FACTOR = 1.5


class CheckpointStopped(RuntimeError):
    """A job was not started because the call stopped at a checkpoint."""


class Checkpoints:
    def __init__(self, progress, stop_file, every: int = EVERY, cap_factor: float = CAP_FACTOR):
        self.progress = Path(progress)
        self.stop_file = Path(stop_file)
        self.every = int(every)
        self.cap_factor = float(cap_factor)
        self.keys: set[tuple[str, object]] = set()
        self.latest: dict[tuple[str, object], dict] = {}
        self.armed: list[str] = []
        self.stop_at: int | None = None
        self.caps: dict[str, tuple[float, float]] = {}
        self.stopped: dict | None = None
        self.total = 0
        self._offset = 0
        self._last_cp = 0
        self._lock = threading.RLock()
        self._halt = threading.Event()
        self._t: threading.Thread | None = None

    # ---- inputs ---------------------------------------------------------------------------------------
    def track(self, check: str, seed) -> None:
        with self._lock:
            self.keys.add((str(check), seed))

    def arm(self, reason: str) -> None:
        with self._lock:
            if reason not in self.armed:
                self.armed.append(reason)
            if self.stop_at is None:
                self.stop_at = (self.total // self.every + 1) * self.every

    def cap(self, name: str, value: float, cap: float) -> None:
        with self._lock:
            self.caps[name] = (float(value), float(cap))

    # ---- the rule -------------------------------------------------------------------------------------
    def _read(self) -> list[str]:
        """New lines of tracked keys; returns the failures they show (armed by poll once the total is counted)."""
        failures: list[str] = []
        if not self.progress.exists():
            return failures
        with self.progress.open("rb") as f:
            f.seek(self._offset)
            chunk = f.read()
        end = chunk.rfind(b"\n")
        if end < 0:
            return failures
        self._offset += end + 1
        for raw in chunk[: end + 1].splitlines():
            if not raw.strip():
                continue
            try:
                x = json.loads(raw)
            except ValueError:
                continue
            key = (str(x.get("check")), x.get("run_seed"))
            if key not in self.keys:
                continue
            self.latest[key] = x
            bad = (x.get("mismatches") or 0) + (x.get("errors") or 0)
            if bad:
                failures.append(f"{key[0]} (seed {key[1]}): {x.get('mismatches') or 0} mismatches, "
                                f"{x.get('errors') or 0} errors in its progress line")
        return failures

    def _count(self) -> int:
        n = 0
        for x in self.latest.values():
            v = x.get("situations", x.get("done"))
            n += int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else 0
        return n

    def poll(self) -> dict | None:
        with self._lock:
            if self.stopped is not None:
                return self.stopped
            failures = self._read()
            self.total = max(self.total, self._count())
            if failures and self.stop_at is None:
                self.arm(failures[0])
            elif failures and failures[0] not in self.armed and len(self.armed) < 50:
                self.armed.append(failures[0])
            cp = self.total // self.every
            crossed = cp > self._last_cp
            self._last_cp = max(self._last_cp, cp)
            reasons, at = [], None
            if self.stop_at is not None and self.total >= self.stop_at:
                reasons, at = list(self.armed), self.stop_at
            if crossed:
                over = [f"{n}: {v:.6g} is above {self.cap_factor}x its cap {c}" for n, (v, c) in sorted(self.caps.items())
                        if v > self.cap_factor * c]
                if over:
                    reasons, at = reasons + over, at or cp * self.every
            if not reasons:
                return None
            self.stopped = {"checkpoint": at, "total": self.total, "reasons": reasons,
                            "at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "every": self.every}
            self.stop_file.parent.mkdir(parents=True, exist_ok=True)
            self.stop_file.write_text(json.dumps(self.stopped) + "\n")
            return self.stopped

    # ---- the thread -----------------------------------------------------------------------------------
    def start(self, poll_s: float = 5.0) -> "Checkpoints":
        def loop():
            while not self._halt.wait(poll_s):
                try:
                    self.poll()
                except OSError:
                    pass
        self._t = threading.Thread(target=loop, daemon=True)
        self._t.start()
        return self

    def close(self) -> None:
        self._halt.set()
        if self._t is not None:
            self._t.join(timeout=10)
        try:
            self.poll()
        except OSError:
            pass

    def summary(self) -> dict:
        with self._lock:
            return {"every": self.every, "cap_factor": self.cap_factor, "total": self.total, "armed": list(self.armed),
                    "stop_at": self.stop_at, "caps": {k: {"value": v, "cap": c} for k, (v, c) in self.caps.items()},
                    "stopped": self.stopped, "jobs_tracked": len(self.keys), "polled_at": time.time()}
