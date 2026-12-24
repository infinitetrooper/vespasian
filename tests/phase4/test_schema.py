"""The encoder's schema file (checks 4.7a, 4.11a, 4.11b, 4.26b and the name-ID columns of 4.24). Written before the
code (docs/verification/phase-4.md, "Code layout", vespasian/encoder/).

Contract:
    from vespasian.encoder import schema as S
    S.SCHEMA_VERSION              int >= 1
    S.build() -> dict             the schema the code uses
    S.load() -> dict              vespasian/encoder/schema.json (committed); equal to build()
    schema = {"schema_version", "dictionary_sha256", "tensors": {name: {"shape": [...], "dtype": str}},
              "fields": [{"name", "group", "tensor", "column", "kind", "vocab" | "range", "side", "opp_detail",
                          "marker", "name_id", "observed", "unknown_value", "version"}, ...]}
      group   mon | move | field | fact | history | option | preview
      kind    cat (a vocabulary: a dictionary category or a local enum, given in "vocab") | num ("range": [lo, hi])
              | flag (range [0, 1])
      side    own | opp | both | none        (whose Pokémon or side the field describes)
      opp_detail  the field comes from the opponent's team sheet (or is computed from it): it must name its marker
      marker  the name of its known/unknown flag field (None for fields that are not opponent details)
      name_id the column holds a learned name ID (species, move, item, ability) that 4.24 can hide
      observed    a value the player observed (shown HP, history damage, who moved first, narrowed odds): 4.15b
      unknown_value  what the column holds when the detail is unknown (closed mode, 4.14a)
The history group's fields come from vespasian/encoder/schema_history.py (track E2); their presence is tested in
tests/phase4/test_history.py, which passes only after the tracks are merged.
"""
from __future__ import annotations

import math
import re

import pytest

GROUPS = {"mon", "move", "field", "fact", "history", "option", "preview"}
KINDS = {"cat", "num", "flag"}
CONFIDENCES = {("mon", "item_known"), ("mon", "ability_known"), ("move", "move_known"), ("fact", "move_known"),
               ("fact", "known")}
SIDES = {"own", "opp", "both", "none"}
# 4.11b: names that could carry the opponent's spread (nature, Stat Points, IVs, exact stats, max HP)
SPREAD_NAME = re.compile(r"(nature|stat_?points?|(^|_)evs?($|_)|(^|_)ivs?($|_)|spread|(^|_)stat_(hp|atk|def|spa|spd|spe)|maxhp|max_hp)")
# 4.26b: list positions that bench and move slots must not carry (the active field position a/b is allowed)
POSITION_NAME = re.compile(r"(^|_)(slot|index|idx|order|team_pos|bench_pos|move_pos|list_pos|position)($|_)")


@pytest.fixture(scope="module")
def S():
    from vespasian.encoder import schema

    return schema


@pytest.fixture(scope="module")
def sch(S):
    return S.build()


def fields(sch, group=None):
    return [f for f in sch["fields"] if group is None or f["group"] == group]


def test_committed_schema_file_equals_the_generated_one(S, sch):
    """4.7a: the committed schema.json is exactly what the code builds, and carries the version."""
    assert isinstance(S.SCHEMA_VERSION, int) and S.SCHEMA_VERSION >= 1
    assert S.load() == sch
    assert sch["schema_version"] == S.SCHEMA_VERSION


def test_schema_is_tied_to_the_dictionary(sch):
    from vespasian import dictionary

    assert sch["dictionary_sha256"] == dictionary.load().sha256


def test_every_field_has_type_range_and_version(S, sch):
    """4.7a: every field declares its group, type, range or vocabulary, side and version."""
    names = set()
    for f in sch["fields"]:
        key = (f["group"], f["name"])
        assert key not in names, f"field declared twice: {key}"
        names.add(key)
        assert f["group"] in GROUPS, f
        assert f["kind"] in KINDS, f
        assert f["side"] in SIDES, f
        assert isinstance(f["version"], int) and 1 <= f["version"] <= S.SCHEMA_VERSION, f
        if f["kind"] == "cat":
            assert f.get("vocab"), f"{f['name']}: a categorical field names its vocabulary"
        else:
            lo, hi = f["range"]
            assert math.isfinite(lo) and math.isfinite(hi) and lo < hi, f
            if f["kind"] == "flag":
                assert (lo, hi) == (0, 1), f


def test_every_board_group_is_declared(sch):
    """4.7a: the 12 Pokémon tokens, the field token, the fact tokens, each action option's inputs and team preview."""
    for g in ("mon", "move", "field", "fact", "option", "preview"):
        assert fields(sch, g), f"no {g} fields"
    assert sch["tensors"], "no tensors"


def test_every_column_of_every_tensor_is_declared_once(sch):
    """4.7a: no undeclared column; each tensor's last dimension equals its declared columns."""
    by_tensor = {}
    for f in sch["fields"]:
        by_tensor.setdefault(f["tensor"], []).append(f["column"])
    for name, cols in by_tensor.items():
        assert name in sch["tensors"], f"field in an undeclared tensor {name}"
        shape = sch["tensors"][name]["shape"]
        assert sorted(cols) == list(range(shape[-1])), f"{name}: columns {sorted(cols)} vs width {shape[-1]}"
    for name in sch["tensors"]:
        if sch["tensors"][name].get("mask"):
            continue  # masks are declared as tensors without fields
        assert name in by_tensor, f"tensor {name} has no declared fields"


def test_twelve_pokemon_tokens(sch):
    mon = [f for f in sch["fields"] if f["group"] == "mon"]
    tensors = {f["tensor"] for f in mon}
    for t in tensors:
        assert sch["tensors"][t]["shape"][0] == 12, f"{t} is not 12 tokens"


def test_every_opponent_detail_has_a_marker(sch):
    """4.11a: every opponent-detail field has a paired known/unknown marker (names any field without one)."""
    by_name = {(f["group"], f["name"]): f for f in sch["fields"]}
    missing = []
    for f in sch["fields"]:
        if not f["opp_detail"]:
            continue
        m = f.get("marker")
        mf = by_name.get((f["group"], m)) if m else None
        # schema version 2: item, ability, move and fact markers are confidences from 0 (unknown) to 1 (known)
        conf = mf and mf["kind"] == "num" and mf["range"] == [0, 1] and (f["group"], m) in CONFIDENCES
        if not mf or not (mf["kind"] == "flag" or conf) or mf["opp_detail"]:
            missing.append(f"{f['group']}.{f['name']}")
    assert missing == [], f"opponent details without a known/unknown marker: {missing}"


def test_sheet_details_are_opponent_details(sch):
    """4.11a: the opponent's species, item, ability and moves are declared as opponent details (they carry markers)."""
    need = {("mon", "species"), ("mon", "item"), ("mon", "ability"), ("move", "move")}
    have = {(f["group"], f["name"]) for f in sch["fields"] if f["opp_detail"] and f["side"] in ("opp", "both")}
    assert need <= have, f"not declared as opponent details: {need - have}"


def test_no_field_for_the_opponents_spread(sch):
    """4.11b [B2]: 0 opponent fields for nature or Stat Points (or exact stats, IVs, max HP), open or closed."""
    bad = [f"{f['group']}.{f['name']}" for f in sch["fields"]
           if f["side"] in ("opp", "both") and SPREAD_NAME.search(f["name"])]
    assert bad == [], f"fields that could carry the opponent's spread: {bad}"


def test_bench_and_move_slots_carry_no_position(sch):
    """4.26b: no list-position field on Pokémon tokens or moves (the active field position a/b is allowed)."""
    bad = [f"{f['group']}.{f['name']}" for f in sch["fields"]
           if f["group"] in ("mon", "move") and POSITION_NAME.search(f["name"]) and f["name"] != "active_pos"]
    assert bad == [], f"position fields: {bad}"


def test_name_id_columns(sch):
    """4.24: the learned name IDs (species, move, item, ability) are flagged; types are properties, not names."""
    flagged = {(f["group"], f["name"]) for f in sch["fields"] if f["name_id"]}
    for need in (("mon", "species"), ("mon", "item"), ("mon", "ability"), ("move", "move")):
        assert need in flagged, need
    for f in sch["fields"]:
        if f["name_id"]:
            assert f["kind"] == "cat" and f["vocab"] in ("species", "moves", "items", "abilities"), f
        if re.match(r"^type\d?$", f["name"]):
            assert not f["name_id"], f


def test_the_rules_flag_is_declared(sch):
    rules = [f for f in fields(sch, "field") if f["name"] == "rules"]
    assert len(rules) == 1 and rules[0]["kind"] in ("cat", "flag")
