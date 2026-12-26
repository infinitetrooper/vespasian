"""What the public data says about each form of the legal list.

    build(universe, usage_dir, sides) -> knowledge      sides: of replays (sources.read_sides) and tournaments (read_entries)
        {"forms": {id: {"popularity", "usage_n", "replay_n", "variants", "library", "mates_usage", "mates_replay"}},
         "teams": [real teams with open sheets], "sixes": [real sixes]}
    variants: {"" or a Mega Stone: {"n", "abilities", "items", "moves", "spreads"}}, usage weights of what is legal for the
        form. Smogon counts a Mega as an entry of its own ("Charizard-Mega-Y"); here it is its base form holding the stone.
    library: {json [item, ability, moves, nature]: weight}, whole sets from open team sheets of Regulation M-D replays.
    mates_*: {form: weight}; divided by usage_n or replay_n it is the chance that the form is on a team that holds this one.

Usage files count by weight: Regulation M-C doubles of the latest months at the 1760 cutoff first (VGC), all ratings a
little; a form with next to nothing there also reads the other Champions formats (THIN, OTHER_WEIGHT). A team of a replay
or of a tournament counts once however often it was played; more players, a higher rating, and a better tournament
result weigh more (side_weight, team_weight).
"""
from __future__ import annotations

import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path

from vespasian.realteams.sources import to_id

MONTH_WEIGHT = (1.0, 0.5, 0.25)         # the latest month of usage files, the one before, ...
LOW_CUTOFF = 0.02                       # a file of all ratings against one of the 1760 cutoff
THIN = 30                               # below this weight in the doubles files the other formats are read too
OTHER_WEIGHT = 0.05
MAX_WEIGHT = 8.0                        # no team is drawn more than this many times as often as a plain one
SPARE_POINTS = 4                        # a spread that leaves more stat points unused than this is nobody's real choice
KEEP = {"items": 25, "moves": 20, "spreads": 60, "library": 80, "mates": 120}


def rating_weight(rating) -> float:
    rating = rating or 0
    return 2.0 if rating >= 1600 else 1.5 if rating >= 1450 else 1.0 if rating >= 1250 else 0.7


def event_weight(event: dict) -> float:
    """A tournament entry: by its share of wins, and more for a place near the top of a large field."""
    games = event["wins"] + event["losses"]
    rate = event["wins"] / games if games >= 3 else 0.0
    w = 2.5 if rate >= 0.7 else 1.5 if rate >= 0.55 else 1.0 if rate >= 0.4 else 0.7
    placing = event.get("placing") or 10 ** 9
    if placing <= 4 and event["players"] >= 64:
        return 4.0
    return 3.0 if placing <= 8 and event["players"] >= 32 else w


def side_weight(side: dict) -> float:
    return event_weight(side["event"]) if side.get("event") else rating_weight(side["rating"])


def team_weight(best: float, players: int) -> float:
    return min(MAX_WEIGHT, best * (1 + math.log2(players)))


class Names:
    """Names as the sources write them -> (form id, Mega Stone or "")."""

    def __init__(self, universe):
        self.species, self.alias = universe.species, universe.data["aliases"]

    def form(self, name) -> str | None:
        i = to_id(name)
        i = self.alias.get(i, i)
        return i if i in self.species else None

    def only_form(self, name) -> str | None:
        """"Floette" -> floetteeternal: the one legal form of that Pokemon that has a Mega Stone."""
        found = [i for i, s in self.species.items() if i.startswith(to_id(name)) and s["stones"]]
        return found[0] if len(found) == 1 else None

    def split(self, name) -> tuple[str | None, str]:
        form = self.form(name)
        if form:
            return form, ""
        m = re.match(r"^(.*)-Mega(?:-([XYZ]))?$", name)
        if not m:
            return None, ""
        form = self.form(m.group(1)) or self.form(m.group(1).removesuffix("-M")) or self.only_form(m.group(1))
        if not form:
            return None, ""
        letter = (m.group(2) or "").lower()
        stones = [s for s in self.species[form]["stones"] if (s.endswith("ite" + letter) if letter else s.endswith("ite"))]
        return (form, stones[0]) if len(stones) == 1 else (None, "")


def spread_key(text: str, universe) -> str | None:
    """"Adamant:2/32/0/0/0/32" -> "adamant:2/32/0/0/0/32"; None when it is not Champions stat points (an EV spread) or
    leaves most of them unused (Showdown records a set without a spread as all zeros)."""
    try:
        nature, points = text.split(":")
        values = [int(x) for x in points.split("/")]
    except ValueError:
        return None
    ok = nature.lower() in universe.natures and len(values) == 6 and universe.sp_total - SPARE_POINTS <= sum(values) <= universe.sp_total and \
        0 <= min(values) and max(values) <= universe.sp_max
    return f"{nature.lower()}:{points}" if ok else None


def usage_files(usage_dir) -> tuple[list, list]:
    """([(path, weight)] of the doubles files, the same of every other Champions format)."""
    files = sorted(Path(usage_dir).glob("*-gen9champions*.json"))
    months = sorted({f.name[:7] for f in files}, reverse=True)
    doubles, other = [], []
    for f in files:
        age = months.index(f.name[:7])
        if "vgc" in f.name and age < len(MONTH_WEIGHT):
            doubles.append((f, MONTH_WEIGHT[age] * (1.0 if f.name.endswith("-1760.json") else LOW_CUTOFF)))
        elif "vgc" not in f.name and f.name.endswith("-0.json"):
            other.append((f, OTHER_WEIGHT))
    return doubles, other


def build(universe, usage_dir, sides) -> dict:
    names, species, items = Names(universe), universe.species, set(universe.data["items"])
    variants = defaultdict(lambda: defaultdict(lambda: {"n": 0.0, "abilities": Counter(), "items": Counter(),
                                                          "moves": Counter(), "spreads": Counter()}))
    mates, usage_n = defaultdict(Counter), Counter()

    def total(form) -> float:
        return sum(v["n"] for v in variants[form].values())

    def read(path, weight, doubles, only=None):
        for name, row in json.loads(Path(path).read_text())["data"].items():
            form, stone = names.split(name)
            if not form or (only is not None and form not in only):
                continue
            s, n = species[form], sum(row["Abilities"].values()) or 1.0
            v = variants[form][stone]
            v["n"] += weight * n
            for kind, legal in (("Abilities", s["abilities"]), ("Moves", s["moves"]), ("Items", () if stone else items)):
                for k, x in row[kind].items():
                    if k in legal:
                        v[kind.lower()][k] += weight * x
            for k, x in row["Spreads"].items():
                key = spread_key(k, universe)
                if key:
                    v["spreads"][key] += weight * x
            if doubles:
                usage_n[form] += weight * n
                for mate, x in row["Teammates"].items():
                    other, _ = names.split(mate)
                    if other and species[other]["base"] != s["base"]:
                        mates[form][other] += weight * x

    doubles, other = usage_files(usage_dir)
    for path, weight in doubles:
        read(path, weight, True)
    thin = {f for f in species if total(f) < THIN}
    for path, weight in other:
        read(path, weight, False, thin)

    teams, sixes = {}, defaultdict(lambda: {"players": set(), "games": 0, "rating": 0, "best": 0.0})
    for side in sides:
        forms = [names.form(p) for p in side["poke"]]
        if None in forms or len({species[f]["base"] for f in forms}) != 6:
            continue
        six = sixes[tuple(sorted(forms))]
        six["players"].add(side["player"])
        six["games"] += 1
        six["rating"] = max(six["rating"], side["rating"] or 0)
        six["best"] = max(six["best"], side_weight(side))
        sets = sheet(side["sets"], names, universe)
        if sets:
            t = teams.setdefault(json.dumps(sets, sort_keys=True), {"sets": sets, "players": set(), "games": 0, "wins": 0, "rating": 0,
                                                                    "best": 0.0, "event": None})
            event = side.get("event")
            t["players"].add(side["player"])
            t["games"] += event["wins"] + event["losses"] if event else 1
            t["wins"] += event["wins"] if event else bool(side["won"])
            t["rating"] = max(t["rating"], side["rating"] or 0)
            t["best"] = max(t["best"], side_weight(side))
            if event and (t["event"] is None or event_weight(event) > event_weight(t["event"])):
                t["event"] = event

    library, replay_n, replay_mates = defaultdict(Counter), Counter(), defaultdict(Counter)
    for t in teams.values():
        t["w"] = team_weight(t["best"], len(t["players"]))
        for s in t["sets"]:
            library[s["species"]][json.dumps([s["item"], s["ability"], s["moves"], s["nature"]])] += t["w"]
    for forms, six in sixes.items():
        w = team_weight(six["best"], len(six["players"]))
        for f in forms:
            replay_n[f] += w
            for g in forms:
                if g != f:
                    replay_mates[f][g] += w

    all_usage, all_replay = sum(usage_n.values()) or 1.0, sum(replay_n.values()) or 1.0
    return {
        "forms": {f: {"popularity": 0.6 * replay_n[f] / all_replay + 0.4 * usage_n[f] / all_usage,
                      "usage_n": usage_n[f], "replay_n": replay_n[f],
                      "variants": {stone: {"n": v["n"], "abilities": dict(v["abilities"]), **{k: top(v[k], KEEP[k]) for k in ("items", "moves", "spreads")}}
                                   for stone, v in variants[f].items() if v["n"] > 0},
                      "library": top(library[f], KEEP["library"]), "mates_usage": top(mates[f], KEEP["mates"]),
                      "mates_replay": dict(replay_mates[f])} for f in sorted(species)},
        "teams": [{"sets": t["sets"], "w": t["w"], "players": len(t["players"]), "games": t["games"], "wins": t["wins"],
                   "rating": t["rating"], "event": t["event"]} for _, t in sorted(teams.items())],
        "sixes": [{"six": list(k), "players": len(e["players"]), "games": e["games"], "rating": e["rating"]}
                  for k, e in sorted(sixes.items())],
    }


def sheet(sets, names: Names, universe) -> list[dict] | None:
    """An open team sheet as six legal sets sorted by form, or None when it is not six or holds what is not legal."""
    if not sets or len(sets) != 6:
        return None
    out, items = [], set(universe.data["items"])
    for s in sets:
        form = names.form(s["species"])
        legal = form and universe.species[form]
        if not legal or s["ability"] not in legal["abilities"] or not (s["item"] in items or s["item"] in legal["stones"]) or \
                not 1 <= len(s["moves"]) <= 4 or any(m not in legal["moves"] for m in s["moves"]) or s["nature"] not in universe.natures:
            return None
        out.append({"species": form, "item": s["item"], "ability": s["ability"], "moves": sorted(s["moves"]), "nature": s["nature"]})
    return sorted(out, key=lambda s: s["species"])


def top(counts, n: int) -> dict:
    return dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:n])
