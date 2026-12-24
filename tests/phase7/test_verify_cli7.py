"""The `verify phase-7` entry point (written before the code; docs/verification/phase-7.md, "Verify entry point").
The after step builds it (vespasian/verify/phase7.py and the phase-7 handler in vespasian/verify/__main__.py).

    python -m vespasian.verify phase-7 --list         every check id, in report order
    python -m vespasian.verify phase-7                FORMAL: every check at its formal count, fresh seeds
                                                      -> runs/phase-7/verify.json
    python -m vespasian.verify phase-7 --dev          development counts and seeds -> runs/phase-7/dev/verify.json
                                                      ("formal": false); its seeds registered in
                                                      runs/phase-7/seeds-dev.jsonl and, when
                                                      VESPASIAN_DEV_SEED_REGISTER is set, in that file too
    python -m vespasian.verify phase-7 --only a,b     some checks; unknown id -> exit 2
    python -m vespasian.verify phase-7 --exit-check   runs/phase-7/ gone, git status clean, and no process that
                                                      Phase 7 started (runs/phase-7/pids.jsonl) still alive

In vespasian/verify/phase7.py (same shape as phase6.py):
    CHECK_IDS, TITLES, NOT_BUILT, INTEGRATION {id: what its real version waits for and the stand-in it uses now},
    FORMAL_ONLY, NOT_APPLICABLE {id: why} (7.11's caching-on parts while caching is off), Refused, UnknownCheck,
    run(only=None, out_dir=None, dev=False, run_seed=None) -> (verify, exit_code), register_dev_seed, check_seeds,
    JOB_SEEDS, fixed_test_seeds(), k_fixed(), record_pid(pid, what) (appends to PIDS), started_pids_alive() (the
    recorded pids that are still alive; nothing else is looked at), and the paths DEV_DIR, RUNS_DIR, DEV_REGISTER,
    DEV_REGISTERS, ATTEMPTS, MANIFEST, PIDS that the tests point elsewhere.
A formal call is refused (Refused, nothing run) while model_api.KIND is the stand-in, without calc/manifest.json,
without K from 5.11, on a reused seed, or when a check's attempts are used up.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SEED = 7727


# a formal call is refused under the development switch before anything else is looked at (tests/v2/test_w0b.py)
NO_SWITCH = {"VESPASIAN_CALC_VERIFY": ""}


def run(*args, env=None):
    e = dict(os.environ)
    if env:
        e.update(env)
    return subprocess.run([sys.executable, "-m", "vespasian.verify", *args], cwd=ROOT, capture_output=True, text=True,
                          env=e, timeout=300)


def report_rows():
    text = (ROOT / "docs" / "verification" / "phase-7.md").read_text()
    section = text.split("## Every check", 1)[1].split("\n## ", 1)[0]
    rows = []
    for line in section.splitlines():
        m = re.match(r"^\| (7\.\d+[a-z]?|reg|exit) \|", line)
        if m:
            rows.append((m.group(1), line.rstrip().rstrip("|").rsplit("|", 1)[1].strip()))
    return rows


def report_ids():
    return [i for i, _ in report_rows()]


def test_the_report_lists_every_goal():
    ids = report_ids()
    for goal in range(1, 12):
        assert any(i == f"7.{goal}" or re.fullmatch(rf"7\.{goal}[a-z]", i) for i in ids), goal
    assert ids[-2:] == ["reg", "exit"]


def test_list_gives_the_report_ids_in_order():
    r = run("phase-7", "--list")
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == report_ids()


def test_every_check_is_built():
    from vespasian.verify import phase7

    assert list(phase7.CHECK_IDS) == report_ids()
    assert phase7.NOT_BUILT == {}
    for cid in phase7.CHECK_IDS:
        assert callable(getattr(phase7.Phase7, "c_" + cid.replace(".", "_"), None)), cid


def test_checks_on_phase5s_trainer_name_it():
    """Before integration step 2 a check whose real version needed Phase 5's trainer ("after 5") named the stand-in it
    ran on. Since the step (wip/phase-6 with Phase 5 merged in): those checks ("on 5") run on Phase 5's trainer and
    say so; none still waits for the integration or names a stand-in."""
    from vespasian.verify import phase7

    rows = list(report_rows())
    assert any("on 5" in when for _, when in rows)
    for cid, when in rows:
        assert "after 5" not in when, cid
        if "on 5" in when:
            assert cid in phase7.INTEGRATION, cid
            assert "Phase 5" in phase7.INTEGRATION[cid], cid
            assert "stand-in" not in phase7.INTEGRATION[cid], cid
    for cid in ("7.2a", "7.2b", "7.2c", "7.2d", "7.3b", "7.3c"):
        assert cid in phase7.INTEGRATION, cid
    assert "7.11b" in phase7.NOT_APPLICABLE and "caching" in phase7.NOT_APPLICABLE["7.11b"]


def test_phase5s_development_seeds_are_never_reused_formally():
    """7.0b: since Phase 5 is on this branch, its development seed register is one of the registers a formal seed must
    avoid."""
    from vespasian.verify import phase7

    regs = {Path(p).resolve() for p in phase7.DEV_REGISTERS}
    for ph in (3, 4, 5, 6, 7):
        assert (ROOT / "runs" / f"phase-{ph}" / "seeds-dev.jsonl").resolve() in regs, ph


def test_unknown_check_id_is_refused():
    r = run("phase-7", "--only", "7.99z", env=NO_SWITCH)
    assert r.returncode == 2
    assert "unknown check id" in r.stderr


def test_options_exist():
    r = run("phase-7", "--help")
    assert r.returncode == 0
    for opt in ("--dev", "--only", "--list", "--out", "--seed", "--exit-check"):
        assert opt in r.stdout, opt


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    from vespasian.league import model_api
    from vespasian.verify import phase7

    runs = tmp_path / "runs" / "phase-7"
    monkeypatch.setattr(phase7, "RUNS_DIR", runs)
    monkeypatch.setattr(phase7, "DEV_DIR", runs / "dev")
    monkeypatch.setattr(phase7, "DEV_REGISTER", runs / "seeds-dev.jsonl")
    monkeypatch.setattr(phase7, "DEV_REGISTERS", (runs / "seeds-dev.jsonl", tmp_path / "phase3-dev.jsonl",
                                                 tmp_path / "phase6-dev.jsonl"))
    monkeypatch.setattr(phase7, "ATTEMPTS", runs / "attempts.json")
    monkeypatch.setattr(phase7, "PIDS", runs / "pids.jsonl")
    manifest = tmp_path / "manifest.json"
    manifest.write_text("{}")
    monkeypatch.setattr(phase7, "MANIFEST", manifest)
    monkeypatch.setattr(model_api, "KIND", "phase5-model")
    monkeypatch.setattr(phase7, "k_fixed", lambda: 400)
    monkeypatch.setenv("VESPASIAN_DEV_SEED_REGISTER", str(tmp_path / "external.jsonl"))
    return tmp_path


def _refused(match):
    from vespasian.verify import phase7

    with pytest.raises(phase7.Refused, match=match):
        phase7.run(only=["7.9a"], dev=False, run_seed=None)


def test_formal_refused_while_the_model_is_the_stand_in(sandbox, monkeypatch):
    from vespasian.league import model_api
    from vespasian.verify import phase7

    monkeypatch.setattr(model_api, "KIND", "thin-standin")
    _refused("stand-in")
    assert not (phase7.RUNS_DIR / "verify.json").exists()


def test_formal_refused_without_the_phase3_manifest(sandbox, monkeypatch):
    from vespasian.verify import phase7

    monkeypatch.setattr(phase7, "MANIFEST", sandbox / "absent.json")
    _refused("manifest")


def test_formal_refused_without_k(sandbox, monkeypatch):
    from vespasian.verify import phase7

    monkeypatch.setattr(phase7, "k_fixed", lambda: None)
    _refused("K")


def test_formal_refused_on_a_reused_seed(sandbox):
    from vespasian.calc.seeds import SeedRegister
    from vespasian.verify import phase7

    SeedRegister(sandbox / "phase6-dev.jsonl").add(123456789, "test")
    with pytest.raises(phase7.Refused, match="seed"):
        phase7.run(only=["7.9a"], dev=False, run_seed=123456789)
    phase7.check_seeds(555, names=list(phase7.JOB_SEEDS))


def test_formal_refused_when_attempts_are_used_up(sandbox):
    from vespasian.verify import phase7

    phase7.ATTEMPTS.parent.mkdir(parents=True, exist_ok=True)
    phase7.ATTEMPTS.write_text(json.dumps({"checks": {"7.9a": [
        {"run_seed": i, "status": "fail", "classification": "real"} for i in range(3)]}}))
    _refused("attempts")


def test_dev_call_writes_dev_verify_json_and_registers_its_seeds(sandbox):
    from vespasian.verify import phase7

    v, code = phase7.run(only=["7.5b", "7.10", "7.11a"], dev=True, run_seed=SEED)
    d = json.loads((phase7.DEV_DIR / "verify.json").read_text())
    assert d["formal"] is False and d["phase"] == 7 and d["run_seed"] == SEED
    for cid in ("7.5b", "7.10", "7.11a"):
        assert d["checks"][cid]["status"] == "pass", d["checks"][cid]
    assert code == 0
    for reg in (phase7.DEV_REGISTER, sandbox / "external.jsonl"):
        lines = [json.loads(x) for x in reg.read_text().splitlines() if x.strip()]
        assert lines and lines[-1]["run_seed"] == SEED and isinstance(lines[-1]["time"], (int, float))
        assert "phase-7" in lines[-1]["purpose"]
    assert (phase7.DEV_DIR / "progress.jsonl").exists()


def test_not_applicable_checks_report_so(sandbox):
    from vespasian.verify import phase7

    v, code = phase7.run(only=["7.11b"], dev=True, run_seed=SEED)
    assert v["checks"]["7.11b"]["status"] == "not applicable"
    assert "caching" in v["checks"]["7.11b"]["measured"]["reason"]
    assert code == 0


def test_record_pid_and_the_exit_check_are_scoped(sandbox):
    """The exit check looks only at processes Phase 7 recorded as started; it never lists other processes."""
    from vespasian.verify import phase7

    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        phase7.record_pid(p.pid, "test child")
        alive = phase7.started_pids_alive()
        assert alive == [p.pid]
    finally:
        p.kill()
        p.wait()
    assert phase7.started_pids_alive() == []


def test_fixed_seeds_of_the_phase7_fast_tests_are_taken():
    from vespasian.verify import phase7

    assert SEED in phase7.fixed_test_seeds()


def test_watched_check_reads_only_this_calls_progress_lines(tmp_path):
    """7.0c: progress.jsonl is appended to by every call into the same folder; an earlier call's lines for the same
    job (another run seed, long before) must not count as a gap in this call's watch. Phase 6 fixed this in 6.0c
    (ea26cb2); 7.0c had been copied before that fix (found when merging wip/phase-6 into wip/phase-7)."""
    from vespasian.verify import phase7

    p = phase7.Phase7(tmp_path, run_seed=111, formal=False)
    t0 = 1_800_000_000.0
    old = [{"time": t0 - 50_000 + 60 * i, "check": "7.8", "run_seed": 999} for i in range(5)]
    new = [{"time": t0 + 60 * i, "check": "7.8", "run_seed": 111} for i in range(8)]
    with open(p.progress, "w") as fh:
        for x in old + new:
            fh.write(json.dumps(x) + "\n")
    p.jobs = [{"name": "7.8", "started": t0 - 10, "ended": t0 + 430, "seconds": 440.0}]
    r = p.c_7_0c()
    assert r["ok"], r["measured"]["bad"]
    # and a real gap in this call's own lines still fails
    with open(p.progress, "w") as fh:
        for x in old + [new[0], new[-1]]:
            fh.write(json.dumps(x) + "\n")
    assert not p.c_7_0c()["ok"]
