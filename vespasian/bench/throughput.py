"""Check 1.7: throughput through the bridge with the do-nothing Python policy.

    run(duration_s, warmup_s=60, sample_every_s=60, formal=True, out_dir=None, **settings) -> {
        "decisions_per_s",            # all decisions, both players, forced ones included (as S0 counted),
                                      # mean over the whole measured window (after the warm-up)
        "bridged_decisions_per_s",    # decisions that crossed the bridge (more than one legal option)
        "games", "samples": [{"t", "decisions", "bridged", "games", "rss_bytes"}], "env": [snapshot, ...],
        "settings": {"workers", "transport", "operating_point", "format_id"},
        "memory_growth_last_window",  # fraction: RSS of all bridge processes, end vs start of the last
                                      # 15 minutes (the last min(15 min, duration) when not formal)
        "per_minute", "min_minute_decisions_per_s", "last_5min_decisions_per_s", "s0_fraction", ...
    }
    Settings always come from vespasian.config.run_config: the frozen 8 workers, TCP loopback and full-load
    operating point (all 8 cores, default priority, no pinning). Any other value raises FrozenSettingError
    before anything starts (check 1.7c). Power and heat (`pmset -g batt`, thermal state) are logged at the
    start, at least once a minute and at the end (standing rule; check 1.7c).

Team pools are built inside each worker before the timed window (building a team takes about 14 ms),
then a warm-up runs, then the measured window. RSS = resident memory of the 8 workers plus this process.
Output files (samples.jsonl, env.jsonl, result.json) go under runs/phase-1/ (git-ignored).

Facts option (Phase 3, U12, check 3.7): run(..., facts={"mode": "verify" | "production"}) sets up the same
bench, but every worker computes the deciding player's facts (the whole C10/C11 scope, uncached, with the
in-game narrowing of both players; engine/src/calc/session.js) at every decision with more than one legal
option and sends them in the decide frame. Only the decide frames that carry facts count toward 3.7. The
result then also has
        "fact_decisions_per_s"            mean over the whole measured window (3.7: >= F)
        "last_5min_fact_decisions_per_s"  mean over its last 5 minutes (3.7: >= F)
        "f", "passes_f"                   F (frozen, 800 since 2026-12-16; was 978) and whether both means reach it
        "cost_split_us"                   microseconds per fact decision over the window, summed over the 8
                                          workers: stateRead, modifiers, rolls, probabilities, narrowing (and,
                                          beside them, send: turning facts into the frame's form)
        "facts_per_decision", "not_computed_share", "fact_errors", "narrowing_errors", "caching": False
Output goes under runs/phase-3/throughput/ instead, and a progress line (check "3.7") is appended to
runs/phase-3/progress.jsonl at every sample.
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

from vespasian.bridge.policy import DoNothingPolicy
from vespasian.bridge.server import ROOT, BridgeServer, rss_bytes, settings_of
from vespasian.config import FROZEN, OPERATING_POINT, run_config
from vespasian.envlog import EnvLogger

FORMAL_MEMORY_WINDOW_S = 15 * 60


def _rate(a: dict, b: dict, key: str) -> float | None:
    dt = b["t"] - a["t"]
    return (b[key] - a[key]) / dt if dt > 0 else None


FACT_COST_KEYS = ("stateRead", "modifiers", "rolls", "probabilities", "narrowing", "send", "total")


def _fact_sums(srv) -> dict:
    """The workers' fact counters (their latest stats frames), summed over the 8 workers."""
    out = {"factDecisions": 0, "facts": 0, "notComputedFacts": 0, "notComputedIllusion": 0, "computations": 0,
           "narrowingErrors": 0, "factErrors": 0, "ns": {k: 0.0 for k in FACT_COST_KEYS}}
    for sl in srv.slots:
        st = sl.last_stats or {}
        f = st.get("facts") or {}
        for k in ("factDecisions", "facts", "notComputedFacts", "notComputedIllusion", "computations",
                  "narrowingErrors"):
            out[k] += f.get(k, 0) or 0
        for k in FACT_COST_KEYS:
            out["ns"][k] += (f.get("ns") or {}).get(k, 0) or 0
        out["factErrors"] += (st.get("c") or {}).get("factErrors", 0) or 0
    return out


def run(duration_s: float, warmup_s: float = 60, sample_every_s: float = 60, formal: bool = True,
        out_dir=None, *, games_per_worker: int = 32, teams_per_worker: int = 100, facts: dict | None = None,
        progress_path=None, **settings) -> dict:
    cfg = run_config(duration_s=duration_s, warmup_s=warmup_s, sample_every_s=sample_every_s, **settings)
    st = settings_of(cfg)
    expected = {k: FROZEN[k] for k in st}
    if st != expected:  # run_config already refuses this; asserted again before the run starts (1.7c)
        raise AssertionError(f"settings {st} differ from the frozen {expected}")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    phase_dir = "phase-3" if facts else "phase-1"
    out = Path(out_dir) if out_dir else ROOT / "runs" / phase_dir / "throughput" / stamp
    out.mkdir(parents=True, exist_ok=True)
    seed = int(cfg.get("seed", 0) or 0)
    env_every = min(30.0, float(sample_every_s))  # "at least once a minute", with margin
    samples: list[dict] = []
    t_wall_start = time.time()
    prog = None
    if facts:
        from vespasian.calc.progress import ProgressWriter
        prog = ProgressWriter(Path(progress_path) if progress_path else ROOT / "runs" / "phase-3" / "progress.jsonl",
                              "3.7", seed, None, facts.get("buildHash"), every_s=0)
    with EnvLogger(out / "env.jsonl", every_s=env_every) as env, \
            BridgeServer(cfg, mode="play", policy=DoNothingPolicy(seed), games_per_worker=games_per_worker,
                         teams_per_worker=teams_per_worker, respawn=True, log_dir=out / "workers",
                         facts=facts) as srv:
        srv.wait_ready(300)
        setup_s = time.time() - t_wall_start
        srv.go()
        srv.run_for(warmup_s)
        t0 = time.monotonic()
        sfh = open(out / "samples.jsonl", "w")

        def sample() -> None:
            tot = srv.totals()
            pids = srv.worker_pids() + [os.getpid()]
            rss = rss_bytes(pids)
            rec = {"t": time.monotonic() - t0, "decisions": tot["decisions"], "bridged": tot["bridged"],
                   "games": tot["games_finished"], "rss_bytes": sum(rss.values()), "rss_by_pid": rss,
                   "deaths": tot["deaths"], "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                   "workers": [{k: (sl.last_stats or {}).get(k) for k in
                                ("rss", "heapUsed", "heapTotal", "external", "sockBuffered", "pending", "games",
                                 "resolved")} for sl in srv.slots]}
            if facts:
                rec["fact_decisions"] = tot["fact_decisions"]
                rec["fact_sums"] = _fact_sums(srv)
                errs = rec["fact_sums"]["factErrors"] + rec["fact_sums"]["narrowingErrors"] + tot["deaths"]
                prog.update(tot["fact_decisions"], mismatches=0, errors=errs)
            samples.append(rec)
            sfh.write(json.dumps(rec) + "\n")
            sfh.flush()

        sample()
        next_s = t0 + sample_every_s
        end = t0 + duration_s
        while True:
            now = time.monotonic()
            if now >= end:
                break
            srv.pump(min(0.05, max(0.0, min(next_s, end) - now)))
            if time.monotonic() >= next_s and next_s < end - 1e-6:
                sample()
                next_s += sample_every_s
        sample()
        sfh.close()
        tot = srv.totals()
        events = list(srv.events)
        refusals = {"unavailable": 0, "invalid": 0}
        worker_counters = []
        for sl in srv.slots:
            c = (sl.last_stats or {}).get("c", {})
            worker_counters.append(c)
            refusals["unavailable"] += c.get("refusedUnavailable", 0)
            refusals["invalid"] += c.get("refusedInvalid", 0)
        setup = [sl.ready_info for sl in srv.slots]
    first, last = samples[0], samples[-1]
    window = last["t"] - first["t"]
    dps = (last["decisions"] - first["decisions"]) / window
    bps = (last["bridged"] - first["bridged"]) / window
    # per-minute rates (or per sample interval when sampling more often than once a minute)
    per_minute = []
    step = max(1, int(round(60.0 / sample_every_s))) if sample_every_s < 60 else 1
    for i in range(0, len(samples) - 1, step):
        j = min(i + step, len(samples) - 1)
        per_minute.append({"t0": samples[i]["t"], "t1": samples[j]["t"],
                           "decisions_per_s": _rate(samples[i], samples[j], "decisions"),
                           "bridged_per_s": _rate(samples[i], samples[j], "bridged")})
    mem_window = min(FORMAL_MEMORY_WINDOW_S, window)  # the formal 20-minute run: its last 15 minutes
    start_t = last["t"] - mem_window
    mem_start = next(s for s in samples if s["t"] >= start_t - 1e-6)
    growth = (last["rss_bytes"] - mem_start["rss_bytes"]) / mem_start["rss_bytes"]
    # Information beside the endpoint figure: RSS moves a few percent between samples as the workers'
    # garbage collector runs, so the straight-line trend over the same window is reported too
    # (fitted rise over the window / fitted value at its start).
    win = [x for x in samples if x["t"] >= mem_start["t"] - 1e-6]
    trend = None
    if len(win) >= 3:
        n = len(win)
        mt = sum(x["t"] for x in win) / n
        mr = sum(x["rss_bytes"] for x in win) / n
        var = sum((x["t"] - mt) ** 2 for x in win)
        slope = sum((x["t"] - mt) * (x["rss_bytes"] - mr) for x in win) / var if var else 0.0
        start_fit = mr + slope * (win[0]["t"] - mt)
        trend = slope * (win[-1]["t"] - win[0]["t"]) / start_fit if start_fit else None
    last5_start = next(s for s in samples if s["t"] >= last["t"] - 300 - 1e-6)
    fact_result = {}
    if facts:
        f = FROZEN["f"]
        fps = (last["fact_decisions"] - first["fact_decisions"]) / window
        f5 = _rate(last5_start, last, "fact_decisions")
        a, b = first["fact_sums"], last["fact_sums"]
        n = b["factDecisions"] - a["factDecisions"]
        nf = b["facts"] - a["facts"]
        cost = {k: (b["ns"][k] - a["ns"][k]) / 1000 / n if n else None for k in FACT_COST_KEYS}
        for i, pm in enumerate(per_minute):
            s0, s1 = next(x for x in samples if x["t"] == pm["t0"]), next(x for x in samples if x["t"] == pm["t1"])
            pm["fact_decisions_per_s"] = _rate(s0, s1, "fact_decisions")
        fact_result = {
            "fact_decisions_per_s": fps,
            "last_5min_fact_decisions_per_s": f5,
            "f": f,
            "passes_f": bool(fps >= f and f5 is not None and f5 >= f),
            "all_decisions_per_s": dps,
            "cost_split_us": {k: cost[k] for k in ("stateRead", "modifiers", "rolls", "probabilities", "narrowing")},
            "cost_detail_us": {k: cost[k] for k in ("send", "total")},
            "worker_fact_decisions_in_window": n,
            "facts_per_decision": nf / n if n else None,
            "not_computed_share": (b["notComputedFacts"] - a["notComputedFacts"]) / nf if nf else None,
            "not_computed_illusion_share": (b["notComputedIllusion"] - a["notComputedIllusion"]) / nf if nf else None,
            "computations_per_decision": (b["computations"] - a["computations"]) / n if n else None,
            "fact_errors": b["factErrors"],
            "narrowing_errors": b["narrowingErrors"],
            "fact_decisions_total": tot["fact_decisions"],
            "caching": False,
            "facts_option": dict(facts),
        }
        prog.close(tot["fact_decisions"], mismatches=0, errors=b["factErrors"] + b["narrowingErrors"] + tot["deaths"])
    result = {
        "decisions_per_s": dps,
        "bridged_decisions_per_s": bps,
        "games": last["games"] - first["games"],
        "samples": samples,
        "env": env.records,
        "settings": st,
        "operating_point": dict(OPERATING_POINT),
        "memory_growth_last_window": growth,
        "memory_window_s": last["t"] - mem_start["t"],
        "memory_growth_trend": trend,
        "rss_min_max_in_window": [min(x["rss_bytes"] for x in win), max(x["rss_bytes"] for x in win)],
        "per_minute": per_minute,
        "min_minute_decisions_per_s": min(p["decisions_per_s"] for p in per_minute) if per_minute else None,
        "last_5min_decisions_per_s": _rate(last5_start, last, "decisions"),
        "s0": FROZEN["s0"],
        "s0_fraction": dps / FROZEN["s0"],
        "forced_share": 1 - (bps / dps) if dps else None,
        "decisions_per_game": (last["decisions"] - first["decisions"]) / max(1, last["games"] - first["games"]),
        "refusals": refusals,
        "ends": tot["ends"],
        "deaths": tot["deaths"],
        "events": events,
        "frame_errors": tot["frame_errors"],
        "bad_seq": tot["bad_seq"],
        "worker_counters": worker_counters,
        "worker_setup": setup,
        "setup_s": setup_s,
        "duration_s": duration_s,
        "warmup_s": warmup_s,
        "sample_every_s": sample_every_s,
        "window_s": window,
        "formal": formal,
        "seed": seed,
        "games_per_worker": games_per_worker,
        "teams_per_worker": teams_per_worker,
        "out_dir": str(out),
        **fact_result,
    }
    with open(out / "result.json", "w") as fh:
        json.dump(result, fh, indent=1, default=str)
    return result


def main(argv=None) -> None:
    import argparse

    ap = argparse.ArgumentParser(description="Check 1.7 throughput run (frozen settings only)")
    ap.add_argument("--duration-s", type=float, default=20 * 60)
    ap.add_argument("--warmup-s", type=float, default=60)
    ap.add_argument("--sample-every-s", type=float, default=60)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out-dir", default=None)
    ap.add_argument("--informal", action="store_true", help="a short sample run (not the formal 1.7 run)")
    ap.add_argument("--facts", choices=("verify", "production"), default=None,
                    help="Phase 3 check 3.7: every worker computes and sends the facts (calculator load mode)")
    a = ap.parse_args(argv)
    facts = {"mode": a.facts} if a.facts else None
    r = run(a.duration_s, warmup_s=a.warmup_s, sample_every_s=a.sample_every_s, formal=not a.informal,
            out_dir=a.out_dir, seed=a.seed, facts=facts)
    keys = ("decisions_per_s", "bridged_decisions_per_s", "s0_fraction", "min_minute_decisions_per_s",
            "last_5min_decisions_per_s", "memory_growth_last_window", "memory_growth_trend", "games", "forced_share",
            "decisions_per_game", "refusals", "ends", "deaths", "out_dir")
    if facts:
        keys += ("fact_decisions_per_s", "last_5min_fact_decisions_per_s", "f", "passes_f", "all_decisions_per_s",
                 "cost_split_us", "cost_detail_us", "facts_per_decision", "not_computed_share", "fact_errors",
                 "narrowing_errors", "caching")
    print(json.dumps({k: r[k] for k in keys}, indent=1, default=str))


if __name__ == "__main__":
    main()
