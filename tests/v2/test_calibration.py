"""Are V2's guesses of hidden sets honest where the odds have enough to count? Of the guesses given chance p, about p must be right.

engine/test/v2_belief.test.js measures it on the committed tiny pack, for teams the odds never saw. That pack has about 5 train
teams for each form, and the odds add 10 made-up ones to every form, so for its own train teams it can only be less sure than
right. Here the same short search gives a pack with 6,000 train teams, as V2's own has 25,000.
"""
from __future__ import annotations

import json
import runpy
import subprocess
from pathlib import Path

from vespasian import odds
from vespasian.teambuilder import evolve, pack, universe
from vespasian.teambuilder.judge import SyntheticJudge
from vespasian.teambuilder.matchups import SyntheticMatchups
from vespasian.teambuilder.nodeproc import NodePool

ROOT = Path(__file__).resolve().parents[2]
TINY = runpy.run_path(str(ROOT / "tests/v2/fixtures/tiny-pack/make.py"))


def test_guesses_about_train_teams_are_right_as_often_as_they_say(tmp_path):
    with NodePool(2) as nodes:
        u = universe.load(universe.build(tmp_path / "universe.json"), "all")
        run = tmp_path / "run"
        evolve.search(run, u, SyntheticMatchups(SyntheticJudge(u, 1)), TINY["SEARCH"], 1, nodes.validate, log=lambda _: None)
        made = pack.build(run, u, nodes.validate, **{**TINY["SIZES"], "mutants": 4000, "legal": 2000}, name="calibration")
    file = pack.write(made, tmp_path / "pack", run / "universe.json")
    odds.build(file, tmp_path / "pack")
    out = subprocess.run(["node", str(ROOT / "engine/src/harness/closed_calibration.js"), "--pack", str(file), "--sets",
                          str(tmp_path / "pack" / "sets.json.gz"), "--split", "train"], capture_output=True, text=True, check=True, cwd=ROOT)
    rows = json.loads(out.stdout)
    row, = rows if isinstance(rows, list) else [rows]
    assert row["split"] == "train" and row["teams"] > 5000 and len(row["reveals"]) == 3
    for n, r in enumerate(row["reveals"]):
        assert r["bias"] < 0.02 and r["ece"] < 0.05, f"{n} shown: {r}"        # the tiny pack's limits were 0.02 and 0.14
