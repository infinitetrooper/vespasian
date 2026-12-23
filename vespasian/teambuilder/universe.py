"""What a team may be made of: the legal list, or a made-up one for tests (docs/team-builder-plan.md 3.3, 4.8).

    build(out) -> Path                      runs engine/src/teambuilder/legality.js, which writes universe.json
    load(path, judge_pool="default") -> Universe
    Universe(data, judge_pool="default")
        .species   {id: {id, name, base, abilities, moves, stones, in_default_judge_pool, ...}}
        .items     non-stone items; .natures; .sp_total, .sp_max; .sha256
        .ids(pool) the species ids a team may use: pool "all" or "judge" (sorted)
        .outside(team) how many of the team's Pokemon the judge never trained on
        judge_pool: "default" (the stats table's 100), "all", or a file of names, one per line
    SyntheticUniverse(seed, n_species, n_moves, learn, n_items)   the same interface, no Node needed
"""
from __future__ import annotations

import hashlib
import json
import random
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LEGALITY = ROOT / "engine" / "src" / "teambuilder" / "legality.js"


def rng_for(seed, purpose: str, *index) -> random.Random:
    """The one source of randomness: a generator named by what it is for, so no random state is ever saved (3.7)."""
    text = ":".join(map(str, (seed, purpose, *index)))
    return random.Random(int.from_bytes(hashlib.sha256(text.encode()).digest()))


def build(out) -> Path:
    p = subprocess.run(["node", str(LEGALITY), str(Path(out).resolve())], cwd=ROOT, capture_output=True, text=True)
    if p.returncode:
        raise RuntimeError(f"legality.js failed: {p.stderr.strip()}")
    return Path(out)


def load(path, judge_pool: str = "default") -> Universe:
    return Universe(json.loads(Path(path).read_text()), judge_pool)


class Universe:
    def __init__(self, data: dict, judge_pool: str = "default"):
        self.data = data
        self.species = {s["id"]: s for s in data["species"]}
        self.items = data["items"]
        self.items_set = frozenset(self.items)
        self.natures = data["natures"]
        self.sp_total, self.sp_max = data["sp_total"], data["sp_max"]
        self.sha256 = data["sha256"]
        self.judge_pool = self._pool(judge_pool)
        self._ids = {"all": sorted(self.species), "judge": sorted(self.judge_pool)}

    def _pool(self, spec: str) -> frozenset:
        if spec == "all":
            return frozenset(self.species)
        if spec == "default":
            return frozenset(i for i, s in self.species.items() if s["in_default_judge_pool"])
        by_name = {k: i for i, s in self.species.items() for k in (i, s["name"])}
        names = [x.strip() for x in Path(spec).read_text().splitlines() if x.strip()]
        unknown = [x for x in names if x not in by_name]
        if unknown:
            raise ValueError(f"{spec}: not in the legal list: {', '.join(unknown)}")
        return frozenset(by_name[x] for x in names)

    def ids(self, pool: str = "all") -> list[str]:
        if pool not in self._ids:
            raise ValueError(f"pool must be all or judge, got {pool!r}")
        return self._ids[pool]

    def outside(self, team: dict) -> int:
        return sum(m["species"] not in self.judge_pool for m in team["mons"])


class SyntheticUniverse(Universe):
    def __init__(self, seed: int, n_species: int, n_moves: int, learn: int, n_items: int):
        r = rng_for(seed, "synthetic-universe")
        moves = [f"m{i:03d}" for i in range(n_moves)]
        data = {
            "format": "synthetic", "showdown_commit": None, "sp_total": 66, "sp_max": 32,
            "species": [{"id": f"s{i:03d}", "name": f"S{i:03d}", "base": f"s{i:03d}", "abilities": ["a0", "a1"],
                         "moves": sorted(r.sample(moves, learn)), "stones": [], "in_default_judge_pool": True}
                        for i in range(n_species)],
            "items": [f"i{i:03d}" for i in range(n_items)], "stones": [], "natures": [f"n{i:02d}" for i in range(25)],
            "aliases": {},
        }
        data["sha256"] = hashlib.sha256(json.dumps(data).encode()).hexdigest()
        super().__init__(data)
