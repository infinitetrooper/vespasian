"""The learner's trial (vespasian/bench/learner_trial.py) and the switches' names: it refuses as chooser_trial does, its smoke
modes run the real trainer and the probe, everything it changed is put back, and the comparison says what the numbers say.
No test here measures speed.
"""
from __future__ import annotations

import copy
import json

import pytest
import torch

from vespasian.bench import chooser_trial, learner_trial as T
from vespasian.model5.batch import Batch5
from vespasian.selfplay import learner
from vespasian.train import ppo, ppo5


@pytest.fixture
def nobody(monkeypatch):
    """As if nothing else of the project ran (other tests may start real runs at the same time)."""
    monkeypatch.setattr(chooser_trial, "live_runs", lambda folders=(), processes=None: [])


# ------------------------------------------------------------------------------------------------ the switches
def test_the_switches_are_the_modules_own_and_are_checked(monkeypatch):
    now = learner.learner_options()
    assert now == {"plan_ahead": True, "defer_stats": True, "flat_adam": False, "fast_collate": True, "props_single": True,
                   "joint_gather": False, "merge_inputs": True, "inputs_once": True, "lean_loss": True, "minibatch": 512}
    for bad, match in (({"flat": True}, "unknown"), ({"flat_adam": 1}, "true or false"), ({"flat_adam": "on"}, "true or")):
        with pytest.raises(ValueError, match=match):
            learner.set_learner_options({"plan_ahead": False, **bad})
    assert learner.learner_options() == now                              # a refused set changes nothing
    try:
        learner.set_learner_options({"plan_ahead": False, "flat_adam": True})
        assert (ppo5.PLAN_AHEAD, ppo5.FLAT_ADAM, ppo5.DEFER_STATS) == (False, True, True)
    finally:
        learner.set_learner_options(now)
    learner.set_learner_options(None)
    assert learner.learner_options() == now


def test_chooser_trial_takes_the_learners_switches():
    def settings(*extra):
        return chooser_trial.trainer_settings(chooser_trial.parser().parse_args(["run", "--out", "x", "--smoke", *extra]))

    assert "learner_options" not in settings()
    assert settings("--learner", "flat_adam=on,plan_ahead=off")["learner_options"] == {"flat_adam": True, "plan_ahead": False}
    for bad in ("flat_adam", "flat_adam=1", "flat=on", "flat_adam=on,flat_adam=off"):
        with pytest.raises(chooser_trial.Refused):
            settings("--learner", bad)


def test_arms_that_differ_in_the_learner_are_not_called_the_same_chooser(tmp_path):
    dirs = []
    for name, flat in (("a", False), ("b", True), ("c", False)):
        s = {"arm": name, "complete": True, "error": None, "bad": {}, "decisions_per_s_while_playing": 100.0,
             "settings": {"smoke": False, "actor": {}, "learner": {"flat_adam": flat}}}
        dirs.append(tmp_path / name)
        dirs[-1].mkdir()
        (dirs[-1] / "summary.json").write_text(json.dumps(s))
    text = chooser_trial.compare(dirs[:2])
    assert "same chooser" not in text and "b's learner: flat_adam on" in text
    assert "same chooser" in chooser_trial.compare(dirs)


def test_the_arms():
    d = T.speed_switches()
    assert d == {k: v for k, v in learner.learner_options().items() if k != "minibatch"}     # an arm never changes the step size
    assert not any(T.arm_switches("today", d).values()) and T.arm_switches(T.AGAIN, d) == T.arm_switches("today", d)
    assert T.arm_switches("default", d) == d and all(T.arm_switches("all", d).values())
    assert T.arm_switches("default+flat_adam", d) == {**d, "flat_adam": True}
    assert T.arm_switches("default+joint_gather", d) == {**d, "joint_gather": True}


# ------------------------------------------------------------------------------------------------ refusals
@pytest.mark.parametrize("what", ["probe", "alone"])
def test_it_refuses_as_the_choosers_trial_does(what, monkeypatch, tmp_path, capsys, nobody):
    from vespasian.league import model_api

    run, old, out = tmp_path / "final", tmp_path / "old", tmp_path / "arm"
    run.mkdir()
    old.mkdir()
    (run / "league.json").write_text("{}")
    (old / "summary.json").write_text("{}")
    for d, match in ((run / "t", "run's folder"), (old, "not empty")):
        assert T.main([what, "--smoke", "--out", str(d)]) == T.EXIT_REFUSED and match in capsys.readouterr().err
    monkeypatch.setattr(model_api, "play_device", lambda: "cpu")
    assert T.main([what, "--out", str(out)]) == T.EXIT_REFUSED and "'mps'" in capsys.readouterr().err
    monkeypatch.setattr(chooser_trial, "live_runs", lambda folders=(), processes=None: ["process 12: a run"])
    assert T.main([what, "--smoke", "--out", str(out)]) == T.EXIT_REFUSED and "process 12" in capsys.readouterr().err
    assert not out.exists() and not (run / "t").exists()


def test_wrong_calls_are_refused(nobody, tmp_path, capsys):
    out = str(tmp_path / "arm")
    for extra, match in ((("--arms", "today,quick"), "unknown arm"), (("--updates", "0"), "--updates")):
        assert T.main(["alone", "--smoke", "--out", out, *extra]) == T.EXIT_REFUSED and match in capsys.readouterr().err
    assert not (tmp_path / "arm").exists()
    assert T.main(["compare", out]) == T.EXIT_REFUSED


# ------------------------------------------------------------------------------------------------ the smoke modes
def test_the_smoke_probe_measures_every_part(nobody, tmp_path, capsys):
    assert T.main(["probe", "--smoke", "--out", str(tmp_path / "p")]) == 0
    s = json.loads((tmp_path / "p" / "probe.json").read_text())
    parts = [v for v in s.values() if isinstance(v, dict)]
    assert len(parts) == 4 and all(x > 0 for p in parts for x in p.values())
    assert "flat (flat_adam), ms" in s["clip and Adam on the model's parameters"]


def test_the_smoke_trial_trains_every_arm_and_puts_everything_back(nobody, tmp_path, capsys, monkeypatch):
    places = [(Batch5, "index"), (ppo, "ppo_losses"), (torch.Tensor, "backward"), (ppo5, "_clip_and_step")]
    before = [getattr(*p) for p in places], learner.learner_options(), torch.get_num_threads()
    assert T.main(["alone", "--smoke", "--updates", "1", "--out", str(tmp_path / "a")]) == 0
    assert before == ([getattr(*p) for p in places], learner.learner_options(), torch.get_num_threads())
    text = capsys.readouterr().out
    s = json.loads((tmp_path / "a" / "summary.json").read_text())
    assert s["complete"] and s["error"] is None and [r["arm"] for r in s["arms"]] == list(T.ARMS)
    for r in s["arms"]:
        assert r["steps"] == 6 and len(r["update_s"]) == len(r["prep_s"]) == 1 and r["skipped"] == 0
        assert r["fallbacks"] == {} and r["step_ms"] > 0 and r["first_step_ms"] > 0
        assert set(r["sections_ms"]) == set(T.SECTIONS) and all(v > 0 for v in r["sections_ms"].values())
        # on the CPU every arm trains the same weights; index reads may differ in a gradient's last bit (net.JOINT_GATHER)
        assert r["weights_from_first_arm"] == 0 or (r["switches"]["joint_gather"] and r["weights_from_first_arm"] < 1e-3)
    assert "smoke run" in text and "default+flat_adam against default" in text

    # what the comparison says when the numbers are clear
    def said(**update_s):
        x = copy.deepcopy(s)
        for r in x["arms"]:
            v = update_s.get(r["arm"].replace("default+", ""), 10.0)
            r["update_s"] = v if isinstance(v, list) else [v]
        x["arms"][2]["fallbacks"] = {"why": 1} if update_s.get("fell") else {}
        return "\n".join(T._says(x))

    t = said(today=20.0, default=15.0, flat_adam=12.0, joint_gather=14.6, all=16.0, **{T.AGAIN: 20.5})
    assert "differ by 0.50 s" in t and "default against today: -25.0% time per update, faster" in t
    assert "default+flat_adam against default: -20.0% time per update, faster" in t
    assert "default+joint_gather against default: -2.7% time per update, no difference shown" in t
    assert "all against default: +6.7% time per update, slower" in t
    t = said(today=20.0, default=15.0, flat_adam=12.0, fell=1, **{T.AGAIN: 20.5})
    assert "default+flat_adam against default: -20.0% time per update, no difference shown (but see above)" in t
    # two equal arms may agree by luck: updates that vary more than the arms differ, or a hair's difference, show nothing
    t = said(today=[20.0, 26.0, 14.0], default=[19.0, 25.0, 13.0], **{T.AGAIN: [20.0, 27.0, 13.0]})
    assert "default against today: -5.0% time per update, no difference shown" in t
    t = said(today=[20.0] * 3, default=[19.99] * 3, **{T.AGAIN: [20.0] * 3})
    assert "default against today: -0.1% time per update, no difference shown" in t
    t = said(today=[20.0, 20.4, 20.2], default=[18.0, 18.3, 18.1], **{T.AGAIN: [20.1, 20.3, 20.2]})
    assert "default against today: -10.4% time per update, faster" in t


def test_a_run_that_starts_meanwhile_stops_it(tmp_path, monkeypatch, capsys):
    calls = []

    def live(folders=(), processes=None):
        calls.append(1)
        return [] if len(calls) <= 2 else ["process 12: a run"]

    monkeypatch.setattr(chooser_trial, "live_runs", live)
    assert T.main(["probe", "--smoke", "--out", str(tmp_path / "p")]) == T.EXIT_REFUSED
    assert "started meanwhile" in capsys.readouterr().err
