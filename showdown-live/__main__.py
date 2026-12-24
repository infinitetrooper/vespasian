"""python showdown-live start | results        the bot on Showdown (showdown-live/README.md)"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]

from showdown_live.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
