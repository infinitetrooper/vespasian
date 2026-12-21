"""Checks 6.7 (plateau), 6.10 (no step-down; user decision 2026-12-22) and 6.11 (rollback rule), fed scripted gate
outcomes [A9, C22]. Written before the code (vespasian/league/state.py).

Interface:
    state.LeagueState.new() -> LeagueState (it holds no learning rate and no entropy bonus: 6.10)
    st.on_gate(outcome) -> list of actions, in this order when several apply: "promote", "rollback", "stop"
        outcome = {"check": n, "promoted": bool, "best_score": s, "best_games": g, "failed_rule": None | str}
        (best_score / best_games: the challenger's score against the current best; draws half)
    st.consecutive_failures, st.below45_streak, st.rollbacks, st.promotions, st.checks, st.stopped (None | "plateau"), st.history (one entry per check)
    st.continue_after_plateau(reason) -> resets the failed-check count, clears `stopped`, logs a new segment
    st.stamp() -> dict stamped into every checkpoint: consecutive_failures, below45_streak, rollbacks, checks, promotions, stopped
    st.save(path) (atomic) / state.LeagueState.load(path); st.to_json() / LeagueState.from_json(d)
    on_gate while stopped raises state.Halted.
"""
from __future__ import annotations

import json

import pytest


def _fail(check, score=500.0):
    return {"check": check, "promoted": False, "best_score": score, "best_games": 1000, "failed_rule": "best"}


def _pass(check):
    return {"check": check, "promoted": True, "best_score": 600.0, "best_games": 1000, "failed_rule": None}


def _new():
    from vespasian.league.state import LeagueState

    return LeagueState.new()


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


def test_rollbacks_do_not_reset_the_count():
    st = _new()
    for c in range(1, 13):
        acts = st.on_gate(_fail(c, score=400.0))     # every check below 45%: rollbacks from the 2nd on
    assert st.rollbacks >= 1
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
    assert st2.consecutive_failures == 7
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
    assert st.on_gate(_fail(13)) == []


# ---- 6.10 no step-down (user decision 2026-12-22: the adaptive rule alone changes the learning rate) ---------------
def test_failed_checks_ask_for_nothing_until_the_12th():
    st = _new()
    for c in range(1, 12):
        assert st.on_gate(_fail(c)) == [], c
    assert st.on_gate(_fail(12)) == ["stop"]


def test_later_streaks_of_failures_ask_for_nothing_either():
    st = _new()
    c = 0
    for _streak in range(5):
        for _ in range(11):
            c += 1
            assert st.on_gate(_fail(c)) == []
        c += 1
        assert st.on_gate(_pass(c)) == ["promote"]


def test_the_state_machine_holds_no_training_setting():
    """No learning rate, entropy bonus or step-down count in the state, its stamp or its history: the rate lives in the
    optimiser state only, so nothing here can overwrite it."""
    st = _new()
    for c in range(1, 8):
        st.on_gate(_fail(c))
    for d in (st.to_json(), st.stamp(), *st.history):
        assert not [k for k in d if "lr" in k or "entropy" in k or "stepdown" in k], sorted(d)


def test_the_stamp_survives_a_restart(tmp_path):
    from vespasian.league.state import LeagueState

    st = _new()
    for c in range(1, 7):
        st.on_gate(_fail(c))
    s = st.stamp()
    for k in ("consecutive_failures", "below45_streak", "rollbacks", "checks", "promotions", "stopped"):
        assert k in s, k
    st.save(tmp_path / "s.json")
    assert LeagueState.load(tmp_path / "s.json").stamp() == s


def test_a_state_saved_with_the_step_down_is_refused_with_a_clear_message():
    from vespasian.league.state import LeagueState

    d = dict(_new().to_json(), format="vespasian-league-state-v1", lr0=3e-4, entropy0=0.01, lr=1.5e-4,
             entropy_coef=0.005, stepdowns=1)
    with pytest.raises(ValueError, match="step-down.*new run folder"):
        LeagueState.from_json(d)
    with pytest.raises(ValueError, match="stepdowns"):              # the fields under the new format name: refused too
        LeagueState.from_json(dict(_new().to_json(), stepdowns=1))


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
    assert acts == []                                     # nothing else happens at the 6th failure (6.10)
    acts = st.on_gate(_fail(7, score=400.0))            # 7th failure, second below 45% in a row
    assert acts == ["rollback"]
    assert st.consecutive_failures == 7
    assert st.below45_streak == 2                         # the rollback resets no count (plan, 6.11)


def test_a_rollback_on_the_6th_failure_is_the_only_action():
    st = _new()
    for c in range(1, 5):
        st.on_gate(_fail(c, score=500.0))
    st.on_gate(_fail(5, score=400.0))
    assert st.on_gate(_fail(6, score=400.0)) == ["rollback"]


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
