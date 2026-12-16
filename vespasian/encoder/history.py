"""Encodes obs4's history and counters (engine/src/obs4/history.js's snapshot) into the history tensors declared in
vespasian/encoder/schema_history.py [C7] (check 4.25).

    encode_history(snapshot, token_of, dictionary=None) -> {tensor name: numpy array}
        snapshot  {last: [T0, T1], mons: {...}, field: {...}} (see engine/src/obs4/history.js)
        token_of  {'own:<key>' | 'opp:<key>': token index 0-11} for this decision's tokens (so references survive the
                  per-game shuffle)
        Raises HistoryError (a ValueError) rather than encode anything it cannot encode faithfully: a Pokémon with
        no token, an unknown action kind, slot or timer outside its declared range.
    explain_history(arrays, token_labels, dictionary=None) -> {name: value}
        the names tests/phase4/scripted.py uses: hist[k].present, hist[k].first, hist[k].<own|opp>.<a|b>.<kind |
        move | target | actor | mega | dmg_<own|opp>_<a|b>>, <label>.<protect_streak | first_turn | last_move |
        lock_...>, field.<weather | terrain | trick_room>_turns_left, field.<weather | terrain>_turns_known,
        field.<own|opp>.<tailwind | reflect | lightscreen | auroraveil>_turns_left,
        field.opp.<reflect | lightscreen | auroraveil>_turns_known. token_labels: the 12 token labels ('' = none).
    is_history_name(name) -> bool    the name is one explain_history produces

Values: a move is its dictionary ID (0 none, 1 unknown, 2 hidden when names are hidden); a damage figure is the HP
lost as a share of the target's HP (0-1); turn counts are plain counts; flags are 0/1. An unknown detail (closed
sheets) carries its field's unknown_value with its marker 0.
"""
from __future__ import annotations

import re

import numpy as np

from . import schema_history as SH

_DICT = None


class HistoryError(ValueError):
    pass


def _dictionary(dictionary=None):
    global _DICT
    if dictionary is not None:
        return dictionary
    if _DICT is None:
        from vespasian import dictionary as D

        _DICT = D.load()
    return _DICT


def _col(name):
    return SH.BY_NAME[name]["column"]


def _num(value, name):
    lo, hi = SH.BY_NAME[name]["range"]
    v = float(value)
    if not (lo <= v <= hi):
        raise HistoryError(f"history: {name} = {value!r} is outside its declared range [{lo}, {hi}]")
    return v


def _move_id(d, move):
    return 0 if not move else d.id("moves", move)


def encode_history(snapshot: dict, token_of: dict, dictionary=None) -> dict:
    d = _dictionary(dictionary)
    out = {name: np.zeros(t["shape"], dtype=t["dtype"]) for name, t in SH.TENSORS.items()}

    def token(key):
        if key not in token_of:
            raise HistoryError(f"history: {key!r} has no token in this decision")
        return int(token_of[key])

    # ---- the last 2 turns
    last = snapshot.get("last") or [None, None]
    if len(last) != SH.TURNS:
        raise HistoryError(f"history: {len(last)} remembered turns, expected {SH.TURNS}")
    for k, T in enumerate(last):
        if T is None:
            continue
        out["hist_turn_num"][k, _col("hist_present")] = 1.0
        first = T.get("first") or ""
        if first not in SH.SLOT_VOCAB:
            raise HistoryError(f"history: bad first mover {first!r}")
        out["hist_turn_cat"][k, _col("hist_first")] = SH.SLOT_VOCAB.index(first)
        for j, slot in enumerate(SH.SLOT_ORDER):
            side, x = slot.split(":")
            A = T["actions"][side][x]
            if A["kind"] not in SH.KIND_VOCAB:
                raise HistoryError(f"history: bad action kind {A['kind']!r}")
            target = A.get("target") or ""
            if target not in SH.SLOT_VOCAB:
                raise HistoryError(f"history: bad target {target!r}")
            cat = out["hist_act_cat"][k, j]
            cat[_col("act_kind")] = SH.KIND_VOCAB.index(A["kind"])
            cat[_col("act_move")] = _move_id(d, A.get("move"))
            cat[_col("act_target")] = SH.SLOT_VOCAB.index(target)
            cat[_col("act_actor")] = token(A["actor"]) + 1 if A.get("actor") else 0
            num = out["hist_act_num"][k, j]
            num[_col("act_mega")] = 1.0 if A.get("mega") else 0.0
            for dmg in A.get("damage") or []:
                if dmg["target"] not in SH.SLOT_ORDER:
                    raise HistoryError(f"history: bad damage target {dmg['target']!r}")
                name = f"act_dmg_{dmg['target'].replace(':', '_')}"
                num[_col(name)] = _num(dmg["pct"] / 100.0, name)

    # ---- per-Pokémon counters
    out["hist_mon_num"][:, _col("lock_choice_known")] = 1.0  # nothing unknown unless a Pokémon says so
    for key, M in (snapshot.get("mons") or {}).items():
        i = token(key)
        cat, num = out["hist_mon_cat"][i], out["hist_mon_num"][i]
        L = M.get("locks") or {}
        num[_col("protect_streak")] = _num(M.get("protectStreak", 0), "protect_streak")
        num[_col("first_turn")] = 1.0 if M.get("firstTurn") else 0.0
        cat[_col("last_move")] = _move_id(d, M.get("lastMove"))
        if L.get("choiceKnown", True):
            num[_col("lock_choice_known")] = 1.0
            cat[_col("lock_choice_move")] = _move_id(d, (L.get("choice") or {}).get("move"))
        else:
            num[_col("lock_choice_known")] = 0.0
            cat[_col("lock_choice_move")] = SH.BY_NAME["lock_choice_move"]["unknown_value"]
        for lock in ("encore", "disable"):
            e = L.get(lock)
            if e:
                cat[_col(f"lock_{lock}_move")] = _move_id(d, e.get("move"))
                num[_col(f"lock_{lock}_turns_left")] = _num(e["turnsLeft"], f"lock_{lock}_turns_left")
        if L.get("taunt"):
            num[_col("lock_taunt_turns_left")] = _num(L["taunt"]["turnsLeft"], "lock_taunt_turns_left")
        r = L.get("rampage")
        if r:
            cat[_col("lock_rampage_move")] = _move_id(d, r.get("move"))
            if r.get("turnsLeft") is not None:
                num[_col("lock_rampage_turns_left")] = _num(r["turnsLeft"], "lock_rampage_turns_left")
                num[_col("lock_rampage_turns_shown")] = 1.0

    # ---- field timers
    F = snapshot.get("field") or {}
    fnum = out["hist_field_num"]

    def timer(t, left, known=None):
        t = t or {}
        is_known = t.get("known", True)
        if known is not None:
            fnum[_col(known)] = 1.0 if is_known else 0.0
        elif not is_known:
            raise HistoryError(f"history: {left} has no known/unknown marker but is unknown")
        if not is_known:
            fnum[_col(left)] = SH.BY_NAME[left]["unknown_value"]
        elif t.get("turnsLeft"):
            fnum[_col(left)] = _num(t["turnsLeft"], left)

    timer(F.get("weather"), "weather_turns_left", "weather_turns_known")
    timer(F.get("terrain"), "terrain_turns_left", "terrain_turns_known")
    timer(F.get("trickRoom"), "trick_room_turns_left")
    for rel in ("own", "opp"):
        timer((F.get("tailwind") or {}).get(rel), f"{rel}_tailwind_turns_left")
        screens = (F.get("screens") or {}).get(rel) or {}
        for s in SH.SCREENS:
            timer(screens.get(s), f"{rel}_{s}_turns_left", f"opp_{s}_turns_known" if rel == "opp" else None)
    return out


# ------------------------------------------------------------------------------------------------ explain

_NAME = re.compile(
    r"^(hist\[[01]\]\.(present|first|(own|opp)\.[ab]\.(kind|move|target|actor|mega|dmg_(own|opp)_[ab]))"
    r"|field\.(weather|terrain|trick_room)_turns_(left|known)"
    r"|field\.(own|opp)\.(tailwind|reflect|lightscreen|auroraveil)_turns_(left|known)"
    r"|(own|opp):[^.]+\.(protect_streak|first_turn|last_move|lock_[a-z_]+))$")


def is_history_name(name: str) -> bool:
    return bool(_NAME.match(name))


def _move_keys(d):
    keys = {0: "", 1: "<unknown>", 2: "<hidden>"}
    for e in d.entries("moves"):
        keys[e["n"]] = e["key"]
    return keys


def explain_history(arrays: dict, token_labels: list, dictionary=None) -> dict:
    d = _dictionary(dictionary)
    moves = _move_keys(d)
    out = {}
    for f in SH.FIELDS:
        arr = arrays[f["tensor"]]
        col = arr[..., f["column"]]

        def val(x, f=f):
            if f["kind"] == "flag":
                return bool(x)
            if f["kind"] == "num":
                return float(x)
            if f["vocab"] == "moves":
                return moves.get(int(x), f"<id {int(x)}>")
            if f["vocab"] == SH.TOKEN_VOCAB:
                return token_labels[int(x) - 1] if int(x) else ""
            return f["vocab"][int(x)]

        t = f["tensor"]
        if t in ("hist_turn_cat", "hist_turn_num"):
            for k in range(SH.TURNS):
                out[f"hist[{k}].{f['name'][5:]}"] = val(col[k])
        elif t in ("hist_act_cat", "hist_act_num"):
            for k in range(SH.TURNS):
                for j, slot in enumerate(SH.SLOT_ORDER):
                    out[f"hist[{k}].{slot.replace(':', '.')}.{f['name'][4:]}"] = val(col[k, j])
        elif t in ("hist_mon_cat", "hist_mon_num"):
            for i, label in enumerate(token_labels):
                if label:
                    out[f"{label}.{f['name']}"] = val(col[i])
        else:
            name = f["name"]
            m = re.match(r"^(own|opp)_(.*)$", name)
            out[f"field.{m.group(1)}.{m.group(2)}" if m else f"field.{name}"] = val(col)
    return out
