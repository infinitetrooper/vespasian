"""Teams added to a run while it trains: no restart, no change of its settings.

A run starts on the team pack that its settings name. Later packs go into the run's own folder, and training draws from them
too, from the next batch of games that it makes teams for (league/teamsupply.py, 512 games). Teams stay on the disk: the
Node helper that makes a batch's teams reads one line per team (engine/src/teamgen/added.js), whatever the size of the pool.

    RUN_DIR/teams/0001/teams.jsonl    one team a line: {"id", "forms", "packed"}
    RUN_DIR/teams/0001/index.json     {"format", "name", "file_sha256", "teams_sha256", "teams", "added",
                                       "cum": [the weights added up], "at": [where each line starts, and the end]}
    RUN_DIR/teams/used.json           {"games_to", "packs": [{"pack", "from_game", "teams", "file_sha256", "joined"} or {"pack", "left_out"}]}

    add(run_dir, file) -> dict       checks a file of teams and puts it there; Refused (and nothing left) when it breaks a rule
    TeamPool(run_dir).packs_for(first_game, games) -> [folder]      what training draws from in this batch, besides its own pack
    summary(run_dir) -> dict | None            for the status screen

    python -m vespasian.league.teampool add RUN_DIR FILE

The file has one team a line, as JSON: {"packed": Showdown's packed team as its validator writes it, "weight": above 0}; other
keys are not read. Every team is passed through the validator, every Pokemon must have Stat Points (the validator takes one without),
no team may already be in the run, and every legal form must be in at least one.

Whole or not at all: a pack is written beside the others under a name nobody reads and then renamed, so a reader finds all of
it or none. Nothing is ever changed or taken out afterwards.

Which games: a pack joins from the first game after all those that teams were already made for (`from_game`), and that is
written down before a team is drawn. So a run that goes back to its last save plays the same games with the same teams.

How often: added teams belong to the section `top`, and the mix of sections stays the settings'. Within `top`, each pack is
drawn as often as it has teams, the starting pack included, and within a pack its weights decide. Self-tests stay on the
starting pack's held-out teams, and the odds of spreads and sets that the model reads stay the starting pack's: they are part of its inputs.
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import json
import math
import os
import shutil
import sys
import threading
import time
from collections import Counter
from itertools import accumulate
from pathlib import Path

from vespasian.ops import pin

FORMAT = "vespasian-added-teams/1"
FOLDER, TEAMS, INDEX, USED = "teams", "teams.jsonl", "index.json", "used.json"
PART = ".adding"
PROCESSES = 2                   # validators: training goes on beside them


class Refused(ValueError):
    """The file was not added."""


# ---- files -----------------------------------------------------------------------------------------------------------

def _sync(folder: Path) -> None:
    fd = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _write(path: Path, data: bytes) -> None:
    with open(path, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())


def _json(data) -> bytes:
    return json.dumps(data, separators=(",", ":")).encode()


def packs_in(run_dir) -> list[Path]:
    folder = Path(run_dir) / FOLDER
    return sorted(p for p in folder.iterdir() if p.name.isdigit()) if folder.is_dir() else []


def _index(pack: Path) -> dict:
    return json.loads((pack / INDEX).read_text())


def fault(pack: Path) -> str | None:
    """What is wrong with an added pack's files; None when they are as they were written."""
    try:
        index = _index(pack)
        with open(pack / TEAMS, "rb") as fh:
            got = hashlib.file_digest(fh, "sha256").hexdigest()
    except (OSError, ValueError) as e:
        return f"{type(e).__name__}: {e}"
    return None if index.get("format") == FORMAT and got == index.get("teams_sha256") else "its files are not as they were written"


# ---- adding ----------------------------------------------------------------------------------------------------------

def _start(run_dir: Path) -> tuple[dict, object]:
    """The run's starting pack and its legal list."""
    from vespasian.ops.run import _file
    from vespasian.teambuilder import pack as packs
    from vespasian.teambuilder import universe as universes

    try:
        cfg = json.loads((run_dir / "run-config.json").read_text())
    except (OSError, ValueError) as e:
        raise Refused(f"{run_dir} is not a run folder ({type(e).__name__}: {e})") from None
    teams = (cfg.get("settings") or {}).get("teams") or {}
    if teams.get("source") != "pack":
        raise Refused(f"{run_dir} has no team pack to add to: its teams come from the generator")
    file = _file(teams["pack"])
    return packs.load(file), universes.load(file.with_name("universe.json"), "all")


def _read(file: Path) -> list[dict]:
    """[{"packed", "weight"}]"""
    out = []
    try:
        lines = file.read_bytes().splitlines()
    except OSError as e:
        raise Refused(str(e)) from None
    for n, line in enumerate(lines, 1):
        try:
            t = json.loads(line)
            packed, w = t["packed"], t["weight"]
            good = isinstance(packed, str) and isinstance(w, (int, float)) and not isinstance(w, bool) and 0 < w < math.inf
        except (ValueError, KeyError, TypeError):
            good = False
        if not good:
            raise Refused(f'{file}, line {n}: not {{"packed": a team, "weight": a number above 0}}: {line[:80]!r}')
        out.append({"packed": packed, "weight": float(w)})
    if not out:
        raise Refused(f"{file} holds no teams")
    return out


def _checked(teams: list[dict], universe, known: set, read) -> tuple[list[dict], list[str]]:
    """The teams with their "id" and "forms", and what is wrong."""
    from vespasian.odds import ident
    from vespasian.teambuilder.team import team_id

    made, out, seen = [], [], set()
    for n, (t, r) in enumerate(zip(teams, read([t["packed"] for t in teams]), strict=True), 1):
        if not r["ok"]:
            out.append(f"line {n}: the validator refuses the team: {'; '.join(r['problems'])}")
            continue
        if r["packed"] != t["packed"]:
            out.append(f"line {n}: packed is not the validator's output")
        name = team_id(r["team"])
        forms = [ident(m.split("|")[1] or m.split("|")[0]) for m in t["packed"].split("]")]       # in the order of the team
        bare = [m["species"] for m in r["team"]["mons"] if not any(m["sp"])]
        if bare:
            out.append(f"line {n}: {', '.join(bare)} has no Stat Points, which nobody plays")
        if name in seen or name in known:
            out.append(f"line {n}: the team is {'in the file twice' if name in seen else 'already in the run'}")
        if len(forms) != 6 or not set(forms) <= set(universe.species):
            out.append(f"line {n}: {', '.join(forms)} are not six forms of the legal list")
        seen.add(name)
        made.append({**t, "id": name, "forms": forms})
    held = {f for t in made for f in t["forms"]}
    absent = [f for f in universe.ids() if f not in held]
    if absent:
        out.append(f"{len(absent)} of {len(universe.ids())} forms are in no team: {', '.join(absent[:10])}")
    return made, out


def _files(teams: list[dict], name: str, sha256: str) -> tuple[bytes, dict]:
    lines, at = [], [0]
    for t in teams:
        lines.append(_json({k: t[k] for k in ("id", "forms", "packed")}) + b"\n")
        at.append(at[-1] + len(lines[-1]))
    data = b"".join(lines)
    return data, {"format": FORMAT, "name": name, "file_sha256": sha256, "teams_sha256": hashlib.sha256(data).hexdigest(),
                  "teams": len(lines), "added": time.time(), "cum": list(accumulate(t["weight"] for t in teams)), "at": at}


@contextlib.contextmanager
def _alone(folder: Path):
    """One `add` at a time; what a killed one left is cleared away."""
    with open(folder / ".lock", "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        for p in folder.glob(f"{PART}*"):
            shutil.rmtree(p)
        yield


def add(run_dir, file) -> dict:
    """{"pack", "teams", "forms": {form: how many of the added teams hold it}}"""
    from vespasian.teambuilder.nodeproc import NodePool
    from vespasian.teambuilder.pack import sha256_of

    run_dir, file = Path(run_dir), Path(file)
    start, universe = _start(run_dir)
    given = _read(file)
    folder = run_dir / FOLDER
    folder.mkdir(exist_ok=True)
    with _alone(folder):
        there = packs_in(run_dir)
        known = {t["id"] for t in start["teams"]}
        for p in there:
            with open(p / TEAMS, "rb") as fh:
                known.update(json.loads(line)["id"] for line in fh)
        with NodePool(PROCESSES) as pool:
            teams, problems = _checked(given, universe, known, pool.import_texts)
        if problems:
            more = f"\n... and {len(problems) - 10} more" if len(problems) > 10 else ""
            raise Refused(f"{file} was not added:\n" + "\n".join(problems[:10]) + more)
        data, index = _files(teams, file.name, sha256_of(file))
        part = folder / f"{PART}-{os.getpid()}"
        part.mkdir()
        _write(part / TEAMS, data)
        _write(part / INDEX, _json(index))
        _sync(part)
        name = f"{int(there[-1].name) + 1 if there else 1:04d}"
        os.rename(part, folder / name)
        _sync(folder)
    return {"pack": name, "teams": index["teams"], "forms": Counter(f for t in teams for f in t["forms"])}


# ---- using -----------------------------------------------------------------------------------------------------------

def _used(run_dir: Path) -> dict:
    p = run_dir / FOLDER / USED
    return json.loads(p.read_text()) if p.is_file() else {"games_to": 0, "packs": []}


class TeamPool:
    """The trainer's side. Batches are made by one thread at a time, but not always by the same one."""

    def __init__(self, run_dir):
        self.run_dir = Path(run_dir)
        self._lock = threading.Lock()

    def packs_for(self, first_game: int, games: int) -> list[Path]:
        folder = self.run_dir / FOLDER
        with self._lock:
            used = _used(self.run_dir)
            before = json.dumps(used)
            there = {p.name: p for p in packs_in(self.run_dir)}
            for name, p in there.items():
                if name in {u["pack"] for u in used["packs"]}:
                    continue
                wrong = fault(p)
                if wrong:
                    used["packs"].append({"pack": name, "left_out": wrong})
                    continue
                index = _index(p)
                used["packs"].append({"pack": name, "from_game": max(int(first_game), used["games_to"]), "teams": index["teams"],
                                      "file_sha256": index["file_sha256"], "joined": time.time()})
            used["games_to"] = max(used["games_to"], int(first_game) + int(games))
            if json.dumps(used) != before:
                folder.mkdir(exist_ok=True)
                part = folder / f"{USED}.part"
                _write(part, _json(used))
                os.replace(part, folder / USED)
                _sync(folder)
        mine = [u["pack"] for u in used["packs"] if "left_out" not in u and u["from_game"] <= first_game]
        gone = [n for n in mine if n not in there]
        if gone:
            raise RuntimeError(f"the run already trained on added teams that are gone: {', '.join(gone)} in {folder}")
        return [there[n] for n in mine]


def summary(run_dir) -> dict | None:
    """{"packs", "teams", "waiting", "last_from", "left_out"}: teams in use, teams that wait for the next batch of games,
    and the packs left out because their files are damaged. None for a run nothing was added to."""
    there = packs_in(run_dir)
    if not there:
        return None
    used = {u["pack"]: u for u in _used(Path(run_dir))["packs"]}
    joined = [u for u in used.values() if "left_out" not in u]
    return {"packs": len(joined), "teams": sum(u["teams"] for u in joined),
            "waiting": sum(_index(p)["teams"] for p in there if p.name not in used),
            "last_from": max((u["from_game"] for u in joined), default=None),
            "left_out": [n for n, u in used.items() if "left_out" in u]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m vespasian.league.teampool", description=__doc__.split("\n\n")[0])
    p = ap.add_subparsers(required=True, metavar="add").add_parser("add", help="add a file of teams to a run")
    p.add_argument("run_dir")
    p.add_argument("file")
    a = ap.parse_args(argv)
    try:
        pin.hand_over(a.run_dir, "vespasian.league.teampool", ["add", a.run_dir, str(Path(a.file).resolve())])
        r = add(a.run_dir, a.file)
    except (Refused, pin.PinError) as e:
        print(e, file=sys.stderr)
        return 2
    least = min(r["forms"].values())
    rarest = sorted(f for f, n in r["forms"].items() if n == least)
    print(f"Added {r['teams']:,} teams as pack {r['pack']}. All {len(r['forms'])} forms are in it; the rarest are in {least}: "
          f"{', '.join(rarest[:5])}{' and more' if len(rarest) > 5 else ''}.\nTraining uses them from its next batch of games.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
