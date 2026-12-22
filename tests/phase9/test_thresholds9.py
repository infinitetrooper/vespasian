"""Every Phase 9 pass mark lives in vespasian/verify/thresholds9.py and equals the plan's (docs/implementation-plan.md,
Phase 9) or a reading logged in docs/decisions.md ("Made during build", block "Phase 9"). A change to a pass mark
must fail this test (standing rule [A1]).
"""
from __future__ import annotations

MB, GB = 10**6, 10**9

PLAN = {
    "soak": {"hours": 8, "sample_every_s": 60, "attempts": 3},
    "9.1": {"max_unrecovered": 0, "max_unplanned_restarts": 2, "planned_restart_within_s": 120},
    "9.2": {"baseline_hour": 2, "final_vs_baseline": 0.85, "any_hour_vs_baseline": 0.75, "baseline_min_decisions_per_s": 214.0},
    "9.3": {"window_last_hours": 6, "max_slope_bytes_per_hour": 50 * MB, "max_peak_bytes": 12 * GB,
            "max_swap_growth_bytes": 1 * GB, "never_pressure": "critical", "settle_s": 900},
    "9.4": {"max_gap_s": 120},
    "9.5": {"rate_tolerance": 0.25, "projection_days": 30, "max_projection_bytes": 25 * GB},
    "9.6": {"trainer_kill_at_s": 4 * 3600, "max_work_lost_s": 600, "kills": ("node_worker", "trainer")},
    "9.7": {"min_checks": 3, "min_promotions": 1, "games_vs_best": 1000, "yardstick_games": 1000},
    "9.8": {"games": 1000, "pairs": 500, "min_rate": 0.70, "opponent": "random", "sampling": "trimmed",
            "schedule": ("final", 0)},
    "9.11": {"calculator_build_hash": "731bab52526f0878004727fddd8c8a77d878ce0e50b171031b3cfc013de8e9da",
             "past_share": 0.2, "max_other_fact_calls": 0},
    "9.12": {"caching": "off", "audit_rate": 1 / 1000, "rate_tolerance": 0.10, "max_differences": 0},
    "reg": {"fast_suite_target_s": 300},
}


def test_every_pass_mark_equals_the_plan():
    from vespasian.verify.thresholds9 import THRESHOLDS

    for key, want in PLAN.items():
        got = dict(THRESHOLDS[key])
        for k, v in want.items():
            assert got[k] == v, (key, k, got[k], v)


def test_kept_tables_are_the_plans_list():
    from vespasian.verify.thresholds9 import THRESHOLDS

    t = THRESHOLDS["9.10"]
    names = " ".join(t["kept_tables"])
    for what in ("stats-table", "bucket-table", "archetype-teams", "desc-vectors", "dictionary", "exposure-table"):
        assert what in names, what


def test_thresholds_are_read_only():
    import pytest

    from vespasian.verify.thresholds9 import THRESHOLDS

    with pytest.raises(TypeError):
        THRESHOLDS["9.2"]["final_vs_baseline"] = 0.5  # type: ignore[index]


def test_the_calculator_build_is_phase_3s_manifest():
    import json
    from pathlib import Path

    from vespasian.verify.thresholds9 import THRESHOLDS

    root = Path(__file__).resolve().parents[2]
    m = json.loads((root / "calc" / "manifest.json").read_text())
    assert THRESHOLDS["9.11"]["calculator_build_hash"] in json.dumps(m)
