"""Phase 8 pass marks are the plan's (written before the code; docs/verification/phase-8.md, "Every check").

vespasian/verify/thresholds8.py holds THRESHOLDS: a read-only mapping from check id to a read-only mapping of its pass
marks and counts. This test pins every number to the plan's wording, so a change to a pass mark fails here first.
"""
from __future__ import annotations

from types import MappingProxyType

import pytest


@pytest.fixture(scope="module")
def T():
    from vespasian.verify.thresholds8 import THRESHOLDS

    return THRESHOLDS


def test_every_check_has_marks_and_they_are_read_only(T):
    from vespasian.verify import phase8

    assert isinstance(T, MappingProxyType)
    assert set(T) == set(phase8.CHECK_IDS)
    for k, v in T.items():
        assert isinstance(v, MappingProxyType), k
    with pytest.raises(TypeError):
        T["8.1a"]["starts"] = 1  # type: ignore[index]


def test_pinned_and_frozen(T):
    from vespasian.config import FROZEN

    a = T["8.0a"]
    assert a["showdown_commit"] == FROZEN["showdown_commit"] == "24c80eefdadc02bbcac1d3a3e69c9f89dad244f7"
    assert a["client_commit"] == "568a884b42d6bda8da7952180afdf560aa51e162"
    assert a["bo1_format"] == FROZEN["format_id"] == "gen9championsvgc2026regmd"
    assert a["bo3_format"] == "gen9championsvgc2026regmdbo3"
    assert a["model_device"] == "cpu"


def test_one_command(T):
    assert dict(T["8.1a"]) == {"starts": 5, "online_within_s": 60, "required": 5}
    assert dict(T["8.1b"]) == {"stops_ctrl_c": 5, "stops_command": 5, "max_processes_left": 0}
    assert dict(T["8.1c"]) == {"sources": ("latest", "v0", "golden"), "default": "latest", "games_each": 1}


def test_full_games(T):
    assert dict(T["8.2a"]) == {"games": 20, "max_errors": 0, "max_invalid": 0}
    assert dict(T["8.2b"]) == {"kinds": ("preview", "both_slots", "target", "switch", "mega", "forced_switch"),
                               "min_each": 1}
    assert dict(T["8.2c"]) == {"games": 5, "max_errors": 0, "max_unmarked_facts": 0}


def test_teams(T):
    assert dict(T["8.3a"]) == {"legal": 10, "illegal": 10, "required": 20}
    assert dict(T["8.3b"]) == {"teams": 5, "lines_each": 1, "common_team_lines": 0, "rare_below": 1e-4}


def test_same_inputs(T):
    assert dict(T["8.4a"]) == {"positions": 200, "identical_fraction": 1.0}
    assert dict(T["8.4b"]) == {"games": 20, "passes_per_decision": 1}
    assert dict(T["8.4c"]) == {"positions": 2000, "identical_fraction": 1.0}


def test_win_chance(T):
    assert dict(T["8.5a"]) == {"games": 20, "template": "I think I win {x}%", "rounding": "half_up"}
    assert dict(T["8.5b"]) == {"games": 20, "max_violations": 0}
    assert dict(T["8.5c"]) == {"live_default": False, "flag": "--chat-win-chance"}


def test_sampling(T):
    assert dict(T["8.6a"]) == {"mode": "trimmed", "trim_ratio": 0.05}
    assert dict(T["8.6b"]) == {"decisions": 200, "required": 200}


def test_reply_time(T):
    assert dict(T["8.7a"]) == {"p95_s": 1.0, "load": "idle"}
    assert dict(T["8.7b"]) == {"p95_s": 1.0, "load": "training"}
    assert dict(T["8.7c"]) == {"games": 20, "max_timeouts": 0}


def test_saved_games(T):
    assert dict(T["8.8a"]) == {"games": 20, "saved_fraction": 1.0}
    assert dict(T["8.8b"]) == {"max_in_training": 0}
    assert dict(T["8.8c"]) == {"cases": 2, "max_recorded_results": 0}


def test_leaks(T):
    assert dict(T["8.9a"]) == {"games": 20, "max_leaks": 0}
    assert dict(T["8.9b"]) == {"games": 20, "filtered_fraction": 1.0}


def test_bo3_and_closed(T):
    assert dict(T["8.10a"]) == {"sets": 3, "max_errors": 0}
    assert dict(T["8.10b"]) == {"games": 5, "max_errors": 0, "flagged_fraction": 1.0, "sheet_wait_s": 60}


def test_local_and_safe(T):
    assert dict(T["8.11a"]) == {"allowed_listen": ("127.0.0.1", "::1"), "max_other": 0}
    assert dict(T["8.11b"]) == {"refused": True}
    assert dict(T["8.11c"]) == {"max_outside_connections": 0, "sample_every_s": 1.0}
    assert dict(T["8.11d"]) == {"cases": 3, "password_sources": ("environment", "keychain")}
    assert dict(T["8.11e"]) == {"max_hits": 0}


def test_version_guard(T):
    assert dict(T["8.12a"]) == {"stubs": 1, "must_refuse": True}
    assert dict(T["8.12b"]) == {"stubs": 1, "must_refuse": False}


def test_standing_rows(T):
    assert dict(T["reg"]) == {"fast_suite_target_s": 300}
    assert dict(T["exit"]) == {"runs_dir_absent": True, "git_clean": True}
