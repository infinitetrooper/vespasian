"""PPOConfig.keep: learning from the share of a batch's decisions that teaches most (ppo.pick_rows). The draw keeps exactly as many
as asked, each with its own chance; the weighted losses are, on average over the draws, those of the whole batch; keep = 1 is the
training there was, bit for bit.
"""
from __future__ import annotations

import dataclasses

import pytest
import torch

from tests.phase5.test_net5_speed import _training_batch
from tests.phase5.test_plan_ahead5 import SEED as RSEED
from tests.phase5.test_plan_ahead5 import _repeat, _rollout, _train, same_training
from vespasian.league import model_api
from vespasian.train import ppo, ppo5

SEED = 56101


@pytest.fixture(scope="module")
def tbatch(multi):
    return _training_batch(multi[1])


def _gen(k=0):
    return torch.Generator().manual_seed(SEED + k)


def _scores(n):
    return torch.randn(n, generator=_gen()).abs() ** 3


# ------------------------------------------------------------------------------------------------ the draw
@pytest.mark.parametrize("n,m", [(8192, 4096), (8192, 2048), (1000, 512), (512, 511), (300, 300)])
def test_exactly_m_different_rows(n, m):
    for k in range(20):
        rows, weight = ppo.pick_rows(_scores(n), m, _gen(k))
        assert len(rows) == len(weight) == m and len(rows.unique()) == m and 0 <= int(rows.min()) and int(rows.max()) < n
        assert float(weight.min()) > 0 and float(weight.max()) <= m / n / ppo.KEEP_FLOOR + 1e-4


@pytest.mark.parametrize("scores", [torch.zeros(400), torch.ones(400), torch.cat([torch.zeros(399), torch.ones(1) * 1e6])])
def test_scores_without_a_shape(scores):
    rows, weight = ppo.pick_rows(scores, 200, _gen())
    assert len(rows.unique()) == 200 and torch.isfinite(weight).all()


def test_a_row_is_kept_as_often_as_its_weight_says_and_sums_come_out_right():
    n, m, draws = 400, 200, 4000
    s, x, count, est = _scores(n), torch.randn(n, generator=_gen(5)) + 1.0, torch.zeros(n), []
    w = torch.zeros(n)
    for k in range(draws):
        rows, weight = ppo.pick_rows(s, m, _gen(100 + k))
        count[rows] += 1
        w[rows] = weight
        est.append((weight * x[rows]).mean())
    p = m / n / w                                                               # each row's chance, by its weight
    assert (count / draws - p).abs().max() < 5 * 0.5 / draws ** 0.5
    est = torch.stack(est)
    assert abs(est.mean() - x.mean()) < 4 * est.std() / draws ** 0.5
    top = s.topk(40).indices
    assert (count[top] == draws).all()                                          # what teaches most is always there


def test_the_same_seed_draws_the_same_rows():
    a, b = ppo.pick_rows(_scores(900), 512, _gen(3)), ppo.pick_rows(_scores(900), 512, _gen(3))
    assert torch.equal(a[0], b[0]) and torch.equal(a[1], b[1])


# ------------------------------------------------------------------------------------------------ the losses and the training
def test_weights_of_one_change_nothing_and_others_are_means(tbatch):
    m = model_api.build(model_api.tiny_config(), seed=5)
    ro = _rollout(tbatch, SEED)
    y = (ro.actions, ro.old_logp, ro.advantages, ro.returns, ro.opp_label)
    with torch.no_grad():
        out = m(tbatch)
        plain = ppo5.lean_losses(out, *y)
        for a, b in zip(plain, ppo5.lean_losses(out, *y, torch.ones(len(tbatch)))):
            assert torch.allclose(a, b, atol=1e-6)
        w = torch.zeros(len(tbatch))
        w[1] = len(tbatch)                                                      # all the weight on one row: that row's losses
        one = m(tbatch.index(torch.tensor([1])))
        for a, b in zip(ppo5.lean_losses(one, *(t[1:2] for t in y))[:3], ppo5.lean_losses(out, *y, w)[:3]):
            assert torch.allclose(a, b, atol=1e-5)


def test_keeping_all_is_the_training_there_was(tbatch, monkeypatch):
    b = _repeat(tbatch, 96, 4)
    real = ppo5.pick_rows
    monkeypatch.setattr(ppo5, "pick_rows", lambda *a: pytest.fail("nothing to pick"))
    a = _train(b, monkeypatch)
    monkeypatch.setattr(ppo5, "pick_rows", real)
    same_training(a, _train(b, monkeypatch))


def _trainer(monkeypatch, n, **kw):
    monkeypatch.setattr(ppo5, "MINIBATCH", 48)
    m = model_api.build(model_api.tiny_config(), seed=5)
    return ppo5.FastPPOTrainer(m, ppo.PPOConfig(lr=3e-3, batch_size=n, passes=1, **kw), seed=9)


def _seen(monkeypatch, tr, ro):
    """The rows one update learns from, by their returns (all different here), and its statistics."""
    got, real = [], tr._step_loss
    monkeypatch.setattr(tr, "_step_loss", lambda mb, act, old, adv, ret, *a, **k: got.append((ret, k.get("weight"))) or
                        real(mb, act, old, adv, ret, *a, **k))
    return got, tr.update(ro)


@pytest.mark.parametrize("once", [True, False])
def test_an_update_learns_from_half_in_whole_steps(tbatch, monkeypatch, once):
    monkeypatch.setattr(ppo5, "INPUTS_ONCE", once)
    b = _repeat(tbatch, 480, 4)
    ro = _rollout(b, RSEED)
    ro.returns.copy_(torch.linspace(0, 1, 480))
    got, st = _seen(monkeypatch, _trainer(monkeypatch, 480, keep=0.5), ro)
    assert (st["samples"], st["minibatches"], st["skipped"]) == (240, 5, False)
    rows = torch.cat([g[0] for g in got])
    assert len(rows.unique()) == 240 and all(len(g[1]) == 48 for g in got)
    big = (ro.returns - ro.old_value).abs()
    assert big[torch.isin(ro.returns, rows)].mean() > big.mean()


def test_all_means_all_also_past_the_last_whole_step(tbatch, monkeypatch):
    p = _trainer(monkeypatch, 500).prepare(_rollout(_repeat(tbatch, 500, 4), RSEED))
    assert len(p.batch) == 500 and p.weight is None


@pytest.mark.parametrize("keep, steps", [(0.5, 5), (0.54, 5), (0.56, 6), (0.6, 6), (0.98, 10), (1.0, 10)])
def test_the_share_goes_to_the_nearest_whole_step(tbatch, monkeypatch, keep, steps):
    p = _trainer(monkeypatch, 480, keep=keep).prepare(_rollout(_repeat(tbatch, 480, 4), RSEED))
    assert len(p.batch) == steps * 48 and (p.weight is None) == (steps == 10)


def test_a_batch_too_small_for_a_step_is_kept_whole(tbatch, monkeypatch):
    b = _repeat(tbatch, 60, 4)
    assert _trainer(monkeypatch, 60, keep=0.5).update(_rollout(b, RSEED))["samples"] == 60


def test_the_average_gradient_is_the_whole_batchs(tbatch, monkeypatch):
    b = _repeat(tbatch, 192, 4)
    ro = _rollout(b, RSEED)
    m = model_api.build(model_api.tiny_config(), seed=5)
    adv = (ro.advantages - ro.advantages.mean()) / ro.advantages.std()
    score = adv.abs() * (1 - ro.old_logp.exp()) + (ro.returns - ro.old_value).abs()

    def grad(rows, weight=None):
        m.zero_grad(set_to_none=True)
        out = m(b.index(rows))
        parts = ppo5.lean_losses(out, *(t[rows] for t in (ro.actions, ro.old_logp, adv, ro.returns, ro.opp_label)), weight)
        (parts[0] - 0.01 * parts[1] + parts[2]).backward()                      # (the guess's mean is over its own weights)
        return torch.cat([p.grad.reshape(-1) for p in m.parameters() if p.grad is not None])

    whole = grad(torch.arange(192))
    draws = torch.stack([grad(*ppo.pick_rows(score, 96, _gen(k))) for k in range(48)])
    one, many = (draws[0] - whole).norm(), (draws.mean(0) - whole).norm()
    print("off from the whole batch's: one draw", float(one / whole.norm()), "the mean of 48", float(many / whole.norm()))
    assert many < 0.3 * one


def test_a_nan_is_still_seen(tbatch, monkeypatch):
    b = _repeat(tbatch, 480, 4)
    ro = _rollout(b, RSEED)
    ro.returns[17] = float("nan")
    assert _trainer(monkeypatch, 480, keep=0.5).update(ro)["skipped"]


def test_what_it_does_not_go_with(tbatch, monkeypatch):
    b = _repeat(tbatch, 480, 4)
    ro = _rollout(b, RSEED)
    monkeypatch.setattr(ppo5, "LEAN_LOSS", False)
    with pytest.raises(ValueError, match="keep"):
        _trainer(monkeypatch, 480, keep=0.5).update(ro)
    m = model_api.build(model_api.tiny_config(), seed=5)
    with pytest.raises(ValueError, match="keep"):
        ppo.PPOTrainer(m, dataclasses.replace(ppo.PPOConfig(), keep=0.5)).update(ro)
