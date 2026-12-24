"""Team identity and merge keys, and the legal list's Python side (plan 3.3, 3.4; check C5)."""
from __future__ import annotations

import copy
import json
import random

import pytest

from vespasian.teambuilder import team as tm
from vespasian.teambuilder.universe import SyntheticUniverse, Universe


def mon(species, item="i1", ability="a0", moves=("m1", "m2", "m3", "m4"), nature="n1", sp=(32, 0, 0, 32, 0, 2)):
    return {"species": species, "item": item, "ability": ability, "moves": list(moves), "nature": nature, "sp": list(sp)}


def team():
    return {"mons": [mon(f"s{i}", item=f"i{i}") for i in range(6)]}


def test_canonical_sorts_and_keeps_only_the_team_fields():
    t = team()
    t["mons"].reverse()
    t["mons"][0]["moves"].reverse()
    t["mons"][0]["note"] = "x"
    before = copy.deepcopy(t)
    c = tm.canonical(t)
    assert t == before, "the input is not changed"
    assert c == team()
    assert tm.canonical(c) == c


def test_id_ignores_order_and_is_the_hash_of_the_canonical_json():
    import hashlib
    t = team()
    shuffled = copy.deepcopy(t)
    random.Random(1).shuffle(shuffled["mons"])
    random.Random(2).shuffle(shuffled["mons"][0]["moves"])
    assert tm.team_id(shuffled) == tm.team_id(t)
    text = json.dumps(tm.canonical(t), sort_keys=True, separators=(",", ":"))
    assert tm.team_id(t) == hashlib.sha256(text.encode()).hexdigest()[:16]


@pytest.mark.parametrize("field,value,same", [
    ("nature", "n2", {"stats", "items", "moves", "six"}),
    ("sp", [31, 1, 0, 32, 0, 2], {"stats", "items", "moves", "six"}),
    ("item", "i9", {"items", "moves", "six"}),
    ("moves", ["m1", "m2", "m3", "m9"], {"moves", "six"}),
    ("ability", "a1", {"six"}),
    ("species", "s9", set()),
])
def test_what_each_level_calls_the_same_team(field, value, same):
    a, b = team(), team()
    b["mons"][2][field] = value
    assert tm.team_id(a) != tm.team_id(b)
    assert {lv for lv in tm.LEVELS if tm.merge_key(a, lv) == tm.merge_key(b, lv)} == same


def test_an_unknown_level_is_refused():
    with pytest.raises(ValueError, match="species"):
        tm.merge_key(team(), "species")


def test_synthetic_universe_is_seeded_and_shaped_like_the_real_one():
    u = SyntheticUniverse(3, n_species=24, n_moves=12, learn=8, n_items=8)
    v = SyntheticUniverse(3, n_species=24, n_moves=12, learn=8, n_items=8)
    assert u.data == v.data and u.sha256 == v.sha256
    assert SyntheticUniverse(4, 24, 12, 8, 8).sha256 != u.sha256
    assert len(u.species) == 24 and len(u.items) == 8 and len(u.natures) == 25
    assert all(len(s["moves"]) == 8 for s in u.species.values())


def test_judge_pool_settings():
    data = SyntheticUniverse(1, 8, 12, 8, 8).data
    for i, s in enumerate(data["species"]):
        s["in_default_judge_pool"] = i < 7
    u = Universe(data)
    assert len(u.ids("judge")) == 7 and len(u.ids("all")) == 8
    t = {"mons": [mon(s["id"]) for s in data["species"][2:]]}
    assert u.outside(t) == 1
    assert Universe(data, judge_pool="all").outside(t) == 0


def test_judge_pool_from_a_file(tmp_path):
    data = SyntheticUniverse(1, 8, 12, 8, 8).data
    f = tmp_path / "pool.txt"
    f.write_text("\n".join(s["name"] for s in data["species"][:3]) + "\n")
    assert Universe(data, judge_pool=str(f)).ids("judge") == sorted(s["id"] for s in data["species"][:3])
    f.write_text("nobody\n")
    with pytest.raises(ValueError, match="nobody"):
        Universe(data, judge_pool=str(f))
