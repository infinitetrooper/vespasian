"""Evaluation harness (check 2.0d; plan, Phase 2 "Tests to write first").

Contract:
  vespasian.eval.schedule.pair_schedule(n_games, seed, n_teams=8) -> list of games, in play order, each a dict
      {"pair", "half" (0|1), "team_of": {"A": i, "B": j}, "seat_of": {"A": "p1"|"p2", "B": ...},
       "teams": (i, j) the pairing (i < j), "battle_seed"}
    N games = N/2 team pairs, each played exactly twice with the teams swapped [A7]; pairings of the 8 teams
    (28) used as evenly as possible (counts differ by at most 1); A keeps its seat within a pair and seats
    alternate between pairs; deterministic from seed; a different seed gives different battle seeds.
  vespasian.eval.stats.wilson(score, n, z=1.959963984540054) -> (lo, hi): Wilson interval for a score rate
      (a draw counts half, so score may be fractional).
  vespasian.eval.stats.summarize(scores) -> {"games", "score", "rate", "ci": (lo, hi), "draws"}; scores are
      1, 0 or 0.5 (draw) from side A's point of view.
  vespasian.eval.stats.chi2_sf(x, df) -> upper tail probability; chisquare_p(observed, expected) -> p-value.
  vespasian.eval.calibration.calibration(pred, outcome, bins=10) -> {"bins": [{"lo", "hi", "n", "mean_pred",
      "mean_outcome", "gap"}], "avg_gap" (count-weighted over non-empty bins), "avg_gap_unweighted", "n"}
      Equal-width bins over [0, 1]; a prediction of exactly 1.0 falls in the last bin.
"""
from __future__ import annotations

import itertools
import random
from collections import Counter

import pytest


def test_every_pair_twice_with_teams_reversed():
    from vespasian.eval.schedule import pair_schedule

    for n in (400, 1000, 56, 2):
        games = pair_schedule(n, seed=7)
        assert len(games) == n
        by_pair = {}
        for g in games:
            by_pair.setdefault(g["pair"], []).append(g)
        assert len(by_pair) == n // 2
        for p, gs in by_pair.items():
            assert sorted(g["half"] for g in gs) == [0, 1], p
            g0, g1 = sorted(gs, key=lambda g: g["half"])
            assert g0["team_of"]["A"] == g1["team_of"]["B"]
            assert g0["team_of"]["B"] == g1["team_of"]["A"]
            assert g0["team_of"]["A"] != g0["team_of"]["B"]
            assert g0["seat_of"] == g1["seat_of"]  # A keeps its seat within a pair
            assert {g0["seat_of"]["A"], g0["seat_of"]["B"]} == {"p1", "p2"}
            assert g0["teams"] == g1["teams"] == tuple(sorted((g0["team_of"]["A"], g0["team_of"]["B"])))


def test_pairings_used_evenly_and_seats_alternate():
    from vespasian.eval.schedule import pair_schedule

    games = pair_schedule(400, seed=3)
    pairs = sorted({g["pair"] for g in games})
    first = {g["pair"]: g for g in games if g["half"] == 0}
    counts = Counter(first[p]["teams"] for p in pairs)
    all_pairings = set(itertools.combinations(range(8), 2))
    assert set(counts) == all_pairings and len(all_pairings) == 28
    assert max(counts.values()) - min(counts.values()) <= 1
    seats = [first[p]["seat_of"]["A"] for p in pairs]
    assert all(seats[i] != seats[i + 1] for i in range(len(seats) - 1))


def test_schedule_is_deterministic_from_its_seed():
    from vespasian.eval.schedule import pair_schedule

    a, b, c = pair_schedule(400, seed=11), pair_schedule(400, seed=11), pair_schedule(400, seed=12)
    assert a == b
    assert [g["battle_seed"] for g in a] != [g["battle_seed"] for g in c]
    assert len({g["battle_seed"] for g in a}) == 400


def test_odd_game_count_is_refused():
    from vespasian.eval.schedule import pair_schedule

    with pytest.raises(ValueError):
        pair_schedule(401, seed=1)


@pytest.mark.parametrize("score,n,lo,hi", [
    (50, 100, 0.4038315303659956, 0.5961684696340044),
    (90, 100, 0.8256343384950865, 0.9447708629393249),
    (550, 1000, 0.5190327082257413, 0.5805846159257033),
    (0, 20, 0.0, 0.16112515805281938),
])
def test_wilson_interval_known_values(score, n, lo, hi):
    from vespasian.eval.stats import wilson

    l, h = wilson(score, n)
    assert l == pytest.approx(lo, abs=1e-9) and h == pytest.approx(hi, abs=1e-9)


def test_summary_counts_draws_half():
    from vespasian.eval.stats import summarize, wilson

    s = summarize([1, 1, 0, 0.5, 0.5, 1, 0, 1])
    assert s["games"] == 8 and s["draws"] == 2
    assert s["score"] == pytest.approx(5.0) and s["rate"] == pytest.approx(0.625)
    assert s["ci"] == pytest.approx(wilson(5.0, 8))
    with pytest.raises(ValueError):
        summarize([1, 0.3])


@pytest.mark.parametrize("x,df,p", [
    (3.841458820694124, 1, 0.05), (6.634896601021213, 1, 0.01), (9.210340371976184, 2, 0.01),
    (18.307038053275146, 10, 0.05), (124.34211340400407, 100, 0.05), (0.0, 5, 1.0),
])
def test_chi_square_upper_tail_known_values(x, df, p):
    from vespasian.eval.stats import chi2_sf

    assert chi2_sf(x, df) == pytest.approx(p, abs=1e-6)


def test_chisquare_p_on_uniform_and_skewed_counts():
    from vespasian.eval.stats import chisquare_p

    assert chisquare_p([250, 250, 250, 250], [250, 250, 250, 250]) == pytest.approx(1.0)
    assert chisquare_p([400, 200, 200, 200], [250, 250, 250, 250]) < 1e-6


def test_calibration_known_answers():
    from vespasian.eval.calibration import calibration

    # 0.25 predicted, 1 in 4 won: gap 0. 0.95 predicted, none won: gap 0.95. 1.0 goes in the last bin.
    pred = [0.25] * 400 + [0.95] * 100 + [1.0] * 100
    out = [1, 0, 0, 0] * 100 + [0] * 100 + [1] * 100
    c = calibration(pred, out, bins=10)
    assert c["n"] == 600 and len(c["bins"]) == 10
    b2, b9 = c["bins"][2], c["bins"][9]
    assert b2["n"] == 400 and b2["gap"] == pytest.approx(0.0, abs=1e-12)
    assert b9["n"] == 200 and b9["mean_pred"] == pytest.approx(0.975) and b9["mean_outcome"] == pytest.approx(0.5)
    assert b9["gap"] == pytest.approx(0.475)
    assert c["avg_gap"] == pytest.approx(200 * 0.475 / 600)
    assert c["avg_gap_unweighted"] == pytest.approx(0.475 / 2)
    assert sum(b["n"] for b in c["bins"]) == 600


def test_calibration_draws_and_well_calibrated_synthetic_data():
    from vespasian.eval.calibration import calibration

    rng = random.Random(5)
    pred, out = [], []
    for _ in range(200_000):
        p = rng.random()
        pred.append(p)
        out.append(1.0 if rng.random() < p else 0.0)
    c = calibration(pred, out)
    assert c["avg_gap"] < 0.01
    d = calibration([0.5] * 10, [0.5] * 10)  # draws are worth 0.5 [C2]
    assert d["avg_gap"] == pytest.approx(0.0)
    with pytest.raises(ValueError):
        calibration([0.2, 1.2], [0, 1])
