"""Pool script B (check 1.9b): the pool list built by the C13 rule from the DETAILED ("chaos") files.

Written separately from the first pool script (which reads the usage summary tables) and from
Phase 0's own throwaway pool script; it imports neither and shares no code with them. The two pool
scripts must give the same list.

    build(stats_dir, species, *, fmt, months, battles_from_files=True, battles=None, cutoff=1500,
          latest=None, n=100) -> list of {"rank", "entry", "usage", "team_appearances", "members"}

What it reads, per month, from <month>/chaos/<fmt>-<cutoff>.json:
  info["number of battles"]   the month's battles (the blend weight), unless battles_from_files is False
  data[name]["usage"]         the share of weighted teams that carried `name` (a fraction; x 100 = usage %)
and, for team appearances only, the latest month's usage summary table <month>/<fmt>-<cutoff>.txt:
  its "Raw" column (unweighted teams that carried the name), the count decisions.md fixes for A3. The
  chaos files' own "Raw count" is a different, larger count (about 12% higher), so it is not used; and
  the chaos files leave out names under about 0.01% usage, which the summary table still lists.
The fold (how a stats name maps to a pool entry) follows decisions.md row "Pool forms (C13 reading)":
Megas go to the forme they evolve from; a forme whose base stats and types equal its base species'
goes to the base species, so that also applies to the forme a Mega evolves from; any other forme stays.
Ranked by the battle-weighted usage blend (highest first, equal usage by name); team appearances = the
latest month's Raw column summed over every name the fold maps to the entry.
"""
from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path


class Fold:
    """Maps a stats name to its pool entry using Showdown's form records."""

    def __init__(self, species: dict):
        self.species = species

    @staticmethod
    def _cosmetic(forme_rec: dict, base_rec: dict) -> bool:
        if forme_rec["name"] == base_rec["name"]:
            return False
        stats_equal = all(forme_rec["baseStats"][k] == base_rec["baseStats"][k] for k in base_rec["baseStats"]) \
            and set(forme_rec["baseStats"]) == set(base_rec["baseStats"])
        return stats_equal and tuple(forme_rec["types"]) == tuple(base_rec["types"])

    def __call__(self, stats_name: str) -> str:
        try:
            rec = self.species[stats_name]
        except KeyError:
            raise KeyError(f"form data missing for {stats_name!r}") from None
        own = rec.get("megaFrom") if rec.get("isMega") else rec
        if own is None:
            raise ValueError(f"{stats_name}: a Mega without the forme it evolves from")
        return rec["base"]["name"] if self._cosmetic(own, rec["base"]) else own["name"]


def _chaos(stats_dir: Path, month: str, fmt: str, cutoff: int) -> dict:
    with open(stats_dir / month / "chaos" / f"{fmt}-{cutoff}.json", encoding="utf-8") as f:
        return json.load(f)


def _raw_column(stats_dir: Path, month: str, fmt: str, cutoff: int) -> dict[str, int]:
    """name -> the Raw column of the usage summary table (column 4 of each data row)."""
    out: dict[str, int] = {}
    for line in (stats_dir / month / f"{fmt}-{cutoff}.txt").read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.split("|")]
        # data rows: ['', rank, name, usage%, raw, %, real, %, '']
        if len(cells) == 9 and cells[1].isdigit() and cells[4].isdigit():
            out[cells[2]] = int(cells[4])
    if not out:
        raise ValueError(f"{month}: no rows in the usage summary table")
    return out


def build(stats_dir, species: dict, *, fmt: str, months: list[str], battles_from_files: bool = True,
          battles: dict | None = None, cutoff: int = 1500, latest: str | None = None, n: int = 100) -> list[dict]:
    stats_dir = Path(stats_dir)
    last = latest if latest is not None else months[-1]
    assert last in months, f"latest month {last} not among {months}"
    fold = Fold(species)
    weight: dict[str, int] = {}
    share: dict[str, dict[str, float]] = {}   # month -> stats name -> usage fraction
    for month in months:
        doc = _chaos(stats_dir, month, fmt, cutoff)
        if doc["info"].get("metagame") not in (None, fmt):
            raise ValueError(f"{month}: chaos file is for {doc['info'].get('metagame')}, expected {fmt}")
        weight[month] = int(doc["info"]["number of battles"]) if battles_from_files else int((battles or {})[month])
        share[month] = {name: float(d["usage"]) for name, d in doc["data"].items()}
    total_weight = sum(weight.values())
    raw_last = _raw_column(stats_dir, last, fmt, cutoff)

    blend: dict[str, float] = defaultdict(float)
    teams: dict[str, int] = defaultdict(int)
    who: dict[str, set] = defaultdict(set)
    for month in months:
        w = weight[month] / total_weight
        for name, frac in share[month].items():
            entry = fold(name)
            blend[entry] += 100.0 * frac * w
            who[entry].add(name)
    for name, count in raw_last.items():
        entry = fold(name)
        teams[entry] += count
        who[entry].add(name)

    ranked = sorted(blend.items(), key=lambda kv: (-kv[1], kv[0]))
    out = []
    for rank, (entry, usage) in enumerate(ranked[:n], start=1):
        out.append({"rank": rank, "entry": entry, "usage": usage, "team_appearances": teams[entry],
                    "members": sorted(who[entry])})
    return out
