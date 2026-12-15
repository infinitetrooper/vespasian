"""The thin model (checks 2.0b, 2.1a-c, 2.2c, 2.2d, 2.2e, 2.9b) at unit level, on synthetic positions.
The formal checks run the same functions on real positions from the engine (verify phase-2).

Contract (vespasian/model/batch.py, net.py, sampling.py, fit.py):
  synthetic_batch(n, seed, preview_fraction=0.2) -> (EncodedBatch, targets)
      n distinct positions with valid shapes; targets = {"action": Long[n] (a legal option index),
      "value": Float[n] in {0, 0.5, 1}, "opp_label": Long[n] (a legal opponent option index)}
  EncodedBatch: torch tensors with batch dimension first; len(batch); batch.index(idx) -> EncodedBatch;
      batch.preview: Bool[B]; batch.tok_cat: Long[B, 13, C] (12 Pokémon tokens + 1 field token);
      batch.opt: Long[B, N, 2, K] (each joint option = two slot options, in slot order);
      batch.opt_mask: Bool[B, N]; batch.oopt_mask: Bool[B, P] (the opponent's options, for prediction)
  permute_batch(batch, seed) -> EncodedBatch with each side's Pokémon tokens and each Pokémon's moves
      shuffled and every reference to them remapped; option order unchanged.
  ThinNet(width, ...) ; model(batch, predict=True) -> out with out.logits Float[B, N] (-inf where the option
      is illegal or padding), out.value Float[B] in [0, 1], out.pred_logits Float[B, P] (None if predict=False);
      model.pair_parts(batch) -> (s1, s2, inter), each Float[B, N]: on turn positions the logits of legal
      options equal s1 + s2 + inter, s1 depending only on the slot-1 option and s2 only on the slot-2 option;
      model.shared_parameters(); model.drop_prediction_head() -> a copy without the prediction head;
      model.param_count() == number of parameters.
  sampling.full_probs(logits) -> probabilities (exact zeros where logits are -inf)
  sampling.choose(probs, mode, generator) -> Long[B] with mode 'train' | 'trimmed' | 'top'
  fit.fit_check(batch, targets, width, max_steps, seed) -> {"action_acc", "value_mse", "pred_acc", "steps"}
"""
from __future__ import annotations

import pytest
import torch

W = 64  # small width for the fast suite; the formal checks use attempt 1's width


@pytest.fixture(scope="module")
def data():
    from vespasian.model.batch import synthetic_batch

    return synthetic_batch(256, seed=1)


@pytest.fixture(scope="module")
def model():
    from vespasian.model.net import ThinNet

    torch.manual_seed(0)
    m = ThinNet(width=W)
    m.eval()
    return m


def test_synthetic_batch_shapes_and_targets(data):
    batch, t = data
    B = len(batch)
    assert B == 256
    assert batch.tok_cat.shape[:2] == (B, 13)
    assert batch.opt.dim() == 4 and batch.opt.shape[0] == B and batch.opt.shape[2] == 2
    assert batch.opt_mask.shape == batch.opt.shape[:2] and batch.opt_mask.dtype == torch.bool
    assert batch.preview.dtype == torch.bool and 0 < int(batch.preview.sum()) < B
    assert batch.opt_mask[torch.arange(B), t["action"]].all()
    assert batch.oopt_mask[torch.arange(B), t["opp_label"]].all()
    assert set(t["value"].tolist()) <= {0.0, 0.5, 1.0}
    sub = batch.index(torch.tensor([3, 5]))
    assert len(sub) == 2 and torch.equal(sub.tok_cat[1], batch.tok_cat[5])


def test_illegal_options_get_exactly_zero_and_legal_sum_to_one(data, model):
    """Check 2.2c (unit level)."""
    from vespasian.model.sampling import full_probs

    batch, _ = data
    with torch.no_grad():
        out = model(batch)
        p = full_probs(out.logits)
        q = full_probs(out.pred_logits)
    assert torch.all(p[~batch.opt_mask] == 0.0)
    assert torch.allclose(p.double().sum(-1), torch.ones(len(batch), dtype=torch.float64), atol=1e-6)
    assert torch.all(q[~batch.oopt_mask] == 0.0)
    assert torch.allclose(q.double().sum(-1), torch.ones(len(batch), dtype=torch.float64), atol=1e-6)
    assert torch.all((out.value >= 0) & (out.value <= 1))
    assert out.value.shape == (len(batch),)


def test_pair_score_is_two_option_scores_plus_interaction(data, model):
    """Check 2.2d (unit level) [A5, C6]."""
    batch, _ = data
    with torch.no_grad():
        out = model(batch)
        s1, s2, inter = model.pair_parts(batch)
    turn = ~batch.preview
    legal = batch.opt_mask & turn[:, None]
    assert torch.allclose(out.logits[legal], (s1 + s2 + inter)[legal], atol=1e-6)
    assert inter[legal].abs().max() > 0  # the interaction term is really there
    # s1 depends only on the slot-1 option, s2 only on the slot-2 option
    for b in torch.nonzero(turn).flatten()[:20].tolist():
        seen1, seen2 = {}, {}
        for n in torch.nonzero(batch.opt_mask[b]).flatten().tolist():
            k1, k2 = tuple(batch.opt[b, n, 0].tolist()), tuple(batch.opt[b, n, 1].tolist())
            if k1 in seen1:
                assert abs(float(s1[b, n]) - seen1[k1]) <= 1e-6
            seen1[k1] = float(s1[b, n])
            if k2 in seen2:
                assert abs(float(s2[b, n]) - seen2[k2]) <= 1e-6
            seen2[k2] = float(s2[b, n])


def test_shuffling_team_slots_and_moves_leaves_probabilities_unchanged(data, model):
    """Check 2.2e (tensor level) [C6]."""
    from vespasian.model.batch import permute_batch
    from vespasian.model.sampling import full_probs

    batch, _ = data
    pb = permute_batch(batch, seed=9)
    assert not torch.equal(pb.tok_cat, batch.tok_cat)  # the shuffle really moved things
    with torch.no_grad():
        p = full_probs(model(batch).logits)
        pp = full_probs(model(pb).logits)
    assert (p - pp).abs().max() <= 1e-5


def test_prediction_output_never_changes_the_action(data, model):
    """Check 2.9b (unit level) [C9]: same action with the prediction output present or removed."""
    from vespasian.model.sampling import choose, full_probs

    batch, _ = data
    bare = model.drop_prediction_head()
    with torch.no_grad():
        a = model(batch, predict=True)
        b = model(batch, predict=False)
        c = bare(batch)
    assert b.pred_logits is None and c.pred_logits is None
    assert torch.equal(a.logits, b.logits) and torch.equal(a.logits, c.logits)
    assert torch.equal(a.value, c.value)
    for mode in ("train", "trimmed", "top"):
        x = choose(full_probs(a.logits), mode, torch.Generator().manual_seed(4))
        y = choose(full_probs(c.logits), mode, torch.Generator().manual_seed(4))
        assert torch.equal(x, y), mode


def test_prediction_head_is_not_a_shared_layer(model):
    shared = {id(p) for p in model.shared_parameters()}
    assert shared
    bare = model.drop_prediction_head()
    n_bare = sum(p.numel() for p in bare.parameters())
    assert n_bare < model.param_count() == sum(p.numel() for p in model.parameters())
    pred_params = [p for name, p in model.named_parameters() if "pred" in name]
    assert pred_params and not ({id(p) for p in pred_params} & shared)


def test_attempt_one_model_has_one_to_two_million_parameters():
    """Check 2.0b (plan: 'a small transformer (about 1-2M parameters)')."""
    from vespasian.model.net import ThinNet
    from vespasian.selfplay.attempt import ATTEMPT_1

    n = ThinNet(width=ATTEMPT_1.width).param_count()
    assert 1_000_000 <= n <= 2_000_000, n


def test_the_model_can_fit_512_fixed_examples():
    """Checks 2.1a-c at unit level: 512 synthetic positions, small width."""
    from vespasian.model.batch import synthetic_batch
    from vespasian.model.fit import fit_check

    batch, t = synthetic_batch(512, seed=2)
    r = fit_check(batch, t, width=W, max_steps=2000, seed=0)
    assert r["action_acc"] >= 0.99, r
    assert r["value_mse"] <= 0.01, r
    assert r["pred_acc"] >= 0.99, r
    assert 0 < r["steps"] <= 2000
