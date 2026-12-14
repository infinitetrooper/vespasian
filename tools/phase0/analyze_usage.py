"""Phase 0 / investigation 0.2 (throwaway): tabulate Smogon usage stats for Champions doubles formats,
run 0.2's trust checks and the A3 sufficiency test.

Reads   runs/phase-0/usage/<month>/{usage,chaos,moveset}/...  (from fetch_usage_stats.py)
        runs/phase-0/usage/manifest.json
        runs/phase-0/results/0.2-legal-pool.json             (from legal_pool.js)
        runs/phase-0/results/champions-formats.json          (from 0.1 setup)
Writes  runs/phase-0/results/0.2-tables.json   every number below, machine-readable
        runs/phase-0/results/0.2-tables.md     markdown tables for the results file
        runs/phase-0/results/0.2-depth-<fmt>-<month>.csv  per-Pokemon depth, top 150, all cutoffs
        runs/phase-0/results/0.2-checksums.txt  sha256 of every downloaded file

Usage (from the project root):
    .venv/bin/python -I tools/phase0/analyze_usage.py
"""

import csv
import json
import re
import statistics as st
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
USAGE = ROOT / "runs/phase-0/usage"
RES = ROOT / "runs/phase-0/results"
MONTHS = ["2026-09", "2026-10", "2026-11"]
LATEST = MONTHS[-1]
CUTOFFS = ["0", "1500", "1630", "1760"]
PRIMARY = "gen9championsvgc2026regmc"

# ---- frozen thresholds (from docs/implementation-plan.md 0.2 and docs/decisions.md A3) ----
SUM_TARGET, SUM_TOL = 600.0, 1.0        # usage % sums to 600 % +/- 1 (read strictly: +/- 1 percentage point)
AGREE_TOL = 0.1                         # summary vs detailed, every top-100 figure, within 0.1 points
RANKCORR_EXPECT = 0.8                   # flagged, not failed
A3_BATTLES = 200_000
A3_RANK100_APPEARANCES = 2_000


def toid(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def parse_usage_table(path: Path) -> dict:
    lines = path.read_text().splitlines()
    battles = int(re.search(r"Total battles:\s*(\d+)", lines[0]).group(1))
    avgw = float(re.search(r"Avg\. weight/team:\s*([\d.]+)", lines[1]).group(1))
    rows = []
    for ln in lines:
        m = re.match(r"\|\s*(\d+)\s*\|\s*(.+?)\s*\|\s*([\d.]+)%\s*\|\s*(\d+)\s*\|\s*([\d.]+)%\s*\|\s*(\d+)\s*\|\s*([\d.]+)%\s*\|", ln)
        if m:
            rows.append({"rank": int(m[1]), "name": m[2], "usage": float(m[3]), "raw": int(m[4]),
                         "raw_pct": float(m[5]), "real": int(m[6]), "real_pct": float(m[7])})
    rows.sort(key=lambda r: r["rank"])
    return {"battles": battles, "avg_weight": avgw, "rows": rows}


def load_chaos(path: Path) -> dict:
    return json.loads(path.read_text())


def spearman(a, b) -> float:
    ra = np.argsort(np.argsort(a)).astype(float)
    rb = np.argsort(np.argsort(b)).astype(float)
    return float(np.corrcoef(ra, rb)[0, 1])


def cover(counts: dict, frac: float) -> int:
    v = sorted((x for x in counts.values() if x > 0), reverse=True)
    tot = sum(v)
    acc = 0.0
    for i, x in enumerate(v, 1):
        acc += x
        if acc >= frac * tot - 1e-9:
            return i
    return len(v)


def depth(entry: dict) -> dict:
    """Distinct options listed for one Pokemon in a chaos file."""
    moves = {k: v for k, v in entry["Moves"].items() if k and v > 0}           # '' = empty move slot
    items = {k: v for k, v in entry["Items"].items() if v > 0}
    abil = {k: v for k, v in entry["Abilities"].items() if v > 0}
    spreads = {k: v for k, v in entry["Spreads"].items() if v > 0}
    mates = {k: v for k, v in entry["Teammates"].items() if v > 0}
    w = sum(entry["Abilities"].values())                                      # weighted team count
    def ge1(d, denom):
        return sum(1 for x in d.values() if x >= 0.01 * denom)
    return {
        "weighted_count": w,
        "moves": len(moves), "items": len(items), "items_excl_nothing": len([k for k in items if k != "nothing"]),
        "abilities": len(abil), "spreads": len(spreads), "teammates": len(mates),
        "moves_ge1pct": ge1(moves, w), "items_ge1pct": ge1(items, w), "abilities_ge1pct": ge1(abil, w),
        "spreads_ge1pct": ge1(spreads, w), "teammates_ge1pct": ge1(mates, w),
        "spreads_cover50": cover(spreads, 0.5), "spreads_cover80": cover(spreads, 0.8),
        "top_spread_share": (max(spreads.values()) / w) if spreads and w else 0.0,
        "top_item": max(items, key=items.get) if items else "", "top_ability": max(abil, key=abil.get) if abil else "",
        "top4_moves": sorted(sorted(moves, key=moves.get, reverse=True)[:4]),
        "_moves": moves, "_items": items, "_abil": abil,
    }


def summarize(vals):
    vals = list(vals)
    return {"min": min(vals), "median": st.median(vals), "max": max(vals)} if vals else {}


def main() -> None:
    manifest = json.loads((USAGE / "manifest.json").read_text())
    legal = json.loads((RES / "0.2-legal-pool.json").read_text())["formats"]
    sd_formats = {f["id"]: f for f in json.loads((RES / "champions-formats.json").read_text())}
    # formats in Smogon's stats but no longer in the pinned Showdown: game type from their upstream definition
    removed = {"gen9championsmegaevolutionbattle": ("doubles (removed upstream 2026-11-18)", "1", "4"),
               "gen9championsbssregmb": ("singles (BSS; not in pinned Showdown)", "1", "3")}
    out: dict = {"months": MONTHS, "cutoffs": CUTOFFS, "primary": PRIMARY, "checks": {}}
    md: list[str] = []

    # ---------------- checksums ----------------
    with open(RES / "0.2-checksums.txt", "w") as fh:
        for f in manifest["files"]:
            fh.write(f"{f['sha256']}  {f['bytes']:>9}  {f['month']}/{f['kind']}/{f['name']}  {f['url']}\n")
    out["checksums_recorded"] = len(manifest["files"])

    # ---------------- battles per month, every Champions format ----------------
    fmts_all = sorted({f["name"].rsplit("-", 1)[0] for f in manifest["files"] if f["kind"] == "usage"})
    battles = {}
    for fmt in fmts_all:
        battles[fmt] = {}
        for m in MONTHS:
            p = USAGE / m / "usage" / f"{fmt}-0.txt"
            battles[fmt][m] = parse_usage_table(p)["battles"] if p.exists() else None
    out["battles"] = battles
    md.append("### Battles per month (cutoff-0 table header), every Champions format in Smogon's stats\n")
    md.append("| format | in pinned Showdown | game type | Bo | picked | " + " | ".join(MONTHS) + " |")
    md.append("|---|---|---|---|---|" + "---|" * len(MONTHS))
    for fmt in sorted(fmts_all, key=lambda f: -(battles[f][LATEST] or 0)):
        sd = sd_formats.get(fmt)
        gt, bo, pk = removed.get(fmt, ("?", "?", "?"))
        if sd:
            gt, bo, pk = sd["gameType"], ("3" if "bo3" in fmt else "1"), (sd.get("pickedTeamSize") or "-")
        md.append(f"| {fmt} | {'yes' if sd else 'no'} | {gt} | {bo} | {pk} | " +
                  " | ".join(f"{battles[fmt][m]:,}" if battles[fmt][m] is not None else "-" for m in MONTHS) + " |")
    md.append("")

    # ---------------- per detailed doubles format ----------------
    detailed = sorted({f["name"].rsplit("-", 1)[0] for f in manifest["files"] if f["kind"] == "chaos"}
                      - {k for k, v in removed.items() if v[0].startswith("singles")})
    sum_rows, agree_rows = [], []
    tables: dict = {}
    for fmt in detailed:
        tables[fmt] = {}
        for m in MONTHS:
            if not (USAGE / m / "usage" / f"{fmt}-0.txt").exists():
                continue
            tables[fmt][m] = {}
            for c in CUTOFFS:
                ut = parse_usage_table(USAGE / m / "usage" / f"{fmt}-{c}.txt")
                ch = load_chaos(USAGE / m / "chaos" / f"{fmt}-{c}.json")
                rows = ut["rows"]
                tsum = sum(r["usage"] for r in rows)
                csum = 100 * sum(v["usage"] for v in ch["data"].values())
                # agreement: every top-100 usage figure in the summary vs chaos 'usage'
                worst, worst_name, missing = 0.0, "", []
                for r in rows[:100]:
                    e = ch["data"].get(r["name"])
                    if e is None:
                        missing.append(r["name"])
                        continue
                    d = abs(r["usage"] - 100 * e["usage"])
                    if d > worst:
                        worst, worst_name = d, r["name"]
                sum_rows.append((fmt, m, c, tsum, csum, len(rows), len(ch["data"])))
                agree_rows.append((fmt, m, c, worst, worst_name, missing))
                tables[fmt][m][c] = {"ut": ut, "ch": ch}

    # trust check 1: sums
    sum_fail = [r for r in sum_rows if abs(r[3] - SUM_TARGET) > SUM_TOL or abs(r[4] - SUM_TARGET) > SUM_TOL]
    out["checks"]["usage_sum_600"] = {
        "threshold": f"{SUM_TARGET} +/- {SUM_TOL} points", "files_checked": 2 * len(sum_rows),
        "table_sum_range": [min(r[3] for r in sum_rows), max(r[3] for r in sum_rows)],
        "chaos_sum_range": [min(r[4] for r in sum_rows), max(r[4] for r in sum_rows)],
        "failures": [list(r) for r in sum_fail], "pass": not sum_fail,
        "primary_latest": [list(r) for r in sum_rows if r[0] == PRIMARY and r[1] == LATEST],
    }
    md.append("### Trust check: usage % sums to 600 % +/- 1 (summary table, and chaos `usage` field)\n")
    md.append("| format | month | cutoff | summary-table sum % | chaos sum % | Pokemon in table | Pokemon in chaos | pass |")
    md.append("|---|---|---|---|---|---|---|---|")
    for r in sum_rows:
        ok = abs(r[3] - SUM_TARGET) <= SUM_TOL and abs(r[4] - SUM_TARGET) <= SUM_TOL
        md.append(f"| {r[0]} | {r[1]} | {r[2]} | {r[3]:.4f} | {r[4]:.4f} | {r[5]} | {r[6]} | {'PASS' if ok else 'FAIL'} |")
    md.append("")

    # trust check 2: agreement
    agree_fail = [r for r in agree_rows if r[3] > AGREE_TOL or r[5]]
    out["checks"]["summary_vs_detailed_top100"] = {
        "threshold": f"every top-100 figure within {AGREE_TOL} points", "file_pairs_checked": len(agree_rows),
        "max_abs_diff_overall": max(r[3] for r in agree_rows),
        "failures": [[r[0], r[1], r[2], r[3], r[4], r[5]] for r in agree_fail], "pass": not agree_fail,
    }
    md.append("### Trust check: summary table vs detailed (chaos) file, every top-100 usage figure within 0.1 points\n")
    md.append("| format | month | cutoff | max abs diff (points) | at | top-100 names missing from chaos | pass |")
    md.append("|---|---|---|---|---|---|---|")
    for r in agree_rows:
        ok = r[3] <= AGREE_TOL and not r[5]
        md.append(f"| {r[0]} | {r[1]} | {r[2]} | {r[3]:.5f} | {r[4]} | {len(r[5])} | {'PASS' if ok else 'FAIL'} |")
    md.append("")

    # trust check 3 (reported, flagged not failed): month-to-month Spearman of the top 100
    corr = []
    for fmt in detailed:
        ms = [m for m in MONTHS if m in tables[fmt]]
        for a, b in [(ms[i], ms[j]) for i in range(len(ms)) for j in range(i + 1, len(ms))]:
            for c in CUTOFFS:
                ra = [r["name"] for r in tables[fmt][a][c]["ut"]["rows"]]
                rb = {r["name"]: r["rank"] for r in tables[fmt][b][c]["ut"]["rows"]}
                top = ra[:100]
                if len(top) < 100:
                    continue
                nb = len(rb) + 1
                x = list(range(1, 101))
                y = [rb.get(n, nb) for n in top]
                rb_top = {n for n, k in rb.items() if k <= 100}
                corr.append((fmt, a, b, c, spearman(x, y), len(set(top) & rb_top), sum(1 for n in top if n not in rb)))
    out["checks"]["month_rank_corr_top100"] = {
        "expect": f">= {RANKCORR_EXPECT} (lower is flagged, not failed)",
        "rows": [list(r) for r in corr],
        "flagged": [list(r) for r in corr if r[4] < RANKCORR_EXPECT],
    }
    md.append("### Month-to-month Spearman rank correlation of the top 100 (earlier month's top 100; ranks in the later month; absent = last+1)\n")
    md.append("| format | from | to | cutoff | Spearman rho | top-100 overlap | absent in later month | flag (< 0.8) |")
    md.append("|---|---|---|---|---|---|---|---|")
    for r in corr:
        md.append(f"| {r[0]} | {r[1]} | {r[2]} | {r[3]} | {r[4]:.3f} | {r[5]}/100 | {r[6]} | {'FLAG' if r[4] < RANKCORR_EXPECT else ''} |")
    md.append("")

    # ---------------- main tabulations for every detailed doubles format / month / cutoff ----------------
    tab = {}
    md.append("### Pool size, rank checkpoints and cumulative usage\n")
    md.append("Appearances = the summary table's `Raw` column (team appearances, unweighted; identical at every cutoff, only the ranking changes). "
              "`eff` = weighted team count at that cutoff (sum of the Pokemon's ability weights in the chaos file), a lower bound on the effective sample size since every weight is <= 1. "
              "Cumulative usage = share of all team slots (sum of usage % / 600 %).\n")
    md.append("| format | month | cutoff | battles | Pokemon listed | #1 raw (eff) | #50 raw (eff) | #100 raw (eff) | #150 raw (eff) | top 60 | top 80 | top 100 | top 120 |")
    md.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for fmt in detailed:
        tab[fmt] = {}
        for m in tables[fmt]:
            tab[fmt][m] = {}
            for c in CUTOFFS:
                ut, ch = tables[fmt][m][c]["ut"], tables[fmt][m][c]["ch"]["data"]
                rows = ut["rows"]
                tot = sum(r["usage"] for r in rows)
                rk = {}
                for k in (1, 50, 100, 150):
                    if len(rows) >= k:
                        r = rows[k - 1]
                        e = ch.get(r["name"])
                        rk[k] = {"name": r["name"], "usage": r["usage"], "raw": r["raw"], "real": r["real"],
                                 "eff": sum(e["Abilities"].values()) if e else None,
                                 "chaos_raw": e["Raw count"] if e else None}
                cum = {n: 100 * sum(r["usage"] for r in rows[:n]) / tot for n in (60, 80, 100, 120)}
                listed = sum(1 for r in rows if r["raw"] > 0)
                tab[fmt][m][c] = {"battles": ut["battles"], "avg_weight": ut["avg_weight"], "listed": listed,
                                  "ranks": rk, "cum": cum,
                                  "chaos_total_weight_teams": sum(sum(v["Abilities"].values()) for v in ch.values()) / 6}
                def cell(k):
                    if k not in rk:
                        return "-"
                    x = rk[k]
                    eff = f"{x['eff']:,.0f}" if x["eff"] is not None else "not in chaos"
                    return f"{x['name']} {x['raw']:,} ({eff})"
                md.append(f"| {fmt} | {m} | {c} | {ut['battles']:,} | {listed} | {cell(1)} | {cell(50)} | {cell(100)} | {cell(150)} | "
                          + " | ".join(f"{cum[n]:.1f}%" for n in (60, 80, 100, 120)) + " |")
    md.append("")
    out["tabulations"] = tab

    # ---------------- depth of per-Pokemon data, top 150 ----------------
    dep_summary = {}
    md.append("### Depth of the per-Pokemon detail (chaos files), top 150 by usage at each cutoff: min / median / max across the 150\n")
    md.append("Counts are distinct entries with weight > 0 (moves exclude the empty-slot key `''`; items include `nothing`). "
              "`>=1%` columns count entries held by at least 1 % of that Pokemon's weighted teams.\n")
    md.append("| format | month | cutoff | moves | items | abilities | spreads | teammates | moves >=1% | items >=1% | spreads >=1% | teammates >=1% | spreads to cover 50% | spreads to cover 80% | top-spread share |")
    md.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    pool_union = {}
    for fmt in detailed:
        dep_summary[fmt] = {}
        for m in tables[fmt]:
            dep_summary[fmt][m] = {}
            csv_rows = []
            for c in CUTOFFS:
                ut, ch = tables[fmt][m][c]["ut"], tables[fmt][m][c]["ch"]["data"]
                top = [r["name"] for r in ut["rows"][:150]]
                ds = {n: depth(ch[n]) for n in top if n in ch}
                empty = [n for n, d in ds.items() if min(d["moves"], d["items"], d["abilities"], d["spreads"], d["teammates"]) == 0]
                keys = ["moves", "items", "abilities", "spreads", "teammates", "moves_ge1pct", "items_ge1pct",
                        "spreads_ge1pct", "teammates_ge1pct", "spreads_cover50", "spreads_cover80", "top_spread_share"]
                s = {k: summarize(d[k] for d in ds.values()) for k in keys}
                s["n"] = len(ds)
                s["pokemon_with_any_empty_category"] = empty
                dep_summary[fmt][m][c] = s
                def f(k, pct=False):
                    x = s[k]
                    if pct:
                        return f"{100*x['min']:.1f}% / {100*x['median']:.1f}% / {100*x['max']:.1f}%"
                    return f"{x['min']} / {x['median']:g} / {x['max']}"
                md.append(f"| {fmt} | {m} | {c} | " + " | ".join(f(k) for k in keys[:-1]) + f" | {f('top_spread_share', True)} |")
                for rank, n in enumerate(top, 1):
                    if n not in ds:
                        continue
                    d = ds[n]
                    csv_rows.append([c, rank, n, f"{next(r['usage'] for r in ut['rows'] if r['name']==n):.5f}",
                                     next(r['raw'] for r in ut['rows'] if r['name'] == n), round(d["weighted_count"], 1)]
                                    + [d[k] for k in keys[:-1]] + [round(d["top_spread_share"], 4)])
                # pool union (top 100) for B4
                t100 = [n for n in top[:100] if n in ds]
                pool_union.setdefault(fmt, {}).setdefault(m, {})[c] = {
                    "moves_any": len(set().union(*(ds[n]["_moves"] for n in t100))),
                    "items_any": len(set().union(*(ds[n]["_items"] for n in t100)) - {"nothing"}),
                    "abilities_any": len(set().union(*(ds[n]["_abil"] for n in t100))),
                    "moves_ge1pct": len({k for n in t100 for k, v in ds[n]["_moves"].items() if v >= 0.01 * ds[n]["weighted_count"]}),
                    "items_ge1pct": len({k for n in t100 for k, v in ds[n]["_items"].items() if v >= 0.01 * ds[n]["weighted_count"]} - {"nothing"}),
                    "abilities_ge1pct": len({k for n in t100 for k, v in ds[n]["_abil"].items() if v >= 0.01 * ds[n]["weighted_count"]}),
                }
            with open(RES / f"0.2-depth-{fmt}-{m}.csv", "w", newline="") as fh:
                w = csv.writer(fh)
                w.writerow(["cutoff", "rank", "pokemon", "usage_pct", "raw_appearances", "weighted_count", "moves", "items",
                            "abilities", "spreads", "teammates", "moves_ge1pct", "items_ge1pct", "spreads_ge1pct",
                            "teammates_ge1pct", "spreads_cover50", "spreads_cover80", "top_spread_share"])
                w.writerows(csv_rows)
    md.append("")
    out["depth_top150"] = dep_summary
    out["pool_union_top100"] = pool_union

    md.append("### Distinct moves / items / abilities implied by the top-100 pool (union over the 100 Pokemon)\n")
    md.append("| format | month | cutoff | moves (any) | moves (>=1% on some Pokemon) | items excl. nothing (any) | items (>=1%) | abilities (any) | abilities (>=1%) |")
    md.append("|---|---|---|---|---|---|---|---|---|")
    for fmt in detailed:
        for m in pool_union[fmt]:
            for c in CUTOFFS:
                p = pool_union[fmt][m][c]
                md.append(f"| {fmt} | {m} | {c} | {p['moves_any']} | {p['moves_ge1pct']} | {p['items_any']} | {p['items_ge1pct']} | {p['abilities_any']} | {p['abilities_ge1pct']} |")
    md.append("")

    # ---------------- B3/B4 extras for the primary format ----------------
    pm = tables[PRIMARY]
    # cutoff-vs-cutoff, latest month
    cc = []
    for i, a in enumerate(CUTOFFS):
        for b in CUTOFFS[i + 1:]:
            ra = [r["name"] for r in pm[LATEST][a]["ut"]["rows"]][:100]
            rbm = {r["name"]: r["rank"] for r in pm[LATEST][b]["ut"]["rows"]}
            y = [rbm.get(n, len(rbm) + 1) for n in ra]
            ov = len(set(ra) & {n for n, k in rbm.items() if k <= 100})
            # common sets: top item, top ability, top-4 moves agree, over the top 100 of cutoff a present in both
            cha, chb = pm[LATEST][a]["ch"]["data"], pm[LATEST][b]["ch"]["data"]
            same_item = same_ab = same_mv = n = 0
            for nm in ra:
                if nm in cha and nm in chb:
                    da, db = depth(cha[nm]), depth(chb[nm])
                    n += 1
                    same_item += da["top_item"] == db["top_item"]
                    same_ab += da["top_ability"] == db["top_ability"]
                    same_mv += da["top4_moves"] == db["top4_moves"]
            cc.append({"a": a, "b": b, "spearman": spearman(list(range(1, 101)), y), "overlap": ov,
                       "same_top_item": same_item, "same_top_ability": same_ab, "same_top4_moves": same_mv, "n": n})
    out["primary_cutoff_compare_latest"] = cc
    md.append(f"### {PRIMARY}, {LATEST}: how different the cutoffs are (top 100 of the first cutoff)\n")
    md.append("| cutoff A | cutoff B | Spearman rho | top-100 overlap | same most-used item | same most-used ability | same 4 most-used moves |")
    md.append("|---|---|---|---|---|---|---|")
    for r in cc:
        md.append(f"| {r['a']} | {r['b']} | {r['spearman']:.3f} | {r['overlap']}/100 | {r['same_top_item']}/{r['n']} | {r['same_top_ability']}/{r['n']} | {r['same_top4_moves']}/{r['n']} |")
    md.append("")

    # month-vs-month common sets at cutoff 0 and 1630 for the primary
    mm = []
    for c in CUTOFFS:
        for a, b in [(MONTHS[0], MONTHS[2]), (MONTHS[1], MONTHS[2])]:
            ra = [r["name"] for r in pm[a][c]["ut"]["rows"]][:100]
            cha, chb = pm[a][c]["ch"]["data"], pm[b][c]["ch"]["data"]
            si = sa = sm = n = 0
            for nm in ra:
                if nm in cha and nm in chb:
                    da, db = depth(cha[nm]), depth(chb[nm])
                    n += 1
                    si += da["top_item"] == db["top_item"]
                    sa += da["top_ability"] == db["top_ability"]
                    sm += da["top4_moves"] == db["top4_moves"]
            mm.append({"cutoff": c, "a": a, "b": b, "same_top_item": si, "same_top_ability": sa, "same_top4_moves": sm, "n": n})
    out["primary_month_sets_compare"] = mm
    md.append(f"### {PRIMARY}: common-set stability between months (top 100 of the earlier month present in both)\n")
    md.append("| cutoff | from | to | same most-used item | same most-used ability | same 4 most-used moves |")
    md.append("|---|---|---|---|---|---|")
    for r in mm:
        md.append(f"| {r['cutoff']} | {r['a']} | {r['b']} | {r['same_top_item']}/{r['n']} | {r['same_top_ability']}/{r['n']} | {r['same_top4_moves']}/{r['n']} |")
    md.append("")

    # 3-month blend vs latest month (usage % averaged, weighted by battles)
    blend = []
    for c in CUTOFFS:
        agg = {}
        totb = 0
        for m in MONTHS:
            ut = pm[m][c]["ut"]
            totb += ut["battles"]
            for r in ut["rows"]:
                agg[r["name"]] = agg.get(r["name"], 0.0) + r["usage"] * ut["battles"]
        blend_rank = sorted(agg, key=agg.get, reverse=True)
        latest = [r["name"] for r in pm[LATEST][c]["ut"]["rows"]]
        lr = {n: i + 1 for i, n in enumerate(latest)}
        y = [lr.get(n, len(lr) + 1) for n in blend_rank[:100]]
        blend.append({"cutoff": c, "overlap_top100": len(set(blend_rank[:100]) & set(latest[:100])),
                      "spearman": spearman(list(range(1, 101)), y),
                      "blend_rank100": blend_rank[99], "blend_rank100_usage": agg[blend_rank[99]] / totb})
    out["primary_blend_vs_latest"] = blend
    md.append(f"### {PRIMARY}: 3-month blend (usage averaged, weighted by battles) vs {LATEST} alone\n")
    md.append("| cutoff | top-100 overlap | Spearman rho (blend's top 100) | blend #100 | blend #100 usage % |")
    md.append("|---|---|---|---|---|")
    for r in blend:
        md.append(f"| {r['cutoff']} | {r['overlap_top100']}/100 | {r['spearman']:.3f} | {r['blend_rank100']} | {r['blend_rank100_usage']:.3f}% |")
    md.append("")

    # forms: how Megas and formes are counted, top 100 of latest month at each cutoff
    lp = legal.get(PRIMARY, {})
    legal_ids = {toid(n) for n in lp.get("team_species", [])} | {toid(n) for n in lp.get("mega_formes", [])}
    forms = []
    for c in CUTOFFS:
        rows = pm[LATEST][c]["ut"]["rows"]
        t100 = [r["name"] for r in rows[:100]]
        megas = [n for n in t100 if "-Mega" in n]
        bases = {n.split("-Mega")[0] for n in megas}
        both = sorted(b for b in bases if b in t100)
        other_formes = [n for n in t100 if "-" in n and "-Mega" not in n]
        not_legal = [r["name"] for r in rows if toid(r["name"]) not in legal_ids]
        forms.append({"cutoff": c, "megas_in_top100": len(megas), "base_and_mega_both_in_top100": both,
                      "other_formes_in_top100": other_formes, "listed_not_legal_in_pinned_showdown": not_legal,
                      "species_lines_in_top100": len({n.split('-Mega')[0] for n in t100})})
    out["primary_forms_latest"] = forms

    # items/species that the pinned Showdown bans in this format but that appear in the data
    banned_items = ["adrenalineorb", "assaultvest", "choiceband", "choicespecs", "flameorb", "heatranite", "latiasite",
                    "latiosite", "mirrorherb", "tatsugirinite", "toxicorb", "weaknesspolicy"]
    seen_banned = {}
    for m in MONTHS:
        ch = pm[m]["0"]["ch"]["data"]
        tot = {}
        for e in ch.values():
            for k, v in e["Items"].items():
                if k in banned_items:
                    tot[k] = tot.get(k, 0) + v
        seen_banned[m] = tot
    out["primary_banned_items_seen_cutoff0"] = seen_banned
    md.append(f"### {PRIMARY}, {LATEST}: forms, and names the pinned Showdown does not allow\n")
    md.append("| cutoff | Mega entries in top 100 | species lines in top 100 | base and Mega both in top 100 | other formes in top 100 | listed in stats but not legal in pinned Showdown's format |")
    md.append("|---|---|---|---|---|---|")
    for r in forms:
        md.append(f"| {r['cutoff']} | {r['megas_in_top100']} | {r['species_lines_in_top100']} | {', '.join(r['base_and_mega_both_in_top100']) or '-'} | "
                  f"{', '.join(r['other_formes_in_top100']) or '-'} | {', '.join(r['listed_not_legal_in_pinned_showdown']) or 'none'} |")
    md.append("")
    md.append(f"Weighted holder counts (cutoff 0) of items the pinned Showdown's {PRIMARY} bans (bans added upstream 2026-12-02): " +
              "; ".join(f"{m}: " + (", ".join(f"{k} {v:,.0f}" for k, v in sorted(d.items())) or "none") for m, d in seen_banned.items()) + "\n")

    # legal counts
    md.append("### Legal Pokemon in the pinned Showdown (TeamValidator.checkSpecies on every species in the format's dex)\n")
    md.append("| format | team-legal species/formes | reachable Mega formes | legal total | entries in latest-month stats | legal but absent from stats | in stats but not legal |")
    md.append("|---|---|---|---|---|---|---|")
    legal_vs_stats = {}
    for fid, v in legal.items():
        lids = {toid(n): n for n in v.get("team_species", []) + v.get("mega_formes", [])}
        if fid in tables and LATEST in tables[fid]:
            names = [r["name"] for r in tables[fid][LATEST]["0"]["ut"]["rows"]]
            sids = {toid(n) for n in names}
            absent = sorted(n for i, n in lids.items() if i not in sids)
            notlegal = sorted(n for n in names if toid(n) not in lids)
            legal_vs_stats[fid] = {"absent": absent, "not_legal": notlegal, "listed": len(names)}
            md.append(f"| {fid} | {v['team_species_count']} | {v['mega_formes_count']} | {len(lids)} | {len(names)} | {len(absent)} | {len(notlegal)} |")
        else:
            md.append(f"| {fid} | {v['team_species_count']} | {v['mega_formes_count']} | {len(lids)} | no stats | - | - |")
    out["legal_vs_stats_latest"] = legal_vs_stats
    rc = {toid(n) for n in legal[PRIMARY]["team_species"] + legal[PRIMARY]["mega_formes"]}
    rd = {toid(n): n for n in legal.get("gen9championsvgc2026regmd", {}).get("team_species", []) + legal.get("gen9championsvgc2026regmd", {}).get("mega_formes", [])}
    md_only = sorted(n for i, n in rd.items() if i not in rc)
    rdids = set(rd)
    mc_only = sorted(n for n in legal[PRIMARY]["team_species"] + legal[PRIMARY]["mega_formes"] if toid(n) not in rdids)
    out["regmd_vs_regmc"] = {"in_md_not_mc": md_only, "in_mc_not_md": mc_only}
    md.append("")
    for fid, x in legal_vs_stats.items():
        md.append(f"- {fid}: legal but absent from {LATEST} stats ({len(x['absent'])}): {', '.join(x['absent']) or 'none'}; in stats but not legal: {', '.join(x['not_legal']) or 'none'}")
    md.append(f"- Legal in Reg M-D but not Reg M-C ({len(md_only)}): {', '.join(md_only)}")
    md.append(f"- Legal in Reg M-C but not Reg M-D ({len(mc_only)}): {', '.join(mc_only) or 'none'}")
    md.append("")

    # ranked list for B4: latest month, every cutoff, ranks 1-150, and the biggest usage gaps around 100
    md.append(f"### {PRIMARY}, {LATEST}: ranked list (usage % at that cutoff; raw appearances in brackets at cutoff 0)\n")
    md.append("| rank | cutoff 0 | cutoff 1500 | cutoff 1630 | cutoff 1760 |")
    md.append("|---|---|---|---|---|")
    rl = {c: pm[LATEST][c]["ut"]["rows"] for c in CUTOFFS}
    for i in range(150):
        cells = []
        for c in CUTOFFS:
            r = rl[c][i]
            cells.append(f"{r['name']} {r['usage']:.3f}%" + (f" ({r['raw']:,})" if c == "0" else ""))
        md.append(f"| {i+1} | " + " | ".join(cells) + " |")
    md.append("")
    gaps = {}
    for c in CUTOFFS:
        rows = rl[c]
        g = [(rows[i]["usage"] / rows[i + 1]["usage"], i + 1) for i in range(69, 130)]
        g.sort(reverse=True)
        gaps[c] = [{"after_rank": k, "ratio": round(r, 3), "usage_at": rows[k - 1]["usage"], "usage_next": rows[k]["usage"]} for r, k in g[:5]]
    out["primary_latest_ranked"] = {c: [[r["rank"], r["name"], r["usage"], r["raw"]] for r in rl[c][:150]] for c in CUTOFFS}
    out["primary_latest_gaps_70_130"] = gaps
    md.append(f"Largest usage ratios between consecutive ranks 70-131 ({LATEST}; 'after N' = drop from rank N to N+1):\n")
    for c in CUTOFFS:
        md.append(f"- cutoff {c}: " + "; ".join(f"after {x['after_rank']} x{x['ratio']} ({x['usage_at']:.3f}% -> {x['usage_next']:.3f}%)" for x in gaps[c]))
    md.append("")
    md.append(f"Total weighted teams per cutoff ({PRIMARY}, {LATEST}; sum of chaos ability weights / 6, vs 2 x battles = {2*pm[LATEST]['0']['ut']['battles']:,}): " +
              "; ".join(f"{c}: {tab[PRIMARY][LATEST][c]['chaos_total_weight_teams']:,.0f} (table avg weight/team {tab[PRIMARY][LATEST][c]['avg_weight']})" for c in CUTOFFS) + "\n")

    # ---------------- A3 sufficiency test ----------------
    sd = sd_formats.get(PRIMARY, {})
    cond1 = bool(sd) and sd["gameType"] == "doubles" and "bo3" not in PRIMARY and not any("Best of" in r for r in sd["ruleset"])
    b_latest = battles[PRIMARY][LATEST]
    s = dep_summary[PRIMARY][LATEST]
    cond3_detail = {c: {"pokemon_checked": s[c]["n"], "with_empty_category": s[c]["pokemon_with_any_empty_category"]} for c in CUTOFFS}
    cond3 = all(not v["with_empty_category"] and v["pokemon_checked"] >= 100 for v in cond3_detail.values())
    r100 = {c: tab[PRIMARY][LATEST][c]["ranks"][100] for c in CUTOFFS}
    cond4 = all(v["raw"] >= A3_RANK100_APPEARANCES for v in r100.values())
    a3 = {
        "format": PRIMARY, "month": LATEST,
        "c1_single_game_doubles_in_pinned_showdown": {"value": f"{PRIMARY}: gameType={sd.get('gameType')}, pickedTeamSize={sd.get('pickedTeamSize')}, ruleset={sd.get('ruleset')}", "pass": cond1},
        "c2_battles_latest_month": {"value": b_latest, "threshold": A3_BATTLES, "pass": b_latest >= A3_BATTLES},
        "c3_per_pokemon_detail": {"value": cond3_detail, "pass": cond3},
        "c4_rank100_team_appearances": {"value": {c: {"name": v["name"], "raw": v["raw"], "eff_weighted": v["eff"]} for c, v in r100.items()},
                                        "threshold": A3_RANK100_APPEARANCES, "pass": cond4},
    }
    a3["result"] = "GO" if all(a3[k]["pass"] for k in a3 if k.startswith("c")) else "STOP"
    out["A3"] = a3

    (RES / "0.2-tables.json").write_text(json.dumps(out, indent=1, default=str))
    (RES / "0.2-tables.md").write_text("\n".join(md) + "\n")
    print(json.dumps({k: out["checks"][k].get("pass", "reported") for k in out["checks"]}, indent=1))
    print("flagged rank corr:", out["checks"]["month_rank_corr_top100"]["flagged"])
    print(json.dumps(a3, indent=1, default=str))


if __name__ == "__main__":
    main()
