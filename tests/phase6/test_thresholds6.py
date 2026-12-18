"""Every Phase 6 pass mark lives in vespasian/verify/thresholds6.py and equals the plan's (docs/implementation-plan.md,
Phase 6) or a reading logged in docs/decisions.md ("Phase 6 (built ahead, alongside Phase 3's formal run)").
Written with the plan, before the code. A change to a pass mark must fail this test (standing rule [A1]).
"""
from __future__ import annotations

PLAN = {
    "6.0a": {"frozen_keys": ("format_id", "showdown_commit", "workers", "transport", "operating_point",
                             "ppo_passes", "turn_cap", "draw_value")},
    "6.0b": {"max_overlap": 0},
    "6.0c": {"progress_every_s": 60, "max_gap_s": 300, "long_run_s": 300},
    "6.1": {"games": 1_000, "pairs": 500, "best_min_rate": 0.55, "older_min_rate": 0.45,
            "best_fail_score": 549.5, "best_pass_score": 550, "older_fail_score": 449.5, "older_pass_score": 450,
            "draw_value": 0.5, "max_older": 10, "newest": 5, "spread": 5, "league_sizes": (1, 2, 11, 40),
            "forward_passes_per_decision": 1},
    "6.2": {"trials": 100_000, "games": 1_000, "p50_max_promoted": 0.002, "p55_band": (0.45, 0.55),
            "p60_min_promoted": 0.999, "margin_95": 0.031, "z95": 1.959963984540054},
    "6.3": {"checks": 5, "games": 1_000, "band": (0.45, 0.55), "max_promotions": 0},
    "6.4": {"positions": 100, "max_diff": 1e-5, "golden_max_bytes": 1_000_000,
            "meta_fields": ("schema_version", "dictionary_sha256", "description_sha256", "model_config",
                            "showdown_commit", "yardstick_version", "training_step")},
    "6.5": {"games": 10_000, "self_share": 0.80, "past_share": 0.20, "tolerance": 0.02, "frozen_updates": 100,
            "max_loaded": 4},
    "6.6": {"yardsticks": ("random", "maxdamage"), "yardstick_version": "v1", "games": 1_000,
            "max_training_games": 0, "one_pass_share": 1.0},
    "6.7": {"plateau": 12, "summary_items": ("reason", "versions_with_ratings", "yardstick_table",
                                             "last_12_gate_results_with_rule")},
    "6.8": {"max_hours": 3.0, "min_promotions": 3, "check_every_min": 15, "pool": "top25",
            "seeds_match_schedule": 1.0},
    "6.9": {"league_sizes": (1, 11, 40), "max_share": 0.10},
    "6.10": {"stepdown_at": 6, "max_stepdowns": 3, "factor": 0.5, "plateau": 12},
    "6.11": {"below_rate": 0.45, "in_a_row": 2},
    "6.12": {"trials": 5, "alert_at": 3, "window_s": 86_400},
    "6.13": {"elo_scale": 400, "gap_rate": 0.60, "gap_points": 70, "gap_tolerance": 1, "players": 10,
             "reference_games": 1_000, "references": (0, 5, 15), "anchor": 0},
    "6.14": {"every_days": 7, "items": ("rating", "rating_gained", "promotions", "games", "disk_bytes",
                                         "stepdowns", "rollbacks")},
    "6.15": {"gate_checks": 100, "sampled_indices": 3, "fresh_checks": 50, "snapshots": 5, "pairs": 500,
             "max_repeated_pairs": 0, "kinds": ("gate", "yardstick", "rating", "final")},
    "reg": {"fast_suite_target_s": 300},
}


def test_thresholds_equal_the_plan():
    from vespasian.verify.thresholds6 import THRESHOLDS

    for cid, marks in PLAN.items():
        assert cid in THRESHOLDS, cid
        for k, v in marks.items():
            assert THRESHOLDS[cid][k] == v, (cid, k, THRESHOLDS[cid][k], v)


def test_every_mark_is_pinned():
    from vespasian.verify.thresholds6 import THRESHOLDS

    assert set(THRESHOLDS) == set(PLAN)
    for cid, marks in THRESHOLDS.items():
        assert set(marks) == set(PLAN[cid]), cid


def test_marks_agree_with_frozen_settings_and_each_other():
    from vespasian.config import FROZEN
    from vespasian.verify.thresholds6 import THRESHOLDS as T

    assert T["6.1"]["draw_value"] == FROZEN["draw_value"] == 0.5
    assert all(k in FROZEN for k in T["6.0a"]["frozen_keys"])
    assert T["6.1"]["games"] == 2 * T["6.1"]["pairs"] == T["6.2"]["games"] == T["6.3"]["games"]
    assert T["6.15"]["pairs"] == T["6.1"]["pairs"]
    assert T["6.1"]["best_pass_score"] == T["6.1"]["best_min_rate"] * T["6.1"]["games"]
    assert T["6.1"]["older_pass_score"] == T["6.1"]["older_min_rate"] * T["6.1"]["games"]
    assert T["6.1"]["best_fail_score"] == T["6.1"]["best_pass_score"] - 0.5
    assert T["6.1"]["older_fail_score"] == T["6.1"]["older_pass_score"] - 0.5
    assert T["6.1"]["max_older"] == T["6.1"]["newest"] + T["6.1"]["spread"]
    assert T["6.10"]["plateau"] == T["6.7"]["plateau"]
    assert T["6.11"]["below_rate"] == T["6.1"]["older_min_rate"]
    assert abs(T["6.5"]["self_share"] + T["6.5"]["past_share"] - 1.0) < 1e-12
