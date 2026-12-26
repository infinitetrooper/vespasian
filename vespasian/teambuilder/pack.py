"""The team pack: a frozen, checked file of teams for V2's training (docs/v2-plan.md 1.3 and 2.2).

    build(run, universe, validate, *, top, coverage, mutants, legal, heldout_share, seed, form_cap=0.5, name=None,
          test=False) -> pack
        From the last generation of a finished search: its best `top` teams and each form's best `coverage` (section
        top), one mutation of a train team each (mutant), and random legal teams (legal). The same run and settings
        give the same pack. validate: NodePool.validate.
    given_teams(file, universe, read, validate) -> ([(Row, weight)], [problem])     the teams of a JSONL file, one a line:
        {"packed": a Showdown packed team, "weight": above 0, "source": text}. problems: one for each team that is not
        legal or is there twice; those are not in the first list. read: packed_reader(NodePool.import_texts)
    build_import(file, universe, read, validate, *, mutants, legal, heldout_share, seed, form_cap=0.5, name=None, test=False,
                 skip_invalid=False) -> pack
        The same from such a file in place of a search (docs/decisions.md, 2026-12-27): its teams are section top, nobody
        rated them, and `builder` says {"origin": "import"}. A file with a problem is refused; skip_invalid leaves those
        teams out
    check(pack, universe, read=None) -> [problem]     every rule of 2.2; empty means good. read: NodePool.import_texts,
        which passes each packed team through the validator again; None starts a pool of its own
    write(pack, out, universe_file=None) -> Path      out/pack.json.gz, its .sha256, and a copy of the legal list
    load(path) -> pack                                refuses a file that is not the one its .sha256 names

Section top holds only teams the search kept. The split goes by a team's six Pokemon: teams with the same six are always on
the same side, in every section. The top teams' sixes are split by a rule that keeps the two sides alike in strength and as
far apart as the teams allow (held_sixes): of the global best sixes, taken in order of strength, one of every
1 / heldout_share, the one that is least like any train team, and then one more in the same way for each form that has
none of its kept teams there yet. A six that no top team has is held out by its hash, one in 1 / heldout_share.

Weights of section top: half by Elo over the global best, half even over the forms and each form's kept teams; then no six
above its cap and no single form above form_cap, and what is cut goes to the teams without it (capped).

An imported pack has no Elo and no niches (both null). The file's weight stands in for the Elo where the split needs an order
(held_sixes): of the sixes in order of weight one of every 1 / heldout_share is held out, then one more for each form without
any. The weight of a team in section top is the file's, over the sum of its split, under the same two caps. builder.given keeps
the file's weights, so that check can work all of it out again.

    summary(pack) -> [{"section", "split", "teams", "effective", "forms", "elo", ...}]     what each group is like
    games(pack, mix=None) -> {...}          what a training game is like: how often one form or the same four are in it
    nearest(pack) -> {"sets", "forms"}      how much of a held-out top team some train team already has
    floors(pack, forms) -> [problem]        FLOORS: a pack that is too narrow to train on or to test with. A pack made with
                                            test=True is held to lower ones and refused by a real render (models)
"""
from __future__ import annotations

import gzip
import hashlib
import io
import json
import math
import re
import shutil
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

from vespasian.teambuilder.evolve import folder, form_teams, last_generation, read_rows, select, write as write_file
from vespasian.teambuilder.generate import Row, fill, fill_each, random_team
from vespasian.teambuilder.mutate import mutate
from vespasian.teambuilder.team import canonical, merge_key, team_id
from vespasian.teambuilder.thresholds import PACK, PACK_FLOORS
from vespasian.teambuilder.universe import ROOT, rng_for

FORMAT = "vespasian-team-pack/1"
FILE = "pack.json.gz"
GROUPS = (("top", "train"), ("top", "heldout"), ("mutant", "train"), ("legal", "train"), ("legal", "heldout"))
HELD_WINDOW = 3             # how many of a form's teams, near in strength, one is held out from
FORM_CAP = 0.5              # the default of builder.pack.form_cap
SHOWN = 5                   # how many of a file's bad teams an error names
# name|species|item|ability|moves|nature|six stat points|gender|IVs|shiny|level|the rest
PACKED_SET = re.compile(r"(?:[^|\]]*\|){6}\d*(?:,\d*){5}(?:\|[^|\]]*){5}")
KEYS = {"id", "section", "split", "packed", "forms", "elo", "weight", "niche", "tier", "parent"}


# ---- the rules, used by build and check alike ----------------------------------------------------------------------

def imported(pack: dict) -> bool:
    """Made from a file of teams, not from a search that a judge rated."""
    return pack["builder"].get("origin") == "import"


def modulus(heldout_share: float) -> int:
    n = round(1 / heldout_share) if 0 < heldout_share <= 0.5 else 0
    if not n or abs(n * heldout_share - 1) > 1e-9:
        raise ValueError(f"heldout_share must be one in a whole number of at least 2, such as 0.1; got {heldout_share}")
    return n


def six_of(forms: list[str]) -> str:
    """merge_key(team, "six") from the forms alone."""
    return merge_key({"mons": [dict.fromkeys(("item", "ability", "nature"), "") |
                               {"species": f, "moves": [], "sp": []} for f in forms]}, "six")


def marked(six: str, n: int) -> bool:
    """Held out by its hash."""
    return int(six, 16) % n == 0


def set_key(mon: dict) -> str:
    """One Pokemon's whole set: two teams with the same key hold the same Pokemon in every detail."""
    return json.dumps([mon["species"], mon["item"], mon["ability"], sorted(mon["moves"]), mon["nature"], list(mon["sp"])])


def shared(rows: list, columns: list) -> np.ndarray:
    """[i, j]: how many entries rows[i] and columns[j] have in common; each is a list without repeats."""
    where = defaultdict(list)
    for j, keys in enumerate(columns):
        for k in keys:
            where[k].append(j)
    out = np.zeros((len(rows), len(columns)), dtype=np.uint8)
    for i, keys in enumerate(rows):
        for k in keys:
            if k in where:
                out[i, where[k]] += 1
    return out


def held_sixes(tops: list[dict], universe_forms, n: int, top: int, six_keep: int, coverage: int,
               sets: dict | None = None) -> set[str]:
    """The sixes of the `top` teams that are held out: one of every n of the global best, by rank, then one for each form
    none of whose kept teams is held out yet, from the HELD_WINDOW of its kept teams that are nearest in Elo to their mean, less what the held-out teams so
    far were above their own forms' means: so the two sides come out equally strong. Of the sixes to choose from it takes
    the one whose nearest train team has the fewest of its sets, then of its forms, then the lowest hash. None is taken that would leave one of its forms with fewer
    than min_train_top train teams. sets: {id: [set_key of each Pokemon]}; without it the forms alone decide."""
    of = {t["id"]: six_of(t["forms"]) for t in tops}
    order = sorted(tops, key=lambda t: (int(of[t["id"]], 16), t["id"]))
    names = list(dict.fromkeys(of[t["id"]] for t in order))
    row = {six: k for k, six in enumerate(names)}
    starts = [k for k, t in enumerate(order) if not k or of[order[k - 1]["id"]] != of[t["id"]]]

    def near(keys: list):
        """row(a) -> [b]: the most that a team of six a and one of six b have in common. Worked out one six at a time: the
        whole table has a byte for every pair of teams, which is 10 GB for 100,000 teams."""
        where = defaultdict(list)
        for j, ks in enumerate(keys):
            for k in ks:
                where[k].append(j)
        where = {k: np.asarray(v, dtype=np.int64) for k, v in where.items()}
        ends = [*starts[1:], len(keys)]

        def row(a: int) -> np.ndarray:
            most = np.zeros(len(starts), dtype=np.uint8)
            for i in range(starts[a], ends[a]):
                one = np.zeros(len(keys), dtype=np.uint8)
                for k in keys[i]:
                    one[where[k]] += 1
                np.maximum(most, np.maximum.reduceat(one, starts), out=most)
            return most
        return row

    of_forms = near([t["forms"] for t in order])
    of_sets = near([(sets or {}).get(t["id"], ()) for t in order])
    forms_of = {of[t["id"]]: t["forms"] for t in tops}
    teams = Counter(of.values())
    train = Counter(f for t in tops for f in t["forms"])
    held: set[str] = set()
    in_train = np.ones(len(names), dtype=bool)

    def distance(six: str):
        others = in_train.copy()
        others[row[six]] = False
        return (*(int(m(row[six])[others].max(initial=0)) for m in (of_sets, of_forms)), int(six, 16))

    def take_one(sixes) -> str | None:
        free = [x for x in sixes if x not in held and all(train[f] - teams[x] >= PACK["min_train_top"] for f in forms_of[x])]
        if free:
            six = min(free, key=distance)
            held.add(six)
            in_train[row[six]] = False
            for f in forms_of[six]:
                train[f] -= teams[six]
            return six
        return None

    best = list(dict.fromkeys(of[t["id"]] for t in global_best(tops, top, six_keep)))
    for k in range(0, len(best), n):
        if len(best[k:k + n]) == n or k == 0:
            take_one(best[k:k + n])
    of_form = defaultdict(set)
    for six, forms in forms_of.items():
        for f in forms:
            of_form[f].add(six)
    kept, ahead = kept_teams(tops, coverage), 0.0
    for f in universe_forms:
        if not held.intersection(of[t["id"]] for t in kept.get(f, ())):
            elo = {of[t["id"]]: t["elo"] for t in reversed(kept.get(f, ()))}
            mean = sum(elo.values()) / max(1, len(elo))
            mine = sorted(elo, key=lambda x: (abs(elo[x] - mean + ahead), int(x, 16)))
            six = take_one(mine[:HELD_WINDOW]) or take_one(mine)
            if six:
                ahead += elo[six] - mean
            elif not of_form[f] & held:
                take_one(of_form[f])
    return held


def side(six: str, tops: set[str], held: set[str], n: int) -> str:
    return "heldout" if (six in held if six in tops else marked(six, n)) else "train"


def ranked(teams: list[dict]) -> list[dict]:
    return sorted(teams, key=lambda t: (-t["elo"], t["id"]))


def global_best(tops: list[dict], top: int, six_keep: int) -> list[dict]:
    """The best `top` teams, at most six_keep (0: any number) with one six: evolve.select's rule."""
    sixes: Counter = Counter()
    out = []
    for t in ranked(tops):
        six = six_of(t["forms"])
        if len(out) < top and (not six_keep or sixes[six] < six_keep):
            sixes[six] += 1
            out.append(t)
    return out


def niches(tops: list[dict], top: int, coverage: int, six_keep: int = 0) -> dict[str, str | None]:
    """{id: the form a `top` team was kept for}: the one whose kept teams it stands highest among, None for the global best."""
    best = {t["id"] for t in global_best(tops, top, six_keep)}
    place = defaultdict(list)
    for f, mine in kept_teams(tops, coverage).items():
        for k, t in enumerate(mine):
            place[t["id"]].append((k, f))
    return {t["id"]: None if t["id"] in best else min(place[t["id"]], default=(0, min(t["forms"])))[1] for t in tops}


def kept_teams(tops: list[dict], coverage: int) -> dict[str, list[dict]]:
    """Each form's best `coverage` teams of the section, by the search's own rule (evolve.form_teams)."""
    return form_teams(ranked(tops), sorted({f for t in tops for f in t["forms"]}), coverage, lambda t: t["forms"])


def weights(teams: list[dict], coverage: int, form_cap: float = FORM_CAP, given: dict | None = None) -> dict[str, float]:
    """{id: weight}; the weights of each (section, split) sum to 1. `niche` must be set: it tells the global best. given:
    {id: the file's weight} of an imported pack's top teams, which then takes the place of Elo and forms."""
    out = {}
    kept = {} if given else kept_teams([t for t in teams if t["section"] == "top"], coverage)
    for section, split in GROUPS:
        group = [t for t in teams if (t["section"], t["split"]) == (section, split)]
        if section != "top":
            mass = {t["id"]: 1.0 for t in group}
        elif given:
            whole = math.fsum(given[t["id"]] for t in group)
            mass = {t["id"]: given[t["id"]] / whole for t in group}
        else:
            mass = dict.fromkeys((t["id"] for t in group), 0.0)
            best = [t for t in group if t["niche"] is None]
            highest = max((t["elo"] for t in best), default=0)
            strength = {t["id"]: 2 ** ((t["elo"] - highest) / PACK["elo_doubles"]) for t in best}
            strongest = sum(strength.values())
            by_elo = PACK["elo_half"] if best else 0.0          # no global best team in this split: all of it by form
            for i, s in strength.items():
                mass[i] += by_elo * s / strongest
            forms = {f for t in group for f in t["forms"]}
            alone = kept_teams(group, coverage)                 # for a form whose kept teams are all in the other split
            for f in sorted(forms):
                mine = [t for t in kept[f] if t["split"] == split] or alone[f]
                for t in mine:
                    mass[t["id"]] += (1 - by_elo) / len(forms) / len(mine)
        if section == "top":
            mass = capped(mass, {t["id"]: six_of(t["forms"]) for t in group}, PACK["six_cap"][split],
                          {t["id"]: t["forms"] for t in group}, form_cap)
        total = sum(mass.values())
        # 12 digits: the last ones may differ between machines
        out |= {i: float(f"{m / total:.12g}") for i, m in mass.items()}
    return out


def capped(mass: dict[str, float], six: dict[str, str], cap: float, forms: dict[str, list[str]] | None = None,
           form_cap: float = 1.0) -> dict[str, float]:
    """The masses (their sum is 1) with no six above `cap` and no form above `form_cap`. What a six or a form has too much is
    taken from its teams in proportion and given to all others in proportion (evenly, if they have nothing yet), again and
    again until every cap holds. With too few sixes for `cap`, no six is above twice an even share; a form that every team
    holds cannot be cut."""
    if not mass:
        return mass
    ids = list(mass)
    m = np.array([mass[i] for i in ids], dtype=np.float64)
    groups = defaultdict(list)
    for k, i in enumerate(ids):
        groups["six", six[i]].append(k)
        for f in (forms or {}).get(i, ()):
            groups["form", f].append(k)
    limit = {"six": max(cap, 2 / len(set(six.values()))), "form": form_cap}
    # the members of each group as index lists: a table of groups by teams is 57 GB for 100,000 teams
    members = [np.asarray(ks, dtype=np.int64) for ks in groups.values()]
    of_group = np.repeat(np.arange(len(members)), [len(ks) for ks in members])
    of_team = np.concatenate(members)
    limits = np.array([limit[kind] for kind, _ in groups])
    free = np.array([len(ks) for ks in members]) < len(ids)
    for _ in range(PACK["cap_rounds"]):
        sums = np.bincount(of_group, weights=m[of_team], minlength=len(members))
        over = np.flatnonzero(free & (sums > limits * (1 + 1e-9)))
        if not len(over):
            break
        for g in over:
            inside = np.zeros(len(ids), dtype=bool)
            inside[members[g]] = True
            share = m[inside].sum()
            if share > limits[g]:                       # the ones before it may have brought it down
                m[inside] *= limits[g] / share
                rest = m[~inside].sum()
                m[~inside] = m[~inside] * ((1 - limits[g]) / rest) if rest > 0 else (1 - limits[g]) / (~inside).sum()
    return {i: float(x) for i, x in zip(ids, m)}


def tiers(teams: list[dict], universe_forms) -> dict[str, str]:
    """{id: "rare" or "common"}: rare when it holds a form whose share is not above the middle form's. A form's share: the
    weight of the train `top` teams that hold it. Not "below the middle": the forms that only their own niche holds all have
    the same, lowest share, and they are more than half of a real pack, so nothing would be below."""
    share = dict.fromkeys(universe_forms, 0.0)
    for t in teams:
        if (t["section"], t["split"]) == ("top", "train"):
            for f in t["forms"]:
                share[f] += t["weight"]
    middle = sorted(share.values())
    middle = (middle[(len(middle) - 1) // 2] + middle[len(middle) // 2]) / 2
    # the margin keeps a rounding step from deciding a tie with the median
    return {t["id"]: "rare" if any(share[f] <= middle + PACK["weight_error"] for f in t["forms"]) else "common"
            for t in teams}


def summary(pack: dict) -> list[dict]:
    """One line for each (section, split). effective: 1 / the sum of the squared weights, how many teams of equal weight
    would be as varied; the same for sixes. elo and elo_sd: weighted, None when nobody rated the teams. form: the largest share of teams that hold one form."""
    out = []
    for section, split in GROUPS:
        group = [t for t in pack["teams"] if (t["section"], t["split"]) == (section, split)]
        six, form = Counter(), Counter()
        for t in group:
            six[six_of(t["forms"])] += t["weight"]
            for f in t["forms"]:
                form[f] += t["weight"]
        line = {"section": section, "split": split, "teams": len(group),
                "effective": round(1 / sum(t["weight"] ** 2 for t in group), 1) if group else 0.0,
                "sixes": len(six), "effective_sixes": round(1 / sum(w * w for w in six.values()), 1) if group else 0.0,
                "top_six": round(max(six.values(), default=0), 4), "forms": len(form),
                "top_form": round(max(form.values(), default=0), 4), "elo": None, "elo_sd": None}
        if section == "top" and group and not imported(pack):
            mean = sum(t["weight"] * t["elo"] for t in group)
            line |= {"elo": round(mean, 1), "elo_sd": round(sum(t["weight"] * (t["elo"] - mean) ** 2 for t in group) ** 0.5, 1)}
        out.append(line)
    return out


def games(pack: dict, mix: dict | None = None) -> dict:
    """What the two teams of a training game are like, worked out over every pair that can be drawn.
    top_form, top_forms: the largest shares of training teams that hold one form; over_30, under_1: how many forms are in
    more than 30% or in less than 1% of them; slots: the share of all places that the six most common forms take;
    same_4: the share of games whose two teams have four or more forms in common."""
    if mix is None:
        from vespasian.models import SHARES
        mix = SHARES["mix"]
    drawn: Counter = Counter()                  # {the six forms: how often a training team has them}
    for t in pack["teams"]:
        if t["split"] == "train":
            drawn[tuple(sorted(t["forms"]))] += mix[t["section"]] * t["weight"]
    form = Counter()
    for forms, w in drawn.items():
        for f in forms:
            form[f] += w
    names = {f: k for k, f in enumerate(form)}
    has = np.zeros((len(drawn), len(names)), dtype=np.float32)
    for k, forms in enumerate(drawn):
        has[k, [names[f] for f in forms]] = 1
    w = np.array(list(drawn.values()))
    same = sum(float(w[k:k + 1000] @ (has[k:k + 1000] @ has.T > 3.5) @ w) for k in range(0, len(w), 1000))
    most = form.most_common(6)
    return {"top_form": round(most[0][1], 4), "top_forms": {f: round(x, 3) for f, x in most},
            "over_30": sum(x > 0.3 for x in form.values()), "under_1": sum(x < 0.01 for x in form.values()),
            "slots": round(sum(x for _, x in most) / 6, 4), "same_4": round(same, 4)}


def nearest(pack: dict) -> dict:
    """{"sets", "forms"}: {n: the share of the held-out `top` weight whose nearest train team, of any section, has n of its
    six whole sets, or of its six forms}. A set is the text of the packed team, which the validator writes one way only."""
    held = [t for t in pack["teams"] if (t["section"], t["split"]) == ("top", "heldout")]
    train = [t for t in pack["teams"] if t["split"] == "train"]
    out = {}
    for name, keys in (("sets", lambda t: set(t["packed"].split("]"))), ("forms", lambda t: t["forms"])):
        most = shared([keys(t) for t in held], [keys(t) for t in train]).max(axis=1, initial=0)
        found = Counter()
        for t, k in zip(held, most):
            found[str(int(k))] += t["weight"]
        out[name] = {k: round(x, 4) for k, x in sorted(found.items())}
    return out


def floors(pack: dict, forms: int) -> list[str]:
    """What is too narrow in the pack, held against PACK_FLOORS (why these numbers: thresholds.py)."""
    kind = "test" if pack["builder"]["pack"].get("test") else "real"
    want, found = PACK_FLOORS[kind], {(g["section"], g["split"]): g for g in summary(pack)}
    out = []
    for (section, split), g in found.items():
        name = f"{section} {split}"
        if g["effective"] < want["effective"][name]:
            out.append(f"{name}: {g['teams']} teams count as {g['effective']} (effective teams), at least {want['effective'][name]} are needed")
        if g["effective_sixes"] < want["sixes"][name]:
            out.append(f"{name}: its {g['sixes']} different sixes count as {g['effective_sixes']} (effective sixes), at least "
                       f"{want['sixes'][name]} are needed")
        if g["forms"] < want["forms"][name] * forms:
            out.append(f"{name}: {g['forms']} of {forms} forms, at least {want['forms'][name]:.0%} are needed")
    if want["max_form"] is not None:
        out += [f"{g['section']} train: one form is in {g['top_form']:.0%} of the teams, at most {want['max_form']:.0%} is allowed"
                for g in found.values() if g["split"] == "train" and g["top_form"] > want["max_form"]]
        same = games(pack)["same_4"]
        if same > want["max_same_4"]:
            out.append(f"train: the two teams of a game have four or more forms in common in {same:.1%} of the games, at most "
                       f"{want['max_same_4']:.0%} is allowed")
        close = sum(x for k, x in nearest(pack)["sets"].items() if int(k) >= 5)
        if close > want["max_near"]:
            out.append(f"top heldout: {close:.1%} of the teams have five of their six sets from one train team, at most "
                       f"{want['max_near']:.0%} is allowed")
    a, b = found["top", "train"], found["top", "heldout"]
    # an imported pack has no Elo, so max_elo_gap has nothing to compare and does not apply to it
    if want["max_elo_gap"] is not None and a["elo"] is not None and b["elo"] is not None and abs(a["elo"] - b["elo"]) > want["max_elo_gap"]:
        out.append(f"top: the held-out teams' mean Elo is {b['elo']}, the train teams' {a['elo']}; at most {want['max_elo_gap']} apart is allowed")
    return out


def counts(teams: list[dict]) -> dict:
    n = Counter((t["section"], t["split"]) for t in teams)
    out: dict = defaultdict(dict)
    for section, split in GROUPS:
        out[section][split] = n[section, split]
    return dict(out)


# ---- build ---------------------------------------------------------------------------------------------------------

def build(run, universe, validate, *, top: int, coverage: int, mutants: int, legal: int, heldout_share: float,
          seed: int, form_cap: float = FORM_CAP, name: str | None = None, test: bool = False) -> dict:
    run, n = Path(run), modulus(heldout_share)
    if min(top, coverage, mutants, legal) < 1:
        raise ValueError("top, coverage, mutants and legal must each be at least 1")
    if not 0 < form_cap <= 1:
        raise ValueError(f"form_cap must be above 0 and at most 1, got {form_cap}")
    last = last_generation(run)
    if last < 0:
        raise ValueError(f"{run} holds no finished generation; run search first")
    config = json.loads((run / "config.json").read_text())
    if config["universe_sha256"] != universe.sha256:
        raise ValueError(f"{run} was made with another legal list: {config['universe_sha256']}, not {universe.sha256}")
    settings = config["settings"]
    if coverage > settings.get("niche_keep", 0):
        raise ValueError(f"coverage {coverage} is above the search's niche_keep {settings.get('niche_keep', 0)}: a form has only "
                         "that many teams that the search kept. Search with a higher --niche-keep, or lower --coverage")
    if top > settings["survivors"]:
        raise ValueError(f"top {top} is above the search's survivors {settings['survivors']}: it kept no more of the global best")
    forms, six_keep = universe.ids(), settings.get("six_keep", 0)

    tops, elo = top_section(read_rows(folder(run, last) / "population.jsonl"), forms, settings["dedup"], top, coverage, six_keep)
    for r, reply in zip(tops, validate([r.team for r in tops]), strict=True):
        if not reply["ok"]:
            raise ValueError(f"team {r.id} of {run} is not legal: {'; '.join(reply['problems'])}")
        r.packed = reply["packed"]
    plain = [{"id": r.id, "forms": species(r), "elo": elo[r.id], "section": "top"} for r in tops]
    sets = {r.id: [set_key(m) for m in r.team["mons"]] for r in tops}
    held = held_sixes(plain, forms, n, top, six_keep, coverage, sets)
    teams = _sections(tops, held, n, sets, elo, lambda teams: derived(teams, forms, top, coverage, six_keep, form_cap), universe,
                      validate, mutants, legal, seed, config["settings"]["pool"])
    return _pack_of(teams, universe, name or run.resolve().name, judge_of(config["judge"]), {
        "run_config_sha256": config_sha256(config), "seed": config["seed"], "generation": last,
        "settings": config["settings"], "matchups": config["settings"]["matchups"],
        "pack": {"top": top, "coverage": coverage, "mutants": mutants, "legal": legal,
                 "heldout_share": heldout_share, "form_cap": form_cap, "seed": seed, "test": test}})


def _pack_of(teams: list[dict], universe, name: str, judge: dict, builder: dict) -> dict:
    return {"format": FORMAT, "name": name, "format_id": universe.data["format"],
            "showdown_commit": universe.data["showdown_commit"], "universe_sha256": universe.sha256,
            "judge": judge, "builder": builder, "counts": counts(teams), "teams": teams}


def _sections(tops: list[Row], held: set[str], n: int, sets: dict, elo: dict, derive, universe, validate, mutants: int,
              legal: int, seed: int, pool: str) -> list[dict]:
    """The pack's teams: section top from `tops`, split by `held`, and the mutants and random teams made for them. derive: the
    teams -> the same with their niche, weight and tier."""
    forms = universe.ids()
    known = {merge_key(r.team, "six") for r in tops}

    def entry(section, split, r) -> dict:
        return {"id": r.id, "section": section, "split": split, "packed": r.packed, "forms": species(r),
                "elo": elo.get(r.id) if section == "top" else None, "weight": None, "niche": None, "tier": None,
                "parent": r.origin.get("parent") if section == "mutant" else None}

    def held_out(team) -> bool:
        return side(merge_key(team, "six"), known, held, n) == "heldout"

    rows = [("top", "heldout" if held_out(r.team) else "train", r) for r in tops]
    parents = [r for _, split, r in rows if split == "train"]
    held_sets = [sets[r.id] for _, split, r in rows if split == "heldout"]
    nearness = dict(zip((r.id for r in parents), shared([sets[r.id] for r in parents], held_sets).max(axis=1, initial=0)))
    chance = [t["weight"] for t in derive([entry(*x) for x in rows]) if t["split"] == "train"]
    donors = [r.team for r in parents]          # train teams only, so no part of a held-out team reaches training

    def mutant(i):
        rng = rng_for(seed, "pack-mutant", i)
        parent = rng.choices(parents, chance)[0]
        while held_out(team := mutate(parent.team, universe, rng, donors, pool=pool)[0]) or \
                shared([[set_key(m) for m in team["mons"]]], held_sets).max(initial=0) > max(nearness[parent.id], 4):
            pass                                # dropped: a held-out six, or all but one set of a held-out team
        return team, {"parent": parent.id}

    def heldout_team(form, i):
        rng = rng_for(seed, "pack-heldout", form, i)
        while not held_out(team := random_team(universe, rng, must_include=form)):
            pass
        return team, {}

    seen = {r.id for r in tops}
    rows += [("mutant", "train", r) for r in fill(mutants, mutant, validate, seen)[0]]
    drawn = fill(legal, lambda i: (random_team(universe, rng_for(seed, "pack-legal", i)), {}), validate, seen)[0]
    rows += [("legal", "heldout" if held_out(r.team) else "train", r) for r in drawn]
    covered = {f for _, split, r in rows if split == "heldout" for f in species(r)}
    for form in forms:
        if form not in covered:
            row = fill_each([form], heldout_team, validate, seen)[0][0]
            rows.append(("legal", "heldout", row))
            covered |= set(species(row))

    return derive([entry(*x) for x in rows])


# ---- build from a file of teams ------------------------------------------------------------------------------------

def packed_reader(import_texts):
    """import_texts for lines nobody has checked: text that is not six packed sets is refused here, because Showdown's reader
    would take it for an export, or stop on it."""
    def read(texts: list[str]) -> list[dict]:
        good = [i for i, x in enumerate(texts) if all(map(PACKED_SET.fullmatch, x.split("]")))]
        out = [{"ok": False, "packed": None, "problems": ["it is not a packed team"], "team": None} for _ in texts]
        for i, reply in zip(good, import_texts([texts[i] for i in good]), strict=True):
            out[i] = reply
        return out
    return read


def _line(text: str) -> tuple[str, float]:
    """(packed, weight) of one line; ValueError says what is wrong with it."""
    try:
        d = json.loads(text)
    except ValueError as e:
        raise ValueError(f"it is not JSON ({e})") from None
    if not isinstance(d, dict) or not isinstance(d.get("packed"), str):
        raise ValueError("it has no text \"packed\"")
    w = d.get("weight")
    if isinstance(w, bool) or not isinstance(w, (int, float)) or not 0 < w < math.inf:
        raise ValueError(f"weight must be a number above 0, got {w!r}")
    return d["packed"], float(w)


def given_teams(file, universe, read, validate) -> tuple[list[tuple[Row, float]], list[str]]:
    lines, wrong = [], {}                       # wrong: {line number: why}
    for k, text in enumerate(Path(file).read_text(encoding="utf-8").split("\n"), 1):
        if text.strip():
            try:
                lines.append((k, *_line(text)))
            except ValueError as e:
                wrong[k] = str(e)
    found = []
    for (k, _, weight), reply in zip(lines, read([packed for _, packed, _ in lines]), strict=True):
        mons = reply["team"]["mons"] if reply["ok"] else []
        strange = [m["species"] for m in mons if m["species"] not in universe.species]
        if not reply["ok"]:
            wrong[k] = "; ".join(reply["problems"])
        elif len(mons) != 6:
            wrong[k] = f"it has {len(mons)} Pokemon, not six"
        elif strange:
            wrong[k] = f"{', '.join(strange)}: not in the legal list"
        else:
            found.append((k, canonical(reply["team"]), weight))
    out, first = [], {}
    # packed again from the plain team, as every other team of a pack: nicknames and the like are gone
    for (k, team, weight), reply in zip(found, validate([team for _, team, _ in found]), strict=True):
        i = team_id(team)
        if not reply["ok"]:
            wrong[k] = "; ".join(reply["problems"])
        elif i in first:
            wrong[k] = f"the same team as line {first[i]}"
        else:
            first[i] = k
            out.append((Row(team, {}, reply["packed"], i), weight))
    return out, [f"line {k}: {why}" for k, why in sorted(wrong.items())]


def build_import(file, universe, read, validate, *, mutants: int, legal: int, heldout_share: float, seed: int,
                 form_cap: float = FORM_CAP, name: str | None = None, test: bool = False, skip_invalid: bool = False) -> dict:
    n = modulus(heldout_share)
    if min(mutants, legal) < 1:
        raise ValueError("mutants and legal must each be at least 1")
    if not 0 < form_cap <= 1:
        raise ValueError(f"form_cap must be above 0 and at most 1, got {form_cap}")
    sha = sha256_of(file)
    found, wrong = given_teams(file, universe, read, validate)
    if wrong and not skip_invalid:
        raise ValueError("\n  ".join([f"{len(wrong)} of the {len(found) + len(wrong)} teams of {file} are not legal or are there "
                                      "twice (--skip-invalid leaves them out):", *wrong[:SHOWN],
                                      *([f"and {len(wrong) - SHOWN} more"] if len(wrong) > SHOWN else [])]))
    found.sort(key=lambda x: (-x[1], x[0].id))
    tops, given = [r for r, _ in found], {r.id: w for r, w in found}
    forms, least = universe.ids(), PACK["min_train_top"]
    of_form = Counter(f for r in tops for f in species(r))
    short = [f for f in forms if of_form[f] < least]
    if short:
        raise ValueError(f"{len(short)} forms are in fewer than {least} teams of {file}: {', '.join(short[:10])}. Every legal form "
                         "needs some, with different sixes")
    sets = {r.id: [set_key(m) for m in r.team["mons"]] for r in tops}
    held = held_import([{"id": r.id, "forms": species(r)} for r in tops], given, forms, n, sets)
    there = {f for r in tops if merge_key(r.team, "six") in held for f in species(r)}
    none = [f for f in forms if f not in there]
    if none and not test:                       # the floor of 100% would refuse the pack later, without their names
        raise ValueError(f"{len(none)} forms have no team to hold out for the self-test: {', '.join(none[:10])}. Give each of them "
                         f"teams with more different sixes in {file} (4 were enough in trials)")
    teams = _sections(tops, held, n, sets, {}, lambda teams: derived_import(teams, forms, form_cap, given), universe, validate,
                      mutants, legal, seed, "all")
    judge = {"name": None, "spec": "import", "weights_sha256": None, "inputs": None, "stand_in": False}      # nobody rated them
    return _pack_of(teams, universe, name or Path(file).stem, judge, {
        "origin": "import", "teams_sha256": sha, "teams": len(tops), "skipped": len(wrong), "seed": seed, "given": given,
        "pack": {"mutants": mutants, "legal": legal, "heldout_share": heldout_share, "form_cap": form_cap, "seed": seed,
                 "test": test}})


def held_import(tops: list[dict], given: dict, forms, n: int, sets: dict) -> set[str]:
    """The held-out sixes of a file of teams: one six in n by its hash, then for each form that has none yet its six with the
    lowest hash. None is taken that would leave one of its forms with fewer than min_train_top train teams. No team is
    compared with another (the owner's decision of 2026-12-27: a file of 100,000 teams took too long that way)."""
    of = {t["id"]: six_of(t["forms"]) for t in tops}
    forms_of = {of[t["id"]]: t["forms"] for t in tops}
    teams = Counter(of.values())
    train = Counter(f for t in tops for f in t["forms"])
    held: set[str] = set()
    covered: set[str] = set()

    def take(six: str) -> bool:
        if six in held or any(train[f] - teams[six] < PACK["min_train_top"] for f in forms_of[six]):
            return False
        held.add(six)
        covered.update(forms_of[six])
        for f in forms_of[six]:
            train[f] -= teams[six]
        return True

    order = sorted(forms_of, key=lambda x: (int(x, 16), x))
    for six in order:
        if marked(six, n):
            take(six)
    of_form = defaultdict(list)
    for six in order:
        for f in forms_of[six]:
            of_form[f].append(six)
    for f in forms:
        if f not in covered:
            next((six for six in of_form[f] if take(six)), None)
    return held


def derived_import(teams: list[dict], forms, form_cap: float, given: dict) -> list[dict]:
    """derived() for an imported pack: the same without niches, and with the file's weights."""
    return _weighted([{**t, "niche": None} for t in teams], forms, weights(teams, 0, form_cap, given))


def species(row: Row) -> list[str]:
    return [m["species"] for m in row.team["mons"]]


def judge_of(judge: dict) -> dict:
    """Who rated the teams. name: the model's settings (None: the search was not told); inputs: what it was shown with
    (None: V1's own); stand_in: random weights or a made-up judge, so the pack is good for tests only."""
    meta = judge.get("meta") or {}
    inputs = judge.get("inputs")
    return {"name": judge.get("name"), "spec": short_spec(judge["spec"]), "weights_sha256": judge.get("weights_sha256"),
            "inputs": inputs and {"profile": inputs["profile"]["name"], "buckets_sha256": inputs["profile"]["buckets_sha256"],
                                  "sheets": inputs["sheets"]},
            "stand_in": judge.get("kind") != "model" or judge["spec"].startswith(("golden", "fresh:")) or
            not meta.get("training_step")}


def top_section(described: list[dict], forms, level: str, top: int, coverage: int, six_keep: int) -> tuple[list[Row], dict]:
    """The rows of the section, best first, and {id: elo}: teams the search kept, and no other."""
    all_rows = [Row(d["team"], d["origin"], None, d["id"]) for d in described if d["survivor"]]
    elo = {d["id"]: d["elo"] for d in described}
    least = PACK["min_train_top"]
    rows = select(all_rows, [elo[r.id] for r in all_rows], level, top, forms, coverage, six_keep)
    held = Counter(f for r in rows for f in species(r))
    short = [f for f in forms if held[f] < least]
    if short:
        raise ValueError(f"{len(short)} forms are in fewer than {least} teams that the search kept: {', '.join(short[:10])}. "
                         f"Search with --niche-keep {least} or more, or for more generations")
    return sorted(rows, key=lambda r: (-elo[r.id], r.id)), elo


def derived(teams: list[dict], forms, top: int, coverage: int, six_keep: int, form_cap: float) -> list[dict]:
    """The teams with their niche, weight and tier, which follow from the rest."""
    place = niches([t for t in teams if t["section"] == "top"], top, coverage, six_keep)
    teams = [{**t, "niche": place.get(t["id"])} for t in teams]
    return _weighted(teams, forms, weights(teams, coverage, form_cap))


def _weighted(teams: list[dict], forms, weight: dict[str, float]) -> list[dict]:
    teams = [{**t, "weight": weight[t["id"]]} for t in teams]
    tier = tiers(teams, forms)
    return [{**t, "tier": tier[t["id"]]} for t in teams]


def config_sha256(config: dict) -> str:
    """Of the run's configuration without the software it ran on, so that the same run made again names the same pack."""
    kept = {k: v for k, v in config.items() if k not in ("git_commit", "software")}
    return hashlib.sha256(json.dumps(kept, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def short_spec(spec: str) -> str:
    """A judge file inside the project by its place there, any other by its name: no home folder in a shared file."""
    p = Path(spec)
    if not p.is_absolute():
        return spec
    return str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else p.name


# ---- check ---------------------------------------------------------------------------------------------------------

def check(pack: dict, universe, read=None) -> list[str]:
    if read is None:
        from vespasian.teambuilder.nodeproc import NodePool
        with NodePool() as pool:
            return check(pack, universe, pool.import_texts)
    out = _shape(pack, universe)
    if out:
        return out                  # the rules below read fields that may not be there
    teams, forms, asked = pack["teams"], universe.ids(), pack["builder"]["pack"]
    n, given = modulus(asked["heldout_share"]), pack["builder"]["given"] if imported(pack) else None
    six_keep = 0 if given else pack["builder"]["settings"].get("six_keep", 0)

    def bad(t, text):
        out.append(f"{t['section']} team {t['id']}: {text}")

    plain = {}
    for t, reply in zip(teams, read([t["packed"] for t in teams]), strict=True):
        if not reply["ok"]:
            bad(t, f"the validator refuses it: {'; '.join(reply['problems'])}")
            continue
        plain[t["id"]] = mons = reply["team"]["mons"]
        if reply["packed"] != t["packed"]:
            bad(t, "packed is not the validator's output")
        if team_id(reply["team"]) != t["id"]:
            bad(t, f"its id should be {team_id(reply['team'])}")
        if [m["species"] for m in mons] != t["forms"]:
            bad(t, "forms are not the packed team's Pokemon")

    tops = [t for t in teams if t["section"] == "top"]
    if not given and any(t["elo"] is None for t in tops):
        return [*out, *(f"top team {t['id']}: elo is for section top, and only there" for t in tops if t["elo"] is None)]
    sets = {i: [set_key(m) for m in mons] for i, mons in plain.items()}
    held = held_import(tops, given, forms, n, sets) if given else \
        held_sixes(tops, forms, n, asked["top"], six_keep, asked["coverage"], sets)
    known = {six_of(t["forms"]) for t in tops}
    sides = defaultdict(set)
    for t in teams:
        six = six_of(t["forms"])
        sides[t["split"]].add(six)
        want = side(six, known, held, n)
        if t["split"] != want:
            bad(t, f"is in split {t['split']}, and the rule says {want}")
    out += [f"the six Pokemon {six} are both held out and in train" for six in sorted(sides["train"] & sides["heldout"])]

    parents = {t["id"]: t for t in tops if t["split"] == "train"}
    for t in teams:
        if t["section"] == "mutant":
            if t["parent"] not in parents:
                bad(t, f"its parent {t['parent']} is not a train team of section top")
            elif t["id"] in plain and t["parent"] in plain:
                if sum(m not in plain[t["parent"]] for m in plain[t["id"]]) != 1:
                    bad(t, "is not one mutation of its parent")
        elif t["parent"] is not None:
            bad(t, "only a mutant has a parent")
        if given and t["elo"] is not None:
            bad(t, "an imported pack has no elo: nobody rated its teams")
        elif not given and (t["elo"] is None) == (t["section"] == "top"):
            bad(t, "elo is for section top, and only there")

    in_train = Counter(f for t in parents.values() for f in t["forms"])
    held_out = Counter(f for t in teams if t["split"] == "heldout" for f in t["forms"])
    out += [f"{f} is in {in_train[f]} train teams of section top, not {PACK['min_train_top']}" for f in forms
            if in_train[f] < PACK["min_train_top"]]
    out += [f"{f} is in no held-out team" for f in forms if held_out[f] < PACK["min_heldout"]]

    found = counts(teams)
    if pack["counts"] != found:
        out.append(f"counts are {pack['counts']}, the teams say {found}")
    for section, split in GROUPS:
        if not found[section][split]:
            out.append(f"no {split} team in section {section}")
        total = sum(t["weight"] for t in teams if (t["section"], t["split"]) == (section, split))
        if found[section][split] and abs(total - 1) > PACK["weight_error"]:
            out.append(f"the weights of {section} {split} sum to {total}, not 1")
    out += floors(pack, len(forms))
    wanted = derived_import(teams, forms, asked["form_cap"], given) if given else \
        derived(teams, forms, asked["top"], asked["coverage"], six_keep, asked["form_cap"])
    for t, want in zip(teams, wanted, strict=True):
        if abs(t["weight"] - want["weight"]) > PACK["weight_error"]:
            bad(t, f"weight {t['weight']}, and the rule says {want['weight']}")
        out += [f"{t['section']} team {t['id']}: {k} {t[k]}, and the rule says {want[k]}" for k in ("niche", "tier")
                if t[k] != want[k]]
    return out


def _shape(pack: dict, universe) -> list[str]:
    """What must hold before the teams can be looked at."""
    data = universe.data
    out = [f"{k} is {pack.get(k)!r}, not {want!r}" for k, want in
           (("format", FORMAT), ("format_id", data["format"]), ("showdown_commit", data["showdown_commit"]),
            ("universe_sha256", universe.sha256)) if pack.get(k) != want]
    out += [f"{k} is missing" for k in ("name", "judge", "counts", "teams") if not pack.get(k)]
    asked = (pack.get("builder") or {}).get("pack") or {}
    given = (pack.get("builder") or {}).get("origin") == "import"
    needed = ("heldout_share", "form_cap") if given else ("top", "coverage", "heldout_share", "form_cap")
    if any(not asked.get(k) for k in needed) or ("given" if given else "settings") not in pack["builder"]:
        out.append("builder.pack does not say how the pack was made")
    else:
        try:
            modulus(asked["heldout_share"])
        except ValueError as e:
            out.append(str(e))
    ids = set()
    for k, t in enumerate(pack.get("teams") or []):
        if set(t) != KEYS:
            out.append(f"team {k}: its fields are {sorted(t)}")
        elif (t["section"], t["split"]) not in GROUPS:
            out.append(f"team {k}: section {t['section']} has no split {t['split']}")
        elif len(t["forms"]) != 6 or not set(t["forms"]) <= set(universe.species):
            out.append(f"team {k}: {t['forms']} are not six forms of the legal list")
        elif not isinstance(t["weight"], (int, float)):
            out.append(f"team {k}: weight {t['weight']!r} is not a number")
        elif t["id"] in ids:
            out.append(f"team {k}: {t['id']} is in the pack twice")
        else:
            ids.add(t["id"])
    if given and not out:
        weight = pack["builder"]["given"]
        if set(weight) != {t["id"] for t in pack["teams"] if t["section"] == "top"} or \
                not all(isinstance(w, (int, float)) and 0 < w < math.inf for w in weight.values()):
            out.append("builder.given does not hold one weight above 0 for each team of section top")
    return out


# ---- files ---------------------------------------------------------------------------------------------------------

def to_bytes(pack: dict) -> bytes:
    """Gzip JSON, sorted keys, no time and no file name in the header: the same pack is always the same bytes."""
    out = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=out, mtime=0, compresslevel=9) as gz:
        gz.write(json.dumps(pack, sort_keys=True, separators=(",", ":")).encode())
    return out.getvalue()


def sha256_of(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write(pack: dict, out, universe_file=None) -> Path:
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    data = to_bytes(pack)
    write_file(out / FILE, data)
    write_file(out / f"{FILE}.sha256", f"{hashlib.sha256(data).hexdigest()}  {FILE}\n")
    if universe_file and Path(universe_file).resolve() != (out / "universe.json").resolve():
        shutil.copyfile(universe_file, out / "universe.json")
    return out / FILE


def load(path) -> dict:
    path = Path(path)
    side = path.with_name(path.name + ".sha256")
    if not side.is_file():
        raise ValueError(f"{side} is missing, so the pack cannot be trusted")
    data, want = path.read_bytes(), side.read_text().split()[:1]
    got = hashlib.sha256(data).hexdigest()
    if want != [got]:
        raise ValueError(f"{path} has sha256 {got}, but {side.name} says {want[0] if want else 'nothing'}")
    pack = json.loads(gzip.decompress(data))
    if pack.get("format") != FORMAT:
        raise ValueError(f"{path}: format {pack.get('format')!r}, not {FORMAT}")
    return pack
