"""Checks 4.14 (closed mode works and doesn't leak) and 4.15 (hidden spreads never appear) [B2, C11], at small
counts on fixed seeds (written before the code). Formal counts: 2,000 decisions (4.14a), 500 pairs (4.14b), 500
pairs with >= 100 at team preview, >= 100 on turn 1, >= 100 after turn 5 (4.15a), 500 pairs (4.15b).

Pairs come from `node engine/tools/positions4.js pairs --kind K --pairs N --seed S [--rules open|closed]
[--at preview|turn1|after5]`: one JSON line per pair {a: {obs4, opts}, b: {obs4, opts}, meta: {kind, turn, rules,
differs}}:
    item | move | ability   the two positions differ only in one opponent item, move or ability that has not been
                            revealed by the position (closed mode)
    spread                  the two differ only in the opponent's spread (Stat Points and/or nature) and everything
                            the player has been shown is identical
    spread-observed         the two differ only in the opponent's spread, and the spreads produced different
                            observations (4.15b)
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


def identical(encoder, pair):
    a = encoder.encode(pair["a"]["obs4"], pair["a"]["opts"])
    b = encoder.encode(pair["b"]["obs4"], pair["b"]["opts"])
    return [k for k in a if not np.array_equal(a[k], b[k])]


def test_closed_mode_marks_unrevealed_details_unknown(encoder, schema):
    """4.14a: with the rules flag 'closed', every unrevealed opponent detail is marked unknown and carries the unknown
    value."""
    rows = scripted.node_lines("sample", "--games", 3, "--seed", 4141, "--rules", "closed")
    assert rows
    checked = 0
    for row in rows:
        pos = encoder.encode(row["obs4"], row["opts"])
        ex = encoder.explain(pos)
        assert ex["field.rules"] == "closed"
        for k, v in ex.items():
            if k.startswith("opp:") and k.endswith("_known") and v is False:
                detail = k[: -len("_known")]
                assert ex.get(detail) in ("<unknown>", 0, 0.0, None), f"{detail} carries {ex.get(detail)!r} while unknown"
                checked += 1
    assert checked > 0, "no unrevealed detail seen in closed mode"


def test_closed_mode_shapes_equal_open_modes(encoder):
    """4.14c: shapes are the same in both modes."""
    closed = scripted.node_lines("sample", "--games", 1, "--seed", 4142, "--rules", "closed")
    shapes = {k: tuple(v) for k, v in encoder.shapes().items()}
    for row in closed:
        pos = encoder.encode(row["obs4"], row["opts"])
        assert {k: v.shape for k, v in pos.items()} == shapes


@pytest.mark.parametrize("kind", ["item", "move", "ability"])
def test_unrevealed_detail_pairs_encode_identically(encoder, kind):
    """4.14b (small): pairs differing only in an unrevealed opponent item, move or ability (closed mode)."""
    pairs = scripted.node_lines("pairs", "--kind", kind, "--pairs", 8, "--seed", 4143, "--rules", "closed")
    assert len(pairs) >= 8
    for p in pairs:
        assert identical(encoder, p) == [], p["meta"]


@pytest.mark.parametrize("rules", ["open", "closed"])
@pytest.mark.parametrize("at", ["preview", "turn1", "after5"])
def test_hidden_spread_pairs_encode_identically(encoder, rules, at):
    """4.15a (small): pairs differing only in the opponent's spread with everything shown identical."""
    pairs = scripted.node_lines("pairs", "--kind", "spread", "--pairs", 4, "--seed", 4151, "--rules", rules, "--at", at)
    assert len(pairs) >= 4
    for p in pairs:
        assert identical(encoder, p) == [], p["meta"]


def test_spreads_with_different_observations_differ_only_in_observed_fields(encoder, schema):
    """4.15b (small): where the spreads produced different observations, only fields the schema marks observed
    (observed values or narrowed odds) may differ."""
    observed = {(f["tensor"], f["column"]) for f in schema["fields"] if f["observed"]}
    pairs = scripted.node_lines("pairs", "--kind", "spread-observed", "--pairs", 8, "--seed", 4152)
    assert len(pairs) >= 8
    for p in pairs:
        a = encoder.encode(p["a"]["obs4"], p["a"]["opts"])
        b = encoder.encode(p["b"]["obs4"], p["b"]["opts"])
        for f in schema["fields"]:
            if (f["tensor"], f["column"]) in observed:
                continue
            assert np.array_equal(a[f["tensor"]][..., f["column"]], b[f["tensor"]][..., f["column"]]), \
                (p["meta"], f["group"], f["name"])
