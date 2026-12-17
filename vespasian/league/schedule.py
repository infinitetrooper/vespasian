"""Check 6.15: fixed seed schedules [A14].

Every gate, yardstick, rating and final-test game takes its seeds and team pairs from a schedule computed only from
(run seed, kind of game, index). Nothing else goes in: not the clock, not a random-number generator's state, not the
training state. So any game can be replayed, and a check that is interrupted and restarted plays the very same games.

What the index means (docs/verification/phase-6.md, reading 7):
  gate      the check number (every check gets fresh team pairs)
  yardstick the bot: 0 = random, 1 = max-damage v1 (one fixed set for the whole run, whatever the snapshot)
  rating    the reference version: 0, 5 or 15 (one fixed set for the whole run, whatever the promotion)
  final     the evaluation number (the learning proofs' final 1,000-game evaluations)

A schedule is `pairs` team pairs, each played twice with the teams swapped (2 x pairs games). Side A (the challenger,
or the version being measured) keeps its seat for both games of a pair and alternates seats from pair to pair (pair 0:
A is p1, pair 1: A is p2, ...), as Phase 2 reads it. Team "seeds" are team-generator seeds (`teamFromSeed`; Phase 4
check 4.6 proves a seed always gives the same team).

Seeds are 32-bit numbers. Every schedule seed has bit 31 set; every training seed (from `training_seed`, the only
source of seeds for training games) has bit 31 clear. So no schedule seed can ever be used by a training game
(6.15f), by construction. Inside one schedule all seeds (team seeds of every pair and every battle seed) are distinct.
"""
from __future__ import annotations

import hashlib
import json
from typing import Iterable, Iterator

KINDS = ("gate", "yardstick", "rating", "final")
YARDSTICK_BOTS = (0, 1)            # 0 = random, 1 = max-damage v1
RATING_REFERENCES = (0, 5, 15)     # equals rating.REFERENCES (pinned by thresholds6 "6.13" references)
TRAINING_WHAT = ("battle", "team_a", "team_b")
DEFAULT_PAIRS = 500

_BIT31 = 1 << 31
_LOW31 = _BIT31 - 1
_TAG = "vespasian/phase6/schedule/v1"
_TRAIN_TAG = "vespasian/phase6/training-seed/v1"


def _check_int(name: str, x, lo: int = 0) -> int:
    if isinstance(x, bool) or not isinstance(x, int) or x < lo:
        raise ValueError(f"{name} must be an integer >= {lo}, got {x!r}")
    return x


def _words(key: str) -> Iterator[int]:
    """An endless, deterministic stream of 32-bit words: sha256(key | block) split into 8 words per block."""
    block = 0
    while True:
        d = hashlib.sha256(f"{key}|{block}".encode()).digest()
        for i in range(0, 32, 4):
            yield int.from_bytes(d[i:i + 4], "big")
        block += 1


def schedule(run_seed: int, kind: str, index: int, pairs: int = DEFAULT_PAIRS) -> list:
    """The games of one schedule: 2 x `pairs` dicts, pair by pair, half 0 then half 1."""
    _check_int("run_seed", run_seed)
    _check_int("index", index)
    _check_int("pairs", pairs, lo=1)
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {KINDS}, got {kind!r}")
    if kind == "yardstick" and index not in YARDSTICK_BOTS:
        raise ValueError(f"a yardstick schedule's index is the bot (0 random, 1 max-damage), got {index}")
    if kind == "rating" and index not in RATING_REFERENCES:
        raise ValueError(f"a rating schedule's index is the reference version {RATING_REFERENCES}, got {index}")

    key = json.dumps([_TAG, run_seed, kind, index], separators=(",", ":"))   # pairs not in it: a shorter
    # schedule is the first pairs of the full one (development counts play the start of the formal schedule)
    stream = _words(key)
    used: set = set()

    def fresh() -> int:
        for w in stream:
            s = w | _BIT31
            if s not in used:
                used.add(s)
                return s
        raise AssertionError("unreachable")  # pragma: no cover

    games = []
    for k in range(pairs):
        team_a, team_b = fresh(), fresh()
        b0, b1 = fresh(), fresh()
        seat_a = "p1" if k % 2 == 0 else "p2"
        seat_of = {"A": seat_a, "B": "p2" if seat_a == "p1" else "p1"}
        for half, (ta, tb), bs in ((0, (team_a, team_b), b0), (1, (team_b, team_a), b1)):
            games.append({"kind": kind, "index": index, "pair": k, "half": half,
                          "team_seed": {"A": ta, "B": tb}, "seat_of": dict(seat_of), "battle_seed": bs})
    return games


def yardstick_schedule(run_seed: int, bot: int, snapshot=None) -> list:
    """The one fixed yardstick schedule for `bot` (0 random, 1 max-damage); the snapshot does not enter it."""
    return schedule(run_seed, "yardstick", bot)


def rating_schedule(run_seed: int, reference: int, promoted=None) -> list:
    """The one fixed rating schedule against `reference` (V0, V5 or V15); the promoted version does not enter it."""
    return schedule(run_seed, "rating", reference)


def fingerprint(games: Iterable) -> str:
    """sha256 (hex) of the canonical JSON of the games: what a report records to name a schedule."""
    text = json.dumps(list(games), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def seeds_of(games: Iterable) -> set:
    """Every team seed and battle seed in the games."""
    out: set = set()
    for g in games:
        out.add(g["battle_seed"])
        out.add(g["team_seed"]["A"])
        out.add(g["team_seed"]["B"])
    return out


def is_schedule_seed(s) -> bool:
    """Schedule seeds are 32-bit with bit 31 set."""
    return (not isinstance(s, bool)) and isinstance(s, int) and 0 <= s < (1 << 32) and bool(s & _BIT31)


def training_seed(run_seed: int, game_no: int, what: str) -> int:
    """A training game's seed (`what` = battle, team_a or team_b): 32-bit with bit 31 clear, so never a schedule seed."""
    _check_int("run_seed", run_seed)
    _check_int("game_no", game_no)
    if what not in TRAINING_WHAT:
        raise ValueError(f"what must be one of {TRAINING_WHAT}, got {what!r}")
    d = hashlib.sha256(f"{_TRAIN_TAG}|{run_seed}|{game_no}|{what}".encode()).digest()
    s = int.from_bytes(d[:4], "big") & _LOW31
    assert not is_schedule_seed(s)
    return s
