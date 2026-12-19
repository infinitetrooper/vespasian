"""The clean formal run's rules (user decisions 2026-12-16, decisions.md rows "Phase 3 clean formal run: ..."):
3.7 once at the end, after every other check has passed, on the same build, after a cool start; a failure stops the
run at the next 100,000-situation checkpoint; every job's full output is kept; the checkpoint stop file replaces the
old "stop at the first mismatch" rule in the progress writers. Fake checks and fake jobs; no harness is run."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from vespasian.verify import phase3

ROOT = Path(__file__).resolve().parents[2]
H = "a" * 64
OK = {"ok": True, "measured": {}, "counts": {}, "artifacts": {}}


def _formal(monkeypatch, tmp_path, build=H):
    monkeypatch.setattr(phase3, "preflight", lambda todo, formal: {"source_hash": H, "addon_hash": H})
    monkeypatch.setattr(phase3, "build_state", lambda: {"source_hash": build, "addon_hash": build})
    monkeypatch.setattr(phase3, "load_attempts", lambda *a: {"checks": {}})
    monkeypatch.setattr(phase3.seedlib, "check_fresh", lambda *a, **k: None)
    monkeypatch.setattr(phase3, "fast_test_seeds", lambda: set())
    monkeypatch.setattr(phase3, "used_seeds", lambda: set())
    monkeypatch.setattr(phase3, "gate", lambda *a, **k: {"ok": True, "failed": [], "items": {}, "seconds": 0})
    attempts = []
    monkeypatch.setattr(phase3, "record_attempt", lambda cid, rec, *a, **k: attempts.append((cid, rec["status"])))
    monkeypatch.setattr(phase3, "QUIET", tmp_path / "QUIET-3.7")
    monkeypatch.setattr(phase3, "COOL_POLL_S", 0)
    monkeypatch.setattr(phase3, "other_heavy_processes", lambda: [])
    pmset = "Now drawing from 'AC Power'\n -InternalBattery-0 (id=1)\t100%; charged; 0:00 remaining present: true"
    monkeypatch.setattr(phase3, "_cool_reading", lambda: {"pmset_batt": pmset, "thermal_state": "nominal", "ac": True,
                                                          "at": "now"})
    return attempts


def test_3_7_runs_once_at_the_end_with_3_18_after_it_then_the_summaries():
    order = phase3._order([c for c in phase3.VERIFY_IDS if c != "exit"])
    i7 = order.index("3.7")
    assert order[i7 + 1] == "3.18" and order[i7 - 1] == "reg"
    assert order[i7 + 2:] == ["3.0a", "3.0b", "3.0c", "3.0d", "3.21"]
    assert order[:4] == ["3.20a", "3.20b", "3.20c", "3.20d"]
    assert sorted(order) == sorted(c for c in phase3.VERIFY_IDS if c != "exit") and order.count("3.7") == 1


def test_3_7_does_not_run_unless_every_check_before_it_passed(tmp_path, monkeypatch):
    attempts = _formal(monkeypatch, tmp_path)
    ran = []

    def fake(cid, ok):
        def f(self):
            ran.append(cid)
            return dict(OK, ok=ok)
        return f

    monkeypatch.setattr(phase3.Phase3, "c_3_1d", fake("3.1d", False))
    monkeypatch.setattr(phase3.Phase3, "c_3_10a", fake("3.10a", True))
    monkeypatch.setattr(phase3.Phase3, "c_3_7", fake("3.7", True))
    monkeypatch.setattr(phase3.Phase3, "c_3_18", fake("3.18", True))
    v, code = phase3.run(only=["3.7", "3.18", "3.10a", "3.1d"], out_dir=tmp_path, run_seed=5)
    assert ran == ["3.10a", "3.1d"] and code == 1
    assert v["checks"]["3.7"]["status"] == "not_run" and "every other check" in v["checks"]["3.7"]["note"]
    assert v["checks"]["3.18"]["status"] == "not_run" and "decided by 3.7" in v["checks"]["3.18"]["note"]
    assert attempts == [("3.10a", "pass"), ("3.1d", "fail")]  # a check not run is never an attempt
    assert not (tmp_path / "QUIET-3.7").exists()


def test_3_7_does_not_run_on_a_changed_build(tmp_path, monkeypatch):
    _formal(monkeypatch, tmp_path, build="b" * 64)  # the source tree changed after the call started
    monkeypatch.setattr(phase3.Phase3, "c_3_10a", lambda self: OK)
    monkeypatch.setattr(phase3.Phase3, "c_3_7", lambda self: pytest.fail("3.7 ran on another build"))
    v, code = phase3.run(only=["3.10a", "3.7"], out_dir=tmp_path, run_seed=5)
    assert code == 1 and v["checks"]["3.7"]["status"] == "not_run" and "own build" in v["checks"]["3.7"]["note"]


def test_3_7_runs_last_when_everything_passed(tmp_path, monkeypatch):
    _formal(monkeypatch, tmp_path)
    ran = []
    for cid in ("3.10a", "3.1d", "3.7", "3.18", "3.21"):
        monkeypatch.setattr(phase3.Phase3, "c_" + cid.replace(".", "_"),
                            (lambda c: (lambda self, *a: (ran.append(c), OK)[1]))(cid))
    v, code = phase3.run(only=["3.21", "3.7", "3.18", "3.10a", "3.1d"], out_dir=tmp_path, run_seed=5)
    assert code == 0 and ran == ["3.10a", "3.1d", "3.7", "3.18", "3.21"]
    assert v["checks"]["3.7"]["start_conditions"]["met"] is True


def _progress(p, check, seed, done, mismatches=0):
    with Path(p.progress).open("a") as f:
        f.write(json.dumps({"time": 1.0, "check": check, "run_seed": seed, "done": done, "target": 1,
                            "mismatches": mismatches, "errors": 0, "rate_per_s": 0.0, "build_hash": H}) + "\n")


def test_a_failure_stops_the_call_at_the_next_checkpoint(tmp_path, monkeypatch):
    attempts = _formal(monkeypatch, tmp_path)
    ran = []

    def first(self):  # 40,000 situations, then a mismatch shows in a progress line: the stop is armed (at 100,000)
        ran.append("3.14a")
        self.ctl.track("3.14a/0", 1)
        _progress(self, "3.14a/0", 1, 40_000, mismatches=1)
        assert self.ctl.poll() is None and self.ctl.stop_at == 100_000
        r = dict(OK, ok=False)
        r["measured"] = {"mismatches": 1, "examples": [{"type": "mismatch", "context": {"move": "icywind"},
                                                         "diffs": [{"field": "rolls"}]}]}
        return r

    def second(self):  # goes on (a few more problems are gathered) until it crosses 100,000
        ran.append("3.4c")
        self.ctl.track("3.4c/0", 2)
        _progress(self, "3.4c/0", 2, 30_000)
        assert self.ctl.poll() is None
        _progress(self, "3.4c/0", 2, 61_000)
        assert self.ctl.poll() is not None and (tmp_path / "STOP").exists()
        return OK

    monkeypatch.setattr(phase3.Phase3, "c_3_14a", first)
    monkeypatch.setattr(phase3.Phase3, "c_3_4c", second)
    monkeypatch.setattr(phase3.Phase3, "c_3_10a", lambda self: pytest.fail("a check ran after the checkpoint stop"))
    v, code = phase3.run(only=["3.14a", "3.4c", "3.10a"], out_dir=tmp_path, run_seed=5)
    assert ran == ["3.14a", "3.4c"]
    assert code == 1
    stop = v["stopped_at_checkpoint"]
    assert stop["checkpoint"] == 100_000 and stop["total"] == 101_000
    assert v["checks"]["3.10a"]["status"] == "not_run" and "100,000-situation checkpoint" in v["checks"]["3.10a"]["note"]
    assert v["checks"]["3.14a"]["status"] == "fail" and v["checks"]["3.14a"]["problems"][0]["kind"] == "mismatch"
    assert not (tmp_path / "STOP").exists()  # removed when the call ends
    assert ("3.10a", "not_run") not in attempts


def test_a_check_on_a_run_cut_short_is_stopped_unless_it_shows_a_problem(tmp_path, monkeypatch):
    attempts = _formal(monkeypatch, tmp_path)

    def cut(ok, measured):
        def f(self):
            self.used.add("diff")
            self.cut_runs.add("diff")
            return dict(OK, ok=ok, measured=measured)
        return f

    monkeypatch.setattr(phase3.Phase3, "c_3_14c", cut(False, {"three_plus_share": 0.1}))  # a count, not a problem
    monkeypatch.setattr(phase3.Phase3, "c_3_14e", cut(True, {}))
    monkeypatch.setattr(phase3.Phase3, "c_3_14a", cut(False, {"mismatches": 2, "examples": [{"type": "mismatch"}]}))
    v, code = phase3.run(only=["3.14a", "3.14c", "3.14e"], out_dir=tmp_path, run_seed=5)
    st = {c: v["checks"][c]["status"] for c in ("3.14a", "3.14c", "3.14e")}
    assert st == {"3.14a": "fail", "3.14c": "stopped", "3.14e": "stopped"}
    assert v["checks"]["3.14c"]["judged_status"] == "fail" and v["checks"]["3.14c"]["cut_short"] == ["diff"]
    assert [a for a in attempts if a[0] != "3.14a"] == []  # stopped checks are never attempts


def test_node_job_passes_the_stop_file_and_keeps_the_full_output(tmp_path, monkeypatch):
    seen = {}

    class FakeProc:
        returncode = 0

        def __init__(self, argv, **kw):
            seen["env"] = kw["env"]

        def communicate(self):
            big = {"ok": 1, "examples": [{"i": i} for i in range(500)], "stoppedEarly": {"check": "3.14a/0"}}
            return "noise\n" + json.dumps(big) + "\n", ""

    monkeypatch.setattr(phase3.subprocess, "Popen", FakeProc)
    p = phase3.Phase3(tmp_path, 7, False, {"source_hash": H})
    p.stop_file = tmp_path / "STOP"
    r = p.node_job("diff", {"n": 1}, name="3.14:diff/0", seed=3, native=True)
    assert seen["env"]["VESPASIAN_STOP_FILE"] == str(tmp_path / "STOP")
    full = json.loads((tmp_path / "jobs" / "3.14_diff_0.json").read_text())
    assert len(full["examples"]) == 500 and len(r["examples"]) == 500
    assert p.cuts == 1 and p.jobs[0]["stopped_at_checkpoint"] == {"check": "3.14a/0"}
    (tmp_path / "STOP").write_text("{}")  # once stopped, no new job starts
    with pytest.raises(phase3.CheckpointStopped):
        p.node_job("diff", {"n": 1}, name="3.14:diff/1", seed=3, native=True)


def test_merging_keeps_every_example():
    part = {"compared": 1, "mismatches": 100, "uncounted": 0, "errors": 0, "notComputed": 0, "otherRandom": 0,
            "redraws": 0, "valueErrors": 0, "n": 10, "threePlusShare": 0.5, "path": "production",
            "examples": [{"type": "mismatch", "i": i} for i in range(60)]}
    m = phase3.merge_diff([part, part])
    assert len(m["examples"]) == 120


def test_python_progress_writer_stops_on_the_stop_file_only(tmp_path):
    from vespasian.calc.progress import ProgressWriter, read

    t = {"v": 100.0}
    stop = tmp_path / "STOP"
    w = ProgressWriter(tmp_path / "p.jsonl", "3.14a/0", 1, 10, "h", every_s=60, clock=lambda: t["v"], stop_file=stop)
    w.update(1, mismatches=3, errors=2, situations=5)  # a mismatch alone never stops a writer
    assert w.stopped is None
    stop.write_text("{}")
    t["v"] += 2
    w.update(2, mismatches=3)
    assert w.stopped["done"] == 2 and "stop file" in w.stopped["reason"]
    lines = read(tmp_path / "p.jsonl")
    assert lines[0]["situations"] == 5 and lines[-1]["stopped_at_checkpoint"] is True


def test_node_progress_writer_stops_on_the_stop_file_only(tmp_path):
    p, stop = tmp_path / "p.jsonl", tmp_path / "STOP"
    script = f"""
const {{ProgressWriter, stopInfo}} = require({json.dumps(str(ROOT / 'engine/src/calc/progress.js'))});
let t = 1000;
const w = new ProgressWriter({json.dumps(str(p))}, {{check: '3.2/b0/s0', runSeed: 4, target: 9, buildHash: 'x',
  everyS: 60, clock: () => t, stopFile: {json.dumps(str(stop))}}});
w.update(1, {{mismatches: 2, errors: 1, situations: 40}});
const a = w.stopped;
require('fs').writeFileSync({json.dumps(str(stop))}, '{{}}');
t += 2;
w.update(2, {{mismatches: 2, situations: 90}});
process.stdout.write(JSON.stringify({{a, b: w.stopped, info: stopInfo()}}));
"""
    r = subprocess.run(["node", "-e", script], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["a"] is None and out["b"]["done"] == 2 and out["info"]["check"] == "3.2/b0/s0"
    lines = [json.loads(x) for x in p.read_text().splitlines()]
    assert lines[0]["situations"] == 40 and lines[-1]["stopped_at_checkpoint"] is True and lines[-1]["situations"] == 90


def test_the_old_first_mismatch_rule_is_gone():
    for f in ("engine/src/calc/progress.js", "vespasian/calc/progress.py", "vespasian/bench/throughput.py",
              "vespasian/verify/phase3.py"):
        text = (ROOT / f).read_text()
        for word in ("VESPASIAN_STOP_EARLY", "stop_early", "stopEarly", "stopped_early"):
            assert word not in text, (f, word)


def test_sigterm_stops_the_call_and_keeps_its_output(tmp_path, monkeypatch):
    import os
    import signal
    _formal(monkeypatch, tmp_path)
    seen = {}

    def first(self):
        os.kill(os.getpid(), signal.SIGTERM)  # the handler writes the stop file: running harnesses end and report
        seen["stopping"] = self.stopping() and (tmp_path / "STOP").exists()
        return OK

    monkeypatch.setattr(phase3.Phase3, "c_3_10a", first)
    monkeypatch.setattr(phase3.Phase3, "c_3_1d", lambda self: pytest.fail("a check ran after SIGTERM"))
    before = signal.getsignal(signal.SIGTERM)
    v, code = phase3.run(only=["3.10a", "3.1d"], out_dir=tmp_path, run_seed=5)
    assert seen == {"stopping": True} and code == 1
    assert v["checks"]["3.10a"]["status"] == "pass" and v["checks"]["3.1d"]["status"] == "not_run"
    assert "signal 15" in v["checks"]["3.1d"]["note"] and v["stopped_by_signal"]["signal"] == 15
    saved = json.loads((tmp_path / "verify.json").read_text())
    assert saved["stopped_by_signal"]["signal"] == 15
    assert not (tmp_path / "STOP").exists() and signal.getsignal(signal.SIGTERM) is before


def test_a_sigterm_stop_that_ends_in_time_never_kills_the_process_later(tmp_path, monkeypatch):
    # Found on the Phase 4-8 stack: the hard stop (os._exit after TERM_GRACE_S) fired even after the call had ended,
    # killing the test run 90 s after test_sigterm_stops_the_call_and_keeps_its_output.
    import os
    import signal
    import time
    _formal(monkeypatch, tmp_path)
    exits = []
    monkeypatch.setattr(phase3, "TERM_GRACE_S", 0.3)
    monkeypatch.setattr(phase3.os, "_exit", lambda code: exits.append(code))

    def first(self):
        os.kill(os.getpid(), signal.SIGTERM)
        return OK

    monkeypatch.setattr(phase3.Phase3, "c_3_10a", first)
    v, code = phase3.run(only=["3.10a", "3.1d"], out_dir=tmp_path, run_seed=5)
    assert code == 1 and v["stopped_by_signal"]["signal"] == 15
    time.sleep(0.8)
    assert exits == []


# ---- verify round 1: a narrowing call stopped before every shard started (3.10b's FileNotFoundError) ---------------
# The clean formal run (run seed 2430131483214853112) stopped at a checkpoint while narrowing shards 0-101 of 200 had
# run; the 3.16b recompute then opened the dump of every planned shard and raised FileNotFoundError on shard 102, so
# 3.10b was recorded as an error. Fixed: the recompute reads only the dumps of the shards whose results are merged.

def _narrow_proc(stop_after: int | None, seen: dict, missing_dump: bool = False):
    """A fake narrowing job: writes `k + 1` dump records for shard k and reports them as its probabilities compared;
    after shard `stop_after` returns, the stop file is written (as a checkpoint stop would)."""
    class FakeProc:
        def __init__(self, argv, **kw):
            self.dump = Path(argv[argv.index("--dumpPath") + 1])
            self.k = int(self.dump.stem.split("-s")[-1])
            self.stop = Path(kw["env"]["VESPASIAN_STOP_FILE"])
            self.returncode = 0
            seen.setdefault("started", []).append(self.k)

        def communicate(self):
            n = self.k + 1
            if not missing_dump:
                self.dump.parent.mkdir(parents=True, exist_ok=True)
                self.dump.write_text("".join(json.dumps({"id": f"s{self.k}/{i}", "statement": "certain_ko"}) + "\n"
                                             for i in range(n)))
            if stop_after is not None and self.k == stop_after:
                self.stop.write_text("{}")
            out = {"games": 1, "observations": 3, "hits": 2, "orders": 1, "errors": 0, "truthChecked": 3,
                   "truthRuledOut": 0, "refMismatch": 0, "refCompared": 2, "refOtherRandomComputed": 0,
                   "bucketValues": {"compared": 1, "mismatches": 0}, "speedValues": {"compared": 1, "mismatches": 0},
                   "probabilities": {"compared": n, "mismatches": 0}, "orderRef": {"compared": 1, "mismatches": 0},
                   "orderPriority": {"compared": 1, "mismatches": 0}, "orderSkipped": 0, "orderExcluded": 0,
                   "hitSkipped": {}, "noRow": 0, "passed": True}
            return json.dumps(out) + "\n", ""

    real = subprocess.Popen

    def popen(argv, **kw):  # only the narrowing jobs are faked (the call's own git and other commands run)
        return FakeProc(argv, **kw) if "--dumpPath" in argv else real(argv, **kw)
    return popen


def _fake_probcheck(monkeypatch, seen):
    from vespasian.calc import probcheck

    def check(records):
        ids = [r["id"] for r in records]
        seen["records"] = ids
        return {"records": len(ids), "by_statement": {}, "mismatches": 0, "examples": [], "passed": bool(ids)}
    monkeypatch.setattr(probcheck, "check_records", check)


def _narrow_call(tmp_path, monkeypatch, stop_after, missing_dump=False):
    seen: dict = {}
    monkeypatch.setattr(phase3.subprocess, "Popen", _narrow_proc(stop_after, seen, missing_dump))
    _fake_probcheck(monkeypatch, seen)
    p = phase3.Phase3(tmp_path, 7, False, {"source_hash": H})
    p.n = dict(p.n, narrow_games=3, narrow_per_shard=1)
    p.processes = 1  # the shards start one after another: shard 0, then the stop, then shards 1 and 2 never start
    p.stop_file = tmp_path / "STOP"
    return p, seen


def test_a_narrowing_call_stopped_before_every_shard_started_judges_only_the_shards_that_ran(tmp_path, monkeypatch):
    p, seen = _narrow_call(tmp_path, monkeypatch, stop_after=0)
    r10b, r16b = p.c_3_10b(), p.c_3_16b()  # no exception (it was FileNotFoundError on the first never-started dump)
    assert seen["started"] == [0]
    assert not (tmp_path / "dumps" / "narrow-s1.jsonl").exists()
    assert seen["records"] == ["s0/0"]  # only shard 0's dump was read
    m = p.narrow()
    assert m["probcheck"]["records"] == m["probabilities"]["compared"] == 1 and m["probcheck_shards"] == 1
    assert r16b["ok"] and r10b["measured"]["independent_recompute"]["records"] == 1
    assert "narrow" in p.cut_runs and p.cuts == 2  # the two shards not started cut the run short


def test_a_narrowing_call_not_stopped_reads_every_shard(tmp_path, monkeypatch):
    p, seen = _narrow_call(tmp_path, monkeypatch, stop_after=None)
    m = p.narrow()
    assert seen["started"] == [0, 1, 2] and len(seen["records"]) == 6 == m["probabilities"]["compared"]
    assert "narrow" not in p.cut_runs


def test_a_narrowing_shard_that_ran_without_its_dump_is_an_error(tmp_path, monkeypatch):
    p, _ = _narrow_call(tmp_path, monkeypatch, stop_after=None, missing_dump=True)
    with pytest.raises(phase3.JobError, match="dump .* is missing"):
        p.narrow()


def test_narrow_derived_checks_on_a_stopped_call_are_stopped_not_error_or_fail(tmp_path, monkeypatch):
    attempts = _formal(monkeypatch, tmp_path)
    seen: dict = {}
    monkeypatch.setattr(phase3.subprocess, "Popen", _narrow_proc(0, seen))
    _fake_probcheck(monkeypatch, seen)
    monkeypatch.setitem(phase3.FORMAL, "narrow_games", 3)
    monkeypatch.setitem(phase3.FORMAL, "narrow_per_shard", 1)
    monkeypatch.setattr(phase3, "FROZEN", dict(phase3.FROZEN, workers=1))
    ids = ["3.10b", "3.16b", "3.11a"]
    v, code = phase3.run(only=ids, out_dir=tmp_path, run_seed=5)
    st = {c: v["checks"][c]["status"] for c in ids}
    assert st == {c: "stopped" for c in ids}, {c: (v["checks"][c].get("status"), v["checks"][c].get("error")) for c in ids}
    assert all(v["checks"][c]["cut_short"] == ["narrow"] for c in ids)
    assert seen["started"] == [0] and seen["records"] == ["s0/0"]
    assert attempts == []  # stopped checks are never attempts


def test_a_narrowing_call_stopped_before_any_shard_returned_is_stopped(tmp_path, monkeypatch):
    attempts = _formal(monkeypatch, tmp_path)
    seen: dict = {}
    monkeypatch.setattr(phase3.subprocess, "Popen", _narrow_proc(None, seen))
    monkeypatch.setitem(phase3.FORMAL, "narrow_games", 3)
    monkeypatch.setitem(phase3.FORMAL, "narrow_per_shard", 1)
    real_stopping = phase3.Phase3.stopping
    monkeypatch.setattr(phase3.Phase3, "stopping", lambda self: True if self.used & {"narrow"} else real_stopping(self))
    v, code = phase3.run(only=["3.10b"], out_dir=tmp_path, run_seed=5)
    rec = v["checks"]["3.10b"]
    assert rec["status"] == "stopped" and "no narrowing shard" in rec["note"] and "started" not in seen
    assert attempts == []
