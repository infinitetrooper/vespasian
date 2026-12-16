"""Encodes obs4's history and counters (engine/src/obs4/history.js's snapshot) into the history tensors declared in
vespasian/encoder/schema_history.py [C7] (check 4.25). STUB: track E2 builds it.

    encode_history(snapshot, token_of) -> {tensor name: numpy array}
        snapshot  {last: [T0, T1], mons: {...}, field: {...}} (see engine/src/obs4/history.js)
        token_of  {'own:<key>' | 'opp:<key>': token index 0-11} for this decision's tokens (so references survive the
                  per-game shuffle)
"""
from __future__ import annotations


def encode_history(snapshot: dict, token_of: dict) -> dict:
    # STUB: track E2. Matches the stub schema (no history tensors yet).
    return {}
