"""Check 5.11: K, the number of learner updates between Phase 6's gates [C20, A8], computed by code from 5.10's run
log, never by hand (docs/verification/phase-5.md, reading 9 "K's rounding").

    k_from_log(metrics_path) -> {"k", "updates_last_hour", "window_start", "window_end", "updates_per_hour",
                                 "updates_total", "first_t", "log", "log_sha256", "arithmetic"}
        metrics_path: the learner's metrics.jsonl, one line per update {"update": int, "t": unix seconds, ...};
        lines without "update" are ignored. The window is the run's final hour: from the last update's t minus
        3600 s (exclusive) to the last update's t (inclusive). K = the updates in that window x 2 (about two hours of
        updates [A8]), rounded to the nearest whole number with halves rounded up. Refused (KError): a log covering
        less than one hour (first to last update), with no updates, or whose update numbers or times go backwards.
        time_key (default "t") names the time field. 5.10's run passes time_key="training_s": the learner's
        training clock, which stops while evaluations play (as A7's gates stop it), so "the final hour" is an hour
        of training, the same clock the gates count K on.
    round_half_up(x) -> int        2.5 -> 3 (Python's round() would give 2)
    record_k(result, path)         writes {k, window, updates_last_hour, log_sha256, ...} as JSON; the same K again is
                                   fine, a different K is refused (K is frozen for Phases 6, 9 and the final run).
    K_PATH                         where 5.11 records K (runs/phase-5/k.json; verify phase-5 writes it there, Phase 6's
                                   gates read it from there). Added at the integration with Phase 6.
"""
from __future__ import annotations

import hashlib
import json
import math
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
K_PATH = ROOT / "runs" / "phase-5" / "k.json"
WINDOW_S = 3600.0
HOURS_PER_GATE = 2
RECENT = 30                                    # updates looked back over for run_s


class KError(ValueError):
    """The log cannot give K (too short, empty, out of order) or a different K is already recorded."""


def round_half_up(x: float) -> int:
    if not math.isfinite(x):
        raise KError(f"cannot round {x!r}")
    return int(math.floor(x + 0.5))


def _rows(path: Path, time_key: str = "t") -> list[dict]:
    out = []
    for n, raw in enumerate(Path(path).read_text().splitlines(), 1):
        if not raw.strip():
            continue
        try:
            r = json.loads(raw)
        except ValueError as e:
            raise KError(f"{path}:{n}: not JSON ({e})") from None
        if isinstance(r, dict) and "update" in r:
            t = r.get(time_key)
            if not isinstance(t, (int, float)) or isinstance(t, bool) or not math.isfinite(t):
                raise KError(f"{path}:{n}: update {r.get('update')} has no time {time_key!r}")
            out.append({"update": int(r["update"]), "t": float(t)})
    return out


def k_from_log(metrics_path, time_key: str = "t", window_s: float = WINDOW_S, clock_start: float | None = None,
               window_end: float | None = None, run_s: float | None = None) -> dict:
    """window_s: the final-hour window (3600 s). Only a development run passes a shorter one, to exercise the
    arithmetic on its minutes-long log; such a result says so ("window_s") and record_k refuses it.
    clock_start: where the log's clock started (0.0 for the learner's training clock): the log then covers the hour
    when window_end - clock_start >= window_s, though its first update comes after the clock started (a 1-hour 5.10
    run, user decision 2026-12-21, cut 4). window_end: the end of the hour counted (default the last update's time;
    5.10 folded into the soak counts the soak's first training hour, window_end = 3600, cut 5). run_s: the run's
    planned length on the same clock. The trainer stops when another update would end past it, so the last update comes
    a little before; the hour then ends at run_s, provided the time left is shorter than each of the last RECENT
    updates took (no further update could have landed in it: the count is the whole hour's). Otherwise refused."""
    window_s = float(window_s)
    if not window_s > 0:
        raise KError(f"the window must be positive, got {window_s}")
    p = Path(metrics_path)
    rows = _rows(p, time_key)
    if not rows:
        raise KError(f"{p}: no update in the log")
    for a, b in zip(rows, rows[1:]):
        if b["update"] <= a["update"]:
            raise KError(f"{p}: update numbers go backwards ({a['update']} then {b['update']})")
        if b["t"] < a["t"]:
            raise KError(f"{p}: time goes backwards at update {b['update']} ({a['t']} then {b['t']})")
    first, last = rows[0]["t"], rows[-1]["t"]
    end = last if window_end is None else float(window_end)
    if end > last:
        raise KError(f"{p}: the log stops at {last:.0f} s, before the window's end {end:.0f} s")
    left = shortest = None
    if run_s is not None and window_end is None and last < float(run_s):
        gaps = [b["t"] - a["t"] for a, b in zip(rows, rows[1:])][-RECENT:]
        left, shortest = float(run_s) - last, min(gaps, default=0.0)
        if left >= shortest:
            raise KError(f"{p}: the log stops at {last:.0f} s of a {float(run_s):.0f} s run and another update could "
                         f"have fitted in the {left:.1f} s left (shortest recent update {shortest:.1f} s)")
        end = float(run_s)
    origin = first if clock_start is None else min(float(clock_start), first)
    if end - origin < window_s:
        raise KError(f"{p}: the log covers {end - origin:.0f} s, less than the {window_s:.0f} s K is measured over")
    start = end - window_s
    last = end
    n = sum(1 for r in rows if start < r["t"] <= last)
    k = round_half_up(n * HOURS_PER_GATE)
    return {"k": k, "updates_last_hour": n, "window_start": start, "window_end": last,
            "updates_per_hour": n * 3600.0 / window_s, "window_s": window_s, "updates_total": len(rows), "first_t": first,
            "time_left_s": left, "shortest_recent_update_s": shortest,
            "time_key": time_key, "log": str(p), "log_sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
            "arithmetic": f"{n} updates in ({start:.3f}, {last:.3f}] x {HOURS_PER_GATE} = {n * HOURS_PER_GATE}, "
                          f"rounded (halves up) = {k}"}


def record_k(result: dict, path) -> dict:
    path = Path(path)
    if float(result.get("window_s", WINDOW_S)) != WINDOW_S:
        raise KError(f"K is measured over the final {WINDOW_S:.0f} s; a result over {result.get('window_s')} s (a "
                     f"development run's) is never recorded")
    rec = {"k": int(result["k"]), "updates_last_hour": result.get("updates_last_hour"),
           "window_start": result.get("window_start"), "window_end": result.get("window_end"),
           "updates_per_hour": result.get("updates_per_hour"), "log": result.get("log"),
           "log_sha256": result.get("log_sha256"), "time_key": result.get("time_key"), "arithmetic": result.get("arithmetic"),
           "rule": "K = updates in the final hour of 5.10's run x 2, rounded with halves up [C20, A8]"}
    if not rec["log_sha256"] or len(str(rec["log_sha256"])) != 64:
        raise KError("a K record needs the sha256 of the log it was computed from")
    if path.exists():
        old = json.loads(path.read_text())
        if int(old["k"]) != rec["k"]:
            raise KError(f"K is already recorded as {old['k']} in {path} (frozen for Phases 6, 9 and the final run); "
                         f"refusing to write {rec['k']}")
        return old
    rec["recorded_at"] = time.time()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(rec, indent=1))
    tmp.replace(path)
    return rec


__all__ = ["K_PATH", "k_from_log", "round_half_up", "record_k", "KError", "WINDOW_S", "HOURS_PER_GATE"]
