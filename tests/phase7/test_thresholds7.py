"""Every Phase 7 pass mark lives in vespasian/verify/thresholds7.py and equals the plan's (docs/implementation-plan.md,
Phase 7) or a reading logged in docs/decisions.md ("Phase 7 (built ahead, alongside Phase 3's formal run)").
Written with the plan, before the code. A change to a pass mark must fail this test (standing rule [A1]).
"""
from __future__ import annotations

GB = 10**9

PLAN = {
    "7.0a": {"frozen_keys": ("format_id", "showdown_commit", "workers", "transport", "operating_point",
                             "ppo_passes", "turn_cap", "draw_value")},
    "7.0b": {"max_overlap": 0},
    "7.0c": {"progress_every_s": 60, "max_gap_s": 300, "long_run_s": 300},
    "7.1": {"trials": 20, "keep": 3, "valid_share": 1.0},
    "7.2": {"updates": 50, "checkpoint_every_s": 600,
            "fields": ("model", "optimizer", "updates", "league", "gate_history", "plateau_count",
                       "lr", "entropy_coef", "below45_streak", "nan_guard", "ratings", "references",
                       "report_schedule", "opponent_stats", "yardstick_history", "config_hash"),
            "max_version_gaps": 0, "max_version_duplicates": 0, "max_metric_step_gaps": 0},
    "7.3": {"roles": ("node_worker", "inference", "trainer", "gate_runner"), "trials": 5, "max_recovery_s": 60,
            "max_double_counted": 0},
    "7.4": {"max_crashes": 5, "window_s": 600, "backoff_s": (5, 10, 20, 40, 60)},
    "7.5": {"kinds": ("crash_loop", "disk_cap", "low_disk", "plateau", "throughput_drop", "draw_rate",
                      "discarded_games", "nan_guard", "cache_difference", "resume_refused"),
            "stops": ("crash_loop", "disk_cap", "low_disk", "plateau", "cache_difference", "resume_refused"),
            "draw_rate_above": 0.01, "discarded_above": 0.001, "nan_alert_at": 3, "nan_window_s": 86_400,
            "max_code_hits": 0, "categories": ("keep_awake", "notification", "backup")},
    "7.6": {"ratio": 0.5, "window_s": 900, "norm_s": 7200, "minute_s": 60},
    "7.7": {"snapshots": 50, "promotions": 10, "cap_bytes": 50 * GB, "min_free_bytes": 10 * GB, "keep_rolling": 3,
            "train_full_log_rate": 1 / 1000, "gate_full_logs": 20, "measure_every_s": 600},
    "7.8": {"run_s": 900,
            "series": ("gate_results", "yardstick_win_rates", "rating", "losses", "opp_pred_accuracy",
                       "decisions_per_s", "games_per_day", "draw_cap_rate", "memory", "thermal"),
            "status_items": ("version", "rating", "last_gate", "plateau_count", "learning_rate", "rollbacks",
                             "throughput", "weekly_report", "alerts"),
            "status_max_lines": 40, "status_max_width": 100, "sample_every_s": 60},
    "7.9": {"lock_files": ("uv.lock", "pnpm-lock.yaml", "calc/Cargo.lock", "encoder/Cargo.lock")},
    "7.10": {"label": "com.vespasian.supervisor", "plist": "tools/launchd/com.vespasian.supervisor.plist",
             "run_dir": "runs/final", "max_install_lines": 1},
    "7.11": {"caching": "off", "audit_rate": 1 / 1000, "rate_tolerance": 0.10, "decisions": 1_000_000,
             "planted_trials": 5, "max_differences": 0},
    "reg": {"fast_suite_target_s": 300},
}


def test_thresholds_equal_the_plan():
    from vespasian.verify.thresholds7 import THRESHOLDS

    for cid, marks in PLAN.items():
        assert cid in THRESHOLDS, cid
        for k, v in marks.items():
            assert THRESHOLDS[cid][k] == v, (cid, k, THRESHOLDS[cid][k], v)


def test_no_unpinned_threshold():
    from vespasian.verify.thresholds7 import THRESHOLDS

    assert set(THRESHOLDS) == set(PLAN)
    for cid in PLAN:
        assert set(THRESHOLDS[cid]) == set(PLAN[cid]), cid


def test_thresholds_are_read_only():
    import pytest

    from vespasian.verify.thresholds7 import THRESHOLDS

    with pytest.raises(TypeError):
        THRESHOLDS["7.4"]["max_crashes"] = 6          # type: ignore[index]
    with pytest.raises(TypeError):
        THRESHOLDS["7.9"] = {}                         # type: ignore[index]


def test_plan_numbers_match_frozen_decisions():
    """A11: checkpoint every 10 minutes, stop after 5 crashes in 10 minutes; A13: 50 GB cap, last 3 rolling
    checkpoints, full logs for 1 in 1,000 training games and 20 per gate check; C2: draw alert above 1%."""
    from vespasian.verify.thresholds7 import THRESHOLDS as T

    assert T["7.2"]["checkpoint_every_s"] == 10 * 60
    assert (T["7.4"]["max_crashes"], T["7.4"]["window_s"]) == (5, 10 * 60)
    assert T["7.7"]["cap_bytes"] == 50 * GB and T["7.7"]["keep_rolling"] == T["7.1"]["keep"] == 3
    assert T["7.5"]["draw_rate_above"] == 0.01
    assert set(T["7.5"]["stops"]) <= set(T["7.5"]["kinds"])
