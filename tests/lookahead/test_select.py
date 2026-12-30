"""LA0: from the table of win chances to the move (vespasian/lookahead/select.py, docs/think-ahead-plan.md 4.2). Written
before the code."""
from __future__ import annotations

import numpy as np
import pytest

from vespasian.lookahead import select

POLICY = np.array([0.02, 0.40, 0.08, 0.30, 0.20])               # over 5 legal options
CAND = np.array([1, 3, 4])                                      # the 3 favourites
SIGMA = np.array([0.5, 0.3, 0.2])
RPS = np.array([[0.5, 0.0, 1.0], [1.0, 0.5, 0.0], [0.0, 1.0, 0.5]])


def improved(table, rule="reweight", policy=POLICY, cand=CAND, sigma=SIGMA, **kw):
    p = select.improved(policy, cand, sigma, np.asarray(table), rule=rule, **kw)
    assert p.shape == (len(cand),) and p.dtype == np.float64
    assert (p >= 0).all() and abs(p.sum() - 1) < 1e-12
    return p


# ---------------------------------------------------------------------------------------------- reweight
def test_reweight_is_the_formula():
    table = np.array([[0.50, 0.60, 0.40], [0.55, 0.52, 0.61], [0.45, 0.70, 0.50]])
    want = POLICY[CAND] * np.exp(table @ SIGMA / 0.1)
    np.testing.assert_allclose(improved(table, temperature=0.1), want / want.sum(), rtol=1e-12)
    want = POLICY[CAND] * np.exp(table @ SIGMA / 0.03)
    np.testing.assert_allclose(improved(table), want / want.sum(), rtol=1e-12)          # 0.03 is the default


def test_reweight_on_equal_rows_gives_the_renormalised_policy():
    np.testing.assert_allclose(improved([[0.3, 0.6, 0.9]] * 3), POLICY[CAND] / POLICY[CAND].sum(), rtol=1e-12)


def test_reweight_gives_a_dominant_row_nearly_everything_at_a_low_temperature():
    p = improved([[0.4] * 3, [0.45] * 3, [0.6] * 3], temperature=0.005)
    assert p[2] > 0.999999


def test_reweight_follows_the_opponents_mix():
    table = [[1.0, 0.0, 0.0], [0.0, 1.0, 1.0], [0.0, 0.0, 0.0]]
    assert improved(table, sigma=np.array([0.9, 0.05, 0.05])).argmax() == 0
    assert improved(table, sigma=np.array([0.1, 0.45, 0.45])).argmax() == 1


def test_reweight_stands_the_extremes():
    """A certain loss against a certain win at the lowest temperature, and an option the policy gives nothing."""
    p = improved([[0.0] * 3, [1.0] * 3, [0.0] * 3], policy=np.array([0, 1 - 1e-30, 0, 1e-30, 0]), temperature=0.005)
    np.testing.assert_allclose(p, [0, 1, 0], atol=1e-12)
    with pytest.raises(ValueError, match="policy"):
        select.improved(np.array([1.0, 0, 0, 0, 0]), np.array([1, 2]), SIGMA, np.full((2, 3), 0.5))


# ---------------------------------------------------------------------------------------------- best reply
def test_best_reply_takes_the_highest_average():
    assert improved([[0.5] * 3, [0.4] * 3, [0.6] * 3], "best_reply").tolist() == [0, 0, 1]


def test_best_reply_breaks_ties_by_the_policy():
    # the averages of the last two rows are both 0.41; as floating-point sums they may differ in the last digit
    table = [[0.2] * 3, [0.1, 0.8, 0.6], [0.41] * 3]
    assert improved(table, "best_reply").tolist() == [0, 1, 0]
    cand = np.array([4, 3, 1])
    assert improved([[0.41] * 3, [0.1, 0.8, 0.6], [0.2] * 3], "best_reply", cand=cand).tolist() == [0, 1, 0]
    assert improved([[0.5] * 3] * 3, "best_reply", cand=cand).tolist() == [0, 0, 1]


# ---------------------------------------------------------------------------------------------- equilibrium
def test_equilibrium_of_rock_paper_scissors_is_thirds():
    np.testing.assert_allclose(improved(RPS, "equilibrium"), [1 / 3] * 3, atol=0.01)


def test_equilibrium_finds_a_mix_away_from_the_uniform_start():
    # rows (0.8, 0.3) and (0.2, 0.6): the mix that makes both columns equal is 4/9, 5/9
    p = improved([[0.8, 0.3], [0.2, 0.6]], "equilibrium", cand=np.array([1, 3]), sigma=np.array([0.5, 0.5]))
    np.testing.assert_allclose(p, [4 / 9, 5 / 9], atol=0.01)


def test_equilibrium_can_hardly_be_exploited():
    """On random tables of every size: solved from both seats, what I can lose and what the opponent can lose meet."""
    rng = np.random.default_rng(6)
    solve = lambda t: improved(t, "equilibrium", policy=np.ones(len(t)), cand=np.arange(len(t)),  # noqa: E731
                               sigma=np.full(t.shape[1], 1 / t.shape[1]))
    for _ in range(100):
        table = rng.random((int(rng.integers(2, 13)), int(rng.integers(1, 7))))
        mine, theirs = solve(table), solve(1 - table.T)
        assert -1e-9 < (table @ theirs).max() - (mine @ table).min() < 0.01


def test_equilibrium_gives_a_dominant_row():
    p = improved([[0.4, 0.5, 0.3], [0.6, 0.7, 0.5], [0.2, 0.3, 0.1]], "equilibrium")
    np.testing.assert_allclose(p, [0, 1, 0], atol=0.01)


def test_equilibrium_does_not_use_the_predicted_mix():
    a = improved(RPS, "equilibrium", sigma=np.array([1.0, 0, 0]))
    assert (a == improved(RPS, "equilibrium")).all()


# ---------------------------------------------------------------------------------------------- shapes and refusals
def test_what_does_not_fit_is_refused():
    ok = np.full((3, 3), 0.5)
    with pytest.raises(ValueError, match="rule"):
        improved(ok, "minmax")
    for table in (np.full((2, 3), 0.5), np.full((3, 2), 0.5), np.where(np.eye(3) > 0, np.nan, 0.5), ok + 0.6):
        with pytest.raises(ValueError, match="table"):
            improved(table)
    with pytest.raises(ValueError, match="sigma"):
        improved(ok, sigma=np.array([0.5, 0.1, 0.1]))
    with pytest.raises(ValueError, match="temperature"):
        improved(ok, temperature=0)


def test_float32_and_lists_are_taken():
    table = np.random.default_rng(3).random((3, 3))
    a = improved(table)
    b = select.improved(POLICY.astype(np.float32).tolist(), CAND.tolist(), SIGMA.astype(np.float32),
                        table.astype(np.float32))
    np.testing.assert_allclose(a, b, rtol=1e-4)


# ---------------------------------------------------------------------------------------------- choose
def test_choose_never_leaves_the_candidates():
    rng = np.random.default_rng(1)
    for mode in ("trimmed", "top", "train"):
        for _ in range(500):
            n = int(rng.integers(2, 80))
            policy = rng.dirichlet(np.full(n, 0.2))
            cand = rng.permutation(n)[:int(rng.integers(1, min(n, 12) + 1))]
            probs = rng.dirichlet(np.full(len(cand), 0.3))
            got = select.choose(policy, cand, probs, mode, rng)
            assert type(got) is int and got in cand
            assert probs[list(cand).index(got)] > 0


def test_choose_draws_as_the_mode_says():
    rng = np.random.default_rng(2)
    probs = np.array([0.03, 0.80, 0.17])                         # 0.03 is under 5% of 0.80
    draw = lambda mode: np.array([[select.choose(POLICY, CAND, probs, mode, rng) == c for c in CAND]  # noqa: E731
                                  for _ in range(20_000)]).mean(0)
    np.testing.assert_allclose(draw("train"), probs, atol=0.015)
    np.testing.assert_allclose(draw("trimmed"), [0, 0.80 / 0.97, 0.17 / 0.97], atol=0.015)
    assert draw("trimmed")[0] == 0 and draw("top").tolist() == [0, 1, 0]
    with pytest.raises(ValueError, match="mode"):
        select.choose(POLICY, CAND, probs, "best", rng)


def test_choose_trims_exactly_as_the_models_sampling_does():
    import torch

    from vespasian.model import sampling

    for d in [*sampling.fixed_distributions(), torch.tensor([0.80, 0.04, 0.16], dtype=torch.float64)]:
        np.testing.assert_allclose(select.trimmed(d.numpy()), sampling.trimmed(d).numpy(), rtol=1e-12, atol=0)


def test_choose_top_breaks_ties_by_the_policy():
    assert select.choose(POLICY, [4, 3, 1], [0.4, 0.2, 0.4], "top", None) == 1


def test_choose_is_the_same_for_the_same_seed():
    draws = [[select.choose(POLICY, CAND, [0.3, 0.3, 0.4], "train", rng) for _ in range(50)]
             for rng in (np.random.default_rng(9), np.random.default_rng(9))]
    assert draws[0] == draws[1] and len(set(draws[0])) == 3


# ---------------------------------------------------------------------------------------------- worlds and the target
def test_average_worlds_is_the_mean_of_each_worlds_averages():
    tables = [np.array([[0.2, 0.4], [0.6, 0.8]]), np.array([[0.5, 0.1, 0.9], [0.3, 0.3, 0.3]])]
    sigmas = [np.array([0.5, 0.5]), np.array([0.2, 0.3, 0.5])]          # the opponent's options may differ by world
    np.testing.assert_allclose(select.average_worlds(tables, sigmas), [(0.3 + 0.58) / 2, (0.7 + 0.3) / 2])
    np.testing.assert_allclose(select.average_worlds(tables[:1], sigmas[:1]), tables[0] @ sigmas[0])
    for t, s in (([], []), (tables, sigmas[:1]), ([tables[0], RPS], [sigmas[0], SIGMA])):
        with pytest.raises(ValueError, match="world"):
            select.average_worlds(t, s)


def test_averaged_worlds_go_through_improved_as_one_column():
    table = np.random.default_rng(4).random((3, 3))
    q = select.average_worlds([table, table], [SIGMA, SIGMA])
    np.testing.assert_allclose(improved(q[:, None], sigma=np.ones(1)), improved(table), rtol=1e-12)


def test_target_round_trip():
    probs = improved(np.random.default_rng(5).random((3, 3)), temperature=1.0)
    idx, p = select.target(CAND, probs)
    assert (idx.dtype, p.dtype) == (np.int16, np.float32) and idx.shape == p.shape == (3,)
    assert idx.tolist() == CAND.tolist()
    np.testing.assert_allclose(p, probs, rtol=1e-6)
    np.testing.assert_allclose(p.sum(), 1, atol=1e-6)
    with pytest.raises(ValueError, match="target"):
        select.target(CAND, probs[:2])


# ---------------------------------------------------------------------------------------------- an opponent that looks ahead too
def test_foreseen_at_share_0_is_the_opponents_own_mix():
    np.testing.assert_allclose(select.foreseen(POLICY, CAND, SIGMA, RPS, 0), SIGMA, rtol=1e-12)


def test_foreseen_is_the_formula():
    table = np.array([[0.50, 0.60, 0.40], [0.55, 0.52, 0.61], [0.45, 0.70, 0.50]])
    mine = POLICY[CAND] / POLICY[CAND].sum()
    theirs = SIGMA * np.exp(-(mine @ table) / select.OPP_TEMPERATURE)
    np.testing.assert_allclose(select.foreseen(POLICY, CAND, SIGMA, table, 1), theirs / theirs.sum(), rtol=1e-12)
    np.testing.assert_allclose(select.foreseen(POLICY, CAND, SIGMA, table, 0.25), 0.25 * theirs / theirs.sum() + 0.75 * SIGMA, rtol=1e-12)


def test_foreseen_leaves_out_what_my_policy_never_plays():
    policy = np.array([0.0, 0.97, 0.0, 0.02, 0.01])             # the last two are under 5% of the favourite
    table = np.array([[0.9, 0.1, 0.5], [0.0, 1.0, 0.5], [0.0, 1.0, 0.5]])
    y = select.foreseen(policy, CAND, np.full(3, 1 / 3), table, 1)
    np.testing.assert_allclose(y, np.exp(-table[0] / 0.03) / np.exp(-table[0] / 0.03).sum(), rtol=1e-9)


# ---------------------------------------------------------------------------------------------- the turn as a game
def test_solved_leaves_equal_rows_at_the_policy():
    np.testing.assert_allclose(select.solved(POLICY, CAND, [SIGMA], [np.full((3, 3), 0.4)], 0.03), POLICY[CAND] / POLICY[CAND].sum(), rtol=1e-9)


def test_solved_mixes_on_rock_paper_scissors():
    even = np.array([0.0, 1, 0, 1, 1]) / 3
    p = select.solved(even, CAND, [np.full(3, 1 / 3)] * 2, [RPS, RPS], 0.03)
    np.testing.assert_allclose(p, 1 / 3, atol=1e-6)


def test_solved_is_where_neither_side_wants_to_move():
    rng = np.random.default_rng(1)
    for _ in range(20):
        tables = [rng.random((3, 4)) * 0.3 + 0.3 for _ in range(3)]
        sigmas = [rng.dirichlet(np.ones(4)) for _ in range(3)]
        x = select.solved(POLICY, CAND, sigmas, tables, 0.05)
        q = np.zeros(3)
        for s, t in zip(sigmas, tables):
            y = s * np.exp(-(x @ t) / select.OPP_TEMPERATURE)
            q += t @ (y / y.sum()) / 3
        want = POLICY[CAND] * np.exp(q / 0.05)
        np.testing.assert_allclose(x, want / want.sum(), atol=0.02)
