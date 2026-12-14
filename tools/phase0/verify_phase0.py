"""`verify phase-0`: recompute the Phase 0 rule results and check the assembled report.

Checks (implementation-plan.md, Phase 0 "Rules applied when Phase 0 finishes", "Output", "Exit criteria"):
  0.12  B8: mean decisions/s of minutes 26-30 for both 0.6 runs, recomputed from the per-minute log;
        the chosen operating point must be the larger.
  0.13  B5: every 0.10 candidate's figures (a), (b) and end-to-end = min(a, b/2) over the last 5-minute
        window, recomputed from the run logs. 0.10 is inconclusive, so B5 was applied by the user's decision
        of 2026-12-14 (decisions.md row "B5 applied (0.10 inconclusive)"): 8 workers + TCP, 2 PPO passes,
        E0/L0 from run c8-tcp-a2. The check confirms the recorded E0, L0 and F equal the log values and
        that 8 + TCP also has the largest end-to-end rate among the valid runs of re-run 1 (information).
  0.14  B7 amended: candidate A (Showdown's own damage function on a copied battle) has 0 unexplained
        mismatches in 0.8.
  A3    the pool list built by the C13 rule has exactly 100 entries, no Mega entries, and its 100th entry
        has >= 2,000 team appearances.
  Report: docs/phase-0-decision-report.md starts with GO or STOP and contains neither "waiting for the user"
        nor "stops here for the user".

The measurement data lives under runs/phase-0/ and is deleted when Phase 0 is cleaned up; after that only
the report checks can run, and the data checks are reported as "skipped (data deleted)".

Usage (from the project root):
    .venv/bin/python -I tools/phase0/verify_phase0.py            # writes runs/phase-0/results/verify.json if runs/ exists
"""
from __future__ import annotations

import json
import math
import re
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RES = ROOT / "runs/phase-0/results"
REPORT = ROOT / "docs/phase-0-decision-report.md"
DECISIONS = ROOT / "docs/decisions.md"
PPO_PASSES = 2

# values recorded by the user's decision (decisions.md, "B5 applied (0.10 inconclusive)")
RECORDED = {"E0": 651.6, "L0": 651.9, "F": 978, "workers": 8, "transport": "tcp", "run": "c8-tcp-a2"}


def check_012() -> dict:
    p = RES / "0.6-summary.json"
    if not p.exists():
        return {"status": "skipped (data deleted)"}
    runs = json.loads(p.read_text())["runs"]
    means = {k: statistics.mean(m["decPerSec"] for m in v["perMinute"][25:30]) for k, v in runs.items()}
    chosen = max(means, key=means.get)
    ok = chosen == "full" and round(means["full"]) == 5828 and round(means["pcores"]) == 4603
    return {"status": "PASS" if ok else "FAIL", "means26to30": {k: round(v, 1) for k, v in means.items()},
            "chosen": chosen, "S0": round(means["full"], 1)}


def check_013() -> dict:
    p = RES / "0.10-summary.json"
    if not p.exists():
        return {"status": "skipped (data deleted)"}
    runs = json.loads(p.read_text())
    table = {}
    for tag, v in runs.items():
        w = v["windows"][-1]
        table[tag] = {"a": round(w["a"], 1), "b": round(w["b"], 1), "bHalf": round(w["b"] / PPO_PASSES, 1),
                      "endToEnd": round(min(w["a"], w["b"] / PPO_PASSES), 1), "validRun": v.get("validRun"),
                      "trustOk": v.get("trustOk")}
    win = runs[RECORDED["run"]]["windows"][-1]
    e0, l0 = win["a"], win["b"] / PPO_PASSES
    rec_ok = (round(e0, 1) == RECORDED["E0"] and round(l0, 1) == RECORDED["L0"]
              and math.ceil(1.5 * l0) == RECORDED["F"] and runs[RECORDED["run"]]["workers"] == RECORDED["workers"]
              and runs[RECORDED["run"]]["transport"] == RECORDED["transport"] and runs[RECORDED["run"]]["validRun"])
    r2 = {t: table[t]["endToEnd"] for t in table if t.endswith("-r2") and table[t]["validRun"]}
    best_r2 = max(r2, key=r2.get) if r2 else None
    any_trust = [t for t in table if table[t]["trustOk"] and table[t]["validRun"]]
    return {"status": "PASS" if rec_ok else "FAIL", "candidates": table,
            "E0": round(e0, 1), "L0": round(l0, 1), "F": RECORDED["F"], "F_exact": round(1.5 * l0, 2),
            "F_rule": "1.5 x L0 rounded up to the next whole decision/s",
            "validRunsPassingTrustCheck": any_trust, "bestEndToEndReRun1": best_r2,
            "note": "0.10 inconclusive; B5 applied by the user's decision of 2026-12-14"}


def check_014() -> dict:
    p = RES / "0.8.md"
    if not p.exists():
        return {"status": "skipped (data deleted)"}
    t = p.read_text()
    m = re.search(r"\| A: simulator on a copied battle \| ([\d,]+) \| (\d+) \| (\d+) \| \*\*(\d+)\*\*", t)
    if not m:
        return {"status": "FAIL", "reason": "0.14 table row for candidate A not found"}
    attacks, mism, expl, unexpl = (int(x.replace(",", "")) for x in m.groups())
    ok = unexpl == 0 and mism == expl
    return {"status": "PASS" if ok else "FAIL", "attacks": attacks, "mismatches": mism, "explained": expl,
            "unexplained": unexpl}


def check_a3() -> dict:
    p = RES / "0.2-c13-pool.json"
    if not p.exists():
        return {"status": "skipped (data deleted)"}
    d = json.loads(p.read_text())
    pool = d["pool"]
    ok = (len(pool) == 100 and d["megaEntriesInPool"] == 0 and pool[-1]["teamAppearances2026_11"] >= 2000
          and [r["rank"] for r in pool] == list(range(1, 101)))
    return {"status": "PASS" if ok else "FAIL", "entries": len(pool), "entry100": pool[-1]["entry"],
            "teamAppearances100": pool[-1]["teamAppearances2026_11"]}


def check_report() -> dict:
    if not REPORT.exists():
        return {"status": "FAIL", "reason": "report missing"}
    t = REPORT.read_text()
    first = t.splitlines()[0].strip() if t else ""
    bad = [s for s in ("waiting for the user", "stops here for the user") if s in t.lower()]
    first_ok = re.fullmatch(r"\**(GO|STOP)\**.*", first) is not None
    made = "## Made during build" in DECISIONS.read_text()
    ok = first_ok and not bad and made
    return {"status": "PASS" if ok else "FAIL", "firstLine": first, "staleWording": bad,
            "decisionsHasMadeDuringBuild": made}


def main() -> int:
    out = {"0.12": check_012(), "0.13": check_013(), "0.14": check_014(), "A3": check_a3(), "report": check_report()}
    out["pass"] = all(v["status"] in ("PASS",) or v["status"].startswith("skipped") for v in out.values()
                      if isinstance(v, dict))
    text = json.dumps(out, indent=1, ensure_ascii=False)
    print(text)
    if RES.exists():
        (RES / "verify.json").write_text(text)
    return 0 if out["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
