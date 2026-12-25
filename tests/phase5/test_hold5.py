"""Holding rows for larger batches (vespasian/selfplay/actor.py options hold_rows / hold_ms and min_rows / min_ms;
vespasian/bridge/server.py: an answer of None holds the frame). Off by default.

What must hold: a row waits only in a training game of a program that still issues games, at most to its time limit; it is
decoded once, computed once by the weights loaded when it is answered, sampled and recorded once; with holding off nothing
changes (test_actor_tape5.py). The clock is the test's own.
"""
from __future__ import annotations

from collections import Counter
from types import SimpleNamespace

import pytest
import torch

from tests.phase5 import tape5
from vespasian.model.sampling import full_probs, trimmed
from vespasian.selfplay.actor import Actor, SideRole, TrainProgram, check_options

SEED = 51701
LEARNER = SideRole("learner", "train", "learner_train", train=True)
FROZEN = SideRole(tape5.PAST, "trimmed", "snapshot")


@pytest.fixture(scope="module")
def frames():
    """Real decide frames of one short self-play."""
    t = tape5.record(SEED, games=3)
    return [m for e in t.events if e[0] == "decide" for m in e[1] if int(m["n"]) > 2]


class Desk:
    """An actor with a clock of its own and one game per frame; pass_() is one pass of the bridge."""

    def __init__(self, frames, program=None, meta=None, track=False, **options):
        self.issue, self.q, self.roles = [], 0, {}
        desk = self

        class Program(TrainProgram):
            def next_game(self):
                return desk.issue.pop(0)

        self.program = program or Program("selfplay", [], SEED, 0.95, tape5.ListRing())
        if program is not None:
            program.next_game = lambda: desk.issue.pop(0)
        self.actor = tape5.new_actor(SEED, self.program, **check_options(options))
        self.now = 100.0
        self.actor.clock = lambda: self.now
        self.frames, self.meta, self.track = frames, meta or {"type": "snapshot", "purpose": "train"}, track
        self.waiting, self.answered, self.records, self.decoded = [], {}, [], Counter()
        position, record = self.actor.enc.position, self.actor._record

        def pos(m):
            self.decoded[m["q"]] += 1
            return position(m)

        def rec(G, m, role, p, a, lp, v, ent):
            self.records.append((m["q"], a, lp, v, p))
            return record(G, m, role, p, a, lp, v, ent)

        self.actor.enc.position, self.actor._record = pos, rec

    def frame(self, role, src=None):
        self.issue.append(({"seed": 0}, {"p1": role}, dict(self.meta), self.track))
        g = self.actor.next_game(0)["g"]
        self.q += 1
        self.roles[self.q] = role
        return dict(src or self.frames[self.q % len(self.frames)], g=g, s="p1", q=self.q)

    def pass_(self, *new, ms=0.0):
        self.now += ms / 1000.0
        offer = self.waiting + list(new)
        got = self.actor(offer)
        for m, a in zip(offer, got):
            if a is not None:
                assert m["q"] not in self.answered and 0 <= a < m["n"]
                self.answered[m["q"]] = a
        self.waiting = [m for m, a in zip(offer, got) if a is None]
        return [m["q"] for m, a in zip(offer, got) if a is not None]


# ------------------------------------------------------------------------------------------------ past versions' rows
def test_a_past_versions_rows_wait_for_the_count(frames):
    d = Desk(frames, hold_rows=3, hold_ms=100.0)
    a, b, c = (d.frame(FROZEN) for _ in range(3))
    me = d.frame(LEARNER)
    assert d.pass_(a, me) == [me["q"]]                          # the learner's rows never wait
    assert d.pass_(b, ms=10) == []
    assert d.actor.c["decisions"] == 1 and d.actor.c["forward_passes"] == 1
    assert d.pass_(c, ms=10) == [a["q"], b["q"], c["q"]]        # in the order they came, in one forward pass
    c_ = d.actor.c
    assert c_["forward_passes"] == 2 and c_["decisions"] == 4
    assert (c_["held"], c_["released_full"], c_["released_late"]) == (3, 3, 0)
    assert set(d.decoded.values()) == {1} and len(d.records) == 4


def test_a_past_versions_rows_wait_no_longer_than_the_limit(frames):
    d = Desk(frames, hold_rows=9, hold_ms=100.0)
    a, b = d.frame(FROZEN), d.frame(FROZEN)
    assert d.pass_(a) == [] and d.pass_(b, ms=99) == [] and d.pass_(ms=0.5) == []
    assert d.pass_(ms=0.5) == [a["q"], b["q"]]                  # the oldest row's limit lets them all go
    assert d.actor.c["released_late"] == 2 and d.actor.c["released_full"] == 0


def test_each_past_version_waits_on_its_own(frames):
    d = Desk(frames, hold_rows=2, hold_ms=100.0)
    d.actor.set_model("snap:V9", d.actor.models[tape5.PAST])
    other = SideRole("snap:V9", "trimmed", "snapshot")
    a, x, b = d.frame(FROZEN), d.frame(other), d.frame(FROZEN)
    assert d.pass_(a, x) == []
    assert d.pass_(b, ms=60) == [a["q"], b["q"]]
    assert d.pass_(ms=39) == [] and d.pass_(ms=1) == [x["q"]]


# ------------------------------------------------------------------------------------------------ every row
def test_all_rows_wait_for_a_large_batch_or_the_limit(frames):
    d = Desk(frames, min_rows=4, min_ms=50.0)
    first = [d.frame(LEARNER), d.frame(FROZEN)]
    assert d.pass_(*first) == [] and d.actor.c["forward_passes"] == 0 and d.actor.c["decisions"] == 0
    more = [d.frame(LEARNER), d.frame(LEARNER)]
    assert d.pass_(*more, ms=10) == [m["q"] for m in first + more]
    late = d.frame(LEARNER)
    assert d.pass_(late) == [] and d.pass_(ms=49) == [] and d.pass_(ms=1) == [late["q"]]
    assert d.actor.c["held"] == 4 and set(d.decoded.values()) == {1}


# ------------------------------------------------------------------------------------------------ who never waits
@pytest.mark.parametrize("options", [{"hold_rows": 9, "hold_ms": 1e6}, {"min_rows": 99, "min_ms": 1e6}])
def test_a_draining_program_lets_every_row_go_at_once(frames, options):
    d = Desk(frames, **options)
    a = d.frame(FROZEN)
    assert d.pass_(a) == []
    d.program.active = False                                    # pause()
    b = d.frame(FROZEN)
    assert d.pass_(b) == [a["q"], b["q"]]


@pytest.mark.parametrize("options", [{"hold_rows": 9, "hold_ms": 1e6}, {"min_rows": 99, "min_ms": 1e6}])
@pytest.mark.parametrize("kind", ["match", "holdout"])
def test_evaluation_and_holdout_rows_never_wait(frames, options, kind):
    from vespasian.selfplay.actor import HoldoutProgram, MatchProgram

    prog = MatchProgram([], []) if kind == "match" else HoldoutProgram(tape5.PAST, 10, [], SEED)
    d = Desk(frames, program=prog, meta={"purpose": "eval"}, **options)
    prog.active = True                                          # even if such a program said so
    m = d.frame(SideRole(tape5.PAST, "trimmed", "eval"))
    assert d.pass_(m) == [m["q"]] and d.actor.c["held"] == 0


# ------------------------------------------------------------------------------------------------ what is recorded
@pytest.mark.parametrize("options", [{"hold_rows": 5, "hold_ms": 100.0}, {"min_rows": 7, "min_ms": 100.0}])
def test_the_record_is_what_the_model_loaded_at_the_answer_gives_alone(frames, options):
    d = Desk(frames, **options)
    roles = [FROZEN, LEARNER, FROZEN, FROZEN]
    asked = 0
    for k in range(12):
        new = [d.frame(roles[(k + j) % 4]) for j in range(1 + k % 3)]
        asked += len(new)
        n = len(d.records)
        d.pass_(*new, ms=30)
        for q, a, lp, v, pos in d.records[n:]:
            with torch.no_grad():
                o = d.actor.models[d.roles[q].model](d.actor.enc.collate([pos]), predict=False)
            p = full_probs(o.logits)[0]
            assert abs(float(p[a].log()) - lp) <= 1e-5 and abs(float(o.value[0]) - v) <= 1e-6
        if k == 5:                                              # new weights while rows wait
            assert d.waiting
            for key, m in tape5.models(SEED + 50).items():
                d.actor.models[key].load_state_dict(m.state_dict())
    d.pass_(ms=1000)
    assert not d.waiting and len(d.answered) == len(d.records) == asked == d.actor.c["decisions"]
    assert d.actor.c["held"] > 0


def test_held_rows_keep_the_sampling_rule(frames):
    """A held past version samples trimmed [C4]: the favourite's under-5% options never, the others at their odds."""
    d = Desk(frames, hold_rows=100, hold_ms=1e6)
    src = max(frames, key=lambda m: int(m["n"]))
    seen = Counter()
    for _ in range(30):
        assert d.pass_(*[d.frame(FROZEN, src) for _ in range(50)]) == []
        got = d.pass_(*[d.frame(FROZEN, src) for _ in range(50)])
        assert len(got) == 100
        seen.update(d.answered[q] for q in got)
    with torch.no_grad():
        o = d.actor.models[tape5.PAST](d.actor.enc.collate([d.actor.enc.position(dict(src, q=0))]), predict=False)
    p = trimmed(full_probs(o.logits))[0]
    N = 3000
    assert sum(seen.values()) == N
    for i, x in enumerate(p.tolist()):
        assert abs(seen[i] - N * x) <= 5 * (N * x * (1 - x)) ** 0.5 + 1e-9, i


# ------------------------------------------------------------------------------------------------ the options
@pytest.mark.parametrize("bad", [{"hold_row": 3}, {"hold_rows": 3}, {"hold_ms": 5.0}, {"min_rows": 3, "min_ms": 0},
                                 {"hold_rows": -1, "hold_ms": 1.0}, {"hold_rows": 2.5, "hold_ms": 1.0},
                                 {"hold_rows": 2, "hold_ms": float("inf")}, {"hold_rows": True, "hold_ms": 1.0},
                                 {"inference": 1}, {"past_device": "mps"}, {"past_device": True}, {"one_copy": 1}, {"hold_rows": 2, "hold_ms": 1.0, "min_rows": 2, "min_ms": 1.0}])
def test_wrong_options_are_refused(bad):
    with pytest.raises(ValueError, match="actor option"):
        check_options(bad)


def test_holding_is_off_by_default():
    assert (Actor.hold_rows, Actor.hold_ms, Actor.min_rows, Actor.min_ms) == (0, 0.0, 0, 0.0)
    assert check_options(None) == {} and Actor.inference is True and Actor.vector is True and Actor.past_device is None


# ------------------------------------------------------------------------------------------------ the bridge
class _Policy:
    def __init__(self):
        self.script, self.seen = [], []

    def __call__(self, msgs):
        self.seen.append([m["q"] for m in msgs])
        return self.script.pop(0)


def _bridge(policy):
    from vespasian.bridge.server import BridgeServer
    from vespasian.config import run_config

    return BridgeServer(run_config(seed=1), mode="match", batch_policy=policy, scheduler=SimpleNamespace())


def _conn():
    return SimpleNamespace(closed=False, out=bytearray(), slot=None)


def _sent(conn):
    from vespasian.bridge.protocol import FrameDecoder

    out, conn.out = FrameDecoder().feed(bytes(conn.out)), bytearray()
    return [(m["q"], m["a"]) for m in out]


def test_the_bridge_offers_a_held_frame_again_first_and_answers_it_once():
    p = _Policy()
    s, c = _bridge(p), _conn()
    msg = lambda q: (c, {"t": "decide", "w": 0, "g": "g", "s": "p1", "q": q})      # noqa: E731
    s._decides = [msg(1), msg(2), msg(3)]
    p.script = [[None, 5, None], [7, None, 8], [9]]
    s._answer_batch()
    assert _sent(c) == [(2, 5)] and s.c["replies"] == 1 and s.batch_sizes == [1] and s.held == 2
    s._decides.append(msg(4))                                   # a newer frame
    s._answer_batch()
    assert p.seen[1] == [1, 3, 4] and _sent(c) == [(1, 7), (4, 8)] and s.c["replies"] == 3
    s._answer_batch()
    assert p.seen[2] == [3] and _sent(c) == [(3, 9)]
    s._answer_batch()                                           # nothing waits: the policy is not called
    assert len(p.seen) == 3 and s.c["replies"] == 4 and s.batch_sizes == [1, 2, 1] and s.held == 3


def test_the_bridge_drops_a_held_frame_whose_worker_is_gone():
    p = _Policy()
    s, c, gone = _bridge(p), _conn(), _conn()
    s._decides = [(gone, {"w": 1, "g": "a", "s": "p1", "q": 1}), (c, {"w": 0, "g": "b", "s": "p1", "q": 1})]
    gone.closed = True
    p.script = [[None, None], [3]]
    s._answer_batch()
    assert s.batch_sizes == [] and s.held == 1
    s._answer_batch()
    assert p.seen[1] == [1] and _sent(c) == [(1, 3)] and not gone.out


def test_the_bridge_drops_a_held_frame_whose_game_has_ended():
    """A game can end while one player's row is held: the engine fails on the other player's answer, or the worker gives
    the game up as lost. The actor has forgotten that game, so its frame must not be offered again."""
    p = _Policy()
    s, c = _bridge(p), _conn()
    ended = []
    s.scheduler.on_end = lambda m: ended.append(m["g"])
    c.slot = s.slots[0]
    s._decides = [(c, {"w": 0, "g": g, "s": "p1", "q": q}) for q, g in ((1, "a"), (2, "b"))]
    p.script = [[None, None], [3]]
    s._answer_batch()
    s._handle(c, {"t": "end", "w": 0, "g": "a", "reason": "crash", "result": None})
    assert ended == ["a"] and [m["g"] for _, m in s._decides] == ["b"]
    s._answer_batch()
    assert p.seen[1] == [2] and _sent(c) == [(2, 3)]


@pytest.mark.parametrize("options", [{"hold_rows": 6, "hold_ms": 80.0}, {"min_rows": 12, "min_ms": 30.0}])
def test_real_games_finish_with_holding_on_and_a_killed_worker(options):
    """Real self-play: every decision answered exactly once (the trajectory builder and the engine refuse anything else),
    the games of a worker killed while its frames wait are discarded, and the drain at the end is quick."""
    killed = []

    def make(prog):
        a = tape5.new_actor(SEED, prog, **options)
        call = Actor.__call__

        class Killing(Actor):
            def __call__(self, msgs):
                got = call(self, msgs)
                if not killed and prog.c["games"] >= 2 and None in got:
                    killed.append(srv_of[0].kill_worker(0))
                return got

        a.__class__ = Killing
        return a

    srv_of = []
    one = tape5.one_worker

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(tape5, "one_worker", lambda s: srv_of.append(one(s)) or s)
        actor, prog, srv = tape5.self_play(SEED, 6, make)
    assert killed and srv.c["deaths"] == 1 and prog.c["discarded"] >= 1
    assert prog.c["games"] >= 6 and not actor.games and not srv._decides
    assert actor.c["held"] > 0 and srv.held > 0 and srv.c["bad_seq"] == 0
    assert srv.c["replies"] <= actor.c["decisions"] == sum(srv.batch_sizes)
