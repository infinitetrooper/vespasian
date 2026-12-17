"""The opponent-prediction arrays [C9] built from Rust frames (check 5.13, added; part of the Rust-frame path).
Written before the code.

Contract (vespasian/model5/opp.py; names in vespasian/model5/layout.py):
    token_keys(obs4) -> list[str] of 12     the keys a worker sends as the decide head's "tk" for this observation:
                                            "own:<key>" for obs4.own[i] (token i), "opp:<key>" for obs4.opp[i] (token
                                            6 + i), "" for an empty token (the Python answer key for the worker's tk)
    opp_arrays(op, op_tk, me_tk, op_n) -> dict of layout.OPP_TENSORS (unpadded: o_joint Long[op_n, 2] and
                                            o_preview_opt Long[op_n, 4], the other kind's rows zero; o_opt_mask all
                                            True; o_n = op_n)
        op: the opponent's decoded arrays at the same round; op_tk / me_tk: the two decide heads' tk.
        Every token reference in the opponent's options (sopt actor, target, switch_in; preview tokens) is moved to
        the learner's token with the flipped key ("own:X" <-> "opp:X"); fact links are set to 0; every other column is
        copied unchanged. A key that is not among the learner's tokens raises OppMapError (never a silent guess).
        Keys are base species ids (unique per team, Species Clause), the same in both players' views; a disguised
        Illusion user is seen by the opponent as its disguise, so the mapped option names the Pokémon the opponent
        believes it is targeting (docs/decisions.md, "Phase 5 opponent-prediction arrays from Rust frames").
    no_label() -> the same dict for a position without a label (o_n = 0, no rows).
"""
from __future__ import annotations

import numpy as np
import pytest

SEED_PERM = 51301


def _cols(tensor):
    from vespasian.encoder import schema as S

    return {f["name"]: f["column"] for f in S.load()["fields"] if f["tensor"] == tensor}


def _learner_view(op_tk, rng):
    """A learner token order for the same game: the opponent's own Pokémon become the learner's opponents (and the
    other way round), in a shuffled order inside each side, as the two views really differ."""
    flip = {"own": "opp", "opp": "own"}
    own = [f"{flip[k.split(':')[0]]}:{k.split(':', 1)[1]}" for k in op_tk[6:] if k]
    opp = [f"{flip[k.split(':')[0]]}:{k.split(':', 1)[1]}" for k in op_tk[:6] if k]
    rng.shuffle(own)
    rng.shuffle(opp)
    return own + [""] * (6 - len(own)) + opp + [""] * (6 - len(opp))


def test_token_keys_follow_the_encoders_token_order(real_rows):
    from vespasian.encoder import Encoder4
    from vespasian.model5.opp import token_keys

    enc = Encoder4()
    for r in real_rows[:30]:
        tk = token_keys(r["obs4"])
        pos = enc.encode(r["obs4"], r["opts"])
        assert len(tk) == 12
        for i, name in enumerate(pos.meta["tokens"]):
            if not name:
                assert tk[i] == ""
                continue
            side = "own" if i < 6 else "opp"
            mon = r["obs4"][side][i % 6]
            assert tk[i] == f"{side}:{mon['key']}" and name.startswith(side + ":")


def test_opponent_options_move_into_the_learners_tokens(real_rows, real_arrays):
    import random

    from vespasian.model5.layout import OPP_TENSORS
    from vespasian.model5.opp import opp_arrays, token_keys

    rng = random.Random(SEED_PERM)
    sc = _cols("sopt_cat")
    token_cols = [sc["actor"], sc["target"], sc["switch_in"]]
    fact_cols = [sc["fact_link1"], sc["fact_link2"]]
    kept = [c for c in range(9) if c not in token_cols + fact_cols]
    seen = {"turn": 0, "preview": 0}
    for r, op in zip(real_rows[:60], real_arrays[:60]):
        if r["n"] < 2:
            continue
        op_tk = token_keys(r["obs4"])
        me_tk = _learner_view(op_tk, rng)
        flip = {"own": "opp", "opp": "own"}
        where = {k: i for i, k in enumerate(me_tk) if k}

        def moved(t):  # opponent token reference (0 none, i + 1) -> learner's
            if t == 0:
                return 0
            s, key = op_tk[t - 1].split(":", 1)
            return where[f"{flip[s]}:{key}"] + 1

        o = opp_arrays(op, op_tk, me_tk, r["n"])
        assert set(o) == set(OPP_TENSORS) and int(o["o_n"]) == r["n"] and bool(o["o_opt_mask"].all())
        mask = op["sopt_mask"]
        assert np.array_equal(o["o_sopt_mask"], mask)
        assert np.array_equal(o["o_sopt_num"], op["sopt_num"])
        got, src = o["o_sopt_cat"], op["sopt_cat"]
        assert np.array_equal(got[..., kept], src[..., kept])
        assert not got[..., fact_cols].any()
        for p in range(2):
            for k in range(int(mask[p].sum())):
                for c in token_cols:
                    assert got[p, k, c] == moved(int(src[p, k, c]))
        if r["obs4"]["preview"]:
            seen["preview"] += 1
            want = np.vectorize(moved)(op["preview_opt"][: r["n"]])
            assert np.array_equal(o["o_preview_opt"], want) and not o["o_joint"].any()
            assert bool((o["o_preview_opt"] >= 7).all())  # the opponent's Pokémon are the learner's tokens 7-12
        else:
            seen["turn"] += 1
            assert np.array_equal(o["o_joint"], op["joint"][: r["n"]]) and not o["o_preview_opt"].any()
    assert seen["turn"] > 0 and seen["preview"] > 0


def test_a_key_the_learner_cannot_see_is_refused(real_rows, real_arrays):
    from vespasian.model5.opp import OppMapError, opp_arrays, token_keys

    i = next(i for i, r in enumerate(real_rows) if r["n"] > 1 and not r["obs4"]["preview"])
    op_tk = token_keys(real_rows[i]["obs4"])
    me_tk = _learner_view(op_tk, __import__("random").Random(1))
    actor = int(real_arrays[i]["sopt_cat"][0, 0, _cols("sopt_cat")["actor"]])
    flip = {"own": "opp", "opp": "own"}
    s, key = op_tk[actor - 1].split(":", 1)
    me_tk = ["" if k == f"{flip[s]}:{key}" else k for k in me_tk]
    with pytest.raises(OppMapError):
        opp_arrays(real_arrays[i], op_tk, me_tk, real_rows[i]["n"])


def test_no_label_has_no_rows():
    from vespasian.model5.layout import OPP_TENSORS
    from vespasian.model5.opp import no_label

    o = no_label()
    assert set(o) == set(OPP_TENSORS) and int(o["o_n"]) == 0
    assert o["o_joint"].shape[0] == 0 and o["o_opt_mask"].shape[0] == 0 and not o["o_sopt_mask"].any()
