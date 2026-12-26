"""The Phase 5 runs: the run configuration, the training mix report, the 5.5 learning proof in the real setup (with
5.6-5.9, c9 and the curves) and the 5.10 full-pool check (with 5.11's K). docs/verification/phase-5.md.

Run configuration (5.0a, 5.5c, 5.9a):
    SNAPSHOT_SHARE = 0.2      the training mix [A10]: 80% learner vs learner, 20% learner vs an earlier snapshot.
                              Fixed for Phase 5, not on the attempt menu.
    MENU5 = ("lr", "entropy_coef", "batch_size", "gae_lambda", "width", "depth", "lr_schedule", "target_kl", "lr_min",
             "lr_max")    the last four: the adaptive learning rate (user decision 2026-12-22); fixed by default
                              Phase 2's menu without the snapshot share, plus model depth; width and depth only
                              within the 4.5-5.5M parameter size [B6] (checked by building the model).
    ATTEMPT5_1                attempt 1's values: Phase 2's starting values (lr 3e-4, entropy bonus 0.01, batch 8,192
                              decisions, advantage smoothing 0.95; Phase 2 passed with them, no menu change) and the
                              model's own DEFAULT_ARCH (width and depth None).
    attempt_config5(d) -> dict    a menu-only configuration (ATTEMPT5_1 + d); RunConfigError for any other key,
                              for a snapshot share other than 0.2, or for a bad value.
    run_config5(attempt_cfg, seed, *, pool="reduced" | "full", dev=False) -> dict
        the frozen settings (assert_frozen5: 8 workers, TCP loopback, full load, 2 PPO passes, format, Showdown commit,
        calculator caching off), "snapshot_share": 0.2, "ppo_passes": 2, the menu values, "arch" (the width/depth
        overrides, None = vespasian.model5.net.DEFAULT_ARCH), "params" (when width or depth is set: counted on the
        built model and refused outside 4.5-5.5M), "pool", "holdout" (reduced pool: pick_holdout of the seed derived
        from the run seed, recorded), the model ("full5"), the trainer ("fast"), the rules ("open"), opponent
        prediction on [C9], "dev".
    mix_report(counters) -> {"snapshot_games", "selfplay_games", "share", "passed"}   (5.5c)
        counters = TrainProgram.c; passed = |share - 0.2| <= 0.02 and at least one game of each kind.

The attempts (the actor in this process, the learner in its own, as Phase 2's run.py):
    run_attempt5(k, cfg, out_dir, seed, profile="formal" | "dev") -> result     (5.5-5.9, c9, curves)
        out_dir/attempt-k/{config.json, metrics.jsonl, evals.jsonl, curves.md, result.json, env.jsonl, progress.jsonl,
        snapshots/, weights/, workers/}. Reduced pool: the top 25 of the frozen pool with 3 held out (5.9a); every
        training team comes from the Phase 4 generator in reduced-pool mode (the 22 trained species) and is checked
        for held-out species as it is issued. Full model on the Rust-frame path (Frames5), the learner on FullNet
        with the fast trainer, 80/20 snapshot mix, opponent prediction on. Run end as Phase 2's reading "run end and
        confirmation" with Phase 5's marks: an evaluation every 30 minutes of training (400 games per yardstick),
        a 1,000-game confirmation once both marks held twice in a row, else the final evaluation at 12 hours. Then:
        top-choice rates (5.5d), the final model vs the quarter-way snapshot (5.6), 20,000 held-out self-play
        positions for calibration (5.7a), the hold-out evaluations with names shown and hidden (5.9b), 5.8's
        accuracies and the most-common-action baseline, c9 and the curves beside Phase 2's.
    run_fullpool5(k, cfg, out_dir, seed, profile="formal" | "dev") -> result    (5.10a, 5.11)
        out_dir/fullpool-k/: a 3-hour run from fresh weights on the full 100-entry pool with the full 70/30 generator,
        an evaluation vs random every 30 minutes (curves), the final 1,000 games vs random (trimmed); K from the
        run's own metrics.jsonl (vespasian.selfplay.kfix, the training clock).
    PROFILES5: "formal" (the plan's counts and durations) and "dev" (minutes; never a formal result, says so).

Every run writes progress lines (DIR/progress.jsonl, at least every 60 s: 5.0c) and power and heat readings every 30 s
(env.jsonl). The health watch of Phase 2 (learner.SkipWatch, 30 minutes of skipped updates) stops a run and says why.
"""
from __future__ import annotations

import json
import math
import multiprocessing as mp
import re
import threading
import time
import traceback
from collections import Counter
from pathlib import Path

import torch

from vespasian.calc import seeds as seedlib
from vespasian.config import FROZEN, OPERATING_POINT, run_config
from vespasian.envlog import EnvLogger
from vespasian.eval.calibration import calibration
from vespasian.eval.schedule import pair_schedule
from vespasian.eval.stats import summarize
from vespasian.selfplay.actor import Actor, HoldoutProgram, MatchProgram, SideRole, TrainProgram, subseed
from vespasian.selfplay.run import _check, _fmt_rate, _jsonl, env_summary
from vespasian.selfplay.trajectory import FINISH_REASONS
from vespasian.teams5 import TeamStream, assert_no_holdout, pick_holdout
from vespasian.verify.thresholds5 import THRESHOLDS

T = THRESHOLDS
ROOT = Path(__file__).resolve().parents[2]
SNAPSHOT_SHARE = 0.2
MENU5 = ("lr", "entropy_coef", "batch_size", "gae_lambda", "width", "depth", "lr_schedule", "target_kl", "lr_min",
         "lr_max")
# lr_schedule..lr_max: the adaptive learning rate, added to the menu by user decision 2026-12-22 (decisions.md
# "Adaptive learning rate"); the defaults are the fixed rate, so attempts 1 and 2 read the same as when they ran
ATTEMPT5_1 = {"lr": 3e-4, "entropy_coef": 0.01, "batch_size": 8192, "gae_lambda": 0.95, "width": None, "depth": None,
              "lr_schedule": "fixed", "target_kl": None, "lr_min": None, "lr_max": None}
YARDSTICKS = ("random", "maxdamage")
PHASE2_REPORT = ROOT / "docs" / "verification" / "phase-2.md"
MANIFEST = ROOT / "calc" / "manifest.json"
BYTES_PER_DECISION = 24_000   # ring room per decision: wire blocks measured 14.9 KB mean, 30.5 KB max (49 positions), plus
#                               the opponent arrays; records vary in size, so the ring holds 2.5 batches of the mean
PROGRESS_EVERY_S = T["5.0c"]["progress_every_s"]

assert SNAPSHOT_SHARE == T["5.5c"]["snapshot_share"]

PROFILES5 = {
    "formal": {
        "train_s": T["5.5a"]["max_training_h"] * 3600, "eval_every_s": 30 * 60, "eval_games": 400,
        "final_games": T["5.5a"]["games"], "top_games": T["5.5a"]["games"], "s6_games": T["5.6"]["games"],
        "holdout_positions": T["5.7a"]["positions"], "holdout_eval_games": T["5.9b"]["games"],
        "label_decisions": T["5.8a"]["decisions"],
        "snapshot_every_s": 15 * 60, "games_per_worker": 32, "workers": FROZEN["workers"], "env_every_s": 30,
        "amp": False, "compile": False, "eval_teams": 64, "fullpool_train_s": T["5.10a"]["training_h"] * 3600,
        "fullpool_final_games": T["5.10a"]["games"], "batch_size": None, "health_skip_s": T["5.0c"]["health_skip_s"],
        "k_window_s": T["5.11"]["window_s"],
    },
    "dev": {
        "train_s": 150.0, "eval_every_s": 60.0, "eval_games": 8, "final_games": 16, "top_games": 8, "s6_games": 8,
        "holdout_positions": 120, "holdout_eval_games": 8, "label_decisions": 100, "snapshot_every_s": 30.0,
        "games_per_worker": 6,
        "workers": 2, "env_every_s": 30, "amp": False, "compile": False, "eval_teams": 12,
        "fullpool_train_s": 150.0, "fullpool_final_games": 16, "batch_size": 512,
        "health_skip_s": T["5.0c"]["health_skip_s"],
        "k_window_s": 60.0,   # development only: K's arithmetic on the last minute of a minutes-long log, never K
    },
}
EARLY_END_IN_A_ROW = 2   # Phase 2's reading "run end and confirmation"


class RunConfigError(ValueError):
    """A Phase 5 run configuration that the plan does not allow (off the menu, a snapshot share, a model size)."""


# ------------------------------------------------------------------------------------------- configuration
def _num(name, v, lo=None, hi=None, lo_open=False):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise RunConfigError(f"{name} must be a finite number, got {v!r}")
    if lo is not None and (v <= lo if lo_open else v < lo):
        raise RunConfigError(f"{name} must be {'>' if lo_open else '>='} {lo}, got {v!r}")
    if hi is not None and v > hi:
        raise RunConfigError(f"{name} must be <= {hi}, got {v!r}")
    return float(v)


def _pos_int(name, v):
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, int) or v <= 0:
        raise RunConfigError(f"{name} must be a positive integer, got {v!r}")
    return v


def attempt_config5(d=None) -> dict:
    d = dict(d or {})
    if "snapshot_share" in d:
        if d["snapshot_share"] != SNAPSHOT_SHARE:
            raise RunConfigError(f"snapshot_share is fixed at {SNAPSHOT_SHARE} in Phase 5 [A10] and is not on the "
                                 f"attempt menu; got {d['snapshot_share']!r}")
        d.pop("snapshot_share")
    off = sorted(k for k in d if k not in MENU5)
    if off:
        raise RunConfigError(f"not on the Phase 5 attempt menu: {off} (the menu is {list(MENU5)}; snapshot_share is "
                             f"fixed at {SNAPSHOT_SHARE} [A10])")
    cfg = dict(ATTEMPT5_1, **d)
    _num("lr", cfg["lr"], 0, lo_open=True)
    _num("entropy_coef", cfg["entropy_coef"], 0)
    _pos_int("batch_size", cfg["batch_size"])
    _num("gae_lambda", cfg["gae_lambda"], 0, 1)
    _pos_int("width", cfg["width"])
    _pos_int("depth", cfg["depth"])
    for k in ("lr", "entropy_coef", "gae_lambda"):
        cfg[k] = float(cfg[k])
    for k in ("target_kl", "lr_min", "lr_max"):
        if cfg[k] is not None:
            cfg[k] = _num(k, cfg[k], 0, lo_open=True)
    try:
        ppo_config5(cfg, batch_size=cfg["batch_size"])   # the trainer's own checks of the schedule's settings
    except ValueError as e:
        raise RunConfigError(str(e)) from None
    return cfg


def ppo_config5(menu: dict, batch_size: int):
    """The trainer's PPOConfig for a menu configuration (batch_size: the profile's, else the menu's)."""
    from vespasian.train.ppo import PPOConfig

    return PPOConfig(lr=menu["lr"], entropy_coef=menu["entropy_coef"], batch_size=int(batch_size),
                     gae_lambda=menu["gae_lambda"], lr_schedule=menu.get("lr_schedule", "fixed"),
                     target_kl=menu.get("target_kl"), lr_min=menu.get("lr_min"), lr_max=menu.get("lr_max"))


def arch_of(cfg: dict) -> dict | None:
    """The width/depth overrides of a menu configuration as part A's model arch ({"width", "layers"}: the menu's
    "depth" is the model's number of transformer layers); None = the model's DEFAULT_ARCH."""
    a = {}
    if cfg.get("width") is not None:
        a["width"] = int(cfg["width"])
    if cfg.get("depth") is not None:
        a["layers"] = int(cfg["depth"])
    return a or None


def model_params(arch: dict | None) -> int:
    from vespasian.model5.net import arch_param_count

    return int(arch_param_count(arch))


def check_model_size(arch: dict | None) -> int:
    from vespasian.model5.net import ArchError

    lo, hi = T["5.1a"]["min_params"], T["5.1a"]["max_params"]
    try:
        n = model_params(arch)
    except ArchError as e:
        raise RunConfigError(f"model shape {arch} is not allowed: {e}") from None
    if not lo <= n <= hi:
        raise RunConfigError(f"model size {n:,} parameters with {arch} is outside 4.5-5.5M ({lo:,}-{hi:,}) [B6]; "
                             f"width and depth may change only within that size")
    return n


def caching_state() -> str:
    """5.0a: the calculator runs uncached (Phase 3 built it without a cache). If Phase 3's manifest ever records a
    cache, the 1-in-1,000 uncached audit of 3.18 would have to run in every training run; it is not built, so such a
    run is refused."""
    if MANIFEST.exists():
        try:
            m = json.loads(MANIFEST.read_text())
        except ValueError as e:
            raise RunConfigError(f"calc/manifest.json can't be read ({e})") from None
        for k in ("caching", "cache"):
            v = m.get(k) if isinstance(m, dict) else None
            if v not in (None, False, "off", "none"):
                raise RunConfigError(f"calc/manifest.json says the calculator caches ({k}: {v!r}); Phase 5 runs need the "
                                     f"uncached calculator or 3.18's 1-in-1,000 audit wired into every run (B7 amended)")
    return "off"


def assert_frozen5(cfg: dict | None = None) -> dict:
    """5.0a: the frozen settings every Phase 5 run relies on, asserted before it starts."""
    from vespasian.selfplay.run import assert_frozen

    s = assert_frozen(cfg or run_config())
    caching = caching_state()
    return {**s, "caching": caching}


def run_config5(attempt_cfg, seed: int, *, pool: str = "reduced", dev: bool = False) -> dict:
    if pool not in ("reduced", "full"):
        raise RunConfigError(f"pool must be 'reduced' or 'full', got {pool!r}")
    menu = attempt_config5(attempt_cfg)
    arch = arch_of(menu)
    frozen = assert_frozen5(run_config(seed=int(seed) % 2**31))
    cfg = {"phase": 5, "seed": int(seed), "pool": pool, "dev": bool(dev), "snapshot_share": SNAPSHOT_SHARE,
           "ppo_passes": FROZEN["ppo_passes"], "menu": menu, "arch": arch, "model": "full5", "trainer": "fast",
           "rules": "open", "opponent_prediction": True, "frozen": frozen, "caching": frozen["caching"],
           "operating_point": dict(OPERATING_POINT), "params": None}
    if arch is not None:
        cfg["params"] = check_model_size(arch)
    if pool == "reduced":
        cfg["holdout"] = pick_holdout(seedlib.derive(seed, "holdout"))
    else:
        cfg["holdout"] = None
    for k in ("workers", "transport", "operating_point", "format_id", "showdown_commit"):
        cfg[k] = FROZEN[k]
    return cfg


def mix_report(counters: dict) -> dict:
    snap = int(counters.get("snapshot_games", 0))
    selfp = int(counters.get("selfplay_games", 0))
    tot = snap + selfp
    share = snap / tot if tot else float("nan")
    ok = snap > 0 and selfp > 0 and abs(share - SNAPSHOT_SHARE) <= T["5.5c"]["tolerance"] + 1e-12
    return {"snapshot_games": snap, "selfplay_games": selfp, "share": share, "target": SNAPSHOT_SHARE,
            "tolerance": T["5.5c"]["tolerance"], "passed": bool(ok)}


# ------------------------------------------------------------------------------------------------- teams
class StreamTeams:
    """A team source for the actor's programs (part B's team-source hook: TrainProgram calls teams(2) once per game):
    every call returns the next k teams of a TeamStream, so every training game gets two fresh teams from the Phase 4
    generator. Each issued team's species are kept, and checked against the hold-out as they are issued (5.9a)."""

    def __init__(self, stream: TeamStream, held_out=None):
        self.stream = stream
        self.held_out = list(held_out or [])
        self.species: list[list[str]] = []
        self.lock = threading.Lock()

    def __call__(self, k: int) -> list[str]:
        out = []
        for _ in range(int(k)):
            t = self.stream.next()
            if self.held_out:
                assert_no_holdout([t["species"]], self.held_out)
            with self.lock:
                self.species.append(t["species"])
            out.append(t["packed"])
        return out

    def counts(self) -> dict:
        c = Counter(s for sp in self.species for s in sp)
        return {"teams": len(self.species), "species_seen": len(c), "appearances": dict(c)}


# ------------------------------------------------------------------------------------------------- programs
class Train5(TrainProgram):
    """Phase 2's training program, unchanged, with the worker's encoder purpose and the rules set on every game
    (training games: names hidden in 25% of games by the game seed, 4.24a). It also keeps the opponent labels of the
    learner's decisions since the last evaluation (take_labels), for 5.8b's most-common-action baseline."""

    rules = "open"

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.labels_window: list[int] = []
        end = self.builder.end

        def end_and_keep(msg):
            trajs = end(msg)
            if self.collect:
                self.labels_window.extend(int(s.opp_label) for t in trajs for s in t.steps if s.opp_label >= 0)
            return trajs
        self.builder.end = end_and_keep

    def take_labels(self) -> list[int]:
        out, self.labels_window = self.labels_window, []
        return out

    def next_game(self):
        got = super().next_game()
        if got is None:
            return None
        spec, sides, meta, track = got
        return dict(spec, purpose="training", rules=self.rules), sides, meta, track


class Match5(MatchProgram):
    """Evaluation games (Phase 2's team-swapped pairs), with the worker's encoder purpose "evaluation" (names never
    hidden, 4.24c). A plan entry whose label ends in ':hidden' is 5.9b's names-hidden set: its games go out with
    purpose "training" and battle seeds for which the encoder's own name rule hides names (hides_names(seed,
    "training")), so every Pokémon, move, item and ability name is masked exactly as the encoder masks training
    games (4.24b). Hidden flags seen in the decide frames are counted per label (checked by the attempt)."""

    def __init__(self, plan, teams, max_replays: int = 3, rules: str = "open"):
        from vespasian.encoder.names import hides_names

        fixed = []
        for label, sched, a, b in plan:
            if str(label).endswith(":hidden"):
                sched = [dict(g, battle_seed=_hidden_seed(g["battle_seed"], hides_names)) for g in sched]
            fixed.append((label, sched, a, b))
        super().__init__(fixed, teams, max_replays=max_replays)
        self.rules = rules
        self.hidden_frames: Counter = Counter()
        self.frames: Counter = Counter()

    def next_game(self):
        got = super().next_game()
        if got is None:
            return None
        spec, sides, meta, track = got
        purpose = "training" if str(meta["label"]).endswith(":hidden") else "evaluation"
        return dict(spec, purpose=purpose, rules=self.rules), sides, meta, track

    def on_decision(self, G, m, role, a, lp, v):
        lab = G.meta["label"]
        self.frames[lab] += 1
        if m.get("hidden"):
            self.hidden_frames[lab] += 1


def _hidden_seed(seed: int, hides) -> int:
    s = int(seed)
    k = 0
    while not hides(s, "training"):
        k += 1
        s = subseed(seed, "hidden-names", k)
    return s


class Labels5(Train5):
    """5.8a: learner-vs-learner training games with the game record kept (spec record: true), played by the current
    learner as training games are, until at least n labelled decisions are logged. Nothing goes to the ring: the
    trajectories (with the labels the training records store) and the end frames are kept for label_report5."""

    prefix = "lb"

    def __init__(self, teams, seed: int, n: int):
        super().__init__("selfplay", teams, subseed(seed, "labels"), 0.95, ring=None, snapshot_share=0.0)
        self.n = int(n)
        self.labelled = 0
        self.kept: list = []

    def done(self) -> bool:
        return self.labelled >= self.n and not self.in_flight

    def next_game(self):
        if self.labelled >= self.n:
            return None
        got = super().next_game()
        if got is None:
            return None
        spec, sides, meta, track = got
        return dict(spec, record=True), sides, meta, track

    def on_end(self, G, msg) -> None:
        self.in_flight.discard(G.g)
        trajs = self.builder.end(msg)
        if msg.get("reason") not in FINISH_REASONS or msg.get("result") is None or not msg.get("record"):
            self.c["discarded"] += 1
            return
        self.c["games"] += 1
        self.labelled += sum(1 for t in trajs for st in t.steps if st.opp_label >= 0)
        self.kept.append((trajs, msg))


def legal_choices(records: list) -> dict:
    """{gameId: [{side, rq, choice, outcome, legal}]} from engine/tools/steps5.js --legal (replays each record with
    Showdown; does not read the worker's trace)."""
    import subprocess
    if not records:
        return {}
    out = subprocess.run(["node", str(ROOT / "engine" / "tools" / "steps5.js"), "--legal"], cwd=ROOT,
                         input="".join(json.dumps(r) + "\n" for r in records), capture_output=True, text=True,
                         timeout=3600)
    res = {}
    for line in out.stdout.splitlines():
        if not line.strip():
            continue
        x = json.loads(line)
        if "error" in x:
            raise RuntimeError(f"steps5.js --legal could not replay {x.get('gameId')}: {x['error'][:500]}")
        res[x["gameId"]] = x["choices"]
    if out.returncode != 0:
        raise RuntimeError(f"steps5.js --legal failed: {out.stderr.strip()[:2000]}")
    return res


def check_labels5(trajs: list, replayed: list) -> dict:
    """Phase 2's check_labels for Rust frames (no legal list in the frame): the replay supplies each side's legal list
    at each round. A label i is right when the opponent's legal list at that round has, at i, the choice the opponent
    made (its accepted choice); an unlabelled step is right when the opponent made no accepted choice that round or
    had a single option; the step's own action must be its accepted choice at that round."""
    acc = {(c["side"], int(c["rq"])): c for c in replayed if c["outcome"] == "accepted"}
    r = {"steps": 0, "labelled": 0, "label_ok": 0, "unlabelled": 0, "unlabelled_ok": 0, "action_ok": 0,
         "problems": []}
    for t in trajs:
        foe = "p2" if t.side == "p1" else "p1"
        for st in t.steps:
            r["steps"] += 1
            own = acc.get((t.side, st.rq))
            if own is not None and 0 <= st.action < len(own["legal"]) and own["legal"][st.action] == own["choice"]:
                r["action_ok"] += 1
            elif len(r["problems"]) < 20:
                r["problems"].append({"g": t.game, "side": t.side, "q": st.q, "rq": st.rq, "what": "action"})
            o = acc.get((foe, st.rq))
            if st.opp_label >= 0:
                r["labelled"] += 1
                if o is not None and 0 <= st.opp_label < len(o["legal"]) and o["legal"][st.opp_label] == o["choice"]:
                    r["label_ok"] += 1
                elif len(r["problems"]) < 20:
                    r["problems"].append({"g": t.game, "side": t.side, "q": st.q, "rq": st.rq, "what": "label",
                                          "label": st.opp_label, "expected": o and o["choice"]})
            else:
                r["unlabelled"] += 1
                if o is None or len(o["legal"]) <= 1:
                    r["unlabelled_ok"] += 1
                elif len(r["problems"]) < 20:
                    r["problems"].append({"g": t.game, "side": t.side, "q": st.q, "rq": st.rq, "what": "no label"})
    return r


def label_report5(prog: Labels5) -> dict:
    by_id = legal_choices([m["record"] for _, m in prog.kept])
    tot = {"steps": 0, "labelled": 0, "label_ok": 0, "unlabelled": 0, "unlabelled_ok": 0, "action_ok": 0}
    problems = []
    for trajs, m in prog.kept:
        rid = m["record"]["gameId"]
        if rid not in by_id:
            problems.append({"g": m.get("g"), "what": f"record {rid} not replayed"})
            continue
        x = check_labels5(trajs, by_id[rid])
        for k in tot:
            tot[k] += x[k]
        problems += x["problems"][: max(0, 20 - len(problems))]
    frac = tot["label_ok"] / tot["labelled"] if tot["labelled"] else 0.0
    ok = (tot["labelled"] >= prog.n and frac >= T["5.8a"]["match_fraction"] and tot["action_ok"] == tot["steps"]
          and tot["unlabelled_ok"] == tot["unlabelled"] and not problems)
    return {**tot, "games": len(prog.kept), "match_fraction": frac, "problems": problems, "passed": bool(ok),
            "source": "replay of each game record with Showdown (engine/tools/steps5.js --legal)"}


class Holdout5(HoldoutProgram):
    def next_game(self):
        got = super().next_game()
        if got is None:
            return None
        spec, sides, meta, track = got
        return dict(spec, purpose="evaluation", rules="open"), sides, meta, track


# ------------------------------------------------------------------------------------------------- progress
class Progress:
    """Progress lines (5.0c): at least every 60 s, {time, check, run_seed, done, target, phase, note}."""

    def __init__(self, path, check: str, run_seed: int, target=None, every_s: float = PROGRESS_EVERY_S):
        from vespasian.calc.progress import ProgressWriter

        self.w = ProgressWriter(path, check, run_seed, target, None, every_s=every_s)
        self.state = {"done": 0}
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._loop, daemon=True)

    def _loop(self):
        while not self._stop.is_set():
            self.w.update(int(self.state.get("done", 0)))
            self._stop.wait(5)

    def __enter__(self):
        self._t.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._t.join()
        self.w.close(int(self.state.get("done", 0)))
        return False


# ------------------------------------------------------------------------------------------------- the run
def _device() -> str:
    return "mps" if torch.backends.mps.is_available() else "cpu"


def _facts_option() -> dict:
    from vespasian.calc import mode

    return mode.facts_option(MANIFEST)


class _Run5:
    """The machinery both Phase 5 runs share: env logger, ring, learner process (FullNet), actor (Frames5), bridge
    with Rust frames and the loops. Mirrors Phase 2's run._Run; the differences are the model, the encoder path, the
    teams and the worker count of a development profile."""

    def __init__(self, d: Path, cfg5: dict, seed: int, profile: str, pool_list=None, held_out=None):
        self.d = Path(d)
        self.cfg5 = cfg5
        self.menu = cfg5["menu"]
        self.arch = cfg5["arch"]
        self.seed = int(seed)
        self.profile = profile
        self.P = PROFILES5[profile]
        self.bs = int(self.P["batch_size"] or self.menu["batch_size"])
        self.device = _device()
        self.pool_list = pool_list
        self.held_out = list(held_out or [])
        self.snapshots = None
        self.train_prog = None
        self.evals: list[dict] = []
        self.loaded_version = -1
        self.stall_s = 0.0
        self.train_wall_s = 0.0
        self.srv = self.learner = self.ring = self.env = self.stream = None
        self._threads = None
        self._metrics_seen = 0
        self.progress = None
        self.advice = None      # look-ahead in training, for experiments: cfg5["look_ahead"], a settings.train() block;
        if cfg5.get("look_ahead"):                          # the caller gives it to Train5(advice=R.advice)
            from vespasian.lookahead.advice import Advice
            self.advice = Advice(cfg5["look_ahead"], self.seed, log=self.d / "look-ahead.jsonl")

    # ---- life cycle
    def start(self) -> None:
        from vespasian.bridge.server import BridgeServer, _Slot
        from vespasian.model5.frames import Frames5
        from vespasian.selfplay.learner import LearnerProc, make_model, weights_sha256
        from vespasian.selfplay.ring import Ring

        self.d.mkdir(parents=True, exist_ok=True)
        (self.d / "weights").mkdir(exist_ok=True)
        self.run_cfg = run_config(seed=self.seed % 2**31)
        self.frozen = assert_frozen5(self.run_cfg)                       # 5.0a, before anything starts
        self.env = EnvLogger(self.d / "env.jsonl", every_s=self.P["env_every_s"])
        self.env.__enter__()
        self._threads = torch.get_num_threads()
        torch.set_num_threads(1)
        # teams: training teams from the generator's stream (reduced or full pool); evaluation teams fixed per run
        self.stream = TeamStream(seedlib.derive(self.seed, "train-teams"), pool=self.pool_list)
        self.train_teams = StreamTeams(self.stream, held_out=self.held_out)
        with TeamStream(seedlib.derive(self.seed, "eval-teams"), pool=self.pool_list) as ts:
            ev = ts.take(self.P["eval_teams"])
        assert_no_holdout([t["species"] for t in ev], self.held_out)
        self.eval_teams = [t["packed"] for t in ev]
        self.init_seed = subseed(self.seed, "init")
        fresh = make_model(0, self.init_seed, kind="full5", arch=self.arch)
        self.params = int(fresh.param_count())
        lo, hi = T["5.1a"]["min_params"], T["5.1a"]["max_params"]
        if not lo <= self.params <= hi:
            raise RunConfigError(f"model size {self.params:,} outside 4.5-5.5M [B6]")
        self.fresh_init_sha256 = weights_sha256(fresh)
        del fresh
        self.ctx = mp.get_context("spawn")
        self.ring = Ring.create(max(16 << 20, int(2.5 * self.bs * BYTES_PER_DECISION)), self.ctx)
        self.wpath = self.d / "weights" / "learner.pt"
        ppo = ppo_config5(self.menu, self.bs)
        import dataclasses
        spec = {"width": 0, "model": "full5", "arch": self.arch, "trainer": "fast", "init_seed": self.init_seed,
                "trainer_seed": subseed(self.seed, "trainer"), "ppo": dataclasses.asdict(ppo), "batch_size": self.bs,
                "device": self.device, "amp": self.P["amp"], "compile": self.P["compile"],
                "weights_path": str(self.wpath), "metrics_path": str(self.d / "metrics.jsonl"), "threads": 2,
                "health_skip_s": self.P["health_skip_s"],
                **({"advice_weight": self.advice.cfg["weight"]} if self.advice else {})}
        self.learner = LearnerProc(spec, self.ring, self.ctx)
        self.enc = Frames5()
        self.actor = Actor(self.enc, self.device, self.seed)
        self.srv = BridgeServer(self.run_cfg, mode="match", batch_policy=self.actor, scheduler=self.actor,
                                games_per_worker=self.P["games_per_worker"], log_dir=self.d / "workers",
                                facts=_facts_option(), encoder=self.enc.server_option("open", "training"))
        if self.P["workers"] != FROZEN["workers"]:   # a development profile: fewer workers (never formal)
            self.srv.n_workers = self.P["workers"]
            self.srv.slots = [_Slot(i) for i in range(self.P["workers"])]
        self.srv.start()
        self.learner.start()
        self.start_weights_sha256 = self.learner.start_sha256
        self.lmodel = make_model(0, 0, kind="full5", arch=self.arch).to(self.device)
        self.actor.set_model("learner", self.lmodel)
        self.refresh()
        self.srv.wait_ready(600)
        self.srv.go()
        self.t0 = time.monotonic()

    def close(self) -> None:
        if self.srv is not None:
            try:
                self.srv.stop()
            except Exception:  # pragma: no cover
                pass
        if self.learner is not None:
            self.learner.stop()
        if self.ring is not None:
            self.ring_stats = self.ring.stats()
            self.ring.close()
            self.ring.unlink()
        if self.stream is not None:
            self.stream.close()
        if self.env is not None:
            self.env.__exit__(None, None, None)
        if self._threads:
            torch.set_num_threads(self._threads)

    # ---- the loop
    def _tick(self) -> None:
        if self.progress is not None:
            self.progress.state["done"] = self.srv.totals()["decisions"] if self.srv else 0

    def refresh(self) -> None:
        from vespasian.selfplay.learner import load_weights
        v = self.learner.version()
        if v != self.loaded_version and v >= 0:
            self.lmodel.load_state_dict(load_weights(self.wpath))
            self.loaded_version = v

    def step(self, backpressure: bool) -> None:
        self.learner.check()
        self.refresh()
        self._tick()
        if backpressure and self.ring.backlog() >= self.bs:
            t = time.monotonic()
            time.sleep(0.002)
            self.stall_s += time.monotonic() - t
            return
        self.srv.pump(0.005)

    def wait_for_ring(self) -> None:
        self.learner.check()

    def train(self, until_s: float, final: bool = False) -> None:
        tp = self.train_prog
        tp.active, tp.collect = True, True
        self.actor.program = tp
        self.learner.resume()
        self.learner.clock_run()
        t0 = time.monotonic()
        while True:
            t = self.learner.training_s()
            self._maybe_snapshot(t)
            margin = self.learner.last_update_s() if final else 0.0
            if t + margin >= until_s:
                break
            self.step(backpressure=True)
        tp.active = False
        if final:
            self.learner.pause()
            self.learner.clock_stop()
            tp.collect = False
            while tp.in_flight:
                self.step(backpressure=False)
        else:
            while tp.in_flight:
                self._maybe_snapshot(self.learner.training_s())
                self.step(backpressure=True)
            self.learner.pause()
            self.learner.clock_stop()
        self.train_wall_s += time.monotonic() - t0
        self.actor.program = None
        self.refresh()
        self._sync_snapshot_models()

    def play(self, prog) -> None:
        self.actor.program = prog
        while not prog.done():
            self.step(backpressure=False)
        self.actor.program = None

    def _maybe_snapshot(self, t: float) -> None:
        from vespasian.selfplay.learner import cpu_state
        if self.snapshots is not None and self.snapshots.due(t):
            self.refresh()
            self.snapshots.save(cpu_state(self.lmodel), t, self.loaded_version)
            self._sync_snapshot_models()

    def _model_from(self, path):
        from vespasian.selfplay.learner import load_weights, make_model
        m = make_model(0, 0, kind="full5", arch=self.arch)
        m.load_state_dict(load_weights(path))
        return m.to(self.device)

    def _sync_snapshot_models(self) -> None:
        if self.snapshots is None:
            return
        want = {f"snap:{k}" for k in self.snapshots.loaded}
        busy = {r.model for G in self.actor.games.values() for r in G.sides.values()}
        for key in [k for k in self.actor.models if k.startswith("snap:")]:
            if key not in want and key not in busy:
                self.actor.drop_model(key)
        for key in want:
            if key not in self.actor.models:
                self.actor.set_model(key, self._model_from(self.snapshots.path(int(key[5:]))))

    # ---- evaluations
    def metrics(self) -> list:
        return _jsonl(self.d / "metrics.jsonl")

    def evaluate(self, kind: str, n_games: int, sched_tag: str, yardsticks=YARDSTICKS, mode: str = "trimmed",
                 teams=None, labels=None) -> dict:
        tag = "eval" if mode == "trimmed" else "top_choice"
        a = SideRole("learner", mode, tag)
        teams = teams or self.eval_teams
        labels = labels or {y: y for y in yardsticks}
        plan = [(labels[y], pair_schedule(n_games, subseed(self.seed, "schedule", sched_tag, labels[y]),
                                          n_teams=len(teams)), a, y.split(":")[0]) for y in yardsticks]
        prog = Match5(plan, teams)
        t0 = time.monotonic()
        self.play(prog)
        rows = self.metrics()
        new = rows[self._metrics_seen:]
        if kind in ("periodic", "final", "confirm"):
            self._metrics_seen = len(rows)
        row = {"kind": kind, "index": len(self.evals), "mode": mode, "games_per_yardstick": n_games,
               "training_s": round(self.learner.training_s(), 3), "wall_s": round(time.monotonic() - self.t0, 3),
               "eval_s": round(time.monotonic() - t0, 3), "updates": len(rows),
               "decisions_trained": rows[-1]["decisions"] if rows else 0, "weights_version": self.loaded_version,
               "train_games": self.train_prog.c["games"] if self.train_prog else 0,
               "replayed_games": prog.replays, "tainted_games": prog.c["tainted"],
               "frames": dict(prog.frames), "hidden_frames": dict(prog.hidden_frames)}
        row.update(prediction_stats(new, rows))
        if kind in ("periodic", "final", "confirm") and self.train_prog is not None:
            labs = self.train_prog.take_labels()
            row["pred_base_acc"] = most_common_baseline(labs)
            row["pred_base_labels"] = len(labs)
        for y in yardsticks:
            sc = prog.scores.get(labels[y])
            row[f"vs_{labels[y]}"] = None if not sc else {k: (list(v) if isinstance(v, tuple) else v)
                                                         for k, v in summarize(sc).items()}
        self.evals.append(row)
        with open(self.d / "evals.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row) + "\n")
        return row


def prediction_stats(new_rows: list, all_rows: list) -> dict:
    """5.8b: the opponent-prediction accuracy over the updates since the previous evaluation (first pass, data the
    model had not trained on), the latest gradient share and the mean entropy. The most-common-action baseline is
    added by the evaluation from the training labels of the same window (most_common_baseline)."""
    lab = [r for r in new_rows if isinstance(r.get("pred_acc"), (int, float)) and r.get("pred_labels")]
    w = sum(r["pred_labels"] for r in lab)
    acc = sum(r["pred_acc"] * r["pred_labels"] for r in lab) / w if w else None
    shares = [r["grad_share"] for r in all_rows if isinstance(r.get("grad_share"), (int, float))]
    ents = [r["entropy"] for r in new_rows if isinstance(r.get("entropy"), (int, float))]
    return {"pred_acc": acc, "pred_labels": w, "pred_base_acc": None,
            "pred_base_rule": "always guessing the index of the opponent's most common action in the same window",
            "grad_share_last": shares[-1] if shares else None,
            "entropy_mean": (sum(ents) / len(ents)) if ents else None}


def prediction_logged(evals: list) -> bool:
    """5.8b: every periodic, confirming or final evaluation logged a finite prediction accuracy. One that ran with no
    update since the evaluation before it (a confirmation right after a periodic evaluation) has no window to measure
    and is not required to: that window's accuracy is the previous evaluation's, which is itself required."""
    rows = [e for e in evals if e["kind"] in ("periodic", "confirm", "final")]
    prev = 0
    for e in rows:
        n, acc = e.get("updates"), e.get("pred_acc")
        if not isinstance(n, int) or isinstance(n, bool):
            return False
        if n != prev and not (isinstance(acc, (int, float)) and math.isfinite(acc)):
            return False
        prev = n
    return bool(rows) and prev > 0


def most_common_baseline(labels) -> float | None:
    """The accuracy of always guessing the opponent's most common action over a set of labelled decisions: one
    fixed guess (the most frequent label, an index into the opponent's legal list), right where it equals the
    label. labels: the label per decision (-1 = no label, left out)."""
    labs = [int(x) for x in labels if int(x) >= 0]
    if not labs:
        return None
    _top, n = Counter(labs).most_common(1)[0]
    return n / len(labs)


def _marks(row) -> bool:
    return (row.get("vs_random") is not None and row.get("vs_maxdamage") is not None
            and row["vs_random"]["rate"] >= T["5.5a"]["min_win_rate"]
            and row["vs_maxdamage"]["rate"] >= T["5.5b"]["min_win_rate"])


# ------------------------------------------------------------------------------------------------- Phase 2 curves
def phase2_curve(path: Path = PHASE2_REPORT) -> list[dict]:
    """Phase 2's passing attempt's evaluations (docs/verification/phase-2.md, "### Attempt 2"): training hours,
    decisions trained and the win rates. Phase 2 records decisions trained, not games, so the comparison "at equal
    numbers of games" is made at equal numbers of decisions trained (the quantity both runs log)."""
    if not Path(path).exists():
        return []
    text = Path(path).read_text()
    i = text.find("### Attempt 2")
    if i < 0:
        return []
    out = []
    for line in text[i:].splitlines()[1:]:
        if line.startswith("### "):
            break
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 7 or not cells[0].isdigit():
            continue
        try:
            pct = lambda s: float(re.search(r"([\d.]+)%", s).group(1)) / 100  # noqa: E731
            out.append({"kind": cells[1], "training_h": float(cells[2]), "updates": int(cells[3].replace(",", "")),
                        "decisions_trained": int(cells[4].replace(",", "")), "vs_random": pct(cells[5]),
                        "vs_maxdamage": pct(cells[6])})
        except (AttributeError, ValueError):
            continue
        if out and out[-1]["kind"].startswith("top"):
            out.pop()
    return out


def _phase2_at(curve: list, decisions: int):
    pts = [p for p in curve if p["decisions_trained"] <= decisions]
    return pts[-1] if pts else None


def write_curves5(path: Path, title: str, evals: list, extra: list, phase2: list) -> int:
    lines = [f"# {title}", "",
             "Win rate against each yardstick over training (trimmed sampling unless the kind says top-choice; 95% "
             "Wilson interval, draws half), by training hours and by games trained on, with the opponent-prediction "
             "accuracy (first pass, data not yet trained on) beside the most-common-action baseline, the latest "
             "gradient share of the prediction loss and the mean policy entropy. The last columns are Phase 2's "
             "passing attempt at the nearest earlier point with the same number of decisions trained (Phase 2 did "
             "not log games; decisions trained is the measure both runs share).", "",
             "| # | kind | training (h) | games trained | decisions trained | vs random | vs max-damage | prediction "
             "accuracy | most-common baseline | gradient share | entropy (nats) | Phase 2 vs random | Phase 2 vs "
             "max-damage |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    n = 0
    pc = lambda x: "—" if x is None else f"{100 * x:.1f}%"  # noqa: E731
    for e in evals:
        p2 = _phase2_at(phase2, e.get("decisions_trained") or 0)
        gs = "—" if e.get("grad_share_last") is None else f"{e['grad_share_last']:.3f}"
        en = "—" if e.get("entropy_mean") is None else f"{e['entropy_mean']:.3f}"
        lines.append(f"| {e['index']} | {e['kind']} | {e['training_s'] / 3600:.3f} | {e.get('train_games', '—')} | "
                     f"{e.get('decisions_trained', 0)} | {_fmt_rate(e.get('vs_random'))} | "
                     f"{_fmt_rate(e.get('vs_maxdamage'))} | {pc(e.get('pred_acc'))} | {pc(e.get('pred_base_acc'))} | "
                     f"{gs} | {en} | {pc(p2 and p2['vs_random'])} | {pc(p2 and p2['vs_maxdamage'])} |")
        n += 1
    lines += [""] + extra + [""]
    Path(path).write_text("\n".join(lines))
    return n


# ------------------------------------------------------------------------------------------------- 5.5 - 5.9
def _start_snapshots(R: _Run5, d: Path, seed: int):
    from vespasian.selfplay.snapshots import SnapshotStore
    R.snapshots = SnapshotStore(d / "snapshots", R.P["snapshot_every_s"], seed=subseed(seed, "snapshots"))
    R._maybe_snapshot(0.0)


def run_attempt5(k: int, cfg5: dict, out_dir, seed: int, profile: str = "formal") -> dict:
    if profile not in PROFILES5:
        raise ValueError(f"profile must be one of {sorted(PROFILES5)}")
    P = PROFILES5[profile]
    d = Path(out_dir) / f"attempt-{int(k)}"
    d.mkdir(parents=True, exist_ok=True)
    for name in ("metrics.jsonl", "evals.jsonl", "env.jsonl", "result.json", "curves.md", "progress.jsonl"):
        (d / name).unlink(missing_ok=True)
    (d / "config.json").write_text(json.dumps(cfg5, indent=1, default=str))
    ho = cfg5["holdout"]
    R = _Run5(d, cfg5, seed, profile, pool_list=ho["trained"], held_out=ho["held_out"])
    started = time.time()
    error = None
    out = {"ended_by": None, "final": None, "top": None, "s6": None, "holdout": None, "confirmations": [],
           "quarter": None, "heldout_eval": None}
    R.progress = Progress(d / "progress.jsonl", f"phase-5-attempt-{k}", seed)
    try:
        with R.progress:
            R.start()
            _start_snapshots(R, d, seed)
            R.train_prog = Train5("selfplay", R.train_teams, seed, cfg5["menu"]["gae_lambda"], R.ring, SNAPSHOT_SHARE,
                                  R.snapshots, wait=R.wait_for_ring)
            budget, every = float(P["train_s"]), float(P["eval_every_s"])
            streak = n_periodic = 0
            while True:
                nxt = (n_periodic + 1) * every
                if nxt < budget:
                    R.train(nxt)
                    n_periodic += 1
                    row = R.evaluate("periodic", P["eval_games"], "periodic")
                    streak = streak + 1 if _marks(row) else 0
                    if streak >= EARLY_END_IN_A_ROW:
                        conf = R.evaluate("confirm", P["final_games"], "final")
                        out["confirmations"].append(conf["index"])
                        if _marks(conf):
                            out["final"], out["ended_by"] = conf, "confirmation"
                            break
                        streak = 0
                else:
                    R.train(budget, final=True)
                    out["final"] = R.evaluate("final", P["final_games"], "final")
                    out["ended_by"] = "time"
                    break
            _after_training(R, d, seed, P, out)
    except Exception as e:
        from vespasian.selfplay.learner import LearnerHealthStop
        if isinstance(e, LearnerHealthStop):
            out["ended_by"], out["health_stop"] = "health_stop", str(e)
        error = traceback.format_exc()
    finally:
        R.close()
    result = _attempt_result5(k, cfg5, seed, profile, R, out, error, started)
    (d / "result.json").write_text(json.dumps(result, indent=1, default=str))
    if result["c9"]["trigger"]:
        write_c9_question(result, d, profile)
    if out.get("health_stop"):
        raise RuntimeError(f"attempt {k} stopped early by the health watch (result.json written): {out['health_stop']}")
    if error:
        raise RuntimeError(f"attempt {k} failed with an error (result.json written):\n{error}")
    return result


def _after_training(R: _Run5, d: Path, seed: int, P: dict, out: dict) -> None:
    from vespasian.selfplay.learner import cpu_state, save_weights
    R.learner.stop()
    R.learner.check()
    R.refresh()
    save_weights(cpu_state(R.lmodel), d / "snapshots" / "final.pt")
    out["training_s"] = R.learner.training_s()
    out["top"] = R.evaluate("top_choice", P["top_games"], "final", mode="top")
    # 5.6: the final model against the quarter-way snapshot
    q = R.snapshots.latest_at_or_before(T["5.6"]["quarter"] * out["training_s"])
    out["quarter"] = q
    R.actor.set_model("quarter", R._model_from(q["path"]))
    prog = Match5([("quarter", pair_schedule(P["s6_games"], subseed(seed, "schedule", "5.6"), n_teams=len(R.eval_teams)),
                    SideRole("learner", "trimmed", "eval"), SideRole("quarter", "trimmed", "eval"))], R.eval_teams)
    R.play(prog)
    out["s6"] = {k2: (list(v) if isinstance(v, tuple) else v) for k2, v in summarize(prog.scores["quarter"]).items()}
    out["s6"]["replayed_games"] = prog.replays
    # 5.7a: held-out self-play positions of the final model, trimmed
    ho = Holdout5("learner", P["holdout_positions"], R.eval_teams, seed)
    R.play(ho)
    cal = calibration(ho.pred, ho.outcome, bins=T["5.7a"]["bins"])
    out["holdout"] = {"positions": cal["n"], "games": ho.c["games"], "avg_gap": cal["avg_gap"],
                      "avg_gap_unweighted": cal["avg_gap_unweighted"], "bins": cal["bins"],
                      "discarded": ho.c["discarded"], "tainted": ho.c["tainted"]}
    # 5.8a: the label test of 2.9 on the full model (the final learner plays training games with records kept)
    lp = Labels5(R.eval_teams, seed, P["label_decisions"])
    R.play(lp)
    out["labels"] = label_report5(lp)
    # 5.9b: teams that each hold a held-out species, names shown and names hidden
    held = R.cfg5["holdout"]
    with TeamStream(seedlib.derive(seed, "holdout-teams"), pool=held["top25"], require_any=held["held_out"]) as ts:
        ht = ts.take(P["eval_teams"])
    if not all(set(t["species"]) & set(held["held_out"]) for t in ht):
        raise AssertionError("5.9b: a hold-out evaluation team holds no held-out species")
    teams = [t["packed"] for t in ht]
    labels = {"random": "heldout_random", "maxdamage": "heldout_maxdamage",
              "random:hidden": "heldout_random:hidden", "maxdamage:hidden": "heldout_maxdamage:hidden"}
    row = R.evaluate("heldout", P["holdout_eval_games"], "heldout", yardsticks=tuple(labels), teams=teams,
                     labels=labels)
    out["heldout_eval"] = {"row": row["index"], "teams": [t["species"] for t in ht],
                           **{lab: row.get(f"vs_{lab}") for lab in labels.values()},
                           "frames": row["frames"], "hidden_frames": row["hidden_frames"]}


def _attempt_result5(k, cfg5, seed, profile, R: _Run5, out: dict, error, started) -> dict:
    P = PROFILES5[profile]
    d = R.d
    metrics = _jsonl(d / "metrics.jsonl")
    evals = R.evals
    env = env_summary(R.env.records if R.env else [])
    tp = R.train_prog
    act = getattr(R, "actor", None)
    sampling = {t: sorted(v) for t, v in act.sampling.items()} if act else {}
    checks: dict = {}
    err = None if not error else error.strip().splitlines()[-1]

    def safe(cid, fn):
        try:
            checks[cid] = fn()
        except Exception as e:
            checks[cid] = {"status": "error", "measured": None, "threshold": dict(T.get(cid, {})),
                           "error": err or f"{type(e).__name__}: {e}"}

    fin = out.get("final")
    n_final = P["final_games"]

    def c5a():
        r = fin["vs_random"]
        return _check(r["games"] == n_final and r["rate"] >= T["5.5a"]["min_win_rate"] and out["training_s"] <=
                      P["train_s"] + 1e-6, {"vs_random": r, "final_eval": fin["index"], "ended_by": out["ended_by"],
                                            "training_hours": out["training_s"] / 3600, "games": n_final},
                      dict(T["5.5a"]))
    safe("5.5a", c5a)
    safe("5.5b", lambda: _check(fin["vs_maxdamage"]["games"] == n_final
                                and fin["vs_maxdamage"]["rate"] >= T["5.5b"]["min_win_rate"],
                                {"vs_maxdamage": fin["vs_maxdamage"], "games": n_final}, dict(T["5.5b"])))
    safe("5.5c", lambda: (lambda m: _check(m["passed"] and cfg5["snapshot_share"] == SNAPSHOT_SHARE,
                                           {**m, "configured_share": cfg5["snapshot_share"],
                                            "snapshot_picks": R.snapshots.picks if R.snapshots else None},
                                           dict(T["5.5c"])))(mix_report(tp.c)))
    safe("5.5d", lambda: _check(all(out["top"][f"vs_{y}"]["games"] == P["top_games"] for y in YARDSTICKS),
                                {"vs_random": out["top"]["vs_random"], "vs_maxdamage": out["top"]["vs_maxdamage"],
                                 "information_only": True}, dict(T["5.5d"])))
    safe("5.6", lambda: _check(out["s6"]["games"] == P["s6_games"] and out["s6"]["rate"] >= T["5.6"]["min_win_rate"],
                               {**out["s6"], "quarter_snapshot": out["quarter"], "training_s": out["training_s"]},
                               dict(T["5.6"])))
    safe("5.7a", lambda: _check(out["holdout"]["positions"] >= P["holdout_positions"]
                                and out["holdout"]["avg_gap"] <= T["5.7a"]["max_gap"], out["holdout"],
                                dict(T["5.7a"], positions_asked=P["holdout_positions"])))

    def c7b():
        nf = sum(int(r.get("nonfinite", 0)) for r in metrics)
        skipped = sum(1 for r in metrics if r.get("skipped"))
        nfa = act.c["rows_nonfinite"]
        return _check(bool(metrics) and nf == 0 and skipped == 0 and nfa == 0,
                      {"learner_nonfinite_minibatches": nf, "skipped_updates": skipped, "actor_nonfinite_outputs": nfa,
                       "updates": len(metrics)}, dict(T["5.7b"]))
    safe("5.7b", c7b)

    def c7c():
        ents = [r["entropy"] for r in metrics]
        ok = bool(ents) and all(isinstance(e, (int, float)) and e > T["5.7c"]["min_entropy_nats"] for e in ents)
        return _check(ok, {"min_entropy": min(ents) if ents else None, "batches": len(ents)}, dict(T["5.7c"]))
    safe("5.7c", c7c)

    def c7d():
        s = summarize(tp.p1_scores)
        return _check(abs(s["rate"] - T["5.7d"]["p1_share"]) <= T["5.7d"]["tolerance"] + 1e-12,
                      {"p1_rate": s["rate"], "games": s["games"], "draws": s["draws"], "ci": list(s["ci"])},
                      dict(T["5.7d"]))
    safe("5.7d", c7d)
    safe("5.8a", lambda: _check(out["labels"]["passed"], out["labels"], dict(T["5.8a"],
                                                                              decisions_asked=P["label_decisions"])))
    safe("5.8b", lambda: _check(prediction_logged(evals),
                                {"evaluations": [{"index": e["index"], "kind": e["kind"], "pred_acc": e.get("pred_acc"),
                                                  "most_common_baseline": e.get("pred_base_acc")} for e in evals],
                                 "information_only": True}, dict(T["5.8b"])))

    def c9a():
        held = cfg5["holdout"]["held_out"]
        sp = R.train_teams.species
        n = assert_no_holdout(sp, held)
        app = sum(1 for t in sp for s in t if s in held)
        ok = app == T["5.9a"]["max_appearances"] and n >= 2 * tp.c["games"] and len(held) == T["5.9a"]["held_out"]
        return _check(ok, {"held_out": held, "holdout_seed": cfg5["holdout"]["seed"], "teams_checked": n,
                           "training_games": tp.c["games"], "appearances": app,
                           "trained_species_seen": R.train_teams.counts()["species_seen"]}, dict(T["5.9a"]))
    safe("5.9a", c9a)

    def c9b():
        h = out["heldout_eval"]
        labs = ("heldout_random", "heldout_maxdamage", "heldout_random:hidden", "heldout_maxdamage:hidden")
        counts_ok = all(h[lab] is not None and h[lab]["games"] == P["holdout_eval_games"] for lab in labs)
        hidden_ok = all(h["hidden_frames"].get(lab, 0) == h["frames"].get(lab, -1) for lab in labs if lab.endswith(
            ":hidden")) and all(h["hidden_frames"].get(lab, 0) == 0 for lab in labs if not lab.endswith(":hidden"))
        return _check(counts_ok and hidden_ok, {**h, "beside_5_5": {"vs_random": fin["vs_random"],
                                                                     "vs_maxdamage": fin["vs_maxdamage"]},
                                                "names_hidden_as_asked": hidden_ok, "information_only": True},
                      dict(T["5.9b"]))
    safe("5.9b", c9b)

    shares = [r["grad_share"] for r in metrics if isinstance(r.get("grad_share"), (int, float))
              and math.isfinite(r["grad_share"])]
    share_mean = sum(shares) / len(shares) if shares else None
    main_ids = ("5.5a", "5.5b", "5.5c", "5.5d", "5.6", "5.7a", "5.7b", "5.7c", "5.7d", "5.8a", "5.8b", "5.9a",
                "5.9b")
    passed = error is None and all(checks[c]["status"] == "pass" for c in main_ids)
    trigger = bool(share_mean is not None and share_mean > T["c9"]["max_mean_share"] and not passed)
    checks["c9"] = {"status": "fail" if trigger else ("pass" if shares else "error"),
                    "measured": {"share_mean": share_mean, "measurements": len(shares), "attempt_passed": passed,
                                 "trigger": trigger}, "threshold": dict(T["c9"])}
    if not shares:
        checks["c9"]["error"] = err or "no gradient-share measurement"
    phase2 = phase2_curve()
    extra = [f"Profile '{profile}'" + (": development counts and durations, not a formal result." if profile != "formal"
                                       else "."),
             f"Training ended by: {out.get('ended_by')}; training time {out.get('training_s', 0) / 3600:.3f} h."]
    if out.get("s6"):
        extra.append(f"Final vs quarter-way snapshot (5.6): {_fmt_rate(out['s6'])}.")
    if out.get("holdout"):
        extra.append(f"Calibration (5.7a): average gap {out['holdout']['avg_gap']:.4f} over "
                     f"{out['holdout']['positions']} held-out positions.")
    if not phase2:
        extra.append("Phase 2's curve was not found in docs/verification/phase-2.md.")

    def ccurves():
        n = write_curves5(d / "curves.md", f"Phase 5 attempt {k} learning curves", evals, extra, phase2)
        return _check(n >= 1, {"rows": n, "path": str(d / "curves.md"), "phase2_points": len(phase2),
                               "information_only": True}, dict(T["curves"]))
    safe("curves", ccurves)
    metrics_last = metrics[-1] if metrics else {}
    return {"attempt": int(k), "kind": "5.5", "profile": profile, "formal": profile == "formal", "seed": int(seed),
            "config": cfg5, "menu": cfg5["menu"], "checks": checks, "passed": passed,
            "c9": {"share_mean": share_mean, "trigger": trigger},
            "start_weights_sha256": getattr(R, "start_weights_sha256", None),
            "fresh_init_sha256": getattr(R, "fresh_init_sha256", None), "params": getattr(R, "params", None),
            "sampling": sampling, "env": env, "training_s": out.get("training_s"), "ended_by": out.get("ended_by"),
            "health_stop": out.get("health_stop"), "updates": len(metrics),
            "decisions_trained": metrics_last.get("decisions"),
            "counters": {"actor": dict(act.c) if act else None, "train": dict(tp.c) if tp else None,
                         "ring": getattr(R, "ring_stats", None), "bridge": R.srv.totals() if R.srv else None,
                         "stall_s": round(R.stall_s, 3), "train_wall_s": round(R.train_wall_s, 3),
                         "teams": R.train_teams.counts() if getattr(R, "train_teams", None) else None},
            "device": R.device, "amp": R.P["amp"], "compile": R.P["compile"], "workers": R.P["workers"],
            "started": started, "finished": time.time(), "error": error}


def write_c9_question(result: dict, d: Path, profile: str) -> Path:
    """The c9 trigger: the prediction loss gave more than half the gradient reaching the shared layers, averaged
    over a failed attempt. Writes the measurements for the stop-and-ask question (docs/verification/
    phase-5-QUESTION.md in a formal run; the attempt's own folder in a development run)."""
    path = (ROOT / "docs" / "verification" / "phase-5-QUESTION.md") if profile == "formal" else d / \
        "phase-5-QUESTION.md"
    c9 = result["c9"]
    lines = ["# Phase 5: question for the user (c9 trigger)", "",
             f"Attempt {result['attempt']} ({result.get('kind')}) failed, and over the attempt the opponent-prediction "
             f"loss supplied on average {100 * c9['share_mean']:.1f}% of the gradient reaching the model's shared "
             f"layers (mark: at most {100 * T['c9']['max_mean_share']:.0f}%). The plan says: stop before the next "
             "attempt and ask. Opponent prediction is never switched off by the workflow [C9].", "",
             "Measurements (from the attempt's result.json):", "",
             "```", json.dumps({k: result.get(k) for k in ("attempt", "seed", "menu", "training_s", "updates",
                                                           "ended_by", "c9")}, indent=1, default=str), "```", "",
             "Options and a recommendation: to be written by the workflow from these numbers before asking."]
    path.write_text("\n".join(lines) + "\n")
    return path


# ------------------------------------------------------------------------------------------------- 5.10, 5.11
def run_fullpool5(k: int, cfg5: dict, out_dir, seed: int, profile: str = "formal") -> dict:
    from vespasian.selfplay.kfix import KError, k_from_log
    if profile not in PROFILES5:
        raise ValueError(f"profile must be one of {sorted(PROFILES5)}")
    P = PROFILES5[profile]
    d = Path(out_dir) / f"fullpool-{int(k)}"
    d.mkdir(parents=True, exist_ok=True)
    for name in ("metrics.jsonl", "evals.jsonl", "env.jsonl", "result.json", "curves.md", "progress.jsonl"):
        (d / name).unlink(missing_ok=True)
    (d / "config.json").write_text(json.dumps(cfg5, indent=1, default=str))
    R = _Run5(d, cfg5, seed, profile, pool_list=None, held_out=None)
    started = time.time()
    error = None
    out: dict = {"final": None}
    R.progress = Progress(d / "progress.jsonl", f"phase-5-fullpool-{k}", seed)
    try:
        with R.progress:
            R.start()
            _start_snapshots(R, d, seed)
            R.train_prog = Train5("selfplay", R.train_teams, seed, cfg5["menu"]["gae_lambda"], R.ring, SNAPSHOT_SHARE,
                                  R.snapshots, wait=R.wait_for_ring)
            budget, every = float(P["fullpool_train_s"]), float(P["eval_every_s"])
            n = 0
            while (n + 1) * every < budget:
                R.train((n + 1) * every)
                n += 1
                R.evaluate("periodic", P["eval_games"], "periodic", yardsticks=("random",))
            R.train(budget, final=True)
            R.learner.stop()
            R.learner.check()
            R.refresh()
            out["training_s"] = R.learner.training_s()
            out["final"] = R.evaluate("final", P["fullpool_final_games"], "final", yardsticks=("random",))
    except Exception as e:
        from vespasian.selfplay.learner import LearnerHealthStop
        if isinstance(e, LearnerHealthStop):
            out["health_stop"] = str(e)
        error = traceback.format_exc()
    finally:
        R.close()
    metrics = _jsonl(d / "metrics.jsonl")
    checks: dict = {}
    fin = out.get("final")
    try:
        r = fin["vs_random"]
        checks["5.10a"] = _check(r["games"] == P["fullpool_final_games"] and r["rate"] >= T["5.10a"]["min_win_rate"]
                                 and error is None,
                                 {"vs_random": r, "training_hours": out["training_s"] / 3600, "pool": "full (100)",
                                  "generator": "Phase 4, 70/30", "teams": R.train_teams.counts()["species_seen"]},
                                 dict(T["5.10a"]))
    except Exception as e:  # noqa: BLE001
        checks["5.10a"] = {"status": "error", "measured": None, "threshold": dict(T["5.10a"]),
                           "error": (error or "").strip().splitlines()[-1] if error else f"{type(e).__name__}: {e}"}
    try:
        # clock_start 0: the training clock starts at 0, so a 1-hour run's log covers its hour (cut 4, 2026-12-21)
        kr = k_from_log(d / "metrics.jsonl", time_key="training_s", window_s=P["k_window_s"], clock_start=0.0,
                        run_s=float(P["fullpool_train_s"]))
        checks["5.11"] = _check(True, {**kr, "information": "recorded by the command (record_k) once 5.10 and 5.5 "
                                                            "passed with the same settings"}, dict(T["5.11"]))
    except (KError, OSError) as e:
        checks["5.11"] = {"status": "error", "measured": None, "threshold": dict(T["5.11"]), "error": str(e)}
    shares = [r["grad_share"] for r in metrics if isinstance(r.get("grad_share"), (int, float))
              and math.isfinite(r["grad_share"])]
    share_mean = sum(shares) / len(shares) if shares else None
    passed = error is None and checks["5.10a"]["status"] == "pass"
    trigger = bool(share_mean is not None and share_mean > T["c9"]["max_mean_share"] and not passed)
    checks["c9"] = {"status": "fail" if trigger else ("pass" if shares else "error"),
                    "measured": {"share_mean": share_mean, "measurements": len(shares), "attempt_passed": passed,
                                 "trigger": trigger}, "threshold": dict(T["c9"])}
    n = write_curves5(d / "curves.md", f"Phase 5 full-pool attempt {k} learning curves", R.evals,
                      [f"Profile '{profile}'."], phase2_curve())
    checks["curves"] = _check(n >= 1, {"rows": n, "path": str(d / "curves.md"), "information_only": True},
                              dict(T["curves"]))
    result = {"attempt": int(k), "kind": "5.10", "profile": profile, "formal": profile == "formal", "seed": int(seed),
              "config": cfg5, "menu": cfg5["menu"], "checks": checks, "passed": passed,
              "c9": {"share_mean": share_mean, "trigger": trigger}, "training_s": out.get("training_s"),
              "health_stop": out.get("health_stop"), "updates": len(metrics),
              "params": getattr(R, "params", None), "fresh_init_sha256": getattr(R, "fresh_init_sha256", None),
              "start_weights_sha256": getattr(R, "start_weights_sha256", None),
              "env": env_summary(R.env.records if R.env else []), "workers": R.P["workers"],
              "counters": {"train": dict(R.train_prog.c) if R.train_prog else None,
                           "teams": R.train_teams.counts() if getattr(R, "train_teams", None) else None},
              "started": started, "finished": time.time(), "error": error}
    (d / "result.json").write_text(json.dumps(result, indent=1, default=str))
    if trigger:
        write_c9_question(result, d, profile)
    if error:
        raise RuntimeError(f"full-pool attempt {k} failed with an error (result.json written):\n{error}")
    return result


__all__ = ["SNAPSHOT_SHARE", "MENU5", "ATTEMPT5_1", "PROFILES5", "RunConfigError", "attempt_config5", "ppo_config5",
           "arch_of",
           "check_model_size", "run_config5", "assert_frozen5", "mix_report", "StreamTeams", "Train5", "Match5",
           "run_attempt5", "run_fullpool5", "phase2_curve", "most_common_baseline", "prediction_logged", "prediction_stats"]
