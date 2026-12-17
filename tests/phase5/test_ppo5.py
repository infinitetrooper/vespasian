"""The learner speed-up keeps the maths identical (standing rule "Speed up long runs before running them"; check 5.14,
added: the identity proof). Written before the code.

Contract (vespasian/train/ppo5.py):
    FastPPOTrainer(model, cfg: PPOConfig, device="cpu", amp=False, compile=False, seed=None)
        Same interface and the same update() result keys as vespasian.train.ppo.PPOTrainer, which stays the answer
        key. Only speed changes are allowed: fewer host-device copies and syncs, batches moved to the device once,
        prepared minibatch index tensors, fused or foreach optimizer and clipping kernels, bucketed shapes for
        torch.compile, overlap of data preparation with the GPU. Never changed: PPO passes (2, [B5]), MINIBATCH
        (512), CLIP, loss weights, advantage normalisation, gradient clip, Adam's settings, the not-a-number guard,
        precision (fp16 autocast only when amp=True [B6]). Changes that alter learning are options for the user, not
        built (docs/verification/phase-5.md, "Learner speed-up").
    The fast tests use Phase 2's ThinNet and synthetic batches (model-independent); the identity proof on the full
    model and real positions is vespasian.bench.learner5.identity (5.14).
"""
from __future__ import annotations

import copy

import pytest
import torch

SEED_PPO5 = 51401


def _rollout(n, seed):
    from vespasian.model.batch import synthetic_batch
    from vespasian.train.ppo import Rollout

    b, t = synthetic_batch(n, seed)
    g = torch.Generator().manual_seed(seed + 1)
    return Rollout(batch=b, actions=t["action"], old_logp=-torch.rand(n, generator=g) * 2,
                   old_value=torch.rand(n, generator=g), advantages=torch.randn(n, generator=g),
                   returns=t["value"], opp_label=t["opp_label"])


def _pair(seed=SEED_PPO5):
    from vespasian.model.net import ThinNet
    from vespasian.train.ppo import PPOConfig, PPOTrainer
    from vespasian.train.ppo5 import FastPPOTrainer

    torch.manual_seed(seed)
    m = ThinNet(width=32)
    a, b = copy.deepcopy(m), copy.deepcopy(m)
    cfg = PPOConfig(lr=3e-4, entropy_coef=0.01, batch_size=1024, gae_lambda=0.95)
    return a, b, PPOTrainer(a, cfg, seed=seed), FastPPOTrainer(b, cfg, seed=seed)


def test_same_losses_and_weights_as_the_reference_trainer():
    a, b, ref, fast = _pair()
    for k in range(3):
        ro = _rollout(1024, SEED_PPO5 + 10 * k)
        sa = ref.update(copy.deepcopy(ro), measure_share=(k == 0))
        sb = fast.update(copy.deepcopy(ro), measure_share=(k == 0))
        assert set(sa) == set(sb)
        assert sa["passes"] == sb["passes"] == 2 and sa["minibatches"] == sb["minibatches"]
        for key in ("policy_loss", "value_loss", "pred_loss", "entropy", "approx_kl", "clip_frac", "grad_norm"):
            assert sb[key] == pytest.approx(sa[key], rel=1e-5, abs=1e-6), key
        if k == 0:
            assert sb["grad_share"] == pytest.approx(sa["grad_share"], rel=1e-5)
    for (n1, p1), (n2, p2) in zip(a.named_parameters(), b.named_parameters()):
        assert n1 == n2 and float((p1 - p2).abs().max()) <= 1e-6, n1


def test_the_not_a_number_guard_is_unchanged():
    a, b, ref, fast = _pair(SEED_PPO5 + 1)
    ro = _rollout(512, SEED_PPO5 + 2)
    ro.returns[5] = float("nan")
    before = copy.deepcopy(b.state_dict())
    sa, sb = ref.update(copy.deepcopy(ro)), fast.update(copy.deepcopy(ro))
    assert sa["skipped"] and sb["skipped"] and sb["nonfinite"] == sa["nonfinite"] > 0
    assert all(torch.equal(before[k], v) for k, v in b.state_dict().items())
    assert fast.skipped_updates == 1


def test_no_new_settings():
    """The fast trainer adds no knob that could change learning: its constructor takes exactly the reference
    trainer's arguments, and the fixed values are the reference module's."""
    import inspect

    from vespasian.train import ppo, ppo5

    assert inspect.signature(ppo5.FastPPOTrainer.__init__).parameters.keys() == \
        inspect.signature(ppo.PPOTrainer.__init__).parameters.keys()
    for name in ("PPO_PASSES", "MINIBATCH", "CLIP", "POLICY_WEIGHT", "VALUE_WEIGHT", "PRED_WEIGHT", "MAX_GRAD_NORM",
                 "ADV_EPS"):
        assert getattr(ppo5, name) is getattr(ppo, name) or getattr(ppo5, name) == getattr(ppo, name), name


def test_learner_bench_and_identity_harness_smoke(tmp_path):
    """The ready benchmark for the quiet machine (vespasian.bench.learner5): both trainers, the same data, samples per
    second reported (information only now); identity() compares them update by update."""
    from vespasian.bench import learner5

    r = learner5.run(trainer="fast", model="thin", width=32, duration_s=3, batch_size=1024, device="cpu", amp=False,
                     compile=False, seed=SEED_PPO5, out_dir=tmp_path)
    assert r["updates"] >= 1 and r["samples_per_s"] > 0 and r["formal"] is False
    assert {"device", "amp", "compile", "batch_size", "minibatch", "passes", "env"} <= set(r)
    ident = learner5.identity(model="thin", width=32, updates=2, batch_size=1024, device="cpu", amp=False,
                              compile=False, seed=SEED_PPO5)
    assert ident["passed"] and ident["max_weight_diff"] <= 1e-6 and ident["updates"] == 2
