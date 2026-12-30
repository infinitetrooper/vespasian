"""PPOConfig.value_loss and .value_weight: how a miss of the win chance is counted, and how much the judge's loss weighs. Left out,
the training is what it was, bit for bit."""
from __future__ import annotations

import pytest
import torch

from tests.phase5.test_net5_speed import _training_batch
from tests.phase5.test_plan_ahead5 import SEED as RSEED
from tests.phase5.test_plan_ahead5 import _repeat, _rollout
from vespasian.league import model_api
from vespasian.model5 import net
from vespasian.train import ppo, ppo5


@pytest.fixture(scope="module")
def tbatch(multi):
    return _training_batch(multi[1])


def _model():
    return model_api.build(model_api.tiny_config(), seed=5)


def _spread():
    return model_api.build({**model_api.tiny_config(), "win_bins": 51}, seed=5)


def _y(ro):
    return ro.actions, ro.old_logp, ro.advantages, ro.returns, ro.opp_label


def test_the_log_loss_is_zero_at_the_return_and_its_gradient_is_the_miss():
    score = torch.tensor([-30.0, -3.0, 0.0, 0.4, 5.0, 40.0], requires_grad=True)
    ret = torch.tensor([1.0, 0.2, 0.5, 0.0, 1.0, 0.0])
    ppo.value_log_loss(score, ret).sum().backward()
    assert torch.allclose(score.grad, torch.sigmoid(score.detach()) - ret, atol=1e-6)        # also where the chance rounds to 0 or 1
    p = torch.tensor([0.01, 0.3, 0.9])
    assert ppo.value_log_loss(torch.logit(p), p).abs().max() < 1e-6
    off = ppo.value_log_loss(torch.zeros(3), torch.tensor([0.0, 1.0, 1.0 + 1e-7]))           # a rounded return makes no NaN
    assert torch.allclose(off, torch.tensor(2.0).log())


def test_a_spreads_loss_is_zero_at_a_spread_with_the_returns_mean():
    ret = torch.tensor([0.0, 0.013, 0.5, 0.999, 1.0])
    at = ret * 50
    low = at.floor().clamp(max=49).long()
    near = torch.zeros(5, 51).scatter_(1, low[:, None], (1 - (at - low))[:, None]).scatter_(1, low[:, None] + 1, (at - low)[:, None])
    assert torch.allclose(near @ net.win_places(51, "cpu"), ret, atol=1e-6)
    score = near.clamp(min=1e-12).log().requires_grad_()
    loss = ppo.value_log_loss(score, ret)
    assert loss.abs().max() < 1e-4
    loss.sum().backward()
    assert score.grad.abs().max() < 1e-4 and ppo.value_log_loss(torch.zeros(5, 51), ret).min() > 3


def test_a_spreads_win_chance_and_size(tbatch):
    m = _spread()
    out = m(tbatch)
    assert out.value_score.shape == (len(tbatch), 51) and bool(((out.value > 0) & (out.value < 1)).all())
    assert torch.allclose(out.value, out.value_score.softmax(-1) @ torch.linspace(0, 1, 51))
    assert net.check_arch({"win_bins": 51}) - net.check_arch() == 50 * 225
    assert model_api.config_of(m)["win_bins"] == 51
    with pytest.raises(ValueError, match="win_bins"):
        model_api.build({**model_api.tiny_config(), "win_bins": 1}, seed=5)


@pytest.mark.parametrize("merge", [True, False])
def test_the_model_gives_the_score_of_its_win_chance(tbatch, monkeypatch, merge):
    monkeypatch.setattr(net, "MERGE_INPUTS", merge)
    out = _model()(tbatch)
    assert torch.equal(torch.sigmoid(out.value_score), out.value) and out.value_score.dtype == torch.float32


def test_both_trainers_count_it_the_same(tbatch):
    ro = _rollout(tbatch, RSEED)
    m = _model()
    grads = []
    for f, whole in ((ppo.ppo_losses, lambda p: ppo._total(p, 0.01, 3.0)[0]), (ppo5.lean_losses, lambda p: ppo5._lean_total(p, 0.01, 3.0))):
        m.zero_grad(set_to_none=True)
        parts = f(m(tbatch), *_y(ro), value_loss="log")
        whole(parts).backward()
        grads.append([*(p.detach() for p in parts), *(p.grad.clone() for p in m.parameters())])
    assert all(torch.equal(a, b) for a, b in zip(*grads, strict=True))


def test_the_settings_change_the_judges_loss_and_nothing_else(tbatch):
    ro = _rollout(tbatch, RSEED)
    m = _model()

    def grad(**kw):
        tr = ppo5.FastPPOTrainer(m, ppo.PPOConfig(batch_size=512, **kw), seed=9)
        m.zero_grad(set_to_none=True)
        total, parts = tr._loss_eager(tbatch, *_y(ro), 0.01)
        total.backward()
        return parts, torch.cat([p.grad.reshape(-1) for p in m.parameters()])

    base, g1 = grad()
    three, g3 = grad(value_weight=3.0)
    log, gl = grad(value_loss="log")
    log2, gl2 = grad(value_loss="log", value_weight=2.0)
    for other in (three, log, log2):
        assert all(torch.equal(a, b) for i, (a, b) in enumerate(zip(base, other)) if i != 2)
    assert torch.equal(three[2], base[2]) and not torch.equal(log[2], base[2])
    m.zero_grad(set_to_none=True)
    (m(tbatch).value - ro.returns).pow(2).mean().backward()
    judge = torch.cat([(p.grad if p.grad is not None else torch.zeros_like(p)).reshape(-1) for p in m.parameters()])
    assert torch.allclose(g3 - g1, 2 * judge, atol=2e-6)
    assert not torch.allclose(gl2, gl)


@pytest.mark.parametrize("bins", [False, True])
@pytest.mark.parametrize("kw", [{"value_loss": "log"}, {"value_loss": "log", "value_weight": 0.3, "keep": 0.5}, {"value_weight": 3.0}])
def test_the_judge_learns_the_results(tbatch, monkeypatch, kw, bins):
    """Updates run whole, and with nothing for the picker to learn the win chances come nearer to the returns."""
    monkeypatch.setattr(ppo5, "MINIBATCH", 48)
    ro = _rollout(_repeat(tbatch, 192, 4), RSEED)
    ro.advantages.zero_()
    m = _spread() if bins else _model()

    def miss():
        with torch.no_grad():
            return (m(ro.batch).value - ro.returns).pow(2).mean()

    before = miss()
    tr = ppo5.FastPPOTrainer(m, ppo.PPOConfig(lr=1e-3, batch_size=192, passes=1, **kw), seed=9)
    assert not any(tr.update(ro)["skipped"] for _ in range(12)) and miss() < before


@pytest.mark.parametrize("kw", [{"value_loss": "bins"}, {"value_weight": 0}, {"value_weight": float("nan")}, {"value_weight": True}])
def test_bad_settings_are_refused(kw):
    with pytest.raises(ValueError, match=next(iter(kw))):
        ppo.PPOConfig(**kw)
