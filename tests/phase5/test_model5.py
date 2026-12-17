"""Check 5.1: the model as specified [B6, A5, C5, C6, C8, C9]. Written before the code.

Contract (vespasian/model5/net.py):
    make_model5(seed, arch=None) -> FullNet      fresh random weights from the seed, on the CPU, the same in every
                                                 process; arch None = DEFAULT_ARCH (the attempt menu may change width
                                                 and depth only, within 4.5-5.5M parameters)
    FullNet.forward(batch: Batch5, predict=True) -> out with
        out.policy / out.logits   Float[B, N]: legal option i's score at index i, -inf where i >= n (one tensor, two
                                  names; "policy" is the decided output name)
        out.value                 Float[B] in [0, 1]: one win chance for the position [C8]
        out.pred_logits           Float[B, P] over the opponent's options (batch o_* arrays) or None (predict=False, no
                                  opponent arrays, or the head dropped) [C9]
    .pair_parts(batch) -> (s1, s2, inter), each Float[B, N]: logits of legal options = s1 + s2 + inter. At a turn s1
        depends only on joint row i's slot-a option and s2 only on its slot-b option; at preview s1 is the two leads'
        score, s2 the two back Pokémon's.
    .token_layout() -> {"mons": 12, "field": 1, "facts": F}, 1 <= F <= 8: the transformer's input sequence [C6]
    .blocks           the transformer blocks (nn.ModuleList); blocks[0] receives [B, 13 + F, D]
    .desc_table       buffer (not a parameter): data/desc-vectors.npy with a zero row 0 ("none"), shape [R + 1, 1024]
    .desc_squeeze     the small learned layer that squeezes a description vector (nn.Linear, in_features 1024) [C5]
    .shared_parameters() / .drop_prediction_head() / .param_count()   as Phase 2's ThinNet
"""
from __future__ import annotations

import numpy as np
import pytest
import torch

from tests.phase5.conftest import decoded

SEED_MODEL = 5101


@pytest.fixture(scope="module")
def model():
    from vespasian.model5.net import make_model5

    return make_model5(seed=SEED_MODEL).eval()


@pytest.fixture(scope="module")
def batch(multi):
    from vespasian.model5.batch import collate5

    return collate5(multi[1][:48])


def test_parameter_count_is_about_5m(model):
    """5.1a [B6]: 4.5-5.5M parameters (the description-vector table is a buffer and is not counted)."""
    n = model.param_count()
    assert n == sum(p.numel() for p in model.parameters())
    assert 4_500_000 <= n <= 5_500_000, n


def test_same_seed_same_weights_in_every_process():
    from vespasian.model5.net import make_model5
    from vespasian.selfplay.learner import weights_sha256

    a, b = make_model5(seed=7), make_model5(seed=7)
    assert weights_sha256(a) == weights_sha256(b) != weights_sha256(make_model5(seed=8))


def test_outputs_policy_value_and_prediction(model, batch):
    """5.1b: policy and value under those names, plus the opponent-action prediction; one win chance in [0, 1] per
    position, no per-option win chance [C8]."""
    with torch.no_grad():
        out = model(batch, predict=False)
    B, N = batch["opt_mask"].shape
    assert out.policy is out.logits and tuple(out.logits.shape) == (B, N)
    assert tuple(out.value.shape) == (B,)
    assert bool(((out.value >= 0) & (out.value <= 1)).all())
    assert out.pred_logits is None  # predict=False, and no opponent arrays in an acting batch
    with torch.no_grad():
        assert model(batch).pred_logits is None  # predict=True but an acting batch has no opponent arrays


def test_compact_input_12_mons_field_and_a_few_fact_tokens(model, batch):
    """5.1c [C6]: the transformer reads 12 Pokémon tokens + the field token + a few (1-8) fact tokens."""
    lay = model.token_layout()
    assert lay["mons"] == 12 and lay["field"] == 1 and 1 <= lay["facts"] <= 8
    seen = []
    h = model.blocks[0].register_forward_pre_hook(lambda m, args: seen.append(tuple(args[0].shape)))
    try:
        with torch.no_grad():
            model(batch, predict=False)
    finally:
        h.remove()
    assert seen and seen[0][1] == 13 + lay["facts"]


def test_illegal_options_get_probability_exactly_zero(model, batch):
    """5.1f: masking is exact; legal probabilities sum to 1 (1e-6)."""
    from vespasian.model.sampling import full_probs

    with torch.no_grad():
        logits = model(batch, predict=False).logits
    mask = batch["opt_mask"]
    assert bool(torch.isinf(logits[~mask]).all()) and bool(torch.isfinite(logits[mask]).all())
    p = full_probs(logits)
    assert bool((p[~mask] == 0).all())
    assert torch.allclose(p.sum(-1), torch.ones(p.shape[0], dtype=p.dtype), atol=1e-6)


def test_a_pair_is_two_option_scores_plus_an_interaction(model, batch):
    """5.1d [A5, C6]: logits of legal options = s1 + s2 + inter; s1 depends only on the slot-a option, s2 only on the
    slot-b option; the interaction term starts small."""
    with torch.no_grad():
        s1, s2, inter = model.pair_parts(batch)
        logits = model(batch, predict=False).logits
    mask = batch["opt_mask"]
    assert torch.allclose((s1 + s2 + inter)[mask], logits[mask], atol=1e-5, rtol=0)
    turn = ~batch["preview"]
    for b in torch.nonzero(turn).flatten().tolist():
        n = int(batch["n"][b])
        ja = batch["joint"][b, :n, 0]
        jb = batch["joint"][b, :n, 1]
        for k in ja.unique().tolist():
            rows = (ja == k)
            assert float(s1[b, :n][rows].max() - s1[b, :n][rows].min()) == 0.0
        for k in jb.unique().tolist():
            rows = (jb == k)
            assert float(s2[b, :n][rows].max() - s2[b, :n][rows].min()) == 0.0
    assert float(inter[mask].abs().mean()) < 0.05


def test_preview_scores_the_90_options_from_the_6_own_pokemon(model, batch):
    """5.1d: at team preview the 90 bring-4 / lead-2 options are scored from the 6 own tokens: options with the same
    two leads share s1, options with the same two back Pokémon share s2."""
    with torch.no_grad():
        s1, s2, _ = model.pair_parts(batch)
    prev = torch.nonzero(batch["preview"]).flatten().tolist()
    assert prev, "the sample has team-preview positions"
    for b in prev:
        n = int(batch["n"][b])
        assert n == 90
        opt = batch["preview_opt"][b, :n]
        assert bool(((opt >= 1) & (opt <= 6)).all())
        leads = [tuple(sorted(r)) for r in opt[:, :2].tolist()]
        backs = [tuple(sorted(r)) for r in opt[:, 2:].tolist()]
        for key, col, s in ((leads, 0, s1), (backs, 1, s2)):
            groups: dict = {}
            for i, k in enumerate(key):
                groups.setdefault(k, []).append(float(s[b, i]))
            assert all(max(v) == min(v) for v in groups.values())


def _slot_a_rows(batch, b, k):
    n = int(batch["n"][b])
    return torch.nonzero(batch["joint"][b, :n, 0] == k).flatten()


def _turn_with_linked_fact(batch):
    from vespasian.encoder import schema as S

    cols = {f["name"]: f["column"] for f in S.load()["fields"] if f["tensor"] == "sopt_cat"}
    for b in torch.nonzero(~batch["preview"]).flatten().tolist():
        na = int(batch["sopt_mask"][b, 0].sum())
        for k in range(na):
            if int(batch["sopt_cat"][b, 0, k, cols["fact_link1"]]) > 0 and na > 1:
                return b, k, cols
    raise AssertionError("no turn option with a fact link in the sample")


def test_each_option_is_scored_from_what_it_is(model, batch):
    """5.1d / 5.1e [C5, C6]: an option's own inputs (its facts, its move's description vector, its target) change its
    score and leave the position's value untouched; other slot-a options' scores do not move."""
    b, k, cols = _turn_with_linked_fact(batch)
    with torch.no_grad():
        base_s1, _, _ = model.pair_parts(batch)
        base_v = model(batch, predict=False).value
    na = int(batch["sopt_mask"][b, 0].sum())
    others = [j for j in range(na) if j != k]
    for col, new in (("fact_link1", 0), ("move_vec", None), ("target", None)):
        alt = {key: v.clone() for key, v in batch.items()}
        alt = type(batch)(alt)
        cur = int(alt["sopt_cat"][b, 0, k, cols[col]])
        if new is None:
            new = cur + 1 if col == "move_vec" else (7 if cur != 7 else 8)
        alt["sopt_cat"][b, 0, k, cols[col]] = new
        with torch.no_grad():
            s1, _, _ = model.pair_parts(alt)
            v = model(alt, predict=False).value
        rows = _slot_a_rows(batch, b, k)
        assert float((s1[b, rows] - base_s1[b, rows]).abs().max()) > 0, col
        for j in others:
            r = _slot_a_rows(batch, b, j)
            assert torch.equal(s1[b, r], base_s1[b, r]), col
        assert torch.equal(v, base_v), col


def test_description_vectors_are_squeezed_inside_the_model(model):
    """5.1e [C5]: the saved table is a buffer read from data/desc-vectors.npy (row 0 = none), squeezed by a learned
    layer; nothing is re-embedded."""
    from vespasian.dictionary import vectors

    table, _ = vectors.load()
    names = {n for n, _ in model.named_buffers()}
    assert "desc_table" in names and "desc_table" not in {n for n, _ in model.named_parameters()}
    t = model.desc_table
    assert tuple(t.shape) == (table.shape[0] + 1, 1024)
    assert float(t[0].abs().sum()) == 0.0
    assert np.array_equal(t[1:].numpy(), table)
    sq = model.desc_squeeze
    assert isinstance(sq, torch.nn.Linear) and sq.in_features == 1024 and sq.weight.requires_grad


def test_shuffling_slot_and_move_order_leaves_every_probability_unchanged(model, multi):
    """5.1g [C6]: team-slot and move order shuffled (vespasian.encoder.shuffle_position, the per-game shuffle's
    effect), every action's probability unchanged to 1e-4."""
    from vespasian.encoder import Encoder4, shuffle_position
    from vespasian.model.sampling import full_probs
    from vespasian.model5.batch import collate5

    enc = Encoder4()
    rows, _ = multi
    rows = rows[:40]
    a, b = [], []
    for i, r in enumerate(rows):
        p = enc.encode(r["obs4"], r["opts"])
        p.n = r["n"]
        o, opts = shuffle_position(r["obs4"], r["opts"], 9000 + i)
        q = enc.encode(o, opts)
        q.n = len(opts)
        a.append(p)
        b.append(q)
    with torch.no_grad():
        pa = full_probs(model(collate5(a), predict=False).logits)
        pb = full_probs(model(collate5(b), predict=False).logits)
    assert float((pa - pb).abs().max()) <= 1e-4
    moved = sum(not np.array_equal(x["mon_cat"], y["mon_cat"]) for x, y in zip(a, b))
    assert moved > len(a) // 2  # the shuffle really moved the inputs


def _with_opponent(batch):
    """A training batch: the opponent arrays made from each position's own options, actors moved to tokens 7-12."""
    from vespasian.model5.batch import Batch5

    out = Batch5({k: v.clone() for k, v in batch.items()})
    out["o_sopt_cat"] = batch["sopt_cat"].clone()
    for c in (1, 4, 6):
        col = out["o_sopt_cat"][..., c]
        out["o_sopt_cat"][..., c] = torch.where(col > 0, (col - 1 + 6) % 12 + 1, col)
    out["o_sopt_num"] = batch["sopt_num"].clone()
    out["o_sopt_mask"] = batch["sopt_mask"].clone()
    out["o_joint"] = batch["joint"].clone()
    out["o_preview_opt"] = torch.where(batch["preview_opt"] > 0, batch["preview_opt"] + 6, batch["preview_opt"])
    out["o_n"] = batch["n"].clone()
    out["o_opt_mask"] = batch["opt_mask"].clone()
    return out


def test_forward_and_backward(model, batch):
    """5.1h: one training step's losses are finite and every parameter gets a finite gradient; the prediction head
    scores the opponent's options [C9]; dropping it leaves the policy and value exactly as they were."""
    import copy

    m = copy.deepcopy(model).train()
    tb = _with_opponent(batch)
    out = m(tb)
    assert out.pred_logits is not None and out.pred_logits.shape == tb["o_opt_mask"].shape
    assert bool(torch.isinf(out.pred_logits[~tb["o_opt_mask"]]).all())
    tgt = torch.zeros(len(tb), dtype=torch.long)
    loss = (torch.nn.functional.cross_entropy(out.logits, tgt) + (out.value - 0.5).pow(2).mean()
            + 0.1 * torch.nn.functional.cross_entropy(out.pred_logits, tgt))
    assert torch.isfinite(loss)
    loss.backward()
    for name, p in m.named_parameters():
        assert p.grad is not None and bool(torch.isfinite(p.grad).all()), name
    shared = {id(p) for p in m.shared_parameters()}
    assert shared and not any(id(p) in shared for n, p in m.named_parameters() if "pred" in n)
    bare = model.drop_prediction_head()
    with torch.no_grad():
        o1, o2 = model(tb), bare(tb)
    assert o2.pred_logits is None and torch.equal(o1.logits, o2.logits) and torch.equal(o1.value, o2.value)


def test_closed_sheet_positions_have_the_same_shapes(model, real_closed_rows):
    """5.4's shape half at unit level: closed-sheet positions collate and run with unchanged shapes."""
    from vespasian.model5.batch import collate5

    arrays = [a for a in decoded(real_closed_rows) if a.n > 1][:32]
    with torch.no_grad():
        out = model(collate5(arrays, pad=False), predict=False)
    assert torch.isfinite(out.value).all() and out.logits.shape[0] == len(arrays)
