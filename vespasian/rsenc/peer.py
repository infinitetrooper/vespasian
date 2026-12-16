"""The Python half of check 4.28a's identity harness (engine/tools/encoder_identity.js; test machinery, not product
code). Reads records on stdin, answers on stdout (the protocol is described in encoder_identity.js):

    COMPARE   parse the same obs4, opts and facts texts the Rust encoder got (facts put into obs4 as the bridge did),
              encode with vespasian.encoder.Encoder4 (the answer key; hide_names as the game drew), decode the Rust
              block with vespasian.rsenc.wire, and compare every tensor and mask byte for byte and the block header's
              names-hidden flag and dropped-Illusion count (vespasian.rsenc.client.compare_block); reply RESULT
              (header_mismatches counts the header fields that differ; any one makes the position differ)
    SHUFFLE   vespasian.encoder.shuffle_position(obs4 with its facts, opts, seed); reply SHUFFLED with the reordered
              position as JSON text (both encoders then encode exactly that text)
    END       reply SUMMARY and exit 0

    python -m vespasian.rsenc.peer
"""
from __future__ import annotations

import json
import struct
import sys
import time

COMPARE, SHUFFLE, SHUFFLED, RESULT, SUMMARY, END = 1, 2, 3, 4, 8, 9


def _read_exact(f, n: int) -> bytes:
    out = bytearray()
    while len(out) < n:
        chunk = f.read(n - len(out))
        if not chunk:
            raise EOFError("stdin closed inside a record")
        out += chunk
    return bytes(out)


def _record(f):
    head = f.read(4)
    if not head:
        return None
    if len(head) < 4:
        head += _read_exact(f, 4 - len(head))
    (n,) = struct.unpack(">I", head)
    body = _read_exact(f, n)
    kind = body[0]
    fields, off = [], 1
    while off < len(body):
        (ln,) = struct.unpack_from(">I", body, off)
        fields.append(body[off + 4: off + 4 + ln])
        off += 4 + ln
    return kind, fields


def _write(out, kind: int, fields: list) -> None:
    parts = [bytes([kind])]
    for x in fields:
        b = x if isinstance(x, bytes) else str(x).encode("utf-8")
        parts += [struct.pack(">I", len(b)), b]
    body = b"".join(parts)
    out.write(struct.pack(">I", len(body)) + body)
    out.flush()


def _position(obs_text: bytes, opts_text: bytes, facts_text: bytes):
    obs4 = json.loads(obs_text)
    opts = json.loads(opts_text)
    if facts_text:
        obs4["facts"] = json.loads(facts_text)
    return obs4, opts


def main() -> int:
    from vespasian.encoder import Encoder4, schema as schema_mod, shuffle_position
    from vespasian.rsenc import client, wire

    enc = Encoder4()
    schema = schema_mod.build()
    stdin, stdout = sys.stdin.buffer, sys.stdout.buffer
    s = {"compared": 0, "differing_positions": 0, "differing_bytes": 0, "header_mismatches": 0, "py_errors": 0,
         "rs_errors": 0, "shuffled": 0, "python_ns": 0, "dropped_illusion": 0}
    while True:
        rec = _record(stdin)
        if rec is None or rec[0] == END:
            _write(stdout, SUMMARY, [json.dumps(s)])
            return 0
        kind, f = rec
        rid = f[0].decode()
        if kind == SHUFFLE:
            obs4, opts = _position(f[2], f[3], f[4])
            o2, p2 = shuffle_position(obs4, opts, int(f[1].decode()))
            s["shuffled"] += 1
            _write(stdout, SHUFFLED, [rid, json.dumps(o2), json.dumps(p2)])
            continue
        if kind != COMPARE:
            raise ValueError(f"peer: unknown record type {kind}")
        flags = int(f[1].decode())
        hidden, rs_refused = bool(flags & 1), bool(flags & 2)
        res = {"differing_bytes": 0, "header_mismatches": 0, "diffs": [], "py_error": None, "rs_error": None,
               "python_ns": 0, "dropped_illusion": 0}
        py = None
        try:
            obs4, opts = _position(f[2], f[3], f[4])
            t = time.perf_counter_ns()
            py = enc.encode(obs4, opts, hide_names=hidden)
            res["python_ns"] = time.perf_counter_ns() - t
        except Exception as e:  # the answer key refused: Rust must refuse too
            res["py_error"] = f"{type(e).__name__}: {e}"
        rs = None
        if rs_refused:
            res["rs_error"] = f[5].decode("utf-8", "replace")
        else:
            try:
                rs = wire.decode(f[5])
            except Exception as e:
                res["rs_error"] = f"wire: {type(e).__name__}: {e}"
        if py is not None and rs is not None:
            n, nh, diffs = client.compare_block(py, rs, schema, hidden)
            res["differing_bytes"], res["header_mismatches"], res["diffs"] = n, nh, diffs
            res["dropped_illusion"] = int(rs.dropped_illusion)
        s["compared"] += 1
        s["python_ns"] += res["python_ns"]
        s["py_errors"] += res["py_error"] is not None
        s["rs_errors"] += res["rs_error"] is not None
        s["header_mismatches"] += res["header_mismatches"]
        s["dropped_illusion"] += res["dropped_illusion"]
        if res["differing_bytes"] or res["header_mismatches"] or (res["py_error"] is None) != (res["rs_error"] is None):
            s["differing_positions"] += 1
            s["differing_bytes"] += res["differing_bytes"]
        _write(stdout, RESULT, [rid, json.dumps(res, default=str)])


if __name__ == "__main__":
    sys.exit(main())
