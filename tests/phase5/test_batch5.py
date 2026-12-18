"""Batch5 and the legal-index rule (check 5.1i, added) and batched inference (check 5.2a). Written before the code.

Contract (vespasian/model5/batch.py; names in vespasian/model5/layout.py):
    collate5(positions, *, ns=None, opp=None, pad=True) -> Batch5
        positions: decoded wire arrays (dicts of numpy arrays; `.n` = the legal count unless `ns` is given).
        opp: None, or one dict of opponent arrays (layout.OPP_TENSORS, unpadded rows) or None per position.
        Every Phase 4 tensor stacked; opt_mask[b, i] = i < n_b; n Long[B]; preview Bool[B].
        pad=True: the legal dimension N is the largest n rounded up to a multiple of ROW_BUCKETS["legal"]; the fact
        rows are trimmed to the largest used count rounded up to a multiple of ROW_BUCKETS["facts"] (never above 288);
        joint / preview_opt rows are cut or padded to N (padding masked out). pad=False: N = the largest n, facts 288.
    Batch5: dict of torch tensors (Batch5(mapping) wraps one) with .index(idx) -> Batch5 (rows idx, same padding),
        .to(device), len(b) = B. A training batch also holds the opponent arrays (layout.OPP_TENSORS, P padded to a
        multiple of ROW_BUCKETS["opp_legal"]; a position without a label has o_n = 0 and an all-False o_opt_mask).
    legal_rows(arrays) -> ("turn" | "preview", rows): which option rows legal index i means (layout.LEGAL_ROWS).
"""
from __future__ import annotations

import numpy as np
import pytest
import torch

from vespasian.model5.layout import LEGAL_ROWS, OPT_MASK, PHASE4_TENSORS, ROW_BUCKETS


def test_legal_index_i_is_option_row_i(multi):
    """5.1i: n equals the joint rows at a turn and the preview rows at team preview, on real Rust frames; the i-th
    legal choice is the i-th option row (options4 keeps the legal list's order)."""
    from vespasian.model5.batch import legal_rows

    rows, arrays = multi
    kinds = set()
    for r, a in zip(rows, arrays):
        kind, (opt, mask) = legal_rows(a)
        assert (kind, (opt, mask)) == (kind, LEGAL_ROWS[kind])
        kinds.add(kind)
        assert int(a[mask].sum()) == r["n"]
        assert bool(a[mask][: r["n"]].all())
        other = LEGAL_ROWS["preview" if kind == "turn" else "turn"][1]
        assert int(a[other].sum()) == 0
        assert kind == ("preview" if r["obs4"]["preview"] else "turn")
    assert kinds == {"turn", "preview"}


def test_collate_masks_and_buckets(real_arrays):
    from vespasian.model5.batch import Batch5, collate5

    arrays = real_arrays[:40]
    b = collate5(arrays)
    assert isinstance(b, Batch5) and len(b) == len(arrays)
    for name in PHASE4_TENSORS:
        assert name in b, name
    n = torch.tensor([a.n for a in arrays])
    assert torch.equal(b["n"], n)
    N = b[OPT_MASK].shape[1]
    assert N % ROW_BUCKETS["legal"] == 0 and N >= int(n.max())
    assert torch.equal(b[OPT_MASK], torch.arange(N)[None, :] < n[:, None])
    assert b["joint"].shape[1] == N and b["preview_opt"].shape[1] == N
    used = max(int(a["fact_mask"].sum()) for a in arrays)
    F = b["fact_cat"].shape[1]
    assert F % ROW_BUCKETS["facts"] == 0 or F == 288
    assert used <= F <= 288 and b["fact_num"].shape[1] == F and b["fact_mask"].shape[1] == F
    assert torch.equal(b["preview"], torch.tensor([bool(a["preview_mask"].any()) for a in arrays]))
    # nothing of a position is lost by trimming: every used fact row and option row is kept unchanged
    for i, a in enumerate(arrays):
        k = int(a["fact_mask"].sum())
        assert np.array_equal(b["fact_num"][i, :k].numpy(), a["fact_num"][:k])
        j = int(a["joint_mask"].sum())
        assert np.array_equal(b["joint"][i, :j].numpy(), a["joint"][:j])


def test_unpadded_collate_keeps_the_schema_shapes(real_arrays):
    from vespasian.model5.batch import collate5

    arrays = real_arrays[:8]
    b = collate5(arrays, pad=False)
    assert b["fact_cat"].shape[1:] == (288, 9)
    assert b[OPT_MASK].shape[1] == max(a.n for a in arrays)


def test_index_and_to(real_arrays):
    from vespasian.model5.batch import collate5

    b = collate5(real_arrays[:16])
    idx = torch.tensor([3, 0, 7])
    sub = b.index(idx)
    assert len(sub) == 3
    for k in b:
        assert torch.equal(sub[k], b[k][idx]), k
    assert sub.to("cpu")[OPT_MASK].device.type == "cpu"


def test_collate_refuses_a_count_its_rows_do_not_hold(real_arrays):
    from vespasian.model5.batch import collate5

    a = real_arrays[1]
    with pytest.raises(ValueError):
        collate5([a], ns=[int(a["joint_mask"].sum() + a["preview_mask"].sum()) + 1])


# ------------------------------------------------------------------------------------------------ 5.2a
def _out(model, batch):
    with torch.no_grad():
        o = model(batch, predict=False)
    return o.logits.float(), o.value.float()


def test_same_output_alone_or_in_a_batch_of_512(multi):
    """5.2a (fp32): a position's logits and value alone equal the same position's inside a batch of 512 (whose other
    rows and padding differ) to 1e-4."""
    from vespasian.model5.batch import collate5
    from vespasian.model5.net import make_model5

    _, arrays = multi
    model = make_model5(seed=5201).eval()
    pick = arrays[:24]
    big = [arrays[(7 * i) % len(arrays)] for i in range(512)]
    for j, a in enumerate(pick):
        alone_l, alone_v = _out(model, collate5([a]))
        slot = (37 * j) % 512
        mix = list(big)
        mix[slot] = a
        l, v = _out(model, collate5(mix))
        n = a.n
        assert torch.allclose(l[slot, :n], alone_l[0, :n], atol=1e-4, rtol=0)
        assert abs(float(v[slot]) - float(alone_v[0])) <= 1e-4


@pytest.mark.skipif(not torch.backends.mps.is_available(), reason="no Mac GPU")
def test_same_output_alone_or_in_a_batch_of_512_at_half_precision(multi):
    """5.2a (fp16 autocast on the Mac's GPU): within 1e-2."""
    from vespasian.model5.batch import collate5
    from vespasian.model5.net import make_model5

    _, arrays = multi
    model = make_model5(seed=5202).to("mps").eval()
    big = [arrays[(5 * i) % len(arrays)] for i in range(512)]
    for j, a in enumerate(arrays[:8]):
        with torch.autocast("mps", dtype=torch.float16):
            al, av = _out(model, collate5([a]).to("mps"))
            mix = list(big)
            mix[j * 50] = a
            ml, mv = _out(model, collate5(mix).to("mps"))
        n = a.n
        assert torch.allclose(ml[j * 50, :n].cpu(), al[0, :n].cpu(), atol=1e-2, rtol=0)
        assert abs(float(mv[j * 50]) - float(av[0])) <= 1e-2
