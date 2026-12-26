"""Checks 1.5a (small), 1.5b (one trial) and 1.5c (planted faults are detected).

Contract (tests/phase1/bridge_harness.py):
    echo(round_trips, workers=8, fault=None, seed=0) -> {"round_trips", "lost", "duplicated", "crosswired"}
        Real Node workers (engine/src/worker.js in echo mode) over the real TCP bridge; every reply is
        checked against its game id, side and sequence number. fault in {"drop", "duplicate", "crosswire"}
        makes the Node side misbehave once per 1,000 round trips (negative control).
    kill_trial(seed=0) -> {"killed_pid", "discarded_games", "replaced", "resumed_within_s", "deadlock",
        "games_after"}: runs real games with the do-nothing policy, sends SIGKILL to one worker mid-game,
        and measures how long until games are being played again.
Formal counts (1,000,000 round trips; 10 trials) run in `verify phase-1`.
"""
from __future__ import annotations

import pytest


def test_echo_small_has_no_faults():
    from tests.phase1.bridge_harness import echo

    r = echo(20_000, workers=8, seed=1)
    assert r["round_trips"] == 20_000
    assert (r["lost"], r["duplicated"], r["crosswired"]) == (0, 0, 0)


@pytest.mark.parametrize("fault,key", [("drop", "lost"), ("duplicate", "duplicated"), ("crosswire", "crosswired")])
def test_planted_faults_are_detected(fault, key):
    from tests.phase1.bridge_harness import echo

    r = echo(5_000, workers=8, fault=fault, seed=2)
    assert r[key] > 0, r


def test_kill_one_worker_recovers():
    from tests.phase1.bridge_harness import kill_trial

    r = kill_trial(seed=3)
    assert r["deadlock"] is False
    assert r["replaced"] is True
    assert r["discarded_games"] >= 1
    assert r["resumed_within_s"] <= 10
    assert r["games_after"] >= 1
