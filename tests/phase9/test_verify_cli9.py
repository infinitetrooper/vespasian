"""`python -m vespasian.verify phase-9` (vespasian/verify/phase9.py), written before the code: the check list, the
formal call's refusals (nothing is started), the scripted development call end to end (the driver, the analysis and
verify.json, about a minute, one process), --rejudge, --clean-start.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
REAL_KIND = __import__("vespasian.league.model_api", fromlist=["KIND"]).KIND
SEED = 97_531_000


def run(*args):
    return subprocess.run([sys.executable, "-m", "vespasian.verify", *args], cwd=ROOT, capture_output=True, text=True,
                          timeout=120)


def test_list_and_options():
    from vespasian.verify import phase9

    r = run("phase-9", "--list")
    assert r.returncode == 0
    ids = r.stdout.split()
    assert ids == list(phase9.CHECK_IDS)
    assert ids[:11] == ["9.1", "9.2", "9.3", "9.4", "9.5", "9.6", "9.7", "9.8", "9.9", "9.11", "9.12"]
    assert {"6.6a", "6.8", "6.13d", "6.15e", "7.2a", "7.2b", "7.2c", "7.2d", "7.8a"} <= set(ids)
    h = run("phase-9", "--help")
    for opt in ("--dev", "--scripted", "--only", "--list", "--out", "--seed", "--rejudge", "--clean-start",
                "--exit-check"):
        assert opt in h.stdout, opt
    bad = run("phase-9", "--dev", "--scripted", "--only", "9.99")
    assert bad.returncode == 2 and "unknown check id" in bad.stderr


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    from vespasian.league import model_api
    from vespasian.verify import phase9

    runs = tmp_path / "runs" / "phase-9"
    monkeypatch.setattr(phase9, "RUNS_DIR", runs)
    monkeypatch.setattr(phase9, "DEV_DIR", runs / "dev")
    monkeypatch.setattr(phase9, "DEV_REGISTER", runs / "seeds-dev.jsonl")
    monkeypatch.setattr(phase9, "DEV_REGISTERS", (runs / "seeds-dev.jsonl", tmp_path / "phase7-dev.jsonl"))
    monkeypatch.setattr(phase9, "ATTEMPTS", runs / "attempts.json")
    monkeypatch.setattr(phase9, "PIDS", runs / "pids.jsonl")
    manifest = tmp_path / "manifest.json"
    manifest.write_text("{}")
    monkeypatch.setattr(phase9, "MANIFEST", manifest)
    monkeypatch.setattr(model_api, "KIND", "phase5-model")
    monkeypatch.setattr(phase9, "k_fixed", lambda: 400)
    w = json.loads((ROOT / "config/final-run-config.json").read_text())
    w["config"]["k_updates"] = 400
    w["unconfirmed"] = {"run_seed": "drawn at 9.10"}
    final = tmp_path / "final-run-config.json"
    final.write_text(json.dumps(w))
    monkeypatch.setattr(phase9, "FINAL_CONFIG", final)
    monkeypatch.setenv("VESPASIAN_DEV_SEED_REGISTER", str(tmp_path / "external.jsonl"))
    return tmp_path


def _refused(match):
    from vespasian.verify import phase9

    with pytest.raises(phase9.Refused, match=match):
        phase9.run(only=["9.1"], dev=False, run_seed=None)


def test_formal_refusals(sandbox, monkeypatch):
    from vespasian.league import model_api
    from vespasian.verify import phase9

    started = []
    monkeypatch.setattr(phase9.Phase9, "_soak", lambda self: started.append(1))
    with monkeypatch.context() as m:
        m.setattr(model_api, "KIND", "thin-standin")
        _refused("stand-in")
    with monkeypatch.context() as m:
        m.setattr(phase9, "MANIFEST", sandbox / "absent.json")
        _refused("manifest")
    with monkeypatch.context() as m:
        m.setattr(phase9, "k_fixed", lambda: None)
        _refused("K is not fixed")
    with monkeypatch.context() as m:
        m.setattr(phase9, "k_fixed", lambda: 401)
        _refused("not 5.11's")
    w = json.loads(phase9.FINAL_CONFIG.read_text())
    phase9.FINAL_CONFIG.write_text(json.dumps(dict(w, unconfirmed={"run_seed": "x", "ppo": "5.5 and 5.10"})))
    _refused(r"draft in \['ppo'\]")
    phase9.FINAL_CONFIG.write_text(json.dumps(w))
    # a seed used in development
    phase9.register_dev_seed(SEED, "test")
    with pytest.raises(phase9.Refused, match="already used"):
        phase9.run(only=["9.1"], dev=False, run_seed=SEED)
    # the soak's 3 attempts
    for _ in range(3):
        phase9.record_attempt("soak", {"run_seed": 1, "status": "fail"})
    _refused("attempts are used up")
    assert started == []


def test_formal_refuses_a_configuration_the_run_would_refuse(sandbox, monkeypatch):
    from vespasian.ops import launch
    from vespasian.verify import phase9

    def no(cfg, root):
        raise launch.Refused("the run would refuse this configuration: trainer device 'mps' is not available")
    monkeypatch.setattr(launch, "_settings", no)
    _refused("would refuse")


def test_phase7_rate_reader(tmp_path):
    from vespasian.verify import phase9

    p = tmp_path / "verify.json"
    assert phase9.phase7_rate(p) is None
    p.write_text(json.dumps({"formal": True, "checks": {"7.7d": {"status": "pass",
                                                                 "measured": {"growth": {"bytes_per_hour": 2.5e7}}}}}))
    assert phase9.phase7_rate(p) == 2.5e7
    p.write_text(json.dumps({"formal": False, "checks": {"7.7d": {"status": "pass",
                                                                  "measured": {"growth": {"bytes_per_hour": 1}}}}}))
    assert phase9.phase7_rate(p) is None


def test_scripted_dev_call_end_to_end_and_rejudge(sandbox, monkeypatch):
    from vespasian.league import model_api
    from vespasian.verify import phase9

    # the scripted 7.2 rows run a child process, which reads the real model kind: put it back (a development call
    # needs no Phase 5 model)
    monkeypatch.setattr(model_api, "KIND", REAL_KIND)

    v, code = phase9.run(dev=True, scripted=True, run_seed=SEED, only=["9.1", "9.2", "9.6", "7.2a", "7.2d", "6.15e"])
    path = phase9.DEV_DIR / "verify.json"
    d = json.loads(path.read_text())
    assert d["phase"] == 9 and d["formal"] is False and d["scripted"] is True
    c = d["checks"]
    for cid in ("9.1", "9.2", "9.6", "7.2a", "7.2d", "6.15e"):
        assert c[cid]["status"] in ("pass", "fail"), (cid, c[cid].get("error"))
        assert c[cid]["info_only"] is True
    assert c["9.1"]["status"] == "pass", c["9.1"]["measured"]
    assert c["7.2a"]["measured"]["soak"]["ok"] is True and c["7.2a"]["measured"]["scripted"]["pass"] is True
    assert c["7.2d"]["status"] == "pass"
    assert c["6.15e"]["measured"]["scripted"]["replay_equals_schedule"] is True
    assert c["9.6"]["status"] == "fail" and "planned_node_worker_kill_missing" in c["9.6"]["measured"]["soak"]["failed"]
    assert d["soak"]["ended"] == "stopped_by_watcher"
    soak_t0 = d["soak"]["t0"]
    reg = [json.loads(x) for x in phase9.DEV_REGISTER.read_text().splitlines()]
    assert reg[-1]["run_seed"] == SEED
    # judged again from the same folder: no new soak
    v2, _ = phase9.run(dev=True, scripted=True, rejudge=True, only=["9.5"])
    d2 = json.loads(path.read_text())
    assert d2["soak"]["t0"] == soak_t0 and d2["rejudge"] is True
    assert d2["checks"]["9.5"]["measured"]["soak"]["waiting_for"] == "7.7d"
    assert d2["checks"]["9.1"]["status"] == "pass"            # kept from the first call
    assert not (phase9.ATTEMPTS).exists()                      # a development call is never an attempt


def test_clean_start_wraps_9_10():
    from vespasian.verify import phase9

    r, code = phase9.clean_start(check=lambda: {"ok": True, "failed": []})
    assert code == 0 and r["status"] == "pass"
    r, code = phase9.clean_start(check=lambda: {"ok": False, "failed": ["runs_not_empty"]})
    assert code == 1 and r["measured"]["failed"] == ["runs_not_empty"]


def test_a_failed_soak_is_run_once_and_every_check_reports_its_error(tmp_path, monkeypatch):
    """Hunt round 3: 9.1's soak raised and 9.2 started a whole new soak (formal: another 8 h per check). The first
    failure of a shared result is kept; every later check that needs it reports that error without running it."""
    from vespasian.verify import phase9

    calls = []

    def boom(self):
        calls.append(1)
        raise ProcessLookupError(3, "No such process")

    monkeypatch.setattr(phase9.Phase9, "_soak", boom)
    v, _ = phase9.run(only="9.1,9.2,9.3,7.2a,6.8", out_dir=tmp_path / "v", dev=True, run_seed=77, scripted=True)
    assert len(calls) == 1
    for cid in ("9.1", "9.2", "9.3", "7.2a", "6.8"):
        rec = v["checks"][cid]
        assert rec["status"] == "error", (cid, rec)
        assert "ProcessLookupError" in rec["error"] and "No such process" in rec["error"], rec["error"]
    assert "earlier" not in v["checks"]["9.1"]["error"]
    assert "failed earlier (in 9.1)" in v["checks"]["9.2"]["error"]


def test_a_shared_result_that_succeeds_is_still_computed_once(tmp_path):
    from vespasian.verify import phase9

    p = phase9.Phase9(tmp_path, 5, False, scripted=True)
    n = []
    assert p.shared("x", lambda: n.append(1) or 7) == 7 and p.shared("x", lambda: n.append(1) or 8) == 7
    assert n == [1]
