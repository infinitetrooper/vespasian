"""Known/unknown markers and the rules flag (checks 4.11a, 4.12, 4.14a).

Under open team sheets every opponent detail is known. Under closed sheets engine/src/obs4 leaves every unrevealed
opponent item, ability and move out of the observation (null item / ability, only the revealed moves listed); this
module turns that into markers, and the encoder writes the detail's unknown value (the dictionary's 1, or 0 for a
number) wherever its marker reads unknown. Nothing here looks at anything the observation does not hold.

    rules(obs4) -> 'open' | 'closed'
    opp_known(obs4, k) -> {species, item, ability}     markers of opponent entry k
    UNKNOWN_SLOT = '?'                                   the move-name prefix of an unknown move slot (move[?1])
"""
from __future__ import annotations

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
