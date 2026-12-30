"""From the table of looked-ahead win chances to the move (docs/think-ahead-plan.md 4.2). Pure functions on numpy arrays.

    improved(policy, cand, sigma, table, *, rule="reweight", temperature=0.03, opp_temperature=0.1) -> probs float64[K] over cand, sum 1
        policy  float[n]     the raw model's probabilities over the legal list
        cand    int[K]       my candidates, as indices into the legal list
        sigma   float[M]     the opponent's mix over its candidates, sum 1
        table   float[K][M]  my win chances, each in [0, 1]; only complete rows (leave an unfinished candidate out)
        With q[a] = sum over j of sigma[j] * table[a][j]:
        "reweight"     proportional to policy[cand[a]] * exp(q[a] / temperature)
        "best_reply"   1 on the highest q (a tie: the one the policy likes more), 0 elsewhere
        "equilibrium"  my mix at the equilibrium of the zero-sum table; sigma is not used
        "anchored"     between "reweight" and "equilibrium": both sides lean from their own mix (policy, sigma) towards what is
                       good against the other: mine is proportional to policy * exp(table @ theirs / temperature), theirs to
                       sigma * exp(-(mine @ table) / opp_temperature), solved together. opp_temperature -> infinity is
                       "reweight"
    choose(policy, cand, probs, mode, rng) -> int    the legal index to play, always one of cand
        mode as in vespasian.model.sampling: "train" samples probs, "trimmed" samples trimmed(probs), "top" takes the
        favourite (a tie: the one the policy likes more). rng: a numpy Generator ("top" uses none)
    trimmed(probs) -> probs                          sampling.trimmed: under 5% of the favourite becomes 0
    average_worlds(tables, sigmas) -> q float64[K]   the mean over the worlds of each world's q. The opponent's options
        may differ from world to world; "reweight" and "best_reply" take the result as improved(policy, cand, [1.0],
        q[:, None])
    target(cand, probs) -> (int16[K], float32[K])    what training stores
"""
from __future__ import annotations

import numpy as np

ROUNDS = 600                                            # regret matching+ for the equilibrium
TIE = 1e-12                                             # averages this close are equal up to rounding
TRIM_INVERSE = 20.0                                     # 1 / sampling.TRIM_RATIO, exact


def _values(sigma, table) -> tuple[np.ndarray, np.ndarray]:
    """(q, table), checked."""
    sigma, table = np.asarray(sigma, np.float64), np.asarray(table, np.float64)
    if table.ndim != 2 or not table.size or sigma.shape != table.shape[1:]:
        raise ValueError(f"table {table.shape} does not fit sigma {sigma.shape}")
    if not ((table >= 0) & (table <= 1)).all():         # a NaN fails too
        raise ValueError("table must hold win chances from 0 to 1")
    if not (sigma >= 0).all() or abs(sigma.sum() - 1) > 1e-4:
        raise ValueError(f"sigma must be probabilities that sum to 1, got {sigma}")
    return table @ sigma, table


def _favourite(values: np.ndarray, prior: np.ndarray) -> int:
    """The highest value; among equal ones the highest prior."""
    return int(np.argmax(np.where(values >= values.max() - TIE, prior, -1.0)))


def _equilibrium(table: np.ndarray) -> np.ndarray:
    """The row player's mix: regret matching+ from the uniform mix, the opponent answering my new mix, linear
    averaging."""
    k, m = table.shape
    mine, theirs = np.zeros(k), np.zeros(m)
    x, y = np.full(k, 1 / k), np.full(m, 1 / m)
    total = np.zeros(k)
    for t in range(1, ROUNDS + 1):
        total += t * x
        u = table @ y
        mine = np.maximum(mine + u - x @ u, 0)
        x = mine / mine.sum() if mine.sum() > 0 else np.full(k, 1 / k)
        v = x @ table
        theirs = np.maximum(theirs + v @ y - v, 0)
        y = theirs / theirs.sum() if theirs.sum() > 0 else np.full(m, 1 / m)
    return total / total.sum()


def _tilt(prior: np.ndarray, gain: np.ndarray) -> np.ndarray:
    with np.errstate(divide="ignore"):
        w = np.log(prior) + gain
    p = np.exp(w - w.max())
    return p / p.sum()


def _anchored(prior, sigma, table, mine_t: float, theirs_t: float) -> np.ndarray:
    """The row player's mix: each side's running average answered by the other's tilted mix (smoothed fictitious play)."""
    x, y = prior / prior.sum(), sigma / sigma.sum()
    for t in range(1, ROUNDS + 1):
        step = 2 / (t + 2)
        x = x + step * (_tilt(prior, table @ y / mine_t) - x)
        y = y + step * (_tilt(sigma, -(x @ table) / theirs_t) - y)
    return _tilt(prior, table @ y / mine_t)


def improved(policy, cand, sigma, table, *, rule: str = "reweight", temperature: float = 0.03,
             opp_temperature: float = 0.1) -> np.ndarray:
    prior = np.asarray(policy, np.float64)[np.asarray(cand)]
    q, table = _values(sigma, table)
    if q.shape != prior.shape:
        raise ValueError(f"table has {len(q)} rows for {len(prior)} candidates")
    if rule == "reweight":
        if not temperature > 0:
            raise ValueError(f"temperature must be above 0, got {temperature!r}")
        if not prior.sum() > 0:
            raise ValueError("the policy gives every candidate 0")
        with np.errstate(divide="ignore"):
            w = np.log(prior) + q / temperature         # in logs, so that nothing under- or overflows
        p = np.exp(w - w.max())
        return p / p.sum()
    if rule == "best_reply":
        p = np.zeros(len(q))
        p[_favourite(q, prior)] = 1.0
        return p
    if rule == "equilibrium":
        return _equilibrium(table)
    if rule == "anchored":
        if not (temperature > 0 and opp_temperature > 0):
            raise ValueError(f"temperatures must be above 0, got {temperature!r} and {opp_temperature!r}")
        if not prior.sum() > 0:
            raise ValueError("the policy gives every candidate 0")
        return _anchored(prior, np.asarray(sigma, np.float64), table, temperature, opp_temperature)
    raise ValueError(f"unknown rule {rule!r} (reweight, best_reply, anchored or equilibrium)")


def trimmed(probs) -> np.ndarray:
    p = np.asarray(probs, np.float64)
    p = np.where(p * TRIM_INVERSE >= p.max(), p, 0.0)
    return p / p.sum()


def choose(policy, cand, probs, mode: str, rng) -> int:
    cand, p = np.asarray(cand), np.asarray(probs, np.float64)
    if p.shape != cand.shape or not p.sum() > 0:
        raise ValueError(f"{p.shape} probabilities for {cand.shape} candidates, sum {p.sum()}")
    if mode == "top":
        return int(cand[_favourite(p, np.asarray(policy, np.float64)[cand])])
    if mode == "trimmed":
        p = trimmed(p)
    elif mode != "train":
        raise ValueError(f"unknown sampling mode {mode!r} (train, trimmed or top)")
    some = np.flatnonzero(p)                            # an option at 0 can never be drawn
    edges = np.cumsum(p[some])
    i = np.searchsorted(edges, rng.random() * edges[-1], side="right")
    return int(cand[some[min(i, len(some) - 1)]])


def average_worlds(tables, sigmas) -> np.ndarray:
    if not len(tables) or len(tables) != len(sigmas) or len({len(t) for t in tables}) != 1:
        raise ValueError("each world needs a table and a sigma, and every table the same candidates")
    return np.mean([_values(s, t)[0] for t, s in zip(tables, sigmas)], axis=0)


def target(cand, probs) -> tuple[np.ndarray, np.ndarray]:
    idx, p = np.asarray(cand, np.int16), np.asarray(probs, np.float32)
    if idx.shape != p.shape or idx.ndim != 1:
        raise ValueError(f"a target needs one probability for each candidate, got {p.shape} for {idx.shape}")
    return idx, p
