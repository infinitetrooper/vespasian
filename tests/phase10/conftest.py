"""Shared fixtures for the Phase 10 fast tests (the open-source release; written before the code).

    golden_file      Phase 6's golden version exported once as a model file
"""
from __future__ import annotations

import pytest

# Fixed seeds (named so a scan of the fast tests finds them)
SEED_MODEL_FILE = 101001
SEED_LOCAL_GAME = 101002


@pytest.fixture(scope="session")
def golden_file(tmp_path_factory):
    from vespasian.league import export, golden

    dest = tmp_path_factory.mktemp("model-file") / "golden.safetensors"
    export.export_version(golden.GOLDEN, dest)
    return dest
