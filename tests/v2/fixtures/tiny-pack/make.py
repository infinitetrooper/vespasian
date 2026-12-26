"""Makes the tiny team pack in this folder: python tests/v2/fixtures/tiny-pack/make.py [OUT]   (default: this folder)

A real pack over the whole legal list (289 forms), checked by pack.check like any other, for the tests that need one.
Its teams come from a short search with a made-up judge, so their Elo means nothing. It is marked as a test pack: the
rules are those of a real pack, the floors are lower, and a real run refuses it. Needs Node.

It asks for 60 top, 60 mutant and 40 legal teams. Every form must be in 2 train teams of section top and in a held-out
team, and 60 teams have only 360 places, so each form's best teams and the held-out repairs add to that.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[3]))

from vespasian.teambuilder import evolve, pack, universe        # noqa: E402
from vespasian.teambuilder.judge import SyntheticJudge          # noqa: E402
from vespasian.teambuilder.matchups import SyntheticMatchups    # noqa: E402
from vespasian.teambuilder.nodeproc import NodePool             # noqa: E402

SEARCH = evolve.Settings(survivors=60, children=60, immigrants=10, opponents=8, panel=32, generations=2, judge_pool="all",
                         niche_keep=3, niche_children=4, niche_screen=2, niche_pass=1, six_keep=4)
SIZES = dict(top=60, coverage=3, mutants=60, legal=40, heldout_share=0.1, seed=1, test=True)


def make(out) -> Path:
    with tempfile.TemporaryDirectory() as d, NodePool(2) as nodes:
        u = universe.load(universe.build(Path(d) / "universe.json"), "all")
        run = Path(d) / "run"
        evolve.search(run, u, SyntheticMatchups(SyntheticJudge(u, 1)), SEARCH, 1, nodes.validate, log=lambda _: None)
        made = pack.build(run, u, nodes.validate, **SIZES, name="tiny-pack")
        problems = pack.check(made, u, nodes.import_texts)
        if problems:
            raise SystemExit("\n".join(problems))
        return pack.write(made, out, run / "universe.json")


if __name__ == "__main__":
    file = make(sys.argv[1] if len(sys.argv) > 1 else HERE)
    print(file, file.stat().st_size, pack.load(file)["counts"])
