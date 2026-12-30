"""The league's trainer on Phase 5's real self-play (vespasian/league/trainer5.py, Trainer5): loop.py's Trainer protocol
with Phase 5's Frames5 actor, pack5 ring records and the learner in its own process (FastPPOTrainer). These are the
stand-in trainer's tests (formerly test_standin.py), now run against the real trainer, plus what the real one adds:
the learner process, the opponent mix inside the real self-play (6.5) and the not-a-number guard through it (6.12).

One short real-engine test, tiny full model on the CPU, one game in flight, lockstep (the learner trains only while
no game is played, so at most one process is busy at a time): it trains from league training games (generated top-25
teams, training seeds only), pauses (the bridge stops), and its weights, optimiser state and state survive a restart.
"""
from __future__ import annotations

import json
import multiprocessing as mp
import time

import pytest
import torch

from vespasian.league import model_api, schedule, versions
from vespasian.selfplay import gpufault

SEED = 6061


def test_ring_hands_out_whole_trajectories():
    """(Was the stand-in's list ring; the real trainer uses Phase 2's shared-memory ring, with the same rule.)"""
    from vespasian.selfplay.ring import Ring

    r = Ring.create(1 << 16, mp.get_context("spawn"))
    try:
        for k in (3, 4, 5):
            assert r.put(b"x" * k, k)
        assert r.backlog() == 12
        got = r.get(5)                     # whole trajectories until at least 5 decisions
        assert [n for _, n in got] == [3, 4] and r.backlog() == 5
    finally:
        r.close()
        r.unlink()


def test_trainer5_trains_pauses_and_restores(tmp_path):
    from vespasian.league.trainer5 import Trainer5
    from vespasian.train.ppo import PPOConfig

    # target_kl 0.1 is far above what these tiny updates reach, so the rule raises the rate after every update
    ppo = PPOConfig(lr=3e-4, entropy_coef=0.01, batch_size=48, gae_lambda=0.95, lr_schedule="adaptive", target_kl=0.1,
                    lr_min=1e-5, lr_max=1e-3)
    from vespasian.selfplay.learner import LearnerError
    cfg = model_api.tiny_config()
    tr = Trainer5(tmp_path, SEED, model_config=cfg, ppo=ppo, pool="top25", max_in_flight=1, device="cpu",
                  lockstep=True, nan_updates=(1,))
    tr2 = None
    try:
        assert tr.learner.proc.pid is not None and tr.learner.proc.is_alive()      # the learner's own process
        start = tr.snapshot()
        assert start["step"] == 0
        m0 = model_api.build(cfg, seed=0)
        m0.load_state_dict(start["weights"])
        assert model_api.weights_sha256(m0) == model_api.weights_sha256(model_api.build(cfg, seed=tr.init_seed))
        versions.save_version(tmp_path / "V0.pt", m0, version=0, training_step=0, optimizer_state=start["optimizer"])
        tr.add_opponent(0, tmp_path / "V0.pt")
        assert tr.paused
        with pytest.raises(RuntimeError):
            tr.train_updates(1)
        tr.resume()
        r = tr.train_updates(2)        # update 1 (the learner's second) gets an injected NaN: skipped, not counted
        tr.pause()
        assert r["updates"] == 2 and r["skipped"] == 1 and r["games"] >= 1
        assert tr.paused and tr.srv is None
        rows = [json.loads(x) for x in (tmp_path / "trainer" / "metrics.jsonl").read_text().splitlines()]
        clock = [r["training_s"] for r in rows]          # it runs while the trainer trains (kfix counts K on it)
        assert clock[0] > 0 and clock == sorted(clock) and tr.learner.training_s() >= clock[-1]
        stopped = tr.learner.training_s()
        st = tr.state()
        assert tr.learner.training_s() == stopped        # and stands still while the trainer is paused
        assert st["kind"] == "phase5" and st["trainer"] == "fast"
        assert st["learner_updates"] == 3 and st["skipped"] == 1
        assert st["nan_guard"]["triggers"] and len(st["nan_guard"]["triggers"]) == 1        # 6.12 through the learner
        assert set(st["feed_counts"]) <= {"train_self", "train_past"} and sum(st["feed_counts"].values()) >= 1
        # only the learner's seat of a past-version game is trained on; both seats of a self-play game (6.5c)
        tk, fc = st["trajectories_by_kind"], st["feed_counts"]
        assert tk.get("train_self", 0) == 2 * fc.get("train_self", 0)
        assert tk.get("train_past", 0) == fc.get("train_past", 0)
        assert st["schedule_seeds_in_training"] == 0 and st["training_seeds_checked"] >= 3
        assert tr.teams.seeds() and all(not schedule.is_schedule_seed(s) for s in tr.teams.seeds())          # every team seed a training seed
        snap = tr.snapshot()
        assert snap["step"] == 2
        assert model_api.weights_sha256(snap["weights"]) != model_api.weights_sha256(start["weights"])
        assert all(bool(torch.isfinite(v).all()) for v in snap["weights"].values() if v.is_floating_point())
        # the adaptive rule raised the rate after both good updates and held it over the skipped one; nothing else can
        # set it (no set_hparams, no such learner command)
        want = 3e-4 * 1.5 * 1.5
        assert st["lr"] == pytest.approx(want) and st["losses"]["lr_next"] == st["lr"] and st["entropy_coef"] == 0.01
        hp = tr.learner_hparams()
        assert hp["lr"] == st["lr"] and hp["param_group_lrs"] == [st["lr"]] and hp["entropy_coef"] == 0.01
        assert (hp["lr_schedule"], hp["target_kl"], hp["lr_min"], hp["lr_max"]) == ("adaptive", 0.1, 1e-5, 1e-3)
        assert [g["lr"] for g in snap["optimizer"]["param_groups"]] == [st["lr"]]
        assert not hasattr(tr, "set_hparams")
        with pytest.raises(LearnerError, match="unknown command"):
            tr.learner.command({"t": "hparams", "lr": 1e-4, "entropy_coef": 0.005})
        tr2 = Trainer5(tmp_path / "again", SEED + 1, model_config=cfg, ppo=ppo, pool="top25", device="cpu",
                       lockstep=True)
        assert tr2.state()["lr"] == 3e-4
        fresh = tr2.snapshot()["shuffle"]
        assert snap["shuffle"]["updates"] == 3 and fresh["updates"] == 0      # skipped updates count: they drew orders
        tr2.load(snap["weights"], snap["optimizer"])                          # as a rollback: the generator runs on
        assert torch.equal(tr2.snapshot()["shuffle"]["generator"], fresh["generator"])
        tr2.load(snap["weights"], snap["optimizer"], snap["shuffle"])         # as a resume
        back = tr2.snapshot()["shuffle"]
        assert torch.equal(back["generator"], snap["shuffle"]["generator"]) and back["updates"] == 3
        assert not torch.equal(back["generator"], fresh["generator"])
        assert tr2.state()["lr"] == st["lr"]                    # the saved rate, not the starting one
        tr2.restore(st)
        assert tr2.state()["lr"] == st["lr"] and tr2.learner_hparams() == hp
        assert model_api.weights_sha256(tr2.model) == model_api.weights_sha256(snap["weights"])
        assert model_api.weights_sha256(tr2.snapshot()["weights"]) == model_api.weights_sha256(snap["weights"])
        assert tr2.state()["mix"] == st["mix"] and tr2.updates == 2
        s1 = snap["optimizer"]["state"]
        s2 = tr2.snapshot()["optimizer"]["state"]
        assert s1 and all(torch.equal(s1[k]["exp_avg"].cpu(), s2[k]["exp_avg"].cpu()) for k in s1)
    finally:
        tr.close()
        if tr2 is not None:
            tr2.close()
    assert not tr.learner.proc.is_alive()


def test_trainer5_plays_past_versions_inside_real_self_play(tmp_path):
    """6.5 in the real self-play: exactly 1 training game in 5 is against a promoted version (the mix's spacing), the
    frozen version samples trimmed and the learner its full distribution [C4], only the learner's seat of such a game
    is trained on, and the frozen version's weights are byte-identical after the learner's updates."""
    from vespasian.league.trainer5 import Trainer5
    from vespasian.train.ppo import PPOConfig

    ppo = PPOConfig(lr=3e-4, entropy_coef=0.01, batch_size=160, gae_lambda=0.95)
    cfg = model_api.tiny_config()
    tr = Trainer5(tmp_path, SEED + 2, model_config=cfg, ppo=ppo, pool="top25", max_in_flight=1, device="cpu",
                  lockstep=True)
    try:
        start = tr.snapshot()
        m0 = model_api.build(cfg, seed=0)
        m0.load_state_dict(start["weights"])
        meta = versions.save_version(tmp_path / "V0.pt", m0, version=0, training_step=0)
        tr.add_opponent(0, tmp_path / "V0.pt")
        tr.resume()
        while tr.state()["mix_games"]["past"] < 1:
            tr.train_updates(1)
        frozen = tr.frozen_models()
        tr.pause()
        st = tr.state()
        assert st["mix_games"]["past"] * 5 <= st["mix_games"]["all"] < (st["mix_games"]["past"] + 1) * 5
        assert st["feed_counts"].get("train_past", 0) >= 1
        assert st["trajectories_by_kind"]["train_past"] == st["feed_counts"]["train_past"]
        assert st["sampling"] == {"learner_train": ["train"], "snapshot": ["trimmed"]}
        assert [model_api.weights_sha256(m) for m in frozen.values()] == [meta["weights_sha256"]]
        # every model the actor plays is noted, the learner's after each refresh: dropped GPU work can be computed again
        assert tr.loaded_version > 0 and all(gpufault.intact(m) for m in (tr.model, *frozen.values()))
    finally:
        tr.close()


def test_trainer5_with_its_own_actor_device(tmp_path):
    """actor_device puts the actor and every model it plays there and leaves the learner where it was; both kinds of
    game are trained on and pause() drains them."""
    from vespasian.league.trainer5 import Trainer5
    from vespasian.train.ppo import PPOConfig

    cfg = model_api.tiny_config()
    tr = Trainer5(tmp_path, SEED + 3, model_config=cfg, pool="top25", max_in_flight=8, device="cpu",
                  ppo=PPOConfig(lr=3e-4, entropy_coef=0.01, batch_size=160, gae_lambda=0.95), actor_device="cpu",
                  actor_options={"one_read": True})
    try:
        assert "actor" not in str(sorted(tr.state())) and tr.live_settings() is None
        versions.save_version(tmp_path / "V0.pt", model_api.build(cfg, seed=5), version=0, training_step=0)
        tr.add_opponent(0, tmp_path / "V0.pt")
        tr.resume()
        live = tr.live_settings()["actor"]
        assert live == {"device": "cpu", "inference": True, "vector": True, "cpu_inputs": True, "one_copy": True,
                        "one_read": True,
                        "rust": False, "half": False, "keep_tables": True, "from_blocks": True, "fast_end": True, "merge_inputs": True, "lean_play": True}
        assert tr.live_settings()["event_shortcut"] == "on"
        while tr.state()["feed_counts"].get("train_past", 0) < 2:
            tr.train_updates(1)
        actor, srv = tr.actor, tr.srv
        assert all(p.device.type == "cpu" for m in actor.models.values() for p in m.parameters())
        tr.pause()
        st = tr.state()
        assert not actor.games and not srv._decides and st["discarded"] == 0 and srv.c["deaths"] == 0
        assert st["sampling"] == {"learner_train": ["train"], "snapshot": ["trimmed"]}
    finally:
        tr.close()


def test_trainer5_goes_on_between_two_calls_and_never_past_its_limit(tmp_path):
    """train_updates(n, ahead=1): the learner is not held when the call answers, makes at most one more, and every update is
    counted once: in the next call's answer or in settle()'s."""
    from vespasian.league.trainer5 import Trainer5
    from vespasian.train.ppo import PPOConfig

    tr = Trainer5(tmp_path, SEED + 6, model_config=model_api.tiny_config(), pool="top25", max_in_flight=8, device="cpu",
                  ppo=PPOConfig(lr=3e-4, entropy_coef=0.01, batch_size=96, gae_lambda=0.95))
    try:
        tr.resume()
        got = 0
        for _ in range(3):
            got += tr.train_updates(1, ahead=1)["updates"]
            assert tr.learner.ctl["until"].value == got + 1 and got == tr.updates
        clock, t0 = tr.learner.training_s(), time.monotonic()
        while tr.learner.updates() < got + 1:                 # it goes on by itself, as far as it may
            tr.srv.pump(0.005)
            assert time.monotonic() - t0 < 60
        time.sleep(0.3)
        assert tr.learner.updates() == got + 1 and tr.learner.training_s() > clock
        assert tr.settle() == 1 and tr.settle() == 0 and tr.updates == got + 1 and tr.loaded_version == got + 1
        stopped = tr.learner.training_s()
        assert model_api.weights_sha256(tr.snapshot()["weights"]) == model_api.weights_sha256(tr.model)
        assert tr.learner.training_s() == stopped
        assert tr.train_updates(2)["updates"] == 2 and tr.learner.ctl["until"].value == got + 3
        tr.pause()
        assert tr.learner.updates() == tr.updates == got + 3 and not (tmp_path / "trainer" / "learner.pt").exists()
    finally:
        tr.close()


def test_trainer5_refuses_actor_options_it_does_not_know(tmp_path):
    from vespasian.league.trainer5 import Trainer5

    with pytest.raises(ValueError, match="one_red"):
        Trainer5(tmp_path, SEED, model_config=model_api.tiny_config(), device="cpu", actor_options={"one_red": True})
    assert not (tmp_path / "trainer" / "ring.json").exists()


def test_trainer5_hands_the_learner_its_speed_switches(tmp_path):
    """learner_options holds in the learner's own process, whose start message says so, and nowhere else; its flat Adam's
    state is saved by the league and goes on in a trainer without the switch."""
    from vespasian.league.trainer5 import Trainer5
    from vespasian.selfplay.learner import learner_options
    from vespasian.train.ppo import PPOConfig

    here = learner_options()
    opts = {"flat_adam": True, "props_single": False, "plan_ahead": False}
    kw = dict(model_config=model_api.tiny_config(), pool="top25", max_in_flight=4, device="cpu",
              ppo=PPOConfig(lr=3e-4, entropy_coef=0.01, batch_size=96, gae_lambda=0.95))
    with pytest.raises(ValueError, match="flat_adan"):
        Trainer5(tmp_path / "no", SEED, learner_options={"flat_adan": True}, **kw)
    assert not (tmp_path / "no" / "trainer" / "ring.json").exists()
    tr = Trainer5(tmp_path / "a", SEED + 4, learner_options=opts, **kw)
    try:
        tr.resume()
        assert tr.live_settings()["learner"]["options"] == {**here, **opts} and learner_options() == here
        assert tr.train_updates(1)["updates"] == 1
        tr.pause()
        st = tr.snapshot()
    finally:
        tr.close()
    assert {len(s) for s in st["optimizer"]["state"].values()} == {3}
    tr = Trainer5(tmp_path / "b", SEED + 5, **kw)
    try:
        assert tr.learner.info["options"] == here
        tr.load(st["weights"], st["optimizer"])
        tr.resume()
        assert tr.train_updates(1)["updates"] == 1 and tr.state()["skipped"] == 0
        tr.pause()
    finally:
        tr.close()
