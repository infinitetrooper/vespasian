"""Tournaments shaped like the 2026 World Championships, drawn from a matrix of win chances (docs/team-builder-plan.md
5.3 to 5.6). No game is played here.

    simulate(matrix, n=10_000, field_size=512, seed=1, copies=None) -> summary
        matrix[a][b]: a's chance to win one game against b. Each tournament: 8 Swiss rounds, everyone plays all of them;
        those with at most 2 losses play 3 more with their record kept; those with at most 2 losses after 11 play a
        single-elimination top cut. Every set is best of three. copies: how many entries each team has (default: equal
        copies of every team up to field_size, the rest by a fresh draw each time).
        summary: {"n", "field_size", "seed", "mean_cut", "no_qualifier", "rematches", "teams": [one
        dict a team: "entries" over all tournaments; "day2", "cut" and "win", rates per entry; the same with _x, as a
        multiple of the average entry's rate; "day1_wins", mean sets won on day 1}]}   (no time in it: same seed, same
        summary)
    make_field, pair, bracket, knockout, set_chances     one step each
    worst_matchups(matrix, won=None, played=None) -> per team {"opponent", "p", "under_35"} and, with real games,
        "games" and "interval" (95% Wilson, of the raw score)
"""
from __future__ import annotations

import numpy as np

from vespasian.eval.stats import wilson
from vespasian.teambuilder.universe import rng_for

DAY1_ROUNDS, DAY2_ROUNDS = 8, 3
MAX_LOSSES = 2
BAD_MATCHUP = 0.35


def set_chances(matrix: np.ndarray) -> np.ndarray:
    """First to two wins, each game on its own."""
    return matrix ** 2 * (3 - 2 * matrix)


def make_field(teams: int, field_size: int, copies, rng) -> list[int]:
    if copies is not None:
        return [t for t, c in enumerate(copies) for _ in range(c)]
    return [t for t in range(teams) for _ in range(field_size // teams)] + rng.sample(range(teams), field_size % teams)


def pair(order: list[int], met: dict[int, set], had_bye: set) -> tuple[list[tuple[int, int]], int | None, int]:
    """One Swiss round of `order` (best first) -> (pairs, the entry with the bye, rematches). Updates met and had_bye."""
    left = list(order)
    bye = None
    if len(left) % 2:
        bye = next((e for e in reversed(left) if e not in had_bye), left[-1])
        left.remove(bye)
        had_bye.add(bye)
    pairs, rematches = [], 0
    while left:
        a = left.pop(0)
        k = next((k for k, b in enumerate(left) if b not in met[a]), None)
        if k is None:
            k = 0
            rematches += 1
        b = left.pop(k)
        met[a].add(b)
        met[b].add(a)
        pairs.append((a, b))
    return pairs, bye, rematches


def bracket(n: int) -> list[tuple[int, int | None]]:
    """The first round of a top cut of n seeds, in bracket order; None is a bye."""
    order = [1]
    while len(order) < n or len(order) < 2:
        order = [x for s in order for x in (s, 2 * len(order) + 1 - s)]
    return [(a, b if b <= n else None) for a, b in zip(order[0::2], order[1::2])]


def knockout(seeds: list[int], s: np.ndarray, team: list[int], rng) -> int:
    """The winner of a single-elimination cut among entries, best seed first."""
    def winner(a, b):
        return a if b is None or rng.random() < s[team[a]][team[b]] else b
    alive = [winner(seeds[a - 1], None if b is None else seeds[b - 1]) for a, b in bracket(len(seeds))]
    while len(alive) > 1:
        alive = [winner(a, b) for a, b in zip(alive[0::2], alive[1::2])]
    return alive[0]


def play_one(team: list[int], s, rng) -> dict:
    """One tournament of entries 0..len(team)-1; s is the set chances as nested lists."""
    size = len(team)
    wins, losses = [0] * size, [0] * size
    met: dict[int, set] = {e: set() for e in range(size)}
    had_bye: set = set()
    byes = []                       # (round, entry)
    rematches = 0
    alive = list(range(size))
    day1 = day2 = None
    for r in range(DAY1_ROUNDS + DAY2_ROUNDS):
        if r == DAY1_ROUNDS:
            day1 = list(wins)
            alive = [e for e in alive if losses[e] <= MAX_LOSSES]
            day2 = list(alive)
        rng.shuffle(alive)
        alive.sort(key=lambda e: -wins[e])          # stable: the shuffle stays inside each score group
        pairs, bye, again = pair(alive, met, had_bye)
        rematches += again
        if bye is not None:
            wins[bye] += 1
            byes.append((r, bye))
        for a, b in pairs:
            if rng.random() >= s[team[a]][team[b]]:
                a, b = b, a
            wins[a] += 1
            losses[b] += 1

    def seed_key(e):
        rates = [wins[o] / (wins[o] + losses[o]) for o in met[e]]
        return losses[e], -sum(rates) / len(rates) if rates else 0.0, rng.random()
    cut = sorted((e for e in day2 if losses[e] <= MAX_LOSSES), key=seed_key)
    champion = knockout(cut, s, team, rng) if cut else min(day2 or range(size), key=seed_key)
    return {"day1": day1, "day2": day2, "cut": cut, "champion": champion, "rematches": rematches, "byes": byes}


def simulate(matrix: np.ndarray, *, n: int = 10_000, field_size: int = 512, seed: int = 1, copies=None) -> dict:
    s = set_chances(np.asarray(matrix, dtype=float)).tolist()
    teams = len(s)
    entries, day1, day2, cut, win = (np.zeros(teams) for _ in range(5))
    none = rematches = 0
    for k in range(n):
        rng = rng_for(seed, "tournament", k)
        team = make_field(teams, field_size, copies, rng)
        r = play_one(team, s, rng)
        ids = np.array(team)
        entries += np.bincount(ids, minlength=teams)
        day1 += np.bincount(ids, r["day1"], minlength=teams)
        day2 += np.bincount(ids[r["day2"]], minlength=teams)
        cut += np.bincount(ids[r["cut"]], minlength=teams) if r["cut"] else 0
        win[team[r["champion"]]] += 1
        none += not r["cut"]
        rematches += r["rematches"]
    out = []
    for t in range(teams):
        per = {name: float(x[t] / entries[t]) if entries[t] else 0.0 for name, x in
               (("day2", day2), ("cut", cut), ("win", win), ("day1_wins", day1))}
        fair = {f"{name}_x": round(per[name] / (x.sum() / entries.sum()), 4) if x.sum() else 0.0
                for name, x in (("day2", day2), ("cut", cut), ("win", win))}
        out.append({"entries": int(entries[t]), **{k: round(v, 8) for k, v in per.items()}, **fair})
    return {"n": n, "field_size": int(entries.sum() / n), "seed": seed, "mean_cut": round(float(cut.sum()) / n, 3),
            "no_qualifier": none, "rematches": rematches, "teams": out}


def worst_matchups(matrix: np.ndarray, won=None, played=None) -> list[dict]:
    out = []
    for a, row in enumerate(np.asarray(matrix)):
        b = min((k for k in range(len(row)) if k != a), key=lambda k: (row[k], k))
        x = {"opponent": b, "p": round(float(row[b]), 6)}
        if played is not None:
            x["games"] = int(played[a][b])
            x["interval"] = [round(v, 4) for v in wilson(float(won[a][b]), int(played[a][b]))] if played[a][b] else None
        x["under_35"] = int(sum(row[k] < BAD_MATCHUP for k in range(len(row)) if k != a))
        out.append(x)
    return out
