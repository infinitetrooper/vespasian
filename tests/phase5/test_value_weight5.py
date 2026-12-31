"""PPOConfig.value_weight: how much the judge's loss weighs. Left out, the training is what it was, bit for bit (test_ppo5)."""
from __future__ import annotations

import pytest
import torch

from tests.phase5.test_net5_speed import _training_batch
from tests.phase5.test_plan_ahead5 import SEED as RSEED
from tests.phase5.test_plan_ahead5 import _rollout
from vespasian.league import model_api
from vespasian.train import ppo, ppo5


def test_the_weight_multiplies_the_judges_loss_and_nothing_else(multi):
    b = _training_batch(multi[1])
    ro = _rollout(b, RSEED)
    m = model_api.build(model_api.tiny_config(), seed=5)
    y = (ro.actions, ro.old_logp, ro.advantages, ro.returns, ro.opp_label)

    def grad(trainer, **kw):
        tr = trainer(m, ppo.PPOConfig(batch_size=512, **kw), seed=9)
        m.zero_grad(set_to_none=True)
        total, parts = tr._loss_eager(b, *y, 0.01)
        total.backward()
        return parts, torch.cat([p.grad.reshape(-1) for p in m.parameters()])

    one, g1 = grad(ppo5.FastPPOTrainer)
    three, g3 = grad(ppo5.FastPPOTrainer, value_weight=3)
    plain, p3 = grad(ppo.PPOTrainer, value_weight=3)
    assert all(torch.equal(x, y) for x, y in zip(one, three)) and torch.equal(g3, p3)
    m.zero_grad(set_to_none=True)
    (m(b).value - ro.returns).pow(2).mean().backward()
    judge = torch.cat([(p.grad if p.grad is not None else torch.zeros_like(p)).reshape(-1) for p in m.parameters()])
    assert judge.abs().max() > 1e-3 and torch.allclose(g3 - g1, 2 * judge, atol=2e-6)


@pytest.mark.parametrize("bad", [0, -1, float("nan"), float("inf"), True, None])
def test_a_bad_weight_is_refused(bad):
    with pytest.raises(ValueError, match="value_weight"):
        ppo.PPOConfig(value_weight=bad)
