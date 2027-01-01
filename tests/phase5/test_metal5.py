"""Our own GPU kernels (vespasian/model5/metal.py, net.FAST_GPU) and the loss scale (ppo5.SCALE_LOSS): the same numbers up to
rounding. On the CPU the model's other layout is tested, with the PyTorch expressions the kernels stand for. The kernels themselves
are tested on a Mac: each against those expressions, then the whole model against the old path.
"""
from __future__ import annotations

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


def _on_and_off(model, batch, device, monkeypatch, seed=SEED):
    monkeypatch.setattr(net, "FAST_GPU", False)
    off = _run(model, batch, device, _net_fwd, seed)
    monkeypatch.setattr(net, "FAST_GPU", True)
    return _same(off, _run(model, batch, device, _net_fwd, seed))


# ------------------------------------------------------------------------------------------------ the model's other layout
@pytest.mark.parametrize("path", ["cpu", "padded"])
def test_outputs_and_gradients_are_the_old_paths(model, tbatch, monkeypatch, path):
    _switch(monkeypatch, path != "cpu")
    if path != "cpu":
        monkeypatch.setattr(net, "_checks_itself", lambda device: False)
    for name, b in _all(tbatch).items():
        r = _on_and_off(model, b, "cpu", monkeypatch)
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
@pytest.mark.parametrize("rounds", [0, 1, 99])
def test_mps_rows_that_add_to_the_same_row(monkeypatch, rounds):
    monkeypatch.setattr(metal, "ROUNDS", rounds)
    metal._lib.cache_clear()
    try:
        for P in (5, 32, 4077):
            key = (torch.rand(P) ** 3 * 40).long()                                 # (many to the first rows)
            assert _against_pytorch(monkeypatch, lambda x: metal.add_rows(x, key.to("mps"), 41), torch.randn(P, 64)) < NEAR[torch.float32]
    finally:
        metal._lib.cache_clear()


def _names_args(P=3001, V=300):
    cols = torch.tensor([2, 3, 3, 4])
    r = (torch.rand(P, 4) ** 3 * V).long()
    return torch.randn(V, 224), torch.randn(6, 224), r + (cols - 2) * V, cols


def test_names_are_the_tables_rows():
    table, gain, idx, cols = _names_args()
    whole = (table.unsqueeze(0) * gain.unsqueeze(1)).reshape(-1, 224)[2 * len(table):]
    assert torch.allclose(metal.names(table, gain, idx, cols, 2), torch.nn.functional.embedding_bag(idx, whole, mode="sum"), atol=1e-5)


@mps
def test_mps_names(monkeypatch):
    table, gain, idx, cols = _names_args()
    assert _against_pytorch(monkeypatch, lambda t, m: metal.names(t, m, idx.to("mps"), cols.to("mps"), 2), table, gain) < NEAR[torch.float32]


@mps
@KINDS
@pytest.mark.parametrize("same", [True, False])
@pytest.mark.parametrize("rows", [1, 45, 5000])
def test_mps_what_a_fact_row_reads_and_its_norm(monkeypatch, dtype, same, rows):
    F = metal.FACT
    at = [(torch.rand(n) ** 3 * 200).long().to("mps") for n in (rows, rows, 2 * rows)]

    def f(h, a, b, t, w, bias):                                                   # (row 0 of the last table is "nothing")
        return metal.read_norm(h, (a, b, torch.cat([t.new_zeros(1, F), t])), at, w, bias)

    kind = dtype if same else torch.float32
    args = [torch.randn(rows, F).to(dtype), torch.randn(200, F).to(dtype), torch.randn(200, F).to(kind), torch.randn(199, F).to(dtype)]
    assert _against_pytorch(monkeypatch, f, *args, torch.randn(F), torch.randn(F)) < NEAR[dtype]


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
@pytest.mark.parametrize("sizes", [(224, 672), (224, 224), (224, 896), (896, 224)])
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
def test_mps_outputs_losses_and_gradients_on_and_off(model, tbatch, monkeypatch):
    for name, b in {"small": tbatch, "large": _repeat(tbatch, 300, 2)}.items():
        r = _on_and_off(model, b, "mps", monkeypatch)
        print("mps fp32 our kernels on vs off", name, r)
        assert max(r.values()) <= 10 * TOL, (name, r)
