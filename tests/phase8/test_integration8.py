"""The league's plateau summary names the real play command for the best version."""
from __future__ import annotations

from pathlib import Path


def test_plateau_summary_names_the_play_command(tmp_path):
    from vespasian.league import loop

    text = Path(loop.__file__).read_text()
    assert "python showdown-live start --league" in text
