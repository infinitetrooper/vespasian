"""Check 7.5a: alerts are files, never pop-ups [A12, C26].

An alert is one small JSON file in the run's alerts folder. Nothing here prints, opens a window, makes a sound or
calls another program: the user finds alerts by running `python -m vespasian.ops.status RUN_DIR`.

    FORMAT = "vespasian-alert/1"
    KINDS / STOPS            the alert kinds, and the ones that also stop the run (from thresholds7)
    V2_STOPS                 more of both, for what only a run with two kinds of sheets can meet (docs/verification/v2/w13.md)
    write_alert(alert_dir, kind, message, *, clock=time.time, **data) -> Path
    read_alerts(alert_dir) -> [dict]     newest first; also Phase 6's nan-guard-*.json and draw-rate-alert-*.json
    DiscardMonitor(alert_dir, threshold=0.001, clock=time.time).check(finished, discarded) -> Path | None
"""
from __future__ import annotations

import itertools
import json
import os
import time
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path

from vespasian.verify.thresholds7 import THRESHOLDS

FORMAT = "vespasian-alert/1"
KINDS = tuple(THRESHOLDS["7.5"]["kinds"])
STOPS = tuple(THRESHOLDS["7.5"]["stops"])
V2_STOPS = ("slice_floor",)             # 12 checks in a row failed on one kind of sheets only (league/state.py)

_counter = itertools.count(1)


def _utc(t: float) -> str:
    return datetime.fromtimestamp(t, tz=timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


def write_alert(alert_dir, kind: str, message: str, *, clock=time.time, **data) -> Path:
    if kind not in KINDS + V2_STOPS:
        raise ValueError(f"unknown alert kind {kind!r} (known: {', '.join(KINDS + V2_STOPS)})")
    alert_dir = Path(alert_dir)
    alert_dir.mkdir(parents=True, exist_ok=True)
    t = float(clock())
    doc = {"format": FORMAT, "kind": kind, "stop": kind in STOPS + V2_STOPS, "time": t, "utc": _utc(t),
           "message": str(message), "data": data}
    final = None
    while final is None or final.exists():
        final = alert_dir / f"alert-{kind}-{_utc(t)}-{os.getpid()}-{next(_counter)}.json"
    tmp = final.with_name(final.name + f".tmp{os.getpid()}")
    with open(tmp, "w") as fh:
        fh.write(json.dumps(doc, sort_keys=True, default=str))
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, final)
    return final


def _read_one(p: Path) -> dict:
    try:
        d = json.loads(p.read_text())
        if not isinstance(d, dict):
            raise ValueError("not an object")
        name = p.name
        if name.startswith("nan-guard-"):
            return {"kind": "nan_guard", "stop": False, "time": float(d["time"]), "path": str(p),
                    "message": f"{d.get('count', '?')} not-a-number triggers inside {d.get('window_s', '?')} s",
                    "data": d}
        if name.startswith("draw-rate-alert-"):
            return {"kind": "draw_rate", "stop": False, "time": float(d["time"]), "path": str(p),
                    "message": f"draw rate {d.get('rate', '?')}", "data": d}
        return {"kind": d["kind"], "stop": bool(d.get("stop", False)), "time": float(d["time"]), "path": str(p),
                "message": str(d.get("message", "")), "data": d.get("data", {})}
    except Exception as e:  # unreadable, truncated or foreign: reported, never skipped
        try:
            t = p.stat().st_mtime
        except OSError:
            t = 0.0
        return {"kind": "unreadable", "stop": False, "time": t, "path": str(p), "message": f"unreadable: {e}",
                "data": {}}


def read_alerts(alert_dir) -> list:
    alert_dir = Path(alert_dir)
    if not alert_dir.is_dir():
        return []
    files = [p for pat in ("alert-*.json", "nan-guard-*.json", "draw-rate-alert-*.json")
             for p in alert_dir.glob(pat)]
    rows = [_read_one(p) for p in sorted(set(files))]
    rows.sort(key=lambda r: (r["time"], r["path"]), reverse=True)
    return rows


class DiscardMonitor:
    """One discarded_games alert per episode: when discarded / (finished + discarded) is strictly above the
    threshold; re-armed once the share is back at or below it."""

    def __init__(self, alert_dir, threshold: float = 0.001, clock=time.time):
        self.alert_dir, self.clock = Path(alert_dir), clock
        self.threshold = Fraction(str(threshold))
        self.active = False

    def check(self, finished: int, discarded: int):
        total = int(finished) + int(discarded)
        above = total > 0 and Fraction(int(discarded), total) > self.threshold
        if not above:
            self.active = False
            return None
        if self.active:
            return None
        self.active = True
        return write_alert(self.alert_dir, "discarded_games",
                           f"{discarded} of {total} games were discarded ({discarded / total:.4%}; limit "
                           f"{float(self.threshold):.2%})", finished=int(finished), discarded=int(discarded),
                           share=discarded / total, clock=self.clock)
