"""The `verify phase-5` entry points (written before the code; docs/verification/phase-5.md, "Verify entry point").

    python -m vespasian.verify phase-5 --list             every Phase 5 check id, in report order
    python -m vespasian.verify phase-5                    FORMAL: every check that is not part of a proof run, at its
                                                          formal count, fresh seeds -> runs/phase-5/verify.json; refused
                                                          (exit 2) without calc/manifest.json, on a reused seed, when a
                                                          check's attempts are used up, or (5.3, 5.4 only) when a
                                                          runs/QUIET-* file or another bench is running
    python -m vespasian.verify phase-5 --dev              development counts and seeds -> runs/phase-5/dev/verify.json
    python -m vespasian.verify phase-5 --only a,b         some checks; an unknown id -> exit 2
    python -m vespasian.verify phase-5 --exit-check       runs/phase-5/ gone and git status clean
    python -m vespasian.verify phase-5-attempt K [--config FILE] [--dev] [--seed N]
                                                          the 5.5 learning proof (and 5.6-5.9, c9, curves): attempt K of
                                                          3; --dev = the tiny development version (minutes, never an
                                                          attempt)
    python -m vespasian.verify phase-5-fullpool K [--dev] [--seed N]
                                                          the 5.10 full-pool check and 5.11 (K): attempt K of 3; its
                                                          first attempt must use exactly the settings that passed 5.5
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


# a formal call is refused under the development switch before anything else is looked at (tests/v2/test_w0b.py)
NO_SWITCH = {"VESPASIAN_CALC_VERIFY": ""}


def run(*args, env=None):
    e = dict(os.environ)
    if env:
        e.update(env)
    return subprocess.run([sys.executable, "-m", "vespasian.verify", *args], cwd=ROOT, capture_output=True, text=True,
                          env=e)


def report_ids():
    text = (ROOT / "docs" / "verification" / "phase-5.md").read_text()
    section = text.split("## Every check", 1)[1].split("\n## ", 1)[0]
    return re.findall(r"^\| (5\.\d+[a-z]?|c9|curves|reg|exit) \|", section, flags=re.M)


def test_list_gives_the_report_ids_in_order():
    r = run("phase-5", "--list")
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == report_ids()


def test_check_ids_constant_matches_the_report():
    from vespasian.verify import phase5

    assert list(phase5.CHECK_IDS) == report_ids()
    assert set(phase5.ATTEMPT_IDS) | set(phase5.FULLPOOL_IDS) | set(phase5.VERIFY_IDS) == set(report_ids())
    assert {"5.5a", "5.5b", "5.6", "5.7a", "5.9a", "c9"} <= set(phase5.ATTEMPT_IDS)
    assert {"5.10a", "5.11"} <= set(phase5.FULLPOOL_IDS)


def test_unknown_check_id_is_refused():
    r = run("phase-5", "--only", "5.99z", env=NO_SWITCH)
    assert r.returncode == 2
    assert "unknown check id" in r.stderr


def test_options_exist():
    r = run("phase-5", "--help")
    assert r.returncode == 0
    for opt in ("--dev", "--only", "--list", "--out", "--seed", "--exit-check"):
        assert opt in r.stdout, opt
    for cmd in ("phase-5-attempt", "phase-5-fullpool"):
        r = run(cmd, "--help")
        assert r.returncode == 0, cmd
        for opt in ("--dev", "--seed", "--config"):
            assert opt in r.stdout, (cmd, opt)


def test_formal_call_refused_without_phase3_manifest(tmp_path, monkeypatch):
    from vespasian.verify import phase5

    monkeypatch.setattr(phase5, "MANIFEST", tmp_path / "no-manifest.json")
    with pytest.raises(phase5.Refused, match="manifest"):
        phase5.run(only=["5.1a"], out_dir=tmp_path / "out", dev=False, run_seed=None)


def test_timed_checks_refused_while_the_machine_is_not_quiet(tmp_path, monkeypatch):
    """5.3 (and every timed check) waits for a quiet machine: a runs/QUIET-* file or a running bench refuses it."""
    from vespasian.verify import phase5

    quiet = tmp_path / "QUIET-3.7"
    quiet.write_text("")
    monkeypatch.setattr(phase5, "QUIET_GLOB", str(tmp_path / "QUIET-*"))
    with pytest.raises(phase5.Refused, match="quiet"):
        phase5.require_quiet()


def test_formal_seeds_refused_when_used_in_development(tmp_path, monkeypatch):
    from vespasian.calc.seeds import SeedRegister
    from vespasian.verify import phase5

    reg5 = SeedRegister(tmp_path / "phase5-dev.jsonl")
    reg4 = SeedRegister(tmp_path / "phase4-dev.jsonl")
    reg5.add(123456789, "test")
    reg4.add(987654321, "test")
    monkeypatch.setattr(phase5, "DEV_REGISTERS", (reg5.path, reg4.path))
    for s in (123456789, 987654321):
        with pytest.raises(phase5.Refused, match="seed"):
            phase5.check_seeds(s, names=list(phase5.CHECK_IDS))
    phase5.check_seeds(555, names=list(phase5.CHECK_IDS))


def test_dev_seeds_are_registered(tmp_path, monkeypatch):
    """--dev registers {run_seed, purpose, time} in runs/phase-5/seeds-dev.jsonl (append only) and in
    VESPASIAN_DEV_SEED_REGISTER when set (the main checkout's register, so the formal run never reuses them)."""
    from vespasian.verify import phase5

    own = tmp_path / "own.jsonl"
    ext = tmp_path / "external.jsonl"
    ext.write_text(json.dumps({"run_seed": 1, "purpose": "earlier", "time": 0}) + "\n")
    monkeypatch.setattr(phase5, "DEV_REGISTER", own)
    monkeypatch.setenv("VESPASIAN_DEV_SEED_REGISTER", str(ext))
    phase5.register_dev_seed(525252, "5.1g dev")
    for p in (own, ext):
        lines = [json.loads(x) for x in p.read_text().splitlines() if x.strip()]
        assert lines[-1]["run_seed"] == 525252 and lines[-1]["purpose"] == "5.1g dev"
        assert isinstance(lines[-1]["time"], (int, float))
    assert json.loads(ext.read_text().splitlines()[0])["purpose"] == "earlier"  # appended, never rewritten


def test_fixed_seeds_of_the_phase5_fast_tests_are_found():
    from vespasian.verify import phase5

    fixed = phase5.fixed_test_seeds()
    assert {51001, 5101, 51401} <= fixed


def test_attempt_command_refusals(tmp_path):
    """phase-5-attempt refuses (exit 2, writes nothing): K below 1 (5.5 has no upper cap since 2026-12-22), a config key
    off the menu (snapshot_share is not on Phase 5's menu [A10]), a model size outside 4.5-5.5M."""
    r = run("phase-5-attempt", "0", "--out", str(tmp_path), env=NO_SWITCH)
    assert r.returncode == 2
    cfg = tmp_path / "c.json"
    cfg.write_text(json.dumps({"snapshot_share": 0.3}))
    r = run("phase-5-attempt", "1", "--config", str(cfg), "--out", str(tmp_path), env=NO_SWITCH)
    assert r.returncode == 2 and "snapshot_share" in r.stderr
    cfg.write_text(json.dumps({"width": 64}))
    r = run("phase-5-attempt", "1", "--config", str(cfg), "--out", str(tmp_path), env=NO_SWITCH)
    assert r.returncode == 2 and "4.5" in r.stderr
    assert not any((tmp_path / "attempt-1").glob("*"))
