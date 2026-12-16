"""Bridge frames, Python side (check 1.5). The same byte format as engine/src/protocol.js.

    header (12 bytes, big-endian, struct ">III"): magic 0x56455350 ('VESP') | body length | CRC32 of body
    body: UTF-8 JSON (one object per frame)
    A 'VESB' frame (magic 0x56455342: the Rust encoder's arrays, docs/verification/phase-4.md "Rust encoder") has the
    same header; its body is u32 big-endian head length | UTF-8 JSON head | the wire block. The CRC covers the body.

    encode(obj) -> bytes
    encode_with_block(head, block) -> bytes   a 'VESB' frame
    FrameDecoder().feed(data) -> list of decoded objects; handles frames split across reads and several
        frames in one read. A VESB frame decodes to its head with m["enc"] = the block (bytes). A bad magic, an oversized body, a CRC mismatch or a body that is not JSON
        raises FrameError, after which the decoder is unusable (drop the connection).
"""
from __future__ import annotations

import json
import struct
import zlib

MAGIC = 0x56455350
MAGIC_BLOCK = 0x56455342
_U32 = struct.Struct(">I")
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


def encode_with_block(head, block) -> bytes:
    h = _dumps(head).encode("utf-8")
    body = _U32.pack(len(h)) + h + bytes(block)
    if len(body) > MAX_BODY:
        raise FrameError(f"frame body too large: {len(body)} bytes")
    return HEADER.pack(MAGIC_BLOCK, len(body), zlib.crc32(body)) + body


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
            if magic != MAGIC and magic != MAGIC_BLOCK:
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
                if magic == MAGIC:
                    out.append(_loads(body))
                else:
                    if length < 4:
                        raise ValueError("VESB body shorter than its head length")
                    (hl,) = _U32.unpack_from(body, 0)
                    if hl > length - 4:
                        raise ValueError("VESB head length past the body")
                    m = _loads(body[4:4 + hl])
                    m["enc"] = body[4 + hl:]
                    out.append(m)
            except (ValueError, TypeError) as e:
                self._fail(f"frame body is not JSON: {e}")
            off = end
        if off:
            del buf[:off]
        return out
