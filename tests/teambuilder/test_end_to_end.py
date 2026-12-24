"""Every step on the real engine with a tiny real model (plan C16 at a smaller size, and the fallback mode). Needs Node
and both add-ons: run with VESPASIAN_TB_ENGINE=1."""
from __future__ import annotations

import json
import os

import pytest

from vespasian.teambuilder import __main__ as cli

pytestmark = pytest.mark.skipif(os.environ.get("VESPASIAN_TB_ENGINE") != "1", reason="VESPASIAN_TB_ENGINE is not 1")
TINY = ["--survivors", "8", "--children", "10", "--immigrants", "2", "--opponents", "4", "--panel", "6", "--generations",
        "1", "--finalists", "8", "--top", "4", "--games-per-pair", "2", "--top-up", "2", "--n", "20", "--field-size", "16"]


@pytest.mark.parametrize("matchups", ["preview", "games"])
def test_all(tmp_path, matchups):
    run = tmp_path / "run"
    assert cli.main(["all", "--judge", "golden", "--run", str(run), "--matchups", matchups, *TINY]) == 0
    d = json.loads((run / "report.json").read_text())
    files = sorted(p.name for p in (run / "teams").iterdir())
    assert files == ["all-teams.txt", *(f"rank-{k:03d}-{t['id']}.txt" for k, t in enumerate(d["teams"], 1))]
    text = (run / "teams" / "all-teams.txt").read_text()
    assert text.count("=== [gen9championsvgc2026regmd] Rank 00") == 4 and text.count("Ability: ") == 24
    assert (run / "tournament" / "summary_preview.json").exists() == (matchups == "preview")
    config = json.loads((run / "config.json").read_text())
    config["judge"]["weights_sha256"] = "0" * 64
    (run / "config.json").write_text(json.dumps(config))
    assert cli.main(["report", "--run", str(run)]) == 2, "another judge file under the same name is refused"
