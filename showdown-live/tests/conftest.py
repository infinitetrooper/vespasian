"""Shared set-up of the showdown-live tests. They only ever connect to this computer: `start` refuses any other server
while SHOWDOWN_LIVE_LOOPBACK_ONLY is set, and every process a test starts inherits it."""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (str(ROOT), str(ROOT / "showdown-live")):
    if p not in sys.path:
        sys.path.insert(0, p)
os.environ["SHOWDOWN_LIVE_LOOPBACK_ONLY"] = "1"

from tests.phase10.conftest import golden_file  # noqa: E402,F401  (shared fixtures)
from tests.phase8.conftest import bot_rows, tiny_model  # noqa: E402,F401
