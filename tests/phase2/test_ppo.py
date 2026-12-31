"""The real PPO trainer (checks 2.2a, 2.2b; health guard used by 2.7a) [B5, C2].

Contract (vespasian/train/ppo.py):
  constants PPO_PASSES = 2 (asserted equal to vespasian.config.FROZEN["ppo_passes"] when a trainer is made),
            CLIP = 0.2, POLICY_WEIGHT = 1.0, VALUE_WEIGHT = 1.0, PRED_WEIGHT = 0.1, MINIBATCH = 512
  gae(values, reward, lam) -> (advantages, returns) for one side's decisions in one game, in order, with the
      discount fixed at 1 (there is no discount argument) and the game's result (win 1, loss 0, draw 0.5)
      as the only reward, at the end; the value after the last decision is 0 (the game is over).
  PPOConfig(lr=3e-4, entropy_coef=0.01, batch_size=8192, gae_lambda=0.95): the trainer's menu knobs only;
      frozen dataclass; no discount and no passes field (passing one is a TypeError).
  Rollout(batch, actions, old_logp, old_value, advantages, returns, opp_label): batch is any object with
      __len__, index(idx) and to(device); opp_label -1 = no label (left out of the prediction loss).
  PPOTrainer(model, cfg, device="cpu", amp=False, compile=False); trainer.update(rollout, measure_share=False)
      -> stats {"passes", "minibatches", "optimizer_steps", "policy_loss", "pred_loss",
                "entropy", "pred_acc", "nonfinite", "skipped", "grad_share" (None unless measured)}
      Exactly PPO_PASSES passes; in each pass every sample is in exactly one minibatch of at most MINIBATCH;
      the model is called once per minibatch (and, only when measure_share=True, once more to measure the
      gradient share). A non-finite loss or gradient skips the whole update (parameters unchanged) and is
      counted in "nonfinite".
"""
from __future__ import annotations

import dataclasses
import inspect
import math
from collections import Counter
from types import SimpleNamespace

import pytest
import torch

# Five hand-computed cases: (values, final reward, lambda, expected advantages, expected returns).
# delta_t = V(t+1) - V(t) (no reward before the end, discount 1), delta_last = reward - V(last);
# A_t = delta_t + lambda * A_(t+1); return_t = A_t + V(t).
CASES = [
    ([0.4], 1.0, 0.95, [0.6], [1.0]),                                                       # one decision, win
    ([0.5, 0.6, 0.7], 0.0, 0.95, [-0.43675, -0.565, -0.7], [0.06325, 0.035, 0.0]),          # loss
    ([0.5, 0.5], 0.5, 0.95, [0.0, 0.0], [0.5, 0.5]),                                        # draw scored 0.5 [C2]
    ([0.2, 0.9], 1.0, 1.0, [0.8, 0.1], [1.0, 1.0]),                                         # lambda 1: Monte Carlo
    ([0.3, 0.8, 0.1], 1.0, 0.0, [0.5, -0.7, 0.9], [0.8, 0.1, 1.0]),                         # lambda 0: one-step
]


@pytest.mark.parametrize("values,reward,lam,adv,ret", CASES)
def test_advantages_match_hand_computed_values(values, reward, lam, adv, ret):
    """Check 2.2a: five small cases, to 1e-6, discount 1, draw 0.5."""
    from vespasian.train.ppo import gae

    a, r = gae(values, reward, lam)
    assert len(a) == len(values) == len(r)
    for x, y in zip(a, adv):
        assert abs(float(x) - y) <= 1e-6
    for x, y in zip(r, ret):
        assert abs(float(x) - y) <= 1e-6


def test_there_is_no_discount_setting_anywhere():
    """Check 2.2a: the run configuration has no discount setting (asserted) [C2]."""
    from vespasian.config import FrozenSettingError, run_config
    from vespasian.train.ppo import PPOConfig, gae

    params = set(inspect.signature(gae).parameters)
    names = {f.name for f in dataclasses.fields(PPOConfig)}
    for bad in ("gamma", "discount"):
        assert bad not in params and bad not in names
        with pytest.raises(TypeError):
            PPOConfig(**{bad: 0.99})
        with pytest.raises(FrozenSettingError):
            run_config(**{bad: 1.0})


def test_config_holds_only_the_trainer_knobs():
    from vespasian.train.ppo import PPOConfig

    # lr_schedule..lr_max: the adaptive learning rate (user decision 2026-12-22); the default is the fixed rate
    # accumulate: minibatches per optimiser step; passes: 2 unless a model's settings say 1. The defaults are as before both
    assert {f.name for f in dataclasses.fields(PPOConfig)} == {"lr", "entropy_coef", "batch_size", "gae_lambda",
                                                             "lr_schedule", "target_kl", "lr_min", "lr_max", "accumulate",
                                                             "passes", "keep", "side_share", "minibatch", "value_lambda", "value_weight"}
    c = PPOConfig()
    assert (c.lr, c.entropy_coef, c.batch_size, c.gae_lambda) == (3e-4, 0.01, 8192, 0.95)
    assert (c.lr_schedule, c.target_kl, c.lr_min, c.lr_max) == ("fixed", None, None, None)
    with pytest.raises(ValueError, match="passes"):
        PPOConfig(passes=3)
    assert c.keep == 1.0 and c.minibatch is None
    for bad in (0, 256, 2048, True, "1024"):
        with pytest.raises(ValueError, match="minibatch"):
            PPOConfig(minibatch=bad)
    with pytest.raises(ValueError, match="whole steps of 1024"):
        PPOConfig(minibatch=1024, batch_size=1536)
    for bad in (0, 0.2, 1.01, True, None):
        with pytest.raises(ValueError, match="keep"):
            PPOConfig(keep=bad)
    assert c.side_share == 0
    for bad in ({"side_share": 1.1}, {"side_share": -0.1}, {"side_share": True}, {"side_share": 0.5, "passes": 2}):
        with pytest.raises(ValueError, match="side_share"):
            PPOConfig(**{"passes": 1, **bad})
    for bad in ("ppo_passes", "epochs", "n_epochs", "clip", "pred_weight"):
        with pytest.raises(TypeError):
            PPOConfig(**{bad: 3})
    with pytest.raises(dataclasses.FrozenInstanceError):
        c.lr = 1.0


class IdBatch:
    def __init__(self, ids):
        self.ids = ids

    def __len__(self):
        return len(self.ids)

    def index(self, idx):
        return IdBatch(self.ids[idx])

    def to(self, device):
        return self


class Counting(torch.nn.Module):
    """A tiny policy over 3 options that records which samples it was called on."""

    def __init__(self):
        super().__init__()
        self.trunk = torch.nn.Parameter(torch.zeros(3))
        self.v = torch.nn.Parameter(torch.zeros(1))
        self.pred = torch.nn.Parameter(torch.zeros(3))
        self.seen = Counter()
        self.calls = 0

    def forward(self, batch, predict=True):
        self.calls += 1
        for i in batch.ids.tolist():
            self.seen[i] += 1
        B = len(batch)
        logits = self.trunk.expand(B, 3)
        pred = (self.trunk + self.pred).expand(B, 3) if predict else None
        return SimpleNamespace(logits=logits, value=torch.sigmoid(self.v).expand(B), pred_logits=pred)

    def shared_parameters(self):
        return [self.trunk]


def _rollout(n, adv=None):
    from vespasian.train.ppo import Rollout

    g = torch.Generator().manual_seed(0)
    return Rollout(batch=IdBatch(torch.arange(n)), actions=torch.randint(0, 3, (n,), generator=g),
                   old_logp=torch.full((n,), math.log(1 / 3)), old_value=torch.full((n,), 0.5),
                   advantages=torch.randn(n, generator=g) if adv is None else adv,
                   returns=torch.rand(n, generator=g), opp_label=torch.randint(-1, 3, (n,), generator=g))


def test_each_batch_gets_exactly_two_passes():
    """Check 2.2b [B5]."""
    from vespasian.train.ppo import MINIBATCH, PPO_PASSES, PPOConfig, PPOTrainer

    assert PPO_PASSES == 2 and MINIBATCH == 512
    n = 2048
    m = Counting()
    tr = PPOTrainer(m, PPOConfig(batch_size=n))
    before = [p.detach().clone() for p in m.parameters()]
    s = tr.update(_rollout(n))
    assert s["passes"] == 2
    assert s["minibatches"] == 2 * math.ceil(n / MINIBATCH) == s["optimizer_steps"]
    assert m.calls == s["minibatches"]
    assert set(m.seen) == set(range(n)) and set(m.seen.values()) == {2}
    assert any(not torch.equal(a, b) for a, b in zip(before, m.parameters()))
    assert s["nonfinite"] == 0 and s["skipped"] is False and s["grad_share"] is None


def test_the_trainer_itself_takes_no_passes_and_asserts_the_frozen_value(monkeypatch):
    """Check 2.2b: only the configuration says it (PPOConfig.passes)."""
    import vespasian.train.ppo as ppo

    params = set(inspect.signature(ppo.PPOTrainer).parameters) | set(inspect.signature(ppo.PPOTrainer.update).parameters)
    assert not params & {"passes", "ppo_passes", "epochs", "n_epochs"}
    monkeypatch.setattr(ppo, "PPO_PASSES", 3)
    with pytest.raises((AssertionError, ValueError)):
        ppo.PPOTrainer(Counting(), ppo.PPOConfig(batch_size=64))


def test_measuring_the_gradient_share_does_not_change_the_passes():
    from vespasian.train.ppo import PPOConfig, PPOTrainer

    m = Counting()
    s = PPOTrainer(m, PPOConfig(batch_size=600)).update(_rollout(600), measure_share=True)
    assert s["passes"] == 2 and 0.0 <= s["grad_share"] <= 1.0
    assert m.calls == s["minibatches"] + 1


def test_a_non_finite_update_is_skipped_and_counted():
    """Not-a-number guard (2.7a counts these; C22's guard is built on it in Phase 6)."""
    from vespasian.train.ppo import PPOConfig, PPOTrainer

    m = Counting()
    adv = torch.zeros(256)
    adv[7] = float("nan")
    before = [p.detach().clone() for p in m.parameters()]
    s = PPOTrainer(m, PPOConfig(batch_size=256)).update(_rollout(256, adv=adv))
    assert s["skipped"] is True and s["nonfinite"] >= 1
    assert all(torch.equal(a, b) for a, b in zip(before, m.parameters()))
