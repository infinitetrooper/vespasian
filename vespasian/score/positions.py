"""Fixed positions that every model answers without playing: the same ones for all, so two models differ by their answers alone.

    make(model, first, last, seed=, to=)    plays the team pairs first to last - 1 against itself and keeps every decision of both sides: its input
                                            block, the choice and the chances it was drawn from, and who won
    read(path) -> dict                      with the opponent's options worked out for each decision whose opponent chose in the same round
    scored(model, positions)                -> [game, measure.COLUMNS], both sides of a game in one row
    finished(model, path)                   -> (its win estimates, wins, finishes) for positions that were finished many times with fresh dice
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from vespasian.league import model_api
from vespasian.model5.opp import opp_arrays
from vespasian.rsenc import wire
from vespasian.score import games, measure


def make(model, first: int, last: int, *, seed: int, to) -> None:
    listed = games.listed(first, last, seed, True)
    draw = games.Draws({g["id"]: g["seed"] for g in listed})
    rows, blocks, places, chances = [], [], [], []

    def answer(batch) -> list[int]:
        new = batch.rows.tolist()                   # game, at, len, round, q, n, side, kind, hidden
        got = [bytes(batch.block(i)) for i in range(len(new))]
        scores = games.passed(model, got, [r[5] for r in new])[0]
        out = []
        for i, (game, _, _, rnd, q, n, side, kind, _) in enumerate(new):
            chances.append(games.trimmed(scores[i]).astype(np.float32))
            out.append(draw(game, q, chances[-1]))
            rows.append((game, side, rnd, n, kind == games.PREVIEW, out[-1]))
            places.append("\t".join(batch.places(i)))
        blocks.extend(got)
        return out
    won = games.loop(listed, answer)
    first_ask = {}
    for i, (game, side, rnd, *_) in enumerate(rows):
        first_ask.setdefault((game, side, rnd), i)
    faced = [first_ask.get((game, 1 - side, rnd), -1) for game, side, rnd, *_ in rows]
    ends = lambda lists: np.cumsum([0] + [len(x) for x in lists])[:-1]                                      # noqa: E731
    game, side, _, n, preview, choice = (np.array(x) for x in zip(*rows))
    with open(to, "wb") as f:
        np.savez_compressed(
            f, schema=model_api.schema_stamp()["schema_version"], blocks=np.frombuffer(b"".join(blocks), np.uint8), at=ends(blocks),
            chances=np.concatenate(chances), chance_at=ends(chances), places=np.array(places), n=n, game=game, side=side, preview=preview,
            choice=choice, faced=np.array(faced), closed=np.array([g["closed"] for g in listed]),
            won=np.array([.5 if won[g["id"]] is None else float(won[g["id"]] == 0) for g in listed]))


def _open(path) -> dict:
    with np.load(path) as f:
        s = dict(f)
    if (stamp := model_api.schema_stamp()["schema_version"]) != str(s["schema"]):
        raise ValueError(f"{Path(path).name} was made for inputs {s['schema']}, this build's are {stamp}: make the positions again")
    s["blocks"] = [b.tobytes() for b in np.split(s["blocks"], s["at"][1:])]
    return s


def read(path) -> dict:
    s = _open(path)
    s["chances"] = np.split(s["chances"], s["chance_at"][1:])
    keys, s["opp"], s["joint"], s["turn"] = [p.split("\t") for p in s["places"].tolist()], [], [], []
    arrays = [wire.decode(b) for b in s["blocks"]]
    for i, j in enumerate(s["faced"]):
        s["turn"].append(round(float(arrays[i]["field_num"][0][0]) * games.TURNS))
        s["opp"].append(None if j < 0 else opp_arrays(arrays[j], keys[j], keys[i], s["n"][j]))
        s["joint"].append(None if j < 0 or s["preview"][j] else arrays[j]["joint"][:s["n"][j]].copy())
    return s


def scored(model, s: dict) -> np.ndarray:
    out = np.zeros((len(s["closed"]), len(measure.COLUMNS)))
    out[:, 0], out[:, 1] = .5, s["closed"]
    _, values, guesses = games.passed(model, s["blocks"], s["n"].tolist(), s["opp"])
    for i, (game, j) in enumerate(zip(s["game"], s["faced"])):
        won = s["won"][game]
        measure.add_judge(out[game], s["turn"][i], float(values[i]), won if s["side"][i] == 0 else 1 - won, np.nan)
        if j >= 0:
            measure.add_guess(out[game], measure.guess(guesses[i], s["chances"][j], s["choice"][j], s["joint"][i]), bool(s["preview"][j]))
    return out


def finished(model, path) -> tuple:
    s = _open(path)
    return games.passed(model, s["blocks"], s["n"].tolist())[1], s["wins"], int(s["finishes"])
