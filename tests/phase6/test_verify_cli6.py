"""The `verify phase-6` entry point (written before the code; docs/verification/phase-6.md, "Verify entry point").

    python -m vespasian.verify phase-6 --list         every check id, in report order (none "not built yet")
    python -m vespasian.verify phase-6                FORMAL: every check at its formal count, fresh seeds
                                                      -> runs/phase-6/verify.json
    python -m vespasian.verify phase-6 --dev          development counts and seeds -> runs/phase-6/dev/verify.json
                                                      ("formal": false); its seeds registered in
                                                      runs/phase-6/seeds-dev.jsonl and, when
                                                      VESPASIAN_DEV_SEED_REGISTER is set, in that file too
    python -m vespasian.verify phase-6 --only a,b     some checks; unknown id -> exit 2
    python -m vespasian.verify phase-6 --exit-check   runs/phase-6/ gone and git status clean

In vespasian/verify/phase6.py:
    CHECK_IDS, TITLES, NOT_BUILT (empty: every check is built), INTEGRATION {id: the Phase 5 part it runs on (before the
    integration step: the stand-in it used)}, FORMAL_ONLY (ids whose dev numbers are information only), Refused, UnknownCheck,
    run(only=None, out_dir=None, dev=False, run_seed=None) -> (verify, exit_code), register_dev_seed, check_seeds,
    k_fixed() -> int | None (K from 5.11), and the paths DEV_DIR, RUNS_DIR, DEV_REGISTER, DEV_REGISTERS, ATTEMPTS,
    MANIFEST that the tests point elsewhere.
A formal call is refused (Refused, nothing run) while model_api.KIND is the stand-in's (a guard kept after the
integration step), without calc/manifest.json,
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
SEED = 6626


# a formal call is refused under the development switch before anything else is looked at (tests/v2/test_w0b.py)
NO_SWITCH = {"VESPASIAN_CALC_VERIFY": ""}


def run(*args, env=None):
    e = dict(os.environ)
    if env:
        e.update(env)
    return subprocess.run([sys.executable, "-m", "vespasian.verify", *args], cwd=ROOT, capture_output=True, text=True,
                          env=e)


def report_rows():
    text = (ROOT / "docs" / "verification" / "phase-6.md").read_text()
    section = text.split("## Every check", 1)[1].split("\n## ", 1)[0]
    rows = []
    for line in section.splitlines():
        m = re.match(r"^\| (6\.\d+[a-z]?|reg|exit) \|", line)
        if m:
            rows.append((m.group(1), line.rstrip().rstrip("|").rsplit("|", 1)[1].strip()))
    return rows


def report_ids():
    return [i for i, _ in report_rows()]


def test_list_gives_the_report_ids_in_order():
    r = run("phase-6", "--list")
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == report_ids()
    assert "not built" not in r.stdout


def test_every_check_is_built():
    from vespasian.verify import phase6

    assert list(phase6.CHECK_IDS) == report_ids()
    assert phase6.NOT_BUILT == {}
    for cid in phase6.CHECK_IDS:
        assert callable(getattr(phase6.Phase6, "c_" + cid.replace(".", "_"), None)), cid


def test_checks_on_phase5s_parts_name_them():
    """A check whose real version needs Phase 5 (the report's "on 5": "after 5" until the integration step) says so
    and names the Phase 5 part it runs on; none still waits for the integration or names a stand-in."""
    from vespasian.verify import phase6

    rows = list(report_rows())
    assert any("on 5" in when for _, when in rows)
    for cid, when in rows:
        assert "after 5" not in when, cid
        if "on 5" in when:
            assert cid in phase6.INTEGRATION, cid
            assert "Phase 5" in phase6.INTEGRATION[cid] or "5.12" in phase6.INTEGRATION[cid], cid
            assert "stand-in" not in phase6.INTEGRATION[cid], cid
    for cid in ("6.3", "6.8", "6.9", "6.0b", "6.0c"):
        assert cid in phase6.FORMAL_ONLY, cid


def test_unknown_check_id_is_refused():
    r = run("phase-6", "--only", "6.99z", env=NO_SWITCH)
    assert r.returncode == 2
    assert "unknown check id" in r.stderr


def test_options_exist():
    r = run("phase-6", "--help")
    assert r.returncode == 0
    for opt in ("--dev", "--only", "--list", "--out", "--seed", "--exit-check"):
        assert opt in r.stdout, opt


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """Every path verify writes or reads points into tmp_path; a formal call would pass every refusal."""
    from vespasian.league import model_api
    from vespasian.verify import phase6

    runs = tmp_path / "runs" / "phase-6"
    monkeypatch.setattr(phase6, "RUNS_DIR", runs)
    monkeypatch.setattr(phase6, "DEV_DIR", runs / "dev")
    monkeypatch.setattr(phase6, "DEV_REGISTER", runs / "seeds-dev.jsonl")
    monkeypatch.setattr(phase6, "DEV_REGISTERS", (runs / "seeds-dev.jsonl", tmp_path / "phase3-dev.jsonl",
                                                 tmp_path / "phase4-dev.jsonl"))
    monkeypatch.setattr(phase6, "ATTEMPTS", runs / "attempts.json")
    manifest = tmp_path / "manifest.json"
    manifest.write_text("{}")
    monkeypatch.setattr(phase6, "MANIFEST", manifest)
    monkeypatch.setattr(model_api, "KIND", "phase5-model")
    monkeypatch.setattr(phase6, "k_fixed", lambda: 400)
    monkeypatch.setenv("VESPASIAN_DEV_SEED_REGISTER", str(tmp_path / "external.jsonl"))
    return tmp_path


def _refused(match):
    from vespasian.verify import phase6

    with pytest.raises(phase6.Refused, match=match):
        phase6.run(only=["6.2b"], dev=False, run_seed=None)


def test_formal_refused_while_the_model_is_the_stand_in(sandbox, monkeypatch):
    from vespasian.league import model_api
    from vespasian.verify import phase6

    monkeypatch.setattr(model_api, "KIND", "thin-standin")
    _refused("stand-in")
    assert not (phase6.RUNS_DIR / "verify.json").exists()


def test_formal_refused_without_the_phase3_manifest(sandbox, monkeypatch):
    from vespasian.verify import phase6

    monkeypatch.setattr(phase6, "MANIFEST", sandbox / "absent.json")
    _refused("manifest")


def test_formal_refused_without_k(sandbox, monkeypatch):
    from vespasian.verify import phase6

    monkeypatch.setattr(phase6, "k_fixed", lambda: None)
    _refused("K")


def test_formal_refused_on_a_reused_seed(sandbox):
    from vespasian.calc.seeds import SeedRegister
    from vespasian.verify import phase6

    SeedRegister(sandbox / "phase3-dev.jsonl").add(123456789, "test")
    with pytest.raises(phase6.Refused, match="seed"):
        phase6.run(only=["6.2b"], dev=False, run_seed=123456789)
    SeedRegister(sandbox / "external.jsonl").add(987654321, "test")
    with pytest.raises(phase6.Refused, match="seed"):
        phase6.check_seeds(987654321, names=list(phase6.JOB_SEEDS))
    phase6.check_seeds(555, names=list(phase6.JOB_SEEDS))           # an unused seed passes


def test_formal_refused_when_attempts_are_used_up(sandbox):
    from vespasian.verify import phase6

    phase6.ATTEMPTS.parent.mkdir(parents=True, exist_ok=True)
    phase6.ATTEMPTS.write_text(json.dumps({"checks": {"6.2b": [
        {"run_seed": i, "status": "fail", "classification": "real"} for i in range(3)]}}))
    _refused("attempts")


def test_dev_call_writes_dev_verify_json_and_registers_its_seeds(sandbox):
    from vespasian.verify import phase6

    v, code = phase6.run(only=["6.1a", "6.2b"], dev=True, run_seed=SEED)
    path = phase6.DEV_DIR / "verify.json"
    assert path.exists()
    d = json.loads(path.read_text())
    assert d["formal"] is False and d["phase"] == 6 and d["run_seed"] == SEED
    assert d["checks"]["6.1a"]["status"] == "pass" and d["checks"]["6.2b"]["status"] == "pass", d["checks"]
    assert code == 0
    for reg in (phase6.DEV_REGISTER, sandbox / "external.jsonl"):
        lines = [json.loads(x) for x in reg.read_text().splitlines() if x.strip()]
        assert lines and lines[-1]["run_seed"] == SEED and isinstance(lines[-1]["time"], (int, float))
        assert "phase-6" in lines[-1]["purpose"]
    assert (phase6.DEV_DIR / "progress.jsonl").exists()


def test_dev_call_runs_even_while_the_model_is_the_stand_in(sandbox, monkeypatch):
    from vespasian.league import model_api
    from vespasian.verify import phase6

    monkeypatch.setattr(model_api, "KIND", "thin-standin")
    monkeypatch.setattr(phase6, "k_fixed", lambda: None)
    v, code = phase6.run(only=["6.1a"], dev=True, run_seed=SEED)
    assert code == 0 and v["formal"] is False
    assert v["model_kind"] == "thin-standin"


def test_register_dev_seed_appends_to_both_registers(sandbox):
    from vespasian.verify import phase6

    phase6.register_dev_seed(424242, "6.3 dev")
    phase6.register_dev_seed(424243, "6.8 dev")
    for p in (phase6.DEV_REGISTER, sandbox / "external.jsonl"):
        lines = [json.loads(x) for x in p.read_text().splitlines() if x.strip()]
        assert [x["run_seed"] for x in lines] == [424242, 424243]


def test_fixed_seeds_of_the_phase6_fast_tests_are_taken():
    from vespasian.verify import phase6

    assert SEED in phase6.fixed_test_seeds()


def test_phase5s_development_seeds_are_never_reused_formally():
    """6.0b (integration step 3, as 7.0b at step 2): Phase 5 is on this branch, so its development seed register is
    one of the registers a formal Phase 6 seed must avoid."""
    from vespasian.verify import phase6

    regs = {Path(p).resolve() for p in phase6.DEV_REGISTERS}
    for ph in (3, 4, 5, 6):
        assert (ROOT / "runs" / f"phase-{ph}" / "seeds-dev.jsonl").resolve() in regs, ph


def test_watched_check_reads_only_this_calls_progress_lines(tmp_path):
    """6.0c: progress.jsonl is appended to by every call into the same folder; an earlier call's lines for the same
    job (another run seed, long before) must not count as a gap in this call's watch (found in the self-review: a
    second --dev call failed 6.0c on yesterday's 6.8 lines)."""
    from vespasian.verify import phase6

    p = phase6.Phase6(tmp_path, run_seed=111, formal=False)
    t0 = 1_800_000_000.0
    old = [{"time": t0 - 50_000 + 60 * i, "check": "6.8", "run_seed": 999} for i in range(5)]
    new = [{"time": t0 + 60 * i, "check": "6.8", "run_seed": 111} for i in range(8)]
    with open(p.progress, "w") as fh:
        for x in old + new:
            fh.write(json.dumps(x) + "\n")
    p.jobs = [{"name": "6.8", "started": t0 - 10, "ended": t0 + 430, "seconds": 440.0}]
    r = p.c_6_0c()
    assert r["ok"], r["measured"]["bad"]
    # and a real gap in this call's own lines still fails
    with open(p.progress, "w") as fh:
        for x in old + [new[0], new[-1]]:
            fh.write(json.dumps(x) + "\n")
    assert not p.c_6_0c()["ok"]


def test_formal_6_8_holds_the_plans_three_hours_exactly(tmp_path):
    """6.8 is "a run of at most 3 h": a formal run one second over fails (no tolerance; self-review found a 5% one)."""
    from vespasian.verify import phase6

    p = phase6.Phase6(tmp_path, run_seed=111, formal=True)
    judge = {"ok": True, "failed": [], "checks": 12, "games_logged": 100}
    for seconds, want in ((3 * 3600.0, True), (3 * 3600.0 + 1, False)):
        p.cache["loop68"] = {"judge": judge, "run": {"ended_by": "max_seconds"}, "seconds": seconds, "config": {},
                             "trainer": {}}
        assert p.c_6_8()["ok"] is want, seconds
