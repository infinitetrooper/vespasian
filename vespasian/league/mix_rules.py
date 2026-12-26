"""Which games have closed sheets, and the results of the open and the closed ones apart (docs/v2-plan.md 2.7).

    training_rules(run_seed, game_no, closed_share) -> "open" | "closed"     by a hash, so it has no pattern with the
        1 game in 5 against a past version
    schedule_rules(game, closed_share) -> "open" | "closed"                  by the game's pair number: both games of a
        pair have the same sheets, each kind gets both seatings, and a share of 0.5 gives exact halves
    slices(games, scores) -> {"open": {"games", "score", "rate"}, "closed": ..., and with teams of a pack "common", "rare"}
        games: play_games' entries with their schedule's "pair" ({"pair", "rules"[, "tiers"]}). A pair is rare when either
        of its teams is (as in the benchmark), so its two games stay together. A slice without games has the rate None

Both rules are pure functions of their arguments: a run that stopped and goes on gives every game the sheets it would have
had. Nothing is saved for them.
"""
from __future__ import annotations

import hashlib
import math
from fractions import Fraction

from vespasian.league import gate

SHEETS = ("open", "closed")
SLICES = (*SHEETS, "common", "rare")


def rates(by: dict) -> dict:
    """{slice: rate} in the order of SLICES (a file read again has its keys in another)."""
    return {k: by[k].get("rate") for k in SLICES if k in by}


def check_share(share) -> Fraction:
    if isinstance(share, bool) or not isinstance(share, (int, float, Fraction)) or not 0 <= share <= 1:
        raise ValueError(f"the share of closed sheets must be a number from 0 to 1, got {share!r}")
    return Fraction(str(share))


def training_rules(run_seed: int, game_no: int, closed_share) -> str:
    check_share(closed_share)
    d = hashlib.sha256(f"vespasian/v2/sheets|{int(run_seed)}|{int(game_no)}".encode()).digest()
    return "closed" if int.from_bytes(d[:4], "big") / 2 ** 32 < closed_share else "open"


def schedule_rules(game: dict, closed_share) -> str:
    share, k = check_share(closed_share), int(game["pair"]) // 2
    return "closed" if math.floor((k + 1) * share) > math.floor(k * share) else "open"


def _tally(scores: list) -> dict:
    s = gate.score(scores)
    return {"games": len(scores), "score": s, "rate": gate.rate(s, len(scores)) if scores else None}


def slices(games, scores) -> dict:
    rows = list(zip(games, scores, strict=True))
    out = {r: _tally([s for g, s in rows if g["rules"] == r]) for r in SHEETS}
    if any(g.get("tiers") for g, _ in rows):
        rare = {g["pair"] for g, _ in rows if "rare" in g["tiers"].values()}
        out["common"] = _tally([s for g, s in rows if g["pair"] not in rare])
        out["rare"] = _tally([s for g, s in rows if g["pair"] in rare])
    return out


__all__ = ["SHEETS", "SLICES", "check_share", "rates", "training_rules", "schedule_rules", "slices"]
