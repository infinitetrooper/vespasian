"""Spread buckets [C11] and the bucket table (check 3.10a; decisions.md, "Made during build", rows "Phase 3 bucket
table file" and "Phase 3 bucket statements and ruling out").

Each Pokémon's listed spreads (Phase 1's compact stats table, data/stats-table.json.gz: spread text
"Nature:hp/atk/def/spa/spd/spe" in Champions Stat Points -> blended usage weight) are grouped into about 10-20
buckets. The facts' usage-weighted probabilities are computed per bucket on its representative (its most-used
member), and in-game narrowing rules a bucket out only when every member is contradicted (U11, the calculator
side: calc/core/src/hidden.rs).

    make_buckets(spreads: dict[str, float]) -> list[dict]
        one row's listed spreads (zero weights included) grouped into buckets, each
        {"members": [spread, ...] (sorted), "weight": float, "rep": spread}
        - min(n, TARGET) buckets (TARGET = 16): at most 20, and at least 10 unless fewer than 10 are listed
        - every listed spread in exactly one bucket
        - weight = the summed blended usage of the members / the row's total, so the buckets sum to 1
        - rep = the member with the highest weight; equal weights: the spread text that sorts first
        - deterministic: the input's order does not matter
    build_table(stats_table) -> {"stats_table_sha256": None, "method", "pool", "megas", "rows": {row: [bucket, ...]}}
        every pool row and every Mega row of the stats table (151 rows); write_table fills the sha256
    check_table(table, stats_table, stats_sha256=None) -> list[str]
        problems; empty when every 3.10a condition holds (and the recorded sha256 matches, when given)
    write_table(table, path=TABLE_PATH, stats_path=STATS_PATH) -> Path   gzip JSON, sorted keys, mtime 0
    load_table(path=TABLE_PATH) -> dict
    TABLE_PATH = data/bucket-table.json.gz (the named cleanup exception, beside the stats table)

How the buckets are made (the workflow's method, decisions.md "Phase 3 buckets: how spreads are grouped (U11)"):
each spread is a point in "Stat Point" space: its six Stat Points, with a nature's raised stat counted
NATURE_SP Stat Points higher and its lowered stat NATURE_SP lower (about what 10% of a typical level-50
Champions stat is worth). Seeds are chosen by weighted farthest-first: the most-used spread, then repeatedly
the spread with the largest weight x distance (L1) to its nearest seed (ties: the larger distance, then the
spread text that sorts first). Every spread joins its nearest seed (ties: the seed chosen first); a seed is
always in its own bucket. So heavy, distinct spreads lead their own bucket and similar spreads share one.

CLI: python -m vespasian.calc.buckets [--check]   writes data/bucket-table.json.gz (or only checks it)
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import re
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
STATS_PATH = ROOT / "data" / "stats-table.json.gz"
TABLE_PATH = ROOT / "data" / "bucket-table.json.gz"

TARGET = 16
MIN_BUCKETS = 10
MAX_BUCKETS = 20
NATURE_SP = 13
WEIGHT_TOL = 1e-9
SUM_TOL = 1e-6

STATS = ("hp", "atk", "def", "spa", "spd", "spe")
# Showdown's natures (sim/dex-data.ts natures: plus / minus; the five neutral natures have neither)
NATURES = {
    "Adamant": ("atk", "spa"), "Bashful": (None, None), "Bold": ("def", "atk"), "Brave": ("atk", "spe"),
    "Calm": ("spd", "atk"), "Careful": ("spd", "spa"), "Docile": (None, None), "Gentle": ("spd", "def"),
    "Hardy": (None, None), "Hasty": ("spe", "def"), "Impish": ("def", "spa"), "Jolly": ("spe", "spa"),
    "Lax": ("def", "spd"), "Lonely": ("atk", "def"), "Mild": ("spa", "def"), "Modest": ("spa", "atk"),
    "Naive": ("spe", "spd"), "Naughty": ("atk", "spd"), "Quiet": ("spa", "spe"), "Quirky": (None, None),
    "Rash": ("spa", "spd"), "Relaxed": ("def", "spe"), "Sassy": ("spd", "spe"), "Serious": (None, None),
    "Timid": ("spe", "atk"),
}
_SPREAD = re.compile(r"^([A-Za-z]+):(\d+)/(\d+)/(\d+)/(\d+)/(\d+)/(\d+)$")

METHOD = {
    "target_buckets": TARGET, "nature_stat_points": NATURE_SP, "distance": "L1",
    "seeds": "weighted farthest-first (weight x distance to the nearest seed; ties: distance, then text)",
    "assignment": "nearest seed (ties: the seed chosen first); a seed is in its own bucket",
    "weight": "summed blended usage of the members / the row's total",
    "rep": "the most-used member (ties: the spread text that sorts first)",
}


def parse(text: str) -> tuple[str, list[int]]:
    m = _SPREAD.match(text)
    if not m or m[1] not in NATURES:
        raise ValueError(f"not a spread: {text!r}")
    return m[1], [int(x) for x in m.groups()[1:]]


def point(text: str) -> list[int]:
    nature, sp = parse(text)
    plus, minus = NATURES[nature]
    out = list(sp)
    if plus is not None and plus != minus:
        out[STATS.index(plus)] += NATURE_SP
        out[STATS.index(minus)] -= NATURE_SP
    return out


def make_buckets(spreads: dict[str, float]) -> list[dict]:
    if not spreads:
        raise ValueError("make_buckets: no spreads")
    texts = sorted(spreads)
    w = np.array([float(spreads[t]) for t in texts], dtype=np.float64)
    if (w < 0).any() or not np.isfinite(w).all():
        raise ValueError("make_buckets: weights must be finite and >= 0")
    total = math.fsum(float(spreads[t]) for t in texts)
    if total <= 0:
        raise ValueError("make_buckets: the weights sum to 0")
    pts = np.array([point(t) for t in texts], dtype=np.int64)
    n = len(texts)
    k = min(n, TARGET)
    # first seed: the most-used spread (ties: the text that sorts first; texts are sorted, so the first index)
    first = int(np.flatnonzero(w == w.max())[0])
    seeds = [first]
    chosen = np.zeros(n, dtype=bool)
    chosen[first] = True
    dist = np.abs(pts - pts[first]).sum(axis=1).astype(np.float64)
    while len(seeds) < k:
        score = w * dist
        cand = np.flatnonzero(~chosen)
        best_score = score[cand].max()
        cand = cand[score[cand] == best_score]
        best_d = dist[cand].max()
        cand = cand[dist[cand] == best_d]
        s = int(cand[0])  # texts are sorted: the first is the one that sorts first
        seeds.append(s)
        chosen[s] = True
        dist = np.minimum(dist, np.abs(pts - pts[s]).sum(axis=1).astype(np.float64))
    seed_pts = pts[seeds]  # (k, 6)
    d = np.abs(pts[:, None, :] - seed_pts[None, :, :]).sum(axis=2)  # (n, k)
    owner = d.argmin(axis=1)  # ties: the first seed (argmin returns the first minimum)
    for j, s in enumerate(seeds):
        owner[s] = j
    buckets = []
    for j in range(k):
        idx = np.flatnonzero(owner == j)
        members = [texts[i] for i in idx]  # sorted (texts are)
        mw = [float(spreads[m]) for m in members]
        top = max(mw)
        rep = min(m for m, x in zip(members, mw) if x == top)
        buckets.append({"members": members, "weight": math.fsum(mw) / total, "rep": rep})
    return buckets


def rows_of(stats_table: dict) -> list[str]:
    """Every pool row and every Mega row (3.10a), sorted."""
    names = set(stats_table["pool"]) | set(stats_table["megas"])
    missing = sorted(x for x in names if x not in stats_table["entries"])
    if missing:
        raise ValueError(f"rows without an entry in the stats table: {missing}")
    return sorted(names)


def build_table(stats_table: dict) -> dict:
    rows = {}
    for name in rows_of(stats_table):
        rows[name] = make_buckets(stats_table["entries"][name]["spreads"])
    # the pool and the Mega rows, so the fact path finds a sheet entry's row without the stats table
    return {"stats_table_sha256": None, "method": METHOD, "pool": sorted(stats_table["pool"]),
            "megas": dict(sorted(stats_table["megas"].items())), "rows": rows}


def check_table(table: dict, stats_table: dict, stats_sha256: str | None = None) -> list[str]:
    problems = []
    if stats_sha256 is not None and table.get("stats_table_sha256") != stats_sha256:
        problems.append(f"stats_table_sha256 {table.get('stats_table_sha256')} is not the stats table's {stats_sha256}")
    want = rows_of(stats_table)
    if table.get("pool") != sorted(stats_table["pool"]) or table.get("megas") != stats_table["megas"]:
        problems.append("the table's pool or Mega list is not the stats table's")
    have = sorted(table.get("rows", {}))
    if have != want:
        problems.append(f"rows differ: missing {sorted(set(want) - set(have))}, extra {sorted(set(have) - set(want))}")
    for name in want:
        if name not in table.get("rows", {}):
            continue
        spreads = stats_table["entries"][name]["spreads"]
        buckets = table["rows"][name]
        n = len(spreads)
        if not (1 <= len(buckets) <= MAX_BUCKETS):
            problems.append(f"{name}: {len(buckets)} buckets (at most {MAX_BUCKETS})")
        if len(buckets) < min(MIN_BUCKETS, n):
            problems.append(f"{name}: {len(buckets)} buckets for {n} listed spreads (at least {min(MIN_BUCKETS, n)})")
        seen = {}
        for b in buckets:
            for m in b["members"]:
                seen[m] = seen.get(m, 0) + 1
        twice = sorted(m for m, c in seen.items() if c > 1)
        if twice:
            problems.append(f"{name}: spreads in more than one bucket: {twice[:5]}")
        absent = sorted(set(spreads) - set(seen))
        if absent:
            problems.append(f"{name}: listed spreads in no bucket: {absent[:5]}")
        extra = sorted(set(seen) - set(spreads))
        if extra:
            problems.append(f"{name}: bucket members not listed: {extra[:5]}")
        total = math.fsum(spreads.values())
        for i, b in enumerate(buckets):
            if not b["members"]:
                problems.append(f"{name}: bucket {i} is empty")
                continue
            if any(m not in spreads for m in b["members"]):
                continue
            want_w = math.fsum(spreads[m] for m in b["members"]) / total
            if abs(b["weight"] - want_w) > WEIGHT_TOL:
                problems.append(f"{name}: bucket {i} weight {b['weight']} is not its members' {want_w}")
            top = max(spreads[m] for m in b["members"])
            rep = min(m for m in b["members"] if spreads[m] == top)
            if b["rep"] != rep:
                problems.append(f"{name}: bucket {i} rep {b['rep']} is not the most-used member {rep}")
        s = math.fsum(b["weight"] for b in buckets)
        if abs(s - 1.0) > SUM_TOL:
            problems.append(f"{name}: bucket weights sum to {s}")
    return problems


def sha256_file(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_table(table: dict, path=TABLE_PATH, stats_path=STATS_PATH) -> Path:
    path = Path(path)
    table = dict(table, stats_table_sha256=sha256_file(stats_path))
    data = json.dumps(table, sort_keys=True, separators=(",", ":")).encode()
    with path.open("wb") as f:
        with gzip.GzipFile(filename="", mode="wb", fileobj=f, mtime=0, compresslevel=9) as gz:
            gz.write(data)
    return path


def load_table(path=TABLE_PATH) -> dict:
    return json.loads(gzip.decompress(Path(path).read_bytes()))


def load_stats(path=STATS_PATH) -> dict:
    return json.loads(gzip.decompress(Path(path).read_bytes()))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m vespasian.calc.buckets")
    ap.add_argument("--check", action="store_true", help="only check the committed table")
    args = ap.parse_args(argv)
    stats = load_stats()
    sha = sha256_file(STATS_PATH)
    if not args.check:
        write_table(build_table(stats))
    table = load_table()
    problems = check_table(table, stats, sha)
    rebuilt = build_table(stats)
    if rebuilt["rows"] != table["rows"]:
        problems.append("the committed table is not what build_table gives from the stats table")
    counts = sorted(len(b) for b in table["rows"].values())
    print(json.dumps({"rows": len(table["rows"]), "buckets_min": counts[0], "buckets_max": counts[-1],
                      "problems": problems[:20], "passed": not problems}))
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
