"""How well team A does against team B, from any source (docs/team-builder-plan.md 4.2).

    Matchup(score, weight, v_a, v_b)     score: A's expected score per game, 0..1; weight: games it stands for;
                                         v_a, v_b: each side's own estimate of its win chance (None if there is none)
    a provider has  .roster              {team id: generate.Row}, kept up to date by the search
                    .estimate(pairs)     [(id, id)] -> [Matchup], the same answer for the same pair every time
    SyntheticMatchups(judge, roster)     judge.p, weight 1
    PreviewMatchups(judge, pool, roster, shuffles=1)   no game: both sides' win chances at team preview,
                                         score = (v_a + 1 - v_b) / 2, weight 1. shuffles above 1: the mean over that
                                         many seeded orders of the teams and moves (1: the order as it is)
    GameMatchups(judge, roster, games_per_pair=2, stage="search")   the judge plays real games with both teams; score is
                                         the mean, weight the games. Another stage plays other games
    Cache(provider)                      never asks for the same pair twice; .known {(a, b): Matchup} with a < b;
                                         .asked: how many pairs the provider was asked for

Values are rounded to PLACES (a score, the mean of two of them, to one more) before they are stored or used, so a
resumed run reads back exactly what it had (3.7).
"""
from __future__ import annotations

from typing import NamedTuple

from vespasian.teambuilder.judge import PLACES, one_thread
from vespasian.teambuilder.universe import rng_for


class Matchup(NamedTuple):
    score: float
    weight: float
    v_a: float | None = None
    v_b: float | None = None

    def flipped(self) -> Matchup:
        return Matchup(round(1 - self.score, PLACES + 1), self.weight, self.v_b, self.v_a)


class SyntheticMatchups:
    def __init__(self, judge, roster: dict | None = None):
        self.judge = judge
        self.roster = {} if roster is None else roster
        self._profiles: dict = {}

    def _profile(self, i: str):
        if i not in self._profiles:
            self._profiles[i] = self.judge.profile(self.roster[i].team)
        return self._profiles[i]

    def estimate(self, pairs: list[tuple[str, str]]) -> list[Matchup]:
        out = []
        for a, b in pairs:
            p = round(self.judge.p_of(self._profile(a), self._profile(b)), PLACES)
            out.append(Matchup(p, 1.0, p, round(1 - p, PLACES)))
        return out


class PreviewMatchups:
    def __init__(self, judge, pool, roster: dict | None = None, shuffles: int = 1):
        self.judge, self.pool, self.shuffles = judge, pool, shuffles
        self.roster = {} if roster is None else roster

    def views(self, pairs: list[tuple[str, str]], shuffles: int) -> list[list[tuple[float, float]]]:
        """For each pair, (a's win chance as a sees it, b's as b sees it) under each shuffle."""
        def seeds(a, b):
            return [None] if shuffles == 1 else [rng_for("shuffle", a, b, k).getrandbits(32) for k in range(shuffles)]
        asked = [(self.roster[a].packed, self.roster[b].packed, s) for a, b in pairs for s in seeds(a, b)]
        values = []
        # a judge with inputs of its own sees the pair through them; V1 and the stand-ins as ever
        more = {"inputs": self.judge.inputs} if getattr(self.judge, "inputs", None) else {}
        with one_thread():          # the Node processes have the cores: measured 174 pairs/s against 114 with four
            for chunk in self.pool.preview(asked, **more):
                values += self.judge.values([block for pair in chunk for block in pair])
        both = list(zip(values[0::2], values[1::2], strict=True))
        return [both[i:i + shuffles] for i in range(0, len(both), shuffles)]

    def estimate(self, pairs: list[tuple[str, str]]) -> list[Matchup]:
        out = []
        for views in self.views(pairs, self.shuffles):
            v_a, v_b = (round(sum(side) / len(side), PLACES) for side in zip(*views))
            out.append(Matchup(round((v_a + 1 - v_b) / 2, PLACES + 1), 1.0, v_a, v_b))
        return out


class GameMatchups:
    def __init__(self, judge, roster: dict | None = None, games_per_pair: int = 2, stage: str = "search"):
        self.judge, self.games_per_pair, self.stage = judge, games_per_pair, stage
        self.roster = {} if roster is None else roster

    def estimate(self, pairs: list[tuple[str, str]]) -> list[Matchup]:
        from vespasian.teambuilder.games import pair_games, play
        n = self.games_per_pair
        scores = [g["score"] for g in play(self.judge, [g for a, b in pairs for g in
                                                        pair_games(a, b, range(n), "matchup", self.stage)], self.roster)]
        out = []
        for i in range(0, len(scores), n):
            got = [s for s in scores[i:i + n] if s is not None]         # a game the engine cannot play counts for nothing
            out.append(Matchup(round(sum(got) / len(got), PLACES) if got else 0.5, len(got)))
        return out


class Cache:
    def __init__(self, provider):
        self.provider = provider
        self.known: dict[tuple[str, str], Matchup] = {}
        self.asked = 0

    def estimate(self, pairs: list[tuple[str, str]], store: bool = True) -> list[Matchup]:
        ordered = [(a, b) if a < b else (b, a) for a, b in pairs]
        missing = [p for p in dict.fromkeys(ordered) if p not in self.known]
        self.asked += len(missing)
        found = dict(zip(missing, self.provider.estimate(missing), strict=True))
        if store:
            self.known.update(found)
        out = [found[p] if p in found else self.known[p] for p in ordered]
        return [m if p == o else m.flipped() for p, o, m in zip(pairs, ordered, out)]

    def keep(self, ids) -> None:
        """Forget every pair with a team outside `ids`."""
        self.known = {p: m for p, m in self.known.items() if p[0] in ids and p[1] in ids}
