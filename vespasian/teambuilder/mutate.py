"""Small random changes to a team (docs/team-builder-plan.md 4.4).

    mutate(team, universe, rng, donors, op=None, pool="all", lock=None, own=False) -> (child, {"op", "slot", "donor"})
        One operator on one Pokemon. op=None draws it by SHARES. `slot` is the Pokemon's place in the canonical parent,
        `donor` the index in `donors` of the team an import came from (else None). A Pokemon with nothing to change to
        (one ability, one move) gives the parent back; the caller redraws, as it does for any repeated team.
        lock: a species of the team that no operator may replace. Its set may change, also for a donor's set of the
        same species. own: change the locked Pokemon's own set, by OWN_SHARES.
    graft(team, mon, universe, rng) -> (child, {"op": "graft", "slot"})    `mon` with its set as it is, in the place of one
        Pokemon of `team`: the one of the same base species or with the same item if there is one
    violations(parent, child, how, donors) -> [what changed that this operator may not change]   (check C3)
"""
from __future__ import annotations

from vespasian.teambuilder.generate import random_mon
from vespasian.teambuilder.team import FIELDS, canonical

SHARES = {"stats": 0.30, "move": 0.20, "item": 0.15, "ability": 0.05, "species": 0.10, "import": 0.20}
NATURE_SHARE = 0.2          # of the stats operator: 1 time in 5 a new nature
OWN_SHARES = {"stats": 0.25, "move": 0.45, "item": 0.22, "ability": 0.08}
MAX_POINTS_MOVED = 8
REPLACES = ("species", "import")            # the operators that put another Pokemon in a place
MAY_CHANGE = {"stats": {"nature", "sp"}, "move": {"moves"}, "item": {"item"}, "ability": {"ability"}}


def _other(rng, options, current):
    """A random option that is not the current one, or the current one if there is no other."""
    rest = [x for x in options if x != current]
    return rng.choice(rest) if rest else current


def mutate(team: dict, universe, rng, donors: list[dict], *, op: str | None = None, pool: str = "all",
           lock: str | None = None, own: bool = False) -> tuple[dict, dict]:
    team = canonical(team)
    mons = team["mons"]
    if lock is not None and lock not in {m["species"] for m in mons}:
        raise ValueError(f"the team does not hold {lock}, so it cannot be locked")
    if own and lock is None:
        raise ValueError("own needs a locked species")
    shares = OWN_SHARES if own else SHARES
    op = op or rng.choices(list(shares), list(shares.values()))[0]
    slot = rng.randrange(len(mons))
    if own:
        slot = next(i for i, m in enumerate(mons) if m["species"] == lock)
    elif lock is not None and op in REPLACES:
        slot = rng.choice([i for i, m in enumerate(mons) if m["species"] != lock])
    donor = None
    if op == "import":
        donor = rng.randrange(len(donors))
        offered = donors[donor]["mons"]
        if lock is not None:        # another form of the locked Pokemon would have to take its place
            offered = [m for m in offered if m["species"] == lock or _base(universe, m) != universe.species[lock]["base"]]
        new = {**rng.choice(offered)}
        # Species Clause: a Pokemon the team already has can only take that one's place
        same = [i for i, m in enumerate(mons) if _base(universe, m) == _base(universe, new)]
        slot = same[0] if same else slot
    m = mons[slot]
    own = universe.species[m["species"]]
    held = {x["item"] for i, x in enumerate(mons) if i != slot}
    room = universe.stones(held) < universe.max_stones
    if op == "stats":
        if rng.random() < NATURE_SHARE:
            m["nature"] = _other(rng, universe.natures, m["nature"])
        else:
            sp = m["sp"]
            a = rng.choice([i for i in range(6) if sp[i] > 0])
            b = rng.choice([i for i in range(6) if i != a and sp[i] < universe.sp_max])
            k = min(rng.randint(1, MAX_POINTS_MOVED), sp[a], universe.sp_max - sp[b])
            sp[a] -= k
            sp[b] += k
    elif op == "move":
        free = [x for x in own["moves"] if x not in m["moves"]]
        if free:
            m["moves"][rng.randrange(len(m["moves"]))] = rng.choice(free)
    elif op == "item":
        m["item"] = _other(rng, [i for i in (*universe.items_for(m["species"]), *(own["stones"] if room else ())) if i not in held], m["item"])
    elif op == "ability":
        m["ability"] = _other(rng, own["abilities"], m["ability"])
    elif op == "species":
        bases = {_base(universe, x) for i, x in enumerate(mons) if i != slot}
        species = _other(rng, [i for i in universe.ids(pool) if universe.species[i]["base"] not in bases], m["species"])
        mons[slot] = random_mon(universe, rng, species, held)
    elif op == "import":
        if new["item"] in held or (universe.stones([new["item"]]) and not room):
            new["item"] = rng.choice([i for i in universe.items_for(new["species"]) if i not in held])
        mons[slot] = new
    else:
        raise ValueError(f"unknown operator {op!r}")
    return canonical(team), {"op": op, "slot": slot, "donor": donor}


def graft(team: dict, mon: dict, universe, rng) -> tuple[dict, dict]:
    mons = canonical(team)["mons"]
    same = [i for i, m in enumerate(mons) if _base(universe, m) == _base(universe, mon)]
    clash = [i for i, m in enumerate(mons) if m["item"] == mon["item"]]
    slot = (same or clash or [rng.randrange(len(mons))])[0]
    held = {m["item"] for i, m in enumerate(mons) if i != slot} | {mon["item"]}
    for i in clash:             # the newcomer keeps its item, so the teammate takes another one
        if i != slot:
            mons[i]["item"] = rng.choice([x for x in universe.items_for(mons[i]["species"]) if x not in held])
    mons[slot] = {**mon}
    while universe.stones(m["item"] for m in mons) > universe.max_stones and universe.stones([mon["item"]]):
        held = {m["item"] for m in mons}
        other = rng.choice([m for i, m in enumerate(mons) if i != slot and universe.stones([m["item"]])])
        other["item"] = rng.choice([x for x in universe.items_for(other["species"]) if x not in held])
    return canonical({"mons": mons}), {"op": "graft", "slot": slot}


def _base(universe, mon: dict) -> str:
    return universe.species[mon["species"]]["base"]


def violations(parent: dict, child: dict, how: dict, donors: list[dict]) -> list[str]:
    op, slot = how["op"], how["slot"]
    before, after = canonical(parent)["mons"], list(canonical(child)["mons"])
    out = []
    old = before.pop(slot)
    for m in before:                                # the other five are untouched
        if m in after:
            after.remove(m)
        else:
            out.append(f"{m['species']} changed, but the operator worked on {old['species']}")
    if len(after) != 1:
        return out or [f"{len(after)} Pokemon in the place of one"]
    new = after[0]
    if op in MAY_CHANGE:
        out += [f"{op} changed {f}" for f in FIELDS if new[f] != old[f] and f not in MAY_CHANGE[op]]
        if op == "move" and len(set(old["moves"]) - set(new["moves"])) > 1:
            out.append("more than one move changed")
        if op == "stats" and new["nature"] != old["nature"] and new["sp"] != old["sp"]:
            out.append("nature and stat points both changed")
    elif op == "import":
        same = [m for m in canonical(donors[how["donor"]])["mons"] if {**m, "item": new["item"]} == new]
        if not same:
            out.append(f"{new['species']} is not the donor's")
        elif same[0]["item"] != new["item"] and same[0]["item"] not in {m["item"] for m in before}:
            out.append("the donor's item was dropped with no clash")
    return out
