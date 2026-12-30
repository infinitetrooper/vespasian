"""The whole-game comparison of V3's games with Showdown and today's inputs (docs/battles.md).

    python -m vespasian.rsbattles.identity --games 20000 --seed 1 [--jobs 4] [--control NAME]

engine/src/harness/battles_games.js plays games on today's path and writes down every decision; the pool plays the same games with the
same answers, many at a time. Compared: every decision (whose, round, number, kind, how many choices, names hidden, token keys, input
rows), every choice sent, forced ones and refusals too, the end, and the replay record. One JSON report; exit code 1 when anything
differs. `different` holds the first of them. `screens`: decisions today's encoder refuses, so their rows can't be compared
(docs/inputs.md, Court Change). `today failed`: games that today's path could not finish; another is played in place of each.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from vespasian.rsbattles.pool import KINDS, SIDES, Pool
from vespasian.rsenc.build import ROOT

AT_ONCE = 64  # games in one pool
# Faults the comparison must notice. Each changes what the pool is given or gives.
CONTROLS = {
    "seed": lambda x: {**x, "spec": {**x["spec"], "seed": x["spec"]["seed"] ^ 1}},
    "shuffle": lambda x: {**x, "spec": {**x["spec"], "shuffle": False}},
    "sheets": lambda x: {**x, "spec": {**x["spec"], "closed": not x["spec"]["closed"]}},
    "names": lambda x: {**x, "spec": {**x["spec"], "training": not x["spec"]["training"]}},
    "teams": lambda x: {**x, "spec": {**x["spec"], "teams": x["spec"]["teams"][::-1]}},
}


def _plain(end: dict) -> dict:
    end = {k: v for k, v in end.items() if k != "g"}
    end["record"] = {k: v for k, v in end["record"].items() if k != "gameId"}
    return end


def compare(games: list[dict], pool: Pool, r: Counter, different: list) -> None:
    """Plays `games` again in `pool`."""
    def note(i: int, what: str, old, new) -> None:
        r[what] += 1
        if len(different) < 20:
            different.append({"what": what, "kind": games[i]["kind"], "closed": games[i]["spec"]["closed"], "seed": games[i]["spec"]["seed"],
                              "old": old, "new": new})

    new, answers = [{**g["spec"], "id": i} for i, g in enumerate(games)], []
    asked, gone = Counter(), set()
    while new or answers:
        batch, new = pool.step(answers, new), []
        answers = []
        for i, (g, _, _, rq, q, n, side, kind, hidden) in enumerate(batch.rows.tolist()):
            if g in gone:
                continue
            asks = games[g]["asks"]
            old = asks[q - 1] if q <= len(asks) else {}
            is_ = {"s": SIDES[side], "rq": rq, "q": q, "n": n, "kind": KINDS[kind], "hidden": bool(hidden)}
            asked[g] += 1
            was = {k: old.get(k) for k in is_}
            if is_ != was:  # another game from here on
                note(g, "decision", was, is_)
                gone.add(g)
                continue
            r["decisions"] += 1
            r["closed" if games[g]["spec"]["closed"] else "open"] += 1
            r["hidden"] += hidden
            if old["sha"] is None:
                r["screens"] += 1
            elif old["sha"] != hashlib.sha256(batch.block(i)).hexdigest() or old["tk"] != batch.places(i):
                note(g, "rows", old["tk"], batch.places(i))
            else:
                r["rows the same"] += 1
            answers.append((g, q, old["a"]))
        r["forced choices"] += batch.forced
        for end in batch.ends:
            i = int(end["g"])
            r["games"] += 1
            old, now = _plain(games[i]["end"]), _plain(end) if "record" in end else end
            if now != old or asked[i] != len(games[i]["asks"]):
                k = next((k for k in old if now.get(k) != old[k]), "asks")
                note(i, "end", str(old.get(k))[-400:], str(now.get("error") or now.get(k))[-400:])
            else:
                r["ends the same"] += 1
                r[f"reason {end['reason']}"] += 1
                r["evaluation games"] += not games[i]["spec"]["training"]
                r["refused choices"] += sum(t["outcome"] != "accepted" for t in end["trace"])
        if gone:  # (their games are left where they are)
            answers = [a for a in answers if a[0] not in gone]


def _job(games: int, seed: int, control: str | None) -> tuple[Counter, list, list]:
    r, different, held, failed = Counter(), [], [], []
    p = subprocess.Popen(["node", "engine/src/harness/battles_games.js", "--games", str(games), "--seed", str(seed)], cwd=ROOT,
                         stdout=subprocess.PIPE, text=True)
    def flush() -> None:
        pool = Pool(threads=1)
        compare(held, pool, r, different)
        pool.close()
        held.clear()
    for line in p.stdout:
        game = json.loads(line)
        if "failed" in game:
            failed.append({k: game[k] for k in ("failed", "kind", "spec")})
            continue
        r.update(f"event {e}" for e in game["events"])
        held.append(CONTROLS[control](game) if control else game)
        if len(held) == AT_ONCE:
            flush()
    flush()
    if p.wait():
        raise RuntimeError(f"battles_games.js ended with code {p.returncode}")
    return r, different, failed


def run(games: int, seed: int, jobs: int = 1, control: str | None = None) -> dict:
    start = time.monotonic()
    with ThreadPoolExecutor(jobs) as ex:
        parts = list(ex.map(lambda j: _job(-(-games // jobs), seed * 1000 + j, control), range(jobs)))
    r = sum((p[0] for p in parts), Counter())
    different = [d for p in parts for d in p[1]]
    return {"same": not different and r["games"] >= games and r["ends the same"] == r["games"], **dict(sorted(r.items())), "different": different[:20],
            "today failed": [f for p in parts for f in p[2]], "seconds": round(time.monotonic() - start)}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(prog="python -m vespasian.rsbattles.identity", description=__doc__.split("\n\n")[0])
    ap.add_argument("--games", type=int, required=True)
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--jobs", type=int, default=1)
    ap.add_argument("--control", choices=sorted(CONTROLS))
    a = ap.parse_args()
    report = run(a.games, a.seed, a.jobs, a.control)
    print(json.dumps(report))
    sys.exit(not report["same"])
