"""The bridge's match mode, end to end with real Node workers (engine side of U4).

Contract (vespasian/bridge/server.py, mode "match"; engine/src/worker.js mode 'match'):
  BridgeServer(cfg, mode="match", batch_policy=..., scheduler=..., games_per_worker=G)
    batch_policy(msgs) -> list of indices, one per decide frame; called with every decide frame that has
        arrived when the loop runs (so many games share one call)
    scheduler.next_game(worker) -> game spec or None; spec {g, seed, teams: {p1, p2} (packed),
        players: {p1, p2} each 'py' | 'random' | 'maxdamage', botSeeds: {p1, p2}, shuffle: bool}
    scheduler.on_begin(msg), scheduler.on_end(msg)
  srv.run_until(predicate, timeout_s) pumps the loop until predicate() is true (TimeoutError otherwise).
  Decide frames come only for 'py' sides with more than one option and carry rq, obs, opts, actions,
  request; end frames carry reason, result and trace (see tests/phase2/test_trajectory.py).
"""
from __future__ import annotations

import random

import pytest


class Sched:
    def __init__(self, teams, plan):
        self.teams, self.plan, self.ended, self.begun, self.issued = teams, list(plan), [], [], {}
        self.rng = random.Random(3)

    def next_game(self, worker):
        if not self.plan:
            return None
        players = self.plan.pop(0)
        g = f"t{len(self.issued)}"
        i, j = self.rng.sample(range(len(self.teams)), 2)
        spec = {"g": g, "seed": self.rng.getrandbits(32), "teams": {"p1": self.teams[i], "p2": self.teams[j]},
                "players": players, "botSeeds": {"p1": 1, "p2": 2}, "shuffle": True}
        self.issued[g] = spec
        return spec

    def on_begin(self, msg):
        self.begun.append(msg)

    def on_end(self, msg):
        self.ended.append(msg)


class Pol:
    def __init__(self):
        self.calls, self.frames, self.answers, self.rng = [], [], {}, random.Random(9)

    def __call__(self, msgs):
        self.calls.append(len(msgs))
        out = []
        for m in msgs:
            self.frames.append(m)
            a = self.rng.randrange(len(m["actions"]))
            self.answers[(m["g"], m["q"])] = m["actions"][a]
            out.append(a)
        return out


def test_match_mode_plays_scheduled_games_with_batched_answers():
    from vespasian.bridge.server import BridgeServer
    from vespasian.config import run_config
    from vespasian.thin.teams import load_fixed_teams

    teams = [t["packed"] for t in load_fixed_teams()]
    plan = ([{"p1": "py", "p2": "py"}] * 8 + [{"p1": "py", "p2": "random"}] * 4
            + [{"p1": "maxdamage", "p2": "py"}] * 4)
    sched, pol = Sched(teams, plan), Pol()
    srv = BridgeServer(run_config(seed=5), mode="match", batch_policy=pol, scheduler=sched, games_per_worker=2)
    with srv:
        srv.wait_ready()
        srv.go()
        srv.run_until(lambda: len(sched.ended) == 16, timeout_s=240)
    assert len(sched.begun) == 16
    assert all(e["reason"] in ("win", "tie", "turncap") for e in sched.ended)
    assert max(pol.calls) > 1  # decisions from several games answered in one call
    by_game = {}
    for f in pol.frames:
        spec = sched.issued[f["g"]]
        assert spec["players"][f["s"]] == "py"  # only Python sides are asked
        assert len(f["opts"]) == len(f["actions"]) >= 2
        assert isinstance(f["rq"], int) and f["obs"] and f["request"]
        by_game.setdefault(f["g"], []).append(f)
    for e in sched.ended:
        spec = sched.issued[e["g"]]
        trace = e["trace"]
        assert trace and all(t["s"] in ("p1", "p2") for t in trace)
        qs = {f["q"] for f in by_game.get(e["g"], [])}
        for t in trace:
            if t["q"] is not None:
                assert spec["players"][t["s"]] == "py" and t["q"] in qs
                assert t["choice"] == pol.answers[(e["g"], t["q"])]
            elif spec["players"][t["s"]] == "py":
                assert t["forced"] is True
        if spec["players"] == {"p1": "py", "p2": "py"}:
            pre = [f for f in by_game[e["g"]] if f["kind"] == "preview"]
            assert len({f["rq"] for f in pre}) == 1 and {f["s"] for f in pre} == {"p1", "p2"}
