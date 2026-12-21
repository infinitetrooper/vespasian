"""Every Phase 9 pass mark and fixed number in one place, copied from docs/implementation-plan.md (Phase 9) and the
Phase 9 readings in docs/decisions.md ("Made during build", block "Phase 9"). tests/phase9/test_thresholds9.py pins
each value, so a change to any of them fails the fast suite (standing rule: thresholds are frozen [A1]).

Sizes in bytes use decimal units (1 MB = 10**6, 1 GB = 10**9 bytes), as thresholds7.py. Frozen settings (E0, format,
workers, ...) are read from vespasian.config.FROZEN; the moved checks (6.8, 6.6a, 6.13d, 6.15e, 7.2a-d, 7.8a) keep
their own phases' thresholds (thresholds6.py, thresholds7.py).
"""
from __future__ import annotations

from types import MappingProxyType


def _ro(d: dict) -> MappingProxyType:
    return MappingProxyType(dict(d))


MB = 10**6
GB = 10**9
HOUR = 3600

THRESHOLDS = MappingProxyType({
    # ---- the soak itself [A2] ------------------------------------------------------------------------------------
    "soak": _ro({"hours": 8, "sample_every_s": 60, "attempts": 3}),
    # the same run goes on past 8 h until V3 appears, at most 2 further gate checks; 9.x reads the first 8 h only, 6.8
    # and its riders the whole run (orchestrator decision 2026-12-21, taken overnight on the user's instruction)
    "extension": _ro({"until_version": 3, "max_checks": 2}),
    # ---- 9.1 stays up ---------------------------------------------------------------------------------------------
    "9.1": _ro({"max_unrecovered": 0, "max_unplanned_restarts": 2, "planned_restart_within_s": 120}),
    # ---- 9.2 throughput holds -------------------------------------------------------------------------------------
    "9.2": _ro({"baseline_hour": 2, "final_vs_baseline": 0.85, "any_hour_vs_baseline": 0.75, "baseline_min_decisions_per_s": 214.0}),   # = 5.3a (user decision 2026-12-21)
    # ---- 9.3 no memory leak ---------------------------------------------------------------------------------------
    "9.3": _ro({"window_last_hours": 6, "max_slope_bytes_per_hour": 50 * MB, "max_peak_bytes": 12 * GB,
                "max_swap_growth_bytes": 1 * GB, "never_pressure": "critical", "settle_s": 900}),
    # ---- 9.4 heat (pass/fail by 9.2) --------------------------------------------------------------------------
    "9.4": _ro({"max_gap_s": 120}),
    # ---- 9.5 disk [A13] ---------------------------------------------------------------------------------------
    "9.5": _ro({"rate_tolerance": 0.25, "projection_days": 30, "max_projection_bytes": 25 * GB}),
    # ---- 9.6 recovery under real load -------------------------------------------------------------------------
    "9.6": _ro({"trainer_kill_at_s": 4 * HOUR, "max_work_lost_s": 600, "kills": ("node_worker", "trainer")}),
    # ---- 9.7 gate and league live -------------------------------------------------------------------------------
    "9.7": _ro({"min_checks": 3, "min_promotions": 1, "games_vs_best": 1000, "yardstick_games": 1000}),
    # ---- 9.8 learning on the full pool ------------------------------------------------------------------------
    "9.8": _ro({"games": 1000, "pairs": 500, "min_rate": 0.70, "opponent": "random", "sampling": "trimmed",
                "schedule": ("final", 0)}),
    # ---- 9.9 projection -----------------------------------------------------------------------------------------
    "9.9": _ro({"items": ("games_per_day", "checks_per_day", "seconds_per_check", "rating_games_per_promotion",
                          "top_choice_games_per_promotion", "draw_cap_rate", "disk_bytes_per_day")}),
    # ---- 9.10 clean start [C25] ---------------------------------------------------------------------------------
    "9.10": _ro({"kept_tables": ("data/stats-table.json.gz", "data/bucket-table.json.gz", "data/archetype-teams.json",
                                 "data/desc-vectors.json", "data/desc-vectors.npy", "data/dictionary.json",
                                 "data/exposure-table.json"),
                 "checksums": "data/kept-tables.sha256", "config": "config/final-run-config.json",
                 "config_hash": "config/final-run-config.hash.json"}),
    # ---- 9.11 runs as the rules chose [B5, B7 amended, B8, C15] -------------------------------------------------
    "9.11": _ro({"calculator_build_hash": "0b970865ed1f662362bca15063f6ad9be261ffa5317145e17bbf8c70477e3f52",
                 "past_share": 0.2, "max_other_fact_calls": 0}),
    # ---- 9.12 cached facts (caching off: Phase 3, 3.18) ---------------------------------------------------------
    "9.12": _ro({"caching": "off", "audit_rate": 1 / 1000, "rate_tolerance": 0.10, "max_differences": 0}),
    # ---- regression --------------------------------------------------------------------------------------------
    "reg": _ro({"fast_suite_target_s": 300}),
})
