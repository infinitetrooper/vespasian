"""Known/unknown markers and the rules flag (checks 4.11a, 4.12, 4.14a).

Under open team sheets every opponent detail is known. Under closed sheets engine/src/obs4 leaves every unrevealed
opponent item, ability and move out of the observation (null item / ability, only the revealed moves listed); this
module turns that into markers, and the encoder writes the detail's unknown value (the dictionary's 1, or 0 for a
number) wherever its marker reads unknown. Nothing here looks at anything the observation does not hold.

Beliefs (schema version 2, docs/v2-plan.md 2.5 and 2.6): in a closed game an opponent entry may carry the bot's guess of
what was not shown, belief = {item, itemP, ability, abilityP, moves: [{id, p}]}. The marker of a guessed detail is its
probability. Only details that are not shown are read from it; one that is null, left out or of probability 0 is
unknown. Without a belief on any opponent entry everything is as in version 1.

    rules(obs4) -> 'open' | 'closed'
    opp_known(obs4, k) -> {species, item, ability}     what is shown of opponent entry k
    believed(obs4) -> bool                             whether any opponent entry carries a belief
    details(obs4, mon) -> Details                      opponent entry's details, shown or guessed, with confidences
    UNKNOWN_SLOT = '?'                                   the move-name prefix of an unknown move slot (move[?1])
"""
from __future__ import annotations

from dataclasses import dataclass

UNKNOWN_SLOT = "?"


class EncodeError(ValueError):
    """Raised rather than encode anything the encoder cannot encode faithfully."""


def rules(obs4: dict) -> str:
    r = obs4.get("rules")
    if r not in ("open", "closed"):
        raise EncodeError(f"obs4.rules must be 'open' or 'closed', not {r!r}")
    return r


def opp_known(obs4: dict, mon: dict) -> dict:
    closed = rules(obs4) == "closed"
    item_known = mon.get("item") is not None
    ability_known = mon.get("ability") is not None
    if not closed and not (item_known and ability_known):
        raise EncodeError(f"open sheets but the observation leaves out a detail of {mon.get('name')}")
    return {"species": True, "item": item_known, "ability": ability_known}


@dataclass
class Details:
    item: str | None  # None: unknown (confidence 0)
    item_p: float
    ability: str | None
    ability_p: float
    guesses: list  # [(move id, confidence)] of the moves not shown, the surest first, equal ones by id

    @property
    def lowest(self) -> float:
        """The confidence of whatever uses both the item and the ability."""
        return min(self.item_p, self.ability_p)


def believed(obs4: dict) -> bool:
    return any(m.get("belief") is not None for m in obs4.get("opp") or [])


def _probability(p) -> float:
    if isinstance(p, bool) or not isinstance(p, (int, float)) or not 0 <= p <= 1:
        raise EncodeError(f"a belief's probability must be a number from 0 to 1, not {p!r}")
    return float(p)


def _guess(name, p) -> tuple:
    if name is None:
        return None, 0.0
    if not isinstance(name, str):
        raise EncodeError(f"a belief names {name!r}")
    p = _probability(p)
    return (name, p) if p > 0 else (None, 0.0)


def details(obs4: dict, mon: dict) -> Details:
    known = opp_known(obs4, mon)
    item, item_p = mon.get("item"), float(known["item"])
    ability, ability_p = mon.get("ability"), float(known["ability"])
    b = mon.get("belief")
    if b is None:
        return Details(item, item_p, ability, ability_p, [])
    if rules(obs4) != "closed":
        raise EncodeError("open sheets but the observation carries a belief")
    if not isinstance(b, dict):
        raise EncodeError(f"belief {b!r} is not an object")
    if not known["item"]:
        item, item_p = _guess(b.get("item"), b.get("itemP"))
    if not known["ability"]:
        ability, ability_p = _guess(b.get("ability"), b.get("abilityP"))
    shown = {mv["id"] for mv in mon.get("moves") or []}
    moves = b.get("moves")
    if not isinstance(moves, (list, type(None))):
        raise EncodeError("a belief's moves are not a list")
    guesses = {}
    for g in moves or []:
        mid = g.get("id") if isinstance(g, dict) else None
        if not isinstance(mid, str) or not mid:
            raise EncodeError(f"a belief's move {g!r} has no id")
        if mid in shown:
            continue
        if mid in guesses:
            raise EncodeError(f"a belief names the move {mid} twice")
        guesses[mid] = _probability(g.get("p"))
    return Details(item, item_p, ability, ability_p,
                   sorted(((m, p) for m, p in guesses.items() if p > 0), key=lambda x: (-x[1], x[0])))
