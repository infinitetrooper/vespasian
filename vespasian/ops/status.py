"""Check 7.8b (and the status side of 7.5a): one screen that shows how the run is doing.

    ITEMS                                  the items the screen must show (from thresholds7)
    status(run_dir, now=time.time) -> dict   reads the run folder's files; a missing file gives None, never an error
    render(d) -> str                       at most 40 lines of at most 100 characters
    python -m vespasian.ops.status RUN_DIR [--json]

Reads only files: league.json (Phase 6; its games and running time give the speed), metrics/losses.jsonl (the learning
rate and KL of the last update), reports/report-week-*.md, alerts/,
run-config.json and heartbeat.json (and whether its pid is alive). Never starts or stops anything.
"""
from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from vespasian.league import names, teampool
from vespasian.ops import alerts as alerts_mod
from vespasian.ops import pin, procs
from vespasian.verify.thresholds7 import THRESHOLDS

ITEMS = tuple(THRESHOLDS["7.8"]["status_items"])
MAX_LINES = THRESHOLDS["7.8"]["status_max_lines"]
MAX_WIDTH = THRESHOLDS["7.8"]["status_max_width"]
MAX_ALERTS = 10
SECOND_STAGE = (1_000_000, 1e-4)        # V3's planned settings change: from so many training games on, to this steady rate
EARLY_ENDING_FROM = 10_000_000          # training games a real run needs before decided games may end early (run.check_early_ending)
SELF_TESTS = 3              # newest self-tests whose match against the published model is shown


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


def _learning_rate(rd: Path, cfg, league: dict, hb) -> dict | None:
    """The rate the next update uses, and the last update's KL and change (which may be older: a rollback or a restart goes
    back to a saved rate). The last update's own lr_next counts only while the session that logged it is still alive and
    has updated since the last save; otherwise the next update starts from league.json's trainer rate. None when neither
    file has a rate."""
    row = _last_line(rd / "metrics" / "losses.jsonl")
    row = row if isinstance(row, dict) else {}
    v = row.get("value") if isinstance(row.get("value"), dict) else {}
    tr = league.get("trainer") or {}
    saved, saved_at = tr.get("lr"), int(tr.get("updates") or 0)
    hb = hb if isinstance(hb, dict) else {}
    newer = v.get("lr_next") is not None and int(row.get("step") or 0) > saved_at \
        and row.get("session") == hb.get("session") and procs.alive(hb.get("pid"))
    lr = v["lr_next"] if newer or saved is None and v.get("lr_next") is not None else saved
    if lr is None:
        return None
    p = (cfg.get("ppo") if isinstance(cfg, dict) else None) or {}
    return {"lr": lr, "last_update": row.get("step"), "change": v.get("lr_change"), "kl": v.get("approx_kl"),
            "target_kl": p.get("target_kl"), "lr_min": p.get("lr_min"), "lr_max": p.get("lr_max")}


def _second_stage(cfg, games) -> str | None:
    """Whether the change of docs/v2-runbook.md, "V3's second stage", is due. None for a run without a steady rate."""
    p = (cfg.get("ppo") if isinstance(cfg, dict) else None) or {}
    at, rate = SECOND_STAGE
    if p.get("lr_schedule") != "fixed":
        return None
    if p["lr"] <= rate:
        return "on"
    return "DUE. Steps: docs/v2-runbook.md, \"V3's second stage\"" if (games or 0) >= at else f"due at {at:,} games, now {games or 0:,}"


def _early_ending(cfg, games) -> str | None:
    """The same for docs/v2-runbook.md, "Ending decided games early". None for a run whose games are not played in Rust."""
    at, t = EARLY_ENDING_FROM, (cfg.get("trainer") if isinstance(cfg, dict) else None) or {}
    if t.get("rust_game_threads") is None:
        return None
    if t.get("end_decided") is not None:
        return f"on, at {100 * t['end_decided']:g}%"
    return "DUE. Steps: docs/v2-runbook.md, \"Ending decided games early\"" if (games or 0) >= at else f"due at {at:,} games, now {games or 0:,}"


def _code(rd: Path) -> str | None:
    """What the run runs from, when it is pinned (ops/pin.py)."""
    try:
        rec = pin.record(rd)
    except pin.PinError as e:
        return str(e)
    if rec is None:
        return None
    moved = f", moved from {rec['earlier'][-1]['commit'][:12]}" if rec["earlier"] else ""
    return f"pinned copy of commit {rec['commit'][:12]}{moved}" + ("" if (rd / pin.CODE).is_dir() else "; the copy is missing")


def _sheets(cfg, league: dict, last_check: dict | None) -> dict | None:
    """MD V2: the model, the share of closed sheets, the training games of each kind, and the newest gate check's rates by
    kind against the best and against max-damage. None for a run without a settings block."""
    s = cfg.get("settings") if isinstance(cfg, dict) else None
    if not isinstance(s, dict):
        return None
    from vespasian.league import mix_rules

    c = last_check or {}
    rates = {"vs best": (c.get("vs_best") or {}).get("slices"),
             "vs max-damage": ((c.get("yardstick_detail") or {}).get("maxdamage") or {}).get("slices")}
    return {"model": s.get("name"), "closed_share": (s.get("sheets") or {}).get("closed_share"),
            "training_games": (league.get("trainer") or {}).get("games_by_sheets"),
            "rates": {k: mix_rules.rates(v) for k, v in rates.items() if v}}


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
    games, ran = (league.get("trainer") or {}).get("games"), league.get("run_time_s")
    throughput = {"games_per_s": games / ran, "games": games} if games and ran else None     # learned, self-tests' time included
    reports = sorted((rd / "reports").glob("report-week-*.md")) if (rd / "reports").is_dir() else []
    cfg = _json(rd / "run-config.json")
    hb = _json(rd / "heartbeat.json")
    if isinstance(hb, dict) and "time" in hb:
        hb = dict(hb, age_s=t_now - float(hb["time"]))
    return {"run_dir": str(rd), "version": best, "names": names.of_run(rd).word, "rating": rating, "last_gate": last,
            "sheets": _sheets(cfg, league, checks[-1] if checks else None),
            "published": [{"check": c.get("check"), **b} for c in checks if c.get("benchmark")
                          for b in (c["benchmark"], *c.get("benchmark_also", []))][-SELF_TESTS:],
            "plateau_count": state.get("consecutive_failures") if state else None,
            "learning_rate": _learning_rate(rd, cfg, league, hb),
            "second_stage": _second_stage(cfg, games),
            "early_ending": _early_ending(cfg, games),
            "rollbacks": state.get("rollbacks") if state else None,
            "throughput": throughput, "weekly_report": reports[-1].name if reports else None,
            "alerts": alerts_mod.read_alerts(rd / "alerts"),
            "caching": cfg.get("caching") if isinstance(cfg, dict) else None,
            "heartbeat": hb if isinstance(hb, dict) else None,
            "stopped": state.get("stopped") if state else None, "code": _code(rd), "added_teams": teampool.summary(rd)}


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
    if d.get("code"):
        lines.append(f"Code: {d['code']}")
    stopped, best = d.get("stopped"), d.get("version")
    if best is not None and d["names"] == names.ITERATIONS.word:
        best = names.ITERATIONS.name(best)
    lines.append(f"State: {'STOPPED (' + str(stopped) + ')' if stopped else 'not stopped'}"
                 + (f"; heartbeat {hb['age_s']:.0f} s ago, phase {hb.get('phase')}, updates {hb.get('updates')}"
                    if hb and "age_s" in hb else "; no heartbeat file"))
    lines.append(f"Best {d['names']}: {_fmt(best)}    rating: {_fmt(d.get('rating'), '.1f')}")
    if g:
        lines.append(f"Last gate: check {g['check']}, attempt {g['attempt']}, rate vs best {_fmt(g['rate'], '.3f')}, "
                     f"{'promoted' if g['promoted'] else 'not promoted'}")
    else:
        lines.append("Last gate: none yet")
    for r in reversed(d.get("published") or []):
        lines.append(f"  Check {r['check']} {names.published_line(r)}")
    sh = d.get("sheets")
    if sh:
        n = sh.get("training_games") or {}
        lines.append(f"Model: {sh['model']}, {100 * (sh['closed_share'] or 0):g}% of the games with closed sheets"
                     + (f"; training so far {n.get('open', 0):,} open, {n.get('closed', 0):,} closed" if n else ""))
        for what, r in sh["rates"].items():
            lines.append(f"  Sheets, last gate {what}: " + ", ".join(f"{k} {_fmt(v, '.3f')}" for k, v in r.items()))
    at = d.get("added_teams")
    if at:
        lines.append(f"Added teams: {at['teams']:,} in use" + (f", the last since game {at['last_from']:,}" if at["packs"] else "")
                     + (f"; {at['waiting']:,} waiting for the next games" if at["waiting"] else "")
                     + (f"; DAMAGED, not used: {', '.join(at['left_out'])}" if at["left_out"] else ""))
    lines.append(f"Plateau count (failed checks in a row): {_fmt(d.get('plateau_count'))}    "
                 f"rollbacks: {_fmt(d.get('rollbacks'))}")
    lr = d.get("learning_rate")
    if lr:
        lines.append(f"Learning rate, next update: {lr['lr']:.3g}"
                     + (f" (floor {lr['lr_min']:g}, ceiling {lr['lr_max']:g})" if lr["lr_min"] is not None else ""))
        if lr["last_update"] is not None:
            kl = f"{lr['kl']:.4f}" if isinstance(lr["kl"], (int, float)) else str(lr["kl"])     # "nan" is logged as text
            lines.append(f"  last update {lr['last_update']}: KL {kl}"
                         + (f" (target {lr['target_kl']:g})" if lr["target_kl"] is not None else "")
                         + f", rate {lr['change']}")
    else:
        lines.append("Learning rate: none yet")
    if d.get("second_stage"):
        lines.append(f"Second stage: {d['second_stage']}")
    if d.get("early_ending"):
        lines.append(f"Ending decided games early: {d['early_ending']}")
    lines.append(f"Throughput: {_fmt(tp['games_per_s'], '.1f') + ' games learned a second, on average over the run' if tp else 'none yet'}")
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
    try:
        pin.hand_over(args[0], "vespasian.ops.status", argv)
    except pin.PinError:
        pass                                # the files can still be read; the "Code" line says what is wrong
    d = status(args[0])
    print(json.dumps(d, indent=1, default=str) if "--json" in argv else render(d))
    return 0


if __name__ == "__main__":
    sys.exit(main())
