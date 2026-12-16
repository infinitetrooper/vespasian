"""Check 4.25 [C7]: counters and the last 2 turns (written before the code).

(a) >= 30 scripted positions, 100%: turns left on weather, terrain, Trick Room, Tailwind and screens; Protect
    streak; first turn on the field; last move used by each Pokémon; move locks and their timers; for each of the
    last 2 turns each side's actions and targets, who moved first, and damage dealt as % of HP. Scenarios under
    tests/phase4/positions/history/ (format in tests/phase4/scripted.py; each lists its "topics").
(b) Built from the player's view only: pairs differing only in unobserved information encode identically (formal:
    200 pairs; here a small count on a fixed seed).
Unit tests of vespasian.encoder.history run inside track E2; the scripted and pair tests need the whole encoder
(track E1's) and pass once the tracks are merged.
"""
from __future__ import annotations

import numpy as np
import pytest

from . import scripted

C425_TOPICS = ("weather_turns_left", "terrain_turns_left", "trick_room_turns_left", "tailwind_turns_left",
               "screen_turns_left", "protect_streak", "first_turn", "last_move", "locks_and_timers",
               "last2_actions", "last2_targets", "last2_first", "last2_damage")
FILES = scripted.scenarios("history")


@pytest.fixture(scope="module")
def encoder():
    from vespasian.encoder import Encoder4

    return Encoder4()


def test_history_fields_are_declared():
    """The history group (vespasian/encoder/schema_history.py) is in the schema, with every field versioned."""
    from vespasian.encoder import schema, schema_history

    assert schema_history.FIELDS, "no history fields declared"
    hist = [f for f in schema.build()["fields"] if f["group"] == "history"]
    assert len(hist) == len(schema_history.FIELDS)


def test_encode_history_unit():
    """vespasian.encoder.history turns an obs4 history/counters snapshot into the declared columns."""
    from vespasian.encoder import history, schema_history

    empty = {"last": [None, None], "mons": {}, "field": {}}
    out = history.encode_history(empty, token_of={})
    assert schema_history.TENSORS, "no history tensors declared"
    assert set(out) == set(schema_history.TENSORS)
    for name, arr in out.items():
        assert arr.shape == tuple(schema_history.TENSORS[name]["shape"]), name
        assert np.isfinite(arr).all()


def test_at_least_30_scenarios_covering_every_topic():
    assert len(FILES) >= 30, f"{len(FILES)} scripted history positions (need >= 30)"
    covered = set()
    for p in FILES:
        covered.update(scripted.read(p)["topics"])
    missing = [t for t in C425_TOPICS if t not in covered]
    assert missing == [], f"4.25 topics without a scripted position: {missing}"


@pytest.mark.parametrize("path", FILES, ids=[p.stem for p in FILES])
def test_history_scenario(path, encoder):
    assert scripted.mismatches(path, encoder) == []


def test_unobserved_pairs_encode_identically(encoder):
    """4.25b (small): pairs differing only in information the player has not observed."""
    pairs = scripted.node_lines("pairs", "--kind", "unobserved", "--pairs", 12, "--seed", 4251)
    assert len(pairs) >= 12
    for p in pairs:
        a = encoder.encode(p["a"]["obs4"], p["a"]["opts"])
        b = encoder.encode(p["b"]["obs4"], p["b"]["opts"])
        assert a.keys() == b.keys()
        for k in a:
            assert np.array_equal(a[k], b[k]), (p["meta"], k)
