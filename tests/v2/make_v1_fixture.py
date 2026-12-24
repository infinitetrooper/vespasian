"""The frozen V1 open-sheet fixture: what V1's encoder makes of 5,000 decisions, made before V2 changes the encoder.

    python -m tests.v2.make_v1_fixture [--out FILE]      write the fixture (tests/v2/fixtures/v1-open-blocks.json.gz)
    python -m tests.v2.make_v1_fixture --check [--python] play the same games again and compare with the stored
                                                         fixture: the Rust encoder and, with --python, the Python one

The file is gzip JSON (sorted keys, mtime 0): {"format", "source": {seed, builds, table and schema hashes},
"games": [{"seed", "hidden", "positions"}], "positions": [sha256]}. positions[i] is the sha256 of position i's wire block
after its 40-byte header. The header is left out because it names the schema version, which V2 raises while the bytes
after it must stay the same. A change to the games themselves (engine, V1's team generator, calculator) also changes
hashes; `compare` therefore says which games differ and whether their list of decisions still lines up.

    stream(positions, seed, rows=False) -> iterator of the lines of tests/v2/v1_fixture.js, the summary last
    python_body(arrays) -> bytes        a position encoded by vespasian.encoder.Encoder4, laid out as the block's body
    make(positions, seed) -> dict       dump(fixture) -> bytes       load(path) -> dict
    compare(fixture, positions=None, python=False) -> {"compared", "rust_differ", "python_differ", "games_differ"}
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests" / "v2" / "fixtures" / "v1-open-blocks.json.gz"
FORMAT = "vespasian-v1-open-blocks/1"
POSITIONS = 5000
SEED = 20261224
BUCKETS = ROOT / "data" / "bucket-table.json.gz"


def stream(positions: int, seed: int, rows: bool = False):
    argv = ["node", str(ROOT / "tests" / "v2" / "v1_fixture.js"), "--positions", str(positions), "--seed", str(seed)]
    p = subprocess.Popen(argv + (["--rows"] if rows else []), cwd=ROOT, stdout=subprocess.PIPE, text=True)
    summary = False
    try:
        for line in p.stdout:
            obj = json.loads(line)
            summary = "summary" in obj
            yield obj
    finally:
        p.stdout.close()
        code = p.wait()
    if code != 0 or not summary:
        raise RuntimeError(f"v1_fixture.js ended with exit code {code}{'' if summary else ' and no summary'}")


def python_body(arrays) -> bytes:
    """The bytes after the header, written from the Python encoder's arrays by the layout in vespasian/rsenc/wire.py."""
    from vespasian.encoder import schema

    tensors = schema.load()["tensors"]
    out = []
    for name in sorted(tensors):
        if tensors[name].get("mask"):
            continue
        a = np.asarray(arrays[name])
        if name in ("sopt_cat", "sopt_num"):
            a = np.concatenate([a[s, : int(arrays["sopt_mask"][s].sum())].reshape(-1) for s in range(2)])
        else:
            mask = {"fact_cat": "fact_mask", "fact_num": "fact_mask", "joint": "joint_mask",
                    "preview_opt": "preview_mask"}.get(name)
            if mask:
                a = a[: int(arrays[mask].sum())]
        out.append(a.astype("<u2" if tensors[name]["dtype"] == "int64" else "<f4").tobytes())
    return b"".join(out)


def make(positions: int = POSITIONS, seed: int = SEED) -> dict:
    from vespasian.rsenc import wire

    games, hashes, summary = [], [], None
    for r in stream(positions, seed):
        if "summary" in r:
            summary = r["summary"]
            continue
        if r["game"] == len(games):
            games.append({"seed": r["gameSeed"], "hidden": r["hidden"], "positions": 0})
        games[r["game"]]["positions"] += 1
        hashes.append(r["sha256"])
    if summary["header_len"] != wire.HEADER_LEN:
        raise RuntimeError(f"the block header is {wire.HEADER_LEN} bytes, v1_fixture.js leaves out {summary['header_len']}")
    enc = summary["encoder"]
    return {"format": FORMAT,
            "source": {"seed": seed, "rules": "open", "teams": "V1's generator", "bots": "random",
                       "names": "hidden by the training draw", "header_len": summary["header_len"],
                       "bucket_table_sha256": hashlib.sha256(BUCKETS.read_bytes()).hexdigest(),
                       "schema_version": enc["schemaVersion"], "schema_sha256": enc["schemaSha256"],
                       "wire_version": enc["wireVersion"], "dictionary_sha256": enc["dictionarySha256"],
                       "encoder_build": enc["buildHash"], "calculator_build": summary["calculator_build"],
                       "format_id": summary["format_id"], "showdown_commit": summary["showdown_commit"]},
            "games": games, "positions": hashes}


def dump(fixture: dict) -> bytes:
    return gzip.compress((json.dumps(fixture, sort_keys=True, indent=0) + "\n").encode(), 9, mtime=0)


def load(path=FIXTURE) -> dict:
    f = json.loads(gzip.decompress(Path(path).read_bytes()))
    if f.get("format") != FORMAT:
        raise ValueError(f"{path}: format {f.get('format')!r}, not {FORMAT!r}")
    return f


def compare(fixture: dict, positions: int | None = None, python: bool = False) -> dict:
    """Plays the fixture's first `positions` decisions again. games_differ: {game: "hashes" | "decisions"}, the second
    when the game itself (its seed) is another one, so that a change in the engine is not read as one in the encoder."""
    n = positions or len(fixture["positions"])
    want = fixture["positions"][:n]
    if len(want) != n:
        raise ValueError(f"the fixture has {len(want)} positions, not {n}")
    owner = [k for k, g in enumerate(fixture["games"]) for _ in range(g["positions"])]
    enc = None
    if python:
        from vespasian.encoder import Encoder4

        enc = Encoder4()
    out = {"compared": 0, "rust_differ": [], "python_differ": [], "games_differ": {}}
    for i, r in enumerate(x for x in stream(n, fixture["source"]["seed"], rows=python) if "summary" not in x):
        out["compared"] += 1
        if r["game"] != owner[i] or r["gameSeed"] != fixture["games"][owner[i]]["seed"]:
            out["games_differ"][owner[i]] = "decisions"
        if r["sha256"] != want[i]:
            out["rust_differ"].append(i)
            out["games_differ"].setdefault(owner[i], "hashes")
        if python:
            obs4 = json.loads(r["obs4"])
            obs4["facts"] = json.loads(r["facts"])
            body = python_body(enc.encode(obs4, json.loads(r["opts"]), hide_names=r["hidden"]))
            if hashlib.sha256(body).hexdigest() != want[i]:
                out["python_differ"].append(i)
                out["games_differ"].setdefault(owner[i], "hashes")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=FIXTURE)
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--python", action="store_true")
    a = ap.parse_args(argv)
    if a.check:
        r = compare(load(a.out), python=a.python)
        print(json.dumps({**r, "rust_differ": len(r["rust_differ"]), "python_differ": len(r["python_differ"])}))
        return 1 if r["rust_differ"] or r["python_differ"] or r["games_differ"] else 0
    data = dump(make())
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_bytes(data)
    print(f"{a.out}: {len(load(a.out)['positions'])} positions, {len(data):,} bytes, sha256 {hashlib.sha256(data).hexdigest()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
