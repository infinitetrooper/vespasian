"""Gradient share of the prediction loss on the shared layers (check 2.9d, stop reading c9) [C9].

Contract (vespasian/train/gradshare.py):
  prediction_share(shared_params, loss_pred, loss_rest) -> float
      = ||g_pred|| / (||g_pred|| + ||g_rest||), the 2-norms over all shared parameters of the gradients of
      loss_pred (already weighted) and loss_rest (policy with its entropy bonus + value). Parameters outside
      shared_params (the heads) don't count. Leaves no gradient behind (.grad unchanged). 0.0 if both are 0.
"""
from __future__ import annotations

import pytest
import torch


def test_known_answer_on_a_toy_model():
    from vespasian.train.gradshare import prediction_share

    w = torch.nn.Parameter(torch.tensor([1.0, 2.0]))       # shared
    head = torch.nn.Parameter(torch.tensor([5.0]))         # a head: must not count
    loss_pred = 3.0 * w[0] + 100.0 * head[0]              # grad on w: (3, 0)
    loss_rest = 4.0 * w[1]                                 # grad on w: (0, 4)
    assert prediction_share([w], loss_pred, loss_rest) == pytest.approx(3.0 / 7.0, abs=1e-12)
    assert w.grad is None and head.grad is None


def test_two_shared_tensors_and_a_real_network_shape():
    from vespasian.train.gradshare import prediction_share

    torch.manual_seed(0)
    trunk = torch.nn.Linear(4, 4)
    pred_head, rest_head = torch.nn.Linear(4, 1), torch.nn.Linear(4, 1)
    x = torch.randn(8, 4)
    h = trunk(x)
    lp, lr = 0.1 * pred_head(h).pow(2).mean(), rest_head(h).pow(2).mean()
    shared = list(trunk.parameters())
    gp = torch.autograd.grad(lp, shared, retain_graph=True)
    gr = torch.autograd.grad(lr, shared, retain_graph=True)
    npred = torch.sqrt(sum((g ** 2).sum() for g in gp))
    nrest = torch.sqrt(sum((g ** 2).sum() for g in gr))
    expect = float(npred / (npred + nrest))
    assert prediction_share(shared, lp, lr) == pytest.approx(expect, rel=1e-6)


def test_share_above_half_exactly_when_prediction_pulls_harder():
    from vespasian.train.gradshare import prediction_share

    w = torch.nn.Parameter(torch.tensor([1.0]))
    assert prediction_share([w], 2.0 * w[0], 1.0 * w[0]) > 0.5
    assert prediction_share([w], 1.0 * w[0], 2.0 * w[0]) < 0.5
    assert prediction_share([w], 0.0 * w[0], 0.0 * w[0]) == 0.0
