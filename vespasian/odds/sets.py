"""The set odds: for each form, how likely each item, ability, move and whole set is (docs/v2-plan.md 2.3).

    build(sets, universe, dex, pack_sha256, mix, smoothing, random) -> odds
    check(odds, universe, dex, pack_sha256) -> [problem]        the rules that do not need the pack

    {"format", "pack_sha256", "smoothing", "mix", "aliases": {id of another form: listed id},
     "species": {id: {"total", "random", "items": [[id, p]], "abilities": [[id, p]], "moves": [[id, p]],
                      "sets": [{"item", "ability", "moves", "w"}], "outside"}}}

total: how many of the pack's counted teams hold the form, each counted by its draw chance, scaled so that a team counts
1 on average. Without that scale the masses are far below 1 and the smoothing would drown them.
random: the same for the pack's random legal teams. What such a team runs is not known from the counted teams.

The p are meant to be honest: of the guesses given p, about p should be right. So two things count as "a set that is not
listed": the random teams, and `smoothing` made-up teams more (a form seen in few teams is little known).
    unlisted = smoothing + random,  all = total + unlisted
    w       = mass of the set / all. The KEPT heaviest are kept
    outside = 1 - the sum of the w: the chance of a set that is not listed (with the sets that were not kept)
    p       = (mass + unlisted x share / number of legal options) / all, share 4 for moves and 1 for the others: an
              unlisted set may hold any legal option. 1 for what every set of the form has: its only ability, its
              only move (Ditto)
The p of a form's moves sum to at most 4. docs/verification/v2/w6.md has the measured calibration.
"""
from __future__ import annotations

import math
from collections import defaultdict

from vespasian.odds import COUNTED

FORMAT = "vespasian-set-odds/2"
KEPT = 64
SLOTS = {"items": 1, "abilities": 1, "moves": 4}
SMOOTHING = 10.0


def options(universe, form: str) -> dict[str, list[str]]:
    s = universe.species[form]
    return {"items": [*universe.items, *s["stones"]], "abilities": s["abilities"], "moves": s["moves"]}


def in_order(x):
    """The heaviest set first, then by name."""
    return -x["w"], x["item"], x["ability"], x["moves"]


def build(sets, universe, dex: dict, pack_sha256: str, mix: dict, smoothing: float, random: dict) -> dict:
    """random: {form: mass of the random legal teams that hold it}"""
    if not smoothing > 0:
        raise ValueError(f"smoothing must be above 0, got {smoothing}")
    of_form = defaultdict(list)
    for s in sets:
        of_form[s.form].append(s)
    # six Pokemon a team: the mean mass of a set is the mean mass of a team
    mean = math.fsum(s.mass for s in sets) / len(sets)
    return {"format": FORMAT, "pack_sha256": pack_sha256, "smoothing": smoothing, "mix": mix, "sections": list(COUNTED),
            "aliases": dex["aliases"],
            "species": {form: _form(found, options(universe, form), mean, smoothing, random.get(form, 0.0) / mean)
                        for form, found in of_form.items()}}


def _form(found, legal: dict, mean: float, smoothing: float, random: float) -> dict:
    def heaviest(keys_of) -> list:
        """[(key, mass)], the heaviest first, then by key."""
        mass = defaultdict(list)
        for s in found:
            for key in keys_of(s):
                mass[key].append(s.mass / mean)
        return sorted(((k, math.fsum(xs)) for k, xs in mass.items()), key=lambda x: (-x[1], x[0]))

    total = math.fsum(s.mass / mean for s in found)
    unlisted = smoothing + random
    everything = total + unlisted

    def smoothed(kind, keys_of):
        n = len(legal[kind])
        if n <= SLOTS[kind]:
            return [[k, 1.0] for k in sorted(legal[kind])]
        # in the order of the written numbers: two masses that differ in the last digit alone can give one number
        return sorted(([k, (m + unlisted * SLOTS[kind] / n) / everything] for k, m in heaviest(keys_of)), key=lambda x: (-x[1], x[0]))

    kept = sorted(({"item": i, "ability": a, "moves": list(m), "w": x / everything}
                   for (i, a, m), x in heaviest(lambda s: [(s.item, s.ability, s.moves)])[:KEPT]), key=in_order)
    return {"total": total, "random": random,
            "items": smoothed("items", lambda s: [s.item]),
            "abilities": smoothed("abilities", lambda s: [s.ability]),
            "moves": smoothed("moves", lambda s: s.moves),
            "sets": kept, "outside": 1 - math.fsum(x["w"] for x in kept)}


def check(odds: dict, universe, dex: dict, pack_sha256: str) -> list[str]:
    out = []
    if odds.get("format") != FORMAT:
        out.append(f"format {odds.get('format')!r}, not {FORMAT}")
    if odds.get("pack_sha256") != pack_sha256:
        out.append(f"made from pack {odds.get('pack_sha256')}, not {pack_sha256}")
    if odds.get("aliases") != dex["aliases"]:
        out.append("aliases are not the other forms of the pinned dex")
    species = odds.get("species", {})
    out += [f"{f} has no odds" for f in universe.ids() if f not in species]
    for form, s in species.items():
        if form not in universe.species:
            out.append(f"{form} is not in the legal list")
            continue
        for kind, legal in options(universe, form).items():
            rows = s[kind]
            only = len(legal) <= SLOTS[kind]
            if not rows or not {k for k, _ in rows} <= set(legal):
                out.append(f"{form}: {kind} are not legal options")
            if any(not (0 < p < 1 or (only and p == 1)) for _, p in rows):
                out.append(f"{form}: {kind} hold a probability that is not between 0 and 1")
            if rows != sorted(rows, key=lambda x: (-x[1], x[0])):
                out.append(f"{form}: {kind} are not in order")
        sets = s["sets"]
        if not 1 <= len(sets) <= KEPT or sets != sorted(sets, key=in_order):
            out.append(f"{form}: sets are not the {KEPT} heaviest in order")
        if any(not x["w"] > 0 for x in sets) or not 0 < s["outside"] < 1 or \
                abs(math.fsum(x["w"] for x in sets) + s["outside"] - 1) > 1e-9:
            out.append(f"{form}: the weights of the sets and `outside` are not shares of 1")
    return out
