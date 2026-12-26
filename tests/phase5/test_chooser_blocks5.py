"""The move chooser reading wire blocks without decoding them (vespasian/model5/frames.py): FROM_BLOCKS (a position stays
its block, a batch is made from the blocks in one pass) and FAST_END (a finished game's ring records are made from the
blocks, vespasian/model5/fastend.py). Written before the code.

What must hold, against the way before them: the same model inputs byte for byte, the same answers, log-probs, win chances
and entropies, the same generators, byte-identical ring records for whole games with 0, 1 and 4 past versions loaded; and
whatever is wrong with a frame, a count, a token key or a label ends the same way: answered at random and tainted, or
refused with the same error and the same words.
"""
from __future__ import annotations

import random
import types

import numpy as np
import pytest
import torch

from tests.phase5 import tape5
from tests.phase5.test_fastbatch5 import _bad_blocks, _bad_counts, _put, craft
from vespasian.model5 import fastbatch, fastend, frames
from vespasian.model5.frames import BlockPosition, Frames5
from vespasian.model5.layout import PHASE4_TENSORS
from vespasian.model5.opp import OppMapError
from vespasian.model5.pack import PackError
from vespasian.rsenc import wire
from vespasian.selfplay.actor import _Lite

SEED = 52001
BEFORE = {"from_blocks": False, "fast_end": False}
PAST = (0, 1, 4)


@pytest.fixture(scope="module", params=PAST)
def tape(request):
    return tape5.record(SEED + request.param, games=4 if request.param < 4 else 10, past=request.param)


@pytest.fixture(scope="module")
def before(tape):
    return tape5.replay(tape, batches=True, **BEFORE)


def same(new, old):
    assert new.answers == old.answers
    assert new.records == old.records                      # action, log-prob, win chance and entropy: every bit
    assert new.ring == old.ring                            # every byte the learner gets
    assert new.batches == old.batches                      # every tensor's dtype, shape and bytes
    assert torch.equal(new.actor.gen.get_state(), old.actor.gen.get_state())
    assert new.actor.rng.getstate() == old.actor.rng.getstate()
    assert new.program.c == old.program.c and new.actor.passes == old.actor.passes
    timed = ("infer_s", "encode_s")
    assert {k: v for k, v in new.actor.c.items() if k not in timed} == {k: v for k, v in old.actor.c.items() if k not in timed}


# ------------------------------------------------------------------------------------------------ whole games
def test_the_tape_holds_what_the_tests_need(tape, before):
    c = before.program.c
    assert len(before.records) > 80 and len(before.ring) == c["trajectories"] >= 4 and not c["tainted"]
    assert set(before.actor.passes) == {"learner", *(f"snap:V{v}" for v in range(tape.past))}
    sizes = {b["n"][1][0] for b in before.batches}
    assert min(sizes) <= 2 and max(sizes) >= 5


@pytest.mark.parametrize("on", [{"from_blocks": True}, {"fast_end": True}, {"from_blocks": True, "fast_end": True}])
def test_nothing_changes(tape, before, on):
    same(tape5.replay(tape, batches=True, **dict(BEFORE, **on)), before)


def test_the_new_way_is_the_one_taken(tape, before, monkeypatch):
    """No block is decoded and no game goes the old way (or the tests above would compare the old way with itself)."""
    made = []

    def count(module, name):
        real = getattr(module, name)

        def spy(*a, **k):
            made.append((name, (got := real(*a, **k)) is not None))
            return got
        monkeypatch.setattr(module, name, spy)

    count(fastbatch, "batch_from_blocks")
    count(fastend, "record_from_blocks")
    decodes = []
    real = wire.decode
    monkeypatch.setattr(wire, "decode", lambda b: decodes.append(1) or real(b))
    same(tape5.replay(tape, batches=True), before)
    assert made.count(("record_from_blocks", True)) == len(before.ring) and all(ok for _, ok in made)
    big = sum(b["n"][1][0] >= frames.MIN_BLOCKS for b in before.batches)
    assert made.count(("batch_from_blocks", True)) == big > 0
    assert len(decodes) == sum(b["n"][1][0] for b in before.batches if b["n"][1][0] < frames.MIN_BLOCKS)


def test_a_waiting_game_keeps_no_decoded_arrays(tape):
    open_games = tape5.Tape(tape.seed, [e for e in tape.events if e[0] != "end"], tape.past)
    a = tape5.replay(open_games).actor
    kept = [x for G in a.games.values() for x in G.lite.values()]
    assert kept and all(type(x.slim) is BlockPosition and x.slim._arrays is None for x in kept)


# ------------------------------------------------------------------------------------------------ frames gone wrong
def _broken(tape, k, how):
    """The tape with every k-th decide frame changed by how(frame), without the game ends."""
    out, i = [], 0
    for kind, *ev in tape.events:
        if kind == "decide":
            msgs = []
            for m in ev[0]:
                i += 1
                msgs.append(dict(how(dict(m), i)) if i % k == 0 else m)
            ev = [msgs]
        if kind != "end":
            out.append((kind, *ev))
    return tape5.Tape(tape.seed, out, tape.past)


def _spoil(m, i):
    """Every way a frame is refused on arrival, in turn."""
    b = m["enc"]
    ways = [lambda: m.pop("tk"), lambda: m.update(tk=m["tk"][:11]), lambda: m.update(tk=tuple(m["tk"])),
            lambda: m.update(enc=b""), lambda: m.update(enc=b[:39]), lambda: m.update(enc=b[:-1]),
            lambda: m.update(enc=b + b"\0"), lambda: m.update(enc=b"X" + b[1:]), lambda: m.update(enc=_put(b, 4, "<H", 9)),
            lambda: m.update(enc=_put(b, 8, "B", b[8] ^ 1)), lambda: m.update(enc=_put(b, 16, "B", 2)),
            lambda: m.update(enc=_put(b, 17, "B", 99)), lambda: m.update(enc=_put(b, 30, "B", 9))]
    ways[(i // 5) % len(ways)]()
    return m


def test_a_refused_frame_is_answered_at_random_the_same_way_and_its_game_is_not_trained_on(tape):
    bad = _broken(tape, 5, _spoil)
    old = tape5.replay(bad, batches=True, **BEFORE)
    new = tape5.replay(bad, batches=True)
    same(new, old)
    assert old.actor.c["encode_errors"] == sum(len(e[1]) for e in bad.events if e[0] == "decide") // 5 > 12
    taint = [{g: G.tainted for g, G in r.actor.games.items()} for r in (old, new)]
    assert taint[0] == taint[1] and any(taint[0].values())
    # now with the game ends: their traces told what this run answered
    said = {(g, q): a for g, _s, q, a, *_ in old.records}
    ends = []
    for e in tape.events:
        if e[0] == "end":
            m = dict(e[1], trace=[dict(t, a=said[str(e[1]["g"]), int(t["q"])]) if t.get("q") is not None else t
                                  for t in e[1]["trace"]])
            e = ("end", m)
        ends.append(e)
    whole = tape5.Tape(tape.seed, [b if b[0] == "decide" else e for b, e in _zip_ends(bad.events, ends)], tape.past)
    old, new = tape5.replay(whole, batches=True, **BEFORE), tape5.replay(whole, batches=True)
    same(new, old)
    assert old.program.c["tainted"] > 0


def _zip_ends(bad, whole):
    """(the changed event, the event) in the whole tape's order; an end has no changed one."""
    it = iter(bad)
    return [(("end",) if e[0] == "end" else next(it), e) for e in whole]


@pytest.mark.parametrize("by", [-1, 1])
def test_a_wrong_legal_count_stops_the_run_with_the_same_words(tape, by):
    bad = _broken(tape, 7, lambda m, i: dict(m, n=int(m["n"]) + by))
    said = []
    for sw in (BEFORE, {}):
        with pytest.raises(ValueError, match="legal count") as e:
            tape5.replay(bad, **sw)
        said.append((type(e.value), str(e.value)))
    assert said[0] == said[1]


# ------------------------------------------------------------------------------------------------ one position
def _frame(block, n, tk=None, **kw):
    return dict({"g": "g0", "q": 3, "s": "p1", "tk": tk or [""] * 12, "enc": block, "n": n, "kind": "x"}, **kw)


def _positions(m, monkeypatch):
    got = []
    for on in (False, True):
        monkeypatch.setattr(frames, "FROM_BLOCKS", on)
        try:
            got.append(Frames5().position(dict(m)))
        except Exception as e:                                         # noqa: BLE001 - compared below
            got.append(e)
    return got


def _same_position(old, new):
    if isinstance(old, Exception):
        assert type(new) is type(old) and str(new) == str(old), (old, new)
        return
    assert type(new) is BlockPosition and type(old) is wire.Arrays
    for k in ("n", "tk", "block", "kind", "hidden", "dropped_illusion", "counts"):
        assert getattr(new, k) == getattr(old, k) and type(getattr(new, k)) is type(getattr(old, k)), k
    assert set(new) == set(old) == set(PHASE4_TENSORS) and len(new) == len(old)
    for k, v in old.items():
        assert k in new and new[k].dtype == v.dtype and new[k].shape == v.shape and new[k].tobytes() == v.tobytes(), k


def test_a_position_reads_as_the_decoded_one(real_rows, real_closed_rows, monkeypatch):
    for r in (real_rows + real_closed_rows)[::5]:
        _same_position(*_positions(_frame(r["block"], r["n"]), monkeypatch))
        _same_position(*_positions(_frame(bytearray(r["block"]), str(r["n"])), monkeypatch))


@pytest.mark.parametrize("name", [*_bad_blocks(), *_bad_counts()])
def test_a_bad_block_is_refused_on_arrival_with_the_same_words(name, monkeypatch):
    s, _ = {**_bad_blocks(), **_bad_counts()}[name]
    old, new = _positions(_frame(s[0], s[1]), monkeypatch)
    assert isinstance(old, wire.WireError) == (name in _bad_blocks())
    _same_position(old, new)


def test_every_header_byte_and_every_missing_part(monkeypatch):
    ok = craft(na=2, nb=3, nf=4, nj=5)
    seen = set()
    for at in range(wire.HEADER_LEN):
        for v in (0, 1, 2, 3, 27, 255, ok[at] ^ 1):
            old, new = _positions(_frame(_put(ok, at, "B", v), 5), monkeypatch)
            _same_position(old, new)
            seen.add(isinstance(old, Exception))
    assert seen == {True, False}
    for m in ({"enc": ok, "n": 5}, _frame(ok, 5, tk=["a"] * 11), _frame(ok, 5, tk=("a",) * 12), _frame(ok, None),
              {k: v for k, v in _frame(ok, 5).items() if k != "enc"}, {k: v for k, v in _frame(ok, 5).items() if k != "n"},
              _frame(None, 5), _frame("text", 5)):
        old, new = _positions(m, monkeypatch)
        assert isinstance(old, Exception)
        _same_position(old, new)


def test_batches_of_every_kind(real_rows, monkeypatch):
    """Small and large, mixed with decoded positions, and with opponent entries: as collate5 makes them."""
    rows = [r for r in real_rows if r["n"] > 1]
    rng = random.Random(SEED)
    for size in (1, 2, 3, 5, 17, 60):
        pick = [_frame(r["block"], r["n"]) for r in rng.choices(rows, k=size)]
        out = []
        for on in (False, True):
            monkeypatch.setattr(frames, "FROM_BLOCKS", on)
            e = Frames5()
            ps = [e.position(m) for m in pick]
            out.append([e.collate(ps), e.collate(ps, opp=[None] * size)])
            if on:
                monkeypatch.setattr(frames, "FROM_BLOCKS", False)
                out[-1][0] = e.collate(ps[:1] + [e.position(m) for m in pick[1:]])      # one block position among decoded
                assert all(p._arrays is None for p in ps)
        for a, b in zip(*out):
            assert list(a) == list(b) and tape5._bytes_of(a) == tape5._bytes_of(b) and type(a) is type(b)


# ------------------------------------------------------------------------------------------------ one record
FLIP = {"own": "opp", "opp": "own"}


def _view(op_tk, rng):
    """The other player's keys for the same game, in an order of its own."""
    mine, theirs = ([f"{FLIP[k[:3]]}{k[3:]}" for k in part if k] for part in (op_tk[6:], op_tk[:6]))
    rng.shuffle(mine)
    rng.shuffle(theirs)
    return mine + [""] * (6 - len(mine)) + theirs + [""] * (6 - len(theirs))


def _trajectory(pairs, rng):
    """(lite, steps, entropies, reward, lambda) of a game of these ((my block, n, tk), (their block, n, tk) or None)."""
    from vespasian.selfplay.trajectory import Step, Trajectory

    lite, steps, ent = {}, [], {}
    for i, (me, foe) in enumerate(pairs):
        q, oq = 2 * i, 2 * i + 1
        for at, side, x in ((q, "p1", me), (oq, "p2", foe)):
            if x is None:
                continue
            block, n, tk = x
            pos = Frames5().position(_frame(block, n, tk))
            lite[at] = _Lite(side=side, rq=i, n=n, tk=pos.tk, block=pos.block, slim=Frames5().slim(pos))
        ent[q] = rng.random()
        steps.append(Step(q=q, rq=i, action=rng.randrange(max(1, me[1])), logp=-rng.random(), value=rng.random(),
                          opp_label=-1 if foe is None else rng.randrange(max(1, foe[1])), opp_q=None if foe is None else oq))
    return lite, Trajectory("g0", "p1", rng.choice((0.0, 0.5, 1.0)), steps), ent


def _written(lite, traj, ent, lam=0.95):
    """What TrainProgram._write_arrays puts into the ring for it, or the error."""
    from vespasian.selfplay.actor import TrainProgram, _Game

    ring = tape5.ListRing()
    p = TrainProgram("selfplay", [], 0, lam, ring)
    p.audit = []
    G = _Game(g="g0", program=p, sides={}, meta={}, lite=lite, ent=ent, enc=Frames5())
    try:
        p._write_arrays(G, [traj])
    except Exception as e:                                             # noqa: BLE001 - compared below
        return type(e), str(e)
    return ring.records, p.audit, p.c


def _both(pairs, monkeypatch, change=None, seed=SEED, lam=0.95):
    """The two ways' results for the same trajectory; -> (old, new, the fast way took it)"""
    got, took = [], []
    real = fastend.record_from_blocks
    with monkeypatch.context() as mp:
        mp.setattr(fastend, "record_from_blocks", lambda *a, **k: took.append(r := real(*a, **k)) or r)
        for on in (False, True):
            mp.setattr(frames, "FROM_BLOCKS", on)
            mp.setattr(frames, "FAST_END", on)
            lite, traj, ent = _trajectory(pairs, random.Random(seed))
            if change:
                change(lite, traj, ent)
            got.append(_written(lite, traj, ent, lam))
    assert len(took) == 1
    return got[0], got[1], took[0] is not None


def _keys(rows):
    from vespasian.model5.opp import token_keys

    return [(r["block"], r["n"], token_keys(r["obs4"])) for r in rows if r["n"] > 1]


@pytest.fixture(scope="module")
def pairs(real_rows, real_closed_rows):
    """Real positions as opponents of real positions whose keys are the other view of the same game."""
    rng = random.Random(SEED + 1)
    foes = _keys(real_rows) + _keys(real_closed_rows)
    assert {wire._HEAD.unpack_from(f[0])[7] > 0 for f in foes} == {True, False}       # previews and turns
    return [((rng.choice(foes)[:2] + (_view(f[2], rng),)), f) for f in foes]


def test_records_of_real_positions(pairs, monkeypatch):
    rng = random.Random(SEED + 2)
    cases = [pairs, pairs[:1], [(pairs[0][0], None)], [(a, None) for a, _ in pairs[:4]]]
    cases += [[(a, b if rng.random() < 0.8 else None) for a, b in rng.choices(pairs, k=rng.randrange(1, 40))]
              for _ in range(30)]
    for i, c in enumerate(cases):
        old, new, fast = _both(c, monkeypatch, seed=i, lam=(0.0, 0.8, 0.95, 1.0)[i % 4])
        assert fast and isinstance(old[0], list) and len(old[0]) == 1 and old == new, i


def _crafted(tokens, seed, kind="turn", **kw):
    """A block whose token references are all `tokens`' (random), the rest random."""
    lim = wire._plan()["limits"]
    rng = np.random.default_rng(seed)
    kw = dict(dict(na=int(rng.integers(0, lim["slot"] + 1)), nb=int(rng.integers(0, lim["slot"] + 1)),
                   nf=int(rng.integers(0, 50)), nj=0 if kind == "preview" else int(rng.integers(1, 60)),
                   npv=int(rng.integers(1, lim["preview"] + 1)) if kind == "preview" else 0), **kw)
    b = bytearray(craft(seed=seed, **kw))
    from vespasian.model5.opp import _shapes

    s = kw["na"] + kw["nb"]
    cat = np.frombuffer(b, "<u2", s * 9, len(b) - 22 * s).reshape(s, 9)
    cat[:, _shapes()["token_cols"]] = rng.choice(tokens, (s, 3))
    pv = np.frombuffer(b, "<u2", kw["npv"] * 4, len(b) - 22 * s - 8 * kw["npv"])
    pv[:] = rng.choice(tokens, len(pv))
    return bytes(b), kw["nj"] + kw["npv"]


def test_crafted_opponents(monkeypatch):
    """Every number of options, any bits in the floats and unused columns, empty tokens never referenced."""
    rng = random.Random(SEED + 3)
    tk = [f"own:a{i}" for i in range(6)] + [f"opp:b{i}" for i in range(4)] + ["", ""]
    good = list(range(11))
    shapes = [dict(na=0, nb=0), dict(na=26, nb=26), dict(na=0, nb=1), dict(na=1, nb=0), dict(nj=676), dict(nj=1), {}, {}]
    foes = [(*_crafted(good, i, **kw), tk) for i, kw in enumerate(shapes)]
    foes += [(*_crafted([1, 2, 3, 4, 5, 6], 50 + i, "preview", **kw), tk)
             for i, kw in enumerate((dict(npv=1), dict(npv=90, na=0, nb=0), {}))]
    pairs = [((f[0], f[1], _view(tk, rng)), f) for f in foes]
    old, new, fast = _both(pairs, monkeypatch)
    assert fast and isinstance(old[0], list) and old == new
    for i, p in enumerate(pairs):
        old, new, fast = _both([p], monkeypatch, seed=i)
        assert fast and isinstance(old[0], list) and old == new, i


def test_what_the_old_way_refuses_is_refused_with_the_same_words(pairs, monkeypatch):
    rng = random.Random(SEED + 4)
    tk = [f"own:a{i}" for i in range(6)] + [f"opp:b{i}" for i in range(4)] + ["", ""]
    me_tk = _view(tk, rng)

    def foe(tokens, seed=1, **kw):
        f = (*_crafted(tokens, seed, na=5, nb=4, **kw), tk)
        return [((f[0], f[1], me_tk), f)]

    def keys(which, new):
        def change(lite, traj, ent):
            lite[which].tk = new
        return change

    def step(**kw):
        return lambda lite, traj, ent: [setattr(traj.steps[-1], k, v) for k, v in kw.items()]

    def entropy(x):
        return lambda lite, traj, ent: ent.update({traj.steps[-1].q: x})

    P = pairs[:3]
    nan, inf = float("nan"), float("inf")
    cases = {
        "a token without a key": (foe([11, 12]), None, OppMapError),
        "a preview token without a key": (foe([12], kind="preview"), None, OppMapError),
        "a reference past the tokens": (foe([13]), None, OppMapError), "a large reference": (foe([65535]), None, OppMapError),
        "a key the learner does not see": (P, keys(0, ["own:x"] + [""] * 5 + ["opp:y"] + [""] * 5), OppMapError),
        "11 keys": (P, keys(1, ["own:x"] * 11), OppMapError), "a key of the wrong side": (P, keys(1, ["opp:x"] * 12), OppMapError),
        "a key that is no string": (P, keys(1, [3] * 12), OppMapError), "keys that are no list": (P, keys(1, "x" * 12), OppMapError),
        "two equal keys": (P, keys(0, ["own:x"] * 6 + ["opp:y"] * 6), OppMapError),
        "a label past the options": (P, step(opp_label=5000), PackError), "a negative label": (P, step(opp_label=-1), PackError),
        "a label without an opponent": (P, step(opp_q=None, opp_label=2), None),
        "an action past the options": (P, step(action=5000), PackError), "a negative action": (P, step(action=-1), PackError),
        "a log-prob that is no number": (P, step(logp=nan), PackError), "an infinite value": (P, step(value=inf), PackError),
        "an entropy that is no number": (P, entropy(nan), PackError), "a value too large for float32": (P, step(value=1e300), PackError),
        "an unknown reward": (P, lambda lite, traj, ent: setattr(traj, "reward", 0.7), ValueError),
        "no frame of the opponent": (P, lambda lite, traj, ent: lite.pop(3), RuntimeError),
        "no frame of its own": (P, lambda lite, traj, ent: lite.pop(2), RuntimeError),
        "another round": (P, lambda lite, traj, ent: setattr(lite[3], "rq", 9), RuntimeError),
        "its own side's frame": (P, lambda lite, traj, ent: setattr(lite[3], "side", "p1"), RuntimeError),
        "a missing entropy": (P, lambda lite, traj, ent: ent.pop(2), KeyError),
        "preview rows that name nothing": (foe([0], kind="preview"), None, None),
    }
    for name, (ps, change, error) in cases.items():
        old, new, _ = _both(ps, monkeypatch, change)
        assert old == new, (name, old, new)
        assert (old[0] is error) if error else isinstance(old[0], list), (name, old)
    old, new, _ = _both(P, monkeypatch, lam=1.5)
    assert old == new and old[0] is ValueError


def test_two_errors_of_a_trajectory_the_first_is_told(pairs, monkeypatch):
    def change(lite, traj, ent):
        lite[3].tk = ["own:x"] * 11
        lite.pop(4)
    old, new, _ = _both(pairs[:4], monkeypatch, change)
    assert old == new and old[0] is OppMapError


def test_the_advantages_are_gaes_to_the_last_bit():
    from vespasian.train.ppo import gae

    rng = random.Random(SEED + 5)
    for i in range(400):
        v = [rng.random() if i % 3 else rng.choice((0.0, 1.0, 0.5, 1e-300, 1 - 2 ** -53, rng.random())) for _ in range(rng.randrange(1, 60))]
        lam, r = rng.choice((0.0, 0.5, 0.8, 0.95, 1.0, rng.random())), rng.choice((0.0, 0.5, 1.0))
        a, b = gae(v, r, lam)
        assert np.array(fastend.advantages(v, r, lam)).tobytes() == np.array([a.tolist(), b.tolist()]).tobytes()
    assert fastend.advantages([0.5], 0.7, 0.95) is None and fastend.advantages([0.5], 1.0, 1.5) is None
    assert fastend.advantages([0.5], float("nan"), 0.95) is None and fastend.advantages([0.5], 1.0, float("nan")) is None


def test_they_are_on():
    assert frames.FROM_BLOCKS is True and frames.FAST_END is True
    assert isinstance(fastend, types.ModuleType)


def test_the_timing_tool_compares_before_it_times(tmp_path, monkeypatch, capsys):
    from vespasian.bench import chooser_parts as T

    assert T.main(["--games", "4", "--rounds", "1", "--save", str(tmp_path / "g"), "--out", str(tmp_path / "r.json")]) == 0
    assert "game end" in capsys.readouterr().out and (tmp_path / "r.json").exists()
    monkeypatch.setattr(fastend, "advantages", lambda v, r, lam: ([0.0] * len(v), [0.0] * len(v)))
    assert T.main(["--load", str(tmp_path / "g"), "--rounds", "1"]) == 1
    assert "differ" in capsys.readouterr().err
    assert frames.FROM_BLOCKS is frames.FAST_END is True
