"""Fixed shapes and small-batch packing in FullNet compute the same function (decisions.md "Training stability and
precision (2026-12-21)": fixed shapes, maths-preserving).

    net.FIXED_SHAPES (on)   every packed index list (the options each scorer embeds, the fact rows, the team-preview
                            positions, the distinct move rows) is padded to a size on a coarse grid (net.pad_size) with
                            a dummy index whose results nothing reads
    net.plan_rows(b)        the packed, padded index lists found ahead of time (on the CPU) and carried by the batch
    net.PACK_SMALL_GPU      small GPU batches pack too (off by default)

Checks, CPU fp32 (marks as tests/phase5/test_net5_speed.py: outputs and losses within 2e-5, every gradient entry
within 2e-5 x the model's largest gradient entry):
    - padding on vs off: the same outputs, losses and gradients, on real batches, odd batches (masked options and fact
      rows still referenced, emptied actors) and edge batches (no preview position, all preview, no fact row read,
      one position), and the padding really is there;
    - index lists found ahead of time (plan_rows) vs found by the model: the same;
    - the small-GPU path (packing with the lists found ahead of time, move rows not merged), forced on the CPU: the
      same as the answer key (tests/phase5/net5_reference.py);
    - the shapes are fixed: over many different minibatches the padded sizes take only a few values.
Mac GPU (skipped without one): padding on vs off and the small-GPU path against the answer key, within 10x the marks.
"""
from __future__ import annotations

import copy

import pytest
import torch

from tests.phase5.net5_reference import reference_forward
from tests.phase5.test_net5_speed import TOL, _diff, _edge_batches, _odd, _ppo_inputs, _training_batch

SEED_FIXED_SHAPES = 5216301      # model weights; + 1.. for data draws


@pytest.fixture(scope="module")
def model():
    from vespasian.model5.net import make_model5

    return make_model5(seed=SEED_FIXED_SHAPES)


@pytest.fixture(scope="module")
def tbatch(multi):
    return _training_batch(multi[1])


def _run(model, batch, device, fwd, seed):
    """(outputs, [losses..., total], {name: grad}) of one forward + PPO loss + backward, CPU copies."""
    from vespasian.train import ppo

    m = copy.deepcopy(model).to(device).train()
    b = batch.to(device)
    t = tuple(x.to(device) for x in _ppo_inputs(batch, seed))
    out = fwd(m, b)
    parts = ppo.ppo_losses(out, *t)
    total, _ = ppo._total(parts, 0.01)
    total.backward()
    grads = {n: p.grad.detach().float().cpu() for n, p in m.named_parameters() if p.grad is not None}
    return out, [float(x.detach()) for x in parts] + [float(total.detach())], grads


def _same(ra, rb) -> dict:
    (oa, pa, ga), (ob, pb, gb) = ra, rb
    out_d = max(_diff(getattr(ob, k), getattr(oa, k)) for k in ("logits", "value", "pred_logits"))
    loss_d = max(abs(x - y) / max(1.0, abs(y)) for x, y in zip(pb, pa))
    assert set(ga) == set(gb), set(ga) ^ set(gb)   # the same parameters get a gradient
    scale = max(float(g.abs().max()) for g in ga.values())
    grad_d = max(float((gb[n] - ga[n]).abs().max()) / scale for n in ga)
    return {"out": out_d, "loss": loss_d, "grad": grad_d}


def _switch(monkeypatch, on: bool):
    import vespasian.model5.net as net

    monkeypatch.setattr(net, "FIXED_SHAPES", on)
    monkeypatch.setattr(net, "PAD_ON_CPU", on)   # (the CPU is never padded otherwise)


def _cases(tbatch):
    return {"real": tbatch, **{f"odd {s}": _odd(tbatch, SEED_FIXED_SHAPES + 10 + s) for s in range(2)},
            **_edge_batches(tbatch)}


def _net_fwd(net, b):
    return net(b)


def _with_plan(net, b):
    from vespasian.model5.batch import Batch5
    from vespasian.model5.net import plan_rows

    bb = Batch5(dict(b))
    bb.update(plan_rows(b))
    return net(bb)


# ---------------------------------------------------------------------------------------------------- the grid
def test_pad_size_grid():
    from vespasian.model5.net import PAD_GRID, pad_size

    for n in (1, 7, 64, 512, 26624, 131072):
        step = -(-n // PAD_GRID)
        sizes = set()
        for c in range(0, n + 1, max(1, n // 997)):
            s = pad_size(c, n)
            assert s >= max(c, 1) and s % step == 0 and s - c < step + (c == 0) * step
            sizes.add(s)
        assert len(sizes) <= PAD_GRID + 1


def test_pad_index_pads_with_the_dummy_index_and_twice_is_once(monkeypatch):
    from vespasian.model5 import net

    _switch(monkeypatch, True)
    idx = torch.tensor([0, 5, 9, 200])
    p = net.pad_index(idx, 1000)
    assert p.shape[0] == net.pad_size(4, 1000) and torch.equal(p[:4], idx) and bool((p[4:] == 1000).all())
    assert torch.equal(net.pad_index(p, 1000), p)
    assert torch.equal(net.pad_index(idx, 1000, pad=False), idx)
    assert net.pads("cpu") and net.pads("mps")
    _switch(monkeypatch, False)
    assert not net.pads("cpu") and not net.pads("mps")
    monkeypatch.setattr(net, "FIXED_SHAPES", True)
    assert not net.pads("cpu") and net.pads("mps")   # the default: GPUs only


def test_padding_is_really_there(tbatch, monkeypatch):
    """With the switch on the lists carry padding entries (the comparisons below exercise them)."""
    from vespasian.model5.net import ROW_KEYS, plan_rows, row_masks

    _switch(monkeypatch, True)
    plan, masks = plan_rows(tbatch), row_masks(tbatch)
    padded = 0
    for k in ROW_KEYS:
        n = masks[k].numel()
        assert int((plan[k] < n).sum()) == int(masks[k].sum())
        padded += int((plan[k] == n).sum())
    assert padded > 0


# ---------------------------------------------------------------------------------------------- same numbers
def test_cpu_fp32_padding_on_vs_off(model, tbatch, monkeypatch):
    for name, b in _cases(tbatch).items():
        _switch(monkeypatch, False)
        off = _run(model, b, "cpu", _net_fwd, SEED_FIXED_SHAPES + 1)
        _switch(monkeypatch, True)
        on = _run(model, b, "cpu", _net_fwd, SEED_FIXED_SHAPES + 1)
        r = _same(off, on)
        print("cpu fp32 padding on vs off", name, r)
        assert r["out"] <= TOL and r["loss"] <= TOL and r["grad"] <= TOL, (name, r)


def test_cpu_fp32_padded_against_the_answer_key(model, tbatch, monkeypatch):
    _switch(monkeypatch, True)
    for name, b in _cases(tbatch).items():
        r = _same(_run(model, b, "cpu", reference_forward, SEED_FIXED_SHAPES + 2),
                  _run(model, b, "cpu", _net_fwd, SEED_FIXED_SHAPES + 2))
        print("cpu fp32 padded vs reference", name, r)
        assert r["out"] <= TOL and r["loss"] <= TOL and r["grad"] <= TOL, (name, r)


@pytest.mark.parametrize("fixed", [True, False])
def test_cpu_fp32_lists_found_ahead_of_time(model, tbatch, monkeypatch, fixed):
    _switch(monkeypatch, fixed)
    for name, b in _cases(tbatch).items():
        r = _same(_run(model, b, "cpu", _net_fwd, SEED_FIXED_SHAPES + 3),
                  _run(model, b, "cpu", _with_plan, SEED_FIXED_SHAPES + 3))
        print("cpu fp32 plan_rows vs found", fixed, name, r)
        assert r["out"] <= TOL and r["loss"] <= TOL and r["grad"] <= TOL, (name, r)


def test_cpu_fp32_small_gpu_path(model, tbatch, monkeypatch):
    """The small-GPU path forced on the CPU: lists found ahead of time and padded, move rows not merged."""
    import vespasian.model5.net as net

    _switch(monkeypatch, True)
    monkeypatch.setattr(net, "merges_moves", lambda device, rows: False)
    for name, b in _cases(tbatch).items():
        r = _same(_run(model, b, "cpu", reference_forward, SEED_FIXED_SHAPES + 4),
                  _run(model, b, "cpu", _with_plan, SEED_FIXED_SHAPES + 4))
        print("cpu fp32 small-gpu path vs reference", name, r)
        assert r["out"] <= TOL and r["loss"] <= TOL and r["grad"] <= TOL, (name, r)


def test_acting_batch_with_plan(model, tbatch, monkeypatch):
    """The actor's batch (no opponent arrays, eval, no gradient) with the lists found ahead of time."""
    from vespasian.model5.batch import Batch5

    _switch(monkeypatch, True)
    acting = Batch5({k: v for k, v in tbatch.items() if not k.startswith("o_")})
    m = copy.deepcopy(model).eval()
    with torch.no_grad():
        oa, ob = reference_forward(m, acting), _with_plan(m, acting)
    assert ob.pred_logits is None
    assert _diff(ob.logits, oa.logits) <= TOL and _diff(ob.value, oa.value) <= TOL


# ------------------------------------------------------------------------------------------- shapes are fixed
def test_shapes_are_fixed_over_many_minibatches(tbatch, monkeypatch):
    """Minibatches drawn at random (as the trainer draws them): the unpadded list lengths take many values, the
    padded ones only a few (at most 8 here; the test batch is small, so its counts spread wider, relative to the
    grid step, than a minibatch of 512 does)."""
    from vespasian.model5.net import MOVE_FIRST, ROW_KEYS, pad_index, plan_from_masks, row_masks, unique_move_rows

    _switch(monkeypatch, True)
    g = torch.Generator().manual_seed(SEED_FIXED_SHAPES + 5)
    masks = row_masks(tbatch)
    B = len(tbatch)
    mb = max(8, B // 2)
    raw = {k: set() for k in (*ROW_KEYS, MOVE_FIRST)}
    pad = {k: set() for k in raw}
    for _ in range(60):
        ic = torch.randperm(B, generator=g)[:mb]
        plan = plan_from_masks({k: m[ic] for k, m in masks.items()})
        for k in ROW_KEYS:
            raw[k].add(int(masks[k][ic].sum()))
            pad[k].add(int(plan[k].shape[0]))
        first, inv = unique_move_rows(tbatch["move_cat"][ic], tbatch["move_num"][ic])
        raw[MOVE_FIRST].add(len(first))
        pad[MOVE_FIRST].add(int(pad_index(first, inv.shape[0], True).shape[0]))
    print({k: (len(raw[k]), len(pad[k]), sorted(pad[k])) for k in raw})
    for k in raw:
        assert len(pad[k]) <= 8, (k, sorted(pad[k]))
    assert sum(len(v) for v in raw.values()) >= 4 * sum(len(v) for v in pad.values())


def test_fast_trainer_hands_the_model_padded_lists(model, tbatch, monkeypatch):
    """FastPPOTrainer gives every minibatch its padded lists (and padded distinct move rows), and the model uses
    them (no list is found inside the forward pass). Without ppo5.INPUTS_ONCE, which hands it other lists of the same
    lengths (tests/phase5/test_inputs5.py)."""
    import vespasian.model5.net as net
    from vespasian.train import ppo, ppo5
    from vespasian.train.ppo import PPOConfig, Rollout

    monkeypatch.setattr(ppo5, "INPUTS_ONCE", False)
    _switch(monkeypatch, True)
    monkeypatch.setattr(ppo, "MINIBATCH", 48)
    monkeypatch.setattr(ppo5, "MINIBATCH", 48)
    seen, found = [], []
    real_fwd = net.FullNet.forward

    def fwd(self, b, predict=True):
        seen.append({k: int(b[k].shape[0]) for k in (*net.ROW_KEYS, net.MOVE_FIRST) if k in b})
        return real_fwd(self, b, predict)

    real_which = net._which
    monkeypatch.setattr(net.FullNet, "forward", fwd)
    monkeypatch.setattr(net, "_which", lambda *a: found.append(1) or real_which(*a))
    cfg = PPOConfig(lr=3e-4, entropy_coef=0.01, batch_size=len(tbatch), gae_lambda=0.95)
    tr = ppo5.FastPPOTrainer(copy.deepcopy(model), cfg, seed=SEED_FIXED_SHAPES + 6)
    actions, old_logp, adv, ret, label = _ppo_inputs(tbatch, SEED_FIXED_SHAPES + 7)
    ro = Rollout(batch=tbatch, actions=actions, old_logp=old_logp, old_value=torch.rand(len(tbatch)),
                 advantages=adv, returns=ret, opp_label=label)
    n_found_before = len(found)
    st = tr.update(ro)
    assert st["minibatches"] > 2 and not st["skipped"]
    mbs = [s for s in seen if net.ROWS_FACT in s]
    assert len(mbs) == st["minibatches"]
    assert all(set(s) == {*net.ROW_KEYS, net.MOVE_FIRST} for s in mbs)
    # the lists were found on the CPU by plan_from_masks (whose _which calls happen outside the forward pass): the
    # forward passes themselves found none (every _which call is accounted for by the plan: 4 per minibatch)
    assert len(found) - n_found_before == 4 * st["minibatches"]


# ------------------------------------------------------------------------------------------------ Mac GPU
mps = pytest.mark.skipif(not torch.backends.mps.is_available(), reason="no Mac GPU")


@mps
def test_mps_fp32_padding_on_vs_off(model, tbatch, monkeypatch):
    for name, b in _cases(tbatch).items():
        _switch(monkeypatch, False)
        off = _run(model, b, "mps", _net_fwd, SEED_FIXED_SHAPES + 8)
        _switch(monkeypatch, True)
        on = _run(model, b, "mps", _net_fwd, SEED_FIXED_SHAPES + 8)
        on_plan = _run(model, b, "mps", _with_plan, SEED_FIXED_SHAPES + 8)
        for what, r in (("found", _same(off, on)), ("plan_rows", _same(off, on_plan))):
            print("mps fp32 padding on vs off", what, name, r)
            assert r["out"] <= 10 * TOL and r["loss"] <= 10 * TOL and r["grad"] <= 10 * TOL, (name, what, r)


@mps
def test_mps_fp32_small_batch_packing_against_the_answer_key(model, tbatch, monkeypatch):
    """PACK_SMALL_GPU on: a batch below PACK_MIN_ROWS packs on the GPU (lists from plan_rows, as the actor sends
    them); the same numbers as the answer key."""
    import vespasian.model5.net as net

    _switch(monkeypatch, True)
    monkeypatch.setattr(net, "PACK_SMALL_GPU", True)
    for name, b in _cases(tbatch).items():
        assert len(b) < net.PACK_MIN_ROWS
        r = _same(_run(model, b, "mps", reference_forward, SEED_FIXED_SHAPES + 9),
                  _run(model, b, "mps", _with_plan, SEED_FIXED_SHAPES + 9))
        print("mps fp32 small-batch packing vs reference", name, r)
        assert r["out"] <= 10 * TOL and r["loss"] <= 10 * TOL and r["grad"] <= 10 * TOL, (name, r)
