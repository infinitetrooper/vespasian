"""Frames5: the self-play actor's arrays encoder for Phase 5 (decisions.md "Phase 5 opponent-prediction arrays from
Rust frames", "Phase 5 ring records for Rust frames").

Built on vespasian.rsenc.frames.Arrays4 (decode a match-mode decide frame's wire block; Python does no encoding). It
adds what the Phase 5 path needs on top:

    Frames5()
        .arrays = True                         an arrays encoder for vespasian.selfplay.actor.Actor
        .server_option(rules, purpose)         the BridgeServer encoder option (echo off), as Arrays4's
        .position(m) -> wire.Arrays            decoded block with .n, .kind ("preview" | "turn"), .tk (the decide
                                               head's 12 token keys, layout.TOKEN_KEYS) and .block (the frame's bytes,
                                               kept for the ring); a frame without tk is refused (WireError)
        .slim(pos) -> dict                     the few arrays the opponent-prediction target needs from a position
                                               (slot options, and its legal option rows only), for keeping a round's
                                               frames cheaply until the game ends
        .opp_part(me_m, op_m) -> dict          vespasian.model5.opp.opp_arrays of op_m's arrays, op_m's tk, me_m's tk,
                                               op_m's n (two decide frames of the same round, the learner's and its
                                               opponent's)
        .opp_from(op_slim, op_tk, me_tk, op_n) the same from a kept slim()
        .collate(positions, opp=None) -> Batch5   vespasian.model5.batch.collate5 (part A's padded buckets)
        .pack(...) -> bytes                    vespasian.model5.pack.pack5
        .record(lite, steps, reward, lam, entropy)  a trajectory's labels and ring record in one go (FAST_END), or None:
                                               go by opp_from, ppo.gae and pack

Two switches (default on; decisions.md "Move chooser: positions stay wire blocks"), neither changes a byte of what the
model or the learner gets:
    FROM_BLOCKS    position() checks the block as wire.decode does and keeps it as it is (BlockPosition: its arrays are
                   decoded only if somebody reads them); collate() makes the batch from the blocks in one pass
                   (model5/fastbatch.py). A batch of fewer than MIN_BLOCKS rows is decoded and stacked as before, which
                   is as fast.
    FAST_END       slim() keeps the block alone and record() makes the ring record from it (model5/fastend.py).
"""
from __future__ import annotations

from collections.abc import Mapping

import numpy as np

from vespasian.model5.layout import N_TOKENS, TOKEN_KEYS
from vespasian.rsenc import wire
from vespasian.rsenc.frames import Arrays4

_SLIM = ("sopt_cat", "sopt_num", "sopt_mask")

FROM_BLOCKS = True
FAST_END = True
MIN_BLOCKS = 2


class BlockPosition(Mapping):
    """A checked wire block that reads as wire.decode's arrays (made on the first read, then kept), with position()'s .n,
    .kind, .tk and .block; .rows = the row counts (slot a, slot b, preview, facts, joint)."""

    __slots__ = ("block", "n", "tk", "kind", "rows", "hidden", "dropped_illusion", "_moves", "_arrays")

    def __init__(self, block: bytes, n: int, tk: list):
        self.hidden, self.dropped_illusion, self.rows, self._moves = wire.check(block)
        self.block, self.n, self.tk = block, n, tk
        self.kind = "preview" if self.rows[2] else "turn"
        self._arrays = None

    @classmethod
    def of(cls, block, n: int, preview: bool) -> "BlockPosition":
        """A block that this process's own encoder wrote just now: unchecked, without row counts and token keys."""
        p = cls.__new__(cls)
        p.block, p.n, p.tk, p.kind, p._arrays = block, n, None, "preview" if preview else "turn", None
        return p

    @property
    def counts(self) -> dict:
        return wire.counts_of(self.rows, self._moves)

    def decoded(self):
        """wire.decode's arrays with .n, .kind, .tk and .block; not kept here."""
        a = wire.decode(self.block)
        a.n, a.kind, a.tk, a.block = self.n, self.kind, self.tk, self.block
        return a

    def _read(self):
        if self._arrays is None:
            self._arrays = self.decoded()
        return self._arrays

    def __getitem__(self, name):
        return self._read()[name]

    def __iter__(self):
        return iter(self._read())

    def __len__(self) -> int:
        return len(self._read())


class Frames5(Arrays4):
    arrays = True

    def position(self, m: dict):
        tk = m.get(TOKEN_KEYS)
        if not isinstance(tk, list) or len(tk) != N_TOKENS:
            raise wire.WireError(f"decide frame without its {N_TOKENS} token keys ({TOKEN_KEYS}): game {m.get('g')} "
                                 f"q {m.get('q')}")
        if FROM_BLOCKS and "enc" in m:
            block = bytes(m["enc"])
            pos = BlockPosition(block, 0, list(tk))
            pos.n = int(m["n"])                    # (after the block's own checks, as below)
            return pos
        a = super().position(m)
        a.tk = list(tk)
        a.block = bytes(m["enc"])
        a.kind = "preview" if a["preview_mask"].any() else "turn"
        return a

    @staticmethod
    def slim(pos):
        n = int(pos.n)
        if FAST_END:
            kept = pos if type(pos) is BlockPosition else BlockPosition(pos.block, n, pos.tk)
            rows = kept.rows[2] or kept.rows[4]
            if rows != n:
                raise wire.WireError(f"a position whose legal count {n} is not its option-row count {rows}")
            return kept
        if type(pos) is BlockPosition:
            pos = pos.decoded()
        pm, jm = pos["preview_mask"], pos["joint_mask"]
        rows = pm if pm.any() else jm
        if int(rows.sum()) != n:  # the legal index rule (5.1i): n legal choices = n option rows
            raise wire.WireError(f"a position whose legal count {n} is not its option-row count {int(rows.sum())}")
        out = {k: pos[k] for k in _SLIM}
        out["joint"] = pos["joint"][:n].copy() if rows is jm else np.zeros((0, pos["joint"].shape[1]), np.int64)
        out["preview_opt"] = pos["preview_opt"][:n].copy() if rows is pm else np.zeros((0, pos["preview_opt"].shape[1]),
                                                                                  np.int64)
        out["joint_mask"] = jm[:n] if rows is jm else np.zeros(0, bool)
        out["preview_mask"] = pm[:n] if rows is pm else np.zeros(0, bool)
        return out

    @staticmethod
    def opp_from(op_slim, op_tk, me_tk, op_n) -> dict:
        from vespasian.model5.opp import opp_arrays

        return opp_arrays(op_slim, op_tk, me_tk, op_n)

    def opp_part(self, me_m: dict, op_m: dict) -> dict:
        from vespasian.model5.opp import opp_arrays

        op = self.position(op_m)
        me_tk = me_m.get(TOKEN_KEYS)
        return opp_arrays(op, op.tk, me_tk, op.n)

    def collate(self, positions, opp=None):
        from vespasian.model5 import fastbatch
        from vespasian.model5.batch import collate5

        if FROM_BLOCKS and len(positions) >= MIN_BLOCKS and all(type(p) is BlockPosition for p in positions):
            batch = fastbatch.batch_from_blocks([p.block for p in positions], [p.n for p in positions], opp)
            if batch is not None:
                return batch
        return collate5([p.decoded() if type(p) is BlockPosition else p for p in positions], opp=opp)

    @staticmethod
    def record(lite: dict, steps, reward, lam: float, entropy: dict):
        if not FAST_END:
            return None
        from vespasian.model5 import fastend

        return fastend.record_from_blocks(lite, steps, reward, lam, entropy)

    @staticmethod
    def pack(*args, **kw) -> bytes:
        from vespasian.model5.pack import pack5

        return pack5(*args, **kw)


__all__ = ["Frames5", "BlockPosition", "FROM_BLOCKS", "FAST_END", "MIN_BLOCKS"]
