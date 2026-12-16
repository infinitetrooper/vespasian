"""The self-play actor's encoder for decide frames the Rust encoder wrote (product code; decisions.md "Phase 4 encoder in
Rust, inside the game workers"; check 4.28d).

In encoder mode (BridgeServer(mode="match" | "play", encoder={...})) a decide frame carries no observation and no
option list: its head {t, w, g, s, q, f, kind, rq, n, hidden} and m["enc"], the wire block. vespasian.selfplay.actor.
Actor reads such frames through an *arrays encoder* (an object with `arrays = True`): `position(m)` decodes the block
(vespasian.rsenc.wire.decode, the same step as the play-mode policy of vespasian/bench/throughput4.py) and `collate`
stacks positions for a model. Python does no encoding.

    Arrays4()
        .arrays = True                                  marks an arrays encoder for the actor
        .server_option(rules="open", purpose="training") -> the BridgeServer encoder option (echo off)
        .position(m) -> wire.Arrays with .n (legal options) and .kind
        .collate(positions) -> Batch4: {tensor name: torch tensor stacked over positions} with .opt_mask (Bool[B, max
                               n]: legal index i of row b is i < n_b) and .n; .to(device)

How a model maps legal index i to the arrays' option rows (joint options, slot options, team preview) is the Phase 5
model's business; opt_mask only says which indices are legal. The opponent-prediction arrays [C9] and packing positions
for the learner are likewise left to Phase 5 (Actor and TrainProgram refuse to pack Rust-frame positions until then).
"""
from __future__ import annotations

import numpy as np

from vespasian.rsenc import wire


class Batch4(dict):
    """{tensor name: torch tensor [B, ...]} with .opt_mask and .n."""

    opt_mask: object
    n: list

    def to(self, device):
        out = Batch4({k: v.to(device) for k, v in self.items()})
        out.opt_mask = self.opt_mask.to(device)
        out.n = self.n
        return out


class Arrays4:
    arrays = True

    @staticmethod
    def server_option(rules: str = "open", purpose: str = "training") -> dict:
        return {"rules": rules, "purpose": purpose, "echo": False}

    def position(self, m: dict):
        if "enc" not in m:
            raise wire.WireError(f"decide frame without a wire block: game {m.get('g')} q {m.get('q')}")
        a = wire.decode(bytes(m["enc"]))
        a.n = int(m["n"])
        a.kind = m.get("kind")
        return a

    def collate(self, positions) -> Batch4:
        import torch

        if not positions:
            raise ValueError("collate needs at least one position")
        out = Batch4({k: torch.from_numpy(np.stack([p[k] for p in positions])) for k in positions[0]})
        n = [int(p.n) for p in positions]
        out.opt_mask = torch.arange(max(n))[None, :] < torch.tensor(n)[:, None]
        out.n = n
        return out


__all__ = ["Arrays4", "Batch4"]
