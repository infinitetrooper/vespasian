"""The learner's index lists found for a whole update at once (vespasian/train/ppo5.py PLAN_AHEAD) are the lists found
minibatch by minibatch before it, and training with them is bit for bit the same.

    net.option_used        by scatter: the same mask as the comparison of every joint row with every slot option
    net.move_row_ids, net.first_inv   the distinct move rows of a minibatch from ids given once to the whole rollout's rows:
                           net.unique_move_rows' (first, inv)
    ppo5.plans_ahead       every minibatch's lists, one copy to the device
"""
from __future__ import annotations

import pytest
import torch

from tests.phase5.test_fixed_shapes5 import _cases, _switch
from tests.phase5.test_net5_speed import _ppo_inputs, _training_batch
from vespasian.league import model_api
from vespasian.model5 import net
from vespasian.train import ppo, ppo5

SEED = 51601


@pytest.fixture(scope="module")
def tbatch(multi):
    return _training_batch(multi[1])


def _repeat(batch, n, seed):
    g = torch.Generator().manual_seed(seed)
    return batch.index(torch.randint(0, len(batch), (n,), generator=g))


def _rollout(batch, seed):
    actions, old_logp, adv, ret, label = _ppo_inputs(batch, seed)
    old_value = torch.rand(len(batch), generator=torch.Generator().manual_seed(seed))
    return ppo.Rollout(batch=batch, actions=actions, old_logp=old_logp, old_value=old_value, advantages=adv,
                       returns=ret, opp_label=label)


def _perms(n, seed):
    g = torch.Generator().manual_seed(seed)
    return torch.stack([torch.randperm(n, generator=g) for _ in range(ppo.PPO_PASSES)])


def _per_step(batch, perms, device="cpu"):
    """The lists as the trainer found them before PLAN_AHEAD, one minibatch at a time."""
    masks = net.row_masks(batch)
    for perm in perms:
        for ic in perm.split(ppo5.MINIBATCH):
            first, inv = net.unique_move_rows(batch["move_cat"][ic], batch["move_num"][ic])
            yield {net.MOVE_FIRST: net.pad_index(first, inv.shape[0], net.pads(device)), net.MOVE_INV: inv,
                   **net.plan_from_masks({k: m[ic] for k, m in masks.items()}, device)}


# ------------------------------------------------------------------------------------------------ the masks
def _compared(ix, S):
    ar = torch.arange(S)
    return torch.stack([(ix[..., c].unsqueeze(-1) == ar).any(1) for c in (0, 1)], dim=1)


def test_option_used_is_the_comparison_also_outside_the_range(tbatch):
    for b in _cases(tbatch).values():
        for k, s in (("joint", "sopt_cat"), ("o_joint", "o_sopt_cat")):
            S = b[s].shape[2]
            assert torch.equal(net.option_used(b[k], S), _compared(b[k], S))
    g = torch.Generator().manual_seed(SEED)
    for B, N, S in ((1, 1, 1), (7, 64, 26), (3, 0, 5), (0, 4, 5), (40, 9, 3)):
        ix = torch.randint(-3, S + 4, (B, N, 2), generator=g)
        got = net.option_used(ix, S)
        assert got.dtype == torch.bool and torch.equal(got, _compared(ix, S))


# ------------------------------------------------------------------------------------------------ the move rows
def _same_rows(cat, num, picks):
    ids, count = net.move_row_ids(cat, num)
    assert ids.shape == (cat.shape[0], cat.shape[1] * cat.shape[2]) and (count == 0 or ids.max() == count - 1)
    for ic in picks:
        first, inv = net.first_inv(ids[ic.numpy()].reshape(-1), count)
        f, i = net.unique_move_rows(cat[ic], num[ic])
        assert first.dtype == inv.dtype == torch.long and torch.equal(first, f) and torch.equal(inv, i)


def test_distinct_move_rows_from_the_rollouts_ids(tbatch):
    g = torch.Generator().manual_seed(SEED + 1)
    B = len(tbatch)
    picks = [torch.randperm(B, generator=g)[:k] for k in (1, 2, 7, B // 2, B)] + [torch.zeros(5, dtype=torch.long)]
    _same_rows(tbatch["move_cat"], tbatch["move_num"], picks)


def test_move_rows_differ_by_any_bit_as_before():
    """0.0 and -0.0 are two rows and a NaN equals itself (rows are compared by their bytes)."""
    cat = torch.zeros(6, 1, 1, 5, dtype=torch.long)
    num = torch.zeros(6, 1, 1, 3)
    num[1, 0, 0, 1], num[2, 0, 0, 1], num[3, 0, 0, 1] = -0.0, float("nan"), float("nan")
    cat[4, 0, 0, 4] = 1
    ids, count = net.move_row_ids(cat, num)
    assert ids[:, 0].tolist() == [0, 1, 2, 2, 3, 0] and count == 4
    _same_rows(cat, num, [torch.tensor([5, 3, 2, 1, 0]), torch.tensor([4, 4])])


# ------------------------------------------------------------------------------------------------ whole plans
@pytest.mark.parametrize("pad", [True, False])
def test_plans_ahead_are_the_per_step_plans(tbatch, monkeypatch, pad):
    _switch(monkeypatch, pad)
    monkeypatch.setattr(ppo5, "MINIBATCH", 48)
    cases = {**_cases(tbatch), "odd size": _repeat(tbatch, 131, 1), "one": tbatch.index(torch.tensor([3])),
             "whole": _repeat(tbatch, 96, 2)}
    for name, b in cases.items():
        perms = _perms(len(b), SEED + 2)
        got, want = ppo5.plans_ahead(b, perms, torch.device("cpu")), list(_per_step(b, perms))
        assert len(got) == len(want) == 2 * -(-len(b) // 48), name
        for x, y in zip(got, want):
            x.pop(net.PROPS_ONE, None)                              # (no list: tests/phase5/test_model_switches5.py)
            assert list(x) == list(y) and all(torch.equal(x[k], y[k]) and x[k].dtype == y[k].dtype for k in y), name
            # each list is a tensor of its own, not a window on the packed copy
            assert all(v.storage_offset() == 0 and v.untyped_storage().nbytes() == 8 * v.numel() for v in x.values())


def test_a_batch_without_opponent_arrays_is_planned_too(tbatch, monkeypatch):
    b = type(tbatch)({k: v for k, v in tbatch.items() if not k.startswith("o_")})
    perms = _perms(len(b), SEED + 3)
    for x, y in zip(ppo5.plans_ahead(b, perms, torch.device("cpu")), _per_step(b, perms), strict=True):
        assert net.ROWS_O_OPT not in x and all(torch.equal(x[k], y[k]) for k in y)


# ------------------------------------------------------------------------------------------------ training
def _train(batch, monkeypatch, *, updates=2, amp=False, nan_at=None, cfg=None, **switches):
    monkeypatch.setattr(ppo5, "MINIBATCH", 48)
    for k, v in switches.items():
        monkeypatch.setattr(ppo5, k, v)
    m = model_api.build(model_api.tiny_config(), seed=5)
    tr = ppo5.FastPPOTrainer(m, ppo.PPOConfig(lr=3e-3, entropy_coef=0.01, batch_size=len(batch), gae_lambda=0.95,
                                                 **(cfg or {})), amp=amp,
                             seed=9)
    stats = []
    for k in range(updates):
        ro = _rollout(batch, SEED + 10 + k)
        if nan_at is not None and k == nan_at[0]:
            ro.returns[nan_at[1]] = float("nan")
        stats.append(tr.update(ro, measure_share=k == 0))
    return tr, stats


def same_training(a, b):
    """Two trainers and their statistics, equal to the last bit (NaN equal to NaN)."""
    (ta, sa), (tb, sb) = a, b
    for x, y in zip(ta.model.state_dict().values(), tb.model.state_dict().values(), strict=True):
        assert torch.equal(x, y)
    oa, ob = ta.opt.state_dict(), tb.opt.state_dict()
    assert oa["param_groups"] == ob["param_groups"] and list(oa["state"]) == list(ob["state"])
    for i in oa["state"]:
        assert list(oa["state"][i]) == list(ob["state"][i])
        assert all(torch.equal(oa["state"][i][k], ob["state"][i][k]) for k in oa["state"][i])
    assert repr(sa) == repr(sb)
    assert (ta.updates, ta.skipped_updates) == (tb.updates, tb.skipped_updates)
    assert torch.equal(ta.gen.get_state(), tb.gen.get_state())


@pytest.mark.parametrize("amp", [False, True])
def test_training_with_plans_ahead_is_bit_for_bit_the_same(tbatch, monkeypatch, amp):
    b = _repeat(tbatch, 200, 4)
    off = _train(b, monkeypatch, PLAN_AHEAD=False, amp=amp)
    on = _train(b, monkeypatch, PLAN_AHEAD=True, amp=amp)
    assert not off[1][0]["skipped"] and off[1][0]["minibatches"] == 10
    same_training(off, on)


def test_nothing_is_copied_to_the_device_between_the_first_and_the_last_forward(tbatch, monkeypatch):
    """Every Tensor.to that names a device is counted; the first forward pass starts the count and the last ends it. The
    lists found one minibatch at a time are the control: six copies per minibatch. With the inputs worked out once
    (ppo5.INPUTS_ONCE, which needs PLAN_AHEAD) as without."""
    copies, marks = [], []
    real_to, real_fwd = torch.Tensor.to, net.FullNet.forward

    def to(self, *a, **kw):
        if any(isinstance(x, (torch.device, str)) for x in (*a, *kw.values())):
            copies.append(tuple(self.shape))
        return real_to(self, *a, **kw)

    def fwd(self, b, predict=True):
        marks.append(len(copies))
        return real_fwd(self, b, predict)

    monkeypatch.setattr(torch.Tensor, "to", to)
    monkeypatch.setattr(net.FullNet, "forward", fwd)
    b = _repeat(tbatch, 150, 5)
    for on, once in ((False, True), (True, False), (True, True)):
        monkeypatch.setattr(ppo5, "INPUTS_ONCE", once)
        copies.clear(), marks.clear()
        _train(b, monkeypatch, PLAN_AHEAD=on, updates=1)
        steps = marks[-8:]                                          # (the share's measurement runs forward once before)
        assert len(marks) == 9 and marks[0] > 0
        # (the clip names the gradients' own device for each 0-d norm: no copy from the host)
        lists = [c for c in copies[steps[0]:steps[-1]] if c != ()]
        assert len(lists) == (0 if on else 6 * 7), on


# ------------------------------------------------------------------------------------------------ statistics (DEFER_STATS)
@pytest.mark.parametrize("amp", [False, True])
def test_statistics_read_once_at_the_end_are_the_same(tbatch, monkeypatch, amp):
    b = _repeat(tbatch, 200, 6)
    off = _train(b, monkeypatch, DEFER_STATS=False, amp=amp, updates=3)
    on = _train(b, monkeypatch, DEFER_STATS=True, amp=amp, updates=3)
    assert not any(s["skipped"] for s in off[1])
    assert any(s["pred_acc_first_pass"] != s["pred_acc"] for s in off[1])             # the first pass's sums are its own
    same_training(off, on)


@pytest.mark.parametrize("row", [0, 77, 199])
def test_a_nan_is_counted_skipped_and_undone_the_same(tbatch, monkeypatch, row):
    """A NaN return in one row: that row's minibatch comes at another place of each pass, and every one after it is NaN too
    (the weights are). The middle update is skipped and undone; the next one trains."""
    b = _repeat(tbatch, 200, 7)
    off = _train(b, monkeypatch, DEFER_STATS=False, updates=3, nan_at=(1, row))
    on = _train(b, monkeypatch, DEFER_STATS=True, updates=3, nan_at=(1, row))
    assert [s["skipped"] for s in on[1]] == [False, True, False] and on[1][1]["nonfinite"] >= 5
    same_training(off, on)


def test_a_nan_first_seen_at_minibatch_k(tbatch, monkeypatch):
    """The gradient of one minibatch is poisoned: the count of non-finite minibatches says at which one it was."""
    b = _repeat(tbatch, 200, 8)                                   # 5 minibatches a pass, 10 in all
    for k in (0, 4, 5, 9):                                        # the ends of both passes
        got = []
        for on in (False, True):
            real, n = ppo5._clip_grad_norm, []

            def clip(params, max_norm, scale):
                n.append(1)
                if len(n) == k + 1:
                    params[0].grad[0] = float("inf")
                return real(params, max_norm, scale)

            with monkeypatch.context() as c:
                c.setattr(ppo5, "_clip_grad_norm", clip)
                got.append(_train(b, monkeypatch, DEFER_STATS=on, updates=1))
        assert got[1][1][0]["nonfinite"] == 10 - k and got[1][1][0]["skipped"]
        same_training(*got)


def test_weights_gone_bad_without_a_bad_loss_are_seen(tbatch, monkeypatch):
    """The last step may break a weight after every loss and norm was finite: the finite check of the weights counts it."""
    b = _repeat(tbatch, 100, 9)
    got = []
    for on in (False, True):
        real, n = torch.optim.Adam.step, []

        def step(self, *a, **kw):
            real(self, *a, **kw)
            n.append(1)
            if len(n) == 6:
                with torch.no_grad():
                    self.param_groups[0]["params"][0][0] = float("nan")

        with monkeypatch.context() as c:
            c.setattr(torch.optim.Adam, "step", step)
            got.append(_train(b, monkeypatch, DEFER_STATS=on, updates=1))
    assert got[1][1][0]["nonfinite"] == 1 and got[1][1][0]["skipped"]
    same_training(*got)


def test_the_statistics_are_read_with_one_sync(tbatch, monkeypatch):
    """Nothing is read back before the last optimiser step."""
    from torch.utils._python_dispatch import TorchDispatchMode

    reads, steps = [], []

    class Reads(TorchDispatchMode):
        def __torch_dispatch__(self, func, types, args=(), kwargs=None):
            if func.overloadpacket.__name__ in ("_local_scalar_dense", "item"):
                reads.append(len(steps))
            return func(*args, **(kwargs or {}))

    real = torch.optim.Adam.step
    monkeypatch.setattr(torch.optim.Adam, "step", lambda self: steps.append(1) or _off(real, self))

    def _off(f, self):                    # Adam reads its own step counts, which live on the CPU
        with torch.utils._python_dispatch._disable_current_modes():
            return f(self)

    b = _repeat(tbatch, 100, 10)
    monkeypatch.setattr(ppo5, "MINIBATCH", 48)
    m = model_api.build(model_api.tiny_config(), seed=5)
    tr = ppo5.FastPPOTrainer(m, ppo.PPOConfig(batch_size=100), seed=9)
    with Reads():
        tr.update(_rollout(b, SEED + 40))
    assert len(steps) == 6 and all(at in (0, 6) for at in reads)


def test_the_switches_are_on():
    assert ppo5.PLAN_AHEAD is True and ppo5.DEFER_STATS is True
