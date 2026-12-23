"""Swapping past versions while games run (crash of the real run, 2026-12-23 13:12, its first five-version league).

The mix keeps 4 past versions loaded and draws a new set every 50 past-version games. With 5 or more versions a set can
leave a version out whose games are still in play. That version must stay loaded until those games end; it does not take
one of the 4 places. Before the fix the trainer raised "4 frozen versions are loaded already" and the run stopped.
"""
from __future__ import annotations

import random
from types import SimpleNamespace

import pytest

from vespasian.league import mix, model_api, versions
from vespasian.verify.thresholds6 import THRESHOLDS as T

MAX = T["6.5"]["max_loaded"]


class FakeActor:
    def __init__(self):
        self.models, self.games = {}, {}

    def set_model(self, k, m):
        self.models[k] = m

    def drop_model(self, k):
        self.models.pop(k, None)


def _owner(monkeypatch, n_versions, seed):
    """The trainer's own _frozen_key on the real mix and the real pool; only the model files and the games are faked."""
    from vespasian.league.trainer5 import Trainer5

    def load_version(path):
        m = SimpleNamespace(path=path, parameters=lambda: [], eval=lambda: None)
        m.to = lambda device: m
        return m, {}

    monkeypatch.setattr(versions, "load_version", load_version)
    o = SimpleNamespace(actor=FakeActor(), frozen=mix.FrozenPool(max_loaded=MAX), mix=mix.OpponentMix(seed=seed),
                        paths={v: f"V{v}.pt" for v in range(n_versions)}, actor_device="cpu")
    for v in range(n_versions):
        o.mix.add_version(v)
    o.key = lambda v: Trainer5._frozen_key(o, v)
    return o


def _play(o, rng, n_games, in_flight, check):
    order = []
    for g in range(n_games):
        while len(o.actor.games) >= in_flight:                      # a random game ends (some last much longer)
            gid = order.pop(rng.randrange(min(len(order), max(1, in_flight // 2))))
            o.actor.games.pop(gid)
        pick = o.mix.next_game()["opponent"]
        sides = {"p1": SimpleNamespace(model="learner")}
        if pick != "self":
            sides["p2"] = SimpleNamespace(model=o.key(pick))
            busy = {r.model for G in o.actor.games.values() for r in G.sides.values()}
            extra = set(o.frozen.keys()) - {f"snap:V{v}" for v in o.mix.loaded}
            assert len(o.frozen.keys()) <= MAX or extra <= busy      # more than 4 only while old games finish
        o.actor.games[g] = SimpleNamespace(sides=sides)
        order.append(g)
        check(o)


def _check(o):
    busy = {r.model for G in o.actor.games.values() for r in G.sides.values()} - {"learner"}
    assert busy <= set(o.actor.models)                              # every game in play can still be answered
    assert set(o.frozen.keys()) == set(o.actor.models)
    wanted = {f"snap:V{v}" for v in o.mix.loaded}
    assert len(wanted) <= MAX


def test_five_versions_with_every_game_still_in_play(monkeypatch):
    """The crash itself: 256 games issued at once, 51 of them against past versions, none finished."""
    for seed in range(20):
        o = _owner(monkeypatch, 5, seed)
        _play(o, random.Random(seed), 256, 256, lambda o: None)
        _check(o)


@pytest.mark.parametrize("n_versions", [1, 4, 5, 6, 12, 40])
def test_many_versions_over_a_long_run(monkeypatch, n_versions):
    most = 0

    def check(o):
        nonlocal most
        most = max(most, len(o.frozen.keys()))
        if o.mix.i % 7 == 0:
            _check(o)
    o = _owner(monkeypatch, n_versions, 11 + n_versions)
    _play(o, random.Random(n_versions), 12_000, 256, check)
    _check(o)
    assert most <= 4 * MAX
    if n_versions > MAX:
        assert most > MAX and o.mix.set_draws > 20                 # the case did occur
    o.actor.games.clear()
    for _ in range(5):
        o.key(o.mix.loaded[0])
    assert len(o.frozen.keys()) <= MAX                               # once the old games end the extra ones are let go


def test_the_four_places_are_still_a_limit(monkeypatch, tmp_path):
    o = _owner(monkeypatch, 6, 1)
    for v in range(MAX):
        o.frozen.load(f"snap:V{v}", "x")
    with pytest.raises(ValueError, match="loaded already"):
        o.frozen.load("snap:V4", "x")


def test_real_games_with_six_versions_swapped_all_the_time(tmp_path):
    """The real engine, actor and learner on tiny models: 6 versions, a new set after every 2 past-version games."""
    from vespasian.league.trainer5 import Trainer5
    from vespasian.train.ppo import PPOConfig

    cfg = model_api.tiny_config()
    # the ring holds 2.5 batches: one waiting batch and 40 games (about 1,000 decisions) that end while training is held
    ppo = PPOConfig(lr=3e-4, entropy_coef=0.01, batch_size=1024, gae_lambda=0.95)
    tr = Trainer5(tmp_path, 7117, model_config=cfg, ppo=ppo, pool="top25", max_in_flight=40, device="cpu",
                  lockstep=True)
    try:
        for v in range(6):
            versions.save_version(tmp_path / f"V{v}.pt", model_api.build(cfg, seed=v), version=v, training_step=0)
            tr.add_opponent(v, tmp_path / f"V{v}.pt")
        tr.mix.redraw_every = 2
        tr.resume()
        most, key_of = 0, tr._frozen_key

        def watched(v):
            nonlocal most
            k = key_of(v)
            most = max(most, len(tr.frozen.keys()))
            return k
        tr._frozen_key = watched
        while tr.mix.past_games < 60:
            tr.train_updates(1)
        tr.pause()
        st = tr.state()
        assert most > MAX and tr.mix.set_draws >= 10
        assert st["discarded"] == 0 and st["feed_counts"]["train_past"] >= 40
        assert st["trajectories_by_kind"]["train_past"] == st["feed_counts"]["train_past"]
    finally:
        tr.close()
