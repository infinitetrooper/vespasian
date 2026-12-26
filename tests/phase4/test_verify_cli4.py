"""The `verify phase-4` entry point (written before the code; docs/verification/phase-4.md, "Verify entry point").

    python -m vespasian.verify phase-4 --list         every check id, in report order
    python -m vespasian.verify phase-4                FORMAL: every check at its formal count, fresh seeds
                                                      -> runs/phase-4/verify.json; refused (exit 2) without
                                                      calc/manifest.json (Phase 3's formal pass writes it)
    python -m vespasian.verify phase-4 --dev          development counts and seeds -> runs/phase-4/dev/verify.json;
                                                      its seeds registered in runs/phase-4/seeds-dev.jsonl and, when
                                                      VESPASIAN_DEV_SEED_REGISTER is set, in that file too
    python -m vespasian.verify phase-4 --only a,b     some checks; unknown id -> exit 2
    python -m vespasian.verify phase-4 --exit-check   runs/phase-4/ gone and git status clean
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
    text = (ROOT / "docs" / "verification" / "phase-4.md").read_text()
    section = text.split("## Every check", 1)[1].split("\n## ", 1)[0]
    return re.findall(r"^\| (4\.\d+[a-z]?|reg|exit) \|", section, flags=re.M)


def test_list_gives_the_report_ids_in_order():
    r = run("phase-4", "--list")
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == report_ids()


def test_check_ids_constant_matches_the_report():
    from vespasian.verify import phase4

    assert list(phase4.CHECK_IDS) == report_ids()


def test_unknown_check_id_is_refused():
    r = run("phase-4", "--only", "4.99z", env=NO_SWITCH)
    assert r.returncode == 2
    assert "unknown check id" in r.stderr


def test_options_exist():
    r = run("phase-4", "--help")
    assert r.returncode == 0
    for opt in ("--dev", "--only", "--list", "--out", "--seed", "--exit-check"):
        assert opt in r.stdout, opt


def test_formal_call_refused_without_phase3_manifest(tmp_path, monkeypatch):
    """A formal call (and any call running 4.16) needs calc/manifest.json, which only Phase 3's formal pass writes."""
    from vespasian.verify import phase4

    monkeypatch.setattr(phase4, "MANIFEST", tmp_path / "no-manifest.json")
    with pytest.raises(phase4.Refused, match="manifest"):
        phase4.run(only=["4.6"], out_dir=tmp_path / "out", dev=False, run_seed=None)
    with pytest.raises(phase4.Refused, match="manifest"):
        phase4.run(only=["4.16"], out_dir=tmp_path / "out", dev=True, run_seed=None)


def test_formal_seeds_refused_when_used_in_development(tmp_path, monkeypatch):
    """4.0b: a run seed (or a seed derived from it) in either development register is refused."""
    from vespasian.calc.seeds import SeedRegister
    from vespasian.verify import phase4

    reg4 = SeedRegister(tmp_path / "phase4-dev.jsonl")
    reg3 = SeedRegister(tmp_path / "phase3-dev.jsonl")
    reg4.add(123456789, "test")
    reg3.add(987654321, "test")
    monkeypatch.setattr(phase4, "DEV_REGISTERS", (reg4.path, reg3.path))
    for s in (123456789, 987654321):
        with pytest.raises(phase4.Refused, match="seed"):
            phase4.check_seeds(s, names=list(phase4.CHECK_IDS))
    phase4.check_seeds(555, names=list(phase4.CHECK_IDS))  # an unused seed passes


def test_dev_seeds_are_registered_also_in_the_external_register(tmp_path, monkeypatch):
    """--dev registers its run seed in Phase 4's register and in VESPASIAN_DEV_SEED_REGISTER when it is set."""
    from vespasian.verify import phase4

    own = tmp_path / "own.jsonl"
    ext = tmp_path / "external.jsonl"
    monkeypatch.setattr(phase4, "DEV_REGISTER", own)
    monkeypatch.setenv("VESPASIAN_DEV_SEED_REGISTER", str(ext))
    phase4.register_dev_seed(424242, "4.6 dev")
    for p in (own, ext):
        lines = [json.loads(x) for x in p.read_text().splitlines() if x.strip()]
        assert lines and lines[-1]["run_seed"] == 424242 and lines[-1]["purpose"] == "4.6 dev"
        assert isinstance(lines[-1]["time"], (int, float))


def test_fixed_seeds_of_the_phase4_fast_tests_are_found():
    """The fast tests' fixed seeds (read from the test sources) include the generator test's."""
    from vespasian.verify import phase4

    fixed = phase4.fixed_test_seeds()
    assert 4101 in fixed  # engine/test/teamgen.test.js SEED


def _c_4_3d(tmp_path, formal: bool, random_share: float, n: int):
    from vespasian.verify import phase4

    p = phase4.Phase4.__new__(phase4.Phase4)
    p.formal, p.cache = formal, {"teams": {"teams": n, "bySource": {"random": round(random_share * n),
                                                                     "archetype": n - round(random_share * n)},
                                           "pairings": {}}}
    return p.c_4_3d()


def test_4_3d_development_band_is_honest_for_its_count(tmp_path):
    """Found by the 2026-12-20 hunt (seeds 7445054, 8317104, 7000104): at the development count (5,000 teams) one
    standard error is 0.65 points, so the formal +- 1 point band failed about 1 call in 8 with a correct generator
    (34 calls: mean 69.96%, 6 outside the band). A development call judges against max(1 point, 3.29 standard
    errors) (about 1 call in 1,000 by chance); the formal call keeps the 1 point mark at its 100,000 teams."""
    r = _c_4_3d(tmp_path, False, 0.6874, 5000)
    assert r["ok"] and abs(r["measured"]["tolerance_used"] - 3.29 * (0.21 / 5000) ** 0.5) < 1e-12
    assert not _c_4_3d(tmp_path, False, 0.677, 5000)["ok"]
    f = _c_4_3d(tmp_path, True, 0.6874, 100_000)
    assert not f["ok"] and f["measured"]["tolerance_used"] == 0.01
    assert _c_4_3d(tmp_path, True, 0.6905, 100_000)["ok"]
