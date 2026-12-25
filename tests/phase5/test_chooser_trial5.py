"""The move chooser's trial (vespasian/bench/chooser_trial.py): it refuses to start beside a run or to write into one, its
smoke mode plays and trains for real, and the comparison reads what the arms wrote. No test here measures speed.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from vespasian.bench import chooser_trial as T
from vespasian.league import model_api, versions
from vespasian.model5 import frames, net


@pytest.fixture
def alone(monkeypatch):
    """As if nothing else of the project ran (other tests may start real runs at the same time)."""
    monkeypatch.setattr(T, "live_runs", lambda folders=(), processes=None: [])


def _args(*extra):
    return ["run", "--smoke", *map(str, extra)]


# ------------------------------------------------------------------------------------------------ refusals
ME = (os.getpid(), 1, "python -m vespasian.bench.chooser_trial run")


@pytest.mark.parametrize("cmd, live", [
    ("/x/.venv/bin/python3 -m vespasian.ops.run runs/final", True),
    ("/opt/Python.app/Contents/MacOS/Python -m vespasian.ops.supervisor /x/runs/final", True),
    ("python -m vespasian.verify phase-9", True),
    ("/Users/a b/.venv/bin/python -X utf8 -u -m vespasian.ops.run x", True),
    ("node /x/engine/src/worker.js {}", True),
    ("python -m http.server", False), ("vim vespasian/ops/run.py", False), ("node other.js", False)])
def test_a_live_run_is_seen_in_the_process_list(cmd, live, monkeypatch, tmp_path):
    monkeypatch.setattr(T, "ROOT", tmp_path)
    assert bool(T.live_runs(processes=[ME, (999_999, 1, cmd)])) is live
    assert T.live_runs(processes=[ME, (999_999, os.getpid(), cmd)]) == []      # this trial's own children are not a run
    assert T.live_runs(processes=[(ME[0], 77, ME[2]), (77, 1, cmd)]) == []     # nor is what started it


def test_a_real_process_and_a_live_heartbeat_are_seen(monkeypatch, tmp_path):
    monkeypatch.setattr(T, "ROOT", tmp_path)
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        run = tmp_path / "elsewhere" / "final"
        run.mkdir(parents=True)
        (run / "heartbeat.json").write_text(json.dumps({"pid": p.pid, "phase": "gate"}))
        listed = [(a, 1 if a == p.pid else b, c) for a, b, c in T._processes()]
        assert any(a == p.pid for a, _, _ in listed)
        found = T.live_runs([run], processes=[x for x in listed if x[0] in (p.pid, os.getpid())])
        assert len(found) == 1 and str(p.pid) in found[0] and "gate" in found[0]
        (run / "heartbeat.json").write_text(json.dumps({"pid": 4_000_000, "phase": "train"}))
        assert T.live_runs([run], processes=listed[:0]) == []
    finally:
        p.kill()
        p.wait()


def test_it_refuses_beside_a_run_and_writes_nothing(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(T, "live_runs", lambda folders=(), processes=None: ["process 12: python -m vespasian.ops.run x"])
    assert T.main(_args("--out", tmp_path / "arm")) == T.EXIT_REFUSED
    assert "process 12" in capsys.readouterr().err and not (tmp_path / "arm").exists()


def test_it_never_writes_into_a_run_or_over_an_arm(alone, tmp_path, capsys):
    run = tmp_path / "final"
    (run / "versions").mkdir(parents=True)
    (run / "league.json").write_text("{}")
    v = run / "versions" / "V3.pt"
    versions.save_version(v, model_api.build(model_api.tiny_config(), seed=1), version=3, training_step=0)
    before = v.read_bytes(), sorted(p.name for p in run.rglob("*"))
    for out in (run, run / "trial", run / "versions" / "a" / "b"):
        assert T.main(_args("--out", out)) == T.EXIT_REFUSED
        assert "run's folder" in capsys.readouterr().err
    old = tmp_path / "old"
    old.mkdir()
    (old / "summary.json").write_text("{}")
    assert T.main(_args("--out", old)) == T.EXIT_REFUSED and "not empty" in capsys.readouterr().err
    assert before == (v.read_bytes(), sorted(p.name for p in run.rglob("*")))


@pytest.mark.parametrize("extra, match", [
    (("--hold-rows", 4), "hold_ms"), (("--weights", "/no/such.pt"), "no such version file"), (("--minutes", 0), "minutes")])
def test_wrong_arms_are_refused(alone, tmp_path, capsys, extra, match):
    assert T.main(_args("--out", tmp_path / "arm", *extra)) == T.EXIT_REFUSED
    assert match in capsys.readouterr().err and not (tmp_path / "arm").exists()


def test_a_real_arm_needs_weights_and_the_configured_device(alone, tmp_path, capsys, monkeypatch):
    assert T.main(["run", "--out", str(tmp_path / "arm")]) == T.EXIT_REFUSED
    capsys.readouterr()
    monkeypatch.setattr(model_api, "play_device", lambda: "mps")
    assert T.main(["run", "--out", str(tmp_path / "arm")]) == T.EXIT_REFUSED
    assert "--weights" in capsys.readouterr().err and not (tmp_path / "arm").exists()


def test_the_arm_runs_the_final_configurations_settings():
    from vespasian.ops import run

    a = T.parser().parse_args(["run", "--out", "x", "--smoke", "--no-inference", "--no-vector", "--min-rows", "48",
                               "--min-ms", "12", "--actor-device", "cpu", "--past-device", "cpu", "--no-cpu-inputs", "--no-one-copy",
                               "--no-one-read"])
    o = T.trainer_settings(a)
    assert o["actor_options"] == {"inference": False, "vector": False, "min_rows": 48, "min_ms": 12.0, "past_device": "cpu",
                                  "cpu_inputs": False, "one_copy": False, "one_read": False}
    assert o["actor_device"] == "cpu"
    real = run.trainer_options(json.loads(T.CONFIG.read_text())["config"])
    assert real["max_in_flight"] == 256 and real["pool"] is None and real["ppo"].batch_size == 8192
    assert set(o) == set(real) | {"actor_options", "actor_device"}
    assert o["ppo"].lr_schedule == real["ppo"].lr_schedule == "adaptive"


# ------------------------------------------------------------------------------------------------ the arithmetic
def test_rows_end_on_whole_steps_and_at_both_ends():
    E = T.Recorder._edges
    assert E(180, 900, 60) == [60.0 * k for k in range(1, 19)]
    assert E(0, 120, 60) == [60, 120] and E(90, 60, 60) == [60, 90, 150] and E(100, 60, 60) == [60, 100, 160] and E(20, 60, 60) == [20, 80]


@pytest.mark.parametrize("text, s", [("1:02.50", 62.5), ("00:01:03", 63), ("2-01:00:00", 176400), ("123:00.00", 7380)])
def test_cpu_times_of_both_systems_are_read(text, s):
    assert T._seconds(text) == s


# ------------------------------------------------------------------------------------------------ the smoke mode
def test_the_smoke_mode_plays_trains_and_compares(alone, tmp_path, capsys, monkeypatch):
    cfg = model_api.tiny_config()
    files = []
    for v in (0, 1, 2):
        files.append(tmp_path / f"V{v}.pt")
        versions.save_version(files[-1], model_api.build(cfg, seed=v), version=v, training_step=0)
    before = [f.read_bytes() for f in files]
    facts, monkey = model_api.facts_option, []
    real = T._trial_class

    def spy():
        cls = real()
        monkey.append((net.KEEP_TABLES, frames.FROM_BLOCKS, frames.FAST_END, net.MERGE_INPUTS, net.LEAN_PLAY,
                       os.environ.get(T.EVENT_ENV), model_api.facts_option()))
        return cls

    monkeypatch.setattr(T, "_trial_class", spy)
    monkeypatch.delenv(T.EVENT_ENV, raising=False)
    today, new = tmp_path / "today", tmp_path / "new"
    common = ("--weights", files[0], "--past", files[1], files[2])
    assert T.main(_args("--out", today, *common, "--no-keep-tables", "--no-inference", "--no-vector",
                        "--no-from-blocks", "--no-fast-end", "--no-merge-inputs", "--no-lean-play", "--no-cpu-inputs",
                        "--no-one-copy", "--no-one-read", "--event-shortcut", "off")) == 0
    assert T.main(_args("--out", new, *common, "--hold-rows", 3, "--hold-ms", 20, "--actor-device", "cpu",
                        "--past-device", "cpu")) == 0
    assert monkey == [(False,) * 5 + ("off", {"mode": "verify"}), (True,) * 5 + (None, {"mode": "verify"})]
    assert T.EVENT_ENV not in os.environ and net.MERGE_INPUTS is net.LEAN_PLAY is True
    assert net.KEEP_TABLES is frames.FROM_BLOCKS is frames.FAST_END is True and model_api.facts_option is facts                 # put back
    assert [f.read_bytes() for f in files] == before
    capsys.readouterr()
    for d in (today, new):
        s = json.loads((d / "summary.json").read_text())
        rows = [json.loads(x) for x in (d / "minutes.jsonl").read_text().splitlines()]
        assert s["complete"] and s["error"] is None and s["rows"] == sum(r["counted"] for r in rows) == 3
        assert not rows[0]["counted"] and s["seconds"] == pytest.approx(12, abs=3)
        assert s["decisions"] == sum(r["decisions"] for r in rows[1:]) > 0
        assert sum(r["updates"] for r in rows) >= 1 and sum(len(r["update_s"]) for r in rows) >= 1
        assert not any(s["bad"].values())
        assert s["passes"]["learner"]["rows"] + s["passes"]["past"]["rows"] == s["decisions"]
        assert s["passes"]["past"]["rows"] > 0
        assert s["cores_main"] > 0 and s["memory_gb_max"] > 0
    one, two = (json.loads((d / "summary.json").read_text()) for d in (today, new))
    assert [s["settings"]["live"]["event_shortcut"] for s in (one, two)] == ["off", "on"]
    assert one["wall_s_per_update"] is None or one["wall_s_per_update"] > 0
    assert one["settings"]["live"]["actor"] == one["settings"]["actor"] == {
        "device": "cpu", "inference": False, "vector": False, "hold_rows": 0, "hold_ms": 0.0, "min_rows": 0,
        "min_ms": 0.0, "keep_tables": False, "pack_small": False, "from_blocks": False, "fast_end": False,
        "cpu_inputs": False, "one_copy": False, "one_read": False, "past_device": None, "merge_inputs": False,
        "lean_play": False}
    assert two["settings"]["live"]["actor"] == two["settings"]["actor"] and two["settings"]["actor"]["past_device"] == "cpu"
    assert one["held"] == 0 and two["held"] > 0
    # the comparison: one screen, a column per arm, and what must be said about these
    assert T.main(["compare", str(today), str(new), str(today)]) == 0
    text = capsys.readouterr().out
    lines = text.splitlines()
    assert len(lines) <= 40 and max(map(len, lines[:24])) <= 100
    assert lines[0].split() == ["today", "new", "today"]
    assert "new's chooser: " in text and "past_device cpu" in text and "event_shortcut on" in text
    assert "smoke run" in text and "same chooser and differ by +0.0%" in text and "not comparable" not in text
    assert T.main(["compare", str(tmp_path / "nothing")]) == T.EXIT_REFUSED


def test_a_run_that_starts_meanwhile_stops_the_trial(tmp_path, monkeypatch, capsys):
    calls = []

    def live(folders=(), processes=None):
        calls.append(1)
        return [] if len(calls) <= 2 else ["process 12: python -m vespasian.ops.run x"]

    monkeypatch.setattr(T, "live_runs", live)
    assert T.main(_args("--out", tmp_path / "arm")) == T.EXIT_REFUSED
    assert "started meanwhile" in capsys.readouterr().err
    s = json.loads((tmp_path / "arm" / "summary.json").read_text())
    assert not s["complete"] and "process 12" in s["error"]
    assert not (tmp_path / "arm" / "run" / "trainer" / "ring.json").exists()           # closed as ever
