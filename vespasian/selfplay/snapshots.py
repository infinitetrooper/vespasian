"""Frozen snapshots of the learner for the training mix (reading "Phase 2 training games and snapshots" [A10]).

    store = SnapshotStore(dir, every_s, max_loaded=4, seed)
    store.due(training_s) -> bool               a snapshot is due (one at the start, then one every every_s
                                                seconds of training time)
    store.save(state, training_s, version) -> k saves snapshot k (full-precision weights) and re-draws the
                                                loaded set: uniformly at most max_loaded of all saved ones
    store.loaded                                ids of the loaded snapshots (the actor keeps their models)
    store.pick() -> k                           a training game's opponent: uniform over the loaded ones
    store.latest_at_or_before(t) -> entry       the quarter-way snapshot of check 2.5
    store.entries                               [{"id", "training_s", "version", "path"}]

The thin slice has no league, so the pick is uniform (A10's own fallback); the struggle weighting belongs to
the league (Phase 6).
"""
from __future__ import annotations

import random
from pathlib import Path

from vespasian.selfplay.learner import save_weights

MAX_LOADED = 4


class SnapshotStore:
    def __init__(self, directory, every_s: float, max_loaded: int = MAX_LOADED, seed: int = 0):
        if max_loaded < 1 or max_loaded > MAX_LOADED:
            raise ValueError(f"at most {MAX_LOADED} snapshots are loaded at once")
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.every_s = float(every_s)
        self.max_loaded = int(max_loaded)
        self.rng = random.Random(f"snapshots:{seed}")
        self.entries: list[dict] = []
        self.loaded: list[int] = []
        self.picks: dict[int, int] = {}

    def next_due_s(self) -> float:
        return len(self.entries) * self.every_s

    def due(self, training_s: float) -> bool:
        return training_s >= self.next_due_s()

    def save(self, state: dict, training_s: float, version: int) -> int:
        k = len(self.entries)
        path = self.dir / f"snap-{k:03d}.pt"
        save_weights(state, path)
        self.entries.append({"id": k, "training_s": float(training_s), "version": int(version), "path": str(path)})
        ids = [e["id"] for e in self.entries]
        self.loaded = sorted(self.rng.sample(ids, min(self.max_loaded, len(ids))))
        return k

    def pick(self) -> int:
        if not self.loaded:
            raise RuntimeError("no snapshot saved yet")
        k = self.rng.choice(self.loaded)
        self.picks[k] = self.picks.get(k, 0) + 1
        return k

    def path(self, k: int) -> str:
        return self.entries[k]["path"]

    def latest_at_or_before(self, t: float) -> dict:
        ok = [e for e in self.entries if e["training_s"] <= t]
        if not ok:
            raise RuntimeError(f"no snapshot at or before {t} s of training")
        return ok[-1]
