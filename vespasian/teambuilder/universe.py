"""What a team may be made of: the legal list, or a made-up one for tests (docs/team-builder-plan.md 3.3, 4.8).

    build(out) -> Path                      runs engine/src/teambuilder/legality.js, which writes universe.json
    load(path, judge_pool="default", counted=False) -> Universe
    Universe(data, judge_pool="default", counted=False)
        .species   {id: {id, name, base, abilities, moves, stones, in_default_judge_pool, ...}}
        .items     non-stone items; .natures; .sp_total, .sp_max; .sha256
        .ids(pool) the species ids a team may use: pool "all" or "judge" (sorted)
        .outside(team) how many of the team's Pokemon the judge never trained on
        .uncounted(team)  names of what the calculator can't work out in a team ([] for a clean one)
        counted: leave all of that out: nothing on UNCOUNTED, and no Pokemon without a row in the stats table. .species
            still names every Pokemon, so that older runs can be read; .ids() gives only those a team may use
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


# What makes the calculator leave facts out of the position ("not computed", decisions.md C12) just by being on a team.
# The judge then plays partly blind, and a search for its best team finds that blind spot instead of a good team.
# tests/teambuilder/test_counted.py checks the list against the calculator, one legal thing at a time.
UNCOUNTED = {
    "abilities": ("illusion",                               # every damage fact of the other side
                  "stancechange"),                          # the range of every hit on it
    "items": ("focusband",),                                # a random draw decides whether the holder survives
    "moves": ("guardsplit", "powersplit", "speedswap",      # they change stored stats: every fact about a hidden spread
              "electroball", "gyroball", "shellsidearm",    # they read more of a hidden spread than one stat
              "crushgrip", "dragonenergy", "endeavor", "eruption", "finalgambit", "fissure", "flail", "guillotine",
              "hardpress", "horndrill", "reversal", "sheercold", "superfang", "waterspout",     # they read exact HP
              "ficklebeam",                                 # its power is a random draw
              "round"),                                     # its power depends on who else uses it, and when
}


def rng_for(seed, purpose: str, *index) -> random.Random:
    """The one source of randomness: a generator named by what it is for, so no random state is ever saved (3.7)."""
    text = ":".join(map(str, (seed, purpose, *index)))
    return random.Random(int.from_bytes(hashlib.sha256(text.encode()).digest()))


def build(out) -> Path:
    p = subprocess.run(["node", str(LEGALITY), str(Path(out).resolve())], cwd=ROOT, capture_output=True, text=True)
    if p.returncode:
        raise RuntimeError(f"legality.js failed: {p.stderr.strip()}")
    return Path(out)


def load(path, judge_pool: str = "default", counted: bool = False) -> Universe:
    return Universe(json.loads(Path(path).read_text()), judge_pool, counted)


class Universe:
    def __init__(self, data: dict, judge_pool: str = "default", counted: bool = False):
        self.data, self.counted = data, counted
        self.species = {s["id"]: s for s in data["species"]}
        self.items = data["items"]
        self._no_row = {i for i, s in self.species.items() if not s["in_default_judge_pool"]}
        if counted:
            self.species = {i: {**s, **{k: [x for x in s[k] if x not in UNCOUNTED[k]] for k in ("abilities", "moves")}}
                            for i, s in self.species.items()}
            self.items = [x for x in self.items if x not in UNCOUNTED["items"]]
        self.items_set = frozenset(self.items)
        self.natures = data["natures"]
        self.sp_total, self.sp_max = data["sp_total"], data["sp_max"]
        self.sha256 = data["sha256"]
        self.judge_pool = self._pool(judge_pool)
        usable = [i for i, s in self.species.items() if not counted or
                  (i not in self._no_row and s["abilities"] and s["moves"])]
        self._ids = {"all": sorted(usable), "judge": sorted(self.judge_pool & set(usable))}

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

    def uncounted(self, team: dict) -> list[str]:
        out = []
        for m in team["mons"]:
            out += [self.species[m["species"]]["name"]] if m["species"] in self._no_row else []
            out += [x for x in (m["item"], m["ability"], *m["moves"]) if any(x in v for v in UNCOUNTED.values())]
        return out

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
