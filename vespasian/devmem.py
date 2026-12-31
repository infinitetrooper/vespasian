"""Releasing the Mac GPU's cached memory (decisions.md "Made during build", 2026-12-21: the MPS cache release).

On MPS, PyTorch's caching allocator keeps a block for every differently-sized tensor it has seen and never hands it
back to the driver by itself. The learner's minibatches have a different shape every time (the distinct-move-row
count, the batch content), so the driver's memory grew ~1.5-1.8 GiB per PPO update on the full model while live
tensors stayed at ~0.14 GiB (an 8-update benchmark ran out of memory at 20 GiB). torch.mps.empty_cache() hands the
cached blocks back; it frees memory only and changes no result.

    release_cache(device) -> bool
        torch.mps.empty_cache() when the device is MPS and holds more than SPARE bytes that no tensor uses (True), else
        nothing (False). The trainers ask at the end of every update (vespasian.train.ppo.PPOTrainer.update, which
        FastPPOTrainer goes through too). Since the shapes are padded to a grid (docs/decisions.md) the next update finds
        most of its blocks in the cache; handing them back and asking for them again cost time in every update.
"""
from __future__ import annotations

import torch

SPARE = 3 << 30


def _is_mps(device) -> bool:
    try:
        return torch.device(device).type == "mps"
    except (TypeError, RuntimeError):
        return False


def release_cache(device) -> bool:
    if not _is_mps(device) or torch.mps.driver_allocated_memory() - torch.mps.current_allocated_memory() <= SPARE:
        return False
    torch.mps.empty_cache()
    return True


__all__ = ["release_cache"]
