"""The Mac's trial of the split learner step (vespasian/bench/speed_trial.py, tools/speed/mac-trial.sh): when it refuses, which
files it reads, what its arms change, the rules of its reading, and one small run from end to end that leaves nothing behind.
Nothing here measures speed.
"""
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import time
from multiprocessing import resource_tracker  # noqa: F401 (started before the shared memory is listed)
from pathlib import Path

import pytest

from vespasian.bench import speed_trial as S

SCRIPT = S.ROOT / "tools" / "speed" / "mac-trial.sh"


@pytest.fixture
def alone(monkeypatch):
    monkeypatch.setattr(S, "live_runs", lambda folders=(), processes=None: [])


@pytest.fixture
def out(tmp_path, monkeypatch):
    monkeypatch.setattr(S, "OUT", tmp_path / "trial")
    return tmp_path / "trial"


# ------------------------------------------------------------------------------------------------ refusals
def test_what_counts_as_running(tmp_path, monkeypatch):
    monkeypatch.setattr(S, "ROOT", tmp_path)
    me = os.getpid()
    run = [(10, 1, "/x/.venv/bin/python -P -m vespasian.ops.run runs/md-v2")]
    worker = [(11, 1, "node /x/engine/src/worker.js {}")]
    bot = [(20, 1, "/x/.venv/bin/python showdown-live start"), (21, 20, "node /x/showdown-live/src/main.js"),
           (22, 20, "/x/.venv/bin/python -m vespasian.bridge.server"), (23, 22, "node /x/engine/src/worker.js {}")]
    mine = [(me, 1, "python -m pytest"), (30, me, "python -m vespasian.bench.speed_trial --job x"), (31, 30, "node engine/src/worker.js")]
    other = [(40, 1, "vim vespasian/ops/run.py"), (41, 1, "node server.js")]
    assert len(S.live_runs(processes=[*run, *worker, *bot, *mine, *other])) == 2
    assert S.live_runs(processes=[*bot, *mine, *other]) == []
    d = tmp_path / "runs" / "md-v2"
    d.mkdir(parents=True)
    (d / "heartbeat.json").write_text(json.dumps({"pid": 50, "phase": "train"}))
    assert S.live_runs(processes=[(50, 1, "/x/Python run")]) and not S.live_runs(processes=[(50, 1, "vim")])


def test_it_refuses_beside_a_run_and_starts_nothing(out, monkeypatch, capsys):
    monkeypatch.setattr(S, "live_runs", lambda folders=(), processes=None: ["process 12: python -m vespasian.ops.run x"])
    monkeypatch.setattr(S.Trial, "one", lambda *a, **k: pytest.fail("started"))
    assert S.main(["--smoke"]) == S.EXIT_REFUSED == 2
    assert "process 12" in capsys.readouterr().err and not out.exists()
    assert S.main(["--smoke", "--dry-run"]) == 0                     # the plan can be read at any time
    assert "would not start now" in capsys.readouterr().out and not out.exists()


def test_it_stops_when_a_run_starts_meanwhile(out, monkeypatch, capsys):
    seen = []
    monkeypatch.setattr(S, "live_runs", lambda folders=(), processes=None: ["process 9: x"] if seen else [])
    monkeypatch.setattr(S.Trial, "one", lambda self, *a, **k: seen.append(1) or S._live(()))
    assert S.main(["--smoke"]) == 2
    assert "stopped early" in capsys.readouterr().out
    assert [p.name for d in out.iterdir() for p in sorted(d.iterdir())] == ["summary.json", "table.txt"]


@pytest.mark.parametrize("args, match", [
    (["--parts", "4"], "--parts"), (["--arms", "AX"], "--arms"), (["--arms", ""], "--arms"), (["--minutes", "0"], "--minutes"),
    (["--parts", "3"], "--split"), (["--parts", "3", "--split", "split50-4", "--run", "nowhere"], "no saved iteration")])
def test_wrong_options_are_refused(out, alone, capsys, args, match):
    assert S.main([*args, "--dry-run"]) == 2
    assert match in capsys.readouterr().err and not out.exists()


def test_a_machine_without_the_gpu_is_refused(out, alone, monkeypatch, capsys):
    from vespasian.league import model_api

    monkeypatch.setattr(model_api, "play_device", lambda: "cpu")
    monkeypatch.setattr(S, "RUN", out / "no-run")
    assert S.main([]) == 2 and "no Mac GPU" in capsys.readouterr().err and not out.exists()


# ------------------------------------------------------------------------------------------------ what it runs
def test_it_takes_the_newest_iterations_by_number(tmp_path, monkeypatch):
    from vespasian.league import model_api, versions

    d = tmp_path / "md-v2" / "iterations"
    d.mkdir(parents=True)
    m = model_api.build(model_api.tiny_config(), seed=1)
    for v in (0, 2, 9, 10, 11, 12):
        versions.save_version(d / f"I{v}.pt", m, version=v, training_step=0)
    before = {p: (p.stat().st_mtime_ns, p.stat().st_size) for p in d.iterdir()}
    assert [f.name for f in S.files_of(str(d.parent), False)] == ["I12.pt", "I11.pt", "I10.pt", "I9.pt", "I2.pt"]
    monkeypatch.setattr(S, "RUN", d.parent)
    assert S.files_of(None, False)[0].name == "I12.pt" and S.files_of(None, True) == []
    monkeypatch.setattr(S, "RUN", tmp_path / "none")
    assert S.files_of(None, False) == []
    assert before == {p: (p.stat().st_mtime_ns, p.stat().st_size) for p in d.iterdir()}


def test_the_whole_system_arms_are_v2s_settings_and_one_change():
    from vespasian import models
    from vespasian.train.split import check_split

    o, s = S.trial_options(False), models.load(S.MODEL)
    assert (o["device"], o["actor_device"], o["learner_options"]) == ("mps", s["speed"]["actor_device"], s["speed"]["learner"])
    assert o["sheets"]["closed_share"] == s["sheets"]["closed_share"] and o["profile"] == models.profile(s)
    assert o["pool"]["source"] == models.team_source(s) and o["ppo"].batch_size == s["ppo"]["batch_size"] and o["max_in_flight"] == 256
    for k in S.SPLITS:
        check_split(S.LEARNERS[k][1]["split"])
    t = [{"arm": "gpu", "update_s": 24.0}, {"arm": "cpu2", "update_s": 40.0}, {"arm": "cpu4", "error": "x"},
         {"arm": "split50-2", "update_s": 16.0}, {"arm": "split50-4", "update_s": 15.0}, {"arm": "gpu", "update_s": 25.0}]
    assert S.system_change("A", t, None)[1] == S.system_change("P", t, None)[1] == {}
    assert S.system_change("S", t, None) == ("split50-4", {"learner_split": {"device": "cpu", "share": 0.5, "threads": 4}})
    assert S.system_change("S", t, "split67-4")[0] == "split67-4"
    assert S.system_change("C", t, None)[1] is None                                      # slower than the GPU: left out
    t[1]["update_s"] = 20.0
    assert S.system_change("C", t, None) == ("cpu2", {"device": "cpu", "learner_threads": 2})
    assert S.system_change("C", [], None)[1] is None and S.system_change("S", [], None)[1] is None


# ------------------------------------------------------------------------------------------------ the reading
def _arm(arm, rate, busy=0.97, **kw):
    return {"arm": arm, "what": kw.pop("what", arm), "decisions_per_s": rate, "s_per_update": 8192 / rate, "learner_busy": busy,
            "chooser_waited": 0.4, "memory_gb": 5.0, "heat": ["nominal", "fair"], "skipped": 0, "discarded": 0, **kw}


@pytest.mark.parametrize("a1, a2, s, wins", [
    (330, 332, 345, True), (330, 332, 340, False),                    # more than 3% over the better A
    (330, 363, 390, False), (330, 363, 402, True)])                   # the two A runs differ by 10%
def test_an_arm_wins_only_by_the_rule(a1, a2, s, wins):
    text = "\n".join(S.verdict([_arm("A", a1), _arm("S", s), _arm("P", 900, None), _arm("A", a2)]))
    assert ("S (S) WINS" in text) is wins and ("S (S) does not win" in text) is not wins
    assert "Next limit for " + ("S" if wins else "A") + ": still the learner" in text


def test_the_reading_names_the_next_limit():
    def limit(s, busy):
        return S.verdict([_arm("A", 330), _arm("S", s, busy), _arm("P", 600, None), _arm("A", 331)])[-1]

    assert "the games and the move chooser" in limit(570, 0.7) and "share the machine" in limit(450, 0.7)
    assert "still the learner" in limit(450, 0.95)
    assert "No arm can win" in S.verdict([_arm("A", 330), _arm("S", 700)])[0]
    assert S.verdict([{"arm": "A", "what": "x", "error": "e"}]) == ["No arm can win: that needs two good runs of A, before and after the others."]


def test_the_table_shows_failed_arms_and_fits_a_window():
    learner = [{"arm": k, "update_s": 24.0, "decisions_per_s": 341.0, "memory_gb": 2.0, "heat": ["nominal", "nominal"]} for k in S.ORDER]
    learner[2] = {"arm": "cpu4", "error": "RuntimeError: out of memory"}
    s = {"started": "x", "smoke": False, "weights": "I5.pt", "notes": ["C is left out: x"], "learner": learner,
         "engines": {"gflops": {"GPU": [1300.0] * 4}, "blas": "BLAS_INFO=accelerate", "torch": "2"},
         "system": [_arm("A", 330), {"arm": "S", "what": "split50-4", "error": "boom"}, _arm("A", 331, skipped=2)]}
    text = S.report(s)
    assert "! cpu4 failed: RuntimeError: out of memory" in text and "! S failed: boom" in text and "! C is left out" in text
    assert "! A: 2 updates skipped" in text and "BLAS_INFO=accelerate" in text and "The two gpu runs differ by 0.0%" in text
    assert max(map(len, text.splitlines())) <= 130


def test_nothing_in_it_is_about_power():
    """A standing wish of the owner: no trial looks at, or speaks of, the Mac's power supply or its lid."""
    words = re.compile(r"batter|charg|plug|pmset|\blid\b|sleep|low.power|caffein|snapshot\(", re.I)
    for f in (SCRIPT, S.ROOT / "vespasian/bench/speed_trial.py", S.ROOT / "docs/speed-trial.md"):
        assert not [x for x in f.read_text().splitlines() if words.search(x) and "time.sleep(" not in x], f.name


# ------------------------------------------------------------------------------------------------ for real, small
def _shared() -> set:
    return set(os.listdir("/dev/shm")) if os.path.isdir("/dev/shm") else set()


def _jobs() -> list:
    return [c for _, _, c in S._processes() if "speed_trial --job" in c]


def _kept(out: Path) -> Path:
    (d,) = out.iterdir()
    assert sorted(p.name for p in d.iterdir()) == ["summary.json", "table.txt"]
    return d


def test_the_smoke_run_from_end_to_end(out, alone, capsys, monkeypatch):
    """With fewer arms than `--smoke` by itself has: each takes some seconds to start."""
    monkeypatch.setattr(S, "ORDER", ["gpu", "cpu2", "split50-2", "gpu"])
    shared = _shared()
    assert S.main(["--smoke"]) == 0, capsys.readouterr().out
    d = _kept(out)
    text, s = (d / "table.txt").read_text(), json.loads((d / "summary.json").read_text())
    assert text.strip() in capsys.readouterr().out and "it measures nothing" in text
    assert set(s["engines"]["gflops"]) == {"processor, 1 thread", "processor, 2 threads", "processor, 4 threads"}
    assert [r["arm"] for r in s["learner"]] == S.ORDER and all(r["update_s"] > 0 and not r["skipped"] for r in s["learner"])
    assert [r["split"] for r in s["learner"]] == [S.LEARNERS[k][1].get("split") for k in S.ORDER]     # what the learner says it ran
    arms = {r["arm"]: r for r in s["system"]}
    assert [r["arm"] for r in s["system"] if r["arm"] != "C"] == ["A", "S", "P", "A"]
    assert all(r["updates"] >= 1 and r["decisions_per_s"] > 0 and not r["skipped"] for r in s["system"])
    assert arms["S"]["split"] in [S.LEARNERS[k][1]["split"] for k in S.SPLITS] and arms["A"]["split"] is None
    assert arms["P"]["learner_busy"] is None and 0 < arms["A"]["learner_busy"] <= 1
    assert _shared() <= shared and not _jobs()


@pytest.mark.parametrize("sig", [signal.SIGINT, signal.SIGKILL])
def test_stopped_in_the_middle_it_leaves_nothing_running(tmp_path, sig):
    """Ctrl-C also cleans the folder; after a kill nobody can, but the arm ends by itself."""
    shared = _shared()
    code = ("from pathlib import Path; from vespasian.bench import speed_trial as S; S.live_runs = lambda *a, **k: []; "
            f"S.OUT = Path({str(tmp_path / 'trial')!r}); raise SystemExit(S.main(['--smoke', '--parts', '3', '--arms', 'A', "
            "'--split', 'split50-2', '--minutes', '30']))")
    p = subprocess.Popen([sys.executable, "-c", code], cwd=S.ROOT, stdout=subprocess.PIPE, text=True, start_new_session=True)
    rings, until = lambda: list((tmp_path / "trial").rglob("metrics.jsonl")), time.monotonic() + 120       # noqa: E731
    while not (rings() and rings()[0].stat().st_size) and time.monotonic() < until:
        time.sleep(0.1)
    assert rings() and _jobs()
    p.send_signal(sig)
    text, _ = p.communicate(timeout=120)
    if sig == signal.SIGINT:
        assert p.returncode == 1 and "stopped early, by hand" in text
        _kept(tmp_path / "trial")
    while (_jobs() or not _shared() <= shared) and time.monotonic() < until + 60:
        time.sleep(0.2)
    assert not _jobs() and _shared() <= shared


def test_the_script_says_its_plan(tmp_path):
    p = subprocess.run([str(SCRIPT), "--smoke", "--dry-run"], capture_output=True, text=True, timeout=120,
                       env={**os.environ, "SPEED_TRIAL_PYTHON": sys.executable})
    assert p.returncode == 0 and "part 3, the whole system" in p.stdout, p.stderr
    p = subprocess.run([str(SCRIPT)], capture_output=True, text=True, timeout=120, env={**os.environ, "SPEED_TRIAL_PYTHON": "/no/python"})
    assert p.returncode == 2 and "refused" in p.stderr
