"""The evolution loop and its run folder (docs/team-builder-plan.md 3.7, 4.5 to 4.7).

    search(run, universe, provider, settings, seed, validate, resume=False, start=None, log=print)
        -> Path of the last generation. provider: matchups.py; its roster is filled here. validate: NodePool.validate,
        or accept_all for a made-up universe. start: the teams of generation 0 (default: random ones).
    start_teams(sources, part=(0, 1)) -> teams for `start`: from files of rows with a "team", or from run folders (their
        last survivors); part (k, n) deals out every n-th team from the k-th on
    quick_rating(scores, elo)        a team's Elo from a few scores [(opponent, score)] against teams of known Elo
    Settings(...)                    every setting of 4.7; Settings.for_mode("games", **changes) has the fallback sizes
    matchmaking(...), select(...), stalled(progress)   one step each of 4.5 and 4.7
    last_generation(run), read_rows(path)              for the steps after the search

A run is a pure function of (seed, judge, universe, settings): every draw comes from rng_for, so nothing but the
files of finished generations is needed to go on. A generation without its DONE file is thrown away and redone.
"""
from __future__ import annotations

import gzip
import hashlib
import itertools
import json
import math
import os
import platform
import shutil
import subprocess
import time
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, replace
from importlib.metadata import version
from pathlib import Path

import numpy as np

from vespasian.teambuilder.elo import SCALE, bt_fit
from vespasian.teambuilder.generate import Row, fill, random_team
from vespasian.teambuilder.matchups import Cache, Matchup
from vespasian.teambuilder.mutate import mutate
from vespasian.teambuilder.team import LEVELS, canonical, merge_key, team_id
from vespasian.teambuilder.universe import ROOT, rng_for

PROGRESS_LAG = 5            # 4.6: this generation's top teams against those of five generations earlier
PROGRESS_TOP = 100
PROGRESS_PAIRS = 2000
QUICK_CLIP = 0.01           # quick_rating: one score says at most this much
STOP_AT = 0.52              # 4.7: stop when the progress number is at most this ...
STOP_CHECKS = 3             # ... at this many checks in a row
MAY_CHANGE_ON_RESUME = {"settings.generations", "software.python", "software.torch", "git_commit"}


@dataclass(frozen=True)
class Settings:
    survivors: int = 500
    children: int = 1500
    immigrants: int = 100
    opponents: int = 16
    refresh: int = 4
    panel: int = 64
    generations: int = 40
    dedup: str = "stats"
    pool: str = "all"
    judge_pool: str = "default"
    matchups: str = "preview"       # or "games", the fallback when the preview estimate fails calibration
    shuffles: int = 1               # preview only
    fast: bool = False              # preview only: fast.FastPreview
    share: int = 1                  # this many teams in a row meet the same opponents, which fast.py judges cheaper
    games_per_pair: int = 2         # games only
    # going wide: `trialled` children (0: just `children`) first meet `trial` teams of the panel each, and the best
    # `children` of them join the population; at most `per_six` survivors (0: any number) share their six Pokemon
    trialled: int = 0
    trial: int = 3
    per_six: int = 0
    uncounted: bool = False         # also use what the calculator can't work out (universe.UNCOUNTED)

    @classmethod
    def for_mode(cls, matchups: str = "preview", **changes) -> Settings:
        base = {"games": dict(survivors=150, children=300, immigrants=30, opponents=10, panel=32)}.get(matchups, {})
        return cls(**{**base, "matchups": matchups, **{k: v for k, v in changes.items() if v is not None}})


# ---- files --------------------------------------------------------------------------------------------------------

def write(path: Path, data: str | bytes) -> None:
    """Atomic: a temporary file beside the target, then a rename."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data.encode() if isinstance(data, str) else data)
    os.replace(tmp, path)


def jsonl(rows) -> str:
    return "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in rows)


def read_rows(path) -> list[dict]:
    return [json.loads(x) for x in Path(path).read_text().splitlines()]


def folder(run: Path, generation: int) -> Path:
    return run / f"gen-{generation:04d}"


def last_generation(run) -> int:
    """The last generation with a DONE file and every one before it done too; -1 if there is none."""
    g = -1
    while (folder(Path(run), g + 1) / "DONE").exists():
        g += 1
    return g


def make_config(universe, judge, settings: Settings, seed: int, start=None) -> dict:
    p = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True)
    given = {} if start is None else {"start_teams": len(start),
                                      "start_sha256": hashlib.sha256(json.dumps(start).encode()).hexdigest()}
    return {"seed": seed, **given, "judge": judge.describe(), "settings": asdict(settings), "universe_sha256": universe.sha256,
            "showdown_commit": universe.data["showdown_commit"], "git_commit": p.stdout.strip() or None,
            "software": {"python": platform.python_version(), "torch": version("torch")}}


def _flat(d: dict, prefix: str = "") -> dict:
    out = {}
    for k, v in d.items():
        out |= _flat(v, f"{prefix}{k}.") if isinstance(v, dict) else {prefix + k: v}
    return out


def config_differences(stored: dict, now: dict) -> list[str]:
    """The fields that make a resumed run another run. A model judge is known by its weights, not by its path."""
    a, b = _flat(json.loads(json.dumps(stored))), _flat(json.loads(json.dumps(now)))
    ignored = MAY_CHANGE_ON_RESUME | ({"judge.spec"} if a.get("judge.weights_sha256") else set())
    return [f"{k}: the run has {a.get(k)!r}, now {b.get(k)!r}" for k in sorted({*a, *b} - ignored) if a.get(k) != b.get(k)]


# ---- the steps of one generation ----------------------------------------------------------------------------------

def matchmaking(ids: list[str], survivors: int, panel: list[str], settings: Settings, known, seed: int,
                generation: int) -> list[tuple[str, str]]:
    """New pairs to estimate: ids[:survivors] meet `refresh` teams each and the new teams `opponents`, half of them
    from the panel and the rest from everyone; never a pair that is known already."""
    met = defaultdict(set)
    for a, b in known:
        met[a].add(b)
        met[b].add(a)
    pairs = []
    for k, a in enumerate(ids):
        rng = rng_for(seed, "opponents", generation, k // settings.share)
        want = settings.refresh if k < survivors else settings.opponents
        for group, count in ((panel, want // 2), (ids, want - want // 2)):
            if settings.share == 1:
                free = [b for b in group if b != a and b not in met[a]]
                chosen = rng.sample(free, min(count, len(free)))
            else:                   # the first ones it can meet, of an order all teams of its share have in common
                order = rng.sample(group, len(group))
                chosen = list(itertools.islice((b for b in order if b != a and b not in met[a]), count))
            for b in chosen:
                met[a].add(b)
                met[b].add(a)
                pairs.append((a, b))
    return pairs


def rate(ids: list[str], known: dict) -> np.ndarray:
    """One fit over every known pair with both teams in `ids`."""
    index = {a: k for k, a in enumerate(ids)}
    # sorted, so the sums (and the last bits of the ratings) do not depend on the order pairs were learned in
    rows = sorted((index[a], index[b], m.score, m.weight) for (a, b), m in known.items() if a in index and b in index)
    return bt_fit(len(ids), *np.array(rows, dtype=np.float64).reshape(-1, 4).T)


def select(rows: list[Row], elo, level: str, count: int, per_six: int = 0) -> list[Row]:
    """The best `count` rows, best first, only the best of each group of teams the merge level calls the same, and at
    most `per_six` (0: any number) with the same six Pokemon."""
    taken, sixes, out = set(), Counter(), []
    for k in sorted(range(len(rows)), key=lambda k: (-elo[k], rows[k].id)):
        key, six = merge_key(rows[k].team, level), merge_key(rows[k].team, "six")
        if key not in taken and len(out) < count and not (per_six and sixes[six] >= per_six):
            taken.add(key)
            sixes[six] += 1
            out.append(rows[k])
    return out


def quick_rating(scores, elo: dict) -> float:
    """The mean of what each score says on its own: the opponent's Elo plus the gap the score stands for."""
    total = 0.0
    for opponent, score in scores:
        p = min(max(score, QUICK_CLIP), 1 - QUICK_CLIP)
        total += elo[opponent] + SCALE * math.log10(p / (1 - p))
    return total / len(scores)


def try_out(rows: list[Row], keep: int, count: int, elo: dict, cache: Cache, rng) -> tuple[list[Row], list, int]:
    """Every row meets the same `count` teams of `elo` (id -> Elo) -> (the best `keep` rows, in their old order, their
    [(a, b)] pairs, how many pairs were asked). The cache keeps the pairs of those that stay only."""
    panel = sorted(elo)
    met = rng.sample(panel, min(count, len(panel)))
    pairs = [(r.id, o) for r in rows for o in met]
    results = dict(zip(pairs, cache.estimate(pairs, store=False), strict=True))
    rating = {r.id: quick_rating([(o, results[r.id, o].score) for o in met], elo) for r in rows}
    best = set(sorted(rating, key=lambda i: (-rating[i], i))[:keep])
    kept = [r for r in rows if r.id in best]
    used = [(r.id, o) for r in kept for o in met]
    for a, b in used:
        cache.known[(a, b) if a < b else (b, a)] = results[a, b] if a < b else results[a, b].flipped()
    return kept, used, len(pairs)


def start_teams(sources, part: tuple[int, int] = (0, 1)) -> list[dict]:
    seen, teams = set(), []
    for source in map(Path, sources):
        rows = (read_rows(source) if source.is_file() else
                [r for r in read_rows(folder(source, last_generation(source)) / "population.jsonl") if r["survivor"]])
        for r in rows:
            i = team_id(r["team"])
            if i not in seen:
                seen.add(i)
                teams.append(r["team"])
    return teams[part[0]::part[1]]


def stalled(progress: list) -> bool:
    last = progress[-STOP_CHECKS:]
    return len(last) == STOP_CHECKS and all(x is not None and x <= STOP_AT for x in last)


def describe_rows(rows: list[Row], elo, universe, survivors=()) -> list[dict]:
    """The lines of population.jsonl and of the finalists' files, best first."""
    kept = {r.id for r in survivors}
    order = sorted(range(len(rows)), key=lambda k: (-elo[k], rows[k].id))
    return [{"id": rows[k].id, "team": rows[k].team, "keys": {lv: merge_key(rows[k].team, lv) for lv in LEVELS},
             "origin": rows[k].origin, "outside_judge_pool": universe.outside(rows[k].team),
             "elo": round(float(elo[k]), 6), "rank": rank, "survivor": rows[k].id in kept}
            for rank, k in enumerate(order, 1)]


def load_rows(described: list[dict], validate) -> list[Row]:
    """Rows from a file, with their packed form made again."""
    replies = validate([d["team"] for d in described])
    return [Row(d["team"], d["origin"], r["packed"], d["id"]) for d, r in zip(described, replies, strict=True)]


# ---- the search ---------------------------------------------------------------------------------------------------

def search(run, universe, provider, settings: Settings, seed: int, validate, *, resume: bool = False,
           start: list[dict] | None = None, log=print) -> Path:
    run = Path(run)
    start = None if start is None else [canonical(t) for t in start]
    if start is not None and not settings.uncounted:
        clean = [t for t in start if not universe.uncounted(t)]
        if len(clean) < len(start):
            log(f"{len(start) - len(clean)} of {len(start)} start teams left out: the calculator can't work them out")
        start = clean
    config = make_config(universe, provider.judge, settings, seed, start)
    if (run / "config.json").exists():
        if not resume:
            raise ValueError(f"{run} already holds a run; --resume continues it")
        differences = config_differences(json.loads((run / "config.json").read_text()), config)
        if differences:
            raise ValueError("cannot resume with another configuration: " + "; ".join(differences))
    run.mkdir(parents=True, exist_ok=True)
    write(run / "universe.json", json.dumps(universe.data, separators=(",", ":")) + "\n")
    write(run / "config.json", json.dumps(config, indent=1) + "\n")

    cache = Cache(provider)
    seen: set[str] = set()              # every team of the run so far
    survivors: list[Row] = []
    tops: list[list[Row]] = []          # each generation's best teams (only the last PROGRESS_LAG are needed)
    strength: dict[str, float] = {}     # the last generation's Elo of each team
    progress: list = []
    first = last_generation(run) + 1
    for unfinished in sorted(run.glob("gen-*"))[first:]:
        shutil.rmtree(unfinished)
    for g in range(first):              # what the finished generations left behind
        described = read_rows(folder(run, g) / "population.jsonl")
        seen |= {d["id"] for d in described}
        if (folder(run, g) / "tried.txt.gz").exists():
            seen |= set(gzip.decompress((folder(run, g) / "tried.txt.gz").read_bytes()).decode().split())
        progress.append(json.loads((folder(run, g) / "progress.json").read_text())["new_against_old"])
        if g < first - PROGRESS_LAG:
            tops.append([])
            continue
        kept = load_rows([d for d in described if d["survivor"]], validate)
        tops.append(kept[:PROGRESS_TOP])
        survivors = kept
        strength = {d["id"]: d["elo"] for d in described}
    if first:
        ids = {r.id for r in survivors}
        for g in range(first):
            with gzip.open(folder(run, g) / "matchups.jsonl.gz", "rt") as fh:
                for m in map(json.loads, fh):
                    if m["a"] in ids and m["b"] in ids:
                        cache.known[m["a"], m["b"]] = Matchup(m["score"], m["weight"], m["v_a"], m["v_b"])

    for g in range(first, settings.generations + 1):
        if stalled(progress):
            log(f"stopped before generation {g}: no progress at the last {STOP_CHECKS} checks")
            break
        t0 = time.monotonic()

        def newcomer(i, g=g):
            return random_team(universe, rng_for(seed, "random", g, i), pool=settings.pool), {"op": "random", "generation": g}

        def child(i, g=g):
            rng = rng_for(seed, "child", g, i)
            parent = survivors[min(rng.sample(range(len(survivors)), 2))]      # the higher rated of two
            team, how = mutate(parent.team, universe, rng, donors, pool=settings.pool)
            donor = None if how["donor"] is None else survivors[how["donor"]].id
            return team, {"op": how["op"], "generation": g, "parent": parent.id, "donor": donor}

        donors = [r.team for r in survivors]
        tried, trial_pairs, trial_count = [], [], 0
        if g == 0 and start is not None:
            replies = validate(start)
            refused = [x["problems"] for x in replies if not x["ok"]]
            if refused:
                raise ValueError(f"{len(refused)} of the given teams are not legal: {refused[0]}")
            new = [Row(t, {"op": "start", "generation": 0}, x["packed"], team_id(t)) for t, x in zip(start, replies)]
            seen |= {r.id for r in new}
            redrawn = {"invalid": 0, "repeated": 0}
        elif g == 0:
            new, redrawn = fill(settings.survivors + settings.children + settings.immigrants, newcomer, validate, seen)
        else:
            children, redrawn = fill(settings.trialled or settings.children, child, validate, seen)
            if settings.trialled:
                tried = [r.id for r in children]
                provider.roster.clear()
                provider.roster.update({r.id: r for r in survivors + children})
                children, trial_pairs, trial_count = try_out(
                    children, settings.children, settings.trial, {r.id: strength[r.id] for r in survivors[:settings.panel]},
                    cache, rng_for(seed, "trial", g))
            immigrants, more = fill(settings.immigrants, newcomer, validate, seen)
            new, redrawn = children + immigrants, {k: redrawn[k] + more[k] for k in redrawn}
        population = survivors + new
        ids = [r.id for r in population]
        needed = population + [r for top in tops[-PROGRESS_LAG:] for r in top]
        provider.roster.clear()
        provider.roster.update({r.id: r for r in needed})

        pairs = matchmaking(ids, len(survivors), ids[:settings.panel], settings, cache.known, seed, g)
        pairs = [(a, b) if a < b else (b, a) for a, b in pairs]
        results = cache.estimate(pairs)
        elo = rate(ids, cache.known)
        strength = {i: round(float(x), 6) for i, x in zip(ids, elo)}
        survivors = select(population, elo, settings.dedup, settings.survivors, settings.per_six)
        trial_results = [cache.known[(a, b) if a < b else (b, a)] for a, b in trial_pairs]
        cache.keep({r.id for r in survivors})
        top = survivors[:PROGRESS_TOP]
        progress.append(new_against_old(top, tops[g - PROGRESS_LAG], cache, seed, g) if g >= PROGRESS_LAG else None)
        tops.append(top)

        out = folder(run, g)
        out.mkdir()
        write(out / "population.jsonl", jsonl(describe_rows(population, elo, universe, survivors)))
        if tried:
            write(out / "tried.txt.gz", gzip.compress("\n".join(tried).encode(), mtime=0))
            trial_pairs = [(a, b) if a < b else (b, a) for a, b in trial_pairs]
        lines = jsonl({"a": a, "b": b, **m._asdict()} for (a, b), m in
                      [*zip(trial_pairs, trial_results), *zip(pairs, results, strict=True)])
        write(out / "matchups.jsonl.gz", gzip.compress(lines.encode(), mtime=0))
        gaps = [abs(m.v_a + m.v_b - 1) for m in results if m.v_a is not None]
        info = {"generation": g, "new_against_old": progress[-1], "population": len(population),
                "survivors": len(survivors), "tried": len(tried) or len(new), "pairs": trial_count + len(pairs), "redrawn": redrawn,
                "judge_self_gap": round(sum(gaps) / len(gaps), 6) if gaps else None,
                "seconds": round(time.monotonic() - t0, 1)}
        write(out / "progress.json", json.dumps(info, indent=1) + "\n")
        write(out / "DONE", "")
        log(json.dumps(info))
    return folder(run, last_generation(run))


def new_against_old(top: list[Row], old: list[Row], cache: Cache, seed: int, generation: int) -> float:
    """The mean estimate of the new top teams against the old ones; 0.5 is no progress (4.6)."""
    rng = rng_for(seed, "progress", generation)
    pairs = [(rng.choice(top).id, rng.choice(old).id) for _ in range(PROGRESS_PAIRS)]
    # not stored: these pairs belong to no generation's rating
    scores = [m.score for m in cache.estimate([p for p in pairs if p[0] != p[1]], store=False)]
    return round((sum(scores) + 0.5 * (len(pairs) - len(scores))) / len(pairs), 6)
