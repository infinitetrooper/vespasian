"""Moving a run that has begun to other settings (`ops.switch to RUN --model models/NAME.json`), from the folder it was launched
from: commit the new settings, then the command. What test_switch.py proves of the move itself (a cut at any step, a rollback) is the
same code. Here:
  - settings that may change do, the run goes on from its save under a new segment and with its own seed, and undo brings them back,
    keeping the training;
  - what may never change is refused by name with nothing changed: the model's shape, its inputs, its teams, its sheets;
  - a saved learning rate outside the new range is refused.
"""
from __future__ import annotations

import json
import shutil

import pytest

from tests.phase9 import test_switch as ts
from tests.phase9.test_switch import ROOT, World, _files, _git

pytestmark = ts.pytestmark
FILE = "models/md-t.json"


def _put(d: dict, key: str, value) -> None:
    *path, last = key.split(".")
    for k in path:
        d = d[k]
    d[last] = value


def _set(w: World, **changes) -> None:
    p = w.proj / FILE
    s = json.loads(p.read_text())
    for key, value in changes.items():
        _put(s, key.replace("__", "."), value)
    p.write_text(json.dumps(s, indent=2) + "\n")
    _git(w.proj, "commit", "-qam", "other settings")


@pytest.fixture(scope="module")
def planted(tmp_path_factory):
    from vespasian import models
    from vespasian.ops import pin, runcfg

    top = tmp_path_factory.mktemp("settings").resolve()
    w = World(top / "w")
    ts._plant(w.w)
    shutil.rmtree(w.new)
    w.new = w.proj                                      # the one folder there is
    for f in ("ops/pin.py", "ops/switch.py"):
        shutil.copy2(ROOT / "vespasian" / f, w.proj / "vespasian" / f)
    s = models.load(ROOT / "models/md-v3.json")
    s["name"] = "md-t"
    s["ppo"].update(lr=3e-4, keep=0.75)                 # as MD V3 began
    s["speed"].pop("end_decided", None)
    s["model"].update(config="tiny", params_min=1)
    del s["speed"]["actor"]
    (w.proj / FILE).write_text(models.dumps(s))
    _git(w.proj, "add", "-A")
    _git(w.proj, "commit", "-qm", "the settings")
    w.rd.mkdir(parents=True)
    dev = {"trainer": "scripted", "player": "scripted", "scripted": {"update_sleep_s": 0.05}, "max_checks": 500, "disk_root": "run_dir"}
    cfg = models.render(s, run_seed=7727, k_updates=6, dev=True, dev_run=dev, root=w.proj)
    cfg["checkpoint_every_s"] = 1
    cfg["trainer"]["device"] = "mps"                    # a rehearsal on the Mac: a development run that learns on the GPU
    runcfg.write(w.rd / "run-config.json", cfg)
    pin.create(w.proj, w.rd)
    w.train(3)
    ts._copy(w.w, top / "kept")
    return w


@pytest.fixture()
def world(planted):
    shutil.rmtree(planted.w)
    ts._copy(planted.w.parent / "kept", planted.w)
    yield planted
    for pid in ts._live(planted.w):
        ts.os.kill(pid, ts.signal.SIGKILL)


def _to(w: World, *more):
    return w.switch("to", w.rd, "--commit", "HEAD", "--reason", "a trial's result", "--model", w.proj / FILE, *more)


def test_settings_change_and_training_goes_on_and_undo_brings_them_back(world):
    from vespasian.ops import runcfg

    old, seq = runcfg.load(world.rd / "run-config.json"), world.seq()
    _set(world, ppo__keep=0.5, ppo__gae_lambda=0.9, opponent_mix__past_share=0.3, gate__plateau=12, speed__rust_game_threads=2)
    p = _to(world, "--k", "8")
    assert p.returncode == 0, p.stdout + p.stderr
    assert "ppo.gae_lambda: 0.95 -> 0.9" in p.stdout and "ppo.keep: 0.75 -> 0.5" in p.stdout and "k_updates: 6 -> 8" in p.stdout
    new = runcfg.load(world.rd / "run-config.json")
    assert (new["ppo"]["keep"], new["opponent_mix"]["past_share"], new["settings"]["plateau"], new["k_updates"]) == (0.5, 0.3, 12, 8)
    assert new["trainer"]["device"] == "mps" and new["run_seed"] == old["run_seed"] and new["checkpoint_every_s"] == 1 and new["battles_build_hash"] == old["battles_build_hash"]
    assert json.loads((world.rd / "settings.json").read_text())["ppo"]["keep"] == 0.5
    assert world.segments()[-1]["reason"] == "a trial's result"
    world.train()                                                       # start.sh, and no override
    assert world.seq() > seq and len(world.segments()) == 2
    seq = world.seq()
    p = world.undo()
    assert p.returncode == 0 and "Kept: all training" in p.stdout, p.stdout + p.stderr
    assert runcfg.load(world.rd / "run-config.json") == old
    world.train()
    assert world.seq() > seq


def test_the_second_stage_is_one_change_at_a_restart(world):
    from vespasian.ops import run, runcfg
    from vespasian.ops.ckpt import RollingStore
    from vespasian.train.ppo import saved_lr

    rate = lambda: saved_lr(RollingStore(world.rd / "rolling").latest()[1]["trainer"]["optimizer"])
    assert rate() == 3e-4
    _set(world, ppo__keep=0.5, ppo__lr=1e-4)                            # docs/v2-runbook.md, "V3's second stage"
    p = _to(world)
    assert p.returncode == 0, p.stdout + p.stderr
    assert "learning rate 0.0001, was 0.0003)" in p.stdout
    cfg = runcfg.load(world.rd / "run-config.json")
    assert (cfg["ppo"]["keep"], cfg["ppo"]["lr"]) == (0.5, 1e-4) and run.check_lr_settings({**cfg, "dev": False}) is None
    world.train()
    assert rate() == 1e-4


def test_early_ending_can_come_on_at_a_restart_and_go_again(world):
    from vespasian.ops import run, runcfg

    first = runcfg.load(world.rd / "run-config.json")
    assert "end_decided" not in first["trainer"]                        # V3 starts with every game played out
    _set(world, speed__end_decided=0.95)                                 # docs/v2-runbook.md, "Ending decided games early"
    p = _to(world)
    assert p.returncode == 0, p.stdout + p.stderr
    assert "trainer.end_decided: not set -> 0.95" in p.stdout
    cfg = runcfg.load(world.rd / "run-config.json")
    assert run.trainer_options(cfg)["end_decided"] == 0.95
    world.train()
    s = json.loads((world.proj / FILE).read_text())
    del s["speed"]["end_decided"]
    (world.proj / FILE).write_text(json.dumps(s, indent=2) + "\n")
    _git(world.proj, "commit", "-qam", "every game played out again")
    p = _to(world)
    assert p.returncode == 0 and "trainer.end_decided: 0.95 -> not set" in p.stdout, p.stdout + p.stderr
    world.train()


def test_early_ending_before_ten_million_games_is_refused_and_changes_nothing(world):
    """The run here is a development run, which may: so its code is made to ask as for a real one."""
    p = world.proj / "vespasian/ops/run.py"
    was = 'if not cfg.get("dev") and (cfg.get("trainer") or {}).get("end_decided")'
    assert p.read_text().count(was) == 1
    p.write_text(p.read_text().replace(was, 'if (cfg.get("trainer") or {}).get("end_decided")'))
    _set(world, speed__end_decided=0.95)
    before = _files(world.rd)
    p = _to(world)
    assert p.returncode == 2 and "until it has 10,000,000 training games" in p.stdout + p.stderr, p.stdout + p.stderr
    assert _files(world.rd) == before


def test_half_precision_can_be_switched_off_and_on_again(world):
    from vespasian.ops import runcfg

    assert runcfg.load(world.rd / "run-config.json")["trainer"]["amp"] is True
    for on in (False, True):
        _set(world, speed__learn_half=on)
        p = _to(world)
        assert p.returncode == 0, p.stdout + p.stderr
        assert runcfg.load(world.rd / "run-config.json")["trainer"].get("amp", False) is on
        world.train()


def test_undo_without_a_new_save_gives_the_very_same_folder_back(world):
    before = _files(world.rd)
    _set(world, ppo__keep=0.5)
    assert _to(world).returncode == 0
    p = world.undo()
    assert p.returncode == 0, p.stdout + p.stderr
    assert _files(world.rd) == before


@pytest.mark.parametrize("change,named", [
    ({"model__layers": 1}, "model.layers"),
    ({"sheets__closed_share": 0.4}, "settings.sheets.closed_share"), ({"name": "md-u"}, "settings.name"),
    ({"gate__pairs": 7}, "gate.pairs"), ({"ppo__lr_schedule": "adaptive", "ppo__target_kl": 0.015, "ppo__lr_max": 2e-5, "ppo__lr_min": 1e-5, "ppo__lr": 2e-5}, "learning rate"),
    ({}, "pin update")], ids=lambda x: x if isinstance(x, str) else "")
def test_what_may_not_change_is_refused_and_changes_nothing(world, change, named):
    if change:
        _set(world, **change)
    else:
        _git(world.proj, "commit", "-q", "--allow-empty", "-m", "no change")
    before = _files(world.rd)
    p = _to(world)
    assert p.returncode == 2 and named in p.stdout + p.stderr, p.stdout + p.stderr
    assert _files(world.rd) == before


def test_settings_that_are_not_committed_are_refused(world):
    new = world.proj / "models/md-x.json"
    shutil.copy2(world.proj / FILE, new)
    _git(world.proj, "commit", "-q", "--allow-empty", "-m", "one more")
    p = world.switch("to", world.rd, "--commit", "HEAD", "--reason", "x", "--model", new)
    assert p.returncode == 2 and "is not in the commit" in p.stdout


def test_a_snapshot_that_would_reach_the_disk_limit_is_refused(world, tmp_path, monkeypatch):
    du = tmp_path / "du"
    # 61 GB in the project folder, and every other folder as it is
    du.write_text(f'#!/bin/sh\ncase "$*" in *"{world.proj}") echo "60000000 all";; *) exec {shutil.which("du")} "$@";; esac\n')
    du.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{ts.os.environ['PATH']}")
    _set(world, ppo__keep=0.5)
    p = _to(world)
    assert p.returncode == 2 and "the run stops at 50.0 GB" in p.stdout + p.stderr, p.stdout + p.stderr
    assert not (world.proj / "runs/snapshots").exists()
