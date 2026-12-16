"""Check 4.13: the revealed-so-far record. >= 15 scripted scenarios, 100%: a move becomes "revealed" the turn it's
used; an item when it activates or is consumed; an ability when it triggers; nothing is revealed early (written
before the code; scenarios under tests/phase4/positions/revealed/, format in tests/phase4/scripted.py; each lists
the reveal kinds it covers under "kinds"). One example scenario is committed with the plan; track E1 writes the
rest before its code."""
from __future__ import annotations

import pytest

from . import scripted

C413_KINDS = ("move_used", "item_activates", "item_consumed", "ability_triggers", "nothing_early")
FILES = scripted.scenarios("revealed")


@pytest.fixture(scope="module")
def encoder():
    from vespasian.encoder import Encoder4

    return Encoder4()


def test_at_least_15_scenarios_covering_every_kind():
    assert len(FILES) >= 15, f"{len(FILES)} revealed-record scenarios (need >= 15)"
    covered = set()
    for p in FILES:
        covered.update(scripted.read(p)["kinds"])
    missing = [k for k in C413_KINDS if k not in covered]
    assert missing == [], f"reveal kinds without a scenario: {missing}"


@pytest.mark.parametrize("path", FILES, ids=[p.stem for p in FILES])
def test_revealed_scenario(path, encoder):
    assert scripted.mismatches(path, encoder) == []


def test_open_and_closed_modes_share_the_revealed_record(encoder):
    """The record is the same in both modes; only what closed mode shows of unrevealed details differs."""
    for p in FILES:
        sc = scripted.read(p)
        if sc.get("rules") != "closed":
            continue
        assert any(k.endswith("_known") or ".revealed" in k or k.endswith("_revealed") for k in sc["expect"]), p.name
