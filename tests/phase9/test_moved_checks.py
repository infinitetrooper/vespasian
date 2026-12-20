"""The checks moved into the Phase 9 soak (user decision 2026-12-21, "Combine into the soak"), written before the
change to phases 6 and 7:
  - a FORMAL phase-6 call reports 6.6a, 6.8, 6.13d and 6.15e as "judged in phase-9" (nothing run, no attempt used,
    not a failure); a formal phase-7 call does the same for 7.2a-d and 7.8a;
  - a development call keeps their short versions (unchanged; the existing phase 6/7 tests cover them);
  - a formal phase-7 call takes the saved copy for 7.3d and the 15-minute monitoring run from the soak's folder
    (runs/phase-9/soak/saved-before-gate), and fails loudly when the soak has not made one;
  - 6.15e's scripted interrupted-check part is one function both phases call.
"""
from __future__ import annotations

import json

import pytest

SEED = 99_123_457


@pytest.fixture
def sandbox6(tmp_path, monkeypatch):
    from vespasian.league import model_api
    from vespasian.verify import phase6

    runs = tmp_path / "runs" / "phase-6"
    monkeypatch.setattr(phase6, "RUNS_DIR", runs)
    monkeypatch.setattr(phase6, "DEV_DIR", runs / "dev")
    monkeypatch.setattr(phase6, "DEV_REGISTER", runs / "seeds-dev.jsonl")
    monkeypatch.setattr(phase6, "DEV_REGISTERS", (runs / "seeds-dev.jsonl",))
    monkeypatch.setattr(phase6, "ATTEMPTS", runs / "attempts.json")
    manifest = tmp_path / "manifest.json"
    manifest.write_text("{}")
    monkeypatch.setattr(phase6, "MANIFEST", manifest)
    monkeypatch.setattr(model_api, "KIND", "phase5-model")
    monkeypatch.setattr(phase6, "k_fixed", lambda: 400)
    monkeypatch.setenv("VESPASIAN_DEV_SEED_REGISTER", str(tmp_path / "external.jsonl"))
    return tmp_path


@pytest.fixture
def sandbox7(tmp_path, monkeypatch):
    from vespasian.league import model_api
    from vespasian.verify import phase7

    runs = tmp_path / "runs" / "phase-7"
    monkeypatch.setattr(phase7, "RUNS_DIR", runs)
    monkeypatch.setattr(phase7, "DEV_DIR", runs / "dev")
    monkeypatch.setattr(phase7, "DEV_REGISTER", runs / "seeds-dev.jsonl")
    monkeypatch.setattr(phase7, "DEV_REGISTERS", (runs / "seeds-dev.jsonl",))
    monkeypatch.setattr(phase7, "ATTEMPTS", runs / "attempts.json")
    monkeypatch.setattr(phase7, "PIDS", runs / "pids.jsonl")
    monkeypatch.setattr(phase7, "SOAK_SAVED", tmp_path / "runs" / "phase-9" / "soak" / "saved-before-gate")
    manifest = tmp_path / "manifest.json"
    manifest.write_text("{}")
    monkeypatch.setattr(phase7, "MANIFEST", manifest)
    monkeypatch.setattr(model_api, "KIND", "phase5-model")
    monkeypatch.setattr(phase7, "k_fixed", lambda: 400)
    monkeypatch.setenv("VESPASIAN_DEV_SEED_REGISTER", str(tmp_path / "external.jsonl"))
    return tmp_path


def test_formal_phase6_points_the_moved_checks_to_phase9(sandbox6, monkeypatch):
    from vespasian.verify import phase6

    assert set(phase6.JUDGED_IN_PHASE9) == {"6.6a", "6.8", "6.13d", "6.15e"}
    monkeypatch.setattr(phase6.Phase6, "loop68", lambda self: (_ for _ in ()).throw(AssertionError("ran 6.8")))
    v, code = phase6.run(only=["6.6a", "6.8", "6.13d", "6.15e"], dev=False, run_seed=SEED)
    assert code == 0
    for cid in ("6.6a", "6.8", "6.13d", "6.15e"):
        rec = v["checks"][cid]
        assert rec["status"] == "judged in phase-9", rec
        assert "phase-9" in rec["measured"]["pointer"]
    assert sorted(v["summary"]["judged_in_phase9"]) == ["6.13d", "6.15e", "6.6a", "6.8"]
    att = json.loads(phase6.ATTEMPTS.read_text()) if phase6.ATTEMPTS.exists() else {}
    assert not any(c in att for c in phase6.JUDGED_IN_PHASE9)


def test_formal_phase7_points_the_moved_checks_to_phase9(sandbox7, monkeypatch):
    from vespasian.verify import phase7

    assert set(phase7.JUDGED_IN_PHASE9) == {"7.2a", "7.2b", "7.2c", "7.2d", "7.8a"}
    monkeypatch.setattr(phase7.Phase7, "_resume_engine", lambda *a: (_ for _ in ()).throw(AssertionError("ran 7.2")))
    v, code = phase7.run(only=["7.2a", "7.2b", "7.2c", "7.2d", "7.8a"], dev=False, run_seed=SEED)
    assert code == 0
    for cid in phase7.JUDGED_IN_PHASE9:
        assert v["checks"][cid]["status"] == "judged in phase-9"
    assert len(v["summary"]["judged_in_phase9"]) == 5


def test_formal_phase7_takes_the_soaks_saved_copy_or_fails_loudly(sandbox7):
    from vespasian.ops import saved
    from vespasian.verify import phase7

    p = phase7.Phase7(sandbox7 / "out", SEED, formal=True)
    with pytest.raises(RuntimeError, match="phase-9"):
        p.saved_before_gate()
    sd = phase7.SOAK_SAVED
    sd.mkdir(parents=True)
    (sd / "league.json").write_text("{}")
    sha, files, size = saved.folder_sha256(sd)
    (sd / saved.IDENTITY).write_text(json.dumps({"format": saved.FORMAT, "sha256": sha, "files": files,
                                                 "bytes": size, "check": 1}))
    assert p.saved_before_gate() == sd
    (sd / "league.json").write_text('{"changed": 1}')
    with pytest.raises(saved.SavedCopyError):
        p.saved_before_gate()


def test_the_scripted_interrupted_check_replays_its_schedule(tmp_path):
    from vespasian.verify import phase6

    ok, m = phase6.interrupted_check_replay(tmp_path / "s", 4242)
    assert ok, m
    assert m["crashed_mid_check"] and m["replay_equals_schedule"] and m["same_challenger"]
