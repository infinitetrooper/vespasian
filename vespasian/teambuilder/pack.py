"""The team pack: a frozen, checked file of teams for V2's training (docs/v2-plan.md 1.3 and 2.2).

    build(run, universe, validate, *, top, coverage, mutants, legal, heldout_share, seed, name=None) -> pack
        From the last generation of a finished search: its best `top` teams and each form's best `coverage` (section
        top), one mutation of a train team each (mutant), and random legal teams (legal). The same run and settings
        give the same pack. validate: NodePool.validate.
    check(pack, universe, read=None) -> [problem]     every rule of 2.2; empty means good. read: NodePool.import_texts,
        which passes each packed team through the validator again; None starts a pool of its own
    write(pack, out, universe_file=None) -> Path      out/pack.json.gz, its .sha256, and a copy of the legal list
    load(path) -> pack                                refuses a file that is not the one its .sha256 names

The split goes by a team's six Pokemon: teams with the same six are always on the same side, in every section. One in
1 / heldout_share is held out by the six's hash. Two forms of repair keep every form on both sides: a form with too few
train `top` teams takes back its held-out sixes, lowest hash first, and a form with no held-out team gets a random
held-out one (so `legal` can hold more teams than asked).
"""
from __future__ import annotations

import gzip
import hashlib
import io
import json
import shutil
from collections import Counter, defaultdict
from pathlib import Path

from vespasian.teambuilder.evolve import folder, last_generation, read_rows, select, write as write_file
from vespasian.teambuilder.generate import Row, fill, fill_each, random_team
from vespasian.teambuilder.mutate import mutate
from vespasian.teambuilder.team import merge_key, team_id
from vespasian.teambuilder.thresholds import PACK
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


def taken_back(tops: list[list[str]], universe_forms, n: int) -> set[str]:
    """The sixes that their hash holds out but that must train, so that every form has its train `top` teams."""
    held = defaultdict(set)
    train = Counter()
    count = Counter()
    forms_of = {}
    for forms in tops:
        six = six_of(forms)
        forms_of[six] = forms
        count[six] += 1
        for f in forms:
            if marked(six, n):
                held[f].add(six)
            else:
                train[f] += 1
    back: set[str] = set()
    for f in universe_forms:
        for six in sorted(held[f], key=lambda s: int(s, 16)):
            if train[f] >= PACK["min_train_top"]:
                break
            if six not in back:
                back.add(six)
                for other in forms_of[six]:
                    train[other] += count[six]
    return back


def ranked(teams: list[dict]) -> list[dict]:
    return sorted(teams, key=lambda t: (-t["elo"], t["id"]))


def niches(tops: list[dict], top: int) -> dict[str, str | None]:
    """{id: the form a `top` team was kept for}: the one it ranks best in, None for the global best `top`."""
    seen: Counter = Counter()
    out = {}
    for k, t in enumerate(ranked(tops)):
        place = {f: seen[f] for f in t["forms"]}
        seen.update(t["forms"])
        out[t["id"]] = None if k < top else min(place, key=lambda f: (place[f], f))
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
            of_form = defaultdict(list)
            for t in ranked(group):
                for f in t["forms"]:
                    if len(of_form[f]) < coverage:
                        of_form[f].append(t["id"])
            for ids in of_form.values():
                for i in ids:
                    mass[i] += (1 - by_elo) / len(of_form) / len(ids)
        total = sum(mass.values())
        # 12 digits: the last ones may differ between machines
        out |= {i: float(f"{m / total:.12g}") for i, m in mass.items()}
    return out


def tiers(teams: list[dict], universe_forms) -> dict[str, str]:
    """{id: "rare" or "common"}. A form's share: the weight of the train `top` teams that hold it."""
    share = dict.fromkeys(universe_forms, 0.0)
    for t in teams:
        if (t["section"], t["split"]) == ("top", "train"):
            for f in t["forms"]:
                share[f] += t["weight"]
    middle = sorted(share.values())
    middle = (middle[(len(middle) - 1) // 2] + middle[len(middle) // 2]) / 2
    # the margin keeps a rounding step from deciding a tie with the median
    return {t["id"]: "rare" if any(share[f] < middle - PACK["weight_error"] for f in t["forms"]) else "common"
            for t in teams}


def counts(teams: list[dict]) -> dict:
    n = Counter((t["section"], t["split"]) for t in teams)
    out: dict = defaultdict(dict)
    for section, split in GROUPS:
        out[section][split] = n[section, split]
    return dict(out)


# ---- build ---------------------------------------------------------------------------------------------------------

def build(run, universe, validate, *, top: int, coverage: int, mutants: int, legal: int, heldout_share: float,
          seed: int, name: str | None = None) -> dict:
    run, n = Path(run), modulus(heldout_share)
    if min(top, coverage, mutants, legal) < 1:
        raise ValueError("top, coverage, mutants and legal must each be at least 1")
    last = last_generation(run)
    if last < 0:
        raise ValueError(f"{run} holds no finished generation; run search first")
    config = json.loads((run / "config.json").read_text())
    if config["universe_sha256"] != universe.sha256:
        raise ValueError(f"{run} was made with another legal list: {config['universe_sha256']}, not {universe.sha256}")
    forms = universe.ids()

    tops, elo = top_section(read_rows(folder(run, last) / "population.jsonl"), forms, config["settings"]["dedup"], top, coverage)
    for r, reply in zip(tops, validate([r.team for r in tops]), strict=True):
        if not reply["ok"]:
            raise ValueError(f"team {r.id} of {run} is not legal: {'; '.join(reply['problems'])}")
        r.packed = reply["packed"]
    back = taken_back([species(r) for r in tops], forms, n)

    def held_out(team) -> bool:
        six = merge_key(team, "six")
        return marked(six, n) and six not in back

    rows = [("top", "heldout" if held_out(r.team) else "train", r) for r in tops]
    parents = [r for _, split, r in rows if split == "train"]
    donors = [r.team for r in parents]          # train teams only, so no part of a held-out team reaches training
    pool = config["settings"]["pool"]

    def mutant(i):
        rng, parent = rng_for(seed, "pack-mutant", i), parents[i % len(parents)]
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
    teams = derived(teams, forms, top, coverage)
    judge = config["judge"]
    return {
        "format": FORMAT, "name": name or run.resolve().name, "format_id": universe.data["format"],
        "showdown_commit": universe.data["showdown_commit"], "universe_sha256": universe.sha256,
        "judge": {"spec": short_spec(judge["spec"]), "weights_sha256": judge.get("weights_sha256")},
        "builder": {"run_config_sha256": config_sha256(config), "seed": config["seed"], "generation": last,
                    "settings": config["settings"], "matchups": config["settings"]["matchups"],
                    "pack": {"top": top, "coverage": coverage, "mutants": mutants, "legal": legal,
                             "heldout_share": heldout_share, "seed": seed}},
        "counts": counts(teams), "teams": teams,
    }


def species(row: Row) -> list[str]:
    return [m["species"] for m in row.team["mons"]]


def top_section(described: list[dict], forms, level: str, top: int, coverage: int) -> tuple[list[Row], dict]:
    """The rows of the section, best first, and {id: elo}."""
    all_rows = [Row(d["team"], d["origin"], None, d["id"]) for d in described]
    elo = {d["id"]: d["elo"] for d in described}
    least = PACK["min_train_top"]
    rows = select(all_rows, [elo[r.id] for r in all_rows], level, top, forms, max(coverage, least))
    # a form whose teams are nearly all one team at the merge level: its next best ones, though merged
    held = Counter(f for r in rows for f in species(r))
    chosen = {r.id for r in rows}
    for r in all_rows:
        if r.id not in chosen and any(held[f] < least for f in species(r)):
            rows.append(r)
            held.update(species(r))
    short = [f for f in forms if held[f] < least]
    if short:
        raise ValueError(f"{len(short)} forms are in fewer than {least} teams of the last generation: {', '.join(short[:10])}. "
                         "Search with --niche-keep 2 or more")
    return sorted(rows, key=lambda r: (-elo[r.id], r.id)), elo


def derived(teams: list[dict], forms, top: int, coverage: int) -> list[dict]:
    """The teams with their niche, weight and tier, which follow from the rest."""
    place = niches([t for t in teams if t["section"] == "top"], top)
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
    n = modulus(asked["heldout_share"])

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
    back = taken_back([t["forms"] for t in tops], forms, n)
    sides = defaultdict(set)
    for t in teams:
        six = six_of(t["forms"])
        sides[t["split"]].add(six)
        want = "heldout" if marked(six, n) and six not in back else "train"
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
    if any((t["elo"] is None) for t in tops):
        return out
    for t, want in zip(teams, derived(teams, forms, asked["top"], asked["coverage"]), strict=True):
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
    if any(not asked.get(k) for k in ("top", "coverage", "heldout_share")):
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
