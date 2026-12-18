"""Every Phase 6 pass mark and fixed number in one place, copied from docs/implementation-plan.md (Phase 6), the
"Every check" table of docs/verification/phase-6.md and the Phase 6 readings logged in docs/decisions.md ("Made
during build", block "Phase 6 (built ahead, alongside Phase 3's formal run)"). tests/phase6/test_thresholds6.py pins
each value, so a change to any of them fails the fast suite (standing rule: thresholds are frozen and never
loosened [A1]).

Written with the plan, before any Phase 6 code (every part reads its numbers from here). Counts are formal counts (a
check may run more, never fewer). Fractions are written as fractions (0.55 = 55%); the gate's boundaries are compared
exactly (vespasian/league/gate.py uses fractions, so 550 of 1,000 is exactly 55%).
Frozen settings (format, Showdown commit, workers, transport, 2 PPO passes, draw value 0.5) are read from
vespasian.config.FROZEN, not restated.
"""
from __future__ import annotations

from types import MappingProxyType


def _ro(d: dict) -> MappingProxyType:
    return MappingProxyType(dict(d))


THRESHOLDS = MappingProxyType({
    # ---- added checks (as in Phases 3 and 4) ---------------------------------------------------------------
    "6.0a": _ro({"frozen_keys": ("format_id", "showdown_commit", "workers", "transport", "operating_point",
                                 "ppo_passes", "turn_cap", "draw_value")}),
    "6.0b": _ro({"max_overlap": 0}),
    "6.0c": _ro({"progress_every_s": 60, "max_gap_s": 300, "long_run_s": 300}),
    # ---- 6.1 gate rule [A7, C4] -----------------------------------------------------------------------------
    "6.1": _ro({"games": 1_000, "pairs": 500, "best_min_rate": 0.55, "older_min_rate": 0.45,
                "best_fail_score": 549.5, "best_pass_score": 550, "older_fail_score": 449.5, "older_pass_score": 450,
                "draw_value": 0.5, "max_older": 10, "newest": 5, "spread": 5, "league_sizes": (1, 2, 11, 40),
                "forward_passes_per_decision": 1}),
    # ---- 6.2 gate statistics -------------------------------------------------------------------------------
    "6.2": _ro({"trials": 100_000, "games": 1_000, "p50_max_promoted": 0.002, "p55_band": (0.45, 0.55),
                "p60_min_promoted": 0.999, "margin_95": 0.031, "z95": 1.959963984540054}),
    # ---- 6.3 same versus same [C18] -------------------------------------------------------------------------
    "6.3": _ro({"checks": 5, "games": 1_000, "band": (0.45, 0.55), "max_promotions": 0}),
    # ---- 6.4 league compatibility ----------------------------------------------------------------------------
    "6.4": _ro({"positions": 100, "max_diff": 1e-5, "golden_max_bytes": 1_000_000,
                "meta_fields": ("schema_version", "dictionary_sha256", "description_sha256", "model_config",
                                "showdown_commit", "yardstick_version", "training_step")}),
    # ---- 6.5 opponent mix [A10, C4] ----------------------------------------------------------------------------
    "6.5": _ro({"games": 10_000, "self_share": 0.80, "past_share": 0.20, "tolerance": 0.02,
                "frozen_updates": 100, "max_loaded": 4}),
    # ---- 6.6 yardsticks [C3, C4] ---------------------------------------------------------------------------
    "6.6": _ro({"yardsticks": ("random", "maxdamage"), "yardstick_version": "v1", "games": 1_000,
                "max_training_games": 0, "one_pass_share": 1.0}),
    # ---- 6.7 plateau [A9] -------------------------------------------------------------------------------------
    "6.7": _ro({"plateau": 12, "summary_items": ("reason", "versions_with_ratings", "yardstick_table",
                                                 "last_12_gate_results_with_rule")}),
    # ---- 6.8 end to end -----------------------------------------------------------------------------------------
    "6.8": _ro({"max_hours": 3.0, "min_promotions": 3, "check_every_min": 15, "pool": "top25",
                "seeds_match_schedule": 1.0}),
    # ---- 6.9 gate cost [A8, C20] -----------------------------------------------------------------------------
    "6.9": _ro({"league_sizes": (1, 11, 40), "max_share": 0.10}),
    # ---- 6.10 step-down [C21] ------------------------------------------------------------------------------
    "6.10": _ro({"stepdown_at": 6, "max_stepdowns": 3, "factor": 0.5, "plateau": 12}),
    # ---- 6.11 rollback [C22] -------------------------------------------------------------------------------
    "6.11": _ro({"below_rate": 0.45, "in_a_row": 2}),
    # ---- 6.12 not-a-number guard [C22] -----------------------------------------------------------------------
    "6.12": _ro({"trials": 5, "alert_at": 3, "window_s": 86_400}),
    # ---- 6.13 strength rating [C23] -------------------------------------------------------------------------
    "6.13": _ro({"elo_scale": 400, "gap_rate": 0.60, "gap_points": 70, "gap_tolerance": 1, "players": 10,
                 "reference_games": 1_000, "references": (0, 5, 15), "anchor": 0}),
    # ---- 6.14 weekly report [C21, C23] ------------------------------------------------------------------------
    "6.14": _ro({"every_days": 7, "items": ("rating", "rating_gained", "promotions", "games", "disk_bytes",
                                             "stepdowns", "rollbacks")}),
    # ---- 6.15 fixed seed schedules [A14] ------------------------------------------------------------------------
    "6.15": _ro({"gate_checks": 100, "sampled_indices": 3, "fresh_checks": 50, "snapshots": 5, "pairs": 500,
                 "max_repeated_pairs": 0, "kinds": ("gate", "yardstick", "rating", "final")}),
    # ---- regression -----------------------------------------------------------------------------------------
    "reg": _ro({"fast_suite_target_s": 300}),
})
