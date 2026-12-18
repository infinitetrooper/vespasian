"""The opponent-prediction arrays [C9] built from Rust frames (check 5.13, added; decisions.md "Phase 5 opponent-
prediction arrays from Rust frames").

In a training game both sides send a Rust frame per round. The prediction target of the learner's decision is the
opponent's options at the same round; those options are written in the *opponent's* token space (its own Pokémon are
its tokens 1-6, the learner's are its tokens 7-12). Every match-mode decide head carries `tk` (layout.TOKEN_KEYS): the
12 token keys of the deciding player, "own:<base species id>" for tokens 0-5, "opp:<base species id>" for 6-11 and ""
for an empty token. The opponent's "own:X" is the learner's "opp:X" and the other way round, so every token reference
in the opponent's option rows can be moved into the learner's tokens without a second encoding.

    token_keys(obs4) -> list[str] of 12        the keys a worker sends as tk for this observation (the Python answer key
                                               of the worker's tk; the token order is vespasian.encoder.board.tokens')
    opp_arrays(op, op_tk, me_tk, op_n) -> dict  layout.OPP_TENSORS, unpadded:
        o_sopt_cat  Long[2, 26, 9]   the opponent's slot options; actor / target / switch_in moved to the learner's
                                     token references (0 = none, t + 1); fact_link1/2 set to 0 (the opponent's fact
                                     rows are not in the learner's input); every other column copied
        o_sopt_num  Float[2, 26, 1], o_sopt_mask Bool[2, 26]   copied
        o_joint     Long[op_n, 2]    the opponent's joint rows (indices into o_sopt; zeros at team preview)
        o_preview_opt Long[op_n, 4]  the opponent's team-preview rows moved to the learner's tokens (zeros at a turn)
        o_n         Long[]           op_n;  o_opt_mask Bool[op_n] all True
      op: the opponent's decoded arrays of that round (a vespasian.rsenc.wire.Arrays, or any mapping with sopt_cat,
      sopt_num, sopt_mask, joint, joint_mask, preview_opt, preview_mask); op_tk / me_tk: the two decide heads' tk.
      Raises OppMapError (never a silent guess) when a referenced token's key is not among the learner's tokens, a
      reference is out of range, the token keys are malformed, or op_n is not the opponent's option-row count.
    no_label() -> the same dict for a position without a label (o_n = 0, no rows)
"""
from __future__ import annotations

from functools import lru_cache

import numpy as np

from vespasian.model5.layout import N_TOKENS, OPP_TENSORS, SOPT_FACT_COLUMNS, SOPT_TOKEN_COLUMNS

_FLIP = {"own": "opp", "opp": "own"}


class OppMapError(ValueError):
    """The opponent's options cannot be put into the learner's tokens (the run stops; nothing is guessed)."""


@lru_cache(maxsize=1)
def _shapes() -> dict:
    from vespasian.encoder import schema as S

    sch = S.load()
    t = sch["tensors"]
    cols = {f["name"]: f["column"] for f in sch["fields"] if f["tensor"] == "sopt_cat"}
    return {"sopt_cat": tuple(t["sopt_cat"]["shape"]), "sopt_num": tuple(t["sopt_num"]["shape"]),
            "sopt_mask": tuple(t["sopt_mask"]["shape"]), "joint_w": int(t["joint"]["shape"][1]),
            "preview_w": int(t["preview_opt"]["shape"][1]),
            "token_cols": [cols[c] for c in SOPT_TOKEN_COLUMNS], "fact_cols": [cols[c] for c in SOPT_FACT_COLUMNS]}


def token_keys(obs4: dict) -> list:
    out = []
    for side in ("own", "opp"):
        mons = obs4.get(side) or []
        if len(mons) > N_TOKENS // 2:
            raise OppMapError(f"more than {N_TOKENS // 2} Pokémon on the {side} side")
        out += [f"{side}:{m['key']}" for m in mons] + [""] * (N_TOKENS // 2 - len(mons))
    return out


def _check_keys(tk, who: str) -> None:
    if not isinstance(tk, (list, tuple)) or len(tk) != N_TOKENS:
        raise OppMapError(f"{who}'s token keys must be a list of {N_TOKENS} strings, got {tk!r}")
    for i, k in enumerate(tk):
        if not isinstance(k, str):
            raise OppMapError(f"{who}'s token key {i} is not a string: {k!r}")
        if k and (k.split(":", 1)[0] != ("own" if i < N_TOKENS // 2 else "opp") or ":" not in k or not k.split(":", 1)[1]):
            raise OppMapError(f"{who}'s token key {i} is {k!r}: tokens 0-5 are 'own:<key>', 6-11 'opp:<key>'")


def _lut(op_tk, me_tk) -> np.ndarray:
    """Opponent token reference (0 = none, t + 1) -> learner token reference; -1 where it cannot be moved."""
    _check_keys(op_tk, "the opponent")
    _check_keys(me_tk, "the learner")
    where = {}
    for i, k in enumerate(me_tk):
        if k:
            if k in where:
                raise OppMapError(f"the learner has two tokens with key {k!r}")
            where[k] = i
    lut = np.full(N_TOKENS + 1, -1, dtype=np.int64)
    lut[0] = 0
    for t, k in enumerate(op_tk):
        if k:
            side, key = k.split(":", 1)
            j = where.get(f"{_FLIP[side]}:{key}")
            if j is not None:
                lut[t + 1] = j + 1
    return lut


def _move(vals: np.ndarray, lut: np.ndarray, op_tk, what: str) -> np.ndarray:
    v = np.asarray(vals, dtype=np.int64)
    if v.size == 0:
        return v.copy()
    if int(v.min()) < 0 or int(v.max()) > N_TOKENS:
        raise OppMapError(f"{what}: token reference out of range ({int(v.min())}..{int(v.max())})")
    out = lut[v]
    if (out < 0).any():
        bad = sorted({int(x) for x in v[out < 0]})
        raise OppMapError(f"{what}: the opponent's token(s) {[op_tk[b - 1] for b in bad]} are not among the "
                          f"learner's tokens (keys flipped own <-> opp)")
    return out


def opp_arrays(op, op_tk, me_tk, op_n) -> dict:
    sh = _shapes()
    op_n = int(op_n)
    if op_n < 1:
        raise OppMapError(f"the opponent's legal count must be at least 1, got {op_n}")
    lut = _lut(op_tk, me_tk)
    preview = bool(np.asarray(op["preview_mask"]).any())
    rows_mask = np.asarray(op["preview_mask"] if preview else op["joint_mask"])
    if int(rows_mask.sum()) != op_n or not bool(rows_mask[:op_n].all()):
        raise OppMapError(f"the opponent's legal count {op_n} is not its {'preview' if preview else 'joint'} "
                          f"option-row count {int(rows_mask.sum())} (check 5.1i)")
    smask = np.asarray(op["sopt_mask"], dtype=bool)
    cat = np.array(op["sopt_cat"], dtype=np.int64, copy=True)
    if cat.shape != sh["sopt_cat"] or smask.shape != sh["sopt_mask"]:
        raise OppMapError(f"slot options of shape {cat.shape} / mask {smask.shape}, not {sh['sopt_cat']}")
    for c in sh["token_cols"]:
        col = cat[..., c]
        col[smask] = _move(col[smask], lut, op_tk, "slot option")
    cat[..., sh["fact_cols"]] = 0
    out = {"o_sopt_cat": cat,
           "o_sopt_num": np.array(op["sopt_num"], dtype=np.float32, copy=True),
           "o_sopt_mask": smask.copy()}
    if preview:
        out["o_joint"] = np.zeros((op_n, sh["joint_w"]), dtype=np.int64)
        out["o_preview_opt"] = _move(np.asarray(op["preview_opt"])[:op_n], lut, op_tk, "team-preview option")
    else:
        out["o_joint"] = np.array(np.asarray(op["joint"])[:op_n], dtype=np.int64, copy=True)
        out["o_preview_opt"] = np.zeros((op_n, sh["preview_w"]), dtype=np.int64)
    out["o_n"] = np.array(op_n, dtype=np.int64)
    out["o_opt_mask"] = np.ones(op_n, dtype=bool)
    assert set(out) == set(OPP_TENSORS)
    return out


def no_label() -> dict:
    sh = _shapes()
    return {"o_sopt_cat": np.zeros(sh["sopt_cat"], dtype=np.int64),
            "o_sopt_num": np.zeros(sh["sopt_num"], dtype=np.float32),
            "o_sopt_mask": np.zeros(sh["sopt_mask"], dtype=bool),
            "o_joint": np.zeros((0, sh["joint_w"]), dtype=np.int64),
            "o_preview_opt": np.zeros((0, sh["preview_w"]), dtype=np.int64),
            "o_n": np.array(0, dtype=np.int64),
            "o_opt_mask": np.zeros(0, dtype=bool)}


__all__ = ["OppMapError", "token_keys", "opp_arrays", "no_label"]
