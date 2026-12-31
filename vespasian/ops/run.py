"""The run command (Phase 7): one training run, driven by RUN_DIR/run-config.json, with every Phase 7 guard wired in.

    python -m vespasian.ops.run RUN_DIR [--override REASON]

What it does, in order (docs/verification/phase-7.md, "Code layout", and the after step "run"):
  1. reads run-config.json through runcfg.load (7.0a: the frozen block must equal config.FROZEN) and refuses caching
     "on" and any cache code or module (audit.assert_no_cache, 7.11a); refuses K = null (5.11 fixes K) and a
     "dev_run" block in a configuration not marked "dev": true;
  2. refuses to start while the disk guard reports a reason (7.7b, 7.7c: "a restart while still over the limit is
     refused");
  3. checks that the trainer really uses what the configuration says (check_settings: Phase 5's fast learner, the
     code's clip, discount and prediction weight, the model kind; in a real configuration also Phase 5's formal
     profile, the 4.5-5.5M model size and the live calculator and encoder builds), so the hash stamped into every
     checkpoint describes the real system (7.9); builds the trainer (Phase 5's training system, league/trainer5.py,
     with trainer_options(cfg); the scripted trainer only in a development configuration that asks for it) and the
     League with a RollingStore and the configuration's hash (7.1, 7.2, 7.9); with --override REASON a different hash
     continues as a new segment;
  4. wires the loop's hooks: the heartbeat and roles files (7.3), metrics and the once-a-minute sampler (7.8), the
     throughput alert (7.6), the disk guard (7.7: a PauseRun, which writes a checkpoint, then an alert file and
     exit 3), the discarded-games and draw-rate alerts, the trainer's not-a-number guard files (7.5), a stop alert
     written during the run by another part (a cached-fact difference, 7.11) and the plateau stop alert; the full
     logs A13 keeps (the first 20 gate games against the best per check; training games by the seeded 1-in-1,000
     draw, written by the trainer);
  5. writes start-record.json from the live bridge settings (7.8c) and records every pid it starts (pids.jsonl);
     roles.json names this process "inference" and "gate_runner" (the actor answers the training games here and the
     evaluation games are played here) and the learner's own process "trainer" (Trainer5.pids()).

Exit codes (procs): 0 finished (max_checks / max_seconds of a development run), 3 stopped on purpose (plateau, disk
cap, low free disk, a stop alert, any refusal: never restarted by the supervisor; a refused resume also writes a
"resume_refused" alert), anything else a crash (1, or the
signal), which the supervisor restarts with back-off.

    dev_config(run_seed, k_updates=2, *, gate_pairs=2, eval_pairs=1, rating_pairs=1, round_robin_pairs=0,
               checkpoint_every_s=600, pool="top25", model="tiny", top_choice=False, **dev_run) -> configuration
               (trainer block DEV_TRAINER: Phase 6's development profile, the CPU and lockstep)
    trainer_options(cfg) -> Trainer5's keyword arguments, every one read from the configuration
    league_options(cfg) -> LoopConfig's MD V2 arguments, evaluation_options(cfg) -> play_games' (both {} without "settings")
    check_settings(cfg, root) raises Refused for a setting the trainer would not really use
    Run(run_dir, *, override=None, root=ROOT, limits=None) -> .league, .go() -> exit code
        limits (verify's command-line flags, never in the configuration or its hash): max_checks, max_seconds,
        witness
    main(argv) -> exit code

The "settings" block (a run made from models/<name>.json with layout "v2"; docs/v2-plan.md 2.1 and 2.7) gives the team pack
with its shares, the share of closed sheets, the input profile, the slice floors and start_from. The pack and the odds are
checked against their sha256 at every start; start_from only before a fresh one. Without the block nothing is different.

The "dev_run" block (only with "dev": true; DEV_RUN_KEYS): trainer ("phase5" | "scripted"), player ("engine" |
"scripted"), gate_script {check: rate} and older_rate (scripted player), max_checks, max_seconds, max_in_flight,
chunk_updates, batch (a development PPO batch), sample_every_s, witness (ops.resume witness files), disk_root ("run_dir":
measure the run folder instead of the project), scripted {seconds_per_update, update_sleep_s, nan_at_updates,
discard_every, slow_after_update, slow_factor}.
Injections (only with "dev": true), files in RUN_DIR/inject/:
    disk.json {"project_bytes"?, "free_bytes"?, "after_updates"?}   the disk guard's measurement once the trainer
        has made that many updates (then "active": true is written into the file, so a restart sees it at once)
    alerts.json [{"kind", "message", "after_updates"}]               an alert found during the run (as the cache
        audit would); a stop kind pauses the run
    crash.json {}                                                    exit 1 at once (a crashing run, for 7.4/7.5a)
"""
from __future__ import annotations

import argparse
import functools
import hashlib
import json
import os
import signal
import subprocess
import sys
import threading
import time
import traceback
from fractions import Fraction
from pathlib import Path

from vespasian.ops import pin, procs

ROOT = Path(__file__).resolve().parents[2]
EXIT_OK, EXIT_STOP, EXIT_CRASH = procs.EXIT_OK, procs.EXIT_STOP, 1
TICK_S = 1.0                 # the background ticker's period (sampler, heartbeat refresh, roles scan)
HEARTBEAT_EVERY_S = 5.0      # a heartbeat at least this often, also inside long evaluation calls
ROLES_EVERY_S = 2.0
SELF_TEST_THREADS = 4  # with training games in Rust, self-test games between two models are too: training is paused, so all fast cores are free
GATE_PROGRESS_EVERY_S = 2.0  # play_games' progress callback during evaluation games (the heartbeat's eval_done)
DEV_RUN_KEYS = frozenset({"trainer", "player", "gate_script", "older_rate", "max_checks", "max_seconds",
                          "max_in_flight", "chunk_updates", "batch", "sample_every_s", "witness", "disk_root",
                          "scripted"})
SCRIPTED_KEYS = frozenset({"seconds_per_update", "update_sleep_s", "nan_at_updates", "discard_every",
                           "slow_after_update", "slow_factor"})
TRAINERS = ("phase5", "scripted")
# The trainer block of a development configuration: Phase 6's development profile for Trainer5 (the tiny model on the
# CPU, the learner training only while no game is played, so at most one process is busy besides the workers).
DEV_TRAINER = {"kind": "phase5", "learner": "fast", "device": "cpu", "amp": False, "compile": False, "lockstep": True}
REAL_MAX_IN_FLIGHT = 8 * 32          # games in flight in a real run: 32 per frozen worker (Phase 6's formal value)


class Refused(RuntimeError):
    """The run refuses to start (exit 3; the supervisor does not restart it)."""


# ---------------------------------------------------------------------------------------------- configuration
def dev_config(run_seed: int, k_updates: int = 2, *, gate_pairs: int = 2, eval_pairs: int = 1, rating_pairs: int = 1,
               round_robin_pairs: int = 0, checkpoint_every_s: float = 600, pool: str = "top25", model: str = "tiny",
               top_choice: bool = False, **dev_run) -> dict:
    """A development run configuration ("dev": true). Everything a real configuration holds, with small evaluation
    counts and a "dev_run" block. The frozen block, the opponent mix and the disk limits stay the plan's."""
    from vespasian.ops import runcfg

    unknown = sorted(set(dev_run) - DEV_RUN_KEYS)
    if unknown:
        raise ValueError(f"unknown dev_run keys {unknown} (known: {sorted(DEV_RUN_KEYS)})")
    dev_run.setdefault("trainer", "phase5")
    if dev_run["trainer"] == "scripted":
        dev_run.setdefault("player", "scripted")
        dev_run.setdefault("disk_root", "run_dir")
    cfg = runcfg.template(run_seed=int(run_seed), k_updates=int(k_updates), dev=True,
                          checkpoint_every_s=checkpoint_every_s)
    cfg["pool"] = dict(cfg["pool"], name=pool)
    cfg["model"] = dict(cfg["model"], config=model)
    cfg["gate"] = dict(cfg["gate"], pairs=int(gate_pairs), eval_pairs=int(eval_pairs), rating_pairs=int(rating_pairs),
                       round_robin_pairs=int(round_robin_pairs), top_choice=bool(top_choice))
    cfg["trainer"] = dict(DEV_TRAINER)
    cfg["dev_run"] = dev_run
    return cfg


def _dev_options(cfg: dict) -> dict:
    opts = cfg.get("dev_run")
    if opts is None:
        return {}
    if not cfg["dev"]:
        raise Refused("the configuration has a \"dev_run\" block but is not marked \"dev\": true; a real run takes no "
                      "development options")
    if not isinstance(opts, dict):
        raise Refused("dev_run must be an object")
    unknown = sorted(set(opts) - DEV_RUN_KEYS)
    if unknown:
        raise Refused(f"unknown dev_run keys {unknown}")
    sc = opts.get("scripted") or {}
    if sorted(set(sc) - SCRIPTED_KEYS):
        raise Refused(f"unknown dev_run.scripted keys {sorted(set(sc) - SCRIPTED_KEYS)}")
    if opts.get("trainer", "phase5") not in TRAINERS:
        raise Refused(f"dev_run trainer must be one of {TRAINERS} (the stand-in trainer was removed at integration "
                      f"step 2; Phase 5's trainer is \"phase5\")")
    if opts.get("player", "engine") == "scripted" and opts.get("trainer") != "scripted":
        raise Refused("the scripted player plays only with the scripted trainer")
    return opts


# ---------------------------------------------------------------------------------------------- the trainer's settings
def model_config_of(cfg: dict) -> dict:
    """The model configuration the run's model block names: "standard" = Phase 5's DEFAULT_ARCH with the block's
    width / layers overrides (Phase 5's attempt menu; None = the default), "tiny" = the smallest shape (development)."""
    from vespasian.league import model_api

    mb = cfg.get("model") or {}
    name = mb.get("config", "standard")
    skip = {"skip_empty": True} if mb.get("skip_empty") else {}
    if name == "standard":
        out = {**model_api.standard_config(), **skip}
        for k in ("width", "layers"):
            if mb.get(k) is not None:
                out[k] = int(mb[k])
        return out
    if name == "tiny":
        return {**model_api.tiny_config(), **skip}
    raise Refused(f"unknown model configuration {name!r} (standard or tiny)")


def pool_of(cfg: dict):
    """The team source: None (the whole generator), a pool's name, or a model's pack with its shares (play.pack_pool)."""
    s = cfg.get("settings")
    if s and s["teams"]["source"] == "pack":
        from vespasian.league import play

        return play.pack_pool(s["teams"], s["profile"])
    name = (cfg.get("pool") or {}).get("name", "full")
    return None if name == "full" else name


def _file(name: str, root=ROOT) -> Path:
    """A file the settings name: in this code's folder, or in the project folder a pinned copy was made from (the copy holds
    committed files only)."""
    here = Path(root) / name
    return here if here.is_file() else pin.project_root(root) / name


def league_options(cfg: dict) -> dict:
    s = cfg.get("settings")
    if not s:
        return {}
    return {"closed_share": s["sheets"]["closed_share"], "slice_floor": s["slice_floor"], "profile": s["profile"],
            "start_from": None if s["start_from"] is None else str(_file(s["start_from"])),
            **{k: s[k] for k in ("plateau", "min_gain", "first_updates", "record_every", "misses_join", "gate_benchmark", "gate_benchmark_also") if k in s}}


def evaluation_options(cfg: dict) -> dict:
    """play_games' `rules` and `inputs` for games of the run's model against a bot that are not the loop's own."""
    from vespasian.league import mix_rules

    s = cfg.get("settings")
    if not s:
        return {}
    return {"rules": lambda g: mix_rules.schedule_rules(g, s["sheets"]["closed_share"]), "inputs": {"A": s["profile"]}}


def _check_file(path: Path, sha256, key: str) -> None:
    if not path.is_file():
        raise Refused(f"settings.{key}: no such file: {path}")
    with open(path, "rb") as fh:
        got = hashlib.file_digest(fh, "sha256").hexdigest()
    if sha256 is not None and got != sha256:
        raise Refused(f"settings.{key}: {path} is not the file the run was configured with (its sha256 is {got}, not {sha256})")


def check_model_files(cfg: dict, root=ROOT) -> None:
    """Refused unless the pack and the odds are the files the configuration was made with. At every start, so that a run
    never goes on with other teams or other inputs."""
    s = cfg.get("settings")
    if not s:
        return
    for block, key in ((s["teams"], "pack"), (s["profile"], "buckets"), (s["profile"], "sets")):
        if block.get(key) is not None:
            _check_file(Path(root) / block[key], block.get(f"{key}_sha256"), f"{'teams' if key == 'pack' else 'profile'}.{key}")


def check_start_from(cfg: dict) -> None:
    """Before a fresh start only: afterwards V0 holds the weights and the file is not read again."""
    s = cfg.get("settings") or {}
    if s.get("start_from") is not None:
        _check_file(_file(s["start_from"]), s.get("start_from_sha256"), "start_from")


def max_in_flight_of(cfg: dict) -> int:
    opts = cfg.get("dev_run") or {}
    return int(opts.get("max_in_flight", 1 if cfg.get("dev") else REAL_MAX_IN_FLIGHT))


def trainer_options(cfg: dict) -> dict:
    """Trainer5's keyword arguments, every one read from the configuration (so the configuration hash stamped into
    every checkpoint describes the trainer that really ran, 7.9): the model, the PPO settings (a development
    configuration's dev_run "batch" replaces the batch size), the opponent mix, the pool, the games in flight (the
    trainer block's "games_in_flight", else as many as a self-test plays at once) and the trainer block's
    device, half precision, compilation and lockstep, and, when it names them, the actor's own device ("actor_device")
    and options ("actor": Actor's holding of rows and its reading switches) and the learner's speed switches
    ("learner_options"); and look-ahead in training, when the model settings' look_ahead.train has a depth and a share above 0
    ("look_ahead"). A configuration without those keys gives none of them, so its hash and the trainer it describes are
    what they were."""
    from vespasian.ops import runcfg

    opts = _dev_options(cfg)
    tb = cfg.get("trainer") or {}
    out = {"model_config": model_config_of(cfg),
           "ppo": runcfg.ppo_config(cfg["ppo"], batch_size=opts.get("batch")),
           "opponent_mix": dict(cfg["opponent_mix"]),
           "pool": pool_of(cfg), "max_in_flight": tb.get("games_in_flight", max_in_flight_of(cfg)), "device": tb.get("device"),
           "amp": tb.get("amp"), "compile": tb.get("compile"), "lockstep": bool(tb.get("lockstep", False))}
    if tb.get("actor_device") is not None:
        out["actor_device"] = tb["actor_device"]
    if tb.get("actor") is not None:
        out["actor_options"] = dict(tb["actor"])
    if tb.get("learner_options") is not None:
        out["learner_options"] = dict(tb["learner_options"])
    if tb.get("rust_game_threads") is not None:
        out["rust_game_threads"] = tb["rust_game_threads"]
    if tb.get("end_decided") is not None:
        out["end_decided"] = tb["end_decided"]
    if cfg.get("settings"):
        out["sheets"] = {"closed_share": cfg["settings"]["sheets"]["closed_share"]}
        out["profile"] = dict(cfg["settings"]["profile"])
        if "mid_battle_share" in cfg["settings"]:
            out["mid_battle_share"] = cfg["settings"]["mid_battle_share"]
    if (block := (cfg.get("settings") or {}).get("look_ahead")) is not None:
        from vespasian.lookahead import settings as look_ahead

        if (train := look_ahead.train(block)) is not None:
            out["look_ahead"] = train
    return out


def _speed(cfg: dict) -> dict:
    """What the model's settings file asks for in its "speed" block; {} without one."""
    return (cfg.get("settings") or {}).get("speed") or {}


def check_actor_settings(cfg: dict) -> None:
    """Refused unless the trainer block's optional "actor_device" and "actor" are ones the actor takes. A real
    configuration may only name what a run without them does, or the processor as the actor's device when its model settings
    ask for it ("speed", vespasian/models)."""
    from vespasian.selfplay.actor import check_options, option_defaults

    tb = cfg.get("trainer") or {}
    dev, opts = tb.get("actor_device"), tb.get("actor")
    if dev is not None and dev not in ("cpu", "mps"):
        raise Refused(f"trainer actor_device must be \"cpu\" or \"mps\", got {dev!r}")
    if opts is not None and not isinstance(opts, dict):
        raise Refused(f"trainer actor must be an object of the actor's options, got {opts!r}")
    try:
        opts = check_options(opts)
    except ValueError as e:
        raise Refused(f"trainer actor: {e}") from None
    if opts.get("rust") and (dev or tb.get("device")) != "cpu":
        raise Refused("trainer actor sets rust, which works on the processor: it needs actor_device \"cpu\"")
    if cfg.get("dev"):
        return
    if dev is not None and dev not in (tb.get("device"), _speed(cfg).get("actor_device")):
        raise Refused(f"trainer actor_device is {dev!r}; a real run's actor uses the learner's device "
                      f"({tb.get('device')!r}) unless its model settings ask for another (speed.actor_device)")
    changed = {k: v for k, v in opts.items() if v not in (option_defaults()[k], (_speed(cfg).get("actor") or {}).get(k))}
    if changed:
        raise Refused(f"trainer actor sets {changed}; a real run uses the actor's defaults unless its model settings ask for "
                      "another (speed.actor)")


def check_game_settings(cfg: dict) -> None:
    """Refused when a real run asks for decided games to end early ("end_decided"), or for its training games in Rust ("rust_game_threads"), or for a setting
    that only those have and whose learning test has not passed ("mid_battle_share", "value_lambda"): the user hasn't approved them, and the
    configuration's hash doesn't cover their build."""
    if not cfg.get("dev") and (cfg.get("trainer") or {}).get("rust_game_threads") is not None:
        raise Refused("trainer rust_game_threads: training games in Rust are for development runs until the user approves them")
    if not cfg.get("dev") and (cfg.get("trainer") or {}).get("end_decided") is not None:
        raise Refused("trainer end_decided: ending decided games early is for development runs until its learning test has passed")
    for name, block in (("mid_battle_share", "settings"), ("value_lambda", "ppo")):
        if not cfg.get("dev") and (cfg.get(block) or {}).get(name) is not None:
            raise Refused(f"{block} {name}: for development runs until its learning test has passed")


def check_learner_settings(cfg: dict) -> None:
    """Refused unless the trainer block's optional "learner_options" are the learner's speed switches. A real configuration
    may only name what a run without them does, or what its model settings ask for ("speed", vespasian/models): the others
    that are off wait for a trial on this Mac (docs/decisions.md, "Learner speed work")."""
    from vespasian.selfplay.learner import check_learner_options, learner_options

    opts = (cfg.get("trainer") or {}).get("learner_options")
    if opts is not None and not isinstance(opts, dict):
        raise Refused(f"trainer learner_options must be an object of the learner's options, got {opts!r}")
    try:
        opts = check_learner_options(opts)
    except ValueError as e:
        raise Refused(f"trainer learner_options: {e}") from None
    asked = _speed(cfg).get("learner") or {}
    changed = {k: v for k, v in opts.items() if v not in (learner_options()[k], asked.get(k))}
    if changed and not cfg.get("dev"):
        raise Refused(f"trainer learner_options sets {changed}; a real run uses the learner's defaults: these are not decided")


def check_lr_settings(cfg: dict) -> None:
    """Refused unless the trainer accepts the ppo block's learning-rate settings as they stand. A real configuration must name
    its schedule: "adaptive" (user decision 2026-12-22) or "fixed", a steady rate. No schedule at all (the trainer's default
    is the fixed rate) is for development configurations and tests."""
    from vespasian.ops import runcfg

    p = cfg.get("ppo") or {}
    if not cfg.get("dev") and p.get("lr_schedule") is None:
        raise Refused("the ppo block names no lr_schedule; a real run must: \"adaptive\" (with target_kl, lr_min, lr_max) or "
                      "\"fixed\"")
    try:
        runcfg.ppo_config(p)
    except (KeyError, TypeError, ValueError) as e:
        raise Refused(f"the trainer refuses the configuration's ppo settings: {type(e).__name__}: {e}") from None


def check_settings(cfg: dict, root=ROOT) -> None:
    """Refused for a setting Phase 5's trainer would not really use, so that one configuration file truly drives the
    run and its hash describes the real system (7.9):
      - the code fixes PPO's clip, the discount (1 [C2]) and the prediction weight: a configuration that says otherwise
        is refused (the trainer cannot be told);
      - the learning-rate settings must be ones the trainer accepts, named in a real configuration (check_lr_settings);
      - the trainer block must name Phase 5's training system with its fast learner; the model kind model_api.KIND;
      - its optional actor_device and actor must be ones the actor takes, in a real one its defaults
        or what the model settings' "speed" asks for (check_actor_settings); and its optional learner_options, the learner's,
        by the same rule (check_learner_settings);
      - a real configuration ("dev": false) must use Phase 5's formal profile (runcfg.real_trainer(): no lockstep, its
        half precision and compilation, this Mac's GPU, which must be there), a model of 4.5-5.5M parameters [B6],
        and the live calculator and encoder builds (runcfg.live_builds, stamped, never null);
      - a development configuration may leave the build hashes null; set, they must be the live ones;
      - a real configuration is refused while VESPASIAN_CALC_VERIFY is set (the development switch that loads the
        calculator in verify mode, model_api.facts_option);
      - the pack and the odds of a "settings" block must be the files it was made with (check_model_files)."""
    from vespasian.calc import mode as calc_mode
    from vespasian.league import model_api
    from vespasian.ops import runcfg
    from vespasian.train import ppo as _ppo

    if not cfg.get("dev") and (why := calc_mode.refusal("a real run")):
        raise Refused(why)
    check_model_files(cfg, root)
    p = cfg.get("ppo") or {}
    for key, want in (("clip", _ppo.CLIP), ("discount", 1), ("opp_pred_weight", _ppo.PRED_WEIGHT)):
        if p.get(key) != want:
            raise Refused(f"ppo {key} is {p.get(key)!r}, but the trainer's code fixes it at {want!r}; a configuration "
                          f"cannot change it")
    bs = p.get("batch_size")
    if isinstance(bs, bool) or not isinstance(bs, int) or bs <= 0:
        raise Refused(f"ppo batch_size must be a positive integer (Phase 5's batch of decisions), got {bs!r}")
    check_lr_settings(cfg)
    tb = cfg.get("trainer")
    if not isinstance(tb, dict):
        raise Refused("the configuration has no trainer block ({\"kind\": \"phase5\", \"learner\": \"fast\", "
                      "\"device\", \"amp\", \"compile\", \"lockstep\"})")
    for key, want in (("kind", "phase5"), ("learner", "fast")):
        if tb.get(key) != want:
            raise Refused(f"trainer {key} is {tb.get(key)!r}; the run's trainer is Phase 5's training system with its "
                          f"fast learner ({key} {want!r})")
    check_actor_settings(cfg)
    check_learner_settings(cfg)
    check_game_settings(cfg)
    mk = (cfg.get("model") or {}).get("kind")
    if mk != model_api.KIND:
        raise Refused(f"model kind is {mk!r}, but the model behind the league is {model_api.KIND!r}")
    live = runcfg.live_builds(root)
    if not cfg.get("dev"):
        real = runcfg.real_trainer()
        for key in ("lockstep", "amp", "compile", "device"):
            if tb.get(key) != real[key]:
                raise Refused(f"trainer {key} is {tb.get(key)!r}; a real run uses Phase 5's formal profile ({key} "
                              f"{real[key]!r})")
        if tb["device"] != model_api.play_device():
            raise Refused(f"trainer device {tb['device']!r} is not available on this machine")
        from vespasian.model5.net import ArchError, arch_param_count

        mc = model_config_of(cfg)
        mb = cfg["model"]
        lo, hi = int(mb.get("params_min", 4_500_000)), int(mb.get("params_max", 5_500_000))
        try:
            n = int(arch_param_count(model_api.arch_of(mc)))
        except ArchError as e:
            raise Refused(f"model shape {mc} is not allowed: {e}") from None
        if not lo <= n <= hi or (lo, hi) != (4_500_000, 5_500_000):
            raise Refused(f"the model has {n:,} parameters; a real run's model is 4.5-5.5M ({lo:,}-{hi:,}) [B6]")
        for key, want in live.items():
            if cfg.get(key) != want:
                raise Refused(f"{key} is {cfg.get(key)!r}, but the live build is {want}: a real run is stamped with "
                              f"the builds its workers load")
    else:
        for key, want in live.items():
            if cfg.get(key) is not None and cfg[key] != want:
                raise Refused(f"{key} is {cfg[key]!r}, but the live build is {want}")


def _dev_crash(run_dir: Path) -> bool:
    """A crashing run (inject/crash.json in a development configuration), checked before anything heavy loads."""
    try:
        cfg = json.loads((run_dir / "run-config.json").read_text())
    except (OSError, ValueError):
        return False
    return isinstance(cfg, dict) and cfg.get("dev") is True and (run_dir / "inject" / "crash.json").exists()


class _Inject:
    """Development injections (files in RUN_DIR/inject/); always empty in a real configuration."""

    def __init__(self, run_dir: Path, enabled: bool):
        self.dir = run_dir / "inject"
        self.enabled = enabled

    def _read(self, name):
        if not self.enabled:
            return None
        try:
            return json.loads((self.dir / f"{name}.json").read_text())
        except (OSError, ValueError):
            return None

    def _write(self, name, obj) -> None:
        procs.atomic_json(self.dir / f"{name}.json", obj)

    def disk(self, updates: int) -> dict:
        d = self._read("disk")
        if not isinstance(d, dict):
            return {}
        if not d.get("active"):
            if updates < int(d.get("after_updates", 0) or 0):
                return {}
            d["active"] = True
            self._write("disk", d)
        return {k: int(d[k]) for k in ("project_bytes", "free_bytes") if k in d}

    def alerts_due(self, updates: int) -> list:
        d = self._read("alerts")
        if not isinstance(d, list):
            return []
        due = [a for a in d if not a.get("done") and updates >= int(a.get("after_updates", 0) or 0)]
        if due:
            for a in due:
                a["done"] = True
            self._write("alerts", d)
        return due


class _Episode:
    """An alert written once per episode: when count / total is strictly above the threshold; re-armed once the
    share is back at or below it (the discarded-games rule, applied to the draw and cap rate too)."""

    def __init__(self, alert, kind: str, threshold: float, what: str):
        self.alert, self.kind, self.what = alert, kind, what
        self.threshold = Fraction(str(threshold))
        self.active = False

    def check(self, total: int, count: int):
        above = total > 0 and Fraction(int(count), int(total)) > self.threshold
        if not above:
            self.active = False
            return None
        if self.active:
            return None
        self.active = True
        return self.alert(self.kind, f"{count} of {total} {self.what} ({count / total:.3%}; alert above "
                                     f"{float(self.threshold):.1%})", count=int(count), total=int(total),
                          share=count / total, threshold=float(self.threshold))


# ---------------------------------------------------------------------------------------------- the hooks
def _loop():
    from vespasian.league import loop

    return loop


class _Hooks:
    """The loop's hooks (league/loop.py LoopHooks) for the run. PauseRun is the hooks' way to pause the run cleanly;
    any other error in a hook is not swallowed: it ends the run as a crash (the supervisor restarts it from the newest
    checkpoint), so a monitoring fault is never silent. Only the background ticker records its errors and goes on."""

    def __init__(self, run: "Run"):
        self.r = run

    def before_chunk(self, league) -> None:
        self.r.before_chunk(league)

    def after_chunk(self, league, info: dict) -> None:
        self.r.after_chunk(league, info)

    def on_checkpoint(self, league, sidecar: dict) -> None:
        pass                                     # the rolling store's sidecars are the record

    def on_check(self, league, record: dict) -> None:
        self.r.on_check(league, record)

    def on_event(self, league, event: dict) -> None:
        self.r.note(f"event {event.get('event')} at check {event.get('check')}")


# ---------------------------------------------------------------------------------------------- the run
class Run:
    def __init__(self, run_dir, *, override: str | None = None, root=ROOT, limits: dict | None = None):
        from vespasian.config import FROZEN
        from vespasian.ops import alerts, audit, disk, monitor, runcfg, throughput
        from vespasian.verify.thresholds7 import THRESHOLDS as T

        self.rd = Path(run_dir)
        self.root = Path(root)
        self.cfg = runcfg.load(self.rd / "run-config.json")
        self.opts = _dev_options(self.cfg)
        # verify's harness limits (command-line flags, never part of the configuration or its hash): stop after N
        # checks or S seconds of run time, and write ops.resume witness files beside each rolling checkpoint
        self.limits = {k: v for k, v in dict(limits or {}).items() if v is not None}
        unknown = sorted(set(self.limits) - {"max_checks", "max_seconds", "witness"})
        if unknown:
            raise Refused(f"unknown limits {unknown}")
        self.dev = bool(self.cfg["dev"])
        self.audit = audit.assert_no_cache(self.cfg, self.root)          # 7.11a: caching off, no cache code loaded
        if self.cfg["k_updates"] is None:
            raise Refused("k_updates is null: K is fixed by Phase 5's check 5.11 and must be in run-config.json")
        model = (self.cfg["model"] or {}).get("config", "standard")
        if not self.dev and model != "standard":
            raise Refused(f"a real run uses the standard model, not {model!r}")
        self.kind = self.opts.get("trainer", "phase5")
        if self.kind == "phase5":
            check_settings(self.cfg, self.root)                         # 7.9: the configuration is the real one
        else:
            check_lr_settings(self.cfg)
        self.inject = _Inject(self.rd, self.dev)
        self.alert_dir = self.rd / "alerts"
        self._alerts_mod = alerts
        self._own_alerts: set = set()
        self._lock = threading.Lock()
        self._loop = _loop()
        self.session = self._loop.new_session()
        self.t_start = time.time()
        # ---- the clock: real time; the scripted trainer's fake clock in a scripted development run
        if self.kind == "scripted":
            from vespasian.ops.scripted7 import FakeClock
            self.clock = FakeClock()
        else:
            self.clock = time.monotonic
        # ---- the files every run writes from its first second
        self.hb = procs.Heartbeat(self.rd / "heartbeat.json", self.session)
        self.fields = {"updates": 0, "eval_done": 0, "checks": 0, "decisions": 0}
        self.phase = "start"
        self.counters = {"updates": 0, "decisions": 0, "games": 0, "draws": 0, "capped": 0, "discarded": 0}
        self.eval_discarded = 0
        self._pids_seen: set = set()
        self._node_workers: list = []
        self._role_pids = {"inference": [os.getpid()], "trainer": [os.getpid()], "gate_runner": [os.getpid()]}
        self.rd.mkdir(parents=True, exist_ok=True)
        self.beat("start")
        self._record_pid(os.getpid(), "run")
        self.write_roles()
        # ---- the disk guard (7.7b, 7.7c): refused while over a limit
        dl = self.cfg["disk"]
        droot = self.rd if self.opts.get("disk_root") == "run_dir" else pin.project_root(self.root)
        self._disk = disk
        self.guard = disk.DiskGuard(droot, cap_bytes=dl["cap_bytes"], min_free_bytes=dl["min_free_bytes"],
                                    measure=self._measure, free=self._free, every_s=T["7.7"]["measure_every_s"],
                                    clock=self.clock)
        self._last_measure = None
        why = self.guard.check(force=True)
        if why is not None:
            self.beat("stopped")
            raise Refused(f"the disk guard reports {why['reason']} (project {why['project_bytes']:,} bytes, cap "
                          f"{why['cap_bytes']:,}; free {why['free_bytes']:,}, floor {why['min_free_bytes']:,}); free "
                          f"space, then start the run again")
        # ---- monitoring
        self.metrics = monitor.Metrics(self.rd, self.session)
        self._monitor = monitor
        self.tp = throughput.ThroughputAlert(self.alert, clock=self.clock)
        self.discards = _Episode(self.alert, "discarded_games", T["7.5"]["discarded_above"], "games were discarded")
        self.drawrate = _Episode(self.alert, "draw_rate", T["7.5"]["draw_rate_above"],
                                 "training games were draws or capped")
        self.sample_every_s = float(self.opts.get("sample_every_s", T["7.8"]["sample_every_s"]))
        self.sampler = None                 # made once the league (and its restored counters) exist
        self.league = None
        self._start_recorded = False
        self._stopper = threading.Event()
        self._ticker = None
        self.ticker_errors: list = []
        self._frozen = dict(FROZEN)
        # ---- trainer, player, league
        self._lc = self._loop_config()
        if not (self.rd / "league.json").exists() and not any(self.rd.glob("rolling/*")):
            check_start_from(self.cfg)
        self.trainer = self._build_trainer()
        try:
            self._refresh_trainer_pids()                # roles.json names the learner's own process at once
            self.player = self._build_player()
            self._start_ticker()
            self.league = self._build_league(override)
            self._say_what_an_override_leaves()
        except BaseException:
            self.close()
            raise
        self._backfill_metrics()
        self._disk_sample()
        self.sampler = monitor.Sampler(self.metrics, pids=self._all_pids, every_s=self.sample_every_s,
                                       decisions=lambda: self.counters["decisions"],
                                       games=lambda: self.counters["games"] + self._eval_games(),
                                       draws_capped=lambda: (self.counters["draws"], self.counters["capped"],
                                                             self.counters["games"]))
        self._resume_record()

    def _say_what_an_override_leaves(self) -> None:
        """A new segment (--override) keeps the run's saved learning rate: the configuration's lr is a starting rate."""
        if not self.league.segment_changed:
            return
        want, live = float(self.cfg["ppo"]["lr"]), (self.trainer.state() or {}).get("lr")
        if live is not None and float(live) != want:
            self.note(f"override: the configuration's lr {want!r} is NOT applied: it is only the rate a fresh run starts "
                      f"at. This run goes on from its saved rate {float(live)!r}, which only the adaptive rule changes")

    def _resume_record(self) -> None:
        """verify's witness limit (7.2 and the Phase 9 soak): a run resumed from a rolling checkpoint that has a witness
        compares the witness with what it restored, field by field (ops/resume.py), and appends the result to
        RUN_DIR/resumes.jsonl. Nothing is written without the limit or on a fresh start."""
        meta = self.league.resumed_from if self.league is not None else None
        if not self.limits.get("witness") or meta is None:
            return
        from vespasian.ops import resume

        wp = self.rd / "rolling" / f"witness-{int(meta['seq']):08d}.json"
        try:
            diffs = resume.compare(json.loads(wp.read_text()), resume.fields_of(self.league))
        except (OSError, ValueError) as e:
            diffs = [f"witness unreadable: {type(e).__name__}: {e}"]
        rec = {"session": self.session, "resumed_from_seq": int(meta["seq"]), "checkpoint_time": float(meta["time"]),
               "time": time.time(), "updates": int((self.league.trainer_state or {}).get("updates", 0)),
               "field_differences": diffs, "shuffle_generator": resume.shuffle_report(self.league),
               "learning_rate": resume.rate_report(float(self.cfg["ppo"]["lr"]), (self.trainer.state() or {}).get("lr"))}
        with open(self.rd / "resumes.jsonl", "a") as fh:
            fh.write(json.dumps(rec, default=str) + "\n")

    # ---- building ------------------------------------------------------------------------------------------------
    def _model_config(self) -> dict:
        return model_config_of(self.cfg)

    def _pool(self):
        return pool_of(self.cfg)

    def _max_in_flight(self) -> int:
        return max_in_flight_of(self.cfg)

    def _build_trainer(self):
        if self.kind == "scripted":
            from vespasian.ops.scripted7 import RunScriptedTrainer
            sc = dict(self.opts.get("scripted") or {})
            return RunScriptedTrainer(self.rd, self.cfg["run_seed"], seed=1, clock=self.clock,
                                      nan_at_updates=tuple(sc.pop("nan_at_updates", ()) or ()),
                                      ppo=trainer_options(self.cfg)["ppo"], **sc)
        # Phase 5's training system: the actor in this process, the learner in its own (integration step 2)
        from vespasian.league.trainer5 import Trainer5

        return Trainer5(self.rd, self.cfg["run_seed"], **trainer_options(self.cfg))

    def _build_player(self):
        if self.opts.get("player", "engine") == "scripted":
            from vespasian.league.scripted import ScriptedPlayer
            gs = {int(k): float(v) for k, v in (self.opts.get("gate_script") or {}).items()}
            return ScriptedPlayer(self.trainer, gate=gs, older=float(self.opts.get("older_rate", 0.5)))
        from vespasian.league import play
        if trainer_options(self.cfg).get("rust_game_threads") is None:
            return play.play_games
        return functools.partial(play.play_games, rust_threads=SELF_TEST_THREADS)

    def _loop_config(self):
        from vespasian.ops import runcfg

        g = self.cfg["gate"]
        ppo = runcfg.ppo_config(self.cfg["ppo"])
        v2 = league_options(self.cfg)
        try:
            return self._loop.LoopConfig(
                run_seed=int(self.cfg["run_seed"]), k_updates=int(self.cfg["k_updates"]), pairs=int(g["pairs"]),
                eval_pairs=int(g["eval_pairs"]), rating_pairs=int(g["rating_pairs"]), max_in_flight=self._max_in_flight(),
                pool=self._pool(), model_config=self._model_config(),
                round_robin_pairs=int(g.get("round_robin_pairs", 50)),
                max_checks=self.limits.get("max_checks", self.opts.get("max_checks")),
                max_seconds=self.limits.get("max_seconds", self.opts.get("max_seconds")),
                top_choice=bool(g.get("top_choice", True)),
                lr_bounds=(ppo.lr_min, ppo.lr_max) if ppo.lr_schedule == "adaptive" else None,
                fixed_lr=ppo.lr if ppo.lr_schedule == "fixed" else None, **v2)
        except ValueError as e:
            if not v2:
                raise
            raise Refused(f"the settings do not fit the gate: {e}") from None

    def _build_league(self, override):
        from vespasian.ops import runcfg
        from vespasian.ops.ckpt import RollingStore

        return self._loop.League(
            self.rd, self._lc, self.trainer, player=self._play, clock=self.clock, progress=self.note,
            store=RollingStore(self.rd / "rolling", keep=3), checkpoint_every_s=float(self.cfg["checkpoint_every_s"]),
            chunk_updates=int(self.opts.get("chunk_updates", 1)), hooks=_Hooks(self),
            config_hash=runcfg.config_hash(self.cfg, self.root), config_override=override,
            witness=bool(self.limits.get("witness", self.opts.get("witness", False))), session=self.session)

    # ---- small writers ---------------------------------------------------------------------------------------
    def note(self, msg: str) -> None:
        line = f"[run {time.strftime('%H:%M:%S')}] {msg}"
        print(line, file=sys.stderr, flush=True)
        try:
            with open(self.rd / "run.log", "a") as fh:
                fh.write(line + "\n")
        except OSError:
            pass

    def alert(self, kind: str, message: str, **data):
        p = self._alerts_mod.write_alert(self.alert_dir, kind, message, **data)
        self._own_alerts.add(p.name)
        self.note(f"ALERT {kind}: {message}")
        return p

    def beat(self, phase: str | None = None, **fields) -> None:
        with self._lock:
            if phase is not None:
                self.phase = phase
            self.fields.update(fields)
            self.hb.beat(self.phase, **self.fields)

    def _record_pid(self, pid: int, role: str) -> None:
        if pid in self._pids_seen:
            return
        self._pids_seen.add(pid)
        with open(self.rd / "pids.jsonl", "a") as fh:
            fh.write(json.dumps({"pid": int(pid), "role": role, "session": self.session, "time": time.time()}) + "\n")

    def write_roles(self) -> None:
        with self._lock:
            d = {"node_worker": list(self._node_workers), **{k: list(v) for k, v in self._role_pids.items()},
                 "time": time.time()}
            procs.atomic_json(self.rd / "roles.json", d)
            for role, pids in d.items():
                if role != "time":
                    for p in pids:
                        self._record_pid(p, role)

    def _all_pids(self) -> list:
        return sorted({os.getpid(), *self._node_workers, *[p for v in self._role_pids.values() for p in v]})

    def _scan_workers(self) -> list:
        """This process's own Node workers (children running engine/src/worker.js): the training bridge's and an
        evaluation bridge's alike. Only this process's children are listed."""
        try:
            kids = subprocess.run(["pgrep", "-P", str(os.getpid())], capture_output=True, text=True,
                                  timeout=10).stdout.split()
            if not kids:
                return []
            out = subprocess.run(["ps", "-o", "pid=,command=", "-p", ",".join(kids)], capture_output=True, text=True,
                                 timeout=10).stdout
        except (OSError, subprocess.SubprocessError):
            return list(self._node_workers)
        pids = []
        for line in out.splitlines():
            parts = line.strip().split(None, 1)
            if len(parts) == 2 and parts[0].isdigit() and "worker.js" in parts[1]:
                pids.append(int(parts[0]))
        return sorted(pids)

    def _refresh_trainer_pids(self) -> None:
        tp = getattr(self.trainer, "pids", None)
        if tp is None:
            return
        d = tp() or {}
        changed = False
        for role in ("inference", "trainer", "gate_runner"):
            if d.get(role):
                new = [int(p) for p in d[role]]
                if new != self._role_pids.get(role):
                    self._role_pids[role] = new
                    changed = True
        if changed:
            self.write_roles()

    def _eval_games(self) -> int:
        lg = self.league
        return int(sum((lg.eval_games or {}).values())) if lg is not None else 0

    # ---- disk --------------------------------------------------------------------------------------------------
    def _measure(self, root) -> int:
        inj = self.inject.disk(self.counters["updates"])
        if "project_bytes" in inj:
            return inj["project_bytes"]
        return self._disk.project_bytes(root)

    def _free(self, root) -> int:
        inj = self.inject.disk(self.counters["updates"])
        if "free_bytes" in inj:
            return inj["free_bytes"]
        return self._disk.free_bytes(root)

    def _disk_sample(self) -> None:
        m = self.guard.last_measure
        if not m or m is self._last_measure:
            return
        self._last_measure = m
        lg = self.league
        rt = lg._run_time() if lg is not None else None
        with open(self.rd / "disk-samples.jsonl", "a") as fh:
            fh.write(json.dumps({"t": time.time(), "run_time_s": rt, "project_bytes": m["project_bytes"],
                                 "free_bytes": m["free_bytes"], "session": self.session}) + "\n")

    # ---- the ticker (a background thread: sampler, heartbeat refresh, roles scan) ---------------------------------
    def _start_ticker(self) -> None:
        def body():
            last_beat = last_roles = 0.0
            while not self._stopper.wait(TICK_S):
                try:
                    if self.sampler is not None:
                        self.sampler.tick()
                    now = time.monotonic()
                    if now - last_beat >= HEARTBEAT_EVERY_S:
                        self.beat()
                        last_beat = now
                    if self.kind != "scripted" and now - last_roles >= ROLES_EVERY_S:
                        w = self._scan_workers()
                        if w != self._node_workers:
                            self._node_workers = w
                            self.write_roles()
                        last_roles = now
                except Exception as e:  # noqa: BLE001  (monitoring never stops the run; recorded)
                    self.ticker_errors.append(f"{type(e).__name__}: {e}")
                    del self.ticker_errors[:-20]
        self._ticker = threading.Thread(target=body, name="vespasian-run-ticker", daemon=True)
        self._ticker.start()

    # ---- the player wrapper (evaluation games) --------------------------------------------------------------------
    def _play(self, a, b, sched, **kw):
        label = dict(kw.get("label") or {})
        # the heartbeat says "gate" (and counts eval_done) only inside a check; V0's first measurement at a fresh
        # start is part of "start"
        in_check = self.league is not None and self.league.in_progress is not None
        base = int(self.fields.get("eval_done", 0))
        if in_check:
            self.beat("gate")
            if getattr(self.player, "__name__", "") == "play_games":
                kw["progress"] = lambda done, total: self.beat(eval_done=base + int(done))
                kw["progress_every_s"] = GATE_PROGRESS_EVERY_S
        out = self.player(a, b, sched, **kw)
        if label.get("purpose") != "benchmark":             # for the record only: its games are in no count, so in no alert
            self.eval_discarded += int(out.get("replays", 0) or 0)
        if in_check:
            self.beat(eval_done=base + len(sched))
        if label.get("purpose") == "gate" and label.get("role") == "best":
            self._gate_logs(sched, out, label)
        return out

    def _gate_logs(self, sched, out, label) -> None:
        """A13: the full logs of the first 20 games of a gate check's schedule against the best (the replay record:
        seed, validated teams and every choice, from which `replay` prints the protocol log [A14])."""
        from vespasian.league import names

        c = int(sched[0]["index"])
        d = self.rd / "gamelogs" / "gate" / f"check-{c:04d}"
        d.mkdir(parents=True, exist_ok=True)
        opp = str(label.get("b"))
        for i, (s, g, sc) in enumerate(zip(sched, out["games"], out["scores"])):
            if not self._disk.gate_full_log(i):
                continue
            doc = {"check": c, "game": i, "best": opp if names.number(opp) is None else names.number(opp), "opponent": opp,
                   "challenger": label.get("a"), "session": self.session, "schedule": s, "score": sc,
                   "result": g.get("result"), "reason": g.get("reason"), "turns": g.get("turns"),
                   "replay": g.get("replay")}
            procs.atomic_json(d / f"game-{i:04d}.log", doc)

    # ---- hooks -------------------------------------------------------------------------------------------------
    def _new_stop_alerts(self) -> list:
        """Stop-kind alert files another part of the run wrote during this session (for example a cached fact that
        differs from its recompute, 7.11): they pause the run."""
        out = []
        if not self.alert_dir.is_dir():
            return out
        for p in self.alert_dir.glob("alert-*.json"):
            if p.name in self._own_alerts:
                continue
            try:
                d = json.loads(p.read_text())
            except (OSError, ValueError):
                continue
            if d.get("stop") and float(d.get("time", 0)) >= self.t_start:
                out.append(d)
                self._own_alerts.add(p.name)
        return out

    def before_chunk(self, league) -> None:
        from vespasian.league.loop import PauseRun

        if self.phase != "train":
            # the time since the last sample was not training (a gate check, a start): left out of the norm (7.6)
            self.tp.sample(float(self.clock()), self.counters["decisions"], training=False)
            self.beat("train")
        if not self._start_recorded:
            self._start_record()
        self._refresh_trainer_pids()
        # disk (7.7b, 7.7c): measured at most every 10 minutes of the run's clock
        why = self.guard.check()
        self._disk_sample()
        if why is not None:
            raise PauseRun(why["reason"], **{k: v for k, v in why.items() if k != "reason"})
        # injected alerts (development) and stop alerts from other parts
        for a in self.inject.alerts_due(self.counters["updates"]):
            self.alert(a["kind"], a.get("message", "injected"), injected=True)
            if a["kind"] in self._alerts_mod.STOPS:
                raise PauseRun(a["kind"], alert_written=True)
        for d in self._new_stop_alerts():
            raise PauseRun(d["kind"], alert_written=True, message=d.get("message"))

    def after_chunk(self, league, info: dict) -> None:
        st = info.get("state") or {}
        step = info.get("step")
        c = self.counters
        for k in ("decisions", "games", "draws", "capped", "discarded"):
            c[k] = int(st.get(k, c[k]) or 0)
        if step is not None:
            c["updates"] = int(step)
        self.beat(updates=c["updates"], decisions=c["decisions"])    # 9.2 reads training decisions/s from it
        losses = st.get("losses") or {}
        if step is not None:
            self.metrics.log("losses", int(step), losses)
            self.metrics.log("opp_pred_accuracy", int(step), losses.get("opp_accuracy"))
        self.tp.sample(float(self.clock()), c["decisions"], training=True)
        self.discards.check(c["games"] + self._eval_games() + c["discarded"] + self.eval_discarded,
                            c["discarded"] + self.eval_discarded)
        self.drawrate.check(c["games"], c["draws"] + c["capped"])

    def on_check(self, league, rec: dict) -> None:
        self.fields["checks"] = int(rec["check"])
        self._log_check(rec)
        if "promote" in (rec.get("actions") or []):
            r = league.records[-1]
            self.metrics.log("rating", int(r["version"]), {"rating": r.get("rating"), "check": rec["check"]})
        self.beat()

    def _log_check(self, rec: dict) -> None:
        vb = rec.get("vs_best") or {}
        self.metrics.log("gate_results", int(rec["check"]),
                         {"rate": vb.get("rate"), "games": vb.get("games"), "promoted": rec.get("promoted"),
                          "failed_rule": rec.get("failed_rule"), "attempt": rec.get("attempt"),
                          **({"slices": vb["slices"]} if "slices" in vb else {})})
        if rec.get("yardsticks"):
            self.metrics.log("yardstick_win_rates", int(rec["check"]), rec["yardsticks"])

    def _backfill_metrics(self) -> None:
        """Check-, version- and V0-keyed series: anything committed but not yet logged (a fresh run's V0, or a check
        committed just before a kill) is logged now, so those series have no gap either (7.2d, 7.8a)."""
        lg = self.league
        have = {s: {r["step"] for r in self._monitor.read_series(self.rd, s)}
                for s in ("gate_results", "yardstick_win_rates", "rating")}
        if lg.records and 0 not in have["yardstick_win_rates"]:
            self.metrics.log("yardstick_win_rates", 0, lg.records[0].get("yardsticks"))
        for rec in lg.checks:
            if int(rec["check"]) not in have["gate_results"]:
                self._log_check(rec)
        for r in lg.records:
            if int(r["version"]) not in have["rating"]:
                self.metrics.log("rating", int(r["version"]), {"rating": r.get("rating"),
                                                                "check": r.get("promoted_at_check")})
        self.fields["checks"] = int(lg.state.checks)
        st = lg.trainer_state or {}
        for k in ("decisions", "games", "draws", "capped", "discarded", "updates"):
            if k in st:
                self.counters[k] = int(st[k] or 0)
        self.fields["updates"] = self.counters["updates"]
        self.fields["decisions"] = self.counters["decisions"]

    def _start_record(self) -> None:
        """7.8c: the settings the run really uses, read from the live bridge (the trainer's), against the
        configuration's frozen block."""
        live = getattr(self.trainer, "live_settings", None)
        actual = live() if live is not None else None
        if not actual:
            return
        actual = dict(actual)
        actual.setdefault("trainer", self.kind)
        self._monitor.start_record(self.rd, self.cfg, actual)
        self._start_recorded = True

    # ---- driving ------------------------------------------------------------------------------------------------
    def go(self) -> int:
        from vespasian.league.loop import PauseRun
        from vespasian.league.state import GAIN_STOP, SLICE_STOP, Halted

        try:
            try:
                out = self.league.run()
            except PauseRun as e:
                if not e.data.get("alert_written"):
                    data = {k: v for k, v in e.data.items() if k not in ("alert_written", "message")}
                    self.alert(e.reason, e.data.get("message") or
                               f"the run paused cleanly ({e.reason}): a checkpoint was written and "
                               f"nothing was deleted; it resumes from that checkpoint once the cause is "
                               f"cleared", **data)
                self.beat("paused")
                return EXIT_STOP
            except Halted as e:
                self.note(f"refused: {e}")
                print(f"refused: {e}", file=sys.stderr)
                alert_refused_resume(self.rd, e)
                self.beat("stopped")
                return EXIT_STOP
            if out["ended_by"] == "plateau":
                self.alert("plateau", f"the run stopped on the plateau rule at check {out['checks']}; the best "
                                      f"{self.league.names.word} is {self.league.names.name(out['best'])} (summary.md in the run folder; `python -m "
                                      f"vespasian.league.loop continue {self.rd} --reason ...` continues it)",
                           checks=out["checks"], best=out["best"])
                self.beat("stopped")
                return EXIT_STOP
            if out["ended_by"] == GAIN_STOP:
                self.alert(GAIN_STOP, f"the run stopped at check {out['checks']}: {self.league.gain_reason()}; the best "
                                      f"{self.league.names.word} is {self.league.names.name(out['best'])} (plateau-summary.md in the run folder; `python "
                                      f"-m vespasian.league.loop continue {self.rd} --reason ...` continues it)",
                           checks=out["checks"], best=out["best"])
                self.beat("stopped")
                return EXIT_STOP
            if out["ended_by"] == SLICE_STOP:
                last = self.league.state.history[-1]["failed_rule"]
                self.alert(SLICE_STOP, f"the run stopped at check {out['checks']}: its last {self.league.state.slice_failures()} checks "
                                       f"all beat {self.league.names.name(out['best'])} overall and failed on one kind of sheets ({last}). This is no "
                                       f"plateau: look at the rates by sheets before `python -m vespasian.league.loop continue "
                                       f"{self.rd} --reason ...`", checks=out["checks"], best=out["best"], failed_rule=last)
                self.beat("stopped")
                return EXIT_STOP
            self.beat("stopped")
            self.note(f"finished: {out['ended_by']} after {out['checks']} checks; versions {out['versions']}")
            return EXIT_OK
        finally:
            try:
                self.guard.check(force=True)        # the last disk sample of this session (7.7d); never a pause here
                self._disk_sample()
            except Exception as e:  # noqa: BLE001
                self.note(f"final disk sample failed: {e}")
            self.close()

    def close(self) -> None:
        self._stopper.set()
        if self._ticker is not None:
            self._ticker.join(timeout=10)
            self._ticker = None
        try:
            if self.sampler is not None:
                self.sampler.tick()
        except Exception:  # noqa: BLE001
            pass
        tr = getattr(self, "trainer", None)
        if tr is not None and hasattr(tr, "close"):
            tr.close()


# ---------------------------------------------------------------------------------------------- command line
def _refusals():
    from vespasian.league.loop import LeagueError, UnplayableGame      # the last: in V0's first games, at a fresh start
    from vespasian.league.state import Halted
    from vespasian.ops import audit, runcfg

    return (Refused, runcfg.ConfigError, runcfg.ConfigMismatch, audit.CachingNotBuilt, audit.CachingOff, LeagueError,
            UnplayableGame, Halted, FileNotFoundError)


def alert_refused_resume(rd: Path, e: BaseException) -> None:
    """A run folder that already holds a run was not resumed (exit 3: the supervisor does not try again): one
    "resume_refused" alert file, so `status` shows it. A refused first start writes none: nothing stopped."""
    from vespasian.ops import alerts

    if not any((rd / n).exists() for n in ("league.json", "run-history.json", "rolling")):
        return
    try:
        alerts.write_alert(rd / "alerts", "resume_refused", f"the run was not resumed and is not training "
                           f"({type(e).__name__}: {e}); it is not restarted by itself", error=type(e).__name__)
    except OSError as x:
        print(f"the refusal could not be written as an alert: {x}", file=sys.stderr)


class _Terminated(SystemExit):
    pass


def _on_term(signum, frame):
    raise _Terminated(128 + signum)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m vespasian.ops.run", description=__doc__.split("\n\n")[0])
    ap.add_argument("run_dir")
    ap.add_argument("--override", default=None,
                    help="continue under a different configuration hash, starting a new segment (give the reason)")
    ap.add_argument("--max-checks", type=int, default=None, help="(verify) end after this many gate checks (exit 0)")
    ap.add_argument("--max-seconds", type=float, default=None, help="(verify) end after this much run time (exit 0)")
    ap.add_argument("--witness", action="store_true", default=None,
                    help="(verify) write a witness of the 7.2 fields beside every rolling checkpoint")
    a = ap.parse_args(argv)
    try:
        rd = pin.hand_over(a.run_dir, "vespasian.ops.run", sys.argv[1:] if argv is None else argv)
    except pin.PinError as e:
        print(f"refused: {e}", file=sys.stderr)
        return EXIT_STOP
    limits = {"max_checks": a.max_checks, "max_seconds": a.max_seconds, "witness": a.witness}
    if _dev_crash(rd):
        print("injected crash (inject/crash.json in a development configuration)", file=sys.stderr)
        return EXIT_CRASH
    installed = None
    if threading.current_thread() is threading.main_thread():
        installed = signal.signal(signal.SIGTERM, _on_term)
    try:
        try:
            r = Run(rd, override=a.override, limits=limits)
        except _refusals() as e:
            print(f"refused: {type(e).__name__}: {e}", file=sys.stderr)
            alert_refused_resume(rd, e)
            return EXIT_STOP
        return r.go()
    except _Terminated as e:
        return int(e.code)
    finally:
        if installed is not None:
            signal.signal(signal.SIGTERM, installed)


if __name__ == "__main__":
    try:
        code = main()
    except SystemExit:
        raise
    except BaseException:
        traceback.print_exc()
        code = EXIT_CRASH
    sys.exit(code)
