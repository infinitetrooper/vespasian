"""PPOConfig.accumulate: how many minibatches one optimiser step averages over. Written before the code.

Contract (vespasian/train/ppo.py, both trainers):
    1, the default, is the trainer as it was: one step per minibatch.
    k: the gradients of k minibatches in a row are averaged, then one clip and one step. The same weights as one minibatch of
        k x 512 would give, but no more memory than one of 512 needs.
"""
from __future__ import annotations

import copy

import pytest
import torch

from tests.phase5.test_adaptive_lr5 import _cfg, _pair, _rollout


def _same(a, b, tol):
    return all(float((p - q).abs().max()) <= tol for p, q in zip(a.parameters(), b.parameters()))


@pytest.mark.parametrize("bad", [0, -1, 2.0, True, None])
def test_a_step_is_whole_minibatches(bad):
    with pytest.raises(ValueError, match="accumulate"):
        _cfg(accumulate=bad)
    assert _cfg().accumulate == 1


def test_the_default_step_is_one_minibatch():
    a, _, ref, _ = _pair(_cfg())
    b, _, same, _ = _pair(_cfg(accumulate=1))
    ro = _rollout(1024, 5)
    x, y = ref.update(copy.deepcopy(ro)), same.update(copy.deepcopy(ro))
    assert x == y and x["optimizer_steps"] == x["minibatches"] == 4 and _same(a, b, 0.0)


@pytest.mark.parametrize("kind", ["reference", "fast", "fast, flat Adam"])
def test_two_minibatches_a_step_are_one_of_twice_the_size(kind, monkeypatch):
    from vespasian.train import ppo, ppo5

    monkeypatch.setattr(ppo5, "FLAT_ADAM", kind == "fast, flat Adam")
    which = 0 if kind == "reference" else 1
    ro = _rollout(2048 + 512, 9)                             # (the last step of a pass has one minibatch: it counts by itself)
    ro.opp_label.clamp_(min=0)                               # every row has a label: the prediction loss is a mean over them
    made = _pair(_cfg(accumulate=2))
    small, st = made[which], made[2 + which].update(copy.deepcopy(ro))
    monkeypatch.setattr(ppo, "MINIBATCH", 1024)
    monkeypatch.setattr(ppo5, "MINIBATCH", 1024)
    made = _pair(_cfg())
    start = copy.deepcopy(made[which])
    big, want = made[which], made[2 + which].update(copy.deepcopy(ro))
    assert (st["minibatches"], st["optimizer_steps"], want["optimizer_steps"]) == (10, 6, 6)
    assert st["grad_norm"] == pytest.approx(want["grad_norm"], rel=1e-3)
    assert _same(small, big, 2e-5) and not _same(start, big, 5e-4)


def test_the_minibatch_setting_is_the_twice_as_large_minibatch(monkeypatch):
    from vespasian.train import ppo, ppo5

    ro = _rollout(2048, 9)
    _, set_, ref, fast = _pair(_cfg(minibatch=1024, batch_size=2048))
    with pytest.raises(ValueError, match="only the fast trainer"):
        ref.update(copy.deepcopy(ro))
    st = fast.update(copy.deepcopy(ro))
    monkeypatch.setattr(ppo, "MINIBATCH", 1024)
    monkeypatch.setattr(ppo5, "MINIBATCH", 1024)
    _, want, _, fast = _pair(_cfg(batch_size=2048))
    assert st == fast.update(copy.deepcopy(ro)) and st["optimizer_steps"] == 4 and _same(set_, want, 0.0)


def test_the_fast_trainer_still_equals_the_reference():
    a, b, ref, fast = _pair(_cfg(accumulate=2))
    for k in range(2):
        ro = _rollout(2048, 20 + k)
        x, y = ref.update(copy.deepcopy(ro)), fast.update(copy.deepcopy(ro))
        assert x["optimizer_steps"] == y["optimizer_steps"] == 4
        for key in ("policy_loss", "value_loss", "approx_kl", "grad_norm"):
            assert y[key] == pytest.approx(x[key], rel=1e-4, abs=1e-6), key
    assert _same(a, b, 1e-6)


def test_a_bad_number_in_either_half_undoes_the_update():
    _, b, _, fast = _pair(_cfg(accumulate=2))
    ro = _rollout(1024, 3)
    ro.returns[5] = float("nan")
    before = copy.deepcopy(b.state_dict())
    assert fast.update(ro)["skipped"] and all(torch.equal(before[k], v) for k, v in b.state_dict().items())
