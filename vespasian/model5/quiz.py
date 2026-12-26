"""The side quizzes: optional extra questions the learner answers while it trains (docs/side-quizzes.md). Off by default.
The reward stays win or loss, and an answer never picks a move: the heads exist in the learner only (net.FullNet), and a
model that plays has none.

    QUIZZES                 the quizzes and their parts: {quiz: ((part, where, places, classes), ...)}
        turn     hp       each Pokémon: HP lost by the start of the next turn (none, up to 25%, up to 50%, more, fainted)
                 first    which field position moved first this turn (own a, own b, opp a, opp b)
                 field    did weather, terrain, Trick Room, either side's Tailwind change by then
        game     soon     each Pokémon: fainted by the end of this turn or the two after it
                 end      each Pokémon: fainted before the game ends
                 margin   my Pokémon left minus theirs at the end, -4..+4 as class 0..8
                 left     turns left: 0, 1, 2, 3-4, 5 and more
        hidden   brought  each opponent Pokémon not seen yet: is it one of the four brought
                 speed    each opponent Pokémon: where its true Speed lies in its species' range, five equal bands
        where: "mon" (the 12 Pokémon tokens), "foe" (tokens 7 to 12), "pos" (the position as a whole).
    check(names) -> the names in QUIZZES' order; ValueError for an unknown one or one named twice
    width(names) -> how many labels a step has;  parts(names) -> [Part(quiz, part, where, start, stop, classes)]
    labels(names, lite, steps, side, result) -> int8[steps, width]
        One trajectory. Every label is a class number, or -1: not known, never guessed. lite: q -> selfplay.actor._Lite of
        the game's frames; steps: the trajectory's; result: the end frame's {"winner", "draw", "turns"}.

A Pokémon is followed from step to step, and from the opponent's frame to the learner's, by its token key (tk): the order of
the tokens changes when Pokémon switch.

What a label comes from. The learner's own frames, in order. A frame that starts turn t shows what is true at time t, one in the
middle of it (a replacement) at t + 0.5, and the end of the game is after its last turn. The loser of a game has lost all it
brought. The winner's last losses are not seen: its last frame counts as the end (the approximation of end, margin and
soon). A drawn game and one stopped at the turn cap settle nothing.
Left out (-1), beside what is not known: a Pokémon that fainted already or was left at home, HP at team preview, who moved
first when the turn has been played already (a replacement), and an opponent's Pokémon that the learner has seen or can count
out (brought). A turn whose next start the learner got no frame for (its choice was forced) has no hp and no field label.
"""
from __future__ import annotations

from functools import lru_cache
from typing import NamedTuple

import numpy as np

from vespasian.model5.layout import N_TOKENS

QUIZZES = {
    "turn": (("hp", "mon", 12, 5), ("first", "pos", 1, 4), ("field", "pos", 4, 2)),
    "game": (("soon", "mon", 12, 2), ("end", "mon", 12, 2), ("margin", "pos", 1, 9), ("left", "pos", 1, 5)),
    "hidden": (("brought", "foe", 6, 2), ("speed", "foe", 6, 5)),
}
SOON_TURNS = 3
BROUGHT = 4
BANDS = 5
HALF = N_TOKENS // 2


class Part(NamedTuple):
    quiz: str
    part: str
    where: str
    start: int
    stop: int
    classes: int

    @property
    def name(self) -> str:
        return f"{self.quiz}_{self.part}"


def check(names) -> tuple:
    if names is None:
        return ()
    if isinstance(names, str) or not isinstance(names, (list, tuple)):
        raise ValueError(f"quizzes must be a list of names, got {names!r}")
    unknown = [n for n in names if n not in QUIZZES]
    if unknown:
        raise ValueError(f"unknown quizzes {unknown} (known: {list(QUIZZES)})")
    if len(set(names)) != len(names):
        raise ValueError(f"a quiz named twice: {list(names)}")
    return tuple(n for n in QUIZZES if n in names)


def parts(names) -> list:
    out, at = [], 0
    for quiz in check(names):
        for part, where, places, classes in QUIZZES[quiz]:
            out.append(Part(quiz, part, where, at, at + places, classes))
            at += places
    return out


def width(names) -> int:
    return sum(p.stop - p.start for p in parts(names))


# ---------------------------------------------------------------------------------------------- what a frame shows
@lru_cache(maxsize=1)
def _where() -> dict:
    from vespasian.encoder import schema as S

    sch = S.load()
    col = {(f["tensor"], f["name"]): f["column"] for f in sch["fields"]}
    state, seen = sch["vocabs"]["state"], sch["vocabs"]["seen"]
    return {"col": col, "shape": {k: tuple(t["shape"]) for k, t in sch["tensors"].items()},
            "state": {s: i for i, s in enumerate(state)}, "unseen": seen.index("unseen")}


def _tensor(block, rows, name: str) -> np.ndarray:
    from vespasian.rsenc import wire

    shape = _where()["shape"][name]
    cat = name.endswith("_cat")
    return np.frombuffer(block, "<u2" if cat else "<f4", int(np.prod(shape)), wire.offset(name, rows)).reshape(shape)


class _Seen(NamedTuple):
    """One frame: the board, its tokens in the frame's own order."""
    turn: int
    hp: np.ndarray            # [12]
    state: np.ndarray         # [12]
    seen: np.ndarray          # [12]
    field: np.ndarray         # weather, terrain, Trick Room, own Tailwind, the opponent's
    first: np.ndarray         # the last two turns' first movers, 0 = none


def _see(block) -> _Seen:
    from vespasian.rsenc import wire

    c, rows = _where()["col"], wire.check(block)[2]
    mc, mn = _tensor(block, rows, "mon_cat"), _tensor(block, rows, "mon_num")
    fc, fn = _tensor(block, rows, "field_cat")[0], _tensor(block, rows, "field_num")[0]
    first = _tensor(block, rows, "hist_turn_cat")[:, c["hist_turn_cat", "hist_first"]]
    return _Seen(int(round(float(fn[c["field_num", "turn"]]) * 150)), mn[:, c["mon_num", "hp_frac"]],
                 mc[:, c["mon_cat", "state"]], mc[:, c["mon_cat", "seen"]],
                 np.array([fc[c["field_cat", "weather"]], fc[c["field_cat", "terrain"]],
                           *(fn[c["field_num", k]] > 0 for k in ("trick_room", "tailwind_own", "tailwind_opp"))]), first)


def _speed(block) -> np.ndarray:
    """The six own Pokémon's band of the Speed range, -1 where the frame does not say."""
    from vespasian.rsenc import wire

    c = _where()["col"]
    mn = _tensor(block, wire.check(block)[2], "mon_num")[:HALF].astype(np.float64)
    stat, lo, hi = (mn[:, c["mon_num", k]] for k in ("own_stat_spe", "range_lo_spe", "range_hi_spe"))
    ok = (stat > 0) & (hi > lo) & (stat >= lo - 1e-6) & (stat <= hi + 1e-6)
    band = np.floor((stat - lo) / np.where(hi > lo, hi - lo, 1.0) * BANDS + 1e-6)
    return np.where(ok, np.clip(band, 0, BANDS - 1), -1).astype(np.int64)


# ---------------------------------------------------------------------------------------------- one trajectory
_FLIP = {"own": "opp", "opp": "own"}


def _flip(key: str) -> str:
    side, name = key.split(":", 1)
    return f"{_FLIP[side]}:{name}"


class _Game:
    """A trajectory's frames with every Pokémon in one place: mons 0-5 are the learner's, 6-11 the opponent's."""

    def __init__(self, lite: dict, steps, side: str, result: dict | None):
        st = _where()["state"]
        self.lite, self.steps, self.side = lite, steps, side
        frames = [lite[s.q] for s in steps]
        sees = [_see(f.block) for f in frames]
        m = len(steps)
        self.at: dict = {}                                        # token key -> its place
        for f in frames:
            for i, k in enumerate(f.tk):
                if k and k not in self.at:
                    n = sum(x.startswith(k[:4]) for x in self.at) + (0 if i < HALF else HALF)
                    if n >= (HALF if i < HALF else N_TOKENS):
                        raise ValueError(f"more than {HALF} Pokémon on one side of a game: {sorted(self.at)} and {k}")
                    self.at[k] = n
        self.order = np.array([[self.at[k] if k else -1 for k in f.tk] for f in frames])      # [m, 12]: a token's place
        row, tok = np.nonzero(self.order >= 0)
        place = self.order[row, tok]

        def placed(what, empty, dtype):
            out = np.full((m, N_TOKENS), empty, dtype=dtype)
            out[row, place] = np.stack(what)[row, tok]
            return out

        self.hp = placed([s.hp for s in sees], 0.0, np.float64)
        self.state = placed([s.state for s in sees], 0, np.int64)
        self.unseen = placed([s.seen for s in sees], 0, np.int64) == _where()["unseen"]
        self.field, self.first = np.stack([s.field for s in sees]), np.stack([s.first for s in sees])
        self.turn = np.array([s.turn for s in sees])
        self.middle = np.array([s.kind == "switch" for s in steps])
        self.preview = self.turn == 0
        self.time = self.turn + 0.5 * self.middle
        self.down = self.state == st["fainted"]
        self.here = (self.state != 0) & ~self.down & (self.state != st["not_brought"])       # it can still faint
        self.later = [next((j for j in range(i + 1, m) if self.turn[j] > self.turn[i]), None) for i in range(m)]
        # the result
        settled = bool(result) and not result.get("draw") and result.get("winner") in ("p1", "p2")
        self.won = (result["winner"] == side) if settled else None
        self.last_turn = int(result["turns"]) if settled else None
        self.brought = np.full(N_TOKENS, -1, dtype=np.int64)
        self._bring()
        self.fell = np.full(N_TOKENS, -1, dtype=np.int64)          # fainted at the end: 1, 0 or -1
        if settled:
            self.fell[:] = self.down[-1]
            lost = slice(HALF, N_TOKENS) if self.won else slice(0, HALF)
            self.fell[lost] = np.where(self.down[-1][lost], 1, self.brought[lost])
        self.lost_side = np.zeros(N_TOKENS, dtype=bool)
        if settled:
            self.lost_side[lost] = True

    def _bring(self) -> None:
        """Which Pokémon each side brought: from its own frames after team preview, else from what the learner saw."""
        st = _where()["state"]
        done = np.nonzero(~self.preview)[0]
        if len(done):
            own = self.state[done[-1]][:HALF]
            self.brought[:HALF] = np.where(own == 0, -1, own != st["not_brought"])
        for f in reversed([f for f in self.lite.values() if f.side != self.side]):
            s = _see(f.block)
            if s.turn == 0:
                continue
            for k, x in zip(f.tk[:HALF], s.state[:HALF]):
                if k and (p := self.at.get(_flip(k))) is not None:
                    self.brought[p] = int(x != st["not_brought"])
            return
        there = self.state[-1][HALF:] != 0
        shown = there & ~self.unseen[-1][HALF:] & ~self.preview[-1]
        self.brought[HALF:] = np.where(shown, 1, 0 if shown.sum() >= BROUGHT else -1)

    def tokens(self, by_place: np.ndarray) -> np.ndarray:
        """[m, 12] by place -> in the token order of each step (-1 for an empty token)."""
        got = np.take_along_axis(by_place, np.maximum(self.order, 0), axis=1)
        return np.where(self.order >= 0, got, -1)

    # ---- the quizzes
    def turn_quiz(self) -> list:
        m = len(self.steps)
        hp, first, field = (np.full((m, n), -1, dtype=np.int64) for n in (N_TOKENS, 1, 4))
        for i, j in enumerate(self.later):
            on = self.here[i] & ~self.preview[i]
            if j is None:
                if self.last_turn == self.turn[i]:                  # the game's last turn: the loser lost all it had
                    hp[i, on & self.lost_side & (self.fell == 1)] = 4
                continue
            if self.time[j] == self.turn[i] + 1:
                lost = np.round(self.hp[i] - self.hp[j], 4)
                c = np.where(self.down[j], 4, np.where(lost < 0.01, 0, np.where(lost <= 0.25, 1, np.where(lost <= 0.5, 2, 3))))
                hp[i, on] = c[on]
                new = self.field[i] != self.field[j]
                field[i] = [new[0], new[1], new[2], new[3] or new[4]]
            # who moved first: from a frame that starts one of the two turns after it. (In the middle of a turn the summary
            # may or may not have that turn already: a switch out by a move comes before its end)
            for k in range(j, m):
                back = self.turn[k] - 1 - self.turn[i]
                if back < 2 and not self.middle[k]:
                    if self.first[k][back] and not self.middle[i] and not self.preview[i]:
                        first[i] = self.first[k][back] - 1
                    break
        return [self.tokens(hp), first, field]

    def game_quiz(self) -> list:
        m = len(self.steps)
        soon, margin, left = (np.full((m, n), -1, dtype=np.int64) for n in (N_TOKENS, 1, 1))
        over = np.inf if self.last_turn is None else self.last_turn + 1.0
        for i in range(m):
            by = self.turn[i] + SOON_TURNS                          # the start of the turn after the three
            for p in np.nonzero(self.here[i])[0]:
                j = next((j for j in range(i + 1, m) if self.down[j, p]), None)
                if j is not None:
                    up, down = self.time[j - 1], self.time[j]
                elif self.fell[p] == 0:
                    up = down = np.inf
                else:
                    up, down = self.time[-1], over if self.fell[p] == 1 else np.inf
                soon[i, p] = 1 if down <= by else 0 if up >= by else -1
        end = np.where(self.here, self.fell, -1)
        if self.won is not None:
            if self.won:
                n = int((self.brought[:HALF] == 1).sum() - self.down[-1][:HALF].sum())
            else:
                n = -max(0, BROUGHT - int(self.down[-1][HALF:].sum()))
            if not self.won or (self.brought[:HALF] == 1).any():
                margin[:] = min(4, max(-4, n)) + 4
            rest = np.maximum(self.last_turn - self.turn, 0)
            left[:, 0] = np.where(rest <= 2, rest, np.where(rest <= 4, 3, 4))
        return [self.tokens(soon), self.tokens(end), margin, left]

    def hidden_quiz(self) -> list:
        m = len(self.steps)
        brought, speed = (np.full((m, N_TOKENS), -1, dtype=np.int64) for _ in range(2))
        for i, s in enumerate(self.steps):
            op = self.lite.get(s.opp_q) if s.opp_q is not None else None
            if op is None:
                continue
            if self.unseen[i].sum() > HALF - BROUGHT:               # (four seen: the others stayed at home)
                brought[i, self.unseen[i]] = self.brought[self.unseen[i]]
            for k, band in zip(op.tk[:HALF], _speed(op.block)):
                if k and (p := self.at.get(_flip(k))) is not None and not self.down[i, p]:
                    speed[i, p] = band
        return [self.tokens(brought)[:, HALF:], self.tokens(speed)[:, HALF:]]


def labels(names, lite: dict, steps, side: str, result: dict | None) -> np.ndarray:
    names = check(names)
    g = _Game(lite, steps, side, result)
    made = [x for quiz in names for x in getattr(g, f"{quiz}_quiz")()]
    out = np.concatenate(made, axis=1).astype(np.int8)
    for p in parts(names):
        if out[:, p.start:p.stop].max(initial=-1) >= p.classes or out[:, p.start:p.stop].min(initial=0) < -1:
            raise ValueError(f"a {p.name} label outside -1..{p.classes - 1}")
    return out


__all__ = ["QUIZZES", "Part", "check", "parts", "width", "labels"]
