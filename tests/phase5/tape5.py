"""A tape of the self-play actor for the Phase 5 fast tests: every call the bridge made on it in a short real self-play
(one worker, the tiny full model, a past version in half of the games), and a replay of it through a new Actor.

    record(seed, games=5) -> Tape
    replay(tape, **switches) -> Replay   the same calls on a new Actor with the same seeds and weights; a switch is an
                                         attribute of Actor, or keep_tables (net.KEEP_TABLES)
"""
from __future__ import annotations

import contextlib
import dataclasses

from vespasian.league import model_api
from vespasian.model5 import net

PAST = "snap:V0"


class ListRing:
    def __init__(self):
        self.records = []

    def put(self, payload, n, wait=None):
        self.records.append((bytes(payload), int(n)))
        return True


class _Snapshots:
    def pick(self):
        return PAST.split(":")[1]


@dataclasses.dataclass
class Tape:
    seed: int
    events: list


@dataclasses.dataclass
class Replay:
    actor: object
    program: object
    answers: list          # one per decision, in the order answered
    records: list          # (game, side, q, action, log-prob, value, entropy) of every decision
    ring: list             # (record bytes, decisions)


def models(seed):
    cfg = model_api.tiny_config()
    return {"learner": model_api.build(cfg, seed=seed), PAST: model_api.build(cfg, seed=seed + 1)}


def new_actor(seed, program, **switches):
    from vespasian.selfplay.actor import Actor

    a = Actor(model_api.play_encoder(), "cpu", seed)
    for k, m in models(seed).items():
        a.set_model(k, m)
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


def self_play(seed, games, actor_of, games_per_worker=8):
    """Real self-play on one worker until `games` games are over -> (actor, program, server)."""
    from vespasian.bridge.server import BridgeServer
    from vespasian.config import run_config
    from vespasian.rsenc import match_identity
    from vespasian.selfplay.actor import TrainProgram

    prog = TrainProgram("selfplay", match_identity.gen_teams(12, seed), seed, 0.95, ListRing(), snapshot_share=0.5,
                        snapshots=_Snapshots())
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


def record(seed, games=5) -> Tape:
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
        a = new_actor(seed, prog)
        a.__class__ = Recorder
        return a

    self_play(seed, games, make)
    return Tape(seed, events)


@contextlib.contextmanager
def keeping_tables(on):
    was, net.KEEP_TABLES = net.KEEP_TABLES, bool(on)
    try:
        yield
    finally:
        net.KEEP_TABLES = was


def replay(tape, keep_tables=True, **switches) -> Replay:
    from vespasian.selfplay.actor import SideRole, TrainProgram

    ring, queue, records, answers = ListRing(), [], [], []

    class Program(TrainProgram):
        def next_game(self):
            return queue.pop(0)

    prog = Program("selfplay", [], tape.seed, 0.95, ring)
    a = new_actor(tape.seed, prog, **switches)
    keep = a._record

    def rec(G, m, role, pos, act, lp, v, ent):
        records.append((G.g, m["s"], int(m["q"]), act, lp, v, ent))
        return keep(G, m, role, pos, act, lp, v, ent)

    a._record = rec
    with keeping_tables(keep_tables):
        for kind, *ev in tape.events:
            if kind == "game":
                sides, meta, track = ev
                queue.append(({"seed": 0}, {s: SideRole(**r) for s, r in sides.items()}, dict(meta), track))
                a.next_game(0)
            elif kind == "decide":
                answers.extend(a([dict(m) for m in ev[0]]))
            else:
                a.on_end(ev[0])
    return Replay(a, prog, answers, records, ring.records)
