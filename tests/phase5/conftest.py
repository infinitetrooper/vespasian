"""Shared fixtures for the Phase 5 fast tests (written before the code; docs/verification/phase-5.md).

Real positions come from Phase 4's tools, one process at a time:
    node engine/tools/positions4.js sample --games N --seed S --rules open|closed   {obs4 (facts inside), opts, meta}
    node engine/tools/encoder_rs.js filter                                         adds `rs`: the Rust wire block
so every position here has the exact bytes a match-mode worker would send (check 4.28 proves the two encoders equal).

    real_rows          list of {obs4, opts, meta, block: bytes, n}       open sheets, both seats, preview and turns
    real_closed_rows   the same under closed sheets
    decoded(rows)      [wire.decode(block) with .n set]  (what vespasian.rsenc.frames.Arrays4.position gives)
"""
from __future__ import annotations

import base64

import pytest

# Fixed seeds (named so 5.0b's scan of the fast tests finds them)
SEED_SAMPLE_OPEN = 51001
SEED_SAMPLE_CLOSED = 51002


def _rows(seed: int, rules: str, games: int = 3) -> list[dict]:
    from tests.phase4 import scripted
    from vespasian.rsenc import client

    lines = scripted.node_lines("sample", "--games", games, "--seed", seed, "--rules", rules)
    out = []
    for r in client.filter_rows(lines):
        if "rs" not in r:
            raise RuntimeError(f"the Rust encoder refused a sampled position: {r.get('rs_error')}")
        out.append({"obs4": r["obs4"], "opts": r["opts"], "meta": r.get("meta"),
                    "block": base64.b64decode(r["rs"]), "n": len(r["opts"])})
    return out


@pytest.fixture(scope="session")
def real_rows():
    return _rows(SEED_SAMPLE_OPEN, "open")


@pytest.fixture(scope="session")
def real_closed_rows():
    return _rows(SEED_SAMPLE_CLOSED, "closed", games=2)


def decoded(rows):
    from vespasian.rsenc import wire

    out = []
    for r in rows:
        a = wire.decode(r["block"])
        a.n = r["n"]
        a.kind = "preview" if r["obs4"].get("preview") else "turn"
        out.append(a)
    return out


@pytest.fixture(scope="session")
def real_arrays(real_rows):
    return decoded(real_rows)


@pytest.fixture(scope="session")
def multi(real_rows, real_arrays):
    """The decisions with more than one legal option (the only ones the model is ever asked about)."""
    keep = [i for i, r in enumerate(real_rows) if r["n"] > 1]
    return [real_rows[i] for i in keep], [real_arrays[i] for i in keep]
