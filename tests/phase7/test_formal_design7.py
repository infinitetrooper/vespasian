"""The formal design changes of 2026-12-20 (user decisions, docs/decisions.md), written before the code.

7.2: the engine run waits for one gate cycle after the resume, not two: it ends after updates // K + 1 checks
     (checks7.stop_checks_7_2), so the gate is shown to fire and act once during training after the kill.
"""
from __future__ import annotations

import pytest


def test_7_2_ends_one_gate_cycle_after_the_checks_reached_by_the_kill():
    from vespasian.ops import checks7

    assert checks7.stop_checks_7_2(50, 100) == 1        # formal: K above 50 -> killed before check 1; check 1 after
    assert checks7.stop_checks_7_2(10, 2) == 6          # development: 5 checks by the kill, one more after it
    assert checks7.stop_checks_7_2(50, 50) == 2


# ---------------------------------------------------------------------------------------------------- saved copy
"""7.3d and 7.8a start from a saved copy (vespasian/ops/saved.py; user decision 2026-12-20, "Start from a saved copy"):

    the run command's verify limit save_before_gate (--save-before-gate DIR): right after the first gate check's begin
        checkpoint (the challenger saved, attempt 0, no gate game played) the run copies its folder to DIR (without
        its process files: heartbeat, roles, pids, start record, the ring record) and writes DIR/saved-copy.json, its
        identity: home folder, check 1, the rolling checkpoint's seq and sha256, updates, run seed, run time, and the
        sha256 of every other file in DIR (saved.folder_sha256);
    saved.copy_to(saved_dir, dest) -> started-from record: a run folder started from the copy. The run records its
        files by path (league records, the check in progress, the trainer's opponents), so the newest checkpoint and
        league.json are rewritten with dest's paths (nothing points into the saved copy or the home folder, so a run
        from the copy never reads, changes or deletes another folder's files); dest/started-from.json names the copy.
"""
import json  # noqa: E402
import types  # noqa: E402
from pathlib import Path  # noqa: E402

SEED_D7 = 7_220_001


def _scripted_cfg(rd: Path, **dev_run):
    from vespasian.ops import run, runcfg

    k = dev_run.pop("k_updates", 2)
    cfg = run.dev_config(SEED_D7, k_updates=k, trainer="scripted", player="scripted", **dev_run)
    rd.mkdir(parents=True, exist_ok=True)
    runcfg.write(rd / "run-config.json", cfg)
    return cfg


def _strings(x):
    if isinstance(x, str):
        yield x
    elif isinstance(x, dict):
        for k, v in x.items():
            yield from _strings(k)
            yield from _strings(v)
    elif isinstance(x, (list, tuple)):
        for v in x:
            yield from _strings(v)


def _produce(tmp_path):
    from vespasian.ops import run

    home = tmp_path / "producer"
    _scripted_cfg(home, k_updates=3)
    saved_dir = tmp_path / "saved"
    code = run.Run(home, limits={"max_checks": 2, "save_before_gate": str(saved_dir)}).go()
    assert code == 0
    return home, saved_dir


def test_the_run_saves_its_folder_right_after_the_first_checks_begin_checkpoint(tmp_path):
    from vespasian.ops import saved
    from vespasian.ops.ckpt import RollingStore

    home, sd = _produce(tmp_path)
    ident = json.loads((sd / "saved-copy.json").read_text())
    assert ident["home"] == str(home) and ident["check"] == 1 and ident["updates"] == 3
    assert ident["run_seed"] == SEED_D7
    assert (ident["sha256"], ident["files"]) == saved.folder_sha256(sd)[:2]
    assert saved.identity(sd)["sha256"] == ident["sha256"]
    meta, payload = RollingStore(sd / "rolling").latest()
    assert meta["seq"] == ident["rolling_seq"] and meta["sha256"] == ident["rolling_sha256"]
    ip = payload["league"]["in_progress"]
    assert ip["check"] == 1 and ip["attempt"] == 0 and payload["league"]["checks"] == []
    games = [json.loads(x) for x in (sd / "games.jsonl").read_text().splitlines() if x.strip()] \
        if (sd / "games.jsonl").exists() else []
    assert not [g for g in games if g["purpose"] == "gate"]
    for f in ("heartbeat.json", "roles.json", "pids.jsonl", "start-record.json", "trainer/ring.json"):
        assert not (sd / f).exists(), f
    # the producer went on to play its checks in its own folder
    assert json.loads((home / "league.json").read_text())["state"]["checks"] == 2
    # a changed file is caught
    (sd / "run-config.json").write_text((sd / "run-config.json").read_text() + " ")
    with pytest.raises(saved.SavedCopyError):
        saved.identity(sd)


def test_a_run_started_from_the_copy_plays_the_first_check_in_its_own_folder_only(tmp_path):
    from vespasian.ops import run, saved
    from vespasian.ops.ckpt import RollingStore

    home, sd = _produce(tmp_path)
    before = saved.folder_sha256(sd)
    for i in range(2):
        dest = tmp_path / f"trial-{i}"
        st = saved.copy_to(sd, dest)
        assert st["saved"]["sha256"] == before[0] and st["saved"]["path"] == str(sd) and st["dest"] == str(dest)
        assert json.loads((dest / "started-from.json").read_text()) == st
        meta, payload = RollingStore(dest / "rolling").latest()
        texts = list(_strings(payload["league"])) + list(_strings(payload["trainer"]["state"]))
        assert not [s for s in texts if str(home) in s or str(sd) in s]
        assert payload["league"]["in_progress"]["path"].startswith(str(dest))
        assert [v["seq"] for v in RollingStore(dest / "rolling").valid()] == [meta["seq"]]
        assert json.loads((dest / "league.json").read_text()) == json.loads(json.dumps(payload["league"]))
        assert run.Run(dest, limits={"max_checks": 1}).go() == 0
        lg = json.loads((dest / "league.json").read_text())
        assert [(c["check"], c["attempt"]) for c in lg["checks"]] == [(1, 1)]
        assert all(str(dest) in r["path"] for r in lg["records"])
    assert saved.folder_sha256(sd) == before                # the copy is never changed by a run started from it
    assert (sd / "checks" / "check-0001.pt").exists()


def test_the_run_command_line_takes_the_limit():
    from vespasian.ops import run

    with pytest.raises(SystemExit):
        run.main(["--help"])
    import inspect
    assert "--save-before-gate" in inspect.getsource(run.main)


def test_7_8a_judges_time_series_from_the_runs_start(tmp_path):
    """A run started from the copy: the copy's time-sampled rows end hours before the run starts (a wall-clock gap
    that is no monitoring gap), so time series are judged from the run's start; step-keyed series keep the folder's
    rows (the run continues them without a gap)."""
    from vespasian.config import FROZEN
    from vespasian.ops import monitor

    old = monitor.Metrics(tmp_path, "s-copy")
    new = monitor.Metrics(tmp_path, "s-run")
    t0 = 1_000_000.0
    for name in monitor.SERIES:
        key = monitor.STEP_KEY[name]
        if key == "time":
            for i in range(5):
                old.log(name, t0 - 7200 + 60 * i, 1.0)
        else:
            for i in range(0 if name == "yardstick_win_rates" else 1, 4):
                old.log(name, i, 1.0)
    for name in monitor.SERIES:
        if monitor.STEP_KEY[name] == "time":
            for i in range(16):
                new.log(name, t0 + 60 * i, 1.0)
    # the rows' wall time: the copy's are old, the run's from t0 on
    for f in (tmp_path / "metrics").glob("*.jsonl"):
        rows = [json.loads(x) for x in f.read_text().splitlines()]
        for r in rows:
            r["t"] = r["step"] if isinstance(r["step"], float) else (t0 - 7000 if r["session"] == "s-copy" else t0)
        f.write_text("".join(json.dumps(r) + "\n" for r in rows))
    actual = {k: FROZEN[k] for k in ("format_id", "showdown_commit", "workers", "transport", "operating_point",
                                     "ppo_passes", "turn_cap", "draw_value") if k in FROZEN}
    monitor.start_record(tmp_path, {"frozen": dict(FROZEN)}, actual)
    assert monitor.judge_7_8(tmp_path, run_s=900)["ok"] is False         # the copy's wall-clock gap
    j = monitor.judge_7_8(tmp_path, run_s=900, since_t=t0)
    assert j["ok"] is True, j
    assert j["since_t"] == t0 and j["series"]["losses"]["rows"] == 3


def test_7_3d_trials_and_7_8a_start_from_copies_of_the_saved_folder(tmp_path, monkeypatch):
    from vespasian.ops import checks7, killmatrix, saved

    home, sd = _produce(tmp_path)
    ident = saved.identity(sd)
    seen = []

    def fake_trial(role, rd, start, *, seed, timeout_s, settle=None):
        seen.append((role, Path(rd), seed))
        return {"role": role, "ok": True, "recovery_s": 1.0, "killed_pid": 1, "session_before": "a",
                "session_after": "b", "leftover_pids": [], "error": None}
    monkeypatch.setattr(killmatrix, "run_trial", fake_trial)
    rows = checks7.j_7_3(tmp_path / "k", 99, formal=False, trials=2, k=3, saved=sd)
    gate = [x for x in seen if x[0] == "gate_runner"]
    assert len(gate) == 2 and len({s for _, _, s in gate}) == 2          # each trial draws its own seed
    for _, rd, _ in gate:
        st = json.loads((rd / "started-from.json").read_text())
        assert st["saved"]["sha256"] == ident["sha256"] and st["saved"]["path"] == str(sd)
    for role, rd, _ in seen:
        if role != "gate_runner":
            assert not (rd / "started-from.json").exists()               # the other roles start fresh runs
    d = {r["id"]: r for r in rows}["7.3d"]["measured"]
    assert [t["started_from"]["saved"]["sha256"] for t in d["trials"]] == [ident["sha256"]] * 2
    assert all(isinstance(t["trial_seed"], int) for t in d["trials"])

    calls = []

    class FakePopen:
        def __init__(self, argv, **kw):
            calls.append(argv)
            self.pid, self.returncode = 0, 0

        def poll(self):
            return 0

        def wait(self):
            return 0
    import subprocess as sp
    monkeypatch.setattr(checks7, "subprocess", types.SimpleNamespace(Popen=FakePopen, run=sp.run,
                                                                     DEVNULL=sp.DEVNULL))
    rows = checks7.j_7_8(tmp_path / "m", 98, formal=False, run_s=0.0, k=3, saved=sd)
    argv = calls[-1]
    rd = Path(argv[argv.index("vespasian.ops.run") + 1])
    assert json.loads((rd / "started-from.json").read_text())["saved"]["sha256"] == ident["sha256"]
    assert float(argv[argv.index("--max-seconds") + 1]) == pytest.approx(ident["run_time_s"] + 0.0)
    m = {r["id"]: r for r in rows}["7.8a"]["measured"]
    assert m["started_from"]["saved"]["sha256"] == ident["sha256"] and m["since_t"] is not None


def test_verify_gets_the_copy_from_7_2s_engine_run_or_fails_loudly(tmp_path, monkeypatch):
    from vespasian.verify import phase7

    p = phase7.Phase7(tmp_path, 12345, formal=False)
    monkeypatch.setattr(p, "_resume_engine", lambda d, progress: [{"id": "engine", "pass": True, "threshold": None,
                                                                    "measured": {"saved_copy": None}}])
    with pytest.raises(RuntimeError, match="saved copy"):
        p.saved_before_gate()
