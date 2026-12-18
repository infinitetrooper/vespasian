"""STAND-IN trainer for the league loop until Phase 5 is merged (docs/verification/phase-6.md, "Stand-in model").

It implements loop.py's Trainer protocol on Phase 2's pieces, in this one process: Phase 2's actor (vespasian/
selfplay/actor.py) plays training games through the bridge (match mode, the frozen 8 workers, at most
`max_in_flight` games at once), Phase 2's trajectory builder and GAE turn them into samples, and Phase 2's PPOTrainer
(2 passes per batch [B5]) learns from them. The model is model_api's stand-in (Phase 2's ThinNet). What the league
adds over Phase 2's thin-slice training:
  - the opponent mix [A10] comes from league/mix.py (exactly 1 game in 5 against a promoted version, chosen by the
    struggle weighting, at most 4 loaded; frozen opponents sample trimmed, the learner its full distribution [C4]);
  - teams come from the team generator by team seed (teamFromSeed, in the run's pool: "top25" for 6.8), and every
    seed of a training game comes from schedule.training_seed (bit 31 clear), so no schedule seed is ever used by a
    training game (6.15f; counted in state()["schedule_seeds_in_training"], always 0);
  - only training games reach the training data: every finished game passes purity.assert_trainable, and its kind
    (train_self: both seats; train_past: the learner's seat only, as Phase 2's builder does) is counted in
    state()["feed_counts"] (6.5c, 6.6b, 6.13c);
  - an update the PPOTrainer skips for a non-finite value (it restores the weights and optimiser state from before
    the update, i.e. the last good state) is counted by the not-a-number guard (guard.NanGuard.record: the 3rd within
    24 hours writes an alert, 6.12).
pause() stops issuing games, lets the running ones finish (they are trained on) and stops the bridge, so the league's
evaluation games get the workers to themselves; resume() starts a new bridge.

    StandinTrainer(run_dir, run_seed, model_config=None, ppo=None, pool="top25", max_in_flight=1, device="cpu",
                   teams_batch=64, clock=time.time)

The integration step replaces this with a Phase 5 trainer adapter (same protocol).
"""
from __future__ import annotations

import copy
import dataclasses
import os
import time
from pathlib import Path

import torch

from vespasian.config import FROZEN
from vespasian.league import guard, mix, model_api, purity, schedule, versions
from vespasian.ops import disk

MAX_SKIPPED_IN_A_ROW = 30


class _ListRing:
    """The in-process stand-in for Phase 2's shared-memory ring: whole trajectories, counted in decisions."""

    def __init__(self) -> None:
        self.items: list = []
        self.n = 0

    def put(self, payload: bytes, n_decisions: int, wait=None, poll_s: float = 0.0) -> bool:
        self.items.append((payload, int(n_decisions)))
        self.n += int(n_decisions)
        return True

    def backlog(self) -> int:
        return self.n

    def get(self, min_decisions: int) -> list:
        out, taken = [], 0
        while self.items and taken < min_decisions:
            p, k = self.items.pop(0)
            out.append((p, k))
            taken += k
            self.n -= k
        return out


def _program_class():
    from vespasian.model.sampling import mode_for
    from vespasian.selfplay.actor import SideRole, TrainProgram
    from vespasian.selfplay.trajectory import FINISH_REASONS, reward_for

    class LeagueTrainProgram(TrainProgram):
        """Phase 2's training program with the league's opponent mix, generated teams and training seeds."""

        prefix = "lt"

        def __init__(self, owner):
            super().__init__("selfplay", [], owner.run_seed, owner.ppo_cfg.gae_lambda, owner.buffer)
            self.o = owner

        def next_game(self):
            o = self.o
            if not self.active or len(self.in_flight) >= o.max_in_flight:
                return None
            i = o.game_no
            seeds = {w: schedule.training_seed(o.run_seed, i, w) for w in schedule.TRAINING_WHAT}
            for s in seeds.values():
                o.training_seeds_checked += 1
                if schedule.is_schedule_seed(s):
                    o.schedule_seeds_in_training += 1
            pick = o.mix.next_game()
            o.game_no += 1
            ta, tb = o._team(seeds["team_a"]), o._team(seeds["team_b"])
            learner_seat = "p1" if (seeds["battle"] >> 3) & 1 == 0 else "p2"
            other = "p2" if learner_seat == "p1" else "p1"
            L = SideRole("learner", mode_for("learner", "train"), "learner_train", train=True)
            if pick["opponent"] == "self":
                sides = {"p1": L, "p2": L}
                meta = {"type": "selfplay"}
                self.c["selfplay_games"] += 1
            else:
                v = pick["opponent"]
                key = o._frozen_key(v)
                sides = {learner_seat: L, other: SideRole(key, mode_for("snapshot", "train"), "snapshot")}
                meta = {"type": "snapshot", "learner": learner_seat, "snapshot": v}
                self.c["snapshot_games"] += 1
            mix.assert_sampling({"learner": L.mode, **({"frozen": sides[other].mode} if pick["opponent"] != "self"
                                                       else {})})
            self.i += 1
            meta["purpose"] = "train"
            meta["seeds"] = seeds
            spec = {"seed": seeds["battle"], "teams": {"p1": ta, "p2": tb}, "players": {"p1": "py", "p2": "py"},
                    "botSeeds": {"p1": 0, "p2": 0}, "shuffle": True}
            meta["game_no"] = i
            if disk.keep_full_log(o.run_seed, i):          # A13: 1 training game in 1,000 keeps its full log
                spec["record"] = True
                meta["full_log"] = True
            return spec, sides, meta, True

        def on_end(self, G, msg):
            o = self.o
            finished = msg.get("reason") in FINISH_REASONS and msg.get("result") is not None
            if not finished:
                o.discarded += 1
            else:
                reason = (msg.get("result") or {}).get("reason")
                if reason == "tie":
                    o.draws += 1
                elif reason == "turncap":
                    o.capped += 1
                if G.meta.get("full_log"):
                    o._full_log(G.meta, msg)
            kind = "train_self" if G.meta["type"] == "selfplay" else "train_past"
            purity.assert_trainable({"kind": kind})
            before = self.c["trajectories"]
            super().on_end(G, msg)
            if not finished:
                return
            o.games += 1
            if self.c["trajectories"] > before:       # the game's samples went into the training data
                o.feed_counts[kind] = o.feed_counts.get(kind, 0) + 1
            if kind == "train_past":
                o.mix.record(G.meta["snapshot"], reward_for(msg["result"], G.meta["learner"]))

    return LeagueTrainProgram


class StandinTrainer:
    def __init__(self, run_dir, run_seed: int, model_config: dict | None = None, ppo=None, pool="top25",
                 max_in_flight: int = 1, device: str = "cpu", teams_batch: int = 64, clock=time.time) -> None:
        from vespasian.selfplay.actor import subseed
        from vespasian.train.ppo import PPOConfig, PPOTrainer

        self.run_dir = Path(run_dir)
        self.run_seed = int(run_seed)
        self.config = dict(model_config or model_api.tiny_config())
        self.ppo_cfg = ppo or PPOConfig(lr=3e-4, entropy_coef=0.01, batch_size=256, gae_lambda=0.95)
        self.pool = pool
        self.max_in_flight = int(max_in_flight)
        self.device = device
        self.teams_batch = int(teams_batch)
        self.model = model_api.build(self.config, seed=subseed(self.run_seed, "init"))
        self.model.to(device)
        self.trainer = PPOTrainer(self.model, self.ppo_cfg, device=device, amp=False, compile=False,
                                  seed=subseed(self.run_seed, "trainer"))
        self.mix = mix.OpponentMix(seed=subseed(self.run_seed, "mix"))
        self.guard = guard.NanGuard(self.run_dir / "alerts", clock=clock)
        self.buffer = _ListRing()
        self.carry: list = []
        self.paths: dict = {}
        self.teams: dict = {}
        self.feed_counts: dict = {}
        self.updates = self.games = self.skipped = self.game_no = 0
        # Phase 7's counters (docs/verification/phase-7.md, reading 20): decisions answered, draws (engine ties),
        # games stopped at the turn cap, discarded games (a crashed or cut-off game), the last update's losses
        self.draws = self.capped = self.discarded = 0
        self._decisions_base = 0
        self.losses: dict = {}
        self.schedule_seeds_in_training = self.training_seeds_checked = 0
        self.paused = True
        self.srv = self.actor = self.program = None
        self.frozen = mix.FrozenPool(max_loaded=4)
        self._threads = None

    # ---- teams ---------------------------------------------------------------------------------------------
    def _team(self, seed: int) -> str:
        if seed not in self.teams:
            from vespasian.league import play

            want = [schedule.training_seed(self.run_seed, i, w) for i in range(self.game_no, self.game_no +
                                                                                self.teams_batch)
                    for w in ("team_a", "team_b")]
            self.teams = play.teams_for_seeds(sorted(set(want) | {seed}), pool=self.pool)
        return self.teams[seed]

    # ---- frozen opponents ------------------------------------------------------------------------------------
    def _frozen_key(self, v) -> str:
        """The actor's key of past version v, loading it (frozen, at most 4 at once) when needed."""
        key = f"snap:V{v}"
        if key not in self.actor.models:
            wanted = {f"snap:V{x}" for x in self.mix.loaded} | {key}
            busy = {r.model for G in self.actor.games.values() for r in G.sides.values()}
            for k in self.frozen.keys():
                if k not in wanted and k not in busy:
                    self.frozen.drop(k)
                    self.actor.drop_model(k)
            m = self.frozen.load(key, self.paths[v])
            self.actor.set_model(key, m.to(self.device))
        return key

    # ---- the protocol --------------------------------------------------------------------------------------
    def resume(self) -> None:
        if not self.paused:
            return
        from vespasian.bridge.server import BridgeServer
        from vespasian.config import run_config
        from vespasian.selfplay.actor import Actor, subseed

        self._threads = torch.get_num_threads()
        torch.set_num_threads(1)
        self.frozen = mix.FrozenPool(max_loaded=4)
        self.actor = Actor(model_api.play_encoder(), self.device, subseed(self.run_seed, "actor", self.game_no))
        self.actor.set_model("learner", self.model)
        self.program = _program_class()(self)
        self.actor.program = self.program
        self.srv = BridgeServer(run_config(seed=subseed(self.run_seed, "bridge", self.game_no)), mode="match",
                                batch_policy=self.actor, scheduler=self.actor,
                                games_per_worker=max(1, -(-self.max_in_flight // FROZEN["workers"])),
                                log_dir=self.run_dir / "trainer-workers", **model_api.bridge_options())
        self.srv.start()
        self.srv.wait_ready()
        self.srv.go()
        self.paused = False

    def pause(self) -> None:
        if self.paused:
            return
        self.program.active = False
        t0 = time.monotonic()
        while self.program.in_flight:
            self.srv.pump(0.005)
            if time.monotonic() - t0 > 900:
                raise RuntimeError("training games did not finish within 15 minutes of pause()")
        self.srv.stop()
        self._decisions_base += int(self.actor.c.get("decisions", 0))
        self.srv = self.actor = self.program = None
        if self._threads:
            torch.set_num_threads(self._threads)
        self.model.eval()
        self.paused = True

    def _update(self) -> bool:
        from vespasian.selfplay.learner import make_rollout, unpack_samples

        bs = self.ppo_cfg.batch_size
        need = bs - len(self.carry)
        if need > 0:
            for payload, _n in self.buffer.get(need):
                self.carry.extend(unpack_samples(payload))
        samples, self.carry = self.carry[:bs], self.carry[bs:]
        ro, _entropy = make_rollout(samples, pad=False)
        st = self.trainer.update(ro)
        self.model.eval()
        self.losses = {"policy": st.get("policy_loss"), "value": st.get("value_loss"), "pred": st.get("pred_loss"),
                       "entropy": st.get("entropy"), "opp_accuracy": st.get("pred_acc"), "skipped": st.get("skipped")}
        if st["skipped"]:
            self.skipped += 1
            self.guard.record("update skipped: a non-finite loss, gradient or weight (the PPOTrainer restored the "
                              "state from before the update)")
            return False
        self.updates += 1
        return True

    def train_updates(self, n: int) -> dict:
        if self.paused:
            raise RuntimeError("train_updates while paused: resume() first")
        u0, g0, s0 = self.updates, self.games, self.skipped
        bad_in_a_row = 0
        bs = self.ppo_cfg.batch_size
        while self.updates < u0 + int(n):
            if self.buffer.backlog() + len(self.carry) >= bs:
                if self._update():
                    bad_in_a_row = 0
                else:
                    bad_in_a_row += 1
                    if bad_in_a_row >= MAX_SKIPPED_IN_A_ROW:
                        raise RuntimeError(f"{bad_in_a_row} updates in a row were skipped as non-finite")
            else:
                self.srv.pump(0.005)
        return {"updates": self.updates - u0, "games": self.games - g0, "skipped": self.skipped - s0}

    def snapshot(self) -> dict:
        from vespasian.selfplay.learner import cpu_state

        return {"weights": cpu_state(self.model), "optimizer": guard._cpu(copy.deepcopy(self.trainer.opt.state_dict())),
                "step": self.updates}

    def load(self, weights, optimizer_state) -> None:
        """New weights (a rollback or a restart): samples played by the weights being replaced are dropped."""
        self.buffer = _ListRing()
        self.carry = []
        self.model.load_state_dict(weights)
        if optimizer_state is not None:
            self.trainer.opt.load_state_dict(optimizer_state)
        self.model.eval()

    def set_hparams(self, lr: float, entropy_coef: float) -> None:
        self.trainer.cfg = dataclasses.replace(self.trainer.cfg, lr=float(lr), entropy_coef=float(entropy_coef))
        self.ppo_cfg = self.trainer.cfg
        for g in self.trainer.opt.param_groups:
            g["lr"] = float(lr)

    def add_opponent(self, version, path) -> None:
        versions.read_meta(path)                     # a readable version file of this build
        self.mix.add_version(version)
        self.paths[version] = str(path)

    def state(self) -> dict:
        return {"kind": "standin", "updates": self.updates, "games": self.games, "skipped": self.skipped,
                "game_no": self.game_no, "feed_counts": dict(self.feed_counts),
                "schedule_seeds_in_training": self.schedule_seeds_in_training,
                "training_seeds_checked": self.training_seeds_checked, "mix": self.mix.to_json(),
                "paths": {str(k): v for k, v in self.paths.items()}, "nan_guard": self.guard.to_json(),
                "lr": self.trainer.cfg.lr, "entropy_coef": self.trainer.cfg.entropy_coef,
                "mix_games": {"past": self.mix.past_games, "all": self.mix.i},
                "decisions": self.decisions(), "draws": self.draws, "capped": self.capped,
                "discarded": self.discarded, "losses": dict(self.losses)}

    # ---- Phase 7 additions (reading 20) ----------------------------------------------------------------------
    def decisions(self) -> int:
        """Decisions answered by the learner and frozen opponents in training games, cumulative over the run."""
        live = int(self.actor.c.get("decisions", 0)) if self.actor is not None else 0
        return self._decisions_base + live

    def pids(self) -> dict:
        """The trainer's processes by role: with the stand-in, inference, training and the gate runner are this one
        process; the Node workers are the training bridge's (an evaluation bridge's are found by the run)."""
        me = [os.getpid()]
        workers = list(self.srv.worker_pids()) if self.srv is not None else []
        return {"inference": me, "trainer": me, "gate_runner": me, "node_worker": workers}

    def live_settings(self) -> dict | None:
        """The settings the live training bridge runs under (7.8c), or None while paused."""
        if self.srv is None:
            return None
        from vespasian.train.ppo import PPO_PASSES

        cfg = self.srv.cfg
        out = {k: cfg[k] for k in FROZEN if k in cfg}
        out["workers"] = len([p for p in self.srv.worker_pids() if p])
        out["ppo_passes"] = PPO_PASSES
        out["source"] = "the stand-in trainer's live bridge"
        return out

    def _full_log(self, meta: dict, msg: dict) -> None:
        import json

        p = self.run_dir / "gamelogs" / "train" / f"game-{int(meta['game_no']):09d}.log"
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(json.dumps({"game": int(meta["game_no"]), "kind": "train", "type": meta.get("type"),
                                   "seeds": meta.get("seeds"), "result": msg.get("result"),
                                   "reason": msg.get("reason"), "replay": msg.get("record")}))
        tmp.replace(p)

    def restore(self, d: dict) -> None:
        self.updates, self.games, self.skipped = int(d["updates"]), int(d["games"]), int(d["skipped"])
        self.game_no = int(d["game_no"])
        self.feed_counts = dict(d["feed_counts"])
        self.schedule_seeds_in_training = int(d["schedule_seeds_in_training"])
        self.training_seeds_checked = int(d["training_seeds_checked"])
        self.mix = mix.OpponentMix.from_json(d["mix"])
        self.paths = {int(k): v for k, v in d["paths"].items()}
        self.guard = guard.NanGuard.from_json(d["nan_guard"], self.run_dir / "alerts", clock=self.guard.clock)
        self._decisions_base = int(d.get("decisions", 0) or 0)
        self.draws, self.capped = int(d.get("draws", 0) or 0), int(d.get("capped", 0) or 0)
        self.discarded = int(d.get("discarded", 0) or 0)
        self.losses = dict(d.get("losses") or {})

    def close(self) -> None:
        if self.srv is not None:
            try:
                self.srv.stop()
            finally:
                self.srv = None
                self.paused = True
