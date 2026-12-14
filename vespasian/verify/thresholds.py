"""Every Phase 1 pass mark in one place, copied from docs/implementation-plan.md (Phase 1) and the checks
table of docs/verification/phase-1.md. tests/phase1/test_thresholds.py pins each value to the plan's, so a
change to any of them fails the fast suite (standing rule: thresholds are frozen and never loosened [A1]).

Counts are formal counts (a check may run more, never fewer). Fractions are written as fractions
(1.0 = 100%). "x0.70 x S0" became a number the moment Phase 0 finished: S0 = 5,828 decisions/s.
"""
from __future__ import annotations

from types import MappingProxyType

from vespasian.config import FROZEN


def _ro(d: dict) -> MappingProxyType:
    return MappingProxyType(dict(d))


THRESHOLDS = MappingProxyType({
    # 1.1 pinned engine runs the format in several workers
    "1.1a": _ro({"games": 10_000, "finished_fraction": 1.0, "crashes": 0, "hangs": 0, "invalid": 0,
                 "workers": FROZEN["workers"], "watchdog_s": 60}),
    "1.1b": _ro({"commit": FROZEN["showdown_commit"]}),
    "1.1c": _ro({"games": 10_000, "format_id": FROZEN["format_id"], "checked_fraction": 1.0}),
    "1.1d": _ro({"games": 20, "finished": 20, "min_items": 1}),
    # 1.2 legal-action list
    "1.2a": _ro({"decisions": 50_000, "invalid": 0, "handled_fraction": 1.0}),
    "1.2b": _ro({"points": 5_000, "match_fraction": 1.0, "copy_check_disagreements": 0}),
    "1.2c": _ro({"scenarios": 12}),
    "1.2d": _ro({"pairs": 200, "identical_fraction": 1.0}),
    "1.2e": _ro({"planted_faults": 4, "caught": 4}),
    "1.2f": _ro({"requests": 500, "identical_fraction": 1.0}),
    # 1.3 each side sees only what it may see
    "1.3a": _ro({"games": 1_000, "nature_absent_fraction": 1.0, "own_sheet_unchanged_fraction": 1.0}),
    "1.3b": _ro({"pairs": 200, "identical_fraction": 1.0}),
    "1.3c": _ro({"games": 1_000, "match_fraction": 1.0}),
    # 1.4 replays
    "1.4a": _ro({"games": 200, "identical": 200}),
    "1.4b": _ro({"games": 1}),
    # 1.5 bridge
    "1.5a": _ro({"round_trips": 1_000_000, "lost": 0, "duplicated": 0, "crosswired": 0}),
    "1.5b": _ro({"trials": 10, "passed": 10, "resume_within_s": 10}),
    "1.5c": _ro({"faults": 3, "detected": 3}),
    # 1.6 yardstick bots
    "1.6a": _ro({"states": 3, "draws_per_state": 10_000, "p_min": 0.01}),
    "1.6b": _ro({"positions": 20, "correct": 20}),
    "1.6c": _ro({"rule_tests": 11, "hidden_pairs": 200, "identical": 200}),
    "1.6d": _ro({"games": 1_000, "center": 0.50, "tolerance": 0.04}),
    "1.6e": _ro({"games": 1_000, "min_rate": 0.80}),
    "1.6f": _ro({"half_tolerance": 0.04}),
    "1.6g": _ro({"written_before_counted_games": True}),
    # 1.7 throughput
    "1.7a": _ro({"minutes": 20, "min_rate": 4079.6, "s0": FROZEN["s0"], "fraction_of_s0": 0.70}),
    "1.7b": _ro({"window_minutes": 15, "max_growth": 0.05}),
    "1.7c": _ro({"env_log_every_s": 60, "workers": FROZEN["workers"], "transport": FROZEN["transport"],
                 "operating_point": FROZEN["operating_point"]}),
    # 1.8 games end as decided [C2]
    "1.8a": _ro({"cases": 5, "turn_cap": FROZEN["turn_cap"], "draw_value": FROZEN["draw_value"]}),
    "1.8b": _ro({"games": 10_000}),
    "1.8c": _ro({"alert_rate": 0.01}),
    # 1.9 pool [B4, C13]
    "1.9a": _ro({"files": 280}),
    "1.9b": _ro({"entries": 100}),
    "1.9c": _ro({"entries": 100, "megas": 0, "cosmetic": 0, "floor": 2_000}),
    "1.9d": _ro({"entries": 100}),
    "table": _ro({"pool_entries": 100, "mismatches": 0}),
    # standing rules
    "reg": _ro({"fast_suite_target_s": 300}),
    "exit": _ro({"runs_dir_absent": True, "git_clean": True}),
})
