"""How far the pack's odds are from what people use on Showdown. A report only: nothing here reaches V2.

    make(buckets, sets, stats) -> Markdown       stats: data/stats-table.json.gz, the only place usage is read
    overlap(a, b, k) -> (n, share)               two rankings {option: weight}: options in the `k` heaviest of both, and
                                                 the part of the weight they share (the sum of the smaller of the two)
"""
from __future__ import annotations

import statistics
from collections import Counter

from vespasian.calc import buckets as bk

TOP = 10


def overlap(a: dict, b: dict, k: int) -> tuple[int, float]:
    def heaviest(x):
        return dict(sorted(x.items(), key=lambda t: (-t[1], t[0]))[:k])
    a, b = heaviest(a), heaviest(b)
    both = a.keys() & b.keys()
    return len(both), round(sum(min(a[x], b[x]) for x in both), 12)


def shape(text: str) -> str:
    """The two stats a spread puts most into, the nature counted: spreads that differ in a few points are one shape."""
    p = bk.point(text)
    return "+".join(bk.STATS[i] for i in sorted(sorted(range(6), key=lambda i: (-p[i], i))[:2]))


def shapes(spreads: dict[str, float]) -> Counter:
    out: Counter = Counter()
    for text, w in spreads.items():
        out[shape(text)] += w
    return out


def share(rows) -> dict[str, float]:
    total = sum(x for _, x in rows)
    return {k: x / total for k, x in rows}


def make(buckets: dict, sets: dict, stats: dict) -> str:
    ids = {name: "".join(c for c in name.lower() if c.isascii() and c.isalnum()) for name in buckets["pool"]}
    shared = [n for n in stats["pool"] if n in buckets["rows"]]
    lines, seen = [], []
    for name in shared:
        usage = stats["entries"][name]
        reps = {b["rep"]: b["weight"] for b in buckets["rows"][name]}
        items = share(sets["species"][ids[name]]["items"])
        s, by_shape, i = (overlap(reps, usage["spreads"], TOP), overlap(shapes(reps), shapes(usage["spreads"]), TOP),
                          overlap(items, usage["items"], TOP))
        seen.append((s[1], by_shape[1], i[1]))
        top = max(usage["items"].items(), key=lambda x: (x[1], x[0]))[0]
        lines.append(f"| {name} | {s[0]} | {s[1]:.3f} | {by_shape[1]:.3f} | {i[0]} | {i[1]:.3f} | {next(iter(items))} | {top} |")
    middle = [f"{statistics.median(x):.3f}" for x in zip(*seen, strict=True)] if seen else ["none"] * 3
    return "\n".join([
        "# The pack's odds beside Showdown usage", "",
        f"Pack `{sets['pack_sha256'][:12]}`; usage of {', '.join(stats['months'])}. {len(shared)} Pokemon are in both, "
        f"{len(buckets['pool']) - len(shared)} only in the pack. V2 does not read the usage; this report only shows the distance.", "",
        f"Counts: how many of the {TOP} heaviest are the same. Shared: the part of the weight the {TOP} heaviest have in common "
        "(0 none, 1 the same). For spreads the pack side is each bucket's most common spread with the bucket's weight. Shape: the "
        "two stats a spread puts most into, the nature counted.", "",
        f"Median shared weight: spreads {middle[0]}, spread shapes {middle[1]}, items {middle[2]}.", "",
        "| Pokemon | Same spreads | Shared | Shared by shape | Same items | Shared | Top item in the pack | Top item in usage |",
        "|---|---|---|---|---|---|---|---|", *lines, ""])
