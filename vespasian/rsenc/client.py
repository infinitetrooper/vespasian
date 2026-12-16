"""Test machinery (not product code): positions through the Rust path, compared with the Python answer key.

    info(root=None) -> dict                         engine/tools/encoder_rs.js info; RustEncoderUnavailable if the
                                                    encoder refuses to load (missing add-on, stale build, bad tables)
    load_refusal(root) -> str                       the reason the encoder refuses to load from `root` ('' if it loads)
    filter_rows(rows, hide=False) -> rows           every {obs4, opts} in the rows (or their a/b/p1/p2) gains rs or
                                                    rs_error
    scenario_rows(dirs) -> rows                     every scripted scenario of the folders, played and encoded
    hides(seeds) -> {seed: (training, evaluation)}  the Rust per-game name-hiding draws
    arrays(obj) -> dict of numpy arrays             obj's Rust block decoded with vespasian.rsenc.wire (what the bridge
                                                    does)
    header_diffs(py, rs, hidden) -> [diff]          the block header's names-hidden flag and dropped-Illusion count
                                                    against the answer key's
    compare_block(py, rs, schema, hidden) -> (differing bytes, differing header fields, diffs)   both of the above
    compare(py, rs, schema) -> (differing_bytes, [diff, ...])   every tensor and mask of Encoder4's position `py` against
                                                    the decoded Rust arrays `rs`: names, dtype, shape and bytes; each diff
                                                    names the tensor, the index and the schema field
"""
from __future__ import annotations

import base64
import json
import subprocess
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / "engine" / "tools" / "encoder_rs.js"


class RustEncoderUnavailable(RuntimeError):
    pass


def _run(args: list, stdin: str | None = None, timeout: float = 1800) -> str:
    p = subprocess.run(["node", str(TOOL), *map(str, args)], cwd=ROOT, input=stdin, capture_output=True, text=True,
                       timeout=timeout)
    if p.returncode == 2:
        raise RustEncoderUnavailable(p.stderr.strip()[-2000:])
    if p.returncode != 0:
        raise RuntimeError(f"encoder_rs.js {' '.join(map(str, args))} failed: {p.stderr[-2000:]}")
    return p.stdout


def info(root=None) -> dict:
    return json.loads(_run(["info", *(["--root", str(root)] if root else [])]))


def load_refusal(root) -> str:
    try:
        info(root)
    except RustEncoderUnavailable as e:
        return str(e)
    return ""


def filter_rows(rows: list[dict], hide: bool = False) -> list[dict]:
    text = "".join(json.dumps(r) + "\n" for r in rows)
    out = _run(["filter", *(["--hide"] if hide else [])], stdin=text)
    return [json.loads(x) for x in out.splitlines() if x.strip()]


def scenario_rows(dirs) -> list[dict]:
    out = _run(["scenarios", *map(str, dirs)])
    return [json.loads(x) for x in out.splitlines() if x.strip()]


def hides(seeds) -> dict:
    out = _run(["hides"], stdin="".join(f"{s}\n" for s in seeds))
    res = {}
    for line in out.splitlines():
        s, t, e = line.split("\t")
        res[int(s)] = (t == "1", e == "1")
    return res


def arrays(obj: dict):
    from vespasian.rsenc import wire

    if "rs" not in obj:
        raise RuntimeError(f"the Rust encoder refused the position: {obj.get('rs_error')}")
    return wire.decode(base64.b64decode(obj["rs"]))


def _field_names(schema: dict) -> dict:
    out: dict = {}
    for f in schema["fields"]:
        out.setdefault(f["tensor"], {})[f["column"]] = f["name"]
    return out


def compare(py, rs, schema: dict, limit: int = 5) -> tuple[int, list[dict]]:
    """Byte comparison of every schema tensor (masks included)."""
    names = _field_names(schema)
    total = 0
    diffs: list[dict] = []
    want = set(schema["tensors"])
    for extra in sorted(set(rs) - want):
        diffs.append({"tensor": extra, "problem": "not a schema tensor"})
        total += 1
    for t in sorted(want):
        spec = schema["tensors"][t]
        a = np.asarray(py[t]) if t in py else None
        b = np.asarray(rs[t]) if t in rs else None
        if a is None or b is None:
            diffs.append({"tensor": t, "problem": f"missing on the {'Python' if a is None else 'Rust'} side"})
            total += 1
            continue
        if a.dtype != b.dtype or a.shape != b.shape or str(a.dtype) != spec["dtype"]:
            diffs.append({"tensor": t, "problem": f"Python {a.dtype}{a.shape}, Rust {b.dtype}{b.shape}"})
            total += max(a.nbytes, b.nbytes)
            continue
        ab, bb = np.frombuffer(a.tobytes(), np.uint8), np.frombuffer(b.tobytes(), np.uint8)
        n = int((ab != bb).sum())
        if not n:
            continue
        total += n
        idx = np.argwhere(a.view(np.uint8).reshape(a.shape + (-1,)) != b.view(np.uint8).reshape(b.shape + (-1,)))
        seen = set()
        for row in idx:
            where = tuple(int(x) for x in row[:-1])
            if where in seen:
                continue
            seen.add(where)
            if len(diffs) >= limit:
                break
            field = None if spec.get("mask") else names.get(t, {}).get(where[-1] if where else 0)
            diffs.append({"tensor": t, "index": list(where), "field": field,
                          "python": a[where].item(), "rust": b[where].item()})
    return total, diffs


def header_diffs(py, rs, hidden: bool) -> list[dict]:
    """The wire block's header fields that are not tensors, against what the answer key used and found: the names-hidden
    flag (the game's draw, which Encoder4 was given as hide_names) and the number of fact rows left out for Illusion
    (Encoder4's pos.meta['facts_dropped_illusion']). [] when both agree."""
    out = []
    if bool(rs.hidden) != bool(hidden):
        out.append({"header": "hidden", "python": bool(hidden), "rust": bool(rs.hidden)})
    want = int((getattr(py, "meta", None) or {}).get("facts_dropped_illusion", 0))
    if int(rs.dropped_illusion) != want:
        out.append({"header": "dropped_illusion", "python": want, "rust": int(rs.dropped_illusion)})
    return out


def compare_block(py, rs, schema: dict, hidden: bool, limit: int = 5) -> tuple[int, int, list[dict]]:
    """compare() plus header_diffs(): -> (differing tensor bytes, differing header fields, diffs)."""
    n, diffs = compare(py, rs, schema, limit)
    head = header_diffs(py, rs, hidden)
    return n, len(head), head + diffs
