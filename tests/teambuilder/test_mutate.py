"""The mutation operators (plan 4.4): each changes one Pokemon, and only in the fields it may change."""
from __future__ import annotations

from collections import Counter

import pytest

from vespasian.teambuilder import mutate as mu
from vespasian.teambuilder.generate import random_team
from vespasian.teambuilder.team import canonical, merge_key
from vespasian.teambuilder.universe import rng_for
from tests.teambuilder.test_generate import universe

U = universe(20)
DONORS = [random_team(U, rng_for(9, "donor", i)) for i in range(50)]


def children(op, n=400):
    for i in range(n):
        parent = random_team(U, rng_for(7, "parent", i))
        child, how = mu.mutate(parent, U, rng_for(8, op, i), DONORS, op=op)
        yield parent, child, how


@pytest.mark.parametrize("op", list(mu.SHARES))
def test_an_operator_changes_only_its_own_fields(op):
    changed = 0
    for parent, child, how in children(op):
        assert how["op"] == op and child == canonical(child)
        assert mu.violations(parent, child, how, DONORS) == []
        assert len({U.species[m["species"]]["base"] for m in child["mons"]}) == 6
        assert len({m["item"] for m in child["mons"]}) == 6
        for m in child["mons"]:
            s = U.species[m["species"]]
            assert set(m["moves"]) <= set(s["moves"]) and m["ability"] in s["abilities"]
            assert m["item"] in U.items or m["item"] in s["stones"]
            assert sum(m["sp"]) == 66 and max(m["sp"]) <= 32 and min(m["sp"]) >= 0
        changed += child != parent
    assert changed > 300, "a child equal to its parent is rare: only when the Pokemon has nothing else to take"


def test_the_checker_sees_a_change_it_should_not_allow():
    parent = random_team(U, rng_for(7, "parent", 0))
    child = canonical(parent)
    child["mons"][2]["nature"] = next(n for n in U.natures if n != child["mons"][2]["nature"])
    how = {"op": "move", "slot": 2, "donor": None}
    assert mu.violations(parent, child, how, DONORS)
    assert mu.violations(parent, child, {**how, "op": "stats"}, DONORS) == []
    assert mu.violations(parent, child, {**how, "op": "stats", "slot": 3}, DONORS)


def test_a_stats_change_keeps_the_stats_key():
    for parent, child, _ in children("stats"):
        assert merge_key(parent, "stats") == merge_key(child, "stats")


def test_an_item_change_can_reach_the_pokemons_own_stone():
    got = {m["item"] for _, child, _ in children("item", 2000) for m in child["mons"]}
    assert {"stone-a", "stone-b", "stone-c"} <= got


def test_shares_are_the_plans():
    n = 5000
    parent = DONORS[0]
    got = Counter(mu.mutate(parent, U, rng_for(1, "share", i), DONORS)[1]["op"] for i in range(n))
    assert mu.SHARES == {"stats": 0.30, "move": 0.20, "item": 0.15, "ability": 0.05, "species": 0.10, "import": 0.20}
    for op, share in mu.SHARES.items():
        assert abs(got[op] / n - share) < 0.025, op


def test_the_pool_filter_holds_for_new_species():
    parent = random_team(U, rng_for(7, "parent", 0), pool="judge")
    for i in range(200):
        assert U.outside(mu.mutate(parent, U, rng_for(3, "p", i), DONORS, op="species", pool="judge")[0]) == 0
