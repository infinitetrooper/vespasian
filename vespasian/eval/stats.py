"""Score statistics for evaluations (check 2.0d) and the chi-square test used by 2.8b. No scipy.

    wilson(score, n, z=1.959963984540054) -> (lo, hi)
        Wilson score interval (95% by default) for a score rate. A draw counts half, so `score` may be
        fractional (e.g. 5.5 out of 8).
    summarize(scores) -> {"games", "score", "rate", "ci": (lo, hi), "draws"}
        `scores` are 1 (win), 0 (loss) or 0.5 (draw) from side A's point of view; anything else is refused.
    chi2_sf(x, df) -> P(X >= x) for a chi-square variable with df degrees of freedom, computed as the
        regularized upper incomplete gamma function Q(df/2, x/2) (series / continued fraction).
    chisquare_p(observed, expected) -> p-value of Pearson's chi-square goodness-of-fit test.
        Cells with expected count 0 are left out (they must have observed count 0, otherwise p = 0.0, an
        outcome the model says is impossible); df = (cells left) - 1. The two lists must have equal totals.
"""
from __future__ import annotations

import math

Z95 = 1.959963984540054
_VALID_SCORES = (0, 0.5, 1)


def wilson(score: float, n: int, z: float = Z95) -> tuple[float, float]:
    if n <= 0:
        raise ValueError(f"wilson needs at least one game, got n={n}")
    if not (0 <= score <= n):
        raise ValueError(f"score {score} is outside 0..{n}")
    p = score / n
    z2 = z * z
    denom = 1 + z2 / n
    center = (p + z2 / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z2 / (4 * n * n)) / denom
    return max(0.0, center - half), min(1.0, center + half)


def summarize(scores) -> dict:
    scores = list(scores)
    if not scores:
        raise ValueError("summarize needs at least one game")
    for s in scores:
        if isinstance(s, bool) or s not in _VALID_SCORES:
            raise ValueError(f"a game's score must be 1, 0 or 0.5 (draw); got {s!r}")
    n = len(scores)
    score = math.fsum(scores)
    return {
        "games": n,
        "score": score,
        "rate": score / n,
        "ci": wilson(score, n),
        "draws": sum(1 for s in scores if s == 0.5),
    }


# ---- chi-square ----------------------------------------------------------------------------------
_EPS = 1e-16
_ITMAX = 100_000


def _gamma_p_series(a: float, x: float) -> float:
    """Regularized lower incomplete gamma P(a, x) by its power series (good for x < a + 1)."""
    term = total = 1.0 / a
    ap = a
    for _ in range(_ITMAX):
        ap += 1.0
        term *= x / ap
        total += term
        if abs(term) < abs(total) * _EPS:
            break
    else:  # pragma: no cover - not reached for sane inputs
        raise ArithmeticError(f"gamma series did not converge (a={a}, x={x})")
    return total * math.exp(-x + a * math.log(x) - math.lgamma(a))


def _gamma_q_cf(a: float, x: float) -> float:
    """Regularized upper incomplete gamma Q(a, x) by its continued fraction (Lentz; good for x >= a + 1)."""
    tiny = 1e-300
    b = x + 1.0 - a
    c = 1.0 / tiny
    d = 1.0 / b
    h = d
    for i in range(1, _ITMAX):
        an = -i * (i - a)
        b += 2.0
        d = an * d + b
        if abs(d) < tiny:
            d = tiny
        c = b + an / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < _EPS:
            break
    else:  # pragma: no cover
        raise ArithmeticError(f"gamma continued fraction did not converge (a={a}, x={x})")
    return h * math.exp(-x + a * math.log(x) - math.lgamma(a))


def gamma_q(a: float, x: float) -> float:
    """Regularized upper incomplete gamma function Q(a, x) = Gamma(a, x) / Gamma(a)."""
    if a <= 0:
        raise ValueError(f"gamma_q needs a > 0, got {a}")
    if x < 0 or math.isnan(x):
        raise ValueError(f"gamma_q needs x >= 0, got {x}")
    if x == 0:
        return 1.0
    if math.isinf(x):
        return 0.0
    if x < a + 1.0:
        return min(1.0, max(0.0, 1.0 - _gamma_p_series(a, x)))
    return min(1.0, max(0.0, _gamma_q_cf(a, x)))


def chi2_sf(x: float, df: float) -> float:
    if df <= 0:
        raise ValueError(f"chi2_sf needs df > 0, got {df}")
    if math.isnan(x):
        raise ValueError("chi2_sf got NaN")
    if x <= 0:
        return 1.0
    return gamma_q(df / 2.0, x / 2.0)


def chisquare_p(observed, expected) -> float:
    observed = [float(o) for o in observed]
    expected = [float(e) for e in expected]
    if len(observed) != len(expected) or not observed:
        raise ValueError(f"observed and expected must be non-empty and the same length "
                         f"({len(observed)} vs {len(expected)})")
    if any(o < 0 or not math.isfinite(o) for o in observed) or any(e < 0 or not math.isfinite(e) for e in expected):
        raise ValueError("counts must be finite and non-negative")
    tot_o, tot_e = math.fsum(observed), math.fsum(expected)
    if abs(tot_o - tot_e) > 1e-6 * max(1.0, tot_o, tot_e):
        raise ValueError(f"observed and expected totals differ ({tot_o} vs {tot_e})")
    stat = 0.0
    cells = 0
    for o, e in zip(observed, expected):
        if e == 0:
            if o != 0:
                return 0.0  # an outcome with expected probability 0 happened
            continue
        stat += (o - e) ** 2 / e
        cells += 1
    df = cells - 1
    if df <= 0:
        return 1.0  # one possible outcome: nothing to test
    return chi2_sf(stat, df)
