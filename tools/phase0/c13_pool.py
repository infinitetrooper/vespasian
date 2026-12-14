"""Phase 0 / 0.2 rebuild (throwaway): build the frozen pool list by the C13 rule and apply the A3 floor.

Rule (decisions.md B4, C13; implementation-plan.md 0.2 and check 1.9):
  - a Mega's usage is folded into the forme it Mega-evolves from (Showdown's battleOnly), e.g.
    Charizard-Mega-Y -> Charizard, Floette-Mega -> Floette-Eternal;
  - cosmetic and gender formes are folded into their base. A forme counts as cosmetic/gender here when
    Showdown gives it the same base stats and the same types as its base species (C13 option (a): "forms
    with different stats or types are separate pool entries"). Smogon's tables already merge the purely
    cosmetic formes (Vivillon patterns, Alcremie flavours ...);
  - every other forme (different stats or types: Rotom-Wash, Arcanine-Hisui, Indeedee-F ...) is its own entry.
Ranking (B3): rating cutoff 1500, Sep/Oct/Nov 2026 blend of usage %, weighted by each month's battles.
A3 floor: the 100th entry has >= 2,000 team appearances (summary-table `Raw` column, latest full month
2026-11; the folded members' counts are summed, which is exact because Species Clause forbids two members
of one entry, which share a dex number, on the same team).

Reads   runs/phase-0/usage/<month>/usage/gen9championsvgc2026regmc-<cutoff>.txt
        a species-data file written by tools/phase0/c13_species.js
Writes  runs/phase-0/results/0.2-c13-pool.json and 0.2-c13-pool.md

Usage (from the project root):
    node tools/phase0/c13_species.js <names.json> <species.json>      # names.json: every name in the tables
    .venv/bin/python -I tools/phase0/c13_pool.py <species.json>
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
USAGE = ROOT / "runs/phase-0/usage"
RESULTS = ROOT / "runs/phase-0/results"
FMT = "gen9championsvgc2026regmc"
MONTHS = ["2026-09", "2026-10", "2026-11"]
LATEST = "2026-11"
CUTOFF = 1500
POOL_N = 100
A3_FLOOR = 2000
ROW = re.compile(r"\|\s*(\d+)\s*\|\s*(.+?)\s*\|\s*([\d.]+)%\s*\|\s*(\d+)\s*\|\s*([\d.]+)%\s*\|\s*(\d+)\s*\|")


def table(month: str, cutoff: int) -> dict:
    p = USAGE / month / "usage" / f"{FMT}-{cutoff}.txt"
    text = p.read_text()
    battles = int(re.search(r"Total battles:\s*(\d+)", text)[1])
    rows = {m[2]: {"usage": float(m[3]), "raw": int(m[4])} for m in ROW.finditer(text)}
    return {"battles": battles, "rows": rows, "sha256": hashlib.sha256(p.read_bytes()).hexdigest(), "file": str(p.relative_to(ROOT))}


def entry_of(name: str, sp: dict) -> tuple[str, str]:
    """Pool entry a stats name belongs to, and why."""
    r = sp[name]
    if r["isMega"]:
        frm = r["megaFrom"]
        # the forme it evolves from may itself be a gender forme (Meowstic-F) -> fold that too
        b = r["base"]
        if frm["name"] != b["name"] and frm["baseStats"] == b["baseStats"] and frm["types"] == b["types"]:
            return b["name"], f"Mega of {frm['name']} (gender/cosmetic forme of {b['name']})"
        return frm["name"], "Mega"
    if r["forme"] and r["name"] != r["base"]["name"]:
        b = r["base"]
        if r["baseStats"] == b["baseStats"] and r["types"] == b["types"]:
            return b["name"], "cosmetic/gender forme (same stats and types as base)"
        return r["name"], "battle-different forme (own entry)"
    return r["name"], "base"


def main() -> None:
    sp = json.loads(Path(sys.argv[1]).read_text())["species"]
    canon = {n: sp[n]["name"] for n in sp}          # Farfetch'd -> Farfetch’d etc.
    tabs = {m: table(m, CUTOFF) for m in MONTHS}
    latest0 = table(LATEST, 0)                         # Raw is the same at every cutoff; read it from cutoff 0 too
    tot_b = sum(t["battles"] for t in tabs.values())
    entries: dict[str, dict] = {}
    for m, t in tabs.items():
        for name, row in t["rows"].items():
            e, why = entry_of(name, sp)
            rec = entries.setdefault(e, {"entry": e, "members": {}, "blendUsage": 0.0, "rawLatest": 0, "rawByMonth": {}})
            rec["members"].setdefault(canon[name], why)
            rec["blendUsage"] += row["usage"] * t["battles"] / tot_b
            rec["rawByMonth"][m] = rec["rawByMonth"].get(m, 0) + row["raw"]
            if m == LATEST:
                rec["rawLatest"] += row["raw"]
    # cross-check: the Raw column is cutoff-independent
    raw_check = all(latest0["rows"][n]["raw"] == tabs[LATEST]["rows"][n]["raw"] for n in tabs[LATEST]["rows"])
    ranked = sorted(entries.values(), key=lambda r: -r["blendUsage"])
    for i, r in enumerate(ranked, 1):
        r["rank"] = i
    pool = ranked[:POOL_N]
    n100 = pool[-1]
    total_usage = sum(r["blendUsage"] for r in ranked)
    out = {
        "rule": "C13: Mega -> forme it evolves from; same-stats-and-types formes -> base; other formes separate",
        "format": FMT, "cutoff": CUTOFF, "months": MONTHS, "battles": {m: t["battles"] for m, t in tabs.items()},
        "sourceFiles": {m: {"file": t["file"], "sha256": t["sha256"]} for m, t in tabs.items()},
        "rawColumnCutoffIndependent": raw_check,
        "entriesTotal": len(ranked),
        "pool": [{"rank": r["rank"], "entry": r["entry"], "blendUsagePct": round(r["blendUsage"], 5),
                  "teamAppearances2026_11": r["rawLatest"], "members": r["members"]} for r in pool],
        "next": [{"rank": r["rank"], "entry": r["entry"], "blendUsagePct": round(r["blendUsage"], 5),
                  "teamAppearances2026_11": r["rawLatest"]} for r in ranked[POOL_N:POOL_N + 10]],
        "a3": {"entry100": n100["entry"], "teamAppearances2026_11": n100["rawLatest"], "floor": A3_FLOOR,
               "pass": n100["rawLatest"] >= A3_FLOOR,
               "minTeamAppearancesInPool": min(r["rawLatest"] for r in pool)},
        "coverageTop100Pct": round(100 * sum(r["blendUsage"] for r in pool) / total_usage, 2),
        "megaEntriesInPool": sum(1 for r in pool if sp.get(r["entry"], {}).get("isMega")),
        "foldedEntriesInPool": sum(1 for r in pool if len(r["members"]) > 1),
    }
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / "0.2-c13-pool.json").write_text(json.dumps(out, indent=1, ensure_ascii=False))
    L = [f"# Pool list by the C13 rule ({FMT}, cutoff {CUTOFF}, blend {', '.join(MONTHS)} weighted by battles)\n",
         f"A3 floor: #100 = **{n100['entry']}**, {n100['rawLatest']:,} team appearances in {LATEST} (floor {A3_FLOOR:,}): "
         f"**{'PASS' if out['a3']['pass'] else 'FAIL'}**. Top 100 cover {out['coverageTop100Pct']}% of team slots. "
         f"Entries ranked: {len(ranked)}. Mega entries in pool: {out['megaEntriesInPool']}.\n",
         "| rank | entry | blend usage % (1500) | team appearances 2026-11 | folded in |", "|---|---|---|---|---|"]
    for r in pool:
        fold = ", ".join(f"{k}" for k in r["members"] if k != r["entry"]) or "-"
        L.append(f"| {r['rank']} | {r['entry']} | {r['blendUsage']:.3f} | {r['rawLatest']:,} | {fold} |")
    L += ["\nNext 10 (not in the pool):\n", "| rank | entry | blend usage % | team appearances 2026-11 |", "|---|---|---|---|"]
    for r in ranked[POOL_N:POOL_N + 10]:
        L.append(f"| {r['rank']} | {r['entry']} | {r['blendUsage']:.3f} | {r['rawLatest']:,} |")
    (RESULTS / "0.2-c13-pool.md").write_text("\n".join(L) + "\n")
    print(json.dumps({k: out[k] for k in ("a3", "entriesTotal", "coverageTop100Pct", "megaEntriesInPool",
                                          "foldedEntriesInPool", "rawColumnCutoffIndependent")}, indent=1))


if __name__ == "__main__":
    main()
