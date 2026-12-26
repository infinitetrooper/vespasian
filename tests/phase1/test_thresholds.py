"""Every Phase 1 pass mark lives in vespasian/verify/thresholds.py and equals the plan's.

A change to a pass mark must fail this test: thresholds are never loosened (standing rule).
Every value in THRESHOLDS is pinned here, and test_every_mark_is_pinned fails if a check or a mark is
added to (or removed from) thresholds.py without being pinned here too (added 2026-12-15 at the Phase 1
close review, which found some marks unpinned; no value was changed).
"""
from __future__ import annotations

PLAN = {
    "1.1a": {"games": 10_000, "finished_fraction": 1.0, "crashes": 0, "hangs": 0, "invalid": 0,
             "workers": 8, "watchdog_s": 60},
    "1.1b": {"commit": "54ec6f0868122a11932f820f89494ad6acb0f733"},
    "1.1c": {"games": 10_000, "format_id": "gen9championsvgc2026regmd", "checked_fraction": 1.0},
    "1.1d": {"games": 20, "finished": 20, "min_items": 1},
    "1.2a": {"decisions": 50_000, "invalid": 0, "handled_fraction": 1.0},
    "1.2b": {"points": 5_000, "match_fraction": 1.0, "copy_check_disagreements": 0},
    "1.2c": {"scenarios": 12},
    "1.2d": {"pairs": 200, "identical_fraction": 1.0},
    "1.2e": {"planted_faults": 4, "caught": 4},
    "1.2f": {"requests": 500, "identical_fraction": 1.0},
    "1.3a": {"games": 1_000, "nature_absent_fraction": 1.0, "own_sheet_unchanged_fraction": 1.0},
    "1.3b": {"pairs": 200, "identical_fraction": 1.0},
    "1.3c": {"games": 1_000, "match_fraction": 1.0},
    "1.4a": {"games": 200, "identical": 200},
    "1.4b": {"games": 1},
    "1.5a": {"round_trips": 1_000_000, "lost": 0, "duplicated": 0, "crosswired": 0},
    "1.5b": {"trials": 10, "passed": 10, "resume_within_s": 10},
    "1.5c": {"faults": 3, "detected": 3},
    "1.6a": {"states": 3, "draws_per_state": 10_000, "p_min": 0.01},
    "1.6b": {"positions": 20, "correct": 20},
    "1.6c": {"rule_tests": 11, "hidden_pairs": 200, "identical": 200},
    "1.6d": {"games": 1_000, "center": 0.50, "tolerance": 0.04},
    "1.6e": {"games": 1_000, "min_rate": 0.80},
    "1.6f": {"half_tolerance": 0.04},
    "1.6g": {"written_before_counted_games": True},
    "1.7a": {"minutes": 20, "min_rate": 4079.6, "s0": 5828, "fraction_of_s0": 0.70},
    "1.7b": {"window_minutes": 15, "max_growth": 0.05},
    "1.7c": {"env_log_every_s": 60, "workers": 8, "transport": "tcp-loopback", "operating_point": "full-load"},
    "1.8a": {"cases": 5, "turn_cap": 150, "draw_value": 0.5},
    "1.8b": {"games": 10_000},
    "1.8c": {"alert_rate": 0.01},
    "1.9a": {"files": 280},
    "1.9b": {"entries": 100},
    "1.9c": {"entries": 100, "megas": 0, "cosmetic": 0, "floor": 2_000},
    "1.9d": {"entries": 100},
    "table": {"pool_entries": 100, "mismatches": 0},
    "reg": {"fast_suite_target_s": 300},
    "exit": {"runs_dir_absent": True, "git_clean": True},
}


def test_thresholds_equal_the_plan():
    from vespasian.verify.thresholds import THRESHOLDS

    for cid, marks in PLAN.items():
        assert cid in THRESHOLDS, cid
        for k, v in marks.items():
            assert THRESHOLDS[cid][k] == v, (cid, k)


def test_every_mark_is_pinned():
    from vespasian.verify.thresholds import THRESHOLDS

    assert set(THRESHOLDS) == set(PLAN)
    for cid, marks in THRESHOLDS.items():
        assert set(marks) == set(PLAN[cid]), cid


def test_17a_rate_is_seventy_percent_of_s0():
    from vespasian.verify.thresholds import THRESHOLDS

    t = THRESHOLDS["1.7a"]
    assert round(t["fraction_of_s0"] * t["s0"], 1) == t["min_rate"] == 4079.6
