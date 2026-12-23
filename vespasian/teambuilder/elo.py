"""One Bradley-Terry fit on the Elo scale, and Spearman's rank agreement (docs/team-builder-plan.md 4.5). No scipy.

    bt_fit(n, i, j, score, weight, prior=0.1, tol=1e-9, max_sweeps=100_000) -> Elo per team, mean 1500
        Row k: team i[k] scored score[k] (0..1) per game against team j[k] over weight[k] games. Minorise-maximise
        (Hunter 2004), as vespasian/league/rating.py, for fractional scores. Each team also has a draw of weight
        `prior` against one virtual player of strength 1, so a team that won everything stays finite. Same input,
        same bits.
    spearman(a, b) -> rank correlation; ties share their mean rank
"""
from __future__ import annotations

import numpy as np

SCALE = 400.0
MEAN = 1500.0


def bt_fit(n: int, i, j, score, weight, *, prior: float = 0.1, tol: float = 1e-9, max_sweeps: int = 100_000) -> np.ndarray:
    i, j = np.asarray(i, dtype=np.int64), np.asarray(j, dtype=np.int64)
    score, weight = np.asarray(score, dtype=np.float64), np.asarray(weight, dtype=np.float64)
    won = np.bincount(i, score * weight, n) + np.bincount(j, (1 - score) * weight, n) + prior / 2
    g = np.ones(n)
    for _ in range(max_sweeps):
        d = weight / (g[i] + g[j])
        new = won / (np.bincount(i, d, n) + np.bincount(j, d, n) + prior / (g + 1))
        # only the virtual player holds the overall level, and it pulls weakly: one Newton step on the level alone
        s = new / (new + 1)
        new *= np.exp((0.5 - s).sum() / (s * (1 - s)).sum())
        step = np.abs(np.log(new / g)).max()
        g = new
        if step < tol:
            elo = SCALE * np.log10(g)
            return elo - elo.mean() + MEAN
    raise RuntimeError(f"the Elo fit did not converge in {max_sweeps} sweeps")


def _ranks(x) -> np.ndarray:
    _, inverse, counts = np.unique(np.asarray(x), return_inverse=True, return_counts=True)
    return (np.cumsum(counts) - (counts - 1) / 2)[inverse]


def spearman(a, b) -> float:
    return float(np.corrcoef(_ranks(a), _ranks(b))[0, 1])
