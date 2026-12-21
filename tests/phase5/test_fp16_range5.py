"""The full model stays finite under fp16 autocast when its move rows grow (fix for the NaN found 2026-12-21).

A 90-minute full-pool training run (runs/phase-5/mb-compare-2026-12-21/mb512) went NaN at update 42: the move rows
(mv_mlp's output, no normalisation after it) grew to ~2,900 and the option scorers' `props` projection of their sum
reached 58,592 a few updates before, against fp16's largest finite value 65,504. The fix (user decision 2026-12-21,
"both"): a LayerNorm on the move rows after mv_mlp (FullNet.mv_out_ln), and the scorers' props projection computed in
fp32 whatever the autocast setting. Written before the fix.
"""
from __future__ import annotations

import pytest
import torch

SEED_FP16 = 5162

_MPS = torch.backends.mps.is_available()


@pytest.fixture(scope="module")
def batch(multi):
    from vespasian.model5.batch import collate5

    return collate5(multi[1][:48])


def _model():
    from vespasian.model5.net import make_model5

    return make_model5(seed=SEED_FP16).eval()


def _blow_up(model, k=1000.0):
    """Scale the move MLP's last layer so its rows grow far past what training reached (x1000)."""
    with torch.no_grad():
        model.mv_mlp.fc2.weight.mul_(k)
        model.mv_mlp.fc2.bias.mul_(k)


def test_move_rows_are_normalised_before_use(batch):
    m = _model()
    _blow_up(m)
    with torch.no_grad():
        mv = m.trunk(batch)["mv"]
    assert torch.isfinite(mv).all()
    # LayerNorm output with its fresh affine (weight 1, bias 0): each row has mean 0 and spread 1
    assert float(mv.abs().max()) < 50.0, float(mv.abs().max())


@pytest.mark.skipif(not _MPS, reason="needs the Mac's GPU")
def test_option_props_run_in_fp32_under_autocast(batch):
    m = _model().to("mps")
    seen = []
    for name in ("policy", "pred_turn"):
        getattr(m, name).props.register_forward_hook(lambda mod, i, o: seen.append(o.dtype))
    with torch.no_grad(), torch.autocast(device_type="mps", dtype=torch.float16):
        m(batch.to("mps"))
    assert seen and all(d == torch.float32 for d in seen), seen


@pytest.mark.skipif(not _MPS, reason="needs the Mac's GPU")
def test_grown_move_rows_stay_finite_in_fp16(batch):
    m = _model()
    _blow_up(m, 10000.0)
    with torch.no_grad():   # props' output far past fp16's 65,504 without the fix (measured ~450,000)
        m.policy.props.weight.mul_(100.0)
        m.pred_turn.props.weight.mul_(100.0)
    m = m.to("mps")
    with torch.no_grad(), torch.autocast(device_type="mps", dtype=torch.float16):
        out = m(batch.to("mps"))
    lg = out.logits.float()
    legal = lg != float("-inf")
    assert legal.any()
    assert torch.isfinite(lg[legal]).all()
    assert torch.isfinite(torch.log_softmax(lg, -1)[legal]).all()
    assert torch.isfinite(out.value.float()).all()


def test_the_fix_keeps_the_parameter_count_in_range():
    n = _model().param_count()
    assert 4_500_000 <= n <= 5_500_000, n
