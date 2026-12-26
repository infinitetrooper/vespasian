"""One Bradley-Terry fit on the Elo scale, and Spearman's rank agreement (docs/team-builder-plan.md 4.5). No scipy.

    bt_fit(n, i, j, score, weight, prior=0.01, tol=1e-9, max_steps=200) -> Elo per team, mean 1500
        Row k: team i[k] scored score[k] (0..1) per game against team j[k] over weight[k] games. The most likely
        strengths, found by Newton's method with step halving. Each team also has a draw of weight `prior` against one
        virtual player of strength 1, so a team that won everything stays finite. Same input, same bits.
    spearman(a, b) -> rank correlation; ties share their mean rank
"""
from __future__ import annotations

import numpy as np

SCALE = 400.0
MEAN = 1500.0


def bt_fit(n: int, i, j, score, weight, *, prior: float = 0.01, tol: float = 1e-9, max_steps: int = 200) -> np.ndarray:
    i, j = np.asarray(i, dtype=np.int64), np.asarray(j, dtype=np.int64)
    score, weight = np.asarray(score, dtype=np.float64), np.asarray(weight, dtype=np.float64)

    def likelihood(x):
        d = x[i] - x[j]
        return (-(weight * (score * np.logaddexp(0, -d) + (1 - score) * np.logaddexp(0, d))).sum() -
                prior / 2 * (np.logaddexp(0, -x) + np.logaddexp(0, x)).sum())

    x = np.zeros(n)                     # natural log of each strength
    best = likelihood(x)
    for _ in range(max_steps):
        p, own = 1 / (1 + np.exp(x[j] - x[i])), 1 / (1 + np.exp(-x))
        left = weight * (score - p)
        slope = np.bincount(i, left, n) - np.bincount(j, left, n) + prior * (0.5 - own)
        c = weight * p * (1 - p)
        curve = -np.bincount(np.concatenate([i * n + j, j * n + i]), np.concatenate([c, c]), n * n).reshape(n, n)
        curve = curve + np.diag(np.bincount(i, c, n) + np.bincount(j, c, n) + prior * own * (1 - own))
        step = np.linalg.solve(curve, slope)
        while (new := likelihood(x + step)) < best - 1e-12 * abs(best):
            step /= 2
        x, best = x + step, new
        if np.abs(step).max() < tol:
            elo = SCALE / np.log(10) * x
            return elo - elo.mean() + MEAN
    raise RuntimeError(f"the Elo fit did not converge in {max_steps} steps")


def _ranks(x) -> np.ndarray:
    _, inverse, counts = np.unique(np.asarray(x), return_inverse=True, return_counts=True)
    return (np.cumsum(counts) - (counts - 1) / 2)[inverse]


def spearman(a, b) -> float:
    return float(np.corrcoef(_ranks(a), _ranks(b))[0, 1])
