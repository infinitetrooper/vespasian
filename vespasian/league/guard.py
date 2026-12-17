"""Check 6.12: the not-a-number guard [C22], and the checkpoint writer that never writes a bad value.

    NonFinite (ValueError)            a tensor (or number) about to be written or kept is NaN or infinite
    assert_finite(state, what)        walks a state dict (nested dicts, lists, tuples, tensors, numbers) and raises
                                      NonFinite naming the first bad entry
    save_checkpoint(path, model, optimizer, stamp)
                                      {"format", "stamp", "model", "optimizer"} written atomically (a temporary
                                      file beside it, then a rename). Every weight and every optimiser tensor is
                                      checked first: on a bad value NonFinite is raised, nothing is written and any
                                      existing checkpoint at `path` is left untouched.
    load_checkpoint(path, model, optimizer) -> stamp   loads both (checked finite first)
    NanGuard(alert_dir, clock=time.time, window_s=86_400, alert_at=3)
        .step(loss, model, optimizer, reload) -> True (applied) | False (skipped)
            zero the gradients; if the loss is not finite the update is skipped; else backward, and if any
            gradient is not finite it is skipped; else optimizer.step(), and if any weight is then not finite it is
            skipped. A skipped update leaves no bad value in the model: the gradients are cleared and reload()
            (the caller's "load the last checkpoint") is called. The trigger's time (by `clock`) is recorded; when
            the triggers inside the sliding window (now - t <= window_s) number alert_at or more, an alert file
            nan-guard-<unix time>.json is written to alert_dir (reading 17: a sliding 24-hour window of wall-clock
            time; every trigger at or past the 3rd inside the window writes one).
        .triggers   list of trigger times     .alerts   list of alert paths     .events   what each trigger saw
        .to_json() / NanGuard.from_json(d, alert_dir, clock)   the trigger times survive a restart (7.2)
"""
from __future__ import annotations

import json
import math
import os
import time
from pathlib import Path

import torch

CHECKPOINT_FORMAT = "vespasian-checkpoint/1"


class NonFinite(ValueError):
    """A value about to be written or kept is NaN or infinite."""


def _first_bad(obj, where: str):
    if isinstance(obj, torch.Tensor):
        if (obj.is_floating_point() or obj.is_complex()) and obj.numel() and not bool(torch.isfinite(obj).all()):
            return where
        return None
    if isinstance(obj, float):
        return None if math.isfinite(obj) else where
    if isinstance(obj, dict):
        for k, v in obj.items():
            bad = _first_bad(v, f"{where}.{k}" if where else str(k))
            if bad:
                return bad
        return None
    if isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            bad = _first_bad(v, f"{where}[{i}]")
            if bad:
                return bad
    return None


def assert_finite(state, what: str = "state") -> None:
    bad = _first_bad(state, "")
    if bad is not None:
        raise NonFinite(f"{what}: {bad or '(value)'} is not finite (NaN or infinity); nothing is written")


def _cpu(obj):
    if isinstance(obj, torch.Tensor):
        return obj.detach().to("cpu", copy=True)
    if isinstance(obj, dict):
        return {k: _cpu(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_cpu(v) for v in obj]
    if isinstance(obj, tuple):
        return tuple(_cpu(v) for v in obj)
    return obj


def atomic_torch_save(obj, path) -> None:
    """torch.save to a temporary file beside `path`, flushed to disk, then renamed over it."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp{os.getpid()}")
    try:
        with open(tmp, "wb") as fh:
            torch.save(obj, fh)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


def save_checkpoint(path, model, optimizer, stamp) -> None:
    weights = _cpu(model.state_dict())
    opt = _cpu(optimizer.state_dict()) if optimizer is not None else None
    assert_finite(weights, f"checkpoint {Path(path).name} weights")
    assert_finite(opt, f"checkpoint {Path(path).name} optimiser state")
    atomic_torch_save({"format": CHECKPOINT_FORMAT, "stamp": stamp, "model": weights, "optimizer": opt}, path)


def load_checkpoint(path, model, optimizer):
    raw = torch.load(path, map_location="cpu", weights_only=True)
    if raw.get("format") != CHECKPOINT_FORMAT:
        raise ValueError(f"{Path(path).name}: not a {CHECKPOINT_FORMAT} file (format {raw.get('format')!r})")
    assert_finite(raw["model"], f"checkpoint {Path(path).name} weights")
    assert_finite(raw["optimizer"], f"checkpoint {Path(path).name} optimiser state")
    model.load_state_dict(raw["model"])
    if optimizer is not None and raw["optimizer"] is not None:
        optimizer.load_state_dict(raw["optimizer"])
    return raw["stamp"]


def _params(model):
    return [(n, p) for n, p in model.named_parameters()]


class NanGuard:
    def __init__(self, alert_dir, clock=time.time, window_s: float = 86_400, alert_at: int = 3):
        self.alert_dir = Path(alert_dir)
        self.clock = clock
        self.window_s = float(window_s)
        self.alert_at = int(alert_at)
        self.triggers: list[float] = []
        self.alerts: list[Path] = []
        self.events: list[dict] = []
        self.applied = 0

    def _bad_grad(self, model):
        for n, p in _params(model):
            if p.grad is not None and not bool(torch.isfinite(p.grad).all()):
                return n
        return None

    def _bad_weight(self, model):
        for n, t in model.state_dict().items():
            if t.is_floating_point() and not bool(torch.isfinite(t).all()):
                return n
        return None

    def step(self, loss, model, optimizer, reload) -> bool:
        optimizer.zero_grad(set_to_none=True)
        what = None
        if not bool(torch.isfinite(loss.detach()).all()):
            what = "loss"
        else:
            loss.backward()
            bad = self._bad_grad(model)
            if bad is not None:
                what = f"gradient:{bad}"
            else:
                optimizer.step()
                bad = self._bad_weight(model)
                if bad is not None:
                    what = f"weight:{bad}"
        if what is None:
            optimizer.zero_grad(set_to_none=True)
            self.applied += 1
            return True
        optimizer.zero_grad(set_to_none=True)
        reload()
        if self._bad_weight(model) is not None:      # the reload must leave a finite model
            raise NonFinite(f"after the reload the model still holds a non-finite weight ({self._bad_weight(model)})")
        self.record(what)
        return False

    def record(self, what: str) -> list:
        """Count one trigger (an update skipped for a non-finite value, its last good state already restored by the
        caller): its time by `clock`, and an alert file when the triggers inside the sliding window reach alert_at.
        Used by step() and by trainers that skip and restore an update themselves (the league's stand-in trainer:
        Phase 2's PPOTrainer undoes a non-finite update exactly). -> the triggers inside the window."""
        now = float(self.clock())
        self.triggers.append(now)
        self.events.append({"time": now, "what": str(what)})
        recent = [t for t in self.triggers if now - t <= self.window_s]
        if len(recent) >= self.alert_at:
            self._alert(now, recent, str(what))
        return recent

    def _alert(self, now: float, recent: list, what: str) -> None:
        self.alert_dir.mkdir(parents=True, exist_ok=True)
        base = f"nan-guard-{int(now)}"
        path = self.alert_dir / f"{base}.json"
        k = 1
        while path.exists():
            path = self.alert_dir / f"{base}-{k}.json"
            k += 1
        doc = {"kind": "nan-guard", "time": now, "triggers_in_window": len(recent), "window_s": self.window_s,
               "alert_at": self.alert_at, "triggers": recent, "last": what,
               "message": (f"the not-a-number guard skipped {len(recent)} updates within "
                           f"{self.window_s / 3600:g} hours (each time the last checkpoint was reloaded)")}
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(doc, indent=1))
        os.replace(tmp, path)
        self.alerts.append(path)

    def to_json(self) -> dict:
        return {"triggers": list(self.triggers), "alerts": [str(p) for p in self.alerts], "events": list(self.events),
                "window_s": self.window_s, "alert_at": self.alert_at, "applied": self.applied}

    @classmethod
    def from_json(cls, d: dict, alert_dir, clock=time.time) -> "NanGuard":
        g = cls(alert_dir, clock=clock, window_s=d.get("window_s", 86_400), alert_at=d.get("alert_at", 3))
        g.triggers = [float(t) for t in d.get("triggers", [])]
        g.alerts = [Path(p) for p in d.get("alerts", [])]
        g.events = [dict(e) for e in d.get("events", [])]
        g.applied = int(d.get("applied", 0))
        return g


__all__ = ["NonFinite", "assert_finite", "atomic_torch_save", "save_checkpoint", "load_checkpoint", "NanGuard",
           "CHECKPOINT_FORMAT"]


# ---------------------------------------------------------------------------------------------- verify job (6.12)
class _Clock:
    def __init__(self, t: float = 1_000_000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


def run_checks(seed: int, out_dir, dev: bool = True) -> list:
    """6.12: a NaN injected into one update (in the loss, and in one gradient), 5 trials each: skipped, the last
    checkpoint reloaded, training continues; nothing bad is written; the 3rd trigger within 24 hours (simulated
    clock) writes an alert. -> [{"id", "pass", "measured", "threshold"}]"""
    from vespasian.league import model_api
    from vespasian.verify.thresholds6 import THRESHOLDS as T

    M = T["6.12"]
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    cfg = model_api.tiny_config() if dev else model_api.standard_config()

    def loss_of(m, pos):
        logits, value = model_api.forward(m, pos)
        return value.mean() + torch.where(torch.isfinite(logits), logits, torch.zeros_like(logits)).mean()

    def finite(m) -> bool:
        return all(bool(torch.isfinite(p).all()) for p in m.state_dict().values() if p.is_floating_point())

    measured = {}
    for where in ("loss", "gradient"):
        m = model_api.build(cfg, seed=seed)
        opt = torch.optim.Adam(m.parameters(), lr=1e-3)
        pos = model_api.fixed_positions(8, seed % 1_000_003)
        ck = out / f"ckpt-{where}.pt"
        g = NanGuard(out / "alerts-trials", clock=_Clock(), window_s=M["window_s"], alert_at=M["alert_at"])
        ok = 0
        for trial in range(M["trials"]):
            first = g.step(loss_of(m, pos), m, opt, lambda: load_checkpoint(ck, m, opt))
            save_checkpoint(ck, m, opt, stamp={"trial": trial})
            saved = model_api.weights_sha256(m)
            loss = loss_of(m, pos)
            handle = None
            if where == "loss":
                loss = loss * float("nan")
            else:
                handle = next(iter(m.parameters())).register_hook(lambda grad: grad * float("nan"))
            applied = g.step(loss, m, opt, lambda: load_checkpoint(ck, m, opt))
            if handle is not None:
                handle.remove()
            skipped = applied is False and model_api.weights_sha256(m) == saved and finite(m)
            cont = g.step(loss_of(m, pos), m, opt, lambda: load_checkpoint(ck, m, opt)) is True
            ok += bool(first and skipped and cont and model_api.weights_sha256(m) != saved and finite(m))
        measured[where] = {"ok": ok, "trials": M["trials"], "triggers": len(g.triggers)}
    # nothing bad is ever written
    m = model_api.build(cfg, seed=seed)
    opt = torch.optim.Adam(m.parameters(), lr=1e-3)
    ck = out / "ckpt-write.pt"
    save_checkpoint(ck, m, opt, stamp={})
    good = ck.read_bytes()
    with torch.no_grad():
        next(iter(m.parameters())).view(-1)[0] = float("inf")
    try:
        save_checkpoint(ck, m, opt, stamp={})
        refused = False
    except NonFinite:
        refused = True
    measured["bad_write_refused"] = refused and ck.read_bytes() == good and not list(out.glob("*.tmp*"))
    # the alert: triggers at 0, 25, 35 and 40 hours; only the last makes 3 within 24 hours
    m = model_api.build(cfg, seed=seed)
    opt = torch.optim.Adam(m.parameters(), lr=1e-3)
    pos = model_api.fixed_positions(8, seed % 1_000_003)
    ck = out / "ckpt-alert.pt"
    save_checkpoint(ck, m, opt, stamp={})
    clock = _Clock()
    g = NanGuard(out / "alerts", clock=clock, window_s=M["window_s"], alert_at=M["alert_at"])
    alerts_after = []
    for dt in (0, 25, 10, 5):
        clock.t += 3600 * dt
        g.step(loss_of(m, pos) * float("nan"), m, opt, lambda: load_checkpoint(ck, m, opt))
        alerts_after.append(len(g.alerts))
    g2 = NanGuard.from_json(g.to_json(), out / "alerts", clock=clock)
    measured["alerts_after_each_trigger"] = alerts_after
    measured["restart_keeps_triggers"] = g2.triggers == g.triggers
    ok = (all(measured[w]["ok"] == M["trials"] for w in ("loss", "gradient")) and measured["bad_write_refused"]
          and alerts_after == [0, 0, 0, 1] and measured["restart_keeps_triggers"])
    return [{"id": "6.12", "pass": bool(ok), "measured": measured,
             "threshold": {"trials": M["trials"], "alert_at": M["alert_at"], "window_s": M["window_s"]}}]
