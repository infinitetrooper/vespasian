"""The learner's newest weights in shared memory, for the actor's copy of the model.

    room(state) -> bytes                      what Ring.create(..., extra=) needs for them
    SharedWeights(ring, state)                on ring.extra; state: a state_dict that gives the names, types, and shapes
        .write(state)                         the learner: one copy from the GPU, then into the slot nobody is reading
        .read() -> {name: CPU tensor}         the actor: a copy of the newest whole set

Two slots take turns. A set is written into the one that doesn't hold the newest, which then becomes the newest; `begun` is
raised before the writing and `whole` after it, both under the ring's lock (which also orders the memory). A reader copies the
newest and looks at `begun` afterwards: only when the learner has begun the set after next is its slot being written over, and it
copies again.
"""
from __future__ import annotations

import struct

import numpy as np
import torch

_HEAD = struct.Struct("<QQ")          # begun, whole: how many sets
_ALIGN = 64


def _pad(n: int) -> int:
    return (n + _ALIGN - 1) // _ALIGN * _ALIGN


def _groups(state: dict) -> dict:
    """{type: [names]}: tensors of one type lie side by side."""
    out: dict = {}
    for k, v in state.items():
        out.setdefault(v.dtype, []).append(k)
    return out


def _slot_bytes(state: dict) -> int:
    return sum(_pad(sum(state[k].numel() for k in ks) * dt.itemsize) for dt, ks in _groups(state).items())


def room(state: dict) -> int:
    return _ALIGN + 2 * _slot_bytes(state)


class SharedWeights:
    def __init__(self, ring, state: dict):
        if len(ring.extra) < room(state):
            raise ValueError(f"the ring has {len(ring.extra)} bytes for the weights, they need {room(state)}")
        self.ring = ring
        self.shapes = {k: v.shape for k, v in state.items()}
        self.groups = _groups(state)
        self.size = _slot_bytes(state)

    def _head(self) -> tuple:
        with self.ring.lock:
            return _HEAD.unpack_from(self.ring.extra, 0)

    def _parts(self, n: int):
        """The slot of set n: (type, names, its bytes) for each type."""
        at = _ALIGN + n % 2 * self.size
        for dt, ks in self.groups.items():
            count = sum(self.shapes[k].numel() for k in ks)
            yield dt, ks, count, at
            at += _pad(count * dt.itemsize)

    def write(self, state: dict) -> None:
        if {k: v.shape for k, v in state.items()} != self.shapes:
            raise ValueError("weights of other names or shapes")
        flat = {dt: torch.cat([state[k].detach().reshape(-1) for k in ks]).cpu() for dt, ks in self.groups.items()}
        n = self._head()[1] + 1
        with self.ring.lock:
            _HEAD.pack_into(self.ring.extra, 0, n, n - 1)
        for dt, _, count, at in self._parts(n):
            np.frombuffer(self.ring.extra, np.uint8, count * dt.itemsize, at)[:] = flat[dt].view(torch.uint8).numpy()
        with self.ring.lock:
            _HEAD.pack_into(self.ring.extra, 0, n, n)

    def read(self) -> dict:
        while True:
            n = self._head()[1]
            if n == 0:
                raise RuntimeError("no weights were written yet")
            out = {}
            for dt, ks, count, at in self._parts(n):
                flat = torch.frombuffer(bytearray(self.ring.extra[at:at + count * dt.itemsize]), dtype=dt)
                for k, v in zip(ks, flat.split([self.shapes[k].numel() for k in ks])):
                    out[k] = v.view(self.shapes[k])
            if self._head()[0] <= n + 1:
                return {k: out[k] for k in self.shapes}


__all__ = ["SharedWeights", "room"]
