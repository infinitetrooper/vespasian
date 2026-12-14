"""Phase 0 / 0.10: per-attempt tables and learner step-up evidence (throwaway, read-only over run.json).

Reads runs/phase-0/inv10/<tag>/run.json through inv10_combined.summarize (same definitions as the
trust check; nothing recomputed differently) and prints markdown tables per attempt suffix:
windows, per-minute (a)/(b), per-minute learner step ms, the step-up minute, and the
not-a-harness-bug evidence (MPS memory, loss range, copy time, update index at the step-up,
learner wait, thermalState, battery).

Step-up minute (descriptive only, not a check): the first measured minute whose median learner
step exceeds 300 ms (the same marker as 0.10.md's earlier table); "before" is the median of the
per-minute medians before it, "after" the median of the per-minute medians from it on.

Usage: .venv/bin/python tools/phase0/inv10_attempts.py -r2 -a2 -a3
"""
import json
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import inv10_combined as c  # noqa: E402

RUN = c.RUN
ORDER = ["c8-tcp", "c8-pipe", "c6-tcp", "c6-pipe"]
STEP_MARK_MS = 300.0


def f0(x):
    return f"{x:,.0f}" if isinstance(x, (int, float)) else "-"


def f1(x):
    return f"{x:.1f}" if isinstance(x, (int, float)) else "-"


def pct(x):
    return f"{100 * x:.2f}%" if isinstance(x, (int, float)) else "-"


def analyse(tag):
    p = RUN / tag / "run.json"
    if not p.exists():
        return None
    rec = json.loads(p.read_text())
    s = c.summarize(rec)
    ups = [u for u in rec["learner"] if u["ev"] == "update"]
    m0 = rec["startAt"] + rec["warmupS"]
    per = s["stepMsPerMinute"]
    up_min = next((i + 1 for i, v in enumerate(per) if v is not None and v > STEP_MARK_MS), None)
    before = statistics.median([v for v in per[: up_min - 1] if v]) if up_min and up_min > 1 else None
    after = statistics.median([v for v in per[up_min - 1:] if v]) if up_min else None
    k_up = None
    if up_min:
        lo = m0 + (up_min - 1) * 60
        k_up = next((u["k"] for u in ups if u["steps"] and u["steps"][0][0] >= lo), None)
    mon = rec["monitor"]
    th1 = next((round((float(x["t"]) - m0) / 60, 1) for x in mon if x["power"].get("thermalState", 0) >= 1), None)
    batt = lambda b: b.splitlines()[-1].strip().split("\t")[-1].replace(" present: true", "") if b else ""
    gate = ((rec.get("cool") or {}).get("gate") or {}).get("probes") or []
    return {
        "tag": tag, "s": s, "upMin": up_min, "beforeMs": before, "afterMs": after, "kUp": k_up, "updates": len(ups),
        "mpsDriver": (min(u["mpsDriverMB"] for u in ups), max(u["mpsDriverMB"] for u in ups)),
        "mpsCurrent": (min(u["mpsCurrentMB"] for u in ups), max(u["mpsCurrentMB"] for u in ups)),
        "loss": (min(u["loss"] for u in ups), max(u["loss"] for u in ups)),
        "nanLoss": sum(1 for u in ups if u["loss"] != u["loss"]),
        "copyS": (min(u["copyS"] for u in ups[1:]), max(u["copyS"] for u in ups[1:])),
        "thermal1Min": th1, "maxThermal": max(x["power"].get("thermalState", 0) for x in mon),
        "battStart": batt(rec["prePower"]["batt"]), "battEnd": batt(rec["postPower"]["batt"]),
        "idleS": (rec.get("cool") or {}).get("idleTotalS"), "gateMs": [p_["medianMs"] for p_ in gate],
        "startIso": c.datetime.fromtimestamp(rec["startAt"]).isoformat(timespec="seconds"),
    }


def tables(suffix):
    rows = [analyse(t + suffix) for t in ORDER]
    rows = [r for r in rows if r]
    if not rows:
        return f"(no runs with suffix {suffix})\n"
    L = [f"### Attempt `{suffix}`: trust check and end-to-end (last window = minutes 10-15)\n",
         "| run | started | (a) last | (b) last | (b)/2 | end-to-end | spread (a) | spread (b) | memory max GB | swap growth GB | trust check | valid (AC all / contaminated) |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        s = r["s"]
        L.append(f"| {r['tag']} | {r['startIso']} | {f1(s['a_last'])} | {f1(s['b_last'])} | {f1(s['b_last'] / 2)} | **{f1(s['endToEnd'])}** | "
                 f"{pct(s['spreadA'])} | {pct(s['spreadB'])} | {s['memFootprintMaxGB']:.2f} | {s['swapGrowthGB']:.2f} | "
                 f"{'PASS' if s['trustOk'] else 'FAIL'} | {s['acAll']} / {s['contaminated']} |")
    L += ["", "| run | window | (a) decisions/s | (b) positions/s | (b)/2 | end-to-end | games/s |", "|---|---|---|---|---|---|---|"]
    for r in rows:
        for w in r["s"]["windows"]:
            L.append(f"| {r['tag']} | {w['fromS'] / 60:.0f}-{w['toS'] / 60:.0f} min | {f1(w['a'])} | {f1(w['b'])} | {f1(w['bHalf'])} | {f1(w['endToEnd'])} | {f1(w['games'])} |")
    n = max(len(r["s"]["minutes"]) for r in rows)
    L += ["", "Per minute, (a) decisions/s / (b) positions/s / learner step median ms:", "",
          "| minute | " + " | ".join(r["tag"] for r in rows) + " |", "|---|" + "---|" * len(rows)]
    for i in range(n):
        cells = []
        for r in rows:
            mm, st = r["s"]["minutes"], r["s"]["stepMsPerMinute"]
            cells.append(f"{f0(mm[i]['a'])} / {f0(mm[i]['b'])} / {f1(st[i])}" if i < len(mm) else "-")
        L.append(f"| {i + 1} | " + " | ".join(cells) + " |")
    L += ["", "Learner step-up and harness-bug evidence:", "",
          "| run | step-up minute (first > 300 ms) | step ms before / after | update k at step-up (of total) | learner wait | actor blocked | MPS driver MB min-max | MPS current MB min-max | loss min / max (NaN) | copy s per rollout | thermalState 1 from minute (max) | battery start -> end | idle s / gate probe ms |",
          "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        s = r["s"]
        L.append(f"| {r['tag']} | {r['upMin'] or 'none'} | {f1(r['beforeMs'])} / {f1(r['afterMs'])} | {r['kUp'] or '-'} ({r['updates']}) | "
                 f"{pct(s['learnerWaitShare'])} | {pct(s['stallShare'])} | {r['mpsDriver'][0]:.0f}-{r['mpsDriver'][1]:.0f} | "
                 f"{r['mpsCurrent'][0]:.0f}-{r['mpsCurrent'][1]:.0f} | {r['loss'][0]:+.3f} / {r['loss'][1]:+.3f} ({r['nanLoss']}) | "
                 f"{r['copyS'][0]:.3f}-{r['copyS'][1]:.3f} | {r['thermal1Min']} ({r['maxThermal']}) | {r['battStart']} -> {r['battEnd']} | "
                 f"{f0(r['idleS'])} / {', '.join(f1(x) for x in r['gateMs'])} |")
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    for suf in sys.argv[1:] or ["-r2"]:
        print(tables(suf))
