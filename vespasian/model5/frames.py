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
"""
from __future__ import annotations

import numpy as np

from vespasian.model5.layout import N_TOKENS, TOKEN_KEYS
from vespasian.rsenc import wire
from vespasian.rsenc.frames import Arrays4

_SLIM = ("sopt_cat", "sopt_num", "sopt_mask")


class Frames5(Arrays4):
    arrays = True

    def position(self, m: dict):
        tk = m.get(TOKEN_KEYS)
        if not isinstance(tk, list) or len(tk) != N_TOKENS:
            raise wire.WireError(f"decide frame without its {N_TOKENS} token keys ({TOKEN_KEYS}): game {m.get('g')} "
                                 f"q {m.get('q')}")
        a = super().position(m)
        a.tk = list(tk)
        a.block = bytes(m["enc"])
        a.kind = "preview" if a["preview_mask"].any() else "turn"
        return a

    @staticmethod
    def slim(pos) -> dict:
        n = int(pos.n)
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
        from vespasian.model5.batch import collate5

        return collate5(positions, opp=opp)

    @staticmethod
    def pack(*args, **kw) -> bytes:
        from vespasian.model5.pack import pack5

        return pack5(*args, **kw)


__all__ = ["Frames5"]
