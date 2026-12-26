"""Random legal teams (docs/team-builder-plan.md 4.3). Nothing here reads usage data.

    random_mon(universe, rng, species, held) -> one random Pokemon; `held` is the items its teammates hold
    random_team(universe, rng, pool="all", must_include=None) -> team      must_include: a species it always holds
    gather(mon, sets, universe, rng, pool="all") -> team      `mon` with five species drawn evenly from the pool, each with
        one of its known sets ({species: [mon]}); an item a teammate already holds is replaced by a random free one
    fill(count, draw, validate, seen) -> ([Row], {"invalid": n, "repeated": n})
        `count` new valid teams: draw(index) -> (team, origin) for index 0, 1, 2, ...; a team the validator refuses,
        or one already in `seen`, is redrawn with the next index and counted. `seen` gains every team returned.
    fill_each(wants, draw, validate, seen) -> the same, one team for each entry of `wants`, in that order
        draw(want, attempt) -> (team, origin); a refused team is redrawn for the same want, with that want's next attempt
    validate(teams) -> [{"ok", "packed", "problems"}] is NodePool.validate, or accept_all for a made-up universe
"""
from __future__ import annotations

from collections import Counter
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


def random_team(universe, rng, *, pool: str = "all", must_include: str | None = None) -> dict:
    if must_include is not None and must_include not in universe.species:
        raise ValueError(f"{must_include} is not in the legal list")
    mons: list[dict] = []
    bases: set = set()
    while len(mons) < 6:
        species = must_include if must_include is not None and not mons else \
            rng.choice([i for i in universe.ids(pool) if universe.species[i]["base"] not in bases])
        bases.add(universe.species[species]["base"])
        mons.append(random_mon(universe, rng, species, {m["item"] for m in mons}))
    return canonical({"mons": mons})


def gather(mon: dict, sets: dict, universe, rng, pool: str = "all") -> dict:
    mons, bases = [mon], {universe.species[mon["species"]]["base"]}
    while len(mons) < 6:
        species = rng.choice([i for i in universe.ids(pool) if universe.species[i]["base"] not in bases])
        bases.add(universe.species[species]["base"])
        held = {m["item"] for m in mons}
        new = {**rng.choice(sets[species])} if sets.get(species) else random_mon(universe, rng, species, held)
        if new["item"] in held or (universe.stones([new["item"]]) and universe.stones(held) >= universe.max_stones):
            new["item"] = rng.choice([i for i in universe.items_for(species) if i not in held])
        mons.append(new)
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
        rows += [row for row in _checked(batch, validate, seen, redrawn) if row]
    return rows, redrawn


def fill_each(wants: list, draw, validate, seen: set) -> tuple[list[Row], dict]:
    rows: list[Row | None] = [None] * len(wants)
    redrawn = {"invalid": 0, "repeated": 0}
    attempts: Counter = Counter()
    limit = {want: MAX_DRAWS_PER_TEAM * n for want, n in Counter(wants).items()}
    while open_ := [k for k, row in enumerate(rows) if row is None]:
        batch = []
        for want in (wants[k] for k in open_):
            if attempts[want] >= limit[want]:
                raise RuntimeError(f"no new team for {want} after {attempts[want]} draws")
            batch.append(Row(*draw(want, attempts[want])))
            attempts[want] += 1
        for k, row in zip(open_, _checked(batch, validate, seen, redrawn)):
            rows[k] = row
    return rows, redrawn


def _checked(batch: list[Row], validate, seen: set, redrawn: dict) -> list[Row | None]:
    """The batch with its ids and packed forms, None in the place of a team that was refused or seen before."""
    out: list[Row | None] = []
    for row, reply in zip(batch, validate([r.team for r in batch])):
        row.id, row.packed = team_id(row.team), reply["packed"]
        reason = "invalid" if not reply["ok"] else "repeated" if row.id in seen else None
        if reason:
            redrawn[reason] += 1
        else:
            seen.add(row.id)
        out.append(None if reason else row)
    return out
