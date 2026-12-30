"""A batch straight from the wire blocks, in one pass: the learner's (learner.FAST_COLLATE) and the move chooser's
(frames.FROM_BLOCKS).

    batch_from_blocks(blocks, ns, opp) -> Batch5 or None
        collate5([wire.decode(b) for b in blocks], ns=ns, opp=opp), tensor for tensor (opp None: an acting
        batch). None when any block or legal count is not one those two accept: the caller then goes their way, which refuses
        it with its own words. A wrong opponent entry is refused here, by the same function as there.

    batch_from_blocks(..., least=(legal, facts, opponent rows))     padded as if a position with so many were in it: some rows
        of a larger batch, at that batch's shapes (selfplay.learner.RawBatch)

wire.decode makes 24 small arrays per position and collate5 stacks them. Here every tensor of the batch is made once, at its
padded size, and all blocks' bytes for it are copied in with one numpy call: a block is a header, then tensors in a fixed
order, either of a fixed size or with as many rows as the header counts, so the counts alone say where each block's part of
a tensor lies, and a mask from the counts says where its rows belong.
"""
from __future__ import annotations

import numpy as np
import torch

from vespasian.model5.batch import N_FACTS, PREVIEW, Batch5, _collate_opp, _round_up
from vespasian.model5.layout import N_LEGAL, OPT_MASK, PHASE4_TENSORS, ROW_BUCKETS
from vespasian.rsenc import wire


def _headers(views, n: np.ndarray) -> dict | None:
    """The blocks' counts, or None unless every header is one wire.decode reads, every block as long as its counts say, and
    every legal count its used option rows (collate5's rule)."""
    p, lim = wire._plan(), wire._plan()["limits"]
    if any(len(v) < wire.HEADER_LEN for v in views):
        return None
    h = np.frombuffer(b"".join(v[:wire.HEADER_LEN] for v in views), np.uint8).reshape(len(views), wire.HEADER_LEN)
    start = wire._HEAD.pack(wire.MAGIC, wire.WIRE_VERSION, p["schema_version"], p["schema_id"], *[0] * 7, bytes(12), 0)[:16]
    if (h[:, :16] != np.frombuffer(start, np.uint8)).any() or (h[:, 16] & ~np.uint8(1)).any() or h[:, 38:].any():
        return None
    nf, nj, _dropped = h[:, 20:26].copy().view("<u2").astype(np.int64).T
    c = {"slot": h[:, 17:19].astype(np.int64), "preview": h[:, 19].astype(np.int64), "facts": nf, "joint": nj,
         "moves": h[:, 26:38].astype(np.int64)}
    if any((c[k] > lim[k]).any() for k in c):
        return None
    size = np.full(len(views), wire.HEADER_LEN, dtype=np.int64)
    for name, dtype, shape in p["order"]:
        size += _rows_of(name, c, shape) * p["width"][name] * _BYTES[dtype]
    if (size != np.array([len(v) for v in views])).any():
        return None
    if (nj + c["preview"] != n).any() or ((nj > 0) & (c["preview"] > 0)).any():
        return None
    return c


_BYTES = {"int64": 2, "float32": 4}                 # on the wire: u16 and f32
_MASK = {"fact_cat": "fact_mask", "fact_num": "fact_mask", "joint": "joint_mask", "preview_opt": "preview_mask",
         "sopt_cat": "sopt_mask", "sopt_num": "sopt_mask"}      # the tensors sent with their used rows only


def _rows_of(name: str, c: dict, shape):
    """How many rows of a tensor each block holds (p["width"] numbers each)."""
    if name in wire.SLOT_PADDED:
        return c["slot"].sum(1)
    return c[wire.PADDED[name]] if name in wire.PADDED else shape[0]


def batch_from_blocks(blocks, ns, opp, least=(0, 0, 0)) -> Batch5 | None:
    p = wire._plan()
    views = [memoryview(b) for b in blocks]
    B = len(views)
    n = np.array([int(x) for x in ns], dtype=np.int64)
    c = _headers(views, n)
    if c is None:
        return None
    N = _round_up(max(int(n.max()), 1, least[0]), ROW_BUCKETS["legal"])
    Fr = min(_round_up(max(int(c["facts"].max()), 1, least[1]), ROW_BUCKETS["facts"]), N_FACTS)
    first = lambda count, rows: np.arange(rows) < count[..., None]                                     # noqa: E731
    masks = {"move_mask": first(c["moves"], p["masks"]["move_mask"][1]), "fact_mask": first(c["facts"], Fr),
             "sopt_mask": first(c["slot"], p["masks"]["sopt_mask"][1]), "joint_mask": first(c["joint"], N),
             "preview_mask": first(c["preview"], N)}
    out = dict(masks)
    at = np.full(B, wire.HEADER_LEN, dtype=np.int64)               # where each block's next tensor starts
    for name, dtype, shape in p["order"]:
        cat = dtype == "int64"
        end = at + _rows_of(name, c, shape) * p["width"][name] * _BYTES[dtype]
        got = np.frombuffer(b"".join([v[a:e] for v, a, e in zip(views, at.tolist(), end.tolist())]), "<u2" if cat else "<f4")
        at = end
        if name in _MASK:
            # the used rows of all blocks, one block after the other (slot a's, then slot b's): the mask's order
            where = masks[_MASK[name]]
            arr = np.zeros((*where.shape, p["width"][name]), dtype=np.int64 if cat else np.float32)
            arr[where] = got.reshape(-1, p["width"][name])
        else:
            arr = got.reshape(B, *shape).astype(np.int64 if cat else np.float32)
        out[name] = arr
    batch = Batch5({k: torch.from_numpy(out[k]) for k in PHASE4_TENSORS})
    batch[N_LEGAL] = torch.from_numpy(n)
    batch[OPT_MASK] = torch.from_numpy(first(n, N))
    batch[PREVIEW] = torch.from_numpy(c["preview"] > 0)
    if opp is not None:
        batch.update(_collate_opp(opp, B, True, least[2]))
    return batch


def fact_counts(blocks, ns) -> np.ndarray | None:
    """How many fact rows each block holds; None when a header is not one batch_from_blocks takes."""
    c = _headers([memoryview(b) for b in blocks], np.array([int(x) for x in ns], dtype=np.int64))
    return None if c is None else c["facts"]


__all__ = ["batch_from_blocks", "fact_counts"]
