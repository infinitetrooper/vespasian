"""The side quizzes' labels (vespasian/model5/quiz.py) on games written by hand: real wire blocks whose board is overwritten,
so what is read is what a worker's frame holds. Every expected label below was worked out by hand from the script."""
from __future__ import annotations

import types

import numpy as np
import pytest

from tests.phase5.test_fastbatch5 import craft
from vespasian.encoder import schema as S
from vespasian.model5 import quiz
from vespasian.rsenc import wire
from vespasian.selfplay.actor import _Lite

SCH = S.load()
COL = {(f["tensor"], f["name"]): f["column"] for f in SCH["fields"]}
VOC = SCH["vocabs"]
FIRST = ["", "own:a", "own:b", "opp:a", "opp:b"]


def block(turn, own, opp, weather="", terrain="", trick=0, tail=(0, 0), first=("", "")):
    """own / opp: {name: (state, hp[, seen or (speed, lo, hi)])} in token order."""
    raw = craft(na=1, nj=2)
    rows = wire.check(raw)[2]
    b = bytearray(raw)

    def arr(name):
        shape = tuple(SCH["tensors"][name]["shape"])
        a = np.frombuffer(b, "<u2" if name.endswith("_cat") else "<f4", int(np.prod(shape)), wire.offset(name, rows)).reshape(shape)
        a[:] = 0
        return a

    mc, mn, fc, fn, ht = (arr(n) for n in ("mon_cat", "mon_num", "field_cat", "field_num", "hist_turn_cat"))
    for base, side in ((0, own), (6, opp)):
        for i, (state, hp, *more) in enumerate(side.values()):
            t = base + i
            mc[t, COL["mon_cat", "state"]] = VOC["state"].index(state)
            mn[t, COL["mon_num", "hp_frac"]] = hp
            if base:
                mc[t, COL["mon_cat", "seen"]] = VOC["seen"].index(more[0])
            elif more:
                for k, v in zip(("own_stat_spe", "range_lo_spe", "range_hi_spe"), more[0]):
                    mn[t, COL["mon_num", k]] = v / 400
    fc[0, COL["field_cat", "weather"]] = VOC["weather"].index(weather)
    fc[0, COL["field_cat", "terrain"]] = VOC["terrain"].index(terrain)
    for k, v in (("turn", turn / 150), ("trick_room", trick), ("tailwind_own", tail[0]), ("tailwind_opp", tail[1])):
        fn[0, COL["field_num", k]] = v
    ht[:, COL["hist_turn_cat", "hist_first"]] = [FIRST.index(x) for x in first]
    return bytes(b)


def keys(own, opp):
    return [k for side, mons in (("own", own), ("opp", opp)) for k in [f"{side}:{x}" for x in mons] + [""] * (6 - len(mons))]


class Game:
    def __init__(self, side="p1"):
        self.side, self.lite, self.steps = side, {}, []

    def me(self, kind, *a, foe=None, **kw):
        q = 2 * len(self.steps)
        self.lite[q] = _Lite(self.side, q, 2, keys(a[1], a[2]), block(*a, **kw), None)
        if foe is not None:
            f_own, f_opp = foe
            self.lite[q + 1] = _Lite("p2" if self.side == "p1" else "p1", q, 2, keys(f_own, f_opp), block(a[0], f_own, f_opp), None)
        self.steps.append(types.SimpleNamespace(q=q, rq=q, kind=kind, opp_q=None if foe is None else q + 1))

    def labels(self, names, result):
        got = quiz.labels(names, self.lite, self.steps, self.side, result)
        return {p.name: got[:, p.start:p.stop].tolist() for p in quiz.parts(names)}


P, A, B, N, F, O = "preview", "active", "bench", "not_brought", "fainted", "off_field"
FI, UN = "field", "unseen"
RANGE = (100, 200)


def script():
    """p1's game in five decisions. Turn 1: a is hit for 20%, u for 60%, v faints, it starts to rain. Turn 2: b faints (p1
    sends c: a decision in the middle), u heals, both Trick Room and p2's Tailwind start. Turn 3: c loses 50%, x comes in, u
    faints. The game ends in turn 3 or later."""
    g = Game()
    full = dict.fromkeys("abcdef", (P, 1.0))
    foes = dict.fromkeys("uvwxyz", (P, 1.0, UN))
    # the other player's own six, its order its own: it brought u v w x. Speed bands of 100..200: u 0, v 4, w 2, x 4, y 1, z 3
    spe = {"z": 160, "u": 100, "v": 200, "w": 150, "x": 199, "y": 120}

    def foe(state_of):
        return ({k: (state_of(k), 1.0, (v, *RANGE)) for k, v in spe.items()}, {k: (P, 1.0, UN) for k in "fedcba"})

    later = lambda k: N if k in "yz" else B                                                           # noqa: E731
    g.me("preview", 0, full, foes, foe=foe(lambda k: P))
    g.me("move", 1, {"a": (A, 1.0), "b": (A, 1.0), "c": (B, 1.0), "d": (B, 1.0), "e": (N, 1.0), "f": (N, 1.0)},
         {"u": (A, 1.0, FI), "v": (A, 1.0, FI), "w": (O, 1.0, UN), "x": (O, 1.0, UN), "y": (O, 1.0, UN), "z": (O, 1.0, UN)},
         foe=foe(later))
    # both sides' tokens in another order from here on
    g.me("move", 2, {"b": (A, 1.0), "a": (A, 0.8), "c": (B, 1.0), "d": (B, 1.0), "e": (N, 1.0), "f": (N, 1.0)},
         {"w": (A, 1.0, FI), "u": (A, 0.4, FI), "v": (F, 0.0, FI), "x": (O, 1.0, UN), "y": (O, 1.0, UN), "z": (O, 1.0, UN)},
         weather="raindance", first=("opp:a", ""))
    g.me("switch", 2, {"b": (F, 0.0), "a": (A, 0.8), "c": (B, 1.0), "d": (B, 1.0), "e": (N, 1.0), "f": (N, 1.0)},
         {"w": (A, 1.0, FI), "u": (A, 0.9, FI), "v": (F, 0.0, FI), "x": (O, 1.0, UN), "y": (O, 1.0, UN), "z": (O, 1.0, UN)},
         weather="raindance", trick=1, tail=(0, 1), first=("opp:a", ""))
    g.me("move", 3, {"c": (A, 1.0), "a": (A, 0.8), "b": (F, 0.0), "d": (B, 1.0), "e": (N, 1.0), "f": (N, 1.0)},
         {"w": (A, 1.0, FI), "u": (A, 0.9, FI), "v": (F, 0.0, FI), "x": (O, 1.0, UN), "y": (O, 1.0, UN), "z": (O, 1.0, UN)},
         weather="raindance", trick=1, tail=(0, 1), first=("own:b", "opp:a"), foe=foe(later))
    return g


X = -1


def test_this_turn_when_the_learner_loses_in_the_last_one():
    got = script().labels(["turn"], {"winner": "p2", "draw": False, "turns": 3})
    assert got["turn_hp"] == [
        [X] * 12,                                       # team preview
        [1, 0, 0, 0, X, X, 3, 4, 0, 0, 0, 0],           # a b c d | u v w x y z
        [4, 0, 0, 0, X, X, 0, 0, X, 0, 0, 0],           # b a c d | w u v x: u healed; v is out already
        [X, 0, 0, 0, X, X, 0, 0, X, 0, 0, 0],           # from the middle of turn 2 to the start of 3
        [4, 4, X, 4, X, X, X, X, X, X, X, X]]           # the last turn: all the loser had fell; the winner's losses are not seen
    assert got["turn_first"] == [[X], [2], [1], [X], [X]]
    assert got["turn_field"] == [[0, 0, 0, 0], [1, 0, 0, 0], [0, 0, 1, 1], [0, 0, 0, 0], [X] * 4]


def test_this_turn_when_the_learner_wins_in_the_last_one():
    got = script().labels(["turn"], {"winner": "p1", "draw": False, "turns": 3})
    # y and z stayed at home (the other player's own frame says so), x was never seen and fell all the same
    assert got["turn_hp"][-1] == [X, X, X, X, X, X, 4, 4, X, 4, X, X]


def test_the_rest_of_the_game():
    got = script().labels(["game"], {"winner": "p1", "draw": False, "turns": 3})
    assert got["game_end"] == [
        [0, 1, 0, 0, 0, 0, 1, 1, 1, 1, 0, 0],
        [0, 1, 0, 0, X, X, 1, 1, 1, 1, 0, 0],
        [1, 0, 0, 0, X, X, 1, 1, X, 1, 0, 0],
        [X, 0, 0, 0, X, X, 1, 1, X, 1, 0, 0],
        [0, 0, X, 0, X, X, 1, 1, X, 1, 0, 0]]
    # turns 0 to 2: b and v fell in them; the others at the end of turn 3, which is one too late
    assert got["game_soon"][0] == [0, 1, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0]
    assert got["game_soon"][1:] == got["game_end"][1:]
    assert got["game_margin"] == [[3 + 4]] * 5 and got["game_left"] == [[3], [2], [1], [1], [0]]
    lost = script().labels(["game"], {"winner": "p2", "draw": False, "turns": 9})
    assert lost["game_margin"] == [[-3 + 4]] * 5 and lost["game_left"] == [[4], [4], [4], [4], [4]]
    assert lost["game_end"][-1] == [1, 1, X, 1, X, X, 0, 0, X, 0, 0, 0]
    # the last frame is of turn 3 and the game went on for six more: whether a, c and d fell by the start of turn 6 is not known
    assert lost["game_soon"][-1] == [X, X, X, X, X, X, 0, 0, X, 0, 0, 0]


@pytest.mark.parametrize("result", [{"winner": None, "draw": True, "turns": 3}, None])
def test_a_draw_or_a_turn_cap_settles_nothing(result):
    got = script().labels(["turn", "game"], result)
    assert got["turn_hp"][-1] == [X] * 12 and got["turn_hp"][1] == [1, 0, 0, 0, X, X, 3, 4, 0, 0, 0, 0]
    assert all(v == [X] for v in got["game_margin"] + got["game_left"]) and all(v == [X] * 12 for v in got["game_end"])
    assert got["game_soon"][0] == [0, 1, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0]        # seen in its own frames up to turn 3
    assert got["game_soon"][-1] == [X] * 12


def test_what_is_hidden():
    got = script().labels(["hidden"], {"winner": "p1", "draw": False, "turns": 3})
    # only where the other player's frame of the round is there; brought: only of those not seen yet
    assert got["hidden_brought"] == [[1, 1, 1, 1, 0, 0], [X, X, 1, 1, 0, 0], [X] * 6, [X] * 6, [X, X, X, 1, 0, 0]]
    assert got["hidden_speed"] == [[0, 4, 2, 4, 1, 3], [0, 4, 2, 4, 1, 3], [X] * 6, [X] * 6, [2, 0, X, 4, 1, 3]]


def test_without_the_other_players_frames_only_what_was_seen_is_known():
    g = script()
    g.lite = {q: f for q, f in g.lite.items() if f.side == "p1"}
    for s in g.steps:
        s.opp_q = None
    got = g.labels(["game", "hidden"], {"winner": "p1", "draw": False, "turns": 3})
    assert got["hidden_brought"] == got["hidden_speed"] == [[X] * 6] * 5
    assert got["game_end"][-1] == [0, 0, X, 0, X, X, 1, 1, X, X, X, X]        # (x, y or z: one of them was the fourth)


def test_a_turn_without_a_frame_after_it_has_no_hp_and_no_field():
    g = Game()
    foes = {"u": (A, 1.0, FI), "v": (A, 1.0, FI)}
    g.me("move", 1, {"a": (A, 1.0), "b": (A, 1.0)}, foes)
    g.me("move", 3, {"a": (A, 0.5), "b": (A, 1.0)}, foes, weather="raindance", first=("own:b", "opp:b"))
    g.me("switch", 4, {"a": (F, 0.0), "b": (A, 1.0)}, foes, first=("own:a", "own:b"))
    g.me("move", 5, {"a": (F, 0.0), "b": (A, 1.0)}, foes, first=("opp:a", "own:a"))
    got = g.labels(["turn", "game"], {"winner": "p1", "draw": False, "turns": 9})
    assert got["turn_hp"][0] == got["turn_hp"][1] == [X] * 12 and got["turn_field"][:2] == [[X] * 4] * 2
    assert got["turn_first"] == [[3], [0], [X], [X]]          # turns 1 and 3 from the frames of 3 and 5; never from the middle of 4
    assert got["turn_hp"][2] == [X, 0, X, X, X, X, 0, 0, X, X, X, X]
    assert [r[0] for r in got["game_soon"]] == [X, 1, X, X]   # a fell in turn 3 or 4: within three turns of 3, of 1 not known


def test_the_layout_and_the_names():
    assert [quiz.width([q]) for q in quiz.QUIZZES] == [17, 26, 12] and quiz.check(["hidden", "turn"]) == ("turn", "hidden")
    assert quiz.check(None) == quiz.check([]) == () and quiz.width([]) == 0
    p = quiz.parts(["turn", "game", "hidden"])
    assert [x.start for x in p[1:]] == [x.stop for x in p[:-1]] and p[-1].stop == 55
    for bad in (["turns"], ["turn", "turn"], "turn", 3):
        with pytest.raises(ValueError):
            quiz.check(bad)
