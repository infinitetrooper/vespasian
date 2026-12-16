"""Test helper (not product code) for the scripted-position tests of checks 4.8, 4.13 and 4.25.

A scenario is one JSON file under tests/phase4/positions/<values | revealed | history>/:
    {"name": str, "groups": [...] (4.8's field groups) | "kinds": [...] (4.13) | "topics": [...] (4.25),
     "teams": {"p1": <Showdown export text>, "p2": <...>}, "seed": int,
     "choices": [[side, choice string], ...]   (played in order through the engine's Game, from team preview),
     "view": "p1" | "p2", "at": "preview" | {"turn": N} (the view side's first request of that turn),
     "rules": "open" | "closed", "expect": {explain-name: value}}
Expected values are written by hand from the scenario (fixed-damage and status moves, turn counts and the sheet,
where a random roll would otherwise decide a value) and compared with Encoder4.explain() of the encoded position:
    names   <own|opp>:<Species>.<field>              a Pokémon token field (Species as Showdown writes it)
            <own|opp>:<Species>.move[<moveid>].<field>  one of its moves
            field.<field>                             the field token (field.rules, field.turn, field.weather, ...)
            hist[<k>].<own|opp>.<a|b>.<field>, hist[<k>].<field>   k = 0 the last completed turn, 1 the one before
            fact[<group>|<own|opp>:<Species>|<own|opp>:<Species>|<moveid>].<field>   one fact row
            opt[<choice string>].<field>             one legal option's inputs
    values  categorical fields as their vocabulary key ('' for none, '<unknown>' for unknown, '<hidden>' for a
            hidden name); numbers as the encoded number (compared to 1e-6); flags as true / false.
The position comes from `node engine/tools/positions4.js scenario <file>`, which plays the script and prints one JSON
object {obs4, opts, meta}; facts are computed by the worker's fact path for the view side.
"""
from __future__ import annotations

import json
import math
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
POSITIONS = ROOT / "tests" / "phase4" / "positions"
TOOL = ROOT / "engine" / "tools" / "positions4.js"


def scenarios(folder: str) -> list[Path]:
    return sorted((POSITIONS / folder).glob("*.json"))


def read(path: Path) -> dict:
    return json.loads(path.read_text())


def position(path: Path) -> dict:
    r = subprocess.run(["node", str(TOOL), "scenario", str(path)], cwd=ROOT, capture_output=True, text=True,
                       timeout=300)
    if r.returncode != 0:
        raise RuntimeError(f"positions4.js failed on {path.name}: {r.stderr[-2000:]}")
    return json.loads(r.stdout)


def node_lines(*args, timeout=1800) -> list[dict]:
    """Run positions4.js with arguments and parse its JSON lines (sample, pairs, mirror)."""
    r = subprocess.run(["node", str(TOOL), *map(str, args)], cwd=ROOT, capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError(f"positions4.js {' '.join(map(str, args))} failed: {r.stderr[-2000:]}")
    return [json.loads(x) for x in r.stdout.splitlines() if x.strip()]


def same(a, b) -> bool:
    if isinstance(b, bool) or isinstance(a, bool):
        return bool(a) == bool(b) and isinstance(a, (bool, int)) and isinstance(b, (bool, int))
    if isinstance(b, (int, float)) and isinstance(a, (int, float)):
        return math.isfinite(a) and abs(a - b) <= 1e-6
    return a == b


def mismatches(path: Path, encoder) -> list[str]:
    sc = read(path)
    pos = position(path)
    enc = encoder.encode(pos["obs4"], pos["opts"])
    got = encoder.explain(enc)
    out = []
    for name, want in sc["expect"].items():
        if name not in got:
            out.append(f"{name}: not in the encoding")
        elif not same(got[name], want):
            out.append(f"{name}: got {got[name]!r}, expected {want!r}")
    return out
