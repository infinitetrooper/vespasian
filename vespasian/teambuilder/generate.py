"""Random legal teams (docs/team-builder-plan.md 4.3). Nothing here reads usage data.

    random_mon(universe, rng, species, held) -> one random Pokemon; `held` is the items its teammates hold
    random_team(universe, rng, pool="all") -> team
    fill(count, draw, validate, seen) -> ([Row], {"invalid": n, "repeated": n})
        `count` new valid teams: draw(index) -> (team, origin) for index 0, 1, 2, ...; a team the validator refuses,
        or one already in `seen`, is redrawn with the next index and counted. `seen` gains every team returned.
    validate(teams) -> [{"ok", "packed", "problems"}] is NodePool.validate, or accept_all for a made-up universe
"""
from __future__ import annotations

from dataclasses import dataclass, field

from vespasian.teambuilder.team import canonical, team_id

STONE_SHARE = 0.5           # 4.3 step 3: a form with a Mega Stone takes it on a coin flip
MAX_DRAWS_PER_TEAM = 100    # fill gives up beyond this many draws per team asked for


@dataclass
class Row:
    """One team of a population (a line of population.jsonl, plus its packed form)."""
    team: dict
    origin: dict
    packed: str | None = None
    id: str = field(default="")


def random_spread(universe, rng) -> list[int]:
    sp = [0] * 6
    for _ in range(universe.sp_total):
        sp[rng.choice([i for i in range(6) if sp[i] < universe.sp_max])] += 1
    return sp


def random_mon(universe, rng, species: str, held: set) -> dict:
    s = universe.species[species]
    has_stone = any(i not in universe.items_set for i in held)
    if s["stones"] and not has_stone and rng.random() < STONE_SHARE:
        item = rng.choice(s["stones"])
    else:
        item = rng.choice([i for i in universe.items_for(species) if i not in held])
    return {"species": species, "item": item, "ability": rng.choice(s["abilities"]),
            "moves": sorted(rng.sample(s["moves"], min(4, len(s["moves"])))),
            "nature": rng.choice(universe.natures), "sp": random_spread(universe, rng)}


def random_team(universe, rng, *, pool: str = "all") -> dict:
    mons: list[dict] = []
    bases: set = set()
    while len(mons) < 6:
        species = rng.choice([i for i in universe.ids(pool) if universe.species[i]["base"] not in bases])
        bases.add(universe.species[species]["base"])
        mons.append(random_mon(universe, rng, species, {m["item"] for m in mons}))
    return canonical({"mons": mons})


def accept_all(teams: list[dict]) -> list[dict]:
    return [{"ok": True, "packed": None, "problems": []} for _ in teams]


def fill(count: int, draw, validate, seen: set) -> tuple[list[Row], dict]:
    rows: list[Row] = []
    redrawn = {"invalid": 0, "repeated": 0}
    index = 0
    while len(rows) < count:
        if index >= MAX_DRAWS_PER_TEAM * count:
            raise RuntimeError(f"only {len(rows)} of {count} new teams after {index} draws")
        batch = [Row(*draw(i)) for i in range(index, index + count - len(rows))]
        index += len(batch)
        for row, reply in zip(batch, validate([r.team for r in batch])):
            row.id, row.packed = team_id(row.team), reply["packed"]
            if not reply["ok"]:
                redrawn["invalid"] += 1
            elif row.id in seen:
                redrawn["repeated"] += 1
            else:
                seen.add(row.id)
                rows.append(row)
    return rows, redrawn
