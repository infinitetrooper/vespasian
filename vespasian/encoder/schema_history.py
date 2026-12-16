"""The history and counter fields of the encoder's schema [C7] (check 4.25). vespasian/encoder/schema.py (track E1)
adds them to the schema as the "history" group; vespasian/encoder/history.py fills them.

    FIELDS   list of field dicts in the schema's form (name, group="history", tensor, column, kind, vocab | range,
             side, opp_detail, marker, name_id, observed, unknown_value, version)
    TENSORS  {tensor name: {"shape": [...], "dtype": str}} for the history tensors

Layout (every column below is one field; `column` indexes a tensor's last axis):
    hist_turn_cat  [2, 1]     per remembered turn (0 = the last completed turn, 1 = the one before): who moved first
    hist_turn_num  [2, 1]     per remembered turn: present (a turn is remembered)
    hist_act_cat   [2, 4, 4]  per turn and field slot (own a, own b, opp a, opp b): kind, move, target, actor
    hist_act_num   [2, 4, 5]  per turn and field slot: Mega, damage dealt to each field slot as a share of its HP
    hist_mon_cat   [12, 5]    per Pokémon token: last move, the move each lock holds it to
    hist_mon_num   [12, 8]    per Pokémon token: Protect streak, first turn on the field, lock timers and markers
    hist_field_num [16]       turns left on weather, terrain, Trick Room, each side's Tailwind and screens, with the
                              known/unknown markers of the timers an opponent's item can lengthen
Field slots and token references are relative to the player (own / opp) and refer to Pokémon tokens by token index,
never by team-list position, so they survive the per-game shuffle (4.26).
"""
from __future__ import annotations

VERSION = 1
TURNS = 2
TOKENS = 12
SLOT_ORDER = ("own:a", "own:b", "opp:a", "opp:b")
SLOT_VOCAB = ["", *SLOT_ORDER]  # who moved first, an action's target
KIND_VOCAB = ["none", "move", "switch", "cant"]
TOKEN_VOCAB = ["", *(f"token{i}" for i in range(TOKENS))]  # an action's actor: 0 = none, i + 1 = token i
SCREENS = ("reflect", "lightscreen", "auroraveil")

TENSORS: dict[str, dict] = {
    "hist_turn_cat": {"shape": [TURNS, 1], "dtype": "int64"},
    "hist_turn_num": {"shape": [TURNS, 1], "dtype": "float32"},
    "hist_act_cat": {"shape": [TURNS, 4, 4], "dtype": "int64"},
    "hist_act_num": {"shape": [TURNS, 4, 5], "dtype": "float32"},
    "hist_mon_cat": {"shape": [TOKENS, 5], "dtype": "int64"},
    "hist_mon_num": {"shape": [TOKENS, 8], "dtype": "float32"},
    "hist_field_num": {"shape": [16], "dtype": "float32"},
}


def _f(name, tensor, column, kind, side, *, vocab=None, range_=None, opp_detail=False, marker=None, name_id=False,
       observed=False, unknown_value=None):
    f = {"name": name, "group": "history", "tensor": tensor, "column": column, "kind": kind}
    if kind == "cat":
        f["vocab"] = vocab
    else:
        f["range"] = [0, 1] if kind == "flag" else list(range_)
    f.update({"side": side, "opp_detail": opp_detail, "marker": marker, "name_id": name_id, "observed": observed,
              "unknown_value": unknown_value, "version": VERSION})
    return f


FIELDS: list[dict] = [
    _f("hist_first", "hist_turn_cat", 0, "cat", "both", vocab=SLOT_VOCAB, observed=True),
    _f("hist_present", "hist_turn_num", 0, "flag", "none"),
    _f("act_kind", "hist_act_cat", 0, "cat", "both", vocab=KIND_VOCAB),
    _f("act_move", "hist_act_cat", 1, "cat", "both", vocab="moves", name_id=True),
    _f("act_target", "hist_act_cat", 2, "cat", "both", vocab=SLOT_VOCAB),
    _f("act_actor", "hist_act_cat", 3, "cat", "both", vocab=TOKEN_VOCAB),
    _f("act_mega", "hist_act_num", 0, "flag", "both"),
    *(_f(f"act_dmg_{s.replace(':', '_')}", "hist_act_num", 1 + i, "num", "both", range_=(0, 1), observed=True)
      for i, s in enumerate(SLOT_ORDER)),
    _f("last_move", "hist_mon_cat", 0, "cat", "both", vocab="moves", name_id=True),
    _f("lock_choice_move", "hist_mon_cat", 1, "cat", "both", vocab="moves", name_id=True, opp_detail=True,
       marker="lock_choice_known", unknown_value=1),
    _f("lock_encore_move", "hist_mon_cat", 2, "cat", "both", vocab="moves", name_id=True),
    _f("lock_disable_move", "hist_mon_cat", 3, "cat", "both", vocab="moves", name_id=True),
    _f("lock_rampage_move", "hist_mon_cat", 4, "cat", "both", vocab="moves", name_id=True),
    _f("protect_streak", "hist_mon_num", 0, "num", "both", range_=(0, 10)),
    _f("first_turn", "hist_mon_num", 1, "flag", "both"),
    _f("lock_choice_known", "hist_mon_num", 2, "flag", "both"),
    _f("lock_encore_turns_left", "hist_mon_num", 3, "num", "both", range_=(0, 4)),
    _f("lock_disable_turns_left", "hist_mon_num", 4, "num", "both", range_=(0, 5)),
    _f("lock_taunt_turns_left", "hist_mon_num", 5, "num", "both", range_=(0, 4)),
    _f("lock_rampage_turns_left", "hist_mon_num", 6, "num", "both", range_=(0, 2)),
    _f("lock_rampage_turns_shown", "hist_mon_num", 7, "flag", "both"),
    _f("weather_turns_left", "hist_field_num", 0, "num", "both", range_=(0, 8), opp_detail=True,
       marker="weather_turns_known", unknown_value=0),
    _f("weather_turns_known", "hist_field_num", 1, "flag", "both"),
    _f("terrain_turns_left", "hist_field_num", 2, "num", "both", range_=(0, 8), opp_detail=True,
       marker="terrain_turns_known", unknown_value=0),
    _f("terrain_turns_known", "hist_field_num", 3, "flag", "both"),
    _f("trick_room_turns_left", "hist_field_num", 4, "num", "none", range_=(0, 7)),
    _f("own_tailwind_turns_left", "hist_field_num", 5, "num", "own", range_=(0, 6)),
    _f("opp_tailwind_turns_left", "hist_field_num", 6, "num", "opp", range_=(0, 6)),
    *(_f(f"own_{s}_turns_left", "hist_field_num", 7 + i, "num", "own", range_=(0, 8)) for i, s in enumerate(SCREENS)),
]
for _i, _s in enumerate(SCREENS):
    FIELDS += [
        _f(f"opp_{_s}_turns_left", "hist_field_num", 10 + 2 * _i, "num", "opp", range_=(0, 8), opp_detail=True,
           marker=f"opp_{_s}_turns_known", unknown_value=0),
        _f(f"opp_{_s}_turns_known", "hist_field_num", 11 + 2 * _i, "flag", "opp"),
    ]
del _i, _s

BY_NAME: dict[str, dict] = {f["name"]: f for f in FIELDS}
