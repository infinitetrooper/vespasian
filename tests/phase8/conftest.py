"""Shared fixtures for the Phase 8 fast tests (written before the code; docs/verification/phase-8.md).

Real positions (the exact bytes a match-mode worker sends) come from Phase 4's tools, as in tests/phase5/conftest.py:
    bot_rows      list of {obs4, opts, meta, block: bytes, n}   open sheets, both seats, preview and turns
"""
from __future__ import annotations

import pytest

# Fixed seeds (named so 8.0b's scan of the fast tests finds them)
SEED_SAMPLE_BOT = 81001
SEED_BRAIN = 81002
SEED_V0 = 8001


@pytest.fixture(scope="session")
def bot_rows():
    from tests.phase5.conftest import _rows

    return _rows(SEED_SAMPLE_BOT, "open", games=2)


@pytest.fixture(scope="session")
def tiny_model():
    from vespasian.model5.net import make_model5

    m = make_model5(SEED_BRAIN, {"width": 32, "layers": 1}, any_size=True)
    m.eval()
    return m
