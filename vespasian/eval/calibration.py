"""Win-chance calibration (check 2.6; decisions.md "Phase 2 quarter-way snapshot and held-out positions").

    calibration(pred, outcome, bins=10) -> {
        "bins": [{"lo", "hi", "n", "mean_pred", "mean_outcome", "gap"}] (bins entries, in order),
        "avg_gap":            count-weighted mean of gap over the non-empty bins (standard calibration
                              error; the number 2.6 compares with its mark),
        "avg_gap_unweighted": plain mean of gap over the non-empty bins (reported beside it),
        "n":                  number of positions}

`pred` is the predicted win chance in [0, 1]; `outcome` the side's actual result: 1 win, 0 loss, 0.5 draw
[C2]. Bins are equal-width over [0, 1]: bin i holds lo = i/bins <= p < hi = (i+1)/bins, and a prediction of
exactly 1.0 goes in the last bin. gap = |mean_pred - mean_outcome|. An empty bin has n = 0 and None for its
means and gap, and does not count in either average.
"""
from __future__ import annotations

import math

_VALID_OUTCOMES = (0, 0.5, 1)


def calibration(pred, outcome, bins: int = 10) -> dict:
    pred = [float(p) for p in pred]
    outcome = list(outcome)
    if isinstance(bins, bool) or not isinstance(bins, int) or bins < 1:
        raise ValueError(f"bins must be a positive integer, got {bins!r}")
    if len(pred) != len(outcome):
        raise ValueError(f"pred and outcome differ in length ({len(pred)} vs {len(outcome)})")
    if not pred:
        raise ValueError("calibration needs at least one position")
    for p in pred:
        if not (0.0 <= p <= 1.0):  # also refuses NaN
            raise ValueError(f"a predicted win chance must be in [0, 1]; got {p!r}")
    for o in outcome:
        if isinstance(o, bool) or o not in _VALID_OUTCOMES:
            raise ValueError(f"an outcome must be 1, 0 or 0.5 (draw); got {o!r}")

    sum_p: list[list[float]] = [[] for _ in range(bins)]
    sum_o: list[list[float]] = [[] for _ in range(bins)]
    for p, o in zip(pred, outcome):
        i = min(int(math.floor(p * bins)), bins - 1)
        sum_p[i].append(p)
        sum_o[i].append(float(o))

    out_bins = []
    weighted = []
    gaps = []
    for i in range(bins):
        n = len(sum_p[i])
        b = {"lo": i / bins, "hi": (i + 1) / bins, "n": n, "mean_pred": None, "mean_outcome": None, "gap": None}
        if n:
            mp = math.fsum(sum_p[i]) / n
            mo = math.fsum(sum_o[i]) / n
            gap = abs(mp - mo)
            b.update(mean_pred=mp, mean_outcome=mo, gap=gap)
            weighted.append(n * gap)
            gaps.append(gap)
        out_bins.append(b)
    total = len(pred)
    return {
        "bins": out_bins,
        "avg_gap": math.fsum(weighted) / total,
        "avg_gap_unweighted": math.fsum(gaps) / len(gaps),
        "n": total,
    }
