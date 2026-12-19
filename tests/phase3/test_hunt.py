"""The bug hunt (`verify phase-3 --hunt`; user decision 2026-12-16, decisions.md row "Phase 3 bug hunt before the
clean formal run"). Written before the code. Fake jobs (a small script that writes the job's JSON) and fake build
hashes; no harness is run."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

from vespasian.calc import seeds as seedlib
from vespasian.verify import hunt
from vespasian.verify import phase3

ROOT = Path(__file__).resolve().parents[2]

FAKE_JOB = textwrap.dedent('''
    import json, os, signal, sys, time
    from pathlib import Path
    spec = json.loads(Path(sys.argv[1]).read_text())
    out = Path(spec["out"]); out.mkdir(parents=True, exist_ok=True)
    plan = json.loads(os.environ.get("FAKE_PLAN", "{}")).get(spec["kind"], {})
    stopped = {"v": False}
    signal.signal(signal.SIGTERM, lambda *a: stopped.update(v=True))
    t0 = time.time()
    while time.time() - t0 < plan.get("sleep", 0) and not stopped["v"]:
        time.sleep(0.02)
    if plan.get("crash"):
        sys.exit(9)
    key = os.environ.get("FAKE_KEY", "k1")
    checks = {c: {"status": "pass"} for c in spec["checks"]}
    problems = []
    for c in plan.get("fail", []):
        checks[c] = {"status": "fail", "measured": {"mismatches": 1, "examples": [
            {"type": "mismatch", "context": {"move": plan.get("move", "icywind")}, "diffs": [{"field": "rolls"}]}]}}
    job = {"job_id": spec["job_id"], "kind": spec["kind"], "index": spec["index"], "slice_seed": spec["slice_seed"],
           "status": "stopped" if stopped["v"] else plan.get("status", "done"), "build_key": key,
           "build_hash": key + "-b", "addon_hash": key + "-b", "code_hash": key + "-c",
           "discard_reason": plan.get("discard_reason"), "situations": plan.get("situations", 100),
           "checks": checks, "cumulative": plan.get("cumulative", {})}
    (out / "job.json").write_text(json.dumps(job))
''')


@pytest.fixture
def fake(tmp_path, monkeypatch):
    script = tmp_path / "fake_job.py"
    script.write_text(FAKE_JOB)
    monkeypatch.setattr(hunt, "fast_test_seeds", lambda: set())
    out = tmp_path / "hunt"

    def run(order, max_jobs, plan=None, key="k1", identity_key=None, **kw):
        env_plan = json.dumps(plan or {})
        os.environ["FAKE_PLAN"] = env_plan
        os.environ["FAKE_KEY"] = key
        ident = {"build_hash": key + "-b", "addon_hash": key + "-b", "code_hash": key + "-c",
                 "key": identity_key or key, "planted_hash": None, "planted_expected": None}
        try:
            return hunt.supervise(out, order=order, max_jobs=max_jobs, job_argv=lambda spec: [sys.executable, str(script), spec],
                                  identity=lambda: ident, poll_s=0.02, pause_poll_s=0.02, register=tmp_path / "seeds-hunt.jsonl",
                                  dev_register=tmp_path / "seeds-dev.jsonl", **kw)
        finally:
            os.environ.pop("FAKE_PLAN", None)
            os.environ.pop("FAKE_KEY", None)
    run.out = out
    run.tmp = tmp_path
    return run


def _jobs(out):
    return [json.loads(x) for x in (out / "jobs.jsonl").read_text().splitlines()]


def test_kinds_cover_every_check_but_3_7_3_8_3_18_and_exit():
    covered = {c for k in hunt.KINDS.values() for c in k["checks"]}
    want = set(phase3.VERIFY_IDS) - {"3.7", "3.18", "exit"}
    assert covered | set(hunt.SUMMARY) == want and not covered & {"3.7", "3.8", "3.18", "exit"}
    assert set(hunt.ORDER) == set(hunt.KINDS) and len(hunt.ORDER) == len(set(hunt.ORDER))
    for name, k in hunt.KINDS.items():
        assert k["once_per_build"] == (name in ("unseeded", "reg")), name
    assert hunt.KINDS["diff"]["counts"]["diff_n"] == 100_000 and hunt.KINDS["speeddiff"]["counts"]["speed_n"] == 100_000
    assert hunt.PROCESSES == 8


def test_fake_jobs_run_round_robin_with_fresh_registered_seeds(fake):
    s = fake(["diff", "games"], max_jobs=4)
    jobs = _jobs(fake.out)
    assert [j["kind"] for j in jobs] == ["diff", "games", "diff", "games"]
    seeds = [j["slice_seed"] for j in jobs]
    assert len(set(seeds)) == 4
    reg = seedlib.SeedRegister(fake.tmp / "seeds-hunt.jsonl").used_all()
    assert set(seeds) <= reg and s["run_seed"] in reg
    status = json.loads((fake.out / "status.json").read_text())
    assert status["latest_build"]["per_check"]["3.14a"]["situations"] == 200
    assert status["latest_build"]["streak"]["situations"] == 400
    assert not (fake.out / "pid").exists()  # removed when the hunt ends
    assert (fake.out / "jobs" / jobs[0]["job_id"] / "spec.json").exists()


def test_problems_are_saved_with_signatures_and_reset_the_streak(fake):
    plan = {"games": {"fail": ["3.2a"], "situations": 20_000}}
    fake(["diff", "games", "diff"], max_jobs=3, plan=plan)
    probs = [json.loads(x) for x in (fake.out / "problems.jsonl").read_text().splitlines()]
    assert len(probs) == 1 and probs[0]["check"] == "3.2a" and probs[0]["kind"] == "mismatch"
    assert probs[0]["subject"] == "move=icywind field=rolls" and probs[0]["build_key"] == "k1"
    st = json.loads((fake.out / "status.json").read_text())
    assert st["latest_build"]["streak"]["situations"] == 100  # only the diff job after the problem
    sig = st["signatures"][probs[0]["signature_id"]]
    assert sig["count"] == 1 and sig["first_build"] == sig["last_build"] == "k1"
    assert st["latest_build"]["signatures_seen"] == [probs[0]["signature_id"]]
    assert st["latest_build"]["per_check"]["3.2a"]["problems"] == 1


def test_crash_and_discarded_jobs(fake):
    plan = {"games": {"crash": True}, "diff": {"status": "discarded", "discard_reason": "build mismatch"}}
    fake(["diff", "games"], max_jobs=2, plan=plan)
    jobs = _jobs(fake.out)
    assert jobs[0]["discarded"] and jobs[0]["discard_reason"] == "build mismatch"
    assert jobs[1]["status"] == "crashed" and jobs[1]["returncode"] == 9
    probs = [json.loads(x) for x in (fake.out / "problems.jsonl").read_text().splitlines()]
    assert [p["kind"] for p in probs] == ["crash"] and probs[0]["check"] == "job:games"
    st = json.loads((fake.out / "status.json").read_text())
    assert st["totals"]["discarded"] == 1 and st["latest_build"]["per_check"]["3.14a"]["situations"] == 0


def test_once_per_build_kinds_run_once_per_build(fake):
    fake(["unseeded", "diff"], max_jobs=3)
    assert [j["kind"] for j in _jobs(fake.out)] == ["unseeded", "diff", "diff"]
    fake(["unseeded", "diff"], max_jobs=2, key="k2")  # a new build (after a landing): it runs again
    assert [j["kind"] for j in _jobs(fake.out)][3:] == ["unseeded", "diff"]


def test_pause_is_honoured_before_each_job(fake):
    fake.out.mkdir(parents=True, exist_ok=True)
    pause = fake.out / "PAUSE"
    pause.write_text("{}")
    started = []

    def lift():
        time.sleep(0.6)
        started.append(len(list((fake.out / "jobs").glob("*"))) if (fake.out / "jobs").exists() else 0)
        pause.unlink()
    th = threading.Thread(target=lift)
    th.start()
    fake(["diff"], max_jobs=1)
    th.join()
    assert started == [0] and len(_jobs(fake.out)) == 1


def test_status_streak_end_condition_and_cumulative_marks(tmp_path):
    out = tmp_path
    rows = []
    checks_all = sorted(hunt.HUNT_CHECKS)
    for i in range(12):
        rows.append({"job_id": f"j{i}", "kind": "diff", "build_key": "new", "status": "done", "discarded": False,
                     "full": True, "situations": 100_000, "checks_ran": checks_all, "problems": 0, "signatures": [],
                     "finished": 1000 + i, "cumulative": {"3.14b": {"situations": 100_000, "per_row": {"move:growth": 115,
                                                          "item:x": 5000}, "speed_only_rows": [], "ported_rows": ["move:growth", "item:x"]},
                                                          "3.2d": {"poolList": ["A", "B"], "asAttacker": {"A": 1, "B": 2},
                                                                   "asTarget": {"A": 1}}}})
    rows.insert(3, dict(rows[0], job_id="old", build_key="old", problems=1, signatures=["s1"]))
    (out / "jobs.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    (out / "problems.jsonl").write_text(json.dumps({"signature_id": "s1", "check": "3.2a", "kind": "mismatch",
                                                    "subject": "", "pattern": "p", "build_key": "old", "time": 5,
                                                    "job_id": "old", "discarded": False}) + "\n")
    st = hunt.compute_status(out, {"key": "new", "build_hash": "b", "code_hash": "c", "addon_hash": "b"})
    lb = st["latest_build"]
    assert lb["streak"]["situations"] == 1_200_000 and lb["streak"]["every_check_full_slice"] is True
    assert st["end_condition_met"] is True and lb["signatures_seen"] == []
    assert st["signatures"]["s1"]["last_build"] == "old"
    p = lb["cumulative"]["3.14b"]
    # 115 per 100,000 -> 2,300 projected at the clean run's 2,000,000 (mark 2,000)
    assert p["rows"]["move:growth"]["projected_clean_run"] == 2300 and p["below_projected"] == []
    assert lb["cumulative"]["3.2d"]["never_target"] == ["B"]
    # one check without a full slice on the latest build: the end condition is not met
    (out / "jobs.jsonl").write_text("".join(json.dumps(dict(r, checks_ran=checks_all[1:])) + "\n" for r in rows))
    st = hunt.compute_status(out, {"key": "new", "build_hash": "b", "code_hash": "c", "addon_hash": "b"})
    assert st["end_condition_met"] is False and checks_all[0] in st["latest_build"]["streak"]["checks_missing"]


def test_job_is_discarded_when_the_addon_is_not_the_source_build(tmp_path, monkeypatch):
    monkeypatch.setattr(hunt, "build_identity", lambda: {"build_hash": "a" * 64, "addon_hash": "b" * 64,
                                                         "code_hash": "c", "key": "x", "planted_hash": None,
                                                         "planted_expected": None})
    monkeypatch.setattr(hunt, "HuntPhase3", lambda *a, **k: pytest.fail("a discarded job ran a check"))
    spec = {"job_id": "j", "kind": "diff", "index": 0, "slice_seed": 5, "hunt_run_seed": 1, "out": str(tmp_path / "j"),
            "register": str(tmp_path / "r.jsonl"), "dev_register": str(tmp_path / "d.jsonl"),
            "checks": list(hunt.KINDS["diff"]["checks"]), "counts": hunt.KINDS["diff"]["counts"]}
    code = hunt.run_job(spec)
    job = json.loads((tmp_path / "j" / "job.json").read_text())
    assert code == 3 and job["status"] == "discarded" and "addon" in job["discard_reason"]


def test_sigterm_stops_the_hunt_and_its_job_cleanly(tmp_path):
    script = tmp_path / "fake_job.py"
    script.write_text(FAKE_JOB)
    out = tmp_path / "hunt"
    code = textwrap.dedent(f'''
        import sys
        from vespasian.verify import hunt
        hunt.fast_test_seeds = lambda: set()
        ident = {{"build_hash": "k-b", "addon_hash": "k-b", "code_hash": "k-c", "key": "k", "planted_hash": None,
                  "planted_expected": None}}
        hunt.supervise({str(out)!r}, order=["diff"], job_argv=lambda s: [sys.executable, {str(script)!r}, s],
                       identity=lambda: ident, poll_s=0.05, register={str(tmp_path / "r.jsonl")!r},
                       dev_register={str(tmp_path / "d.jsonl")!r}, install_signals=True)
    ''')
    env = dict(os.environ, FAKE_PLAN=json.dumps({"diff": {"sleep": 60}}), PYTHONPATH=str(ROOT))
    p = subprocess.Popen([sys.executable, "-c", code], cwd=ROOT, env=env)
    deadline = time.time() + 20
    while time.time() < deadline and not (out / "current.json").exists():
        time.sleep(0.05)
    cur = json.loads((out / "current.json").read_text())
    for _ in range(100):
        if cur.get("pid"):
            break
        time.sleep(0.05)
        cur = json.loads((out / "current.json").read_text())
    assert int((out / "pid").read_text()) == p.pid
    p.send_signal(signal.SIGTERM)
    assert p.wait(timeout=30) == 0
    with pytest.raises(ProcessLookupError):
        os.kill(cur["pid"], 0)  # the job is gone too
    jobs = _jobs(out)
    assert jobs[-1]["status"] == "stopped" and not (out / "pid").exists() and not (out / "current.json").exists()


def test_code_hash_changes_with_any_verification_code(tmp_path):
    (tmp_path / "engine" / "src").mkdir(parents=True)
    (tmp_path / "engine" / "src" / "a.js").write_text("1")
    (tmp_path / "runs").mkdir()
    (tmp_path / "runs" / "x.json").write_text("1")
    h1 = hunt.code_hash(tmp_path)
    (tmp_path / "runs" / "x.json").write_text("2")  # output never counts
    assert hunt.code_hash(tmp_path) == h1
    (tmp_path / "engine" / "src" / "a.js").write_text("2")
    assert hunt.code_hash(tmp_path) != h1
