"""A quick look at very many random teams, to start searches from strong and different ones
(docs/team-builder-decisions.md, "Going wide").

    screen(out, universe, provider, validate, sizes, seed, pool="all", resume=False, log=print) -> out/top.jsonl
        1. The bank: `bank` random legal sets, every Pokemon about as often. The screened teams are made of these, so
           the judge's work on a set (fast.py) serves every team it is in.
        2. The panel: `panel_from` random teams meet each other; the best `panel` stay as everyone's opponents.
        3. Batches of `batch` random teams until `teams` are done. stages is ((opponents, keep), ...): every team of a
           batch meets that many panel teams it has not met, and the best `keep` go on to the next stage. The batches
           are drawn alike, so the best of each batch stand for the best of all.
        4. What each set was worth in those teams, all else equal, is fitted. That guess is free, so `guessed` more teams
           are drawn, and of every `guess_ratio` of them the one with the best guess is judged like the others.
        5. Those left meet `last` more panel teams each. top.jsonl: {"id", "team", "rating"}, best first.
    Sizes(...)      the defaults judge 1.2 million teams and look at 50 million more
    worth(teams, ratings, count) -> (base, what each of `count` sets adds)

Files: bank.jsonl, panel.jsonl, a batch-NNNN.jsonl (the best) and batch-NNNN.npz (every team's sets and first rating)
per batch, worth.npy, top.jsonl, DONE. --resume goes on after the last finished batch.
"""
from __future__ import annotations

import io
import json
import time
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from vespasian.teambuilder.evolve import (Settings, config_differences, jsonl, make_config, matchmaking, quick_rating,
                                          rate, read_rows, select, write)
from vespasian.teambuilder.generate import Row, fill, random_team
from vespasian.teambuilder.matchups import Cache
from vespasian.teambuilder.team import canonical, team_id
from vespasian.teambuilder.universe import rng_for

RIDGE = 5.0                 # worth: a set counts as if it had also been in this many average teams


@dataclass(frozen=True)
class Sizes:
    teams: int = 1_000_000
    guessed: int = 50_000_000
    guess_ratio: int = 250
    batch: int = 10_000
    stages: tuple = ((2, 1000), (4, 200), (8, 50))
    bank: int = 20_000
    panel_from: int = 1000
    panel: int = 32
    last: int = 16


def worth(teams: np.ndarray, ratings: np.ndarray, count: int, rounds: int = 60) -> tuple[float, np.ndarray]:
    """Least squares for rating = base + the sum of its sets' worth (conjugate gradients)."""
    base = float(ratings.mean())

    def back(x):
        return np.bincount(teams.reshape(-1), np.repeat(x, teams.shape[1]), count)
    w = np.zeros(count)
    r = back(ratings - base)
    d, rr = r.copy(), r @ r
    for _ in range(rounds):
        if rr < 1e-9:
            break
        ad = back(w_of(d, teams)) + RIDGE * d
        a = rr / (d @ ad)
        w += a * d
        r -= a * ad
        rr, before = r @ r, rr
        d = r + rr / before * d
    return base, w


def w_of(w: np.ndarray, teams: np.ndarray) -> np.ndarray:
    return w[teams].sum(1)


class Bank:
    """Legal sets, and teams as rows of six set numbers."""

    def __init__(self, sets: list[dict], packed: list[str | None], universe):
        def numbers(values):
            return np.unique(values, return_inverse=True)[1]
        self.sets, self.packed = sets, packed
        self.bases = numbers([universe.species[m["species"]]["base"] for m in sets])
        self.items = numbers([m["item"] for m in sets])
        self.stones = np.array([universe.stones([m["item"]]) for m in sets])
        self.max_stones = universe.max_stones

    def draw(self, count: int, rng) -> np.ndarray:
        """`count` random teams without a repeated Pokemon or item."""
        out, have = [], 0
        while have < count:
            t = np.sort(rng.integers(0, len(self.sets), (2 * (count - have) + 100, 6), dtype=np.int32), axis=1)
            for kind in (self.bases, self.items):
                k = np.sort(kind[t], axis=1)
                t = t[(k[:, 1:] != k[:, :-1]).all(1)]
            t = t[self.stones[t].sum(1) <= self.max_stones]
            out.append(t)
            have += len(t)
        return np.concatenate(out)[:count]

    def row(self, numbers, name: str) -> Row:
        order = sorted(numbers, key=lambda i: self.sets[i]["species"])
        packed = None if self.packed[order[0]] is None else "]".join(self.packed[i] for i in order)
        return Row({"mons": [self.sets[i] for i in order]}, {}, packed, name)


def _described(rows: list[Row], rating: dict) -> list[dict]:
    return [{"id": r.id, "team": r.team, "rating": round(rating[r.id], 6)}
            for r in sorted(rows, key=lambda r: (-rating[r.id], r.id))]


def _npz(**arrays) -> bytes:
    data = io.BytesIO()
    np.savez(data, **arrays)
    return data.getvalue()


def screen(out, universe, provider, validate, sizes: Sizes, seed: int, *, pool: str = "all", resume: bool = False,
           log=print) -> Path:
    out = Path(out)
    settings = Settings(pool=pool, judge_pool=getattr(universe, "judge_pool_spec", "default"), share=24,
                        uncounted=not universe.counted)
    config = {**make_config(universe, provider.judge, settings, seed), "sizes": json.loads(json.dumps(asdict(sizes)))}
    if (out / "config.json").exists():
        if not resume:
            raise ValueError(f"{out} already holds a screen; --resume continues it")
        differences = config_differences(json.loads((out / "config.json").read_text()), config)
        if differences:
            raise ValueError("cannot resume with another configuration: " + "; ".join(differences))
    out.mkdir(parents=True, exist_ok=True)
    write(out / "config.json", json.dumps(config, indent=1) + "\n")

    def draw(purpose):
        return lambda i: (random_team(universe, rng_for(seed, purpose, i), pool=pool), {"op": "random"})

    def load(rows) -> list[Row]:
        return [Row(d["team"], {}, x["packed"], d["id"]) for d, x in zip(rows, validate([d["team"] for d in rows]))]

    if not (out / "bank.jsonl").exists():
        rows, _ = fill(-(-sizes.bank // 6), draw("bank"), validate, set())
        write(out / "bank.jsonl", jsonl({"set": m, "packed": p} for r in rows for m, p in
                                        zip(r.team["mons"], r.packed.split("]") if r.packed else [None] * 6, strict=True)))
    lines = read_rows(out / "bank.jsonl")
    bank = Bank([d["set"] for d in lines], [d["packed"] for d in lines], universe)

    if not (out / "panel.jsonl").exists():
        t0 = time.monotonic()
        rows, _ = fill(sizes.panel_from, draw("panel"), validate, set())
        provider.roster.clear()
        provider.roster.update({r.id: r for r in rows})
        cache = Cache(provider)
        ids = [r.id for r in rows]
        cache.estimate(matchmaking(ids, 0, ids[:sizes.panel], settings, {}, seed, 0))
        elo = rate(ids, cache.known)
        best = select(rows, elo, "six", sizes.panel)
        write(out / "panel.jsonl", jsonl(_described(best, dict(zip(ids, map(float, elo))))))
        log(json.dumps({"panel": len(best), "seconds": round(time.monotonic() - t0, 1)}))
    described = read_rows(out / "panel.jsonl")
    panel, elo = load(described), {d["id"]: d["rating"] for d in described}

    def meet(rows: list[Row], count: int, scores: dict, *where) -> dict:
        """Every row meets `count` panel teams it has not met -> its rating over all it has met."""
        provider.roster.clear()
        provider.roster.update({r.id: r for r in (*panel, *rows)})
        rng, pairs = rng_for(seed, "screen", *where), []
        for r in rows:
            met = {o for o, _ in scores[r.id]} | {r.id}
            free = [o for o in elo if o not in met]
            pairs += [(r.id, o) for o in rng.sample(free, min(count, len(free)))]
        for (a, o), m in zip(pairs, provider.estimate(pairs), strict=True):
            scores[a].append((o, m.score))
        return {r.id: quick_rating(scores[r.id], elo) for r in rows}

    def judge(b: int, teams: np.ndarray, **more) -> None:
        """One batch: every team at the first stage, the best of them at the next ones."""
        t0 = time.monotonic()
        rows = [bank.row(t, f"{b}:{k:06d}") for k, t in enumerate(teams.tolist())]
        scores: dict = defaultdict(list)
        for stage, (count, keep) in enumerate(sizes.stages):
            rating = meet(rows, count, scores, b, stage)
            if stage == 0:
                first = np.array([rating[r.id] for r in rows], dtype=np.float32)
            rows = sorted(rows, key=lambda r: (-rating[r.id], r.id))[:keep]
        best = [{"id": team_id(r.team), "team": canonical(r.team), "rating": round(rating[r.id], 6), "met": scores[r.id]}
                for r in rows]
        write(out / f"batch-{b:04d}.npz", _npz(teams=teams, first=first))
        write(out / f"batch-{b:04d}.jsonl", jsonl(best))
        log(json.dumps({"batch": b + 1, "of": wide + guided, "best": round(best[0]["rating"]), **more,
                        "seconds": round(time.monotonic() - t0, 1)}))

    if hasattr(provider, "prepare"):
        t0 = time.monotonic()
        provider.prepare(bank.packed, [r.packed for r in panel], log)
        log(json.dumps({"bank": len(bank.packed), "seconds": round(time.monotonic() - t0, 1)}))
    wide = -(-sizes.teams // sizes.batch)
    guided = -(-sizes.guessed // (sizes.batch * sizes.guess_ratio))
    for b in range(wide + guided):
        if (out / f"batch-{b:04d}.jsonl").exists():
            continue
        rng = np.random.default_rng(rng_for(seed, "wide", b).getrandbits(64))
        if b < wide:
            judge(b, bank.draw(min(sizes.batch, sizes.teams - b * sizes.batch), rng))
            continue
        if not (out / "worth.npy").exists():
            seen = [np.load(out / f"batch-{k:04d}.npz") for k in range(wide)]
            teams, first = (np.concatenate([d[k] for d in seen]) for k in ("teams", "first"))
            cut = len(teams) * 9 // 10
            base, w = worth(teams[:cut], first[:cut], len(bank.sets))
            log(json.dumps({"guess_correlation": round(float(np.corrcoef(w_of(w, teams[cut:]), first[cut:])[0, 1]), 3)}))
            data = io.BytesIO()
            np.save(data, worth(teams, first, len(bank.sets))[1])
            write(out / "worth.npy", data.getvalue())
        w = np.load(out / "worth.npy")
        kept = []
        for _ in range(10):                 # a tenth of the batch at a time, for the memory
            teams = bank.draw(sizes.batch * sizes.guess_ratio // 10, rng)
            kept.append(teams[np.argsort(-w_of(w, teams), kind="stable")[:sizes.batch // 10]])
        judge(b, np.concatenate(kept), looked_at=sizes.batch * sizes.guess_ratio)

    left = {d["id"]: d for b in range(wide + guided) for d in read_rows(out / f"batch-{b:04d}.jsonl")}
    rows = load(list(left.values()))
    rating = meet(rows, sizes.last, {i: [tuple(x) for x in d["met"]] for i, d in left.items()}, "last")
    write(out / "top.jsonl", jsonl(_described(rows, rating)))
    write(out / "DONE", json.dumps({"teams": sizes.teams, "guessed": sizes.guessed, "kept": len(rows)}) + "\n")
    return out / "top.jsonl"
