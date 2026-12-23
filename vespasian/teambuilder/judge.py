"""Who decides which team wins (docs/team-builder-plan.md 3.6, 4.2, 4.8).

    load_judge(spec, universe=None) -> Judge       the only place a judge is named
        a file path        a stored version (vespasian.league.versions.load_version refuses one that does not fit)
        golden             the Phase 6 fixture: random weights, very small
        fresh:<seed>       random weights, full size
        synthetic:<seed>   a made-up judge over `universe` with known answers; no Node, no model
    judge.spec; judge.describe() -> dict           goes into config.json

    ModelJudge(spec, model, meta)
        .values(blocks)   the win chance the model gives each team-preview wire block, rounded to PLACES

    SyntheticJudge(universe, seed, temperature=1.0, gamma=0.0, noise=0.0)
        .theta(team)      its true strength: a sum of seeded values for each species, move, item, ability, spread and
                          species pair
        .p(a, b)          sigmoid((theta_a - theta_b) / temperature + gamma * cycle + noise); p(a, b) + p(b, a) = 1.
                          cycle: +1 when a's style beats b's (0 beats 1 beats 2 beats 0), -1 the other way, else 0
        .play(a, b, seed) one game: 1 or 0, won with probability p
        .profile(team), .p_of(profile_a, profile_b)   the same in two steps, for callers that meet a team often
        .upper_bound()    no team is stronger (brute force over every six; small universes only)
"""
from __future__ import annotations

import functools
import itertools
import math
from contextlib import contextmanager
from pathlib import Path
from typing import NamedTuple, Protocol

from vespasian.teambuilder.generate import random_spread
from vespasian.teambuilder.team import team_id
from vespasian.teambuilder.universe import ROOT, SyntheticUniverse, rng_for

GOLDEN = ROOT / "tests" / "phase6" / "fixtures" / "golden-version.pt"
PLACES = 6                  # 3.7: model values are rounded before they are stored or used
PREVIEW_OPTIONS = 90        # four of six, the leads first: the legal choices at team preview
STYLE_SIZE = 4              # a team with this many Pokemon of one class has that style


@contextmanager
def one_thread():
    """Torch on one CPU thread, for work beside a pool of Node processes that fills every core."""
    import torch
    before = torch.get_num_threads()
    torch.set_num_threads(1)
    try:
        yield
    finally:
        torch.set_num_threads(before)


class Judge(Protocol):
    spec: str

    def describe(self) -> dict: ...


class Profile(NamedTuple):
    id: str
    theta: float
    style: int | None


def synthetic_universe(seed: int) -> SyntheticUniverse:
    """The made-up universe of `--judge synthetic:<seed>`: about the size of the real one."""
    return SyntheticUniverse(seed, n_species=295, n_moves=500, learn=60, n_items=90)


def load_judge(spec: str, universe=None) -> Judge:
    kind, _, seed = spec.partition(":")
    if kind in ("synthetic", "fresh") and not seed.isdigit():
        raise ValueError(f"judge {spec!r}: write {kind}:<seed>, for example {kind}:1")
    if kind == "synthetic":
        return SyntheticJudge(universe, int(seed))
    from vespasian.league import model_api, versions
    if kind == "fresh":
        return ModelJudge(spec, model_api.build(model_api.standard_config(), int(seed)), {})
    path = GOLDEN if spec == "golden" else Path(spec)
    if not path.is_file():
        raise ValueError(f"no such judge: {spec!r} is not a file, golden, fresh:<seed> or synthetic:<seed>")
    return ModelJudge(spec, *versions.load_version(path))


class ModelJudge:
    def __init__(self, spec: str, model, meta: dict):
        from vespasian.league import model_api
        self.spec, self.meta = spec, meta
        self.model = model.to(model_api.play_device()).eval()

    @functools.cached_property
    def weights_sha256(self) -> str:
        from vespasian.league import model_api
        return model_api.weights_sha256(self.model)

    def describe(self) -> dict:
        return {"spec": self.spec, "kind": "model", "weights_sha256": self.weights_sha256, "meta": self.meta}

    def values(self, blocks: list[bytes]) -> list[float]:
        import torch

        from vespasian.league import model_api
        from vespasian.model5.batch import collate5
        from vespasian.rsenc import wire
        positions = [wire.decode(b) for b in blocks]
        for p in positions:
            p.n = PREVIEW_OPTIONS
        with torch.no_grad():
            _, value = model_api.forward(self.model, collate5(positions))
        return [round(v, PLACES) for v in value.float().cpu().tolist()]


class SyntheticJudge:
    def __init__(self, universe, seed: int, temperature: float = 1.0, gamma: float = 0.0, noise: float = 0.0):
        self.spec = f"synthetic:{seed}"
        self.universe, self.seed = universe, seed
        self.temperature, self.gamma, self.noise = temperature, gamma, noise
        r = rng_for(seed, "synthetic-judge")
        species = universe.ids()
        self.value = {s: r.gauss(0, 1) for s in species}
        self.move = {(s, m): r.gauss(0, 0.3) for s in species for m in universe.species[s]["moves"]}
        self.item = {(s, i): r.gauss(0, 0.3) for s in species for i in (*universe.items, *universe.species[s]["stones"])}
        self.ability = {(s, a): r.gauss(0, 0.2) for s in species for a in universe.species[s]["abilities"]}
        self.ideal = {s: (r.choice(universe.natures), random_spread(universe, r)) for s in species}
        self.synergy = {pair: r.gauss(0, 0.3) for pair in itertools.combinations(species, 2) if r.random() < 0.05}
        self.style_class = {s: r.randrange(3) for s in species}

    def describe(self) -> dict:
        return {"spec": self.spec, "kind": "synthetic", "temperature": self.temperature, "gamma": self.gamma,
                "noise": self.noise}

    def theta(self, team: dict) -> float:
        total = 0.0
        for m in sorted(team["mons"], key=lambda m: m["species"]):
            s = m["species"]
            nature, spread = self.ideal[s]
            total += (self.value[s] + sum(self.move[s, x] for x in sorted(m["moves"])) + self.item[s, m["item"]] +
                      self.ability[s, m["ability"]] - 0.1 * (m["nature"] != nature) -
                      0.5 * sum(abs(a - b) for a, b in zip(m["sp"], spread)) / 132)
        return total + self._pairs(sorted(m["species"] for m in team["mons"]))

    def _pairs(self, species) -> float:
        return sum(self.synergy.get(p, 0.0) for p in itertools.combinations(species, 2))

    def _style(self, team: dict) -> int | None:
        classes = [self.style_class[m["species"]] for m in team["mons"]]
        return next((c for c in range(3) if classes.count(c) >= STYLE_SIZE), None)

    def profile(self, team: dict) -> Profile:
        return Profile(team_id(team), self.theta(team), self._style(team))

    def p_of(self, a: Profile, b: Profile) -> float:
        x = (a.theta - b.theta) / self.temperature
        if a.style is not None and b.style is not None and a.style != b.style:
            x += self.gamma if (b.style - a.style) % 3 == 1 else -self.gamma
        if self.noise and a.id != b.id:
            lo, hi = sorted((a.id, b.id))
            x += rng_for(self.seed, "noise", lo, hi).gauss(0, self.noise) * (1 if a.id == lo else -1)
        return 1 / (1 + math.exp(-x))

    def p(self, a: dict, b: dict) -> float:
        return self.p_of(self.profile(a), self.profile(b))

    def play(self, a: dict, b: dict, seed: int) -> float:
        return float(rng_for(self.seed, "game", seed).random() < self.p(a, b))

    def upper_bound(self) -> float:
        u = self.universe
        best = {s: self.value[s] + sum(sorted((self.move[s, m] for m in u.species[s]["moves"]), reverse=True)[:4]) +
                max(self.item[s, i] for i in u.items) + max(self.ability[s, a] for a in u.species[s]["abilities"])
                for s in u.ids()}
        return max(sum(best[s] for s in six) + self._pairs(six) for six in itertools.combinations(u.ids(), 6))
