"""What the owner reads (docs/team-builder-plan.md 6). Only the variety numbers so far; the report is phase 8.

    variety(teams, universe) -> {"distinct": {level: n}, "pokemon": n, "counts": {species: teams holding it, most
        first}, "mean_shared": mean number of Pokemon two teams share, "teams_outside_judge_pool": n}
"""
from __future__ import annotations

from collections import Counter

from vespasian.teambuilder.team import LEVELS, merge_key


def variety(teams: list[dict], universe) -> dict:
    n = len(teams)
    counts = Counter(m["species"] for t in teams for m in t["mons"])
    pairs = n * (n - 1) / 2
    return {"distinct": {lv: len({merge_key(t, lv) for t in teams}) for lv in LEVELS},
            "pokemon": len(counts),
            "counts": dict(sorted(counts.items(), key=lambda x: (-x[1], x[0]))),
            # a species held by c teams is shared by c(c-1)/2 pairs of teams
            "mean_shared": sum(c * (c - 1) / 2 for c in counts.values()) / pairs if pairs else 0.0,
            "teams_outside_judge_pool": sum(universe.outside(t) > 0 for t in teams)}
