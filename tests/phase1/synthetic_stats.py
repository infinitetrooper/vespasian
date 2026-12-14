"""Synthetic usage-stats files for the pool and stats-table tests (no network, no real data).

Writes the same layout and formats as Smogon's stats site, for one made-up format:
    <dir>/<month>/<fmt>-<cutoff>.txt          usage summary table
    <dir>/<month>/chaos/<fmt>-<cutoff>.json   detailed per-Pokémon data
and returns the species form data in the shape engine/tools/species_forms.js writes.
"""
from __future__ import annotations

import json
from pathlib import Path

FMT = "gen9testformat"
MONTHS = ["2026-01", "2026-02"]
BATTLES = {"2026-01": 1000, "2026-02": 3000}
CUTOFF = 1500


def _rec(name, base, *, forme="", stats=None, types=None, mega_from=None, num=1):
    stats = stats or {"hp": 80, "atk": 80, "def": 80, "spa": 80, "spd": 80, "spe": 80}
    types = types or ["Normal"]
    r = {
        "name": name, "exists": True, "baseSpecies": base, "forme": forme, "isMega": mega_from is not None,
        "battleOnly": mega_from, "changesFrom": None, "requiredItem": None, "baseStats": stats, "types": types,
        "gender": "", "num": num,
    }
    return r


def species() -> dict:
    s = {}
    alpha = _rec("Alpha", "Alpha", num=1)
    s["Alpha"] = alpha
    s["Alpha-Mega"] = _rec("Alpha-Mega", "Alpha", forme="Mega", mega_from="Alpha", num=1,
                           stats={"hp": 80, "atk": 120, "def": 100, "spa": 80, "spd": 80, "spe": 100})
    s["Beta"] = _rec("Beta", "Beta", num=2, types=["Water"])
    s["Beta-F"] = _rec("Beta-F", "Beta", forme="F", num=2, types=["Water"])  # same stats and types: folds
    s["Gamma"] = _rec("Gamma", "Gamma", num=3, types=["Fire"])
    s["Gamma-Alola"] = _rec("Gamma-Alola", "Gamma", forme="Alola", num=3, types=["Ice"])  # different: own entry
    s["Delta"] = _rec("Delta", "Delta", num=4, types=["Psychic"])
    s["Delta-F"] = _rec("Delta-F", "Delta", forme="F", num=4, types=["Psychic"],
                        stats={"hp": 70, "atk": 55, "def": 65, "spa": 95, "spd": 105, "spe": 85})  # own entry
    s["Eps"] = _rec("Eps", "Eps", num=5, types=["Grass"])
    for n, r in s.items():
        r["base"] = dict(s[r["baseSpecies"]]) if n != r["baseSpecies"] else dict(r)
        r["base"].pop("base", None)
        if r["isMega"]:
            r["megaFrom"] = {k: v for k, v in s[r["battleOnly"]].items() if k != "base"}
        r["isCosmeticOfBase"] = False
    return s


# usage % and Raw per month for each stats name (made up)
USAGE = {
    "2026-01": {"Alpha": (30.0, 300), "Alpha-Mega": (10.0, 100), "Beta": (20.0, 200), "Beta-F": (5.0, 50),
                "Gamma": (22.0, 220), "Gamma-Alola": (18.0, 180), "Delta": (3.0, 30), "Delta-F": (12.0, 120),
                "Eps": (2.0, 20)},
    "2026-02": {"Alpha": (25.0, 750), "Alpha-Mega": (12.0, 360), "Beta": (21.0, 630), "Beta-F": (6.0, 180),
                "Gamma": (15.0, 450), "Gamma-Alola": (24.0, 720), "Delta": (4.0, 120), "Delta-F": (11.0, 330),
                "Eps": (1.0, 30)},
}

# blended by battles (1000, 3000): entry usage = members summed
#   Alpha 40.0/37.0 -> 37.75 ; Beta 25/27 -> 26.5 ; Gamma-Alola 18/24 -> 22.5 ; Gamma 22/15 -> 16.75
#   Delta-F 12/11 -> 11.25 ; Delta 3/4 -> 3.75 ; Eps 2/1 -> 1.25
EXPECTED_ORDER = ["Alpha", "Beta", "Gamma-Alola", "Gamma", "Delta-F", "Delta", "Eps"]
EXPECTED_MEMBERS = {"Alpha": {"Alpha", "Alpha-Mega"}, "Beta": {"Beta", "Beta-F"}}
# team appearances = latest month (2026-02) Raw summed over members
EXPECTED_TEAMS = {"Alpha": 1110, "Beta": 810, "Gamma-Alola": 720, "Gamma": 450, "Delta-F": 330, "Delta": 120, "Eps": 30}


def _detail(name: str, month: str) -> dict:
    k = 1 if month == MONTHS[0] else 2
    return {
        "Abilities": {f"{name.lower()}ability": 3.0 * k, "otherability": 1.0},
        "Items": {"leftovers": 2.0, f"{name.lower()}item": 2.0 * k},
        "Spreads": {"Adamant:2/32/0/0/0/32": 3.0, f"Modest:2/0/0/32/0/{30 + k}": 1.0 * k},
        "Moves": {"protect": 4.0, "tackle": 1.0 * k, "": 0.5},
        "Teammates": {"Alpha" if name != "Alpha" else "Beta": 2.0 * k, "Eps" if name != "Eps" else "Gamma": 1.0},
        "Happiness": {"255": 1.0},
        "Checks and Counters": {},
        "Viability Ceiling": [1, 1, 1, 1],
    }


def write(stats_dir: Path) -> dict:
    for m in MONTHS:
        d = stats_dir / m
        (d / "chaos").mkdir(parents=True, exist_ok=True)
        rows = sorted(USAGE[m].items(), key=lambda kv: -kv[1][0])
        lines = [f" Total battles: {BATTLES[m]}", " Avg. weight/team: 0.5",
                 " + ---- + ------------------ + --------- + ------ + ------- + ------ + ------- + ",
                 " | Rank | Pokemon            | Usage %   | Raw    | %       | Real   | %       | ",
                 " + ---- + ------------------ + --------- + ------ + ------- + ------ + ------- + "]
        for i, (n, (u, raw)) in enumerate(rows, 1):
            lines.append(f" | {i:<4} | {n:<18} | {u:8.5f}% | {raw:<6} | {u:6.3f}% | {raw:<6} | {u:6.3f}% | ")
        lines.append(" + ---- + ------------------ + --------- + ------ + ------- + ------ + ------- + ")
        (d / f"{FMT}-{CUTOFF}.txt").write_text("\n".join(lines) + "\n")
        chaos = {"info": {"metagame": FMT, "cutoff": float(CUTOFF), "cutoff deviation": 0, "team type": None,
                          "number of battles": BATTLES[m]},
                 "data": {n: {"Raw count": raw, "usage": u / 100, **_detail(n, m)} for n, (u, raw) in USAGE[m].items()}}
        (d / "chaos" / f"{FMT}-{CUTOFF}.json").write_text(json.dumps(chaos))
    return species()
