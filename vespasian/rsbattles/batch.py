"""The learner's batch straight from the records of V3's games (battles/core/src/batch.rs), without holding Python's lock: the
learner's own thread goes on giving the GPU work while its next batch is made.

    batch_from_records(payloads, first, count) -> (Batch5, numbers) or None
        `count` steps of these records (pack.read_flat's), from step `first` of the first one on. The batch is what
        fastbatch.batch_from_blocks makes of them, tensor for tensor; numbers: {"action", "label": Long, "logp", "value", "adv",
        "ret", "entropy": Float}. None when a record is not as it should be: the caller goes the old way, which says why.
"""
from __future__ import annotations

import ctypes
from functools import lru_cache

import numpy as np
import torch

from vespasian.model5.batch import N_FACTS, PREVIEW, Batch5, _round_up
from vespasian.model5.layout import N_LEGAL, OPP_TENSORS, OPT_MASK, PHASE4_TENSORS, ROW_BUCKETS
from vespasian.model5.opp import _shapes
from vespasian.rsbattles.pool import library
from vespasian.rsenc import wire

NUMBERS = {"action": torch.int64, "logp": torch.float32, "value": torch.float32, "adv": torch.float32, "ret": torch.float32,
           "label": torch.int64, "entropy": torch.float32}


@lru_cache(maxsize=1)
def _start() -> bytes:
    """What every block of this schema begins with."""
    p = wire._plan()
    return wire._HEAD.pack(wire.MAGIC, wire.WIRE_VERSION, p["schema_version"], p["schema_id"], *[0] * 7, bytes(12), 0)[:16]


def _made(count: int, legal: int, facts: int, foe: int) -> dict:
    """The tensors in the library's order, not yet filled."""
    p, dtypes = wire._plan(), {"int64": torch.int64, "float32": torch.float32}
    rows = {"facts": facts, "joint": legal, "preview": legal}
    out = {name: torch.empty((count, rows[wire.PADDED[name]] if name in wire.PADDED else shape[0], *shape[1:]), dtype=dtypes[dtype])
           for name, dtype, shape in p["order"]}
    masks = {"fact_mask": (facts,), "joint_mask": (legal,), "move_mask": p["masks"]["move_mask"], "preview_mask": (legal,),
             "sopt_mask": p["masks"]["sopt_mask"]}
    out |= {k: torch.empty((count, *shape), dtype=torch.bool) for k, shape in masks.items()}
    out |= {N_LEGAL: torch.empty(count, dtype=torch.int64), OPT_MASK: torch.empty((count, legal), dtype=torch.bool),
            PREVIEW: torch.empty(count, dtype=torch.bool)}
    s = _shapes()
    out |= {"o_sopt_cat": torch.empty((count, *s["sopt_cat"]), dtype=torch.int64), "o_sopt_num": torch.empty((count, *s["sopt_num"])),
            "o_sopt_mask": torch.empty((count, *s["sopt_mask"]), dtype=torch.bool),
            "o_joint": torch.empty((count, foe, s["joint_w"]), dtype=torch.int64),
            "o_preview_opt": torch.empty((count, foe, s["preview_w"]), dtype=torch.int64),
            "o_n": torch.empty(count, dtype=torch.int64), "o_opt_mask": torch.empty((count, foe), dtype=torch.bool)}
    return out | {f"_{k}": torch.empty(count, dtype=t) for k, t in NUMBERS.items()}


def batch_from_records(payloads: list, first: int, count: int):
    lib, k = library(), len(payloads)
    data = [np.frombuffer(p, np.uint8) for p in payloads]
    where, sizes = (ctypes.c_void_p * k)(*(d.ctypes.data for d in data)), (ctypes.c_uint64 * k)(*(len(d) for d in data))
    rows, start = (ctypes.c_uint32 * 3)(), _start()
    if not lib.vb_learn(where, sizes, k, first, count, start, rows, None, None, 0):
        return None
    legal, facts, foe = (max(int(r), 1) for r in rows)
    rows[:] = (_round_up(legal, ROW_BUCKETS["legal"]), min(_round_up(facts, ROW_BUCKETS["facts"]), N_FACTS),
               _round_up(foe, ROW_BUCKETS["opp_legal"]))
    out = _made(count, *rows)
    to = (ctypes.c_void_p * len(out))(*(t.data_ptr() for t in out.values()))
    bytes_ = (ctypes.c_uint64 * len(out))(*(t.nbytes for t in out.values()))
    if not lib.vb_learn(where, sizes, k, first, count, start, rows, to, bytes_, len(out)):
        return None
    batch = Batch5({k: out[k] for k in (*PHASE4_TENSORS, N_LEGAL, OPT_MASK, PREVIEW, *OPP_TENSORS)})
    return batch, {k: out[f"_{k}"] for k in NUMBERS}


__all__ = ["batch_from_records"]
