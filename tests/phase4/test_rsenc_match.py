"""Check 4.28d (fast part; the counted run is `verify phase-4 --only 4.28d`): the Rust encoder in match mode, the path
self-play, training and evaluation games use, with the per-game shuffle on.

Contract (engine/src/worker.js, vespasian/bridge/server.py, vespasian/rsenc/frames.py, vespasian/selfplay/actor.py,
vespasian/selfplay/trajectory.py, vespasian/rsenc/match_identity.py):
    BridgeServer(cfg, mode="match", ..., facts={...}, encoder={"rules", "purpose", "echo"})
        each game's teams are shuffled from its seed before the battle (spec shuffle: True), every 'py' side's decision
        with more than one option is encoded in Rust from the shuffled game's observation and arrives as a VESB frame
        {t, w, g, s, q, f, kind, rq, n, hidden} + m["enc"] (echo: also gs, obs4, opts4, facts); a spec may carry
        rules and purpose for its game; trace entries of Python-answered choices carry a (the index sent).
    Actor(Arrays4(), ...) reads those frames (decode, collate; no encoding in Python); the trajectory builder checks
    answers and reads labels from the trace's a; an observation encoder never receives a Rust frame and the other way
    round.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

# Fixed seeds (named so 4.0b's scan of the fast tests finds them)
SEED_MATCH_IDENTITY = 42820
SEED_NO_SHUFFLE = 42821
SEED_MATCH_NO_ECHO = 42822
SEED_SELFPLAY_ARRAYS = 42823


def _facts_mode():
    from vespasian.bench.throughput4 import MANIFEST

    return {"mode": "production" if MANIFEST.exists() else "verify"}


def _one_worker(srv):
    from vespasian.bridge.server import _Slot

    srv.n_workers = 1
    srv.slots = [_Slot(0)]
    return srv


def test_match_mode_arrays_equal_encoder4_with_the_shuffle_on():
    from vespasian.rsenc import match_identity

    r = match_identity.run(150, SEED_MATCH_IDENTITY, workers=1, n_teams=40)
    assert r["passed"], {k: v for k, v in r.items() if k != "encoder"}
    assert r["differing_bytes"] == 0 and r["header_mismatches"] == 0 and r["refusal_mismatches"] == 0
    assert r["open"] > 0 and r["closed"] > 0 and r["training"] > 0 and r["evaluation"] > 0
    assert r["preview_checked"] > 0 and r["preview_order_mismatches"] == 0
    assert r["preview_order_shuffled"] == r["preview_checked"]
    assert r["phase2_fields"] == 0 and r["py_vs_bot_games"] > 0


def test_the_shuffle_check_sees_a_game_played_unshuffled(monkeypatch):
    """Negative control: with the spec's shuffle off, the team-preview order is the unshuffled one and 4.28d fails."""
    from vespasian.rsenc import match_identity

    real = match_identity._Run.next_game

    def no_shuffle(self, worker):
        spec = real(self, worker)
        if spec is not None:
            spec["shuffle"] = False
        return spec

    monkeypatch.setattr(match_identity._Run, "next_game", no_shuffle)
    r = match_identity.run(40, SEED_NO_SHUFFLE, workers=1, n_teams=20)
    assert r["differing_positions"] == 0  # the encoders still agree on what they were given
    assert r["preview_checked"] > 0 and r["preview_order_mismatches"] == r["preview_checked"]
    assert r["preview_order_shuffled"] == 0 and not r["passed"]


class _Sched:
    def __init__(self, teams, seed):
        import random

        self.rng = random.Random(seed)
        self.teams = teams
        self.k = 0
        self.ends = []
        self.frames = []

    def next_game(self, worker):
        if self.k >= 3:
            return None
        self.k += 1
        i, j = self.rng.sample(range(len(self.teams)), 2)
        return {"g": f"ne{self.k}", "seed": self.rng.getrandbits(32), "teams": {"p1": self.teams[i], "p2": self.teams[j]},
                "players": {"p1": "py", "p2": "py"}, "botSeeds": {"p1": 0, "p2": 0}, "shuffle": True}

    def on_begin(self, m):
        pass

    def on_end(self, m):
        self.ends.append(m)

    def __call__(self, msgs):
        self.frames += msgs
        return [self.rng.randrange(int(m["n"])) for m in msgs]


def test_without_echo_match_frames_carry_only_the_arrays():
    from vespasian.bridge.server import BridgeServer
    from vespasian.config import run_config
    from vespasian.encoder import Encoder4
    from vespasian.rsenc import match_identity, wire
    from vespasian.rsenc.frames import Arrays4

    sch = _Sched(match_identity.gen_teams(10, SEED_MATCH_NO_ECHO), SEED_MATCH_NO_ECHO)
    srv = _one_worker(BridgeServer(run_config(seed=SEED_MATCH_NO_ECHO), mode="match", batch_policy=sch, scheduler=sch,
                                   games_per_worker=3, facts=_facts_mode(),
                                   encoder=Arrays4.server_option("closed", "training")))
    with srv:
        srv.wait_ready(600)
        srv.go()
        srv.run_until(lambda: len(sch.ends) >= 3, 1800)
    assert sch.frames and all(e["reason"] in ("win", "tie", "turncap") for e in sch.ends)
    shapes = {k: tuple(v) for k, v in Encoder4().shapes().items()}
    for m in sch.frames:
        for k in ("obs4", "opts4", "facts", "view", "request", "actions", "obs", "opts", "gs"):
            assert k not in m, f"{k} crossed the bridge"
        assert {"t", "w", "g", "s", "q", "kind", "rq", "n", "hidden", "enc"} <= set(m)
        assert {k: tuple(v.shape) for k, v in wire.decode(bytes(m["enc"])).items()} == shapes
    answered = [e for end in sch.ends for e in end["trace"] if e.get("q") is not None]
    assert answered and all(isinstance(e.get("a"), int) for e in answered)
    assert srv.totals()["fact_decisions"] == len(sch.frames)


class _Model:
    """A stand-in for the Phase 5 model: reads one decoded tensor, scores every legal index equally."""

    def __new__(cls):
        import torch

        class M(torch.nn.Module):
            def __init__(self):
                super().__init__()
                self.w = torch.nn.Linear(1, 1)

            def forward(self, b, predict=False):
                B, N = b.opt_mask.shape
                x = b["field_num"].float().reshape(B, -1).sum(-1, keepdim=True)
                return SimpleNamespace(logits=torch.zeros(B, N).masked_fill(~b.opt_mask, float("-inf")),
                                       value=torch.sigmoid(self.w(x)).squeeze(-1))

        return M()


def test_selfplay_actor_plays_training_games_from_rust_frames():
    from vespasian.bridge.server import BridgeServer
    from vespasian.config import run_config
    from vespasian.rsenc import match_identity
    from vespasian.rsenc.frames import Arrays4
    from vespasian.selfplay.actor import Actor, TrainProgram

    teams = match_identity.gen_teams(20, SEED_SELFPLAY_ARRAYS)
    enc = Arrays4()
    actor = Actor(enc, "cpu", SEED_SELFPLAY_ARRAYS)
    actor.set_model("learner", _Model())
    prog = TrainProgram("selfplay", teams, SEED_SELFPLAY_ARRAYS, 1.0, ring=None)
    prog.collect = False  # packing Rust-frame positions for the learner is Phase 5's
    actor.program = prog
    srv = _one_worker(BridgeServer(run_config(seed=SEED_SELFPLAY_ARRAYS), mode="match", batch_policy=actor,
                                   scheduler=actor, games_per_worker=4, facts=_facts_mode(),
                                   encoder=enc.server_option("open", "training")))
    with srv:
        srv.wait_ready(600)
        srv.go()
        srv.run_until(lambda: prog.c["games"] >= 3, 1800)
        prog.active = False
    assert actor.c["encode_errors"] == 0 and actor.c["rows_nonfinite"] == 0 and actor.c["decisions"] > 0
    assert prog.builder.stats["steps"] > 0 and prog.builder.stats["labelled"] > 0  # answers and labels from trace a
    assert prog.c["discarded"] == 0 and actor.sampling["learner_train"] == {"train"}


def test_frames_and_encoders_never_mix():
    from vespasian.model.encoder import Encoder
    from vespasian.rsenc.frames import Arrays4
    from vespasian.selfplay.actor import Actor, SideRole, _Game

    role = SideRole("learner", "train", "learner_train", train=True)
    rust = {"t": "decide", "g": "x", "s": "p1", "q": 1, "rq": 0, "kind": "move", "n": 3, "hidden": False,
            "enc": b"V4EN"}
    obs = {"t": "decide", "g": "x", "s": "p1", "q": 1, "rq": 0, "kind": "move", "obs": {}, "opts": [],
           "actions": ["a", "b"]}
    for enc, m in ((Encoder(), rust), (Arrays4(), obs)):
        a = Actor(enc, "cpu", 1)
        a.games["x"] = _Game(g="x", program=None, sides={"p1": role}, meta={})
        with pytest.raises(RuntimeError, match="never|reached"):
            a([m])
