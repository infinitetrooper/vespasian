"""Check 7.8b (and the status side of 7.5a): one screen that shows how the run is doing.

    ITEMS                                  the items the screen must show (from thresholds7)
    status(run_dir, now=time.time) -> dict   reads the run folder's files; a missing file gives None, never an error
    render(d) -> str                       at most 40 lines of at most 100 characters
    python -m vespasian.ops.status RUN_DIR [--json]

Reads only files: league.json (Phase 6), metrics/decisions_per_s.jsonl, metrics/losses.jsonl (the learning
rate and KL of the last update), reports/report-week-*.md, alerts/,
run-config.json and heartbeat.json. Never starts or stops anything.
"""
from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from vespasian.ops import alerts as alerts_mod
from vespasian.verify.thresholds7 import THRESHOLDS

ITEMS = tuple(THRESHOLDS["7.8"]["status_items"])
MAX_LINES = THRESHOLDS["7.8"]["status_max_lines"]
MAX_WIDTH = THRESHOLDS["7.8"]["status_max_width"]
MAX_ALERTS = 10


def _json(p: Path):
    try:
        return json.loads(Path(p).read_text())
    except (OSError, ValueError):
        return None


def _last_line(p: Path):
    try:
        lines = [x for x in Path(p).read_text().splitlines() if x.strip()]
        return json.loads(lines[-1]) if lines else None
    except (OSError, ValueError, IndexError):
        return None


def _now(now) -> float:
    return float(now() if callable(now) else now)


def _learning_rate(rd: Path, cfg) -> dict | None:
    """The rate the next update uses and what moved it: the last update's row in the losses series, with the adaptive
    rule's settings from the configuration. None before the first update."""
    row = _last_line(rd / "metrics" / "losses.jsonl")
    v = row.get("value") if isinstance(row, dict) else None
    if not isinstance(v, dict) or v.get("lr_next") is None:
        return None
    p = (cfg.get("ppo") if isinstance(cfg, dict) else None) or {}
    return {"lr": v["lr_next"], "change": v.get("lr_change"), "kl": v.get("approx_kl"),
            "target_kl": p.get("target_kl"), "lr_min": p.get("lr_min"), "lr_max": p.get("lr_max")}


def status(run_dir, now=time.time) -> dict:
    rd = Path(run_dir)
    t_now = _now(now)
    league = _json(rd / "league.json") or {}
    state = league.get("state") or {}
    best = league.get("best")
    rating = None
    stored = ((league.get("ratings") or {}).get("stored") or {}).get(str(best)) if best is not None else None
    if stored:
        rating = stored[-1].get("rating")
    else:
        for r in league.get("records") or []:
            if r.get("version") == best and r.get("rating") is not None:
                rating = r["rating"]
    checks = league.get("checks") or []
    last = None
    if checks:
        c = checks[-1]
        last = {"check": c.get("check"), "rate": (c.get("vs_best") or {}).get("rate"),
                "promoted": c.get("promoted"), "attempt": c.get("attempt")}
    tp = _last_line(rd / "metrics" / "decisions_per_s.jsonl")
    throughput = {"decisions_per_s": tp.get("value"), "t": tp.get("t")} if tp else None
    reports = sorted((rd / "reports").glob("report-week-*.md")) if (rd / "reports").is_dir() else []
    cfg = _json(rd / "run-config.json")
    hb = _json(rd / "heartbeat.json")
    if isinstance(hb, dict) and "time" in hb:
        hb = dict(hb, age_s=t_now - float(hb["time"]))
    return {"run_dir": str(rd), "version": best, "rating": rating, "last_gate": last,
            "plateau_count": state.get("consecutive_failures") if state else None,
            "learning_rate": _learning_rate(rd, cfg),
            "rollbacks": state.get("rollbacks") if state else None,
            "throughput": throughput, "weekly_report": reports[-1].name if reports else None,
            "alerts": alerts_mod.read_alerts(rd / "alerts"),
            "caching": cfg.get("caching") if isinstance(cfg, dict) else None,
            "heartbeat": hb if isinstance(hb, dict) else None,
            "stopped": state.get("stopped") if state else None}


def _fmt(v, spec="") -> str:
    return "none yet" if v is None else format(v, spec)


def _utc(t) -> str:
    try:
        return datetime.fromtimestamp(float(t), tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
    except (TypeError, ValueError, OSError, OverflowError):
        return "?"


def render(d: dict) -> str:
    g = d.get("last_gate")
    tp = d.get("throughput")
    hb = d.get("heartbeat")
    lines = [f"Run {d.get('run_dir')}"]
    stopped = d.get("stopped")
    lines.append(f"State: {'STOPPED (' + str(stopped) + ')' if stopped else 'not stopped'}"
                 + (f"; heartbeat {hb['age_s']:.0f} s ago, phase {hb.get('phase')}, updates {hb.get('updates')}"
                    if hb and "age_s" in hb else "; no heartbeat file"))
    lines.append(f"Best version: {_fmt(d.get('version'))}    rating: {_fmt(d.get('rating'), '.1f')}")
    if g:
        lines.append(f"Last gate: check {g['check']}, attempt {g['attempt']}, rate vs best {_fmt(g['rate'], '.3f')}, "
                     f"{'promoted' if g['promoted'] else 'not promoted'}")
    else:
        lines.append("Last gate: none yet")
    lines.append(f"Plateau count (failed checks in a row): {_fmt(d.get('plateau_count'))}    "
                 f"rollbacks: {_fmt(d.get('rollbacks'))}")
    lr = d.get("learning_rate")
    if lr:
        kl = f"{lr['kl']:.4f}" if isinstance(lr["kl"], (int, float)) else str(lr["kl"])     # "nan" is logged as text
        lines.append(f"Learning rate: {lr['lr']:.3g} ({lr['change']}); KL {kl}"
                     + (f" (target {lr['target_kl']:g}); floor {lr['lr_min']:g}, ceiling {lr['lr_max']:g}"
                        if lr["target_kl"] is not None else ""))
    else:
        lines.append("Learning rate: none yet")
    lines.append(f"Throughput: {_fmt(tp['decisions_per_s'], '.1f') + ' decisions/s' if tp else 'none yet'}")
    lines.append(f"Weekly report: {_fmt(d.get('weekly_report'))}")
    if d.get("caching") == "off":
        from vespasian.ops import audit
        lines.append(audit.STATUS)                   # 7.11a: "caching: off (Phase 3, 3.18: not needed) - audit: off"
    else:
        lines.append(f"caching: {d['caching'] if d.get('caching') else 'unknown (no run-config.json)'}")
    al = d.get("alerts") or []
    lines.append(f"Alerts: {len(al)}" if al else "Alerts: none")
    for a in al[:MAX_ALERTS]:
        msg = " ".join(str(a.get("message", "")).split())
        lines.append(f"  {a['kind']}{' (STOP)' if a.get('stop') else ''} {_utc(a.get('time'))} {msg}")
    if len(al) > MAX_ALERTS:
        lines.append(f"  ... and {len(al) - MAX_ALERTS} more")
    lines = [x if len(x) <= MAX_WIDTH else x[:MAX_WIDTH - 3] + "..." for x in lines]
    return "\n".join(lines[:MAX_LINES])


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    args = [a for a in argv if not a.startswith("--")]
    if len(args) != 1:
        print("usage: python -m vespasian.ops.status RUN_DIR [--json]", file=sys.stderr)
        return 2
    d = status(args[0])
    print(json.dumps(d, indent=1, default=str) if "--json" in argv else render(d))
    return 0


if __name__ == "__main__":
    sys.exit(main())
