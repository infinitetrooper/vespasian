"""The final round robin, the final Elo and the final cut (docs/team-builder-plan.md 4.7).

    finalists(run, universe, provider, validate, count=300, top=100, level=None, out=None) -> [the top teams' rows]
        The best `count` survivors of the last generation, merged at `level` (default: the run's), all play all; one
        fit; merged again; the best `top` stay. Writes run/final/: candidates.jsonl (every finalist), top.jsonl,
        matrix_preview.npy (row a, column b: a's score against b, over top.jsonl's teams) and elo_preview.json.
"""
from __future__ import annotations

import io
import itertools
import json
from pathlib import Path

import numpy as np

from vespasian.teambuilder.matchups import Cache
from vespasian.teambuilder.search import (describe_rows, folder, jsonl, last_generation, load_rows, rate, read_rows,
                                          select, write)


def finalists(run, universe, provider, validate, *, count: int = 300, top: int = 100, level: str | None = None,
              out=None) -> list[dict]:
    run = Path(run)
    last = last_generation(run)
    if last < 0:
        raise ValueError(f"{run} holds no finished generation; run search first")
    level = level or json.loads((run / "config.json").read_text())["settings"]["dedup"]
    survivors = load_rows([d for d in read_rows(folder(run, last) / "population.jsonl") if d["survivor"]], validate)
    rows = select(survivors, [-k for k in range(len(survivors))], level, count)      # they are in rank order
    provider.roster.clear()
    provider.roster.update({r.id: r for r in rows})
    ids = [r.id for r in rows]
    cache = Cache(provider)
    cache.estimate(list(itertools.combinations(ids, 2)))
    elo = rate(ids, cache.known)
    best = select(rows, elo, level, top)
    elo_of = dict(zip(ids, elo))
    described = describe_rows(best, [elo_of[r.id] for r in best], universe, best)

    matrix = np.full((len(best), len(best)), 0.5)
    pairs = [(a, b) for a in range(len(best)) for b in range(len(best)) if a != b]
    for (a, b), m in zip(pairs, cache.estimate([(best[a].id, best[b].id) for a, b in pairs])):
        matrix[a, b] = m.score
    data = io.BytesIO()
    np.save(data, matrix)

    out = Path(out) if out else run / "final"
    out.mkdir(parents=True, exist_ok=True)
    write(out / "candidates.jsonl", jsonl(describe_rows(rows, elo, universe, best)))
    write(out / "matrix_preview.npy", data.getvalue())
    write(out / "elo_preview.json", json.dumps(
        {"generation": last, "dedup": level, "field": len(rows), "shuffles": getattr(provider, "shuffles", None),
         "ratings": [{"id": d["id"], "elo": d["elo"], "rank": d["rank"]} for d in described]}, indent=1) + "\n")
    write(out / "top.jsonl", jsonl(described))
    return described
