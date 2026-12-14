"""Bridge frames, Python side (check 1.5). The same byte format as engine/src/protocol.js.

    header (12 bytes, big-endian, struct ">III"): magic 0x56455350 ('VESP') | body length | CRC32 of body
    body: UTF-8 JSON (one object per frame)

    encode(obj) -> bytes
    FrameDecoder().feed(data) -> list of decoded objects; handles frames split across reads and several
        frames in one read. A bad magic, an oversized body, a CRC mismatch or a body that is not JSON
        raises FrameError, after which the decoder is unusable (drop the connection).
"""
from __future__ import annotations

import json
import struct
import zlib

MAGIC = 0x56455350
HEADER = struct.Struct(">III")
HEADER_SIZE = HEADER.size  # 12
MAX_BODY = 64 * 1024 * 1024

_dumps = json.JSONEncoder(separators=(",", ":"), ensure_ascii=False).encode
_loads = json.loads


class FrameError(ValueError):
    """A frame failed its magic, length, CRC or JSON check."""


def encode(obj) -> bytes:
    body = _dumps(obj).encode("utf-8")
    if len(body) > MAX_BODY:
        raise FrameError(f"frame body too large: {len(body)} bytes")
    return HEADER.pack(MAGIC, len(body), zlib.crc32(body)) + body


class FrameDecoder:
    __slots__ = ("_buf", "_broken")

    def __init__(self) -> None:
        self._buf = bytearray()
        self._broken: FrameError | None = None

    def _fail(self, msg: str) -> None:
        self._broken = FrameError(msg)
        raise self._broken

    def feed(self, data: bytes) -> list:
        if self._broken is not None:
            raise self._broken
        buf = self._buf
        buf += data
        out = []
        off = 0
        n = len(buf)
        unpack = HEADER.unpack_from
        while n - off >= HEADER_SIZE:
            magic, length, crc = unpack(buf, off)
            if magic != MAGIC:
                self._fail(f"bad magic 0x{magic:08x} at byte {off}")
            if length > MAX_BODY:
                self._fail(f"frame body too large: {length} bytes")
            end = off + HEADER_SIZE + length
            if end > n:
                break
            body = bytes(buf[off + HEADER_SIZE:end])
            if zlib.crc32(body) != crc:
                self._fail(f"CRC mismatch in a {length}-byte frame")
            try:
                out.append(_loads(body))
            except ValueError as e:
                self._fail(f"frame body is not JSON: {e}")
            off = end
        if off:
            del buf[:off]
        return out
