"""How much of the gradient reaching the shared layers comes from the opponent-prediction loss
(check 2.9d; the number the c9 stop rule reads) [C9].

    prediction_share(shared, loss_pred, loss_rest) -> float
        = |g_pred| / (|g_pred| + |g_rest|), where g_pred and g_rest are the gradients of loss_pred (already
        weighted, 0.1 x the prediction loss) and loss_rest (policy loss with its entropy bonus + value loss)
        with respect to the shared parameters only, and |.| is the 2-norm over all of them together.
        Parameters outside `shared` (the heads) don't count. Uses torch.autograd.grad with the graph kept,
        so no .grad is touched and the caller can still backpropagate. 0.0 when both gradients are 0.
        A share above 0.5 means the prediction loss pulls on the shared layers harder than the policy and
        value losses together (reading "Phase 2 gradient share").
"""
from __future__ import annotations

import math

import torch


def _grad_norm(loss: torch.Tensor, params: list[torch.Tensor]) -> float:
    if not isinstance(loss, torch.Tensor) or not loss.requires_grad:
        return 0.0
    grads = torch.autograd.grad(loss, params, retain_graph=True, allow_unused=True)
    total = 0.0
    for g in grads:
        if g is not None:
            x = g.detach()
            # float64 on the CPU; the Mac's GPU (MPS) has no float64, so there the squares are summed in float32
            x = x.double() if x.device.type == "cpu" else x.float()
            total += float(x.pow(2).sum())
    return math.sqrt(total)


def prediction_share(shared, loss_pred: torch.Tensor, loss_rest: torch.Tensor) -> float:
    params = [p for p in shared if p.requires_grad]
    if not params:
        raise ValueError("prediction_share needs at least one shared parameter that requires grad")
    npred = _grad_norm(loss_pred, params)
    nrest = _grad_norm(loss_rest, params)
    if not (math.isfinite(npred) and math.isfinite(nrest)):
        return float("nan")
    total = npred + nrest
    return 0.0 if total == 0.0 else npred / total
