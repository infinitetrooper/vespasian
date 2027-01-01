"""KernelAdam (vespasian/train/kerneladam.py, ppo5.ADAM_KERNEL): the gradient clip and Adam's step as three GPU kernels of our own.

Measured against what a run does without it, ppo5._clip_and_step with FlatAdam. Everywhere: the class itself, with the kernels'
arithmetic done by numpy, operation by operation (Emulated). On a Mac only: the kernels.

How close: weights within 5e-7 and moments within 1e-5 of the parameter's largest, the norm within 1e-5. Not bit for bit, because
the norm is added up in another order (1,024 numbers in 8 lanes, then those sums, where PyTorch takes each parameter's norm and
then the norm of the norms), so the clip's factor can differ in its last bits, and with it every moment. float32 is good to 6e-8
and a lane adds 128 numbers up, so the sum is off by 8e-6 at the very worst and by less than 1e-6 usually. Adam divides the
factor out again, so the weights hardly see it: a step moves one by about the learning rate, 3e-4, and the Mac's benchmark found
them at most 8.9e-8 apart after three steps.
"""
from __future__ import annotations

import copy
from types import SimpleNamespace

import numpy as np
import pytest
import torch

from tests.phase5.test_flatadam5 import same_state
from tests.phase5.test_plan_ahead5 import _repeat, _rollout, _train, same_training, tbatch  # noqa: F401 (a fixture)
from vespasian.model5 import net
from vespasian.selfplay import learner
from vespasian.train import kerneladam, ppo5
from vespasian.train.flatadam import FlatAdam
from vespasian.train.kerneladam import KernelAdam

SEED = 51801
WEIGHTS, MOMENTS = 5e-7, 1e-5
mps = pytest.mark.skipif(not torch.backends.mps.is_available(), reason="no Mac GPU")


class Emulated:
    """kerneladam.SOURCE's kernels in numpy float32: the same operations in the same order, on the same buffers."""

    def __init__(self):
        self.jobs = []

    def sumsq(self, g, part, *, threads):
        self.jobs.append("sumsq")
        x = g.numpy().reshape(threads, 128, 2, 4)
        s = np.zeros((threads, 2, 4), np.float32)
        for c in range(128):
            s += x[:, c] * x[:, c]
        s = s[:, 0] + s[:, 1]
        part.numpy()[:] = (s[:, 0] + s[:, 1]) + (s[:, 2] + s[:, 3])

    def clip(self, part, out, parts, max_norm, scale, *, threads):
        self.jobs.append("clip")
        assert threads == 1 and parts == part.numel()
        f = np.float32
        total = lost = f(0)
        with np.errstate(invalid="ignore"):                  # (infinity less infinity)
            for x in part.numpy():
                y = x - lost
                t = total + y
                lost = (t - total) - y
                total = t
        norm = np.sqrt(total) / f(scale)
        factor = f(max_norm) / (norm + f(1e-6))
        out.numpy()[:] = norm, (f(1) if factor > 1 else factor) / f(scale)

    def adam(self, w, m, v, g, clip, k, *, threads):
        self.jobs.append("adam")
        assert 4 * threads == w.numel() == m.numel() == v.numel() == g.numel()
        w, m, v, g = (x.numpy() for x in (w, m, v, g))
        b2, a1, a2, root, eps, step = np.array(k, np.float32)
        g = g * clip.numpy()[1]
        m += a1 * (g - m)
        v[:] = v * b2 + (a2 * g) * g
        w += step * (m / (np.sqrt(v) / root + eps))


@pytest.fixture
def emulated(monkeypatch):
    lib = Emulated()
    monkeypatch.setattr(kerneladam, "_lib", lambda: lib)
    return lib


SMALL = [(7, 5), (1,), (3,), (1, 1100), (), (16, 33), (2, 1, 9)]


@pytest.fixture(scope="module")
def shapes():
    """The real model's parameters."""
    s = [tuple(p.shape) for p in net.make_model5(seed=SEED).parameters() if p.requires_grad]
    assert len(s) == 191 and sum(int(np.prod(x)) for x in s) == 5_014_791
    return s


class Pair:
    """The same weights under FlatAdam and KernelAdam, fed the same gradients."""

    def __init__(self, shapes, device="cpu", lr=3e-4):
        self.g = torch.Generator().manual_seed(SEED)
        start = [torch.randn(s, generator=self.g) * 0.1 for s in shapes]
        self.ps = [[torch.nn.Parameter(x.clone().to(device)) for x in start] for _ in range(2)]
        self.opts = [cls(ps, lr=lr) for cls, ps in zip((FlatAdam, KernelAdam), self.ps)]

    def grads(self, norm):
        gs = [torch.randn(p.shape, generator=self.g) for p in self.ps[0]]
        size = norm / float(torch.cat([x.reshape(-1) for x in gs]).double().norm())
        for ps in self.ps:
            for p, x in zip(ps, gs):
                p.grad = (x * size).to(p.device)

    def step(self, norm, scale=1.0):
        """One step of both with a gradient of this size -> the norm each says it had."""
        self.grads(norm * scale)
        totals = [float(ppo5._clip_and_step(ps, o, ppo5.MAX_GRAD_NORM, scale)) for ps, o in zip(self.ps, self.opts)]
        assert totals[0] == pytest.approx(norm, rel=1e-4) and totals[1] == pytest.approx(totals[0], rel=MOMENTS)
        return totals

    def check(self):
        far = {"weights": 0.0, "moments": 0.0}

        def off(k, a, b):
            far[k] = max(far[k], float((a - b).abs().max() / a.abs().max().clamp(min=1e-30)))

        states = [o.state_dict() for o in self.opts]
        assert states[0]["param_groups"] == states[1]["param_groups"]
        for i, (a, b) in enumerate(zip(*self.ps)):
            off("weights", a.detach(), b.detach())
            sa, sb = (s["state"][i] for s in states)
            assert list(sa) == list(sb) and torch.equal(sa["step"], sb["step"])
            for k in ("exp_avg", "exp_avg_sq"):
                off("moments", sa[k], sb[k])
        print("furthest apart:", far)
        assert far["weights"] <= WEIGHTS and far["moments"] <= MOMENTS
        assert self.opts[1].fallbacks == {}


def three_steps(t):
    """A step that is clipped, one that is not, and one at another learning rate."""
    assert t.step(2.2)[0] > ppo5.MAX_GRAD_NORM
    assert t.step(0.1)[0] < ppo5.MAX_GRAD_NORM
    for o in t.opts:
        o.param_groups[0]["lr"] = 1e-4
    t.step(0.9)
    t.check()


# ------------------------------------------------------------------------------------------------ the arithmetic
def test_three_steps_on_the_real_shapes(shapes, emulated):
    three_steps(Pair(shapes))
    assert emulated.jobs == ["sumsq", "clip", "adam"] * 3


def test_a_plain_step_has_no_clip(emulated):
    t = Pair(SMALL)
    for _ in range(3):
        t.grads(2.2)
        for o in t.opts:
            o.step()
    t.check()


@pytest.mark.parametrize("norm", [0.1, 2.2])
def test_the_loss_scale_is_taken_out(emulated, norm):
    t = Pair(SMALL)
    for _ in range(3):
        t.step(norm, scale=ppo5.LOSS_SCALE)
    t.check()


def gone_bad(device="cpu"):
    for bad in (float("nan"), float("inf")):
        t = Pair(SMALL, device)
        t.step(1.0)
        t.grads(1.0)
        for ps in t.ps:
            ps[3].grad[0, 7] = bad
        totals = [ppo5._clip_and_step(ps, o, 0.5) for ps, o in zip(t.ps, t.opts)]
        assert not any(torch.isfinite(x) for x in totals)
        assert not any(all(torch.isfinite(p).all() for p in ps) for ps in t.ps)


def test_a_number_gone_bad_shows_in_the_norm_and_the_weights(emulated):
    """The trainer's guard reads both, and undoes the update."""
    gone_bad()


# ------------------------------------------------------------------------------------------------ the weights' place
def test_the_weights_are_windows_on_one_tensor_wherever_they_were_put(emulated):
    t = Pair(SMALL)
    o, ps = t.opts[1], t.ps[1]
    for _ in range(2):
        t.step(1.0)
        home = o._weights.untyped_storage().data_ptr()
        for p in ps:
            assert p.untyped_storage().data_ptr() == home
            assert p.storage_offset() % 4 == 0               # the kernels here and in metal.py read four numbers at a time
        with torch.no_grad():
            ps[2].data = ps[2].detach().clone() + 1           # somebody gives a parameter another tensor
            t.ps[0][2].add_(1)
    t.step(1.0)
    t.check()
    assert o._weights.numel() % kerneladam.CHUNK == 0


def test_autograd_and_kept_tables_see_that_the_weights_changed(emulated):
    """What a kernel writes torch does not count (net.KEEP_TABLES reads the count)."""
    t = Pair(SMALL)
    t.step(1.0)
    before = [p._version for p in t.ps[1]]
    t.step(1.0)
    assert all(p._version > n for p, n in zip(t.ps[1], before))


def test_a_missing_gradient_goes_to_adam(emulated):
    t = Pair(SMALL)
    t.step(1.0)
    t.grads(1.0)
    for ps, o in zip(t.ps, t.opts):
        ps[1].grad = None
        ppo5._clip_and_step(ps, o, 0.5)
    assert emulated.jobs == ["sumsq", "clip", "adam"]
    assert t.opts[1].fallbacks == {"a parameter has no gradient": 1}
    assert all(torch.allclose(a, b, rtol=0, atol=1e-6) for a, b in zip(*t.ps))


# ------------------------------------------------------------------------------------------------ states and files
def swap(t):
    """Each optimiser goes on from the other's state, as a run whose option changed at a restart."""
    a, b = (copy.deepcopy(o.state_dict()) for o in t.opts)
    assert {k: [(x, v.shape, v.dtype) for x, v in s.items()] for k, s in a["state"].items()} == {
        k: [(x, v.shape, v.dtype) for x, v in s.items()] for k, s in b["state"].items()}
    for s in b["state"].values():                                        # the numbers alone, not a window on the flat tensor
        assert all(v.untyped_storage().nbytes() == v.numel() * 4 for v in s.values())
    t.opts[0].load_state_dict(b), t.opts[1].load_state_dict(a)
    same_state(t.opts[0].state_dict(), b), same_state(t.opts[1].state_dict(), a)


def test_states_swap_with_flat_adams(emulated):
    t = Pair(SMALL)
    for _ in range(2):
        t.step(1.0)
        swap(t)
    t.step(1.0)
    t.check()


def test_a_copy_steps_on_its_own(emulated):
    t = Pair(SMALL)
    t.step(1.0)
    o = copy.deepcopy(t.opts[1])
    ps, before = o.param_groups[0]["params"], [p.detach().clone() for p in t.ps[1]]
    for p in ps:
        p.grad = torch.ones_like(p)
    ppo5._clip_and_step(ps, o, 0.5)
    assert all(torch.equal(p, x) for p, x in zip(t.ps[1], before)) and not torch.equal(ps[0], before[0])


# ------------------------------------------------------------------------------------------------ in the trainer
def _pair(b, monkeypatch, **kw):
    """The trainer with FlatAdam, and with KernelAdam, which it takes by itself only on the Mac's GPU."""
    off = _train(b, monkeypatch, FLAT_ADAM=True, **kw)
    with monkeypatch.context() as c:
        c.setattr(ppo5, "FlatAdam", KernelAdam)
        on = _train(b, monkeypatch, FLAT_ADAM=True, **kw)
    assert type(off[0].opt) is FlatAdam and type(on[0].opt) is KernelAdam
    return off, on


def _near(off, on):
    """The two trainings end within 0.1% of the way they went. A weight whose gradient is all rounding moves as far as any other under
    Adam, so a few dozen of the 239,000 drift by up to 3e-4: FlatAdam with its clip factor off by 1e-7 does the same (0.004 to
    0.011% of the way; KernelAdam 0.010%)."""
    from vespasian.league import model_api

    flat = lambda ps: torch.cat([p.detach().reshape(-1) for p in ps])      # noqa: E731
    a, b, start = (flat(ps) for ps in (off[0].params, on[0].params, model_api.build(model_api.tiny_config(), seed=5).parameters()))
    assert (a - b).norm() <= 1e-3 * (a - start).norm()
    for x, y in zip(off[1], on[1]):
        assert x["skipped"] == y["skipped"]
        assert x["skipped"] or x["grad_norm"] == pytest.approx(y["grad_norm"], rel=1e-4)


@pytest.mark.parametrize("nan_at", [None, (0, 60), (1, 60)])
def test_training_with_it(tbatch, monkeypatch, emulated, nan_at):        # noqa: F811
    """Also with an update that is undone, at the first of which there is no state yet."""
    off, on = _pair(_repeat(tbatch, 200, 15), monkeypatch, nan_at=nan_at)
    assert [s["skipped"] for s in on[1]] == [nan_at is not None and nan_at[0] == k for k in range(2)]
    _near(off, on)
    assert emulated.jobs and on[0].opt.fallbacks == {}


def test_a_run_changes_the_option_at_a_restart(tbatch, monkeypatch, emulated, tmp_path):      # noqa: F811
    """The learner's save and load commands: each goes on from the other's file."""
    from vespasian.selfplay.ahead import Ahead

    b = _repeat(tbatch, 200, 16)
    off, on = _pair(b, monkeypatch)

    def command(t, tr, name):
        r = learner._command({"t": t, "path": str(tmp_path / name)}, tr.model, tr, SimpleNamespace(write=lambda state: None),
                             {"version": SimpleNamespace(value=3)}, Ahead(None, 1, None, None), 2)
        assert r["ok"], r

    command("save", off[0], "flat"), command("save", on[0], "kernel")
    sizes = [(tmp_path / x).stat().st_size for x in ("flat", "kernel")]
    assert abs(sizes[0] - sizes[1]) <= 0.01 * sizes[0]
    command("load", off[0], "kernel"), command("load", on[0], "flat")
    _near(*((tr, [tr.update(_rollout(b, SEED))]) for tr in (off[0], on[0])))


# ------------------------------------------------------------------------------------------------ off is off
def test_it_is_off_and_then_none_of_it_runs(tbatch, monkeypatch):        # noqa: F811
    assert ppo5.ADAM_KERNEL is False and learner.learner_options()["adam_kernel"] is False

    def never(*a, **k):
        raise AssertionError("KernelAdam without the option")

    b = _repeat(tbatch, 100, 17)
    before = _train(b, monkeypatch, FLAT_ADAM=True)
    for name in ("__init__", "flat_grad", "step_flat", "_bind"):
        monkeypatch.setattr(KernelAdam, name, never)
    monkeypatch.setattr(kerneladam, "_lib", never)
    same_training(before, _train(b, monkeypatch, FLAT_ADAM=True))
    assert type(_train(b, monkeypatch, FLAT_ADAM=False, updates=1)[0].opt) is torch.optim.Adam
    # on, but not on the Mac's GPU: FlatAdam, as without it
    same_training(before, _train(b, monkeypatch, FLAT_ADAM=True, ADAM_KERNEL=True))


def test_it_needs_flat_adam():
    both = {"flat_adam": True, "adam_kernel": True}
    assert learner.check_learner_options(both) == both
    for o in ({"adam_kernel": True}, {"adam_kernel": True, "flat_adam": False}):
        with pytest.raises(ValueError, match="flat_adam"):
            learner.check_learner_options(o)
    assert learner.check_learner_options({"adam_kernel": False}) == {"adam_kernel": False}


# ------------------------------------------------------------------------------------------------ the kernels, on a Mac
@mps
def test_mps_three_steps_on_the_real_shapes(shapes):
    three_steps(Pair(shapes, "mps"))


@mps
@pytest.mark.parametrize("norm", [0.1, 2.2])
def test_mps_the_loss_scale_is_taken_out(norm):
    t = Pair(SMALL, "mps")
    for _ in range(3):
        t.step(norm, scale=ppo5.LOSS_SCALE)
    t.check()


@mps
def test_mps_a_number_gone_bad_shows_in_the_norm_and_the_weights():
    gone_bad("mps")


@mps
def test_mps_states_swap_with_flat_adams(shapes):
    t = Pair(shapes, "mps")
    for _ in range(2):
        t.step(1.0)
        swap(t)
    t.step(1.0)
    t.check()


@mps
def test_mps_the_trainer_takes_it_and_a_model_on_its_weights_answers_the_same(tbatch, monkeypatch):        # noqa: F811
    """After the steps the model's weights are windows on one tensor: a model with tensors of its own gives the same answers."""
    for k in ("FLAT_ADAM", "ADAM_KERNEL"):
        monkeypatch.setattr(ppo5, k, True)
    from vespasian.league import model_api
    from vespasian.train.ppo import PPOConfig

    b = _repeat(tbatch, 200, 18)
    m = model_api.build(model_api.tiny_config(), seed=5).to("mps")
    tr = ppo5.FastPPOTrainer(m, PPOConfig(lr=3e-3, entropy_coef=0.01, batch_size=200, gae_lambda=0.95), device="mps", seed=9)
    st = tr.update(_rollout(b, SEED))
    assert type(tr.opt) is KernelAdam and tr.opt.fallbacks == {} and not st["skipped"]
    own = model_api.build(model_api.tiny_config(), seed=6).to("mps")
    own.load_state_dict(m.state_dict())
    m.eval(), own.eval()
    with torch.no_grad():
        x, y = (k(b.to("mps"), predict=False) for k in (m, own))
    can = torch.isfinite(x.logits)
    assert torch.equal(can, torch.isfinite(y.logits))
    assert (x.logits[can] - y.logits[can]).abs().max() < 1e-4 and (x.value - y.value).abs().max() < 1e-5
