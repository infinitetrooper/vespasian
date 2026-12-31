"""What the model reads from a batch, worked out apart from the weights (vespasian/model5/inputs.py), changes no number.

    net.MERGE_INPUTS (on)     a pass on a plain batch: the inputs in few operations, then the same reads, products and sums
    ppo5.INPUTS_ONCE (on)     a rollout's inputs once per update; each minibatch reads its rows
    ppo5.LEAN_LOSS (on)       the losses with fewer operations

All exact on the CPU, at full and half precision, with the GPU's padded lists and without: outputs, losses, every gradient,
and after whole updates the weights, Adam's state, every statistic and the shuffle's state. On the Mac's GPU, which does not
repeat itself, the inputs (no float sums) must be the same bits and the outputs and gradients within test_net5_speed's marks.
"""
from __future__ import annotations

import random

import pytest
import torch

from tests.phase5.test_fixed_shapes5 import _cases, _same, _switch
from tests.phase5.test_model_switches5 import _run, _twins
from tests.phase5.test_net5_speed import TOL, _ppo_inputs, _training_batch
from tests.phase5.test_plan_ahead5 import _perms, _repeat, _train, same_training
from vespasian.model5 import inputs, net
from vespasian.model5.batch import Batch5, collate5
from vespasian.selfplay import learner
from vespasian.train import ppo, ppo5

SEED = 52101
mps = pytest.mark.skipif(not torch.backends.mps.is_available(), reason="no Mac GPU")


@pytest.fixture(scope="module")
def tbatch(multi):
    return _training_batch(multi[1])


@pytest.fixture(scope="module")
def model():
    return net.make_model5(seed=SEED)


@pytest.fixture(scope="module")
def small():
    from vespasian.league import model_api

    return model_api.build(model_api.tiny_config(), seed=SEED)      # (half precision is slow on a CPU)


def _outside(batch):
    b = Batch5({k: v.clone() for k, v in batch.items()})
    b["joint"][:, 3] = torch.tensor([-1, 40])                       # indices that name no option
    b["joint"][:, 4, 0] = 26
    return b


def _all(batch):
    return {**_cases(batch), "two moves match": _twins(batch), "one position": batch.index(torch.tensor([5])),
            "outside": _outside(batch)}


def _path(monkeypatch, path):
    """The CPU's own path; the GPU's padded lists; the GPU's small batches (nothing packed, nothing checked)."""
    _switch(monkeypatch, path != "cpu")
    if path != "cpu":
        monkeypatch.setattr(net, "_checks_itself", lambda device: False)
    if path == "unpacked":
        monkeypatch.setattr(net, "packs", lambda device, rows: False)
        monkeypatch.setattr(net, "merges_moves", lambda device, rows: False)


def _equal(a, b):
    return len(a) == len(b) and all(torch.equal(x, y) for x, y in zip(a, b))


# ------------------------------------------------------------------------------------------------ MERGE_INPUTS
@pytest.mark.parametrize("path", ["cpu", "padded", "unpacked"])
@pytest.mark.parametrize("amp", [False, True])
def test_outputs_and_gradients_are_the_old_paths(model, small, tbatch, monkeypatch, amp, path):
    _path(monkeypatch, path)
    model = small if amp else model
    old = []
    real = net.FullNet.trunk
    monkeypatch.setattr(net.FullNet, "trunk", lambda self, b: old.append(1) or real(self, b))
    for name, b in _all(tbatch).items():
        monkeypatch.setattr(net, "MERGE_INPUTS", False)
        off = _run(model, b, amp)
        assert len(old) == 1, name
        monkeypatch.setattr(net, "MERGE_INPUTS", True)
        assert _equal(off, _run(model, b, amp)), name
        assert len(old) == 1, name                                   # (the new path does not run the old trunk)
        old.clear()


def test_a_wrong_input_would_be_seen(model, tbatch):
    want = _run(model, tbatch)
    for k in ("mon_in", "f_who", "p_tok", "o_f1", "mv_vec"):
        i = inputs.make_inputs(tbatch)
        i[k] = i[k].roll(1, 0)
        with torch.no_grad():
            o = model(i)
        assert not (torch.equal(o.logits, want[0]) and torch.equal(o.pred_logits, want[2])), k


@pytest.mark.parametrize("path", ["cpu", "padded", "unpacked"])
def test_a_playing_model_answers_the_same_from_1_to_256_positions(model, real_arrays, monkeypatch, path):
    _path(monkeypatch, path)
    rng = random.Random(SEED)
    m = model.eval()
    for n in (1, 3, 16, 100, 256):
        b = collate5([real_arrays[i] for i in rng.choices(range(len(real_arrays)), k=n)])
        for off in (torch.no_grad, torch.inference_mode):
            got = []
            for on in (False, True):
                monkeypatch.setattr(net, "MERGE_INPUTS", on)
                with off():
                    o = m(b, predict=False)
                    got.append((o.logits.clone(), o.value.clone(), *(x.clone() for x in m.pair_parts(b))))
            with off():
                o = m(inputs.make_inputs(b), predict=False)
            assert _equal(*got) and torch.equal(o.logits, got[0][0]) and torch.equal(o.value, got[0][1]), n


def test_the_model_without_a_prediction_head(model, tbatch, monkeypatch):
    bare = model.drop_prediction_head().eval()
    with torch.no_grad():
        on = bare(tbatch)
        monkeypatch.setattr(net, "MERGE_INPUTS", False)
        off = bare(tbatch)
    assert on.pred_logits is None and torch.equal(on.logits, off.logits) and torch.equal(on.value, off.value)


# ------------------------------------------------------------------------------------------------ INPUTS_ONCE
def _mixed(tbatch):
    b = _repeat(tbatch, 130, 1)
    return Batch5({k: torch.cat([v[:-4], w[-4:]]) for (k, v), w in zip(b.items(), _twins(b).values())})


@pytest.mark.parametrize("path", ["cpu", "padded"])
def test_a_rollouts_inputs_give_what_each_minibatchs_give(small, tbatch, monkeypatch, path):
    """Outputs and gradients of every minibatch: the batch's own rows on the old path against the rollout's tables. Batches
    of any kind: no preview, only previews, no facts, masked rows still named, two moves alike, no opponent arrays."""
    _path(monkeypatch, path)
    model, few = small, {**_all(tbatch), "mixed": _mixed(tbatch)}
    for name, b in few.items():
        perms = _perms(len(b), SEED + 2)
        size = max(1, len(b) // 2 - 3)
        monkeypatch.setattr(ppo5, "MINIBATCH", size)
        plans = ppo5.plans_ahead(b, perms, torch.device("cpu"))
        ready = inputs.RolloutInputs(b, perms, size, "cpu")
        steps = [ic for perm in perms for ic in perm.split(size)]
        assert len(steps) == len(plans)
        for i, ic in list(enumerate(steps))[:3]:
            mb = b.index(ic)
            mb.update(plans[i])
            monkeypatch.setattr(net, "MERGE_INPUTS", False)
            off = _run(model, mb, seed=SEED + 1)
            monkeypatch.setattr(net, "MERGE_INPUTS", True)
            got = ready.minibatch(i, ic)
            for p in model.parameters():
                p.grad = None
            out = model(got)
            parts = ppo.ppo_losses(out, *_ppo_inputs(mb, SEED + 1))
            total = ppo._total(parts, 0.01)[0]
            total.backward()
            on = [out.logits.detach(), out.value.detach(), out.pred_logits.detach(), total.detach(),
                  *(x.detach() for x in parts), *(p.grad if p.grad is not None else torch.zeros(()) for p in model.parameters())]
            assert _equal(off, on), (name, i)


def test_the_lists_are_as_long_as_the_plans(tbatch, monkeypatch):
    """The same few shapes reach the GPU (net.FIXED_SHAPES), and each list stands for the same rows."""
    _path(monkeypatch, "padded")
    monkeypatch.setattr(ppo5, "MINIBATCH", 48)
    perms = _perms(len(tbatch), SEED + 5)
    ready = inputs.RolloutInputs(tbatch, perms, 48, "cpu")
    at = {net.ROWS_FACT: "f_move", net.ROWS_OPT: "p_at", net.ROWS_O_OPT: "o_at", net.ROWS_PRE: "pre", net.MOVE_FIRST: "mv_vec"}
    for i, plan in enumerate(ppo5.plans_ahead(tbatch, perms, torch.device("cpu"))):
        got = ready.minibatch(i, perms.reshape(-1)[i * 48:(i + 1) * 48]) if i < -(-len(tbatch) // 48) else ready._plans[i]
        assert all(got[v].shape[0] == plan[k].shape[0] for k, v in at.items())
        assert all(torch.equal(got[at[k]], plan[k]) for k in (net.ROWS_OPT, net.ROWS_O_OPT, net.ROWS_PRE))
        assert torch.equal(got["mv_inv"], plan[net.MOVE_INV])


def test_a_rollout_without_opponent_arrays(model, tbatch):
    b = Batch5({k: v for k, v in tbatch.items() if not k.startswith("o_")})
    perms = _perms(len(b), 3)
    ready = inputs.RolloutInputs(b, perms, len(b), "cpu")
    with torch.no_grad():
        got, want = model(ready.minibatch(0, perms[0])), model(b.index(perms[0]))
    assert got.pred_logits is None and torch.equal(got.logits, want.logits) and torch.equal(got.value, want.value)


ALL_OFF = [(net, "MERGE_INPUTS"), (ppo5, "INPUTS_ONCE"), (ppo5, "LEAN_LOSS")]


def _trained(batch, monkeypatch, on, **kw):
    for (mod, name), v in zip(ALL_OFF, on):
        monkeypatch.setattr(mod, name, v)
    return _train(batch, monkeypatch, **kw)


@pytest.mark.parametrize("path", ["cpu", "padded"])
@pytest.mark.parametrize("amp", [False, True])
def test_three_updates_are_bit_for_bit_the_same(tbatch, monkeypatch, amp, path):
    _path(monkeypatch, path)
    b = _repeat(tbatch, 200, 4)
    made = []
    real = inputs.RolloutInputs.__init__
    monkeypatch.setattr(inputs.RolloutInputs, "__init__", lambda self, *a, **k: made.append(1) or real(self, *a, **k))
    off = _trained(b, monkeypatch, (False, False, False), amp=amp, updates=3)
    assert not made and not any(s["skipped"] for s in off[1])
    for on in ((True, False, False), (False, False, True), (True, True, False), (True, True, True)):
        same_training(off, _trained(b, monkeypatch, on, amp=amp, updates=3))
    assert len(made) == 6


def test_a_nan_is_skipped_and_undone_the_same(tbatch, monkeypatch):
    b = _repeat(tbatch, 200, 7)
    off = _trained(b, monkeypatch, (False,) * 3, updates=3, nan_at=(1, 77))
    on = _trained(b, monkeypatch, (True,) * 3, updates=3, nan_at=(1, 77))
    assert [s["skipped"] for s in on[1]] == [False, True, False]
    same_training(off, on)


@pytest.mark.parametrize("path", ["cpu", "padded"])
@pytest.mark.parametrize("cfg", [{}, {"accumulate": 2}, {"accumulate": 2, "keep": 0.5}, {"minibatch": 96}])
def test_one_pass_makes_its_inputs_step_by_step(tbatch, monkeypatch, cfg, path):
    """The same training to the last bit as on the old path, with only one step's rows worked out at a time."""
    _path(monkeypatch, path)
    monkeypatch.setattr(ppo, "MINIBATCH", 48)
    b, cfg = _repeat(tbatch, 192, 4), {"passes": 1, **cfg}
    off = _trained(b, monkeypatch, (False, False, "keep" in cfg), updates=2, cfg=cfg)      # (keep needs LEAN_LOSS)
    made, real = [], inputs.RolloutInputs.__init__
    monkeypatch.setattr(inputs.RolloutInputs, "__init__", lambda self, b, *a, **k: made.append(len(b)) or real(self, b, *a, **k))
    same_training(off, _trained(b, monkeypatch, (True,) * 3, updates=2, cfg=cfg))
    step = cfg.get("minibatch", 48) * cfg.get("accumulate", 1)
    assert made == [step] * (2 * int(192 * cfg.get("keep", 1)) // step)
    same_training(_trained(_repeat(tbatch, 150, 4), monkeypatch, (False,) * 3, cfg={"passes": 1}),
                  _trained(_repeat(tbatch, 150, 4), monkeypatch, (True,) * 3, cfg={"passes": 1}))      # a short last one


def test_twin_moves_train_the_same(tbatch, monkeypatch):
    b = _mixed(tbatch)
    same_training(_trained(b, monkeypatch, (False,) * 3), _trained(b, monkeypatch, (True,) * 3))


# ------------------------------------------------------------------------------------------------ LEAN_LOSS
def test_the_lean_losses_are_the_losses(tbatch):
    g = torch.Generator().manual_seed(SEED)
    b = tbatch
    for case in range(6):
        logits = torch.randn(b["opt_mask"].shape, generator=g).masked_fill(~b["opt_mask"], float("-inf"))
        pred = torch.randn(b["o_opt_mask"].shape, generator=g).masked_fill(~b["o_opt_mask"], float("-inf"))
        value = torch.rand(len(b), generator=g)
        t = list(_ppo_inputs(b, SEED + case))
        if case == 1:
            t[4] = torch.full_like(t[4], -1)                         # no label at all
        if case == 2:
            pred = None
        if case == 3:
            logits[2, 0], logits[3, 0] = float("nan"), float("inf")
        if case == 4:
            pred[1] = float("-inf")                                  # a position without opponent options has no label
            t[4][1] = -1
        got = []
        for f, whole in ((ppo.ppo_losses, lambda p: ppo._total(p, 0.01)[0]), (ppo5.lean_losses, lambda p: ppo5._lean_total(p, 0.01))):
            x = [y if y is None else y.clone().requires_grad_() for y in (logits, value, pred)]
            parts = f(net.NetOut5(*x), *t)
            total = whole(parts)
            total.backward()
            got.append([total.detach(), *(p.detach() for p in parts), *(y.grad for y in x if y is not None)])
        assert all(torch.equal(p.nan_to_num(7e7), q.nan_to_num(7e7)) and torch.equal(p.isnan(), q.isnan())
                   for p, q in zip(*got, strict=True)), case


# ------------------------------------------------------------------------------------------------ the switches, the count
def test_the_switches_are_on_and_the_learner_knows_them():
    d = learner.learner_options()
    assert net.MERGE_INPUTS is ppo5.INPUTS_ONCE is ppo5.LEAN_LOSS is True
    assert d["merge_inputs"] and d["inputs_once"] and d["lean_loss"]


def test_the_step_sends_far_fewer_operations(real_rows):
    """The counting tool runs, and what it counts went down (the numbers of 2026-12-25 are in docs/decisions.md)."""
    from tests.phase5 import step_ops

    before = learner.learner_options(), net.packs, net.PAD_ON_CPU
    raw = [(r["block"], r["n"], None, 0, -1.0, 0.5, 0.1 * i, 1.0, -1, 0.5) for i, r in enumerate(real_rows) if r["n"] > 1]
    r = step_ops.measure((raw * 40)[:1100], steps=1, arch={"width": 32, "layers": 1}, any_size=True, repeats=1)
    off, on = r["off"]["operations per step"], r["on"]["operations per step"]
    assert on["forward"] < 0.6 * off["forward"] and on["gather"] < 0.75 * off["gather"]
    assert on["loss"] < off["loss"] and on["backward"] < off["backward"]
    for n in (100, 3):
        a, b = r["off"][f"chooser, {n} positions"], r["on"][f"chooser, {n} positions"]
        assert b["operations, inputs ready"] < b["operations"] < a["operations"]
    assert before == (learner.learner_options(), net.packs, net.PAD_ON_CPU)


# ------------------------------------------------------------------------------------------------ the Mac's GPU
@mps
def test_mps_the_inputs_are_the_same_bits(tbatch, monkeypatch):
    """Made on the CPU for the GPU, made there, and read out of a rollout's tables: no float sum in them, so no rounding."""
    monkeypatch.setattr(net, "PAD_ON_CPU", True)
    for n in (3, 40, 200):
        b = _repeat(tbatch, n, n)
        b.update({net.PROPS_ONE: True} if net.props_one(b) else {})
        there = {k: v.to("mps") if torch.is_tensor(v) else v for k, v in b.items()}
        cpu, gpu = inputs.make_inputs(b, "mps"), inputs.make_inputs(there)
        assert set(cpu) == set(gpu)
        for k, v in gpu.items():
            if k == "no_pre":   # a shortcut flag, not data: only set when the inputs are made on the CPU (inputs.py)
                assert cpu[k] or not v, (n, k)
                continue
            assert torch.equal(v.cpu(), cpu[k]) if torch.is_tensor(v) else v == cpu[k], (n, k)
        perms = _perms(n, 1)
        which = perms.reshape(-1)[64:128] if n > 64 else perms[0]
        a, c = (inputs.RolloutInputs(b, perms, 64, d).minibatch(int(n > 64), which.to(d)) for d in ("cpu", "mps"))
        for k in ("mon_in", "act_in", "p_in", "o_in", "p_ix", "f_cnt", "mon_names"):
            assert torch.equal(a[k], c[k].cpu()), (n, k)
        plain = Batch5({k: v for k, v in b.items() if torch.is_tensor(v)})                      # (as a rollout's: no flag)
        steps = [inputs.InputsAhead(plain, perms[0], 64, 1, d) for d in ("cpu", "mps")]
        for x in steps:
            x.now.send()
        for i, ic in enumerate(perms[0].split(64)):
            a, c = (s.minibatch(i, ic.to(d)) for s, d in zip(steps, ("cpu", "mps")))
            assert all(torch.equal(v, c[k].cpu()) for k, v in a.items() if torch.is_tensor(v) and v.dtype != torch.int64), n


@mps
def test_mps_outputs_losses_and_gradients_on_and_off(model, tbatch, monkeypatch):
    from tests.phase5.test_fixed_shapes5 import _net_fwd
    from tests.phase5.test_fixed_shapes5 import _run as run

    for name, b in {"small": tbatch, "large": _repeat(tbatch, 300, 2)}.items():
        monkeypatch.setattr(net, "MERGE_INPUTS", False)
        off = run(model, b, "mps", _net_fwd, SEED + 8)
        monkeypatch.setattr(net, "MERGE_INPUTS", True)
        r = _same(off, run(model, b, "mps", _net_fwd, SEED + 8))
        print("mps fp32 merged inputs on vs off", name, r)
        assert max(r.values()) <= 10 * TOL, (name, r)


@mps
@pytest.mark.parametrize("passes", [1, 2])
def test_mps_updates_on_and_off_stay_close(tbatch, monkeypatch, passes):
    from vespasian.league import model_api

    monkeypatch.setattr(ppo5, "MINIBATCH", 48)
    b, got = _repeat(tbatch, 150, 3), []
    actions, old_logp, adv, ret, label = _ppo_inputs(b, SEED)
    for on in (False, True):
        for mod, name in ALL_OFF:
            monkeypatch.setattr(mod, name, on)
        m = model_api.build(model_api.tiny_config(), seed=5).to("mps")
        tr = ppo5.FastPPOTrainer(m, ppo.PPOConfig(lr=1e-4, batch_size=len(b), passes=passes), device="mps", seed=9)
        s = tr.update(ppo.Rollout(batch=b, actions=actions, old_logp=old_logp, old_value=ret, advantages=adv, returns=ret,
                                  opp_label=label))
        assert not s["skipped"]
        got.append((s, [p.detach().cpu() for p in m.parameters()]))
    assert abs(got[0][0]["policy_loss"] - got[1][0]["policy_loss"]) < 1e-3
    assert max(float((x - y).abs().max()) for x, y in zip(got[0][1], got[1][1])) < 1e-3
