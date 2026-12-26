"""Integration step 2 (wip/phase-6, which carries Phase 5, merged into wip/phase-7): the run command's trainer is
Phase 5's real training system (vespasian/league/trainer5.py, Trainer5), not the stand-in. Written before the code
(docs/verification/phase-7.md, "Integration step 2").

    vespasian/league/standin.py   removed; run.TRAINERS == ("phase5", "scripted"); dev_config's default trainer is
                                  "phase5"; a configuration asking for "standin" is refused
    Trainer5, Phase 7's additions (reading 20):
        state()        gains decisions, draws, capped, discarded and losses (the learner's last metrics row: policy,
                       value, pred, entropy, opp_accuracy, skipped, approx_kl, clip_frac, lr, lr_next, lr_change); restore() brings
                       them back
        pids()         by role: inference and gate_runner = this process (the actor answers the training games and
                       the evaluation games are played here), trainer = the learner's own process, node_worker = the
                       live training bridge's workers
        live_settings()  the live training bridge's frozen settings, its worker count, the PPO passes and the live
                       learner (pid, device, model, trainer); None while paused
        full logs      a training game the seeded 1-in-1,000 draw (ops.disk.keep_full_log) picks keeps its full log,
                       gamelogs/train/game-<n:09d>.log with the worker's replay record
        stale ring     the shared-memory ring is named in trainer/ring.json; a ring left by a killed session (its
                       name in that file) is removed when the next session starts; close() removes both
    runcfg.template()   the real configuration: ppo = Phase 5's attempt 1 (lr, entropy bonus, batch 8,192, advantage
                       smoothing) with the code's clip, discount and prediction weight; model {"config": "standard",
                       "kind": "full5", "width": None, "layers": None (None = DEFAULT_ARCH)}; trainer {"kind":
                       "phase5", "learner": "fast", "device", "amp", "compile", "lockstep": False} = Phase 5's formal
                       profile on this Mac
    runcfg.live_builds(root) -> {"calculator_build_hash", "encoder_build_hash"} of the source trees (what the workers
                       load: the add-ons refuse any other build)
    run.trainer_options(cfg) -> Trainer5's keyword arguments, every one read from the configuration
    run.check_settings(cfg, root) raises run.Refused for a setting the trainer would not really use: clip, discount
                       or prediction weight other than the code's; a trainer other than Phase 5's fast learner; a
                       model kind other than model_api.KIND; and in a real configuration: lockstep, amp or compile
                       other than Phase 5's formal profile, a device this Mac lacks, a model outside 4.5-5.5M, a
                       build hash missing or not the live one (a development configuration's build hashes may be
                       null, but when set must be the live ones)
    resume.fields_of    lr and entropy_coef read from the learner process itself when the trainer can say
                       (learner_hparams): lr = [the trainer's current rate, the saved optimiser state's, the learner's
                       optimiser groups' distinct rates]; entropy_coef = [the trainer's, the learner's]
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from multiprocessing import shared_memory
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SEED_I7 = 72027


# ------------------------------------------------------------------------------------------------ no stand-in left
def test_the_stand_in_is_gone_and_the_run_builds_phase5s_trainer():
    from vespasian.ops import run

    assert not (ROOT / "vespasian" / "league" / "standin.py").exists()
    src = (ROOT / "vespasian" / "ops" / "run.py").read_text()
    assert "StandinTrainer" not in src and "Trainer5" in src
    assert run.TRAINERS == ("phase5", "scripted")
    cfg = run.dev_config(1)
    assert cfg["dev_run"]["trainer"] == "phase5"
    bad = run.dev_config(1, trainer="standin")
    with pytest.raises(run.Refused, match="phase5"):
        run._dev_options(bad)


# ------------------------------------------------------------------------------------------------ 7.9: the real config
def test_the_template_is_the_real_configuration():
    from vespasian.league import model_api
    from vespasian.ops import runcfg
    from vespasian.train import ppo

    t = runcfg.template(run_seed=1, k_updates=10)
    p = t["ppo"]
    assert (p["lr"], p["entropy_coef"], p["batch_size"], p["gae_lambda"]) == (3e-4, 0.01, 8192, 0.95)
    assert (p["lr_schedule"], p["target_kl"], p["lr_min"], p["lr_max"]) == ("adaptive", 0.015, 1e-5, 1e-3)
    assert p["clip"] == ppo.CLIP and p["opp_pred_weight"] == ppo.PRED_WEIGHT and p["discount"] == 1
    assert t["model"]["config"] == "standard" and t["model"]["kind"] == model_api.KIND
    assert t["model"]["width"] is None and t["model"]["layers"] is None
    assert t["trainer"] == {"kind": "phase5", "learner": "fast", "device": "mps", "amp": False,
                            "compile": False, "lockstep": False}
    runcfg.validate(t)


def test_live_builds_are_the_source_trees_hashes():
    from vespasian.calc.buildhash import build_hash
    from vespasian.ops import runcfg
    from vespasian.rsenc.build import source_hash

    b = runcfg.live_builds(ROOT)
    assert b == {"calculator_build_hash": build_hash(ROOT), "encoder_build_hash": source_hash(ROOT)}
    assert all(isinstance(v, str) and len(v) == 64 for v in b.values())


def test_trainer_options_come_from_the_configuration():
    from vespasian.league import model_api
    from vespasian.ops import run, runcfg

    real = runcfg.template(run_seed=5, k_updates=10, **runcfg.live_builds(ROOT))
    o = run.trainer_options(real)
    assert o["ppo"].batch_size == 8192 and o["ppo"].lr == real["ppo"]["lr"]
    assert o["ppo"].entropy_coef == real["ppo"]["entropy_coef"] and o["ppo"].gae_lambda == real["ppo"]["gae_lambda"]
    for k in ("lr_schedule", "target_kl", "lr_min", "lr_max"):
        assert getattr(o["ppo"], k) == real["ppo"][k], k
    assert o["model_config"] == model_api.standard_config()
    assert o["pool"] is None and o["max_in_flight"] == run.REAL_MAX_IN_FLIGHT
    assert (o["device"], o["amp"], o["compile"], o["lockstep"]) == ("mps", real["trainer"]["amp"],
                                                                    real["trainer"]["compile"], False)
    # a width/layers override (Phase 5's attempt menu) reaches the model
    wide = runcfg.template(run_seed=5, k_updates=10, **runcfg.live_builds(ROOT))
    wide["model"] = dict(wide["model"], layers=model_api.standard_config()["layers"] + 1)
    assert run.trainer_options(wide)["model_config"]["layers"] == model_api.standard_config()["layers"] + 1
    # development: Phase 6's development profile (the CPU, lockstep), the tiny model, the dev_run batch
    dev = run.dev_config(5, k_updates=2, batch=128, max_in_flight=1)
    d = run.trainer_options(dev)
    assert d["ppo"].batch_size == 128 and d["model_config"] == model_api.tiny_config()
    assert (d["device"], d["amp"], d["compile"], d["lockstep"]) == ("cpu", False, False, True)
    assert d["pool"] == "top25" and d["max_in_flight"] == 1
    assert run.trainer_options(run.dev_config(5))["ppo"].batch_size == 8192     # no dev_run batch: the config's


def test_settings_the_trainer_would_not_really_use_are_refused(monkeypatch):
    monkeypatch.delenv("VESPASIAN_CALC_VERIFY", raising=False)   # real configurations are refused under it
    from vespasian.league import model_api
    from vespasian.ops import run, runcfg

    live = runcfg.live_builds(ROOT)
    good = runcfg.template(run_seed=5, k_updates=10, **live)
    run.check_settings(good, ROOT)
    run.check_settings(run.dev_config(5), ROOT)                  # development: build hashes may be null

    def refused(cfg, match):
        with pytest.raises(run.Refused, match=match):
            run.check_settings(cfg, ROOT)

    for key, value in (("clip", 0.3), ("discount", 0.99), ("opp_pred_weight", 0.2)):
        c = runcfg.template(run_seed=5, k_updates=10, **live)
        c["ppo"] = dict(c["ppo"], **{key: value})
        refused(c, key)
        d = run.dev_config(5)
        d["ppo"] = dict(d["ppo"], **{key: value})
        refused(d, key)
    for key, value in (("kind", "standin"), ("learner", "thin")):
        c = runcfg.template(run_seed=5, k_updates=10, **live)
        c["trainer"] = dict(c["trainer"], **{key: value})
        refused(c, key)
    for key, value in (("lockstep", True), ("amp", not good["trainer"]["amp"]),
                       ("compile", not good["trainer"]["compile"]), ("device", "cpu")):
        c = runcfg.template(run_seed=5, k_updates=10, **live)
        c["trainer"] = dict(c["trainer"], **{key: value})
        refused(c, key)
    c = runcfg.template(run_seed=5, k_updates=10, **live)
    c["model"] = dict(c["model"], kind="thin-standin")
    refused(c, "kind")
    c = runcfg.template(run_seed=5, k_updates=10, **live)
    c["model"] = dict(c["model"], width=model_api.standard_config()["width"] * 2)
    refused(c, "4.5")
    for key in live:
        c = runcfg.template(run_seed=5, k_updates=10, **live)
        c[key] = None
        refused(c, key)
        c[key] = "0" * 64
        refused(c, key)
        d = run.dev_config(5)
        d[key] = "0" * 64
        refused(d, key)
    no_block = runcfg.template(run_seed=5, k_updates=10, **live)
    del no_block["trainer"]
    refused(no_block, "trainer")


def test_the_actors_own_settings_reach_the_trainer_and_only_the_defaults_are_a_real_runs(monkeypatch):
    """trainer.actor_device and trainer.actor (docs/decisions.md, "Move chooser speed work"): optional. Without them the
    configuration, its hash and the trainer's arguments are what they were; a real run is refused any other value, because
    the user has not decided them."""
    monkeypatch.delenv("VESPASIAN_CALC_VERIFY", raising=False)   # real configurations are refused under it
    from vespasian.ops import run, runcfg

    real = runcfg.template(run_seed=5, k_updates=10)
    assert not {"actor", "actor_device"} & set(real["trainer"])
    assert not {"actor_options", "actor_device"} & set(run.trainer_options(real))
    final = json.loads((ROOT / "config" / "final-run-config.json").read_text())["config"]
    hashed = json.loads((ROOT / "config" / "final-run-config.hash.json").read_text())["config_hash"]
    assert runcfg.config_hash(final, ROOT) == hashed

    def with_(cfg, **kw):
        return dict(cfg, trainer=dict(cfg["trainer"], **kw))

    off = {"one_read": False}
    dev = with_(run.dev_config(5), actor_device="cpu", actor=off)
    run.check_settings(dev, ROOT)
    o = run.trainer_options(dev)
    assert o["actor_device"] == "cpu" and o["actor_options"] == off
    assert runcfg.config_hash(dev, ROOT) != runcfg.config_hash(run.dev_config(5), ROOT)
    # the defaults, spelled out, are what a real run does anyway
    run.check_actor_settings(with_(real, actor_device="mps", actor={
        "inference": True, "vector": True, "cpu_inputs": True, "one_copy": True, "one_read": True}))
    for kw, match in (({"actor_device": "cpu"}, "actor_device"), 
                      ({"actor": {"vector": False}}, "vector"),
                      ({"actor": {"inference": False}}, "inference"),
                      ({"actor": {"cpu_inputs": False}}, "cpu_inputs"), ({"actor": {"one_copy": False}}, "one_copy"),
                      ({"actor": {"one_read": False}}, "one_read")):
        with pytest.raises(run.Refused, match=match):
            run.check_settings(with_(real, **kw), ROOT)
    for kw, match in (({"actor_device": "cuda"}, "actor_device"), ({"actor": {"hold": 3}}, "unknown"),
                      ({"actor": {"one_copy": 1}}, "one_copy"), ({"actor": [1]}, "object")):
        for cfg in (real, run.dev_config(5)):
            with pytest.raises(run.Refused, match=match):
                run.check_settings(with_(cfg, **kw), ROOT)


def test_the_learners_speed_switches_reach_the_trainer_and_only_the_defaults_are_a_real_runs(monkeypatch):
    """trainer.learner_options (docs/decisions.md, "Learner speed work"): optional. Without it the configuration, its hash and
    the trainer's arguments are what they were; a real run is refused any value but the code's default."""
    monkeypatch.delenv("VESPASIAN_CALC_VERIFY", raising=False)   # real configurations are refused under it
    from vespasian.ops import run, runcfg
    from vespasian.selfplay.learner import LEARNER_OPTIONS, learner_options

    real = runcfg.template(run_seed=5, k_updates=10)
    assert "learner_options" not in real["trainer"] and "learner_options" not in run.trainer_options(real)
    final = json.loads((ROOT / "config" / "final-run-config.json").read_text())["config"]
    hashed = json.loads((ROOT / "config" / "final-run-config.hash.json").read_text())["config_hash"]
    assert runcfg.config_hash(final, ROOT) == hashed and "learner_options" not in run.trainer_options(final)

    def with_(cfg, opts):
        return dict(cfg, trainer=dict(cfg["trainer"], learner_options=opts))

    dev = with_(run.dev_config(5), {"flat_adam": True, "plan_ahead": False})
    run.check_settings(dev, ROOT)
    assert run.trainer_options(dev)["learner_options"] == {"flat_adam": True, "plan_ahead": False}
    assert runcfg.config_hash(dev, ROOT) != runcfg.config_hash(run.dev_config(5), ROOT)
    now = learner_options()
    assert set(now) == set(LEARNER_OPTIONS)
    run.check_learner_settings(with_(real, now))                   # the defaults, spelled out
    for k, v in now.items():
        with pytest.raises(run.Refused, match=k):
            run.check_settings(with_(real, {k: not v}), ROOT)
    for opts, match in (({"flat": True}, "unknown"), ({"flat_adam": 1}, "true or false"), ([1], "object")):
        for cfg in (real, run.dev_config(5)):
            with pytest.raises(run.Refused, match=match):
                run.check_settings(with_(cfg, opts), ROOT)


def engine_config(run_seed: int, *, formal: bool, k_updates: int) -> dict:
    """A configuration on the real engine with the live builds: the real run's (formal), or the tiny model on the CPU with the
    learner in lockstep."""
    from vespasian.ops import run, runcfg

    builds = runcfg.live_builds(ROOT)
    if formal:
        return runcfg.template(run_seed=run_seed, k_updates=k_updates, checkpoint_every_s=600, **builds)
    cfg = run.dev_config(run_seed, k_updates=k_updates, gate_pairs=2, eval_pairs=1, rating_pairs=1,
                         round_robin_pairs=0, checkpoint_every_s=600, pool="top25", model="tiny", top_choice=False,
                         max_in_flight=1, batch=128, disk_root="run_dir")
    cfg.update(builds)
    return cfg


def test_engine_configurations_stamp_the_live_builds(monkeypatch):
    monkeypatch.delenv("VESPASIAN_CALC_VERIFY", raising=False)   # real configurations are refused under it
    from vespasian.ops import run, runcfg

    live = runcfg.live_builds(ROOT)
    for formal in (True, False):
        c = engine_config(9, formal=formal, k_updates=4)
        runcfg.validate(c)
        assert {k: c[k] for k in live} == live
        run.check_settings(c, ROOT)
    assert engine_config(9, formal=True, k_updates=4)["trainer"]["lockstep"] is False


# ------------------------------------------------------------------------------------------------ 7.2: lr from the learner
def test_fields_of_reads_the_learning_rate_from_the_learner_itself(tmp_path):
    from tests.phase7.helpers7 import FakeClock, ScriptedPlayer, ScriptedTrainer7, loop_config
    from vespasian.league import loop
    from vespasian.ops import ckpt, resume

    clock = FakeClock()
    tr = ScriptedTrainer7(seed=1, clock=clock)
    lg = loop.League(tmp_path / "run", loop_config(k_updates=2), tr, player=ScriptedPlayer(tr, gate={}), clock=clock,
                     store=ckpt.RollingStore(tmp_path / "run" / "rolling", keep=3), checkpoint_every_s=600,
                     chunk_updates=1, config_hash="h", witness=False)
    plain = resume.fields_of(lg)
    assert plain["lr"] == [tr.lr, tr.lr, [tr.lr]]
    tr.learner_hparams = lambda: {"lr": 1.25e-4, "entropy_coef": 0.0075, "param_group_lrs": [1.25e-4, 1.25e-4]}
    f = resume.fields_of(lg)
    assert f["lr"] == [tr.lr, tr.lr, [1.25e-4]]
    assert f["entropy_coef"] == [tr.entropy_coef, 0.0075]


# ------------------------------------------------------------------------------------------------ Trainer5 on the engine
def _stale_ring(tdir: Path) -> str:
    shm = shared_memory.SharedMemory(create=True, size=4096, track=False)
    name = shm.name
    shm.close()
    tdir.mkdir(parents=True, exist_ok=True)
    (tdir / "ring.json").write_text(json.dumps({"name": name, "pid": 1, "time": 0}))
    return name


def _gone(name: str) -> bool:
    try:
        s = shared_memory.SharedMemory(name=name, track=False)
    except FileNotFoundError:
        return True
    s.close()
    return False


def test_trainer5_counters_roles_live_settings_full_logs_and_a_stale_ring(tmp_path, monkeypatch):
    from vespasian.config import FROZEN
    from vespasian.league import model_api, versions
    from vespasian.league.trainer5 import Trainer5
    from vespasian.ops import disk, procs
    from vespasian.train.ppo import PPO_PASSES, PPOConfig

    monkeypatch.setattr(disk, "keep_full_log", lambda run_seed, game_no: int(game_no) == 0)
    stale = _stale_ring(tmp_path / "trainer")
    assert not _gone(stale)
    ppo = PPOConfig(lr=3e-4, entropy_coef=0.01, batch_size=48, gae_lambda=0.95)
    cfg = model_api.tiny_config()
    tr = Trainer5(tmp_path, SEED_I7, model_config=cfg, ppo=ppo, pool="top25", max_in_flight=1, device="cpu",
                  lockstep=True)
    tr2 = None
    try:
        # the killed session's ring is gone; this session's ring is the one named
        assert _gone(stale)
        named = json.loads((tmp_path / "trainer" / "ring.json").read_text())["name"]
        assert named == tr.ring.shm.name and not _gone(named)
        start = tr.snapshot()
        m0 = model_api.build(cfg, seed=0)
        m0.load_state_dict(start["weights"])
        versions.save_version(tmp_path / "V0.pt", m0, version=0, training_step=0, optimizer_state=start["optimizer"])
        tr.add_opponent(0, tmp_path / "V0.pt")
        assert tr.live_settings() is None                     # paused: no live bridge
        tr.resume()
        tr.train_updates(2)
        p = tr.pids()
        assert p["inference"] == [os.getpid()] and p["gate_runner"] == [os.getpid()]
        assert p["trainer"] == [tr.learner.proc.pid] and tr.learner.proc.pid != os.getpid()
        assert procs.is_descendant(tr.learner.proc.pid, os.getpid())
        assert p["node_worker"] and all(procs.alive(w) for w in p["node_worker"])
        live = tr.live_settings()
        for k in ("format", "showdown_commit", "transport", "operating_point"):
            if k in FROZEN:
                assert live[k] == FROZEN[k], k
        assert live["workers"] == FROZEN["workers"] and live["ppo_passes"] == PPO_PASSES == FROZEN["ppo_passes"]
        assert live["learner"]["pid"] == tr.learner.proc.pid and live["learner"]["model"] == "full5"
        assert live["learner"]["trainer"] == "fast" and live["learner"]["device"] == "cpu"
        assert "Phase 5" in live["source"] and "live bridge" in live["source"]     # what 7.8c's verify job reads
        tr.pause()
        st = tr.state()
        assert st["decisions"] > 0 and st["games"] >= 1
        assert all(isinstance(st[k], int) and st[k] >= 0 for k in ("draws", "capped", "discarded"))
        assert set(st["losses"]) == {"policy", "value", "pred", "entropy", "opp_accuracy", "skipped", "approx_kl", "clip_frac", "lr",
                                     "lr_next", "lr_change"}
        assert st["losses"]["skipped"] is False and st["losses"]["policy"] is not None
        # the game the draw picked (game 0) keeps its full log with the replay record
        log = tmp_path / "gamelogs" / "train" / "game-000000000.log"
        doc = json.loads(log.read_text())
        assert doc["game"] == 0 and doc["kind"] == "train" and isinstance(doc["replay"], dict)
        # the record's seed is the engine's PRNG seed string ("sodium,<hex>") made from the game's battle seed
        assert int(str(doc["replay"]["seed"]).split(",")[-1], 16) == doc["seeds"]["battle"]
        assert doc["replay"]["formatid"] and doc["replay"].get("gameId") == "lt0"
        assert not (tmp_path / "gamelogs" / "train" / "game-000000001.log").exists()
        # restore: a fresh trainer takes the counters back and carries on counting from them
        tr2 = Trainer5(tmp_path / "again", SEED_I7 + 1, model_config=cfg, ppo=ppo, pool="top25", device="cpu",
                       lockstep=True)
        tr2.restore(st)
        st2 = tr2.state()
        for k in ("decisions", "draws", "capped", "discarded", "losses", "games", "updates"):
            assert st2[k] == st[k], k
    finally:
        rings = [json.loads((d / "trainer" / "ring.json").read_text())["name"]
                 for d in (tmp_path, tmp_path / "again") if (d / "trainer" / "ring.json").exists()]
        tr.close()
        if tr2 is not None:
            tr2.close()
        if not _gone(stale):                       # this test's own planted segment, never left behind
            s = shared_memory.SharedMemory(name=stale, track=False)
            s.close()
            s.unlink()
    assert rings and all(_gone(n) for n in rings)
    assert not (tmp_path / "trainer" / "ring.json").exists()


# ------------------------------------------------------------------------------------------------ the run command
def test_the_run_command_trains_with_phase5s_learner_and_a_killed_learner_ends_the_run_as_a_crash(tmp_path):
    """The run (a child of this test, in its own process group) on Phase 5's trainer: roles.json names the learner's
    own process as "trainer" and this run's main process as "inference" and "gate_runner"; the start record comes
    from the live bridge and learner. Killing the learner (a descendant of the run this test started) ends the run
    as a crash (exit neither 0 nor 3), which the supervisor restarts (7.3c)."""
    from vespasian.ops import procs, runcfg

    rd = tmp_path / "run"
    rd.mkdir()
    runcfg.write(rd / "run-config.json", engine_config(SEED_I7 + 2, formal=False, k_updates=2))
    err = open(tmp_path / "run.stderr.log", "w")
    p = subprocess.Popen([sys.executable, "-m", "vespasian.ops.run", str(rd), "--max-checks", "50"], cwd=ROOT,
                         start_new_session=True, stdout=subprocess.DEVNULL, stderr=err)
    try:
        deadline = time.monotonic() + 600
        while True:
            hb = procs.read_heartbeat(rd / "heartbeat.json") or {}
            if hb.get("pid") == p.pid and hb.get("phase") == "train" and int(hb.get("updates") or 0) >= 1:
                break
            assert p.poll() is None, (rd / "run.log").read_text() if (rd / "run.log").exists() else "exited"
            assert time.monotonic() < deadline, "the run never trained"
            time.sleep(0.2)
        roles = json.loads((rd / "roles.json").read_text())
        assert roles["inference"] == [p.pid] and roles["gate_runner"] == [p.pid]
        assert len(roles["trainer"]) == 1 and roles["trainer"][0] != p.pid
        learner = roles["trainer"][0]
        assert procs.is_descendant(learner, p.pid)
        recorded = [json.loads(x) for x in (rd / "pids.jsonl").read_text().splitlines() if x.strip()]
        assert any(r["pid"] == learner and r["role"] == "trainer" for r in recorded)
        rec = json.loads((rd / "start-record.json").read_text())
        assert rec["equal"] is True and "Phase 5" in rec["actual"]["source"]
        assert "live bridge" in rec["actual"]["source"]
        assert rec["actual"]["learner"]["pid"] == learner
        procs.kill_descendant(learner, p.pid, signal.SIGKILL)
        code = p.wait(timeout=120)
        assert code not in (0, 3), code
        err.flush()
        said = (tmp_path / "run.stderr.log").read_text()
        if (rd / "run.log").exists():
            said += (rd / "run.log").read_text()
        assert "learner process died" in said, said[-2000:]
    finally:
        if p.poll() is None:
            os.killpg(p.pid, signal.SIGKILL)
            p.wait()
        try:
            os.killpg(p.pid, signal.SIGKILL)          # whatever is left of this test's own run group
        except ProcessLookupError:
            pass
        err.close()
    time.sleep(1.0)
    recorded = [json.loads(x) for x in (rd / "pids.jsonl").read_text().splitlines() if x.strip()]
    assert not [r["pid"] for r in recorded if procs.alive(r["pid"])]
