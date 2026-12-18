"""Phase 8 pass marks, exactly as docs/verification/phase-8.md ("Every check") states them.

Pinned by tests/phase8/test_thresholds8.py: a change to any number here fails that test first. THRESHOLDS is read-only
(a MappingProxyType of MappingProxyTypes).
"""
from __future__ import annotations

from types import MappingProxyType

from vespasian.config import FROZEN

_T = {
    # 8.0 (added): pinned and frozen, fresh seeds, refusals
    "8.0a": {"showdown_commit": FROZEN["showdown_commit"], "client_commit": "568a884b42d6bda8da7952180afdf560aa51e162",
             "bo1_format": FROZEN["format_id"], "bo3_format": FROZEN["format_id"] + "bo3", "model_device": "cpu"},
    "8.0b": {"max_reused_seeds": 0},
    "8.0c": {"refusals": ("standin", "manifest", "seed", "quiet"), "exit_code": 2},
    # 8.1 one command up, one command down
    "8.1a": {"starts": 5, "online_within_s": 60, "required": 5},
    "8.1b": {"stops_ctrl_c": 5, "stops_command": 5, "max_processes_left": 0},
    "8.1c": {"sources": ("latest", "v0", "golden"), "default": "latest", "games_each": 1},
    # 8.2 full games through Showdown
    "8.2a": {"games": 20, "max_errors": 0, "max_invalid": 0},
    "8.2b": {"kinds": ("preview", "both_slots", "target", "switch", "mega", "forced_switch"), "min_each": 1},
    "8.2c": {"games": 5, "max_errors": 0, "max_unmarked_facts": 0},
    # 8.3 any legal team accepted, with a warning [C24]
    "8.3a": {"legal": 10, "illegal": 10, "required": 20},
    "8.3b": {"teams": 5, "lines_each": 1, "common_team_lines": 0, "rare_below": 1e-4},
    # 8.4 same inputs as training
    "8.4a": {"positions": 200, "identical_fraction": 1.0},
    "8.4b": {"games": 20, "passes_per_decision": 1},
    "8.4c": {"positions": 2000, "identical_fraction": 1.0},
    # 8.5 win chance shown [C8, C9]
    "8.5a": {"games": 20, "template": "I think I win {x}%", "rounding": "half_up"},
    "8.5b": {"games": 20, "max_violations": 0},
    "8.5c": {"live_default": False, "flag": "--chat-win-chance"},
    # 8.6 plays as measured [C4]
    "8.6a": {"mode": "trimmed", "trim_ratio": 0.05},
    "8.6b": {"decisions": 200, "required": 200},
    # 8.7 responsive
    "8.7a": {"p95_s": 1.0, "load": "idle"},
    "8.7b": {"p95_s": 1.0, "load": "training"},
    "8.7c": {"games": 20, "max_timeouts": 0},
    # 8.8 games stay out of training
    "8.8a": {"games": 20, "saved_fraction": 1.0},
    "8.8b": {"max_in_training": 0},
    "8.8c": {"cases": 2, "max_recorded_results": 0},
    # 8.9 no private information leaks
    "8.9a": {"games": 20, "max_leaks": 0},
    "8.9b": {"games": 20, "filtered_fraction": 1.0},
    # 8.10 Bo3 and closed sheets
    "8.10a": {"sets": 3, "max_errors": 0},
    "8.10b": {"games": 5, "max_errors": 0, "flagged_fraction": 1.0, "sheet_wait_s": 60},
    # 8.11 local and safe
    "8.11a": {"allowed_listen": ("127.0.0.1", "::1"), "max_other": 0},
    "8.11b": {"refused": True},
    "8.11c": {"max_outside_connections": 0, "sample_every_s": 1.0},
    "8.11d": {"cases": 3, "password_sources": ("environment", "keychain")},
    "8.11e": {"max_hits": 0},
    # 8.12 server version guard
    "8.12a": {"stubs": 1, "must_refuse": True},
    "8.12b": {"stubs": 1, "must_refuse": False},
    # standing rows
    "reg": {"fast_suite_target_s": 300},
    "exit": {"runs_dir_absent": True, "git_clean": True},
}

THRESHOLDS = MappingProxyType({k: MappingProxyType(dict(v)) for k, v in _T.items()})

__all__ = ["THRESHOLDS"]
