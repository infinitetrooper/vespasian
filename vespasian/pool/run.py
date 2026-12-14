"""Checks 1.9a-d and the stats-table check on the real pinned data, in the order the plan needs them.

    run(stats_dir=runs/phase-1/stats, *, download=True, table_path=data/stats-table.json.gz,
        write_table=True) -> {"1.9a": {...}, "1.9b": {...}, "1.9c": {...}, "1.9d": {...}, "table": {...}}
Each value has "status" ("pass" / "fail") and its measured values. Steps:
  1.9a  re-download the 280 pinned files (pre-approved; skipped for files already present and correct)
        and compare every checksum with Phase 0's appendix (all 280 must match);
  1.9b  build the list with pool script A (summary tables) and pool script B (chaos files), both from
        Showdown's own form data; pass when both give the same 100 entries, in the same order, with the
        same team appearances;
  1.9c  the C13 rule check (vespasian.pool.check) on both lists;
  1.9d  both lists equal Phase 0's frozen list entry for entry, in order (team appearances too);
  table build the compact stats table from script B's list, write it, load it back and check it against
        the raw files (every row, value, weight and source checksum). Done while the raw files exist.
Nothing is rebuilt or re-ranked on a failure: a failing check is reported as failing [A1].
`python -m vespasian.pool.run [--no-download] [--table PATH]` prints the result as JSON.
"""
from __future__ import annotations

import json
from pathlib import Path

from . import rule_a, rule_b, table
from .check import check_rule
from .forms import species_data
from .frozen import frozen_pool
from .stats import CUTOFF, DEFAULT_DIR, EXPECTED_FILES, FMT, MONTHS, download as fetch, expected_checksums, verify

ROOT = Path(__file__).resolve().parents[2]
TABLE_PATH = ROOT / "data/stats-table.json.gz"
POOL_SIZE = 100
A3_FLOOR = 2000


def _stats_names(stats_dir: Path) -> list[str]:
    names: set[str] = set()
    for m in MONTHS:
        names |= set(rule_a.read_table(stats_dir / m / f"{FMT}-{CUTOFF}.txt")[1])
        names |= set(json.loads((stats_dir / m / "chaos" / f"{FMT}-{CUTOFF}.json").read_text(encoding="utf-8"))["data"])
    return sorted(names)


def run(stats_dir: Path | str = DEFAULT_DIR, *, download: bool = True, table_path: Path | str = TABLE_PATH,
        write_table: bool = True) -> dict:
    stats_dir = Path(stats_dir)
    out: dict[str, dict] = {}
    expected = expected_checksums()
    dl = fetch(stats_dir, expected) if download else None
    v = verify(stats_dir, expected)
    out["1.9a"] = {"status": "pass" if len(expected) == EXPECTED_FILES and v["ok"] == EXPECTED_FILES else "fail",
                   "expected": len(expected), "matching": v["ok"], "mismatched": v["mismatched"],
                   "missing": v["missing"], "download": dl}
    if out["1.9a"]["status"] != "pass":
        for k in ("1.9b", "1.9c", "1.9d", "table"):
            out[k] = {"status": "fail", "reason": "1.9a failed: the stats files are not the pinned ones"}
        return out

    species = species_data(_stats_names(stats_dir), FMT)
    a = rule_a.build(stats_dir, species, fmt=FMT, months=MONTHS, cutoff=CUTOFF, n=POOL_SIZE)
    b = rule_b.build(stats_dir, species, fmt=FMT, months=MONTHS, cutoff=CUTOFF, n=POOL_SIZE)
    key = lambda es: [(e["entry"], e["team_appearances"]) for e in es]  # noqa: E731
    differ = [(i + 1, x, y) for i, (x, y) in enumerate(zip(key(a), key(b))) if x != y]
    out["1.9b"] = {"status": "pass" if len(a) == len(b) == POOL_SIZE and not differ else "fail",
                   "entries_a": len(a), "entries_b": len(b), "differences": differ[:20],
                   "max_usage_difference_points": max((abs(x["usage"] - y["usage"]) for x, y in zip(a, b)), default=None),
                   "list": [e["entry"] for e in a]}

    entry_forms = species_data([e["entry"] for e in a + b], FMT)
    forms = {**species, **entry_forms}
    ca, cb = check_rule(a, forms, n=POOL_SIZE, floor=A3_FLOOR), check_rule(b, forms, n=POOL_SIZE, floor=A3_FLOOR)
    ok_c = all(c["entries"] == POOL_SIZE and c["megas"] == 0 and c["cosmetic"] == 0 and c["separate_forms_ok"]
               and c["floor_ok"] and not c["problems"] for c in (ca, cb))
    out["1.9c"] = {"status": "pass" if ok_c else "fail", "rule_a": ca, "rule_b": cb,
                   "entry_100": a[-1]["entry"] if a else None,
                   "entry_100_team_appearances": a[-1]["team_appearances"] if a else None, "floor": A3_FLOOR}

    frozen = frozen_pool()
    fkey = [(f["entry"], f["team_appearances"]) for f in frozen]
    da = [(i + 1, x, y) for i, (x, y) in enumerate(zip(key(a), fkey)) if x != y]
    db = [(i + 1, x, y) for i, (x, y) in enumerate(zip(key(b), fkey)) if x != y]
    folded = [(e["entry"], sorted({species[m]["name"] for m in e["members"]} - {e["entry"]}), sorted(f["folded"]))
              for e, f in zip(a, frozen)]
    folded_diff = [x for x in folded if x[1] != x[2]]
    out["1.9d"] = {"status": "pass" if len(a) == len(b) == len(frozen) == POOL_SIZE and not da and not db and not folded_diff else "fail",
                   "frozen_entries": len(frozen), "differences_a": da[:20], "differences_b": db[:20],
                   "folded_differences": folded_diff[:20],
                   "max_usage_difference_vs_report_points": max((abs(x["usage"] - f["usage"]) for x, f in zip(a, frozen)), default=None)}

    t = table.build(stats_dir, b, species, fmt=FMT, months=MONTHS, cutoff=CUTOFF)
    if write_table:
        table.write(t, table_path)
        t = table.load(table_path)
    tc = table.check(t, stats_dir)
    pool_rows = [e for e in t["pool"] if e in t["entries"]]
    out["table"] = {"status": "pass" if not tc["mismatches"] and len(pool_rows) == POOL_SIZE
                    and tc["entries_checked"] == len(t["entries"]) else "fail",
                    "path": str(table_path) if write_table else None,
                    "bytes": Path(table_path).stat().st_size if write_table else None,
                    "rows": len(t["entries"]), "pool_rows": len(pool_rows), "mega_rows": len(t["megas"]),
                    "rows_checked": tc["entries_checked"], "mismatches": tc["mismatches"][:50],
                    "mismatch_count": len(tc["mismatches"]), "source": t["source"],
                    "values": {c: sum(len(r[c]) for r in t["entries"].values()) for c in table.CATEGORIES}}
    return out


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--stats-dir", default=str(DEFAULT_DIR))
    ap.add_argument("--no-download", action="store_true")
    ap.add_argument("--table", default=str(TABLE_PATH))
    args = ap.parse_args()
    res = run(args.stats_dir, download=not args.no_download, table_path=args.table)
    print(json.dumps(res, indent=1, ensure_ascii=False))
