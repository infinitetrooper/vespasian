"""Many games between teams of the whole legal pool, to find what the engine cannot play (docs/v2-plan.md, W1).

    run(games, seed, rules="open", team_source="legal", *, processes=2, chunk=CHUNK, log=None) -> report
        Two models with random weights play every game, each game with two new teams. team_source: "legal" (the team
        builder's random legal teams, checked by Showdown's validator) or "pack:PATH" (a team pack, docs/v2-plan.md 2.2).
        rules: "open" or "closed" sheets. With a pack that has its odds beside it both models get MD V2's inputs (closed
        games: the believed sets); otherwise V1's.
        report = {"games", "finished", "unplayable", "discarded", "tainted", "other_teams", "reasons", "causes",
                  "failures", "decisions", "mean_turns", "seconds", ...}
          unplayable  games the engine crashed in every time they were tried
          discarded   tries that crashed (a game that crashed once and then finished counts here)
          tainted     games in which a model could not judge a position
          other_teams games that were not played with the teams asked for
          causes      {what the engine or the encoder said: how many games}
          failures    one entry for each game with a cause: {"game", "battle_seed", "teams", "causes", "record"}; the
                      record replays with engine/src/replay.js
    passed(report)    every game finished and nothing above went wrong

A game depends only on (seed, its number, rules, team source), not on `processes`; `chunk` games share one start of the
engine's workers.

    python -m vespasian.v2.soak --games N --seed N [--rules open|closed] [--team-source legal|pack:PATH]
                                [--processes 2] [--out report.json]
Exit code 0 only when passed.
"""
from __future__ import annotations

import argparse
import json
import math
import multiprocessing
import re
import sys
import tempfile
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

from vespasian.teambuilder.games import MAX_IN_FLIGHT, STALL_S, UNPLAYABLE, _player_class
from vespasian.teambuilder.universe import rng_for

ROOT = Path(__file__).resolve().parents[2]
PACK_JS = ROOT / "engine" / "src" / "teamgen" / "pack.js"
CHUNK = 500
RULES = ("open", "closed")
FINISHED = {"win", "tie", "turncap"}
SAID = re.compile(r"^worker \d+: game (\w+)(?:: | )(.*)$")
RECORD = re.compile(r"^discarded \((.*?)\) (\{.*\}|null|\".*\")$")


def check_source(source: str) -> str:
    if source == "legal":
        return source
    if not source.startswith("pack:") or source == "pack:":
        raise ValueError(f"team source must be legal or pack:PATH, got {source!r}")
    if not PACK_JS.exists():
        raise ValueError(f"{source}: this build cannot read team packs yet (engine/src/teamgen/{PACK_JS.name} is missing)")
    if not (ROOT / source[5:]).exists():         # the generator reads a relative path from the project folder too
        raise ValueError(f"{source}: no such file")
    return source


def legal_teams(count: int, seed: int, chunk: int) -> list[str]:
    from vespasian.teambuilder import universe
    from vespasian.teambuilder.generate import fill, random_team
    from vespasian.teambuilder.nodeproc import NodePool

    with tempfile.TemporaryDirectory() as d, NodePool(1) as pool:
        legal = universe.load(universe.build(Path(d) / "universe.json"))
        rows, _ = fill(count, lambda i: (random_team(legal, rng_for(seed, "soak-team", chunk, i)), {}), pool.validate, set())
    return [r.packed for r in rows]


def pack_teams(count: int, seed: int, chunk: int, source: str) -> list[str]:
    from vespasian.league.play import teams_for_seeds

    seeds = [rng_for(seed, "soak-pack", chunk, i).getrandbits(32) for i in range(count)]
    teams = teams_for_seeds(seeds, pool=source)
    return [teams[s] for s in seeds]


def profile_of(source: str) -> dict | None:
    """The inputs an MD V2 model has with this pack: the odds beside it, believed sets in closed games. None (V1's inputs)
    for legal teams, or a pack whose odds are not built yet."""
    if source == "legal":
        return None
    files = {k: str((ROOT / source[5:]).with_name(f"{k}.json.gz")) for k in ("buckets", "sets")}
    if not all(Path(f).is_file() for f in files.values()):
        return None
    return {"name": "pack", **files, "buckets_sha256": None, "sets_sha256": None, "closed": "believed"}


def causes_of(lines) -> tuple[dict, dict]:
    """({the bridge's game id: [what was said of it]}, {game id: its last record}) from the workers' stderr."""
    said, records = {}, {}
    for line in lines:
        m = SAID.match(line)
        if not m:
            continue
        g, text = m.groups()
        r = RECORD.match(text)
        if r:
            text = r[1]
            records[g] = json.loads(r[2])
        if text not in said.setdefault(g, []):
            said[g].append(text)
    return said, records


def play_chunk(job: dict) -> dict:
    """One chunk of the soak, in a process of its own."""
    import torch

    from vespasian.bridge.server import BridgeServer
    from vespasian.config import run_config
    from vespasian.league import model_api
    from vespasian.league.play import ForwardCounter, bridge_profiles
    from vespasian.teambuilder.judge import one_thread

    seed, chunk, count, rules, source = (job[k] for k in ("seed", "chunk", "count", "rules", "source"))
    packed = legal_teams(2 * count, seed, chunk) if source == "legal" else pack_teams(2 * count, seed, chunk, source)
    schedule = [{"team_seed": {"A": 2 * k, "B": 2 * k + 1}, "seat_of": {"A": "p1", "B": "p2"},
                 "battle_seed": rng_for(seed, "soak-battle", chunk, k).getrandbits(32)} for k in range(count)]

    class Player(_player_class()):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            self.index_of = {}

        def next_game(self, worker):
            spec = super().next_game(worker)
            if spec:
                spec["rules"] = rules
                self.index_of[spec["g"]] = self.games[spec["g"]].index
            return spec

    device = torch.device(model_api.play_device())
    models = {side: model_api.build(model_api.tiny_config(), rng_for(seed, "soak-model", chunk, side).getrandbits(31))
              .to(device) for side in "AB"}
    player = Player(models, {"A": "trimmed", "B": "trimmed"}, None, schedule, dict(enumerate(packed)), MAX_IN_FLIGHT,
                    model_api.play_encoder(), ForwardCounter(), record=True)
    options = model_api.bridge_options()
    options["encoder"]["rules"] = rules
    options.update(bridge_profiles(profile_of(source)))
    cfg = run_config(seed=seed)
    t0 = time.monotonic()
    with tempfile.TemporaryDirectory() as logs:
        with one_thread(), BridgeServer(cfg, mode="match", batch_policy=player, scheduler=player,
                                        games_per_worker=math.ceil(MAX_IN_FLIGHT / cfg["workers"]), log_dir=logs,
                                        **options) as server:
            server.wait_ready()
            server.go()
            player.last_end = time.monotonic()
            while not player.done():
                server.pump(0.01)
                if time.monotonic() - player.last_end > STALL_S:
                    raise RuntimeError(f"no game ended for {STALL_S:.0f} s ({len(player.results)} of {count} done)")
        said, records = causes_of(line for f in sorted(Path(logs).iterdir()) for line in f.read_text().splitlines())
    failures = {}
    for g, texts in said.items():
        k = player.index_of[g]
        f = failures.setdefault(k, {"game": job["first"] + k, "battle_seed": schedule[k]["battle_seed"],
                                    "teams": [packed[2 * k], packed[2 * k + 1]], "causes": [], "record": None})
        f["causes"] += [x for x in texts if x not in f["causes"]]
        f["record"] = records.get(g) or player.results[k].get("replay") or f["record"]
    for k, r in player.results.items():
        if r["reason"] == UNPLAYABLE and k not in failures:
            failures[k] = {"game": job["first"] + k, "battle_seed": schedule[k]["battle_seed"],
                           "teams": [packed[2 * k], packed[2 * k + 1]], "causes": ["a worker died"], "record": None}
    results = player.results.values()
    return {"games": count, "reasons": Counter(r["reason"] for r in results), "discarded": player.c["discarded"],
            "tainted": player.c["tainted_games"], "other_teams": sum(r["teams_ok"] is False for r in results),
            "decisions": len(player.played), "turns": sum(r["turns"] or 0 for r in results),
            "failures": [failures[k] for k in sorted(failures)], "seconds": round(time.monotonic() - t0, 1)}


def run(games: int, seed: int, rules: str = "open", team_source: str = "legal", *, processes: int = 2,
        chunk: int = CHUNK, log=None) -> dict:
    if games < 1:
        raise ValueError(f"games must be at least 1, got {games}")
    if rules not in RULES:
        raise ValueError(f"rules must be open or closed, got {rules!r}")
    check_source(team_source)
    jobs = [{"seed": seed, "chunk": n, "first": at, "count": min(chunk, games - at), "rules": rules, "source": team_source}
            for n, at in enumerate(range(0, games, chunk))]
    t0 = time.monotonic()
    total: Counter = Counter()
    reasons: Counter = Counter()
    failures: list = []
    # (an executor, not a Pool: when a process is killed, this raises; a Pool would wait for its answer for ever)
    with ProcessPoolExecutor(min(processes, len(jobs)), multiprocessing.get_context("spawn"), max_tasks_per_child=1) as pool:
        for done in as_completed([pool.submit(play_chunk, job) for job in jobs]):
            r = done.result()
            reasons.update(r["reasons"])
            failures += r["failures"]
            total.update({k: r[k] for k in ("games", "discarded", "tainted", "other_teams", "decisions", "turns")})
            if log:
                log(json.dumps({"games": total["games"], "of": games, "reasons": dict(reasons),
                                "games_with_a_cause": len(failures), "seconds": round(time.monotonic() - t0)}))
    finished = sum(n for k, n in reasons.items() if k in FINISHED)
    return {"games": games, "seed": seed, "rules": rules, "team_source": team_source,
            "inputs": "V1's" if profile_of(team_source) is None else "the pack's odds, believed sets in closed games",
            "finished": finished,
            "unplayable": reasons[UNPLAYABLE], "discarded": total["discarded"], "tainted": total["tainted"],
            "other_teams": total["other_teams"], "reasons": dict(reasons),
            "causes": dict(Counter(x for f in failures for x in f["causes"]).most_common()),
            "failures": sorted(failures, key=lambda f: f["game"]), "decisions": total["decisions"],
            "mean_turns": round(total["turns"] / max(finished, 1), 1), "seconds": round(time.monotonic() - t0, 1)}


def passed(report: dict) -> bool:
    return report["finished"] == report["games"] and not any(
        report[k] for k in ("unplayable", "discarded", "tainted", "other_teams", "failures"))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="vespasian.v2.soak", description=__doc__.splitlines()[0])
    ap.add_argument("--games", type=int, required=True)
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--rules", choices=RULES, default="open")
    ap.add_argument("--team-source", default="legal", help="legal or pack:PATH")
    ap.add_argument("--processes", type=int, default=2)
    ap.add_argument("--out", type=Path, help="write the whole report here, with the records of the games that failed")
    a = ap.parse_args(argv)
    try:
        check_source(a.team_source)
    except ValueError as e:
        ap.error(str(e))
    report = run(a.games, a.seed, a.rules, a.team_source, processes=a.processes,
                 log=lambda x: print(x, file=sys.stderr, flush=True))
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(json.dumps(report, indent=1) + "\n")
    print(json.dumps({**report, "failures": [{k: f[k] for k in ("game", "battle_seed", "causes")}
                                             for f in report["failures"]], "passed": passed(report)}))
    return 0 if passed(report) else 1


if __name__ == "__main__":
    sys.exit(main())
