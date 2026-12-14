#!/usr/bin/env python3
"""Phase 0, investigation 0.5 (throwaway measurement script, not product code): simulator speed.

Runs the grid {random-vs-random, max-damage-vs-random} x {1, 2, 4, 6, 8 workers} x {stream, direct}.
Each cell: N Node worker processes (tools/phase0/inv05_worker.js) start together, play games back to
back for a 10 s warm-up and then 3 back-to-back 60 s windows. Trust check per cell: the spread of the
3 windows' decisions/s (max - min) is <= 5% of their mean, mains power is confirmed in the log before,
during and after the cell, and no other heavy process is running (checked with `top` before and
during the cell, and logged). A cell that fails is re-run after a 5-minute cool-down, up to 3
attempts in total.

Before every cell (and every re-run, after its cool-down) the harness waits until macOS reports
thermalState 0 (nominal; at most 15 min), so each cell starts from the same thermal condition.
thermalState is logged before, during and after each cell and at every window boundary, next to
`pmset -g therm` (which reports nothing on Apple Silicon). Each window also records decisions per
CPU-second, so a slowdown from clock throttling (CPU still at 100%, less work per CPU-second) can be
told apart from CPU starvation.

usage:
  inv05_speed.py run [--only mode:matchup:workers ...] [--warmup 10] [--window 60] [--windows 3]
  inv05_speed.py report          # writes runs/phase-0/results/0.5-tables.md + 0.5-summary.json
"""
from __future__ import annotations

import argparse
import ctypes
import ctypes.util
import hashlib
import json
import os
import re
import statistics
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUN = ROOT / "runs" / "phase-0" / "inv05"
CELLS = RUN / "cells"
GAMES = RUN / "games"
RESULTS = ROOT / "runs" / "phase-0" / "results"
WORKER = ROOT / "tools" / "phase0" / "inv05_worker.js"
FORMAT = "gen9championsvgc2026regmc"
TEAMS = RUN / f"teams-{FORMAT}.json"

WORKER_COUNTS = [1, 2, 4, 6, 8]
MODES = ["stream", "direct"]
MATCHUPS = ["random", "maxdamage"]
SPREAD_LIMIT = 0.05          # plan: spread across the 3 runs <= 5% of the mean
COOLDOWN_S = 300             # plan: else re-run after a 5-minute cool-down
MAX_ATTEMPTS = 3             # plan: 3 attempts per failing check
PAUSE_BETWEEN_CELLS_S = 30   # small decision: short idle gap between passing cells
HEAVY_CPU = 50.0             # small decision: a non-harness process using >= 50% of one core is "heavy"
OTHER_SIM_CPU = 10.0         # any other node/python process using >= 10% is also flagged
COOL_WAIT_MAX_S = 900        # wait at most 15 min for thermalState 0 before a cell


def sh(cmd: list[str]) -> str:
    return subprocess.run(cmd, capture_output=True, text=True).stdout.strip()


def thermal_state_osascript() -> int:
    """macOS NSProcessInfo.thermalState via osascript (starts a process; used only outside the
    measured windows since attempt-2 monitoring, as a cross-check of the in-process read)."""
    out = sh(["osascript", "-l", "JavaScript", "-e",
              "ObjC.import('Foundation'); $.NSProcessInfo.processInfo.thermalState"])
    try:
        return int(out)
    except ValueError:
        return -1


def _thermal_reader():
    """The same NSProcessInfo.thermalState, read inside this process through the Objective-C
    runtime (about 0.5 us per read, no subprocess), so reading it during a window adds no load."""
    try:
        objc = ctypes.cdll.LoadLibrary(ctypes.util.find_library("objc"))
        ctypes.cdll.LoadLibrary("/System/Library/Frameworks/Foundation.framework/Foundation")
        objc.objc_getClass.restype = ctypes.c_void_p
        objc.objc_getClass.argtypes = [ctypes.c_char_p]
        objc.sel_registerName.restype = ctypes.c_void_p
        objc.sel_registerName.argtypes = [ctypes.c_char_p]
        send_p = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(("objc_msgSend", objc))
        send_l = ctypes.CFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p)(("objc_msgSend", objc))
        pi = send_p(objc.objc_getClass(b"NSProcessInfo"), objc.sel_registerName(b"processInfo"))
        sel = objc.sel_registerName(b"thermalState")
        return lambda: int(send_l(pi, sel))
    except Exception:  # pragma: no cover - fall back to osascript
        return thermal_state_osascript


thermal_state = _thermal_reader()


def power(outside_window: bool = True) -> dict:
    """Power source and thermal state. `pmset -g` (full settings, including the lowpowermode line)
    is logged next to `pmset -g batt` and `pmset -g therm` since attempt-2 monitoring, so a Low
    Power Mode cause can be ruled out. Nothing here changes any setting."""
    batt = sh(["pmset", "-g", "batt"])
    full = sh(["pmset", "-g"])
    m = re.search(r"^\s*lowpowermode\s+(\d+)", full, re.M)
    rec = {"batt": batt, "therm": sh(["pmset", "-g", "therm"]), "pmset": full,
           "lowPowerMode": int(m.group(1)) if m else None, "thermalState": thermal_state(),
           "ac": "AC Power" in batt, "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    if outside_window:
        rec["thermalStateOsascript"] = thermal_state_osascript()
    return rec


def wait_nominal(max_s: float = COOL_WAIT_MAX_S) -> dict:
    """Small decision (harness, not a threshold): start every cell from thermalState 0 (nominal),
    so the order of cells does not decide how hot each one starts."""
    t0 = time.time()
    states = []
    while True:
        st = thermal_state()
        states.append(st)
        if st == 0 or time.time() - t0 >= max_s:
            return {"waitedS": round(time.time() - t0, 1), "finalState": st, "polls": len(states)}
        time.sleep(15)


def top_sample(exclude: set[int]) -> dict:
    """Second sample of `top -l 2` (the first sample's CPU% is not meaningful)."""
    out = subprocess.run(["top", "-l", "2", "-s", "1", "-o", "cpu", "-n", "15", "-stats", "pid,cpu,mem,command"],
                         capture_output=True, text=True).stdout
    blocks = out.split("\nPID")
    last = blocks[-1].splitlines()[1:] if len(blocks) > 1 else []
    procs = []
    for line in last:
        m = re.match(r"\s*(\d+)\s+([\d.]+)\s+(\S+)\s+(.*)$", line)
        if m:
            procs.append({"pid": int(m.group(1)), "cpu": float(m.group(2)), "mem": m.group(3), "cmd": m.group(4).strip()})
    me = os.getpid()
    heavy = []
    for p in procs:
        if p["pid"] in exclude or p["pid"] == me or p["cmd"].startswith("top"):
            continue
        if p["cpu"] >= HEAVY_CPU or (re.match(r"(node|python)", p["cmd"], re.I) and p["cpu"] >= OTHER_SIM_CPU):
            heavy.append(p)
    load = sh(["sysctl", "-n", "vm.loadavg"])
    return {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "top": procs, "heavy": heavy, "loadavg": load}


def ps_sample(exclude: set[int]) -> dict:
    """One `ps -A -o pid,%cpu,comm` sample (lighter than `top -l 2`; used inside the measured window
    since attempt-2 monitoring). On macOS ps's %cpu is a decaying average over up to the last minute.
    Same heavy-process rule as top_sample."""
    out = subprocess.run(["ps", "-A", "-o", "pid=,%cpu=,comm="], capture_output=True, text=True).stdout
    procs = []
    for line in out.splitlines():
        m = re.match(r"\s*(\d+)\s+([\d.]+)\s+(.*)$", line)
        if m:
            procs.append({"pid": int(m.group(1)), "cpu": float(m.group(2)),
                          "cmd": os.path.basename(m.group(3).strip()), "path": m.group(3).strip()})
    procs.sort(key=lambda p: -p["cpu"])
    me = os.getpid()
    heavy = []
    for p in procs:
        if p["pid"] in exclude or p["pid"] == me or p["cmd"] == "ps":
            continue
        if p["cpu"] >= HEAVY_CPU or (re.match(r"(node|python)", p["cmd"], re.I) and p["cpu"] >= OTHER_SIM_CPU):
            heavy.append(p)
    load = sh(["sysctl", "-n", "vm.loadavg"])
    return {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "method": "ps", "top": procs[:15],
            "heavy": heavy, "loadavg": load}


def worker_seed(cell: str, attempt: int, w: int) -> str:
    h = hashlib.sha256(f"inv05|{cell}|{attempt}|{w}".encode()).hexdigest()[:32]
    return f"sodium,{h}"


def window_stats(workers: list[dict]) -> dict:
    """Per-window totals summed over workers; rates use each worker's own measured window length."""
    nb = len(workers[0]["snapshots"])
    wins = []
    for b in range(1, nb):
        tot = {"decisions": 0, "games": 0, "decRate": 0.0, "gameRate": 0.0, "forced": 0, "turnsFinished": 0,
               "decisionsFinished": 0, "ties": 0, "turnLimitTies": 0, "maxDamageWins": 0, "rejected": 0,
               "rejectedInvalid": 0, "crashes": 0, "hangs": 0, "teamPreview": 0, "cpuS": 0.0, "wallS": 0.0}
        for wk in workers:
            s0, s1 = wk["snapshots"][b - 1], wk["snapshots"][b]
            dt = (s1["tMs"] - s0["tMs"]) / 1000
            d = lambda k: s1[k] - s0[k]
            tot["decisions"] += d("decisions")
            tot["games"] += d("gamesFinished")
            tot["decRate"] += d("decisions") / dt
            tot["gameRate"] += d("gamesFinished") / dt
            for k in ["forced", "turnsFinished", "decisionsFinished", "ties", "turnLimitTies", "maxDamageWins",
                      "rejected", "rejectedInvalid", "crashes", "hangs", "teamPreview"]:
                tot[k] += d(k)
            tot["cpuS"] += (s1["cpuUserS"] + s1["cpuSysS"]) - (s0["cpuUserS"] + s0["cpuSysS"])
            tot["wallS"] += dt
        wins.append(tot)
    return wins


def summarize(workers: list[dict]) -> dict:
    wins = window_stats(workers)
    rates = [w["decRate"] for w in wins]
    mean = statistics.mean(rates)
    spread = (max(rates) - min(rates)) / mean if mean else float("inf")
    agg = {k: sum(w[k] for w in wins) for k in wins[0] if k not in ("decRate", "gameRate")}
    rss_end = [wk["snapshots"][-1]["rssMB"] for wk in workers]
    rss_start = [wk["snapshots"][0]["rssMB"] for wk in workers]
    heap_end = [wk["snapshots"][-1]["heapUsedMB"] for wk in workers]
    games = agg["games"]
    return {
        "windowDecRates": rates,
        "windowGameRates": [w["gameRate"] for w in wins],
        "windowDecPerCpuS": [w["decisions"] / w["cpuS"] if w["cpuS"] else 0 for w in wins],
        "decPerSec": mean,
        "gamesPerSec": statistics.mean(w["gameRate"] for w in wins),
        "spread": spread,
        "decisionsPerGame": agg["decisionsFinished"] / games if games else None,
        "turnsPerGame": agg["turnsFinished"] / games if games else None,
        "forcedShare": agg["forced"] / agg["decisions"] if agg["decisions"] else None,
        "drawRate": agg["ties"] / games if games else None,
        "turnLimitRate": agg["turnLimitTies"] / games if games else None,
        "maxDamageWinRate": agg["maxDamageWins"] / games if games else None,
        "gamesFinished": games,
        "decisions": agg["decisions"],
        "rejected": agg["rejected"], "rejectedInvalid": agg["rejectedInvalid"],
        "crashes": agg["crashes"], "hangs": agg["hangs"],
        "rssMBEndMean": statistics.mean(rss_end), "rssMBEndMax": max(rss_end),
        "rssMBStartMean": statistics.mean(rss_start), "heapMBEndMean": statistics.mean(heap_end),
        "cpuPerWorker": agg["cpuS"] / agg["wallS"] if agg["wallS"] else None,
    }


def run_cell(mode: str, matchup: str, n: int, attempt: int, warmup: float, window: float, windows: int,
             cool_wait: dict | None = None) -> dict:
    cell = f"{mode}-{matchup}-w{n}"
    tag = f"{cell}-a{attempt}"
    GAMES.mkdir(parents=True, exist_ok=True)
    pre_power = power()
    pre_top = top_sample(set())
    start_at = int(time.time() * 1000) + 3000
    bounds = [int(warmup * 1000)] + [int((warmup + window * (i + 1)) * 1000) for i in range(windows)]
    procs = []
    for w in range(n):
        cfg = {"mode": mode, "matchup": matchup, "formatid": FORMAT, "teamsFile": str(TEAMS),
               "seed": worker_seed(cell, attempt, w), "worker": w, "startAt": start_at, "boundariesMs": bounds,
               "gamesFile": str(GAMES / f"{tag}-w{w}.jsonl")}
        procs.append(subprocess.Popen(["node", str(WORKER), json.dumps(cfg)], cwd=ROOT,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True))
    pids = {p.pid for p in procs}
    mid = {}

    def mid_check():
        # during the 2nd measurement window
        delay = start_at / 1000 + warmup + window * 1.5 - time.time()
        if delay > 0:
            time.sleep(delay)
        mid["power"] = power(outside_window=False)   # pmset only; thermalState read in-process
        mid["top"] = ps_sample(pids)

    thermal_at = []

    def boundary_thermal():
        for b in bounds:
            delay = start_at / 1000 + b / 1000 + 1 - time.time()
            if delay > 0:
                time.sleep(delay)
            thermal_at.append({"boundaryMs": b, "thermalState": thermal_state()})

    th = threading.Thread(target=mid_check)
    th.start()
    th2 = threading.Thread(target=boundary_thermal)
    th2.start()
    outs = []
    for p in procs:
        out, err = p.communicate()
        if p.returncode != 0:
            raise RuntimeError(f"worker failed ({p.returncode}): {err[-2000:]}")
        outs.append(json.loads(out.strip().splitlines()[-1]))
    th.join()
    th2.join()
    post_power = power()
    s = summarize(outs)
    env_ok = pre_power["ac"] and mid["power"]["ac"] and post_power["ac"]
    heavy = pre_top["heavy"] + mid["top"]["heavy"]
    passed = s["spread"] <= SPREAD_LIMIT and env_ok and not heavy
    rec = {"cell": cell, "mode": mode, "matchup": matchup, "workers": n, "attempt": attempt, "format": FORMAT,
           "warmupS": warmup, "windowS": window, "windows": windows, "startAt": start_at,
           "power": {"pre": pre_power, "mid": mid["power"], "post": post_power}, "mainsAll": env_ok,
           "top": {"pre": pre_top, "mid": mid["top"]}, "heavyProcesses": heavy,
           "thermalAtBoundaries": thermal_at, "coolWait": cool_wait,
           "monitoring": {"version": 2, "midSample": "ps -A -o pid,%cpu,comm (one sample)",
                          "thermalInWindow": "in-process NSProcessInfo.thermalState (no subprocess)",
                          "osascript": "pre and post only (outside the measured windows)"},
           "summary": s, "spreadPass": s["spread"] <= SPREAD_LIMIT, "pass": passed, "workersRaw": outs}
    CELLS.mkdir(parents=True, exist_ok=True)
    (CELLS / f"{tag}.json").write_text(json.dumps(rec, indent=1))
    return rec


def log(msg: str) -> None:
    line = f"[{datetime.now().strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with open(RUN / "run.log", "a") as f:
        f.write(line + "\n")


def cmd_run(args) -> None:
    RUN.mkdir(parents=True, exist_ok=True)
    if not TEAMS.exists():
        sys.exit(f"missing team pool {TEAMS}; run tools/phase0/inv05_teams.js first")
    cells = [(mode, matchup, n) for n in WORKER_COUNTS for matchup in MATCHUPS for mode in MODES]
    if args.only:
        want = {tuple(x.split(":")) for x in args.only}
        cells = [c for c in cells if (c[0], c[1], str(c[2])) in want]
    log(f"start: {len(cells)} cells, warmup {args.warmup}s, {args.windows} x {args.window}s")
    # Small decision (ordering only): pass 1 runs attempt 1 of every cell, then passes 2 and 3 re-run
    # the cells that failed, each re-run after the plan's 5-minute cool-down. Same attempts and
    # cool-downs as running each cell to completion, but every cell has data even if time runs out.
    # Resumable: attempts already on disk (runs/phase-0/inv05/cells) are kept and counted.
    def done_attempts(cell: str) -> list[dict]:
        return [json.loads(p.read_text()) for p in sorted(CELLS.glob(f"{cell}-a*.json"))] if CELLS.exists() else []

    for attempt in range(1, MAX_ATTEMPTS + 1):
        for (mode, matchup, n) in cells:
            cell = f"{mode}-{matchup}-w{n}"
            prev = done_attempts(cell)
            if any(r["pass"] for r in prev) or len(prev) >= attempt:
                continue
            if prev:
                log(f"cool-down {COOLDOWN_S}s before re-running {cell}")
                time.sleep(COOLDOWN_S)
            else:
                time.sleep(PAUSE_BETWEEN_CELLS_S)
            a = len(prev) + 1
            cw = wait_nominal()
            rec = run_cell(mode, matchup, n, a, args.warmup, args.window, args.windows, cw)
            s = rec["summary"]
            log(f"{rec['cell']} a{a}: {s['decPerSec']:.0f} dec/s (windows "
                f"{', '.join(f'{r:.0f}' for r in s['windowDecRates'])}; spread {100 * s['spread']:.2f}%), "
                f"{s['gamesPerSec']:.1f} games/s, mains={rec['mainsAll']}, heavy={len(rec['heavyProcesses'])}, "
                f"rss {s['rssMBEndMean']:.0f} MB, cpu/worker {s['cpuPerWorker']:.2f}, dec/cpu-s "
                f"{', '.join(f'{r:.0f}' for r in s['windowDecPerCpuS'])}, thermal "
                f"{[t['thermalState'] for t in rec['thermalAtBoundaries']]} (waited {cw['waitedS']}s for nominal), "
                f"lowpowermode {[rec['power'][k].get('lowPowerMode') for k in ('pre', 'mid', 'post')]} "
                f"-> {'PASS' if rec['pass'] else 'FAIL'}")
    log("done")


def pct(x):
    return "-" if x is None else f"{100 * x:.1f}%"


def cmd_report(args) -> None:
    recs = [json.loads(p.read_text()) for p in sorted(CELLS.glob("*.json"))]
    by_cell: dict[str, list[dict]] = {}
    for r in recs:
        by_cell.setdefault(r["cell"], []).append(r)
    final = {}
    for cell, rs in by_cell.items():
        rs.sort(key=lambda r: r["attempt"])
        passing = [r for r in rs if r["pass"]]
        final[cell] = {"used": passing[0] if passing else rs[-1], "attempts": rs}
    lines = []
    order = [(mo, ma, n) for ma in MATCHUPS for mo in MODES for n in WORKER_COUNTS]
    lines.append("### Throughput and trust check per cell (attempt used)\n")
    lines.append("| matchup | mode | workers | decisions/s (mean of 3 x 60 s) | window 1 / 2 / 3 | spread | games/s | "
                 "per worker dec/s | CPU per worker | attempts | mains (pre/mid/post) | heavy procs | trust check |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for mo, ma, n in order:
        c = f"{mo}-{ma}-w{n}"
        if c not in final:
            continue
        r = final[c]["used"]
        s = r["summary"]
        lines.append(f"| {ma} | {mo} | {n} | {s['decPerSec']:,.0f} | "
                     f"{' / '.join(f'{x:,.0f}' for x in s['windowDecRates'])} | {100 * s['spread']:.2f}% | "
                     f"{s['gamesPerSec']:.1f} | {s['decPerSec'] / n:,.0f} | {s['cpuPerWorker']:.2f} | "
                     f"{len(final[c]['attempts'])} (used a{r['attempt']}) | {'yes' if r['mainsAll'] else 'NO'} | "
                     f"{len(r['heavyProcesses'])} | {'PASS' if r['pass'] else 'FAIL'} |")
    lines.append("\n### Game statistics per cell (all games finished in the 3 measured windows)\n")
    lines.append("| matchup | mode | workers | games | decisions/game | turns/game | forced share | draw rate | "
                 "turn-limit rate | max-damage win rate | rejected | crashes | hangs | RSS/worker end (mean / max MB) | "
                 "RSS at warm-up end (MB) | heap used (MB) |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for mo, ma, n in order:
        c = f"{mo}-{ma}-w{n}"
        if c not in final:
            continue
        s = final[c]["used"]["summary"]
        lines.append(f"| {ma} | {mo} | {n} | {s['gamesFinished']:,} | {s['decisionsPerGame']:.2f} | {s['turnsPerGame']:.2f} | "
                     f"{pct(s['forcedShare'])} | {pct(s['drawRate'])} | {pct(s['turnLimitRate'])} | "
                     f"{pct(s['maxDamageWinRate']) if ma == 'maxdamage' else '-'} | {s['rejected']} | {s['crashes']} | "
                     f"{s['hangs']} | {s['rssMBEndMean']:.0f} / {s['rssMBEndMax']:.0f} | {s['rssMBStartMean']:.0f} | "
                     f"{s['heapMBEndMean']:.0f} |")
    lines.append("\n### Every attempt (including failed ones)\n")
    lines.append("| cell | attempt | decisions/s mean | window 1 / 2 / 3 | spread | decisions per CPU-s, window 1 / 2 / 3 | "
                 "CPU per worker, window 1 / 2 / 3 | thermalState at warm-up end, w1, w2, w3 end | waited for nominal (s) | "
                 "mains pre/mid/post | lowpowermode pre/mid/post | monitoring | heavy processes (name, % of one core) | pass |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for mo, ma, n in order:
        c = f"{mo}-{ma}-w{n}"
        for r in final.get(c, {}).get("attempts", []):
            s = r["summary"]
            wins = window_stats(r["workersRaw"])
            cpu = " / ".join(f"{w['cpuS'] / w['wallS']:.2f}" for w in wins)
            dcs = " / ".join(f"{w['decisions'] / w['cpuS']:.0f}" for w in wins)
            th = ", ".join(str(t["thermalState"]) for t in r.get("thermalAtBoundaries", []))
            pw = "/".join("AC" if r["power"][k]["ac"] else "BATTERY" for k in ("pre", "mid", "post"))
            hv = "; ".join(f"{h['cmd']} {h['cpu']:.0f}%" for h in r["heavyProcesses"]) or "none"
            lpm = "/".join(str(r["power"][k].get("lowPowerMode", "-")) for k in ("pre", "mid", "post"))
            mon = f"v{r.get('monitoring', {}).get('version', 1)}"
            lines.append(f"| {c} | {r['attempt']} | {s['decPerSec']:,.0f} | "
                         f"{' / '.join(f'{x:,.0f}' for x in s['windowDecRates'])} | {100 * s['spread']:.2f}% | {dcs} | "
                         f"{cpu} | {th} | {r.get('coolWait', {}).get('waitedS', '-')} | {pw} | {lpm} | {mon} | {hv} | "
                         f"{'PASS' if r['pass'] else 'FAIL'} |")
    pre = recs[0]["power"]["pre"] if recs else None
    if pre:
        lines.append("\nPower/thermal text logged before every attempt (identical in all " + str(len(recs)) + " attempts: "
                     + ("yes" if all(r["power"][k]["batt"].split("\n")[0] == pre["batt"].split("\n")[0]
                                     for r in recs for k in ("pre", "mid", "post")) else "NO") + "):\n")
        lines.append("```\n$ pmset -g batt\n" + pre["batt"] + "\n$ pmset -g therm\n" + pre["therm"] + "\n```")
    v2 = [r for r in recs if r.get("monitoring", {}).get("version") == 2]
    if v2:
        lpms = {r["power"][k].get("lowPowerMode") for r in v2 for k in ("pre", "mid", "post")}
        agree = all(r["power"][k]["thermalState"] == r["power"][k].get("thermalStateOsascript")
                    for r in v2 for k in ("pre", "post"))
        lines.append(f"\nMonitoring v2 attempts: {len(v2)}. lowpowermode values seen (pre/mid/post of every v2 attempt): "
                     f"{sorted(lpms, key=str)}. In-process thermalState equals the osascript reading at every pre/post "
                     f"point: {'yes' if agree else 'NO'}. `pmset -g` logged before the first v2 attempt:\n")
        lines.append("```\n$ pmset -g\n" + v2[0]["power"]["pre"]["pmset"] + "\n```")
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / "0.5-tables.md").write_text("\n".join(lines) + "\n")
    summary = {c: {"attempts": [{"attempt": r["attempt"], "pass": r["pass"], "spread": r["summary"]["spread"],
                                 "decPerSec": r["summary"]["decPerSec"]} for r in v["attempts"]],
                   "used": {k: v["used"][k] for k in ["attempt", "pass", "mainsAll", "workers", "mode", "matchup"]}
                   | {"summary": v["used"]["summary"], "heavy": v["used"]["heavyProcesses"]}}
               for c, v in final.items()}
    (RESULTS / "0.5-summary.json").write_text(json.dumps(summary, indent=1))
    print("\n".join(lines))


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--only", nargs="*")
    r.add_argument("--warmup", type=float, default=10)
    r.add_argument("--window", type=float, default=60)
    r.add_argument("--windows", type=int, default=3)
    sub.add_parser("report")
    args = ap.parse_args()
    {"run": cmd_run, "report": cmd_report}[args.cmd](args)


if __name__ == "__main__":
    main()
