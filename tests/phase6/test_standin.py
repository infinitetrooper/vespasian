"""The stand-in trainer (vespasian/league/standin.py): loop.py's Trainer protocol on Phase 2's pieces, until Phase 5's
trainer is merged. One short real-engine test: it trains one small update from league training games (generated top-25
teams, training seeds only), pauses (the bridge stops), and its weights, optimiser state and state survive a restart.
"""
from __future__ import annotations

import pytest
import torch

from vespasian.league import model_api, schedule, versions

SEED = 6061


def test_list_ring_hands_out_whole_trajectories():
    from vespasian.league.standin import _ListRing

    r = _ListRing()
    for k in (3, 4, 5):
        r.put(b"x" * k, k)
    assert r.backlog() == 12
    got = r.get(5)                     # whole trajectories until at least 5 decisions
    assert [n for _, n in got] == [3, 4] and r.backlog() == 5


def test_standin_trains_pauses_and_restores(tmp_path):
    from vespasian.league.standin import StandinTrainer
    from vespasian.train.ppo import PPOConfig

    ppo = PPOConfig(lr=3e-4, entropy_coef=0.01, batch_size=48, gae_lambda=0.95)
    tr = StandinTrainer(tmp_path, SEED, ppo=ppo, pool="top25", max_in_flight=1)
    try:
        start = tr.snapshot()
        m0 = model_api.build(model_api.tiny_config(), seed=0)
        m0.load_state_dict(start["weights"])
        versions.save_version(tmp_path / "V0.pt", m0, version=0, training_step=0, optimizer_state=start["optimizer"])
        tr.add_opponent(0, tmp_path / "V0.pt")
        assert tr.paused
        with pytest.raises(RuntimeError):
            tr.train_updates(1)
        tr.resume()
        r = tr.train_updates(1)
        tr.pause()
        assert r["updates"] == 1 and r["games"] >= 1
        assert tr.paused and tr.srv is None
        st = tr.state()
        assert set(st["feed_counts"]) <= {"train_self", "train_past"} and sum(st["feed_counts"].values()) >= 1
        assert st["schedule_seeds_in_training"] == 0 and st["training_seeds_checked"] >= 3
        assert all(not schedule.is_schedule_seed(s) for s in tr.teams)          # every team seed a training seed
        snap = tr.snapshot()
        assert model_api.weights_sha256(snap["weights"]) != model_api.weights_sha256(start["weights"])
        tr.set_hparams(1.5e-4, 0.005)
        assert tr.trainer.cfg.lr == 1.5e-4 and tr.trainer.cfg.entropy_coef == 0.005
        assert all(g["lr"] == 1.5e-4 for g in tr.trainer.opt.param_groups)
        tr2 = StandinTrainer(tmp_path / "again", SEED + 1, ppo=ppo, pool="top25")
        tr2.load(snap["weights"], snap["optimizer"])
        tr2.restore(st)
        assert model_api.weights_sha256(tr2.model) == model_api.weights_sha256(snap["weights"])
        assert tr2.state()["mix"] == st["mix"] and tr2.updates == 1
        s1 = tr.trainer.opt.state_dict()["state"]
        s2 = tr2.trainer.opt.state_dict()["state"]
        assert all(torch.equal(s1[k]["exp_avg"].cpu(), s2[k]["exp_avg"].cpu()) for k in s1)
    finally:
        tr.close()
