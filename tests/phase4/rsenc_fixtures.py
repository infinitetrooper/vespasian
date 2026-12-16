"""Writes the Rust encoder's unit-test fixtures from the Python answer key (test machinery, not product code).

    uv run python -m tests.phase4.rsenc_fixtures            writes encoder/fixtures/{pyjson,floats,hides}.tsv
    uv run python -m tests.phase4.rsenc_fixtures --check    exit 1 if the committed files differ from a rebuild

The Rust tests (encoder/core/tests) read these plain tab-separated lines, so they never need the crate's own JSON
reader to read their expectations:
    pyjson.tsv   <JSON text as JavaScript's JSON.stringify writes it> TAB <Python json.dumps(json.loads(text),
                 sort_keys=True)> TAB <the kind tree: Python's type of every value, see _kinds>
    floats.tsv   <the double's 16 hex digits (IEEE bits)> TAB <Python repr(float)>
    hides.tsv    <game seed, decimal, any Python int in [-2^63, 2^64)> TAB <purpose> TAB <1 | 0 | ValueError>
The JSON texts are made by Node (JSON.stringify of JSON.parse), the same writer the worker uses for obs4 and opts4,
and include fact rows from a real scripted position (tests/phase4/positions/values), so the fact sort key is tested
on the kind of text the encoder reads. Everything is seeded; a rebuild gives the same bytes.
"""
from __future__ import annotations

import json
import math
import random
import struct
import subprocess
import sys
from pathlib import Path

from vespasian.encoder import names

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "encoder" / "fixtures"
SEED = 428001
SCENARIO = ROOT / "tests" / "phase4" / "positions" / "values"


def _kinds(v) -> str:
    """A compact tree of Python types: i int, f float, b bool, n None, s str, [..] list, {k:..} dict (key order)."""
    if isinstance(v, bool):
        return "b"
    if isinstance(v, int):
        return "i"
    if isinstance(v, float):
        return "f"
    if v is None:
        return "n"
    if isinstance(v, str):
        return "s"
    if isinstance(v, list):
        return "[" + ",".join(_kinds(x) for x in v) + "]"
    return "{" + ",".join(f"{json.dumps(k)}:{_kinds(x)}" for k, x in v.items()) + "}"


def _rand_double(rng: random.Random) -> float:
    while True:
        x = struct.unpack("<d", rng.getrandbits(64).to_bytes(8, "little"))[0]
        if math.isfinite(x):
            return x


def _floats(rng: random.Random) -> list[float]:
    edge = [0.0, -0.0, 0.1, 0.2, 0.3, 1.0, -1.0, 1.5, 100.0, 1e-4, 1e-5, 1e-7, 1.5e-7, 9.999999999999999e-5,
            1e15, 1e16, 1.2345e16, 9007199254740993.0, 1e21, 1e22, 1e100, 5e-324, 2.2250738585072014e-308,
            1.7976931348623157e308, 0.30000000000000004, 1 / 3, 2 / 3, 123456789.123, 0.000123, 4.0, 0.5,
            0.0625, 37.5, 99.9, 12.5, 6.25]
    out = edge + [-x for x in edge if x]
    out += [_rand_double(rng) for _ in range(3000)]
    out += [rng.uniform(0, 1) for _ in range(2000)] + [rng.uniform(0, 400) for _ in range(1000)]
    out += [round(rng.uniform(0, 100), rng.randint(0, 6)) for _ in range(1000)]
    out += [rng.randint(0, 1000) / rng.randint(1, 1000) for _ in range(1000)]
    return out


def _value(rng: random.Random, depth: int = 0):
    r = rng.random()
    if depth > 3 or r < 0.45:
        return rng.choice([
            lambda: rng.randint(-10**6, 10**6), lambda: rng.uniform(-1000, 1000), lambda: rng.random() / 10**rng.randint(0, 12),
            lambda: rng.choice([True, False, None]), lambda: rng.choice(["", "a", "dragonclaw", "é", "a\"b", "\\",
                                                                         "été", "\U0001f600", "\t\n", "x/y"]),
            lambda: float(rng.randint(0, 50)), lambda: 10.0 ** rng.randint(-10, 25),
        ])()
    if r < 0.7:
        return [_value(rng, depth + 1) for _ in range(rng.randint(0, 4))]
    keys = rng.sample(["lo", "hi", "kind", "prob", "certainKO", "a", "B", "z", "_", "é", "range", "faster", "10", "2"],
                      rng.randint(0, 5))
    return {k: _value(rng, depth + 1) for k in keys}


def _fact_rows() -> list[dict]:
    """Fact rows (without attacker, target, whatIf: the sort key's dict) from a few real scripted positions."""
    files = sorted(SCENARIO.glob("*.json"))[:3]
    rows = []
    for f in files:
        p = subprocess.run(["node", "engine/tools/positions4.js", "scenario", str(f)], cwd=ROOT, capture_output=True,
                           text=True, check=True)
        facts = json.loads(p.stdout)["obs4"].get("facts") or {}
        fields = facts.get("fields")
        for lst in (facts.get("groups") or {}).values():
            for r in lst or []:
                d = r if isinstance(r, dict) else dict(zip(fields, r))
                rows.append({k: v for k, v in d.items() if k not in ("attacker", "target", "whatIf")})
    return rows


def _js_texts(objs: list) -> list[str]:
    """Each object written by Node: JSON.stringify(JSON.parse(python text))."""
    src = "\n".join(json.dumps(o, ensure_ascii=False) for o in objs) + "\n"
    code = ("const lines=require('fs').readFileSync(0,'utf8').split('\\n').filter(Boolean);"
            "process.stdout.write(lines.map(l=>JSON.stringify(JSON.parse(l))).join('\\n')+'\\n');")
    p = subprocess.run(["node", "-e", code], input=src, capture_output=True, text=True, check=True)
    out = p.stdout.rstrip("\n").split("\n")
    assert len(out) == len(objs)
    return out


def _seeds(rng: random.Random) -> list[int]:
    s = [0, 1, 2, 3, 2**31 - 1, 2**31, 2**32 - 1, 2**32, 2**53, 2**53 + 1, 2**63 - 1, 2**63, 2**64 - 1, -1, -2,
         -(2**31), -(2**63)]
    s += list(range(240000, 241000))  # test_names.py's own seeds
    s += [rng.getrandbits(32) for _ in range(4000)] + [rng.getrandbits(64) for _ in range(2000)]
    s += [rng.randint(-(2**63), -1) for _ in range(500)]
    return s


def build() -> dict[str, str]:
    rng = random.Random(SEED)
    objs = [_value(rng) for _ in range(1500)] + _fact_rows()
    texts = _js_texts(objs)
    pyjson = []
    for t in texts:
        v = json.loads(t)
        pyjson.append(f"{t}\t{json.dumps(v, sort_keys=True)}\t{_kinds(v)}")
    floats = [f"{struct.unpack('<Q', struct.pack('<d', x))[0]:016x}\t{x!r}" for x in _floats(rng)]
    hides = []
    for s in _seeds(rng):
        for purpose in ("training", "evaluation", "other"):
            try:
                r = "1" if names.hides_names(s, purpose) else "0"
            except ValueError:
                r = "ValueError"
            hides.append(f"{s}\t{purpose}\t{r}")
    return {"pyjson.tsv": "\n".join(pyjson) + "\n", "floats.tsv": "\n".join(floats) + "\n",
            "hides.tsv": "\n".join(hides) + "\n"}


def main(argv: list[str]) -> int:
    files = build()
    if argv[1:] == ["--check"]:
        bad = [n for n, body in files.items() if not (OUT / n).exists() or (OUT / n).read_text() != body]
        print("fixtures up to date" if not bad else f"fixtures differ: {bad}")
        return 1 if bad else 0
    OUT.mkdir(parents=True, exist_ok=True)
    for n, body in files.items():
        (OUT / n).write_text(body)
        print(f"wrote {OUT / n} ({body.count(chr(10))} lines)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
