"""The trial of the speed switches (vespasian/bench/speed_trial.py, tools/speed/mac-trial.sh): which arms run with what, which
files it reads, when it refuses, what the table says, and one small end-to-end run. Nothing here measures speed.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys

import pytest

from vespasian.bench import chooser_trial as T
from vespasian.bench import speed_trial as S

SCRIPT = S.ROOT / "tools" / "speed" / "mac-trial.sh"


@pytest.fixture
def alone(monkeypatch):
    monkeypatch.setattr(T, "live_runs", lambda folders=(), processes=None: [])


@pytest.fixture
def a_run(tmp_path):
    """A run folder with versions 0-11, newest V11, one with its optimiser's state."""
    d = tmp_path / "final"
    (d / "versions").mkdir(parents=True)
    (d / "league.json").write_text("{}")
    for v in range(12):
        (d / "versions" / f"V{v}.pt").write_text("x")
    for name in ("V11.pt.optim.pt", "V99.pt.tmp5", "Vx.pt"):
        (d / "versions" / name).write_text("x")
    return d


def _settings(letter, *extra):
    from vespasian.selfplay.learner import learner_options

    a = T.parser().parse_args(["run", "--out", "x", "--smoke", *S.ARMS[letter][1], *extra])
    o = T.trainer_settings(a)
    return a, {**learner_options(), **o.get("learner_options", {})}, o


def test_the_arms_set_what_they_say():
    a, learner, o = _settings("A")
    off = [k for k in vars(a) if k.startswith("no_") and getattr(a, k)]
    assert set(off) == {"no_from_blocks", "no_fast_end", "no_merge_inputs", "no_lean_play", "no_cpu_inputs", "no_one_copy",
                        "no_one_read"} and a.event_shortcut == "off"
    assert not any(learner[k] for k in ("merge_inputs", "inputs_once", "lean_loss", "flat_adam"))
    a, learner, o = _settings("B")
    assert o["actor_options"] == {} and a.event_shortcut == "on" and "learner_options" not in o
    want = {"C": ({}, None, False), "D": ({"past_device": "cpu"}, None, False), "E": ({}, "cpu", False), "F": ({}, None, True),
            "G": ({"hold_rows": 16, "hold_ms": 30.0}, None, False)}
    for x, (options, device, pack) in want.items():
        a, learner, o = _settings(x)
        assert (o["actor_options"], o["actor_device"], a.pack_small) == (options, device, pack), x
        assert learner["flat_adam"] and learner["merge_inputs"] and a.event_shortcut == "on", x


def test_arms_are_named_and_may_come_twice():
    assert S.arms_of("abca") == [("A", "A"), ("B", "B"), ("C", "C"), ("A2", "A")] == S.arms_of("A, B,C,A")
    for bad in ("", "AX"):
        with pytest.raises(S.Refused):
            S.arms_of(bad)


def test_it_finds_the_newest_versions_by_number(a_run, alone, tmp_path, capsys):
    assert [f.name for f in S.version_files(a_run)] == ["V11.pt", "V10.pt", "V9.pt", "V8.pt", "V7.pt"]
    out = tmp_path / "out"
    assert S.main(["--run", str(a_run), "--out", str(out), "--dry-run"]) == 0
    text = capsys.readouterr().out
    assert "about 66 minutes" in text and text.count(" --weights ") == 7 and "V11.pt --past" in text and not out.exists()
    assert S.main(["--run", str(a_run), "--out", str(out), "--dry-run", "--quick", "--arms", "BC"]) == 0
    assert "about 8 minutes" in capsys.readouterr().out
    (tmp_path / "empty").mkdir()
    assert S.main(["--run", str(tmp_path / "empty"), "--dry-run"]) == S.EXIT_REFUSED
    assert "no version file" in capsys.readouterr().err


def test_every_mode_stays_within_its_time():
    for d, most in ((S.FULL, 75), (S.QUICK, 33)):
        assert 7 * (60 * d["minutes"] + d["warmup_s"] + 2 * d["wait_cool"] + S.START_S) / 60 < most


def test_it_refuses_beside_a_run_and_near_one(a_run, tmp_path, capsys, monkeypatch):
    started = []
    monkeypatch.setattr(S, "_one", lambda cmd: started.append(cmd))
    monkeypatch.setattr(T, "live_runs", lambda folders=(), processes=None: ["process 12: python -m vespasian.ops.run x"])
    assert S.main(["--run", str(a_run), "--out", str(tmp_path / "o")]) == S.EXIT_REFUSED
    assert "process 12" in capsys.readouterr().err
    monkeypatch.setattr(T, "live_runs", lambda folders=(), processes=None: [])
    assert S.main(["--run", str(a_run), "--out", str(a_run / "o")]) == S.EXIT_REFUSED
    assert "run's folder" in capsys.readouterr().err
    assert not started and not (tmp_path / "o").exists() and not (a_run / "o").exists()


def _summary(out, name, rate=None, **kw):
    (out / name).mkdir(parents=True)
    s = {"arm": name, "complete": True, "error": None, "rows": 1, "settings": {"smoke": False}, "bad": {}, **kw}
    if rate:
        s.update(decisions_per_s=rate, wall_s_per_update=8192 / rate, update_s=20.0,
                 passes={"learner": {"rows_per_forward": 99.0}, "past": {"rows_per_forward": 3.0}})
    (out / name / "summary.json").write_text(json.dumps(s))


def test_the_table_and_an_arm_that_failed(a_run, alone, tmp_path, capsys, monkeypatch):
    out = tmp_path / "o"
    rates = {"A": 300.0, "B": 390.0, "A2": 306.0}

    def one(cmd):
        name = cmd[cmd.index("--name") + 1]
        if name == "C":
            _summary(out, name, complete=False, error="RuntimeError: x")
            return 1, False
        _summary(out, name, rates[name])
        return 0, False

    monkeypatch.setattr(S, "_one", one)
    assert S.main(["--run", str(a_run), "--out", str(out), "--arms", "ABCA"]) == 1
    text = capsys.readouterr().out
    rows = {x.split()[0]: x for x in text.split("\narm ")[1].splitlines()[2:6]}
    assert "390.0" in rows["B"] and "+30.0%" in rows["B"] and "21.0" in rows["B"] and "99.0" in rows["B"]
    assert "C did not run to its end: RuntimeError: x" in text and "A and A2 are the same arm and differ by +2.0%" in text
    assert text.split("\narm ")[1].splitlines()[1] in (out / "table.txt").read_text()
    assert max(map(len, S.table(out, S.arms_of("ABCA")).splitlines())) <= 120


@pytest.mark.parametrize("code, stopped, want", [(2, False, 2), (0, True, 1), (1, True, 1)])
def test_a_refusal_or_ctrl_c_ends_it_with_the_table_so_far(a_run, alone, tmp_path, capsys, monkeypatch, code, stopped, want):
    out, ran = tmp_path / "o", []

    def one(cmd):
        name = cmd[cmd.index("--name") + 1]
        ran.append(name)
        if name == "A":
            _summary(out, name, 300.0)
            return 0, False
        return code, stopped

    monkeypatch.setattr(S, "_one", one)
    assert S.main(["--run", str(a_run), "--out", str(out)]) == want
    text = capsys.readouterr().out
    assert ran == ["A", "B"] and "300.0" in text and text.count("not run") == 6


def test_nothing_in_it_is_about_power(capsys):
    """A standing wish of the user: no trial looks at, or speaks of, the Mac's power supply or its lid."""
    words = re.compile(r"batter|charg|plug|pmset|\blid\b|sleep|low.power|caffein|snapshot\(", re.I)
    for f in (SCRIPT, S.ROOT / "vespasian" / "bench" / "speed_trial.py", S.ROOT / "vespasian" / "bench" / "chooser_trial.py"):
        found = [x for x in f.read_text().splitlines() if words.search(x) and "time.sleep(" not in x]
        assert not found, (f.name, found)


def test_the_script_runs_two_arms_from_end_to_end(tmp_path):
    if T.live_runs():
        pytest.skip("something of this project runs on this machine: the trial would refuse, as it must")
    out = tmp_path / "o"
    p = subprocess.run([str(SCRIPT), "--smoke", "--arms", "AD", "--out", str(out)], capture_output=True, text=True,
                       env={**os.environ, "SPEED_TRIAL_PYTHON": sys.executable}, timeout=600)
    assert p.returncode == 0, p.stdout[-3000:] + p.stderr[-3000:]
    s = {k: json.loads((out / k / "summary.json").read_text()) for k in "AD"}
    assert all(x["complete"] and x["decisions"] > 0 and not any(x["bad"].values()) for x in s.values())
    assert s["A"]["settings"]["event_shortcut"] == "off" and s["D"]["settings"]["event_shortcut"] == "on"
    assert s["D"]["settings"]["live"]["actor"]["past_device"] == "cpu" and s["D"]["settings"]["live"]["learner"]["options"]["flat_adam"]
    assert s["A"]["settings"]["seed"] == s["D"]["settings"]["seed"] and s["A"]["settings"]["past"] == s["D"]["settings"]["past"]
    assert "before (today's switches off)" in p.stdout and (out / "table.txt").read_text().startswith("arm ")
