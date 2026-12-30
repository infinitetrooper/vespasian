"""Test helpers for Phase 7's loop-based tests (committed with the plan; edited by no part).

A scripted trainer that carries every piece of trainer state check 7.2 names (a real tiny model and Adam optimiser,
the opponent mix's statistics, the not-a-number guard's trigger times, decision / draw / discard counters, the
adaptive learning rate, held by the optimiser alone and moved by ppo.next_lr from a scripted KL), so a resume test can compare them field by field. It can "die" at a
chosen update (raising Died, the in-process stand-in for kill -9: the League object is then abandoned and a fresh
one is built on the same folder) and it records one trigger of the not-a-number guard at chosen updates.

The player is Phase 6's ScriptedPlayer (vespasian/league/scripted.py): scripted scores, every game logged exactly
as its schedule says.

child_run(...) is the body of a child process for the real kill -9 tests: it runs the loop with this trainer and a
fake clock, prints "UPDATES <n>" after every update (flushed), and never returns on its own before `max_updates`.
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import torch

from vespasian.league import guard, mix, model_api, purity
from vespasian.league.scripted import ScriptedPlayer, scores_for  # noqa: F401  (re-exported for the tests)

SEED = 7070
ADAPTIVE = dict(lr=3e-4, entropy_coef=0.01, lr_schedule="adaptive", target_kl=0.015, lr_min=1e-5, lr_max=1e-3)


def scripted_kl(update: int) -> float:
    """Down, down, then up / down in turn: the rate keeps moving and stays away from the starting rate."""
    if update <= 2:
        return 0.05
    return {0: 0.001, 2: 0.05}.get(update % 4, 0.015)


class FakeClock:
    def __init__(self, t: float = 1_000.0):
        self.t = float(t)

    def __call__(self) -> float:
        return self.t


class Died(RuntimeError):
    """The scripted trainer's stand-in for being killed (the test abandons the League object)."""


class ScriptedTrainer7:
    def __init__(self, seed: int = 1, clock: FakeClock | None = None, advance_s: float = 37.0,
                 die_at_update: int | None = None, nan_at_updates=(), on_update=None, ppo=None, kl=None):
        from vespasian.train.ppo import PPOConfig

        self.cfg = ppo or PPOConfig(**ADAPTIVE)
        self.kl = kl or scripted_kl
        self.rates: list = []                         # (update, the rate it was trained with)
        self.model = model_api.build(model_api.tiny_config(), seed=seed)
        self.opt = torch.optim.Adam(self.model.parameters(), lr=self.cfg.lr)
        self.pos = model_api.fixed_positions(4, seed)
        self.paused = True
        self.calls: list = []
        self.updates = 0
        self.games = 0
        self.decisions = 0
        self.draws = 0
        self.capped = 0
        self.discarded = 0
        self.feed = purity.TrainingFeed()
        self.mix = mix.OpponentMix(seed=seed + 11)
        self.clock = clock
        self.guard = guard.NanGuard("/nonexistent-alerts-never-written", clock=(clock or (lambda: 0.0)),
                                    alert_at=10**9)
        self.paths: dict = {}
        self.entropy_coef = self.cfg.entropy_coef
        self.advance_s = float(advance_s)
        self.die_at_update = die_at_update
        self.nan_at_updates = set(nan_at_updates)
        self.on_update = on_update
        self.last_losses: dict = {}

    @property
    def lr(self) -> float:
        return float(self.opt.param_groups[0]["lr"])

    # ---- the Trainer protocol (loop.py) -------------------------------------------------------------------
    def train_updates(self, n: int) -> dict:
        if self.paused:
            raise RuntimeError("train_updates while paused")
        from vespasian.train.ppo import next_lr

        self.model.train()
        for _ in range(int(n)):
            if self.die_at_update is not None and self.updates + 1 >= self.die_at_update:
                raise Died(f"scripted death before update {self.updates + 1}")
            self.opt.zero_grad()
            logits, value = model_api.forward(self.model, self.pos)
            loss = value.mean() + torch.where(torch.isfinite(logits), logits, torch.zeros_like(logits)).mean()
            loss.backward()
            self.opt.step()
            self.updates += 1
            for _g in range(3):                       # three training games per update
                pick = self.mix.next_game()
                self.games += 1
                self.decisions += 40
                if pick["opponent"] != "self":
                    self.mix.record(pick["opponent"], 1.0 if (self.games % 3) else 0.0)
                    self.feed.add({"kind": "train_past", "learner_seat": "p1",
                                   "positions": {"p1": [1], "p2": [2]}})
                else:
                    self.feed.add({"kind": "train_self", "learner_seat": "p1",
                                   "positions": {"p1": [1], "p2": [2]}})
            if self.updates % 17 == 0:
                self.draws += 1
            if self.updates in self.nan_at_updates:
                self.guard.record("scripted not-a-number")
            used, kl = self.lr, self.kl(self.updates)
            new, change = next_lr(used, kl, self.cfg)
            for g in self.opt.param_groups:
                g["lr"] = new
            self.rates.append((self.updates, used))
            self.last_losses = {"policy": float(loss.detach()), "value": float(value.mean().detach()),
                                "opp": 0.0, "opp_accuracy": 0.25, "approx_kl": kl, "lr": used, "lr_next": new,
                                "lr_change": change}
            if self.clock is not None:
                self.clock.t += self.advance_s
            if self.on_update is not None:
                self.on_update(self.updates)
        self.model.eval()
        self.calls.append(("train", int(n)))
        return {"updates": int(n), "games": 3 * int(n)}

    def snapshot(self) -> dict:
        return {"weights": {k: v.detach().clone() for k, v in self.model.state_dict().items()},
                "optimizer": copy.deepcopy(self.opt.state_dict()), "step": self.updates}

    def pause(self) -> None:
        self.paused = True
        self.calls.append(("pause",))

    def resume(self) -> None:
        self.paused = False
        self.calls.append(("resume",))

    def load(self, weights, optimizer_state) -> None:
        self.model.load_state_dict(weights)
        if optimizer_state is not None:
            self.opt.load_state_dict(optimizer_state)
        self.calls.append(("load", model_api.weights_sha256(self.model)))

    def add_opponent(self, version, path) -> None:
        if version not in self.mix.stats:
            self.mix.add_version(version)
        self.paths[version] = str(path)

    def state(self) -> dict:
        return {"kind": "scripted7", "updates": self.updates, "games": self.games, "decisions": self.decisions,
                "draws": self.draws, "capped": self.capped, "discarded": self.discarded,
                "feed_counts": dict(self.feed.counts), "schedule_seeds_in_training": 0,
                "mix": self.mix.to_json(), "nan_guard": self.guard.to_json(), "lr": self.lr,
                "entropy_coef": self.entropy_coef, "paths": {str(k): v for k, v in self.paths.items()},
                "losses": dict(self.last_losses)}

    def restore(self, d: dict) -> None:
        self.updates = int(d["updates"])
        self.games = int(d["games"])
        self.decisions = int(d["decisions"])
        self.draws, self.capped, self.discarded = int(d["draws"]), int(d["capped"]), int(d["discarded"])
        self.mix = mix.OpponentMix.from_json(d["mix"])
        self.guard = guard.NanGuard.from_json(d["nan_guard"], "/nonexistent-alerts-never-written",
                                              clock=(self.clock or (lambda: 0.0)))
        self.paths = {int(k) if k.isdecimal() else k: v for k, v in d["paths"].items()}
        self.feed = purity.TrainingFeed()
        self.feed.counts = {k: int(n) for k, n in d["feed_counts"].items()}

    def pids(self) -> dict:
        import os

        return {"trainer": [os.getpid()], "inference": [os.getpid()], "node_worker": []}


def loop_config(k_updates: int = 5, run_seed: int = SEED, **kw):
    from vespasian.league import loop

    base = dict(run_seed=run_seed, k_updates=k_updates, pairs=2, eval_pairs=1, rating_pairs=1, max_in_flight=1,
                model_config=model_api.tiny_config(), round_robin_pairs=0, top_choice=False)
    base.update(kw)
    return loop.LoopConfig(**base)


def gate_script(n_checks: int, promote=(), below45=(), default=0.5) -> dict:
    """Scripted challenger rates against the best, by check number: 0.60 promotes, 0.40 fails below 45%, the
    default (0.50) fails without being below 45%."""
    out = {}
    for c in range(1, n_checks + 1):
        out[c] = 0.60 if c in promote else (0.40 if c in below45 else default)
    return out


def child_run(run_dir: str, k_updates: int, max_updates: int, checkpoint_every_s: float = 600.0,
              seed: int = 1) -> None:
    """Body of a child process for the real kill -9 tests (tests/phase7/test_resume.py): runs the loop with a fake
    clock (37 s per update, so a rolling checkpoint lands about every 16 updates) and prints "UPDATES <n>" after
    every update. The parent kills it with SIGKILL; it never ends by itself before max_updates."""
    from vespasian.league import loop
    from vespasian.ops import ckpt

    clock = FakeClock()

    def say(n):
        sys.stdout.write(f"UPDATES {n}\n")
        sys.stdout.flush()

    tr = ScriptedTrainer7(seed=seed, clock=clock, nan_at_updates=(9, 23), on_update=say)
    player = ScriptedPlayer(tr, gate=gate_script(100, promote=(2, 5, 9), below45=(3, 4)))
    cfg = loop_config(k_updates=k_updates)
    rd = Path(run_dir)
    lg = loop.League(rd, cfg, tr, player=player, clock=clock, store=ckpt.RollingStore(rd / "rolling", keep=3),
                     checkpoint_every_s=checkpoint_every_s, chunk_updates=1, config_hash="hash-A", witness=True)
    lg.run(checks=max_updates // k_updates + 1)
    sys.stdout.write("DONE\n")
    sys.stdout.flush()


def read_json(p) -> dict:
    return json.loads(Path(p).read_text())
