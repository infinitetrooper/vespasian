"""The team pack: a frozen, checked file of teams for V2's training (docs/v2-plan.md 1.3 and 2.2).

    build(run, universe, validate, *, top, coverage, mutants, legal, heldout_share, seed, name=None, test=False) -> pack
        From the last generation of a finished search: its best `top` teams and each form's best `coverage` (section
        top), one mutation of a train team each (mutant), and random legal teams (legal). The same run and settings
        give the same pack. validate: NodePool.validate.
    check(pack, universe, read=None) -> [problem]     every rule of 2.2; empty means good. read: NodePool.import_texts,
        which passes each packed team through the validator again; None starts a pool of its own
    write(pack, out, universe_file=None) -> Path      out/pack.json.gz, its .sha256, and a copy of the legal list
    load(path) -> pack                                refuses a file that is not the one its .sha256 names

Section top holds only teams the search kept. The split goes by a team's six Pokemon: teams with the same six are always on
the same side, in every section. The top teams' sixes are split by a rule that keeps the two sides alike (held_sixes): of
the global best sixes, taken in order of strength, one of every 1 / heldout_share, and then one more for each form that no
held-out top team has yet. A six that no top team has is held out by its hash, one in 1 / heldout_share.

    summary(pack) -> [{"section", "split", "teams", "effective", "forms", "elo", ...}]     what each group is like
    floors(pack, forms) -> [problem]        FLOORS: a pack that is too narrow to train on or to test with. A pack made with
                                            test=True is held to lower ones and refused by a real render (models)
"""
from __future__ import annotations

import gzip
import hashlib
import io
import json
import shutil
from collections import Counter, defaultdict
from pathlib import Path

from vespasian.teambuilder.evolve import folder, form_teams, last_generation, read_rows, select, write as write_file
from vespasian.teambuilder.generate import Row, fill, fill_each, random_team
from vespasian.teambuilder.mutate import mutate
from vespasian.teambuilder.team import merge_key, team_id
from vespasian.teambuilder.thresholds import PACK, PACK_FLOORS
from vespasian.teambuilder.universe import ROOT, rng_for

FORMAT = "vespasian-team-pack/1"
FILE = "pack.json.gz"
GROUPS = (("top", "train"), ("top", "heldout"), ("mutant", "train"), ("legal", "train"), ("legal", "heldout"))
KEYS = {"id", "section", "split", "packed", "forms", "elo", "weight", "niche", "tier", "parent"}


# ---- the rules, used by build and check alike ----------------------------------------------------------------------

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


def held_sixes(tops: list[dict], universe_forms, n: int, top: int, six_keep: int) -> set[str]:
    """The sixes of the `top` teams that are held out. None is taken that would leave one of its forms with fewer than
    min_train_top train teams."""
    count = {t["id"]: six_of(t["forms"]) for t in tops}
    forms_of = {count[t["id"]]: t["forms"] for t in tops}
    teams = Counter(count.values())
    train = Counter(f for t in tops for f in t["forms"])
    held: set[str] = set()

    def take_one(sixes) -> None:
        for six in sorted(sixes, key=lambda x: int(x, 16)):
            if six not in held and all(train[f] - teams[six] >= PACK["min_train_top"] for f in forms_of[six]):
                held.add(six)
                for f in forms_of[six]:
                    train[f] -= teams[six]
                return

    best = list(dict.fromkeys(count[t["id"]] for t in global_best(tops, top, six_keep)))
    for k in range(0, len(best), n):
        if len(best[k:k + n]) == n or k == 0:
            take_one(best[k:k + n])
    of_form = defaultdict(set)
    for six, forms in forms_of.items():
        for f in forms:
            of_form[f].add(six)
    for f in universe_forms:
        if not of_form[f] & held:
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


def niches(tops: list[dict], top: int, six_keep: int = 0) -> dict[str, str | None]:
    """{id: the form a `top` team was kept for}: the one it ranks best in, None for the global best `top`."""
    best = {t["id"] for t in global_best(tops, top, six_keep)}
    seen: Counter = Counter()
    out = {}
    for t in ranked(tops):
        place = {f: seen[f] for f in t["forms"]}
        seen.update(t["forms"])
        out[t["id"]] = None if t["id"] in best else min(place, key=lambda f: (place[f], f))
    return out


def weights(teams: list[dict], coverage: int) -> dict[str, float]:
    """{id: weight}; the weights of each (section, split) sum to 1. `niche` must be set: it tells the global best."""
    out = {}
    for section, split in GROUPS:
        group = [t for t in teams if (t["section"], t["split"]) == (section, split)]
        if section != "top":
            mass = {t["id"]: 1.0 for t in group}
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
            for mine in form_teams(ranked(group), sorted(forms), coverage, lambda t: t["forms"], lambda t: six_of(t["forms"])).values():
                for t in mine:
                    mass[t["id"]] += (1 - by_elo) / len(forms) / len(mine)
            mass = capped(mass, {t["id"]: six_of(t["forms"]) for t in group}, PACK["six_cap"][split])
        total = sum(mass.values())
        # 12 digits: the last ones may differ between machines
        out |= {i: float(f"{m / total:.12g}") for i, m in mass.items()}
    return out


def capped(mass: dict[str, float], six: dict[str, str], cap: float) -> dict[str, float]:
    """The masses (their sum is 1) with no six above `cap`; what is cut goes to the others in proportion. With too few
    sixes for that, no six is above twice an even share."""
    if not mass:
        return mass
    cap = max(cap, 2 / len(set(six.values())))
    of_six = Counter()
    for i, m in mass.items():
        of_six[six[i]] += m
    full: set[str] = set()
    while over := {s for s, m in of_six.items() if s not in full and m > cap * (1 + 1e-12)}:
        full |= over
        free = sum(m for s, m in of_six.items() if s not in full)
        scale = (1 - cap * len(full)) / free
        of_six = Counter({s: cap if s in full else m * scale for s, m in of_six.items()})
    before = Counter()
    for i, m in mass.items():
        before[six[i]] += m
    return {i: m * of_six[six[i]] / before[six[i]] if before[six[i]] else 0.0 for i, m in mass.items()}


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
    would be as varied; the same for sixes. elo and elo_sd: weighted. form: the largest share of teams that hold one form."""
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
        if section == "top" and group:
            mean = sum(t["weight"] * t["elo"] for t in group)
            line |= {"elo": round(mean, 1), "elo_sd": round(sum(t["weight"] * (t["elo"] - mean) ** 2 for t in group) ** 0.5, 1)}
        out.append(line)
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
    a, b = found["top", "train"], found["top", "heldout"]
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
          seed: int, name: str | None = None, test: bool = False) -> dict:
    run, n = Path(run), modulus(heldout_share)
    if min(top, coverage, mutants, legal) < 1:
        raise ValueError("top, coverage, mutants and legal must each be at least 1")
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
    held = held_sixes(plain, forms, n, top, six_keep)
    known = {six_of(t["forms"]) for t in plain}

    def held_out(team) -> bool:
        return side(merge_key(team, "six"), known, held, n) == "heldout"

    rows = [("top", "heldout" if held_out(r.team) else "train", r) for r in tops]
    parents = [r for _, split, r in rows if split == "train"]
    share = derived([{**t, "split": split} for t, (_, split, _) in zip(plain, rows, strict=True)], forms, top, coverage, six_keep)
    chance = [t["weight"] for t in share if t["split"] == "train"]
    donors = [r.team for r in parents]          # train teams only, so no part of a held-out team reaches training
    pool = config["settings"]["pool"]

    def mutant(i):
        rng = rng_for(seed, "pack-mutant", i)
        parent = rng.choices(parents, chance)[0]
        while held_out(team := mutate(parent.team, universe, rng, donors, pool=pool)[0]):
            pass                                # dropped: the held-out six stays out of training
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

    teams = [{"id": r.id, "section": section, "split": split, "packed": r.packed, "forms": species(r),
              "elo": elo.get(r.id) if section == "top" else None, "weight": None, "niche": None, "tier": None,
              "parent": r.origin.get("parent") if section == "mutant" else None} for section, split, r in rows]
    teams = derived(teams, forms, top, coverage, six_keep)
    return {
        "format": FORMAT, "name": name or run.resolve().name, "format_id": universe.data["format"],
        "showdown_commit": universe.data["showdown_commit"], "universe_sha256": universe.sha256,
        "judge": judge_of(config["judge"]),
        "builder": {"run_config_sha256": config_sha256(config), "seed": config["seed"], "generation": last,
                    "settings": config["settings"], "matchups": config["settings"]["matchups"],
                    "pack": {"top": top, "coverage": coverage, "mutants": mutants, "legal": legal,
                             "heldout_share": heldout_share, "seed": seed, "test": test}},
        "counts": counts(teams), "teams": teams,
    }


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


def derived(teams: list[dict], forms, top: int, coverage: int, six_keep: int) -> list[dict]:
    """The teams with their niche, weight and tier, which follow from the rest."""
    place = niches([t for t in teams if t["section"] == "top"], top, six_keep)
    teams = [{**t, "niche": place.get(t["id"])} for t in teams]
    weight = weights(teams, coverage)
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
    n, six_keep = modulus(asked["heldout_share"]), pack["builder"]["settings"].get("six_keep", 0)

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
    if any(t["elo"] is None for t in tops):
        return [*out, *(f"top team {t['id']}: elo is for section top, and only there" for t in tops if t["elo"] is None)]
    known, held = {six_of(t["forms"]) for t in tops}, held_sixes(tops, forms, n, asked["top"], six_keep)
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
        if (t["elo"] is None) == (t["section"] == "top"):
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
    for t, want in zip(teams, derived(teams, forms, asked["top"], asked["coverage"], six_keep), strict=True):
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
    if any(not asked.get(k) for k in ("top", "coverage", "heldout_share")) or "settings" not in pack["builder"]:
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
