"""Check 7.2: resume restores everything (vespasian/ops/resume.py and Phase 7's additions to vespasian/league/loop.py),
with the scripted trainer of helpers7.py and Phase 6's scripted player (no engine). Part A. Written before the code.

Interface (additions to loop.League; with store=None the loop behaves exactly as in Phase 6):
    loop.League(run_dir, config, trainer, player=None, clock=time.monotonic, progress=None, *,
                store=None, checkpoint_every_s=600, chunk_updates=1, hooks=None, config_hash=None,
                config_override=None, witness=False, session=None)
        store: an ops.ckpt.RollingStore (kept as .store). Every persist point writes one rolling checkpoint and then mirrors
            league.json (no trainer-checkpoint.pt): the start, a check's begin, each attempt's start, each commit,
            a pause (PauseRun), and during training whenever the run time since the last checkpoint plus the last
            chunk's duration would pass checkpoint_every_s (so training never goes more than checkpoint_every_s of
            run time without a checkpoint). Payload: {"config_hash", "session", "run_time_s", "league": the
            league document, "trainer": {"weights", "optimizer", "step", "state"}, "segment": {"check", "target",
            "done"}}.
        Training runs in chunks of chunk_updates; a resumed segment trains only its remaining updates.
        A folder whose rolling store holds a valid checkpoint resumes from the newest one when the League is built
            (.resumed_from = its sidecar, None on a fresh start); its config hash must equal config_hash, else the
            constructor raises runcfg.ConfigMismatch (from runcfg.History.check), unless config_override
            (a reason) is given: then run-history.json gets a new numbered segment and later checkpoints carry the
            new hash.
        session: a string unique to this process's run (default: "<unix time>-<pid>"); every games.jsonl line and
            every check record carries it, beside the attempt number.
        witness=True (tests and verify only): at every rolling checkpoint also writes rolling/witness-<seq:08d>.json
            = resume.fields_of(league) at that moment.
        hooks: a loop.LoopHooks (no-op base class): before_chunk(league) (may raise loop.PauseRun(reason): the loop
            writes a checkpoint and re-raises; nothing is deleted), after_chunk(league, info) with info {"step"
            (the trainer's update count after the chunk), "session", "run_time_s", "chunk_s", "state"},
            on_checkpoint(league, sidecar), on_check(league, record), on_event(league, event).
    resume.FIELDS = thresholds7 "7.2" fields
    resume.fields_of(league) -> {field: JSON-able value} for every field in FIELDS, read from the live objects (the
        trainer through snapshot() and state(), the league's state machine, ratings, reports, records, checks):
        model / optimizer: tensor_sha256 of the trainer's snapshot weights / optimiser state; updates: the trainer's
        update count; league: {"versions": [[version, weights_sha256], ...], "best"}; gate_history: the state
        machine's history; plateau_count: its consecutive failures; lr: [the trainer's current
        rate, the rate in its saved optimiser state, the distinct rates its learner's optimiser holds]; entropy_coef:
        [the trainer's value, its learner's]; below45_streak; nan_guard: the guard's trigger times; ratings: the
        rating store's JSON; references: the fixed reference versions; report_schedule: the weekly reports' JSON;
        opponent_stats: the opponent mix's JSON; yardstick_history: every version's and every check's yardstick
        results; config_hash: the hash the league runs under.
    A fresh start (with a store) writes run-history.json with segment 1 {"n": 1, "config_hash", "started",
        "reason": "start"}.
    resume.compare(before, after) -> [{"field", "before", "after"}] (empty when every field is equal)
    resume.tensor_sha256(obj) -> hex   canonical sha256 over nested dicts / lists of tensors and plain values
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from tests.phase7.helpers7 import (Died, FakeClock, ScriptedPlayer, ScriptedTrainer7, child_run, gate_script,  # noqa: F401
                                   loop_config)

ROOT = Path(__file__).resolve().parents[2]


def _league(run_dir, trainer, clock, *, script=None, k=5, hooks=None, config_hash="hash-A", override=None,
            crash_at=None, every=600.0):
    from vespasian.league import loop
    from vespasian.ops import ckpt

    player = ScriptedPlayer(trainer, gate=script or {}, crash_at=crash_at)
    return loop.League(run_dir, loop_config(k_updates=k), trainer, player=player, clock=clock,
                       store=ckpt.RollingStore(Path(run_dir) / "rolling", keep=3), checkpoint_every_s=every,
                       chunk_updates=1, hooks=hooks, config_hash=config_hash, config_override=override, witness=True)


def _recorder():
    from vespasian.league import loop

    class Rec(loop.LoopHooks):
        def __init__(self):
            self.steps, self.ckpts, self.checks = [], [], []

        def after_chunk(self, league, info):
            self.steps.append((info["step"], info["session"]))

        def on_checkpoint(self, league, sidecar):
            self.ckpts.append(dict(sidecar))

        def on_check(self, league, record):
            self.checks.append(record["check"])

    return Rec()


def _witness(run_dir, seq):
    return json.loads((Path(run_dir) / "rolling" / f"witness-{seq:08d}.json").read_text())


# promotions at checks 1-3 (V1-V3); then 7 failures in a row: rollbacks at checks 5 and 9 (two below 45% in a row
# each time)
SCRIPT = gate_script(40, promote=(1, 2, 3), below45=(4, 5, 8, 9))


def test_resume_restores_every_field_after_50_updates(tmp_path):
    from vespasian.ops import resume
    from vespasian.verify.thresholds7 import THRESHOLDS as T

    run = tmp_path / "run"
    clock = FakeClock()
    tr = ScriptedTrainer7(seed=1, clock=clock, die_at_update=53, nan_at_updates=(9, 23, 41))
    lg = _league(run, tr, clock, script=SCRIPT)
    with pytest.raises(Died):
        lg.run(checks=20)
    assert tr.updates == 52
    clock2 = FakeClock(5_000.0)
    tr2 = ScriptedTrainer7(seed=99, clock=clock2)              # different start weights: only a restore equals
    lg2 = _league(run, tr2, clock2, script=SCRIPT)
    seq = lg2.resumed_from["seq"]
    assert seq == max(v["seq"] for v in lg2.store.valid())
    before = _witness(run, seq)
    after = resume.fields_of(lg2)
    assert set(after) == set(T["7.2"]["fields"]) == set(before)
    assert resume.compare(before, after) == []
    assert after["updates"] >= 50
    # the comparison can fail: a single changed field is reported
    changed = dict(after, lr=[after["lr"][0] * 2, *after["lr"][1:]])
    assert [d["field"] for d in resume.compare(before, changed)] == ["lr"]


def test_the_state_restored_is_not_trivial(tmp_path):
    """The scripted outcomes give the 50 updates a promotion history, rollbacks, an adapted learning rate, not-a-number triggers
    and opponent statistics, so every field 7.2 lists has something to restore."""
    from vespasian.ops import resume

    run = tmp_path / "run"
    clock = FakeClock()
    tr = ScriptedTrainer7(seed=1, clock=clock, die_at_update=53, nan_at_updates=(9, 23, 41))
    with pytest.raises(Died):
        _league(run, tr, clock, script=SCRIPT).run(checks=20)
    lg2 = _league(run, ScriptedTrainer7(seed=99, clock=FakeClock()), FakeClock(), script=SCRIPT)
    f = resume.fields_of(lg2)
    assert len(f["league"]["versions"]) == 4                       # V0 + promotions at checks 1, 2, 3
    assert f["lr"][0] != 3e-4 and f["gate_history"] and f["plateau_count"] == 7
    assert len(f["nan_guard"]) == 3
    assert f["opponent_stats"]["past_games"] > 0
    assert len(f["references"]) >= 1 and f["ratings"]


def test_a_resumed_segment_trains_only_its_remaining_updates_and_work_lost_is_under_one_interval(tmp_path):
    run = tmp_path / "run"
    clock = FakeClock()
    rec = _recorder()
    tr = ScriptedTrainer7(seed=1, clock=clock, advance_s=37.0, die_at_update=31)
    with pytest.raises(Died):
        _league(run, tr, clock, k=40, hooks=rec).run(checks=3)
    killed_run_time = 30 * 37.0
    clock2 = FakeClock(9_000.0)
    tr2 = ScriptedTrainer7(seed=5, clock=clock2, advance_s=37.0)
    lg2 = _league(run, tr2, clock2, k=40)
    resumed_updates = tr2.updates
    assert 0 < resumed_updates <= 30
    assert killed_run_time - lg2.resumed_from["run_time_s"] <= 600.0
    lg2.run(checks=1)
    assert lg2.checks[0]["step"] == 40                              # the segment ended at K, not K after resume
    # during training, never more than 600 s of run time between checkpoints
    times = [c["run_time_s"] for c in rec.ckpts]
    gaps = [b - a for a, b in zip(times, times[1:])]
    assert gaps and max(gaps) <= 600.0


def test_version_numbers_have_no_gap_or_duplicate_across_a_kill(tmp_path):
    run = tmp_path / "run"
    script = gate_script(20, promote=(2, 5, 9, 12, 14))
    clock = FakeClock()
    tr = ScriptedTrainer7(seed=1, clock=clock, die_at_update=33)
    with pytest.raises(Died):
        _league(run, tr, clock, script=script).run(checks=20)
    lg2 = _league(run, ScriptedTrainer7(seed=2, clock=FakeClock()), FakeClock(), script=script)
    lg2.run(checks=15 - lg2.state.checks)
    vs = [r["version"] for r in lg2.records]
    assert vs == list(range(len(vs))) and len(vs) == 6


def test_steps_continue_without_a_gap_after_a_kill(tmp_path):
    run = tmp_path / "run"
    rec = _recorder()
    clock = FakeClock()
    with pytest.raises(Died):
        _league(run, ScriptedTrainer7(seed=1, clock=clock, die_at_update=29), clock, k=40, hooks=rec).run(checks=3)
    lg2 = _league(run, ScriptedTrainer7(seed=3, clock=FakeClock()), FakeClock(), k=40, hooks=rec)
    first_resumed = lg2.trainer.updates + 1
    lg2.run(checks=1)
    sessions = []
    for _, s in rec.steps:
        if s not in sessions:
            sessions.append(s)
    assert len(sessions) == 2 and sessions[1] == lg2.session
    latest = {}
    for step, s in rec.steps:                                       # the latest session wins for a repeated step
        if step not in latest or sessions.index(s) >= sessions.index(latest[step]):
            latest[step] = s
    steps = sorted(latest)
    assert steps == list(range(1, steps[-1] + 1))
    assert min(st for st, s in rec.steps if s == lg2.session) == first_resumed


PROMOTE_FIRST = gate_script(5, promote=(1, 2))


def _gate_calls(run_dir, check):
    """The player call numbers (1-based) of `check`'s gate calls, from a dry run of the same script."""
    clock = FakeClock()
    tr = ScriptedTrainer7(seed=1, clock=clock)
    lg = _league(run_dir, tr, clock, script=PROMOTE_FIRST)
    lg.run(checks=check)
    return [i for i, c in enumerate(lg.player.calls, start=1) if c["kind"] == "gate" and c["index"] == check]


def test_an_interrupted_check_is_replayed_and_no_game_is_counted_twice(tmp_path):
    from vespasian.league import loop

    calls = _gate_calls(tmp_path / "dry", 2)
    assert len(calls) == 2                       # check 2 plays the best (V1) and the older V0
    run = tmp_path / "run"
    clock = FakeClock()
    # the crash comes in check 2's second gate call, so its first call's games are already in the log
    lg = _league(run, ScriptedTrainer7(seed=1, clock=clock), clock, script=PROMOTE_FIRST, crash_at=(calls[1], 1))
    with pytest.raises(RuntimeError):
        lg.run(checks=3)
    lg2 = _league(run, ScriptedTrainer7(seed=4, clock=FakeClock()), FakeClock(), script=PROMOTE_FIRST)
    lg2.run(checks=3 - lg2.state.checks)
    log = loop.games_log(run)
    total_gate = 0
    for rec in lg2.checks:
        opponents = [rec["vs_best"]] + list(rec["vs_older"])
        for o in opponents:
            mine = [g for g in log if g["check"] == rec["check"] and g["purpose"] == "gate"
                    and g["session"] == rec["session"] and g["attempt"] == rec["attempt"]
                    and g["b"] == f"I{o['opponent']}"]
            idx = sorted(g["game"] for g in mine)
            assert idx == list(range(o["games"])), (rec["check"], o["opponent"])
            total_gate += len(mine)
    c2 = next(r for r in lg2.checks if r["check"] == 2)
    assert c2["attempt"] == 2 and c2["session"] == lg2.session
    interrupted = [g for g in log if g["check"] == 2 and g["attempt"] == 1]
    assert interrupted and all(g["session"] != lg2.session for g in interrupted)
    assert lg2.eval_games["gate"] == total_gate


def test_a_different_config_hash_is_refused_unless_overridden(tmp_path):
    from vespasian.ops import runcfg

    run = tmp_path / "run"
    clock = FakeClock()
    _league(run, ScriptedTrainer7(seed=1, clock=clock), clock).run(checks=1)
    with pytest.raises(runcfg.ConfigMismatch) as e:
        _league(run, ScriptedTrainer7(seed=1, clock=FakeClock()), FakeClock(), config_hash="hash-B")
    assert "hash-A" in str(e.value) and "hash-B" in str(e.value)
    lg = _league(run, ScriptedTrainer7(seed=1, clock=FakeClock()), FakeClock(), config_hash="hash-B",
                 override="new PPO settings after a plateau")
    lg.run(checks=1)
    hist = json.loads((run / "run-history.json").read_text())["segments"]
    assert [s["n"] for s in hist] == [1, 2] and hist[1]["config_hash"] == "hash-B"
    assert hist[1]["reason"] == "new PPO settings after a plateau"
    newest = lg.store.valid()[0]
    assert newest["config_hash"] == "hash-B"


def test_every_rolling_checkpoint_is_stamped_and_complete(tmp_path):
    import torch

    run = tmp_path / "run"
    clock = FakeClock()
    rec = _recorder()
    _league(run, ScriptedTrainer7(seed=1, clock=clock), clock, hooks=rec, k=20).run(checks=2)
    assert rec.ckpts and all(c["config_hash"] == "hash-A" for c in rec.ckpts)
    for v in _league(run, ScriptedTrainer7(seed=1, clock=FakeClock()), FakeClock(), k=20).store.valid():
        raw = torch.load(v["path"], map_location="cpu", weights_only=True)
        for key in ("config_hash", "session", "run_time_s", "league", "trainer", "segment"):
            assert key in raw, key
        assert set(raw["trainer"]) >= {"weights", "optimizer", "step", "state"}
    assert not (run / "trainer-checkpoint.pt").exists()
    assert (run / "league.json").exists()


def test_a_pause_from_a_hook_writes_a_checkpoint_and_deletes_nothing(tmp_path):
    from vespasian.league import loop

    class Pauser(loop.LoopHooks):
        def before_chunk(self, league):
            if league.trainer.updates == 7:
                raise loop.PauseRun("disk_cap")

    run = tmp_path / "run"
    clock = FakeClock()
    with pytest.raises(loop.PauseRun):
        _league(run, ScriptedTrainer7(seed=1, clock=clock), clock, hooks=Pauser()).run(checks=5)
    files = {p.relative_to(run) for p in run.rglob("*") if p.is_file() and "rolling" not in p.parts}
    lg2 = _league(run, ScriptedTrainer7(seed=8, clock=FakeClock()), FakeClock())
    assert lg2.trainer.updates == 7
    still = {p.relative_to(run) for p in run.rglob("*") if p.is_file() and "rolling" not in p.parts}
    assert files <= still
    lg2.run(checks=2)
    assert lg2.trainer.updates >= 10


def test_without_a_store_the_loop_is_phase_6s(tmp_path):
    from vespasian.league import loop

    run = tmp_path / "run"
    clock = FakeClock()
    tr = ScriptedTrainer7(seed=1, clock=clock)
    lg = loop.League(run, loop_config(k_updates=3), tr, player=ScriptedPlayer(tr), clock=clock)
    lg.run(checks=1)
    assert (run / "trainer-checkpoint.pt").exists() and not (run / "rolling").exists()


def test_kill_9_after_50_updates_then_resume_field_by_field(tmp_path):
    """A real kill -9 of a child process running the loop (scripted trainer, fake clock: 37 s of run time per
    update), at or after its 50th update; the resumed League's fields equal the witness of the checkpoint it resumed
    from, which is the newest valid one; the work lost is at most one checkpoint interval (600 s of run time)."""
    from vespasian.ops import resume

    run = tmp_path / "run"
    code = ("import sys; sys.path.insert(0, sys.argv[1]); from tests.phase7.helpers7 import child_run; "
            "child_run(sys.argv[2], k_updates=7, max_updates=400)")
    child = subprocess.Popen([sys.executable, "-u", "-c", code, str(ROOT), str(run)], cwd=ROOT,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    last = 0
    try:
        for line in child.stdout:
            if line.startswith("UPDATES"):
                last = int(line.split()[1])
                if last >= 50:
                    os.kill(child.pid, signal.SIGKILL)          # this test's own child, by its pid
                    break
    finally:
        if child.poll() is None:
            child.kill()
        rest, err = child.communicate(timeout=60)
    for line in rest.splitlines():
        if line.startswith("UPDATES"):
            last = int(line.split()[1])
    assert last >= 50, err[-2000:]
    lg2 = _league(run, ScriptedTrainer7(seed=99, clock=FakeClock()), FakeClock(), k=7,
                  script=gate_script(100, promote=(2, 5, 9), below45=(3, 4)))
    seq = lg2.resumed_from["seq"]
    assert seq == max(v["seq"] for v in lg2.store.valid())
    assert resume.compare(_witness(run, seq), resume.fields_of(lg2)) == []
    assert (last - lg2.trainer.updates) * 37.0 <= 600.0


# ---- added with the code (Part A) -------------------------------------------------------------------------------
def test_tensor_sha256_is_canonical_and_sensitive():
    import torch

    from vespasian.ops import resume

    a = {"w": torch.arange(4, dtype=torch.float32), "n": 3, "t": (1, 2)}
    assert resume.tensor_sha256(a) == resume.tensor_sha256({"t": (1, 2), "n": 3, "w": torch.arange(4.0)})
    for other in ({**a, "w": torch.arange(4, dtype=torch.float64)}, {**a, "w": torch.arange(4.0).reshape(2, 2)},
                  {**a, "n": 3.0}, {**a, "t": [1, 2]}, {**a, "w": torch.arange(4.0) + 1e-7}):
        assert resume.tensor_sha256(other) != resume.tensor_sha256(a)


def test_a_continue_after_a_plateau_survives_a_resume(tmp_path):
    """In store mode the loop resumes from its newest rolling checkpoint, not from league.json, so a continue (by
    the method or by `python -m vespasian.league.loop continue`) is written into a new checkpoint."""
    from vespasian.league import loop

    run = tmp_path / "run"
    stop12 = gate_script(30)                                   # every check fails: the plateau stop at check 12
    clock = FakeClock()
    lg = _league(run, ScriptedTrainer7(seed=1, clock=clock), clock, script=stop12, k=1)
    assert lg.run(checks=20)["ended_by"] == "plateau"
    lg2 = _league(run, ScriptedTrainer7(seed=2, clock=FakeClock()), FakeClock(), script=stop12, k=1)
    assert lg2.state.stopped == "plateau"
    lg2.continue_after_plateau("smaller steps")
    lg3 = _league(run, ScriptedTrainer7(seed=3, clock=FakeClock()), FakeClock(), script=stop12, k=1)
    assert lg3.state.stopped is None and lg3.state.consecutive_failures == 0
    assert lg3.run(checks=12)["ended_by"] == "plateau"
    p = subprocess.run([sys.executable, "-m", "vespasian.league.loop", "continue", str(run), "--reason", "again"],
                       cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stderr
    lg4 = _league(run, ScriptedTrainer7(seed=4, clock=FakeClock()), FakeClock(), script=stop12, k=1)
    assert lg4.state.stopped is None and [e["reason"] for e in lg4.events if e["event"] == "continue"] == \
        ["smaller steps", "again"]
    assert isinstance(lg4, loop.League)


def test_a_league_json_without_a_valid_checkpoint_is_refused(tmp_path):
    from vespasian.league import loop

    run = tmp_path / "run"
    clock = FakeClock()
    _league(run, ScriptedTrainer7(seed=1, clock=clock), clock).run(checks=1)
    for p in (run / "rolling").glob("ckpt-*.json"):
        p.unlink()
    with pytest.raises(loop.LeagueError):
        _league(run, ScriptedTrainer7(seed=1, clock=FakeClock()), FakeClock())


def test_hooks_see_every_chunk_checkpoint_check_and_event(tmp_path):
    from vespasian.league import loop

    class All(loop.LoopHooks):
        def __init__(self):
            self.n = {"before": 0, "after": 0, "ckpt": 0, "check": 0, "event": []}

        def before_chunk(self, league):
            self.n["before"] += 1

        def after_chunk(self, league, info):
            self.n["after"] += 1
            assert set(info) == {"step", "session", "run_time_s", "chunk_s", "state"}

        def on_checkpoint(self, league, sidecar):
            self.n["ckpt"] += 1

        def on_check(self, league, record):
            self.n["check"] += 1
            assert record["session"] == league.session

        def on_event(self, league, event):
            self.n["event"].append(event["event"])

    h = All()
    clock = FakeClock()
    _league(tmp_path / "run", ScriptedTrainer7(seed=1, clock=clock), clock, hooks=h, k=3,
            script=gate_script(10, below45=(1, 2, 3))).run(checks=3)
    assert h.n["before"] == h.n["after"] == 9 and h.n["check"] == 3
    assert h.n["ckpt"] >= 1 + 3 * 3 and h.n["event"] == ["rollback", "rollback"]


def test_the_verify_job_passes(tmp_path):
    """resume.run_checks: 7.2a-d with a real kill -9 of its own child, and the loop's side of 7.9a and 7.9b."""
    from vespasian.ops import resume

    pids = []
    rows = resume.run_checks(7272, tmp_path, dev=True, updates=36, record_pid=lambda pid, what: pids.append(pid))
    assert [r["id"] for r in rows] == ["7.2a", "7.2b", "7.2c", "7.2d", "7.9a:loop", "7.9b:loop"]
    assert all(r["pass"] for r in rows), [r for r in rows if not r["pass"]]
    assert len(pids) == 1


def test_a_resumed_run_keeps_the_weekly_reports_starting_point_from_its_checkpoint(tmp_path):
    """Phase 6's merge step takes the weekly reports' starting point at V0 when the run starts (a fresh start only).
    A resumed run takes it from its checkpoint and never re-takes it, so promotions, games and rating gained before
    the kill still count in the first week (merge of wip/phase-6 into wip/phase-7; test written first)."""
    run = tmp_path / "run"
    script = gate_script(20, promote=(1, 2))
    clock = FakeClock()
    lg = _league(run, ScriptedTrainer7(seed=1, clock=clock, die_at_update=13), clock, script=script)
    _, start = lg.store.latest()                                   # the fresh start's own checkpoint
    v0 = start["league"]["reports"]["base"]
    assert v0 is not None, "the start checkpoint must already hold the starting point (V0)"
    assert v0["rating"] == 0.0 and v0["promotions"] == 0 and v0["rollbacks"] == 0
    assert v0["games"] == lg.records[0]["games"]["yardstick"] + lg.records[0]["games"]["top_choice"]
    with pytest.raises(Died):
        lg.run(checks=20)                                         # dies in check 3, after promotions at 1 and 2
    clock2 = FakeClock(50_000.0)
    lg2 = _league(run, ScriptedTrainer7(seed=7, clock=clock2), clock2, script=script)
    assert lg2.resumed_from is not None and lg2.state.promotions == 2
    assert lg2.reports.to_json()["base"] == v0                     # from the checkpoint, not re-taken on resume
    clock2.t += 8 * 86_400                                          # past the first week of run time
    lg2.run(checks=1)
    reps = sorted((run / "reports").glob("report-week-*.json"))
    assert [p.name for p in reps] == ["report-week-001.json"]
    r = json.loads(reps[0].read_text())
    assert r["promotions_this_week"] == r["promotions"] == 2       # both promotions before the kill are counted
    assert r["rating_gained"] == r["rating_gained_total"] == r["rating"] > 0
    assert r["games_this_week"] == r["games"] - v0["games"]


class GoesOn(ScriptedTrainer7):
    """A trainer that has made `ahead` more updates by the time the loop looks again, as the learner's process may."""

    more = 0

    def train_updates(self, n, ahead=0):
        seen = min(self.more, n)
        out = super().train_updates(n - seen)
        out = {**out, "updates": self.more + n - seen}
        super().train_updates(ahead)
        self.more = ahead
        return out

    def settle(self):
        more, self.more = self.more, 0
        return more

    def pause(self):
        assert self.more == 0, "held with updates the segment does not know of"
        super().pause()

    def snapshot(self):
        assert self.more == 0
        return super().snapshot()


@pytest.mark.parametrize("every", [600.0, 1.0, 100.0])
def test_a_trainer_that_goes_on_between_chunks_makes_exactly_the_segments_updates(tmp_path, every):
    """Also with a checkpoint before each chunk, and over a pause in the middle of a segment."""
    from vespasian.league import loop

    class Pauser(loop.LoopHooks):
        def after_chunk(self, league, info):
            if info["step"] >= 8:
                raise loop.PauseRun("disk_cap")

    run, clock = tmp_path / "run", FakeClock()
    with pytest.raises(loop.PauseRun):
        _league(run, GoesOn(seed=1, clock=clock, advance_s=37.0), clock, k=5, every=every, hooks=Pauser()).run(checks=3)
    clock = FakeClock()
    lg = _league(run, GoesOn(seed=1, clock=clock, advance_s=37.0), clock, k=5, every=every)
    assert 8 <= lg.trainer.updates <= 10
    lg.run(checks=2)
    assert lg.trainer.updates == 15 and [s["updates"] for s in lg.segments] == [5, 5, 5]
