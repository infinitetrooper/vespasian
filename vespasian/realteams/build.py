"""A batch of realistic teams from the knowledge.

    Builder(universe, knowledge, seed)
        .dress(forms, sheet=None) -> (team, how)    sets for six forms; a form on the open sheet keeps its set from there
        .grow(seed_form) -> [six forms]             teammates drawn one by one by who is played with those already chosen
        .draw_set(form, held, stones_left) -> (mon, how)
    batch(builder, validate, count, floor, known_ids=(), known_sixes=(), known_sets=()) -> [row]
        known_*: of earlier batches. No team is made again, also not with other stat points (known_sets: merge_key
        "stats"), and no built team repeats a six.
        row: {"id", "six", "team", "packed", "weight", "source", "detail"}; only teams that the validator accepts and
        that are complete (incomplete)
    marks(rows, universe, floor) -> {"problems": [...], ...}       what `check` prints; MARKS are the limits

Where a batch's teams come from, in this order:
    replay-sheet, tournament-sheet
                  a real team from an open team sheet or a tournament's team list, best weight first, up to SHEET_SHARE of the batch (less when the
                  floor needs the room). Its stat points
                  are drawn from the usage spreads of that form with that nature (a sheet does not show them).
    stats-floor   for every form in fewer than `floor` teams: teams grown around it
    replay-six    a real six from a team preview without a sheet (rated 1300+ or played by two people), sets drawn
    stats         teams grown around a form drawn by the square root of its popularity
How one set is drawn (draw_set): a whole set from the form's library of open sheets, more often the more sheets there are
(LIBRARY_PRIOR); else from the usage odds of one of its variants; else, for a form no source knows, by rule (rule_moves).
"""
from __future__ import annotations

import json
import math
from collections import Counter
from pathlib import Path

from vespasian.realteams.knowledge import SPARE_POINTS
from vespasian.teambuilder.team import merge_key, team_id
from vespasian.teambuilder.universe import ROOT, rng_for

SHEET_SHARE = 0.6           # at most this much of a batch is real teams with open sheets
SHARE_STEP = 0.05           # how much less when the floor does not fit beside them
SIX_SHARE = 0.9             # real sixes without a sheet are added until the batch is this full
MAX_STONES = 2              # Mega Stones on a team whose sets are drawn; a real sheet may hold more
LIBRARY_PRIOR = 2.0         # a library of this weight is used for half the draws
REPLAY_PRIOR = 15.0         # a form with this weight in replays takes half its teammates from replays, half from usage
SIX_RATING = 1300
MARKS = {"min_sixes": 4, "max_form": 0.5, "max_same_4": 0.2, "different_sixes": 0.3}
STATS = ("hp", "atk", "def", "spa", "spd", "spe")
LOCKING = frozenset(("choiceband", "choicespecs", "choicescarf", "assaultvest"))     # no status move works with these
SPARE_ITEMS = ("sitrusberry", "focussash", "lifeorb", "leftovers", "lumberry", "mentalherb", "rockyhelmet", "expertbelt",
               "scopelens", "shellbell", "whiteherb", "oranberry")
# moves that need something a rule-made set does not arrange
CONDITIONAL = frozenset(("belch", "futuresight", "lastresort", "focuspunch", "dreameater", "synchronoise", "snore", "steelroller",
                         "burnup", "doubleshock", "poltergeist", "fakeout", "firstimpression"))


class Builder:
    def __init__(self, universe, knowledge: dict, seed: int, dex=None):
        self.universe, self.species, self.forms = universe, universe.species, knowledge["forms"]
        self.items = frozenset(universe.data["items"])
        dex = dex or json.loads((Path(ROOT) / "calc" / "data" / "dex.json").read_text())
        self.moves, self.dex_species, self.natures = dex["moves"], dex["species"], dex["natures"]
        self.rng = rng_for(seed, "realteams")
        self.teams, self.sixes = knowledge["teams"], knowledge["sixes"]
        self.chance = {f: min(1.0, 6 * x["popularity"]) for f, x in self.forms.items()}    # that a team holds the form
        self._given: dict = {}

    # ---- one set ---------------------------------------------------------------------------------------------------
    def pick(self, weights: dict, skip=()):
        keys = [k for k in weights if k not in skip and weights[k] > 0]
        return self.rng.choices(keys, [weights[k] for k in keys])[0] if keys else None

    def variants(self, form: str) -> dict:
        """The form's own, or those of another form of the same Pokemon cut to what this one may have."""
        own = self.forms[form]["variants"]
        if own:
            return own
        s = self.species[form]
        for other in sorted(self.species):
            if other != form and self.species[other]["base"] == s["base"] and self.forms[other]["variants"]:
                return {stone: {**v, "abilities": {a: w for a, w in v["abilities"].items() if a in s["abilities"]},
                                "moves": {m: w for m, w in v["moves"].items() if m in s["moves"]}}
                        for stone, v in self.forms[other]["variants"].items() if not stone or stone in s["stones"]}
        return {}

    def category(self, move: str) -> str:
        return self.moves[move]["category"]

    def attacks(self, form: str, moves) -> int | None:
        """The index of the attacking stat the moves use most (1 attack, 3 special attack); None without attacks."""
        physical = sum(self.category(m) == "Physical" for m in moves)
        special = sum(self.category(m) == "Special" for m in moves)
        return None if physical + special == 0 else 1 if physical >= special else 3

    def rule_moves(self, form: str) -> list[str]:
        """For a form no source has moves for: the strongest reliable move of each of its types, the best of other types
        up to three attacks, Protect, then its next strongest."""
        s, stats, types = self.species[form], self.dex_species[form]["baseStats"], self.dex_species[form]["types"]
        side = "Physical" if stats["atk"] >= stats["spa"] else "Special"

        def reliable(m):
            x = self.moves[m]
            return x["category"] == side and x["basePower"] >= 60 and m not in CONDITIONAL and \
                not (x.get("selfdestruct") or x["flags"].get("charge") or x["flags"].get("recharge")) and \
                (x["accuracy"] is True or x["accuracy"] >= 85)

        strong = sorted((m for m in s["moves"] if reliable(m)), key=lambda m: (-self.moves[m]["basePower"], m))
        out = [next(m for m in strong if self.moves[m]["type"] == t) for t in types if any(self.moves[m]["type"] == t for m in strong)]
        seen = set(types)
        for m in strong:
            if len(out) < 3 and self.moves[m]["type"] not in seen:
                out.append(m)
                seen.add(self.moves[m]["type"])
        out += ["protect"] if "protect" in s["moves"] else []
        return (out + [m for m in strong + sorted(s["moves"]) if m not in out])[:4]

    def rule_nature(self, form: str, moves) -> str:
        main, fast = self.attacks(form, moves), self.dex_species[form]["baseStats"]["spe"] >= 85
        return "bold" if main is None else ("jolly" if fast else "adamant") if main == 1 else ("timid" if fast else "modest")

    def rule_spread(self, form: str, nature: str, moves) -> list[int]:
        """Stat points when no usage spread has the nature: 32 in two stats that the nature and the moves point to."""
        n = self.natures.get(nature, {})
        up, down = (STATS.index(n[k]) if n.get(k) else None for k in ("plus", "minus"))
        main, sp = self.attacks(form, moves), [0] * 6
        if up in (2, 4) or main is None:                    # a bulky nature, or no attacks: HP and a defence
            guard = up if up in (2, 4) else 2
            sp[0], sp[guard], sp[6 - guard] = 32, 32, 2
        elif up == 5 or (down != 5 and self.dex_species[form]["baseStats"]["spe"] >= 80):
            sp[main], sp[5], sp[0] = 32, 32, 2              # fast: the attack and Speed
        else:
            sp[0], sp[main], sp[4] = 32, 32, 2              # slow: HP and the attack
        return sp

    def spread_for(self, form: str, stone: str, nature: str, moves) -> list[int]:
        v = self.variants(form)
        for key in ([stone] if stone in v else []) + [k for k in v if k != stone]:
            mine = {k: w for k, w in v[key]["spreads"].items() if k.startswith(nature + ":")}
            if mine:
                return [int(x) for x in self.pick(mine).split(":")[1].split("/")]
        return self.rule_spread(form, nature, moves)

    def unlock(self, form: str, item: str, moves: list[str], odds: dict) -> list[str]:
        """With a choice item or an Assault Vest, status moves give way to the form's next attacks."""
        if item not in LOCKING:
            return moves
        keep = [m for m in moves if self.category(m) != "Status"]
        more = [m for m in sorted(odds, key=lambda m: (-odds[m], m)) if self.category(m) != "Status" and m not in keep]
        more += [m for m in sorted(self.species[form]["moves"], key=lambda m: (-self.moves[m]["basePower"], m))
                 if self.category(m) != "Status" and m not in keep and m not in more and m not in CONDITIONAL]
        return (keep + more)[:4] if len(keep + more) >= 4 else moves

    def draw_set(self, form: str, held: set, stones_left: int) -> tuple[dict, str]:
        s, v = self.species[form], self.variants(form)
        library = {}
        for key, w in self.forms[form]["library"].items():
            item, _, moves, _ = json.loads(key)
            if item not in held and (item in self.items or stones_left > 0) and len(moves) == 4:
                library[key] = w
        weight = sum(library.values())
        if library and (not v or self.rng.random() < weight / (weight + LIBRARY_PRIOR)):
            item, ability, moves, nature = json.loads(self.pick(library))
            sp = self.spread_for(form, item if item not in self.items else "", nature, moves)
            return {"species": form, "item": item, "ability": ability, "moves": sorted(moves), "nature": nature, "sp": sp}, "sheet"
        usable = {stone: x["n"] for stone, x in v.items()
                  if (not stone or (stones_left > 0 and stone not in held)) and len(x["moves"]) >= 4}
        if usable:
            stone = self.pick(usable)
            x = v[stone]
            plain = v.get("", x)
            item = stone or self.pick(x["items"], held) or self.pick(plain["items"], held) or self.spare(held)
            ability = self.pick(plain["abilities"]) or self.pick(x["abilities"]) or s["abilities"][0]
            odds, moves = dict(x["moves"]), []
            while len(moves) < 4:
                moves.append(self.pick(odds))
                del odds[moves[-1]]
            moves = self.unlock(form, item, moves, x["moves"])
            spread = self.pick(x["spreads"]) or self.pick(plain["spreads"])
            if spread:
                nature, sp = spread.split(":")[0], [int(z) for z in spread.split(":")[1].split("/")]
            else:
                nature = self.rule_nature(form, moves)
                sp = self.rule_spread(form, nature, moves)
            return {"species": form, "item": item, "ability": ability, "moves": sorted(moves), "nature": nature, "sp": sp}, "usage"
        moves = self.rule_moves(form)
        nature = self.rule_nature(form, moves)
        return {"species": form, "item": self.spare(held), "ability": self.rng.choice(s["abilities"]), "moves": sorted(moves),
                "nature": nature, "sp": self.rule_spread(form, nature, moves)}, "rule"

    def spare(self, held) -> str:
        return next(i for i in SPARE_ITEMS if i not in held)

    # ---- six forms -------------------------------------------------------------------------------------------------
    def given(self, form: str) -> dict:
        """{g: the chance that g is on a team that holds `form`}: Regulation M-D replays, backed by Regulation M-C teammates
        and by plain popularity, never zero."""
        if form not in self._given:
            x = self.forms[form]
            replay_n, usage_n = x["replay_n"], x["usage_n"]
            trust, out = replay_n / (replay_n + REPLAY_PRIOR), {}
            for g, base in self.chance.items():
                seen = x["mates_replay"].get(g, 0) / replay_n if replay_n else 0.0
                usage = x["mates_usage"].get(g, 0) / usage_n if usage_n else base
                out[g] = trust * seen + (1 - trust) * (0.8 * usage + 0.2 * base) + 0.01 * base + 1e-5
            self._given[form] = out
        return self._given[form]

    def grow(self, seed_form: str) -> list[str]:
        forms = [seed_form]
        while len(forms) < 6:
            bases = {self.species[f]["base"] for f in forms}
            free = [g for g in sorted(self.species) if self.species[g]["base"] not in bases]
            score = [math.exp(sum(math.log(self.given(m)[g]) for m in forms) / len(forms)) for g in free]
            forms.append(self.rng.choices(free, score)[0])
        return forms

    def dress(self, forms, sheet: dict | None = None) -> tuple[dict, str]:
        sheet = sheet or {}
        held = {sheet[f]["item"] for f in forms if f in sheet}
        stones = sum(i not in self.items for i in held)
        mons, how = [], set()
        for f in sorted(forms, key=lambda f: (-len(self.forms[f]["library"]), f)):       # the best-known form chooses first
            if f in sheet:
                k = sheet[f]
                mon = {**k, "sp": self.spread_for(f, k["item"] if k["item"] not in self.items else "", k["nature"], k["moves"])}
                how.add("sheet")
            else:
                mon, made = self.draw_set(f, held, MAX_STONES - stones)
                stones += mon["item"] not in self.items
                held.add(mon["item"])
                how.add(made)
            mons.append(mon)
        return {"mons": mons}, "+".join(sorted(how))


def batch(builder: Builder, validate, count: int, floor: int, known_ids=(), known_sixes=(), known_sets=()) -> list[dict]:
    """With less room for real teams each time the floor does not fit beside them (SHEET_SHARE, then SHARE_STEP less)."""
    share = SHEET_SHARE
    while share > 0:
        rows = _batch(builder, validate, count, floor, known_ids, known_sixes, known_sets, share)
        if rows is not None:
            return rows
        share = round(share - SHARE_STEP, 6)
    raise ValueError(f"a floor of {floor} teams for each form needs more than the {count} teams asked for")


def _batch(builder: Builder, validate, count: int, floor: int, known_ids, known_sixes, known_sets, sheet_share: float) -> list[dict] | None:
    seen_ids, seen_sixes, seen_sets, rows = set(known_ids), set(known_sixes), set(known_sets), []
    knowledge_teams = sorted(builder.teams, key=lambda t: (-t["w"], json.dumps(t["sets"], sort_keys=True)))

    def add(team, weight, source, detail, new_six) -> bool:
        i, six, sets = team_id(team), merge_key(team, "six"), merge_key(team, "stats")
        if i in seen_ids or sets in seen_sets or (new_six and six in seen_sixes):
            return False
        seen_ids.add(i)
        seen_sets.add(sets)
        seen_sixes.add(six)
        rows.append({"id": i, "six": six, "team": team, "packed": None, "weight": round(weight, 4), "source": source, "detail": detail})
        return True

    def settle():
        fresh = [r for r in rows if r["packed"] is None]
        for r, reply in zip(fresh, validate([r["team"] for r in fresh]), strict=True):
            r["packed"] = reply["packed"] if reply["ok"] and not incomplete(r["team"], builder.universe) else ""
        rows[:] = [r for r in rows if r["packed"]]

    for t in knowledge_teams:
        if len(rows) >= count * sheet_share:
            break
        team, _ = builder.dress([s["species"] for s in t["sets"]], {s["species"]: s for s in t["sets"]})
        event = t.get("event")
        detail = f"players {t['players']}, games {t['games']}, wins {t['wins']}, rating {t['rating']}"
        add(team, t["w"], "tournament-sheet" if event else "replay-sheet",
            detail + (f", place {event['placing']} of {event['players']}" if event else ""), False)
    settle()
    for _ in range(100):
        have = Counter(m["species"] for r in rows for m in r["team"]["mons"])
        short = [f for f in sorted(builder.species) for _ in range(max(0, floor - have[f]))]
        if not short:
            break
        for f in short:
            for _ in range(20):
                team, how = builder.dress(builder.grow(f))
                if add(team, 1.0, "stats-floor", how, True):
                    break
        settle()
    else:
        raise RuntimeError(f"the floor of {floor} teams for each form was not reached")
    if len(rows) > count:
        return None
    sixes = [x for x in builder.sixes if x["rating"] >= SIX_RATING or x["players"] > 1]
    for x in sorted(sixes, key=lambda x: (-x["players"], -x["rating"], x["six"])):
        if len(rows) >= count * SIX_SHARE:
            break
        team, _ = builder.dress(x["six"])
        add(team, 1.5 if x["rating"] >= 1500 else 1.0, "replay-six", f"players {x['players']}, games {x['games']}, rating {x['rating']}", True)
    settle()
    flat = {f: x["popularity"] ** 0.5 for f, x in builder.forms.items()}
    while len(rows) < count:
        for _ in range(count - len(rows)):
            team, how = builder.dress(builder.grow(builder.pick(flat)))
            add(team, 1.0, "stats", how, True)
        settle()
    return rows


def incomplete(team: dict, universe) -> list[str]:
    """What a team lacks or holds that is not legal for its Pokemon: six different Pokemon, each with an item no teammate
    holds, an ability, four moves (all it has, if fewer), a nature and its stat points spent. The validator checks
    legality; it accepts a set with no item or no stat points, so this is checked apart."""
    out, mons = [], team["mons"]
    if len(mons) != 6 or len({universe.species[m["species"]]["base"] for m in mons if m["species"] in universe.species}) != 6:
        out.append("not six different Pokemon")
    items = [m["item"] for m in mons]
    if len(set(items)) != len(items):
        out.append("an item is held twice")
    for m in mons:
        s = universe.species.get(m["species"])
        if not s:
            out.append(f"{m['species']} is not legal")
            continue
        if not m["item"] or not (m["item"] in universe.data["items"] or m["item"] in s["stones"]):
            out.append(f"{m['species']}: item {m['item']!r}")
        if m["ability"] not in s["abilities"]:
            out.append(f"{m['species']}: ability {m['ability']!r}")
        if len(set(m["moves"])) != min(4, len(s["moves"])) or any(x not in s["moves"] for x in m["moves"]):
            out.append(f"{m['species']}: moves {m['moves']}")
        if m["nature"] not in universe.natures:
            out.append(f"{m['species']}: nature {m['nature']!r}")
        if len(m["sp"]) != 6 or min(m["sp"]) < 0 or max(m["sp"]) > universe.sp_max or \
                not universe.sp_total - SPARE_POINTS <= sum(m["sp"]) <= universe.sp_total:
            out.append(f"{m['species']}: stat points {m['sp']}")
    return out


def marks(rows: list[dict], universe, floor: int, pairs: int = 40000, seed: int = 1) -> dict:
    """The marks of a batch, and what is wrong with it."""
    total = sum(r["weight"] for r in rows)
    share, count, sixes = Counter(), Counter(), {f: set() for f in universe.species}
    for r in rows:
        for m in r["team"]["mons"]:
            share[m["species"]] += r["weight"] / total
            count[m["species"]] += 1
            sixes[m["species"]].add(r["six"])
    rng, forms = rng_for(seed, "realteams-marks"), [frozenset(m["species"] for m in r["team"]["mons"]) for r in rows]
    drawn = rng.choices(range(len(rows)), [r["weight"] for r in rows], k=2 * pairs)
    same = sum(len(forms[a] & forms[b]) >= 4 for a, b in zip(drawn[::2], drawn[1::2])) / pairs
    out = {"teams": len(rows), "different_sixes": len({r["six"] for r in rows}), "forms": sum(count[f] > 0 for f in universe.species),
           "min_teams": min(count[f] for f in universe.species), "min_sixes": min(len(sixes[f]) for f in universe.species),
           "top_forms": {f: round(x, 3) for f, x in share.most_common(8)}, "same_4": round(same, 4),
           "sources": dict(Counter(r["source"] for r in rows)), "count": {f: count[f] for f in sorted(universe.species)}}
    problems = []
    if len({r["id"] for r in rows}) != len(rows):
        problems.append("a team is in the batch twice")
    lacking = [r for r in rows if incomplete(r["team"], universe)]
    if lacking:
        problems.append(f"{len(lacking)} teams are not complete, the first: {'; '.join(incomplete(lacking[0]['team'], universe))}")
    if out["min_teams"] < floor:
        problems.append(f"a form is in {out['min_teams']} teams, the floor is {floor}")
    if out["min_sixes"] < MARKS["min_sixes"]:
        problems.append(f"a form is in {out['min_sixes']} different sixes, at least {MARKS['min_sixes']} are needed")
    if max(share.values()) > MARKS["max_form"]:
        problems.append(f"{share.most_common(1)[0][0]} is in {max(share.values()):.0%} of the draws, at most {MARKS['max_form']:.0%} is allowed")
    if same > MARKS["max_same_4"]:
        problems.append(f"two drawn teams share four or more forms in {same:.1%} of the draws, at most {MARKS['max_same_4']:.0%}")
    if out["different_sixes"] < MARKS["different_sixes"] * len(rows):
        problems.append(f"only {out['different_sixes']} different sixes in {len(rows)} teams")
    return {**out, "problems": problems}
