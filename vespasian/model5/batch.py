"""Batch5: Phase 4 arrays (Rust wire frames or the Python answer key) -> one padded torch batch for FullNet (part A).

    legal_rows(arrays) -> ("turn" | "preview", (option rows, their mask))
        Legal index i of a decision is row i of `joint` at a turn and row i of `preview_opt` at team preview
        (layout.LEGAL_ROWS; check 5.1i). A position is a team-preview position when any preview row is used.
    collate5(positions, *, ns=None, opp=None, pad=True) -> Batch5
        positions  decoded wire arrays (vespasian.rsenc.wire.decode) or Encoder4 positions: dicts of numpy arrays
                   holding every layout.PHASE4_TENSORS name, with `.n` = the legal count (or give `ns`)
        opp        None (an acting batch), or one entry per position: a dict of opponent arrays (layout.OPP_TENSORS
                   names; o_joint / o_preview_opt with at least o_n rows, more rows are cut) or None (no label)
        pad=True   the legal dimension N is the largest n rounded up to a multiple of ROW_BUCKETS["legal"]; fact rows
                   are cut to the largest used count rounded up to a multiple of ROW_BUCKETS["facts"] (at most 288);
                   opponent option rows P to a multiple of ROW_BUCKETS["opp_legal"]. Few distinct shapes, so the
                   compiled model and the GPU kernels are not rebuilt for every batch.
        pad=False  N = the largest n, fact rows 288 (the schema's shapes), P = the largest o_n (at least 1).
        Raises ValueError when a count does not match its rows (n must equal the used option rows; o_n the
        opponent's), so a wrong count can never point the model at a padding row or cut a legal option.
    Batch5(mapping): a dict of torch tensors, batch dimension first, with
        len(b)            the batch size B (not the number of tensors)
        b.index(idx)      rows idx, same padding
        b.to(device, non_blocking=False)
        b.has_opp         whether the opponent-prediction arrays are present (a training batch)
      Keys: every Phase 4 tensor (padded rows trimmed as above), "n" Long[B], "opt_mask" Bool[B, N],
      "preview" Bool[B], and in a training batch the OPP_TENSORS (o_n Long[B], o_opt_mask Bool[B, P]).

Nothing here changes a value: every used row is copied unchanged; only unused padding rows are cut or added (as
zeros, masked out).
"""
from __future__ import annotations

from typing import Iterable, Optional, Sequence

import numpy as np
import torch

from vespasian.model5.layout import LEGAL_ROWS, N_LEGAL, OPT_MASK, PHASE4_TENSORS, ROW_BUCKETS

N_FACTS = 288
N_SOPT = 26
_FACT_TENSORS = ("fact_cat", "fact_num", "fact_mask")
_TURN_ROWS = ("joint", "joint_mask")
_PREVIEW_ROWS = ("preview_opt", "preview_mask")
PREVIEW = "preview"


class Batch5(dict):
    """{name: torch tensor [B, ...]}; len() is the batch size."""

    def __len__(self) -> int:  # noqa: D105 - the batch size, as a batch is used
        return int(dict.__getitem__(self, N_LEGAL).shape[0])

    @property
    def has_opp(self) -> bool:
        return "o_n" in self

    def index(self, idx) -> "Batch5":
        return Batch5({k: v[idx] for k, v in self.items()})

    def to(self, device, non_blocking: bool = False) -> "Batch5":
        return Batch5({k: v.to(device, non_blocking=non_blocking) for k, v in self.items()})

    def pin_memory(self) -> "Batch5":
        return Batch5({k: v.pin_memory() for k, v in self.items()})


def _round_up(x: int, m: int) -> int:
    return ((int(x) + m - 1) // m) * m


def legal_rows(arrays) -> tuple[str, tuple[str, str]]:
    """Which option rows legal index i names: ("turn", ("joint", "joint_mask")) or ("preview", ("preview_opt",
    "preview_mask"))."""
    kind = PREVIEW if bool(np.asarray(arrays["preview_mask"]).any()) else "turn"
    return kind, LEGAL_ROWS[kind]


def _rows(a: np.ndarray, k: int) -> np.ndarray:
    """The first k rows of a, padded with zero rows when it has fewer."""
    if a.shape[0] >= k:
        return a[:k]
    out = np.zeros((k,) + a.shape[1:], dtype=a.dtype)
    out[: a.shape[0]] = a
    return out


def _stack(positions, name: str, k: Optional[int] = None) -> torch.Tensor:
    if k is None:
        return torch.from_numpy(np.stack([np.asarray(p[name]) for p in positions]))
    return torch.from_numpy(np.stack([_rows(np.asarray(p[name]), k) for p in positions]))


def collate5(positions: Sequence, *, ns: Optional[Iterable[int]] = None, opp: Optional[Sequence] = None,
             pad: bool = True) -> Batch5:
    if not len(positions):
        raise ValueError("collate5 needs at least one position")
    if ns is None:
        try:
            n = [int(p.n) for p in positions]
        except AttributeError:
            raise ValueError("a position has no legal count (.n); give ns") from None
    else:
        n = [int(x) for x in ns]
        if len(n) != len(positions):
            raise ValueError(f"{len(n)} counts for {len(positions)} positions")
    for name in PHASE4_TENSORS:
        if name not in positions[0]:
            raise ValueError(f"position has no tensor {name!r}")

    # the legal count must be exactly the used option rows (joint rows at a turn, preview rows at team preview)
    jm = np.stack([np.asarray(p["joint_mask"]) for p in positions])
    pm = np.stack([np.asarray(p["preview_mask"]) for p in positions])
    rows = jm.sum(1) + pm.sum(1)
    both = jm.any(1) & pm.any(1)
    bad = [i for i in range(len(n)) if rows[i] != n[i] or both[i] or n[i] < 0]
    if bad:
        i = bad[0]
        raise ValueError(f"position {i}: legal count {n[i]} but {int(jm[i].sum())} joint rows and "
                         f"{int(pm[i].sum())} preview rows")
    nmax = max(n) if n else 0
    if pad:
        N = max(_round_up(max(nmax, 1), ROW_BUCKETS["legal"]), ROW_BUCKETS["legal"])
        used = max(int(np.asarray(p["fact_mask"]).sum()) for p in positions)
        Fr = min(max(_round_up(used, ROW_BUCKETS["facts"]), ROW_BUCKETS["facts"]), N_FACTS)
    else:
        N = max(nmax, 1)
        Fr = N_FACTS

    out = Batch5()
    for name in PHASE4_TENSORS:
        if name in _FACT_TENSORS:
            out[name] = _stack(positions, name, Fr)
        elif name in _TURN_ROWS or name in _PREVIEW_ROWS:
            out[name] = _stack(positions, name, N)
        else:
            out[name] = _stack(positions, name)
    nt = torch.tensor(n, dtype=torch.long)
    out[N_LEGAL] = nt
    out[OPT_MASK] = torch.arange(N)[None, :] < nt[:, None]
    out[PREVIEW] = torch.from_numpy(pm.any(1))
    if opp is not None:
        out.update(_collate_opp(opp, len(positions), pad))
    return out


def _collate_opp(opp: Sequence, B: int, pad: bool, rows: int = 0) -> dict:
    if len(opp) != B:
        raise ValueError(f"{len(opp)} opponent entries for {B} positions")
    on = []
    for i, o in enumerate(opp):
        if o is None:
            on.append(0)
            continue
        k = int(o["o_n"])
        held = max(np.asarray(o["o_joint"]).shape[0], 0)
        held_p = np.asarray(o["o_preview_opt"]).shape[0]
        if k < 0 or k > max(held, held_p):
            raise ValueError(f"opponent entry {i}: o_n {k} but {held} joint rows and {held_p} preview rows")
        on.append(k)
    if pad:
        P = max(_round_up(max(max(on), 1, rows), ROW_BUCKETS["opp_legal"]), ROW_BUCKETS["opp_legal"])
    else:
        P = max(max(on), 1)
    o_sopt_cat = np.zeros((B, 2, N_SOPT, 9), dtype=np.int64)
    o_sopt_num = np.zeros((B, 2, N_SOPT, 1), dtype=np.float32)
    o_sopt_mask = np.zeros((B, 2, N_SOPT), dtype=np.bool_)
    o_joint = np.zeros((B, P, 2), dtype=np.int64)
    o_preview_opt = np.zeros((B, P, 4), dtype=np.int64)
    for i, o in enumerate(opp):
        if o is None or on[i] == 0:
            continue
        o_sopt_cat[i] = o["o_sopt_cat"]
        o_sopt_num[i] = o["o_sopt_num"]
        o_sopt_mask[i] = o["o_sopt_mask"]
        k = on[i]
        j = np.asarray(o["o_joint"])[:k]
        o_joint[i, : j.shape[0]] = j
        pv = np.asarray(o["o_preview_opt"])[:k]
        o_preview_opt[i, : pv.shape[0]] = pv
    ont = torch.tensor(on, dtype=torch.long)
    return {
        "o_sopt_cat": torch.from_numpy(o_sopt_cat), "o_sopt_num": torch.from_numpy(o_sopt_num),
        "o_sopt_mask": torch.from_numpy(o_sopt_mask), "o_joint": torch.from_numpy(o_joint),
        "o_preview_opt": torch.from_numpy(o_preview_opt), "o_n": ont,
        "o_opt_mask": torch.arange(P)[None, :] < ont[:, None],
    }


__all__ = ["Batch5", "collate5", "legal_rows", "PREVIEW"]
