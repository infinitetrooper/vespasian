"""Decodes the Rust encoder's wire block into the arrays Encoder4 gives (design: docs/verification/phase-4.md,
"Rust encoder", "Wire format"). STATUS: interface only; every function raises NotBuilt until the Rust encoder is
written (the tests in tests/phase4/test_rsenc*.py were written first and fail until then).

    decode(block: bytes) -> Arrays          a dict {tensor name: numpy array} with exactly Encoder4's tensors (masks
                                            included), dtypes (int64, float32, bool) and shapes; .hidden (names hidden)
                                            and .dropped_illusion (facts left out, Illusion). Refuses (WireError) a
                                            block with another magic, wire version, schema version or schema id, or
                                            whose length does not match its counts.
    expected() -> dict                      {"schema_sha256", "schema_version", "wire_version"}: what a worker's
                                            encoder must report in its hello frame (the bridge refuses any other)

Block layout (little-endian): 'V4EN' | u16 wire version | u16 schema version | 8 bytes: sha256(schema.json)[:8] |
u8 flags (bit 0 names hidden) | u8 rows of slot a's options | u8 rows of slot b's | u8 preview rows | u16 fact rows |
u16 joint rows | u16 facts left out (Illusion) | 12 x u8 moves per token | u16 0 | then every tensor in sorted-name
order, masks left out (each mask is its rows' prefix, from the counts): categorical (int64) tensors as u16, number
tensors as f32, padded tensors (fact_*, joint, preview_opt, sopt_* per field slot) only their used rows.
"""
from __future__ import annotations

WIRE_VERSION = 1
MAGIC = b"V4EN"
HEADER_LEN = 40


class NotBuilt(RuntimeError):
    pass


class WireError(ValueError):
    """A block this decoder must not read: wrong magic, version, schema id, or length."""


def decode(block: bytes):
    raise NotBuilt("vespasian.rsenc.wire.decode: the Rust encoder's wire decoder is not built yet")


def expected() -> dict:
    raise NotBuilt("vespasian.rsenc.wire.expected: not built yet")
