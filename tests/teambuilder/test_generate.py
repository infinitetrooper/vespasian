"""Random teams (plan 4.3) on a made-up universe with Mega Stones and shared base species."""
from __future__ import annotations

from collections import Counter

import pytest

from vespasian.teambuilder import generate
from vespasian.teambuilder.team import team_id
from vespasian.teambuilder.universe import SyntheticUniverse, Universe, rng_for


def universe(species=12) -> Universe:
    data = SyntheticUniverse(1, species, 12, 8, 10).data
    data["species"][0]["stones"] = ["stone-a", "stone-b"]
    data["species"][1]["stones"] = ["stone-c"]
    data["species"][3]["base"] = data["species"][2]["base"]
    data["species"][4]["moves"] = data["species"][4]["moves"][:1]
    for s in data["species"][8:]:
        s["in_default_judge_pool"] = False
    return Universe(data)


def test_every_team_keeps_the_rules():
    u = universe()
    for i in range(500):
        t = generate.random_team(u, rng_for(1, "t", i))
        assert len(t["mons"]) == 6
        assert len({u.species[m["species"]]["base"] for m in t["mons"]}) == 6
        assert len({m["item"] for m in t["mons"]}) == 6
        assert sum(m["item"].startswith("stone") for m in t["mons"]) <= 1
        for m in t["mons"]:
            s = u.species[m["species"]]
            assert m["item"] in u.items or m["item"] in s["stones"]
            assert m["ability"] in s["abilities"] and m["nature"] in u.natures
            assert set(m["moves"]) <= set(s["moves"]) and len(set(m["moves"])) == len(m["moves"]) == min(4, len(s["moves"]))
            assert sum(m["sp"]) == 66 and max(m["sp"]) <= 32 and min(m["sp"]) >= 0


def test_same_seed_same_team_and_every_species_appears():
    u = universe()
    ids = [team_id(generate.random_team(u, rng_for(5, "t", i))) for i in range(200)]
    assert ids == [team_id(generate.random_team(u, rng_for(5, "t", i))) for i in range(200)]
    assert len(set(ids)) == 200
    seen = Counter(m["species"] for i in range(200) for m in generate.random_team(u, rng_for(5, "t", i))["mons"])
    assert set(seen) == set(u.species)


def test_a_stone_holder_takes_its_stone_about_half_the_time():
    u = universe()
    held = [generate.random_mon(u, rng_for(2, "m", i), "s001", set())["item"] for i in range(2000)]
    assert 0.45 < sum(x == "stone-c" for x in held) / 2000 < 0.55
    taken = [generate.random_mon(u, rng_for(2, "m", i), "s001", {"stone-a"})["item"] for i in range(200)]
    assert not any(x.startswith("stone") for x in taken), "one stone per random team"


def test_the_pool_filter():
    u = universe()
    for i in range(100):
        assert u.outside(generate.random_team(u, rng_for(3, "t", i), pool="judge")) == 0


def test_fill_redraws_invalid_and_seen_teams_and_counts_them():
    u = universe()
    bad = team_id(generate.random_team(u, rng_for(4, "t", 1)))
    dup = team_id(generate.random_team(u, rng_for(4, "t", 2)))

    def validate(teams):
        return [{"ok": team_id(t) != bad, "problems": ["no"] if team_id(t) == bad else [], "packed": "x"} for t in teams]

    seen = {dup}
    rows, redrawn = generate.fill(10, lambda i: (generate.random_team(u, rng_for(4, "t", i)), {"i": i}), validate, seen)
    assert redrawn == {"invalid": 1, "repeated": 1}
    assert [r.origin["i"] for r in rows] == [0, 3, 4, 5, 6, 7, 8, 9, 10, 11]
    assert all(r.id in seen and r.packed == "x" for r in rows)


def test_fill_gives_up_when_nothing_new_can_be_drawn():
    u = universe()
    t = generate.random_team(u, rng_for(1, "t", 0))
    with pytest.raises(RuntimeError, match="only 1 of 2"):
        generate.fill(2, lambda i: (t, {}), generate.accept_all, set())
