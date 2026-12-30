"""The learner's next batch, made on a thread while the GPU works on the one before it.

    a = Ahead(ring, size, unpack, build)
        .start(*args)        begins the next batch, unless one is being made or is ready: waits until the ring and the samples
                             carried over hold `size` decisions, unpacks the records, and calls build(samples, *args)
        .ready()             waits up to 3 ms; True once the batch is made. What went wrong on the thread is raised here
        .take()              build's result; .data_at and .made_s: when its data was there (time.monotonic), and how long making it took.
                             Only now are the batch's records taken out of the ring and the samples past `size`
                             carried over (.carry)
        .rest()              don't wait for data any longer (while the learner is held); a batch being built is finished
        .settle()            the same, and returns once the thread is done; .pending is then build's result, or None
        .close()             settle() for the learner's end: raises nothing
        .drop()              lets go of what was made: its records are still in the ring

The records stay in the ring until take(), as they did when the learner began on them only after the update before. So the actor
sees no room earlier, stops at the same point, and no batch is played by older weights than before.
"""
from __future__ import annotations

import threading
import time


class Ahead:
    def __init__(self, ring, size: int, unpack, build):
        self.ring, self.size, self.unpack, self.build = ring, int(size), unpack, build
        self.carry: list = []
        self.data_at = self.made_s = 0.0
        self._thread = self._made = self._error = None
        self._rest = threading.Event()

    def start(self, *args) -> None:
        if self._thread is None and self._made is None:
            self._rest.clear()
            self._thread = threading.Thread(target=self._work, args=args, name="next-batch", daemon=True)
            self._thread.start()

    def _work(self, *args) -> None:
        try:
            need, samples, mark = self.size - len(self.carry), list(self.carry), None
            t = time.monotonic()
            if need > 0:
                while self.ring.backlog() < need:
                    if self._rest.wait(0.003):
                        return
                t = time.monotonic()
                records, mark = self.ring.peek(need)
                for payload, _ in records:
                    samples.extend(self.unpack(payload))
            made = self.build(samples[:self.size], *args)
            self._made = made, samples[self.size:], mark, t, time.monotonic() - t
        except BaseException as e:                       # raised again on the learner's own thread (ready, settle)
            self._error = e

    def _join(self, timeout=None) -> None:
        if self._thread is not None:
            self._thread.join(timeout)
            if not self._thread.is_alive():
                self._thread = None
        if self._error is not None:
            raise self._error

    def ready(self) -> bool:
        self._join(0.003)
        return self._thread is None and self._made is not None

    def take(self):
        made, self.carry, mark, self.data_at, self.made_s = self._made
        self._made = None
        if mark is not None:
            self.ring.take(mark)
        return made

    def rest(self) -> None:
        self._rest.set()

    def settle(self) -> None:
        self.rest()
        self._join()

    def close(self) -> None:
        """The learner ends: the thread is done with the ring."""
        self.rest()
        if self._thread is not None:
            self._thread.join()

    @property
    def pending(self):
        return None if self._made is None else self._made[0]

    def drop(self) -> None:
        self._made = None
        self.carry = []


__all__ = ["Ahead"]
