"""Four trial switches for less learning work per game: the blocks' feed-forward split by token kind ("ff": "split") or left out for
the fact tokens ("mons"), and PPOConfig.below_share and .policy_share. Off is today's training (test_keep5, test_ppo5, test_net5_speed)."""
from __future__ import annotations

import pytest
import torch

from tests.phase5.test_keep5 import RSEED, _repeat, _rollout, _trainer, tbatch  # noqa: F401
from vespasian.league import model_api
from vespasian.model5 import inputs, net
from vespasian.train import ppo, ppo5


def _model(ff="all", layers=2):
    return model_api.build({"kind": "full5", "width": 32, "layers": layers, "ff": ff}, seed=5)


def test_a_block_split_by_token_kind_has_as_many_numbers():
    count = lambda ff: sum(p.numel() for p in net.Block(224, 7, ff).parameters())          # noqa: E731
    assert count("mons") == count("all") and count("split") == count("both") == count("all") + 224
    assert 4_500_000 < sum(p.numel() for p in model_api.build({**model_api.standard_config(), "ff": "split"}, 1).parameters()) < 5_500_000


@pytest.mark.parametrize("ff, mine", [("all", None), ("split", 12), ("mons", 13), ("both", 6)])
def test_which_tokens_a_feed_forward_works_on(ff, mine):
    b, x = net.Block(32, 1, ff), torch.randn(3, 20, 32)
    with torch.no_grad():
        for lin in ([b.ff2] if ff in ("all", "mons") else [b.ff2[0]]):
            whole = b(x)
            lin.weight.zero_(), lin.bias.zero_()
            moved = (b(x) - whole).abs().amax((0, 2)) > 0
    assert moved.tolist() == [mine is None or t < mine for t in range(20)]


def test_the_fact_tokens_have_none_and_the_rest_the_other_half():
    b, x = net.Block(32, 1, "both"), torch.randn(3, 20, 32)
    with torch.no_grad():
        whole = b(x)
        b.ff2[1].weight.zero_(), b.ff2[1].bias.zero_()
        assert ((b(x) - whole).abs().amax((0, 2)) > 0).tolist() == [6 <= t < 13 for t in range(20)]


@pytest.mark.parametrize("ff", ["split", "mons", "both"])
def test_config_paths_and_the_rust_chooser(tbatch, ff, monkeypatch):  # noqa: F811
    m = _model(ff)
    assert model_api.config_of(m)["ff"] == ff
    with torch.no_grad():
        new = m(tbatch)
        monkeypatch.setattr(net, "MERGE_INPUTS", False)
        for a, b in zip(new, m(tbatch)):
            assert torch.allclose(a, b, atol=1e-5)
    from vespasian.rschooser.chooser import Chooser
    with pytest.raises(ValueError, match="one feed-forward"):
        Chooser(m)


def test_the_learner_builds_the_same_shape():
    from vespasian.selfplay.learner import make_model
    for ff in net.FF:
        m = _model(ff)
        make_model(0, 1, kind="full5", arch=model_api.arch_of(model_api.config_of(m)), any_size=True).load_state_dict(m.state_dict())


def _grads(m, i, below):
    m.zero_grad(set_to_none=True)
    m.below = below
    out = m(i)
    m.below = None
    (out.value.sum() + out.pred_logits.masked_fill(out.pred_logits.isinf(), 0).pow(2).sum()).backward()
    return {k: p.grad.clone() for k, p in m.named_parameters() if p.grad is not None}


def test_below_weighs_rows_only_under_the_upper_blocks(tbatch):  # noqa: F811
    m = _model()
    i, n = inputs.make_inputs(tbatch), len(tbatch)
    w = (torch.rand(n, generator=torch.Generator().manual_seed(1)) < 0.5).float() * 2
    plain, ones, some, rest, none = (_grads(m, i, x) for x in (None, torch.ones(n), w, 1 - w, torch.zeros(n)))
    low, up = "blocks.0.", ("blocks.1.", "norm", "value_head", "pred_turn")
    for k in plain:
        assert torch.equal(plain[k], ones[k])
        if k.startswith(up):
            assert torch.equal(plain[k], some[k])
        assert torch.allclose(some[k] + rest[k], plain[k] + none[k], atol=2e-4 * (1 + float(plain[k].abs().max())))
    assert all(not none[k].any() for k in none if k.startswith(low)) and any((some[k] != plain[k]).any() for k in plain if k.startswith(low))


def test_the_rows_drawn_for_each_part(tbatch, monkeypatch):  # noqa: F811
    ro = _rollout(_repeat(tbatch, 480, 4), RSEED)
    p = _trainer(monkeypatch, 480, policy_share=0.5, below_share=0.5).prepare(ro)
    assert len(p.batch) == 480 and p.weight is None and list(p.parts) == ["policy", "below"]
    pol, low = p.parts["policy"], p.parts["below"]
    assert int((pol > 0).sum()) == int((low > 0).sum()) == 240 and set(low.tolist()) == {0.0, 2.0}
    assert float(pol[pol > 0].min()) >= 1.0 - 1e-6 and pol.max() <= 1 / ppo.KEEP_FLOOR + 1e-3
    score = p.t[2].abs() * (1 - p.t[1].exp())
    assert score[pol > 0].mean() > score.mean()


def test_the_policys_mean_is_the_whole_batchs_and_the_rest_stays(tbatch):  # noqa: F811
    m, ro = _model(), _rollout(tbatch, RSEED)
    n = len(tbatch)
    y = (ro.actions, ro.old_logp, ro.advantages, ro.returns, ro.opp_label)
    score, gen, got = ro.advantages.abs() * (1 - ro.old_logp.exp()), torch.Generator().manual_seed(1), []
    with torch.no_grad():
        out = m(tbatch)
        plain = torch.stack([x.float() for x in ppo5.lean_losses(out, *y)])
        for _ in range(3000):
            at, w = ppo.pick_rows(score, n // 2, gen)
            got.append(torch.stack([x.float() for x in ppo5.lean_losses(out, *y, policy=torch.zeros(n).index_copy(0, at, w * n / (n // 2)))]))
    got = torch.stack(got)
    assert torch.equal(got[:, 2:6], plain[2:6].expand(3000, 4))                    # win estimate, guess, right guesses, labels: untouched
    err = (got.mean(0) - plain).abs()
    assert (err <= 4 * got.std(0) / 3000 ** 0.5 + 1e-5).all()


@pytest.mark.parametrize("ff, keep", [("both", 0.7), ("split", 1.0)])
@pytest.mark.parametrize("once", [True, False])
def test_an_update_with_everything_on(tbatch, monkeypatch, once, ff, keep):  # noqa: F811
    monkeypatch.setattr(ppo5, "MINIBATCH", 48)
    monkeypatch.setattr(ppo5, "INPUTS_ONCE", once)
    m, ro = _model(ff), _rollout(_repeat(tbatch, 480, 4), RSEED)
    tr = ppo5.FastPPOTrainer(m, ppo.PPOConfig(lr=1e-3, batch_size=480, passes=1, keep=keep, policy_share=0.5, below_share=0.5), seed=9)
    if not once:
        with pytest.raises(ValueError, match="INPUTS_ONCE"):
            tr.update(ro)
        return
    was = [p.detach().clone() for p in m.parameters()]
    st = tr.update(ro)
    assert (st["samples"], st["skipped"], st["optimizer_steps"]) == (keep * 480, False, 7 if keep < 1 else 10) and m.below is None
    assert sum(bool((a != b).any()) for a, b in zip(was, m.parameters())) > 0.9 * len(was)


@pytest.mark.parametrize("name", ["policy_share", "below_share"])
def test_shares_out_of_range_are_refused(name):
    for bad in (0, 0.1, 1.5, True, "x"):
        with pytest.raises(ValueError, match=name):
            ppo.PPOConfig(**{name: bad})
