"""LA6: the extra loss of advice mode (vespasian/train/ppo.py advice_loss) and what it leaves alone in both trainers."""
from __future__ import annotations

import copy
import math

import numpy as np
import pytest
import torch

from vespasian.model5.layout import LA_WIDTH
from vespasian.train import ppo, ppo5
from vespasian.train.ppo import PPOConfig, PPOTrainer, advice_loss
from vespasian.train.ppo5 import FastPPOTrainer

SEED = 60601
INF = float("inf")


def arrays(rows):
    """[None or (indices, probabilities)] -> the rollout's two tensors."""
    from vespasian.selfplay.learner import advice_tensors

    return advice_tensors(rows)


def kl(t, q):
    return sum(a * math.log(a / b) for a, b in zip(t, q) if a > 0)


# ------------------------------------------------------------------------------------------------ the loss alone
def test_the_loss_by_hand():
    logits = torch.tensor([[1.0, 0.0, 2.0, -1.0, -INF], [0.3, 0.1, -INF, -INF, -INF], [0.0, 0.5, 1.0, 0.0, 2.0]])
    idx, p = arrays([([2, 0], [0.25, 0.75]), None, ([1, 4, 2], [0.0, 0.9, 0.1])])
    a = np.exp([2.0, 1.0]) / np.exp([2.0, 1.0]).sum()
    b = np.exp([0.5, 2.0, 1.0]) / np.exp([0.5, 2.0, 1.0]).sum()
    want = kl([0.25, 0.75], a), kl([0.0, 0.9, 0.1], b)
    each = ppo.advice_kl(logits, idx, p)
    assert each.tolist() == [pytest.approx(want[0], abs=1e-6), 0.0, pytest.approx(want[1], abs=1e-6)]
    assert float(advice_loss(logits, idx, p, 2.0)) == pytest.approx(sum(want) / 2, abs=1e-6)
    assert float(advice_loss(logits, idx, p, 8.0)) == pytest.approx(sum(want) / 8, abs=1e-6)


def test_the_gradient_is_policy_minus_target_and_nothing_outside_the_candidates_is_pushed():
    logits = torch.tensor([[1.0, 0.0, 2.0, -1.0, -INF], [0.3, 0.1, 0.0, -INF, -INF]], requires_grad=True)
    idx, p = arrays([([2, 0], [0.25, 0.75]), None])
    advice_loss(logits, idx, p, 1.0).backward()
    q = torch.softmax(torch.tensor([2.0, 1.0]), 0)
    g = logits.grad
    assert torch.allclose(g[0, [2, 0]], q - torch.tensor([0.25, 0.75]), atol=1e-6)
    assert g[0, [1, 3, 4]].tolist() == [0, 0, 0]                         # exactly
    assert g[1].tolist() == [0] * 5                                      # a row without a target: exactly nothing


def test_a_target_equal_to_the_policy_does_not_pull():
    logits = torch.tensor([[1.0, 0.0, 2.0, -1.0]], requires_grad=True)
    idx, p = arrays([([0, 2, 3], torch.softmax(torch.tensor([1.0, 2.0, -1.0]), 0).numpy())])
    loss = advice_loss(logits, idx, p, 1.0)
    loss.backward()
    assert abs(loss.item()) < 1e-6 and float(logits.grad.abs().max()) < 1e-6


def test_extreme_logits_and_targets_stay_finite():
    logits = torch.tensor([[80.0, -80.0, 0.0, -INF], [0.0, 0.0, 0.0, 0.0]], requires_grad=True)
    idx, p = arrays([([1, 0], [1.0, 0.0]), None])
    loss = advice_loss(logits, idx, p, 1.0)
    loss.backward()
    assert loss.item() == pytest.approx(160, rel=1e-5) and torch.isfinite(logits.grad).all()


# ------------------------------------------------------------------------------------------------ in the trainers
def _rollout(n, seed, advise=()):
    """Positions of random legal counts; rows of `advise` get a target that puts 0.9 on the worst of three options."""
    from tests.phase5.test_ppo5 import _rollout as plain

    ro = plain(n, seed)
    if len(advise):
        legal = ro.batch.opt_mask.sum(-1)
        rows = [None] * n
        for i in advise:
            k = min(3, int(legal[i]))
            if k >= 2:
                rows[i] = (list(range(k)), [0.9] + [0.1 / (k - 1)] * (k - 1))
        ro.la = arrays(rows)
    return ro


def _trainer(T, seed=SEED, **cfg):
    from vespasian.model.net import ThinNet

    torch.manual_seed(seed)
    m = ThinNet(width=32)
    return m, T(m, PPOConfig(lr=3e-4, batch_size=1024, **cfg), seed=seed)


@pytest.mark.parametrize("T", [PPOTrainer, FastPPOTrainer])
def test_no_targets_is_todays_update_to_the_bit(T):
    a, ta = _trainer(T)
    b, tb = _trainer(T)
    ro = _rollout(1024, SEED)
    none = copy.deepcopy(ro)
    none.la = arrays([None] * 1024)                                      # advice is on, no row got any
    sa, sb = ta.update(ro, measure_share=True), tb.update(none, measure_share=True)
    assert all(torch.equal(x, y) for x, y in zip(a.state_dict().values(), b.state_dict().values()))
    assert {k: sb[k] for k in sa} == sa and set(sb) - set(sa) == {"la"} and sb["la"]["rows"] == 0


@pytest.mark.parametrize("T", [PPOTrainer, FastPPOTrainer])
def test_weight_0_reports_and_trains_nothing(T):
    a, ta = _trainer(T)
    b, tb = _trainer(T)
    tb.advice_weight = 0.0
    sa, sb = ta.update(_rollout(1024, SEED)), tb.update(_rollout(1024, SEED, range(0, 1024, 5)))
    assert all(torch.equal(x, y) for x, y in zip(a.state_dict().values(), b.state_dict().values()))
    assert sb["la"]["rows"] > 100 and sb["la"]["loss"] > 0.5 and sb["policy_loss"] == sa["policy_loss"]
    assert sb["la"]["approx_kl_all"] == sa["approx_kl"]


@pytest.mark.parametrize("switch", [(True, True), (False, False)])
def test_fast_and_reference_agree_with_targets(switch, monkeypatch):
    monkeypatch.setattr(ppo5, "PLAN_AHEAD", switch[0])
    monkeypatch.setattr(ppo5, "DEFER_STATS", switch[1])
    a, ta = _trainer(PPOTrainer)
    b, tb = _trainer(FastPPOTrainer)
    for k in range(2):
        ro = _rollout(1024, SEED + k, range(k, 1024, 4))
        sa, sb = ta.update(copy.deepcopy(ro)), tb.update(copy.deepcopy(ro))
        for key in ("policy_loss", "approx_kl", "grad_norm"):
            assert sb[key] == pytest.approx(sa[key], rel=1e-5, abs=1e-6), key
        for key, v in sa["la"].items():
            assert sb["la"][key] == (v if v is None else pytest.approx(v, rel=1e-5, abs=1e-6)), key
    assert max(float((x - y).abs().max()) for x, y in zip(a.parameters(), b.parameters())) <= 1e-6


def test_the_advice_is_learned_and_measured():
    m, t = _trainer(FastPPOTrainer)
    ro = _rollout(512, SEED, range(0, 512, 4))
    got = [t.update(copy.deepcopy(ro)) for _ in range(41)]
    la = [s["la"] for s in got]
    assert la[-1]["loss"] < 0.7 * la[0]["loss"] and la[-1]["differs"] < la[0]["differs"]
    assert la[0]["grad_share"] is not None and 0 < la[0]["grad_share"] < 1
    assert [x["grad_share"] is None for x in la[1:10]] == [True] * 9 and la[10]["grad_share"] is not None
    assert got[0]["grad_share"] is None                                  # the prediction's own share is another number


def test_the_learning_rate_rule_reads_the_rows_without_advice():
    """A hard pull on a few rows moves them far; the rule must see how far the rest of the policy moved."""
    kw = dict(lr_schedule="adaptive", target_kl=0.01, lr_min=1e-6, lr_max=1e-3)
    _, t = _trainer(FastPPOTrainer, **kw)
    t.advice_weight = 5.0
    for _ in range(3):
        s = t.update(_rollout(1024, SEED, range(0, 1024, 20)))
    la = s["la"]
    n, k = 1024, la["rows"]
    # the three figures fit together: all rows = the advised and the others, by their numbers
    assert la["approx_kl_all"] == pytest.approx((la["approx_kl_advised"] * k + s["approx_kl"] * (n - k)) / n, rel=1e-3)
    assert s["lr_next"] == ppo.next_lr(s["lr"], s["approx_kl"], t.cfg)[0]
    # with most rows advised the others are too few and of other kinds (previews, switches): all rows count
    s = t.update(_rollout(1024, SEED, range(0, 1000)))
    assert s["approx_kl"] == s["la"]["approx_kl_all"]


def test_every_advised_row_of_an_update_weighs_the_same():
    """The sum is divided by the update's mean number of advised rows a minibatch, not by each minibatch's own, and a
    handful of rows never carries the whole weight."""
    idx, _ = arrays([([0, 1], [0.5, 0.5]) if i < 60 else None for i in range(1024)])
    assert ppo.advice_rows_per_minibatch(idx) == (60, 30.0)
    idx, _ = arrays([([0, 1], [0.5, 0.5]) if i < 3 else None for i in range(1024)])
    assert ppo.advice_rows_per_minibatch(idx) == (3, pytest.approx(ppo.ADVICE_MIN_SHARE * 512))
    idx, _ = arrays([None] * 1024)
    assert ppo.advice_rows_per_minibatch(idx)[0] == 0


def test_a_bad_target_is_undone_by_the_guard():
    m, t = _trainer(FastPPOTrainer)
    before = copy.deepcopy(m.state_dict())
    ro = _rollout(1024, SEED, range(0, 1024, 4))
    ro.la[1][0, 0] = float("nan")
    s = t.update(ro)
    assert s["skipped"] and all(torch.equal(before[k], v) for k, v in m.state_dict().items())


def test_the_width_fits_the_settings():
    from vespasian.lookahead import settings

    settings.check({"train": {"my_width": LA_WIDTH}})
    with pytest.raises(ValueError):
        settings.check({"train": {"my_width": LA_WIDTH + 1}})
