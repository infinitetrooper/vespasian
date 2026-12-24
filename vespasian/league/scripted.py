"""A scripted trainer and a scripted player for the league loop (loop.py), used by `verify phase-6` for the checks
judged on the loop's bookkeeping alone (6.7b clean halt, 6.11b rollback, 6.15e replay of an interrupted check). No
engine and no learning from games: the trainer is a real tiny model with a real Adam optimiser trained a little on
fixed positions (so weights and optimiser state really change), the player returns scripted scores and logs each
game exactly as its schedule says. The fast tests (tests/phase6/test_loop.py) carry their own copy on purpose.
"""
from __future__ import annotations

import copy

import torch

from vespasian.league import model_api, purity
from vespasian.league.play import seed_string


class Clock:
    def __init__(self, t: float = 1_000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t


class ScriptedTrainer:
    def __init__(self, seed: int = 1, clock: Clock | None = None, advance_s: float = 0.0, ppo=None, kl=None):
        """ppo: a PPOConfig (default: fixed 3e-4); kl(update) -> that update's scripted KL (default: the target). After
        every update the rate moves by ppo.next_lr, in the optimiser only, as in the real trainers; `rates` holds the
        rate each update trained with."""
        from vespasian.train.ppo import PPOConfig

        self.cfg = ppo or PPOConfig(lr=3e-4, entropy_coef=0.01)
        self.kl = kl or (lambda update: self.cfg.target_kl)
        self.rates: list = []
        self.model = model_api.build(model_api.tiny_config(), seed=seed)
        self.opt = torch.optim.Adam(self.model.parameters(), lr=self.cfg.lr)
        self.pos = model_api.fixed_positions(4, seed)
        self.paused = True
        self.calls: list = []
        self.updates = 0
        self.feed = purity.TrainingFeed()
        self.opponents: list = []
        self.entropy_coef = self.cfg.entropy_coef
        self.clock, self.advance_s = clock, advance_s

    @property
    def lr(self) -> float:
        from vespasian.train.ppo import saved_lr

        return saved_lr(self.opt.state_dict())

    def train_updates(self, n: int) -> dict:
        from vespasian.train.ppo import next_lr

        if self.paused:
            raise RuntimeError("train_updates while paused")
        self.model.train()
        for i in range(n):
            self.opt.zero_grad()
            logits, value = model_api.forward(self.model, self.pos)
            loss = value.mean() + torch.where(torch.isfinite(logits), logits, torch.zeros_like(logits)).mean()
            loss.backward()
            self.opt.step()
            self.feed.add({"kind": "train_self", "learner_seat": "p1", "positions": {"p1": [1], "p2": [2]}})
            u = self.updates + i + 1
            self.rates.append((u, self.lr))
            new, _change = next_lr(self.lr, self.kl(u), self.cfg)
            for g in self.opt.param_groups:
                g["lr"] = new
        self.model.eval()
        self.updates += n
        if self.clock is not None:
            self.clock.t += self.advance_s
        self.calls.append(("train", n))
        return {"updates": n, "games": n}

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
        self.opt.load_state_dict(optimizer_state)
        self.calls.append(("load", model_api.weights_sha256(self.model)))

    def add_opponent(self, version, path) -> None:
        self.opponents.append(version)

    def state(self) -> dict:
        return {"updates": self.updates, "games": self.updates, "feed_counts": dict(self.feed.counts),
                "schedule_seeds_in_training": 0, "opponents": list(self.opponents), "lr": self.lr,
                "entropy_coef": self.entropy_coef}

    def restore(self, d: dict) -> None:
        self.updates = d["updates"]
        self.opponents = list(d["opponents"])


def scores_for(rate: float, n: int) -> list:
    k2 = round(rate * n * 2)
    wins, draws = k2 // 2, k2 % 2
    return [1.0] * wins + [0.5] * draws + [0.0] * (n - wins - draws)


class ScriptedPlayer:
    """gate[c]: the challenger's rate vs the best at check c (default 0.5); older: vs every older version;
    crash_at=(call number, game): raise in the middle of that call (an interrupted check)."""

    def __init__(self, trainer, gate=None, older=0.5, crash_at=None):
        self.trainer = trainer
        self.gate = dict(gate or {})
        self.older = older
        self.crash_at = crash_at
        self.calls: list = []

    def __call__(self, a, b, sched, *, sampling_a="trimmed", sampling_b="trimmed", max_in_flight=1, pool=None,
                 record=False, label=None, log_dir=None, **kw):
        if not self.trainer.paused:
            raise AssertionError("an evaluation game was asked while training runs")
        g0 = sched[0]
        self.calls.append({"kind": g0["kind"], "index": g0["index"], "label": dict(label or {}), "n": len(sched),
                           "first_seed": g0["battle_seed"]})
        if g0["kind"] == "gate":
            rate = self.gate.get(g0["index"], 0.5) if (label or {}).get("role") == "best" else self.older
        else:
            rate = 0.5
        games = []
        for i, g in enumerate(sched):
            if self.crash_at and len(self.calls) == self.crash_at[0] and i == self.crash_at[1]:
                raise RuntimeError("scripted crash in the middle of a check")
            games.append({"battle_seed": g["battle_seed"], "team_seed": dict(g["team_seed"]),
                          "seat_of": dict(g["seat_of"]), "logged_seed": seed_string(g["battle_seed"]),
                          "teams_ok": True})
            if "rules" in kw:                    # MD V2: the sheets and inputs asked for, as play_games reports them
                games[-1]["rules"] = kw["rules"](g)
                games[-1]["inputs"] = {s: p["name"] for s, p in (kw.get("inputs") or {}).items()}
        return {"scores": scores_for(rate, len(sched)), "games": games, "seconds": 0.0}
