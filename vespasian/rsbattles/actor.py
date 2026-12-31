"""The training actor for V3's games: vespasian.selfplay.actor.Actor with a whole pool.Batch answered at once.

    BatchActor(encoder, device, seed, options)      Actor's arguments. As a pool.Server's policy it takes (batch, names) and returns the
                                                    choices with their numbers, and the pool makes the learner's records from them at a
                                                    game's end: per decision, nothing is copied, packed or kept in Python

Who plays, how each side draws, and the models' passes are Actor's; the draw itself is pool.draw, by the same rules on other random
numbers. A decision whose scores aren't finite gets any choice, and its game is not learned from. Look-ahead is not for these games.
"""
from __future__ import annotations

import time
from collections import defaultdict

import numpy as np

from vespasian.model.sampling import TRIM_RATIO
from vespasian.model5.frames import BlockPosition
from vespasian.rsbattles.pool import KINDS, SIDES, Batch, draw
from vespasian.selfplay.actor import Actor, subseed

PREVIEW = KINDS.index("preview")
TRIMS = {"train": 0.0, "trimmed": TRIM_RATIO}


class BatchActor(Actor):
    def __init__(self, encoder, device, seed: int, options: dict | None = None):
        super().__init__(encoder, device, seed, options)
        self.uniforms = np.random.default_rng(subseed(seed, "actor-sampling"))

    def next_game(self, worker):
        spec = super().next_game(worker)
        if spec is None:
            return None
        G = self.games[spec["g"]]
        if self.look is not None or set(G.sides) != set(SIDES) or not {r.mode for r in G.sides.values()} <= set(TRIMS):
            raise RuntimeError(f"game {G.g}: both sides are the models' here, without look-ahead: {G.sides}")
        return {**spec, "learn": {s: r.train for s, r in G.sides.items()}, "lam": G.program.lam,
                "lam_value": G.program.lam if G.program.lam_value is None else G.program.lam_value}

    def on_end(self, msg) -> None:
        if msg.get("tainted"):
            self.games[msg["g"]].tainted += 1
        super().on_end(msg)

    def __call__(self, batch: Batch, names: list) -> tuple[np.ndarray, np.ndarray]:
        t0 = time.perf_counter()
        groups, trims, blocks = defaultdict(list), [], batch.blocks
        for i, (name, (_, at, size, _, q, n, side, kind, _)) in enumerate(zip(names, batch.rows.tolist())):
            G, s = self.games[name], SIDES[side]
            role = G.sides[s]
            trims.append(TRIMS[role.mode])
            self.sampling[role.tag].add(role.mode)
            groups[role.model].append((i, {"g": name, "s": s, "q": q, "n": n}, G, role, BlockPosition.of(blocks[at:at + size], n, kind == PREVIEW)))
        self.c["encode_s"] += time.perf_counter() - t0
        t1 = time.perf_counter()
        choices, numbers = np.empty(len(names), np.uint32), np.empty((len(names), 3))
        uniforms, trims, counts = self.uniforms.random(len(names)), np.array(trims), batch.rows["n"]
        for rows, _, logits, value in self._answers(groups):
            at = [r[0] for r in rows]
            choices[at], numbers[at] = draw(logits.numpy(), value.numpy(), counts[at], uniforms[at], trims[at])
        self.c["rows_nonfinite"] += int(np.isnan(numbers[:, 0]).sum())
        self.c["infer_s"] += time.perf_counter() - t1
        self.c["decisions"] += len(names)
        return choices, numbers


__all__ = ["BatchActor"]
