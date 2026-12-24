"""The `verify phase-8` entry point (written before the code; docs/verification/phase-8.md, "Verify entry point").

    python -m vespasian.verify phase-8 --list          every Phase 8 check id, in report order
    python -m vespasian.verify phase-8                 FORMAL: refused (exit 2) while the model source is the stand-in,
                                                       without calc/manifest.json, on a reused seed, or (8.7a) when the
                                                       machine is not quiet
    python -m vespasian.verify phase-8 --dev           development counts and registered seeds -> runs/phase-8/dev/
    python -m vespasian.verify phase-8 --only a,b      some checks; an unknown id -> exit 2
    python -m vespasian.verify phase-8 --exit-check    runs/phase-8/ gone and git status clean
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
    text = (ROOT / "docs" / "verification" / "phase-8.md").read_text()
    section = text.split("## Every check", 1)[1].split("\n## ", 1)[0]
    return re.findall(r"^\| (8\.\d+[a-z]?|reg|exit) \|", section, flags=re.M)


def test_report_lists_every_plan_check():
    ids = report_ids()
    for n in range(1, 13):
        assert any(i == f"8.{n}" or re.fullmatch(fr"8\.{n}[a-z]", i) for i in ids), n
    assert len(ids) == len(set(ids))


def test_list_gives_the_report_ids_in_order():
    r = run("phase-8", "--list")
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == report_ids()


def test_check_ids_constant_matches_the_report():
    from vespasian.verify import phase8

    assert list(phase8.CHECK_IDS) == report_ids()


def test_unknown_check_id_is_refused():
    r = run("phase-8", "--only", "8.99z", env=NO_SWITCH)
    assert r.returncode == 2
    assert "unknown check id" in r.stderr


def test_options_exist():
    r = run("phase-8", "--help")
    assert r.returncode == 0
    for opt in ("--dev", "--only", "--list", "--out", "--seed", "--exit-check"):
        assert opt in r.stdout, opt


def test_formal_call_refused_while_the_model_source_is_the_standin(tmp_path, monkeypatch):
    from vespasian.league import sources
    from vespasian.verify import phase8

    monkeypatch.setattr(sources, "SOURCE", "standin")
    with pytest.raises(phase8.Refused, match="stand-in"):
        phase8.run(only=["8.6b"], out_dir=tmp_path / "out", dev=False, run_seed=None)


def test_formal_call_refused_without_phase3_manifest(tmp_path, monkeypatch):
    from vespasian.league import sources
    from vespasian.verify import phase8

    monkeypatch.setattr(sources, "SOURCE", "league")
    monkeypatch.setattr(phase8, "MANIFEST", tmp_path / "no-manifest.json")
    with pytest.raises(phase8.Refused, match="manifest"):
        phase8.run(only=["8.6b"], out_dir=tmp_path / "out", dev=False, run_seed=None)


def test_idle_timing_refused_while_the_machine_is_not_quiet(tmp_path, monkeypatch):
    from vespasian.verify import phase8

    (tmp_path / "QUIET-3.7").write_text("")
    monkeypatch.setattr(phase8, "QUIET_GLOB", str(tmp_path / "QUIET-*"))
    with pytest.raises(phase8.Refused, match="quiet"):
        phase8.require_quiet()


def test_formal_seeds_refused_when_used_in_development(tmp_path, monkeypatch):
    from vespasian.calc.seeds import SeedRegister
    from vespasian.verify import phase8

    reg8 = SeedRegister(tmp_path / "phase8-dev.jsonl")
    reg5 = SeedRegister(tmp_path / "phase5-dev.jsonl")
    reg8.add(818181818, "test")
    reg5.add(515151515, "test")
    monkeypatch.setattr(phase8, "DEV_REGISTERS", (reg8.path, reg5.path))
    for s in (818181818, 515151515):
        with pytest.raises(phase8.Refused, match="seed"):
            phase8.check_seeds(s, names=list(phase8.CHECK_IDS))
    phase8.check_seeds(555, names=list(phase8.CHECK_IDS))


def test_dev_seeds_are_registered(tmp_path, monkeypatch):
    """--dev appends {run_seed, purpose, time} to runs/phase-8/seeds-dev.jsonl and to VESPASIAN_DEV_SEED_REGISTER
    (the main checkout's register), never rewriting either."""
    from vespasian.verify import phase8

    own = tmp_path / "own.jsonl"
    ext = tmp_path / "external.jsonl"
    ext.write_text(json.dumps({"run_seed": 1, "purpose": "earlier", "time": 0}) + "\n")
    monkeypatch.setattr(phase8, "DEV_REGISTER", own)
    monkeypatch.setenv("VESPASIAN_DEV_SEED_REGISTER", str(ext))
    phase8.register_dev_seed(828282, "8.2a dev")
    for p in (own, ext):
        lines = [json.loads(x) for x in p.read_text().splitlines() if x.strip()]
        assert lines[-1]["run_seed"] == 828282 and lines[-1]["purpose"] == "8.2a dev"
        assert isinstance(lines[-1]["time"], (int, float))
    assert json.loads(ext.read_text().splitlines()[0])["purpose"] == "earlier"


def test_exit_check_fails_while_runs_dir_exists(tmp_path, monkeypatch):
    from vespasian.verify import phase8

    d = tmp_path / "phase-8"
    d.mkdir()
    monkeypatch.setattr(phase8, "RUNS_DIR", d)
    res, code = phase8.exit_check()
    assert code == 1 and res["status"] == "fail"
    assert res["measured"]["runs_phase_8_absent"] is False
