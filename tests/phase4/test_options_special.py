"""Option slots that are not dictionary moves (found by the 4.16 bench in the merge step, written before the fix).

Showdown's request offers 'Recharge' (id 'recharge') in the turn after Hyper Beam and its kind; it is not a move of
the dex (the dictionary is exactly the dex's moves, 4.21), so the option slot encodes as a move option with the move
and description columns at 'none' (0), never as an unknown or made-up ID.
"""
from __future__ import annotations

import copy

from . import scripted


def test_recharge_option_encodes_with_move_none():
    from vespasian.encoder import Encoder4, schema

    enc = Encoder4()
    rows = scripted.node_lines("sample", "--games", 1, "--seed", 4163, "--rules", "open")
    row = next(r for r in rows if not r["obs4"]["preview"] and any(
        o.get("slots") and o["slots"][0].get("type") == "move" for o in r["opts"]))
    opts = copy.deepcopy(row["opts"])
    j = next(i for i, o in enumerate(opts) if o["slots"][0].get("type") == "move")
    opts[j]["slots"][0] = {"type": "move", "move": 0, "id": "recharge", "target": None, "mega": False,
                          "choice": "move 1"}
    pos = enc.encode(row["obs4"], opts)
    sch = schema.build()
    f = {(x["tensor"], x["name"]): x for x in sch["fields"]}
    names = [k for k in f if k[0] == "sopt_cat"]
    col = {name: f[(t, name)]["column"] for t, name in names}
    # the recharge slot's move and description columns read 'none'
    hit = [k for k in range(pos["sopt_cat"].shape[1]) if pos["sopt_mask"][0, k]
           and pos["sopt_cat"][0, k, col["move"]] == 0 and pos["sopt_cat"][0, k, col["kind"]] != 0]
    assert hit, "no move option slot with move 'none'"
    assert pos["sopt_cat"][0, hit[0], col["move_vec"]] == 0


def _turn_row():
    rows = scripted.node_lines("sample", "--games", 1, "--seed", 4163, "--rules", "open")
    return next(r for r in rows if not r["obs4"]["preview"] and r["obs4"]["facts"]
                and (r["obs4"]["facts"].get("groups") or {}).get("active"))


def _with_fact(row, ref, not_computed):
    obs4 = copy.deepcopy(row["obs4"])
    f = obs4["facts"]
    fields = f["fields"]
    r = list(f["groups"]["active"][0])
    r[fields.index("target")] = ref
    r[fields.index("notComputed")] = not_computed
    f["groups"]["active"].append(r)
    return obs4


def test_illusion_fact_naming_an_empty_slot_is_left_out_and_counted():
    """Illusion beside its disguise: a 'not computed' (cause illusion) fact naming a field slot the view cannot fill
    is left out and counted; a computed fact naming nobody is still refused."""
    import pytest

    from vespasian.encoder import Encoder4
    from vespasian.encoder.markers import EncodeError

    enc = Encoder4()
    row = _turn_row()
    foe = "p2" if row["obs4"]["side"] == "p1" else "p1"
    filled = {m["position"] for m in row["obs4"]["opp"] if m["position"] is not None}
    empty = next((p for p in (0, 1) if p not in filled), None)
    if empty is None:  # make one: take the Pokémon in slot b off the field in this copy
        for m in row["obs4"]["opp"]:
            if m["position"] == 1:
                m["position"] = None
        empty = 1
    ref = foe + "ab"[empty]
    f = row["obs4"]["facts"]
    fields = f["fields"]
    for g, lst in f["groups"].items():  # no other fact names the emptied slot
        f["groups"][g] = [r for r in lst or [] if ref not in (r[fields.index("attacker")], r[fields.index("target")])]
    assert f["groups"]["active"], "no fact left to copy"
    pos = enc.encode(_with_fact(row, ref, {"cause": "illusion"}), row["opts"])
    assert pos.meta["facts_dropped_illusion"] == 1
    with pytest.raises(EncodeError):
        enc.encode(_with_fact(row, ref, None), row["opts"])
