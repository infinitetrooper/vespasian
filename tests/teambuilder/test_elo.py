"""The Bradley-Terry fit (plan 4.5) on known answers (check C6)."""
from __future__ import annotations

import numpy as np
import pytest

from vespasian.teambuilder.elo import bt_fit, spearman


def exact(elo, i, j):
    return 1 / (1 + 10 ** ((elo[j] - elo[i]) / 400))


def test_two_teams_by_hand():
    """0.75 over many games is 190.85 Elo; the mean is 1500."""
    e = bt_fit(2, [0], [1], [0.75], [1e6])
    assert e.mean() == pytest.approx(1500)
    assert e[0] - e[1] == pytest.approx(400 * np.log10(3), abs=0.01)


def test_a_round_robin_recovers_the_strengths_to_the_priors_small_pull():
    true = 1500 + np.linspace(-300, 300, 30)
    i, j = np.triu_indices(30, 1)
    e = bt_fit(30, i, j, exact(true, i, j), np.ones(len(i)), prior=1e-6)
    assert np.abs(e - true).max() < 0.01


def test_direction_and_order_of_pairs_do_not_matter():
    r = np.random.default_rng(1)
    i, j = np.triu_indices(20, 1)
    s, w = r.random(len(i)), r.integers(1, 9, len(i)).astype(float)
    a = bt_fit(20, i, j, s, w)
    assert np.allclose(a, bt_fit(20, j, i, 1 - s, w), atol=1e-4)
    k = r.permutation(len(i))
    assert np.allclose(a, bt_fit(20, i[k], j[k], s[k], w[k]), atol=1e-4)


def test_all_wins_stays_finite_and_no_games_stays_at_the_mean():
    e = bt_fit(4, [0, 0, 1], [1, 2, 2], [1.0, 1.0, 1.0], [1, 1, 1])
    assert np.isfinite(e).all() and e[0] > e[1] > e[2]
    assert np.allclose(bt_fit(3, [], [], [], []), 1500)


def test_sparse_games_with_perfect_and_hopeless_teams_converge():
    """The fallback mode's shape: few opponents, 2 games a pairing, and some teams that won or lost everything."""
    for seed in range(5):
        r = np.random.default_rng(seed)
        n, k = 480, 10
        true = r.normal(1500, 300, n)
        true[:3], true[3:6] = 9000, -6000
        i = np.repeat(np.arange(n), k)
        j = np.concatenate([r.choice(np.delete(np.arange(n), a), k, replace=False) for a in range(n)])
        e = bt_fit(n, i, j, r.binomial(2, exact(true, i, j)) / 2, np.full(len(i), 2.0))
        assert np.isfinite(e).all()
        assert e[:3].min() > np.quantile(e, 0.9) and e[3:6].max() < np.quantile(e, 0.1)


def test_more_games_weigh_more():
    many = bt_fit(2, [0, 0], [1, 1], [1.0, 0.0], [9, 1])
    assert many[0] > bt_fit(2, [0, 0], [1, 1], [1.0, 0.0], [6, 4])[0] > 1500


def test_a_cycle_is_level():
    e = bt_fit(3, [0, 1, 2], [1, 2, 0], [0.8] * 3, [1] * 3)
    assert np.ptp(e) < 1e-6


def test_same_input_same_bits():
    r = np.random.default_rng(2)
    i, j = np.triu_indices(50, 1)
    s = r.random(len(i))
    assert bt_fit(50, i, j, s, np.ones(len(i))).tobytes() == bt_fit(50, i, j, s, np.ones(len(i))).tobytes()


def test_no_convergence_is_an_error():
    with pytest.raises(RuntimeError, match="converge"):
        bt_fit(3, [0, 1], [1, 2], [0.9, 0.9], [1, 1], max_steps=2)


def test_spearman():
    assert spearman([1, 2, 3, 4], [10, 20, 30, 40]) == pytest.approx(1)
    assert spearman([1, 2, 3, 4], [4, 3, 2, 1]) == pytest.approx(-1)
    assert spearman([1, 2, 3, 4, 5], [2, 1, 4, 3, 5]) == pytest.approx(0.8)
    assert spearman([1, 1, 2], [1, 1, 2]) == pytest.approx(1), "ties share their mean rank"
