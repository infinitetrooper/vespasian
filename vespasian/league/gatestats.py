"""Check 6.2: the gate's statistics behave as intended.

Simulated gate checks between coin-flip players of known strength: the challenger wins each game with probability p
(no draws). "Promoted" is the check against the best passing: a score of at least 55% of the games, compared exactly
as gate.passes_best does (docs/verification/phase-6.md, reading 6). Every game is drawn as its own coin flip,
vectorised with numpy in blocks, so the formal 3 x 100,000 checks of 1,000 games stay cheap enough for the fast
suite.

Marks (vespasian/verify/thresholds6.py, "6.2"): at a true 50% promoted in at most 0.2% of checks; at 55% in 45-55%;
at 60% in at least 99.9%; the margin of error at 1,000 games is 1.96 x sqrt(0.25 / 1,000) = 3.1%, and the simulated
central 95% half-width at 50% agrees with it (within 0.1 point).
"""
from __future__ import annotations

import math
from fractions import Fraction

import numpy as np

from vespasian.verify.thresholds6 import THRESHOLDS as _T

_M = _T["6.2"]
_BAR = _T["6.1"]["best_min_rate"]
_BLOCK_CELLS = 5_000_000            # coin flips drawn at once (about 40 MB of floats)


def _bar_fraction(bar) -> Fraction:
    f = Fraction(str(bar))
    if not (0 < f <= 1):
        raise ValueError(f"bar must be a rate in (0, 1], got {bar!r}")
    return f


def simulate(p: float, trials: int = _M["trials"], games: int = _M["games"], seed: int = 0,
             bar: float = _BAR) -> dict:
    """`trials` simulated gate checks of `games` coin-flip games each; the challenger wins a game with probability p."""
    if not (0.0 <= p <= 1.0):
        raise ValueError(f"p must be in [0, 1], got {p!r}")
    for name, v in (("trials", trials), ("games", games)):
        if isinstance(v, bool) or not isinstance(v, int) or v <= 0:
            raise ValueError(f"{name} must be a positive integer, got {v!r}")
    f = _bar_fraction(bar)
    rng = np.random.Generator(np.random.PCG64(np.random.SeedSequence([int(seed), 6_2])))
    wins = np.empty(trials, dtype=np.int64)
    block = max(1, _BLOCK_CELLS // games)
    for start in range(0, trials, block):
        n = min(block, trials - start)
        flips = rng.random((n, games)) < p            # one coin flip per game
        wins[start:start + n] = np.count_nonzero(flips, axis=1)
    # exact: wins / games >= numerator / denominator  <=>  wins * denominator >= numerator * games
    promoted_mask = wins * f.denominator >= f.numerator * games
    promoted = int(np.count_nonzero(promoted_mask))
    rates = wins / games
    lo, hi = np.quantile(rates, [0.025, 0.975])
    return {"p": float(p), "trials": trials, "games": games, "bar": float(bar), "seed": int(seed),
            "promoted": promoted, "rate": promoted / trials, "wins_mean": float(wins.mean()),
            "half_width_95": float((hi - lo) / 2.0)}


def margin_of_error(games: int = _M["games"], z: float = _M["z95"], p: float = 0.5) -> float:
    """z x sqrt(p (1 - p) / games): the 95% margin of error of a rate measured over `games` games."""
    if games <= 0:
        raise ValueError(f"games must be positive, got {games!r}")
    return z * math.sqrt(p * (1.0 - p) / games)


def run(seed: int, trials: int = _M["trials"], games: int = _M["games"]) -> dict:
    """Every mark of 6.2 judged, at the given counts (formal: 100,000 trials of 1,000 games)."""
    ss = np.random.SeedSequence([int(seed), 6_2_0])
    s50, s55, s60 = (int(x) for x in ss.generate_state(3, dtype=np.uint32))
    r50 = simulate(0.50, trials=trials, games=games, seed=s50)
    r55 = simulate(0.55, trials=trials, games=games, seed=s55)
    r60 = simulate(0.60, trials=trials, games=games, seed=s60)
    lo55, hi55 = _M["p55_band"]
    r50["ok"] = r50["rate"] <= _M["p50_max_promoted"]
    r50["mark"] = f"promoted in at most {_M['p50_max_promoted']:.1%}"
    r55["ok"] = lo55 <= r55["rate"] <= hi55
    r55["mark"] = f"promoted in {lo55:.0%}-{hi55:.0%}"
    r60["ok"] = r60["rate"] >= _M["p60_min_promoted"]
    r60["mark"] = f"promoted in at least {_M['p60_min_promoted']:.1%}"
    formula = margin_of_error(games=games)
    margin = {"formula": formula, "simulated_half_width_95": r50["half_width_95"], "mark": _M["margin_95"],
              "ok": round(formula, 3) == _M["margin_95"] and abs(r50["half_width_95"] - _M["margin_95"]) <= 0.001}
    return {"seed": int(seed), "p50": r50, "p55": r55, "p60": r60, "margin": margin,
            "ok": bool(r50["ok"] and r55["ok"] and r60["ok"] and margin["ok"])}
