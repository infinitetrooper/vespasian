"""The split learner step (vespasian/train/split.py): each minibatch's gradient worked out in two parts, on two devices at the
same time, is the gradient of the whole minibatch, and training with it is FastPPOTrainer's training. Written before the code.

    at double precision       the two parts' sum is the whole's gradient to rounding (1e-10), and a wrong denominator is not
    share 1.0                 everything on the first device: FastPPOTrainer with flat_adam, bit for bit
    share 0.5 at fp32         several updates: within TOL, which is held against the noise of merely adding a minibatch's
                              rows in another order, and which two planted errors break
    the two copies            the same weights after every step; the not-a-number guard, saving, loading, the shuffle
    the learner's process     a real one, through the ring, with the block and without it

Both devices are the processor here; the last test is the Mac's (GPU and processor).
"""
from __future__ import annotations

import copy
import json
import threading
import time
from types import SimpleNamespace

import pytest
import torch

from tests.phase5 import learner5
from tests.phase5.test_plan_ahead5 import _repeat, _rollout, same_training, tbatch  # noqa: F401 (a fixture)
from vespasian.league import model_api
from vespasian.model5 import inputs, net
from vespasian.selfplay import learner
from vespasian.train import ppo, ppo5, split
from vespasian.train.flatadam import FlatAdam

SEED = 52301
MB = 48
STATS = ("policy_loss", "value_loss", "pred_loss", "entropy", "pred_acc", "pred_acc_first_pass", "approx_kl", "clip_frac",
         "grad_norm")
EXACT = ("passes", "minibatches", "optimizer_steps", "pred_labels", "nonfinite", "skipped", "samples")
# fp32, share 0.5 against the whole minibatch: how far apart the trained weights may be, as a part of how far training moved
# them (2-norms over all weights), and the statistics. test_split_training_is_the_whole_ones_within_rounding prints what it finds
TOL = 5e-4
STAT_TOL = 5e-6
exact = pytest.mark.skipif(not learner5.cpu_rounds_ends_alike(), reason="this processor rounds a tensor's end differently")


@pytest.fixture(autouse=True)
def _small(monkeypatch):
    monkeypatch.setattr(ppo5, "MINIBATCH", MB)
    monkeypatch.setattr(ppo5, "FLAT_ADAM", True)
    n = torch.get_num_threads()
    torch.set_num_threads(2)
    yield
    torch.set_num_threads(n)


def _trainer(share=None, *, seed=9, model=None, lr=3e-3, **cfg):
    """FastPPOTrainer (share None) or the split one, from the same weights."""
    m = model if model is not None else model_api.build(model_api.tiny_config(), seed=5)
    c = ppo.PPOConfig(lr=lr, entropy_coef=0.01, batch_size=200, gae_lambda=0.95, **cfg)
    if share is None:
        return ppo5.FastPPOTrainer(m, c, seed=seed)
    return split.SplitPPOTrainer(m, c, seed=seed, second="cpu", share=share)


def _up(tr, batch, updates, nan_at=None, first=0):
    out = []
    for k in range(first, first + updates):
        ro = _rollout(batch, SEED + k)
        if nan_at is not None and k == nan_at[0]:
            ro.returns[nan_at[1]] = float("nan")
        out.append(tr.update(ro, measure_share=k == 0))
    return out


def _flat(ps):
    return torch.cat([p.detach().reshape(-1) for p in ps])


def _copies_agree(tr):
    a, b = tr.model.state_dict(), tr.copy.state_dict()
    return list(a) == list(b) and all(torch.equal(a[k].cpu(), b[k]) for k in a)


# ------------------------------------------------------------------------------------------------ double precision
@pytest.fixture
def doubles(monkeypatch):
    """Everything that asks for fp32 gets fp64 (the model and the losses cast by name)."""
    monkeypatch.setattr(torch, "float32", torch.float64)
    monkeypatch.setattr(torch.Tensor, "float", torch.Tensor.double)
    monkeypatch.setattr(net, "_CONSTS", {})
    torch.set_default_dtype(torch.float64)
    yield
    torch.set_default_dtype(getattr(torch, "float"))


def _gradients(monkeypatch, tr, batch):
    """Every step's gradient before the clip, and the statistics."""
    got = []
    real = ppo5._clip_and_step

    def step(params, opt, most):
        got.append(torch.cat([p.grad.reshape(-1) for p in params]).clone())
        return real(params, opt, most)

    with monkeypatch.context() as c:
        c.setattr(ppo5, "_clip_and_step", step)
        st = _up(tr, batch, 1)[0]
    return got, st


def _gap(a, b):
    return float((a - b).abs().max() / b.abs().max())


@pytest.mark.parametrize("share", [0.5, 0.29, 0.9])
def test_at_double_precision_the_parts_add_up_to_the_whole_minibatch(tbatch, monkeypatch, doubles, share):      # noqa: F811
    b = _repeat(tbatch, 131, 1)                                     # (its last minibatch is a short one: 35 rows)
    tiny = lambda: model_api.build(model_api.tiny_config(), seed=5).double()                          # noqa: E731
    want, st = _gradients(monkeypatch, _trainer(model=tiny()), b)
    got, sp = _gradients(monkeypatch, _trainer(share, model=tiny()), b)
    assert want[0].dtype == got[0].dtype == torch.float64 and len(want) == len(got) == 6
    gaps = [_gap(g, w) for g, w in zip(got, want)]
    print(f"share {share}: largest gradient gap, step 1: {gaps[0]:.1e}; steps 1 to 6: {max(gaps):.1e}")
    assert gaps[0] < 1e-10 and max(gaps) < 1e-8                      # (from step 2 on the weights carry the first gaps)
    assert all(sp[k] == st[k] for k in EXACT) and all(sp[k] == pytest.approx(st[k], rel=1e-8) for k in (*STATS, "grad_share"))

    real = ppo5.lean_losses
    monkeypatch.setattr(ppo5, "lean_losses", lambda *a, whole: real(*a, whole=(whole[0], 0.99 * whole[1])))
    assert _gap(_gradients(monkeypatch, _trainer(share, model=tiny()), b)[0][0], want[0]) > 1e-5       # it can fail


# ------------------------------------------------------------------------------------------------ share 1.0
@exact
@pytest.mark.parametrize("pad", [False, True])
def test_everything_on_the_first_device_is_the_fast_trainer_bit_for_bit(tbatch, monkeypatch, pad):              # noqa: F811
    monkeypatch.setattr(net, "PAD_ON_CPU", pad)                     # (the GPU's padded lists)
    b = _repeat(tbatch, 200, 4)
    a, s = _trainer(), _trainer(1.0)
    same_training((a, _up(a, b, 4)), (s, _up(s, b, 4)))
    assert s.opt.fallbacks == {} and _copies_agree(s)


@exact
def test_a_skipped_update_is_undone_as_there(tbatch):                                                            # noqa: F811
    for at in (0, 1):                                               # at the first one there is no optimiser state yet
        b = _repeat(tbatch, 200, 12)
        a, s = _trainer(), _trainer(1.0)
        got = _up(s, b, 3, nan_at=(at, 60))
        assert [x["skipped"] for x in got] == [k == at for k in range(3)]
        same_training((a, _up(a, b, 3, nan_at=(at, 60))), (s, got))


# ------------------------------------------------------------------------------------------------ fp32, share 0.5
def _other_order(monkeypatch):
    """The same minibatches with their rows in another order: only the order of the sums differs."""
    real, g = torch.randperm, torch.Generator().manual_seed(SEED)

    def randperm(n, generator=None):
        p = real(n, generator=generator)
        return torch.cat([x[real(len(x), generator=g)] for x in p.split(MB)])

    monkeypatch.setattr(torch, "randperm", randperm)


def _apart(a, b, start):
    """(weights apart as a part of how far training moved them, the statistics' largest difference)"""
    (ta, sa), (tb, sb) = a, b
    wa, wb = _flat(ta.model.parameters()), _flat(tb.model.parameters())
    assert all(x[k] == y[k] for x, y in zip(sa, sb, strict=True) for k in EXACT)
    return float((wa - wb).norm() / (wa - start).norm()), max(learner5._diff(x[k], y[k]) for x, y in zip(sa, sb) for k in STATS)


def test_split_training_is_the_whole_ones_within_rounding(tbatch, monkeypatch):                                  # noqa: F811
    b = _repeat(tbatch, 200, 21)
    start = _flat(_trainer().model.parameters()).clone()

    def run(share=None, lr=3e-3):
        tr = _trainer(share, lr=lr)
        return tr, _up(tr, b, 5)

    fast = run()
    found = {f"share {x}": _apart(fast, run(x), start) for x in (0.5, 0.67)}
    with monkeypatch.context() as c:
        _other_order(c)
        found["the whole one, rows in another order"] = _apart(fast, run(), start)
    planted = {"learning rate off by 1e-3": _apart(fast, run(0.5, lr=3e-3 * 1.001), start)}
    real = ppo5.lean_losses
    with monkeypatch.context() as c:
        c.setattr(ppo5, "lean_losses", lambda *a, whole: real(*a, whole=(whole[0], whole[1] + (len(a[1]) == 24))))
        planted["predictions divided by one label too many"] = _apart(fast, run(0.5), start)
    for k, (w, s) in {**found, **planted}.items():
        print(f"{k}: weights {w:.1e}, statistics {s:.1e}")
    assert all(w < TOL and s < STAT_TOL for w, s in found.values()), found
    assert all(w > 2 * TOL for w, _ in planted.values()), planted


# ------------------------------------------------------------------------------------------------ the two copies
def test_both_copies_are_the_same_after_every_step_and_after_a_skip(tbatch, monkeypatch):                        # noqa: F811
    b = _repeat(tbatch, 200, 30)
    tr = _trainer(0.5)
    seen, real = [], tr._spread

    def spread():
        real()
        seen.append(_copies_agree(tr))

    monkeypatch.setattr(tr, "_spread", spread)
    _up(tr, b, 1)
    assert seen == [True] * 10
    weights, opt = copy.deepcopy(tr.model.state_dict()), tr.opt.state_dict()
    assert _up(tr, b, 1, nan_at=(1, 3), first=1)[0]["skipped"] and _copies_agree(tr) and tr.skipped_updates == 1
    assert all(torch.equal(v, tr.model.state_dict()[k]) for k, v in weights.items())
    after = tr.opt.state_dict()
    assert all(torch.equal(opt["state"][i][k], after["state"][i][k]) for i in opt["state"] for k in opt["state"][i])


@exact
@pytest.mark.parametrize("saver, loader", [(0.5, 0.5), (None, 1.0), (1.0, None)])
def test_a_save_goes_on_in_either_trainer(tbatch, tmp_path, saver, loader):                                      # noqa: F811
    """Through the learner's own commands. loader's next updates are those of the trainer that was never interrupted, whose
    kind at share 1.0 and None is the same to the last bit; the shuffle goes on too."""
    b = _repeat(tbatch, 200, 14)
    ctl = {"version": SimpleNamespace(value=3)}
    kw = {"lr_schedule": "adaptive", "target_kl": 0.015, "lr_min": 1e-5, "lr_max": 1e-2}
    a = _trainer(saver, **kw)
    _up(a, b, 2)
    assert learner._command({"t": "save", "path": str(tmp_path / "s")}, a.model, a, tmp_path / "w", ctl, [], 2)["ok"]
    c = _trainer(loader, seed=1, model=model_api.build(model_api.tiny_config(), seed=6), **kw)
    _up(c, b, 1)                                                    # (it held other weights and moments)
    r = learner._command({"t": "load", "path": str(tmp_path / "s")}, c.model, c, tmp_path / "w", ctl, [], 2)
    assert r["ok"] and r["lr"] == a.current_lr()
    a.fresh = True
    same = _up(a, b, 2, first=2), _up(c, b, 2, first=2)
    c.skipped_updates = a.skipped_updates
    same_training((a, same[0]), (c, same[1]))


def test_the_minibatches_are_the_fast_trainers(tbatch, monkeypatch):                                             # noqa: F811
    """Part one's rows, then part two's, are the minibatch as FastPPOTrainer has it; the parts are cut where the share says."""
    b, seen = _repeat(tbatch, 131, 5), []
    real = inputs.RolloutInputs._lists
    monkeypatch.setattr(inputs.RolloutInputs, "_lists", lambda self, ic: seen.append(ic.tolist()) or real(self, ic))
    a, s = _trainer(), _trainer(0.67)
    _up(a, b, 1)
    whole, seen[:] = list(seen), []
    _up(s, b, 1)
    one, two = seen[:6], seen[6:]
    assert [x + y for x, y in zip(one, two, strict=True)] == whole
    assert [(len(x), len(y)) for x, y in zip(one, two)] == 2 * [(32, 16), (32, 16), (23, 12)]
    assert torch.equal(a.gen.get_state(), s.gen.get_state())


# ------------------------------------------------------------------------------------------------ how it runs
def test_the_first_part_runs_beside_the_second_and_its_errors_surface(tbatch, monkeypatch):                      # noqa: F811
    b, spans = _repeat(tbatch, 96, 6), {}
    tr = _trainer(0.5)
    real = tr._gradient
    meet = threading.Barrier(2, timeout=60)                          # both parts must be under way at once to pass it

    def gradient(part, i):
        meet.wait()
        spans.setdefault(threading.current_thread() is threading.main_thread(), set()).add(threading.get_ident())
        return real(part, i)

    monkeypatch.setattr(tr, "_gradient", gradient)
    _up(tr, b, 2)
    assert {k: len(v) for k, v in spans.items()} == {True: 1, False: 1}                 # one helper thread, for good

    for failing in (0, 1):
        t = _trainer(0.5)
        inner = t._gradient

        def broken(part, i, inner=inner, failing=failing):
            if part is t.parts[failing] and i == 1:
                raise RuntimeError(f"part {failing} broke")
            return inner(part, i)

        monkeypatch.setattr(t, "_gradient", broken)
        with pytest.raises(RuntimeError, match=f"part {failing} broke"):
            _up(t, b, 1)


def test_what_it_does_not_do_is_refused(tbatch):                                                                # noqa: F811
    m = model_api.build(model_api.tiny_config(), seed=5)
    c = ppo.PPOConfig()
    for bad in (0, 0.0, -0.5, 1.5, float("nan"), True, "0.5", None, 0.001):
        with pytest.raises(ValueError, match="share"):
            split.SplitPPOTrainer(m, c, second="cpu", share=bad)
    with pytest.raises(ValueError, match="device"):
        split.SplitPPOTrainer(m, c, second="mps", share=0.5)
    for kw in ({"amp": True}, {"compile": True}):
        with pytest.raises(ValueError, match="full precision"):
            split.SplitPPOTrainer(m, c, second="cpu", share=0.5, **kw)
    from vespasian.model.net import ThinNet

    with pytest.raises(ValueError, match="full model"):
        split.SplitPPOTrainer(ThinNet(width=32), c, second="cpu", share=0.5)
    ro = _rollout(tbatch, 1)
    n = len(tbatch)
    ro.la = (torch.zeros(n, 2, dtype=torch.long), torch.zeros(n, 2))
    with pytest.raises(ValueError, match="look-ahead"):
        _trainer(0.5).update(ro)


@pytest.mark.parametrize("block, match", [
    ([0.5], "object"), ({"share": 0.5}, "device"), ({"device": "mps", "share": 0.5}, "device"), ({"device": "cpu"}, "share"),
    ({"device": "cpu", "share": 1.5}, "share"), ({"device": "cpu", "share": 0.5, "rows": 3}, "rows"),
    ({"device": "cpu", "share": 0.5, "threads": 0}, "threads"), ({"device": "cpu", "share": 0.5, "threads": True}, "threads")])
def test_a_wrong_block_is_refused(block, match):
    with pytest.raises(ValueError, match=match):
        split.check_split(block)


# ------------------------------------------------------------------------------------------------ the learner's process
def _process(tmp_path, rows, arrays, **more):
    """A real learner process: two updates' data through the ring -> (its start message, its metrics rows, last weights)."""
    import dataclasses
    import multiprocessing as mp

    from tests.phase5.test_pack5 import _traj
    from vespasian.model5.pack import pack5
    from vespasian.selfplay.ring import Ring

    blocks, ns, opp, nums = _traj(rows, arrays, k=24)
    record, bs = pack5(blocks, ns, opp, **nums), 2 * len(blocks)
    ctx = mp.get_context("spawn")
    ring = Ring.create(16 << 20, ctx)
    spec = {"width": 0, "model": "full5", "arch": model_api.arch_of(model_api.tiny_config()), "any_size": True, "init_seed": 3,
            "trainer_seed": 4, "ppo": dataclasses.asdict(ppo.PPOConfig(batch_size=bs)), "batch_size": bs, "device": "cpu",
            "amp": False, "compile": False, "weights_path": str(tmp_path / "w.pt"), "metrics_path": str(tmp_path / "m.jsonl"),
            "threads": 1, "learner_options": {"flat_adam": True}, "nan_updates": [1], **more}
    lp = learner.LearnerProc(spec, ring, ctx)
    try:
        lp.start()
        for _ in range(6):
            assert ring.put(record, len(blocks))
        until = time.monotonic() + 120
        while lp.updates() < 3 and time.monotonic() < until:
            lp.check()
            time.sleep(0.01)
        lp.stop()
    finally:
        if lp.proc is not None and lp.proc.is_alive():
            lp.proc.kill()
        ring.close()
        ring.unlink()
    out = [json.loads(x) for x in (tmp_path / "m.jsonl").read_text().splitlines()]
    return lp.info, out, learner.load_weights(tmp_path / "w.pt")


def test_the_learner_process_with_the_block_and_without_it(multi, tmp_path):
    got, block = {}, {"device": "cpu", "share": 0.5, "threads": 1}
    for name, more in (("plain", {}), ("split", {"split": block})):
        (tmp_path / name).mkdir()
        got[name] = _process(tmp_path / name, *multi, **more)
    (i0, r0, w0), (i1, r1, w1) = got["plain"], got["split"]
    assert "split" not in i0 and not any("split" in r for r in r0)
    assert i1["split"] == block and i1["sha256"] == i0["sha256"]
    assert len(r0) == len(r1) == 3 and all(r["split"] == block for r in r1)
    assert [r["skipped"] for r in r0] == [r["skipped"] for r in r1] == [False, True, False]
    for a, b in zip(r0, r1):
        assert a["version"] == b["version"] and a["pred_labels"] == b["pred_labels"]
        assert a["skipped"] or all(b[k] == pytest.approx(a[k], rel=1e-3, abs=1e-5) for k in ("policy_loss", "value_loss", "grad_norm"))
    assert w0.keys() == w1.keys() and all(torch.allclose(w0[k], w1[k], atol=1e-5) for k in w0)


def test_the_reference_trainer_cannot_split(multi, tmp_path):
    with pytest.raises(learner.LearnerError, match="only the fast trainer"):
        _process(tmp_path, *multi, trainer="reference", split={"device": "cpu", "share": 0.5})


# ------------------------------------------------------------------------------------------------ the Mac
@pytest.mark.skipif(not torch.backends.mps.is_available(), reason="no Mac GPU")
def test_mps_and_the_processor_train_as_the_gpu_alone(tbatch):                                                   # noqa: F811
    """The GPU does not repeat itself, so the mark is a loose one; the copies and the saved state are exact."""
    b = _repeat(tbatch, 200, 21)
    out = []
    for share in (None, 0.5):
        m = model_api.build(model_api.tiny_config(), seed=5).to("mps")
        c = ppo.PPOConfig(lr=3e-4, batch_size=200)
        tr = ppo5.FastPPOTrainer(m, c, device="mps", seed=9) if share is None else \
            split.SplitPPOTrainer(m, c, device="mps", seed=9, second="cpu", share=share)
        out.append((tr, _up(tr, b, 2)))
    (a, sa), (s, ss) = out
    assert _copies_agree(s) and type(s.opt) is FlatAdam and s.opt.fallbacks == {}
    assert all(x[k] == y[k] for x, y in zip(sa, ss) for k in EXACT)
    assert max(learner5._diff(x[k], y[k]) for x, y in zip(sa, ss) for k in STATS) < 1e-2
    a.opt.load_state_dict(s.opt.state_dict()), s.opt.load_state_dict(a.opt.state_dict())
    assert all(p.device.type == "cpu" for p in s.params)
