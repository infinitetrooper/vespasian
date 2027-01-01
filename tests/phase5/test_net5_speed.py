"""FullNet's learner speed-ups compute the same function (standing rule "Speed up long runs before running them";
the user's rule for the Phase 5 learner speed-up: same parameters, same outputs up to float rounding).

The answer key is tests/phase5/net5_reference.py: the forward code as it was before the speed-ups, run on the same
module instances. On real positions (with opponent arrays, team preview and turns mixed) and on deliberately odd
batches (options and fact rows that are masked out but still referenced, empty actors), FullNet's outputs, the PPO
losses and every parameter's gradient must match the reference:
    CPU, fp32            outputs and losses within 2e-5 (absolute, or relative above 1), every gradient entry within
                         2e-5 x the largest gradient entry of the model
    Mac GPU (MPS), fp32  the same marks x 10 (the GPU's own float rounding; information on the CPU marks is printed)
    MPS, fp16 autocast   information only (printed): the reference and the new code round differently in fp16
"""
from __future__ import annotations

import copy

import pytest
import torch

from tests.phase5.net5_reference import reference_forward

SEED_SPEED_MODEL = 5141
SEED_SPEED_DATA = 5142
TOL = 2e-5


def _training_batch(arrays):
    """A training batch from real positions: the opponent arrays are each position's own options seen from the other
    side (token references moved by 6), so every o_* path runs (as tests/phase5/test_model5.py does)."""
    from vespasian.model5.batch import Batch5, collate5

    b = collate5(arrays)
    out = Batch5({k: v.clone() for k, v in b.items()})
    out["o_sopt_cat"] = b["sopt_cat"].clone()
    for c in (1, 4, 6):
        col = out["o_sopt_cat"][..., c]
        out["o_sopt_cat"][..., c] = torch.where(col > 0, (col - 1 + 6) % 12 + 1, col)
    out["o_sopt_num"] = b["sopt_num"].clone()
    out["o_sopt_mask"] = b["sopt_mask"].clone()
    out["o_joint"] = b["joint"].clone()
    out["o_preview_opt"] = torch.where(b["preview_opt"] > 0, b["preview_opt"] + 6, b["preview_opt"])
    out["o_n"] = b["n"].clone()
    out["o_opt_mask"] = b["opt_mask"].clone()
    return out


def _odd(batch, seed):
    """The same batch with things a fast path must not assume away: slot options masked out (sopt_mask) though legal
    joint rows still use them, fact rows masked out (fact_mask) though option fact links still point at them, links
    to rows past the used ones, and some actors emptied."""
    from vespasian.model5.batch import Batch5
    from vespasian.model5.net import _cols

    g = torch.Generator().manual_seed(seed)
    b = Batch5({k: v.clone() for k, v in batch.items()})
    c = _cols("sopt_cat")
    for pre in ("", "o_"):
        m = b[f"{pre}sopt_mask"]
        b[f"{pre}sopt_mask"] = m & (torch.rand(m.shape, generator=g) > 0.3)
        cat = b[f"{pre}sopt_cat"]
        Fr = b["fact_mask"].shape[1]
        link = cat[..., c["fact_link1"]]
        r = torch.randint(0, Fr + 1, link.shape, generator=g)
        cat[..., c["fact_link1"]] = torch.where(torch.rand(link.shape, generator=g) > 0.7, r, link)
        actor = cat[..., c["actor"]]
        cat[..., c["actor"]] = torch.where(torch.rand(actor.shape, generator=g) > 0.9, torch.zeros_like(actor), actor)
    fm = b["fact_mask"]
    b["fact_mask"] = fm & (torch.rand(fm.shape, generator=g) > 0.2)
    return b


def _ppo_inputs(batch, seed):
    g = torch.Generator().manual_seed(seed)
    B = len(batch)
    n = batch["n"]
    actions = (torch.rand(B, generator=g) * n.float()).long().clamp(max=n - 1)
    old_logp = -torch.rand(B, generator=g) * 3
    adv = torch.randn(B, generator=g)
    ret = torch.rand(B, generator=g)
    on = batch["o_n"]
    label = torch.where(torch.rand(B, generator=g) > 0.2, (torch.rand(B, generator=g) * on.float()).long()
                        .clamp(max=on - 1), torch.full_like(on, -1))
    return actions, old_logp, adv, ret, label


def _diff(x, y):
    """Largest difference of two outputs (absolute, or relative above 1), and whether -inf sits in the same places."""
    x, y = x.detach().float().cpu(), y.detach().float().cpu()
    fx, fy = torch.isfinite(x), torch.isfinite(y)
    if not torch.equal(fx, fy):
        return float("inf")
    if not fx.any():
        return 0.0
    return float(((x[fx] - y[fx]).abs() / y[fx].abs().clamp(min=1.0)).max())


def _compare(model, batch, device, amp=False, seed=SEED_SPEED_DATA):
    """-> {"out": worst output difference, "loss": worst loss difference, "grad": worst gradient difference (relative
    to the parameter's largest gradient entry), "where": the worst gradient's parameter}."""
    from vespasian.train import ppo

    ma = copy.deepcopy(model).to(device).train()
    mb = copy.deepcopy(model).to(device).train()
    b = batch.to(device)
    t = tuple(x.to(device) for x in _ppo_inputs(batch, seed))
    res = {}
    grads = []
    for m, fwd in ((ma, reference_forward), (mb, lambda net, bb: net(bb))):
        with torch.autocast(device_type=torch.device(device).type, dtype=torch.float16, enabled=amp):
            out = fwd(m, b)
            parts = ppo.ppo_losses(out, *t)
            total, _ = ppo._total(parts, 0.01)
        total.backward()
        grads.append({n: p.grad.detach().float().cpu() for n, p in m.named_parameters() if p.grad is not None})
        res.setdefault("outs", []).append(out)
        res.setdefault("parts", []).append([float(x.detach()) for x in parts] + [float(total.detach())])
    (oa, ob), (pa, pb) = res["outs"], res["parts"]
    out_d = max(_diff(getattr(ob, k), getattr(oa, k)) for k in ("logits", "value", "pred_logits"))
    loss_d = max(abs(x - y) / max(1.0, abs(y)) for x, y in zip(pb, pa))
    ga, gb = grads
    assert set(ga) == set(gb), set(ga) ^ set(gb)
    # gradients: the largest difference of any entry, relative to the largest gradient entry of the whole model (a
    # parameter whose gradient is a near-cancelling sum, such as a score bias under a softmax, has rounding errors of
    # the size of its terms, not of its tiny total, so a per-parameter relative mark would measure the cancellation)
    scale = max(float(g.abs().max()) for g in ga.values())
    grad_d, where = 0.0, ""
    for n in ga:
        d = float((gb[n] - ga[n]).abs().max()) / scale
        if d > grad_d:
            grad_d, where = d, n
    return {"out": out_d, "loss": loss_d, "grad": grad_d, "where": where, "grad_scale": scale}


@pytest.fixture(scope="module")
def model():
    from vespasian.model5.net import make_model5

    return make_model5(seed=SEED_SPEED_MODEL)


@pytest.fixture(scope="module")
def tbatch(multi):
    return _training_batch(multi[1])


def test_batch_has_preview_and_turn_positions(tbatch):
    """The comparison covers both kinds of decision."""
    pre = tbatch["preview"]
    assert bool(pre.any()) and bool((~pre).any())


def test_cpu_fp32_same_outputs_losses_and_gradients(model, tbatch):
    r = _compare(model, tbatch, "cpu")
    print("cpu fp32", r)
    assert r["out"] <= TOL and r["loss"] <= TOL and r["grad"] <= TOL, r


def test_cpu_fp32_odd_batches(model, tbatch):
    for s in range(3):
        r = _compare(model, _odd(tbatch, SEED_SPEED_DATA + 10 + s), "cpu", seed=SEED_SPEED_DATA + s)
        print("cpu fp32 odd", s, r)
        assert r["out"] <= TOL and r["loss"] <= TOL and r["grad"] <= TOL, r


def _scorer_kernel(monkeypatch):
    """The option scorers' input by the kernels' layout (on the CPU by PyTorch, tests/phase5/test_metal5.py)."""
    import vespasian.model5.net as net

    for k in ("FAST_GPU", "SCORER_KERNEL"):
        monkeypatch.setattr(net, k, True)


def test_cpu_fp32_with_the_scorers_kernel_layout(model, tbatch, monkeypatch):
    _scorer_kernel(monkeypatch)
    for name, b in {"real": tbatch, "odd": _odd(tbatch, SEED_SPEED_DATA + 10), **_edge_batches(tbatch)}.items():
        r = _compare(model, b, "cpu")
        print("cpu fp32 scorer kernel", name, r)
        assert r["out"] <= TOL and r["loss"] <= TOL and r["grad"] <= TOL, (name, r)


def _subset(batch, keep):
    from vespasian.model5.batch import Batch5

    return Batch5({k: v[keep] for k, v in batch.items()})


def _no_facts(batch):
    """No fact row is pooled or linked: the fast path embeds no fact row at all."""
    from vespasian.model5.batch import Batch5
    from vespasian.model5.net import _cols

    c = _cols("sopt_cat")
    b = Batch5({k: v.clone() for k, v in batch.items()})
    b["fact_mask"] = torch.zeros_like(b["fact_mask"])
    for pre in ("", "o_"):
        b[f"{pre}sopt_cat"][..., c["fact_link1"]] = 0
        b[f"{pre}sopt_cat"][..., c["fact_link2"]] = 0
    return b


def _edge_batches(tbatch):
    pre = tbatch["preview"]
    return {"turns only": _subset(tbatch, ~pre), "preview only": _subset(tbatch, pre), "no facts": _no_facts(tbatch),
            "one position": _subset(tbatch, torch.arange(len(tbatch)) == int(torch.nonzero(~pre)[0]))}


def test_cpu_fp32_edge_batches(model, tbatch):
    """Batches without any team-preview position, with only preview positions, with no fact row read, and with one
    position: the same outputs and gradients, and the same parameters get a gradient (a parameter left without one
    would be skipped by Adam, which is not the same update)."""
    for name, b in _edge_batches(tbatch).items():
        r = _compare(model, b, "cpu")
        print("cpu fp32", name, r)
        assert r["out"] <= TOL and r["loss"] <= TOL and r["grad"] <= TOL, (name, r)


def test_distinct_move_rows(tbatch):
    """unique_move_rows: every row equals its distinct row bit for bit, the distinct rows differ from each other, and
    the test batch does repeat move rows (so the comparisons above cover copying one embedding to many places)."""
    from vespasian.model5.net import unique_move_rows

    first, inv = unique_move_rows(tbatch["move_cat"], tbatch["move_num"])
    rows = torch.cat([tbatch["move_cat"].reshape(-1, tbatch["move_cat"].shape[-1]).double(),
                      tbatch["move_num"].reshape(-1, tbatch["move_num"].shape[-1]).double()], dim=1)
    assert len(first) < len(rows) / 2
    assert torch.equal(rows[first][inv], rows)
    assert torch.equal(inv[first], torch.arange(len(first)))
    assert len(torch.unique(rows[first], dim=0)) == len(first)


def test_precomputed_move_rows_give_the_same_numbers(model, tbatch):
    """The trainer's precomputed distinct move rows (batch keys MOVE_FIRST / MOVE_INV) give exactly the outputs the
    model computes without them."""
    from vespasian.model5.batch import Batch5
    from vespasian.model5.net import MOVE_FIRST, MOVE_INV, unique_move_rows

    m = copy.deepcopy(model).eval()
    b = Batch5(dict(tbatch))
    b[MOVE_FIRST], b[MOVE_INV] = unique_move_rows(tbatch["move_cat"], tbatch["move_num"])
    with torch.no_grad():
        oa, ob = m(tbatch), m(b)
    assert torch.equal(oa.logits, ob.logits) and torch.equal(oa.value, ob.value)
    assert torch.equal(oa.pred_logits, ob.pred_logits)


def test_cpu_fp32_without_packing(model, tbatch, monkeypatch):
    """The path small GPU batches take (every option, fact row and preview row computed, move rows not merged),
    forced on the CPU: the same outputs, losses and gradients."""
    import vespasian.model5.net as net

    monkeypatch.setattr(net, "packs", lambda device, rows: False)
    for name, b in {"real": tbatch, "odd": _odd(tbatch, SEED_SPEED_DATA + 30), **_edge_batches(tbatch)}.items():
        r = _compare(model, b, "cpu")
        print("cpu fp32 unpacked", name, r)
        assert r["out"] <= TOL and r["loss"] <= TOL and r["grad"] <= TOL, (name, r)


def test_eval_mode_and_no_grad_match(model, tbatch):
    """The acting path (eval, no gradient, no opponent arrays) gives the same logits and value too."""
    from vespasian.model5.batch import Batch5

    acting = Batch5({k: v for k, v in tbatch.items() if not k.startswith("o_")})
    m = copy.deepcopy(model).eval()
    with torch.no_grad():
        oa, ob = reference_forward(m, acting), m(acting)
    assert ob.pred_logits is None and oa.pred_logits is None
    assert _diff(ob.logits, oa.logits) <= TOL and _diff(ob.value, oa.value) <= TOL


mps = pytest.mark.skipif(not torch.backends.mps.is_available(), reason="no Mac GPU")


@mps
def test_mps_fp32_same_outputs_losses_and_gradients(model, tbatch):
    import vespasian.model5.net as net

    for pack in (True, False):   # both the large-batch path and the small-batch path, whatever the batch size
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(net, "packs", lambda device, rows: pack)
            for name, b in {"real": tbatch, "odd": _odd(tbatch, SEED_SPEED_DATA + 20),
                            **_edge_batches(tbatch)}.items():
                r = _compare(model, b, "mps")
                print("mps fp32", "packed" if pack else "unpacked", name, r)
                assert r["out"] <= 10 * TOL and r["loss"] <= 10 * TOL and r["grad"] <= 10 * TOL, (name, r)


@mps
def test_mps_fp32_with_the_scorers_kernels(model, tbatch, monkeypatch):
    _scorer_kernel(monkeypatch)
    for name, b in {"real": tbatch, "odd": _odd(tbatch, SEED_SPEED_DATA + 20), **_edge_batches(tbatch)}.items():
        r = _compare(model, b, "mps")
        print("mps fp32 scorer kernel", name, r)
        assert r["out"] <= 10 * TOL and r["loss"] <= 10 * TOL and r["grad"] <= 10 * TOL, (name, r)


@mps
def test_mps_fp16_autocast_information(model, tbatch):
    """Information only: fp16 rounds differently on two different (equal in exact maths) computations."""
    r = _compare(model, tbatch, "mps", amp=True)
    print("mps fp16 autocast (information only)", r)
    assert r["out"] < float("inf") and r["loss"] < float("inf")


@pytest.mark.parametrize("ahead", [True, False])
def test_fast_trainer_on_the_full_model_matches_the_reference(model, tbatch, monkeypatch, ahead):
    """FastPPOTrainer (which hands the model each minibatch's distinct move rows, found on the CPU: for the whole update
    ahead of time, or one minibatch at a time) and the reference PPOTrainer, same FullNet weights and rollout, CPU fp32:
    the same statistics and weights after two updates. The minibatch is shrunk for the test so each pass has several
    minibatches."""
    from vespasian.train import ppo, ppo5
    from vespasian.train.ppo import PPOConfig, PPOTrainer, Rollout

    monkeypatch.setattr(ppo, "MINIBATCH", 48)
    monkeypatch.setattr(ppo5, "MINIBATCH", 48)
    monkeypatch.setattr(ppo5, "PLAN_AHEAD", ahead)
    calls = []
    where, name = (ppo5._net, "first_inv") if ahead else (ppo5, "unique_move_rows")
    real = getattr(where, name)
    monkeypatch.setattr(where, name, lambda *a: calls.append(1) or real(*a))
    cfg = PPOConfig(lr=3e-4, entropy_coef=0.01, batch_size=len(tbatch), gae_lambda=0.95)
    ma, mb = copy.deepcopy(model), copy.deepcopy(model)
    ref, fast = PPOTrainer(ma, cfg, seed=SEED_SPEED_DATA), ppo5.FastPPOTrainer(mb, cfg, seed=SEED_SPEED_DATA)
    for k in range(2):
        actions, old_logp, adv, ret, label = _ppo_inputs(tbatch, SEED_SPEED_DATA + 100 + k)
        ro = Rollout(batch=tbatch, actions=actions, old_logp=old_logp, old_value=torch.rand(len(tbatch)),
                     advantages=adv, returns=ret, opp_label=label)
        sa, sb = ref.update(copy.deepcopy(ro)), fast.update(copy.deepcopy(ro))
        assert sa["minibatches"] == sb["minibatches"] > 2
        for key in ("policy_loss", "value_loss", "pred_loss", "entropy", "approx_kl", "clip_frac", "grad_norm"):
            assert sb[key] == pytest.approx(sa[key], rel=1e-5, abs=1e-6), key
    assert len(calls) == 2 * sb["minibatches"]
    for (n1, p1), (n2, p2) in zip(ma.named_parameters(), mb.named_parameters()):
        assert n1 == n2 and float((p1 - p2).abs().max()) <= 1e-6, n1
