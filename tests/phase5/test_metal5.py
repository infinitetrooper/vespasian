"""Our own GPU kernels (vespasian/model5/metal.py, net.FAST_GPU) and the loss scale (ppo5.SCALE_LOSS): the same numbers up to
rounding. On the CPU the model's other layout is tested, with the PyTorch expressions the kernels stand for. The kernels themselves
are tested on a Mac: each against those expressions, then the whole model against the old path. The option scorer's two
(net.SCORER_KERNEL) are also worked out here by numpy, kernel by kernel (Emulated), with their gradients.
"""
from __future__ import annotations

import numpy as np
import pytest
import torch

from tests.phase5.test_fixed_shapes5 import _net_fwd, _run, _same, _switch
from tests.phase5.test_inputs5 import _all
from tests.phase5.test_net5_speed import TOL, _training_batch
from tests.phase5.test_plan_ahead5 import _repeat, _train, same_training
from vespasian.model5 import metal, net
from vespasian.selfplay import learner
from vespasian.train import ppo5

SEED = 55101
mps = pytest.mark.skipif(not torch.backends.mps.is_available(), reason="no Mac GPU")


@pytest.fixture(scope="module")
def tbatch(multi):
    return _training_batch(multi[1])


@pytest.fixture(scope="module")
def model():
    return net.make_model5(seed=SEED)


def _on_and_off(model, batch, device, monkeypatch, seed=SEED, scorer=False):
    monkeypatch.setattr(net, "SCORER_KERNEL", scorer)
    monkeypatch.setattr(net, "FAST_GPU", False)
    off = _run(model, batch, device, _net_fwd, seed)
    monkeypatch.setattr(net, "FAST_GPU", True)
    return _same(off, _run(model, batch, device, _net_fwd, seed))


# ------------------------------------------------------------------------------------------------ the model's other layout
@pytest.mark.parametrize("scorer", [False, True])
@pytest.mark.parametrize("path", ["cpu", "padded"])
def test_outputs_and_gradients_are_the_old_paths(model, tbatch, monkeypatch, path, scorer):
    """(On the "padded" path an option names its actor's four moves, on the "cpu" one only the one that matches, where it can.)"""
    _switch(monkeypatch, path != "cpu")
    if path != "cpu":
        monkeypatch.setattr(net, "_checks_itself", lambda device: False)
    for name, b in _all(tbatch).items():
        r = _on_and_off(model, b, "cpu", monkeypatch, scorer=scorer)
        assert max(r.values()) <= TOL, (name, r)


def test_a_playing_model_answers_the_same(model, tbatch, monkeypatch):
    model.eval()
    got = []
    for on in (False, True):
        monkeypatch.setattr(net, "FAST_GPU", on)
        with torch.no_grad():
            got.append(model(tbatch, predict=False))
    a, b = got
    can = torch.isfinite(a.logits)
    assert torch.equal(can, torch.isfinite(b.logits))
    assert (a.logits[can] - b.logits[can]).abs().max() < 1e-4 and (a.value - b.value).abs().max() < 1e-5


def test_places_side_by_side():
    n = net.N_TOKENS
    toks = torch.arange(1, 5 * n + 1).view(5, n)
    three = torch.stack([toks, toks + 1000, toks + 2000])                          # [3, 5, n]: a projection after the other
    old = torch.cat([torch.zeros(5, 1, dtype=torch.long), *three], dim=1).reshape(-1)
    new = torch.cat([torch.zeros(1, dtype=torch.long), three.permute(1, 2, 0).reshape(-1)])
    at = torch.arange(len(old))
    assert torch.equal(old[at], new[net._side_by_side(at)])


# ------------------------------------------------------------------------------------------------ the option scorer's input
class Emulated:
    """The scorer's kernels, and the two of the layer norm they use, in numpy float32 on the buffers the Mac's GPU gets."""

    def __init__(self):
        self.jobs = []

    def __getattr__(self, name):
        kernel, *types = next([k, *name[len(k):].split("_")[1:]] for k in KERNELS if name.startswith(k))

        def run(*args, threads, group_size, arg_casts):
            self.jobs.append(name)
            args = [a.numpy() if isinstance(a, torch.Tensor) else a for a in args]
            KERNELS[kernel](*args, threads=threads, group=group_size)

        return run


def _f32(x):
    return x.astype(np.float32)


def _scorer_read(moves, facts, desc, num, mv_at, mv, f1, f2, text, x, shape, *, threads, group):
    D, F, S, N, W, K = shape
    assert threads == (W // 4, len(x)) and W % 4 == 0 and x.shape[1] == W >= D + F + S + N
    x[:] = 0
    for k in range(K):
        x[:, :D] += moves[mv_at[mv.reshape(-1, K)[:, k]]]
    x[:, D:D + F] = facts[f1] + facts[f2]
    x[:, D + F:D + F + S] = desc[text]
    x[:, D + F + S:D + F + S + N] = num


def _scorer_read_bw(g, moves, facts, desc, mv_at, mv, f1, f2, text, shape, *, threads, group):
    D, F, S, _, W, K = shape
    assert threads == (D + F + S, len(g)) and g.shape[1] == W
    for k in range(K):
        _add(moves, mv_at[mv.reshape(-1, K)[:, k]], g[:, :D])
    for f in (f1, f2):
        _add(facts, f, g[:, D:D + F])
    np.add.at(desc, text, g[:, D + F:D + F + S])


def _add(table, rows, g, first=0):
    """g added to the rows of a table whose first one is called `first`, but for the rows called 0."""
    np.add.at(table, rows[rows > 0] - first, g[rows > 0])


def _scorer_sum(e, toks, names, pos, tok, move, of, name_gain, pos_gain, w, b, y, st, shape, *, threads, group):
    assert shape == list(e.shape) and threads == len(e)
    e += names[move] * name_gain + _f32(pos[of]) * pos_gain
    for t in tok:
        e[t > 0] += toks[t[t > 0] - 1]
    m = e.sum(1, keepdims=True) / np.float32(e.shape[1])
    k = 1 / np.sqrt(((e - m) ** 2).sum(1, keepdims=True) / np.float32(e.shape[1]) + np.float32(metal.EPS))
    y[:], st[:] = (e - m) * k * w + b, np.concatenate([m, k], 1)


def _groups(x, out):
    """Every LANES rows added up."""
    for i in range(len(out)):
        out[i] = x[i * metal.LANES:(i + 1) * metal.LANES].sum(0)


def _scorer_sum_bw(g, names, pos, tok, move, of, name_gain, pos_gain, gt, gm, gc, out, shape, *, threads, group):
    assert shape == list(g.shape) and threads == len(g) and group == metal.LANES
    for t in tok:
        _add(gt, t, g, first=1)
    np.add.at(gm, move, g * name_gain)
    np.add.at(gc, of, g * pos_gain)
    _groups(g * names[move], out[:, 0]), _groups(g * _f32(pos[of]), out[:, 1])


def _norm_bw(g, x, w, st, gx, out, D, rest, *, threads, group):
    assert threads == len(g) and group == metal.LANES
    m, k = st[:, :1], st[:, 1:]
    z, e = (x - m) * k, g * w
    gx[:] = k * (e - e.sum(1, keepdims=True) / np.float32(D) - z * ((e * z).sum(1, keepdims=True) / np.float32(D)))
    _groups(g * z, out[:, 0]), _groups(g, out[:, 1])


def _part_sum(p, out, parts, numbers, *, threads, group):
    assert threads * 4 == numbers == out.size and len(p) == parts
    out[:] = p.sum(0)


# (a name that another one begins with comes after it)
KERNELS = {"scorer_read_bw": _scorer_read_bw, "scorer_read": _scorer_read, "scorer_sum_bw": _scorer_sum_bw, "scorer_sum": _scorer_sum,
           "norm_bw": _norm_bw, "part_sum": _part_sum}
FORWARD, BACKWARD = ["scorer_read", "scorer_sum"], ["norm_bw_float_float_false", "part_sum_float", "scorer_sum_bw", "part_sum_float",
                                                    "scorer_read_bw"]


@pytest.fixture
def emulated(monkeypatch):
    """The scorer's input takes the kernels' way on the CPU, with numpy for the GPU; everything else stays PyTorch."""
    lib = Emulated()
    monkeypatch.setattr(metal, "_lib", lambda: lib)
    for name, f in (("scorer_read", metal.scorer_read), ("scorer_sum", metal.scorer_sum)):
        def ours(*args, f=f):
            with pytest.MonkeyPatch.context() as m:
                m.setattr(metal, "_on", lambda x: True)
                return f(*args)

        monkeypatch.setattr(metal, name, ours)
    return lib


def _jobs(lib):
    """The kernels that ran, the scorer's without their type."""
    return [j.removesuffix("_half").removesuffix("_float") if j.startswith("scorer") else j for j in lib.jobs]


def _zero_first(x):
    return torch.cat([x.new_zeros(1, x.shape[1]), x])


def _read_case(rows, several, dtype):
    """scorer_read on made-up tables, 14 numbers a row as the model has: (f, its tables)."""
    g = torch.Generator().manual_seed(SEED)

    def at(n, *shape):
        return torch.randint(0, n, shape, generator=g)

    num = torch.randn(rows, 14, generator=g)
    ix = [at(61, 300), at(300, rows, 4) if several else at(300, rows), at(50, rows), at(50, rows), at(70, rows)]

    def f(moves, facts, desc):
        return metal.scorer_read(_zero_first(moves), _zero_first(facts), desc, *(t.to(desc.device) for t in (num, *ix)))

    return f, [torch.randn(60, 224, generator=g), torch.randn(49, 64, generator=g), torch.randn(70, 64, generator=g).to(dtype)]


def _sum_case(rows, dtype):
    """scorer_sum on made-up rows: (f, its tensors). (e + 0: the kernel writes over what it is given.)"""
    g = torch.Generator().manual_seed(SEED)
    B = 1 + rows // 15                                               # positions, about as many as a batch has
    ix = [torch.randint(0, n, s, generator=g) for n, s in ((1 + 36 * B, (3, rows)), (700, (rows,)), (B, (rows,)))]

    def f(e, *rest):
        return metal.scorer_sum(e + 0, *rest, *(i.to(e.device) for i in ix))

    wide = [torch.randn(n, 224, generator=g) for n in (rows, 36 * B, 700, B)]
    wide[1], wide[3] = wide[1].to(dtype), wide[3].to(dtype)
    return f, wide + [1 + 0.1 * torch.randn(224, generator=g) for _ in range(3)] + [torch.randn(224, generator=g)]


def _with_gradients(f, args):
    xs = [a.clone().requires_grad_() for a in args]
    y = f(*xs)
    y.backward(torch.randn(y.shape, generator=torch.Generator().manual_seed(3)))
    return [y.detach()] + [x.grad for x in xs]


SCORER_CASES = [lambda rows, dtype: _read_case(rows, False, dtype), lambda rows, dtype: _read_case(rows, True, dtype), _sum_case]
CASES = pytest.mark.parametrize("case", SCORER_CASES, ids=["read one move", "read four", "sum"])


@pytest.mark.parametrize("dtype", [torch.float32, torch.float16])
@pytest.mark.parametrize("rows", [1, 45, 1000])
@CASES
def test_the_scorers_kernels_arithmetic(request, case, rows, dtype):
    f, args = case(rows, dtype)
    want = _with_gradients(f, args)
    lib = request.getfixturevalue("emulated")
    got = _with_gradients(f, args)
    assert len(lib.jobs) == (2 if case is not _sum_case else 5)
    for a, b in zip(got, want, strict=True):
        assert a.dtype == b.dtype and a.shape == b.shape
        assert (a.float() - b.float()).norm() <= (2e-6 if a.dtype == torch.float32 else 2e-3) * b.float().norm()


@pytest.mark.parametrize("path", ["cpu", "padded"])
def test_the_model_with_the_scorers_kernels(model, tbatch, monkeypatch, emulated, path):
    """Both heads, every kind of batch: the kernels' arithmetic in the whole model, against the old path."""
    _switch(monkeypatch, path != "cpu")
    if path != "cpu":
        monkeypatch.setattr(net, "_checks_itself", lambda device: False)
    for name, b in _all(tbatch).items():
        emulated.jobs.clear()
        r = _on_and_off(model, b, "cpu", monkeypatch, scorer=True)
        assert max(r.values()) <= TOL, (name, r)
        assert sorted(_jobs(emulated)) == sorted(2 * (FORWARD + BACKWARD)), name


def _half_is_no_further_from_full(model, batch, device, monkeypatch):
    """Half precision rounds the two ways differently, so each is held against full precision."""
    monkeypatch.setattr(net, "FAST_GPU", True)

    def grads(scorer, amp):
        monkeypatch.setattr(net, "SCORER_KERNEL", scorer)
        with torch.autocast(device, dtype=torch.float16, enabled=amp):
            return _run(model, batch, device, _net_fwd, SEED)[2]

    full, today, ours = grads(False, False), grads(False, True), grads(True, True)
    off = [sum(float((g[n] - full[n]).norm() ** 2) for n in full) ** 0.5 for g in (today, ours)]
    print("gradient off from full precision's: today", off[0], "with the kernels", off[1])
    assert off[1] <= 1.05 * off[0]


def test_half_precision_with_the_scorers_kernels(model, tbatch, monkeypatch, emulated):
    _half_is_no_further_from_full(model, tbatch, "cpu", monkeypatch)
    assert {"scorer_read_half", "scorer_sum_half", "scorer_sum_bw_half"} <= set(emulated.jobs)


def test_the_scorers_kernels_are_off_and_then_none_of_it_runs(model, tbatch, monkeypatch):
    assert net.SCORER_KERNEL is False and learner.learner_options()["scorer_kernel"] is False

    def never(*a, **k):
        raise AssertionError("the scorer's kernels without the option")

    for where, name in ((net.OptionScorer, "_rows_by_kernels"), (metal, "scorer_read"), (metal, "scorer_sum")):
        monkeypatch.setattr(where, name, never)
    _on_and_off(model, tbatch, "cpu", monkeypatch)


def test_the_scorers_kernels_need_fast_gpu():
    both = {"fast_gpu": True, "scorer_kernel": True}
    assert learner.check_learner_options(both) == both
    for o in ({"scorer_kernel": True}, {"scorer_kernel": True, "fast_gpu": False}):
        with pytest.raises(ValueError, match="fast_gpu"):
            learner.check_learner_options(o)
    assert learner.check_learner_options({"scorer_kernel": False}) == {"scorer_kernel": False}


# ------------------------------------------------------------------------------------------------ the loss scale
@pytest.mark.parametrize("flat", [False, True])
def test_with_the_scale_half_precision_learns_closer_to_full(tbatch, monkeypatch, flat):
    b = _repeat(tbatch, 96, 4)

    def trained(**kw):
        tr, stats = _train(b, monkeypatch, FLAT_ADAM=flat, **kw)
        assert not any(s["skipped"] for s in stats)
        return torch.cat([p.detach().reshape(-1) for p in tr.model.parameters()]), stats

    (full, s0), (half, _), (scaled, s2) = trained(), trained(amp=True), trained(amp=True, SCALE_LOSS=True)
    off, off_scaled = float((half - full).norm()), float((scaled - full).norm())
    print("weights off from full precision's:", off, "with the scale", off_scaled)
    assert off_scaled < 0.8 * off
    for x, y in zip(s0, s2):                                         # the norm that is reported is the true one
        assert x["grad_norm"] == pytest.approx(y["grad_norm"], rel=0.02)


def test_full_precision_is_not_scaled(tbatch, monkeypatch):
    b = _repeat(tbatch, 96, 4)
    same_training(_train(b, monkeypatch, SCALE_LOSS=False), _train(b, monkeypatch, SCALE_LOSS=True))


@pytest.mark.parametrize("size", [1e-3, 1.0, 50.0])
def test_the_clip_is_the_unscaled_one(size):
    g = [torch.randn(40, 7) * size, torch.randn(9) * size]
    total, factor = ppo5._clip_scale(g, 0.5)
    t2, f2 = ppo5._clip_scale([x * ppo5.LOSS_SCALE for x in g], 0.5, ppo5.LOSS_SCALE)
    assert torch.allclose(total, t2) and torch.allclose(factor, f2 * ppo5.LOSS_SCALE)


def test_a_nan_is_still_skipped(tbatch, monkeypatch):
    b = _repeat(tbatch, 96, 4)
    tr, stats = _train(b, monkeypatch, amp=True, SCALE_LOSS=True, nan_at=(1, 7))
    assert [s["skipped"] for s in stats] == [False, True] and all(torch.isfinite(p).all() for p in tr.model.parameters())


# ------------------------------------------------------------------------------------------------ the settings
def test_the_switches_are_off_and_the_learner_knows_them():
    assert net.FAST_GPU is False and ppo5.SCALE_LOSS is False
    o = learner.learner_options()
    assert o["fast_gpu"] is False and o["scale_loss"] is False
    assert learner.check_learner_options({"fast_gpu": True, "scale_loss": True}) == {"fast_gpu": True, "scale_loss": True}


# ------------------------------------------------------------------------------------------------ the kernels, on a Mac
def _against_pytorch(monkeypatch, f, *args):
    """f(*args) and its gradients through the kernels and through PyTorch, on the GPU -> the largest relative difference."""
    got = []
    for ours in (True, False):
        monkeypatch.setattr(metal, "_on", lambda x, ours=ours: ours)
        xs = [a.to("mps").requires_grad_() if a.is_floating_point() else a.to("mps") for a in args]
        y = f(*xs)
        g = torch.randn(y.shape, generator=torch.Generator().manual_seed(3)).to("mps", y.dtype)
        y.backward(g)
        got.append([y.detach()] + [x.grad for x in xs if x.is_floating_point()])
    for a, b in zip(*got):
        assert a.dtype == b.dtype and a.shape == b.shape
    return max(float((a.float() - b.float()).norm() / b.float().norm()) for a, b in zip(*got))


NEAR = {torch.float32: 2e-6, torch.float16: 2e-3}
KINDS = pytest.mark.parametrize("dtype", list(NEAR))


@mps
@KINDS
@pytest.mark.parametrize("half", [False, True])
def test_mps_norm(monkeypatch, dtype, half):
    x = (torch.randn(50, 20, 224) * 3 + 1).to(dtype)
    near = NEAR[torch.float16 if half else dtype]
    assert _against_pytorch(monkeypatch, lambda x, w, b: metal.norm(x, w, b, half), x, torch.randn(224), torch.randn(224)) < near


@mps
@KINDS
@pytest.mark.parametrize("half", [False, True])
@pytest.mark.parametrize("rows", [1, 45, 1000])
def test_mps_norm_and_what_goes_round_it(monkeypatch, dtype, half, rows):
    def f(x, w, b):
        y, x = metal.norm_and(x, w, b, half)
        return torch.cat([y.float(), 3 * x.float()])

    assert metal._lib().norm_bw_float_half_true.thread_execution_width == metal.LANES
    near = NEAR[torch.float16 if half else dtype]
    assert _against_pytorch(monkeypatch, f, (torch.randn(rows, 224) * 3 + 1).to(dtype), torch.randn(224), torch.randn(224)) < near


@mps
def test_mps_norm_that_nothing_reads(monkeypatch):
    assert _against_pytorch(monkeypatch, lambda x, w, b: metal.norm_and(x, w, b)[1] * 2 + 0 * (w.sum() + b.sum()), torch.randn(50, 224), torch.randn(224), torch.randn(224)) == 0


@mps
@KINDS
def test_mps_attention(monkeypatch, dtype):
    x = torch.randn(30, metal.TOKENS, 3 * 7 * metal.HEAD).to(dtype)
    assert _against_pytorch(monkeypatch, lambda x: metal.attention(x, 7), x) < NEAR[dtype]


@mps
@KINDS
@pytest.mark.parametrize("none", [False, True])
def test_mps_read_sum(monkeypatch, dtype, none):
    ix = torch.randint(0, 500, (3, 4000))

    def f(x):
        return metal.read_sum(torch.cat([x.new_zeros(1, 64), x]) if none else x, ix.to("mps"), none=none)

    assert _against_pytorch(monkeypatch, f, torch.randn(499 if none else 500, 64).to(dtype)) < NEAR[dtype]


@mps
def test_mps_pairs_also_outside_the_range(monkeypatch):
    ix = torch.randint(-1, 28, (2, 40, 384))
    assert _against_pytorch(monkeypatch, lambda a, b: metal.pairs(a, b, ix.to("mps")), torch.randn(40, 26, 17),
                            torch.randn(40, 26, 17)) < NEAR[torch.float32]


@pytest.mark.parametrize("rows", [64, 77, 5000])
@pytest.mark.parametrize("bias", [True, False])
def test_a_products_gradients_in_parts(rows, bias):
    x, g, w, b = torch.randn(rows, 12), torch.randn(rows, 20), torch.randn(20, 12), torch.randn(20) if bias else None
    got = []
    for f in (torch.nn.functional.linear, metal._Linear.apply):
        t = [v if v is None else v.clone().requires_grad_() for v in (x, w, b)]
        y = f(*t)
        y.backward(g)
        got.append([y, *(v.grad for v in t if v is not None)])
    for a, c in zip(*got):
        assert torch.allclose(a, c, rtol=1e-4, atol=1e-4 * float(a.detach().abs().max()))


@mps
@KINDS
@pytest.mark.parametrize("sizes", [(224, 672), (224, 224), (224, 896), (896, 224), (368, 224)])
def test_mps_linear(monkeypatch, dtype, sizes):
    x, w, b = torch.randn(1024, 20, sizes[0]), torch.randn(sizes[1], sizes[0]) / 15, torch.randn(sizes[1])

    def f(x, w, b):
        layer = torch.nn.Linear(*sizes, device="meta")
        del layer.weight, layer.bias
        layer.weight, layer.bias = w, b
        return metal.linear(layer, x)

    assert _against_pytorch(monkeypatch, f, x.to(dtype), w.to(dtype), b.to(dtype)) < NEAR[dtype]


@mps
def test_mps_wide(monkeypatch):
    lin = torch.nn.Linear(64, 128).to("mps")
    x = torch.randn(metal.WIDE + 700, 64)
    assert _against_pytorch(monkeypatch, lambda x: metal.wide(lin, x), x) < NEAR[torch.float32]


@mps
@KINDS
@pytest.mark.parametrize("rows", [1, 45, 10000])
@CASES
def test_mps_the_scorers_kernels(monkeypatch, case, rows, dtype):
    f, args = case(rows, dtype)
    assert metal._lib().scorer_sum_bw_half.thread_execution_width == metal.LANES
    assert _against_pytorch(monkeypatch, f, *args) < NEAR[dtype]


@mps
def test_mps_half_precision_with_the_scorers_kernels(model, tbatch, monkeypatch):
    _half_is_no_further_from_full(model, _repeat(tbatch, 300, 2), "mps", monkeypatch)


@mps
@pytest.mark.parametrize("scorer", [False, True])
def test_mps_outputs_losses_and_gradients_on_and_off(model, tbatch, monkeypatch, scorer):
    for name, b in {"small": tbatch, "large": _repeat(tbatch, 300, 2)}.items():
        r = _on_and_off(model, b, "mps", monkeypatch, scorer=scorer)
        print("mps fp32 our kernels on vs off", name, r)
        assert max(r.values()) <= 10 * TOL, (name, r)
