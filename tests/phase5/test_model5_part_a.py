"""Part A's own unit tests, beside the plan's (test_model5.py, test_batch5.py): the move-matching rule under hidden
names (5.1d), the attempt menu's size rule (5.1a), the opponent arrays in a batch and the prediction head's
independence from padding and from other rows (5.1h, 5.2a), and the state dict without the description table."""
from __future__ import annotations

import base64

import numpy as np
import pytest
import torch

SEED_MATCH = 51003      # positions for the move-matching test (open sheets, names shown and hidden)
SEED_MODEL_A = 5103


@pytest.fixture(scope="module")
def shown_and_hidden():
    from tests.phase4 import scripted
    from vespasian.rsenc import client, wire

    lines = scripted.node_lines("sample", "--games", 2, "--seed", SEED_MATCH, "--rules", "open")
    out = {}
    for hide in (False, True):
        arr = []
        for r in client.filter_rows(lines, hide=hide):
            a = wire.decode(base64.b64decode(r["rs"]))
            a.n = len(r["opts"])
            arr.append(a)
        out[hide] = arr
    return out


def test_every_move_option_finds_its_move_in_the_actors_list(shown_and_hidden):
    """5.1d: an option's move properties come from the actor's own move list, matched by id and description row;
    exactly one match for every move option, with names shown and with names hidden (every id reads 2)."""
    from vespasian.model5.batch import collate5
    from vespasian.model5.net import _cols, match_moves

    c, cv = _cols("sopt_cat"), _cols("move_cat")
    for hide, arr in shown_and_hidden.items():
        b = collate5(arr)
        cat = b["sopt_cat"].reshape(len(b), 52, -1)
        m = match_moves(cat[..., c["actor"]], cat[..., c["move"]], cat[..., c["move_vec"]],
                        b["move_cat"][..., cv["move"]], b["move_cat"][..., cv["move_vec"]], b["move_mask"])
        used = b["sopt_mask"].reshape(len(b), 52) & (cat[..., c["kind"]] == 1) & (cat[..., c["move"]] > 0)
        assert int(used.sum()) > 100
        assert bool((m.sum(-1)[used] == 1).all()), hide
        assert not bool(m[~used].any())
        if hide:
            assert bool((b["move_cat"][..., cv["move"]][b["move_mask"]] == 2).all())


def test_hidden_name_positions_give_the_same_shapes_and_finite_outputs(shown_and_hidden):
    from vespasian.model5.batch import collate5
    from vespasian.model5.net import make_model5

    model = make_model5(seed=SEED_MODEL_A).eval()
    a, b = collate5(shown_and_hidden[False]), collate5(shown_and_hidden[True])
    assert {k: v.shape for k, v in a.items()} == {k: v.shape for k, v in b.items()}
    with torch.no_grad():
        oa, ob = model(a, predict=False), model(b, predict=False)
    assert bool(torch.isfinite(ob.value).all()) and bool(torch.isfinite(ob.logits[b["opt_mask"]]).all())
    assert not torch.equal(oa.logits, ob.logits)  # the names are an input


def test_the_attempt_menu_keeps_the_size_between_4_5_and_5_5_million():
    """5.1a: the default model is about 5.0M; width and depth are the only menu keys; a size outside 4.5-5.5M is
    refused by make_model5 (any_size=True is for tools only)."""
    from vespasian.model5.net import DEFAULT_ARCH, ArchError, arch_param_count, check_arch, make_model5

    n = check_arch()
    assert n == arch_param_count(DEFAULT_ARCH) and 4_900_000 <= n <= 5_100_000
    assert DEFAULT_ARCH["layers"] == 4
    with pytest.raises(ArchError, match="4.5"):
        check_arch({"width": 64})
    with pytest.raises(ArchError, match="4.5"):
        make_model5(seed=1, arch={"width": 64})
    with pytest.raises(ArchError, match="menu"):
        make_model5(seed=1, arch={"heads": 4})
    small = make_model5(seed=1, arch={"width": 64, "layers": 1}, any_size=True)
    assert small.param_count() < 4_500_000


def test_the_description_table_is_not_in_the_state_dict():
    """The table is a fixed project input (checksums checked on load), not a weight: snapshots and weight pushes do
    not carry its 3.8 MB, and a state dict loads into a fresh model with the same outputs."""
    from vespasian.model5.net import make_model5

    a, b = make_model5(seed=11), make_model5(seed=12)
    sd = a.state_dict()
    assert not any("desc_table" in k for k in sd)
    b.load_state_dict(sd)
    assert all(torch.equal(sd[k], b.state_dict()[k]) for k in sd)


def _opp_of(a) -> dict:
    """Opponent arrays made from a position's own options (actors moved to tokens 7-12), unpadded rows."""
    cat = a["sopt_cat"].copy()
    for col in (1, 4, 6):
        v = cat[..., col]
        cat[..., col] = np.where(v > 0, (v - 1 + 6) % 12 + 1, v)
    cat[..., 7:9] = 0
    n = int(a.n)
    pv = np.where(a["preview_opt"] > 0, a["preview_opt"] + 6, 0)
    return {"o_sopt_cat": cat, "o_sopt_num": a["sopt_num"].copy(), "o_sopt_mask": a["sopt_mask"].copy(),
            "o_joint": a["joint"][: int(a["joint_mask"].sum())].copy(),
            "o_preview_opt": pv[: int(a["preview_mask"].sum())], "o_n": n}


def test_collate_with_opponent_arrays(multi):
    from vespasian.model5.batch import collate5
    from vespasian.model5.layout import OPP_TENSORS, ROW_BUCKETS

    _, arrays = multi
    arr = arrays[:10]
    opp = [_opp_of(a) if i % 3 else None for i, a in enumerate(arr)]
    b = collate5(arr, opp=opp)
    assert b.has_opp and all(k in b for k in OPP_TENSORS)
    P = b["o_opt_mask"].shape[1]
    assert P % ROW_BUCKETS["opp_legal"] == 0
    for i, o in enumerate(opp):
        k = 0 if o is None else o["o_n"]
        assert int(b["o_n"][i]) == k and int(b["o_opt_mask"][i].sum()) == k
    assert collate5(arr, opp=opp, pad=False)["o_opt_mask"].shape[1] == max(o["o_n"] for o in opp if o)
    sub = b.index(torch.tensor([2, 0]))
    assert len(sub) == 2 and torch.equal(sub["o_n"], b["o_n"][[2, 0]])
    bad = dict(opp[1])
    bad["o_n"] = 999
    with pytest.raises(ValueError):
        collate5(arr[:2], opp=[None, bad])


def test_prediction_alone_equals_in_a_batch_and_needs_no_padding(multi):
    """5.2a for the prediction head [C9]: a position's prediction scores alone equal its scores inside a larger batch
    with other padding (1e-4, fp32); a position without a label gets no legal prediction option."""
    from vespasian.model5.batch import collate5
    from vespasian.model5.net import make_model5

    _, arrays = multi
    model = make_model5(seed=SEED_MODEL_A).eval()
    arr = arrays[:40]
    opp = [_opp_of(a) for a in arr]
    opp[5] = None
    with torch.no_grad():
        big = model(collate5(arr, opp=opp))
        for j in (0, 3, 7, 12):
            alone = model(collate5([arr[j]], opp=[opp[j]], pad=False))
            k = opp[j]["o_n"]
            assert torch.allclose(big.pred_logits[j, :k], alone.pred_logits[0, :k], atol=1e-4, rtol=0)
            assert torch.allclose(big.logits[j, : arr[j].n], alone.logits[0, : arr[j].n], atol=1e-4, rtol=0)
    assert bool(torch.isinf(big.pred_logits[5]).all())
