"""Check 5.5c: the training mix is 80% current self and 20% earlier snapshots [A10], asserted in the run configuration
and measured within +/- 2 points over the run's games. Written before the code.

Contract (vespasian/selfplay/run5.py, part C):
    SNAPSHOT_SHARE = 0.2 (fixed for Phase 5; not on the attempt menu)
    run_config5(attempt_cfg, seed, *, pool="reduced" | "full", dev=False) -> the run configuration dict, with
        "snapshot_share": 0.2, the frozen settings (assert_frozen), the hold-out record (reduced pool) and the model
        arch; raises RunConfigError for a snapshot_share other than 0.2 in attempt_cfg.
    mix_report(counters) -> {"snapshot_games", "selfplay_games", "share", "passed"}  counters = TrainProgram.c;
        passed = |share - 0.2| <= 0.02 (and at least one game of each kind).
"""
from __future__ import annotations

import pytest


def test_the_share_is_fixed_in_the_configuration():
    from vespasian.selfplay.run5 import SNAPSHOT_SHARE, RunConfigError, run_config5

    assert SNAPSHOT_SHARE == 0.2
    cfg = run_config5({}, seed=5501, dev=True)
    assert cfg["snapshot_share"] == 0.2 and cfg["ppo_passes"] == 2 and cfg["pool"] == "reduced"
    assert len(cfg["holdout"]["held_out"]) == 3
    with pytest.raises(RunConfigError):
        run_config5({"snapshot_share": 0.25}, seed=5501, dev=True)


def test_measured_share_within_two_points():
    from vespasian.selfplay.run5 import mix_report

    assert mix_report({"snapshot_games": 200, "selfplay_games": 800})["passed"]
    assert mix_report({"snapshot_games": 219, "selfplay_games": 781})["passed"]
    assert not mix_report({"snapshot_games": 221, "selfplay_games": 779})["passed"]
    assert not mix_report({"snapshot_games": 0, "selfplay_games": 1000})["passed"]


def test_the_trainprogram_spreads_snapshot_games_exactly():
    """The existing TrainProgram rule gives exactly 20% over any 5 consecutive games (reused unchanged)."""
    from vespasian.selfplay.actor import TrainProgram

    p = TrainProgram("selfplay", ["a", "b"], 1, 0.95, ring=None, snapshot_share=0.2)
    picks = []
    for i in range(1000):
        p.i = i
        picks.append(p._is_snapshot_game())
    assert sum(picks) == 200 and all(sum(picks[j:j + 5]) == 1 for j in range(0, 1000, 5))
