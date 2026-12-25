"""GPU work that macOS drops in the move chooser is computed again (vespasian/selfplay/gpufault.py) and leaves no trace: the
same answers, random draws and ring records as without the drop, also when the drop spoiled what the model keeps between
passes. Anything that cannot be computed again safely still ends the run. The drops are planted on the CPU; only the last
test runs on the Mac's GPU, and no test can make macOS drop real work.
"""
from __future__ import annotations

import pytest
import torch

from tests.phase5 import tape5
from tests.phase5.test_actor_tape5 import same
from vespasian.league import model_api
from vespasian.model5 import net
from vespasian.selfplay import gpufault
from vespasian.selfplay.actor import Actor
from vespasian.selfplay.trajectory import TrajectoryError

VICTIM = "Discarded (victim of GPU error/recovery) (00000005:kIOGPUCommandBufferCallbackErrorInnocentVictim)"
DISPLAY = "Impacting Interactivity (0000000e:kIOGPUCommandBufferCallbackErrorImpactingInteractivity)"
HANG = "Caused GPU Timeout Error (00000002:kIOGPUCommandBufferCallbackErrorTimeout)"


def drop(why=VICTIM):
    return torch.AcceleratorError(f"MPS command buffer execution failed: {why}. This error may have been asynchronously "
                                  "reported, so the stack trace below might be incorrect.")


@pytest.fixture(scope="module")
def tape():
    return tape5.record(51701, games=4, past=3)


@pytest.fixture(scope="module", params=[False, True], ids=["cpu path", "gpu path"])
def gpu(request):
    """The gpu path (run on the CPU): every model asked in one call is computed first and read once, so a drop loses all."""
    return request.param


@pytest.fixture(scope="module")
def clean(tape, gpu):
    return tape5.replay(tape, gpu=gpu)


def planted(monkeypatch, bad, why=VICTIM, note=True, harm=None):
    """Makes passes number `bad` (counted over all models, tries included) fail as a drop does: what the pass made and kept
    holds rubbish, and the error comes when the answer is read. -> the count so far, the waits asked for."""
    seen, waits = {"n": 0}, []
    put = Actor.set_model
    monkeypatch.setattr(net, "_CONSTS", {})

    def set_model(self, key, m):
        if note:
            gpufault.mark(m)

        def forward(*a, _f=m.forward, **kw):
            n, seen["n"] = seen["n"], seen["n"] + 1
            if n not in bad:
                return _f(*a, **kw)
            m.clear_tables()
            net._CONSTS.clear()
            _f(*a, **kw)
            with torch.no_grad():
                for t in (*m.__dict__[net._KEPT][3], *net._CONSTS.values()):
                    t.zero_()
                if harm:
                    harm(m)
            raise drop(why)
        m.forward = forward
        put(self, key, m)

    monkeypatch.setattr(Actor, "set_model", set_model)
    monkeypatch.setattr(gpufault.time, "sleep", waits.append)
    return seen, waits


@pytest.mark.parametrize("why", [VICTIM, DISPLAY])
def test_a_drop_leaves_no_trace(tape, gpu, clean, monkeypatch, capfd, why):
    _, waits = planted(monkeypatch, {0, 7, 20, 21}, why)
    r = tape5.replay(tape, gpu=gpu)
    same(r, clean)
    assert r.actor.passes == clean.actor.passes
    assert r.actor.retry.drops == 4 and waits == [0.25, 0.25, 0.25, 1.0]
    assert capfd.readouterr().err.count("[gpu] macOS dropped") == 4


def test_only_computing_again_would_be_wrong(tape, gpu, monkeypatch):
    """The planted drops do spoil what is kept: without letting go of it another move is answered than the game's."""
    planted(monkeypatch, {0, 7})
    monkeypatch.setattr(gpufault, "_forget", lambda device, models: None)
    with pytest.raises(TrajectoryError, match="is not the traced choice"):
        tape5.replay(tape, gpu=gpu)


def _spoil_weight(m):
    next(m.parameters()).view(-1)[0].add_(1)


def _spoil_fixed(m):
    m.desc_table[1, 0] += 1


@pytest.mark.parametrize("harm", [_spoil_weight, _spoil_fixed])
def test_a_model_that_is_not_whole_is_never_used(tape, gpu, monkeypatch, harm):
    seen, _ = planted(monkeypatch, {5}, harm=harm)
    with pytest.raises(RuntimeError, match="no longer the one that was loaded"):
        tape5.replay(tape, gpu=gpu)
    assert seen["n"] == 6                                    # nothing was computed after the drop


def test_a_model_without_a_note_is_not_used_again(tape, gpu, monkeypatch):
    planted(monkeypatch, {5}, note=False)
    with pytest.raises(RuntimeError, match="never noted"):
        tape5.replay(tape, gpu=gpu)


def test_the_third_drop_in_a_row_ends_the_run(tape, gpu, monkeypatch):
    seen, waits = planted(monkeypatch, {5, 6, 7})
    with pytest.raises(torch.AcceleratorError, match="InnocentVictim"):
        tape5.replay(tape, gpu=gpu)
    assert seen["n"] == 8 and waits == [0.25, 1.0]


def test_other_errors_end_the_run_at_once(tape, gpu, monkeypatch):
    seen, waits = planted(monkeypatch, {5}, HANG)
    with pytest.raises(torch.AcceleratorError, match="Timeout"):
        tape5.replay(tape, gpu=gpu)
    assert seen["n"] == 6 and not waits


def test_which_errors_count():
    assert gpufault.dropped(drop(VICTIM)) and gpufault.dropped(drop(DISPLAY))
    assert not gpufault.dropped(drop(HANG)) and not gpufault.dropped(RuntimeError(str(drop())))
    assert not gpufault.dropped(torch.AcceleratorError("index out of range"))


def test_too_many_drops_in_ten_minutes_end_the_run():
    now = [0.0]
    r = gpufault.Retry("cpu", clock=lambda: now[0], sleep=lambda s: None)

    def once():
        todo = [drop()]

        def compute():
            if todo:
                raise todo.pop()
            return "answer"
        return r.run(compute, [])

    for _ in range(5):
        assert once() == "answer"
        now[0] += 60
    with pytest.raises(torch.AcceleratorError):
        once()
    now[0] += 601
    assert once() == "answer"


def test_new_weights_are_noted_only_when_they_are_all_there():
    cfg = model_api.tiny_config()
    m, new = model_api.build(cfg, seed=1), model_api.build(cfg, seed=2).state_dict()
    gpufault.mark(m)
    assert gpufault.intact(m)
    gpufault.unmark_weights(m)
    assert not gpufault.intact(m)
    m.load_state_dict(new)
    gpufault.mark_weights(m, new)
    assert gpufault.intact(m)
    with torch.no_grad():
        next(m.parameters()).zero_()
    assert not gpufault.intact(m)


@pytest.mark.skipif(not torch.backends.mps.is_available(), reason="needs the Mac's GPU")
def test_on_the_gpu_a_model_is_whole_and_computes_again_the_same():
    m = model_api.build(model_api.tiny_config(), seed=1)
    gpufault.mark(m)
    m = m.to("mps")
    assert gpufault.intact(m)
    pos, todo = model_api.fixed_positions(8, 5), [drop()]

    def compute():
        with torch.inference_mode():
            logits, value = model_api.forward(m, pos)
        out = logits.float().cpu(), value.float().cpu()
        if todo:
            raise todo.pop()
        return out

    r = gpufault.Retry("mps", sleep=lambda s: None)
    a, b = r.run(compute, [m]), compute()
    assert r.drops == 1 and all(torch.allclose(x, y, atol=1e-5) for x, y in zip(a, b))
