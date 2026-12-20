"""Check 7.8: monitoring. Every series is written to metrics/<series>.jsonl with no gaps, the run records the
settings it really started with, and judge_7_8 decides the smoke run.

    SERIES / STEP_KEY                      the ten series, and what each is numbered by (update, check, version, time)
    Metrics(run_dir, session).log(series, step, value)
    read_series(run_dir, series)           sorted by step; when a resumed session replays a step, the latest wins
    gaps(rows, every=1, kind=None)         missing steps (update/check/version) or (t0, t1) time gaps over 2 * every
    Sampler(metrics, pids=..., ...).tick() the once-a-minute series: memory, thermal, decisions/s, games/day, draw/cap
    start_record(run_dir, cfg, actual)     start-record.json: the frozen settings against what the run really uses
    judge_7_8(run_dir, run_s, sample_every_s=60, since_t=None)
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

from vespasian.verify.thresholds7 import THRESHOLDS

SERIES = tuple(THRESHOLDS["7.8"]["series"])
STEP_KEY = {"losses": "update", "opp_pred_accuracy": "update", "gate_results": "check",
            "yardstick_win_rates": "check", "rating": "version"}
STEP_KEY.update({s: "time" for s in SERIES if s not in STEP_KEY})
FROZEN_KEYS = tuple(THRESHOLDS["7.0a"]["frozen_keys"])


class Metrics:
    def __init__(self, run_dir, session: str):
        self.dir = Path(run_dir) / "metrics"
        self.session = str(session)

    def log(self, series: str, step, value) -> None:
        if series not in SERIES:
            raise ValueError(f"unknown series {series!r} (known: {', '.join(SERIES)})")
        self.dir.mkdir(parents=True, exist_ok=True)
        line = json.dumps({"series": series, "step": step, "session": self.session, "t": time.time(),
                           "value": value}, default=str)
        with open(self.dir / f"{series}.jsonl", "a") as fh:
            fh.write(line + "\n")
            fh.flush()


def read_series(run_dir, series: str) -> list:
    p = Path(run_dir) / "metrics" / f"{series}.jsonl"
    if not p.exists():
        return []
    rank: dict = {}
    best: dict = {}
    for line in p.read_text().splitlines():
        try:
            d = json.loads(line)
            step, sess = d["step"], d["session"]
        except (ValueError, KeyError, TypeError):
            continue                                     # a line cut short by a kill
        r = rank.setdefault(sess, len(rank))
        if step not in best or r >= best[step][0]:
            best[step] = (r, {"step": step, "session": sess, "t": d.get("t"), "value": d.get("value")})
    return [best[s][1] for s in sorted(best)]


def gaps(rows, every: float = 1, kind: str | None = None) -> list:
    """Step-keyed rows (integers): the missing steps. Time-keyed rows: (t0, t1) pairs further apart than 2 * every.
    `kind` ("step" or "time") overrides the guess made from the step values."""
    if len(rows) < 2:
        return []
    steps = sorted(r["step"] for r in rows)
    if kind is None:
        kind = "step" if all(isinstance(s, int) for s in steps) else "time"
    if kind == "step":
        have = set(steps)
        return [s for s in range(steps[0], steps[-1] + 1) if s not in have]
    return [(a, b) for a, b in zip(steps, steps[1:]) if b - a > 2 * every]


def _rss_bytes(pids) -> int:
    pids = [int(p) for p in pids]
    if not pids:
        return 0
    try:
        out = subprocess.run(["ps", "-o", "rss=", "-p", ",".join(map(str, pids))], capture_output=True, text=True,
                             timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return 0
    return sum(int(x) for x in out.split() if x.isdigit()) * 1024


class Sampler:
    def __init__(self, metrics: Metrics, *, pids, every_s: float = 60, thermal=None, decisions=None, games=None,
                 draws_capped=None, clock=time.time):
        if thermal is None:
            from vespasian import envlog
            thermal = envlog.thermal_state_raw
        self.m, self.pids, self.every_s, self.thermal, self.clock = metrics, pids, float(every_s), thermal, clock
        self.decisions = decisions or (lambda: 0)
        self.games = games or (lambda: 0)
        self.draws_capped = draws_capped or (lambda: (0, 0, 0))
        self._last_log = None
        self._base_t = float(clock())
        self._base_d, self._base_g = self.decisions(), self.games()

    def tick(self) -> None:
        now = float(self.clock())
        if self._last_log is not None and now - self._last_log < self.every_s - 1e-9:
            return
        d, g = self.decisions(), self.games()
        dt = now - self._base_t
        dps = (d - self._base_d) / dt if dt > 0 else 0.0
        gpd = (g - self._base_g) / dt * 86_400.0 if dt > 0 else 0.0
        draws, capped, played = self.draws_capped()
        pids = self.pids() if callable(self.pids) else self.pids
        self.m.log("memory", now, _rss_bytes(pids))
        self.m.log("thermal", now, self.thermal())
        self.m.log("decisions_per_s", now, dps)
        self.m.log("games_per_day", now, gpd)
        self.m.log("draw_cap_rate", now, (draws + capped) / played if played else 0.0)
        self._last_log, self._base_t, self._base_d, self._base_g = now, now, d, g


def start_record(run_dir, cfg: dict, actual: dict) -> dict:
    frozen = dict(cfg["frozen"])
    mismatches = [k for k in FROZEN_KEYS if k not in actual or k not in frozen or actual[k] != frozen[k]]
    mismatches += [k for k in actual if k not in FROZEN_KEYS and k in frozen and actual[k] != frozen[k]]
    rec = {"frozen": frozen, "actual": dict(actual), "equal": not mismatches, "mismatches": mismatches,
           "time": time.time()}
    rd = Path(run_dir)
    rd.mkdir(parents=True, exist_ok=True)
    tmp = rd / f"start-record.json.tmp{os.getpid()}"
    tmp.write_text(json.dumps(rec, indent=1, default=str))
    os.replace(tmp, rd / "start-record.json")
    return rec


def judge_7_8(run_dir, run_s: float, sample_every_s: float = 60, since_t: float | None = None) -> dict:
    """since_t (a run started from a saved copy, ops/saved.py): time-sampled series are judged on the rows written
    from that wall-clock time on (the copy's rows end before the run starts: that wall-clock gap is no monitoring
    gap); update-, check- and version-keyed series keep every row of the folder, which the run continues."""
    out, missing, ok = {}, [], True
    for name in SERIES:
        rows = read_series(run_dir, name)
        kind = "time" if STEP_KEY[name] == "time" else "step"
        if since_t is not None and kind == "time":
            rows = [r for r in rows if r.get("t") is not None and float(r["t"]) >= float(since_t)]
        g = gaps(rows, every=sample_every_s, kind=kind)
        entry = {"rows": len(rows), "gaps": g}
        if not rows:
            missing.append(name)
        elif kind == "time":
            # a time series must also cover the run, not stop early
            entry["short"] = (rows[-1]["step"] - rows[0]["step"]) < run_s - 3 * sample_every_s
            ok = ok and not entry["short"]
        out[name] = entry
        ok = ok and bool(rows) and not g
    try:
        equal = bool(json.loads((Path(run_dir) / "start-record.json").read_text())["equal"])
    except (OSError, ValueError, KeyError):
        equal = False
    return {"ok": bool(ok and equal), "series": out, "missing": missing, "start_record_equal": equal,
            "since_t": since_t}
