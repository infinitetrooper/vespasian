"""FlatAdam (vespasian/train/flatadam.py) is torch.optim.Adam(foreach=True) bit for bit (on the GPU and on an x86 processor), with its moments in two flat tensors:
through missing gradients, learning-rate changes, states swapped with the plain kind, the trainer's restore, saving and
loading; and its saved states are the plain kind's (same keys, same bytes of numbers, same file size).
"""
from __future__ import annotations

import copy
import io
import pickle

import pytest
import torch

from tests.phase5.test_plan_ahead5 import _repeat, _train, same_training, tbatch  # noqa: F401 (a fixture)
from tests.phase5 import learner5
from vespasian.train import ppo5
from vespasian.train.flatadam import FlatAdam

SEED = 51701
# The M1's processor rounds the last few numbers of a tensor in another way than the rest (seen 2026-12-25), and where a tensor
# ends is what FlatAdam changes: equal to the last bit is then not to be had there. It is for the GPU, which has its own test.
exact = pytest.mark.skipif(not learner5.cpu_rounds_ends_alike(), reason="this processor rounds a tensor's end differently")
# sizes whose last elements leave a vector kernel's step, beside the model's own kinds
SHAPES = [(224, 896), (896,), (1,), (3,), (7, 5), (1, 224), (3, 64, 224), (500, 224), (17,), (16, 33), (2, 1, 9), ()]


def params(seed=SEED):
    g = torch.Generator().manual_seed(seed)
    return [torch.nn.Parameter(torch.randn(s, generator=g)) for s in SHAPES]


class Two:
    """The same parameters under both optimisers, fed the same gradients."""

    def __init__(self, seed=SEED, lr=3e-4):
        self.pa, self.pb = params(seed), params(seed)
        self.a, self.b = torch.optim.Adam(self.pa, lr=lr, foreach=True), FlatAdam(self.pb, lr=lr)
        self.g = torch.Generator().manual_seed(seed + 1)

    def grads(self, missing=()):
        for i, (x, y) in enumerate(zip(self.pa, self.pb)):
            size = 10.0 ** float(torch.randint(-30, 6, (1,), generator=self.g))
            v = torch.randn(x.shape, generator=self.g) * size
            x.grad, y.grad = (None, None) if i in missing else (v.clone(), v.clone())

    def step(self, n=1, missing=()):
        for _ in range(n):
            self.grads(missing)
            self.a.step()
            self.b.step()
            self.check()

    def check(self):
        assert all(torch.equal(x, y) for x, y in zip(self.pa, self.pb))
        same_state(self.a.state_dict(), self.b.state_dict())


def same_state(a, b):
    assert a["param_groups"] == b["param_groups"] and list(a["state"]) == list(b["state"])
    for i, sa in a["state"].items():
        sb = b["state"][i]
        assert list(sa) == list(sb)
        for k in sa:
            assert sa[k].dtype == sb[k].dtype and sa[k].shape == sb[k].shape and torch.equal(sa[k], sb[k]), (i, k)


@pytest.fixture(params=[1, 3])
def threads(request):
    n = torch.get_num_threads()
    torch.set_num_threads(request.param)
    yield request.param
    torch.set_num_threads(n)


# ------------------------------------------------------------------------------------------------ the arithmetic
@exact
def test_forty_steps(threads):
    t = Two()
    t.step(40)
    assert t.b.fallbacks == {} and t.b._flat is not None
    m = t.b._flat[0]
    assert all(t.b.state[p]["exp_avg"].untyped_storage().data_ptr() == m.untyped_storage().data_ptr() for p in t.pb)


@exact
def test_a_missing_gradient_falls_back_and_is_counted(capsys):
    t = Two()
    t.step(3)
    t.step(1, missing=(4,))
    assert t.b.fallbacks == {"a parameter has no gradient": 1}
    t.step(5)                                     # the step counts now differ for good: Adam's own step every time
    assert t.b.fallbacks["the parameters' step counts differ"] == 5
    err = capsys.readouterr().err
    assert err.count("no gradient") == err.count("step counts differ") == 1             # said once each


@exact
def test_a_parameter_that_gets_its_first_gradient_late():
    t = Two()
    t.step(2, missing=(0, 5))
    assert len(t.b.state) == len(t.pb) - 2
    t.step(3)


@exact
def test_a_missing_gradient_at_the_first_step_of_all_leaves_no_empty_state():
    t = Two()
    t.grads(missing=(1,))
    assert t.b.flat_grad() is None and len(t.b.state) == 0
    t.step(1, missing=(1,))
    assert t.pb[1] not in t.b.state


@exact
def test_a_learning_rate_change():
    t = Two()
    t.step(4)
    for o in (t.a, t.b):
        o.param_groups[0]["lr"] = 4.5e-4
    t.step(4)
    assert t.b.fallbacks == {}


@pytest.mark.parametrize("group", [{"weight_decay": 0.1}, {"amsgrad": True}, {"maximize": True}])
def test_settings_it_does_not_cover_go_to_adam(group):
    t = Two()
    for o in (t.a, t.b):
        o.param_groups[0].update(group)
    t.step(3)
    assert sum(t.b.fallbacks.values()) == 3


def test_two_groups_or_two_kinds_of_numbers_go_to_adam():
    for change in ("groups", "dtype"):
        out = []
        for cls in (lambda p: torch.optim.Adam(p, lr=1e-3, foreach=True), lambda p: FlatAdam(p, lr=1e-3)):
            ps = params()
            if change == "dtype":
                ps[1] = torch.nn.Parameter(ps[1].detach().double())
            o = cls([{"params": ps[:3]}, {"params": ps[3:]}] if change == "groups" else ps)
            for p in ps:
                p.grad = torch.ones_like(p)
            o.step()
            out.append(ps)
        assert sum(o.fallbacks.values()) == 1 and all(torch.equal(x, y) for x, y in zip(*out))


@exact
def test_a_nan_goes_where_adam_puts_it():
    t = Two()
    t.step(2)
    t.grads()
    for ps in (t.pa, t.pb):
        ps[3].grad[1] = float("nan")
        ps[4].grad[0, 0] = float("inf")
    t.a.step(), t.b.step()
    for x, y in zip(t.pa, t.pb):
        assert torch.equal(torch.isnan(x), torch.isnan(y)) and torch.equal(torch.nan_to_num(x), torch.nan_to_num(y))


# ------------------------------------------------------------------------------------------------ states and files
@exact
def test_states_swap_between_the_two_kinds():
    t = Two()
    t.step(3)
    sa, sb = copy.deepcopy(t.a.state_dict()), t.b.state_dict()
    a2, b2 = torch.optim.Adam(t.pa, lr=1.0, foreach=True), FlatAdam(t.pb, lr=1.0)
    a2.load_state_dict(sb), b2.load_state_dict(sa)
    t.a, t.b = a2, b2
    t.step(3)
    t.b.load_state_dict(copy.deepcopy(t.a.state_dict()))        # into one that already holds flat moments
    t.step(3)
    t.b.load_state_dict(t.b.state_dict())
    t.step(2)
    assert t.b.fallbacks == {}


def test_a_loaded_state_is_not_written_into():
    t = Two()
    t.step(2)
    sd = t.b.state_dict()
    keep = copy.deepcopy(sd["state"])
    b = FlatAdam(params(), lr=1.0)
    b.load_state_dict(sd)
    for p in b.param_groups[0]["params"]:
        p.grad = torch.ones_like(p)
    b.step()
    assert all(torch.equal(sd["state"][i][k], keep[i][k]) for i in keep for k in ("exp_avg", "exp_avg_sq"))


@exact
def test_a_state_dict_is_not_changed_by_later_steps_nor_a_window_on_the_flat_tensors():
    t = Two()
    t.step(2)
    sd = t.b.state_dict()
    keep = copy.deepcopy(sd)
    for s in sd["state"].values():
        for k in ("exp_avg", "exp_avg_sq"):
            assert s[k].untyped_storage().nbytes() == s[k].numel() * 4
    t.step(2)
    same_state(sd, keep)


@exact
def test_a_saved_file_is_the_plain_kinds(tmp_path):
    """Whole states, one parameter's state on its own, and through the league's own savers."""
    from vespasian.league import guard

    t = Two()
    t.step(3)

    def size(obj, how=lambda x: x):
        f = io.BytesIO()
        torch.save(how(obj), f)
        f.seek(0)
        return len(f.getvalue()), torch.load(f, weights_only=True)

    for how in (lambda x: x, guard._cpu, copy.deepcopy):
        (na, a), (nb, b) = size(t.a.state_dict(), how), size(t.b.state_dict(), how)
        same_state(a, b)
        assert abs(na - nb) <= 0.01 * na
    assert size(t.b.state_dict()["state"][2])[0] < 4096          # a 1-number parameter's state, alone
    guard.atomic_torch_save({"optimizer": guard._cpu(t.b.state_dict())}, tmp_path / "o.pt")
    raw = torch.load(tmp_path / "o.pt", map_location="cpu", weights_only=True)
    same_state(raw["optimizer"], t.a.state_dict())
    t.a.load_state_dict(copy.deepcopy(raw["optimizer"])), t.b.load_state_dict(raw["optimizer"])
    t.step(2)


@pytest.mark.parametrize("how", [copy.deepcopy, lambda o: pickle.loads(pickle.dumps(o))])
@exact
def test_a_copy_steps_on_its_own(how):
    t = Two()
    t.step(2)
    a, b = how(t.a), how(t.b)
    same_state(a.state_dict(), b.state_dict())
    before = t.b.state_dict()
    for o in (a, b):
        for p in o.param_groups[0]["params"]:
            p.grad = torch.ones_like(p)
        o.step()
    same_state(a.state_dict(), b.state_dict())
    assert all(torch.equal(x, y) for x, y in zip(a.param_groups[0]["params"], b.param_groups[0]["params"]))
    same_state(before, t.b.state_dict())


@exact
def test_a_cleared_state_starts_again():
    t = Two()
    t.step(3)
    t.a.state.clear(), t.b.state.clear()
    t.step(3)
    assert t.b.fallbacks == {}


# ------------------------------------------------------------------------------------------------ in the trainer
def _pair(b, monkeypatch, **kw):
    """The trainer with grouped Adam (what it picks on the Mac's GPU) and with FLAT_ADAM."""
    real = ppo5.FastPPOTrainer.__init__

    def grouped(self, *a, **k):
        real(self, *a, **k)
        self.opt = torch.optim.Adam(self.params, lr=self.cfg.lr, foreach=True)

    with monkeypatch.context() as c:
        c.setattr(ppo5.FastPPOTrainer, "__init__", grouped)
        off = _train(b, monkeypatch, FLAT_ADAM=False, **kw)
    on = _train(b, monkeypatch, FLAT_ADAM=True, **kw)
    assert type(on[0].opt) is FlatAdam and type(off[0].opt) is torch.optim.Adam
    return off, on


@pytest.mark.parametrize("amp", [False, True])
@exact
def test_training_with_it_is_bit_for_bit_the_same(tbatch, monkeypatch, amp):          # noqa: F811
    off, on = _pair(_repeat(tbatch, 200, 11), monkeypatch, amp=amp, updates=3)
    same_training(off, on)
    assert on[0].opt.fallbacks == {} and not any(s["skipped"] for s in on[1])


@pytest.mark.parametrize("at", [0, 1])
@exact
def test_a_skipped_update_is_undone_the_same(tbatch, monkeypatch, at):               # noqa: F811
    """At the first update there is no state yet: undoing clears it."""
    off, on = _pair(_repeat(tbatch, 200, 12), monkeypatch, updates=3, nan_at=(at, 60))
    assert [s["skipped"] for s in on[1]] == [k == at for k in range(3)]
    same_training(off, on)
    assert on[0].opt.fallbacks == {}


@exact
def test_a_hook_that_drops_a_gradient_in_training_falls_back(tbatch, monkeypatch):   # noqa: F811
    """One parameter loses its gradient at one minibatch: that clip and that step are the grouped ones."""
    n = []
    b = _repeat(tbatch, 100, 13)

    def run(flat):
        n.clear()

        with monkeypatch.context() as c:
            made = ppo5.FastPPOTrainer.__init__

            def init(self, *a, **k):
                made(self, *a, **k)
                if not flat:
                    self.opt = torch.optim.Adam(self.params, lr=self.cfg.lr, foreach=True)

            def back(self, *a, **k):
                r = torch.autograd.backward(self, *a, **k)
                n.append(1)
                if len(n) == 3:
                    trainer[0].params[7].grad = None
                return r

            trainer = []
            c.setattr(ppo5.FastPPOTrainer, "__init__", lambda s, *a, **k: (init(s, *a, **k), trainer.append(s))[0])
            c.setattr(torch.Tensor, "backward", back)
            return _train(b, monkeypatch, FLAT_ADAM=flat, updates=1)

    off, on = run(False), run(True)
    same_training(off, on)
    assert on[0].opt.fallbacks == {"a parameter has no gradient": 1, "the parameters' step counts differ": 3}


@exact
def test_the_learners_save_and_load_commands_swap_the_two_kinds(tbatch, monkeypatch, tmp_path):   # noqa: F811
    """A run saved with one kind goes on with the other (a resume), and rolls back the same."""
    from types import SimpleNamespace

    from vespasian.selfplay import learner
    from vespasian.selfplay.ahead import Ahead

    b = _repeat(tbatch, 200, 14)
    off, on = _pair(b, monkeypatch, updates=2)
    ctl = {"version": SimpleNamespace(value=3)}
    for (tr, _), name in ((off, "plain"), (on, "flat")):
        r = learner._command({"t": "save", "path": str(tmp_path / name)}, tr.model, tr, SimpleNamespace(write=lambda state: None), ctl,
                             Ahead(None, 1, None, None), 2)
        assert r["ok"], r
    sizes = [(tmp_path / x).stat().st_size for x in ("plain", "flat")]
    assert abs(sizes[0] - sizes[1]) <= 0.01 * sizes[0]
    for (tr, _), name in ((off, "flat"), (on, "plain")):
        r = learner._command({"t": "load", "path": str(tmp_path / name)}, tr.model, tr, SimpleNamespace(write=lambda state: None), ctl,
                             Ahead(None, 1, None, None), 2)
        assert r["ok"], r
    from tests.phase5.test_plan_ahead5 import _rollout

    stats = [[tr.update(_rollout(b, SEED + k)) for k in range(2)] for tr in (off[0], on[0])]
    same_training((off[0], stats[0]), (on[0], stats[1]))


@pytest.mark.parametrize("proof", ["identity_fp32", "identity_half"])
@exact
def test_5_14s_proofs_have_an_arm_for_it_that_can_fail(monkeypatch, proof):
    """At tolerance 0, whether or not the switch is on; a flat step that is off by one part in a million, or a flat arm that
    quietly steps with Adam's own code, fails the proof."""
    small = dict(model="thin", width=32, updates=1, batch_size=512, seed=SEED, n_outputs=64, threads=1)
    r = getattr(learner5, proof)(**small)
    f = r["flat_adam"]
    assert r["passed"] is True and f["exact"] is True and f["optimiser"] == {"kind": "FlatAdam", "fallbacks": {}}
    assert f["max_stat_diff"] == f["max_weight_diff"] == f["max_output_diff"] == 0.0
    real = FlatAdam.step_flat

    def nudged(self, grad):
        lr = self.param_groups[0]["lr"]
        self.param_groups[0]["lr"] = lr * (1 + 1e-6)
        real(self, grad)
        self.param_groups[0]["lr"] = lr

    for name, f in (("step_flat", nudged), ("_why_not", lambda self: "planted")):
        with monkeypatch.context() as c:
            c.setattr(FlatAdam, name, f)
            r = getattr(learner5, proof)(**small)
        assert r["passed"] is False and r["flat_adam"]["exact"] is False
        assert (r["flat_adam"]["max_weight_diff"] > 0) is (name == "step_flat")


def test_it_is_off_until_the_m1_trial():
    assert ppo5.FLAT_ADAM is False
    from vespasian.league import model_api
    from vespasian.train.ppo import PPOConfig

    assert type(ppo5.FastPPOTrainer(model_api.build(model_api.tiny_config(), seed=1), PPOConfig()).opt) is torch.optim.Adam


@pytest.mark.skipif(not torch.backends.mps.is_available(), reason="the Mac's GPU path")
def test_on_the_gpu_it_is_grouped_adam_bit_for_bit():
    g = torch.Generator().manual_seed(SEED)
    pa, pb = ([torch.nn.Parameter(p.detach().to("mps")) for p in params()] for _ in range(2))
    a, b = torch.optim.Adam(pa, lr=3e-4, foreach=True), FlatAdam(pb, lr=3e-4)
    for _ in range(20):
        for x, y in zip(pa, pb):
            x.grad = (torch.randn(x.shape, generator=g) * 1e-2).to("mps")
            y.grad = x.grad.clone()
        na = ppo5._clip_grad_norm(pa, 0.5)
        nb = ppo5._clip_and_step(pb, b, 0.5)
        a.step()
        assert float(na) == float(nb)
    assert b.fallbacks == {} and all(torch.equal(x, y) for x, y in zip(pa, pb))
    same_state(a.state_dict(), b.state_dict())
