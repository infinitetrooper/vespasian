"""PPOConfig.side_share: the decisions that keep leaves out still train the two side heads, the opponent guess and the win estimate, by
a forward pass alone. With all of them the side heads' step is the whole batch's to rounding, whatever the draw; the rest of the
network's step is keep's own, bit for bit; without keep, or at 0, nothing changes.
"""
from __future__ import annotations

import pytest
import torch

from tests.phase5.test_keep5 import RSEED, _rollout, _repeat, _trainer, tbatch  # noqa: F401
from vespasian.model5 import net
from vespasian.train import ppo, ppo5

SIDE = ("value_head.", "pred_turn.", "pred_preview.")


def _steps(monkeypatch, n, b, seed=RSEED, bad=None, **kw):
    """The gradient of each step of one update {weight's name: tensor}, and the update's statistics. The steps change no weight."""
    tr, got = _trainer(monkeypatch, n, **kw), []
    names = [k for k, p in tr.model.named_parameters() if p.requires_grad]

    def step(params, opt, *a):
        got.append({k: p.grad.clone() for k, p in zip(names, params) if p.grad is not None})
        return torch.zeros(())
    monkeypatch.setattr(ppo5, "_clip_and_step", step)
    ro = _rollout(b, seed)
    if bad is not None:
        bad(tr, ro)
    return got, tr.update(ro)


def _whole(monkeypatch, b, value_weight=1.0):
    """The gradient of the mean losses over all of b at once."""
    n = len(b)
    monkeypatch.setattr(ppo5, "MINIBATCH", n)
    tr = ppo5.FastPPOTrainer(_trainer(monkeypatch, n).model, ppo.PPOConfig(batch_size=n, passes=1))
    ro = _rollout(b, RSEED)
    adv = (ro.advantages - ro.advantages.mean()) / (ro.advantages.std(unbiased=False) + ppo.ADV_EPS)
    out = tr.model(b)
    ppo5._lean_total(ppo5.lean_losses(out, ro.actions, ro.old_logp, adv, ro.returns, ro.opp_label), 0.01, value_weight).backward()
    return {k: p.grad for k, p in tr.model.named_parameters() if p.grad is not None}


def _off(a, b, side):
    x, y = (torch.cat([g[k].reshape(-1) for k in sorted(g) if k.startswith(SIDE) == side]) for g in (a, b))
    return float((x - y).norm() / y.norm())


@pytest.mark.parametrize("fast, more", [(False, {}), (True, {}), (True, {"value_weight": 3.0})])
def test_with_all_of_them_the_side_heads_step_is_the_whole_batchs(tbatch, monkeypatch, fast, more):  # noqa: F811
    monkeypatch.setattr(net, "FAST_GPU", fast)
    b = _repeat(tbatch, 96, 4)
    want = _whole(monkeypatch, b, **more)
    (plain,), _ = _steps(monkeypatch, 96, b, keep=0.5, **more)
    (got,), st = _steps(monkeypatch, 96, b, keep=0.5, side_share=1.0, **more)
    assert not st["skipped"] and set(got) == set(plain)
    print("side heads off from the whole batch's: with", _off(got, want, True), "without", _off(plain, want, True))
    assert _off(got, want, True) < 1e-4 and _off(plain, want, True) > 0.02
    assert all(torch.equal(got[k], plain[k]) for k in got if not k.startswith(SIDE))


def test_a_share_of_them_is_the_whole_batchs_on_average(tbatch, monkeypatch):  # noqa: F811
    b = _repeat(tbatch, 192, 4)
    monkeypatch.setattr(ppo5, "MINIBATCH", 48)
    want, draws = _whole(monkeypatch, b), []
    for k in range(32):
        tr = _trainer(monkeypatch, 192, keep=0.5, side_share=0.5)
        tr.gen.manual_seed(k)
        p = tr.prepare(_rollout(b, RSEED))
        assert (p.side.size, p.side.ratio, len(p.side.ret)) == (24, 2.0, 48)
        got = []
        monkeypatch.setattr(ppo5, "_clip_and_step", lambda params, *a: got.append([q.grad.clone() for q in params]) or torch.zeros(()))
        assert not tr.update(p)["skipped"]
        names = [n for n, q in tr.model.named_parameters() if q.requires_grad]
        draws += [dict(zip(names, g)) for g in got]
    mean = {k: torch.stack([d[k] for d in draws]).mean(0) for k in draws[0]}
    one = sum(_off(d, want, True) for d in draws) / len(draws)
    print("one step", one, "the mean of", len(draws), _off(mean, want, True))
    assert _off(mean, want, True) < 0.35 * one


def test_weights_make_every_decision_count_the_same():
    gen = torch.Generator().manual_seed(1)
    weight, label, other = torch.rand(64, generator=gen) * 3, torch.randint(-1, 4, (64,), generator=gen), torch.randint(-1, 4, (64,), generator=gen)
    kept, left = ppo5.side_weights(weight, label, other, 1.0)
    has = (label >= 0).float()
    assert torch.allclose(kept[0] + weight / 64, torch.full((64,), 1 / 128)) and torch.allclose(left[0], torch.full((64,), 1 / 128))
    n = float(has.sum() + (other >= 0).sum())
    assert torch.allclose(kept[1] + has * weight / (has * weight).sum(), has / n, atol=1e-7) and torch.allclose(left[1], (other >= 0) / n)
    none = ppo5.side_weights(weight, torch.full((64,), -1), torch.full((9,), -1), 2.0)
    assert not none[0][1].any() and not none[1][1].any()


def test_without_keep_or_at_none_nothing_changes(tbatch, monkeypatch):  # noqa: F811
    b = _repeat(tbatch, 192, 4)
    for a, c in (({}, {"side_share": 1.0}), ({"keep": 0.5}, {"keep": 0.5, "side_share": 0.0})):
        weights = []
        for kw in (a, c):
            tr = _trainer(monkeypatch, 192, **kw)
            tr.update(_rollout(b, RSEED))
            weights.append(tr.model.state_dict())
        assert all(torch.equal(weights[0][k], weights[1][k]) for k in weights[0])


def test_it_learns_and_a_number_gone_bad_is_seen(tbatch, monkeypatch):  # noqa: F811
    b = _repeat(tbatch, 480, 4)
    tr = _trainer(monkeypatch, 480, keep=0.5, side_share=1.0, accumulate=1)
    first = [tr.update(_rollout(b, RSEED)) for _ in range(6)]
    assert not any(s["skipped"] for s in first) and first[-1]["value_loss"] < first[0]["value_loss"]
    before = {k: v.clone() for k, v in tr.model.state_dict().items()}
    p = tr.prepare(_rollout(b, RSEED))
    p.side.ret[3] = float("nan")
    assert tr.update(p)["skipped"] and all(torch.equal(v, before[k]) for k, v in tr.model.state_dict().items())


def test_what_it_needs(tbatch, monkeypatch):  # noqa: F811
    monkeypatch.setattr(ppo5, "INPUTS_ONCE", False)
    with pytest.raises(ValueError, match="side_share"):
        _trainer(monkeypatch, 480, keep=0.5, side_share=1.0).update(_rollout(_repeat(tbatch, 480, 4), RSEED))
