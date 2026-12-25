"""The adaptive learning rate (user decision 2026-12-22, docs/decisions.md "Adaptive learning rate"). Written before the
code.

Contract (vespasian/train/ppo.py):
    PPOConfig gains lr_schedule ("fixed", the default and the old behaviour, or "adaptive"), target_kl, lr_min, lr_max.
        "fixed": target_kl, lr_min and lr_max are None; the learning rate never changes.
        "adaptive": target_kl > 0 and 0 < lr_min <= lr <= lr_max; cfg.lr is the starting rate.
    next_lr(lr, kl, cfg) -> (new_lr, change), the standard KL-adaptive rule (RSL-RL / rl_games):
        kl > 2 x target_kl     -> lr / 1.5, never below lr_min     ("down", or "floor" when already at it)
        kl < target_kl / 2     -> lr x 1.5, never above lr_max     ("up", or "ceiling" when already at it)
        otherwise              -> unchanged                         ("keep")
        kl not finite / None   -> unchanged                         ("hold")
        fixed schedule         -> unchanged                         ("fixed")
    Applied once per update, after it, from the update's mean approx_kl (the number the runs log and the target was
    set on): the next update uses the new rate. A skipped update (the not-a-number guard) changes nothing ("hold").
    The rate lives in the optimiser's parameter groups only (so a saved optimiser state carries it). Every update()
    result gains "lr" (this update's rate), "lr_next" and "lr_change". The reference and the fast trainer apply it
    in the same place (PPOTrainer.update), so 5.14's identity holds with it on.
"""
from __future__ import annotations

import copy

import pytest
import torch

SEED = 52201
ADAPT = dict(lr_schedule="adaptive", target_kl=0.015, lr_min=1e-5, lr_max=1e-3)


def _rollout(n, seed):
    from vespasian.model.batch import synthetic_batch
    from vespasian.train.ppo import Rollout

    b, t = synthetic_batch(n, seed)
    g = torch.Generator().manual_seed(seed + 1)
    return Rollout(batch=b, actions=t["action"], old_logp=-torch.rand(n, generator=g) * 2,
                   old_value=torch.rand(n, generator=g), advantages=torch.randn(n, generator=g),
                   returns=t["value"], opp_label=t["opp_label"])


def _cfg(**kw):
    from vespasian.train.ppo import PPOConfig

    base = dict(lr=3e-4, entropy_coef=0.01, batch_size=1024, gae_lambda=0.95)
    base.update(kw)
    return PPOConfig(**base)


def _pair(cfg, seed=SEED):
    from vespasian.model.net import ThinNet
    from vespasian.train.ppo import PPOTrainer
    from vespasian.train.ppo5 import FastPPOTrainer

    torch.manual_seed(seed)
    m = ThinNet(width=32)
    a, b = copy.deepcopy(m), copy.deepcopy(m)
    return a, b, PPOTrainer(a, cfg, seed=seed), FastPPOTrainer(b, cfg, seed=seed)


def _lrs(trainer):
    return [g["lr"] for g in trainer.opt.param_groups]


# ------------------------------------------------------------------------------------------------ the config
def test_default_is_the_fixed_rate_and_unchanged():
    c = _cfg()
    assert c.lr_schedule == "fixed" and c.target_kl is None and c.lr_min is None and c.lr_max is None


@pytest.mark.parametrize("kw", [
    dict(lr_schedule="cosine"),
    dict(lr_schedule="fixed", target_kl=0.015),
    dict(lr_schedule="fixed", lr_min=1e-5),
    dict(lr_schedule="fixed", lr_max=1e-3),
    dict(lr_schedule="adaptive"),
    dict(ADAPT, target_kl=0.0),
    dict(ADAPT, target_kl=-0.01),
    dict(ADAPT, target_kl=float("nan")),
    dict(ADAPT, lr_min=0.0),
    dict(ADAPT, lr_min=None),
    dict(ADAPT, lr_max=None),
    dict(ADAPT, lr_min=5e-4),             # start rate 3e-4 below the floor
    dict(ADAPT, lr_max=1e-4),             # start rate 3e-4 above the ceiling
    dict(ADAPT, lr_min=2e-3),             # floor above ceiling
    dict(ADAPT, lr_max=float("inf")),
    dict(ADAPT, target_kl=15),            # a percent typo
    dict(ADAPT, lr_max=1.0),
    dict(ADAPT, lr_schedule="adaptive", target_kl=True),
])
def test_bad_configs_are_refused(kw):
    with pytest.raises(ValueError):
        _cfg(**kw)


def test_the_chosen_config_is_accepted():
    c = _cfg(**ADAPT)
    assert (c.lr, c.target_kl, c.lr_min, c.lr_max) == (3e-4, 0.015, 1e-5, 1e-3)


# ------------------------------------------------------------------------------------------------ the rule
def test_rule_constants_are_the_standard_ones():
    from vespasian.train import ppo

    assert ppo.KL_HIGH == 2.0 and ppo.KL_LOW == 0.5 and ppo.LR_FACTOR == 1.5


@pytest.mark.parametrize("kl,lr,want,change", [
    (0.031, 3e-4, 2e-4, "down"),            # above 2 x 0.015
    (0.05, 3e-4, 2e-4, "down"),
    (0.030, 3e-4, 3e-4, "keep"),            # exactly 2 x target: not above
    (0.015, 3e-4, 3e-4, "keep"),
    (0.0075, 3e-4, 3e-4, "keep"),           # exactly half: not below
    (0.0074, 3e-4, 4.5e-4, "up"),
    (0.0, 3e-4, 4.5e-4, "up"),              # nothing changed at all: bigger steps
    (0.05, 1.2e-5, 1e-5, "down"),           # clamped to the floor
    (0.05, 1e-5, 1e-5, "floor"),            # already at the floor
    (0.001, 8e-4, 1e-3, "up"),              # clamped to the ceiling
    (0.001, 1e-3, 1e-3, "ceiling"),         # already at the ceiling
    (float("nan"), 3e-4, 3e-4, "hold"),
    (float("inf"), 3e-4, 3e-4, "hold"),
    (None, 3e-4, 3e-4, "hold"),
])
def test_next_lr(kl, lr, want, change):
    from vespasian.train.ppo import next_lr

    got, ch = next_lr(lr, kl, _cfg(**ADAPT))
    assert ch == change and got == pytest.approx(want, rel=1e-12)
    assert 1e-5 <= got <= 1e-3


@pytest.mark.parametrize("kl,lr,want,change", [
    (0.0074, 2.63e-5, 2.63e-5, "hold"),     # the real run on 2026-12-25, update 4023: this reading raised the rate
    (0.0, 3e-4, 3e-4, "hold"),
    (0.0075, 3e-4, 3e-4, "keep"),           # inside the band: as always
    (0.015, 3e-4, 3e-4, "keep"),
    (0.031, 3e-4, 2e-4, "down"),            # too high although it reads low: the rate still falls
    (0.05, 1e-5, 1e-5, "floor"),
    (0.001, 1e-3, 1e-3, "ceiling"),
    (float("nan"), 3e-4, 3e-4, "hold"),
])
def test_next_lr_does_not_rise_on_a_fresh_batch(kl, lr, want, change):
    from vespasian.train.ppo import next_lr

    got, ch = next_lr(lr, kl, _cfg(**ADAPT), fresh=True)
    assert ch == change and got == pytest.approx(want, rel=1e-12)
    assert next_lr(lr, kl, _cfg(), fresh=True) == (lr, "fixed")


def test_next_lr_fixed_never_changes():
    from vespasian.train.ppo import next_lr

    for kl in (0.0, 0.015, 0.5, float("nan"), None):
        assert next_lr(3e-4, kl, _cfg()) == (3e-4, "fixed")


# ------------------------------------------------------------------------------------------------ in the trainers
@pytest.mark.parametrize("which", [0, 1])
def test_fixed_schedule_keeps_the_rate_and_reports_it(which):
    a, b, ref, fast = _pair(_cfg())
    tr = (ref, fast)[which]
    for k in range(3):
        st = tr.update(_rollout(1024, SEED + k))
        assert st["lr"] == st["lr_next"] == 3e-4 and st["lr_change"] == "fixed"
        assert _lrs(tr) == [3e-4] * len(_lrs(tr))


@pytest.mark.parametrize("which", [0, 1])
@pytest.mark.parametrize("target,direction", [(1e-9, "down"), (0.015, "up")])
def test_adaptive_follows_the_rule_update_by_update(which, target, direction):
    """A tiny target forces 'down' every update until the floor (the real KL). The synthetic batches' made-up old
    probabilities always give a large KL, so for 'up' the update's measured KL is replaced by 0.001 (below half of
    0.015) inside the trainer's own _update; the rest of update() runs as in training. Each update's rate is the
    previous update's lr_next, and lr_next is next_lr of the update's own approx_kl."""
    from vespasian.train.ppo import next_lr

    cfg = _cfg(lr_schedule="adaptive", target_kl=target, lr_min=1e-4, lr_max=1e-3)
    a, b, ref, fast = _pair(cfg)
    tr = (ref, fast)[which]
    if direction == "up":
        inner = tr._update

        def low_kl(*args, **kw):
            st = inner(*args, **kw)
            st["approx_kl"] = 0.001
            return st
        tr._update = low_kl
    prev = cfg.lr
    seen = []
    for k in range(5):
        st = tr.update(_rollout(1024, SEED + 10 + k))
        assert st["lr"] == pytest.approx(prev, rel=1e-12)
        want, ch = next_lr(st["lr"], st["approx_kl"], cfg)
        assert st["lr_next"] == pytest.approx(want, rel=1e-12) and st["lr_change"] == ch
        assert all(x == pytest.approx(st["lr_next"], rel=1e-12) for x in _lrs(tr))
        seen.append(ch)
        prev = st["lr_next"]
    if direction == "down":
        assert seen[0] == "down" and seen[-1] == "floor" and prev == pytest.approx(1e-4)
    else:
        assert seen[0] == "up" and seen[-1] == "ceiling" and prev == pytest.approx(1e-3)


def test_reference_and_fast_trainer_stay_identical_with_adaptive_on():
    cfg = _cfg(lr_schedule="adaptive", target_kl=1e-9, lr_min=1e-4, lr_max=1e-3)
    a, b, ref, fast = _pair(cfg, SEED + 3)
    for k in range(4):
        ro = _rollout(1024, SEED + 30 + k)
        sa, sb = ref.update(copy.deepcopy(ro)), fast.update(copy.deepcopy(ro))
        assert set(sa) == set(sb)
        assert sb["lr"] == pytest.approx(sa["lr"], rel=1e-12) and sb["lr_change"] == sa["lr_change"]
        assert sb["lr_next"] == pytest.approx(sa["lr_next"], rel=1e-12)
        for key in ("policy_loss", "value_loss", "entropy", "approx_kl", "clip_frac"):
            assert sb[key] == pytest.approx(sa[key], rel=1e-5, abs=1e-6), key
    assert sa["lr_change"] in ("down", "floor")
    for (n1, p1), (n2, p2) in zip(a.named_parameters(), b.named_parameters()):
        assert float((p1 - p2).abs().max()) <= 1e-6, n1


def test_the_new_rate_is_what_the_next_update_steps_with():
    """Not just bookkeeping: after a 'down' the next update's weights are exactly those of a step at the new rate from
    the same state, and differ from a step at the old rate."""
    from vespasian.model.net import ThinNet
    from vespasian.train.ppo5 import FastPPOTrainer

    cfg = _cfg(lr_schedule="adaptive", target_kl=1e-9, lr_min=1e-5, lr_max=1e-3)
    torch.manual_seed(SEED + 4)
    ma = ThinNet(width=32)
    ta = FastPPOTrainer(ma, cfg, seed=SEED)
    ta.update(_rollout(1024, SEED + 40))
    assert _lrs(ta)[0] == pytest.approx(2e-4)
    clones = {}
    for lr in (2e-4, 3e-4):
        m = copy.deepcopy(ma)
        t = FastPPOTrainer(m, _cfg(lr=lr), seed=SEED)
        t.opt.load_state_dict(copy.deepcopy(ta.opt.state_dict()))
        for g in t.opt.param_groups:
            g["lr"] = lr
        t.gen.set_state(ta.gen.get_state())
        clones[lr] = (m, t)
    ro2 = _rollout(1024, SEED + 41)
    st = ta.update(copy.deepcopy(ro2))
    assert st["lr"] == pytest.approx(2e-4)
    for lr, (m, t) in clones.items():
        t.update(copy.deepcopy(ro2))
        diff = max(float((p - q).abs().max()) for p, q in zip(ma.parameters(), m.parameters()))
        if lr == 2e-4:
            assert diff == 0.0
        else:
            assert diff > 1e-7


@pytest.mark.parametrize("which", [0, 1])
def test_a_skipped_update_changes_nothing(which):
    cfg = _cfg(lr_schedule="adaptive", target_kl=1e-9, lr_min=1e-4, lr_max=1e-3)
    a, b, ref, fast = _pair(cfg, SEED + 5)
    tr = (ref, fast)[which]
    tr.update(_rollout(512, SEED + 50))
    lr0 = _lrs(tr)[0]
    assert lr0 == pytest.approx(2e-4)
    ro = _rollout(512, SEED + 51)
    ro.returns[3] = float("nan")
    st = tr.update(ro)
    assert st["skipped"] and st["lr_change"] == "hold"
    assert st["lr"] == st["lr_next"] == pytest.approx(lr0) and _lrs(tr)[0] == pytest.approx(lr0)


def test_the_rate_travels_with_the_optimiser_state():
    """The learner's save/load and every checkpoint store opt.state_dict(): a reloaded trainer resumes at the adapted
    rate, not the starting one."""
    from vespasian.model.net import ThinNet
    from vespasian.train.ppo5 import FastPPOTrainer

    cfg = _cfg(lr_schedule="adaptive", target_kl=1e-9, lr_min=1e-4, lr_max=1e-3)
    a, b, ref, fast = _pair(cfg, SEED + 6)
    for k in range(2):
        fast.update(_rollout(512, SEED + 60 + k))
    saved = copy.deepcopy(fast.opt.state_dict())
    lr = _lrs(fast)[0]
    assert lr == pytest.approx(3e-4 / 1.5 ** 2)
    m2 = copy.deepcopy(b)
    t2 = FastPPOTrainer(m2, cfg, seed=SEED)
    assert _lrs(t2)[0] == 3e-4
    t2.opt.load_state_dict(saved)
    assert _lrs(t2)[0] == pytest.approx(lr)
    st = t2.update(_rollout(512, SEED + 62))
    assert st["lr"] == pytest.approx(lr)


# ------------------------------------------------------------------------------------------------ the Phase 5 menu
def test_menu_defaults_keep_attempts_1_and_2_valid():
    from vespasian.selfplay.run5 import ATTEMPT5_1, MENU5, attempt_config5

    for k in ("lr_schedule", "target_kl", "lr_min", "lr_max"):
        assert k in MENU5
    assert ATTEMPT5_1["lr_schedule"] == "fixed"
    assert ATTEMPT5_1["target_kl"] is None and ATTEMPT5_1["lr_min"] is None and ATTEMPT5_1["lr_max"] is None
    m2 = attempt_config5({"lr": 0.0001})
    assert m2["lr"] == 1e-4 and m2["lr_schedule"] == "fixed"


def test_menu_accepts_the_adaptive_settings():
    from vespasian.selfplay.run5 import attempt_config5, ppo_config5

    m = attempt_config5({"lr": 3e-4, **ADAPT})
    assert m["lr_schedule"] == "adaptive" and m["target_kl"] == 0.015
    c = ppo_config5(m, batch_size=8192)
    assert (c.lr, c.lr_schedule, c.target_kl, c.lr_min, c.lr_max) == (3e-4, "adaptive", 0.015, 1e-5, 1e-3)
    assert c.batch_size == 8192 and c.entropy_coef == 0.01 and c.gae_lambda == 0.95


@pytest.mark.parametrize("d", [
    {"lr_schedule": "adaptive"},
    {"lr_schedule": "adaptive", "target_kl": 0.015, "lr_min": 1e-5},
    {"lr_schedule": "adaptive", "target_kl": 0.015, "lr_min": 1e-3, "lr_max": 1e-5},
    {"target_kl": 0.015},
    {"lr_schedule": "sometimes"},
])
def test_menu_refuses_incomplete_adaptive_settings(d):
    from vespasian.selfplay.run5 import RunConfigError, attempt_config5

    with pytest.raises(RunConfigError):
        attempt_config5(d)


def test_the_learner_logs_the_rate_every_update():
    """Every metrics row carries lr, lr_next and lr_change (the watch reads them)."""
    import inspect

    from vespasian.selfplay import learner

    src = inspect.getsource(learner)
    for k in ('"lr": st["lr"]', '"lr_next": st["lr_next"]', '"lr_change": st["lr_change"]'):
        assert k in src, k


# ------------------------------------------------------------------------------------------------ no attempt cap on 5.5
def test_5_5_has_no_attempt_cap_but_5_10_keeps_its_three():
    """User decision 2026-12-22: 5.5 runs attempts until one passes; the full-pool check keeps its 3."""
    from vespasian.verify import phase5
    from vespasian.verify.phase5 import AttemptRefused

    assert phase5._k(4, "attempt") == 4 and phase5._k(12, "attempt") == 12
    assert phase5._k(3, "fullpool") == 3
    with pytest.raises(AttemptRefused):
        phase5._k(4, "fullpool")
    with pytest.raises(AttemptRefused):
        phase5._k(0, "attempt")


def test_passing_5_5_finds_a_pass_beyond_attempt_3(tmp_path):
    import json

    from vespasian.verify.phase5 import passing_5_5

    for k in (1, 2, 3):
        (tmp_path / f"attempt-{k}").mkdir()
        (tmp_path / f"attempt-{k}" / "result.json").write_text(json.dumps({"passed": False, "formal": True}))
    assert passing_5_5(tmp_path) is None
    (tmp_path / "attempt-10").mkdir()
    (tmp_path / "attempt-10" / "result.json").write_text(json.dumps({"passed": True, "formal": True, "attempt": 10}))
    assert passing_5_5(tmp_path)["attempt"] == 10
