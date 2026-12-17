"""The Rust-frame path end to end on one real match-mode worker (checks 5.1i and 5.13 at small counts; the counted
run is `verify phase-5 --only 5.13`). Written before the code.

Contract:
  engine/src/worker.js, match mode with the encoder: every decide head also carries tk (vespasian/model5/layout.py
      TOKEN_KEYS): the 12 token keys of the deciding player's observation, equal to vespasian.model5.opp.token_keys
      (obs4) of the observation the encoder was given (echo shows it).
  vespasian/model5/frames.py
      Frames5()   an arrays encoder (arrays = True) built on vespasian.rsenc.frames.Arrays4:
          .position(m) -> decoded arrays with .n, .kind, .tk, .block (the frame's bytes, kept for the ring)
          .opp_part(me_m, op_m) -> opponent arrays (vespasian.model5.opp.opp_arrays of op_m's arrays, op_m's tk,
                                   me_m's tk, op_m's n)
          .collate(positions) -> Batch5 (vespasian.model5.batch.collate5)          [part A's collate; after the merge]
          .pack(steps...) -> bytes (vespasian.model5.pack.pack5)
  vespasian/selfplay/actor.py with Frames5: for training games the opponent arrays of every round are built from the
      two sides' Rust frames (no NotImplementedError any more), and TrainProgram writes pack5 records to the ring.
"""
from __future__ import annotations

from collections import defaultdict

import numpy as np

SEED_TK = 51302
SEED_RING = 51303


def _facts_mode():
    from vespasian.bench.throughput4 import MANIFEST

    return {"mode": "production" if MANIFEST.exists() else "verify"}


def _one_worker(srv):
    from vespasian.bridge.server import _Slot

    srv.n_workers = 1
    srv.slots = [_Slot(0)]
    return srv


class _Sched:
    def __init__(self, teams, seed, games=3, rules="open"):
        import random

        self.rng = random.Random(seed)
        self.teams, self.games, self.rules = teams, games, rules
        self.k = 0
        self.ends, self.frames = [], []

    def next_game(self, worker):
        if self.k >= self.games:
            return None
        self.k += 1
        i, j = self.rng.sample(range(len(self.teams)), 2)
        return {"g": f"tk{self.k}", "seed": self.rng.getrandbits(32), "teams": {"p1": self.teams[i], "p2": self.teams[j]},
                "players": {"p1": "py", "p2": "py"}, "botSeeds": {"p1": 0, "p2": 0}, "shuffle": True,
                "rules": "closed" if self.k % 2 == 0 else "open"}

    def on_begin(self, m):
        pass

    def on_end(self, m):
        self.ends.append(m)

    def __call__(self, msgs):
        self.frames += msgs
        return [self.rng.randrange(int(m["n"])) for m in msgs]


def test_decide_heads_carry_the_token_keys_and_the_opponent_arrays_match_the_answer_key():
    from vespasian.bridge.server import BridgeServer
    from vespasian.config import run_config
    from vespasian.model5.layout import TOKEN_KEYS
    from vespasian.model5.opp import opp_arrays, token_keys
    from vespasian.rsenc import match_identity, wire

    sch = _Sched(match_identity.gen_teams(12, SEED_TK), SEED_TK)
    srv = _one_worker(BridgeServer(run_config(seed=SEED_TK), mode="match", batch_policy=sch, scheduler=sch,
                                   games_per_worker=3, facts=_facts_mode(),
                                   encoder={"rules": "open", "purpose": "training", "echo": True}))
    with srv:
        srv.wait_ready(600)
        srv.go()
        srv.run_until(lambda: len(sch.ends) >= 3, 1800)
    assert sch.frames
    for m in sch.frames:
        assert TOKEN_KEYS in m and m[TOKEN_KEYS] == token_keys(m["obs4"]), (m["g"], m["q"])
    by_round = defaultdict(dict)
    for m in sch.frames:
        by_round[(m["g"], m["rq"])][m["s"]] = m
    pairs = 0
    for sides in by_round.values():
        if len(sides) != 2:
            continue
        for me, op in ((sides["p1"], sides["p2"]), (sides["p2"], sides["p1"])):
            got = opp_arrays(wire.decode(bytes(op["enc"])), op[TOKEN_KEYS], me[TOKEN_KEYS], int(op["n"]))
            want = opp_arrays(wire.decode(bytes(op["enc"])), token_keys(op["obs4"]), token_keys(me["obs4"]),
                              int(op["n"]))
            for k in want:
                assert np.array_equal(np.asarray(got[k]), np.asarray(want[k])), k
            pairs += 1
    assert pairs > 0


def test_selfplay_writes_rust_frame_trajectories_to_the_ring():
    """After the merge (needs part A's collate5): learner-vs-learner games on Rust frames fill the ring with pack5
    records whose labels lie inside the opponent's options and whose actions inside the learner's."""
    import multiprocessing as mp
    from types import SimpleNamespace

    import torch

    from vespasian.bridge.server import BridgeServer
    from vespasian.config import run_config
    from vespasian.model5.frames import Frames5
    from vespasian.model5.pack import unpack5
    from vespasian.rsenc import match_identity
    from vespasian.selfplay.actor import Actor, TrainProgram
    from vespasian.selfplay.ring import Ring

    class M(torch.nn.Module):
        def __init__(self):
            super().__init__()
            self.w = torch.nn.Linear(1, 1)

        def forward(self, b, predict=False):
            B, N = b["opt_mask"].shape
            x = b["field_num"].float().reshape(B, -1).sum(-1, keepdim=True)
            return SimpleNamespace(logits=torch.zeros(B, N).masked_fill(~b["opt_mask"], float("-inf")),
                                   value=torch.sigmoid(self.w(x)).squeeze(-1), pred_logits=None)

    teams = match_identity.gen_teams(16, SEED_RING)
    enc = Frames5()
    actor = Actor(enc, "cpu", SEED_RING)
    actor.set_model("learner", M())
    ring = Ring.create(64 << 20, mp.get_context("spawn"))
    try:
        prog = TrainProgram("selfplay", teams, SEED_RING, 0.95, ring=ring)
        actor.program = prog
        srv = _one_worker(BridgeServer(run_config(seed=SEED_RING), mode="match", batch_policy=actor, scheduler=actor,
                                       games_per_worker=3, facts=_facts_mode(),
                                       encoder=enc.server_option("open", "training")))
        with srv:
            srv.wait_ready(600)
            srv.go()
            srv.run_until(lambda: prog.c["games"] >= 2, 1800)
            prog.active = False
        assert prog.c["trajectories"] > 0 and prog.c["tainted"] == 0
        samples = [s for payload, _n in ring.get(10**9) for s in unpack5(payload)]
        assert samples
        labelled = 0
        for arr, o, action, *_rest, lab, _ent in samples:
            assert 0 <= action < arr.n
            if lab >= 0:
                labelled += 1
                assert lab < int(o["o_n"])
        assert labelled > 0
    finally:
        ring.close()
        ring.unlink()


SEED_STEPS = 51304


def test_end_frames_count_engine_steps_when_asked():
    """5.12b/c's worker half: with worker config countSteps (BridgeServer(..., count_steps=True)) and one game at a
    time, every end frame carries `steps` (Battle.prototype.commitChoices calls the worker process made during that game
    (decisions.md "Phase 5 B: what an engine step is": play goes through Battle.choose, which never calls makeChoices),
    on any Battle object, so a copied battle stepped forward would count too), `copies` (Battle objects made during
    the game other than the game's own: constructor calls, Battle.fromJSON, Battle.prototype.toJSON calls) and `record`
    (the game record engine/src/replay.js takes). engine/tools/steps5.js (part C) replays a record and counts the same
    way; that comparison is tests/phase5/test_onepass5.py's."""
    from vespasian.bridge.server import BridgeServer
    from vespasian.config import run_config
    from vespasian.rsenc import match_identity

    sch = _Sched(match_identity.gen_teams(6, SEED_STEPS), SEED_STEPS, games=2)
    srv = _one_worker(BridgeServer(run_config(seed=SEED_STEPS), mode="match", batch_policy=sch, scheduler=sch,
                                   games_per_worker=1, facts=_facts_mode(), count_steps=True,
                                   encoder={"rules": "open", "purpose": "training", "echo": False}))
    with srv:
        srv.wait_ready(600)
        srv.go()
        srv.run_until(lambda: len(sch.ends) >= 2, 1800)
    for e in sch.ends:
        assert isinstance(e.get("steps"), int) and e["steps"] > 0
        assert e.get("copies") == 0
        assert isinstance(e.get("record"), dict) and e["record"]["choices"]
