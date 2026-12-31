"""The Mac GPU's cache is released after a PPO update that leaves more than devmem.SPARE unused bytes in it (decisions.md
"Made during build", 2026-12-21: the MPS cache release; 2026-12-31: only past a limit). Written before the code.

On MPS, PyTorch's caching allocator keeps a block for every differently-sized minibatch it has seen (the move-row
dedup and the batch content give varying shapes), so the driver's memory grew ~1.5-1.8 GiB per update on the full
model while live tensors stayed at ~0.14 GiB; an 8-update benchmark ran out of memory at 20 GiB. Both trainers
(vespasian.train.ppo.PPOTrainer and vespasian.train.ppo5.FastPPOTrainer) go through PPOTrainer.update, which calls
torch.mps.empty_cache() once at its end when the device is MPS, and never otherwise. Releasing cached blocks frees
memory only: no result changes (test_ppo5 and the 5.14 identity keep proving fast == reference).
"""
from __future__ import annotations

import pytest
import torch

from vespasian import devmem

SEED_MPS_CACHE = 51481

_MPS = torch.backends.mps.is_available()


def _rollout(n, seed):
    from vespasian.model.batch import synthetic_batch
    from vespasian.train.ppo import Rollout

    b, t = synthetic_batch(n, seed)
    g = torch.Generator().manual_seed(seed + 1)
    return Rollout(batch=b, actions=t["action"], old_logp=-torch.rand(n, generator=g) * 2,
                   old_value=torch.rand(n, generator=g), advantages=torch.randn(n, generator=g),
                   returns=t["value"], opp_label=t["opp_label"])


def _trainer(cls, device, seed=SEED_MPS_CACHE):
    from vespasian.model.net import ThinNet
    from vespasian.train.ppo import PPOConfig

    torch.manual_seed(seed)
    m = ThinNet(width=32).to(device)
    cfg = PPOConfig(lr=3e-4, entropy_coef=0.01, batch_size=1024, gae_lambda=0.95)
    return cls(m, cfg, device=device, seed=seed)


def _spy(monkeypatch, spare=-1):                 # (-1: every update is past the limit)
    monkeypatch.setattr(devmem, "SPARE", spare)
    calls = []
    real = torch.mps.empty_cache

    def spy():
        calls.append(1)
        if _MPS:
            real()
    monkeypatch.setattr(torch.mps, "empty_cache", spy)
    return calls


def _classes():
    from vespasian.train.ppo import PPOTrainer
    from vespasian.train.ppo5 import FastPPOTrainer
    return (PPOTrainer, FastPPOTrainer)


@pytest.mark.skipif(not _MPS, reason="the Mac's GPU path")
@pytest.mark.parametrize("which", [0, 1], ids=["reference", "fast"])
def test_every_update_releases_the_mps_cache_once(monkeypatch, which):
    tr = _trainer(_classes()[which], "mps")
    calls = _spy(monkeypatch)
    for k in range(3):
        tr.update(_rollout(512, SEED_MPS_CACHE + 10 * k))
        assert len(calls) == k + 1


@pytest.mark.parametrize("which", [0, 1], ids=["reference", "fast"])
def test_a_cpu_update_never_touches_the_mps_cache(monkeypatch, which):
    tr = _trainer(_classes()[which], "cpu")
    calls = _spy(monkeypatch)
    tr.update(_rollout(256, SEED_MPS_CACHE + 1))
    assert calls == []


@pytest.mark.parametrize("unused,released", [(0, False), (devmem.SPARE, False), (devmem.SPARE + 1, True)])
def test_the_cache_is_released_only_past_the_limit(monkeypatch, unused, released):
    calls = []
    monkeypatch.setattr(torch.mps, "empty_cache", lambda: calls.append(1))
    monkeypatch.setattr(torch.mps, "current_allocated_memory", lambda: 5 << 30)
    monkeypatch.setattr(torch.mps, "driver_allocated_memory", lambda: (5 << 30) + unused)
    assert devmem.release_cache("mps") is released and bool(calls) is released


@pytest.mark.skipif(not _MPS, reason="the Mac's GPU path")
def test_a_skipped_update_releases_the_cache_too(monkeypatch):
    """The not-a-number guard's path (a skipped update) ends the same way."""
    tr = _trainer(_classes()[1], "mps")
    calls = _spy(monkeypatch)
    ro = _rollout(512, SEED_MPS_CACHE + 2)
    ro.returns[5] = float("nan")
    assert tr.update(ro)["skipped"]
    assert len(calls) == 1


@pytest.mark.skipif(not _MPS, reason="the Mac's GPU path")
def test_driver_memory_stays_flat_over_updates(monkeypatch):
    """A small full model (width 64, 1 layer) on 200 real positions, batches of 1,024 under fp16 autocast: every
    minibatch has its own distinct-move-row count, so its own shapes. Without the release the driver's memory grew
    ~130 MiB per update (1294, 1430, 1563, 1690, 1821 MiB); now the last update's is not above the first's by more
    than a small margin."""
    from tests.phase5 import learner5
    from vespasian.selfplay.learner import make_model
    from vespasian.train.ppo import PPOConfig
    from vespasian.train.ppo5 import FastPPOTrainer

    data = learner5._Data("full5", 1024, SEED_MPS_CACHE, 200)
    net = make_model(0, SEED_MPS_CACHE, kind="full5", arch={"width": 64, "layers": 1}, any_size=True).to("mps")
    tr = FastPPOTrainer(net, PPOConfig(lr=3e-4, entropy_coef=0.01, batch_size=1024, gae_lambda=0.95), device="mps",
                        amp=True, seed=SEED_MPS_CACHE)
    monkeypatch.setattr(devmem, "SPARE", 32 << 20)
    driver = []
    for k in range(5):
        tr.update(data.rollout(k))
        torch.mps.synchronize()
        driver.append(torch.mps.driver_allocated_memory())
    assert driver[-1] <= driver[0] + (64 << 20), [round(d / 2**20) for d in driver]
