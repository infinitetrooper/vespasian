"""Every Phase 1 pass mark lives in vespasian/verify/thresholds.py and equals the plan's.

A change to a pass mark must fail this test: thresholds are never loosened (standing rule).
"""
from __future__ import annotations

PLAN = {
    "1.1a": {"games": 10_000, "finished_fraction": 1.0, "crashes": 0, "hangs": 0, "invalid": 0},
    "1.1c": {"games": 10_000, "format_id": "gen9championsvgc2026regmd"},
    "1.1d": {"games": 20, "finished": 20},
    "1.2a": {"decisions": 50_000, "invalid": 0},
    "1.2b": {"points": 5_000, "match_fraction": 1.0},
    "1.2c": {"scenarios": 12},
    "1.2d": {"pairs": 200, "identical_fraction": 1.0},
    "1.3a": {"games": 1_000, "nature_absent_fraction": 1.0},
    "1.3b": {"pairs": 200, "identical_fraction": 1.0},
    "1.3c": {"games": 1_000, "match_fraction": 1.0},
    "1.4a": {"games": 200, "identical": 200},
    "1.5a": {"round_trips": 1_000_000, "lost": 0, "duplicated": 0, "crosswired": 0},
    "1.5b": {"trials": 10, "passed": 10, "resume_within_s": 10},
    "1.6a": {"draws_per_state": 10_000, "p_min": 0.01},
    "1.6b": {"positions": 20, "correct": 20},
    "1.6c": {"hidden_pairs": 200, "identical": 200},
    "1.6d": {"games": 1_000, "center": 0.50, "tolerance": 0.04},
    "1.6e": {"games": 1_000, "min_rate": 0.80},
    "1.6f": {"half_tolerance": 0.04},
    "1.7a": {"minutes": 20, "min_rate": 4079.6, "s0": 5828, "fraction_of_s0": 0.70},
    "1.7b": {"window_minutes": 15, "max_growth": 0.05},
    "1.7c": {"env_log_every_s": 60},
    "1.8a": {"cases": 5, "turn_cap": 150, "draw_value": 0.5},
    "1.8c": {"alert_rate": 0.01},
    "1.9a": {"files": 280},
    "1.9c": {"entries": 100, "megas": 0, "cosmetic": 0, "floor": 2_000},
    "reg": {"fast_suite_target_s": 300},
}


def test_thresholds_equal_the_plan():
    from vespasian.verify.thresholds import THRESHOLDS

    for cid, marks in PLAN.items():
        assert cid in THRESHOLDS, cid
        for k, v in marks.items():
            assert THRESHOLDS[cid][k] == v, (cid, k)


def test_17a_rate_is_seventy_percent_of_s0():
    from vespasian.verify.thresholds import THRESHOLDS

    t = THRESHOLDS["1.7a"]
    assert round(t["fraction_of_s0"] * t["s0"], 1) == t["min_rate"] == 4079.6
