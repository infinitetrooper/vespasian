"""A tape of the self-play actor for the Phase 5 fast tests: every call the bridge made on it in a short real self-play
(one worker, the tiny full model, a past version in half of the games), and a replay of it through a new Actor.

    record(seed, games=5, past=1) -> Tape    past: how many past versions are loaded (0: every game is against itself)
    replay(tape, **switches) -> Replay   the same calls on a new Actor with the same seeds and weights; a switch is an
                                         attribute of Actor, keep_tables (net.KEEP_TABLES), merge_inputs / lean_play (net's),
                                         or from_blocks / fast_end (frames.FROM_BLOCKS / FAST_END); batches=True also
                                         keeps every model input; gpu=True: the GPU's path through the actor and the model,
                                         on the CPU ("learner": only for the actor's own device, not a past_device)
"""
from __future__ import annotations

import contextlib
import dataclasses

from vespasian.league import model_api
from vespasian.model5 import frames, net

PAST = "snap:V0"


class ListRing:
    def __init__(self):
        self.records = []

    def put(self, payload, n, wait=None):
        self.records.append((bytes(payload), int(n)))
        return True


class _Snapshots:
    """The past versions in turn: V0, V1, ..."""

    def __init__(self, past=1):
        self.past, self.i = past, -1

    def pick(self):
        self.i += 1
        return f"V{self.i % self.past}"


@dataclasses.dataclass
class Tape:
    seed: int
    events: list
    past: int = 1


@dataclasses.dataclass
class Replay:
    actor: object
    program: object
    answers: list          # one per decision, in the order answered
    records: list          # (game, side, q, action, log-prob, value, entropy) of every decision
    ring: list             # (record bytes, decisions)
    batches: list = dataclasses.field(default_factory=list)    # per forward pass: {tensor: (dtype, shape, bytes)}


def models(seed):
    cfg = model_api.tiny_config()
    return {"learner": model_api.build(cfg, seed=seed), PAST: model_api.build(cfg, seed=seed + 1)}


def new_actor(seed, program, past=1, **switches):
    from vespasian.selfplay.actor import Actor

    a = Actor(model_api.play_encoder(), "cpu", seed)
    for k, m in models(seed).items():
        a.set_model(k, m)
    for v in range(1, past):
        a.set_model(f"snap:V{v}", model_api.build(model_api.tiny_config(), seed=seed + 1 + v))
    for k, v in switches.items():
        assert hasattr(a, k), k
        setattr(a, k, v)
    a.program = program
    return a


def one_worker(srv):
    from vespasian.bridge.server import _Slot

    srv.n_workers = 1
    srv.slots = [_Slot(0)]
    return srv


def self_play(seed, games, actor_of, games_per_worker=8, past=1):
    """Real self-play on one worker until `games` games are over -> (actor, program, server)."""
    from vespasian.bridge.server import BridgeServer
    from vespasian.config import run_config
    from vespasian.rsenc import match_identity
    from vespasian.selfplay.actor import TrainProgram

    prog = TrainProgram("selfplay", match_identity.gen_teams(12, seed), seed, 0.95, ListRing(),
                        snapshot_share=0.5 if past else 0.0, snapshots=_Snapshots(past) if past else None)
    actor = actor_of(prog)
    srv = one_worker(BridgeServer(run_config(seed=seed), mode="match", batch_policy=actor, scheduler=actor,
                                  games_per_worker=games_per_worker, **model_api.bridge_options("training")))
    with srv:
        srv.wait_ready(600)
        srv.go()
        srv.run_until(lambda: prog.c["games"] >= games, 600)
        prog.active = False
        srv.run_until(lambda: not prog.in_flight, 600)
    return actor, prog, srv


def record(seed, games=5, past=1) -> Tape:
    from vespasian.selfplay.actor import Actor

    events = []

    class Recorder(Actor):
        def next_game(self, worker):
            spec = super().next_game(worker)
            if spec is not None:
                G = self.games[spec["g"]]
                events.append(("game", {s: dataclasses.asdict(r) for s, r in G.sides.items()}, dict(G.meta), G.track))
            return spec

        def __call__(self, msgs):
            events.append(("decide", [dict(m) for m in msgs]))
            return super().__call__(msgs)

        def on_end(self, msg):
            events.append(("end", msg))
            return super().on_end(msg)

    def make(prog):
        a = new_actor(seed, prog, past)
        a.__class__ = Recorder
        return a

    self_play(seed, games, make, past=past)
    return Tape(seed, events, past)


@contextlib.contextmanager
def keeping_tables(on):
    was, net.KEEP_TABLES = net.KEEP_TABLES, bool(on)
    try:
        yield
    finally:
        net.KEEP_TABLES = was


@contextlib.contextmanager
def merging(merge_inputs, lean_play, gpu):
    from vespasian.bench.step_ops import as_on_a_gpu

    was = net.MERGE_INPUTS, net.LEAN_PLAY
    net.MERGE_INPUTS, net.LEAN_PLAY = bool(merge_inputs), bool(lean_play)
    try:
        with as_on_a_gpu() if gpu else contextlib.nullcontext():
            yield
    finally:
        net.MERGE_INPUTS, net.LEAN_PLAY = was


def as_if_on_a_gpu(actor):
    """The actor takes its GPU's path; "cpu:0" stands for the GPU, so that a past_device ("cpu") is another device."""
    import torch

    actor.device = torch.device("cpu", 0)
    actor._gpu = lambda device: device.index is not None
    return actor


@contextlib.contextmanager
def reading_blocks(from_blocks, fast_end):
    was = frames.FROM_BLOCKS, frames.FAST_END
    frames.FROM_BLOCKS, frames.FAST_END = bool(from_blocks), bool(fast_end)
    try:
        yield
    finally:
        frames.FROM_BLOCKS, frames.FAST_END = was


def _bytes_of(batch) -> dict:
    return {k: (str(v.dtype), tuple(v.shape), v.contiguous().numpy().tobytes()) for k, v in batch.items()
            if hasattr(v, "dtype")}


def replay(tape, keep_tables=True, from_blocks=True, fast_end=True, batches=False, merge_inputs=True, lean_play=True,
           gpu=False, **switches) -> Replay:
    from vespasian.selfplay.actor import SideRole, TrainProgram

    ring, queue, records, answers, inputs = ListRing(), [], [], [], []

    class Program(TrainProgram):
        def next_game(self):
            return queue.pop(0)

    prog = Program("selfplay", [], tape.seed, 0.95, ring)
    a = new_actor(tape.seed, prog, tape.past, **switches)
    if gpu:
        as_if_on_a_gpu(a)
    keep, make = a._record, a._batch

    def batch_of(positions, key="learner"):
        b, mask = make(positions, key)
        inputs.append(dict(_bytes_of(b), **{"the real mask": _bytes_of({"m": mask})["m"]}))
        return b, mask

    def rec(G, m, role, pos, act, lp, v, ent):
        records.append((G.g, m["s"], int(m["q"]), act, lp, v, ent))
        return keep(G, m, role, pos, act, lp, v, ent)

    a._record = rec
    if batches:
        a._batch = batch_of
    with keeping_tables(keep_tables), reading_blocks(from_blocks, fast_end), merging(merge_inputs, lean_play, gpu):
        for kind, *ev in tape.events:
            if kind == "game":
                sides, meta, track = ev
                queue.append(({"seed": 0}, {s: SideRole(**r) for s, r in sides.items()}, dict(meta), track))
                a.next_game(0)
            elif kind == "decide":
                answers.extend(a([dict(m) for m in ev[0]]))
            else:
                a.on_end(ev[0])
    return Replay(a, prog, answers, records, ring.records, inputs)
