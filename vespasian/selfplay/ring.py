"""Shared-memory ring between the self-play actor and the learner, with back-pressure (Phase 0's 0.10 design).

One writer (the actor, which plays the games) and one reader (the learner process). Each record is one
finished trajectory's training samples (bytes made by vespasian.selfplay.learner.pack_samples) together with
its number of decisions. The learner takes `batch_size` decisions at a time; the actor stops answering the
workers while a whole batch is already waiting (`backlog() >= batch_size`), so the ring holds at most one
batch ahead of the one being trained on and generation can't run ahead of learning.

    ring = Ring.create(capacity_bytes, ctx)      in the actor (ctx = a multiprocessing context)
        extra=n                                  n more bytes in the same shared memory, ring.extra (selfplay.weights)
    ring.handle()                                picklable; Ring.attach(handle) in the learner process
    ring.put(payload, n_decisions, wait=None)    False if the record can't fit now (wait() is called while
                                                 waiting for room, if given, and may raise to give up)
    ring.get(min_decisions)                      [(payload, n), ...]: whole records, oldest first, until at
                                                 least min_decisions are taken (or all there are)
    ring.peek(min_decisions)                     (the same records, a mark): nothing is taken, so the writer sees no new
                                                 room, until
    ring.take(mark)                              takes all records up to the mark
    ring.backlog()                               decisions written and not yet taken
    ring.stats()                                 counters
    ring.close(); ring.unlink()                  (unlink only in the creating process)

Layout: a 64-byte header (write position, read position, records and decisions written / read; byte
positions only grow, offset = position % capacity), then the data area. A record is an 8-byte head
(payload length u32, decisions u32) and the payload, padded to 8 bytes; a record that doesn't fit before the
end of the data area is preceded by a skip mark (length 0xFFFFFFFF) and starts again at offset 0. The header
is read and written only under a multiprocessing lock (a semaphore, which also orders the memory: the data of
a record is copied before its write position is published under the lock, and read after it is seen).
"""
from __future__ import annotations

import json
import struct
import time
from multiprocessing import shared_memory
from pathlib import Path

_HDR = struct.Struct("<QQQQQQ")   # write_pos, read_pos, rec_w, rec_r, dec_w, dec_r
HDR_BYTES = 64
_REC = struct.Struct("<II")
SKIP = 0xFFFFFFFF
ALIGN = 8


def _pad(n: int) -> int:
    return (n + ALIGN - 1) // ALIGN * ALIGN


class RingError(RuntimeError):
    pass


class Ring:
    def __init__(self, shm: shared_memory.SharedMemory, capacity: int, lock, owner: bool, extra: int = 0):
        self.shm = shm
        self.capacity = int(capacity)
        self.lock = lock
        self.owner = owner
        self.buf = shm.buf
        self.extra = shm.buf[HDR_BYTES + self.capacity:HDR_BYTES + self.capacity + extra]
        self.waits = 0
        self.wait_s = 0.0

    # ---- life cycle
    @classmethod
    def create(cls, capacity: int, ctx, extra: int = 0) -> "Ring":
        capacity = _pad(int(capacity))
        if capacity < 1024:
            raise ValueError("ring capacity must be at least 1 KiB")
        shm = shared_memory.SharedMemory(create=True, size=HDR_BYTES + capacity + extra)
        shm.buf[:HDR_BYTES] = bytes(HDR_BYTES)
        return cls(shm, capacity, ctx.Lock(), owner=True, extra=extra)

    def handle(self) -> tuple:
        return (self.shm.name, self.capacity, self.lock, len(self.extra))

    @classmethod
    def attach(cls, handle) -> "Ring":
        name, capacity, lock, extra = handle
        shm = shared_memory.SharedMemory(name=name, track=False)
        return cls(shm, capacity, lock, owner=False, extra=extra)

    def close(self) -> None:
        if self.buf is not None:
            self.extra.release()
            self.buf.release()
            self.buf = None
            self.shm.close()

    def unlink(self) -> None:
        if self.owner:
            try:
                self.shm.unlink()
            except FileNotFoundError:
                pass

    # ---- header
    def _hdr(self) -> list:
        return list(_HDR.unpack_from(self.buf, 0))

    def _set(self, h) -> None:
        _HDR.pack_into(self.buf, 0, *h)

    def backlog(self) -> int:
        with self.lock:
            h = self._hdr()
        return h[4] - h[5]

    def stats(self) -> dict:
        with self.lock:
            w, r, rw, rr, dw, dr = self._hdr()
        return {"capacity": self.capacity, "used_bytes": w - r, "records_written": rw, "records_read": rr,
                "decisions_written": dw, "decisions_read": dr, "backlog": dw - dr, "writer_waits": self.waits,
                "writer_wait_s": self.wait_s}

    # ---- writer
    def put(self, payload: bytes, n_decisions: int, wait=None, poll_s: float = 0.002) -> bool:
        size = _REC.size + _pad(len(payload))
        if size + ALIGN > self.capacity:
            raise RingError(f"a record of {len(payload)} bytes can never fit a ring of {self.capacity}")
        t0 = None
        while True:
            with self.lock:
                w, r = self._hdr()[:2]
            off = w % self.capacity
            skip = 0 if off + size <= self.capacity else self.capacity - off
            if self.capacity - (w - r) >= skip + size:
                break
            if wait is None:
                return False
            if t0 is None:
                t0 = time.monotonic()
                self.waits += 1
            wait()
            time.sleep(poll_s)
        if t0 is not None:
            self.wait_s += time.monotonic() - t0
        if skip:
            if skip >= _REC.size:
                _REC.pack_into(self.buf, HDR_BYTES + off, SKIP, 0)
            off = 0
        _REC.pack_into(self.buf, HDR_BYTES + off, len(payload), int(n_decisions))
        a = HDR_BYTES + off + _REC.size
        self.buf[a:a + len(payload)] = payload
        with self.lock:
            h = self._hdr()
            h[0] = w + skip + size
            h[2] += 1
            h[4] += int(n_decisions)
            self._set(h)
        return True

    # ---- reader
    def get(self, min_decisions: int) -> list:
        out, mark = self.peek(min_decisions)
        self.take(mark)
        return out

    def peek(self, min_decisions: int) -> tuple:
        with self.lock:
            w, r = self._hdr()[:2]
        out = []
        taken = 0
        recs = 0
        while r < w and taken < min_decisions:
            off = r % self.capacity
            if self.capacity - off < _REC.size:
                r += self.capacity - off
                continue
            n, d = _REC.unpack_from(self.buf, HDR_BYTES + off)
            if n == SKIP:
                r += self.capacity - off
                continue
            a = HDR_BYTES + off + _REC.size
            out.append((bytes(self.buf[a:a + n]), d))
            r += _REC.size + _pad(n)
            taken += d
            recs += 1
        return out, (r, recs, taken)

    def take(self, mark: tuple) -> None:
        r, recs, taken = mark
        if recs:
            with self.lock:
                h = self._hdr()
                h[1] = r
                h[3] += recs
                h[5] += taken
                self._set(h)


def remove_stale(record: Path) -> str | None:
    """The shared memory named in a run folder's trainer/ring.json by a session that was killed: removed (its process is gone;
    only this run folder's own record is read). Returns the name removed, or None."""
    try:
        name = json.loads(record.read_text()).get("name")
    except (OSError, ValueError):
        return None
    if not isinstance(name, str) or not name:
        return None
    try:
        shm = shared_memory.SharedMemory(name=name, track=False)
    except FileNotFoundError:
        removed = None
    else:
        shm.close()
        shm.unlink()
        removed = name
    record.unlink(missing_ok=True)
    return removed
