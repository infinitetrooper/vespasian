"""Checks 6.7 (plateau), 6.10 (step-down) and 6.11 (rollback rule), fed scripted gate outcomes [A9, C21, C22].
Written before the code (vespasian/league/state.py).

Interface:
    state.LeagueState.new(lr, entropy_coef) -> LeagueState
    st.on_gate(outcome) -> list of actions, in this order when several apply: "promote", "stepdown", "rollback", "stop"
        outcome = {"check": n, "promoted": bool, "best_score": s, "best_games": g, "failed_rule": None | str}
        (best_score / best_games: the challenger's score against the current best; draws half)
    st.consecutive_failures, st.stepdowns, st.lr, st.entropy_coef, st.below45_streak, st.rollbacks, st.promotions,
    st.checks, st.stopped (None | "plateau"), st.history (one entry per check)
    st.continue_after_plateau(reason) -> resets the failed-check count, clears `stopped`, logs a new segment
    st.stamp() -> dict stamped into every checkpoint: stepdowns, lr, entropy_coef, consecutive_failures,
        below45_streak, rollbacks, checks, promotions, stopped
    st.save(path) (atomic) / state.LeagueState.load(path); st.to_json() / LeagueState.from_json(d)
    on_gate while stopped raises state.Halted.
"""
from __future__ import annotations

import json

import pytest

LR, ENT = 3e-4, 0.01


def _fail(check, score=500.0):
    return {"check": check, "promoted": False, "best_score": score, "best_games": 1000, "failed_rule": "best"}


def _pass(check):
    return {"check": check, "promoted": True, "best_score": 600.0, "best_games": 1000, "failed_rule": None}


def _new():
    from vespasian.league.state import LeagueState

    return LeagueState.new(lr=LR, entropy_coef=ENT)


# ---- 6.7 plateau ------------------------------------------------------------------------------------------------
def test_stops_after_exactly_12_consecutive_failures():
    st = _new()
    for c in range(1, 12):
        acts = st.on_gate(_fail(c))
        assert "stop" not in acts, c
        assert st.stopped is None
    acts = st.on_gate(_fail(12))
    assert "stop" in acts and st.stopped == "plateau"
    assert st.consecutive_failures == 12


def test_promotion_resets_the_count():
    st = _new()
    for c in range(1, 12):
        st.on_gate(_fail(c))
    assert st.on_gate(_pass(12)) == ["promote"]
    assert st.consecutive_failures == 0 and st.promotions == 1
    for c in range(13, 24):
        assert "stop" not in st.on_gate(_fail(c))
    assert "stop" in st.on_gate(_fail(24))


def test_rollbacks_and_stepdowns_do_not_reset_the_count():
    st = _new()
    for c in range(1, 13):
        acts = st.on_gate(_fail(c, score=400.0))     # every check below 45%: rollbacks from the 2nd on
    assert st.rollbacks >= 1 and st.stepdowns == 1
    assert "stop" in acts and st.consecutive_failures == 12


def test_the_count_survives_a_restart(tmp_path):
    from vespasian.league.state import LeagueState

    st = _new()
    for c in range(1, 8):
        st.on_gate(_fail(c))
    p = tmp_path / "league-state.json"
    st.save(p)
    st2 = LeagueState.load(p)
    assert st2.to_json() == st.to_json()
    assert st2.consecutive_failures == 7 and st2.stepdowns == 1 and st2.lr == LR / 2
    for c in range(8, 12):
        assert "stop" not in st2.on_gate(_fail(c))
    assert "stop" in st2.on_gate(_fail(12))
    json.loads(p.read_text())                        # plain JSON on disk


def test_a_stopped_run_refuses_more_checks_until_continued():
    from vespasian.league.state import Halted

    st = _new()
    for c in range(1, 13):
        st.on_gate(_fail(c))
    with pytest.raises(Halted):
        st.on_gate(_fail(13))
    st.continue_after_plateau("user asked to continue")
    assert st.stopped is None and st.consecutive_failures == 0
    assert st.stepdowns == 1                           # continuing resets the count, not the step-down level
    assert st.on_gate(_fail(13)) == []


# ---- 6.10 step-down ----------------------------------------------------------------------------------------------
def test_stepdown_exactly_at_the_6th_failure_and_nothing_more_until_12():
    st = _new()
    for c in range(1, 6):
        assert st.on_gate(_fail(c)) == [], c
        assert (st.lr, st.entropy_coef, st.stepdowns) == (LR, ENT, 0)
    assert st.on_gate(_fail(6)) == ["stepdown"]
    assert st.lr == LR * 0.5 and st.entropy_coef == ENT * 0.5 and st.stepdowns == 1
    for c in range(7, 12):
        assert st.on_gate(_fail(c)) == [], c
        assert (st.lr, st.entropy_coef, st.stepdowns) == (LR * 0.5, ENT * 0.5, 1)
    assert st.on_gate(_fail(12)) == ["stop"]


def test_a_later_streak_of_6_steps_down_again_and_never_a_4th_time():
    st = _new()
    c = 0
    for streak in range(5):
        for _ in range(6):
            c += 1
            st.on_gate(_fail(c))
        c += 1
        st.on_gate(_pass(c))
    assert st.stepdowns == 3
    assert st.lr == LR / 8 and st.entropy_coef == ENT / 8
    assert [h.get("stepdown") for h in st.history].count(True) == 3


def test_stepdown_level_and_values_survive_a_restart_and_are_stamped(tmp_path):
    from vespasian.league.state import LeagueState

    st = _new()
    for c in range(1, 7):
        st.on_gate(_fail(c))
    s = st.stamp()
    for k in ("stepdowns", "lr", "entropy_coef", "consecutive_failures", "below45_streak", "rollbacks"):
        assert k in s, k
    assert s["stepdowns"] == 1 and s["lr"] == LR / 2 and s["entropy_coef"] == ENT / 2
    st.save(tmp_path / "s.json")
    st2 = LeagueState.load(tmp_path / "s.json")
    assert st2.stamp() == s


# ---- 6.11 rollback rule -----------------------------------------------------------------------------------------
def test_two_consecutive_checks_below_45_roll_back():
    st = _new()
    assert "rollback" not in st.on_gate(_fail(1, score=449.5))
    assert "rollback" in st.on_gate(_fail(2, score=300.0))
    assert st.rollbacks == 1


def test_one_below_45_or_two_not_consecutive_do_not_roll_back():
    st = _new()
    assert "rollback" not in st.on_gate(_fail(1, score=440.0))
    assert "rollback" not in st.on_gate(_fail(2, score=500.0))
    assert "rollback" not in st.on_gate(_fail(3, score=440.0))
    assert "rollback" not in st.on_gate(_pass(4))
    assert "rollback" not in st.on_gate(_fail(5, score=440.0))
    assert st.rollbacks == 0


def test_exactly_45_percent_is_not_below():
    st = _new()
    st.on_gate(_fail(1, score=450.0))
    assert "rollback" not in st.on_gate(_fail(2, score=450.0))
    assert st.below45_streak == 0
    st.on_gate(_fail(3, score=449.5))
    assert st.below45_streak == 1


def test_rollback_checks_count_as_failures_and_reset_nothing():
    st = _new()
    for c in range(1, 6):
        st.on_gate(_fail(c, score=500.0))
    acts = st.on_gate(_fail(6, score=400.0))            # 6th failure, first below 45%
    assert acts == ["stepdown"]
    acts = st.on_gate(_fail(7, score=400.0))            # 7th failure, second below 45% in a row
    assert acts == ["rollback"]
    assert st.consecutive_failures == 7 and st.stepdowns == 1 and st.lr == LR / 2
    assert st.below45_streak == 2                         # the rollback resets no count (plan, 6.11)


def test_stepdown_and_rollback_in_the_same_check_keep_their_order():
    st = _new()
    for c in range(1, 5):
        st.on_gate(_fail(c, score=500.0))
    st.on_gate(_fail(5, score=400.0))
    assert st.on_gate(_fail(6, score=400.0)) == ["stepdown", "rollback"]


def test_rollback_on_the_12th_failure_comes_before_the_stop():
    st = _new()
    for c in range(1, 11):
        st.on_gate(_fail(c, score=500.0))
    st.on_gate(_fail(11, score=400.0))
    assert st.on_gate(_fail(12, score=400.0)) == ["rollback", "stop"]


def test_history_records_each_check_with_its_rule():
    st = _new()
    st.on_gate(_fail(1))
    st.on_gate({"check": 2, "promoted": False, "best_score": 700.0, "best_games": 1000, "failed_rule": "older:3"})
    st.on_gate(_pass(3))
    assert [h["check"] for h in st.history] == [1, 2, 3]
    assert [h["failed_rule"] for h in st.history] == ["best", "older:3", None]
    assert st.checks == 3


def test_outcomes_out_of_order_are_refused():
    st = _new()
    st.on_gate(_fail(1))
    with pytest.raises(ValueError):
        st.on_gate(_fail(1))
    with pytest.raises(ValueError):
        st.on_gate({"check": 2, "promoted": True, "best_score": 500.0, "best_games": 1000, "failed_rule": None})
