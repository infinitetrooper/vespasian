"""Regression tests for the two defects found in the first 2.4 run (docs/verification/phase-2.md, "2.4 run
stopped for a defect"). Each test reproduces its defect on the CPU and failed on the code of that run.

Defect 1 (training stopped): the scorers' outputs grew without limit (their option embeddings were not
normalised before the score and interaction projections, and the interaction is a product of two of them),
so under fp16 autocast [B6] they passed fp16's largest number (65,504) and became infinite; the losses then
became NaN and the not-a-number guard threw away update after update. Fixed in net.py: LayerNorm before the
projections, the projections and the interaction in fp32, and a soft cap on each part of a score.

Defect 2 (gradient share NaN, check 2.9d and the c9 rule): the share was measured in fp16 without loss
scaling, where the same overflow (and the separate backward passes) gave NaN at every measurement after
update 0, even while training itself was finite. Fixed in ppo.py: it is measured in full precision.

Health watch (task 3): learner.SkipWatch stops a run whose updates are all skipped as non-finite for 30
minutes of training time in a row; an end-to-end smoke run shows the run stopping itself and saying why.
"""
from __future__ import annotations

import copy
import dataclasses
import json
import math

import pytest
import torch

W = 64
GROWN = 1500.0  # how much the heads' output layers are scaled to stand in for the grown weights of that run


@pytest.fixture(scope="module")
def data():
    from vespasian.model.batch import synthetic_batch

    return synthetic_batch(128, seed=11)


def _grown_model(seed: int = 0):
    """A ThinNet whose scorer heads look like the first 2.4 run's after a few hundred updates: the residual
    MLP of every scorer (policy, prediction, both previews) outputs hundreds to thousands, and the
    interaction projections are larger than at the start (in that run e reached RMS 775 and pred.score
    65,460 by the end; u and v grew about 6x)."""
    from vespasian.model.net import ThinNet

    torch.manual_seed(seed)
    m = ThinNet(width=W)
    with torch.no_grad():
        for head in (m.policy, m.pred, m.preview_head, m.pred_preview):
            head.mlp2.weight.mul_(GROWN)
            head.mlp2.bias.mul_(GROWN)
            head.u.weight.mul_(6.0)
            head.v.weight.mul_(6.0)
    return m


def _fp16(device="cpu"):
    return torch.autocast(device_type=device, dtype=torch.float16)


def test_grown_heads_overflow_fp16_without_the_fix(data):
    """The stand-in is a real reproduction: on the grown model, the old score path (score and interaction
    projections straight from the un-normalised embeddings, in fp16) gives infinities in every scorer."""
    import torch.nn.functional as F

    batch, _ = data
    m = _grown_model()
    with torch.no_grad(), _fp16():
        h, mv, ctx = m.trunk(batch)
        for head, sopt in ((m.policy, batch.sopt), (m.pred, batch.osopt)):
            e = head.embed(h, mv, ctx, sopt)
            assert torch.isinf(head.u(e) * head.v(e)).any()
        for head in (m.preview_head, m.pred_preview):
            z = h + head.ctx(ctx).unsqueeze(1)
            z = z + head.mlp2(F.gelu(head.mlp1(head.ln(z))))
            assert torch.isinf(head.u(z) * head.v(z)).any()


@pytest.mark.parametrize("amp", [False, True])
def test_scores_stay_finite_and_bounded_however_large_the_heads_grow(data, amp):
    """Defect 1, model level: every legal score (policy and prediction, turn and preview) is finite and
    inside +-3 x LOGIT_CAP, under fp32 and under fp16 autocast; illegal ones stay exactly -inf, so the
    probabilities over the legal options still sum to 1 and illegal ones get exactly 0."""
    from vespasian.model.net import LOGIT_CAP
    from vespasian.model.sampling import full_probs

    batch, _ = data
    m = _grown_model()
    m.eval()
    with torch.no_grad(), (_fp16() if amp else torch.autocast("cpu", enabled=False)):
        out = m(batch)
    for scores, mask in ((out.logits, batch.opt_mask), (out.pred_logits, batch.oopt_mask)):
        legal = scores[mask]
        assert torch.isfinite(legal).all()
        assert float(legal.abs().max()) < 3 * LOGIT_CAP
        assert torch.isneginf(scores[~mask]).all()
    p = full_probs(out.logits)
    assert torch.allclose(p.sum(-1), torch.ones(len(batch), dtype=p.dtype), atol=1e-6)
    assert (p[~batch.opt_mask] == 0).all()
    assert torch.isfinite(out.value).all()


def test_a_score_is_still_exactly_its_three_capped_parts(data):
    """Check 2.2d's property holds with the cap: logits of legal options = s1 + s2 + inter, each part < cap."""
    from vespasian.model.net import LOGIT_CAP

    batch, _ = data
    m = _grown_model()
    m.eval()
    with torch.no_grad():
        s1, s2, inter = m.pair_parts(batch)
        logits = m(batch).logits
    mask = batch.opt_mask
    assert torch.equal(logits[mask], (s1 + s2 + inter)[mask])
    for part in (s1, s2, inter):
        assert float(part[mask].abs().max()) < LOGIT_CAP


def _rollout(model, data, seed=0):
    from vespasian.train.ppo import Rollout

    batch, t = data
    g = torch.Generator().manual_seed(seed)
    with torch.no_grad():
        out = model(batch, predict=False)
    logp = torch.log_softmax(out.logits.double(), -1).gather(-1, t["action"][:, None]).squeeze(-1).float()
    return Rollout(batch=batch, actions=t["action"], old_logp=logp, old_value=out.value.float(),
                   advantages=torch.randn(len(batch), generator=g), returns=t["value"], opp_label=t["opp_label"])


def test_an_fp16_update_with_grown_heads_trains_instead_of_being_skipped(data):
    """Defect 1, trainer level: the same PPO update under fp16 autocast [B6] is finite and is not undone."""
    from vespasian.train.ppo import PPOConfig, PPOTrainer

    m = _grown_model()
    ro = _rollout(m, data)
    before = [p.detach().clone() for p in m.parameters()]
    s = PPOTrainer(m, PPOConfig(batch_size=len(ro)), amp=True, seed=1).update(ro)
    assert s["skipped"] is False and s["nonfinite"] == 0
    for k in ("policy_loss", "value_loss", "pred_loss", "entropy", "approx_kl", "grad_norm"):
        assert math.isfinite(s[k]), k
    assert any(not torch.equal(a, b) for a, b in zip(before, m.parameters()))


def test_the_gradient_share_is_a_number_under_fp16_with_grown_heads(data):
    """Defect 2: the share is finite, in [0, 1], and (measured in full precision) the same whether the
    trainer runs under fp16 autocast or not."""
    from vespasian.train.ppo import PPOConfig, PPOTrainer

    m16 = _grown_model()
    m32 = copy.deepcopy(m16)
    ro = _rollout(m16, data)
    s16 = PPOTrainer(m16, PPOConfig(batch_size=len(ro)), amp=True, seed=5).update(ro, measure_share=True)
    s32 = PPOTrainer(m32, PPOConfig(batch_size=len(ro)), amp=False, seed=5).update(ro, measure_share=True)
    assert isinstance(s16["grad_share"], float) and math.isfinite(s16["grad_share"])
    assert 0.0 <= s16["grad_share"] <= 1.0
    assert s16["grad_share"] == pytest.approx(s32["grad_share"], abs=1e-6)


def test_the_gradient_share_is_a_number_at_the_start_too(data):
    """The share of a fresh model under fp16 is a number in [0, 1] (update 0 of that run already was)."""
    from vespasian.model.net import ThinNet
    from vespasian.train.ppo import PPOConfig, PPOTrainer

    torch.manual_seed(3)
    m = ThinNet(width=W)
    ro = _rollout(m, data)
    s = PPOTrainer(m, PPOConfig(batch_size=len(ro)), amp=True, seed=2).update(ro, measure_share=True)
    assert math.isfinite(s["grad_share"]) and 0.0 <= s["grad_share"] <= 1.0


# ---------------------------------------------------------------------------------------------- health watch
def test_skip_watch_fires_after_thirty_minutes_of_skipped_updates_in_a_row():
    from vespasian.selfplay.learner import HEALTH_SKIP_S, SkipWatch

    assert HEALTH_SKIP_S == 30 * 60
    w = SkipWatch()
    assert w.see(0, 30.0, False) is None               # trained; ended at 30 s of training
    for u in range(1, 60):                             # skipped, ending at 60 s ... 1,800 s (29.5 minutes)
        assert w.see(u, 30.0 + 30.0 * u, True) is None
    reason = w.see(60, 30.0 + 30.0 * 60, True)         # 30 minutes after the last update that trained
    assert reason is not None
    assert "health watch" in reason and "update 1 to update 60" in reason and "NaN or infinite" in reason
    assert "30.0 minutes" in reason


def test_skip_watch_is_reset_by_one_update_that_trains():
    from vespasian.selfplay.learner import SkipWatch

    w = SkipWatch(100.0)
    assert w.see(0, 10.0, True) is None
    assert w.see(1, 90.0, True) is None
    assert w.see(2, 95.0, False) is None              # trains: the count starts again
    assert w.see(3, 190.0, True) is None              # 95 s of skipping since update 2
    assert w.see(4, 195.0, True) is not None          # 100 s
    with pytest.raises(ValueError):
        SkipWatch(0)


def test_skip_watch_counts_from_the_start_of_training():
    from vespasian.selfplay.learner import SkipWatch

    w = SkipWatch(60.0)
    assert w.see(0, 59.0, True) is None
    assert "update 0 to update 1" in w.see(1, 60.0, True)


def test_skip_watch_on_the_first_runs_pattern():
    """The first 2.4 run's pattern (updates about 30 s apart; from update 703 almost all skipped, with an
    update that trained now and then): the watch stops it at the first 30-minute stretch with no update that
    trained, instead of the run going on for hours."""
    from vespasian.selfplay.learner import SkipWatch

    good_after_703 = {704, 711, 713, 774, 1243}
    w = SkipWatch()
    stopped = None
    for u in range(1270):
        t = 30.0 * (u + 1)
        skipped = u >= 703 and u not in good_after_703
        r = w.see(u, t, skipped)
        if r is not None:
            stopped = u
            break
    # the first stretch that lasts 30 minutes: updates 714-773 (60 updates of 30 s after update 713 trained)
    assert stopped == 773


def test_a_run_whose_updates_are_all_skipped_stops_itself_and_says_why(tmp_path, monkeypatch):
    """End to end (smoke profile, the real actor, learner process and bridge): with a learning rate so large
    that every update is non-finite and undone, the run stops itself through the health watch, records
    ended_by "health_stop" and the reason, and the error it raises says why."""
    from vespasian.selfplay import run as runmod
    from vespasian.selfplay.attempt import ATTEMPT_1

    monkeypatch.setitem(runmod.PROFILES["smoke"], "health_skip_s", 1.0)
    monkeypatch.setitem(runmod.PROFILES["smoke"], "train_s", 600.0)   # only the watch can end it early
    monkeypatch.setitem(runmod.PROFILES["smoke"], "eval_every_s", 600.0)
    cfg = dataclasses.replace(ATTEMPT_1, width=32, batch_size=512, lr=1e30)
    with pytest.raises(RuntimeError, match="health watch"):
        runmod.run_attempt(1, cfg, out_dir=tmp_path, seed=3, profile="smoke")
    res = json.loads((tmp_path / "attempt-1" / "result.json").read_text())
    assert res["ended_by"] == "health_stop"
    assert "health watch" in res["health_stop"] and "NaN or infinite" in res["health_stop"]
    rows = [json.loads(x) for x in (tmp_path / "attempt-1" / "metrics.jsonl").read_text().splitlines() if x]
    assert rows and all(r["skipped"] for r in rows)
    assert rows[-1]["training_s"] >= 1.0 and res["training_s"] < 600.0
    assert res["checks"]["2.7a"]["status"] != "pass"
