"""Checks 4.7b, 4.9, 4.10, 4.12 and the behaviour half of 4.26b, at small counts on fixed seeds (written before the
code). The formal counts (100,000 decisions, 2,000 games, 1,000 mirrored positions) run in `verify phase-4`.

Positions come from `node engine/tools/positions4.js`:
    sample --games N --seed S [--rules open|closed]   one JSON line per decision of both seats of N random games
                                                      (teams from the Phase 4 generator): {obs4, opts, meta}
    mirror --positions N --seed S                     one JSON line per compared position: {p1: {obs4, opts},
                                                      p2: {obs4, opts}, meta} where p2's is the mirrored game's
                                                      (teams swapped, choices mirrored, same seed; decisions.md,
                                                      "Phase 4 mirrored positions (4.10)")
"""
from __future__ import annotations

import numpy as np
import pytest

from . import scripted


@pytest.fixture(scope="module")
def encoder():
    from vespasian.encoder import Encoder4

    return Encoder4()


@pytest.fixture(scope="module")
def schema():
    from vespasian.encoder import schema

    return schema.build()


@pytest.fixture(scope="module")
def sample():
    return scripted.node_lines("sample", "--games", 4, "--seed", 4091, "--rules", "open")


def marker_names(schema):
    return {(f["group"], f["marker"]) for f in schema["fields"] if f.get("marker")}


def test_shapes_are_identical_across_decisions(encoder, sample):
    """4.7b: every decision (preview and turns, both seats) encodes to the same shapes, equal to the schema's."""
    want = encoder.shapes()
    assert len(sample) >= 50
    seen_preview = seen_turn = False
    for row in sample:
        pos = encoder.encode(row["obs4"], row["opts"])
        assert {k: tuple(v.shape) for k, v in pos.items()} == {k: tuple(s) for k, s in want.items()}
        seen_preview |= bool(row["obs4"]["preview"])
        seen_turn |= not row["obs4"]["preview"]
    assert seen_preview and seen_turn


def test_nothing_malformed(encoder, schema, sample):
    """4.9: 0 NaN or infinite; every number within its declared range; 0 unknown IDs for dictionary entries."""
    for row in sample:
        pos = encoder.encode(row["obs4"], row["opts"])
        for k, v in pos.items():
            assert np.isfinite(v).all(), k
        for f in schema["fields"]:
            col = pos[f["tensor"]][..., f["column"]]
            mask = pos.get(schema["tensors"][f["tensor"]].get("rows_mask")) if schema["tensors"][f["tensor"]].get(
                "rows_mask") else None
            vals = col[mask.astype(bool)] if mask is not None else col
            if f["kind"] == "cat":
                assert (vals >= 0).all(), f["name"]
                if f["vocab"] in ("species", "moves", "items", "abilities", "types"):
                    assert not (vals == 1).any(), f"unknown dictionary ID in {f['group']}.{f['name']} (open sheets)"
            else:
                lo, hi = f["range"]
                assert ((vals >= lo) & (vals <= hi)).all(), f"{f['group']}.{f['name']} outside [{lo}, {hi}]"


def test_open_sheets_markers_always_known(encoder, schema, sample):
    """4.12: in open-sheet decisions every marker reads known and the rules flag reads open."""
    marks = marker_names(schema)
    for row in sample:
        pos = encoder.encode(row["obs4"], row["opts"])
        ex = encoder.explain(pos)
        assert ex["field.rules"] == "open"
        for f in schema["fields"]:
            if (f["group"], f["name"]) in marks:
                col = pos[f["tensor"]][..., f["column"]]
                mask_name = schema["tensors"][f["tensor"]].get("rows_mask")
                vals = col[pos[mask_name].astype(bool)] if mask_name else col
                assert (vals == 1).all(), f"marker {f['group']}.{f['name']} reads unknown under open sheets"


def test_both_seats_see_the_same_thing(encoder):
    """4.10: a position from player 1's side equals the mirrored position from player 2's side (identical arrays)."""
    rows = scripted.node_lines("mirror", "--positions", 30, "--seed", 4101)
    assert len(rows) >= 30
    for r in rows:
        a = encoder.encode(r["p1"]["obs4"], r["p1"]["opts"])
        b = encoder.encode(r["p2"]["obs4"], r["p2"]["opts"])
        for k in a:
            assert np.array_equal(a[k], b[k]), (r["meta"], k)


def test_shuffling_team_and_move_order_changes_nothing_but_order(encoder, sample):
    """4.26b: shuffling the team order and each Pokémon's move order changes no named value (explain() is keyed by
    species and move, not by list position)."""
    from vespasian.encoder import shuffle_position

    for i, row in enumerate(sample[:40]):
        obs4, opts = shuffle_position(row["obs4"], row["opts"], seed=1000 + i)
        a = encoder.explain(encoder.encode(row["obs4"], row["opts"]))
        b = encoder.explain(encoder.encode(obs4, opts))
        assert a == b, row["meta"]
