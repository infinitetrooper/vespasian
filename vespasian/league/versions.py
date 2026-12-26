"""Check 6.4 (and the stored optimiser state of 6.11): promoted versions on disk.

    FORMAT = "vespasian-version/1"
    META_FIELDS   schema_version, dictionary_sha256, description_sha256, model_config, showdown_commit,
                  yardstick_version, training_step (plus "version", "software" and "saved_at")
    MUST_MATCH    schema_version, dictionary_sha256, description_sha256, showdown_commit, model kind (reading 11:
                  the yardstick version and the training step are information)
    save_version(path, model, *, version, training_step, optimizer_state=None) -> meta
        one torch file {"format", "meta", "weights"}: full-precision (float32) CPU weights, written atomically (a
        temporary file beside it, then a rename). Every weight (and the optimiser state, if given) is checked first:
        a value that is not finite raises guard.NonFinite and nothing at all is written. optimizer_state, if given,
        goes to <path>.optim.pt beside it (written first, atomically); without one any older <path>.optim.pt is
        removed so it can never be mistaken for this version's.
    read_meta(path) -> meta
    load_version(path) -> (model, meta)   VersionMismatch (a ValueError) naming the file, the field, the stored value
        and this build's value when a MUST_MATCH field differs, before any weight is used (another Showdown
        commit with the same Reg M-D rules is no difference: config.same_rules, how V1 loads); the model comes back on
        the CPU in eval mode. model.open_only is True when the version carries an older schema version's stamp that is
        in encoder.schema.OPEN_COMPATIBLE (V1's: open-sheet inputs are the same bytes, closed ones are not): it may
        play open-sheet games only. Saved again, such a model keeps its stamp. False for this build's own stamp
    load_optimizer_state(path) -> dict | None
    optim_path(path) -> Path of the optimiser state beside a version file
"""
from __future__ import annotations

import platform
import subprocess
import time
from pathlib import Path

import torch

from vespasian.config import FROZEN, same_rules
from vespasian.league import guard, model_api
from vespasian.verify.thresholds6 import THRESHOLDS

FORMAT = "vespasian-version/1"
META_FIELDS = ("schema_version", "dictionary_sha256", "description_sha256", "model_config", "showdown_commit",
               "yardstick_version", "training_step")
MUST_MATCH = ("schema_version", "dictionary_sha256", "description_sha256", "showdown_commit", "model_config.kind")
YARDSTICK_VERSION = THRESHOLDS["6.6"]["yardstick_version"]      # the max-damage bot's tag [C3]


class VersionMismatch(ValueError):
    """A stored version was made for other inputs, another simulator or another model than this build's."""


def optim_path(path) -> Path:
    path = Path(path)
    return path.with_name(path.name + ".optim.pt")


def _git_commit() -> str | None:
    from vespasian.ops import pin

    return pin.commit(model_api.ROOT)


def _software() -> dict:
    return {"torch": str(torch.__version__), "python": platform.python_version(), "git": _git_commit()}


def _expected() -> dict:
    s = model_api.schema_stamp()
    return {"schema_version": s["schema_version"], "dictionary_sha256": s["dictionary_sha256"],
            "description_sha256": s["description_sha256"], "showdown_commit": FROZEN["showdown_commit"],
            "model_config.kind": model_api.KIND}


def _open_only(stamp) -> bool:
    from vespasian.encoder.schema import OPEN_COMPATIBLE

    return isinstance(stamp, str) and stamp != model_api.schema_stamp()["schema_version"] and stamp in OPEN_COMPATIBLE


def mark(model, meta: dict):
    """Sets model.open_only from the stamp its file carries (load_version and export.load_model_file)."""
    model.open_only = _open_only(meta["schema_version"])
    model._open_stamp = meta["schema_version"] if model.open_only else None
    return model


def _stored(meta: dict, field: str):
    if field == "model_config.kind":
        cfg = meta.get("model_config")
        return cfg.get("kind") if isinstance(cfg, dict) else None
    return meta.get(field)


def save_version(path, model, *, version: int, training_step: int, optimizer_state=None) -> dict:
    path = Path(path)
    weights = {}
    for k, t in model.state_dict().items():
        t = t.detach().to("cpu", copy=True)
        weights[k] = t.float() if t.is_floating_point() else t
    guard.assert_finite(weights, f"version {path.name} weights")
    opt = None
    if optimizer_state is not None:
        opt = guard._cpu(optimizer_state)
        guard.assert_finite(opt, f"version {path.name} optimiser state")
    stamp = model_api.schema_stamp()
    meta = {
        "version": int(version),
        "schema_version": getattr(model, "_open_stamp", None) or stamp["schema_version"],
        "dictionary_sha256": stamp["dictionary_sha256"],
        "description_sha256": stamp["description_sha256"],
        "model_config": model_api.config_of(model),
        "showdown_commit": FROZEN["showdown_commit"],
        "yardstick_version": YARDSTICK_VERSION,
        "training_step": int(training_step),
        "weights_sha256": model_api.weights_sha256(weights),
        "software": _software(),
        "saved_at": time.time(),
    }
    op = optim_path(path)
    if opt is not None:
        guard.atomic_torch_save({"format": FORMAT + "/optim", "version": int(version), "optimizer": opt}, op)
    elif op.exists():
        op.unlink()
    guard.atomic_torch_save({"format": FORMAT, "meta": meta, "weights": weights}, path)
    return meta


def _raw(path) -> dict:
    raw = torch.load(path, map_location="cpu", weights_only=True)
    if not isinstance(raw, dict) or raw.get("format") != FORMAT:
        fmt = raw.get("format") if isinstance(raw, dict) else type(raw).__name__
        raise VersionMismatch(f"{Path(path).name}: format is {fmt!r}, this build reads {FORMAT!r}")
    return raw


def read_meta(path) -> dict:
    return _raw(path)["meta"]


def check_meta(meta: dict, name: str) -> None:
    """VersionMismatch on the first MUST_MATCH field that differs from this build's value."""
    exp = _expected()
    for field in MUST_MATCH:
        got = _stored(meta, field)
        same = got == exp[field] or (field == "schema_version" and _open_only(got)) or (field == "showdown_commit" and same_rules(got))
        if not same:
            raise VersionMismatch(
                f"{name}: stored version's {field} is {got!r} but this build expects {exp[field]!r}; it was made "
                f"for other inputs, another simulator or another model and is refused rather than played wrongly")


def load_version(path):
    from vespasian.selfplay import gpufault

    path = Path(path)
    raw = _raw(path)
    meta = raw["meta"]
    check_meta(meta, path.name)                       # before any weight is used
    guard.assert_finite(raw["weights"], f"version {path.name} weights")
    model = model_api.build(meta["model_config"], seed=0)
    model.load_state_dict(raw["weights"])
    mark(model, meta)
    model.eval()
    gpufault.mark(model)             # still on the CPU: what a check of it on the GPU compares with
    return model, meta


def load_optimizer_state(path):
    op = optim_path(path)
    if not op.exists():
        return None
    raw = torch.load(op, map_location="cpu", weights_only=True)
    return raw["optimizer"]


__all__ = ["FORMAT", "META_FIELDS", "MUST_MATCH", "VersionMismatch", "save_version", "read_meta", "load_version",
           "load_optimizer_state", "optim_path", "check_meta", "mark"]


# ---------------------------------------------------------------------------------------------- verify jobs (6.4a-c)
def _result(cid: str, ok: bool, measured, threshold) -> dict:
    return {"id": cid, "pass": bool(ok), "measured": measured, "threshold": threshold}


def run_checks(seed: int, out_dir, dev: bool = True) -> list:
    """6.4a-c on the model behind model_api (the tiny configuration in development, the standard one formally).
    -> [{"id", "pass", "measured", "threshold"}]. Writes only under out_dir."""
    import sys

    from vespasian.verify.thresholds6 import THRESHOLDS as T

    M = T["6.4"]
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    cfg = model_api.tiny_config() if dev else model_api.standard_config()
    model = model_api.build(cfg, seed=seed)
    res = []
    # 6.4a
    p = out / "V4.pt"
    meta = save_version(p, model, version=4, training_step=1234)
    exp = _expected()
    missing = [k for k in META_FIELDS if k not in meta]
    raw = torch.load(p, map_location="cpu", weights_only=True)
    wrong = [f for f in MUST_MATCH if _stored(meta, f) != exp[f]]
    fp32 = all(t.dtype == torch.float32 for t in raw["weights"].values() if t.is_floating_point())
    ok = (not missing and not wrong and fp32 and read_meta(p) == meta and raw["format"] == FORMAT
          and meta["training_step"] == 1234 and meta["yardstick_version"] == YARDSTICK_VERSION
          and not list(out.glob("*.tmp*")))
    res.append(_result("6.4a", ok, {"missing": missing, "wrong": wrong, "float32": fp32,
                                     "fields": sorted(meta)}, list(M["meta_fields"])))
    # 6.4b: a fresh process reproduces the outputs on 100 fixed positions
    pos_seed = seed % 1_000_003
    with torch.no_grad():
        logits, value = model_api.forward(model, model_api.fixed_positions(M["positions"], pos_seed))
    code = ("import sys, torch; from vespasian.league import model_api, versions; "
            "m, meta = versions.load_version(sys.argv[1]); "
            "out = model_api.forward(m, model_api.fixed_positions(int(sys.argv[3]), int(sys.argv[4]))); "
            "torch.save({'logits': out[0].detach().float().cpu(), 'value': out[1].detach().float().cpu()}, sys.argv[2])")
    subprocess.run([sys.executable, "-c", code, str(p), str(out / "fresh.pt"), str(M["positions"]), str(pos_seed)],
                   cwd=model_api.ROOT, check=True)
    other = torch.load(out / "fresh.pt", weights_only=True)
    d = 0.0
    for a, b in ((logits.float().cpu(), other["logits"]), (value.float().cpu(), other["value"])):
        if a.shape != b.shape or not torch.equal(torch.isinf(a), torch.isinf(b)):
            d = float("inf")
            break
        fin = ~torch.isinf(a)
        if bool(fin.any()):
            d = max(d, float((a[fin] - b[fin]).abs().max()))
    res.append(_result("6.4b", d <= M["max_diff"], {"positions": int(other["logits"].shape[0]), "max_diff": d},
                       {"positions": M["positions"], "max_diff": M["max_diff"]}))
    # 6.4c: every MUST_MATCH field, changed, is refused naming the field, both values and the file
    bad_values = {"schema_version": "999", "dictionary_sha256": "0" * 64, "description_sha256": "f" * 64,
                  "showdown_commit": "deadbeef", "model_config.kind": "some-other-model"}
    refused = {}
    for field, bad in bad_values.items():
        q = out / "V2.pt"
        save_version(q, model, version=2, training_step=5)
        raw = torch.load(q, map_location="cpu", weights_only=True)
        if field == "model_config.kind":
            raw["meta"]["model_config"] = dict(raw["meta"]["model_config"], kind=bad)
        else:
            raw["meta"][field] = bad
        torch.save(raw, q)
        try:
            load_version(q)
            refused[field] = False
        except VersionMismatch as e:
            msg = str(e)
            refused[field] = field in msg and bad in msg and str(exp[field]) in msg and q.name in msg
    res.append(_result("6.4c", all(refused.values()), refused, "every MUST_MATCH field refused with a clear message"))
    return res
