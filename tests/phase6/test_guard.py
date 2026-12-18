"""Check 6.12: the not-a-number guard [C22]. Written before the code (vespasian/league/guard.py).

Interface:
    guard.NonFinite (ValueError)                 raised when a tensor about to be written is not finite
    guard.assert_finite(state_dict, what)        raises NonFinite naming the first bad tensor
    guard.save_checkpoint(path, model, optimizer, stamp) / guard.load_checkpoint(path, model, optimizer) -> stamp
        atomic write (temporary file, then rename); refuses non-finite weights or optimizer state and leaves any
        existing checkpoint untouched
    guard.NanGuard(alert_dir, clock=time.time, window_s=86_400, alert_at=3)
        .step(loss, model, optimizer, reload) -> True if the update was applied, False if it was skipped:
            backward on loss; if the loss, any gradient or any weight after the step is not finite, the update is
            skipped (no bad value stays in the model), reload() is called to load the last checkpoint, the trigger's
            time is recorded, and at the 3rd trigger within 24 hours (by `clock`) an alert file is written to
            alert_dir (nan-guard-<unix time>.json)
        .triggers -> list of trigger times; .alerts -> list of alert paths
        .to_json() / NanGuard.from_json(d, alert_dir, clock)   (the count survives a restart, 7.2)
"""
from __future__ import annotations

import json

import pytest
import torch

from vespasian.verify.thresholds6 import THRESHOLDS as T

M = T["6.12"]


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


def _setup(tmp_path, seed=1):
    from vespasian.league import model_api

    m = model_api.build(model_api.tiny_config(), seed=seed)
    opt = torch.optim.Adam(m.parameters(), lr=1e-3)
    pos = model_api.fixed_positions(8, seed=3)
    return m, opt, pos


def _loss(m, pos):
    from vespasian.league import model_api

    logits, value = model_api.forward(m, pos)
    return value.mean() + torch.where(torch.isfinite(logits), logits, torch.zeros_like(logits)).mean()


def _finite(m) -> bool:
    return all(torch.isfinite(p).all() for p in m.state_dict().values() if p.is_floating_point())


@pytest.mark.parametrize("where", ["loss", "gradient"])
def test_an_injected_nan_is_skipped_and_the_checkpoint_reloaded_5_of_5(tmp_path, where):
    from vespasian.league import guard, model_api

    m, opt, pos = _setup(tmp_path)
    ck = tmp_path / "ckpt.pt"
    g = guard.NanGuard(tmp_path / "alerts", clock=Clock())
    reloads = []

    def reload():
        reloads.append(1)
        guard.load_checkpoint(ck, m, opt)

    ok = 0
    for trial in range(M["trials"]):
        assert g.step(_loss(m, pos), m, opt, reload) is True                 # a good update is applied
        guard.save_checkpoint(ck, m, opt, stamp={"trial": trial})
        saved = model_api.weights_sha256(m)
        loss = _loss(m, pos)
        handle = None
        if where == "loss":
            loss = loss * float("nan")
        else:                                            # a NaN in one parameter's gradient only
            handle = next(iter(m.parameters())).register_hook(lambda grad: grad * float("nan"))
        applied = g.step(loss, m, opt, reload)
        if handle is not None:
            handle.remove()
        skipped_and_reloaded = (applied is False and model_api.weights_sha256(m) == saved and _finite(m))
        continued = g.step(_loss(m, pos), m, opt, reload) is True and model_api.weights_sha256(m) != saved
        ok += bool(skipped_and_reloaded and continued and _finite(m))
    assert ok == M["trials"]
    assert len(reloads) == M["trials"]
    assert len(g.triggers) == M["trials"]


def test_no_bad_value_is_ever_written(tmp_path):
    from vespasian.league import guard

    m, opt, pos = _setup(tmp_path)
    ck = tmp_path / "ckpt.pt"
    guard.save_checkpoint(ck, m, opt, stamp={})
    good = ck.read_bytes()
    with torch.no_grad():
        next(iter(m.parameters())).view(-1)[0] = float("inf")
    with pytest.raises(guard.NonFinite):
        guard.save_checkpoint(ck, m, opt, stamp={})
    assert ck.read_bytes() == good                       # the old checkpoint is untouched
    assert not list(tmp_path.glob("*.tmp*"))


def test_the_third_trigger_within_24_hours_writes_an_alert(tmp_path):
    from vespasian.league import guard

    m, opt, pos = _setup(tmp_path)
    ck = tmp_path / "ckpt.pt"
    guard.save_checkpoint(ck, m, opt, stamp={})
    clock = Clock()
    g = guard.NanGuard(tmp_path / "alerts", clock=clock)

    def bad():
        g.step(_loss(m, pos) * float("nan"), m, opt, lambda: guard.load_checkpoint(ck, m, opt))

    bad()                                   # t = 0
    clock.t += 3600 * 25
    bad()                                   # t = 25 h: the first is outside the window
    clock.t += 3600 * 10
    bad()                                   # t = 35 h: 2 within 24 h
    assert g.alerts == []
    clock.t += 3600 * 5
    bad()                                   # t = 40 h: 3 within 24 h (25, 35, 40)
    assert len(g.alerts) == 1
    alert = json.loads(g.alerts[0].read_text())
    assert alert["kind"] == "nan-guard" and alert["triggers_in_window"] == M["alert_at"]
    g2 = guard.NanGuard.from_json(g.to_json(), tmp_path / "alerts", clock=clock)
    assert g2.triggers == g.triggers


def test_verify_job_6_12_passes(tmp_path):
    """The verify entry point's job for 6.12 (guard.run_checks) passes, and its scripted alert timing is exact."""
    from vespasian.league import guard

    (r,) = guard.run_checks(60406, tmp_path, dev=True)
    assert r["id"] == "6.12" and r["pass"], r
    assert r["measured"]["alerts_after_each_trigger"] == [0, 0, 0, 1]
    json.dumps(r)
