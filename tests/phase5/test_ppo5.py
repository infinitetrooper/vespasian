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
    model and real positions is vespasian.bench.learner5.identity_fp32 and identity_half (5.14).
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


# ---- 5.14 at full precision: exact on the CPU (user decision 2026-12-22) ----------------------------------------------
# The Mac's GPU does not repeat its numbers and training amplifies the difference (the reference against itself: 0.208
# in the statistics after 8 updates), so the fp32 proof is judged on the CPU, where numbers repeat, at difference 0.
_THIN = dict(model="thin", width=32, updates=2, batch_size=1024, seed=SEED_PPO5, n_outputs=64, threads=1)
_THIN_SMALL = {**_THIN, "updates": 1, "batch_size": 512}


def test_every_cpu_mark_is_exact_and_no_gpu_run_has_a_mark():
    from vespasian.bench import learner5
    from vespasian.verify.thresholds5 import THRESHOLDS

    t = THRESHOLDS["5.14"]
    assert learner5.FP32_TOLERANCE == t["fp32_tolerance"] == 0.0 and learner5.FP32_DEVICE == t["fp32_device"] == "cpu"
    assert learner5.FP32_MODEL == t["fp32_model"] == "full5"
    assert learner5.FP32_BATCH == t["fp32_batch"] and learner5.FP32_UPDATES == t["fp32_updates"]
    assert learner5.HALF_TOLERANCE == 0.0 and learner5.HALF_DEVICE == "cpu" and learner5.HALF_MODEL == "full5"
    assert learner5.HALF_BATCH == 1024 and learner5.HALF_UPDATES == 5
    assert learner5.tolerance_for("cpu", amp=True) == 0.0 and learner5.tolerance_for("cpu", amp=False) == 0.0
    assert learner5.tolerance_for("mps", amp=True) is None          # information only, no pass mark
    assert learner5.tolerance_for("mps", amp=False) is None
    assert not hasattr(learner5, "half_rule")                       # the noise-floor pass rule is gone


def test_the_fp32_proof_trains_with_the_real_runs_settings():
    import json

    from vespasian.bench import learner5

    c = json.loads((learner5.ROOT / "config" / "final-run-config.json").read_text())["config"]
    assert c["trainer"]["amp"] is False and c["trainer"]["compile"] is False and c["trainer"]["learner"] == "fast"
    assert learner5.REAL_MENU == {k: c["ppo"][k] for k in learner5.REAL_MENU}
    assert set(learner5.REAL_MENU) == {"lr", "entropy_coef", "gae_lambda", "lr_schedule", "target_kl", "lr_min",
                                       "lr_max"}


def test_identity_fp32_is_exact_with_its_control_and_catches_the_planted_difference():
    from vespasian.bench import learner5
    from vespasian.model5 import net

    r = learner5.identity_fp32(**_THIN)
    assert r["passed"] is True and r["tolerance"] == 0.0 and r["device"] == "cpu" and r["amp"] is False
    assert r["max_stat_diff"] == r["max_weight_diff"] == r["max_output_diff"] == 0.0
    c, p = r["control"], r["planted"]
    assert c["exact"] and c["max_stat_diff"] == c["max_weight_diff"] == c["max_output_diff"] == 0.0
    assert p["caught"] and p["max_weight_diff"] > 0.0 and p["max_output_diff"] > 0.0
    assert r["fixed_shapes"] is True and r["foreach_adam"] is True and r["threads"] == 1
    assert r["skipped_updates"] == 0 and r["weights_moved"] > 0.0
    assert net.PAD_ON_CPU is False                                  # the padding switch is put back


@pytest.mark.parametrize("broken", ["fast", "reference", "planted"])
def test_identity_fp32_fails_when_any_of_its_three_comparisons_goes_wrong(monkeypatch, broken):
    """fast: the fast trainer differs by one part in a million. reference: the reference does not repeat itself (each
    new reference trainer differs). planted: the planted difference is missing, so the check could not have failed."""
    from vespasian.bench import learner5

    real, made = learner5._trainer, []

    def trainer(name, *a):
        t = real("fast" if name == "planted" and broken == "planted" else name, *a)
        made.append(name)
        if name == broken and broken != "planted":
            t.set_lr(t.current_lr() * (1 + 1e-6 * made.count(name)))
        return t

    monkeypatch.setattr(learner5, "_trainer", trainer)
    assert learner5.identity_fp32(**_THIN_SMALL)["passed"] is False


def test_identity_does_not_pass_when_nothing_was_trained_or_numbers_are_not_finite(monkeypatch):
    from vespasian.bench import learner5

    assert learner5._weights_diff({"w": torch.tensor([float("nan")])}, {"w": torch.tensor([1.0])})[0] == float("inf")
    real = learner5._Data.rollout

    def nan_rollout(self, k):
        ro = copy.deepcopy(real(self, k))
        ro.returns[0] = float("nan")
        return ro

    monkeypatch.setattr(learner5._Data, "rollout", nan_rollout)     # the guard skips every update: weights never move
    r = learner5.identity_fp32(**_THIN_SMALL)
    assert r["passed"] is False and r["skipped_updates"] == 1 and r["weights_moved"] == 0.0


def test_grouped_adam_the_gpus_choice_is_bit_for_bit_the_loop_on_the_cpu():
    """The fast trainer picks foreach Adam only on the Mac's GPU; 5.14 runs that same kernel choice on the CPU."""
    shapes = [(300, 200), (200,), (64, 64, 3), (5,)]
    out = []
    for foreach in (None, True):
        g = torch.Generator().manual_seed(SEED_PPO5)
        ps = [torch.nn.Parameter(torch.randn(s, generator=g)) for s in shapes]
        opt = torch.optim.Adam(ps, lr=3e-4, foreach=foreach)
        for _ in range(20):
            for p in ps:
                p.grad = torch.randn(p.shape, generator=g) * 3
            opt.step()
        out.append([p.detach() for p in ps])
    assert all(torch.equal(x, y) for x, y in zip(*out))


def test_verify_judges_5_14_on_the_cpu_and_never_calls_the_gpu(monkeypatch, tmp_path):
    from vespasian.bench import learner5
    from vespasian.verify import phase5

    zero = {"structure_ok": True, "tolerance": 0.0, "max_stat_diff": 0.0, "max_weight_diff": 0.0,
            "max_output_diff": 0.0, "device": "cpu", "updates": 1, "batch_size": 1, "per_update": []}
    fp32 = {**zero, "passed": True, "amp": False, "control": zero, "planted": {"caught": True}}
    monkeypatch.setattr(learner5, "identity_fp32", lambda **k: dict(fp32))
    monkeypatch.setattr(learner5, "identity_half", lambda **k: {**zero, "passed": True, "amp": True})
    monkeypatch.setattr(learner5, "gpu_info", lambda *a, **k: pytest.fail("5.14 must not run the GPU"))
    p5 = phase5.Phase5(tmp_path, 1, False)
    r = p5.c_5_14()
    assert r["ok"] and r["measured"]["gpu"] == "information_only" and "--device mps" in r["measured"]["gpu_command"]
    for bad in ({"passed": False}, {"max_weight_diff": 1e-12}, {"device": "mps"}, {"amp": True},
                {"control": {**zero, "max_stat_diff": 1e-12}}, {"planted": {"caught": False}}):
        monkeypatch.setattr(learner5, "identity_fp32", lambda **k: {**fp32, **bad})
        assert not p5.c_5_14()["ok"], bad


# ---- 5.14 at half precision: exact on the CPU (orchestrator's second decision 2026-12-18, option (a)) ---------------
# The earlier noise-floor rule (fast vs reference <= 2 x the GPU's own drift) is removed: on the full model the Mac GPU's
# fp16 backward drifts 2.5e-1 to 7.8e-1 in the outputs against itself, so any GPU fp16 mark is a coin flip. The proof of
# "same maths" at half precision is fp16 autocast (float16) on the CPU, which repeats exactly: difference 0.
def test_identity_half_is_cpu_fp16_and_passes_only_on_exact_equality(monkeypatch):
    """identity_half runs identity on the CPU with fp16 autocast and judges it at tolerance 0: any non-zero difference
    (here a fast trainer whose learning rate is nudged by one part in a million) fails."""
    from vespasian.bench import learner5

    r = learner5.identity_half(model="thin", width=32, updates=2, batch_size=1024, seed=SEED_PPO5, n_outputs=64,
                               threads=1)
    assert r["passed"] is True and r["tolerance"] == 0.0 and r["device"] == "cpu" and r["amp"] is True
    assert r["max_stat_diff"] == 0.0 and r["max_weight_diff"] == 0.0 and r["max_output_diff"] == 0.0
    assert r["threads"] == 1 and r["updates"] == 2
    real = learner5._trainer

    def nudged(name, model, cfg, device, amp, compile, seed):
        t = real(name, model, cfg, device, amp, compile, seed)
        if name == "fast":
            for g in t.opt.param_groups:
                g["lr"] = g["lr"] * (1 + 1e-6)
        return t

    monkeypatch.setattr(learner5, "_trainer", nudged)
    r = learner5.identity_half(model="thin", width=32, updates=2, batch_size=1024, seed=SEED_PPO5, n_outputs=64,
                               threads=1)
    assert r["passed"] is False and r["max_weight_diff"] > 0.0


@pytest.mark.parametrize("amp", [False, True])
def test_gpu_numbers_are_information_only(amp):
    """gpu_info measures fast vs reference beside reference vs reference on each seed (same data per seed) and never
    gives a verdict. Smoke on the CPU with the thin model (the real numbers come from the Mac's GPU)."""
    from vespasian.bench import learner5

    r = learner5.gpu_info(seeds=(SEED_PPO5, SEED_PPO5 + 1), model="thin", width=32, updates=2, batch_size=1024,
                          device="cpu", n_outputs=64, amp=amp)
    assert r["passed"] is None and r["information_only"] is True and r["amp"] is amp
    assert [row["seed"] for row in r["per_seed"]] == [SEED_PPO5, SEED_PPO5 + 1]
    for row in r["per_seed"]:
        assert set(row["fast_vs_reference"]) == set(row["reference_vs_reference"]) == {"stat", "weight", "output"}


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
