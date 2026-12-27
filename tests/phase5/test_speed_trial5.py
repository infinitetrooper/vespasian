"""The Mac's trial of mixes of game workers (vespasian/bench/speed_trial.py, tools/speed/mac-trial.sh): when it refuses, which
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
    (["--arms", "AB"], "--arms"), (["--arms", ""], "--arms"), (["--minutes", "0"], "--minutes"),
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
    assert S.main(["--smoke", "--arms", "AUX"]) == (2 if match else 1)
    said = capsys.readouterr().err
    assert not match or (match in said and "arms U cannot start" in said and not out.exists())
    assert S.main(["--smoke", "--arms", "AUX", "--dry-run"]) == 0
    assert ("would not start now" in capsys.readouterr().out) is bool(match)
    monkeypatch.setattr(S, "OUT", out / "second")                           # (a folder is named by the second)
    assert S.main(["--smoke", "--arms", "A"]) == 1                          # an arm that needs nothing of macOS


def test_every_class_an_arm_needs_is_asked_for(tmp_path, monkeypatch):
    log = tmp_path / "asked"
    _taskpolicy(tmp_path / "bin", f'echo "$1 $2" >> {log}; [ "$2" = utility ] || exit 64; shift 2; exec "$@"', monkeypatch)
    S.check_knobs("AUVY")
    assert log.read_text() == "-c utility\n"
    with pytest.raises(S.Refused, match="arms X, Z cannot start"):
        S.check_knobs("AUVXYZA")
    assert log.read_text() == "-c utility\n-c utility\n-c background\n"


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
    assert set(S.ORDER) == set(S.ARMS) and S.ORDER == "AUVXYZA"
    a = S.settle(S.parser().parse_args(["--arms", "a, x z"]))
    assert (a.arms, a.minutes) == (["A", "X", "Z"], 5) and S.settle(S.parser().parse_args(["--quick"])).minutes == 3


MIXES = {"A": (0, None, 8), "U": (8, "utility", 0), "V": (6, "utility", 0), "X": (4, "background", 3), "Y": (4, "utility", 3),
         "Z": (4, "background", 2)}


@pytest.mark.parametrize("arm", S.ARMS)
def test_each_worker_gets_its_own_class(tmp_path, monkeypatch, arm):
    """Real processes: `node` and taskpolicy are stand-ins that write down how they were called."""
    from vespasian.bridge import server
    from vespasian.config import run_config

    clamped, cls, free = MIXES[arm]
    log, real, n = tmp_path / "log", server.BridgeServer, clamped + free
    monkeypatch.setattr(server, "BridgeServer", real)                       # (put back afterwards)
    _taskpolicy(tmp_path / "bin", 'export CLASS="$1 $2"; shift 2; exec "$@"', monkeypatch)
    fake = tmp_path / "bin" / "node"
    fake.write_text(f'#!/bin/sh\necho "$$|$CLASS|$2" >> {log}\nexec sleep 60\n')
    fake.chmod(0o755)
    class_of = S.turn(arm, tmp_path)
    assert (server.BridgeServer is real) is (arm == "A")

    class Games:
        """As the trainer's scheduler: never more than 256 at once."""

        given = 0

        def next_game(self, worker):
            self.given += self.given < 257
            return {"g": self.given, "players": {}} if self.given < 257 else None

        def on_end(self, m):
            pass

    games = Games()
    srv = server.BridgeServer(run_config(seed=1), mode="match", batch_policy=len, scheduler=games, games_per_worker=32)

    def started(count):
        until = time.monotonic() + 30
        while not (log.exists() and len(log.read_text().splitlines()) == count) and time.monotonic() < until:
            time.sleep(0.02)
        rows = [line.split("|", 2) for line in log.read_text().splitlines()]
        assert len(rows) == count
        return {int(pid): (json.loads(cfg)["worker"], how) for pid, how, cfg in rows}

    srv.start()
    try:
        got = started(n)
        want = [f"-c {cls}"] * clamped + [""] * free
        assert srv.n_workers == len(srv.slots) == n and [got[s.pid] for s in srv.slots] == list(enumerate(want))
        assert class_of == {s.pid: cls for s in srv.slots[:clamped]}
        # a replacement gets the class of the worker it replaces
        for i in (0, n - 1):
            srv.kill_worker(i)
            srv.slots[i].proc.wait()
            srv._supervise()
        got = started(n + 2)
        assert [got[s.pid] for s in srv.slots] == list(enumerate(want))
        assert {s.pid for s in srv.slots if s.pid in class_of} == {s.pid for s in srv.slots[:clamped]}
        # 256 games in all, spread evenly
        srv.started = True
        for s in srv.slots:
            s.going, s.conn = True, server._Conn(None)
        srv._schedule()
        share = [len(s.issued) for s in srv.slots]
        assert sum(share) == 256 and max(share) - min(share) <= 1
        for s in srv.slots:
            s.conn = None
    finally:
        srv.stop(0)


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
def _arm(arm, rate, own=20.0, **kw):
    mix = S.ARMS[arm]
    groups = {k: v for k, v, there in (("clamped", 50.5, any(mix)), ("free", 36.5, None in mix)) if there}
    return {"arm": arm, "mix": S.mix(arm), "applied": True, "trained_per_s": rate, "played_per_s": rate + 40, "s_per_update": 8192 / rate,
            "learner_s": own, "each": [own] * 9, "learner_busy": 0.95, "chooser_waited": 0.2,
            "cpu_s": {"learner": 14.0, "main": 19.0, "workers": sum(groups.values()), **groups},
            "priority": {"learner": 31, "workers": 31, **{k: {"clamped": 4, "free": 31}[k] for k in groups}},
            "memory_gb": 5.0, "heat": ["nominal", "fair"], "skipped": 0, "discarded": 0, **kw}


def _says(*arms, about):
    (line,) = [x for x in S.reading(list(arms)) if x.startswith(about)]
    return line


@pytest.mark.parametrize("a1, a2, x, wins", [
    (330, 332, 345, True), (330, 332, 340, False),                    # more than 3% over the better A
    (330, 363, 390, False), (330, 363, 402, True)])                   # the two A runs differ by 10%
@pytest.mark.parametrize("arm", "UVXYZ")
def test_an_arm_wins_only_by_the_rule(arm, a1, a2, x, wins):
    arms = [_arm("A", a1), _arm(arm, x), _arm("A", a2)]
    line, best = _says(*arms, about=f"{arm} ("), _says(*arms, about="Best")
    assert ("WINS" in line) is wins and ("does not win" in line) is not wins
    assert f"Best: {arm} " in best and ("today's settings stay" in best) is not wins


@pytest.mark.parametrize("u, x, says, never", [
    (389, 420, "8.0% above U.", "simpler"), (389, 395, "1.5% above U. That is less than 3%, so U is the simpler choice.", "stay"),
    (389, 380, "Best: U (8 utility), 389.0 decisions/s trained; no mix beats it.", "above"),
    (372, 376, "U is the simpler choice, but U does not win by itself.", "stay"),
    (365, 368, "0.8% above U. It does not win, so today's settings stay.", "simpler"),
    (365, 360, "no mix beats it. It does not win, so today's settings stay.", "simpler"),
    (None, 400, "U was not measured.", "above")])
def test_the_best_arm_is_named_beside_u(u, x, says, never):
    A = _arm("A", 362)
    line = _says(A, *([_arm("U", u)] if u else []), _arm("X", x), _arm("Z", 300), A, about="Best")
    assert says in line and never not in line


def test_no_arm_wins_without_two_runs_of_a_or_without_its_change():
    text = "\n".join(S.reading([_arm("A", 330), _arm("V", 700)]))
    assert "No arm can win" in text and "WINS" not in text and "Best: V" in text and "stay" not in text
    lines = S.reading([_arm("A", 330), _arm("X", 700, applied=False), _arm("A", 330)])
    assert "says nothing" in lines[1] and len(lines) == 2                  # and it is not the best one either
    assert S.reading([{"arm": "A", "mix": "x", "error": "e"}]) == ["No arm can win: that needs two good runs of A, before and after the others."]


def test_learner_and_games_are_told_apart():
    A = _arm("A", 340, 25)
    line = _says(A, _arm("X", 200, 16, played_per_s=205, chooser_waited=0.0, learner_busy=0.4), A, about="X")
    assert "16.0 s per update against 25.0 s in A" in line and "busy only 40%" in line and "205 decisions/s played against 380; this is all" in line
    assert "held them back" in _says(A, _arm("X", 330, 22), A, about="X")


def test_the_table_shows_the_mix_the_groups_and_failed_arms_and_fits_a_window():
    s = {"started": "x", "smoke": False, "minutes": 5.0, "weights": "I5.pt", "notes": ["stopped early, by hand"],
         "arms": [_arm("A", 330), _arm("U", 340), {"arm": "V", "mix": S.mix("V"), "error": "boom"}, _arm("X", 350),
                  _arm("A", 331, skipped=2, discarded=1)]}
    text = S.report(s)
    speed, used = (part.splitlines() for part in text.split("2. Processor seconds"))
    row = lambda lines, arm: next(x for x in lines if x.startswith(f"{arm} ")).split("  ")                    # noqa: E731
    cells = lambda lines, arm: [x.strip() for x in row(lines, arm) if x.strip()]                              # noqa: E731
    assert cells(speed, "X")[1:5] == ["4 background + 3 free", "350.0", "+6.1%", "390.0"]
    assert cells(used, "X") == ["X", "4 background + 3 free", "14.0", "19.0", "50.5", "36.5", "31", "4 / 31", "5.0", "nominal-fair"]
    assert cells(used, "U")[4:8] == ["50.5", "-", "31", "4 / -"] and cells(used, "A")[4:8] == ["-", "36.5", "31", "- / 31"]
    assert "! V failed: boom" in text and "! stopped early, by hand" in text and "V (" not in text.split("3. What it says")[1]
    assert "! A: 2 updates skipped" in text and "! A: 1 games discarded" in text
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
    assert S.main(["--smoke", "--arms", "AXV"]) == 0, capsys.readouterr().out
    d = _kept(out)
    text, s = (d / "table.txt").read_text(), json.loads((d / "summary.json").read_text())
    assert text.strip() in capsys.readouterr().out and "it measures nothing" in text
    A, X, V = s["arms"]
    assert [(r["arm"], r["workers"], r["mix"]) for r in s["arms"]] == [("A", 8, "8 free"), ("X", 7, "4 background + 3 free"), ("V", 6, "6 utility")]
    assert all(r["updates"] == len(r["each"]) >= 1 and r["trained_per_s"] > 0 and not r["skipped"] for r in s["arms"])
    assert all(0 < r["learner_busy"] <= 1.05 and r["memory_gb"] > 0 and len(r["heat"]) == 2 for r in s["arms"])
    assert [set(r["cpu_s"]) - {"learner", "main", "workers"} for r in s["arms"]] == [{"free"}, {"clamped", "free"}, {"clamped"}]
    assert abs(X["cpu_s"]["clamped"] + X["cpu_s"]["free"] - X["cpu_s"]["workers"]) < 1e-6 and min(X["cpu_s"].values()) > 0
    assert all(r["played_per_s"] > 0 for r in s["arms"]) and A["applied"] and X["applied"] is V["applied"] is S.MAC
    assert S.MAC or ("not applied: not macOS" in text and "X (4 background + 3 free) says nothing" in text)
    assert _shared() <= shared and not _jobs()


def test_an_arm_that_fails_leaves_nothing_and_the_next_one_runs(out, alone, monkeypatch, capsys, tmp_path):
    shared = _shared()
    monkeypatch.setattr(S, "files_of", lambda run, smoke: [tmp_path / "run" / "iterations" / "I1.pt"])     # (it is not there)
    assert S.main(["--smoke", "--arms", "UA"]) == 1
    text = (_kept(out) / "table.txt").read_text()
    assert "! U failed" in text and "! A failed" in text and "I1.pt" in text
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
