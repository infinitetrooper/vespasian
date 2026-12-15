"""Check 2.1: the model can fit data at all.

    fit_check(batch, targets, width, max_steps, seed, device="cpu", lr=3e-3, every=10)
        -> {"action_acc", "value_mse", "pred_acc", "steps", "reached"}
    Trains a fresh ThinNet(width) (seeded) with Adam on the whole set at once: cross-entropy on the action
    played, squared error on the win chance, cross-entropy on the opponent's actual joint action (rows
    without a label, opp_label -1, are left out). Every `every` steps it measures the three numbers on the
    same examples and stops as soon as all three meet the pinned marks (2.1a-c in thresholds2.py); otherwise
    it runs to max_steps. "steps" is the number of optimizer steps taken. The loss weights here are 1/1/1:
    this checks capacity and wiring, not the PPO mix.
"""
from __future__ import annotations

import torch
import torch.nn.functional as F

from vespasian.model.net import ThinNet
from vespasian.verify.thresholds2 import THRESHOLDS


def _measure(model, batch, targets) -> dict:
    model.eval()
    with torch.no_grad():
        out = model(batch)
        # measured on the CPU in float64 (the Mac's GPU has no float64)
        tg = {k: v.cpu() for k, v in targets.items()}
        act = (out.logits.argmax(-1).cpu() == tg["action"]).double().mean()
        mse = (out.value.cpu().double() - tg["value"].double()).pow(2).mean()
        lab = tg["opp_label"]
        has = lab >= 0
        pred = ((out.pred_logits.argmax(-1).cpu() == lab) & has).double().sum() / has.sum().clamp(min=1)
    model.train()
    return {"action_acc": float(act), "value_mse": float(mse), "pred_acc": float(pred)}


def _loss(model, batch, targets):
    out = model(batch)
    pol = F.cross_entropy(out.logits, targets["action"])
    val = F.mse_loss(out.value, targets["value"].float())
    lab = targets["opp_label"]
    has = lab >= 0
    if bool(has.any()):
        idx = torch.nonzero(has).squeeze(-1)
        pred = F.cross_entropy(out.pred_logits[idx], lab[idx])
    else:
        pred = out.value.sum() * 0.0
    return pol + val + pred


def fit_check(batch, targets, width: int, max_steps: int, seed: int, device: str = "cpu",
              lr: float = 3e-3, every: int = 10) -> dict:
    marks = (THRESHOLDS["2.1a"]["min_action_acc"], THRESHOLDS["2.1b"]["max_value_mse"],
             THRESHOLDS["2.1c"]["min_pred_acc"])
    torch.manual_seed(int(seed))
    model = ThinNet(width=width).to(device)
    batch = batch.to(device)
    targets = {k: v.to(device) for k, v in targets.items()}
    opt = torch.optim.Adam(model.parameters(), lr=lr)
    model.train()
    steps = 0
    m = _measure(model, batch, targets)
    reached = False
    while steps < max_steps:
        opt.zero_grad(set_to_none=True)
        loss = _loss(model, batch, targets)
        loss.backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
        opt.step()
        steps += 1
        if steps % every == 0 or steps == max_steps:
            m = _measure(model, batch, targets)
            if m["action_acc"] >= marks[0] and m["value_mse"] <= marks[1] and m["pred_acc"] >= marks[2]:
                reached = True
                break
    return {**m, "steps": steps, "reached": reached}
