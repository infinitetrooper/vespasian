"""Check 6.15: fixed seed schedules [A14]. Written before the code (vespasian/league/schedule.py).

Interface:
    schedule.KINDS = ("gate", "yardstick", "rating", "final")
    schedule.schedule(run_seed, kind, index, pairs=500) -> list of 2 x pairs games, each
        {"kind", "index", "pair": k, "half": 0 | 1, "team_seed": {"A": x, "B": y}, "seat_of": {"A": .., "B": ..},
         "battle_seed": s}
        computed only from (run_seed, kind, index): never from the clock, a random-number state or training state.
        index: gate = the check number; yardstick = the bot (0 random, 1 max-damage); rating = the reference
        version (0, 5, 15); final = the evaluation number. A yardstick or rating schedule therefore does not depend
        on the snapshot or promotion it is played for: one fixed set for the whole run.
    schedule.yardstick_schedule(run_seed, bot, snapshot)  = schedule(run_seed, "yardstick", bot index) (snapshot ignored)
    schedule.rating_schedule(run_seed, reference, promoted) = schedule(run_seed, "rating", reference) (promoted ignored)
    schedule.fingerprint(games) -> sha256 hex of the canonical JSON of the games
    schedule.seeds_of(games) -> set of every team and battle seed in the games
    schedule.is_schedule_seed(s) -> bool    schedule seeds are 32-bit with bit 31 set
    schedule.training_seed(run_seed, game_no, what) -> 32-bit seed with bit 31 clear, what in ("battle", "team_a",
        "team_b"): the only way training games get seeds, so no schedule seed is ever used by a training game
"""
from __future__ import annotations

import json
import random
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pytest
import torch

from vespasian.verify.thresholds6 import THRESHOLDS as T

ROOT = Path(__file__).resolve().parents[2]
RUN_SEED = 424242
M = T["6.15"]


def _fps_in_fresh_process(kind: str, indices) -> dict:
    code = ("import json,sys; from vespasian.league import schedule as s; "
            "kind=sys.argv[1]; idx=json.loads(sys.argv[2]); "
            f"print(json.dumps({{str(i): s.fingerprint(s.schedule({RUN_SEED}, kind, i)) for i in idx}}))")
    p = subprocess.run([sys.executable, "-c", code, kind, json.dumps(list(indices))], cwd=ROOT,
                       capture_output=True, text=True, check=True)
    return json.loads(p.stdout)


def test_shape_and_determinism():
    from vespasian.league import schedule

    g = schedule.schedule(RUN_SEED, "gate", 1)
    assert len(g) == 2 * M["pairs"]
    assert schedule.schedule(RUN_SEED, "gate", 1) == g
    assert {x["kind"] for x in g} == {"gate"} and {x["index"] for x in g} == {1}
    assert len({x["battle_seed"] for x in g}) == len(g)
    for x in g:
        for s in (x["battle_seed"], x["team_seed"]["A"], x["team_seed"]["B"]):
            assert isinstance(s, int) and 0 <= s < 2 ** 32 and schedule.is_schedule_seed(s)
    with pytest.raises(ValueError):
        schedule.schedule(RUN_SEED, "training", 1)
    assert tuple(schedule.KINDS) == M["kinds"]


def test_a_gate_schedules_identical_after_a_process_restart_for_100_check_numbers():
    from vespasian.league import schedule

    idx = list(range(1, M["gate_checks"] + 1))
    here = {str(i): schedule.fingerprint(schedule.schedule(RUN_SEED, "gate", i)) for i in idx}
    there = _fps_in_fresh_process("gate", idx)
    assert here == there
    assert len(set(here.values())) == len(idx)


@pytest.mark.parametrize("kind,indices", [("yardstick", (0, 1, 0)), ("rating", (0, 5, 15)), ("final", (0, 1, 2))])
def test_a_other_kinds_identical_after_a_restart_for_3_sampled_indices(kind, indices):
    from vespasian.league import schedule

    idx = sorted(set(indices))
    here = {str(i): schedule.fingerprint(schedule.schedule(RUN_SEED, kind, i)) for i in idx}
    assert here == _fps_in_fresh_process(kind, idx)


def test_b_gate_checks_use_fresh_pairs_0_repeats_across_50_checks():
    from vespasian.league import schedule

    seen = set()
    repeats = 0
    for c in range(1, M["fresh_checks"] + 1):
        for x in schedule.schedule(RUN_SEED, "gate", c):
            if x["half"] == 0:
                pair = frozenset((x["team_seed"]["A"], x["team_seed"]["B"]))
                repeats += pair in seen
                seen.add(pair)
    assert repeats == M["max_repeated_pairs"]
    assert len(seen) == M["fresh_checks"] * M["pairs"]


def test_c_yardstick_and_rating_use_one_fixed_set_for_5_snapshots():
    from vespasian.league import schedule

    for bot in (0, 1):
        fps = {schedule.fingerprint(schedule.yardstick_schedule(RUN_SEED, bot, snap)) for snap in range(M["snapshots"])}
        assert len(fps) == 1
    for ref in (0, 5, 15):
        fps = {schedule.fingerprint(schedule.rating_schedule(RUN_SEED, ref, promoted)) for promoted in (1, 2, 3, 7, 30)}
        assert len(fps) == 1
    assert (schedule.fingerprint(schedule.schedule(RUN_SEED, "yardstick", 0))
            != schedule.fingerprint(schedule.schedule(RUN_SEED, "gate", 0)))
    assert (schedule.fingerprint(schedule.schedule(RUN_SEED, "gate", 3))
            != schedule.fingerprint(schedule.schedule(RUN_SEED + 1, "gate", 3)))


def test_never_from_the_clock_or_random_state(monkeypatch):
    from vespasian.league import schedule

    before = schedule.fingerprint(schedule.schedule(RUN_SEED, "gate", 9))
    monkeypatch.setattr(time, "time", lambda: 1.0)
    monkeypatch.setattr(time, "time_ns", lambda: 1)
    monkeypatch.setattr(time, "monotonic", lambda: 2.0)
    random.seed(1)
    np.random.seed(2)
    torch.manual_seed(3)
    assert schedule.fingerprint(schedule.schedule(RUN_SEED, "gate", 9)) == before
    random.seed(999)
    np.random.seed(998)
    torch.manual_seed(997)
    assert schedule.fingerprint(schedule.schedule(RUN_SEED, "gate", 9)) == before


def test_f_no_schedule_seed_is_ever_a_training_seed():
    from vespasian.league import schedule

    sched_seeds = set()
    for c in range(1, 51):
        sched_seeds |= schedule.seeds_of(schedule.schedule(RUN_SEED, "gate", c))
    for kind, idx in (("yardstick", (0, 1)), ("rating", (0, 5, 15)), ("final", (0, 1, 2))):
        for i in idx:
            sched_seeds |= schedule.seeds_of(schedule.schedule(RUN_SEED, kind, i))
    train = {schedule.training_seed(RUN_SEED, n, w) for n in range(30_000) for w in ("battle", "team_a", "team_b")}
    assert all(not schedule.is_schedule_seed(s) for s in train)
    assert all(schedule.is_schedule_seed(s) for s in sched_seeds)
    assert not (train & sched_seeds)
    assert len(train) > 89_000                     # 90,000 draws from 2^31 values: almost all distinct
    with pytest.raises(ValueError):
        schedule.training_seed(RUN_SEED, 0, "gate")


def test_d_final_evaluation_schedule_is_fixed_and_recordable():
    from vespasian.league import schedule

    a = schedule.fingerprint(schedule.schedule(RUN_SEED, "final", 0))
    assert a == schedule.fingerprint(schedule.schedule(RUN_SEED, "final", 0))
    assert len(a) == 64 and int(a, 16) >= 0
