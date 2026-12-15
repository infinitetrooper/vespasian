"""How a move is picked from the model's probabilities [C4] (checks 2.8a-c).

    TRIM_RATIO = 0.05
    full_probs(logits)         probabilities over the last dimension; exactly 0 where a logit is -inf (illegal
                               or padding); a row with no legal option gives all zeros. Computed in float64
                               on the CPU (an MPS tensor is moved to the CPU first), so legal options sum to 1
                               far inside 1e-6.
    trimmed(probs, ratio)      every option whose probability is strictly under ratio x the favourite's is set
                               to exactly 0; the rest are rescaled to sum to 1; zeros stay zero. An option at
                               exactly 5% is kept (reading "Phase 2 trimmed-sampling boundary").
    choose(probs, mode, gen)   Long indices: 'train' samples the full distribution, 'trimmed' samples
                               trimmed(probs), 'top' takes the most likely option. Anything else: ValueError.
    mode_for(player, purpose)  'train' only for the learner in a training game; 'trimmed' for a frozen
                               snapshot inside a training game and for everyone in an evaluation game.
    fixed_distributions()      the 20 fixed distributions of check 2.8.

Floating point at the boundary: the rule is "drop p when p < 0.05 x max". 0.05 has no exact binary form, so
p x 20 < max is used instead (20 = 1 / 0.05 is exact): multiplying by 20 rounds once, where 0.05 x max both
starts from a rounded 0.05 and rounds again. With it, 0.04 against a favourite of 0.80 (exactly 5%) is kept,
as the rule says, and 0.0399 is dropped.
"""
from __future__ import annotations

import torch

TRIM_RATIO = 0.05
_INV_RATIO = 1.0 / TRIM_RATIO
assert _INV_RATIO == 20.0  # exact, so the comparison below rounds only once

MODES = ("train", "trimmed", "top")
PLAYERS = ("learner", "snapshot")
PURPOSES = ("train", "eval")


def full_probs(logits: torch.Tensor) -> torch.Tensor:
    x = logits.detach()
    if x.device.type != "cpu":
        x = x.cpu()
    x = x.double()
    if x.shape[-1] == 0:
        return x.clone()
    top = x.max(dim=-1, keepdim=True).values
    top = torch.where(torch.isfinite(top), top, torch.zeros_like(top))
    e = torch.exp(x - top)                       # exp(-inf) = 0 exactly
    s = e.sum(dim=-1, keepdim=True)
    return torch.where(s > 0, e / torch.where(s > 0, s, torch.ones_like(s)), torch.zeros_like(e))


def trimmed(probs: torch.Tensor, ratio: float = TRIM_RATIO) -> torch.Tensor:
    inv = _INV_RATIO if ratio == TRIM_RATIO else 1.0 / ratio
    if probs.shape[-1] == 0:
        return probs.clone()
    top = probs.max(dim=-1, keepdim=True).values
    keep = (probs * inv >= top) & (probs > 0)    # drop exactly when p < ratio x favourite
    t = torch.where(keep, probs, torch.zeros_like(probs))
    s = t.sum(dim=-1, keepdim=True)
    return torch.where(s > 0, t / torch.where(s > 0, s, torch.ones_like(s)), torch.zeros_like(t))


def choose(probs: torch.Tensor, mode: str, generator: torch.Generator | None = None) -> torch.Tensor:
    if mode not in MODES:
        raise ValueError(f"unknown sampling mode {mode!r} (expected one of {MODES})")
    p = probs.detach()
    if p.device.type != "cpu":
        p = p.cpu()
    squeeze = p.dim() == 1
    if squeeze:
        p = p.unsqueeze(0)
    if mode == "top":
        out = p.argmax(dim=-1)
    else:
        if mode == "trimmed":
            p = trimmed(p)
        out = torch.multinomial(p, 1, replacement=True, generator=generator).squeeze(-1)
    return out[0] if squeeze else out


def mode_for(player: str, purpose: str) -> str:
    """Who samples how [C4]: only the learner in a training game samples its full distribution."""
    if player not in PLAYERS:
        raise ValueError(f"unknown player {player!r} (expected one of {PLAYERS})")
    if purpose not in PURPOSES:
        raise ValueError(f"unknown purpose {purpose!r} (expected one of {PURPOSES})")
    return "train" if (player == "learner" and purpose == "train") else "trimmed"


def fixed_distributions() -> list[torch.Tensor]:
    """The 20 fixed distributions of check 2.8: float64, each summing to 1, each with at least one option
    under 5% of the favourite and at least two kept. Sizes 3-90 (90 = team preview), shapes from nearly
    flat to very peaked; no option lies within 1e-6 (relative) of the 5% boundary, so the check does not
    depend on rounding. Built from a fixed seed, so they are the same every run."""
    g = torch.Generator().manual_seed(20_08)
    sizes = [3, 4, 5, 6, 8, 10, 12, 16, 20, 24, 30, 36, 45, 50, 60, 72, 80, 90, 7, 15]
    out = []
    for i, n in enumerate(sizes):
        while True:
            # log-normal weights with a spread that grows along the list, plus forced "small" options
            sigma = 0.5 + 2.5 * i / (len(sizes) - 1)
            w = torch.exp(sigma * torch.randn(n, generator=g, dtype=torch.float64))
            n_small = 1 + int(torch.randint(0, max(1, n // 4), (1,), generator=g))
            small = torch.randperm(n, generator=g)[:n_small]
            w[small] = w.max() * torch.empty(n_small, dtype=torch.float64).uniform_(0.001, 0.045, generator=g)
            p = w / w.sum()
            p = p / p.sum()
            ratio = p / p.max()
            near = ((ratio - TRIM_RATIO).abs() / TRIM_RATIO) < 1e-6
            drop = p < TRIM_RATIO * p.max()
            if (not near.any() and drop.any() and int((~drop).sum()) >= 2
                    and abs(float(p.sum()) - 1.0) <= 1e-12
                    and torch.equal(drop, p * _INV_RATIO < p.max())):
                out.append(p)
                break
    return out
