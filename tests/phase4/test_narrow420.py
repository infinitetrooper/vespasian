"""Check 4.20's call (vespasian/verify/phase4_checks.py c_4_20), written before the change (user decision 2026-12-20,
docs/decisions.md): every gen_narrow.js shard runs with the reference cross-check off (--refCheck false), at most
NARROW_PROCESSES (4) shards run at once in the formal and dev profiles, and each shard's seed comes from its shard
number alone (seedlib.derive(job_seed, "shard<i>")), so the process count cannot change a result."""
from __future__ import annotations

import json
import threading
import time
import types

from vespasian.calc import seeds as seedlib
from vespasian.verify import phase4, phase4_checks
from vespasian.verify.thresholds4 import THRESHOLDS as T


def _fake_subprocess(calls, live, peak, lock):
    def run(argv, **kw):
        with lock:
            live[0] += 1
            peak[0] = max(peak[0], live[0])
        time.sleep(0.02)
        with lock:
            live[0] -= 1
            calls.append(argv)
        g = int(argv[argv.index("--games") + 1])
        r = {"games": g, "observations": 3 * g, "truthRuledOut": 0, "errors": 0, "unusual": {"notContained": 0},
             "phase3_passed": True, "refMismatch": 0, "rangeChanged": 0, "passed": True, "refCheck": False,
             "teams": {"byPart": {"random": g, "archetype": g}}, "frozen": None}
        return types.SimpleNamespace(returncode=0, stdout=json.dumps(r) + "\n", stderr="")
    return types.SimpleNamespace(run=run)


def _call(tmp_path, monkeypatch, formal):
    calls, live, peak, lock = [], [0], [0], threading.Lock()
    monkeypatch.setattr(phase4_checks, "subprocess", _fake_subprocess(calls, live, peak, lock))
    monkeypatch.setattr(phase4, "taken_seeds", lambda: set())
    p = phase4.Phase4(tmp_path / "out", 987_654_321, formal=formal)
    if not formal:
        p.processes = 8  # the cap holds even when a dev call is allowed more processes
        monkeypatch.setattr(phase4_checks, "DEV4", {**phase4_checks.DEV4, "narrow_games": 700})
    res = p.c_4_20()
    return p, res, calls, peak[0]


def test_4_20_formal_shards_run_without_the_reference_check_on_at_most_4_processes(tmp_path, monkeypatch):
    p, res, calls, peak = _call(tmp_path, monkeypatch, formal=True)
    assert p.processes == 8
    assert len(calls) == T["4.20"]["min_games"] // phase4_checks.NARROW_SHARD
    for argv in calls:
        assert argv[argv.index("--refCheck") + 1] == "false", argv
    assert 1 < peak <= phase4_checks.NARROW_PROCESSES == 4
    assert res["measured"]["ref_check"] is False
    assert res["measured"]["processes"] == 4
    assert res["ok"] is True


def test_4_20_dev_profile_same_setting(tmp_path, monkeypatch):
    p, res, calls, peak = _call(tmp_path, monkeypatch, formal=False)
    assert len(calls) == 7
    assert all(argv[argv.index("--refCheck") + 1] == "false" for argv in calls)
    assert peak <= 4
    assert res["measured"]["ref_check"] is False


def test_4_20_shard_seed_is_a_function_of_the_shard_number_only(tmp_path, monkeypatch):
    p, res, calls, _ = _call(tmp_path, monkeypatch, formal=True)
    job = seedlib.derive(p.run_seed, "narrow")
    got = {int(a[a.index("--check") + 1][5:-1]): int(a[a.index("--seed") + 1]) for a in calls}
    assert got == {i: seedlib.derive(job, f"shard{i}") for i in range(len(calls))}
