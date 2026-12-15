"""The self-play runs of Phase 2: the 2.3 diagnostic and the 2.4 learning-proof attempts (with 2.5-2.7, 2.8c,
2.9c-d, c9 and the learning curves).

    run_attempt(k, cfg, out_dir, seed, profile="formal" | "smoke") -> result
        writes out_dir/attempt-k/{config.json, metrics.jsonl, evals.jsonl, curves.md, result.json, env.jsonl,
        snapshots/, weights/, workers/}. result.json: attempt, profile, formal, seed, config, checks {id:
        {status, measured, threshold}}, passed, start_weights_sha256, fresh_init_sha256, sampling, env, c9,
        training_s, ended_by, speed, counters.
    run_diagnostic(out_dir, seed, profile="formal", cfg=None) -> result
        2.3: trains against the random bot only, evaluates every 10 minutes of training with 400 games
        (200 team-swapped pairs, trimmed sampling) and passes at the first evaluation at or above 80% within
        60 minutes of training. Its folder out_dir/diag (weights, logs) is deleted when it ends (2.3b);
        the result (no weights) is returned and written to out_dir/diag.json.

How a run works (the actor in this process, the learner in its own; see actor.py, learner.py, ring.py):
  * Frozen settings are asserted before anything starts (8 workers, TCP loopback, full load at default
    priority with no pinning, format gen9championsvgc2026regmd, 2 PPO passes) and power and heat are logged
    every 30 seconds (at least once a minute; a run on battery is flagged, not discarded) (2.0c).
  * The learner starts from fresh random weights made from the seed; their sha256 must equal make_model's
    for the same seed (2.3b: never 2.3's weights).
  * The training clock runs only while training: evaluation games pause the learner and the clock (A7's
    gates do the same). Before an evaluation no new training games start; the games already running finish
    and are trained on, then the learner pauses.
  * Attempt (readings "Phase 2 run end and confirmation" and "training games and snapshots"): a snapshot at
    the start and every 15 minutes of training; an evaluation every 30 minutes of training (400 games per
    yardstick, trimmed); when both marks (90% vs random, 55% vs max-damage) held at two evaluations in a
    row, a 1,000-game confirmation: if it passes, training ends there and it is the final evaluation; if not,
    training goes on and the count starts again. At 8 hours of training the learner stops (it starts no
    update that would end past the budget) and the final 1,000-game evaluation decides. Then: the top-choice
    rate over 1,000 games per bot (2.4c, information only), the final model against the quarter-way snapshot
    over 1,000 games (2.5), and the final model playing itself until at least 20,000 held-out positions for
    calibration (2.6).

Health watch: if every learner update for 30 minutes of training time in a row is skipped as non-finite
(learner.SkipWatch), the run stops itself early; result.json / diag.json then has ended_by "health_stop" (attempt)
and "health_stop" = the reason, and the command fails with that reason.

The "smoke" profile shrinks every duration and count (it is not a formal result and says so: "formal":
false); it exists so the fast suite exercises the whole loop in about a minute.
"""
from __future__ import annotations

import dataclasses
import json
import math
import multiprocessing as mp
import shutil
import time
import traceback
from datetime import datetime
from pathlib import Path

import torch

from vespasian.config import FROZEN, OPERATING_POINT, run_config
from vespasian.envlog import EnvLogger
from vespasian.eval.calibration import calibration
from vespasian.eval.schedule import pair_schedule
from vespasian.eval.stats import summarize
from vespasian.selfplay.actor import Actor, HoldoutProgram, MatchProgram, SideRole, TrainProgram, subseed
from vespasian.selfplay.learner import (
    GRAD_SHARE_EVERY, HEALTH_SKIP_S, LearnerHealthStop, LearnerProc, cpu_state, load_weights, make_model,
    save_weights, weights_sha256,
)
from vespasian.selfplay.ring import Ring
from vespasian.selfplay.snapshots import SnapshotStore
from vespasian.verify.thresholds2 import THRESHOLDS

T = THRESHOLDS
YARDSTICKS = ("random", "maxdamage")
BYTES_PER_DECISION = 10_000   # ring room per decision (a packed decision is about 6.3 KB, measured)

PROFILES = {
    "formal": {
        "train_s": T["2.4a"]["max_training_hours"] * 3600, "eval_every_s": T["2.4b"]["eval_every_min"] * 60,
        "eval_games": T["2.4b"]["eval_games"], "final_games": T["2.4a"]["final_games"],
        "top_games": T["2.4c"]["games"], "s25_games": T["2.5"]["games"],
        "holdout_positions": T["2.6"]["min_positions"], "snapshot_every_s": 15 * 60,
        "diag_max_s": T["2.3a"]["minutes"] * 60, "diag_eval_every_s": T["2.3a"]["eval_every_min"] * 60,
        "diag_eval_games": T["2.3a"]["eval_games"], "diag_cfg": {},
        "games_per_worker": 32, "env_every_s": 30, "amp": True, "compile": True,
        "health_skip_s": HEALTH_SKIP_S,
    },
    "smoke": {
        "train_s": 7.0, "eval_every_s": 3.0, "eval_games": 16, "final_games": 16, "top_games": 16,
        "s25_games": 16, "holdout_positions": 120, "snapshot_every_s": 2.0,
        "diag_max_s": 5.0, "diag_eval_every_s": 2.5, "diag_eval_games": 16,
        "diag_cfg": {"width": 32, "batch_size": 512},
        "games_per_worker": 6, "env_every_s": 30, "amp": False, "compile": False,
        "health_skip_s": HEALTH_SKIP_S,
    },
}


def _device() -> str:
    return "mps" if torch.backends.mps.is_available() else "cpu"


def _jsonl(path) -> list:
    p = Path(path)
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()]


def assert_frozen(cfg: dict) -> dict:
    """2.0c: the frozen settings every engine run of this phase relies on, asserted before it starts."""
    from vespasian.bridge.server import settings_of
    from vespasian.train.ppo import PPO_PASSES
    s = settings_of(cfg)
    for k, v in s.items():
        if v != FROZEN[k]:
            raise AssertionError(f"frozen setting {k}: {v!r} != {FROZEN[k]!r}")
    if not (PPO_PASSES == FROZEN["ppo_passes"] == T["2.0c"]["ppo_passes"]):
        raise AssertionError("PPO passes per batch must be 2 [B5]")
    if OPERATING_POINT["workers"] != FROZEN["workers"] or OPERATING_POINT["priority"] != "default" \
            or OPERATING_POINT["pinning"] != "none":
        raise AssertionError("operating point must be full load: 8 workers, default priority, no pinning [B8]")
    return {**s, "ppo_passes": PPO_PASSES, "priority": OPERATING_POINT["priority"],
            "pinning": OPERATING_POINT["pinning"], "showdown_commit": FROZEN["showdown_commit"]}


def env_summary(records: list) -> dict:
    ts = [datetime.fromisoformat(r["at"]) for r in records]
    gaps = [(b - a).total_seconds() for a, b in zip(ts, ts[1:])]
    batt = [r for r in records if not r.get("ac")]
    return {"records": len(records), "max_gap_s": round(max(gaps), 3) if gaps else None,
            "on_battery": bool(batt), "battery_records": len(batt),
            "thermal_states": sorted({r.get("thermal_state") for r in records}),
            "first_batt": records[0]["pmset_batt"] if records else None,
            "last_batt": records[-1]["pmset_batt"] if records else None}


def _rate(summary):
    return None if summary is None else summary["rate"]


class _Run:
    """The machinery both runs share: env logger, ring, learner process, actor, bridge and the loops."""

    def __init__(self, d: Path, cfg, seed: int, profile: str):
        self.d = Path(d)
        self.cfg = cfg
        self.seed = int(seed)
        self.profile = profile
        self.P = PROFILES[profile]
        self.bs = int(cfg.batch_size)
        self.device = _device()
        self.snapshots = None
        self.train_prog = None
        self.evals: list[dict] = []
        self.loaded_version = -1
        self.stall_s = 0.0
        self.train_wall_s = 0.0
        self.srv = self.learner = self.ring = self.env = None
        self._threads = None
        self._metrics_seen = 0

    # ---- life cycle
    def start(self) -> None:
        from vespasian.bridge.server import BridgeServer
        from vespasian.model.encoder import Encoder
        from vespasian.thin.teams import load_fixed_teams

        self.d.mkdir(parents=True, exist_ok=True)
        (self.d / "weights").mkdir(exist_ok=True)
        self.run_cfg = run_config(seed=self.seed)
        self.frozen = assert_frozen(self.run_cfg)                       # 2.0c, before anything starts
        self.env = EnvLogger(self.d / "env.jsonl", every_s=self.P["env_every_s"])
        self.env.__enter__()
        self._threads = torch.get_num_threads()
        torch.set_num_threads(1)   # the actor's CPU work is small; the cores belong to the 8 workers
        self.teams = [t["packed"] for t in load_fixed_teams()]
        self.init_seed = subseed(self.seed, "init")
        self.fresh_init_sha256 = weights_sha256(make_model(self.cfg.width, self.init_seed))
        self.ctx = mp.get_context("spawn")
        self.ring = Ring.create(max(4 << 20, int(2.5 * self.bs * BYTES_PER_DECISION)), self.ctx)
        self.wpath = self.d / "weights" / "learner.pt"
        spec = {"width": self.cfg.width, "init_seed": self.init_seed, "trainer_seed": subseed(self.seed, "trainer"),
                "ppo": dataclasses.asdict(self.cfg.ppo_config()), "batch_size": self.bs, "device": self.device,
                "amp": self.P["amp"], "compile": self.P["compile"], "weights_path": str(self.wpath),
                "metrics_path": str(self.d / "metrics.jsonl"), "threads": 2,
                "health_skip_s": self.P["health_skip_s"]}
        self.learner = LearnerProc(spec, self.ring, self.ctx)
        self.actor = Actor(Encoder(), self.device, self.seed)
        self.srv = BridgeServer(self.run_cfg, mode="match", batch_policy=self.actor, scheduler=self.actor,
                                games_per_worker=self.P["games_per_worker"], log_dir=self.d / "workers")
        self.srv.start()                      # workers start while the learner process starts
        self.learner.start()
        self.start_weights_sha256 = self.learner.start_sha256
        self.lmodel = make_model(self.cfg.width, 0).to(self.device)
        self.actor.set_model("learner", self.lmodel)
        self.refresh()
        self.srv.wait_ready()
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
        if self.env is not None:
            self.env.__exit__(None, None, None)
        if self._threads:
            torch.set_num_threads(self._threads)

    # ---- the loop
    def refresh(self) -> None:
        v = self.learner.version()
        if v != self.loaded_version and v >= 0:
            self.lmodel.load_state_dict(load_weights(self.wpath))
            self.loaded_version = v

    def step(self, backpressure: bool) -> None:
        self.learner.check()
        self.refresh()
        if backpressure and self.ring.backlog() >= self.bs:
            t = time.monotonic()
            time.sleep(0.002)    # a whole batch is waiting: stop answering until the learner takes it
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
            # the budget is reached: no update starts after it; games still running are not trained on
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

    # ---- snapshots
    def _maybe_snapshot(self, t: float) -> None:
        if self.snapshots is not None and self.snapshots.due(t):
            self.refresh()
            self.snapshots.save(cpu_state(self.lmodel), t, self.loaded_version)
            self._sync_snapshot_models()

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
                m = make_model(self.cfg.width, 0)
                m.load_state_dict(load_weights(self.snapshots.path(int(key[5:]))))
                self.actor.set_model(key, m.to(self.device))

    # ---- evaluations
    def metrics(self) -> list:
        return _jsonl(self.d / "metrics.jsonl")

    def evaluate(self, kind: str, n_games: int, sched_tag: str, yardsticks=YARDSTICKS, mode: str = "trimmed") -> dict:
        tag = "eval" if mode == "trimmed" else "top_choice"
        a = SideRole("learner", mode, tag)
        plan = [(y, pair_schedule(n_games, subseed(self.seed, "schedule", sched_tag, y)), a, y) for y in yardsticks]
        prog = MatchProgram(plan, self.teams)
        t0 = time.monotonic()
        self.play(prog)
        rows = self.metrics()
        new = rows[self._metrics_seen:]
        if kind in ("periodic", "diag", "final", "confirm"):
            self._metrics_seen = len(rows)
        lab = [r for r in new if r.get("pred_acc") is not None and r.get("pred_labels")]
        if lab:
            pred_acc = sum(r["pred_acc"] * r["pred_labels"] for r in lab) / sum(r["pred_labels"] for r in lab)
        else:
            last = [r for r in rows if r.get("pred_acc") is not None]
            pred_acc = last[-1]["pred_acc"] if last else None
        shares = [r["grad_share"] for r in rows if r.get("grad_share") is not None]
        ents = [r["entropy"] for r in new if isinstance(r.get("entropy"), (int, float))]
        row = {"kind": kind, "index": len(self.evals), "mode": mode, "games_per_yardstick": n_games,
               "training_s": round(self.learner.training_s(), 3), "wall_s": round(time.monotonic() - self.t0, 3),
               "eval_s": round(time.monotonic() - t0, 3), "updates": len(rows),
               "decisions_trained": rows[-1]["decisions"] if rows else 0, "weights_version": self.loaded_version,
               "pred_acc": pred_acc, "pred_acc_window_updates": len(lab),
               "grad_share_last": shares[-1] if shares else None,
               "entropy_mean": (sum(ents) / len(ents)) if ents else None,
               "replayed_games": prog.replays, "tainted_games": prog.c["tainted"]}
        for y in YARDSTICKS:
            sc = prog.scores.get(y)
            row[f"vs_{y}"] = None if not sc else {k: (list(v) if isinstance(v, tuple) else v)
                                                  for k, v in summarize(sc).items()}
        self.evals.append(row)
        with open(self.d / "evals.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row) + "\n")
        return row


def _both_marks(row) -> bool:
    th = T["2.4a"]
    return (row["vs_random"] is not None and row["vs_maxdamage"] is not None
            and row["vs_random"]["rate"] >= th["min_vs_random"] and row["vs_maxdamage"]["rate"] >= th["min_vs_maxdamage"])


def _check(status_ok: bool, measured, threshold, error: str | None = None) -> dict:
    out = {"status": "pass" if status_ok else "fail", "measured": measured, "threshold": threshold}
    if error:
        out["status"] = "error"
        out["error"] = error
    return out


def _fmt_rate(s):
    if not s:
        return "—"
    lo, hi = s["ci"]
    return f"{100 * s['rate']:.1f}% [{100 * lo:.1f}-{100 * hi:.1f}] (n={s['games']})"


def write_curves(path: Path, title: str, evals: list, extra: list[str]) -> int:
    lines = [f"# {title}", "",
             "Win rate against each yardstick over training time (trimmed sampling unless the kind says top-choice; "
             "95% Wilson interval, draws half), opponent-prediction accuracy (pass 1 of the updates since the "
             "previous evaluation), the latest gradient share of the prediction loss and the mean policy "
             "entropy of the batches since the previous evaluation.", "",
             "| # | kind | training time (h) | updates | decisions trained | vs random | vs max-damage | "
             "prediction accuracy | gradient share | entropy (nats) |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    n = 0
    for e in evals:
        pa = "—" if e.get("pred_acc") is None else f"{100 * e['pred_acc']:.1f}%"
        gs = "—" if e.get("grad_share_last") is None else f"{e['grad_share_last']:.3f}"
        en = "—" if e.get("entropy_mean") is None else f"{e['entropy_mean']:.3f}"
        lines.append(f"| {e['index']} | {e['kind']} | {e['training_s'] / 3600:.3f} | {e['updates']} | "
                     f"{e['decisions_trained']} | {_fmt_rate(e.get('vs_random'))} | {_fmt_rate(e.get('vs_maxdamage'))} | "
                     f"{pa} | {gs} | {en} |")
        n += 1
    lines += [""] + extra + [""]
    path.write_text("\n".join(lines))
    return n


# ---------------------------------------------------------------------------------------------- 2.4-2.7
def run_attempt(k: int, cfg, out_dir, seed: int, profile: str = "formal") -> dict:
    if profile not in PROFILES:
        raise ValueError(f"profile must be one of {sorted(PROFILES)}")
    P = PROFILES[profile]
    d = Path(out_dir) / f"attempt-{int(k)}"
    d.mkdir(parents=True, exist_ok=True)
    for name in ("metrics.jsonl", "evals.jsonl", "env.jsonl", "result.json", "curves.md"):
        (d / name).unlink(missing_ok=True)
    (d / "config.json").write_text(json.dumps(dataclasses.asdict(cfg), indent=1))
    R = _Run(d, cfg, seed, profile)
    started = time.time()
    error = None
    out = {"ended_by": None, "final": None, "top": None, "s25": None, "holdout": None, "confirmations": [],
           "quarter": None}
    try:
        R.start()
        R.snapshots = SnapshotStore(d / "snapshots", P["snapshot_every_s"], seed=subseed(seed, "snapshots"))
        R._maybe_snapshot(0.0)                     # the start snapshot
        R.train_prog = TrainProgram("selfplay", R.teams, seed, cfg.gae_lambda, R.ring, cfg.snapshot_share,
                                    R.snapshots, wait=R.wait_for_ring)
        budget, every = float(P["train_s"]), float(P["eval_every_s"])
        streak = 0
        n_periodic = 0
        while True:
            nxt = (n_periodic + 1) * every
            if nxt < budget:
                R.train(nxt)
                n_periodic += 1
                row = R.evaluate("periodic", P["eval_games"], "periodic")
                streak = streak + 1 if _both_marks(row) else 0
                if streak >= T["2.4b"]["early_end_in_a_row"]:
                    conf = R.evaluate("confirm", P["final_games"], "final")
                    out["confirmations"].append(conf["index"])
                    if _both_marks(conf):
                        out["final"], out["ended_by"] = conf, "confirmation"
                        break
                    streak = 0
            else:
                R.train(budget, final=True)
                out["final"] = R.evaluate("final", P["final_games"], "final")
                out["ended_by"] = "time"
                break
        R.learner.stop()                           # training is over; the final weights are the last published
        R.learner.check()
        R.refresh()
        save_weights(cpu_state(R.lmodel), d / "snapshots" / "final.pt")
        out["training_s"] = R.learner.training_s()
        out["n_periodic"] = n_periodic
        out["top"] = R.evaluate("top_choice", P["top_games"], "final", mode="top")
        # 2.5: the final model against the snapshot from a quarter of the way through
        q = R.snapshots.latest_at_or_before(T["2.5"]["at_fraction"] * out["training_s"])
        out["quarter"] = q
        qm = make_model(cfg.width, 0)
        qm.load_state_dict(load_weights(q["path"]))
        R.actor.set_model("quarter", qm.to(R.device))
        prog = MatchProgram([("quarter", pair_schedule(P["s25_games"], subseed(seed, "schedule", "2.5")),
                              SideRole("learner", "trimmed", "eval"), SideRole("quarter", "trimmed", "eval"))],
                            R.teams)
        R.play(prog)
        out["s25"] = {k2: (list(v) if isinstance(v, tuple) else v) for k2, v in summarize(prog.scores["quarter"]).items()}
        out["s25"]["replayed_games"] = prog.replays
        # 2.6: held-out self-play positions of the final model, trimmed
        ho = HoldoutProgram("learner", P["holdout_positions"], R.teams, seed)
        R.play(ho)
        cal = calibration(ho.pred, ho.outcome, bins=T["2.6"]["bins"])
        out["holdout"] = {"positions": cal["n"], "games": ho.c["games"], "avg_gap": cal["avg_gap"],
                          "avg_gap_unweighted": cal["avg_gap_unweighted"], "bins": cal["bins"],
                          "discarded": ho.c["discarded"], "tainted": ho.c["tainted"]}
    except LearnerHealthStop as e:            # the health watch ended the run early; it says why
        out["ended_by"], out["health_stop"] = "health_stop", str(e)
        error = traceback.format_exc()
    except Exception:
        error = traceback.format_exc()
    finally:
        R.close()
    result = _attempt_result(k, cfg, seed, profile, R, out, error, started)
    (d / "result.json").write_text(json.dumps(result, indent=1, default=str))
    if out.get("health_stop"):
        raise RuntimeError(f"attempt {k} stopped early by the health watch (result.json written): "
                           f"{out['health_stop']}\n{error}")
    if error:
        raise RuntimeError(f"attempt {k} failed with an error (result.json written):\n{error}")
    return result


def _attempt_result(k, cfg, seed, profile, R: _Run, out: dict, error, started) -> dict:
    P = PROFILES[profile]
    d = R.d
    metrics = _jsonl(d / "metrics.jsonl")
    evals = R.evals
    env = env_summary(R.env.records if R.env else [])
    frozen = getattr(R, "frozen", None)
    tp = R.train_prog
    act = R.actor if hasattr(R, "actor") else None
    sampling = {t: sorted(v) for t, v in act.sampling.items()} if act else {}
    checks = {}
    err = None if not error else error.strip().splitlines()[-1]

    def safe(cid, fn):
        try:
            checks[cid] = fn()
        except Exception as e:  # a check that can't be computed (for example after an error)
            checks[cid] = {"status": "error", "measured": None, "threshold": dict(T.get(cid, {})),
                           "error": err or f"{type(e).__name__}: {e}"}

    th0c = dict(T["2.0c"])
    safe("2.0c", lambda: _check(frozen is not None and env["max_gap_s"] is not None
                                and env["max_gap_s"] <= th0c["env_log_every_s"] and env["records"] >= 2,
                                {"frozen_asserted": frozen, "env": env, "flag_on_battery": env["on_battery"]},
                                th0c))
    safe("2.3b", lambda: _check(R.start_weights_sha256 == R.fresh_init_sha256,
                                {"start_weights_sha256": R.start_weights_sha256,
                                 "fresh_init_sha256": R.fresh_init_sha256, "init_seed": R.init_seed}, dict(T["2.3b"])))
    fin = out.get("final")

    def c24a():
        th = dict(T["2.4a"])
        ok = (fin is not None and _both_marks(fin) and fin["vs_random"]["games"] == P["final_games"]
              and fin["vs_maxdamage"]["games"] == P["final_games"])
        return _check(ok, {"vs_random": fin["vs_random"], "vs_maxdamage": fin["vs_maxdamage"],
                           "final_eval": fin["index"], "ended_by": out["ended_by"],
                           "training_hours": out["training_s"] / 3600, "games_each": P["final_games"]}, th)
    safe("2.4a", c24a)

    def c24b():
        th = dict(T["2.4b"])
        per = [e for e in evals if e["kind"] == "periodic"]
        conf = [e for e in evals if e["kind"] == "confirm"]
        counts_ok = all(e["vs_random"]["games"] == P["eval_games"] and e["vs_maxdamage"]["games"] == P["eval_games"]
                        and e["mode"] == "trimmed" for e in per)
        conf_ok = all(e["vs_random"]["games"] == P["final_games"] and e["mode"] == "trimmed" for e in conf)
        every = P["eval_every_s"]
        on_time = all(e["training_s"] >= (i + 1) * every for i, e in enumerate(per))
        if out["ended_by"] == "time":
            rule_ok = len(per) == math.ceil(P["train_s"] / every) - 1
        else:
            rule_ok = (len(per) >= 2 and _both_marks(per[-1]) and _both_marks(per[-2]) and bool(conf)
                       and _both_marks(conf[-1]) and conf[-1] is fin)
        ok = counts_ok and conf_ok and on_time and rule_ok and sampling.get("eval") == ["trimmed"]
        return _check(ok, {"periodic": [{"index": e["index"], "training_s": e["training_s"],
                                         "vs_random": _rate(e["vs_random"]), "vs_maxdamage": _rate(e["vs_maxdamage"])}
                                        for e in per],
                           "confirmations": [{"index": e["index"], "training_s": e["training_s"],
                                              "vs_random": _rate(e["vs_random"]), "vs_maxdamage": _rate(e["vs_maxdamage"])}
                                             for e in conf],
                           "every_s": every, "games_each": P["eval_games"], "ended_by": out["ended_by"],
                           "counts_ok": counts_ok, "on_time": on_time, "rule_followed": rule_ok}, th)
    safe("2.4b", c24b)

    def c24c():
        top = out["top"]
        ok = top is not None and all(top[f"vs_{y}"]["games"] == P["top_games"] for y in YARDSTICKS)
        return _check(ok, {"vs_random": top["vs_random"], "vs_maxdamage": top["vs_maxdamage"],
                           "information_only": True}, dict(T["2.4c"]))
    safe("2.4c", c24c)

    def c25():
        s = out["s25"]
        ok = s["games"] == P["s25_games"] and s["rate"] >= T["2.5"]["min_rate"]
        return _check(ok, {**s, "quarter_snapshot": out["quarter"], "training_s": out["training_s"]}, dict(T["2.5"]))
    safe("2.5", c25)

    def c26():
        h = out["holdout"]
        ok = h["positions"] >= P["holdout_positions"] and h["avg_gap"] <= T["2.6"]["max_gap"]
        return _check(ok, h, dict(T["2.6"], positions_asked=P["holdout_positions"]))
    safe("2.6", c26)

    def c27a():
        nf_learner = sum(int(r.get("nonfinite", 0)) for r in metrics)
        skipped = sum(1 for r in metrics if r.get("skipped"))
        nf_actor = act.c["rows_nonfinite"]
        ok = bool(metrics) and nf_learner == 0 and nf_actor == 0 and skipped == 0
        return _check(ok, {"learner_nonfinite_minibatches": nf_learner, "skipped_updates": skipped,
                           "actor_nonfinite_outputs": nf_actor, "updates": len(metrics)}, dict(T["2.7a"]))
    safe("2.7a", c27a)

    def c27b():
        ents = [r["entropy"] for r in metrics]
        ok = bool(ents) and all(isinstance(e, (int, float)) and e > T["2.7b"]["min_entropy_nats"] for e in ents)
        return _check(ok, {"min_entropy": min(ents) if ents else None, "mean_entropy": sum(ents) / len(ents) if ents else None,
                           "batches": len(ents)}, dict(T["2.7b"]))
    safe("2.7b", c27b)

    def c27c():
        sc = tp.p1_scores
        s = summarize(sc)
        ok = abs(s["rate"] - T["2.7c"]["center"]) <= T["2.7c"]["tolerance"] + 1e-12
        return _check(ok, {"p1_rate": s["rate"], "games": s["games"], "draws": s["draws"],
                           "ci": list(s["ci"])}, dict(T["2.7c"]))
    safe("2.7c", c27c)

    want = {"learner_train": ["train"], "snapshot": ["trimmed"], "eval": ["trimmed"], "top_choice": ["top"]}
    safe("2.8c", lambda: _check(sampling == want, {"sampling": sampling, "expected": want}, dict(T["2.8c"])))
    safe("2.9c", lambda: _check(bool(evals) and all(e.get("pred_acc") is not None for e in evals),
                                {"evaluations": len(evals), "pred_acc": [e.get("pred_acc") for e in evals]},
                                dict(T["2.9c"])))
    shares = [(r["update"], r["grad_share"]) for r in metrics if r.get("grad_share") is not None]
    due = [r["update"] for r in metrics if r["update"] % GRAD_SHARE_EVERY == 0]
    safe("2.9d", lambda: _check(bool(due) and {u for u, _ in shares} == set(due)
                                and all(isinstance(s, (int, float)) and math.isfinite(s) for _, s in shares),
                                {"measurements": len(shares), "due": len(due), "every_updates": GRAD_SHARE_EVERY,
                                 "values": shares[:200]}, dict(T["2.9d"])))
    vals = [s for _, s in shares if isinstance(s, (int, float)) and math.isfinite(s)]
    share_mean = sum(vals) / len(vals) if vals else float("nan")

    curve_extra = []
    if out.get("top"):
        curve_extra.append(f"Top-choice (2.4c, information only): vs random {_fmt_rate(out['top']['vs_random'])}, "
                           f"vs max-damage {_fmt_rate(out['top']['vs_maxdamage'])}.")
    if out.get("s25"):
        curve_extra.append(f"Final vs quarter-way snapshot (2.5): {_fmt_rate(out['s25'])}.")
    if out.get("holdout"):
        curve_extra.append(f"Calibration (2.6): average gap {out['holdout']['avg_gap']:.4f} over "
                           f"{out['holdout']['positions']} held-out positions.")
    if profile != "formal":
        curve_extra.append(f"Profile '{profile}': shrunken counts and durations, not a formal result.")

    def ccurves():
        n = write_curves(d / "curves.md", f"Attempt {k} learning curves", evals, curve_extra)
        return _check(n >= 1, {"rows": n, "path": str(d / "curves.md")}, dict(T["curves"]))
    safe("curves", ccurves)

    main_ids = ["2.0c", "2.3b", "2.4a", "2.4b", "2.4c", "2.5", "2.6", "2.7a", "2.7b", "2.7c", "2.8c", "2.9c",
                "2.9d", "curves"]
    passed = error is None and all(checks[c]["status"] == "pass" for c in main_ids)
    above = bool(vals) and share_mean > T["c9"]["trigger_share"]
    trigger = bool(above and not passed)
    checks["c9"] = {"status": "fail" if trigger else ("pass" if vals else "error"),
                    "measured": {"share_mean": share_mean if vals else None, "measurements": len(vals),
                                 "above_mark": above, "attempt_passed": passed, "trigger": trigger},
                    "threshold": dict(T["c9"])}
    if not vals:
        checks["c9"]["error"] = err or "no gradient-share measurement"

    stats = {"actor": dict(act.c) if act else None, "train": dict(tp.c) if tp else None,
             "ring": getattr(R, "ring_stats", None),
             "bridge": R.srv.totals() if R.srv else None, "stall_s": round(R.stall_s, 3),
             "train_wall_s": round(R.train_wall_s, 3),
             "snapshots": R.snapshots.entries if R.snapshots else None,
             "snapshot_picks": R.snapshots.picks if R.snapshots else None}
    tr_s = out.get("training_s") or (R.learner.training_s() if R.learner else 0.0)
    trained = metrics[-1]["decisions"] if metrics else 0
    return {
        "attempt": int(k), "profile": profile, "formal": profile == "formal", "seed": int(seed),
        "config": dataclasses.asdict(cfg), "checks": checks, "passed": passed,
        "start_weights_sha256": getattr(R, "start_weights_sha256", None),
        "fresh_init_sha256": getattr(R, "fresh_init_sha256", None),
        "sampling": sampling, "env": env, "c9": {"share_mean": share_mean if vals else None, "trigger": trigger},
        "training_s": tr_s, "ended_by": out.get("ended_by"), "health_stop": out.get("health_stop"),
        "updates": len(metrics),
        "speed": {"decisions_trained_per_training_s": trained / tr_s if tr_s else None,
                  "decisions_trained": trained,
                  "actor_decisions": act.c["decisions"] if act else None},
        "device": R.device, "amp": R.P["amp"], "compile": R.P["compile"],
        "started": started, "finished": time.time(), "error": error, "counters": stats,
    }


# ---------------------------------------------------------------------------------------------- 2.3
def run_diagnostic(out_dir, seed: int, profile: str = "formal", cfg=None) -> dict:
    from vespasian.selfplay.attempt import ATTEMPT_1
    if profile not in PROFILES:
        raise ValueError(f"profile must be one of {sorted(PROFILES)}")
    P = PROFILES[profile]
    cfg = cfg or dataclasses.replace(ATTEMPT_1, **P["diag_cfg"])
    out_dir = Path(out_dir)
    d = out_dir / "diag"
    if d.exists():
        shutil.rmtree(d)
    R = _Run(d, cfg, seed, profile)
    started = time.time()
    error = None
    health_stop = None
    passed_at = None
    try:
        R.start()
        R.train_prog = TrainProgram("vs_random", R.teams, seed, cfg.gae_lambda, R.ring, wait=R.wait_for_ring)
        budget, every = float(P["diag_max_s"]), float(P["diag_eval_every_s"])
        n = 0
        while True:
            nxt = min((n + 1) * every, budget)
            last = nxt >= budget
            R.train(nxt, final=last)
            n += 1
            row = R.evaluate("diag", P["diag_eval_games"], "diag", yardsticks=("random",))
            if row["vs_random"]["rate"] >= T["2.3a"]["min_rate"] and row["vs_random"]["games"] == P["diag_eval_games"]:
                passed_at = row
                break
            if last:
                break
        R.learner.stop()
    except LearnerHealthStop as e:            # the health watch ended the run early; it says why
        health_stop = str(e)
        error = traceback.format_exc()
    except Exception:
        error = traceback.format_exc()
    finally:
        R.close()
    metrics = _jsonl(d / "metrics.jsonl")
    env = env_summary(R.env.records if R.env else [])
    frozen = getattr(R, "frozen", None)
    training_s = R.learner.training_s() if R.learner else 0.0
    shutil.rmtree(d, ignore_errors=True)            # 2.3b: the diagnostic's weights are discarded
    gone = not d.exists()
    th = dict(T["2.3a"])
    checks = {
        "2.0c": _check(frozen is not None and env["max_gap_s"] is not None and env["max_gap_s"] <= T["2.0c"]["env_log_every_s"]
                       and env["records"] >= 2, {"frozen_asserted": frozen, "env": env,
                                                 "flag_on_battery": env["on_battery"]}, dict(T["2.0c"])),
        "2.3a": _check(passed_at is not None and error is None,
                       {"passed_at": None if passed_at is None else {"index": passed_at["index"],
                                                                      "training_s": passed_at["training_s"],
                                                                      "vs_random": passed_at["vs_random"]},
                        "evaluations": [{"index": e["index"], "training_s": e["training_s"],
                                         "vs_random": _rate(e["vs_random"])} for e in R.evals],
                        "training_s": training_s, "max_training_s": P["diag_max_s"],
                        "eval_every_s": P["diag_eval_every_s"], "games_each": P["diag_eval_games"]}, th),
        "2.3b": _check(gone, {"diag_dir_deleted": gone, "path": str(d),
                              "start_weights_sha256": getattr(R, "start_weights_sha256", None),
                              "fresh_init_sha256": getattr(R, "fresh_init_sha256", None)}, dict(T["2.3b"])),
    }
    if error:
        for cid in ("2.3a",):
            checks[cid]["status"] = "error"
            checks[cid]["error"] = error.strip().splitlines()[-1]
    result = {"profile": profile, "formal": profile == "formal", "seed": int(seed), "config": dataclasses.asdict(cfg),
              "evals": R.evals, "checks": checks, "training_s": training_s, "updates": len(metrics),
              "metrics_tail": metrics[-5:], "env": env,
              "sampling": {t: sorted(v) for t, v in R.actor.sampling.items()} if hasattr(R, "actor") else {},
              "start_weights_sha256": getattr(R, "start_weights_sha256", None),
              "fresh_init_sha256": getattr(R, "fresh_init_sha256", None),
              "device": R.device, "started": started, "finished": time.time(), "error": error,
              "health_stop": health_stop}
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "diag.json").write_text(json.dumps(result, indent=1, default=str))
    if health_stop:
        raise RuntimeError(f"the 2.3 diagnostic stopped early by the health watch (diag.json written): "
                           f"{health_stop}\n{error}")
    if error:
        raise RuntimeError(f"the 2.3 diagnostic failed with an error (diag.json written):\n{error}")
    return result


__all__ = ["run_attempt", "run_diagnostic", "PROFILES", "assert_frozen", "env_summary"]
