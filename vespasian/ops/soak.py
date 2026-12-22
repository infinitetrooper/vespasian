"""Phase 9: the soak's pass/fail analysis (docs/verification/phase-9-design.md). Pure functions over the watcher's
samples and the run folder's records, so each is tested on synthetic logs (tests/phase9/test_soak_analysis.py: a
planted leak and a planted slowdown it must flag, clean logs it must pass). The driver that produces the logs is
vespasian/ops/soakrun.py.

A sample (one line of soak/samples.jsonl, every `every_s` seconds):
    {"t": unix time, "elapsed_s": seconds since the soak started,
     "hb": {"phase", "session", "pid", "updates", "decisions", "eval_done", "time", "fresh"} | None,
     "procs": {pid: {"role", "rss"}}, "memory_bytes": the run's processes summed, "swap_used_bytes",
     "pressure": "normal" | "warn" | "critical" | None, "thermal": {"state", "speed_limit"}, "ac", "run_bytes"}
A kill (one line of soak/kills.jsonl): {"kind": "node_worker" | "trainer", "t", "elapsed_s", "pid",
    "session_before", "session_after", "recovered_t", "recovery_s", "ok", "error"?, "phase_at_kill"}
A resume record (run/resumes.jsonl, written by the run when it resumes with --witness): {"session",
    "resumed_from_seq", "checkpoint_time", "time", "updates", "field_differences", "learning_rate" (resume.rate_report),
    "shuffle_generator" (resume.shuffle_report; information)}

    judge_9_1(sup_events, kills, *, nan_triggers, explanations, ended)
    judge_9_2(samples, kills, *, hour_s, hours, e0)          hourly decisions/s of training time
    memory_fit(samples, *, start_s, settle_s)               one slope, a level per run session
    judge_9_3(samples, *, hour_s, hours)
    judge_9_4(samples, kills, *, every_s, throughput_ok)
    judge_9_5(run_bytes, *, phase7_bytes_per_hour)            run_bytes: [(elapsed_s, bytes)]
    judge_9_6(kills, resumes, league, *, gate_integrity, loss_gaps, version_files, samples)
    judge_9_7(league, *, games)       judge_9_8(final_eval, *, games)
    projection_9_9(league, *, soak_s, disk_bytes_per_hour)
    judge_9_11(cfg, final_cfg, start_record, readback, *, live_calc_hash)
    judge_9_12(cfg, audit_state)
    judge_7_2_soak(kills, resumes, league, *, loss_gaps, version_files) -> {"7.2a".."7.2d": result}
    judge_7_8a(judge78, kills, *, every_s)                   monitor.judge_7_8 with the planned restart's gaps excused
Every judge returns a dict with "ok" (bool) and "failed" (the reasons, empty when ok) beside its measurements.
"""
from __future__ import annotations

import json
from pathlib import Path

from vespasian.verify.thresholds9 import THRESHOLDS as T

PRESSURE = {1: "normal", 2: "warn", 4: "critical"}


def _res(failed: list, **measured) -> dict:
    return {"ok": not failed, "failed": list(failed), **measured}


# ---------------------------------------------------------------------------------------------- reading
def read_jsonl(path) -> list:
    p = Path(path)
    if not p.exists():
        return []
    out = []
    for line in p.read_text().splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue                                   # a line cut short by a kill
    return out


def _down_windows(kills, pad: float = 0.0) -> list:
    """[(start, end)] unix times from each planned kill to its recovery (padded)."""
    out = []
    for k in kills or []:
        end = k.get("recovered_t") or (k["t"] + 600.0)
        out.append((float(k["t"]) - pad, float(end) + pad))
    return out


def _inside(t: float, windows) -> bool:
    return any(a <= t <= b for a, b in windows)


# ---------------------------------------------------------------------------------------------- 9.2 throughput
def _training_intervals(samples, kills):
    """(midpoint elapsed, wall dt, training dt, decisions) for consecutive samples of one live session. Training time
    is an interval whose two samples are fresh heartbeats of the same session, both in phase "train", outside a
    planned kill's down time."""
    down = _down_windows(kills)
    out = []
    for a, b in zip(samples, samples[1:]):
        ha, hb = a.get("hb") or {}, b.get("hb") or {}
        dt = float(b["elapsed_s"]) - float(a["elapsed_s"])
        if dt <= 0:
            continue
        same = ha.get("session") is not None and ha.get("session") == hb.get("session") \
            and ha.get("fresh", True) and hb.get("fresh", True)
        dd = (int(hb.get("decisions") or 0) - int(ha.get("decisions") or 0)) if same else 0
        dd = max(dd, 0)
        training = same and ha.get("phase") == "train" and hb.get("phase") == "train" \
            and not _inside(float(a["t"]), down) and not _inside(float(b["t"]), down)
        mid = (float(a["elapsed_s"]) + float(b["elapsed_s"])) / 2
        out.append((mid, dt, dt if training else 0.0, dd if training else 0, dd))
    return out


def hourly(samples, kills, *, hour_s: float, hours: float) -> list:
    n = int(round(hours))
    acc = [{"hour": h + 1, "train_s": 0.0, "decisions": 0, "wall_s": 0.0, "wall_decisions": 0} for h in range(n)]
    for mid, dt, tdt, dd, wall_dd in _training_intervals(samples, kills):
        h = int(mid // hour_s)
        if 0 <= h < n:
            acc[h]["train_s"] += tdt
            acc[h]["decisions"] += dd
            acc[h]["wall_s"] += dt
            acc[h]["wall_decisions"] += wall_dd
    for x in acc:
        x["rate"] = x["decisions"] / x["train_s"] if x["train_s"] > 0 else None
        x["wall_rate"] = x["wall_decisions"] / hour_s
    return acc


def judge_9_2(samples, kills, *, hour_s: float = 3600, hours: float = 8, e0: float) -> dict:
    M = T["9.2"]
    hs = hourly(samples, kills, hour_s=hour_s, hours=hours)
    failed = []
    base = hs[M["baseline_hour"] - 1]["rate"] if len(hs) >= M["baseline_hour"] else None
    if base is None or base <= 0:
        failed.append("no_training_in_the_baseline_hour")
        return _res(failed, hours=hs, baseline=base, e0=e0)
    final = hs[-1]["rate"]
    if final is None or final < M["final_vs_baseline"] * base:
        failed.append(f"final_hour_below_{M['final_vs_baseline']}_of_hour_{M['baseline_hour']}")
    low = [x["hour"] for x in hs if x["rate"] is None or x["rate"] < M["any_hour_vs_baseline"] * base]
    if low:
        failed.append(f"hour_below_{M['any_hour_vs_baseline']}_of_hour_{M['baseline_hour']}: {low}")
    if base < M["baseline_min_decisions_per_s"]:
        failed.append(f"hour_{M['baseline_hour']}_below_{M['baseline_min_decisions_per_s']:g}_decisions_per_s")
    return _res(failed, hours=hs, baseline=base, final=final, e0=e0,
                ratios={x["hour"]: (x["rate"] / base if x["rate"] is not None else None) for x in hs},
                reading="decisions per second of training time (gate checks and planned restarts left out); "
                        "wall_rate is beside it")


# ---------------------------------------------------------------------------------------------- 9.3 memory
def _slope(points) -> float | None:
    n = len(points)
    if n < 2:
        return None
    mx = sum(x for x, _ in points) / n
    my = sum(y for _, y in points) / n
    sxx = sum((x - mx) ** 2 for x, _ in points)
    return None if sxx == 0 else sum((x - mx) * (y - my) for x, y in points) / sxx


def memory_fit(samples, *, start_s: float, settle_s: float) -> dict:
    """One least-squares slope (bytes per hour) shared by every run session, each with its own level, over samples
    from start_s on, each session's first settle_s seconds left out; and the plain one-line slope beside it."""
    first: dict = {}
    for s in samples:
        sess = (s.get("hb") or {}).get("session")
        if sess is not None and s.get("memory_bytes") and sess not in first:
            first[sess] = float(s["elapsed_s"])
    by: dict = {}
    plain = []
    for s in samples:
        e = float(s["elapsed_s"])
        sess = (s.get("hb") or {}).get("session")
        mem = s.get("memory_bytes")
        if e < start_s or not mem or sess is None or not (s.get("hb") or {}).get("fresh", True):
            continue
        plain.append((e / 3600.0, float(mem)))
        if e - first[sess] < settle_s:
            continue
        by.setdefault(sess, []).append((e / 3600.0, float(mem)))
    sxy = sxx = 0.0
    for pts in by.values():
        mx = sum(x for x, _ in pts) / len(pts)
        my = sum(y for _, y in pts) / len(pts)
        sxy += sum((x - mx) * (y - my) for x, y in pts)
        sxx += sum((x - mx) ** 2 for x, _ in pts)
    return {"slope": sxy / sxx if sxx > 0 else None, "plain_slope": _slope(plain), "sessions": len(by),
            "points": sum(len(p) for p in by.values())}


def judge_9_3(samples, *, hour_s: float = 3600, hours: float = 8) -> dict:
    M = T["9.3"]
    scale = hour_s / 3600.0
    start = (hours - M["window_last_hours"]) * hour_s
    fit = memory_fit(samples, start_s=start, settle_s=M["settle_s"] * scale)
    slope = fit["slope"]
    if slope is not None:
        slope = slope / scale                             # bytes per (scaled) hour of the soak
    mems = [int(s.get("memory_bytes") or 0) for s in samples]
    peak = max(mems) if mems else None
    swaps = [int(s["swap_used_bytes"]) for s in samples if s.get("swap_used_bytes") is not None]
    swap_growth = (max(swaps) - swaps[0]) if swaps else None
    critical = [s["elapsed_s"] for s in samples if s.get("pressure") == M["never_pressure"]]
    failed = []
    if slope is None:
        failed.append("no_memory_samples_in_the_window")
    elif slope >= M["max_slope_bytes_per_hour"]:
        failed.append(f"slope_{slope / 1e6:.1f}_MB_per_hour_not_below_{M['max_slope_bytes_per_hour'] / 1e6:g}")
    if peak is None or peak >= M["max_peak_bytes"]:
        failed.append("peak_not_below_12_GB")
    if swap_growth is None or swap_growth >= M["max_swap_growth_bytes"]:
        failed.append("swap_growth_not_below_1_GB")
    if critical:
        failed.append(f"memory_pressure_critical_at_{critical[:5]}")
    plain = fit["plain_slope"] / scale if fit["plain_slope"] is not None else None
    return _res(failed, slope_bytes_per_hour=slope, plain_slope_bytes_per_hour=plain, sessions=fit["sessions"],
                points=fit["points"], peak_bytes=peak, swap_growth_bytes=swap_growth, critical_at=critical,
                window_start_s=start)


# ---------------------------------------------------------------------------------------------- 9.4 heat
def _excused(t0: float, t1: float, kills, every_s: float) -> bool:
    """A gap explained by a planned restart: it starts no earlier than 2 samples before a planned kill and ends
    within 2 samples after that kill's recovery."""
    for k in kills or []:
        end = k.get("recovered_t") or k["t"]
        if float(k["t"]) - 2 * every_s <= t0 and t1 <= float(end) + 2 * every_s:
            return True
    return False


def judge_9_4(samples, kills, *, every_s: float = 60, throughput_ok: bool) -> dict:
    rows = [s for s in samples if (s.get("thermal") or {}).get("state") is not None]
    max_gap = T["9.4"]["max_gap_s"] * every_s / 60.0
    gaps, excused = [], []
    for a, b in zip(rows, rows[1:]):
        if float(b["t"]) - float(a["t"]) > max_gap:
            (excused if _excused(float(a["t"]), float(b["t"]), kills, every_s) else gaps).append(
                [float(a["t"]), float(b["t"])])
    limits = [int(s["thermal"]["speed_limit"]) for s in rows if s["thermal"].get("speed_limit") is not None]
    states = sorted({str(s["thermal"]["state"]) for s in rows})
    failed = []
    if not rows:
        failed.append("no_thermal_readings")
    if gaps:
        failed.append("thermal_reading_gap")
    if not throughput_ok:
        failed.append("9.2_failed")
    return _res(failed, readings=len(rows), gaps=gaps, excused=excused, min_speed_limit=min(limits) if limits else None,
                speed_limit_reported=bool(limits), states=states)


# ---------------------------------------------------------------------------------------------- 9.5 disk
def judge_9_5(run_bytes, *, phase7_bytes_per_hour: float | None, hour_s: float = 3600) -> dict:
    M = T["9.5"]
    pts = [(float(e) / hour_s, float(b)) for e, b in run_bytes]
    rate = _slope(pts)
    failed = []
    out = {"bytes_per_hour": rate, "phase7_bytes_per_hour": phase7_bytes_per_hour, "waiting_for": None}
    if rate is None:
        failed.append("no_disk_samples")
        return _res(failed, **out)
    end_h, end_b = pts[-1]
    proj = end_b + rate * (M["projection_days"] * 24 - end_h)
    out["projection_30_days_bytes"] = proj
    if proj >= M["max_projection_bytes"]:
        failed.append(f"projection_{proj / 1e9:.1f}_GB_not_below_25")
    if phase7_bytes_per_hour is None:
        failed.append("phase_7_rate_missing (7.7d has not run on the soak's copy yet)")
        out["waiting_for"] = "7.7d"
    else:
        ratio = rate / phase7_bytes_per_hour if phase7_bytes_per_hour > 0 else None
        out["ratio_to_phase_7"] = ratio
        if ratio is None or abs(ratio - 1.0) > M["rate_tolerance"]:
            failed.append("growth_not_within_25_percent_of_phase_7")
    return _res(failed, **out)


# ---------------------------------------------------------------------------------------------- 9.1 stays up
def _explained(kind: str, at: float, explanations) -> str | None:
    for x in explanations or []:
        if x.get("kind") == kind and abs(float(x["at"]) - float(at)) <= 60.0 and str(x.get("why") or "").strip():
            return x["why"]
    return None


def judge_9_1(sup_events, kills, *, nan_triggers, explanations, ended: str) -> dict:
    M = T["9.1"]
    within = M["planned_restart_within_s"]
    crashes = [e for e in sup_events or [] if e.get("event") == "crash"]
    planned, unplanned = [], []
    for c in crashes:
        w = float(c["wall"])
        (planned if any(float(k["t"]) <= w <= float(k["t"]) + within for k in kills or [])
         else unplanned).append(w)
    unexplained = [w for w in unplanned if _explained("restart", w, explanations) is None]
    nan_unexplained = [t for t in nan_triggers or [] if _explained("nan", t, explanations) is None]
    unrecovered = []
    if any(e.get("event") == "crash_loop" for e in sup_events or []):
        unrecovered.append("crash_loop")
    if ended != "stopped_by_watcher":
        unrecovered.append(f"the run ended before the soak's end ({ended})")
    unrecovered += [f"planned {k['kind']} kill not recovered: {k.get('error')}" for k in kills or [] if not k.get("ok")]
    failed = []
    if len(unrecovered) > M["max_unrecovered"]:
        failed.append("unrecovered_failures")
    if len(unplanned) > M["max_unplanned_restarts"]:
        failed.append(f"{len(unplanned)}_unplanned_restarts_above_{M['max_unplanned_restarts']}")
    if unexplained:
        failed.append("unplanned_restart_not_explained")
    if nan_unexplained:
        failed.append("nan_guard_trigger_not_explained")
    return _res(failed, unrecovered=unrecovered, planned_restarts=planned, unplanned_restarts=unplanned,
                unexplained=unexplained, nan_triggers=list(nan_triggers or []), nan_unexplained=nan_unexplained,
                ended=ended)


# ---------------------------------------------------------------------------------------------- 9.6 recovery
def _versions_ok(league: dict, version_files) -> tuple:
    vs = [r["version"] for r in league.get("records", [])]
    ok = vs == list(range(len(vs))) and (version_files is None or sorted(version_files) == vs)
    return ok, vs


def _resume_after(kill: dict, resumes) -> dict | None:
    for r in resumes or []:
        if r.get("session") == kill.get("session_after") and float(r.get("time", 0)) >= float(kill["t"]):
            return r
    return None


def judge_9_6(kills, resumes, league, *, gate_integrity, loss_gaps, version_files, samples) -> dict:
    M = T["9.6"]
    failed, per = [], {}
    for kind in M["kills"]:
        ks = [k for k in kills or [] if k["kind"] == kind]
        if not ks:
            failed.append(f"planned_{kind}_kill_missing")
            continue
        k = ks[0]
        entry = {"recovered": bool(k.get("ok")), "recovery_s": k.get("recovery_s"), "error": k.get("error"),
                 "session_before": k.get("session_before"), "session_after": k.get("session_after")}
        if not k.get("ok"):
            failed.append(f"{kind}_not_recovered")
        if k.get("session_after") is not None and k.get("session_after") == k.get("session_before"):
            entry["work_lost_s"] = 0.0                    # replaced inside the session: no checkpointed work lost
        else:
            r = _resume_after(k, resumes)
            if r is None:
                failed.append(f"{kind}_no_resume_record")
                entry["work_lost_s"] = None
            else:
                entry["work_lost_s"] = round(float(k["t"]) - float(r["checkpoint_time"]), 3)
                entry["resumed_at_updates"] = r.get("updates")
                after = [int((s.get("hb") or {}).get("updates") or 0) for s in samples or []
                         if (s.get("hb") or {}).get("session") == r["session"]
                         and (s.get("hb") or {}).get("phase") != "start"]     # before its restore: 0 updates
                if after and min(after) < int(r.get("updates") or 0):
                    failed.append(f"{kind}_updates_went_back_after_the_resume")
        if entry.get("work_lost_s") is not None and entry["work_lost_s"] > M["max_work_lost_s"]:
            failed.append(f"{kind}_work_lost_above_600_s")
        per[kind] = entry
    vok, vs = _versions_ok(league, version_files)
    if not vok:
        failed.append("version_numbers")
    if not (gate_integrity or {}).get("ok"):
        failed.append("gate_games_counted_twice_or_mismatched")
    if loss_gaps:
        failed.append("loss_steps_gap")
    return _res(failed, kills=per, versions=vs, gate_integrity=gate_integrity, loss_gaps=list(loss_gaps or []))


# ---------------------------------------------------------------------------------------------- 7.2 from the soak
def judge_7_2_soak(kills, resumes, league, *, loss_gaps, version_files) -> dict:
    """7.2a-d on the soak's planned trainer kill (9.6's kill; design note): the resume record's field comparison and
    at least one gate check committed by the resumed session (the gate fires and acts after the kill), work lost,
    version numbers, loss steps."""
    from vespasian.ops.resume import rate_report

    every = 600.0
    k = next((x for x in kills or [] if x["kind"] == "trainer"), None)
    r = _resume_after(k, resumes) if k else None
    after = [c["check"] for c in league.get("checks", []) if r and c.get("session") == r.get("session")]
    a_fail = []
    if k is None:
        a_fail.append("no_trainer_kill")
    elif r is None:
        a_fail.append("no_resume_record")
    else:
        if r.get("field_differences"):
            a_fail.append(f"fields_differ: {r['field_differences']}")
        if not after:
            a_fail.append("no_gate_check_after_the_resume")
    lost = round(float(k["t"]) - float(r["checkpoint_time"]), 3) if k and r else None
    vok, vs = _versions_ok(league, version_files)
    return {
        "7.2a": _res(a_fail, resumed_from_seq=r and r.get("resumed_from_seq"),
                     field_differences=r and r.get("field_differences"), checks_after_resume=after,
                     learning_rate=(r or {}).get("learning_rate") or rate_report(None, None),      # information only
                     killed_at=k and k.get("t")),
        "7.2b": _res([] if lost is not None and lost <= every else ["work_lost_above_one_interval"],
                     work_lost_s=lost, interval_s=every),
        "7.2c": _res([] if vok else ["version_numbers"], versions=vs, version_files=version_files),
        "7.2d": _res(["loss_steps_gap"] if loss_gaps else [], gaps=list(loss_gaps or [])),
    }


# ---------------------------------------------------------------------------------------------- 7.8a on the soak
def judge_7_8a(judge78: dict, kills, *, every_s: float = 60) -> dict:
    series, excused = {}, {}
    ok = bool(judge78.get("start_record_equal")) and not judge78.get("missing")
    for name, e in (judge78.get("series") or {}).items():
        keep, ex = [], []
        for g in e.get("gaps") or []:
            if isinstance(g, (list, tuple)) and len(g) == 2 and _excused(float(g[0]), float(g[1]), kills, every_s):
                ex.append([float(g[0]), float(g[1])])
            else:
                keep.append(g)
        if ex:
            excused[name] = ex
        series[name] = dict(e, gaps=keep)
        ok = ok and e.get("rows", 0) > 0 and not keep and not e.get("short")
    failed = [] if ok else ["series_missing_gapped_or_short_or_start_record_differs"]
    return _res(failed, series=series, excused=excused, missing=judge78.get("missing"),
                start_record_equal=judge78.get("start_record_equal"))


# ---------------------------------------------------------------------------------------------- 9.7, 9.8, 9.9
def judge_9_7(league: dict, *, games: int) -> dict:
    M = T["9.7"]
    checks = league.get("checks", [])
    recs = league.get("records", [])
    bad = []
    for c in checks:
        vb = c.get("vs_best") or {}
        if int(vb.get("games") or 0) != games or vb.get("rate") is None:
            bad.append({"check": c.get("check"), "vs_best": vb})
        for bot in ("random", "maxdamage"):
            y = (c.get("yardstick_detail") or {}).get(bot)
            if not y or int(y.get("games") or 0) != games:
                bad.append({"check": c.get("check"), "yardstick": bot})
    for r in recs:
        for bot in ("random", "maxdamage"):
            if (r.get("yardsticks") or {}).get(bot) is None:
                bad.append({"version": r["version"], "yardstick": bot})
    promoted = [r for r in recs if r["version"] > 0]
    failed = []
    if len(checks) < M["min_checks"]:
        failed.append(f"{len(checks)}_checks_below_{M['min_checks']}")
    if len(promoted) < M["min_promotions"]:
        failed.append("no_promotion_over_V0")
    if any(not isinstance(r.get("rating"), (int, float)) for r in promoted):
        failed.append("promoted_version_without_rating")
    if bad:
        failed.append("incomplete_records")
    return _res(failed, checks=len(checks), promotions=len(promoted), incomplete=bad[:20],
                ratings={r["version"]: r.get("rating") for r in recs})


def judge_9_8(final_eval: dict | None, *, games: int) -> dict:
    M = T["9.8"]
    if not final_eval:
        return _res(["final_evaluation_missing"], final_eval=None)
    n = int(final_eval.get("games") or 0)
    rate = float(final_eval["score"]) / n if n else None
    failed = []
    if n != games:
        failed.append(f"{n}_games_not_{games}")
    if final_eval.get("opponent") != M["opponent"] or final_eval.get("sampling") != M["sampling"]:
        failed.append("not_trimmed_sampling_against_the_random_bot")
    if rate is None or rate < M["min_rate"]:
        failed.append("win_rate_below_70_percent")
    return _res(failed, rate=rate, games=n, final_eval=final_eval)


def projection_9_9(league: dict, *, soak_s: float, disk_bytes_per_hour: float | None) -> dict:
    days = soak_s / 86_400.0
    tr = league.get("trainer") or {}
    checks = league.get("checks", [])
    promoted = [r for r in league.get("records", []) if r["version"] > 0]
    games = int(tr.get("games") or 0)

    def mean(xs):
        xs = [x for x in xs if x is not None]
        return sum(xs) / len(xs) if xs else None
    items = {"games_per_day": games / days if days else None,
             "checks_per_day": len(checks) / days if days else None,
             "seconds_per_check": mean([c.get("eval_seconds") for c in checks]),
             "rating_games_per_promotion": mean([(r.get("games") or {}).get("rating") for r in promoted]),
             "top_choice_games_per_promotion": mean([(r.get("games") or {}).get("top_choice") for r in promoted]),
             "draw_cap_rate": ((int(tr.get("draws") or 0) + int(tr.get("capped") or 0)) / games) if games else None,
             "disk_bytes_per_day": disk_bytes_per_hour * 24 if disk_bytes_per_hour is not None else None}
    missing = [k for k in T["9.9"]["items"] if items.get(k) is None]
    return _res([f"not_stated: {missing}"] if missing else [], items=items, soak_days=days)


# ---------------------------------------------------------------------------------------------- 9.11, 9.12
def config_differences(cfg: dict, final_cfg: dict, skip=("run_seed",)) -> list:
    """Dotted keys whose values differ (every leaf compared; the soak's own run seed is the one allowed
    difference)."""
    out = []

    def walk(a, b, path):
        if isinstance(a, dict) and isinstance(b, dict):
            for k in sorted(set(a) | set(b)):
                if not path and k in skip:
                    continue
                walk(a.get(k, "<missing>"), b.get(k, "<missing>"), path + (k,))
        elif a != b or type(a) is not type(b):
            out.append(".".join(path))
    walk(cfg, final_cfg, ())
    return out


def aggregate_readback(d) -> list | None:
    """The per-worker readback files (engine/src/readback.js) merged per worker slot; None when the folder is absent
    or empty (the readback was not on)."""
    p = Path(d)
    files = sorted(p.glob("worker-*.json")) if p.is_dir() else []
    by: dict = {}
    for f in files:
        try:
            x = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        by.setdefault(int(x["worker"]), []).append(x)
    if not by:
        return None
    out = []
    for w in sorted(by):
        xs = by[w]
        fmt: dict = {}
        for x in xs:
            for k, n in (x.get("format_ids") or {}).items():
                fmt[k] = fmt.get(k, 0) + int(n)
        hashes = sorted({str(x.get("calculator_build_hash")) for x in xs})
        cach = sorted({str(x.get("caching")) for x in xs})
        # format_id: the one id read back, None when the slot never played a game, the sorted list otherwise
        out.append({"worker": w, "format_id": (next(iter(fmt)) if len(fmt) == 1 else (sorted(fmt) or None)),
                    "format_ids": fmt, "calculator_build_hash": hashes[0] if len(hashes) == 1 else hashes,
                    "manifest_ok": all(bool(x.get("manifest_ok")) for x in xs),
                    "other_fact_calls": sum(int(x.get("other_fact_calls") or 0) for x in xs),
                    "smogon_calc_loaded": any(bool(x.get("smogon_calc_loaded")) for x in xs),
                    "caching": cach[0] if len(cach) == 1 else cach, "games": sum(int(x.get("games") or 0) for x in xs),
                    "incarnations": len(xs), "purposes": sorted({str(x.get("purpose")) for x in xs})})
    return out


def judge_9_11(cfg: dict, final_cfg: dict, start_record: dict | None, readback, *, live_calc_hash: str | None) -> dict:
    from vespasian.config import FROZEN

    M = T["9.11"]
    failed = []
    diffs = config_differences(cfg, final_cfg)
    if diffs:
        failed.append("soak_configuration_differs_from_the_final_one")
    if dict(cfg.get("frozen") or {}) != dict(FROZEN):
        failed.append("frozen_block_differs_from_config_FROZEN")
    if (cfg.get("opponent_mix") or {}).get("past_share") != M["past_share"]:
        failed.append("opponent_mix_not_80_20")
    if cfg.get("calculator_build_hash") != M["calculator_build_hash"]:
        failed.append("calculator_build_not_phase_3s")
    if live_calc_hash != cfg.get("calculator_build_hash"):
        failed.append("live_calculator_build_differs")
    actual = (start_record or {}).get("actual") or {}
    live_diff = [k for k in ("format_id", "workers", "transport", "operating_point", "ppo_passes")
                 if actual.get(k) != (cfg.get("frozen") or {}).get(k)]
    if not start_record or not start_record.get("equal") or live_diff:
        failed.append(f"start_record_differs: {live_diff}")
    rb = "not built" if readback is None else "read"
    bad_workers, idle, played = [], [], []
    if readback is None:
        failed.append("worker_readback_not_built (format id, calculator build, manifest, fact calls per worker)")
    else:
        if len(readback) != FROZEN["workers"]:
            failed.append(f"workers_read_back_{len(readback)}_not_{FROZEN['workers']}")
        # A slot that never played a game in the whole soak has no format to read back (the bridge fills slot 0's
        # games in flight first: a development run's few games can leave slots idle). It is listed, not failed; its
        # calculator build, manifest check and damage calls are still judged. No game in any slot fails.
        idle = [int(w["worker"]) for w in readback if not int(w.get("games") or 0)]
        played = [int(w["worker"]) for w in readback if int(w.get("games") or 0)]
        if not played:
            failed.append("no_worker_played_a_game")
        for w in readback:
            fmt_bad = bool(int(w.get("games") or 0)) and w.get("format_id") != FROZEN["format_id"]
            if (fmt_bad
                    or w.get("calculator_build_hash") != cfg.get("calculator_build_hash")
                    or not w.get("manifest_ok") or int(w.get("other_fact_calls") or 0) > M["max_other_fact_calls"]
                    or w.get("smogon_calc_loaded")
                    or w.get("caching", cfg.get("caching")) != cfg.get("caching")):
                bad_workers.append(w)
        if bad_workers:
            failed.append("worker_readback_differs")
    return _res(failed, config_differences=diffs, start_record_differences=live_diff, readback=rb,
                bad_workers=bad_workers[:8], calculator_build_hash=cfg.get("calculator_build_hash"),
                idle_slots=idle if readback is not None else None,
                slots_played=played if readback is not None else None)


def judge_9_12(cfg: dict, audit_state: dict) -> dict:
    failed = []
    if cfg.get("caching") != T["9.12"]["caching"]:
        failed.append("caching_not_off (the 1-in-1,000 audit would be judged; not built: Phase 3 decided caching "
                      "is not needed)")
    if audit_state.get("cache_code_files") or audit_state.get("loaded_cache_modules"):
        failed.append("cache_code_present_or_loaded")
    return _res(failed, caching=cfg.get("caching"), audit=audit_state)


# ---------------------------------------------------------------------------------------------- one soak folder
def load(out_dir) -> dict:
    """The watcher's files and the run folder's records of one soak (soakrun.run_soak's out_dir)."""
    out = Path(out_dir)
    rd = out / "run"

    def js(p):
        try:
            return json.loads(Path(p).read_text())
        except (OSError, ValueError):
            return None
    samples = read_jsonl(out / "samples.jsonl")
    return {"out": out, "run": rd, "samples": samples, "kills": read_jsonl(out / "kills.jsonl"),
            "sup_events": read_jsonl(rd / "supervisor.jsonl"), "resumes": read_jsonl(rd / "resumes.jsonl"),
            "league": js(rd / "league.json") or {}, "summary": js(out / "summary.json") or {},
            "final_eval": js(out / "final-eval.json"), "explanations": js(out / "explanations.json") or [],
            "cfg": js(rd / "run-config.json") or {}, "start_record": js(rd / "start-record.json"),
            "readback": js(out / "worker-readback.json"),
            "run_bytes": [(s["elapsed_s"], s["run_bytes"]) for s in samples if s.get("run_bytes") is not None]}


def first_window(d: dict) -> dict:
    """The soak as it stood at its 8-hour mark (soak_s), for every 9.x check, 7.2 and 7.8a: a soak extended for 6.8
    (orchestrator decision 2026-12-21) keeps running past it, and nothing written after the mark is read. Samples,
    kills, supervisor events, resume records and disk samples up to the mark; the league as copied then
    (league-8h.json); "ended" as it was at the mark ("running" there reads as the watcher's stop). A soak without an
    extension is returned whole."""
    sm = d.get("summary") or {}
    if "extension" not in sm:
        return dict(d, ended=sm.get("ended") or "unknown")
    soak_s = float(sm["soak_s"])
    cut_t = float(sm["t0"]) + soak_s
    lg8 = None
    try:
        lg8 = json.loads((Path(d["out"]) / "league-8h.json").read_text())
    except (OSError, ValueError, KeyError, TypeError):
        lg8 = None
    at8 = sm.get("ended_at_8h") or sm.get("ended") or "unknown"
    return dict(d, samples=[x for x in d["samples"] if float(x["elapsed_s"]) <= soak_s],
                kills=[k for k in d["kills"] if float(k.get("elapsed_s", 0)) <= soak_s],
                sup_events=[e for e in d["sup_events"] if float(e.get("wall", 0)) <= cut_t],
                resumes=[r for r in d["resumes"] if float(r.get("time", 0)) <= cut_t],
                run_bytes=[b for b in d["run_bytes"] if float(b[0]) <= soak_s],
                league=lg8 if lg8 is not None else {"checks": [], "records": [], "missing": "league-8h.json"},
                ended="stopped_by_watcher" if at8 == "running" else at8)


def judge_6_8_extended(j68: dict, extension: dict | None) -> dict:
    """6.8 judged on the whole run, the soak's extension included; when the extension reached its cap (or its time
    limit, or the run stopped) without V3 the failure says so."""
    out = dict(j68, extension=extension)
    if extension and not j68.get("ok") and extension.get("ended_because") != "v3":
        why = extension.get("ended_because")
        n = extension.get("checks_added")
        if why == "cap":
            msg = f"no V3 after the 8-hour soak and {n} further gate checks (the cap)"
        elif why == "time":
            msg = f"no V3 after the 8-hour soak: the extension's time limit passed after {n} further gate checks"
        else:
            msg = f"no V3: the extension ended ({why}) after {n} further gate checks"
        out["failed"] = [msg] + list(j68.get("failed") or [])
    return out


def version_files(run_dir) -> list:
    out = []
    for p in (Path(run_dir) / "versions").glob("V*.pt"):
        try:
            out.append(int(p.stem[1:]))
        except ValueError:
            continue
    return sorted(out)


def loss_gaps(run_dir) -> list:
    from vespasian.ops import monitor

    return monitor.gaps(monitor.read_series(run_dir, "losses"), kind="step")


def analyze(out_dir, *, final_cfg: dict, e0: float, hours: float = None, hour_s: float = 3600.0,
            phase7_bytes_per_hour: float | None = None, live_calc_hash: str | None = None, final_games: int = None,
            gate_games: int = None, audit_state: dict | None = None, min_promotions: int = 3,
            kinds=("node_worker", "trainer")) -> dict:
    """Every check the soak judges, by id: 9.1-9.9, 9.11, 9.12, 6.8 (with 6.6a, 6.13d, 6.15e from its result),
    7.2a-d and 7.8a. 9.10 is the clean-start command's (ops/cleanstart.py)."""
    from vespasian.league import loop
    from vespasian.ops import killmatrix, monitor

    whole = load(out_dir)
    d = first_window(whole)            # every 9.x check, 7.2 and 7.8a: the first 8 h only (6.8 reads the whole run)
    hours = float(T["soak"]["hours"] if hours is None else hours)
    every = float(d["summary"].get("every_s") or T["soak"]["sample_every_s"])
    soak_s = float(d["summary"].get("soak_s") or hours * hour_s)
    rd = d["run"]
    league = d["league"]
    kills = [k for k in d["kills"] if k.get("kind") in kinds]
    vfiles = version_files(rd)
    lgaps = loss_gaps(rd)
    integ = killmatrix.gate_integrity(rd) if (rd / "league.json").exists() else {"ok": False, "missing": True}
    nan = [float(t) for t in ((league.get("trainer") or {}).get("nan_guard") or {}).get("triggers", [])]
    r = {}
    r["9.2"] = judge_9_2(d["samples"], kills, hour_s=hour_s, hours=hours, e0=e0)
    r["9.1"] = judge_9_1(d["sup_events"], kills, nan_triggers=nan, explanations=d["explanations"],
                         ended=d["ended"])
    r["9.3"] = judge_9_3(d["samples"], hour_s=hour_s, hours=hours)
    r["9.4"] = judge_9_4(d["samples"], kills, every_s=every, throughput_ok=r["9.2"]["ok"])
    r["9.5"] = judge_9_5(d["run_bytes"], phase7_bytes_per_hour=phase7_bytes_per_hour, hour_s=hour_s)
    r["9.6"] = judge_9_6(kills, d["resumes"], league, gate_integrity=integ, loss_gaps=lgaps, version_files=vfiles,
                         samples=d["samples"])
    games = int(gate_games if gate_games is not None else 2 * int((d["cfg"].get("gate") or {}).get("pairs", 500)))
    r["9.7"] = judge_9_7(league, games=games)
    fg = int(final_games if final_games is not None else T["9.8"]["games"])
    r["9.8"] = judge_9_8(d["final_eval"], games=fg)
    r["9.9"] = projection_9_9(league, soak_s=soak_s, disk_bytes_per_hour=r["9.5"].get("bytes_per_hour"))
    r["9.11"] = judge_9_11(d["cfg"], final_cfg, d["start_record"], d["readback"], live_calc_hash=live_calc_hash)
    r["9.12"] = judge_9_12(d["cfg"], audit_state or {"cache_code_files": [], "loaded_cache_modules": []})
    try:
        j68 = loop.judge_6_8(rd, min_promotions=min_promotions)
    except (OSError, ValueError, KeyError) as e:
        j68 = {"ok": False, "failed": [f"league.json unreadable: {type(e).__name__}: {e}"]}
    r["6.8"] = judge_6_8_extended(j68, whole["summary"].get("extension"))
    r.update(judge_7_2_soak(kills, d["resumes"], league, loss_gaps=lgaps, version_files=vfiles))
    t0 = d["summary"].get("t0")
    run_every = float((d["cfg"].get("dev_run") or {}).get("sample_every_s", 60))   # the run's own sampler
    j78 = monitor.judge_7_8(rd, soak_s, sample_every_s=run_every, since_t=t0)
    r["7.8a"] = judge_7_8a(j78, kills, every_s=run_every)
    return r
