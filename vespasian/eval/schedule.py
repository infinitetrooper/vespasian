"""Team-swapped pair schedule for evaluation games (check 2.0d; decisions.md "Phase 2 evaluation schedule").

    pair_schedule(n_games, seed, n_teams=8) -> list of games in play order, each a dict
        {"pair": k, "half": 0 | 1, "team_of": {"A": i, "B": j}, "seat_of": {"A": "p1"|"p2", "B": ...},
         "teams": (min(i, j), max(i, j)), "battle_seed": 32-bit int}

Side A is the player being evaluated, side B its opponent (a yardstick bot or another snapshot).

How the schedule is built:
  * N games make N/2 pairs [A7]. Both games of a pair use the same two teams with the teams swapped: in
    half 0 A has team i and B team j, in half 1 A has team j and B team i. The two halves are played one
    after the other. An odd N is refused (it cannot be split into pairs).
  * The pairings of the teams (28 for 8 teams) are dealt out in rounds: each round is a fresh seeded
    shuffle of all pairings, so after any number of pairs every pairing has been used either k or k+1
    times (counts differ by at most 1).
  * A keeps its seat (p1 or p2) for both games of a pair, and the seat alternates from one pair to the
    next (pair 0: p1, pair 1: p2, ...), so A plays half its games from each seat.
  * Which of the two teams A gets first is drawn from the seed.
  * Every game gets its own battle seed (all distinct within a schedule). Everything is derived from
    `seed` alone, so the same seed always gives the same schedule (A14) and another seed gives other
    battle seeds.
"""
from __future__ import annotations

import itertools
import random

SEATS = ("p1", "p2")


def pair_schedule(n_games: int, seed: int, n_teams: int = 8) -> list[dict]:
    if isinstance(n_games, bool) or not isinstance(n_games, int):
        raise ValueError(f"n_games must be an integer, got {n_games!r}")
    if n_games <= 0 or n_games % 2:
        raise ValueError(f"n_games must be a positive even number (games come in team-swapped pairs); got {n_games}")
    if isinstance(n_teams, bool) or not isinstance(n_teams, int) or n_teams < 2:
        raise ValueError(f"n_teams must be an integer of at least 2, got {n_teams!r}")

    rng = random.Random(f"vespasian.eval.schedule:{int(seed)}:{n_teams}")
    pairings = list(itertools.combinations(range(n_teams), 2))
    n_pairs = n_games // 2

    order: list[tuple[int, int]] = []
    while len(order) < n_pairs:
        block = pairings[:]
        rng.shuffle(block)
        order.extend(block)
    order = order[:n_pairs]

    used: set[int] = set()

    def fresh_seed() -> int:
        while True:
            s = rng.getrandbits(32)
            if s not in used:
                used.add(s)
                return s

    games: list[dict] = []
    for k, (i, j) in enumerate(order):
        a_first, b_first = (i, j) if rng.random() < 0.5 else (j, i)
        seat_a = SEATS[k % 2]
        seat_b = SEATS[1 - k % 2]
        for half, (ta, tb) in enumerate(((a_first, b_first), (b_first, a_first))):
            games.append({
                "pair": k,
                "half": half,
                "team_of": {"A": ta, "B": tb},
                "seat_of": {"A": seat_a, "B": seat_b},
                "teams": (i, j),
                "battle_seed": fresh_seed(),
            })
    return games
