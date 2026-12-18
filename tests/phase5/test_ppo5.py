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


# ---- 5.14 at half precision: the noise-floor rule (orchestrator's decision 2026-12-18, option (a)) -------------------
def _seed_row(seed, fast, floor, ok=True):
    return {"seed": seed, "structure_ok": ok,
            "fast": dict(zip(("stat", "weight", "output"), fast)),
            "floor": dict(zip(("stat", "weight", "output"), floor))}


def test_half_rule_passes_when_fast_is_within_twice_the_reference_drift():
    """The measured thin-model case: reference vs itself 2.0e-2 and 3.1e-2 in the outputs, fast vs reference 2.5e-2 and
    1.4e-2. The bound is 2 x the largest floor over the seeds (6.2e-2), so it passes; the old 1e-2 is information."""
    from vespasian.bench.learner5 import half_rule

    r = half_rule([_seed_row(52104, (1e-3, 6e-3, 2.5e-2), (1e-3, 5e-3, 2.0e-2)),
                   _seed_row(52105, (2e-3, 4e-3, 1.4e-2), (2e-3, 9e-3, 3.1e-2))])
    assert r["passed"] is True
    assert r["bound"]["output"] == pytest.approx(2 * 3.1e-2)
    assert r["bound"]["weight"] == pytest.approx(2 * 9e-3)
    assert r["within_old_mark_info"] is False and r["old_mark_info"] == 1e-2
    assert r["factor"] == 2.0 and r["seeds"] == [52104, 52105]


def test_half_rule_fails_when_fast_is_further_than_twice_the_drift_on_any_seed_or_measure():
    from vespasian.bench.learner5 import half_rule

    rows = [_seed_row(1, (1e-3, 1e-3, 1e-2), (1e-3, 1e-3, 1e-2)), _seed_row(2, (1e-3, 1e-3, 4.1e-2), (1e-3, 1e-3, 2e-2))]
    r = half_rule(rows)
    assert r["passed"] is False and r["failed"] == [{"seed": 2, "measure": "output", "fast": 4.1e-2, "bound": 4e-2}]
    # one measure alone is enough: the weights here
    r = half_rule([_seed_row(1, (0, 5e-3, 0), (0, 2e-3, 0)), _seed_row(2, (0, 1e-3, 0), (0, 1e-3, 0))])
    assert r["passed"] is False and r["failed"][0]["measure"] == "weight"


def test_half_rule_needs_two_seeds_and_equal_structure():
    from vespasian.bench.learner5 import half_rule

    with pytest.raises(ValueError):
        half_rule([_seed_row(1, (0, 0, 0), (1e-3, 1e-3, 1e-3))])
    r = half_rule([_seed_row(1, (0, 0, 0), (1e-3, 1e-3, 1e-3)), _seed_row(2, (0, 0, 0), (1e-3, 1e-3, 1e-3), ok=False)])
    assert r["passed"] is False and r["failed"][0]["measure"] == "structure"
    # a non-finite difference never passes
    r = half_rule([_seed_row(1, (float("inf"), 0, 0), (1e-3, 1e-3, 1e-3)), _seed_row(2, (0, 0, 0), (1e-3, 1e-3, 1e-3))])
    assert r["passed"] is False


def test_identity_half_runs_both_comparisons_on_every_seed():
    """identity_half(seeds=...) runs fast vs reference and reference vs reference on each seed (same data per seed) and
    applies half_rule. Smoke on the CPU with the thin model (the real proof runs on the Mac's GPU)."""
    from vespasian.bench import learner5

    r = learner5.identity_half(seeds=(SEED_PPO5, SEED_PPO5 + 1), model="thin", width=32, updates=2, batch_size=1024,
                               device="cpu", n_outputs=64)
    assert [row["seed"] for row in r["per_seed"]] == [SEED_PPO5, SEED_PPO5 + 1]
    for row in r["per_seed"]:
        assert set(row["fast"]) == set(row["floor"]) == {"stat", "weight", "output"}
    assert isinstance(r["passed"], bool) and r["factor"] == 2.0 and r["amp"] is True


def test_real_pool_pairs_each_turn_start_decision_with_the_same_games_other_seat():
    """real_pool's opponent arrays come from the other seat's decision at the start of the same turn of the same game.
    Game numbers restart in every positions4.js call, and a forced switch adds a second decision with the same turn
    number; neither may be paired with the wrong position (found by the full-model dev run: a team-preview position
    paired with another call's game raised OppMapError)."""
    from vespasian.bench.learner5 import _pair_rows

    def r(call, game, side, turn):
        return {"_call": call, "meta": {"game": game, "side": side, "turn": turn}}

    rows = [r(0, 0, "p1", 0), r(0, 0, "p2", 0), r(0, 0, "p1", 1), r(0, 0, "p2", 1), r(0, 0, "p2", 1),   # p2 switch
            r(1, 0, "p1", 0), r(1, 0, "p2", 0), r(1, 0, "p1", 1)]
    assert _pair_rows(rows) == [1, 0, 3, 2, None, 6, 5, None]


@pytest.mark.skipif(not torch.backends.mps.is_available(), reason="the Mac's GPU path")
def test_on_the_gpu_adam_and_clipping_are_bit_for_bit_the_reference():
    """The fast trainer's optimizer step and gradient clip give exactly (bit for bit) the reference's numbers on the
    Mac's GPU: grouped (foreach) Adam, not the fused kernel, whose rounding differs (dev run 2026-12-18: on the full
    model it took fast vs reference to 9.2e-5 in the outputs at full precision, three times the GPU's own drift)."""
    from vespasian.train.ppo import PPOConfig, PPOTrainer
    from vespasian.train.ppo5 import FastPPOTrainer, _clip_grad_norm

    torch.manual_seed(SEED_PPO5)
    shapes = [(300, 200), (200,), (64, 64, 3), (5,)]
    base = [torch.randn(s) for s in shapes]

    class M(torch.nn.Module):
        def __init__(self):
            super().__init__()
            self.ps = torch.nn.ParameterList([torch.nn.Parameter(x.clone()) for x in base])

    cfg = PPOConfig(lr=3e-4, entropy_coef=0.01, batch_size=1024, gae_lambda=0.95)
    out = []
    for cls in (PPOTrainer, FastPPOTrainer):
        m = M().to("mps")
        t = cls(m, cfg, device="mps", seed=SEED_PPO5)
        g = torch.Generator().manual_seed(SEED_PPO5 + 1)
        norms = []
        for _ in range(20):
            for p in t.params:
                p.grad = (torch.randn(p.shape, generator=g) * 3).to("mps")
            if cls is PPOTrainer:
                norms.append(torch.nn.utils.clip_grad_norm_(t.params, 0.5))
            else:
                norms.append(_clip_grad_norm(t.params, 0.5))
            t.opt.step()
        out.append(([p.detach().cpu() for p in t.params], [float(n) for n in norms]))
    (pa, na), (pb, nb) = out
    assert na == nb
    assert all(torch.equal(x, y) for x, y in zip(pa, pb))


def test_at_half_precision_on_a_repeatable_device_the_fast_trainer_is_bit_for_bit_the_reference():
    """fp16 autocast (float16, as on the GPU) on the CPU, which repeats exactly: fast vs reference differ by exactly 0 in
    every statistic, weight and output. So on the Mac's GPU every half-precision difference between them is the GPU's
    own run-to-run drift, not the trainer (dev run 2026-12-18: 0 on the full model too, 3 updates, seed 52112)."""
    from vespasian.bench import learner5

    torch.set_num_threads(min(2, torch.get_num_threads()))
    r = learner5.identity(model="thin", width=32, updates=3, batch_size=1024, device="cpu", amp=True,
                          seed=SEED_PPO5, n_outputs=128)
    assert r["structure_ok"]
    assert r["max_stat_diff"] == 0.0 and r["max_weight_diff"] == 0.0 and r["max_output_diff"] == 0.0
