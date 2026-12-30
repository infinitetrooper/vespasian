"""Ratings on the Elo scale against members whose strengths are fixed.

    rate(score, members, games)     the rating at which a model is expected to win `score` of its games, the same number against each member.
                                    One game's half point is taken off a perfect record, so it stays finite
    rated(pairs, members, each)     pairs [team pair, member]: its share of the points of that pair's `each` games
                                    -> (rating, influence of each team pair, as measure.ratio's)
    strengths(cells, anchor, at)    {name: rating} from a round robin {(a, b): (a's points, games)}, with `anchor` at `at`
"""
from __future__ import annotations

import numpy as np

from vespasian.league import rating as league

_K = np.log(10) / league.ELO_SCALE


def expected(rating: float, members) -> np.ndarray:
    return 1 / (1 + np.exp(_K * (np.asarray(members, np.float64) - rating)))


def rate(score: float, members, games: int) -> float:
    score = min(max(score, .5 / games), 1 - .5 / games)
    low, high = min(members) - 4000, max(members) + 4000
    for _ in range(60):
        mid = (low + high) / 2
        low, high = (mid, high) if expected(mid, members).mean() < score else (low, mid)
    return (low + high) / 2


def rated(pairs: np.ndarray, members, each: int) -> tuple[float, np.ndarray]:
    of = pairs.mean(1)
    r = rate(float(of.mean()), members, pairs.size * each)
    e = expected(r, members)
    return r, (of - of.mean()) / len(of) / (_K * (e * (1 - e)).mean())


def strengths(cells: dict, anchor: str, at: float) -> dict:
    names = sorted({n for ab in cells for n in ab})
    rows = [{"a": names.index(a), "b": names.index(b), "score": round(2 * s) / 2, "games": n, "kind": "reference"} for (a, b), (s, n) in cells.items()]
    got = league.fit(rows, anchor=names.index(anchor))
    return {n: got[i] + at for i, n in enumerate(names)}
