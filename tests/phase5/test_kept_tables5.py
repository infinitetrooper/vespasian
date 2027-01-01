"""The tables a playing model keeps between forward passes (vespasian/model5/net.py KEEP_TABLES): same outputs to the
last bit (on the GPU, which does not repeat itself: the same tables to the last bit), made again after every kind of weight change, never used in training, and in no saved file or copy.

Four tables are made from the weights alone; a model in eval mode with gradients off makes them once. Every test counts
with net.TABLE_COUNTS, so "kept" is seen to have been used and "made" to have happened when it must.
"""
from __future__ import annotations

import copy
import gc
import io
import pickle
import random

import pytest
import torch

from vespasian.league import model_api
from vespasian.model5 import net

SEED = 51501
DEVICES = ["cpu", pytest.param("mps", marks=pytest.mark.skipif(not torch.backends.mps.is_available(),
                                                               reason="needs the Mac's GPU"))]


@pytest.fixture(autouse=True)
def _counts(monkeypatch):
    monkeypatch.setattr(net, "KEEP_TABLES", True)
    monkeypatch.setattr(net, "VERIFY_TABLES", False)
    monkeypatch.setattr(net, "TABLE_COUNTS", dict.fromkeys(net.TABLE_COUNTS, 0))


@pytest.fixture(scope="module")
def batches(real_arrays):
    from vespasian.model5.batch import collate5

    rng = random.Random(SEED)
    return {n: collate5([real_arrays[i] for i in rng.choices(range(len(real_arrays)), k=n)])
            for n in (1, 2, 3, 5, 8, 22, 48, 128)}


def tiny(seed=1):
    return model_api.build(model_api.tiny_config(), seed=seed)


def play(m, b, grad_off=torch.no_grad):
    b = b.to(next(m.parameters()).device)
    with grad_off():
        o = m(b, predict=False)
    return o.logits.clone(), o.value.clone()


def same(a, b):
    return all(torch.equal(x, y) for x, y in zip(a, b))


GPU_ROOM = 1e-5      # the Mac's GPU does not repeat itself: up to 1.4e-6 between two passes that keep nothing (docs/decisions.md)


def like(a, b, device):
    """Bit for bit on the processor; within GPU_ROOM on the GPU, where infinities must still be the same ones."""
    return same(a, b) if device == "cpu" else all(torch.allclose(x.cpu(), y.cpu(), rtol=0, atol=GPU_ROOM) for x, y in zip(a, b))


def own(m, b, monkeypatch):
    """The outputs of a model that keeps nothing."""
    with monkeypatch.context() as c:
        c.setattr(net, "KEEP_TABLES", False)
        return play(m, b)


# ------------------------------------------------------------------------------------------------ the same outputs
@pytest.mark.parametrize("device", DEVICES)
@pytest.mark.parametrize("config", ["tiny", "standard"])
def test_outputs_are_bit_identical_from_1_to_128_rows(      # on the GPU: the tables bit for bit, the outputs by like()
        batches, config, device, monkeypatch):
    m = model_api.build(getattr(model_api, f"{config}_config")(), seed=3).to(device)
    want = {n: own(m, b, monkeypatch) for n, b in batches.items()}
    made = []
    real = net.FullNet._make_tables
    monkeypatch.setattr(net.FullNet, "_make_tables", lambda self: made.append(1) or real(self))
    net.TABLE_COUNTS.update(kept=0, made=0, not_kept=0)
    squeezed = []
    h = m.desc_squeeze.register_forward_hook(lambda *a: squeezed.append(1))
    for grad_off in (torch.no_grad, torch.inference_mode, torch.no_grad):
        for n, b in batches.items():
            assert like(play(m, b, grad_off), want[n], device), (n, grad_off)
    h.remove()
    with torch.no_grad():
        assert same(m.__dict__[net._KEPT][3], real(m))       # what was read is what the weights give, to the last bit
    # one making, then every pass only reads
    assert len(made) == len(squeezed) == 1
    assert net.TABLE_COUNTS == {"kept": 3 * len(batches) - 1, "made": 1, "not_kept": 0}


def test_off_makes_them_every_time(batches, monkeypatch):
    monkeypatch.setattr(net, "KEEP_TABLES", False)
    m = tiny()
    play(m, batches[2]), play(m, batches[2])
    assert net.TABLE_COUNTS == {"kept": 0, "made": 0, "not_kept": 2} and net._KEPT not in m.__dict__


# ------------------------------------------------------------------------------------------------ weight changes
def _load(a, new):
    a.load_state_dict(new.state_dict())


def _load_assign(a, new):
    a.load_state_dict(new.state_dict(), assign=True)


def _load_child(a, new):
    a.desc_squeeze.load_state_dict(new.desc_squeeze.state_dict())


def _in_place(a, new):
    with torch.no_grad():
        for p, q in zip(a.parameters(), new.parameters()):
            p.copy_(q)


def _in_place_inference(a, new):
    with torch.inference_mode():
        for p, q in zip(a.parameters(), new.parameters()):
            p.copy_(q)


def _foreach_detached(a, new):
    with torch.no_grad():
        torch._foreach_copy_([p.detach() for p in a.parameters()], [q.detach() for q in new.parameters()])


def _data_assigned(a, new):
    for p, q in zip(a.parameters(), new.parameters()):
        p.data = q.data.clone()


def _new_parameter(a, new):
    a.gain = torch.nn.Parameter(new.gain.detach() * 1.5)


def _buffer(a, new):
    a.desc_table = a.desc_table * 0.5


def _double_and_back(a, new):
    a.double().float()
    with torch.no_grad():
        a.gain.mul_(1.25)


@pytest.mark.parametrize("change", [_load, _load_assign, _load_child, _in_place, _in_place_inference,
                                    _foreach_detached, _data_assigned, _new_parameter, _buffer, _double_and_back])
def test_every_weight_change_is_seen(batches, change, monkeypatch):
    a, new = tiny(1), tiny(7)
    before = play(a, batches[8])
    change(a, new)
    net.TABLE_COUNTS.update(kept=0, made=0)
    got = play(a, batches[8])
    assert net.TABLE_COUNTS["made"] == 1 and net.TABLE_COUNTS["kept"] == 0
    assert same(got, own(a, batches[8], monkeypatch)) and not same(got, before)
    assert same(play(a, batches[8]), got) and net.TABLE_COUNTS["kept"] == 1


@pytest.mark.parametrize("name", ["desc_squeeze.weight", "desc_squeeze.bias", "names.weight", "gain", "fact_move.weight",
                                  "fact_desc.weight", "desc_table"])
def test_every_single_source_is_watched(batches, name, monkeypatch):
    m = tiny()
    play(m, batches[3])
    with torch.no_grad():
        dict([*m.named_parameters(), *m.named_buffers()])[name].mul_(1.5)
    assert same(play(m, batches[3]), own(m, batches[3], monkeypatch)) and net.TABLE_COUNTS["made"] == 2


@pytest.mark.parametrize("mode", ["train", "eval"])
@pytest.mark.parametrize("opt", [torch.optim.SGD, torch.optim.Adam])
@pytest.mark.parametrize("foreach", [False, True])
def test_an_optimiser_step_is_seen(batches, opt, foreach, mode, monkeypatch):
    """Also with the model left in eval mode, where only the version counters can tell."""
    m = tiny()
    before = play(m, batches[5])
    if mode == "train":
        m.train()
    o = m(batches[8], predict=False)
    (o.value.sum() + o.logits[torch.isfinite(o.logits)].sum()).backward()
    opt(m.parameters(), lr=1e-2, foreach=foreach).step()
    m.eval()
    if mode == "eval":
        m.zero_grad(set_to_none=True)
    got = play(m, batches[5])
    assert same(got, own(m, batches[5], monkeypatch)) and not same(got, before)


def test_the_thread_count_is_part_of_the_comparison(batches):
    n = torch.get_num_threads()
    m = tiny()
    try:
        play(m, batches[2])
        torch.set_num_threads(n + 1)
        play(m, batches[2])
        assert net.TABLE_COUNTS["made"] == 2
    finally:
        torch.set_num_threads(n)


def test_a_freed_weights_identity_or_address_cannot_come_back(batches, monkeypatch):
    """Python gives a new object a freed one's id and the allocator a freed block's address. The entry holds its sources
    and their storages, so neither can happen while it is compared against."""
    m = tiny()
    for i in range(30):
        play(m, batches[1])
        old_id, old_ptr = id(m.gain), m.gain.data_ptr()
        shape = m.gain.shape
        if i % 2:
            del m.gain
            gc.collect()
            m.gain = torch.nn.Parameter(torch.full(shape, 1.0 + i))
            assert id(m.gain) != old_id
        else:
            m.gain.data = torch.empty(0)
            gc.collect()
            m.gain.data = torch.full(shape, 1.0 + i)
        assert m.gain.data_ptr() != old_ptr
        assert same(play(m, batches[1]), own(m, batches[1], monkeypatch)), i


def test_weights_without_a_version_counter_keep_nothing(batches, monkeypatch):
    with torch.inference_mode():
        m = tiny()
        m.gain = torch.nn.Parameter(torch.ones_like(m.gain), requires_grad=False)
    assert m.gain.is_inference()
    for _ in range(2):
        play(m, batches[2])
    assert net.TABLE_COUNTS["kept"] == net.TABLE_COUNTS["made"] == 0 and net._KEPT not in m.__dict__
    with torch.inference_mode():
        m.gain.mul_(2.0)
    assert same(play(m, batches[2]), own(m, batches[2], monkeypatch))


def test_a_write_through_data_needs_clear_tables_and_the_verify_mode_catches_it(batches, monkeypatch):
    m, new = tiny(1), tiny(7)
    monkeypatch.setattr(net, "VERIFY_TABLES", True)
    for b in batches.values():
        play(m, b)
    assert net.TABLE_COUNTS["kept"] == len(batches) - 1            # compared at every use, all equal
    with torch.no_grad():
        torch._foreach_copy_([p.data for p in m.parameters()], [q.detach() for q in new.parameters()])
    with pytest.raises(net.KeptTablesError, match="clear_tables"):
        play(m, batches[2])
    m.clear_tables()
    assert same(play(m, batches[2]), own(new, batches[2], monkeypatch))


def test_the_trainers_restore_clears_them(batches, monkeypatch):
    from vespasian.train.ppo import PPOConfig
    from vespasian.train.ppo5 import FastPPOTrainer

    m = tiny()
    tr = FastPPOTrainer(m, PPOConfig(lr=3e-4, entropy_coef=0.01, batch_size=8, gae_lambda=0.95), seed=1)
    m.eval()
    first = play(m, batches[5])
    tr._snapshot()
    _in_place(m, tiny(7))
    assert not same(play(m, batches[5]), first)                    # kept for the weights about to be thrown away
    tr._restore()
    assert same(play(m, batches[5]), first)


def test_only_the_trainers_restore_writes_through_data():
    """The scan behind the rule: every other in-place write in the package goes through something torch counts."""
    import re

    found = []
    for p in sorted((model_api.ROOT / "vespasian").rglob("*.py")):
        for line in p.read_text().splitlines():
            code = line.split("#")[0]
            if re.search(r"\b(p|q|param|weight|bias|tensor|t)\.data\b(?!\()", code) and "`" not in code:
                found.append((p.relative_to(model_api.ROOT).as_posix(), code.strip()))
    assert found == [("vespasian/train/kerneladam.py",        # gives a parameter another tensor: a new data_ptr, so the tables' key changes
                      "p.data = self._weights[start:start + p.numel()].view(p.shape).copy_(p)"),
                     ("vespasian/train/ppo5.py",
                      "torch._foreach_copy_([p.data for p in self.params], self._saved_params)")]


# ------------------------------------------------------------------------------------------------ never in training
def test_training_and_gradients_never_use_them(batches):
    m = tiny()
    play(m, batches[3], torch.inference_mode)
    net.TABLE_COUNTS.update(kept=0, made=0, not_kept=0)
    o = m(batches[3], predict=False)                               # eval mode, gradients on
    assert o.logits.requires_grad
    o.value.sum().backward()
    assert m.desc_squeeze.weight.grad is not None and m.gain.grad is not None
    m.train()
    assert net._KEPT not in m.__dict__
    m(batches[3], predict=False).value.sum().backward()
    with torch.no_grad():
        m(batches[3], predict=False)
    m.eval()
    with torch.no_grad(), torch.autocast("cpu", dtype=torch.bfloat16):
        m(batches[3], predict=False)
    assert net.TABLE_COUNTS == {"kept": 0, "made": 0, "not_kept": 4}


def test_tables_made_in_inference_mode_are_plain_tensors(batches):
    m = tiny()
    play(m, batches[3], torch.inference_mode)
    kept = m.__dict__[net._KEPT][3]
    assert len(kept) == 4 and not any(t.is_inference() or t.requires_grad for t in kept)


# ------------------------------------------------------------------------------------------------ files and copies
def test_no_state_file_or_copy_carries_them(batches, monkeypatch):
    def saved(m):
        f = io.BytesIO()
        torch.save(m.state_dict(), f)
        return f.getvalue()

    m = tiny()
    before = saved(m), [n for n, _ in m.named_parameters()], [n for n, _ in m.named_buffers()], len(pickle.dumps(m))
    want = play(m, batches[5])
    assert net._KEPT in m.__dict__
    assert before == (saved(m), [n for n, _ in m.named_parameters()], [n for n, _ in m.named_buffers()],
                      len(pickle.dumps(m)))
    f = io.BytesIO()
    torch.save(m, f)
    f.seek(0)
    for c in (copy.deepcopy(m), copy.copy(m), pickle.loads(pickle.dumps(m)), torch.load(f, weights_only=False),
              m.drop_prediction_head()):
        assert net._KEPT not in c.__dict__
        assert same(play(c, batches[5]), want)
    assert net._KEPT in m.__dict__
    twin = copy.deepcopy(m)
    with torch.no_grad():
        twin.gain.mul_(2.0)
    assert same(play(m, batches[5]), want) and not same(play(twin, batches[5]), want)


def test_the_run_still_finds_no_fact_store():
    from vespasian.ops import audit

    audit.assert_no_cache({"caching": "off"}, model_api.ROOT)
