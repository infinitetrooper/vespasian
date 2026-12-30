"""A model with skip_empty: its transformer sees neither the player's own Pokémon that were not brought nor the fact tokens without a
fact (net.live_tokens). The reference is the old path (MERGE_INPUTS off): all 20 tokens stay in place, nobody looks at an empty one,
and the averages leave them out. The path in use packs the live tokens of all positions into one list; its outputs, losses, and
gradients must be the reference's up to rounding, with the GPU's padded lists and without, and in every way inputs are made.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
import torch

from tests.phase5.test_fixed_shapes5 import _net_fwd, _run, _same
from tests.phase5.test_inputs5 import _all, _path
from tests.phase5.test_metal5 import KINDS, NEAR, _against_pytorch, mps
from tests.phase5.test_net5_speed import TOL, _training_batch
from tests.phase5.test_plan_ahead5 import _perms, _repeat, _train
from vespasian.league import model_api
from vespasian.model5 import inputs, metal, net
from vespasian.model5.batch import Batch5
from vespasian.train import ppo5

SEED = 57101
STATE = net._cols("mon_cat")["state"]
OUT = net._schema()["vocabs"]["state"].index("not_brought")
CONFIG = {**model_api.tiny_config(), "skip_empty": True}


def _with(batch, k: int):
    """batch with k of every position's own Pokémon not brought (the k last ones); 0: all brought."""
    b = Batch5({n: v.clone() for n, v in batch.items()})
    s = b["mon_cat"][:, :6, STATE]
    s[s == OUT] = net._schema()["vocabs"]["state"].index("bench")
    if k:
        s[:, 6 - k:] = OUT
    return b


def _full(batch):
    """Every position with all 20 tokens live: all brought, and a fact in each group."""
    b, c, k = _with(batch, 0), net._cols("fact_cat"), net.N_FACT_TOKENS
    b["fact_mask"][:, :k], b["fact_cat"][:, :k] = True, 0
    b["fact_cat"][:, :k, c["group"]] = torch.tensor([*range(1, k), net._schema()["vocabs"]["fact_group"].index("active")])
    b["fact_cat"][:, k - 1, c["attacker"]] = 7                       # (an opponent's attack: the last token)
    return b


def _no_facts(batch):
    b = _with(batch, 2)
    b["fact_mask"][:] = False
    return b


def _live(b):
    i = inputs.make_inputs(b, skip_empty=True)
    return i["tok_back"].view(len(b), -1) > 0, i


@pytest.fixture(scope="module")
def tbatch(multi):
    return _training_batch(multi[1])


@pytest.fixture(scope="module")
def model():
    return net.make_model5(SEED, {"skip_empty": True})


@pytest.fixture(scope="module")
def small():
    return model_api.build(CONFIG, seed=SEED)


# ------------------------------------------------------------------------------------------------ which tokens, and their lists
def test_which_tokens_are_left_out(tbatch):
    live, i = _live(tbatch)
    out = tbatch["mon_cat"][:, :6, STATE] == OUT
    assert out.any() and torch.equal(live[:, :6], ~out) and live[:, 6:13].all()               # opposing Pokémon and field stay
    facts = i["f_cnt"][..., 0] > 0
    assert (~facts).any() and torch.equal(live[:, 14:], facts[:, 1:]) and torch.equal(live[:, 13], facts[:, 0] | ~facts.any(1))
    fainted = tbatch["mon_cat"][:, :6, STATE] == net._schema()["vocabs"]["state"].index("fainted")
    assert live[:, :6][fainted].all()
    assert int(live.sum(1).min()) >= 12


def test_the_two_ends(tbatch):
    live, _ = _live(_no_facts(tbatch))
    assert torch.equal(live.sum(1), torch.full((len(tbatch),), 12)) and live[:, 13].all() and not live[:, 14:].any()
    live, _ = _live(_full(tbatch))
    assert live.all()


@pytest.mark.parametrize("extra", [0, 7, 400])
def test_the_lists(extra):
    live = torch.rand(9, 20, generator=torch.Generator().manual_seed(1)) < 0.6
    live[:, 7], live[2] = True, True
    n = int(live.sum())
    d = inputs._token_lists(live, n + extra)
    want = live.reshape(-1).nonzero().squeeze(1)
    assert torch.equal(d["tok_at"], torch.cat([want, want.new_zeros(extra)]))
    assert torch.equal(d["tok_seg"][:, 1], live.sum(1)) and torch.equal(d["tok_seg"][:, 0], live.sum(1).cumsum(0) - live.sum(1))
    back = torch.zeros(180, dtype=torch.long)
    back[want] = torch.arange(1, n + 1)
    assert torch.equal(d["tok_back"], back)


# ------------------------------------------------------------------------------------------------ the model
@pytest.mark.parametrize("fast", [False, True])
@pytest.mark.parametrize("path", ["cpu", "padded", "unpacked"])
def test_outputs_and_gradients_are_the_references(model, tbatch, monkeypatch, path, fast):
    _path(monkeypatch, path)
    cases = _all(tbatch) if path == "padded" else {"real": tbatch}
    for name, b in {**cases, "no facts": _no_facts(tbatch), "all 20": _full(tbatch)}.items():
        monkeypatch.setattr(net, "FAST_GPU", False)
        monkeypatch.setattr(net, "MERGE_INPUTS", False)
        want = _run(model, b, "cpu", _net_fwd, SEED)
        monkeypatch.setattr(net, "FAST_GPU", fast)
        monkeypatch.setattr(net, "MERGE_INPUTS", True)
        r = _same(want, _run(model, b, "cpu", _net_fwd, SEED))
        assert max(r.values()) <= TOL, (name, r)


def test_with_all_20_live_it_is_the_plain_model_and_else_it_is_not(small, tbatch):
    plain = model_api.build(model_api.tiny_config(), seed=SEED)
    assert all(torch.equal(a, b) for a, b in zip(plain.state_dict().values(), small.state_dict().values()))      # the same weights
    with torch.no_grad():
        a, b = plain(_full(tbatch)), small(_full(tbatch))
        can = torch.isfinite(a.logits)
        assert (a.logits[can] - b.logits[can]).abs().max() < 1e-4 and (a.value - b.value).abs().max() < 1e-5
        assert (plain(tbatch).value - small(tbatch).value).abs().max() > 1e-4


def test_a_pokemon_that_was_not_brought_is_not_seen(small, tbatch):
    """With no fact or option about it, nothing of it reaches an output; the plain model does see it."""
    a = _no_facts(tbatch)
    b = Batch5({k: v.clone() for k, v in a.items()})
    b["mon_num"][:, 4:6] += 0.7
    plain = model_api.build(model_api.tiny_config(), seed=SEED)
    with torch.no_grad():
        assert torch.equal(small(a).value, small(b).value)
        assert not torch.equal(plain(a).value, plain(b).value)


@pytest.mark.parametrize("path", ["cpu", "padded"])
def test_a_rollouts_inputs_are_each_minibatchs(small, tbatch, monkeypatch, path):
    _path(monkeypatch, path)
    n, size = len(tbatch), len(tbatch) // 2 - 3
    perm = _perms(n, SEED)[:1]
    ready = inputs.RolloutInputs(tbatch, perm, size, "cpu", skip_empty=True)
    ahead = inputs.InputsAhead(tbatch, perm[0], size, 1, torch.device("cpu"), skip_empty=True)
    for i, ic in enumerate(perm[0].split(size)):
        want = inputs.make_inputs(tbatch.index(ic), skip_empty=True)
        for got in (ready.minibatch(i, ic), ahead.minibatch(i, ic)):
            assert all(torch.equal(got[k], want[k]) for k in ("tok_at", "tok_seg", "tok_back"))


def test_it_learns_the_same_with_its_inputs_made_ahead(tbatch, monkeypatch):
    b = _repeat(tbatch, 96, 4)
    monkeypatch.setattr(model_api, "tiny_config", lambda: dict(CONFIG))

    def trained(once):
        monkeypatch.setattr(ppo5, "INPUTS_ONCE", once)
        tr, stats = _train(b, monkeypatch)
        assert tr.model.skip_empty and not any(s["skipped"] for s in stats)
        return torch.cat([p.detach().reshape(-1) for p in tr.model.parameters()])

    a, c = trained(True), trained(False)
    assert (a - c).abs().max() < 1e-5


def test_inputs_made_for_the_plain_model_are_refused(small, tbatch):
    with torch.no_grad(), pytest.raises(KeyError, match="tok_at"):
        small(inputs.make_inputs(tbatch))


# ------------------------------------------------------------------------------------------------ the setting
def test_the_setting_is_off_and_reaches_the_model():
    from vespasian import models
    from vespasian.ops import run

    assert net.make_model5(1, {"width": 32, "layers": 1}, any_size=True).skip_empty is False
    assert "skip_empty" not in model_api.standard_config() and model_api.arch_of(model_api.tiny_config()) == {"width": 32, "layers": 1}
    s = models.load(Path(models.__file__).resolve().parents[2] / "models" / "md-v2.json")
    assert "skip_empty" not in run.model_config_of(models.render(s, run_seed=1, k_updates=2, dev=True))
    s = json.loads(json.dumps(s))
    s["model"]["skip_empty"] = True
    got = run.model_config_of(models.render(s, run_seed=1, k_updates=2, dev=True))
    assert got == {**model_api.standard_config(), "skip_empty": True}
    m = model_api.build({**got, "width": 32, "layers": 1}, seed=1)
    assert m.skip_empty and model_api.config_of(m)["skip_empty"] and m.drop_prediction_head().skip_empty
    with pytest.raises(ValueError, match="only ever True"):
        model_api.build({**model_api.tiny_config(), "skip_empty": False}, seed=1)
    assert net.arch_param_count({"skip_empty": True}) == net.arch_param_count()


def test_the_rust_chooser_refuses_it_by_name(small):
    from vespasian.rschooser import chooser

    with pytest.raises(ValueError, match="skip_empty"):
        chooser.Chooser(small)


# ------------------------------------------------------------------------------------------------ the kernel, on a Mac
@mps
@KINDS
def test_mps_attention_over_the_live_tokens(monkeypatch, dtype):
    count = torch.tensor([20, 12, 15, 1, 13, 20, 17] * 9)
    seg = torch.stack([count.cumsum(0) - count, count], dim=1)
    n = int(count.sum())
    x = torch.randn(n + 30, 3 * 7 * metal.HEAD).to(dtype)
    assert _against_pytorch(monkeypatch, lambda x: metal.attention_some(x, 7, seg.to("mps"))[:n], x) < NEAR[dtype]


@mps
def test_mps_outputs_losses_and_gradients_are_the_references(model, tbatch, monkeypatch):
    for name, b in {"small": tbatch, "large": _repeat(tbatch, 300, 2), "no facts": _no_facts(tbatch), "all 20": _full(tbatch)}.items():
        got = []
        for ours in (False, True):
            monkeypatch.setattr(net, "FAST_GPU", ours)
            monkeypatch.setattr(net, "MERGE_INPUTS", ours)
            got.append(_run(model, b, "mps", _net_fwd, SEED))
        r = _same(*got)
        assert max(r.values()) <= 10 * TOL, (name, r)
