"""The history and counter fields of the encoder's schema [C7] (check 4.25). STUB: track E2 fills FIELDS and TENSORS;
vespasian/encoder/schema.py (track E1) adds them to the schema as the "history" group.

    FIELDS   list of field dicts in the schema's form (name, group="history", tensor, column, kind, vocab | range,
             side, opp_detail, marker, name_id, observed, unknown_value, version)
    TENSORS  {tensor name: {"shape": [...], "dtype": str}} for the history tensors
"""
from __future__ import annotations

FIELDS: list[dict] = []  # STUB: track E2
TENSORS: dict[str, dict] = {}  # STUB: track E2
