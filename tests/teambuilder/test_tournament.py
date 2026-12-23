"""The tournament simulator (plan 5.4, 5.5) on hand-made cases. The known answers at full size are C15's in `verify`."""
from __future__ import annotations

import random

import numpy as np
import pytest

from vespasian.teambuilder import tournament as to

EVEN = np.full((4, 4), 0.5)


def test_a_best_of_three_is_two_wins():
    m = np.array([[0.5, 0.6], [0.4, 0.5]])
    s = to.set_chances(m)
    assert s[0, 1] == pytest.approx(0.648) and s[0, 1] + s[1, 0] == pytest.approx(1) and s[0, 0] == 0.5


def test_swiss_pairs_equal_records_and_avoids_rematches():
    met = {k: set() for k in range(6)}
    pairs, bye, rematches = to.pair([0, 1, 2, 3, 4, 5], met, set())
    assert pairs == [(0, 1), (2, 3), (4, 5)] and bye is None and rematches == 0
    pairs, bye, rematches = to.pair([0, 1, 2, 3, 4, 5], met, set())
    assert pairs == [(0, 2), (1, 3), (4, 5)] and rematches == 1, "4 and 5 have nobody else left"


def test_the_bye_goes_to_the_lowest_entry_without_one():
    met = {k: set() for k in range(5)}
    assert to.pair([3, 1, 4, 0, 2], met, {2})[:2] == ([(3, 1), (4, 2)], 0)


@pytest.mark.parametrize("n, rounds", [
    (2, [(1, 2)]), (5, [(1, None), (4, 5), (2, None), (3, None)]),
    (8, [(1, 8), (4, 5), (2, 7), (3, 6)]), (3, [(1, None), (2, 3)]), (1, [(1, None)])])
def test_the_bracket_by_hand(n, rounds):
    assert to.bracket(n) == rounds


def test_a_knockout_has_the_favourite_win_when_it_always_wins():
    s = np.triu(np.ones((8, 8)), 1) + np.eye(8) / 2
    assert to.knockout([3, 1, 5, 0, 2], s, list(range(8)), random.Random(1)) == 0


def test_the_field_is_equal_copies_and_a_fresh_draw_for_the_rest():
    fields = [to.make_field(100, 512, None, random.Random(k)) for k in range(5)]
    for f in fields:
        counts = np.bincount(f)
        assert len(f) == 512 and set(counts) == {5, 6} and (counts == 6).sum() == 12
    assert len({tuple(f) for f in fields}) == 5
    assert to.make_field(3, 0, [2, 0, 1], random.Random(1)) == [0, 0, 2]


def test_a_summary_adds_up_and_is_seeded():
    r = to.simulate(EVEN, n=50, field_size=32, seed=3)
    assert r == to.simulate(EVEN, n=50, field_size=32, seed=3) != to.simulate(EVEN, n=50, field_size=32, seed=4)
    assert r["n"] == 50 and r["field_size"] == 32
    assert sum(t["win"] * t["entries"] for t in r["teams"]) == pytest.approx(50)
    assert sum(t["entries"] for t in r["teams"]) == 50 * 32
    for t in r["teams"]:
        assert t["cut"] <= t["day2"] and t["win_x"] == pytest.approx(t["win"] * 32, abs=1e-3)
        assert 3 < t["day1_wins"] < 5


def test_the_better_team_does_better():
    m = np.full((4, 4), 0.5)
    m[0, 1:], m[1:, 0] = 0.8, 0.2
    t = to.simulate(m, n=200, field_size=32, seed=1)["teams"]
    assert t[0]["win_x"] > 2 and t[0]["cut_x"] > 1.5 and all(x["win_x"] < 1 for x in t[1:])


def test_worst_matchups_by_hand():
    m = np.array([[0.5, 0.3, 0.9], [0.7, 0.5, 0.2], [0.1, 0.8, 0.5]])
    won = np.array([[0, 2, 9], [8, 0, 1], [1, 9, 0]], dtype=float)
    played = np.full((3, 3), 10) - 10 * np.eye(3, dtype=int)
    w = to.worst_matchups(m, won, played)
    assert [(x["opponent"], x["p"], x["games"], x["under_35"]) for x in w] == [(1, 0.3, 10, 1), (2, 0.2, 10, 1), (0, 0.1, 10, 1)]
    assert w[0]["interval"][0] < 0.2 < w[0]["interval"][1]
    assert to.worst_matchups(m)[0] == {"opponent": 1, "p": 0.3, "under_35": 1}


def test_a_cycle_in_the_swiss_matches_the_large_field_calculation():
    """Rock, paper, scissors with 40, 40 and 20 entries. In a very large field an entry meets a random entry with its own
    record, so the share of each kind at each record can be worked out round by round. Scissors come out far ahead:
    paper knocks rock out of the top groups, and scissors then meet mostly paper there."""
    m = np.array([[0.5, 0.2, 0.8], [0.8, 0.5, 0.2], [0.2, 0.8, 0.5]])
    s = to.set_chances(m)
    groups = {(0, 0): np.array([0.4, 0.4, 0.2])}
    for r in range(11):
        after: dict = {}
        for (w, l), x in groups.items():
            if r >= 8 and l > 2:
                continue
            p = s @ (x / x.sum())
            for key, y in (((w + 1, l), x * p), ((w, l + 1), x * (1 - p))):
                after[key] = after.get(key, 0) + y
        groups = after
    want = sum(x for (w, l), x in groups.items() if l <= 2) / [0.4, 0.4, 0.2]
    assert want[2] > 5 * want[1] > 5 * want[0]
    got = [t["cut"] for t in to.simulate(m, n=60, copies=(800, 800, 400), seed=1)["teams"]]
    assert np.abs(np.array(got) - want).max() < 0.01, (got, want)
