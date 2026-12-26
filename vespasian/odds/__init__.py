"""Spread odds and set odds made from a team pack (docs/v2-plan.md 1.5 and 2.3).

    build(pack, out, *, mix=MIX, smoothing=sets.SMOOTHING, universe=None) -> [Path, Path]
        out/buckets.json.gz (spreads.py) and out/sets.json.gz (sets.py), each with its .sha256. pack: the file
        pack.json.gz; universe: the legal list, by default universe.json beside the pack
    check(pack, folder, universe=None) -> [problem]     empty: both files keep every rule and are what the pack gives
    load(path) -> dict                                  refuses a file that is not the one its .sha256 names
    write(data, path)                                   gzip JSON that is always the same bytes, and its .sha256

Both files count the own sets of the pack's train teams in the sections top and mutant. A team counts as often as the
generator draws it: the section's share of the mix times the team's weight. A random team's sets are not counted; the set
odds only take how often a random team holds each form. No held-out team is read.
"""
from __future__ import annotations

import gzip
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from vespasian.models import SHARES
from vespasian.teambuilder import pack as packs
from vespasian.teambuilder import universe as universes
from vespasian.teambuilder.evolve import write as write_file

BUCKETS, SETS = "buckets.json.gz", "sets.json.gz"
MIX = SHARES["mix"]                     # the shares the generator uses when nothing else is said
COUNTED = ("top", "mutant")


@dataclass(frozen=True)
class Set:
    """One Pokemon of a train team. mass: how often the generator draws its team."""
    form: str
    item: str
    ability: str
    moves: tuple[str, ...]
    spread: str
    mass: float


def ident(name: str) -> str:
    """Showdown's id of a name."""
    return "".join(c for c in name.lower() if c.isascii() and c.isalnum())


def sets_of(pack: dict, universe, mix: dict) -> list[Set]:
    if set(mix) != set(MIX) or min(mix.values()) < 0 or sum(mix[s] for s in COUNTED) <= 0:
        raise ValueError(f"mix must give a share to top, mutant and legal, not all of it to legal; got {mix}")
    out = []
    for t in pack["teams"]:
        mass = mix[t["section"]] * t["weight"]
        if t["split"] != "train" or t["section"] not in COUNTED or mass <= 0:
            continue
        for form, text in zip(t["forms"], t["packed"].split("]"), strict=True):
            name, species, item, ability, moves, nature, points, *_ = text.split("|")
            if ident(species or name) != form:
                raise ValueError(f"team {t['id']}: {species or name} stands where the pack says {form}")
            s = Set(form, ident(item), ident(ability), tuple(sorted(map(ident, moves.split(",")))),
                    f"{nature}:{'/'.join(x or '0' for x in points.split(','))}", mass)
            legal = universe.species[form]
            strange = [x for x, ok in ((s.item, s.item in universe.items_set or s.item in legal["stones"]),
                                       (s.ability, s.ability in legal["abilities"]),
                                       *((m, m in legal["moves"]) for m in s.moves)) if not ok]
            if strange:
                raise ValueError(f"team {t['id']}: {form} may not have {', '.join(strange)}")
            out.append(s)
    missing = set(universe.species) - {s.form for s in out}
    if missing:
        raise ValueError(f"no train team of the pack holds {', '.join(sorted(missing))}")
    return out


def random_mass(pack: dict, mix: dict) -> dict[str, float]:
    """{form: how often the generator draws a random legal train team that holds it}"""
    out: dict[str, float] = {}
    for t in pack["teams"]:
        if t["split"] == "train" and t["section"] not in COUNTED:
            for form in t["forms"]:
                out[form] = out.get(form, 0.0) + mix[t["section"]] * t["weight"]
    return out


def _read(pack_file, universe_file):
    pack_file = Path(pack_file)
    universe_file = Path(universe_file or pack_file.with_name("universe.json"))
    pack = packs.load(pack_file)
    universe = universes.load(universe_file, "all")
    if universe.sha256 != pack["universe_sha256"]:
        raise ValueError(f"{pack_file} was made with the legal list {pack['universe_sha256']}, not with {universe_file}")
    return pack, universe, universe_file, packs.sha256_of(pack_file)


def _tables(pack, universe, dex, sha, mix, smoothing) -> dict[str, dict]:
    from vespasian.odds import sets, spreads

    found = sets_of(pack, universe, mix)
    return {BUCKETS: spreads.build(found, universe, dex, sha, mix),
            SETS: sets.build(found, universe, dex, sha, mix, smoothing, random_mass(pack, mix))}


def build(pack, out, *, mix: dict = MIX, smoothing: float | None = None, universe=None) -> list[Path]:
    from vespasian.odds import sets, spreads

    data, legal, legal_file, sha = _read(pack, universe)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    tables = _tables(data, legal, spreads.dex(legal_file), sha, mix,
                     sets.SMOOTHING if smoothing is None else smoothing)
    return [write(table, out / name) for name, table in tables.items()]


def check(pack, folder, universe=None) -> list[str]:
    from vespasian.odds import sets, spreads

    data, legal, legal_file, sha = _read(pack, universe)
    dex = spreads.dex(legal_file)
    out, found = [], {}
    for name in (BUCKETS, SETS):
        try:
            found[name] = load(Path(folder) / name)
        except (OSError, ValueError) as e:
            out.append(str(e))
    if out:
        return out
    out = [f"{BUCKETS}: {p}" for p in spreads.check(found[BUCKETS], legal, dex, sha)]
    out += [f"{SETS}: {p}" for p in sets.check(found[SETS], legal, dex, sha)]
    # last, both files made again from the pack with the settings they name
    try:
        mix, smoothing = found[SETS]["mix"], found[SETS]["smoothing"]
        want = _tables(data, legal, dex, sha, mix, smoothing)
    except (KeyError, TypeError, ValueError) as e:
        return [*out, f"{SETS}: its mix and smoothing cannot be used: {e!r}"]
    out += [f"{name}: {key} is not what the pack gives with this mix"
            for name, table in want.items() for key in sorted(set(table) | set(found[name]))
            if table.get(key) != found[name].get(key)]
    return out


def write(data: dict, path) -> Path:
    path = Path(path)
    raw = packs.to_bytes(data)
    write_file(path, raw)
    write_file(path.with_name(path.name + ".sha256"), f"{hashlib.sha256(raw).hexdigest()}  {path.name}\n")
    return path


def load(path) -> dict:
    path = Path(path)
    side = path.with_name(path.name + ".sha256")
    if not path.is_file() or not side.is_file():
        raise ValueError(f"{path if side.is_file() else side} is missing")
    got, want = packs.sha256_of(path), side.read_text().split()[:1]
    if want != [got]:
        raise ValueError(f"{path} has sha256 {got}, but {side.name} says {want[0] if want else 'nothing'}")
    return json.loads(gzip.decompress(path.read_bytes()))
