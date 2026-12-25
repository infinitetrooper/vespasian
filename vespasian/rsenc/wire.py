"""Decodes the Rust encoder's wire block into the arrays Encoder4 gives (design: docs/verification/phase-4.md,
"Rust encoder", "Wire format"). The bridge's decode step: Python does no encoding.

    decode(block: bytes) -> Arrays          a dict {tensor name: numpy array} with exactly Encoder4's tensors (masks
                                            included), dtypes (int64, float32, bool) and shapes; .hidden (names hidden)
                                            and .dropped_illusion (facts left out, Illusion). Refuses (WireError) a
                                            block with another magic, wire version, schema version or schema id, or
                                            whose length does not match its counts.
    check(block) -> tuple                   refuses what decode refuses, with the same words, without making the arrays:
                                            (names hidden, facts left out, (rows of slot a, slot b, preview, facts,
                                            joint), moves per token)
    offset(name, rows) -> int               where tensor `name` starts in a block with these row counts (check's order);
                                            offset(None, rows) = the block's length
    expected() -> dict                      {"schema_sha256", "schema_version", "wire_version"}: what a worker's
                                            encoder must report in its hello frame (the bridge refuses any other);
                                            raises WireError if schema.json is stale (schema.load() != schema.build())

Block layout (little-endian): 'V4EN' | u16 wire version | u16 schema version | 8 bytes: sha256(schema.json)[:8] |
u8 flags (bit 0 names hidden) | u8 rows of slot a's options | u8 rows of slot b's | u8 preview rows | u16 fact rows |
u16 joint rows | u16 facts left out (Illusion) | 12 x u8 moves per token | u16 0 | then every tensor in sorted-name
order, masks left out (each mask is its rows' prefix, from the counts): categorical (int64) tensors as u16, number
tensors as f32, padded tensors (fact_*, joint, preview_opt, sopt_* per field slot) only their used rows.
"""
from __future__ import annotations

import hashlib
import struct
from functools import lru_cache

import numpy as np

WIRE_VERSION = 1
MAGIC = b"V4EN"
HEADER_LEN = 40
_HEAD = struct.Struct("<4sHH8sBBBBHHH12sH")
PADDED = {"fact_cat": "facts", "fact_num": "facts", "joint": "joint", "preview_opt": "preview"}
SLOT_PADDED = ("sopt_cat", "sopt_num")


class WireError(ValueError):
    """A block this decoder must not read: wrong magic, version, schema id, or length."""


class Arrays(dict):
    """{tensor name: numpy array}; .hidden, .dropped_illusion, .counts"""

    hidden: bool
    dropped_illusion: int
    counts: dict


@lru_cache(maxsize=1)
def _plan():
    from vespasian.encoder import schema

    body = schema.SCHEMA_PATH.read_bytes()
    sch = schema.load()
    tensors = sch["tensors"]
    order = []
    for name in sorted(tensors):
        t = tensors[name]
        if t.get("mask"):
            continue
        shape = tuple(t["shape"])
        order.append((name, t["dtype"], shape))
    masks = {name: tuple(t["shape"]) for name, t in tensors.items() if t.get("mask")}
    c = sch["constants"]
    return {"schema_id": hashlib.sha256(body).digest()[:8], "schema_sha256": hashlib.sha256(body).hexdigest(),
            "schema_version": int(sch["schema_version"]), "order": order, "masks": masks,
            # how many numbers one row of a tensor holds (a slot-padded one's rows are the options, not the slots)
            "width": {name: int(np.prod(shape[2 if name in SLOT_PADDED else 1:])) for name, _, shape in order},
            "limits": {"tokens": c["tokens"], "moves": c["moves"], "facts": c["facts"], "slot": c["slot_options"],
                       "joint": c["joint_options"], "preview": c["preview_options"]}}


def expected() -> dict:
    from vespasian.encoder import schema

    if schema.load() != schema.build():
        raise WireError("vespasian/encoder/schema.json is stale: run python -m vespasian.encoder.schema --write")
    p = _plan()
    return {"schema_sha256": p["schema_sha256"], "schema_version": schema.SCHEMA_VERSION, "wire_version": WIRE_VERSION}


def _header(buf, p: dict) -> tuple:
    """The header's fields after the schema id, or WireError. decode and check share it, so a new check here holds for
    both (model5/fastbatch.py has its own, for many blocks at a time)."""
    if len(buf) < HEADER_LEN:
        raise WireError(f"block of {len(buf)} bytes, shorter than the header")
    magic, wv, sv, sid, flags, na, nb, npv, nf, nj, dropped, moves, zero = _HEAD.unpack_from(buf, 0)
    if magic != MAGIC:
        raise WireError(f"magic {magic!r}, not {MAGIC!r}")
    if wv != WIRE_VERSION:
        raise WireError(f"wire version {wv}, not {WIRE_VERSION}")
    if sv != p["schema_version"]:
        raise WireError(f"schema version {sv}, not {p['schema_version']}")
    if sid != p["schema_id"]:
        raise WireError("the block was written for another schema.json")
    lim = p["limits"]
    if (na > lim["slot"] or nb > lim["slot"] or npv > lim["preview"] or nf > lim["facts"] or nj > lim["joint"]
            or any(m > lim["moves"] for m in moves) or zero != 0 or flags & ~1):
        raise WireError(f"counts out of range: {counts_of((na, nb, npv, nf, nj), moves)}")
    return flags, na, nb, npv, nf, nj, dropped, moves


def counts_of(rows, moves) -> dict:
    """Arrays.counts from check's row counts and moves."""
    na, nb, npv, nf, nj = rows
    return {"slot": (na, nb), "preview": npv, "facts": nf, "joint": nj, "moves": tuple(moves)}


@lru_cache(maxsize=None)
def _line(name) -> tuple:
    """(bytes before tensor `name` whatever the counts, and per slot option, preview, fact and joint row)."""
    p = _plan()
    fixed, per = HEADER_LEN, {"slot": 0, "preview": 0, "facts": 0, "joint": 0}
    for t, dtype, shape in p["order"]:
        if t == name:
            break
        b = p["width"][t] * (2 if dtype == "int64" else 4)
        if t in SLOT_PADDED:
            per["slot"] += b
        elif t in PADDED:
            per[PADDED[t]] += b
        else:
            fixed += b * shape[0]
    return fixed, per["slot"], per["preview"], per["facts"], per["joint"]


def offset(name, rows) -> int:
    na, nb, npv, nf, nj = rows
    fixed, s, v, f, j = _line(name)
    return fixed + s * (na + nb) + v * npv + f * nf + j * nj


def check(block) -> tuple:
    buf = memoryview(block)
    flags, na, nb, npv, nf, nj, dropped, moves = _header(buf, _plan())
    rows = (na, nb, npv, nf, nj)
    size = offset(None, rows)
    if len(buf) < size:
        raise WireError("block shorter than its counts")
    if len(buf) > size:
        raise WireError(f"block of {len(buf)} bytes, its counts give {size}")
    return bool(flags & 1), dropped, rows, moves


def decode(block) -> Arrays:
    p = _plan()
    buf = memoryview(block)
    flags, na, nb, npv, nf, nj, dropped, moves = _header(buf, p)
    out = Arrays()
    off = HEADER_LEN
    for name, dtype, shape in p["order"]:
        cat = dtype == "int64"
        size = 2 if cat else 4
        code = "<u2" if cat else "<f4"
        arr = np.zeros(shape, dtype=np.int64 if cat else np.float32)
        if name in SLOT_PADDED:
            w = shape[2]
            for slot, n in enumerate((na, nb)):
                k = n * w
                if off + k * size > len(buf):
                    raise WireError("block shorter than its counts")
                arr[slot, :n] = np.frombuffer(buf, code, k, off).reshape(n, w)
                off += k * size
        else:
            rows = {"facts": nf, "joint": nj, "preview": npv}.get(PADDED.get(name))
            if rows is None:
                k = arr.size
                if off + k * size > len(buf):
                    raise WireError("block shorter than its counts")
                arr[...] = np.frombuffer(buf, code, k, off).reshape(shape)
            else:
                w = p["width"][name]
                k = rows * w
                if off + k * size > len(buf):
                    raise WireError("block shorter than its counts")
                arr[:rows] = np.frombuffer(buf, code, k, off).reshape((rows,) + shape[1:])
            off += k * size
        out[name] = arr
    if off != len(buf):
        raise WireError(f"block of {len(buf)} bytes, its counts give {off}")
    masks = p["masks"]
    mm = np.zeros(masks["move_mask"], dtype=bool)
    for k, n in enumerate(moves):
        mm[k, :n] = True
    out["move_mask"] = mm
    fm = np.zeros(masks["fact_mask"], dtype=bool)
    fm[:nf] = True
    out["fact_mask"] = fm
    sm = np.zeros(masks["sopt_mask"], dtype=bool)
    sm[0, :na] = True
    sm[1, :nb] = True
    out["sopt_mask"] = sm
    jm = np.zeros(masks["joint_mask"], dtype=bool)
    jm[:nj] = True
    out["joint_mask"] = jm
    pm = np.zeros(masks["preview_mask"], dtype=bool)
    pm[:npv] = True
    out["preview_mask"] = pm
    out.hidden = bool(flags & 1)
    out.dropped_illusion = int(dropped)
    out.counts = counts_of((na, nb, npv, nf, nj), moves)
    return out
