"""Check 6.1: the gate rule is implemented exactly [A7, C4]. Written before the code (vespasian/league/gate.py).

Interface (docs/verification/phase-6.md, "Code layout"):
    gate.score(results) -> float                 1 win, 0 loss, 0.5 draw (ties and 150-turn caps); anything else refused
    gate.passes_best(score, games) -> bool       score / games >= 55%, compared exactly
    gate.passes_older(score, games) -> bool      score / games not below 45% (exactly 45% passes)
    gate.select_older(league, best) -> list      A7: all older versions if at most 10, else 5 newest + 5 spread
    gate.validate_pairs(schedule, pairs=500)     raises gate.ScheduleError unless the check is 500 team-swapped pairs
    gate.run_check(check, best, league, schedule, play, pause, resume) -> dict
"""
from __future__ import annotations

import copy

import pytest

from vespasian.verify.thresholds6 import THRESHOLDS as T


def _results(wins: int, draws: int, games: int = 1000) -> list:
    return [1] * wins + [0.5] * draws + [0] * (games - wins - draws)


# ---- boundaries over 1,000 games -----------------------------------------------------------------------------
def test_best_boundary_549_5_fails_550_passes():
    from vespasian.league import gate

    assert gate.passes_best(550, 1000) is True
    assert gate.passes_best(549.5, 1000) is False
    assert gate.passes_best(gate.score(_results(550, 0)), 1000) is True
    assert gate.passes_best(gate.score(_results(549, 1)), 1000) is False      # 549.5
    assert gate.passes_best(gate.score(_results(500, 100)), 1000) is True     # draws count half: 550
    assert gate.passes_best(gate.score(_results(499, 101)), 1000) is False    # 549.5


def test_older_boundary_449_5_fails_450_passes():
    from vespasian.league import gate

    assert gate.passes_older(450, 1000) is True       # exactly 45% is not "below"
    assert gate.passes_older(449.5, 1000) is False
    assert gate.passes_older(gate.score(_results(400, 100)), 1000) is True    # 450
    assert gate.passes_older(gate.score(_results(399, 101)), 1000) is False   # 449.5


def test_draws_count_half_and_bad_results_are_refused():
    from vespasian.league import gate

    assert gate.score([1, 0, 0.5, 0.5]) == 2.0
    assert gate.score(_results(0, 1000)) == 500.0
    for bad in ([2], [-1], [0.25], [True], ["1"], [None]):
        with pytest.raises(ValueError):
            gate.score(bad)


def test_rates_are_compared_exactly_at_other_game_counts():
    from vespasian.league import gate

    # 11 of 20 = 55% exactly passes; 9 of 20 = 45% exactly is not below
    assert gate.passes_best(11, 20) and not gate.passes_best(10.5, 20)
    assert gate.passes_older(9, 20) and not gate.passes_older(8.5, 20)
    with pytest.raises(ValueError):
        gate.passes_best(1, 0)


# ---- A7 opponent selection for league sizes 1, 2, 11 and 40 ------------------------------------------------------
@pytest.mark.parametrize("size,expected", [
    (1, []),
    (2, [0]),
    (11, list(range(10))),
    (40, [0, 8, 17, 25, 33, 34, 35, 36, 37, 38]),
])
def test_older_selection_follows_a7(size, expected):
    from vespasian.league import gate

    league = list(range(size))
    best = league[-1]
    got = gate.select_older(league, best)
    assert got == expected
    assert best not in got
    assert len(got) <= T["6.1"]["max_older"]
    assert len(set(got)) == len(got)


def test_selection_rules_hold_for_every_size_up_to_200():
    from vespasian.league import gate

    for size in range(1, 201):
        league = list(range(size))
        got = gate.select_older(league, size - 1)
        older = league[:-1]
        assert got == sorted(got)
        if len(older) <= 10:
            assert got == older
        else:
            assert len(got) == 10
            assert got[-5:] == older[-5:]                # the 5 newest
            assert got[0] == 0                           # spread through history starts at the oldest
            assert all(v in older[:-5] for v in got[:5])


# ---- every check is 500 team-swapped pairs ---------------------------------------------------------------------------
def _gate_schedule(check=1):
    from vespasian.league import schedule

    return schedule.schedule(123456789, "gate", check)


def test_a_gate_schedule_is_500_team_swapped_pairs():
    from vespasian.league import gate

    sched = _gate_schedule()
    assert len(sched) == T["6.1"]["games"]
    gate.validate_pairs(sched, pairs=T["6.1"]["pairs"])          # does not raise
    by_pair = {}
    for g in sched:
        by_pair.setdefault(g["pair"], []).append(g)
    assert len(by_pair) == 500
    for k, (g0, g1) in sorted(by_pair.items()):
        assert (g0["half"], g1["half"]) == (0, 1)
        assert g0["team_seed"]["A"] == g1["team_seed"]["B"] and g0["team_seed"]["B"] == g1["team_seed"]["A"]
        assert g0["seat_of"] == g1["seat_of"]                    # A keeps its seat within a pair (Phase 2 reading)
        assert g0["seat_of"]["A"] == ("p1" if k % 2 == 0 else "p2")   # and alternates from pair to pair
    assert sum(1 for g in sched if g["seat_of"]["A"] == "p1") == 500


@pytest.mark.parametrize("corrupt", ["drop_game", "unswapped", "same_seat_twice", "dup_battle_seed", "three_halves"])
def test_validate_pairs_rejects_broken_schedules(corrupt):
    from vespasian.league import gate

    sched = copy.deepcopy(_gate_schedule())
    if corrupt == "drop_game":
        sched.pop()
    elif corrupt == "unswapped":
        sched[1]["team_seed"] = dict(sched[0]["team_seed"])
    elif corrupt == "same_seat_twice":
        for g in sched:
            if g["pair"] == 1:
                g["seat_of"] = {"A": "p1", "B": "p2"}
    elif corrupt == "dup_battle_seed":
        sched[5]["battle_seed"] = sched[4]["battle_seed"]
    elif corrupt == "three_halves":
        extra = dict(sched[0])
        sched[-1] = extra
    with pytest.raises(gate.ScheduleError):
        gate.validate_pairs(sched, pairs=500)


# ---- one check: order, older only after the best passes, training paused, trimmed sampling --------------------------
class FakePlay:
    """Plays a schedule against `opponent`; returns the challenger's per-game scores so its total is set by `totals`."""

    def __init__(self, totals: dict, log: list):
        self.totals, self.log = totals, log

    def __call__(self, opponent, schedule, sampling):
        self.log.append(("play", opponent, sampling, len(schedule)))
        total = self.totals[opponent]
        wins = int(total)
        draws = 1 if total != wins else 0
        return _results(wins, draws, len(schedule))


def _run(totals, league, best, log):
    from vespasian.league import gate

    return gate.run_check(check=7, best=best, league=league, schedule=_gate_schedule(7),
                          play=FakePlay(totals, log), pause=lambda: log.append(("pause",)),
                          resume=lambda: log.append(("resume",)))


def test_older_versions_are_not_played_when_the_best_check_fails():
    log: list = []
    r = _run({4: 549.5}, league=[0, 1, 2, 3, 4], best=4, log=log)
    assert r["promoted"] is False
    assert r["vs_best"]["passed"] is False and r["vs_best"]["score"] == 549.5 and r["vs_best"]["games"] == 1000
    assert r["vs_older"] == []
    assert r["failed_rule"] == "best"
    assert [x for x in log if x[0] == "play"] == [("play", 4, "trimmed", 1000)]
    assert log[0] == ("pause",) and log[-1] == ("resume",)


def test_a_passing_check_plays_every_selected_older_version_and_promotes():
    log: list = []
    totals = {4: 550, 0: 450, 1: 600, 2: 451, 3: 999}
    r = _run(totals, league=[0, 1, 2, 3, 4], best=4, log=log)
    assert r["promoted"] is True and r["failed_rule"] is None
    assert [o["opponent"] for o in r["vs_older"]] == [0, 1, 2, 3]
    assert all(o["passed"] for o in r["vs_older"])
    plays = [x for x in log if x[0] == "play"]
    assert plays[0][1] == 4 and {p[1] for p in plays[1:]} == {0, 1, 2, 3}
    assert all(p[2] == "trimmed" for p in plays)                  # both sides trimmed [C4]
    assert log[0] == ("pause",) and log[-1] == ("resume",)        # training paused for the whole check


def test_one_older_version_below_45_blocks_promotion_and_names_the_rule():
    log: list = []
    totals = {4: 700, 0: 600, 1: 449.5, 2: 600, 3: 600}
    r = _run(totals, league=[0, 1, 2, 3, 4], best=4, log=log)
    assert r["promoted"] is False
    assert r["failed_rule"] == "older:1"
    assert len(r["vs_older"]) == 4                                  # every selected older version is still played


def test_training_resumes_even_if_play_fails():
    from vespasian.league import gate

    log: list = []

    def boom(opponent, schedule, sampling):
        raise RuntimeError("engine died")

    with pytest.raises(RuntimeError):
        gate.run_check(check=1, best=0, league=[0], schedule=_gate_schedule(1), play=boom,
                       pause=lambda: log.append("pause"), resume=lambda: log.append("resume"))
    assert log == ["pause", "resume"]


def test_run_check_refuses_a_schedule_that_is_not_500_pairs():
    from vespasian.league import gate

    with pytest.raises(gate.ScheduleError):
        gate.run_check(check=1, best=0, league=[0], schedule=_gate_schedule(1)[:-2],
                       play=FakePlay({0: 600}, []), pause=lambda: None, resume=lambda: None)
