"""How well team A does against team B, from any source (docs/team-builder-plan.md 4.2).

    Matchup(score, weight, v_a, v_b)     score: A's expected score per game, 0..1; weight: games it stands for;
                                         v_a, v_b: each side's own estimate of its win chance (None if there is none)
    a provider has  .roster              {team id: generate.Row}, kept up to date by the search
                    .estimate(pairs)     [(id, id)] -> [Matchup], the same answer for the same pair every time
    SyntheticMatchups(judge, roster)     judge.p, weight 1
    Cache(provider)                      never asks for the same pair twice; .known {(a, b): Matchup} with a < b

Values are rounded to PLACES before they are stored or used, so a resumed run reads back exactly what it had (3.7).
"""
from __future__ import annotations

from typing import NamedTuple

PLACES = 6


class Matchup(NamedTuple):
    score: float
    weight: float
    v_a: float | None = None
    v_b: float | None = None

    def flipped(self) -> Matchup:
        return Matchup(round(1 - self.score, PLACES), self.weight, self.v_b, self.v_a)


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


class Cache:
    def __init__(self, provider):
        self.provider = provider
        self.known: dict[tuple[str, str], Matchup] = {}

    def estimate(self, pairs: list[tuple[str, str]], store: bool = True) -> list[Matchup]:
        ordered = [(a, b) if a < b else (b, a) for a, b in pairs]
        missing = [p for p in dict.fromkeys(ordered) if p not in self.known]
        found = dict(zip(missing, self.provider.estimate(missing), strict=True))
        if store:
            self.known.update(found)
        out = [found[p] if p in found else self.known[p] for p in ordered]
        return [m if p == o else m.flipped() for p, o, m in zip(pairs, ordered, out)]

    def keep(self, ids) -> None:
        """Forget every pair with a team outside `ids`."""
        self.known = {p: m for p, m in self.known.items() if p[0] in ids and p[1] in ids}
