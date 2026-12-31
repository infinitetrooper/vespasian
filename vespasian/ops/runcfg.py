"""Checks 7.9 and 7.0a: one frozen run configuration, its hash, and the run history.

A single file, `run-config.json`, drives a run. It holds the frozen block (config.FROZEN: format, Showdown commit,
8 workers, TCP loopback, full load, 2 PPO passes, the 150-turn cap, draw = 0.5, and the measured speeds), the run
seed, K, the team pool, the model, the PPO settings, the opponent mix, the gate, the checkpoint interval, the disk
limits, the caching state and the calculator's and encoder's build hashes. Its hash is the sha256 of the canonical
JSON of {"config": the configuration, "locks": the sha256 of each of the 4 package lock files}, so changing any
setting or any locked package changes it. The hash is stamped into every rolling checkpoint (ckpt.py, loop.py).

A run made from a model settings file (vespasian/models, layout "v2") also has the optional key "settings": the
model's name, the sha256 of its settings, its input profile, sheets, teams, start_from and slice floors.

Resuming under a different hash is refused (ConfigMismatch, naming both hashes) unless an explicit override reason
is given; the override starts a new numbered segment in `run-history.json`.

    FORMAT, LOCK_FILES, REQUIRED, PLAN (the plan's values a real run may not change)
    ConfigError (ValueError)        a configuration that may not drive a run
    ConfigMismatch (RuntimeError)   resuming under another hash without an override
    template(**overrides) -> dict   a complete configuration (the real run's settings); overrides replace top-level keys
    real_trainer() -> dict          the trainer block of a real run (Phase 5's trainer, its formal profile)
    ppo_config(ppo_block, batch_size=None) -> PPOConfig   the trainer's PPO settings, the learning-rate schedule included
    live_builds(root) -> dict       {"calculator_build_hash", "encoder_build_hash"} of the source trees
    rust_builds(root, trainer)      {"battles_build_hash", "chooser_build_hash"}: those of the Rust libraries the trainer block uses
    validate(cfg) -> cfg            raises ConfigError naming the first problem
    load(path) -> cfg               read + validate
    write(path, cfg)                validate + atomic write (sorted keys)
    canonical(obj) -> str           the canonical JSON the hash is taken over
    lock_hashes(root) -> {path: sha256}
    config_hash(cfg, root) -> hex
    History(run_dir)                run-history.json {"segments": [{"n", "config_hash", "started", "reason",
                                    "previous_hash"}]}; .segments, .current(), .start(hash), .check(hash, override)
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import time
from pathlib import Path

from vespasian.config import FROZEN
from vespasian.verify.thresholds7 import THRESHOLDS as _T

FORMAT = "vespasian-run-config/1"
HISTORY_FORMAT = "vespasian-run-history/1"
LOCK_FILES = tuple(_T["7.9"]["lock_files"])
REQUIRED = ("format", "frozen", "run_seed", "k_updates", "pool", "model", "ppo", "opponent_mix", "gate",
            "checkpoint_every_s", "disk", "caching", "calculator_build_hash", "encoder_build_hash", "dev")
CACHING = ("off", "on")
RUST_BUILDS = ("battles_build_hash", "chooser_build_hash")          # optional: rust_builds

# The plan's values that only a configuration marked "dev": true may change (reading 15).
PLAN = {
    "checkpoint_every_s": _T["7.2"]["checkpoint_every_s"],                      # 600 s [A11]
    "cap_bytes": _T["7.7"]["cap_bytes"],                                        # 50 GB [A13]
    "min_free_bytes": _T["7.7"]["min_free_bytes"],                              # 10 GB free [A13]
}
# The real run's learning rate (user decisions 2026-12-22, docs/decisions.md): the KL-adaptive rule (ppo.next_lr), the only
# thing that changes the rate; the settings of 5.5's attempt 3.
ADAPTIVE_LR = {"lr_schedule": "adaptive", "target_kl": 0.015, "lr_min": 1e-5, "lr_max": 1e-3}
PPO_SETTINGS = {"lr": 3e-4, "entropy_coef": 0.01, "batch_size": 8192, "gae_lambda": 0.95}
PAST_SHARE = 0.2                                                                # [A10], unless a model's settings say otherwise


class ConfigError(ValueError):
    """A configuration that may not drive a run (or a run history that cannot be started)."""


class ConfigMismatch(RuntimeError):
    """The run was checkpointed under another configuration hash and no override was given."""


def real_trainer() -> dict:
    """The trainer block of a real run: league/trainer5.py with its fast learner, on this Mac's GPU, in full precision and
    eager (user decisions 2026-12-20 and 2026-12-21, docs/decisions.md; "amp" is true only where the model's settings say
    speed.learn_half, the user's decision of 2026-12-31), the actor and the learner overlapping (no
    lockstep)."""
    return {"kind": "phase5", "learner": "fast", "device": "mps", "amp": False, "compile": False, "lockstep": False}


def ppo_config(p: dict, batch_size: int | None = None):
    """The trainer's PPOConfig from a configuration's ppo block, the learning-rate schedule included (a block that names none,
    as older development configurations, is the fixed rate; run.check_lr_settings refuses that in a real one)."""
    from vespasian.train.ppo import PPOConfig

    return PPOConfig(lr=float(p["lr"]), entropy_coef=float(p["entropy_coef"]),
                     batch_size=int(p["batch_size"] if batch_size is None else batch_size),
                     gae_lambda=float(p["gae_lambda"]), lr_schedule=p.get("lr_schedule", "fixed"),
                     target_kl=p.get("target_kl"), lr_min=p.get("lr_min"), lr_max=p.get("lr_max"),
                     **{k: p[k] for k in ("accumulate", "passes", "keep", "minibatch") if k in p})


def live_builds(root) -> dict:
    """The calculator's and the encoder's build hashes of the source trees under root: the builds the workers load
    (each add-on refuses to load unless its embedded hash equals its source tree's)."""
    from vespasian.calc.buildhash import build_hash
    from vespasian.rsenc.build import source_hash

    root = Path(root)
    return {"calculator_build_hash": build_hash(root), "encoder_build_hash": source_hash(root)}


def rust_builds(root, trainer: dict | None) -> dict:
    """The builds of the Rust libraries this trainer block uses, by their key in the configuration: {} for a run without them,
    whose configuration (and hash) doesn't name them."""
    from vespasian.rsbattles import build as battles
    from vespasian.rschooser import build as chooser

    t = trainer or {}
    out = {}
    if t.get("rust_game_threads") is not None:
        out["battles_build_hash"] = battles.build_hash(root)
    if (t.get("actor") or {}).get("rust"):
        out["chooser_build_hash"] = chooser.build_hash(root)
    return out


def template(**overrides) -> dict:
    """A complete configuration from config.FROZEN and the plan's values: the real run's settings (integration step 2:
    Phase 5's attempt-1 PPO values with the adaptive learning rate (ADAPTIVE_LR) and the code's clip, discount and
    prediction weight, Phase 5's model and its
    trainer block, real_trainer()). `run_seed` has no default (a run must choose it); `k_updates` is None until 5.11
    fixes K; the build hashes are None until they are stamped (live_builds; a real run refuses null ones)."""
    from vespasian.league import model_api
    from vespasian.train import ppo as _ppo

    cfg = {
        "format": FORMAT,
        "frozen": dict(FROZEN),
        "run_seed": None,
        "k_updates": None,
        "pool": {"name": "full", "species": 100, "random_share": 0.7, "archetype_share": 0.3,
                 "names_hidden_share": 0.25},
        "model": {"config": "standard", "kind": model_api.KIND, "width": None, "layers": None,
                  "params_min": 4_500_000, "params_max": 5_500_000},
        "ppo": {**PPO_SETTINGS, "clip": _ppo.CLIP, "discount": 1, "opp_pred_weight": _ppo.PRED_WEIGHT, **ADAPTIVE_LR},
        "trainer": real_trainer(),
        "opponent_mix": {"past_share": PAST_SHARE, "weighting": "struggle", "max_loaded": 4},
        "gate": {"pairs": 500, "eval_pairs": 500, "rating_pairs": 500, "references": [0, 5, 15]},
        "checkpoint_every_s": PLAN["checkpoint_every_s"],
        "disk": {"cap_bytes": PLAN["cap_bytes"], "min_free_bytes": PLAN["min_free_bytes"]},
        "caching": "off",
        "calculator_build_hash": None,
        "encoder_build_hash": None,
        "dev": False,
    }
    for k, v in overrides.items():
        cfg[k] = copy.deepcopy(v)
    return cfg


def _same(a, b) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    return type(a) is type(b) and a == b


def _number(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def validate(cfg) -> dict:
    if not isinstance(cfg, dict):
        raise ConfigError(f"a run configuration is a JSON object, got {type(cfg).__name__}")
    for k in REQUIRED:
        if k not in cfg:
            raise ConfigError(f"the run configuration lacks the required key {k!r}")
    if cfg["format"] != FORMAT:
        raise ConfigError(f"format is {cfg['format']!r}, not {FORMAT!r}")
    fr = cfg["frozen"]
    if not isinstance(fr, dict):
        raise ConfigError("frozen must be an object holding config.FROZEN")
    for k, v in FROZEN.items():
        if k not in fr:
            raise ConfigError(f"frozen lacks {k!r} (config.FROZEN: {v!r})")
        if not _same(fr[k], v):
            raise ConfigError(f"frozen {k!r} is {fr[k]!r}, but config.FROZEN fixes it at {v!r} (check 7.0a); refused")
    extra = sorted(set(fr) - set(FROZEN))
    if extra:
        raise ConfigError(f"frozen holds keys config.FROZEN does not: {extra}")
    if not isinstance(cfg["dev"], bool):
        raise ConfigError(f"dev must be true or false, got {cfg['dev']!r}")
    dev = cfg["dev"]
    rs = cfg["run_seed"]
    if isinstance(rs, bool) or not isinstance(rs, int) or rs < 0:
        raise ConfigError(f"run_seed must be an integer >= 0, got {rs!r}")
    k = cfg["k_updates"]
    if k is not None and (isinstance(k, bool) or not isinstance(k, int) or k < 1):
        raise ConfigError(f"k_updates must be a positive integer (K from 5.11) or null until it is fixed, got {k!r}")
    if cfg["caching"] not in CACHING:
        raise ConfigError(f"caching must be 'off' or 'on', got {cfg['caching']!r}")
    ce = cfg["checkpoint_every_s"]
    if not _number(ce) or ce <= 0:
        raise ConfigError(f"checkpoint_every_s must be a positive number of seconds, got {ce!r}")
    if not dev and ce != PLAN["checkpoint_every_s"]:
        raise ConfigError(f"checkpoint_every_s is {ce!r}; a real run checkpoints every {PLAN['checkpoint_every_s']} s "
                          f"[A11] (only a configuration marked \"dev\": true may shorten it)")
    disk = cfg["disk"]
    if not isinstance(disk, dict):
        raise ConfigError("disk must be an object {cap_bytes, min_free_bytes}")
    for key in ("cap_bytes", "min_free_bytes"):
        if key not in disk:
            raise ConfigError(f"disk lacks {key!r}")
        v = disk[key]
        if not _number(v) or v <= 0:
            raise ConfigError(f"disk {key} must be a positive number of bytes, got {v!r}")
        if not dev and v != PLAN[key]:
            raise ConfigError(f"disk {key} is {v!r}; a real run uses {PLAN[key]} [A13] (only a configuration "
                              f"marked \"dev\": true may change it)")
    mixc = cfg["opponent_mix"]
    try:
        from vespasian.league.mix import OpponentMix

        OpponentMix(0, **mixc)
    except (TypeError, ValueError) as e:
        raise ConfigError(f"opponent_mix {mixc!r}: {e}") from None
    for key in ("pool", "model", "ppo", "gate"):
        if not isinstance(cfg[key], dict):
            raise ConfigError(f"{key} must be an object")
    for key in ("calculator_build_hash", "encoder_build_hash", *RUST_BUILDS):
        if cfg.get(key) is not None and not isinstance(cfg[key], str):
            raise ConfigError(f"{key} must be a string (or null until the run fills it in)")
    if "settings" in cfg:                               # only a run made from a model settings file has it
        from vespasian import models
        try:
            models.check_run_block(cfg)
        except models.SettingsError as e:
            raise ConfigError(str(e)) from None
    return cfg


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def load(path) -> dict:
    p = Path(path)
    try:
        cfg = json.loads(p.read_text())
    except ValueError as e:
        raise ConfigError(f"{p}: not valid JSON ({e})") from None
    return validate(cfg)


def _atomic_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp-{os.getpid()}")
    try:
        with open(tmp, "w") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


def write(path, cfg) -> Path:
    validate(cfg)
    p = Path(path)
    _atomic_text(p, json.dumps(cfg, indent=1, sort_keys=True) + "\n")
    return p


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def lock_hashes(root) -> dict:
    root = Path(root)
    out = {}
    for rel in LOCK_FILES:
        p = root / rel
        if not p.is_file():
            raise ConfigError(f"lock file {rel} is missing under {root}; the run configuration's hash covers it (7.9)")
        out[rel] = _sha256(p)
    return out


def config_hash(cfg: dict, root) -> str:
    return hashlib.sha256(canonical({"config": cfg, "locks": lock_hashes(root)}).encode()).hexdigest()


# ---------------------------------------------------------------------------------------------- the run history
class History:
    """run-history.json: one numbered segment per configuration hash the run has run under."""

    def __init__(self, run_dir):
        self.path = Path(run_dir) / "run-history.json"
        self.segments: list = []
        if self.path.exists():
            d = json.loads(self.path.read_text())
            if d.get("format", HISTORY_FORMAT) != HISTORY_FORMAT or not isinstance(d.get("segments"), list):
                raise ConfigError(f"{self.path}: not a run history")
            self.segments = [dict(s) for s in d["segments"]]

    def current(self) -> dict | None:
        return dict(self.segments[-1]) if self.segments else None

    def _save(self) -> None:
        _atomic_text(self.path, json.dumps({"format": HISTORY_FORMAT, "segments": self.segments}, indent=1,
                                           sort_keys=True) + "\n")

    def start(self, h: str) -> dict:
        if self.path.exists() or self.segments:
            raise ConfigError(f"{self.path} already exists: this run has a history; resume it instead of starting it")
        if not isinstance(h, str) or not h:
            raise ConfigError("a configuration hash is a non-empty string")
        seg = {"n": 1, "config_hash": h, "started": time.time(), "reason": "start", "previous_hash": None}
        self.segments = [seg]
        self._save()
        return dict(seg)

    def check(self, h: str, override: str | None = None) -> dict:
        cur = self.current()
        if cur is None:
            raise ConfigError(f"{self.path}: no run history to check against (start the run first)")
        if h == cur["config_hash"]:
            return cur
        if override is None:
            raise ConfigMismatch(f"this run was checkpointed under configuration hash {cur['config_hash']} "
                                 f"(segment {cur['n']}), but it is being resumed under {h}; refused. To run under "
                                 f"the new configuration on purpose, give an override reason: it starts segment "
                                 f"{cur['n'] + 1} in {self.path.name}")
        if not isinstance(override, str) or not override.strip():
            raise ConfigError("an override needs a reason (a non-empty string)")
        seg = {"n": int(cur["n"]) + 1, "config_hash": h, "started": time.time(), "reason": override,
               "previous_hash": cur["config_hash"]}
        self.segments.append(seg)
        self._save()
        return dict(seg)


# ---------------------------------------------------------------------------------------------- verify jobs
def _result(cid: str, ok: bool, measured, threshold) -> dict:
    return {"id": cid, "pass": bool(ok), "measured": measured, "threshold": threshold}


def _leaves(d, prefix=()):
    for k, v in d.items():
        if isinstance(v, dict) and v:
            yield from _leaves(v, prefix + (k,))
        else:
            yield prefix + (k,), v


def run_checks(seed: int, out_dir, dev: bool = True, root=None) -> list:
    """7.0a (the frozen block equals config.FROZEN; a configuration that differs, key by key, is refused), 7.9a (the
    hash covers every setting and every lock file, is the same in a fresh process) and 7.9b (a different hash is
    refused, an override starts segment n+1). `root` is the project folder whose lock files are hashed.
    -> [{"id", "pass", "measured", "threshold"}]"""
    import random
    import subprocess
    import sys

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    proj = Path(root) if root is not None else Path(__file__).resolve().parents[2]
    rng = random.Random(seed)
    cfg = template(run_seed=rng.randrange(2**31))
    # ---- 7.0a
    refused, accepted = {}, validate(copy.deepcopy(cfg)) is not None and cfg["frozen"] == dict(FROZEN)
    for k, v in FROZEN.items():
        c = copy.deepcopy(cfg)
        c["frozen"][k] = (v + 1) if _number(v) else f"{v}-other"
        try:
            validate(c)
            refused[k] = False
        except ConfigError as e:
            refused[k] = k in str(e)
    r70 = _result("7.0a", accepted and all(refused.values()) and set(refused) >= set(_T["7.0a"]["frozen_keys"]),
                  {"template_frozen_equals_config": accepted, "refused_when_changed": refused},
                  {"frozen_keys": list(_T["7.0a"]["frozen_keys"])})
    # ---- 7.9a: every setting and every lock file changes the hash; same in a fresh process
    fake = out / "root"
    for rel in LOCK_FILES:
        p = fake / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f"lock {rel} {seed}\n")
    h0 = config_hash(cfg, fake)
    seen, unchanged = {h0}, []
    for path, v in _leaves(cfg):
        c = copy.deepcopy(cfg)
        d = c
        for k in path[:-1]:
            d = d[k]
        d[path[-1]] = (v + 1) if _number(v) else f"x{v}"
        h = config_hash(c, fake)
        if h in seen:
            unchanged.append(".".join(path))
        seen.add(h)
    lock_unchanged = []
    for rel in LOCK_FILES:
        p = fake / rel
        old = p.read_text()
        p.write_text(old + " ")
        if config_hash(cfg, fake) == h0:
            lock_unchanged.append(rel)
        p.write_text(old)
    cpath = out / "run-config.json"
    write(cpath, cfg)
    code = "import sys; from vespasian.ops import runcfg; print(runcfg.config_hash(runcfg.load(sys.argv[1]), sys.argv[2]))"
    fp = subprocess.run([sys.executable, "-c", code, str(cpath), str(proj)], cwd=proj, capture_output=True,
                        text=True, timeout=300)
    fresh = fp.stdout.strip() == config_hash(load(cpath), proj) and fp.returncode == 0
    r79a = _result("7.9a", not unchanged and not lock_unchanged and fresh,
                   {"settings": len(list(_leaves(cfg))), "settings_not_in_hash": unchanged,
                    "locks_not_in_hash": lock_unchanged, "same_in_fresh_process": fresh,
                    "project_hash": config_hash(cfg, proj)},
                   {"lock_files": list(LOCK_FILES)})
    # ---- 7.9b
    hd = out / "history"
    hd.mkdir(parents=True, exist_ok=True)
    hist = History(hd)
    a, b = "a" * 64, "b" * 64
    hist.start(a)
    try:
        hist.check(b)
        named = False
    except ConfigMismatch as e:
        named = a in str(e) and b in str(e)
    seg = hist.check(b, override="7.9b development check")
    again = History(hd)
    ok79b = (named and seg["n"] == 2 and seg["previous_hash"] == a and again.check(b)["n"] == 2
             and [s["n"] for s in again.segments] == [1, 2])
    r79b = _result("7.9b", ok79b, {"refused_naming_both": named, "segments": again.segments}, {})
    return [r70, r79a, r79b]
