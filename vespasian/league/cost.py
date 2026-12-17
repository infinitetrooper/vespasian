"""Check 6.9 (arithmetic): what share of the run the gate checks take [A8, C20].

The measured times come from real runs later (`verify phase-6`, formal only, started cool and alone); this module is
the arithmetic that judges them. A check is judged on its worst case at each league size: the check against the best
passes, so every older version A7 selects is played too (reading 15). Its share of the time is
    check time / (check time + time to train K updates),
and must be at most 10% at every measured league size (1, 11 and 40). K is the number of updates between checks,
fixed by Phase 5's check 5.11; a missing K is refused rather than guessed. The time for rating games and top-choice
games per promotion is reported separately, as information.
"""
from __future__ import annotations

import math
import numbers
from fractions import Fraction

from vespasian.league import gate
from vespasian.verify.thresholds6 import THRESHOLDS as _T

GAMES_PER_OPPONENT = _T["6.1"]["games"]          # 1,000
MAX_SHARE = _T["6.9"]["max_share"]               # 0.10
LEAGUE_SIZES = tuple(_T["6.9"]["league_sizes"])  # (1, 11, 40)


def check_games(league_size: int, best_passes: bool = True) -> int:
    """Games in one check at this league size: 1,000 against the best, plus 1,000 against each older version A7
    selects when the check against the best passes."""
    if isinstance(league_size, bool) or not isinstance(league_size, numbers.Integral) or league_size < 1:
        raise ValueError(f"league size must be an integer >= 1, got {league_size!r}")
    league = list(range(int(league_size)))
    older = gate.select_older(league, league[-1]) if best_passes else []
    return GAMES_PER_OPPONENT * (1 + len(older))


def _k(k_updates) -> int:
    if k_updates is None or isinstance(k_updates, bool) or not isinstance(k_updates, numbers.Integral) \
            or k_updates <= 0:
        raise ValueError(f"K (updates between checks, fixed by Phase 5's 5.11) must be a positive integer, "
                         f"got {k_updates!r}")
    return int(k_updates)


def _pos(name, x, allow_zero=False) -> float:
    if isinstance(x, bool) or not isinstance(x, numbers.Real) or not math.isfinite(x) \
            or x < 0 or (x == 0 and not allow_zero):
        raise ValueError(f"{name} must be a {'non-negative' if allow_zero else 'positive'} number, got {x!r}")
    return x


def _share_exact(check_s, k_updates, updates_per_hour) -> Fraction:
    c = Fraction(_pos("check time", check_s, allow_zero=True))
    train_s = Fraction(_k(k_updates)) * 3600 / Fraction(_pos("updates per hour", updates_per_hour))
    return c / (c + train_s)


def share(check_s: float, k_updates: int, updates_per_hour: float) -> float:
    """check time / (check time + time to train K updates)."""
    return float(_share_exact(check_s, k_updates, updates_per_hour))


def judge(check_s_by_size: dict, k_updates: int, updates_per_hour: float,
          extra_per_promotion_s: dict | None = None) -> dict:
    """Judge measured worst-case check times {league size: seconds}: ok when every share is at most 10% (exact).
    extra_per_promotion_s (e.g. {"rating": s, "top_choice": s}) is reported separately, as information."""
    _k(k_updates)
    if not check_s_by_size:
        raise ValueError("no measured check times to judge")
    exact = {int(size): _share_exact(s, k_updates, updates_per_hour) for size, s in check_s_by_size.items()}
    limit = Fraction(str(MAX_SHARE))
    train_s = k_updates * 3600.0 / float(updates_per_hour)
    return {"shares": {size: float(f) for size, f in exact.items()},
            "check_s": {int(size): float(s) for size, s in check_s_by_size.items()},
            "check_games": {size: check_games(size) for size in exact},
            "train_s": train_s, "k_updates": int(k_updates), "updates_per_hour": float(updates_per_hour),
            "max_share": float(max(exact.values())), "mark": MAX_SHARE,
            "ok": all(f <= limit for f in exact.values()),
            "extra_per_promotion_s": dict(extra_per_promotion_s or {})}
