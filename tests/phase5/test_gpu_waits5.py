"""What a move chooser's call asks of the GPU (vespasian/selfplay/actor.py cpu_inputs, one_copy, one_read;
vespasian/model5/net.py LEAN_PLAY; decisions.md "Fewer GPU waits and operations per chooser call").

Real self-play is recorded once and replayed on the GPU's path through the actor and the model, run on the CPU
(tape5.as_if_on_a_gpu, step_ops.as_on_a_gpu): every switch off, each alone, all on. Answers, log-probs, win chances, ring
records and random states must be the same, bit for bit. On a real GPU (skipped elsewhere): what arrives is what was sent.
"""
from __future__ import annotations

import random

import pytest
import torch

from tests.phase5 import learner5, tape5
from tests.phase5.test_actor_tape5 import same
from tests.phase5.step_ops import Count, as_on_a_gpu
from vespasian.model5 import inputs, net
from vespasian.model5.batch import Batch5, collate5
from vespasian.selfplay.actor import Actor

SEED = 52201
OFF = {"cpu_inputs": False, "one_copy": False, "one_read": False, "merge_inputs": False, "lean_play": False}
mps = pytest.mark.skipif(not torch.backends.mps.is_available(), reason="no Mac GPU")


@pytest.fixture(scope="module")
def tape():
    return tape5.record(SEED, games=6, past=3)


@pytest.fixture(scope="module")
def old(tape):
    return tape5.replay(tape, gpu=True, **OFF)


def _calls(tape):
    return sum(e[0] == "decide" for e in tape.events)


# ------------------------------------------------------------------------------------------------ the same answers
@pytest.mark.parametrize("on", [{"cpu_inputs": True, "merge_inputs": True}, {"one_copy": True}, {"one_read": True},
                                {"merge_inputs": True, "lean_play": True}, {}], ids=lambda d: "+".join(d) or "none")
def test_each_switch_alone_changes_nothing(tape, old, on):
    same(tape5.replay(tape, gpu=True, **dict(OFF, **on)), old)


@pytest.mark.parametrize("extra", [{}, {"from_blocks": False, "fast_end": False}, {"keep_tables": False},
                                   {"inference": False}, {"vector": False}], ids=lambda d: "+".join(d) or "defaults")
def test_all_of_them_change_nothing_with_every_other_switch(tape, old, extra):
    same(tape5.replay(tape, gpu=True, **extra), old)


def test_a_model_that_reads_only_batches_still_gets_one(tape):
    """cpu_inputs is for models that say reads_inputs; any other one is given the batch, as before."""
    a = tape5.as_if_on_a_gpu(tape5.new_actor(SEED, None, past=3))
    msgs = next(e[1] for e in tape.events if e[0] == "decide")
    pos = [a.enc.position(m) for m in msgs]
    assert type(a._batch(pos)[0]) is inputs.Inputs

    class Other(torch.nn.Module):
        pass

    a.models["learner"] = Other()
    assert type(a._batch(pos)[0]) is Batch5


# ------------------------------------------------------------------------------------------------ fewer waits
def test_the_cpu_waits_once_per_call(tape, old):
    new, c = tape5.replay(tape, gpu=True), old.actor.c
    forwards = c["forward_passes"]
    assert forwards > 1.3 * _calls(tape)                              # (often more than one model asked)
    assert c["gpu_copies"] == c["gpu_waits"] == forwards * (c["gpu_copies"] // forwards) > 25 * forwards
    assert new.actor.c["gpu_waits"] == _calls(tape)
    assert new.actor.c["gpu_copies"] == 3 * forwards + _calls(tape)
    cpu = tape5.replay(tape).actor.c
    assert cpu["gpu_waits"] == cpu["gpu_copies"] == 0


def _odd():
    g = torch.Generator().manual_seed(3)
    return inputs.Inputs({"a": torch.randn(3, 5, generator=g), "b": torch.randint(9, (7,)), "c": torch.zeros(0, 4),
                          "d": torch.rand(4, 9, generator=g) > 0.5, "e": torch.arange(24).view(2, 3, 4).permute(2, 0, 1),
                          "f": torch.tensor(2.5), "g": None, "h": 7, "i": torch.randn(300, generator=g)[::3],
                          "j": torch.zeros(1, 6, dtype=torch.long).expand(5, 6), "k": True})


def _arrived(sent, got):
    assert type(got) is type(sent) and list(got) == list(sent)
    for k, v in sent.items():
        if torch.is_tensor(v):
            w = got[k]
            assert (w.dtype, w.shape) == (v.dtype, v.shape) and w.is_contiguous() and torch.equal(w.cpu(), v), k
            assert w.storage_offset() * w.element_size() % 256 == 0, k
        else:
            assert got[k] is v, k


def test_one_copy_brings_every_tensor_whole(real_arrays):
    b = collate5(real_arrays[:9])
    for d in (_odd(), b, inputs.make_inputs(b, "cpu")):
        was = {k: v.clone() for k, v in d.items() if torch.is_tensor(v)}
        got, copies = inputs.one_copy(d, "cpu")
        _arrived(d, got)
        assert copies == len({v.dtype for v in was.values()}) == 3
        assert all(torch.equal(d[k], v) for k, v in was.items())
        starts = {got[k].untyped_storage().data_ptr() for k in was}
        assert len(starts) == 3 and not starts & {d[k].untyped_storage().data_ptr() for k in was}      # nobody else writes there


# ------------------------------------------------------------------------------------------------ fewer operations
@pytest.fixture(scope="module")
def model():
    return net.make_model5(seed=SEED, arch={"width": 32, "layers": 1}, any_size=True).eval()


def _count(model, x):
    with Count() as c:
        out = model(x, predict=False)
    return sum(c.n.values()), out


def test_no_preview_no_preview_scorer(model, real_arrays, monkeypatch):
    """With the inputs made on the CPU it is known whether a position is a team preview; when none is, its scorer stays out.
    The learner's passes (gradients on) keep it: its weights still get their zero gradients."""
    turns = [a for a in real_arrays if not a["preview_mask"].any()]
    pre = [a for a in real_arrays if a["preview_mask"].any()]
    rng = random.Random(SEED)
    off = 0 if learner5.cpu_rounds_ends_alike() else 1e-6      # (an M1's processor rounds the end of a tensor differently)
    with as_on_a_gpu():
        for rows, skips in ((rng.sample(turns, 3), True), (rng.sample(turns, 2) + pre[:1], False), (pre[:3], False),
                            (rng.choices(turns, k=60), True)):
            b = collate5(rows)
            i = inputs.make_inputs(b, "cpu")
            assert i["no_pre"] is skips
            with torch.inference_mode():
                ran = []
                hook = model.preview_head.mlp.register_forward_hook(lambda *a: ran.append(1))
                monkeypatch.setattr(net, "LEAN_PLAY", False)
                n_old, o = _count(model, i)
                assert ran == [1]
                monkeypatch.setattr(net, "LEAN_PLAY", True)
                n_new, w = _count(model, i)
                hook.remove()
                assert len(ran) == (1 if skips else 2) and n_new < n_old - 20 * skips
                monkeypatch.setattr(net, "MERGE_INPUTS", False)
                ref = model(b, predict=False)
                monkeypatch.setattr(net, "MERGE_INPUTS", True)
            for x in (o, w):
                torch.testing.assert_close(x.logits, ref.logits, rtol=0, atol=off)
                torch.testing.assert_close(x.value, ref.value, rtol=0, atol=off)
    i = inputs.make_inputs(collate5(rng.sample(turns, 3)))
    model.zero_grad()
    s = model(i).logits
    s[s.isfinite()].sum().backward()
    assert all(p.grad is not None for p in model.preview_head.parameters())


def test_they_are_on():
    assert Actor.cpu_inputs is Actor.one_copy is Actor.one_read is net.LEAN_PLAY is True


# ------------------------------------------------------------------------------------------------ the Mac's GPU
@mps
def test_mps_one_copy_arrives_as_it_was_sent(real_arrays):
    rng = random.Random(1)
    for n in (1, 3, 100, 3, 60) * 5:
        b = collate5(rng.choices(real_arrays, k=n))
        for d in (b, inputs.make_inputs(b, "mps"), _odd()):
            _arrived(d, inputs.one_copy(d, "mps")[0])


@mps
@pytest.mark.parametrize("size", [None, {"width": 224, "layers": 4}])
def test_mps_a_models_answers_from_windows_are_those_from_single_copies(model, real_arrays, size):
    m = (net.make_model5(seed=SEED) if size else model).to("mps").eval()
    rng = random.Random(2)
    try:
        for n in (1, 3, 100, 200):
            b = collate5(rng.choices(real_arrays, k=n))
            with torch.inference_mode():
                o = [m(x, predict=False) for x in (b.to("mps"), inputs.make_inputs(b, "mps").to("mps"),
                                                   inputs.one_copy(inputs.make_inputs(b, "mps"), "mps")[0])]
            for x in o[1:]:
                for p, q in ((x.logits, o[0].logits), (x.value, o[0].value)):
                    p, q = p.cpu(), q.cpu()
                    assert torch.equal(p.isinf(), q.isinf())
                    assert float((p.nan_to_num(neginf=0) - q.nan_to_num(neginf=0)).abs().max()) < 1e-4, n
    finally:
        m.to("cpu")


@mps
def test_mps_an_actors_scores_are_the_old_ways(tape):
    """Real frames through whole actors on the GPU: the numbers every group's sampling sees."""
    msgs = [e[1] for e in tape.events if e[0] == "decide" and len(e[1]) > 2][:12]
    got = []
    for on in (False, True):
        a = tape5.new_actor(SEED, None, past=3)
        for m in a.models.values():
            m.to("mps")
        a.device = torch.device("mps")
        a.cpu_inputs = a.one_copy = a.one_read = on
        out = []
        with tape5.merging(on, on, False):
            for ms in msgs:
                from types import SimpleNamespace
                keys = list(a.models)
                groups = {}
                for i, m in enumerate(ms):
                    groups.setdefault(keys[i % len(keys)], []).append(
                        (i, m, SimpleNamespace(g=str(m["g"])), None, a.enc.position(m)))
                out += [(x.clone(), v.clone(), mask) for _, mask, x, v in a._answers(groups)]
        got.append(out)
    for (x, v, m), (y, w, _) in zip(*got, strict=True):
        assert float((v - w).abs().max()) < 1e-4 and float(((x - y)[m]).abs().max()) < 1e-3
