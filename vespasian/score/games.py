"""Games between two models on V3's Rust side, with the first one's guesses and win estimates measured as they are played.

    load(path)                      a model file (.pt of league/versions.py, or a published .safetensors)
    listed(first, last, seed, closed)   the games of team pairs first to last - 1: V2's held-out teams, both games of a pair with the
                                    teams swapped, every second two pairs with closed sheets (closed False: none)
    match(a, b, first, last, seed=, closed=, reference=)
                                    -> [game, measure.COLUMNS], a's side. Every model plays trimmed, as in every evaluation game. reference: a third
                                    model that judges the same positions. What comes back doesn't depend on which pairs are played together
    loop(games, answer)             plays them all: answer(batch) gives the choices; -> {id: winner's side, or None}
    passed(model, blocks, ns, opp)  -> (scores, win estimates, scores of the opponent's options)
    trimmed(scores)                 the chances a model draws from
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import numpy as np
import torch

from vespasian import models
from vespasian.league import export, mix_rules, play, schedule, versions
from vespasian.model.sampling import TRIM_RATIO
from vespasian.model5.fastbatch import batch_from_blocks
from vespasian.model5.opp import opp_arrays
from vespasian.rsbattles.pool import KINDS, SIDES, Pool
from vespasian.rsenc import wire
from vespasian.score import measure

SETTINGS = play.ROOT / "models" / "md-v2.json"
IN_FLIGHT = 256
ROWS = 256                      # decisions in one pass
PREVIEW = KINDS.index("preview")
TURNS = 150                     # the turn is written as a share of this


def load(path):
    path = Path(path)
    return (export.load_model_file if path.suffix == ".safetensors" else versions.load_version)(path)[0]


@lru_cache(maxsize=1)
def _setup() -> tuple:
    s = models.load(SETTINGS)
    return play.TeamMaker(play.pack_pool(s["teams"], s["odds"])), models.profile(s)


def listed(first: int, last: int, seed: int, closed: bool) -> list[dict]:
    rows = schedule.schedule(seed, "final", 0, last)[2 * first:]
    teams = _setup()[0].drawn([s for g in rows for s in g["team_seed"].values()])[0]
    out = []
    for i, g in enumerate(rows):
        seat = SIDES.index(g["seat_of"]["A"])
        ab = [teams[g["team_seed"][k]] for k in "AB"]
        out.append({"id": i, "seed": g["battle_seed"], "teams": ab if seat == 0 else ab[::-1], "seat": seat,
                    "closed": closed and mix_rules.schedule_rules(g, .5) == "closed", "training": False,
                    "moves": [any(m in t for t in ab) for m in ("trickroom", "tailwind")]})
    return out


def loop(games: list[dict], answer) -> dict:
    pool, waiting, won, answers = Pool(1, _setup()[1]), iter(games), {}, ()
    names = ("id", "seed", "teams", "closed", "training")
    try:
        while len(won) < len(games):
            new = []
            while len(pool) + len(new) < IN_FLIGHT and (g := next(waiting, None)) is not None:
                new.append({k: g[k] for k in names})
            batch = pool.step(answers, new)
            for end in batch.ends:
                if end["result"] is None:
                    raise RuntimeError(f"game {end['g']} (seed {games[int(end['g'])]['seed']}) has no result: {end}")
                winner = end["result"]["winner"]
                won[int(end["g"])] = None if winner is None else SIDES.index(winner)
            answers = np.empty(len(batch), dtype=[("game", "<u8"), ("q", "<u4"), ("choice", "<u4")])
            if len(batch):
                answers["game"], answers["q"], answers["choice"] = batch.rows["game"], batch.rows["q"], answer(batch)
    finally:
        pool.close()
    return won


def passed(model, blocks, ns, opp=None) -> tuple:
    scores, values, guesses = [], [], []
    for at in range(0, len(blocks), ROWS):
        cut = slice(at, at + ROWS)
        batch = batch_from_blocks(blocks[cut], ns[cut], None if opp is None else opp[cut])
        if batch is None:
            raise ValueError("a block that is not this build's encoder's")
        with torch.inference_mode():
            out = model(batch, predict=opp is not None)
        logits, value = out.logits.float().numpy(), out.value.float().numpy()
        if not np.isfinite(value).all():
            raise ValueError("the model's win estimate is not a number")
        scores += [logits[i, :n] for i, n in enumerate(ns[cut])]
        values.append(value)
        if opp is not None:
            pred = out.pred_logits.float().numpy()
            guesses += [None if o is None else pred[i, :int(o["o_n"])] for i, o in enumerate(opp[cut])]
    return scores, np.concatenate(values), guesses


def trimmed(scores: np.ndarray) -> np.ndarray:
    p = measure.softmax(scores.astype(np.float64))
    p[p < TRIM_RATIO * p.max()] = 0
    return p / p.sum()


class Draws:
    """The random numbers of a game's decisions: they depend on its seed and the decision's number only."""

    def __init__(self, seeds: dict[int, int]) -> None:
        self.seeds, self.of = seeds, {}

    def __call__(self, game: int, q: int, chances: np.ndarray) -> int:
        if game not in self.of:
            self.of[game] = np.random.default_rng(self.seeds[game]).random(20_001)
        c = np.cumsum(chances)
        return int(np.searchsorted(c, self.of[game][q] * c[-1], side="right"))



def match(a, b, first: int, last: int, *, seed: int, closed: bool = True, reference=None) -> np.ndarray:
    games = listed(first, last, seed, closed)
    if any(getattr(m, "open_only", False) for m in (a, b)) and any(g["closed"] for g in games):
        raise ValueError("a model that plays open sheets only was given closed games")
    out = np.zeros((len(games), len(measure.COLUMNS)))
    said: list[list] = [[] for _ in games]
    draw = Draws({g["id"]: g["seed"] for g in games})

    def answer(batch) -> list[int]:
        rows = batch.rows.tolist()                  # game, at, len, round, q, n, side, kind, hidden
        blocks, ns = [batch.block(i) for i in range(len(rows))], [r[5] for r in rows]
        mine = [i for i, r in enumerate(rows) if r[6] == games[r[0]]["seat"]]
        theirs = [i for i, r in enumerate(rows) if r[6] != games[r[0]]["seat"]]
        read = {i: wire.decode(blocks[i]) for i in range(len(rows))}
        other = {(rows[j][0], rows[j][3]): j for j in theirs}
        faced = [other.get((rows[i][0], rows[i][3])) for i in mine]
        chances, choices = [None] * len(rows), [0] * len(rows)

        def drawn(which, scores):
            for i, s in zip(which, scores):
                chances[i] = trimmed(s)
                choices[i] = draw(rows[i][0], rows[i][4], chances[i])
        if theirs:
            drawn(theirs, passed(b, [blocks[i] for i in theirs], [ns[i] for i in theirs])[0])
        if mine:
            opp = [None if j is None else opp_arrays(read[j], batch.places(j), batch.places(i), ns[j]) for i, j in zip(mine, faced)]
            mb, mn = [blocks[i] for i in mine], [ns[i] for i in mine]
            scores, values, guesses = passed(a, mb, mn, opp)
            drawn(mine, scores)
            judged = passed(reference, mb, mn)[1] if reference is not None else np.full(len(mine), np.nan)
            for i, j, v, g, r in zip(mine, faced, values, guesses, judged):
                game = rows[i][0]
                said[game].append((round(float(read[i]["field_num"][0][0]) * TURNS), float(v), float(r)))
                if j is not None:
                    preview = rows[j][7] == PREVIEW
                    measure.add_guess(out[game], measure.guess(g, chances[j], choices[j], None if preview else read[j]["joint"][:ns[j]]), preview)
        return choices
    won = loop(games, answer)
    for g in games:
        i = g["id"]
        score = .5 if won[i] is None else float(won[i] == g["seat"])
        out[i, :4] = score, g["closed"], *g["moves"]
        for turn, value, r in said[i]:
            measure.add_judge(out[i], turn, value, score, r)
    return out
