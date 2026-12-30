"""A scripted trainer for Phase 7's loop checks (7.2), used by `verify phase-7` (through resume.run_checks). The fast
tests carry their own copy on purpose (tests/phase7/helpers7.py), as Phase 6 did with league/scripted.py.

It carries every piece of trainer state check 7.2 names: a real tiny model and Adam optimiser trained a little on
fixed positions (so weights and optimiser state really change), the opponent mix's statistics, the not-a-number
guard's trigger times, decision / draw / discard counters, the learning rate (held by
the optimiser alone and moved by ppo.next_lr from a scripted KL, as the real trainers do), plus
Phase 7's trainer protocol additions (state() counters and pids()). It can "die" at a chosen update (Died, the
in-process stand-in for kill -9) and records one not-a-number trigger at chosen updates. The player is Phase 6's
ScriptedPlayer (vespasian/league/scripted.py).

child_run(...) is the body of a child process for the real kill -9 check: the loop with this trainer and a fake clock
(37 s of run time per update), "UPDATES <n>" printed after every update (flushed); it never ends on its own before
max_updates.
"""
from __future__ import annotations

import copy
import os
import sys
from pathlib import Path

import torch

from vespasian.league import guard, mix, model_api, purity

SECONDS_PER_UPDATE = 37.0
_NO_ALERTS = "/nonexistent-alerts-never-written"
ADAPTIVE = {"lr": 3e-4, "entropy_coef": 0.01, "lr_schedule": "adaptive", "target_kl": 0.015, "lr_min": 1e-5,
            "lr_max": 1e-3}


def scripted_kl(update: int) -> float:
    """Down, down, then up / down in turn: the adaptive rate keeps moving and stays away from the starting rate."""
    if update <= 2:
        return 0.05
    return {0: 0.001, 2: 0.05}.get(update % 4, 0.015)


class FakeClock:
    def __init__(self, t: float = 1_000.0):
        self.t = float(t)

    def __call__(self) -> float:
        return self.t


class Died(RuntimeError):
    """The scripted trainer's stand-in for being killed (the League object is abandoned)."""


class ScriptedTrainer7:
    def __init__(self, seed: int = 1, clock: FakeClock | None = None, advance_s: float = SECONDS_PER_UPDATE,
                 die_at_update: int | None = None, nan_at_updates=(), on_update=None, ppo=None, kl=scripted_kl):
        from vespasian.train.ppo import PPOConfig

        self.cfg = ppo or PPOConfig(**ADAPTIVE)
        self.kl = kl
        self.model = model_api.build(model_api.tiny_config(), seed=seed)
        self.opt = torch.optim.Adam(self.model.parameters(), lr=self.cfg.lr)
        self.pos = model_api.fixed_positions(4, seed)
        self.paused = True
        self.updates = self.games = self.decisions = self.draws = self.capped = self.discarded = 0
        self.feed = purity.TrainingFeed()
        self.mix = mix.OpponentMix(seed=seed + 11)
        self.clock = clock
        self.guard = guard.NanGuard(_NO_ALERTS, clock=(clock or (lambda: 0.0)), alert_at=10**9)
        self.paths: dict = {}
        self.entropy_coef = self.cfg.entropy_coef
        self.advance_s = float(advance_s)
        self.die_at_update = die_at_update
        self.nan_at_updates = set(nan_at_updates)
        self.on_update = on_update
        self.last_losses: dict = {}

    @property
    def lr(self) -> float:
        from vespasian.train.ppo import saved_lr

        return saved_lr(self.opt.state_dict())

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
            for _g in range(3):
                pick = self.mix.next_game()
                self.games += 1
                self.decisions += 40
                kind = "train_self"
                if pick["opponent"] != "self":
                    self.mix.record(pick["opponent"], 1.0 if (self.games % 3) else 0.0)
                    kind = "train_past"
                self.feed.add({"kind": kind, "learner_seat": "p1", "positions": {"p1": [1], "p2": [2]}})
            if self.updates % 17 == 0:
                self.draws += 1
            if self.updates in self.nan_at_updates:
                self.guard.record("scripted not-a-number")
            self.last_losses = {"policy": float(loss.detach()), "value": float(value.mean().detach()), "opp": 0.0,
                                "opp_accuracy": 0.25}
            used, kl = self.lr, self.kl(self.updates)
            new, change = next_lr(used, kl, self.cfg)
            for g in self.opt.param_groups:
                g["lr"] = new
            self.last_losses.update(approx_kl=kl, lr=used, lr_next=new, lr_change=change)
            if self.clock is not None:
                self.clock.t += self.advance_s
            if self.on_update is not None:
                self.on_update(self.updates)
        self.model.eval()
        return {"updates": int(n), "games": 3 * int(n)}

    def snapshot(self) -> dict:
        return {"weights": {k: v.detach().clone() for k, v in self.model.state_dict().items()},
                "optimizer": copy.deepcopy(self.opt.state_dict()), "step": self.updates}

    def pause(self) -> None:
        self.paused = True

    def resume(self) -> None:
        self.paused = False

    def load(self, weights, optimizer_state) -> None:
        self.model.load_state_dict(weights)
        if optimizer_state is not None:
            self.opt.load_state_dict(optimizer_state)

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
        self.updates, self.games, self.decisions = int(d["updates"]), int(d["games"]), int(d["decisions"])
        self.draws, self.capped, self.discarded = int(d["draws"]), int(d["capped"]), int(d["discarded"])
        self.mix = mix.OpponentMix.from_json(d["mix"])
        self.guard = guard.NanGuard.from_json(d["nan_guard"], _NO_ALERTS, clock=(self.clock or (lambda: 0.0)))
        self.paths = {int(k) if k.isdecimal() else k: v for k, v in d["paths"].items()}
        self.feed = purity.TrainingFeed()
        self.feed.counts = {k: int(n) for k, n in d["feed_counts"].items()}

    def pids(self) -> dict:
        return {"trainer": [os.getpid()], "inference": [os.getpid()], "node_worker": []}


class RunScriptedTrainer(ScriptedTrainer7):
    """The scripted trainer as the run command drives it (ops/run.py, development configurations only: "dev": true,
    dev_run "trainer": "scripted"). On top of ScriptedTrainer7 it writes what a real trainer writes, so the run
    command's tests see the real files:
      - the not-a-number guard writes its alert files into RUN_DIR/alerts (the 3rd trigger inside 24 h of the
        run's clock), as Phase 5's trainer's guard does;
      - the training games the seeded 1-in-1,000 draw picks (disk.keep_full_log) get a full log in
        RUN_DIR/gamelogs/train/game-<n>.log (a scripted game has no replay record: "replay" is null);
    and it has the knobs the injected cases need: a discarded game every `discard_every` updates, the decisions per
    update cut to `slow_factor` after `slow_after_update` (a throughput drop), and `update_sleep_s` of real time per
    update (so a test can kill the process mid-run)."""

    def __init__(self, run_dir, run_seed: int, *, seed: int = 1, clock: FakeClock | None = None,
                 seconds_per_update: float = SECONDS_PER_UPDATE, update_sleep_s: float = 0.0, nan_at_updates=(),
                 discard_every: int = 0, slow_after_update: int | None = None, slow_factor: float = 0.25, ppo=None):
        super().__init__(seed=seed, clock=clock, advance_s=seconds_per_update, nan_at_updates=nan_at_updates, ppo=ppo)
        self.run_dir = Path(run_dir)
        self.run_seed = int(run_seed)
        self.update_sleep_s = float(update_sleep_s)
        self.discard_every = int(discard_every or 0)
        self.slow_after_update = None if slow_after_update is None else int(slow_after_update)
        self.slow_factor = float(slow_factor)
        self.guard = guard.NanGuard(self.run_dir / "alerts", clock=(clock or (lambda: 0.0)))

    def train_updates(self, n: int) -> dict:
        import json
        import time

        from vespasian.ops import disk

        for _ in range(int(n)):
            g0, d0 = self.games, self.decisions
            super().train_updates(1)
            if self.slow_after_update is not None and self.updates > self.slow_after_update:
                self.decisions = d0 + int(round((self.decisions - d0) * self.slow_factor))
            if self.discard_every and self.updates % self.discard_every == 0:
                self.discarded += 1
            for g in range(g0, self.games):
                if disk.keep_full_log(self.run_seed, g):
                    p = self.run_dir / "gamelogs" / "train" / f"game-{g:09d}.log"
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_text(json.dumps({"game": g, "kind": "train", "scripted": True, "replay": None}))
            if self.update_sleep_s:
                time.sleep(self.update_sleep_s)
        return {"updates": int(n), "games": 3 * int(n)}

    def restore(self, d: dict) -> None:
        super().restore(d)
        self.guard = guard.NanGuard.from_json(d["nan_guard"], self.run_dir / "alerts",
                                              clock=(self.clock or (lambda: 0.0)))

    def pids(self) -> dict:
        return {"trainer": [os.getpid()], "inference": [os.getpid()], "gate_runner": [os.getpid()],
                "node_worker": []}

    def live_settings(self) -> dict:
        """No bridge: the scripted trainer reports the frozen values it runs under (the run's start record names the
        source)."""
        from vespasian.config import FROZEN
        from vespasian.train.ppo import PPO_PASSES

        return {**{k: FROZEN[k] for k in FROZEN}, "ppo_passes": PPO_PASSES, "source": "scripted trainer (no bridge)"}

    def close(self) -> None:
        pass


def loop_config(run_seed: int, k_updates: int = 5):
    from vespasian.league import loop

    return loop.LoopConfig(run_seed=run_seed, k_updates=k_updates, pairs=2, eval_pairs=1, rating_pairs=1,
                           max_in_flight=1, model_config=model_api.tiny_config(), round_robin_pairs=0,
                           top_choice=False)


def gate_script(n_checks: int, promote=(), below45=(), default=0.5) -> dict:
    """The challenger's rate against the best by check: 0.60 promotes, 0.40 fails below 45%, 0.50 fails."""
    return {c: (0.60 if c in promote else (0.40 if c in below45 else default)) for c in range(1, n_checks + 1)}


def league(run_dir, trainer, clock, *, run_seed: int, script, k: int = 5, hooks=None, config_hash="hash-A",
           override=None, every: float = 600.0, crash_at=None, witness: bool = True):
    from vespasian.league import loop
    from vespasian.league.scripted import ScriptedPlayer
    from vespasian.ops import ckpt

    player = ScriptedPlayer(trainer, gate=script or {}, crash_at=crash_at)
    return loop.League(run_dir, loop_config(run_seed, k), trainer, player=player, clock=clock,
                       store=ckpt.RollingStore(Path(run_dir) / "rolling", keep=3), checkpoint_every_s=every,
                       chunk_updates=1, hooks=hooks, config_hash=config_hash, config_override=override,
                       witness=witness)


def child_run(run_dir: str, run_seed: int, k_updates: int, max_updates: int, seed: int = 1,
              checkpoint_every_s: float = 600.0) -> None:
    clock = FakeClock()

    def say(n):
        sys.stdout.write(f"UPDATES {n}\n")
        sys.stdout.flush()

    tr = ScriptedTrainer7(seed=seed, clock=clock, nan_at_updates=(9, 23, 41), on_update=say)
    script = gate_script(max_updates // k_updates + 2, promote=(2, 5, 9), below45=(3, 4))
    lg = league(run_dir, tr, clock, run_seed=run_seed, script=script, k=k_updates, every=checkpoint_every_s)
    lg.run(checks=max_updates // k_updates + 1)
    sys.stdout.write("DONE\n")
    sys.stdout.flush()


if __name__ == "__main__":       # python -m vespasian.ops.scripted7 RUN_DIR RUN_SEED K MAX_UPDATES SEED
    child_run(sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]), int(sys.argv[5]))
