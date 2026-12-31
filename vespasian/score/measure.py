"""What is measured in a game, and how it is summed up.

    COLUMNS     the numbers kept of a game, all of them sums over its decisions (score, closed, trick_room and tailwind: of the game
                itself, the last two whether either team has the move)
                turn_* / preview_*: rounds in which the opponent chose too. n, hit (the likeliest guess was its choice), loss (-log of
                the chance given to its choice), excess (the loss above that of a reader who knows the opponent's own chances)
                soft<i>: the excess in those turns with the guess's scores divided by SOFT[i], so less sure
                mon_*: each of the opponent's Pokemon that had more than one option in such a turn
                judge<b>_*: every decision of BANDS[b]: n, sq (squared miss of the win estimate), said (the estimate), and for the
                games the reference model judged too: ref_n, ref_sq (the model's), ref_other (the reference's)
                sure_*: decisions with an estimate of SURE or more for either side: n, right (that side won)
    guess()     one round's guess; judge_error() the miss of an estimate without the luck of the games
    known()     the excess without the part that comes from being too sure
    ratio(num, den) -> (sum(num) / sum(den), influence of each unit): its 95% range is 1.96 x sqrt(sum(influence^2)), and a
                difference of two ratios over the same units has the difference of their influences
"""
from __future__ import annotations

import numpy as np

BANDS = ("preview", "turns 1-3", "turns 4-6", "turn 7 on")
SURE = .95
SOFT = (1, 1.25, 1.5, 1.75, 2, 2.5, 3, 4, 6)
_JUDGE = ("n", "sq", "said", "ref_n", "ref_sq", "ref_other")
COLUMNS = ("score", "closed", "trick_room", "tailwind", "sure_n", "sure_right", *(f"{k}_{c}" for k in ("turn", "preview") for c in ("n", "hit", "loss", "excess")), "mon_n", "mon_hit",
           *(f"soft{i}" for i in range(len(SOFT))),
           *(f"judge{b}_{c}" for b in range(len(BANDS)) for c in _JUDGE))
AT = {c: i for i, c in enumerate(COLUMNS)}


def softmax(x: np.ndarray) -> np.ndarray:
    e = np.exp(x - x.max())
    return e / e.sum()


def guess(scores: np.ndarray, chances: np.ndarray, choice: int, joint: np.ndarray | None) -> dict:
    """scores: the model's for each of the opponent's options; chances: the opponent's own; joint: the option of each of its two
    Pokemon in every row (None at team preview)."""
    scores = np.asarray(scores, np.float64)
    q = softmax(scores)
    p, on = np.asarray(chances, np.float64), np.flatnonzero(chances)
    log = np.log(np.maximum(q, 1e-30))
    soft = [float((p[on] * (np.log(p[on]) - np.log(np.maximum(softmax(scores / s)[on], 1e-30)))).sum()) for s in SOFT]
    out = {"hit": int(q.argmax() == choice), "loss": -log[choice], "excess": float((p[on] * (np.log(p[on]) - log[on])).sum()), "soft": soft, "mons": 0, "mon_hits": 0}
    for of in () if joint is None else joint.T:
        if of.min() != of.max():
            out["mons"] += 1
            out["mon_hits"] += int(np.bincount(of, q).argmax() == of[choice])
    return out


def add_guess(row: np.ndarray, g: dict, preview: bool) -> None:
    at = AT["preview_n" if preview else "turn_n"]
    row[at:at + 4] += (1, g["hit"], g["loss"], g["excess"])
    row[AT["mon_n"]:AT["mon_n"] + 2] += (g["mons"], g["mon_hits"])
    if not preview:
        row[AT["soft0"]:AT["soft0"] + len(SOFT)] += g["soft"]


def band(turn: int) -> int:
    return 0 if turn < 1 else 1 if turn <= 3 else 2 if turn <= 6 else 3


def add_judge(row: np.ndarray, turn: int, value: float, won: float, reference: float) -> None:
    """reference: the reference model's estimate, NaN when it wasn't asked."""
    at, sq = AT[f"judge{band(turn)}_n"], (value - won) ** 2
    row[at:at + 3] += (1, sq, value)
    if turn > 0 and max(value, 1 - value) >= SURE:
        row[AT["sure_n"]:AT["sure_n"] + 2] += (1, won if value > .5 else 1 - won)
    if reference == reference:
        row[at + 3:at + 6] += (1, sq, (reference - won) ** 2)


def judge_error(value: np.ndarray, wins: np.ndarray, finishes: int) -> np.ndarray:
    """Of each position finished `finishes` times: the squared distance from the true chance (its mean is right; one alone may be negative)."""
    p = wins / finishes
    return (value - p) ** 2 - p * (1 - p) / (finishes - 1)


def known(rows: np.ndarray, unit: np.ndarray) -> np.ndarray:
    """Each row's excess, softened by the one number that suits the model best. The even units' number comes from the odd ones and the other
    way round, so it is never fitted on what it is measured on."""
    soft, odd = rows[:, AT["soft0"]:AT["soft0"] + len(SOFT)], unit % 2 == 1
    if odd.all() or not odd.any():
        return soft[:, 0]
    return np.where(odd, soft[:, soft[~odd].sum(0).argmin()], soft[:, soft[odd].sum(0).argmin()])


def ratio(num: np.ndarray, den: np.ndarray) -> tuple[float, np.ndarray]:
    r = num.sum() / den.sum()
    return float(r), (num - r * den) / den.sum()
