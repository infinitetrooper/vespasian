"""How long the three jobs of a run with V3's games (speed.rust_game_threads) worked, and waited on each other.

    python -m vespasian.league.waits RUN_DIR [--skip 1]       seconds per 1,000 games over the run, without its first updates

The trainer writes one line per learner update to trainer/waits.jsonl. A line covers the time since the line before it, or since
training went on. In seconds:
    wall              all of it
    choosing          the moves are chosen (the processor or the GPU answers a batch)
    joining           the choosing thread's other work: new games, answers handed over, ended games written to the ring
    waits_games       the choosing thread has nothing to answer: the games are still being played
    waits_teams       it waits for new teams to be made
    waits_learner     no move is chosen, because a full batch waits for the learner
    playing           the game threads play
    learning          the learner's update; the rest of the wall it waits for games, or reads them
and games, that ended; decisions, that were chosen, in how many calls of a model; stopped, the time training stood still before the line's first update: the self-tests, saving, and starting again.
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

JOBS = ("choosing", "waits_games", "waits_learner", "playing")      # measured where they happen, into `seconds`
TOTALS = ("games", "decisions", "calls", "waits_teams")             # the trainer's running totals


class Waits:
    def __init__(self, path) -> None:
        self.path = Path(path)
        self.seconds = dict.fromkeys(JOBS, 0.0)     # who measures one of them adds to it
        self.at = self.ended = None
        self.stopped = 0.0
        self.totals = {}

    def begin(self, totals: dict) -> None:
        """Training goes on."""
        self.at = time.perf_counter()
        self.stopped = 0.0 if self.ended is None else self.at - self.ended
        self.totals = totals
        self.seconds.update(dict.fromkeys(JOBS, 0.0))

    def line(self, update: int, updates: int, totals: dict, learning: float) -> None:
        """`updates` more are done, `update` in all; the last one took `learning` seconds."""
        now = time.perf_counter()
        wall, s, new = now - self.at, dict(self.seconds), {k: totals[k] - self.totals[k] for k in TOTALS}
        s["joining"] = wall - s["choosing"] - s["waits_games"] - s["waits_learner"] - new["waits_teams"]
        row = {"update": update, "updates": updates, **new, "wall": wall, **s, "learning": updates * learning,
               "stopped": self.stopped}
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps({k: round(v, 3) for k, v in row.items()}) + "\n")
        self.begin(totals)
        self.ended, self.stopped = now, 0.0


def summary(rows: list) -> dict:
    """Seconds per 1,000 games of every column."""
    games = sum(r["games"] for r in rows)
    if not games:
        raise ValueError("no game ended in these updates")
    calls = sum(r["calls"] for r in rows)
    return {"games": games, "updates": sum(r["updates"] for r in rows),
            "decisions per call": round(sum(r["decisions"] for r in rows) / max(calls, 1)),
            **{k: round(1000 * sum(r[k] for r in rows) / games, 2) for k in
               ("wall", "choosing", "joining", "waits_games", "waits_teams", "waits_learner", "playing", "learning", "stopped")}}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(prog="python -m vespasian.league.waits", description=__doc__.split("\n\n")[0])
    ap.add_argument("run_dir", type=Path)
    ap.add_argument("--skip", type=int, default=1, help="updates left out at the start")
    a = ap.parse_args()
    lines = (a.run_dir / "trainer" / "waits.jsonl").read_text().splitlines()
    print(json.dumps(summary([json.loads(x) for x in lines][a.skip:]), indent=1))
