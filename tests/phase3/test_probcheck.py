"""Checks 3.10b and 3.16b (written before the code): the independently written probability recompute.

vespasian/calc/probcheck.py (written separately from the Rust code; it is the "independently written script"
of 3.16b and works only from reference values):
    statements(rolls_by_bucket: dict[b, list[int]], hp: int) -> {"certain_ko": {b: bool}, "possible_ko": {b: bool}}
        certain_ko: the lowest roll >= hp; possible_ko: the highest roll >= hp
    faster(my_speed: int, their_speed_by_bucket: dict[b, int], trick_room: bool) -> {b: bool}
        strictly faster (slower under Trick Room); an exact tie is neither faster nor slower
    probability(weights: dict[b, float], remaining: set[b], holds: dict[b, bool]) -> float
        = sum of weights of remaining buckets where the statement holds / sum of weights of remaining buckets;
        raises ValueError if nothing remains (the caller resets to the prior first)
    narrow(remaining: set[b], consistent: dict[b, list[bool]], prior: set[b]) -> (set[b], reset: bool)
        keeps a bucket if ANY of its member spreads is consistent with the observation (a bucket is ruled out
        only when every member is contradicted); if nothing is left, returns (prior, True)
"""
from __future__ import annotations

import math

import pytest


def test_statements_from_rolls():
    from vespasian.calc.probcheck import statements

    rolls = {"a": list(range(80, 96)), "b": list(range(100, 116)), "c": list(range(90, 106))}
    s = statements(rolls, hp=100)
    assert s["certain_ko"] == {"a": False, "b": True, "c": False}
    assert s["possible_ko"] == {"a": False, "b": True, "c": True}


def test_faster_with_ties_and_trick_room():
    from vespasian.calc.probcheck import faster

    their = {"a": 100, "b": 120, "c": 140}
    assert faster(120, their, trick_room=False) == {"a": True, "b": False, "c": False}
    assert faster(120, their, trick_room=True) == {"a": False, "b": False, "c": True}


def test_probability_over_remaining_buckets():
    from vespasian.calc.probcheck import probability

    w = {"a": 0.5, "b": 0.3, "c": 0.2}
    holds = {"a": True, "b": False, "c": True}
    assert math.isclose(probability(w, {"a", "b", "c"}, holds), 0.7, abs_tol=1e-12)
    assert math.isclose(probability(w, {"b", "c"}, holds), 0.4, abs_tol=1e-12)
    assert probability(w, {"b"}, holds) == 0.0
    assert probability(w, {"a", "c"}, holds) == 1.0
    with pytest.raises(ValueError):
        probability(w, set(), holds)


def test_narrowing_keeps_a_bucket_while_any_member_fits_and_resets_when_none_do():
    from vespasian.calc.probcheck import narrow

    prior = {"a", "b", "c"}
    kept, reset = narrow(prior, {"a": [False, True], "b": [False, False], "c": [True]}, prior)
    assert kept == {"a", "c"} and reset is False
    kept, reset = narrow({"b"}, {"a": [True], "b": [False, False], "c": [True]}, prior)
    assert kept == prior and reset is True
