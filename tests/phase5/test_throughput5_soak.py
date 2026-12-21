"""Check 5.3 judged from the soak's hour 2 (user decision 2026-12-21: "yes, judge 5.3 from the soak and move 5.4";
docs/decisions.md "5.3 judged from the soak's hour 2"). Written before the code.

The soak (Phase 9, 8 h) runs the exact final system alone; 5.3 no longer has a separate 30-minute run.

Contract (vespasian/bench/throughput5.py):
    judge_5_3_soak(samples, kills, cfg, start_record, *, hour_s=3600) -> {"5.3a", "5.3b", "5.3c"}, each
        {"passed", "why", ...measured}
        5.3a: hour 2's rate in decisions per second of TRAINING time (vespasian/ops/soak.hourly: gate checks and
              planned restarts left out, the same reading as 9.2) >= 214; hour 2's training time >= 30 minutes
              (duration_s, scaled by hour_s / 3600); the soak reached the end of hour 2. The wall-clock rate beside it.
        5.3b: every hour-2 sample's memory (the run's processes summed, memory_bytes, in GB of 1024**3 like 5.3b's
              tree total) < 12 GB; growth (last sample / the sample 20 minutes before it - 1) < 5%, over the samples
              9.3 reads (memory present, heartbeat fresh, each session's first settle_s left out).
        5.3c: the soak's run configuration (run-config.json "frozen") and the live start record's values for workers,
              transport, operating point and PPO passes all equal thresholds5["5.3c"] (= FROZEN).
    judge_5_3_from_soak(soak_dir) -> the same, read from the soak's folder (samples.jsonl, kills.jsonl, summary.json,
        run/run-config.json, run/start-record.json); the first 8 hours only, like every 9.x check.
"""
from __future__ import annotations

import json

import pytest

from tests.phase9 import synth9

GIB = 1024 ** 3


def _cfg(**frozen):
    from vespasian.config import FROZEN

    return {"frozen": dict(FROZEN, **frozen)}


def _start(**actual):
    from vespasian.config import FROZEN

    a = {k: FROZEN[k] for k in ("format_id", "workers", "transport", "operating_point", "ppo_passes")}
    a.update(actual)
    return {"frozen": dict(FROZEN), "actual": a, "equal": not actual}


def _judge(s, cfg=None, start=None):
    from vespasian.bench.throughput5 import judge_5_3_soak

    return judge_5_3_soak(s["samples"], s["kills"], cfg or _cfg(), start or _start(), hour_s=s["hour_s"])


def test_passes_at_215_per_second():
    r = _judge(synth9.soak(rate=215.0))
    assert r["5.3a"]["passed"], r["5.3a"]
    assert r["5.3a"]["decisions_per_s"] == pytest.approx(215.0, rel=0.01)
    assert r["5.3a"]["hour"] == 2 and r["5.3a"]["train_s"] >= 1800
    assert r["5.3b"]["passed"], r["5.3b"]
    assert r["5.3b"]["peak_memory_gb"] < 12.0 and abs(r["5.3b"]["growth"]) < 0.05
    assert r["5.3c"]["passed"], r["5.3c"]


def test_fails_at_213_per_second():
    r = _judge(synth9.soak(rate=213.0))
    assert not r["5.3a"]["passed"]
    assert any("214" in w for w in r["5.3a"]["why"]), r["5.3a"]["why"]
    assert r["5.3b"]["passed"] and r["5.3c"]["passed"]          # the three are judged separately


def test_fails_on_12_1_gb():
    r = _judge(synth9.soak(rate=215.0, base_mem=12.1 * GIB))
    assert not r["5.3b"]["passed"]
    assert r["5.3b"]["peak_memory_gb"] > 12.0
    assert any("12" in w for w in r["5.3b"]["why"]), r["5.3b"]["why"]
    assert r["5.3a"]["passed"]


def test_fails_on_growth_over_the_last_20_minutes():
    r = _judge(synth9.soak(rate=215.0, leak_bph=1.5e9))       # 8.5 -> 9.0 GB over hour 2's last 20 min: ~5.9%
    assert not r["5.3b"]["passed"]
    assert r["5.3b"]["growth"] > 0.05
    assert r["5.3b"]["peak_memory_gb"] < 12.0
    assert any("grew" in w for w in r["5.3b"]["why"]), r["5.3b"]["why"]
    ok = _judge(synth9.soak(rate=215.0, leak_bph=0.5e9))       # ~2%: fine
    assert ok["5.3b"]["passed"], ok["5.3b"]


def test_gate_and_kill_time_is_left_out_of_the_rate():
    # hour 2 holds a 15-minute gate check (training paused; the planned worker kill 2 minutes into it) and the planned
    # trainer kill (the run down 5 minutes, then a new session): the training-time rate is still 215, the wall-clock
    # rate beside it is far lower
    s = synth9.soak(rate=215.0, gate_at_h=(1.4, 4.3), gate_len_s=900.0, trainer_kill_h=1.7, restart_s=300.0)
    r = _judge(s)
    assert r["5.3a"]["passed"], r["5.3a"]
    assert r["5.3a"]["decisions_per_s"] == pytest.approx(215.0, rel=0.01)
    assert r["5.3a"]["wall_decisions_per_s"] < 214.0
    assert 1800 <= r["5.3a"]["train_s"] < 3600 - 900
    assert r["5.3b"]["passed"], r["5.3b"]                      # the restart's memory ramp is settled out (9.3's rule)


def test_too_little_training_time_in_hour_2_fails():
    s = synth9.soak(rate=215.0, gate_at_h=(1.1, 4.3), gate_len_s=2000.0, worker_kill=False)
    r = _judge(s)
    assert not r["5.3a"]["passed"]
    assert any("30" in w or "1800" in w for w in r["5.3a"]["why"]), r["5.3a"]["why"]


def test_a_soak_that_did_not_reach_the_end_of_hour_2_fails():
    s = synth9.soak(rate=215.0, hours=1.5, trainer_kill_h=None, gate_at_h=(5.0,))
    r = _judge(s)
    assert not r["5.3a"]["passed"] and not r["5.3b"]["passed"]


def test_5_3c_reads_the_soaks_configuration_and_start_record():
    s = synth9.soak(rate=215.0)
    assert not _judge(s, cfg=_cfg(workers=4))["5.3c"]["passed"]
    assert not _judge(s, cfg=_cfg(ppo_passes=1))["5.3c"]["passed"]
    assert not _judge(s, start=_start(transport="ipc"))["5.3c"]["passed"]
    from vespasian.bench.throughput5 import judge_5_3_soak
    assert not judge_5_3_soak(s["samples"], s["kills"], _cfg(), None, hour_s=3600.0)["5.3c"]["passed"]


def write_soak(d, s, cfg=None, start=None):
    """A soak folder as soakrun writes it (the files 5.3 reads)."""
    d.mkdir(parents=True, exist_ok=True)
    (d / "run").mkdir(exist_ok=True)
    (d / "samples.jsonl").write_text("".join(json.dumps(x) + "\n" for x in s["samples"]))
    (d / "kills.jsonl").write_text("".join(json.dumps(x) + "\n" for x in s["kills"]))
    (d / "summary.json").write_text(json.dumps({"t0": s["t0"], "soak_s": s["hours"] * s["hour_s"],
                                                "every_s": s["every_s"], "ended": "stopped_by_watcher"}))
    (d / "run" / "run-config.json").write_text(json.dumps(cfg or _cfg()))
    (d / "run" / "start-record.json").write_text(json.dumps(start or _start()))
    return d


def test_judged_from_a_soak_folder(tmp_path):
    from vespasian.bench.throughput5 import judge_5_3_from_soak

    d = write_soak(tmp_path / "soak", synth9.soak(rate=215.0))
    r = judge_5_3_from_soak(d)
    assert all(r[c]["passed"] for c in ("5.3a", "5.3b", "5.3c")), r
    assert r["5.3a"]["soak_folder"] == str(d)
    d2 = write_soak(tmp_path / "slow", synth9.soak(rate=213.0))
    assert not judge_5_3_from_soak(d2)["5.3a"]["passed"]
    with pytest.raises(FileNotFoundError, match="soak"):
        judge_5_3_from_soak(tmp_path / "missing")


def test_verify_phase5_judges_5_3_from_the_given_soak_folder(tmp_path, monkeypatch):
    """`verify phase-5 --only 5.3a,5.3b,5.3c --soak DIR`: no 30-minute run, no quiet-machine refusal; verify.json
    holds the three results read from DIR."""
    from vespasian.verify import phase5

    monkeypatch.setattr(phase5, "DEV_REGISTER", tmp_path / "dev-register.jsonl")
    monkeypatch.delenv("VESPASIAN_DEV_SEED_REGISTER", raising=False)
    monkeypatch.setattr(phase5, "QUIET_GLOB", str(tmp_path / "QUIET-*"))
    (tmp_path / "QUIET-3.7").write_text("")                     # 5.3 no longer waits for a quiet machine
    d = write_soak(tmp_path / "soak", synth9.soak(rate=215.0))
    v, code = phase5.run(only=["5.3a,5.3b,5.3c"], out_dir=tmp_path / "out", dev=True, soak_dir=d)
    assert code == 0, {c: v["checks"][c] for c in ("5.3a", "5.3b", "5.3c")}
    for c in ("5.3a", "5.3b", "5.3c"):
        assert v["checks"][c]["status"] == "pass"
        assert v["checks"][c]["measured"]["soak_folder"] == str(d)
    assert v["checks"]["5.3a"]["measured"]["decisions_per_s"] == pytest.approx(215.0, rel=0.01)
    on_disk = json.loads((tmp_path / "out" / "verify.json").read_text())
    assert on_disk["checks"]["5.3a"]["status"] == "pass"

    v, code = phase5.run(only=["5.3a"], out_dir=tmp_path / "out2", dev=True, soak_dir=tmp_path / "no-soak")
    assert code == 1 and v["checks"]["5.3a"]["status"] == "error"
    assert "soak" in v["checks"]["5.3a"]["error"]


def test_5_3_is_not_a_timed_run_any_more_and_5_4_still_is():
    from vespasian.verify import phase5

    assert "5.4" in phase5.TIMED
    assert not {"5.3a", "5.3b", "5.3c"} & set(phase5.TIMED)
    assert set(phase5.SOAK_JUDGED) == {"5.3a", "5.3b", "5.3c"}


def test_the_cli_has_the_soak_option():
    import subprocess
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    r = subprocess.run([sys.executable, "-m", "vespasian.verify", "phase-5", "--help"], cwd=root, capture_output=True,
                       text=True)
    assert r.returncode == 0 and "--soak" in r.stdout
