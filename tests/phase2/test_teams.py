"""The 8 fixed teams of the thin slice (check 2.0a; agreed default "Phase 2's 8 fixed teams").

Contract (vespasian/thin/teams.py; validation through engine/tools/fixed_teams.js):
  TOP_N = 20
  build_fixed_teams(table=data/stats-table.json.gz) -> list of 8 dicts
      {"packed": Showdown packed team, "sets": [6 sets {species, item, ability, moves, nature, evs}],
       "mega_holder": the species holding the team's Mega Stone, "changes": ["<species>: <what and why>"]}
      Rules (decisions.md, "Phase 2 fixed teams"): the top 20 pool entries in pool order; the ones whose most
      common item is a Mega Stone are the holders, team i gets holder i mod (number of holders); the other 5
      places from the non-Mega entries in a fixed round-robin; each set = the entry's most common ability,
      4 moves, item and spread in the stats table, except where the validator forces the next most common
      legal choice (each such change listed in "changes" and naming the species).
  validate_packed(packed_teams) -> list of problem lists (one per team; empty = accepted by Reg M-D)
  is_mega_stone(item) -> bool (from Showdown's item data)
  load_fixed_teams(out_dir=runs/phase-2) -> the same list, built once and cached in out_dir/teams.json
"""
from __future__ import annotations

import gzip
import json
import re

import pytest

STATS = "data/stats-table.json.gz"


def _id(s):
    return re.sub(r"[^a-z0-9]+", "", str(s).lower())


@pytest.fixture(scope="module")
def table():
    from pathlib import Path

    return json.loads(gzip.open(Path(__file__).resolve().parents[2] / STATS).read())


@pytest.fixture(scope="module")
def teams():
    from vespasian.thin.teams import build_fixed_teams

    return build_fixed_teams()


def _top(d, k=1, skip=("",)):
    return [x for x, _ in sorted(d.items(), key=lambda kv: (-kv[1], kv[0])) if x not in skip][:k]


def test_eight_teams_of_six_from_the_top_twenty(teams, table):
    top20 = table["pool"][:20]
    assert len(teams) == 8
    used = set()
    for t in teams:
        species = [s["species"] for s in t["sets"]]
        assert len(species) == 6 and len(set(species)) == 6
        for sp in species:
            assert sp in top20, sp
        used |= set(species)
    assert used == set(top20)  # all 20 are used


def test_exactly_one_mega_stone_holder_per_team(teams):
    from vespasian.thin.teams import is_mega_stone

    for t in teams:
        holders = [s["species"] for s in t["sets"] if is_mega_stone(s["item"])]
        assert holders == [t["mega_holder"]], (holders, t["mega_holder"])


def test_sets_are_the_most_common_unless_a_change_is_listed(teams, table):
    for t in teams:
        changed = {c.split(":", 1)[0].strip() for c in t["changes"]}
        for s in t["sets"]:
            row = table["entries"][s["species"]]
            if s["species"] in changed:
                continue
            assert _id(s["ability"]) == _top(row["abilities"])[0], s["species"]
            assert {_id(m) for m in s["moves"]} == set(_top(row["moves"], 4)), s["species"]
            assert _id(s["item"]) == _top(row["items"], skip=("", "nothing"))[0], s["species"]
            nature, sp = _top(row["spreads"])[0].split(":")
            assert s["nature"] == nature
            assert [s["evs"][k] for k in ("hp", "atk", "def", "spa", "spd", "spe")] == [int(x) for x in sp.split("/")]


def test_every_team_is_accepted_by_the_reg_md_validator(teams):
    from vespasian.thin.teams import validate_packed

    problems = validate_packed([t["packed"] for t in teams])
    assert problems == [[]] * 8, problems


def test_the_build_is_deterministic(teams):
    from vespasian.thin.teams import build_fixed_teams

    again = build_fixed_teams()
    assert [t["packed"] for t in again] == [t["packed"] for t in teams]


def test_validator_catches_a_bad_team(teams):
    from vespasian.thin.teams import validate_packed

    bad = teams[0]["packed"].replace(teams[0]["sets"][1]["species"], "Notapokemon", 1)
    assert validate_packed([bad])[0]
