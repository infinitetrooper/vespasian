"""Bridge frames, Python side, and the same bytes as Node's engine/src/protocol.js (check 1.5).

Contract (vespasian/bridge/protocol.py):
    MAGIC = 0x56455350; header = struct ">III" (magic, body length, CRC32 of body); body = UTF-8 JSON.
    encode(obj) -> bytes; FrameDecoder().feed(data: bytes) -> list[obj]; FrameError on bad magic or CRC.
"""
from __future__ import annotations

import json
import subprocess
import zlib

import pytest

MSGS = [{"t": "decide", "g": "g1", "s": "p1", "q": 1, "actions": ["team 1234"]}, {"t": "act", "a": 0}, {"u": "é✓"}]


def test_round_trip_split_and_merged():
    from vespasian.bridge.protocol import MAGIC, FrameDecoder, encode

    data = b"".join(encode(m) for m in MSGS)
    assert int.from_bytes(data[:4], "big") == MAGIC == 0x56455350
    body_len = int.from_bytes(data[4:8], "big")
    assert int.from_bytes(data[8:12], "big") == zlib.crc32(data[12:12 + body_len])
    dec = FrameDecoder()
    out = []
    for i in range(0, len(data), 5):
        out += dec.feed(data[i:i + 5])
    assert out == MSGS
    assert FrameDecoder().feed(data) == MSGS


def test_corruption_detected():
    from vespasian.bridge.protocol import FrameDecoder, FrameError, encode

    f = bytearray(encode({"a": 1}))
    f[-2] ^= 0xFF
    with pytest.raises(FrameError):
        FrameDecoder().feed(bytes(f))


def test_python_and_node_frames_are_identical(root):
    from vespasian.bridge.protocol import FrameDecoder, encode

    js = (
        "const p=require('./engine/src/protocol');"
        "const msgs=JSON.parse(process.argv[1]);"
        "process.stdout.write(Buffer.concat(msgs.map(p.encode)).toString('hex'));"
    )
    out = subprocess.run(["node", "-e", js, json.dumps(MSGS)], cwd=root, capture_output=True, text=True, check=True)
    node_bytes = bytes.fromhex(out.stdout)
    assert FrameDecoder().feed(node_bytes) == MSGS
    js2 = (
        "const p=require('./engine/src/protocol');"
        "const d=new p.FrameDecoder();"
        "process.stdout.write(JSON.stringify(d.push(Buffer.from(process.argv[1],'hex'))));"
    )
    py_bytes = b"".join(encode(m) for m in MSGS)
    out2 = subprocess.run(["node", "-e", js2, py_bytes.hex()], cwd=root, capture_output=True, text=True, check=True)
    assert json.loads(out2.stdout) == MSGS
