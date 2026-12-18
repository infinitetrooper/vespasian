"""Check 6.13: the strength rating [C23]. Written before the code (vespasian/league/rating.py).

Interface:
    rating.ELO_SCALE = 400; rating.REFERENCES = (0, 5, 15); anchor V0 = 0
    rating.gap_for_rate(rate) -> 400 log10(rate / (1 - rate))
    rating.fit(results, anchor=0) -> {version: rating}
        One joint Bradley-Terry fit on the Elo scale over every stored result (gate and reference games together).
        results: [{"a": version, "b": version, "score": a's score (draws half), "games": n, "kind": "gate" |
        "reference"}]. Each version other than the anchor also gets one virtual draw against the anchor (a weak prior,
        so a version that has won or lost every game still has a finite rating). Deterministic: the same results give
        bit-identical ratings.
    rating.Ratings(path)  the run's rating store (results, references, stored ratings), saved as JSON
        .add(rows)                   store results
        .fix_reference(version)      V0, V5 and V15 become references when promoted; a fixed reference never changes
        .references -> tuple
        .refresh(promoted) -> {version: {"rating", "references": [...], "promoted": promoted}}
                                      refits every version from all stored results at a promotion and stores them
        .stored -> {version: [each stored rating, in order]}
        .save() / Ratings.load(path)
"""
from __future__ import annotations

import math
import random

import pytest

from vespasian.verify.thresholds6 import THRESHOLDS as T

M = T["6.13"]


def _exact(a, b, ra, rb, games=1000):
    """The exact expected score of a against b (Elo), rounded to the half point a real result could have."""
    p = 1.0 / (1.0 + 10 ** (-(ra - rb) / 400.0))
    return {"a": a, "b": b, "score": round(p * games * 2) / 2, "games": games, "kind": "gate"}


def test_a_60_percent_score_is_a_70_point_gap():
    from vespasian.league import rating

    assert abs(rating.gap_for_rate(0.60) - M["gap_points"]) <= M["gap_tolerance"]
    r = rating.fit([{"a": 1, "b": 0, "score": 600, "games": 1000, "kind": "gate"}])
    assert r[0] == 0.0
    assert abs((r[1] - r[0]) - M["gap_points"]) <= M["gap_tolerance"]


def test_the_order_of_10_players_of_known_strength_is_recovered():
    from vespasian.league import rating

    true = {v: 37.0 * v + (11.0 if v % 3 == 0 else 0.0) for v in range(M["players"])}
    rows = []
    for a in range(1, 10):                    # gate-like: each version against the previous best and some older ones
        for b in sorted({a - 1, max(0, a - 3), 0}):
            rows.append(_exact(a, b, true[a], true[b]))
    got = rating.fit(rows)
    assert sorted(got, key=got.get) == sorted(true, key=true.get)
    for v in true:
        assert abs((got[v] - got[0]) - (true[v] - true[0])) < 5.0, v


def test_recomputed_ratings_are_identical(tmp_path):
    from vespasian.league import rating

    rng = random.Random(5)
    rows = [{"a": a, "b": b, "score": rng.randint(300, 700) + 0.5 * rng.randint(0, 1), "games": 1000, "kind": "gate"}
            for a in range(1, 8) for b in range(a)]
    assert rating.fit(rows) == rating.fit(list(rows))
    st = rating.Ratings(tmp_path / "ratings.json")
    st.add(rows)
    st.fix_reference(0)
    first = st.refresh(promoted=7)
    st.save()
    again = rating.Ratings.load(tmp_path / "ratings.json").refresh(promoted=7)
    assert {v: x["rating"] for v, x in first.items()} == {v: x["rating"] for v, x in again.items()}


def test_a_player_who_won_every_game_still_gets_a_finite_rating():
    from vespasian.league import rating

    r = rating.fit([{"a": 1, "b": 0, "score": 1000, "games": 1000, "kind": "gate"},
                    {"a": 2, "b": 1, "score": 0, "games": 1000, "kind": "gate"}])
    assert all(math.isfinite(x) for x in r.values())
    assert r[1] > r[0] and r[1] > r[2]


def test_joint_refresh_after_a_new_reference_matches_an_independent_fit(tmp_path):
    from vespasian.league import rating

    st = rating.Ratings(tmp_path / "r.json")
    true = {v: 25.0 * v for v in range(8)}
    st.fix_reference(0)
    for v in range(1, 8):
        rows = [_exact(v, v - 1, true[v], true[v - 1])]                      # gate game vs the best
        rows += [dict(_exact(v, ref, true[v], true[ref]), kind="reference") for ref in st.references if ref != v]
        st.add(rows)
        if v in M["references"]:
            st.fix_reference(v)
        out = st.refresh(promoted=v)
        independent = rating.fit(st.results)
        assert {k: x["rating"] for k, x in out.items()} == independent
        for k, x in out.items():
            assert x["references"] == list(st.references) and x["promoted"] == v
    assert st.references == (0, 5)
    # versions rated before V5 existed were refreshed onto the same scale: their latest stored rating is the joint one
    assert st.stored[1][-1]["rating"] == rating.fit(st.results)[1]
    assert st.stored[1][0]["references"] == [0]
    assert 5 in st.stored[1][-1]["references"]


def test_references_never_change_once_fixed_even_across_a_restart(tmp_path):
    from vespasian.league import rating

    st = rating.Ratings(tmp_path / "r.json")
    st.fix_reference(0)
    st.fix_reference(5)
    st.save()
    st2 = rating.Ratings.load(tmp_path / "r.json")
    assert st2.references == (0, 5)
    st2.fix_reference(5)                      # fixing the same version again changes nothing
    assert st2.references == (0, 5)
    with pytest.raises(ValueError):
        st2.fix_reference(6)                  # only V0, V5 and V15 are references
    st2.fix_reference(15)
    st2.save()
    assert rating.Ratings.load(tmp_path / "r.json").references == (0, 5, 15)


def test_rating_results_are_validated():
    from vespasian.league import rating

    for bad in ({"a": 1, "b": 1, "score": 1, "games": 2, "kind": "gate"},
                {"a": 1, "b": 0, "score": 3, "games": 2, "kind": "gate"},
                {"a": 1, "b": 0, "score": 0.25, "games": 2, "kind": "gate"},
                {"a": 1, "b": 0, "score": 1, "games": 2, "kind": "training"}):
        with pytest.raises(ValueError):
            rating.fit([bad])
