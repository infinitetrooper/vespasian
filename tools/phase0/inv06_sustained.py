#!/usr/bin/env python3
"""Phase 0, investigation 0.6 (throwaway measurement script, not product code): sustained speed and heat (B8).

Plan row 0.6: the best configuration from 0.5 for 30 minutes at full load (all cores), cool down 10
minutes, then 30 minutes at one reduced load (performance cores only). Throughput logged per minute
and `pmset -g therm` each minute. Reported: ratio of minutes 26-30 to minutes 1-2 for both runs, and
each run's mean throughput over minutes 26-30 (what the B8 rule, 0.12, compares).

Configuration (from 0.5, which is INCONCLUSIVE; its best-ranked configuration is used as information):
direct calls on the battle object, random-vs-random, the 0.5 worker code unchanged
(tools/phase0/inv05_worker.js). Format: gen9championsvgc2026regmd (0.6 had not run when C15 was
recorded, so the plan says Reg M-D).

Operating points:
  full   = 8 worker processes (one per core: 4 performance + 4 efficiency), default QoS.
  pcores = 4 worker processes (one per performance core), default QoS. macOS offers no CPU-affinity
           API, so the efficiency cores cannot be forbidden; they are kept out by running no more
           busy processes than there are performance cores, at default QoS, which the macOS
           scheduler places on the performance cluster first. How well that worked is MEASURED, not
           assumed: per-core busy time is read every minute with host_processor_info (no sudo), and
           the efficiency-cluster load is reported next to an idle baseline.

Each run: 10 s warm-up (as in 0.5), then 30 back-to-back 60 s minutes. Workers snapshot their
counters at the first decision after each boundary.

usage:
  inv06_sustained.py probe                      # which CPU indices are performance / efficiency cores
  inv06_sustained.py run [--pre-idle 300] [--cooldown 600] [--minutes 30]
  inv06_sustained.py report                     # runs/phase-0/results/0.6-tables.md + 0.6-summary.json
"""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import statistics
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import inv05_speed as i5  # noqa: E402  (reuse 0.5's power / thermalState / heavy-process helpers)

ROOT = HERE.parents[1]
RUN = ROOT / "runs" / "phase-0" / "inv06"
RESULTS = ROOT / "runs" / "phase-0" / "results"
WORKER = ROOT / "tools" / "phase0" / "inv05_worker.js"
FORMAT = "gen9championsvgc2026regmd"
TEAMS = RUN / f"teams-{FORMAT}.json"
MODE, MATCHUP = "direct", "random"
OPERATING_POINTS = {"full": 8, "pcores": 4}
WARMUP_S = 10
MINUTE_S = 60


# ------------------------------------------------------------------ per-core load (host_processor_info)
_libc = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
_libc.mach_host_self.restype = ctypes.c_uint
_libc.host_processor_info.argtypes = [ctypes.c_uint, ctypes.c_int, ctypes.POINTER(ctypes.c_uint),
                                      ctypes.POINTER(ctypes.POINTER(ctypes.c_int)), ctypes.POINTER(ctypes.c_uint)]
_libc.host_processor_info.restype = ctypes.c_int
_libc.vm_deallocate.argtypes = [ctypes.c_uint, ctypes.c_size_t, ctypes.c_size_t]
_TASK = ctypes.c_uint.in_dll(_libc, "mach_task_self_")
_HOST = _libc.mach_host_self()


def core_ticks() -> list[list[int]]:
    """Per-CPU cumulative ticks [user, system, idle, nice] (PROCESSOR_CPU_LOAD_INFO)."""
    n = ctypes.c_uint(0)
    info = ctypes.POINTER(ctypes.c_int)()
    cnt = ctypes.c_uint(0)
    kr = _libc.host_processor_info(_HOST, 2, ctypes.byref(n), ctypes.byref(info), ctypes.byref(cnt))
    if kr != 0:
        return []
    out = [[info[i * 4 + j] & 0xFFFFFFFF for j in range(4)] for i in range(n.value)]
    _libc.vm_deallocate(_TASK.value, ctypes.cast(info, ctypes.c_void_p).value, cnt.value * 4)
    return out


def busy(t0: list[list[int]], t1: list[list[int]]) -> list[float]:
    res = []
    for a, b in zip(t0, t1):
        d = [(y - x) % (1 << 32) for x, y in zip(a, b)]
        tot = sum(d)
        res.append((d[0] + d[1] + d[3]) / tot if tot else 0.0)
    return res


def cluster_map() -> dict:
    meta = RUN / "core-map.json"
    if meta.exists():
        return json.loads(meta.read_text())
    return {}


# ------------------------------------------------------------------ helpers
def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def log(msg: str) -> None:
    line = f"[{datetime.now().strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    RUN.mkdir(parents=True, exist_ok=True)
    with open(RUN / "run.log", "a") as f:
        f.write(line + "\n")


def minute_env(exclude: set[int]) -> dict:
    """Per-minute environment record: pmset -g therm, pmset -g batt (via 0.5's power(), which also
    logs `pmset -g` / lowpowermode and the in-process thermalState), and one ps heavy-process sample."""
    p = i5.power(outside_window=False)
    p.pop("pmset", None)  # full settings dump: logged once per run, not every minute
    return {"power": p, "ps": i5.ps_sample(exclude)}


def worker_seed(label: str, w: int) -> str:
    return "sodium," + hashlib.sha256(f"inv06|{label}|{w}".encode()).hexdigest()[:32]


# ------------------------------------------------------------------ probe: which cores are P / E
def cmd_probe(args) -> None:
    """Run one busy loop for 6 s at default QoS, then one under `taskpolicy -c background`, and see
    which CPU indices take the load. Also records the sysctl perflevel layout and an idle baseline."""
    RUN.mkdir(parents=True, exist_ok=True)
    loop = [sys.executable, "-I", "-c", "import time\nt=time.time()+6\nwhile time.time()<t: pass"]
    res = {"sysctl": {k: i5.sh(["sysctl", "-n", k]) for k in
                      ["hw.ncpu", "hw.perflevel0.name", "hw.perflevel0.logicalcpu", "hw.perflevel1.name",
                       "hw.perflevel1.logicalcpu", "machdep.cpu.brand_string"]}}
    t0 = core_ticks(); time.sleep(6); res["idle"] = busy(t0, core_ticks())
    t0 = core_ticks(); subprocess.run(loop); res["defaultQoS"] = busy(t0, core_ticks())
    t0 = core_ticks(); subprocess.run(["taskpolicy", "-c", "background"] + loop); res["backgroundQoS"] = busy(t0, core_ticks())
    hi = max(range(len(res["defaultQoS"])), key=lambda i: res["defaultQoS"][i] - res["idle"][i])
    lo = max(range(len(res["backgroundQoS"])), key=lambda i: res["backgroundQoS"][i] - res["idle"][i])
    n = len(res["idle"])
    half = n // 2
    p = list(range(half, n)) if hi >= half else list(range(0, half))
    e = [i for i in range(n) if i not in p]
    res["performance"], res["efficiency"] = p, e
    res["consistent"] = hi in p and lo in e
    (RUN / "core-map.json").write_text(json.dumps(res, indent=1))
    print(json.dumps(res, indent=1))


# ------------------------------------------------------------------ one sustained run
def run_op(label: str, n: int, minutes: int) -> dict:
    games_dir = RUN / "games"
    games_dir.mkdir(parents=True, exist_ok=True)
    pre = i5.power()
    pre_top = i5.top_sample(set())
    start_at = int(time.time() * 1000) + 3000
    bounds = [WARMUP_S * 1000 + MINUTE_S * 1000 * i for i in range(minutes + 1)]
    procs = []
    cfgs = []
    for w in range(n):
        cfg = {"mode": MODE, "matchup": MATCHUP, "formatid": FORMAT, "teamsFile": str(TEAMS),
               "seed": worker_seed(label, w), "worker": w, "startAt": start_at, "boundariesMs": bounds,
               "gamesFile": str(games_dir / f"{label}-w{w}.jsonl")}
        cfgs.append(cfg)
        procs.append(subprocess.Popen(["node", str(WORKER), json.dumps(cfg)], cwd=ROOT,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True))
    pids = {p.pid for p in procs}
    log(f"{label}: {n} workers started (pids {sorted(pids)}), start_at={start_at}")
    per_min_env: list[dict] = []
    per_bound_cores: list[dict] = []

    def env_thread():
        for m in range(1, minutes + 1):  # mid-minute
            delay = start_at / 1000 + WARMUP_S + MINUTE_S * (m - 1) + MINUTE_S / 2 - time.time()
            if delay > 0:
                time.sleep(delay)
            rec = minute_env(pids)
            rec["minute"] = m
            per_min_env.append(rec)
            therm = rec["power"]["therm"].replace("\n", " | ")
            log(f"{label} minute {m}: thermalState={rec['power']['thermalState']} ac={rec['power']['ac']} "
                f"heavy={len(rec['ps']['heavy'])} therm='{therm[:90]}'")

    def core_thread():
        for b in bounds:
            delay = start_at / 1000 + b / 1000 - time.time()
            if delay > 0:
                time.sleep(delay)
            per_bound_cores.append({"boundaryMs": b, "at": now(), "ticks": core_ticks(), "thermalState": i5.thermal_state()})

    th1 = threading.Thread(target=env_thread); th1.start()
    th2 = threading.Thread(target=core_thread); th2.start()
    outs = []
    for p in procs:
        out, err = p.communicate()
        if p.returncode != 0:
            raise RuntimeError(f"worker failed ({p.returncode}): {err[-2000:]}")
        outs.append(json.loads(out.strip().splitlines()[-1]))
    th1.join(); th2.join()
    post = i5.power()
    rec = {"label": label, "workers": n, "mode": MODE, "matchup": MATCHUP, "format": FORMAT,
           "warmupS": WARMUP_S, "minuteS": MINUTE_S, "minutes": minutes, "startAt": start_at,
           "boundariesMs": bounds, "workerConfigs": cfgs,
           "launch": "node tools/phase0/inv05_worker.js '<cfg>' (plain subprocess, default QoS, no taskpolicy)",
           "power": {"pre": pre, "post": post}, "topPre": pre_top, "perMinuteEnv": per_min_env,
           "boundaryCores": per_bound_cores, "workersRaw": outs}
    (RUN / f"run-{label}.json").write_text(json.dumps(rec, indent=1))
    log(f"{label}: done")
    return rec


def idle_period(label: str, seconds: int) -> dict:
    """Idle wait, sampling power / therm / thermalState / per-core load each minute."""
    samples = []
    t_end = time.time() + seconds
    t0 = core_ticks()
    while True:
        left = t_end - time.time()
        if left <= 0:
            break
        time.sleep(min(60, left))
        t1 = core_ticks()
        p = i5.power(outside_window=False)
        p.pop("pmset", None)
        samples.append({"at": now(), "power": p, "coreBusy": busy(t0, t1)})
        t0 = t1
        log(f"{label}: idle sample thermalState={p['thermalState']} ac={p['ac']}")
    return {"label": label, "seconds": seconds, "samples": samples}


def cmd_run(args) -> None:
    RUN.mkdir(parents=True, exist_ok=True)
    if not TEAMS.exists():
        sys.exit(f"missing {TEAMS}; build it with tools/phase0/inv05_teams.js (see 0.6.md)")
    if not (RUN / "core-map.json").exists():
        cmd_probe(args)
    meta = {"started": now(), "pmsetFull": i5.sh(["pmset", "-g"]), "node": i5.sh(["node", "--version"]),
            "args": vars(args)}
    log(f"0.6 start: pre-idle {args.pre_idle}s, cooldown {args.cooldown}s, minutes {args.minutes}")
    meta["preIdle"] = idle_period("pre-idle", args.pre_idle)
    (RUN / "meta.json").write_text(json.dumps(meta, indent=1))
    run_op("full", OPERATING_POINTS["full"], args.minutes)
    meta["cooldown"] = idle_period("cooldown", args.cooldown)
    (RUN / "meta.json").write_text(json.dumps(meta, indent=1))
    run_op("pcores", OPERATING_POINTS["pcores"], args.minutes)
    meta["finished"] = now()
    (RUN / "meta.json").write_text(json.dumps(meta, indent=1))
    log("0.6 finished")


# ------------------------------------------------------------------ report
def per_minute(rec: dict, cmap: dict) -> list[dict]:
    ws = rec["workersRaw"]
    nb = len(ws[0]["snapshots"])
    cores = rec["boundaryCores"]
    envs = {e["minute"]: e for e in rec["perMinuteEnv"]}
    rows = []
    for b in range(1, nb):
        dec_rate = game_rate = 0.0
        dec = cpu = wall = 0.0
        agg = {k: 0 for k in ["gamesFinished", "decisionsFinished", "turnsFinished", "rejected", "rejectedInvalid",
                              "crashes", "hangs", "ties", "turnLimitTies"]}
        for wk in ws:
            s0, s1 = wk["snapshots"][b - 1], wk["snapshots"][b]
            dt = (s1["tMs"] - s0["tMs"]) / 1000
            dec_rate += (s1["decisions"] - s0["decisions"]) / dt
            game_rate += (s1["gamesFinished"] - s0["gamesFinished"]) / dt
            dec += s1["decisions"] - s0["decisions"]
            cpu += (s1["cpuUserS"] + s1["cpuSysS"]) - (s0["cpuUserS"] + s0["cpuSysS"])
            wall += dt
            for k in agg:
                agg[k] += s1[k] - s0[k]
        row = {"minute": b, "decPerSec": dec_rate, "gamesPerSec": game_rate,
               "decPerCpuS": dec / cpu if cpu else None, "cpuPerWorker": cpu / wall if wall else None, **agg,
               "rssMBMean": statistics.mean(wk["snapshots"][b]["rssMB"] for wk in ws)}
        if b < len(cores):
            bz = busy(cores[b - 1]["ticks"], cores[b]["ticks"])
            row["coreBusy"] = bz
            if cmap:
                row["pBusy"] = statistics.mean(bz[i] for i in cmap["performance"])
                row["eBusy"] = statistics.mean(bz[i] for i in cmap["efficiency"])
            row["thermalStateEnd"] = cores[b]["thermalState"]
        e = envs.get(b)
        if e:
            row["thermalStateMid"] = e["power"]["thermalState"]
            row["ac"] = e["power"]["ac"]
            row["lowPowerMode"] = e["power"]["lowPowerMode"]
            row["pmsetTherm"] = e["power"]["therm"]
            row["batt"] = e["power"]["batt"]
            row["heavy"] = e["ps"]["heavy"]
        rows.append(row)
    return rows


def cmd_report(args) -> None:
    cmap = cluster_map()
    meta = json.loads((RUN / "meta.json").read_text())
    out = {"format": FORMAT, "mode": MODE, "matchup": MATCHUP, "coreMap": cmap, "runs": {}}
    md = ["# 0.6 tables (generated by tools/phase0/inv06_sustained.py report)", ""]
    for label in OPERATING_POINTS:
        rec = json.loads((RUN / f"run-{label}.json").read_text())
        rows = per_minute(rec, cmap)
        rates = [r["decPerSec"] for r in rows]
        early, late = slice(0, 2), slice(25, 30)
        if len(rates) < 30:  # smoke runs only (--minutes < 30); the real run has 30 minutes
            early, late = slice(0, min(2, len(rates))), slice(max(0, len(rates) - 5), len(rates))
        m12 = statistics.mean(rates[early])
        m2630 = statistics.mean(rates[late])
        tot = {k: sum(r[k] for r in rows) for k in ["gamesFinished", "decisionsFinished", "turnsFinished",
                                                     "rejected", "rejectedInvalid", "crashes", "hangs", "ties", "turnLimitTies"]}
        therms = sorted({r.get("pmsetTherm", "") for r in rows})
        summ = {
            "workers": rec["workers"], "minutesLogged": len(rows),
            "minutesWithEnv": sum(1 for r in rows if "pmsetTherm" in r),
            "mean_min1_2": m12, "mean_min26_30": m2630, "ratio_26_30_over_1_2": m2630 / m12,
            "mean_all30": statistics.mean(rates), "min": min(rates), "max": max(rates),
            "minuteOfMin": rates.index(min(rates)) + 1,
            "decPerCpuS_min1_2": statistics.mean(r["decPerCpuS"] for r in rows[early]),
            "decPerCpuS_min26_30": statistics.mean(r["decPerCpuS"] for r in rows[late]),
            "gamesPerSec_min26_30": statistics.mean(r["gamesPerSec"] for r in rows[late]),
            "decisionsPerGame": tot["decisionsFinished"] / tot["gamesFinished"] if tot["gamesFinished"] else None,
            "turnsPerGame": tot["turnsFinished"] / tot["gamesFinished"] if tot["gamesFinished"] else None,
            **tot,
            "acAllMinutes": all(r.get("ac") for r in rows) and rec["power"]["pre"]["ac"] and rec["power"]["post"]["ac"],
            "lowPowerModeValues": sorted({r.get("lowPowerMode") for r in rows}, key=str),
            "thermalStateValues": sorted({r.get("thermalStateMid") for r in rows} | {r.get("thermalStateEnd") for r in rows}, key=str),
            "pmsetThermDistinct": therms,
            "heavyMinutes": [r["minute"] for r in rows if r.get("heavy")],
            "heavyDetail": [(r["minute"], [(h["cmd"], h["cpu"]) for h in r["heavy"]]) for r in rows if r.get("heavy")],
            "topPreHeavy": rec["topPre"]["heavy"],
            "pBusyMean": statistics.mean(r["pBusy"] for r in rows if "pBusy" in r) if cmap else None,
            "eBusyMean": statistics.mean(r["eBusy"] for r in rows if "eBusy" in r) if cmap else None,
            "eBusyMax": max(r["eBusy"] for r in rows if "eBusy" in r) if cmap else None,
            "rssMBEndMean": rows[-1]["rssMBMean"], "rssMBStartMean": rows[0]["rssMBMean"],
            "batt": {"pre": rec["power"]["pre"]["batt"], "post": rec["power"]["post"]["batt"]},
            "startAt": rec["startAt"],
        }
        out["runs"][label] = {"summary": summ, "perMinute": [{k: v for k, v in r.items() if k not in ("batt",)} for r in rows]}
        md += [f"## {label}: {rec['workers']} workers", "",
               "| minute | decisions/s | games/s | decisions per CPU-s | CPU per worker | P-cluster busy | E-cluster busy | thermalState (mid / end) | AC | pmset -g therm | heavy |",
               "|---|---|---|---|---|---|---|---|---|---|---|"]
        for r in rows:
            th = (r.get("pmsetTherm") or "").replace("\n", "; ")
            th = "no warning recorded (all 3 lines)" if th.count("No ") == 3 else th
            md.append(f"| {r['minute']} | {r['decPerSec']:.0f} | {r['gamesPerSec']:.1f} | {r['decPerCpuS']:.0f} | "
                      f"{r['cpuPerWorker']:.2f} | {r.get('pBusy', float('nan')):.0%} | {r.get('eBusy', float('nan')):.0%} | "
                      f"{r.get('thermalStateMid')} / {r.get('thermalStateEnd')} | {'yes' if r.get('ac') else 'NO'} | {th} | "
                      f"{', '.join(h['cmd'] + ' ' + str(h['cpu']) for h in r.get('heavy', [])) or 'none'} |")
        md += ["", "```", json.dumps({k: v for k, v in summ.items() if k not in ("batt",)}, indent=1), "```", ""]
    f, p = out["runs"]["full"]["summary"], out["runs"]["pcores"]["summary"]
    chosen = "full" if f["mean_min26_30"] > p["mean_min26_30"] else "pcores"
    out["b8"] = {"full_mean_26_30": f["mean_min26_30"], "pcores_mean_26_30": p["mean_min26_30"], "chosen": chosen,
                 "S0": max(f["mean_min26_30"], p["mean_min26_30"]),
                 "margin_pct": (max(f["mean_min26_30"], p["mean_min26_30"]) / min(f["mean_min26_30"], p["mean_min26_30"]) - 1) * 100}
    cd = meta.get("cooldown", {}).get("samples", [])
    pre = meta.get("preIdle", {}).get("samples", [])

    def idle_summary(s):
        if not s:
            return None
        return {"n": len(s), "thermalState": [x["power"]["thermalState"] for x in s],
                "ac": all(x["power"]["ac"] for x in s),
                "eBusy": [round(statistics.mean(x["coreBusy"][i] for i in cmap["efficiency"]), 3) for x in s] if cmap else None,
                "pBusy": [round(statistics.mean(x["coreBusy"][i] for i in cmap["performance"]), 3) for x in s] if cmap else None,
                "therm": sorted({x["power"]["therm"] for x in s})}
    out["preIdle"] = idle_summary(pre)
    out["cooldown"] = idle_summary(cd)
    md += ["## B8 comparison", "", "```", json.dumps(out["b8"], indent=1), "```", "",
           "## Idle periods", "", "```", json.dumps({"preIdle": out["preIdle"], "cooldown": out["cooldown"]}, indent=1), "```"]
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / "0.6-summary.json").write_text(json.dumps(out, indent=1))
    (RESULTS / "0.6-tables.md").write_text("\n".join(md) + "\n")
    print(json.dumps({"b8": out["b8"], "full": f, "pcores": p}, indent=1, default=str)[:6000])


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("probe")
    r = sub.add_parser("run")
    r.add_argument("--pre-idle", type=int, default=300)
    r.add_argument("--cooldown", type=int, default=600)
    r.add_argument("--minutes", type=int, default=30)
    sub.add_parser("report")
    a = ap.parse_args()
    {"probe": cmd_probe, "run": cmd_run, "report": cmd_report}[a.cmd](a)


if __name__ == "__main__":
    main()
