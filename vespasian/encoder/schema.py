"""The encoder's schema (check 4.7a): every tensor the encoder outputs and every column of it, with type, range or
vocabulary, side, version and the closed-sheet bookkeeping (checks 4.11, 4.14, 4.15b, 4.24, 4.26b).

    SCHEMA_VERSION                 bumped whenever a field is added, removed or changes meaning
                                   1 the first; 2 (MD V2) item_known, ability_known, move_known and a fact's known are
                                   confidences: 1 shown or certain, between 0 and 1 a guess, 0 unknown
    OPEN_COMPATIBLE                stamps of older versions that still read open sheets rightly
    build() -> dict                the schema the code uses (history fields from schema_history.py, track E2)
    load() -> dict                 vespasian/encoder/schema.json (committed); equal to build()
    python -m vespasian.encoder.schema --write    writes schema.json from build()

schema = {"schema_version", "dictionary_sha256", "constants", "vocabs", "tensors": {name: {"shape", "dtype",
          "mask"?, "rows_mask"?, "group"?}}, "fields": [field, ...]}
field  = {"name", "group", "tensor", "column", "kind", "vocab" | "range", "side", "opp_detail", "marker", "name_id",
          "observed", "unknown_value", "version", "about"?}
  group        mon | move | field | fact | history | option | preview
  kind         cat (an integer from a vocabulary) | num (a float in "range") | flag (0 or 1)
  vocab        a dictionary category (species, moves, items, abilities, types, regulation, mechanic: 0 none,
               1 unknown, 2 name hidden, entries from 3) | "desc_vectors" (row of data/desc-vectors.npy + 1; 0 none)
               | a local vocabulary listed in "vocabs" (index 0 is always "" = none / not applicable)
               | "token" (0 none, t + 1 = token t: 0-5 own, 6-11 opponent) | "fact_row" (0 none, r + 1 = fact slot r)
               | "sopt_index" (an index into one field slot's option list)
  side         own | opp | both | none   whose Pokémon or side the column describes (a column of the 12 Pokémon
               tokens that only own tokens fill is "own"; it reads 0 on opponent tokens)
  opp_detail   the column carries something from the opponent's team sheet or computed from it (for opponent
               tokens): it names its known/unknown marker in "marker" [4.11a]: a flag, or one of the five confidences
               (_conf), where the column holds a guess when the marker is between 0 and 1
  name_id      a learned name ID (species, move, item, ability) that name hiding replaces by 2 [4.24]
  observed     a value the player observed (shown HP, narrowed odds, fact values): the only columns 4.15b allows to
               differ between two hidden spreads that produced different observations
  unknown_value  what the column holds when its detail is unknown (closed sheets) [4.14a]
Masks ("mask": true) are tensors without fields; a tensor with padded rows names its mask in "rows_mask".
No column carries a list position (team slot, bench slot or move slot) [4.26b]; the only position is the field
position of an active Pokémon (active_pos). No column carries the opponent's spread: no nature, Stat Points, IVs,
exact stats or max HP; its stats appear only as the range over every legal spread (from its species alone) and in
the fact ranges and odds [B2, C11, 4.11b].
"""
from __future__ import annotations

import json
import sys
from functools import lru_cache
from pathlib import Path

SCHEMA_VERSION = 2
# Stamps of stored versions (model_api.schema_stamp) whose open-sheet inputs are this version's, byte for byte (the V1
# fixture proves it, tests/v2/test_open_identity.py). Such a model never saw a guess, so it plays open sheets only.
OPEN_COMPATIBLE = frozenset({"phase4-schema1:83a519130095:wire1"})
SCHEMA_PATH = Path(__file__).resolve().parent / "schema.json"

N_TOKENS = 12  # 0-5 own, 6-11 opponent
N_MOVES = 4
N_FACTS = 288  # the team-preview table (6 x 6 x 4 moves x 2 directions) is the largest group; a turn has <= 112
N_SOPT = 26  # one field slot's options: 4 moves x 3 targets x (with / without Mega) + 2 switches
N_JOINT = N_SOPT * N_SOPT
N_PREVIEW = 90  # bring 4 of 6, lead 2 of them [A5]
SAT = 4.0  # fact damage as a fraction of the target's HP saturates at 4 (four times its HP: a KO either way)

BOOSTS = ("atk", "def", "spa", "spd", "spe", "accuracy", "evasion")
STATS6 = ("hp", "atk", "def", "spa", "spd", "spe")
VOLATILES = ("substitute", "confusion", "taunt", "encore", "leechseed", "yawn", "disable", "healblock", "torment",
             "focusenergy", "saltcure", "perish")
SIDE_CONDITIONS = ("tailwind", "reflect", "lightscreen", "auroraveil", "safeguard", "mist", "stealthrock", "spikes",
                   "toxicspikes", "stickyweb")
LAYERS = {"spikes": 3, "toxicspikes": 2}
PSEUDO = ("trickroom", "gravity", "magicroom", "wonderroom")
MOVE_FLAGS = ("contact", "sound", "punch", "bite", "slicing", "bullet", "pulse", "wind", "protect", "powder")

VOCABS = {
    "status": ["", "brn", "par", "slp", "frz", "psn", "tox"],
    "state": ["", "preview", "active", "bench", "fainted", "not_brought", "off_field"],
    "seen": ["", "field", "brought", "unseen"],
    "active_pos": ["", "a", "b"],
    "side": ["", "own", "opp"],
    "weather": ["", "sunnyday", "raindance", "sandstorm", "snowscape", "desolateland", "primordialsea",
                "deltastream"],
    "terrain": ["", "electricterrain", "grassyterrain", "mistyterrain", "psychicterrain"],
    "rules": ["", "open", "closed"],
    "category": ["", "Physical", "Special", "Status"],
    "move_target": ["", "normal", "any", "self", "allAdjacentFoes", "allAdjacent", "adjacentAlly",
                    "adjacentAllyOrSelf", "adjacentFoe", "all", "allySide", "foeSide", "allies", "allyTeam",
                    "randomNormal", "scripted"],
    "fact_group": ["", "active", "theirToMyBench", "myToTheirNonActive", "preview", "ownMega", "theirMega"],
    "target_status": ["", "seen", "brought", "unseen"],
    "whatif": ["", "place", "mega"],
    "fact_kind": ["", "damage", "immune", "nodamage", "cannot", "mixed"],
    "opt_kind": ["", "move", "switch", "pass"],
    "target_code": ["", "auto", "foe", "ally", "self", "foe_empty", "ally_empty"],
}
DICT_VOCABS = ("species", "moves", "items", "abilities", "types", "regulation", "mechanic")
INDEX_VOCABS = {"token": N_TOKENS + 1, "fact_row": N_FACTS + 1, "sopt_index": N_SOPT, "desc_vectors": None}


def _f(name, kind, *, vocab=None, rng=None, side="both", opp_detail=False, marker=None, name_id=False,
       observed=False, unknown=None, about=None, version=1):
    if kind == "flag":
        rng = (0, 1)
    f = {"name": name, "kind": kind, "side": side, "opp_detail": opp_detail, "marker": marker, "name_id": name_id,
         "observed": observed, "version": version}
    if kind == "cat":
        f["vocab"] = vocab
        f["unknown_value"] = unknown if unknown is not None else (1 if vocab in DICT_VOCABS else 0)
    else:
        f["range"] = [float(rng[0]), float(rng[1])]
        f["unknown_value"] = 0.0 if unknown is None else float(unknown)
    if about:
        f["about"] = about
    return f


def _conf(name, about):
    """A known/unknown marker that holds the confidence of the guess in a closed game with beliefs (version 2)."""
    return _f(name, "num", rng=(0, 1), version=2, about=about)


def _opp(name, kind, marker, **kw):
    """A column of the 12 tokens that, on an opponent token, comes from its sheet: opponent detail with a marker."""
    return _f(name, kind, opp_detail=True, marker=marker, **kw)


# ------------------------------------------------------------------------------------------------ tensor columns
MON_CAT = [
    _opp("species", "cat", "species_known", vocab="species", name_id=True, about="current species (Mega form once Mega Evolved)"),
    _opp("item", "cat", "item_known", vocab="items", name_id=True, about="held item ('' none: never held or removed)"),
    _opp("item_vec", "cat", "item_known", vocab="desc_vectors"),
    _opp("ability", "cat", "ability_known", vocab="abilities", name_id=True),
    _opp("ability_vec", "cat", "ability_known", vocab="desc_vectors"),
    _f("type1", "cat", vocab="types", about="current types as shown"),
    _f("type2", "cat", vocab="types"),
    _f("status", "cat", vocab="status"),
    _f("state", "cat", vocab="state", about="preview | active | bench (own: brought, not active) | fainted | "
                                            "not_brought (own: left behind) | off_field (opp: not on the field)"),
    _f("seen", "cat", vocab="seen", side="opp", about="opponent: field (has been on the field) | brought (the "
                                                     "brought count shows it must be) | unseen; own: ''"),
    _f("active_pos", "cat", vocab="active_pos", about="field position of an active Pokémon; '' otherwise"),
    _f("side", "cat", vocab="side"),
    _opp("mega_species", "cat", "item_known", vocab="species", name_id=True, about="the Mega form the held stone gives"),
    _opp("mega_type1", "cat", "item_known", vocab="types"),
    _opp("mega_type2", "cat", "item_known", vocab="types"),
    _opp("mega_ability", "cat", "item_known", vocab="abilities", name_id=True),
    _opp("mega_ability_vec", "cat", "item_known", vocab="desc_vectors"),
]

MON_NUM = (
    [_f("hp_frac", "num", rng=(0, 1), observed=True, about="own: exact HP / max HP; opponent: the shown percentage / 100")]
    + [_f(f"boost_{b}", "num", rng=(-1, 1), about="stage / 6") for b in BOOSTS]
    + [_f(f"base_{s}", "num", rng=(0, 1), about="current species' base stat / 255") for s in STATS6]
    + [_f(f"range_lo_{s}", "num", rng=(0, 1), about="lowest value over every legal spread / 400") for s in STATS6]
    + [_f(f"range_hi_{s}", "num", rng=(0, 1), about="highest value over every legal spread / 400") for s in STATS6]
    + [_f(f"own_stat_{s}", "num", rng=(0, 1), side="own", about="own exact stat (hp: max HP) / 400; 0 on opponent "
                                                                 "tokens") for s in STATS6]
    + [_f("species_known", "flag"),
       _conf("item_known", "1: shown or certain; between: the item is a guess with this probability; 0: unknown"),
       _conf("ability_known", "as item_known, for the ability"),
       _f("item_revealed", "flag", about="the revealed-so-far record: shown to the other player"),
       _f("ability_revealed", "flag"),
       _f("is_mega", "flag"),
       _opp("mega_stone", "flag", "item_known"),
       _opp("can_mega", "flag", "item_known", about="own: the request offers Mega Evolution; opponent: holds a stone "
                                                     "its form can use, not yet Mega, side's Mega unused, not fainted")]
    + [_opp(f"mega_base_{s}", "num", "item_known", rng=(0, 1)) for s in STATS6]
    + [_f(f"vol_{v}", "num", rng=(0, 1), about="perish: count / 3; others 0 / 1") for v in VOLATILES]
)

MOVE_CAT = [
    _opp("move", "cat", "move_known", vocab="moves", name_id=True),
    _opp("move_vec", "cat", "move_known", vocab="desc_vectors"),
    _opp("type", "cat", "move_known", vocab="types"),
    _opp("category", "cat", "move_known", vocab="category"),
    _opp("target", "cat", "move_known", vocab="move_target"),
]

MOVE_NUM = (
    [_opp("power", "num", "move_known", rng=(0, 1), about="base power / 250"),
     _opp("accuracy", "num", "move_known", rng=(0, 1)),
     _opp("always_hits", "flag", "move_known"),
     _opp("priority", "num", "move_known", rng=(-1, 1), about="priority / 7"),
     _opp("crit_ratio", "num", "move_known", rng=(0, 1), about="crit ratio / 4"),
     _opp("multihit_min", "num", "move_known", rng=(0, 1), about="/ 10"),
     _opp("multihit_max", "num", "move_known", rng=(0, 1)),
     _opp("drain", "num", "move_known", rng=(0, 1)),
     _opp("recoil", "num", "move_known", rng=(0, 1)),
     _opp("heal", "num", "move_known", rng=(0, 1)),
     _opp("secondary_chance", "num", "move_known", rng=(0, 1)),
     _opp("self_switch", "flag", "move_known"),
     _opp("breaks_protect", "flag", "move_known"),
     _opp("ignore_ability", "flag", "move_known")]
    + [_opp(f"flag_{x}", "flag", "move_known") for x in MOVE_FLAGS]
    + [_f("pp_frac", "num", rng=(0, 1), side="own", about="own: PP left / max as last shown; 1 when not yet shown"),
       _f("disabled", "flag", side="own"),
       _f("revealed", "flag", about="used in front of the other player (the revealed-so-far record)"),
       _conf("move_known", "as item_known, for the move")]
)

FIELD_CAT = [
    _f("weather", "cat", vocab="weather", side="none"),
    _f("terrain", "cat", vocab="terrain", side="none"),
    _f("rules", "cat", vocab="rules", side="none", about="the game's team-sheet rules flag"),
    _f("regulation", "cat", vocab="regulation", side="none"),
    _f("mechanic", "cat", vocab="mechanic", side="none"),
]

FIELD_NUM = (
    [_f("turn", "num", rng=(0, 1), side="none", about="turn / 150; 0 at team preview"),
     _f("preview", "flag", side="none")]
    + [_f(p if p != "trickroom" else "trick_room", "flag", side="none") for p in PSEUDO]
    + [_f(f"{c}_{s}", "num", rng=(0, 1), side=s, about=("layers / %d" % LAYERS[c]) if c in LAYERS else None)
       for c in SIDE_CONDITIONS for s in ("own", "opp")]
    + [_f("mega_used_own", "flag", side="own"), _f("mega_used_opp", "flag", side="opp"),
       _f("mega_available_own", "flag", side="own"),
       _f("mega_available_opp", "flag", side="opp", opp_detail=True, marker="mega_available_opp_known"),
       _f("mega_available_opp_known", "flag", side="opp")]
)

FACT_CAT = [
    _f("group", "cat", vocab="fact_group"),
    _f("attacker", "cat", vocab="token"),
    _f("target", "cat", vocab="token"),
    _opp("move", "cat", "move_known", vocab="moves", name_id=True),
    _opp("move_vec", "cat", "move_known", vocab="desc_vectors"),
    _f("target_status", "cat", vocab="target_status", observed=True),
    _f("whatif", "cat", vocab="whatif", about="'' the field as it stands; place: a bench Pokémon placed in a field "
                                              "position; mega: a Pokémon Mega Evolved in a field position"),
    _f("whatif_pos", "cat", vocab="active_pos", about="the field position of the what-if placement"),
    _opp("kind", "cat", "known", vocab="fact_kind", observed=True),
]


def _fv(name, kind="num", rng=(0, SAT), about=None):
    return _opp(name, kind, "known", rng=rng, observed=True, about=about)


FACT_NUM = [
    _conf("move_known", "the confidence of an opponent attacker's move; 1 for an own move"),
    _conf("known", "the lowest confidence of the move and of the item and ability of every opponent Pokémon in the row "
                   "or on the field; 0: the values read neutral"),
    _fv("not_computed", "flag", about="the calculator's 'not computed' marker [C12]"),
    _fv("dmg_lo", about="guaranteed range, lowest damage / the target's max HP (opponent target: / the highest max "
                        "HP over legal spreads); saturates at 4"),
    _fv("dmg_hi", about="highest damage / max HP (opponent target: / the lowest max HP over legal spreads)"),
    _fv("crit_lo"), _fv("crit_hi"),
    _fv("dealt_known", "flag", about="the values after Showdown's damage step are known (own target)"),
    _fv("dealt_lo"), _fv("dealt_hi"),
    _fv("certain_ko", "flag"), _fv("possible_ko", "flag"),
    _fv("prob_known", "flag"), _fv("p_certain_ko", rng=(0, 1)), _fv("p_possible_ko", rng=(0, 1)),
    _fv("accuracy", rng=(0, 1)), _fv("always_hits", "flag"),
    _fv("type_mod", rng=(-4, 4), about="type effectiveness exponent (2 = x4, -1 = x0.5)"),
    _fv("faster_known", "flag"), _fv("p_faster", rng=(0, 1)), _fv("p_slower", rng=(0, 1)),
    _fv("multi_hit", "flag"),
]

SOPT_CAT = [
    _f("kind", "cat", vocab="opt_kind", side="own"),
    _f("actor", "cat", vocab="token", side="own", about="the token standing in this field slot"),
    _f("move", "cat", vocab="moves", side="own", name_id=True),
    _f("move_vec", "cat", vocab="desc_vectors", side="own"),
    _f("target", "cat", vocab="token", about="the token at the chosen target location, if any"),
    _f("target_code", "cat", vocab="target_code", side="own"),
    _f("switch_in", "cat", vocab="token", side="own"),
    _f("fact_link1", "cat", vocab="fact_row", about="the option's fact rows (its move against each foe it can hit)"),
    _f("fact_link2", "cat", vocab="fact_row"),
]
SOPT_NUM = [_f("mega", "flag", side="own")]
JOINT = [_f("a", "cat", vocab="sopt_index", side="own"), _f("b", "cat", vocab="sopt_index", side="own")]
PREVIEW = [_f(n, "cat", vocab="token", side="own") for n in ("lead1", "lead2", "back1", "back2")]

BOARD_TENSORS = [
    # name, group, shape, dtype, fields, rows_mask
    ("mon_cat", "mon", [N_TOKENS, len(MON_CAT)], "int64", MON_CAT, None),
    ("mon_num", "mon", [N_TOKENS, len(MON_NUM)], "float32", MON_NUM, None),
    ("move_cat", "move", [N_TOKENS, N_MOVES, len(MOVE_CAT)], "int64", MOVE_CAT, "move_mask"),
    ("move_num", "move", [N_TOKENS, N_MOVES, len(MOVE_NUM)], "float32", MOVE_NUM, "move_mask"),
    ("field_cat", "field", [1, len(FIELD_CAT)], "int64", FIELD_CAT, None),
    ("field_num", "field", [1, len(FIELD_NUM)], "float32", FIELD_NUM, None),
    ("fact_cat", "fact", [N_FACTS, len(FACT_CAT)], "int64", FACT_CAT, "fact_mask"),
    ("fact_num", "fact", [N_FACTS, len(FACT_NUM)], "float32", FACT_NUM, "fact_mask"),
    ("sopt_cat", "option", [2, N_SOPT, len(SOPT_CAT)], "int64", SOPT_CAT, "sopt_mask"),
    ("sopt_num", "option", [2, N_SOPT, len(SOPT_NUM)], "float32", SOPT_NUM, "sopt_mask"),
    ("joint", "option", [N_JOINT, len(JOINT)], "int64", JOINT, "joint_mask"),
    ("preview_opt", "preview", [N_PREVIEW, len(PREVIEW)], "int64", PREVIEW, "preview_mask"),
]
MASKS = [("move_mask", [N_TOKENS, N_MOVES]), ("fact_mask", [N_FACTS]), ("sopt_mask", [2, N_SOPT]),
         ("joint_mask", [N_JOINT]), ("preview_mask", [N_PREVIEW])]


def _dictionary_sha256() -> str:
    from vespasian import dictionary

    return dictionary.load().sha256


@lru_cache(maxsize=1)
def _build_cached() -> str:
    from . import schema_history

    tensors: dict[str, dict] = {}
    fields: list[dict] = []
    for name, group, shape, dtype, cols, rows_mask in BOARD_TENSORS:
        t = {"shape": list(shape), "dtype": dtype, "group": group}
        if rows_mask:
            t["rows_mask"] = rows_mask
        tensors[name] = t
        for i, c in enumerate(cols):
            fields.append({**c, "group": group, "tensor": name, "column": i})
    for name, shape in MASKS:
        tensors[name] = {"shape": list(shape), "dtype": "bool", "mask": True}
    for name, t in schema_history.TENSORS.items():
        if name in tensors:
            raise ValueError(f"history tensor {name} clashes with a board tensor")
        tensors[name] = {**t, "group": "history"}
    for f in schema_history.FIELDS:
        fields.append({**f, "group": "history"})
    vocabs = {k: list(v) for k, v in VOCABS.items()}
    for k, n in INDEX_VOCABS.items():
        vocabs[k] = {"size": n} if n else {"size": "rows of data/desc-vectors.npy + 1"}
    for k in DICT_VOCABS:
        vocabs[k] = {"dictionary": k}
    sch = {
        "schema_version": SCHEMA_VERSION,
        "dictionary_sha256": _dictionary_sha256(),
        "constants": {"tokens": N_TOKENS, "moves": N_MOVES, "facts": N_FACTS, "slot_options": N_SOPT,
                      "joint_options": N_JOINT, "preview_options": N_PREVIEW, "damage_saturation": SAT},
        "vocabs": vocabs,
        "tensors": tensors,
        "fields": fields,
    }
    return json.dumps(sch, sort_keys=True)


def build() -> dict:
    return json.loads(_build_cached())


def text() -> str:
    return json.dumps(build(), indent=1, sort_keys=True) + "\n"


def load() -> dict:
    return json.loads(SCHEMA_PATH.read_text())


def columns(sch: dict | None = None) -> dict[str, dict[str, int]]:
    """{tensor: {field name: column}} (the encoder's lookup)."""
    sch = sch or build()
    out: dict[str, dict[str, int]] = {}
    for f in sch["fields"]:
        out.setdefault(f["tensor"], {})[f["name"]] = f["column"]
    return out


def main(argv: list[str]) -> int:
    if argv[1:] == ["--write"]:
        SCHEMA_PATH.write_text(text())
        print(f"wrote {SCHEMA_PATH} (schema_version {SCHEMA_VERSION})")
        return 0
    if argv[1:] == ["--check"]:
        ok = load() == build()
        print("schema.json is up to date" if ok else "schema.json differs from build(): run --write")
        return 0 if ok else 1
    print("usage: python -m vespasian.encoder.schema --write | --check", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
