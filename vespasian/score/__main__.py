"""python -m vespasian.score: one score for every trial model (docs/scoring.md)."""
from __future__ import annotations

import argparse
import multiprocessing as mp
import os
from pathlib import Path

from vespasian.score import games, positions, report


def _make(model: str, name: str, first: int, last: int, seed: int, to: str) -> None:
    report._one_core()
    positions.make(games.load(model), first, last, seed=seed, to=Path(to) / f"positions-{name}-{first:05d}.npz")


def main() -> None:
    p = argparse.ArgumentParser(prog="python -m vespasian.score", description=__doc__)
    do = p.add_subparsers(dest="do", required=True)
    q = do.add_parser("positions", help="make fixed positions from a model's games against itself")
    q.add_argument("model"), q.add_argument("name"), q.add_argument("--games", type=int, default=2000), q.add_argument("--seed", type=int, required=True)
    q.add_argument("--panel", required=True)
    q = do.add_parser("panel", help="work out how strong the panel's members are")
    q.add_argument("--panel", required=True), q.add_argument("--out", required=True), q.add_argument("--pairs", type=int, default=1000)
    q = do.add_parser("run", help="score every model of a trial folder")
    q.add_argument("trial"), q.add_argument("--panel", required=True), q.add_argument("--out", required=True)
    for name, pairs, what in (("--pairs", 500, "team pairs (two games each) of a final model against each member"), ("--part-pairs", 200, "the same for a part-way model"),
                              ("--between", 200, "team pairs of every two final models"), ("--bot-pairs", 250, "team pairs of a final model against max-damage")):
        q.add_argument(name, type=int, default=pairs, help=what)
    q = do.add_parser("compare", help="some models' mean less others'")
    q.add_argument("out"), q.add_argument("--plus", required=True, help="run/final,run/final,..."), q.add_argument("--minus", required=True)
    for q in do.choices.values():
        q.add_argument("--jobs", type=int, default=os.cpu_count())
    a = p.parse_args()
    if a.do == "positions":
        with mp.get_context("spawn").Pool(a.jobs) as pool:
            pool.starmap(_make, [(a.model, a.name, i, min(i + 125, a.games // 2), a.seed, a.panel) for i in range(0, a.games // 2, 125)], chunksize=1)
    elif a.do == "panel":
        report.panel(a.panel, a.out, a.pairs, a.jobs)
    elif a.do == "run":
        report.run(a.trial, a.panel, a.out, pairs=a.pairs, part_pairs=a.part_pairs, between=a.between, bot_pairs=a.bot_pairs, jobs=a.jobs)
        print((Path(a.out) / "scores.md").read_text())
    else:
        for n, d in report.compare(a.out, a.plus.split(","), a.minus.split(",")).items():
            print(f"{n:28s} {d['difference']:+9.4f}  luck in the games +-{d['games']:.4f}" + (f"  with luck in training +-{d['runs']:.4f}" if d["runs"] else ""))


if __name__ == "__main__":
    main()
