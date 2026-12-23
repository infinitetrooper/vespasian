"""A team as plain data, its identity, and what counts as "the same team" (docs/team-builder-plan.md 3.4).

    {"mons": [{"species", "item", "ability", "moves": [ids], "nature", "sp": [hp, atk, def, spa, spd, spe]}]}

    canonical(team) -> the team with its Pokemon sorted by species and each one's moves sorted (a new object)
    team_id(team) -> the first 16 hex digits of the sha256 of the canonical JSON
    merge_key(team, level) -> str: two teams with the same key are one team at that level of LEVELS
"""
from __future__ import annotations

import hashlib
import json

FIELDS = ("species", "item", "ability", "moves", "nature", "sp")
# the fields two teams must share to be merged, loosest merging first
LEVELS = {
    "stats": ("species", "item", "ability", "moves"),
    "items": ("species", "ability", "moves"),
    "moves": ("species", "ability"),
    "six": ("species",),
}


def canonical(team: dict) -> dict:
    mons = [{**{f: m[f] for f in FIELDS}, "moves": sorted(m["moves"]), "sp": list(m["sp"])} for m in team["mons"]]
    return {"mons": sorted(mons, key=lambda m: m["species"])}


def _digest(x) -> str:
    return hashlib.sha256(json.dumps(x, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:16]


def team_id(team: dict) -> str:
    return _digest(canonical(team))


def merge_key(team: dict, level: str) -> str:
    if level not in LEVELS:
        raise ValueError(f"unknown merge level {level!r}; one of {', '.join(LEVELS)}")
    return _digest([[m[f] for f in LEVELS[level]] for m in canonical(team)["mons"]])
