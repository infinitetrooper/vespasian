"""The spread odds: a bucket table in the format of data/bucket-table.json.gz, made from a pack's own spreads.

    build(sets, universe, dex, pack_sha256, mix) -> table      rows and pool: the names of the legal list
    check(table, universe, dex, pack_sha256) -> [problem]      the rules that do not need the pack
    with_generic(spreads, attack) -> (spreads, added)          the top-up of a row with few spreads
    generic(attack) -> [spread]                                the 5 or 8 spreads it adds
    dex(universe_file) -> {"species", "megas", "aliases"}      vespasian/odds/dex.js

A Mega has no row of its own: the calculator finds its row by the form on the team sheet, and the spread is the same.
What differs is which attacking stat pays, so the generic spreads cover every form the Pokemon can fight as.
"""
from __future__ import annotations

import json
import math
import subprocess
from collections import defaultdict
from pathlib import Path

from vespasian.calc import buckets
from vespasian.odds import COUNTED

ROOT = Path(__file__).resolve().parents[2]
# What the generic spreads of a topped-up row weigh. A team never plays one as its own: only the "species" draws (2 of 10)
# take one from the row, so in a game it is met about a fifth as often as the row says (at 0.05: 1.1%, and 3.9 points too
# much of the row's weight; at 0.01: 0.2% and 0.8 points). They are there so that a rare form's row is not a handful of points.
GENERIC_SHARE = 0.01
METHOD = {
    **buckets.METHOD,
    "weight": "summed mass of the members / the row's total; the mass of a spread is the mix share x the team weight of "
              "every train team of the sections counted that has it",
    "rep": "the member with the most mass (ties: the spread text that sorts first)",
    "sections": list(COUNTED),
    "top_up_below": buckets.MIN_BUCKETS,
    "generic_share": GENERIC_SHARE,
    "generic": "a row with fewer distinct spreads gets those of the generic ones it lacks, which share generic_share of "
               "the weight evenly: attack and Speed maxed with each of the two natures, HP and attack maxed, for each "
               "attacking stat that the form, its Megas or its forms in battle attack with; HP and each defence maxed",
}


def dex(universe_file) -> dict:
    p = subprocess.run(["node", str(Path(__file__).with_name("dex.js")), str(Path(universe_file).resolve())], cwd=ROOT,
                       capture_output=True, text=True)
    if p.returncode:
        raise RuntimeError(f"dex.js failed: {p.stderr.strip()}")
    return json.loads(p.stdout)


def generic(attack: list[str]) -> list[str]:
    out = []
    if "atk" in attack:
        out += ["Adamant:2/32/0/0/0/32", "Jolly:2/32/0/0/0/32", "Adamant:32/32/0/0/2/0"]
    if "spa" in attack:
        out += ["Modest:2/0/0/32/0/32", "Timid:2/0/0/32/0/32", "Modest:32/0/0/32/2/0"]
    # the nature of a defensive spread lowers the attacking stat that is not used; with both in use, Attack
    natures = ("Impish", "Careful") if attack == ["atk"] else ("Bold", "Calm")
    return [*out, f"{natures[0]}:32/0/32/0/2/0", f"{natures[1]}:32/0/2/0/32/0"]


def with_generic(spreads: dict[str, float], attack: list[str]) -> tuple[dict[str, float], list[str]]:
    if len(spreads) >= buckets.MIN_BUCKETS:
        return spreads, []
    added = [t for t in generic(attack) if t not in spreads]
    each = math.fsum(spreads.values()) * GENERIC_SHARE / (1 - GENERIC_SHARE) / max(len(added), 1)
    return spreads | dict.fromkeys(added, each), added


def build(sets, universe, dex: dict, pack_sha256: str, mix: dict) -> dict:
    mass = defaultdict(lambda: defaultdict(list))
    for s in sets:
        mass[s.form][s.spread].append(s.mass)
    rows, topped_up = {}, {}
    for form, spreads in mass.items():
        name = universe.species[form]["name"]
        # fsum: the sum does not depend on the order of the teams
        full, added = with_generic({t: math.fsum(xs) for t, xs in spreads.items()}, dex["species"][form]["attack"])
        rows[name] = buckets.make_buckets(full)
        if added:
            topped_up[name] = added
    return {"stats_table_sha256": f"pack:{pack_sha256}", "method": {**METHOD, "mix": mix, "topped_up": topped_up},
            "pool": sorted(rows), "megas": dex["megas"], "rows": rows}


def check(table: dict, universe, dex: dict, pack_sha256: str) -> list[str]:
    out = []
    if table.get("stats_table_sha256") != f"pack:{pack_sha256}":
        out.append(f"made from {table.get('stats_table_sha256')}, not from pack:{pack_sha256}")
    names = sorted(s["name"] for s in universe.species.values())
    rows = table.get("rows", {})
    out += [f"{n} has no row" for n in names if n not in rows] + [f"{n} is not in the legal list" for n in rows if n not in names]
    if table.get("pool") != names:
        out.append("pool is not the names of the legal list")
    megas = table.get("megas", {})
    out += [f"megas: {m} leads to {megas.get(m)}, not {dex['megas'].get(m)}" for m in sorted(megas.keys() | dex["megas"].keys())
            if megas.get(m) != dex["megas"].get(m)]
    for name, row in rows.items():
        members = [m for b in row for m in b["members"]]
        if not min(buckets.MIN_BUCKETS, len(members)) <= len(row) <= buckets.MAX_BUCKETS or not row:
            out.append(f"{name}: {len(row)} buckets for {len(members)} spreads")
        if len(set(members)) != len(members):
            out.append(f"{name}: a spread is in two buckets")
        for m in members:
            try:
                points = buckets.parse(m)[1]
            except ValueError as e:
                out.append(f"{name}: {e}")
                continue
            if sum(points) > universe.sp_total or max(points) > universe.sp_max:
                out.append(f"{name}: {m} has too many Stat Points")
        out += [f"{name}: the rep {b['rep']} is not a member of its bucket" for b in row if b["rep"] not in b["members"]]
        if any(not b["weight"] > 0 for b in row):
            out.append(f"{name}: a bucket without weight")
        total = math.fsum(b["weight"] for b in row)
        if abs(total - 1) > buckets.SUM_TOL:
            out.append(f"{name}: the weights sum to {total}")
    return out
