"""How fast V3's games are: decisions per second of the whole game side, the model left out (docs/battles.md).

    python -m vespasian.rsbattles.bench [--threads 1] [--games N] [--seconds 20] [--closed SHARE]

Games between MD V2's training teams, answered at random (rather with a decision's first choices, which are attacks). Counted: the
decisions the model would be asked, in the time after a warm-up in which every place has had a game.
"""
from __future__ import annotations

import argparse
import gzip
import json
import time

import numpy as np

from vespasian.rsbattles.pool import ANSWER, Pool
from vespasian.rsenc.build import ROOT


def run(threads: int, games: int | None, seconds: float, closed: float = 0.5, seed: int = 1) -> dict:
    games = games or 128 * threads
    pack = json.loads(gzip.decompress((ROOT / "data/packs/md-v2/pack.json.gz").read_bytes()))
    teams = [t["packed"] for t in pack["teams"] if t["split"] == "train"]
    rng = np.random.default_rng(seed)
    pool, started = Pool(threads), 0

    def more(k: int) -> list[dict]:
        nonlocal started
        out = []
        for _ in range(k):
            a, b = rng.integers(len(teams), size=2)
            out.append({"id": started, "seed": int(rng.integers(2**32)), "teams": [teams[a], teams[b]], "closed": bool(rng.random() < closed)})
            started += 1
        return out

    def play(for_s: float, new: list, answers) -> tuple:
        n = ended = steps = 0
        reasons, inside, t0 = {}, 0.0, time.perf_counter()
        while (t := time.perf_counter()) - t0 < for_s:
            batch = pool.step(answers, new)
            inside += time.perf_counter() - t
            rows = batch.rows
            answers = np.empty(len(rows), dtype=ANSWER)
            answers["game"], answers["q"], answers["choice"] = rows["game"], rows["q"], (rng.random(len(rows)) ** 2 * rows["n"]).astype(np.uint32)
            new = more(len(batch.ends))
            n, ended, steps = n + len(rows), ended + len(batch.ends), steps + 1
            for e in batch.ends:
                reasons[e["reason"]] = reasons.get(e["reason"], 0) + 1
        return new, answers, {"decisions": n, "games": ended, "seconds": inside, "steps": steps, "ends": reasons}

    new, answers, _ = play(seconds / 4, more(games), ())
    r = play(seconds, new, answers)[2]
    pool.close()
    return {"threads": threads, "games in play": games, "closed": closed, **r, "decisions per second": round(r["decisions"] / r["seconds"]),
            "us per decision and thread": round(1e6 * threads * r["seconds"] / r["decisions"])}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(prog="python -m vespasian.rsbattles.bench", description=__doc__.split("\n\n")[0])
    ap.add_argument("--threads", type=int, default=1)
    ap.add_argument("--games", type=int, help="in play at once (128 for each thread)")
    ap.add_argument("--seconds", type=float, default=20)
    ap.add_argument("--closed", type=float, default=0.5)
    print(json.dumps(run(**vars(ap.parse_args()))))
