"""Check 4.8: >= 50 scripted battle positions with hand-written expected values for every field group the plan
lists, 100% match (written before the code; scenarios under tests/phase4/positions/values/, format in
tests/phase4/scripted.py). One example scenario is committed with the plan; track E1 writes the rest before its
code. The formal run (`verify phase-4`, check 4.8) runs the same scenarios."""
from __future__ import annotations

import pytest

from . import scripted

C48_GROUPS = ("hp", "status", "boosts", "item", "ability", "moves", "mega_state", "mega_available",
              "active_bench_fainted", "brought_seen", "weather", "terrain", "trick_room", "tailwind", "screens",
              "turn", "facts")
FILES = scripted.scenarios("values")


@pytest.fixture(scope="module")
def encoder():
    from vespasian.encoder import Encoder4

    return Encoder4()


def test_at_least_50_scenarios_covering_every_field_group():
    assert len(FILES) >= 50, f"{len(FILES)} scripted value positions (need >= 50)"
    covered = set()
    for p in FILES:
        sc = scripted.read(p)
        assert sc["expect"], f"{p.name}: no expected values"
        covered.update(sc["groups"])
    missing = [g for g in C48_GROUPS if g not in covered]
    assert missing == [], f"field groups without a scripted position: {missing}"


@pytest.mark.parametrize("path", FILES, ids=[p.stem for p in FILES])
def test_scripted_position(path, encoder):
    assert scripted.mismatches(path, encoder) == []
