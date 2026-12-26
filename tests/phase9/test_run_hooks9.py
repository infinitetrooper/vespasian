"""What the soak needs from the run command and the supervisor (docs/verification/phase-9-design.md), written before
the change:
  - the heartbeat carries the run's training-decision counter (9.2's training-time rate is read from it);
  - a run resumed with --witness writes RUN_DIR/resumes.jsonl: the session, the checkpoint it resumed from (seq and
    the time it was written), its update count and the 7.2 field comparison against that checkpoint's witness (7.2a
    and 9.6 judged on the soak);
  - the supervisor passes verify's run limits (--witness, --max-checks, ...) through to every run it starts:
    supervisor.build(run_dir, run_args=[...]) and `python -m vespasian.ops.supervisor RUN_DIR -- ARGS...`.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SEED = 9091


def _cfg(rd: Path, **dev_run):
    from vespasian.ops import run, runcfg

    k = dev_run.pop("k_updates", 2)
    cfg = run.dev_config(SEED, k_updates=k, **dev_run)
    rd.mkdir(parents=True, exist_ok=True)
    runcfg.write(rd / "run-config.json", cfg)
    return cfg


def test_the_heartbeat_carries_the_decision_counter(tmp_path):
    from vespasian.ops import procs, run

    rd = tmp_path / "run"
    _cfg(rd, trainer="scripted", player="scripted", max_checks=2)
    r = run.Run(rd)
    assert r.go() == 0
    hb = procs.read_heartbeat(rd / "heartbeat.json")
    assert hb["updates"] == 4 and hb["decisions"] > 0 and hb["decisions"] == r.counters["decisions"]


def test_a_resume_with_witness_writes_its_record(tmp_path):
    from vespasian.ops import procs, run

    rd = tmp_path / "run"
    _cfg(rd, k_updates=5, trainer="scripted", player="scripted", max_checks=6, gate_script={"2": 0.6},
         scripted={"update_sleep_s": 0.05})
    p = subprocess.Popen([sys.executable, "-m", "vespasian.ops.run", str(rd), "--witness"], cwd=ROOT,
                         start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 240
        while True:
            hb = procs.read_heartbeat(rd / "heartbeat.json") or {}
            if int(hb.get("updates") or 0) >= 13 and hb.get("pid") == p.pid:
                break
            assert p.poll() is None and time.monotonic() < deadline
            time.sleep(0.02)
        os.killpg(p.pid, signal.SIGKILL)
    finally:
        if p.poll() is None:
            os.killpg(p.pid, signal.SIGKILL)
        p.wait()
    assert not (rd / "resumes.jsonl").exists()                        # nothing written by a fresh start
    r = run.Run(rd, limits={"witness": True})
    recs = [json.loads(x) for x in (rd / "resumes.jsonl").read_text().splitlines()]
    assert len(recs) == 1
    x = recs[0]
    assert x["session"] == r.session and x["resumed_from_seq"] == r.league.resumed_from["seq"]
    assert x["checkpoint_time"] == r.league.resumed_from["time"] and x["field_differences"] == []
    assert x["updates"] == int((r.league.trainer_state or {}).get("updates", 0))
    assert r.go() == 0
    # without --witness a resume writes no record (production runs are unchanged)
    r2 = run.Run(rd)
    r2.close()
    assert len((rd / "resumes.jsonl").read_text().splitlines()) == 1


def test_the_supervisor_passes_run_limits_through(tmp_path):
    from vespasian.ops import supervisor

    s = supervisor.build(tmp_path / "rd", run_args=["--witness", "--max-checks", "2"])
    assert s.argv[-4:] == [str(tmp_path / "rd"), "--witness", "--save-before-gate", str(tmp_path / "copy")]
    assert supervisor.build(tmp_path / "rd").argv[-1] == str(tmp_path / "rd")
    assert supervisor.parse_args([str(tmp_path / "rd"), "--", "--witness"]) == (str(tmp_path / "rd"), ["--witness"])
    assert supervisor.parse_args([str(tmp_path / "rd")]) == (str(tmp_path / "rd"), [])
