"""The model's speed switches (vespasian/model5/net.py) change no number on the CPU.

    PROPS_SINGLE (on)     an option's matched move row read alone, when every option of the batch matches at most one of its
                          actor's moves (checked here on the CPU; on a GPU only when the batch says so: PROPS_ONE, which the
                          trainer finds ahead of time). Exact: outputs and every gradient, both precisions.
    JOINT_GATHER (off)    a joint row reads its options' parts by index instead of through a one-hot product. The outputs are
                          exact; the gradients add the same terms in another order, so from 448 joint rows on (or for one
                          position) their last bits differ: that is why it is off.
    the kept constants    small index ranges made once per device; nothing writes into them
"""
from __future__ import annotations

import pytest
import torch

from tests.phase5.test_fixed_shapes5 import _cases, _switch
from tests.phase5.test_net5_speed import _ppo_inputs, _training_batch
from tests.phase5.test_plan_ahead5 import _perms, _repeat, _train, same_training
from vespasian.league import model_api
from vespasian.model5 import net
from vespasian.model5.batch import Batch5
from vespasian.train import ppo, ppo5

SEED = 51801


@pytest.fixture(scope="module")
def tbatch(multi):
    return _training_batch(multi[1])


@pytest.fixture(scope="module")
def model():
    return net.make_model5(seed=SEED)


def _twins(batch):
    """The batch with positions whose actors know one move twice (same id and description row, other numbers): options that
    match two moves."""
    b = Batch5({k: v.clone() for k, v in batch.items()})
    full = b["move_mask"].sum(-1) >= 2
    b["move_cat"][:, :, 1] = torch.where(full[..., None], b["move_cat"][:, :, 0], b["move_cat"][:, :, 1])
    assert bool(full.any()) and not net.props_one(b)
    return b


def _both(batch):
    return {**_cases(batch), "two moves match": _twins(batch), "one position": batch.index(torch.tensor([5]))}


def _run(m, b, amp=False, seed=SEED + 1):
    """(outputs, losses, gradients) of one pass forward and back."""
    for p in m.parameters():
        p.grad = None
    m.train()
    with torch.autocast("cpu", dtype=torch.float16, enabled=amp):
        out = m(b)
        parts = ppo.ppo_losses(out, *_ppo_inputs(b, seed))
        total, _ = ppo._total(parts, 0.01)
    total.backward()
    return [out.logits.detach(), out.value.detach(), out.pred_logits.detach(), total.detach(), *(x.detach() for x in parts),
            *(p.grad.clone() if p.grad is not None else torch.zeros(()) for p in m.parameters())]


def _paths(monkeypatch):
    """Counts which way each scorer reads its matched move rows: the shape of the row index tells. On the path without
    MERGE_INPUTS (the other one: tests/phase5/test_inputs5.py)."""
    monkeypatch.setattr(net, "MERGE_INPUTS", False)
    seen = {"one": 0, "four": 0}
    real = net._rows

    def rows(x, idx, ok):
        if idx.dim() == 2 and idx.shape[-1] == 4:
            seen["four"] += 1
        return real(x, idx, ok)

    one = net._matched_row

    def matched(*a):
        seen["one"] += 1
        return one(*a)

    monkeypatch.setattr(net, "_rows", rows)
    monkeypatch.setattr(net, "_matched_row", matched)
    return seen


# ------------------------------------------------------------------------------------------------ PROPS_SINGLE
@pytest.mark.parametrize("pad", [True, False])
@pytest.mark.parametrize("amp", [False, True])
def test_the_matched_row_alone_gives_every_bit(model, tbatch, monkeypatch, amp, pad):
    _switch(monkeypatch, pad)
    seen = _paths(monkeypatch)
    for name, b in _both(tbatch).items():
        monkeypatch.setattr(net, "PROPS_SINGLE", False)
        off = _run(model, b, amp)
        assert seen["one"] == 0
        monkeypatch.setattr(net, "PROPS_SINGLE", True)
        seen["four"] = 0
        on = _run(model, b, amp)
        assert all(torch.equal(x, y) for x, y in zip(off, on, strict=True)), name
        assert (seen["one"], seen["four"]) == ((0, 2) if name == "two moves match" else (2, 0)), (name, seen)
        seen.update(one=0, four=0)


def test_without_the_check_two_matches_would_be_wrong(model, tbatch):
    """The condition matters: told that it holds where it does not, the model reads one of the two rows."""
    b = _twins(tbatch)
    b["move_num"][:, :, 1] = b["move_num"][:, :, 0] * 0.5
    want = _run(model, b)
    assert not torch.equal(_run(model, Batch5({**b, net.PROPS_ONE: True}))[0], want[0])


def test_props_one_is_the_largest_number_of_matches(tbatch):
    c, v = net._cols("sopt_cat"), net._cols("move_cat")
    for name, b in _both(tbatch).items():
        most = 0
        for k in ("sopt_cat", "o_sopt_cat"):
            cat = b[k].reshape(len(b), -1, b[k].shape[-1])
            m = net.match_moves(cat[..., c["actor"]], cat[..., c["move"]], cat[..., c["move_vec"]],
                                b["move_cat"][..., v["move"]], b["move_cat"][..., v["move_vec"]], b["move_mask"])
            most = max(most, int(m.sum(-1).max()))
        assert net.props_one(b) is (most <= 1) is (name != "two moves match"), name


def test_the_trainer_says_it_once_for_the_whole_rollout(tbatch, monkeypatch):
    """Ahead of time and only when it holds everywhere: one position with a twin move sends every minibatch the old way, and
    the weights are the reference trainer's either way."""
    monkeypatch.setattr(ppo5, "MINIBATCH", 48)
    b = _repeat(tbatch, 130, 1)
    mixed = Batch5({k: torch.cat([v[:-4], w[-4:]]) for (k, v), w in zip(b.items(), _twins(b).values())})
    assert net.props_one(b) and not net.props_one(mixed)
    for batch, says in ((b, True), (mixed, None)):
        plans = ppo5.plans_ahead(batch, _perms(len(batch), 2), torch.device("cpu"))
        assert [p.get(net.PROPS_ONE) for p in plans] == [says] * 6
        monkeypatch.setattr(net, "PROPS_SINGLE", False)
        off = _train(batch, monkeypatch)
        assert net.PROPS_ONE not in ppo5.plans_ahead(batch, _perms(len(batch), 2), torch.device("cpu"))[0]
        monkeypatch.setattr(net, "PROPS_SINGLE", True)
        same_training(off, _train(batch, monkeypatch))


def test_a_gpu_batch_that_does_not_say_so_takes_the_old_way(model, tbatch, monkeypatch):
    """Checking on a GPU would stop it: only the CPU checks by itself."""
    seen = _paths(monkeypatch)
    monkeypatch.setattr(net, "_checks_itself", lambda device: False)
    _run(model, tbatch)
    assert seen == {"one": 0, "four": 2}
    _run(model, Batch5({**tbatch, net.PROPS_ONE: True}))
    assert seen == {"one": 2, "four": 2}


# ------------------------------------------------------------------------------------------------ JOINT_GATHER
@pytest.mark.parametrize("amp", [False, True])
def test_reading_by_index_gives_every_output_bit_and_close_gradients(model, tbatch, monkeypatch, amp):
    outside = Batch5({k: v.clone() for k, v in tbatch.items()})
    outside["joint"][:, 3] = torch.tensor([-1, 40])                 # indices that name no option
    outside["joint"][:, 4, 0] = 26
    for name, b in {**_both(tbatch), "outside": outside}.items():
        monkeypatch.setattr(net, "JOINT_GATHER", False)
        off = _run(model, b, amp)
        monkeypatch.setattr(net, "JOINT_GATHER", True)
        on = _run(model, b, amp)
        assert all(torch.equal(x, y) for x, y in zip(off[:12], on[:12], strict=True)), name
        scale = max(float(x.abs().max()) for x in off[12:])
        assert max(float((x - y).abs().max()) for x, y in zip(off[12:], on[12:], strict=True)) <= 1e-6 * scale, name


def test_it_is_off_and_the_other_is_on():
    assert net.PROPS_SINGLE is True and net.JOINT_GATHER is False


# ------------------------------------------------------------------------------------------------ playing
def test_a_playing_model_answers_the_same(model, tbatch, monkeypatch):
    m = model.eval()
    for name, b in _both(tbatch).items():
        acting = Batch5({k: v for k, v in b.items() if not k.startswith("o_")})
        out = {}
        for props in (False, True):
            for joint in (False, True):
                monkeypatch.setattr(net, "PROPS_SINGLE", props)
                monkeypatch.setattr(net, "JOINT_GATHER", joint)
                for grad_off in (torch.no_grad, torch.inference_mode):
                    with grad_off():
                        o = m(acting, predict=False)
                    out[props, joint, grad_off] = o.logits.clone(), o.value.clone()
        first = next(iter(out.values()))
        assert all(torch.equal(a, b) for v in out.values() for a, b in zip(first, v)), name


# ------------------------------------------------------------------------------------------------ constants
def test_constants_made_while_playing_serve_training(tbatch, monkeypatch):
    """Made first under inference mode they are still plain tensors; there are few of them, whatever batches come; and no
    pass writes into one."""
    monkeypatch.setattr(net, "_CONSTS", {})
    m = model_api.build(model_api.tiny_config(), seed=2).eval()
    with torch.inference_mode():
        m(tbatch, predict=False)
    assert net._CONSTS and not any(t.is_inference() for t in net._CONSTS.values())
    kept = {k: v.clone() for k, v in net._CONSTS.items()}
    n = len(kept)
    _run(m, tbatch)
    for k in (1, 7, 30, 90):
        _run(m, _repeat(tbatch, k, k))
    assert len(net._CONSTS) <= n + 2 and all(torch.equal(net._CONSTS[k], v) for k, v in kept.items())
