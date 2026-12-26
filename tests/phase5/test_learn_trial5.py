"""The learning trial (vespasian/bench/learn_trial.py, tools/learn/mac-trial.sh): what differs between its arms, its verdict
rules, its table, what a resume skips, when it refuses, and one small end-to-end run. Nothing here measures learning.
"""
from __future__ import annotations

import dataclasses
import json
import os
import re
import signal
import subprocess
import sys
import time

import pytest

from vespasian.bench import chooser_trial as T
from vespasian.bench import learn_trial as L

SCRIPT = L.ROOT / "tools" / "learn" / "mac-trial.sh"
CONFIG = json.loads(T.CONFIG.read_text())["config"]


@pytest.fixture
def alone(monkeypatch):
    monkeypatch.setattr(T, "live_runs", lambda folders=(), processes=None: [])


# ---------------------------------------------------------------------------------------------- the arms
def test_arm_a_is_the_final_configuration_and_the_others_change_only_what_they_say():
    from vespasian.ops import run

    real = run.trainer_options(CONFIG)
    a = L.arm_options("A")
    assert a == real
    p = a["ppo"]
    assert (p.batch_size, p.target_kl, p.lr, p.lr_schedule) == (8192, 0.015, 3e-4, "adaptive") and a["pool"] is None
    want = {"B": ({}, {"minibatch": 2048}), "C": ({"batch_size": 16384}, {"minibatch": 2048}), "D": ({"target_kl": 0.03}, {})}
    assert set(L.ARMS) - set(L.QUIZZES) == {"A", *want} == set(L.DEFAULT_ARMS)      # (T, G and H: tests/quiz/test_quiz_trial.py)
    rest = ("ppo", "learner_options")
    for x, (diff, learner) in want.items():
        o = L.arm_options(x)
        assert {k: v for k, v in o.items() if k not in rest} == {k: v for k, v in a.items() if k not in rest}, x
        mine, first = dataclasses.asdict(o["ppo"]), dataclasses.asdict(p)
        assert {k: v for k, v in mine.items() if v != first[k]} == diff, x
        assert (o.get("learner_options") or {}) == {**(a.get("learner_options") or {}), **learner}, x
    assert run.trainer_options(CONFIG) == real             # (the configuration itself is not touched)


@pytest.mark.parametrize("mode", ["smoke", "rehearse"])
def test_the_test_modes_keep_the_arms_differences(mode):
    o = {x: L.arm_options(x, mode) for x in L.ARMS}
    size = {x: v["ppo"].batch_size for x, v in o.items()}
    assert (size["B"], size["C"], size["D"]) == (size["A"], 2 * size["A"], size["A"])
    assert o["D"]["ppo"].target_kl == 0.03 and o["B"]["ppo"].target_kl == 0.015
    step = {x: (v.get("learner_options") or {}).get("minibatch") for x, v in o.items()}
    assert step["A"] is None and step["D"] is None and step["B"] == step["C"] == max(64, 2048 // L.DIVIDE[mode])
    assert all(v["device"] == "cpu" and v["model_config"]["width"] == 32 for v in o.values())
    assert (size["A"], o["A"]["pool"]) == {"smoke": (128, "top25"), "rehearse": (2048, None)}[mode]


def test_the_arms_are_named_and_need_a():
    assert L.arms_of("abcd") == [("A", "A"), ("B", "B"), ("C", "C"), ("D", "D")]
    assert L.arms_of("A, B,a") == [("A", "A"), ("B", "B"), ("A2", "A")]
    for bad in ("", "AX", "BC"):
        with pytest.raises(L.Refused):
            L.arms_of(bad)


def test_the_stages_come_in_order_and_every_arm_meets_the_same_games():
    stages = L.stages_of(L.arms_of("ABD"))
    assert stages == [("train", "A"), ("train", "B"), ("train", "D"), ("maxdamage", "A"), ("maxdamage", "B"),
                      ("maxdamage", "D"), ("arm-a", "B"), ("arm-a", "D")]
    from vespasian.league import gate, schedule

    for what in ("maxdamage", "arm-a"):
        games = L.games_of(what, 7, 500)
        gate.validate_pairs(games, pairs=500)
        assert games == L.games_of(what, 7, 500) and all(schedule.is_schedule_seed(s) for s in schedule.seeds_of(games))


# ---------------------------------------------------------------------------------------------- the verdict
@pytest.mark.parametrize("wins, games, want", [
    (600, 1000, "LEARNS MORE"), (532, 1000, "LEARNS MORE"),
    (530, 1000, "SAME"),                 # 53.0%, and its interval still holds 50%
    (500, 1000, "SAME"), (470, 1000, "SAME"), (468, 1000, "LEARNS LESS"), (300, 1000, "LEARNS LESS"),
    (5200, 10000, "MORE, UNDER 53%"),    # only possible with many more games than the trial plays
    (4, 4, "LEARNS MORE"), (3, 4, "SAME")])
def test_the_verdict_on_fixed_numbers(wins, games, want):
    from vespasian.eval.stats import wilson

    assert L.verdict(wins / games, wilson(wins, games)) == want


def test_with_the_trials_own_games_only_the_three_verdicts_exist():
    from vespasian.eval.stats import wilson

    got = {L.verdict(s / 2000, wilson(s / 2, 1000)) for s in range(2001)}
    assert got == {"LEARNS MORE", "SAME", "LEARNS LESS"}


# ---------------------------------------------------------------------------------------------- the log
def test_the_final_numbers_are_the_last_tenth_of_the_time():
    rows = [{"training_s": t, "lr": 1e-4, "value_loss": v, "pred_acc": 0.4, "decisions": n, "skipped": False}
            for t, v, n in ((10.0, 0.9, 100), (92.0, 0.2, 200), (99.0, 0.1, 300))]
    s = L.final_numbers(rows, seconds=100.0)
    assert s["updates"] == 3 and s["decisions_trained"] == 300 and s["final_value_loss"] == pytest.approx(0.15)
    assert L.final_numbers(rows[:1], seconds=100.0)["final_value_loss"] == 0.9          # none in it: the last update
    assert L.final_numbers([], seconds=100.0)["updates"] == 0


# ---------------------------------------------------------------------------------------------- the whole thing, faked
def _train(out, name, **kw):
    (out / name).mkdir(parents=True, exist_ok=True)
    s = {"arm": name, "complete": True, "error": None, "updates": 200, "decisions_trained": 1_638_400, "final_lr": 3.95e-5,
         "final_value_loss": 0.1151, "final_pred_acc": 0.461, "decisions_per_s": 229.7, "seconds": 7200.0, **kw}
    (out / name / "train.json").write_text(json.dumps(s))


def _score(out, name, what, wins, games=1000):
    from vespasian.eval.stats import wilson

    (out / name / f"vs-{what}.json").write_text(json.dumps(
        {"games": games, "score": wins, "rate": wins / games, "ci": wilson(wins, games)}))


class Fake:
    """Stands in for the stages' processes: writes what each would."""

    def __init__(self, out, fail=(), stop_at=None):
        self.out, self.fail, self.stop_at, self.ran = out, set(fail), stop_at, []

    def __call__(self, cmd):
        what, name = cmd[cmd.index("stage") + 1], cmd[cmd.index("stage") + 2]
        self.ran.append((what, name))
        if (what, name) == self.stop_at:
            if what == "train":
                _train(self.out, name, complete=False, error="KeyboardInterrupt: ", updates=3)
            return 1, True
        if (what, name) in self.fail:
            if what == "train":
                _train(self.out, name, complete=False, error="RuntimeError: out of memory", updates=0)
            return 1, False
        if what == "train":
            _train(self.out, name)
        else:
            _score(self.out, name, what, {"A": 700, "B": 560, "C": 505, "D": 400, "T": 560}[name[0]])
        return 0, False


def test_the_table_and_the_summary(alone, tmp_path, capsys, monkeypatch):
    out = tmp_path / "o"
    fake = Fake(out)
    monkeypatch.setattr(L, "_one", fake)
    monkeypatch.setattr(L, "check_machine", lambda mode: None)
    assert L.main(["--out", str(out)]) == 0
    assert fake.ran == L.stages_of(L.arms_of("ABCD"))
    text = (out / "table.txt").read_text()
    rows = {x[0]: x for x in text.splitlines() if re.match(r"[ABCD]  ", x)}
    assert "LEARNS MORE" in rows["B"] and "SAME" in rows["C"] and "LEARNS LESS" in rows["D"]
    assert "56.0% (52.9-59.0)" in rows["B"] and "70.0%" in rows["A"] and "LEARNS" not in rows["A"]
    assert all(x in rows["A"] for x in ("200", "1,638,400", "3.95e-05", "0.115", "46.1%", "229.7"))
    assert max(map(len, text.splitlines())) <= 170 and text.rstrip() in capsys.readouterr().out
    s = json.loads((out / "summary.json").read_text())
    assert s["arms"]["B"]["verdict"] == "LEARNS MORE" and s["arms"]["A"]["verdict"] is None
    assert s["arms"]["D"]["vs_arm_a"]["rate"] == 0.4 and s["finished"] is True and s["plan"]["hours"] == 2.0


def test_ctrl_c_shows_the_table_and_a_resume_skips_what_is_done(alone, tmp_path, capsys, monkeypatch):
    out = tmp_path / "o"
    monkeypatch.setattr(L, "check_machine", lambda mode: None)
    first = Fake(out, stop_at=("train", "C"))
    monkeypatch.setattr(L, "_one", first)
    assert L.main(["--out", str(out), "--hours", "1.5"]) == 1
    assert first.ran == [("train", "A"), ("train", "B"), ("train", "C")]
    text = capsys.readouterr().out
    assert "--resume" in text and "stopped before its end" in text and "not run" in text
    # what is there may not be written over by a new trial, and a resume takes no other settings
    assert L.main(["--out", str(out)]) == L.EXIT_REFUSED
    assert L.main(["--resume", str(out), "--hours", "3"]) == L.EXIT_REFUSED
    assert L.main(["--resume", str(tmp_path / "nothing")]) == L.EXIT_REFUSED
    second = Fake(out, stop_at=("maxdamage", "B"))
    monkeypatch.setattr(L, "_one", second)
    assert L.main(["--resume", str(out)]) == 1
    assert second.ran == [("train", "C"), ("train", "D"), ("maxdamage", "A"), ("maxdamage", "B")]
    assert (out / "C.stopped-1" / "train.json").is_file()               # the half arm is kept aside, not continued
    assert json.loads((out / "C" / "train.json").read_text())["complete"]
    third = Fake(out)
    monkeypatch.setattr(L, "_one", third)
    assert L.main(["--resume", str(out)]) == 0
    assert third.ran == [("maxdamage", "B"), ("maxdamage", "C"), ("maxdamage", "D"), ("arm-a", "B"), ("arm-a", "C"),
                         ("arm-a", "D")]
    last = Fake(out)
    monkeypatch.setattr(L, "_one", last)
    assert L.main(["--resume", str(out)]) == 0 and last.ran == []
    assert json.loads((out / "summary.json").read_text())["plan"]["hours"] == 1.5


def test_a_resume_with_changed_arms_is_refused(alone, tmp_path, monkeypatch, capsys):
    out = tmp_path / "o"
    monkeypatch.setattr(L, "check_machine", lambda mode: None)
    monkeypatch.setattr(L, "_one", Fake(out, stop_at=("train", "B")))
    L.main(["--out", str(out)])
    monkeypatch.setitem(L.ARMS, "B", ("other", {"batch_size": 16384}, {}))
    assert L.main(["--resume", str(out)]) == L.EXIT_REFUSED
    assert "settings" in capsys.readouterr().err


def test_an_arm_that_fails_does_not_end_the_night(alone, tmp_path, monkeypatch, capsys):
    out = tmp_path / "o"
    monkeypatch.setattr(L, "check_machine", lambda mode: None)
    fake = Fake(out, fail=[("train", "B")])
    monkeypatch.setattr(L, "_one", fake)
    assert L.main(["--out", str(out), "--arms", "ABC"]) == 1
    assert fake.ran == [("train", "A"), ("train", "B"), ("train", "C"), ("maxdamage", "A"), ("maxdamage", "C"), ("arm-a", "C")]
    assert "out of memory" in (out / "table.txt").read_text()
    fake = Fake(out, fail=[("train", "A")])                              # without arm A nothing is played against it
    monkeypatch.setattr(L, "_one", fake)
    fake.out = out = tmp_path / "p"
    assert L.main(["--out", str(out), "--arms", "AC"]) == 1
    assert fake.ran == [("train", "A"), ("train", "C"), ("maxdamage", "C")]


# ---------------------------------------------------------------------------------------------- the guards
def test_it_refuses_beside_a_run_and_near_one(tmp_path, capsys, monkeypatch):
    started = []
    monkeypatch.setattr(L, "_one", lambda cmd: started.append(cmd))
    monkeypatch.setattr(L, "check_machine", lambda mode: None)
    monkeypatch.setattr(T, "live_runs", lambda folders=(), processes=None: ["process 12: python -m vespasian.ops.run x"])
    assert L.main(["--out", str(tmp_path / "o")]) == L.EXIT_REFUSED == 2
    assert "process 12" in capsys.readouterr().err
    assert L.main(["stage", "train", "A", "--dir", str(tmp_path / "o")]) == L.EXIT_REFUSED
    monkeypatch.setattr(T, "live_runs", lambda folders=(), processes=None: [])
    run = tmp_path / "final"
    run.mkdir()
    (run / "league.json").write_text("{}")
    assert L.main(["--out", str(run / "o")]) == L.EXIT_REFUSED
    assert "run's folder" in capsys.readouterr().err
    assert not started and not (tmp_path / "o").exists() and not (run / "o").exists()


def test_a_run_that_starts_meanwhile_ends_it(alone, tmp_path, monkeypatch):
    out = tmp_path / "o"
    monkeypatch.setattr(L, "check_machine", lambda mode: None)
    ran = []
    monkeypatch.setattr(L, "_one", lambda cmd: (ran.append(cmd), (L.EXIT_REFUSED, False))[1])
    assert L.main(["--out", str(out)]) == L.EXIT_REFUSED and len(ran) == 1


@pytest.mark.parametrize("bad", [["--hours", "0"], ["--pairs", "0"], ["--wait-cool", "-1"], ["--smoke", "--rehearse"]])
def test_settings_that_make_no_sense_are_refused(alone, tmp_path, bad):
    try:
        code = L.main(["--out", str(tmp_path / "o"), *bad])
    except SystemExit as e:
        code = e.code
    assert code == 2 and not (tmp_path / "o").exists()


def test_the_real_trial_needs_the_real_device(alone, tmp_path, monkeypatch, capsys):
    from vespasian.league import model_api

    monkeypatch.setattr(model_api, "play_device", lambda: "cpu")
    assert L.main(["--out", str(tmp_path / "o")]) == L.EXIT_REFUSED
    assert "mps" in capsys.readouterr().err and not (tmp_path / "o").exists()


def test_a_dry_run_says_the_plan_and_starts_nothing(alone, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(L, "_one", lambda cmd: pytest.fail("started"))
    assert L.main(["--out", str(tmp_path / "o"), "--dry-run"]) == 0
    text = capsys.readouterr().out
    hours = float(re.search(r"about ([\d.]+) hours in all", text)[1])
    assert 8.0 < hours < 9.5 and "16,384" in text and "2,048 per step" in text and "0.03" in text and not (tmp_path / "o").exists()


def test_the_plan_warns_of_piles_that_do_not_fit_the_memory(alone, tmp_path, monkeypatch, capsys):
    assert L.memory_gb(8192) == pytest.approx(7.1, abs=0.2)             # (the soak on the Mac: 7.01 GB at most)
    monkeypatch.setattr(L, "machine_gb", lambda: 16.0)
    assert L.main(["--out", str(tmp_path / "o"), "--dry-run"]) == 0
    said = [x for x in capsys.readouterr().out.splitlines() if "GB" in x and x.startswith("!")]
    assert said == [] and L.memory_gb(16384) < 12 < L.memory_gb(32768)  # (no arm passes the Mac's 12 GB mark)
    monkeypatch.setattr(L, "machine_gb", lambda: 8.0)
    assert L.main(["--out", str(tmp_path / "o"), "--dry-run"]) == 0
    said = [x for x in capsys.readouterr().out.splitlines() if "GB" in x and x.startswith("!")]
    assert [x.split()[2] for x in said] == ["A", "B", "C", "D"]
    monkeypatch.setattr(L, "machine_gb", lambda: 64.0)
    assert L.main(["--out", str(tmp_path / "o"), "--dry-run"]) == 0 and "!" not in capsys.readouterr().out


def test_the_table_says_when_an_arm_ran_out_of_memory(alone, tmp_path):
    plan = {"arms": [["A", "A"], ["B", "B"]], "mode": "real"}
    _train(tmp_path, "A", memory_gb_max=7.0, swap_growth_gb=0.2)
    _train(tmp_path, "B", memory_gb_max=13.1, swap_growth_gb=3.4)
    text = L.table(tmp_path, plan)
    assert "! B needed 3.4 GB more than the memory held" in text and "! A" not in text and "13.1" in text


def test_it_names_no_run_folder_and_nothing_about_power():
    files = (SCRIPT, L.ROOT / "vespasian" / "bench" / "learn_trial.py", L.ROOT / "docs" / "learn-trial.md")
    words = re.compile(r"batter|charg|plug|pmset|\blid\b|sleep|awake|low.power|caffein|\u2014", re.I)
    for f in files:
        assert not [x for x in f.read_text().splitlines() if words.search(x) and "time.sleep(" not in x], f.name
    assert not re.search(r"runs/final|version_files|\bMAIN\b", files[0].read_text() + files[1].read_text().split('"""', 2)[2])


# ---------------------------------------------------------------------------------------------- end to end (CPU, minutes)
def _script(*args, **kw):
    return subprocess.Popen([str(SCRIPT), *map(str, args)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            env={**os.environ, "LEARN_TRIAL_PYTHON": sys.executable}, **kw)


def _need_quiet():
    if T.live_runs():
        pytest.skip("something of this project runs on this machine: the trial would refuse, as it must")


def test_the_script_trains_and_plays_two_arms_from_end_to_end(tmp_path):
    _need_quiet()
    out = tmp_path / "o"
    p = _script("--smoke", "--arms", "AC", "--out", out)
    text = p.communicate(timeout=900)[0]
    assert p.returncode == 0, text[-4000:]
    s = json.loads((out / "summary.json").read_text())
    a, c = s["arms"]["A"], s["arms"]["C"]
    assert a["train"]["updates"] > c["train"]["updates"] > 0
    assert a["train"]["start_sha256"] == c["train"]["start_sha256"] != a["train"]["final_sha256"]
    for x, arm in (("A", a), ("C", c)):
        rows = [json.loads(r) for r in (out / x / "updates.jsonl").read_text().splitlines()]
        assert len(rows) == arm["train"]["updates"] and set(L.LOGGED) <= set(rows[0])
        size = arm["train"]["settings"]["ppo"]["batch_size"]
        assert [r["decisions"] for r in rows] == [size * (i + 1) for i in range(len(rows))]
        assert arm["train"]["seconds"] == pytest.approx(3600 * s["plan"]["hours"], abs=5)
        assert arm["train"]["past_versions"][0]["training_s"] == 0
        assert arm["vs_maxdamage"]["games"] == 2 * s["plan"]["pairs"]
    assert c["vs_arm_a"]["games"] == 2 * s["plan"]["pairs"] and "vs_arm_a" not in a
    assert a["vs_maxdamage"]["schedule"] == c["vs_maxdamage"]["schedule"]
    assert (out / "table.txt").read_text().startswith("arm ") and "smoke" in (out / "table.txt").read_text()
    assert not list(out.glob("*/run/trainer/ring.json"))                 # the shared memory was given back


def test_a_signal_ends_the_arm_cleanly(tmp_path):
    _need_quiet()
    out = tmp_path / "o"
    p = _script("--smoke", "--arms", "AB", "--hours", "1", "--out", out)
    try:
        deadline = time.monotonic() + 300
        while not (out / "A" / "updates.jsonl").is_file() or not (out / "A" / "updates.jsonl").stat().st_size:
            assert p.poll() is None and time.monotonic() < deadline
            time.sleep(0.2)
        p.send_signal(signal.SIGINT)
        text = p.communicate(timeout=300)[0]
    finally:
        if p.poll() is None:
            p.kill()
    assert p.returncode == 1, text[-4000:]
    s = json.loads((out / "A" / "train.json").read_text())
    assert not s["complete"] and s["updates"] > 0 and "stopped before its end" in text and not (out / "B").exists()
    assert not list(out.glob("*/run/trainer/ring.json")) and not T.live_runs()


def test_the_step_size_is_a_learner_option_that_takes_a_whole_number():
    from vespasian.selfplay import learner

    assert learner.check_learner_options({"minibatch": 2048, "flat_adam": True}) == {"minibatch": 2048, "flat_adam": True}
    for bad in (True, 2048.0, 32, 10 ** 6, "2048"):
        with pytest.raises(ValueError):
            learner.check_learner_options({"minibatch": bad})
    with pytest.raises(ValueError):
        learner.check_learner_options({"flat_adam": 1})
    assert learner.learner_options()["minibatch"] == 512                # (unset, a run learns as it always did)
