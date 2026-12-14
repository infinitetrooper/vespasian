"""The Phase 1 do-nothing policy (decisions.md, "Do-nothing policy").

It adds no work: it picks a uniformly random index into the legal list it was sent (no model). A random
index still exercises the whole reply path, so every part of the bridge is used.
"""
from __future__ import annotations

import random


class DoNothingPolicy:
    def __init__(self, seed: int = 0) -> None:
        self._rng = random.Random(seed)

    def __call__(self, msg: dict) -> int:
        """msg is a 'decide' frame; returns an index into msg['actions']."""
        n = len(msg["actions"])
        if n < 1:
            raise ValueError(f"decide frame with no actions: game {msg.get('g')} side {msg.get('s')}")
        return self._rng.randrange(n)
