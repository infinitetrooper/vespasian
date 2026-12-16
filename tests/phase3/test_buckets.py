"""Check 3.10a (written before the code): spread buckets [C11].

vespasian/calc/buckets.py:
    make_buckets(spreads: dict[str, float]) -> list[dict]   one Pokémon's listed spreads (spread text ->
        blended usage weight, zero weights included) grouped into buckets, each
        {"members": [spread, ...], "weight": float, "rep": spread}
        - at most 20 buckets, and at least min(10, number of distinct spreads)
        - every listed spread in exactly one bucket
        - weight = the summed blended usage of its members, divided by the row's total (so the buckets sum to 1)
        - rep = the member with the highest weight; equal weights: the spread text that sorts first
        - deterministic (same input, same output)
    build_table(stats_table) -> dict    {"stats_table_sha256", "rows": {row name: [bucket, ...]}} for every pool
                                        row and every Mega row of data/stats-table.json.gz
    check_table(table, stats_table) -> list[str]   problems (empty when every 3.10a condition holds)
    TABLE_PATH = data/bucket-table.json.gz (the named cleanup exception, beside the stats table)
"""
from __future__ import annotations

import gzip
import hashlib
import json
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATS = ROOT / "data" / "stats-table.json.gz"


def synthetic(n, seed=0):
    rng = random.Random(seed)
    natures = ["Adamant", "Jolly", "Modest", "Timid", "Bold", "Calm", "Impish", "Careful", "Sassy", "Brave"]
    out = {}
    while len(out) < n:
        sp = [rng.randint(0, 32) for _ in range(6)]
        if sum(sp) > 66:
            continue
        out[f"{rng.choice(natures)}:{'/'.join(map(str, sp))}"] = rng.random() ** 3
    tot = sum(out.values())
    return {k: v / tot for k, v in out.items()}


def check_basic(spreads, buckets):
    members = [m for b in buckets for m in b["members"]]
    assert sorted(members) == sorted(spreads), "every listed spread in exactly one bucket"
    assert 1 <= len(buckets) <= 20
    assert len(buckets) >= min(10, len(spreads))
    total = sum(spreads.values())
    for b in buckets:
        assert abs(b["weight"] - sum(spreads[m] for m in b["members"]) / total) <= 1e-12
        best = max(b["members"], key=lambda m: (spreads[m], [-ord(c) for c in m]))
        top = max(spreads[m] for m in b["members"])
        assert spreads[b["rep"]] == top
        assert b["rep"] == min(m for m in b["members"] if spreads[m] == top)
        assert best in b["members"]
    assert abs(sum(b["weight"] for b in buckets) - 1.0) <= 1e-6


def test_few_spreads_each_get_a_bucket():
    from vespasian.calc.buckets import make_buckets

    s = synthetic(5)
    b = make_buckets(s)
    check_basic(s, b)
    assert len(b) == 5


def test_many_spreads_give_10_to_20_buckets_deterministically():
    from vespasian.calc.buckets import make_buckets

    for n, seed in ((12, 1), (300, 2), (4000, 3)):
        s = synthetic(n, seed)
        b = make_buckets(s)
        check_basic(s, b)
        assert 10 <= len(b) <= 20
        assert make_buckets(dict(reversed(list(s.items())))) == b, "order of the input does not matter"


def test_zero_weight_spreads_are_still_placed():
    from vespasian.calc.buckets import make_buckets

    s = synthetic(30, 4)
    s.update({"Hardy:0/0/0/0/0/0": 0.0, "Docile:1/1/1/1/1/1": 0.0})
    tot = sum(s.values())
    s = {k: v / tot for k, v in s.items()}
    check_basic(s, make_buckets(s))


def test_committed_bucket_table_matches_the_stats_table():
    from vespasian.calc.buckets import TABLE_PATH, check_table

    stats = json.loads(gzip.decompress(STATS.read_bytes()))
    table = json.loads(gzip.decompress(Path(TABLE_PATH).read_bytes()))
    assert table["stats_table_sha256"] == hashlib.sha256(STATS.read_bytes()).hexdigest()
    assert len(table["rows"]) == 151
    assert check_table(table, stats) == []
