"""Every Phase 7 pass mark and fixed number in one place, copied from docs/implementation-plan.md (Phase 7), the
"Every check" table of docs/verification/phase-7.md and the Phase 7 readings logged in docs/decisions.md ("Made
during build", block "Phase 7 (built ahead, alongside Phase 3's formal run)"). tests/phase7/test_thresholds7.py pins
each value, so a change to any of them fails the fast suite (standing rule: thresholds are frozen and never
loosened [A1]).

Written with the plan, before any Phase 7 code (every part reads its numbers from here). Counts are formal counts (a
check may run more, never fewer). Sizes in bytes use decimal units (1 GB = 10**9 bytes, as macOS shows them).
Frozen settings (format, Showdown commit, workers, transport, operating point, 2 PPO passes, turn cap, draw value)
are read from vespasian.config.FROZEN, not restated.
"""
from __future__ import annotations

from types import MappingProxyType


def _ro(d: dict) -> MappingProxyType:
    return MappingProxyType(dict(d))


GB = 10**9

THRESHOLDS = MappingProxyType({
    # ---- added checks (as in Phases 3, 4 and 6) ----------------------------------------------------------------
    "7.0a": _ro({"frozen_keys": ("format_id", "showdown_commit", "workers", "transport", "operating_point",
                                 "ppo_passes", "turn_cap", "draw_value")}),
    "7.0b": _ro({"max_overlap": 0}),
    "7.0c": _ro({"progress_every_s": 60, "max_gap_s": 300, "long_run_s": 300}),
    # ---- 7.1 checkpoints can't be corrupted [A11, A13] ----------------------------------------------------------
    "7.1": _ro({"trials": 20, "keep": 3, "valid_share": 1.0}),
    # ---- 7.2 resume restores everything [A11] --------------------------------------------------------------------
    "7.2": _ro({"updates": 50, "checkpoint_every_s": 600,
                "fields": ("model", "optimizer", "updates", "league", "gate_history", "plateau_count",
                           "lr", "entropy_coef", "below45_streak", "nan_guard", "ratings", "references",
                           "report_schedule", "opponent_stats", "yardstick_history", "config_hash"),
                "max_version_gaps": 0, "max_version_duplicates": 0, "max_metric_step_gaps": 0}),
    # ---- 7.3 any process can die ----------------------------------------------------------------------------------
    "7.3": _ro({"roles": ("node_worker", "inference", "trainer", "gate_runner"), "trials": 5,
                "max_recovery_s": 60, "max_double_counted": 0}),
    # ---- 7.4 supervisor [A11] ---------------------------------------------------------------------------------------
    "7.4": _ro({"max_crashes": 5, "window_s": 600, "backoff_s": (5, 10, 20, 40, 60)}),
    # ---- 7.5 stops and alerts are files and `status` only [C26, B7 amended] --------------------------------------
    "7.5": _ro({"kinds": ("crash_loop", "disk_cap", "low_disk", "plateau", "throughput_drop", "draw_rate",
                          "discarded_games", "nan_guard", "cache_difference", "resume_refused"),
                "stops": ("crash_loop", "disk_cap", "low_disk", "plateau", "cache_difference", "resume_refused"),
                "draw_rate_above": 0.01, "discarded_above": 0.001, "nan_alert_at": 3, "nan_window_s": 86_400,
                "max_code_hits": 0, "categories": ("keep_awake", "notification", "backup")}),
    # ---- 7.6 throughput alert ---------------------------------------------------------------------------------------
    "7.6": _ro({"ratio": 0.5, "window_s": 900, "norm_s": 7200, "minute_s": 60}),
    # ---- 7.7 disk policy [A13, C22] --------------------------------------------------------------------------------
    "7.7": _ro({"snapshots": 50, "promotions": 10, "cap_bytes": 50 * GB, "min_free_bytes": 10 * GB,
                "keep_rolling": 3, "train_full_log_rate": 1 / 1000, "gate_full_logs": 20, "measure_every_s": 600}),
    # ---- 7.8 monitoring [B5, B8] ----------------------------------------------------------------------------------
    "7.8": _ro({"run_s": 900,
                "series": ("gate_results", "yardstick_win_rates", "rating", "losses", "opp_pred_accuracy",
                           "decisions_per_s", "games_per_day", "draw_cap_rate", "memory", "thermal"),
                "status_items": ("version", "rating", "last_gate", "plateau_count", "learning_rate", "rollbacks",
                                 "throughput", "weekly_report", "alerts"),
                "status_max_lines": 40, "status_max_width": 100, "sample_every_s": 60}),
    # ---- 7.9 one frozen run configuration ----------------------------------------------------------------------
    "7.9": _ro({"lock_files": ("uv.lock", "pnpm-lock.yaml", "calc/Cargo.lock", "encoder/Cargo.lock")}),
    # ---- 7.10 reboot helper provided, not installed [A11] ------------------------------------------------------
    "7.10": _ro({"label": "com.vespasian.supervisor", "plist": "tools/launchd/com.vespasian.supervisor.plist",
                 "run_dir": "runs/final", "max_install_lines": 1}),
    # ---- 7.11 cached facts audited [B7 amended] (caching off: Phase 3, 3.18) ----------------------------------
    "7.11": _ro({"caching": "off", "audit_rate": 1 / 1000, "rate_tolerance": 0.10, "decisions": 1_000_000,
                 "planted_trials": 5, "max_differences": 0}),
    # ---- regression -------------------------------------------------------------------------------------------
    "reg": _ro({"fast_suite_target_s": 300}),
})
