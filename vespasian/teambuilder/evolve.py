"""The evolution loop and its run folder (docs/team-builder-plan.md 3.7, 4.5 to 4.7).

    search(run, universe, provider, settings, seed, validate, resume=False, log=print) -> Path of the last generation
        provider: matchups.py; its roster is filled here. validate: NodePool.validate, or accept_all for a made-up
        universe.
    Settings(...)                    every setting of 4.7; Settings.for_mode("games", **changes) has the fallback sizes
    matchmaking(...), select(...), niche_teams(...), stalled(progress)   one step each of 4.5 and 4.7
    last_generation(run), read_rows(path)              for the steps after the search

Niches (docs/v2-plan.md 1.2): with niche_keep above 0, every form of the pool keeps its best niche_keep teams beside the
global best `survivors`, gets niche_children children of those teams with its place locked, and random teams that hold
it while it has too few. The global best still breed among themselves only. With both at 0 a run is what it was before.

A run is a pure function of (seed, judge, universe, settings): every draw comes from rng_for, so nothing but the
files of finished generations is needed to go on. A generation without its DONE file is thrown away and redone.
"""
from __future__ import annotations

import gzip
import json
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

from vespasian.teambuilder.elo import bt_fit
from vespasian.teambuilder.generate import Row, fill, fill_each, random_team
from vespasian.teambuilder.matchups import Cache, Matchup
from vespasian.teambuilder.mutate import mutate
from vespasian.teambuilder.team import LEVELS, merge_key
from vespasian.teambuilder.universe import ROOT, rng_for

PROGRESS_LAG = 5            # 4.6: this generation's top teams against those of five generations earlier
PROGRESS_TOP = 100
PROGRESS_PAIRS = 2000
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
    games_per_pair: int = 2         # games only
    niche_keep: int = 0             # each form's best teams that stay, beside the global best
    niche_children: int = 0         # each form's children a generation, from those teams

    def __post_init__(self):
        if self.niche_keep < 0 or self.niche_children < 0:
            raise ValueError("niche_keep and niche_children cannot be below 0")
        if self.niche_children and not self.niche_keep:
            raise ValueError("niche_children needs niche_keep: the children come from the teams a niche keeps")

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


def make_config(universe, judge, settings: Settings, seed: int) -> dict:
    p = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True)
    return {"seed": seed, "judge": judge.describe(), "settings": asdict(settings), "universe_sha256": universe.sha256,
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
    a = {"settings.niche_keep": 0, "settings.niche_children": 0, **a}       # a run from before there were niches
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
        rng = rng_for(seed, "opponents", generation, k)
        want = settings.refresh if k < survivors else settings.opponents
        for group, count in ((panel, want // 2), (ids, want - want // 2)):
            free = [b for b in group if b != a and b not in met[a]]
            for b in rng.sample(free, min(count, len(free))):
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


def select(rows: list[Row], elo, level: str, count: int, forms=(), niche_keep: int = 0) -> list[Row]:
    """The best `count` rows, best first, only the best of each group of teams the merge level calls the same; after
    them, also best first, those among the best `niche_keep` teams of one of `forms`."""
    taken, out = set(), []
    room = dict.fromkeys(forms, niche_keep)         # how many more teams each form may keep
    for k in sorted(range(len(rows)), key=lambda k: (-elo[k], rows[k].id)):
        key = merge_key(rows[k].team, level)
        if key in taken:
            continue
        species = [m["species"] for m in rows[k].team["mons"]]
        # every earlier team of a form with room left was kept too, so this one is among that form's best
        if len(out) < count or any(room.get(s, 0) > 0 for s in species):
            taken.add(key)
            out.append(rows[k])
            for s in species:
                room[s] = room.get(s, 0) - 1
    return out


def niche_teams(rows: list[Row], forms, count: int) -> dict[str, list[Row]]:
    """{form: the first `count` of the rows that hold it}."""
    out: dict[str, list[Row]] = {f: [] for f in forms}
    for r in rows:
        for m in r.team["mons"]:
            if m["species"] in out and len(out[m["species"]]) < count:
                out[m["species"]].append(r)
    return out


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

def search(run, universe, provider, settings: Settings, seed: int, validate, *, resume: bool = False, log=print) -> Path:
    run = Path(run)
    config = make_config(universe, provider.judge, settings, seed)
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
    progress: list = []
    forms = universe.ids(settings.pool) if settings.niche_keep else []
    start = last_generation(run) + 1
    for unfinished in sorted(run.glob("gen-*"))[start:]:
        shutil.rmtree(unfinished)
    for g in range(start):              # what the finished generations left behind
        described = read_rows(folder(run, g) / "population.jsonl")
        seen |= {d["id"] for d in described}
        progress.append(json.loads((folder(run, g) / "progress.json").read_text())["new_against_old"])
        if g < start - PROGRESS_LAG:
            tops.append([])
            continue
        kept = load_rows([d for d in described if d["survivor"]], validate)
        tops.append(kept[:PROGRESS_TOP])
        survivors = kept
    if start:
        ids = {r.id for r in survivors}
        for g in range(start):
            with gzip.open(folder(run, g) / "matchups.jsonl.gz", "rt") as fh:
                for m in map(json.loads, fh):
                    if m["a"] in ids and m["b"] in ids:
                        cache.known[m["a"], m["b"]] = Matchup(m["score"], m["weight"], m["v_a"], m["v_b"])

    for g in range(start, settings.generations + 1):
        if stalled(progress):
            log(f"stopped before generation {g}: no progress at the last {STOP_CHECKS} checks")
            break
        t0 = time.monotonic()

        def newcomer(i, g=g):
            return random_team(universe, rng_for(seed, "random", g, i), pool=settings.pool), {"op": "random", "generation": g}

        def child(i, g=g):
            rng = rng_for(seed, "child", g, i)
            parent = leaders[min(rng.sample(range(len(leaders)), 2))]          # the higher rated of two
            team, how = mutate(parent.team, universe, rng, donors, pool=settings.pool)
            return team, origin(how, parent)

        def origin(how, parent, g=g):
            donor = None if how["donor"] is None else leaders[how["donor"]].id
            return {"op": how["op"], "generation": g, "parent": parent.id, "donor": donor}

        def niche_newcomer(form, i, g=g):
            team = random_team(universe, rng_for(seed, "niche-random", g, form, i), pool=settings.pool, must_include=form)
            return team, {"op": "random", "generation": g, "niche": form}

        def niche_child(form, i, g=g):
            rng = rng_for(seed, "niche-child", g, form, i)
            parent = rng.choice(niches[form])
            team, how = mutate(parent.team, universe, rng, donors, pool=settings.pool, lock=form)
            return team, {**origin(how, parent), "niche": form}

        leaders = survivors[:settings.survivors]        # the global best; the rest of the survivors are niche teams
        donors = [r.team for r in leaders]
        if g == 0:
            new, redrawn = fill(settings.survivors + settings.children + settings.immigrants, newcomer, validate, seen)
        else:
            children, redrawn = fill(settings.children, child, validate, seen)
            immigrants, more = fill(settings.immigrants, newcomer, validate, seen)
            new, redrawn = children + immigrants, {k: redrawn[k] + more[k] for k in redrawn}
        if settings.niche_keep:
            niches = niche_teams(survivors or new, forms, settings.niche_keep)
            wants = [f for f in forms for _ in range(settings.niche_children)] if g else []
            for draw, asked in ((niche_child, [f for f in wants if niches[f]]),
                                (niche_newcomer, [f for f in forms for _ in range(settings.niche_keep - len(niches[f]))])):
                more_teams, more = fill_each(asked, draw, validate, seen)
                new, redrawn = new + more_teams, {k: redrawn[k] + more[k] for k in redrawn}
        population = survivors + new
        ids = [r.id for r in population]
        needed = population + [r for top in tops[-PROGRESS_LAG:] for r in top]
        provider.roster.clear()
        provider.roster.update({r.id: r for r in needed})

        pairs = matchmaking(ids, len(survivors), ids[:settings.panel], settings, cache.known, seed, g)
        pairs = [(a, b) if a < b else (b, a) for a, b in pairs]
        results = cache.estimate(pairs)
        elo = rate(ids, cache.known)
        survivors = select(population, elo, settings.dedup, settings.survivors, forms, settings.niche_keep)
        cache.keep({r.id for r in survivors})
        top = survivors[:PROGRESS_TOP]
        progress.append(new_against_old(top, tops[g - PROGRESS_LAG], cache, seed, g) if g >= PROGRESS_LAG else None)
        tops.append(top)

        out = folder(run, g)
        out.mkdir()
        write(out / "population.jsonl", jsonl(describe_rows(population, elo, universe, survivors)))
        lines = jsonl({"a": a, "b": b, **m._asdict()} for (a, b), m in zip(pairs, results, strict=True))
        write(out / "matchups.jsonl.gz", gzip.compress(lines.encode(), mtime=0))
        gaps = [abs(m.v_a + m.v_b - 1) for m in results if m.v_a is not None]
        info = {"generation": g, "new_against_old": progress[-1], "population": len(population),
                "survivors": len(survivors), "pairs": len(pairs), "redrawn": redrawn,
                "judge_self_gap": round(sum(gaps) / len(gaps), 6) if gaps else None,
                "seconds": round(time.monotonic() - t0, 1)}
        if forms:
            held = Counter(m["species"] for r in survivors for m in r.team["mons"])
            info["niches"] = {"teams": max(0, len(survivors) - settings.survivors), "fewest": min(held[f] for f in forms)}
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
