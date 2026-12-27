"""The Mac's trial of what slows the learner (vespasian/bench/speed_trial.py, tools/speed/mac-trial.sh): when it refuses, which
files it reads, what its arms change, the rules of its reading, and one small run from end to end that leaves nothing behind.
Nothing here measures speed.
"""
from __future__ import annotations

import argparse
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
    (["--arms", "AX"], "--arms"), (["--arms", ""], "--arms"), (["--minutes", "0"], "--minutes"),
    (["--run", "nowhere"], "no saved iteration")])
def test_wrong_options_are_refused(out, alone, capsys, args, match):
    assert S.main([*args, "--dry-run"]) == 2
    assert match in capsys.readouterr().err and not out.exists()


def test_a_machine_without_the_gpu_is_refused(out, alone, monkeypatch, capsys):
    from vespasian.league import model_api

    monkeypatch.setattr(model_api, "play_device", lambda: "cpu")
    monkeypatch.setattr(S, "RUN", out / "no-run")
    assert S.main([]) == 2 and "no Mac GPU" in capsys.readouterr().err and not out.exists()


def _taskpolicy(folder, body, monkeypatch):
    folder.mkdir()
    f = folder / "taskpolicy"
    f.write_text("#!/bin/sh\n" + body)
    f.chmod(0o755)
    monkeypatch.setattr(S, "MAC", True)
    monkeypatch.setenv("PATH", f"{folder}:{os.environ['PATH']}")


@pytest.mark.parametrize("body, match", [
    ('shift 2; exec "$@"', None),
    ("echo 'usage: taskpolicy' >&2; exit 64", "usage: taskpolicy"),          # macOS does not know the option
    ('shift 2; "$@"; exit 0', "process")])                                  # the workers would have another process number
def test_it_asks_macos_before_the_first_arm(out, alone, tmp_path, monkeypatch, capsys, body, match):
    _taskpolicy(tmp_path / "bin", body, monkeypatch)
    monkeypatch.setattr(S.Trial, "one", lambda *a, **k: {"error": "x"})
    assert S.main(["--smoke", "--arms", "AUB"]) == (2 if match else 1)
    assert not match or (match in capsys.readouterr().err and not out.exists())
    assert S.main(["--smoke", "--arms", "AUB", "--dry-run"]) == 0
    assert ("would not start now" in capsys.readouterr().out) is bool(match)
    monkeypatch.setattr(S, "OUT", out / "second")                           # (a folder is named by the second)
    assert S.main(["--smoke", "--arms", "A"]) == 1                          # an arm that needs nothing of macOS


@pytest.mark.parametrize("code, now, fine", [(0, S.USER_INTERACTIVE, True), (1, 0x15, False), (0, 0x15, False)])
def test_the_highest_class_is_asked_for_and_read_back(monkeypatch, code, now, fine):
    asked = []

    class Call:
        def __init__(self, answer):
            self.answer = answer

        def __call__(self, *a):
            asked.append(a)
            return self.answer

    lib = type("Lib", (), {"pthread_set_qos_class_self_np": Call(code), "qos_class_self": Call(now)})
    assert S.first_in_line() is False or S.sys.platform == "darwin"
    monkeypatch.setattr(S, "MAC", True)
    monkeypatch.setattr(S.ctypes, "CDLL", lambda name: lib)
    if fine:
        assert S.first_in_line() is True and asked == [(0x21, 0), ()]
        S.check_knobs("Q")
    else:
        with pytest.raises(S.Refused, match="arm Q does not work here"):
            S.check_knobs("LAQ")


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


def test_the_arms_run_v2s_settings():
    from vespasian import models

    o, s = S.trial_options(False), models.load(S.MODEL)
    assert (o["device"], o["actor_device"], o["learner_options"]) == ("mps", s["speed"]["actor_device"], s["speed"]["learner"])
    assert o["sheets"]["closed_share"] == s["sheets"]["closed_share"] and o["profile"] == models.profile(s)
    assert o["pool"]["source"] == models.team_source(s) and o["ppo"].batch_size == s["ppo"]["batch_size"] and o["max_in_flight"] == 256
    assert set(S.ORDER) == set(S.ARMS) and S.ORDER == "LAQUBWA"


@pytest.mark.parametrize("arm", "AQUBW")
def test_an_arm_changes_one_thing(tmp_path, monkeypatch, arm):
    from vespasian.bridge import server
    from vespasian.config import run_config
    from vespasian.selfplay import learner

    real, main = server.BridgeServer, learner.learner_main
    monkeypatch.setattr(server, "BridgeServer", real)                       # (put back afterwards)
    monkeypatch.setattr(learner, "learner_main", main)
    if arm in S.CLAMP:
        _taskpolicy(tmp_path / "bin", "", monkeypatch)
    S.turn(arm, tmp_path)
    assert (learner.learner_main is main) is (arm != "Q")
    assert (server.BridgeServer is real) is (arm in "AQ")
    srv = server.BridgeServer(run_config(seed=1), mode="match", batch_policy=len, scheduler=len, games_per_worker=32)
    n = 4 if arm == "W" else 8
    assert srv.n_workers == len(srv.slots) == n and srv.games_per_worker * n == 256
    if arm in S.CLAMP:
        assert srv.node == str(tmp_path / "node") and os.access(srv.node, os.X_OK)
        assert (tmp_path / "node").read_text().splitlines()[1] == \
            f'exec {tmp_path / "bin" / "taskpolicy"} -c {dict(U="utility", B="background")[arm]} node "$@"'
    else:
        assert srv.node == "node"


def test_processor_seconds_and_a_worker_that_died(monkeypatch):
    assert [S.cpu_seconds(x) for x in ("0:01.50", "125:10.25", "01:02:03", "2-00:00:01")] == [1.5, 7510.25, 3723, 172801]
    says = iter(["1 1024 0:10.00 31T\n2 1024 0:05.00 4\n3 2048 0:07.00 6\n", "1 1024 0:12.00 31\n3 1024 0:08.00 4\n"])
    monkeypatch.setattr(S.subprocess, "run", lambda *a, **k: argparse.Namespace(stdout=next(says)))
    m = S.Meter()
    assert m.look({"learner": [1], "workers": [2, 3]}) == {"learner": 10.0, "workers": 12.0}
    assert m.look({"learner": [1], "workers": [3]}) == {"learner": 12.0, "workers": 13.0}
    assert m.most == 4 * 2 ** 20 and m.priority == {"learner": 31, "workers": 4}
    monkeypatch.setattr(S.subprocess, "run", lambda *a, **k: argparse.Namespace(stdout="1 1024 0:12.00\n"))        # no priority: a "-"
    assert m.look({"learner": [1]}) == {"learner": 12.0} and m.priority["learner"] is None
    monkeypatch.setattr(S.subprocess, "run", lambda *a, **k: argparse.Namespace(stdout=""))
    with pytest.raises(S.Refused, match="ps does not say"):
        S.check_knobs("A")


# ------------------------------------------------------------------------------------------------ the reading
def _arm(arm, rate, own=24.0, cpu=10.0, **kw):
    base = {"arm": arm, "what": S.ARMS[arm], "knob": "-", "trained_per_s": rate, "played_per_s": rate + 40, "s_per_update": 8192 / rate,
            "learner_s": own, "each": [own] * 9, "learner_busy": 0.95, "chooser_waited": 0.2,
            "cpu_s": {"learner": cpu, "main": 20.0, "workers": 90.0}, "priority": {"learner": 31, "workers": 31}, "memory_gb": 5.0,
            "heat": ["nominal", "fair"], "skipped": 0, "discarded": 0}
    if arm == "L":
        base.update(played_per_s=None, chooser_waited=None, cpu_s={"learner": cpu}, priority={"learner": 31})
    return {**base, **kw}


def _says(*arms, about):
    (line,) = [x for x in S.reading(list(arms)) if x.startswith(about)]
    return line


@pytest.mark.parametrize("last, slows", [(17.5, True), (17.0, False)])
def test_heat_alone(last, slows):
    each = [15.0, 15.0, 99.0, 16.0, 16.0, last, last, last]
    assert ("SLOWS the learner" in _says(_arm("L", 550, 15, each=each), about="Heat alone")) is slows
    assert "that needs 6" in _says(_arm("L", 550, 15, each=[15.0] * 5), about="Heat alone")


@pytest.mark.parametrize("own, cpu, says", [
    (24, 10.9, "the GPU answered later"), (24, 9.1, "the GPU answered later"), (24, 12.6, "slower or slowed cores"),
    (18, 12.6, "slower or slowed cores"), (18, 10, "no gap to explain"), (24, 12, "do not settle"), (24, 8, "do not settle")])
def test_what_the_games_take(own, cpu, says):
    line = _says(_arm("L", 550, 15, 10), _arm("A", 340, own - 1, cpu), _arm("A", 340, own + 1, cpu), about="With the games")
    assert says in line
    assert sum(x in line for x in ("the GPU answered later", "slower or slowed cores", "no gap to explain", "do not settle")) == 1


@pytest.mark.parametrize("a1, a2, x, wins", [
    (330, 332, 345, True), (330, 332, 340, False),                    # more than 3% over the better A
    (330, 363, 390, False), (330, 363, 402, True)])                   # the two A runs differ by 10%
@pytest.mark.parametrize("arm", "QUBW")
def test_an_arm_wins_only_by_the_rule(arm, a1, a2, x, wins):
    line = _says(_arm("A", a1), _arm(arm, x), _arm("A", a2), about=arm)
    assert ("WINS" in line) is wins and ("does not win" in line) is not wins


def test_no_arm_wins_without_two_runs_of_a_or_without_its_change():
    text = "\n".join(S.reading([_arm("A", 330), _arm("W", 700)]))
    assert "No arm can win" in text and "WINS" not in text
    assert "says nothing" in _says(_arm("A", 330), _arm("Q", 700, knob="not applied: this is not macOS"), _arm("A", 330), about="Q")
    assert S.reading([{"arm": "A", "what": "x", "error": "e"}]) == ["No arm can win: that needs two good runs of A, before and after the others."]


def test_learner_and_games_are_judged_apart():
    L, A = _arm("L", 550, 15), _arm("A", 340, 25)
    line = _says(L, A, _arm("B", 200, 16, played_per_s=205, chooser_waited=0.0, learner_busy=0.4), A, about="B")
    assert "90% of what the games take is given back" in line and "busy only 40%" in line and "all they can play" in line
    assert "frees the learner but starves the games" in line and "back near its time alone, so what the two share" in line
    line = _says(L, A, _arm("B", 330, 22), A, about="B")
    assert "30% of what" in line and "held them back" in line and "starves" not in line and "not back near" in line
    line = _says(L, A, _arm("U", 420, 18), A, about="U")
    assert "70% of what" in line and "WINS" in line and "starves" not in line and "near its time alone" not in line
    assert "given back" not in _says(_arm("L", 550, 24), A, _arm("B", 330, 24), A, about="B")              # no gap, nothing to give


def test_the_table_shows_failed_arms_and_fits_a_window():
    s = {"started": "x", "smoke": False, "minutes": 6.0, "weights": "I5.pt", "notes": ["stopped early, by hand"],
         "arms": [_arm("L", 550, 15, each=[15.0] * 30), _arm("A", 330), {"arm": "Q", "what": S.ARMS["Q"], "error": "boom"},
                  _arm("U", 340, knob="taskpolicy -c utility"), _arm("A", 331, skipped=2, discarded=1)]}
    text = S.report(s)
    assert "! Q failed: boom" in text and "! stopped early, by hand" in text and "Q (" not in text.split("3. What it says")[1]
    assert "! A: 2 updates skipped" in text and "! A: 1 games discarded" in text and "taskpolicy -c utility" in text
    assert max(map(len, text.splitlines())) <= 130
    assert "3. What it says" not in S.report({**s, "arms": []})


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


def test_the_smoke_run_from_end_to_end(out, alone, capsys):
    """With fewer arms than `--smoke` by itself has: each takes some seconds to start."""
    shared = _shared()
    assert S.main(["--smoke", "--arms", "LQBW"]) == 0, capsys.readouterr().out
    d = _kept(out)
    text, s = (d / "table.txt").read_text(), json.loads((d / "summary.json").read_text())
    assert text.strip() in capsys.readouterr().out and "it measures nothing" in text
    L, Q, B, W = s["arms"]
    assert [r["arm"] for r in s["arms"]] == list("LQBW") and [r.get("workers") for r in s["arms"]] == [None, 8, 8, 4]
    assert all(r["updates"] == len(r["each"]) >= 1 and r["trained_per_s"] > 0 and not r["skipped"] for r in s["arms"])
    assert all(0 < r["learner_busy"] <= 1.05 and r["memory_gb"] > 0 and len(r["heat"]) == 2 for r in s["arms"])
    assert set(L["cpu_s"]) == {"learner"} and set(W["cpu_s"]) == {"learner", "main", "workers"} and L["played_per_s"] is None
    assert Q["played_per_s"] > 0 and (S.MAC or Q["knob"] == B["knob"] == "not applied: this is not macOS")
    assert _shared() <= shared and not _jobs()


def test_an_arm_that_fails_leaves_nothing_and_the_next_one_runs(out, alone, monkeypatch, capsys, tmp_path):
    shared = _shared()
    monkeypatch.setattr(S, "files_of", lambda run, smoke: [tmp_path / "run" / "iterations" / "I1.pt"])     # (it is not there)
    assert S.main(["--smoke", "--arms", "LA"]) == 1
    text = (_kept(out) / "table.txt").read_text()
    assert "! L failed" in text and "! A failed" in text and "I1.pt" in text
    assert _shared() <= shared and not _jobs()


@pytest.mark.parametrize("sig", [signal.SIGINT, signal.SIGKILL])
def test_stopped_in_the_middle_it_leaves_nothing_running(tmp_path, sig):
    """Ctrl-C also cleans the folder; after a kill nobody can, but the arm ends by itself."""
    shared = _shared()
    code = ("from pathlib import Path; from vespasian.bench import speed_trial as S; S.live_runs = lambda *a, **k: []; "
            f"S.OUT = Path({str(tmp_path / 'trial')!r}); raise SystemExit(S.main(['--smoke', '--arms', 'A', '--minutes', '30']))")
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
    assert p.returncode == 0 and "7 arms, one after the other" in p.stdout, p.stderr
    p = subprocess.run([str(SCRIPT)], capture_output=True, text=True, timeout=120, env={**os.environ, "SPEED_TRIAL_PYTHON": "/no/python"})
    assert p.returncode == 2 and "refused" in p.stderr
