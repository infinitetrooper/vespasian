"""Check 6.2: the gate statistics behave as intended. Written before the code (vespasian/league/gatestats.py).

Interface:
    gatestats.simulate(p, trials=100_000, games=1_000, seed=0) -> {"p", "trials", "games", "promoted", "rate",
        "wins_mean", "half_width_95"}
        `trials` gate checks between coin-flip players: the challenger wins each game with probability p (no
        draws). Promoted = the check vs the best passes (score >= 55% of games, exactly as gate.passes_best).
        Vectorised (numpy), so the formal 3 x 100,000 trials x 1,000 games stay cheap enough for the fast suite.
        half_width_95: half the width of the central 95% of the trials' score rates.
    gatestats.margin_of_error(games=1_000, z=1.959963984540054, p=0.5) -> z * sqrt(p (1 - p) / games)
    gatestats.run(seed) -> {"p50", "p55", "p60", "margin", "ok"} with each mark of 6.2 judged
"""
from __future__ import annotations

import math

from vespasian.verify.thresholds6 import THRESHOLDS as T

M = T["6.2"]


def test_formal_count_marks_hold():
    from vespasian.league import gatestats

    r50 = gatestats.simulate(0.50, trials=M["trials"], games=M["games"], seed=11)
    r55 = gatestats.simulate(0.55, trials=M["trials"], games=M["games"], seed=12)
    r60 = gatestats.simulate(0.60, trials=M["trials"], games=M["games"], seed=13)
    assert r50["trials"] == r55["trials"] == r60["trials"] == 100_000
    assert r50["games"] == 1000
    assert r50["rate"] <= M["p50_max_promoted"]
    assert M["p55_band"][0] <= r55["rate"] <= M["p55_band"][1]
    assert r60["rate"] >= M["p60_min_promoted"]
    assert r50["promoted"] == round(r50["rate"] * r50["trials"])


def test_simulation_matches_the_binomial_it_stands_for():
    from vespasian.league import gatestats

    r = gatestats.simulate(0.55, trials=20_000, games=1000, seed=3)
    # mean wins per check = p x games, within 6 standard errors
    se = math.sqrt(1000 * 0.55 * 0.45 / 20_000)
    assert abs(r["wins_mean"] - 550) < 6 * se
    # exact binomial tail P(X >= 550 | n=1000, p=0.55) is about 0.5126; the simulation is within 1 point of it
    assert abs(r["rate"] - 0.5126) < 0.01


def test_same_seed_same_result_other_seed_other_result():
    from vespasian.league import gatestats

    a = gatestats.simulate(0.5, trials=5_000, games=1000, seed=1)
    b = gatestats.simulate(0.5, trials=5_000, games=1000, seed=1)
    c = gatestats.simulate(0.55, trials=5_000, games=1000, seed=2)
    d = gatestats.simulate(0.55, trials=5_000, games=1000, seed=3)
    assert a == b
    assert c["wins_mean"] != d["wins_mean"]


def test_margin_of_error_at_1000_games_is_3_1_percent():
    from vespasian.league import gatestats

    m = gatestats.margin_of_error(games=1000)
    assert round(m, 3) == M["margin_95"]
    r = gatestats.simulate(0.5, trials=M["trials"], games=1000, seed=21)
    assert abs(r["half_width_95"] - M["margin_95"]) <= 0.001


def test_run_judges_every_mark():
    from vespasian.league import gatestats

    out = gatestats.run(seed=99)
    assert out["ok"] is True
    for k in ("p50", "p55", "p60", "margin"):
        assert out[k]["ok"] is True, k
    assert out["p50"]["trials"] == out["p55"]["trials"] == out["p60"]["trials"] == 100_000


def test_a_wrong_rule_would_be_caught():
    """Self-test: with a 50% promotion bar the 50% case is promoted about half the time, far above 0.2%."""
    from vespasian.league import gatestats

    r = gatestats.simulate(0.50, trials=20_000, games=1000, seed=5, bar=0.50)
    assert r["rate"] > 0.4
