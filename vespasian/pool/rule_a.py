"""Pool script A (check 1.9b): the pool list built by the C13 rule from the usage SUMMARY TABLES.

Written separately from the second pool script (which reads the detailed "chaos" files) and from
Phase 0's own throwaway pool script; it imports neither and shares no code with them.

    build(stats_dir, species, *, fmt, months, battles_from_files=True, battles=None, cutoff=1500,
          latest=None, n=100) -> list of {"rank", "entry", "usage", "team_appearances", "members"}

Rule [B3, B4, C13] (decisions.md rows "Pool forms (C13 reading)" and "Pool ranking and A3 count"):
  - a Mega's usage counts for the forme it Mega Evolves from; if that forme has the same base stats and
    types as its base species, for the base species (Meowstic-F-Mega -> Meowstic);
  - a forme with the same base stats and types as its base species (a cosmetic or gender forme) counts
    for its base species;
  - any other forme is its own entry;
  - entries are ranked by usage % at the cutoff, blended over the months weighted by each month's
    battles ("Total battles" in each table, unless battles_from_files is False and `battles` is given);
  - team appearances = the latest month's "Raw" column summed over the entry's members.
`species` maps every stats name to Showdown's form record (vespasian.pool.forms.species_data).
`members` lists the stats names (as written in the tables) that make up each entry.
"""
from __future__ import annotations

import re
from pathlib import Path

_BATTLES = re.compile(r"Total battles:\s*(\d+)")
# | Rank | Pokemon | Usage % | Raw | % | Real | % |
_ROW = re.compile(r"^\s*\|\s*(\d+)\s*\|\s*(.+?)\s*\|\s*([0-9.]+)%\s*\|\s*(\d+)\s*\|\s*[0-9.]+%\s*\|\s*(\d+)\s*\|\s*[0-9.]+%\s*\|\s*$")


def read_table(path: Path) -> tuple[int, dict[str, tuple[float, int]]]:
    """(total battles, {name: (usage %, raw)}) from one usage summary table."""
    text = path.read_text(encoding="utf-8")
    m = _BATTLES.search(text)
    if not m:
        raise ValueError(f"{path}: no 'Total battles' line")
    rows: dict[str, tuple[float, int]] = {}
    for line in text.splitlines():
        r = _ROW.match(line)
        if r:
            name = r[2]
            if name in rows:
                raise ValueError(f"{path}: {name} listed twice")
            rows[name] = (float(r[3]), int(r[4]))
    if not rows:
        raise ValueError(f"{path}: no rows")
    return int(m[1]), rows


def _same_battle_data(a: dict, b: dict) -> bool:
    return a["baseStats"] == b["baseStats"] and list(a["types"]) == list(b["types"])


def entry_name(rec: dict) -> str:
    """The pool entry (Showdown's canonical name) a stats name's usage counts for."""
    base = rec["base"]
    target = rec["megaFrom"] if rec["isMega"] else rec
    if target["name"] != base["name"] and _same_battle_data(target, base):
        return base["name"]
    return target["name"]


def build(stats_dir, species: dict, *, fmt: str, months: list[str], battles_from_files: bool = True,
          battles: dict | None = None, cutoff: int = 1500, latest: str | None = None, n: int = 100) -> list[dict]:
    stats_dir = Path(stats_dir)
    latest = latest or months[-1]
    if latest not in months:
        raise ValueError(f"latest month {latest} is not one of {months}")
    tables = {}
    for m in months:
        b, rows = read_table(stats_dir / m / f"{fmt}-{cutoff}.txt")
        if not battles_from_files:
            if not battles or m not in battles:
                raise ValueError(f"battles_from_files=False needs battles for {m}")
            b = battles[m]
        tables[m] = (b, rows)
    total = sum(b for b, _ in tables.values())
    usage: dict[str, float] = {}
    members: dict[str, list[str]] = {}
    teams: dict[str, int] = {}
    for m in months:
        b, rows = tables[m]
        for name, (pct, raw) in rows.items():
            if name not in species:
                raise KeyError(f"no form data for stats name {name!r}")
            e = entry_name(species[name])
            usage[e] = usage.get(e, 0.0) + pct * b / total
            if name not in members.setdefault(e, []):
                members[e].append(name)
            if m == latest:
                teams[e] = teams.get(e, 0) + raw
    order = sorted(usage, key=lambda e: (-usage[e], e))[:n]
    return [{"rank": i, "entry": e, "usage": usage[e], "team_appearances": teams.get(e, 0),
             "members": sorted(members[e])} for i, e in enumerate(order, 1)]
