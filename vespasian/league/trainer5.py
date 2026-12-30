"""The league's trainer on Phase 5's real self-play (Phase 6 integration step; docs/verification/phase-6.md,
"Integration with Phase 5"). It replaces the stand-in trainer (Phase 2's pieces in one process).

It implements loop.py's Trainer protocol with Phase 5's training system: the actor in this process (vespasian.selfplay.actor.Actor with Phase 5's Frames5, the
workers' Rust encoder with facts, every training game's frames kept and written to the shared-memory ring as pack5
records with the opponent-prediction arrays [C9]) and the learner in its own process (vespasian.selfplay.learner,
model "full5", trainer "fast" = FastPPOTrainer, 2 passes per batch [B5] unless the settings say 1). What the league adds over Phase 5's runs:
  - the opponent mix [A10] comes from league/mix.py (exactly 1 game in 5 against a promoted version, chosen by the
    struggle weighting, at most 4 loaded, unless `opponent_mix` says otherwise, beside them only versions finishing their games; frozen versions sample
    trimmed, the learner its full distribution [C4]);
  - teams come from the team generator by team seed (teamFromSeed, in the run's pool: "top25" for 6.8, None = the
    full pool), and every seed of a training game comes from schedule.training_seed (bit 31 clear), so no schedule
    seed is ever used by a training game (6.15f; counted in state()["schedule_seeds_in_training"], always 0);
  - every game goes out with purpose "training" and open sheets, unless MD V2's `sheets` says otherwise (the encoder hides names in a quarter of them by the
    game seed, 4.24a, as Phase 5's training games);
  - only training games reach the training data: every finished game passes purity.assert_trainable, and its kind
    (train_self: both seats; train_past: the learner's seat only) is counted in state()["feed_counts"], with the
    trajectories it gave in state()["trajectories_by_kind"] (6.5c, 6.6b, 6.13c);
  - the learner trains exactly K updates (its update limit), and an update the trainer skips for a non-finite value
    (FastPPOTrainer restores the weights and optimiser state from before it: the last good state, the one the learner
    keeps publishing) is counted by the not-a-number guard (guard.NanGuard.record: the 3rd within 24 hours writes an
    alert, 6.12); 30 skipped in a row stop the run, as do the learner's own health watch;
  - snapshot() and load() go to the learner process as commands while it is held. The learning rate is part of the
    optimiser state, so both carry it; nothing here can set it (ppo.next_lr alone changes it, inside the learner).
    state()["lr"] is the rate the next update will use, as the learner last reported it. snapshot()["shuffle"] is the
    learner's minibatch-shuffle state: load() with it continues the orders (a resume), without it they run on (a rollback);
pause() stops issuing games, lets the running ones finish (they are trained on later) and stops the bridge, so the
league's evaluation games get the workers to themselves; the learner is held. resume() starts a new bridge.

Phase 7's additions (docs/verification/phase-7.md, reading 20, integration step 2):
  - state() also carries the counters the run's monitor and alerts read: decisions (answered by the actor in training
    games, learner and frozen opponents, over the run), draws (engine ties), capped (games stopped at the turn cap),
    discarded (games that did not finish) and losses (the learner's last metrics row: policy, value, pred, entropy,
    opp_accuracy = the first-pass prediction accuracy, skipped, approx_kl, clip_frac, lr = the rate it used, lr_next
    and lr_change = the adaptive rule's step after it); restore() brings them back;
  - pids() names the processes by role: "inference" and "gate_runner" are this process (the actor answers every
    training decision here and the league plays its evaluation games here), "trainer" is the learner's own process,
    "node_worker" the live training bridge's workers;
  - live_settings() reports the live training bridge's frozen settings, its worker count, the PPO passes and the live
    learner (pid, device, model, trainer) for 7.8c's start record, and the actor's device and options; None while
    paused;
  - a training game the seeded 1-in-1,000 draw picks (ops.disk.keep_full_log on the run seed and the game number;
    it never looks at the game) keeps its full log, gamelogs/train/game-<n:09d>.log with the worker's replay record
    [A13];
  - the shared-memory ring is named in trainer/ring.json; a ring left behind by a killed session (kill -9 gives the
    process no chance to remove it, and the supervisor's cleanup of the run's process group also ends the helper that
    would) is removed when the next session starts on the same run folder; close() removes the ring and the file.

    Trainer5(run_dir, run_seed, model_config=None, ppo=None, pool="top25", max_in_flight=1, device=None, amp=False,
             compile=False, lockstep=False, teams_batch=512, clock=time.time, nan_updates=(), learner_threads=2,
             actor_device=None, actor_options=None, learner_options=None, look_ahead=None, opponent_mix=None,
             rust_game_threads=None, end_decided=None, mid_battle_share=None)
        model_config  model_api configuration (default the standard ~5M model); one without the prediction head is
                      refused [C9]
        ppo           PPOConfig (default Phase 5's attempt 1: lr 3e-4, entropy bonus 0.01, batch 8,192, smoothing 0.95)
        device        the learner's device, and the actor's unless actor_device says otherwise (default model_api.play_device()); amp
                      and compile are off unless asked for
        lockstep      True (development runs and tests): the learner trains only while no game is played, so at most
                      one process is busy at a time; False (the real runs): actor and learner overlap, as in Phase 5
        nan_updates   learner update numbers given a NaN (6.12's checks and tests only)
        actor_device  where the actor and its models (the learner's copy, the past versions) run; None = `device`. The
                      learner stays on `device`
        actor_options selfplay.actor.Actor's options (check_options): its reading switches; None = its defaults
        learner_options selfplay.learner's speed switches by name (check_learner_options), set in the learner's process only,
                      but for fast_gpu, which the actor's models follow when they are on the GPU; None = the code's defaults
        opponent_mix  mix.OpponentMix's settings (models/<name>.json, "opponent_mix"); None = its defaults
        sheets        MD V2: {"closed_share": x}: that share of the training games has closed sheets, by the game's number
                      (mix_rules.training_rules), so a run that goes on gives every game what it would have had. state()
                      then has "games_by_sheets". None = V1's games: all open
        profile       MD V2: the run's input profile (vespasian.models.profile), used by both seats. None = V1's inputs
        pool          also "pack:<path>" or play.pack_pool()'s answer (MD V2's team pack; training seeds draw train teams)
        look_ahead    look-ahead in training: vespasian.lookahead.settings.train()'s block, None = off. Counts go to
                      trainer/look-ahead.jsonl and state()["look_ahead"], the learner's la_* figures to the losses
        rust_game_threads  the training games are V3's, played in this process by that many threads (vespasian/rsbattles) in place
                      of the Node workers; None = the workers. Unless lockstep, moves are chosen for one half of the games while
                      the other half plays on. It needs `profile` with believed closed sheets, and has no look-ahead. How long each
                      job worked and waited goes to trainer/waits.jsonl (league/waits.py)
        end_decided   with rust_game_threads: rsbattles.pool's `decided` for every training game; None = all are played to their end
        mid_battle_share  with rust_game_threads: this share of the training games, 0.5 at most, starts from a turn of an earlier one
                      (rsbattles.pool's `keep_turn` and `from_turn_of`). They count as games, but not in the win rates against past versions.
                      state() then has "mid_battle_games". None = every game starts at team preview
    .model           the actor's copy of the learner's latest weights (on `actor_device`)
    .learner         the LearnerProc; .ring the shared-memory ring
"""
from __future__ import annotations

import json
import multiprocessing as mp
import os
import time
from collections import deque
from pathlib import Path

import torch

from vespasian.config import FROZEN
from vespasian.league import guard, mix, model_api, purity, schedule, teampool, teamsupply, versions, waits
from vespasian.selfplay import gpufault, weights

MAX_SKIPPED_IN_A_ROW = 30
RING_FULL_WAIT_S = 900.0
BYTES_PER_DECISION = 24_000   # ring room per decision: wire blocks measured 14.9 KB mean, 30.5 KB max (49 positions), plus
#                               the opponent arrays; records vary in size, so the ring holds 2.5 batches of the mean
DECISIONS_PER_GAME = 19       # both sides (measured 18.9)


def ring_bytes(batch: int, in_flight: int) -> int:
    """Room for 2.5 batches, and for a full batch the held learner leaves there with every game in flight ending after it, as
    at each pause(): with less the pause would wait for room that nobody makes."""
    return max(16 << 20, int(max(2.5 * batch, batch + DECISIONS_PER_GAME * in_flight) * BYTES_PER_DECISION))


def _atomic_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp{os.getpid()}")
    tmp.write_text(json.dumps(obj))
    os.replace(tmp, path)


def _remove_stale_ring(record: Path) -> str | None:
    """A shared-memory ring named in this run folder's trainer/ring.json by an earlier session that was killed: removed
    (its process is gone; only this run folder's own record is read). Returns the name removed, or None."""
    from multiprocessing import shared_memory

    try:
        name = json.loads(record.read_text()).get("name")
    except (OSError, ValueError):
        return None
    if not isinstance(name, str) or not name:
        return None
    try:
        shm = shared_memory.SharedMemory(name=name, track=False)
    except FileNotFoundError:
        removed = None
    else:
        shm.close()
        shm.unlink()
        removed = name
    record.unlink(missing_ok=True)
    return removed


def _program_class():
    from vespasian.league import mix_rules
    from vespasian.model.sampling import mode_for
    from vespasian.ops import disk
    from vespasian.selfplay.actor import SideRole, TrainProgram
    from vespasian.selfplay.trajectory import FINISH_REASONS, reward_for

    class LeagueTrainProgram5(TrainProgram):
        """Phase 5's training program with the league's opponent mix, generated teams and training seeds."""

        prefix = "lt"

        def __init__(self, owner):
            super().__init__("selfplay", [], owner.run_seed, owner.ppo_cfg.gae_lambda, owner.ring, wait=owner._ring_wait,
                             advice=getattr(owner, "advice", None))
            self.o = owner
            self.lam_value = owner.ppo_cfg.value_lambda
            # games that start in the middle of an earlier one: how many are due, and the ended games that kept a turn for one, with their sheets
            self.due, self.turns, self.keeping = 0.0, deque(), 0

        def _mid_battle(self) -> tuple | None:
            """The ended game whose turn the next game starts from, and its sheets; None when it starts at team preview."""
            self.due = min(self.due + (self.o.mid_battle_share or 0.0), 1.0 + (self.o.mid_battle_share or 0.0))
            if self.due < 1.0 or not self.turns:         # (at the start of a run no game has ended yet)
                return None
            self.due -= 1.0
            return self.turns.popleft()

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
            ta, tb = o.teams.get(i, "team_a"), o.teams.get(i, "team_b")
            learner_seat = "p1" if (seeds["battle"] >> 3) & 1 == 0 else "p2"
            other = "p2" if learner_seat == "p1" else "p1"
            L = SideRole("learner", mode_for("learner", "train"), "learner_train", train=True,
                         look=self.advice.cfg if self.advice else None)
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
            meta["game_no"] = i
            spec = {"seed": seeds["battle"], "teams": {"p1": ta, "p2": tb}, "players": {"p1": "py", "p2": "py"},
                    "botSeeds": {"p1": 0, "p2": 0}, "shuffle": True, "purpose": "training", "rules": "open"}
            if o.sheets is not None:
                spec["rules"] = meta["rules"] = mix_rules.training_rules(o.run_seed, i, o.sheets["closed_share"])
            if o.profile is not None:
                spec["inputs"] = {s: o.profile["name"] for s in ("p1", "p2")}
            turn = self._mid_battle() if o.mid_battle_share else None
            if turn is not None:
                spec["from_turn_of"], meta["mid_battle"] = turn[0], True
                if o.sheets is not None:
                    spec["rules"] = meta["rules"] = turn[1]
                return spec, sides, meta, True
            # enough games keep a turn for the starts that fall due while they are played, and for the ones that end without one
            if o.mid_battle_share and self.keeping + len(self.turns) < 1 + 2 * o.mid_battle_share * o.max_in_flight:
                spec["keep_turn"] = meta["keeps"] = True
                self.keeping += 1
            if disk.keep_full_log(o.run_seed, i):          # A13: 1 training game in 1,000 keeps its full log
                spec["record"] = True
                meta["full_log"] = True
            return spec, sides, meta, True

        def on_end(self, G, msg):
            o = self.o
            finished = msg.get("reason") in FINISH_REASONS and msg.get("result") is not None
            if G.meta.get("keeps"):
                self.keeping -= 1
                if msg.get("saved"):
                    self.turns.append((G.g, G.meta.get("rules")))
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
            o.mid_battle_games += bool(G.meta.get("mid_battle"))
            if o.sheets is not None:
                o.games_by_sheets[G.meta["rules"]] += 1
            got = self.c["trajectories"] - before
            if got > 0:                                   # the game's samples went into the training data
                o.feed_counts[kind] = o.feed_counts.get(kind, 0) + 1
                o.traj_by_kind[kind] = o.traj_by_kind.get(kind, 0) + got
            if kind == "train_past" and not G.meta.get("mid_battle"):      # (who wins from a given lead says little of who is stronger)
                o.mix.record(G.meta["snapshot"], reward_for(msg["result"], G.meta["learner"]))

    return LeagueTrainProgram5


class Trainer5:
    saves_shuffle = True         # the loop refuses to resume this trainer from a state without its shuffle generator

    def __init__(self, run_dir, run_seed: int, model_config: dict | None = None, ppo=None, pool="top25",
                 max_in_flight: int = 1, device: str | None = None, amp: bool = False,
                 compile: bool = False, lockstep: bool = False, teams_batch: int = 512, clock=time.time,
                 nan_updates=(), learner_threads: int = 2, actor_device: str | None = None,
                 actor_options: dict | None = None, learner_options: dict | None = None,
                 sheets: dict | None = None, profile: dict | None = None, look_ahead: dict | None = None,
                 opponent_mix: dict | None = None, rust_game_threads: int | None = None,
                 end_decided: float | None = None, mid_battle_share: float | None = None) -> None:
        import dataclasses

        from vespasian.league import mix_rules, play
        from vespasian.model5 import net
        from vespasian.model5.net import PARAM_RANGE, arch_param_count
        from vespasian.selfplay.actor import check_options, subseed
        from vespasian.selfplay.learner import LearnerProc, check_learner_options
        from vespasian.selfplay.ring import Ring
        from vespasian.train.ppo import PPOConfig
        from vespasian.verify.thresholds5 import THRESHOLDS as T5

        self.run_dir = Path(run_dir)
        self.tdir = self.run_dir / "trainer"
        self.tdir.mkdir(parents=True, exist_ok=True)
        self.run_seed = int(run_seed)
        self.config = dict(model_config or model_api.standard_config())
        arch = model_api.arch_of(self.config)
        if self.config.get("predict") is False:
            raise ValueError("the league's learner trains the opponent prediction [C9]: a model without its head "
                             "cannot be trained")
        self.params = arch_param_count(arch)
        self.full_size = PARAM_RANGE[0] <= self.params <= PARAM_RANGE[1]
        self.ppo_cfg = ppo or PPOConfig(lr=3e-4, entropy_coef=0.01, batch_size=8192, gae_lambda=0.95)
        self.pool = pool
        if sheets is not None:
            mix_rules.check_share(sheets["closed_share"])
        self.sheets, self.profile = sheets, profile
        self.games_by_sheets = {"open": 0, "closed": 0}
        self._profiles = play.bridge_profiles(profile)          # for the training bridge; refuses changed files at once
        self.rust_game_threads, self.end_decided = rust_game_threads, end_decided
        if end_decided is not None and rust_game_threads is None:
            raise ValueError("end_decided: only the games in Rust can end early (rust_game_threads)")
        self.mid_battle_share, self.mid_battle_games = mid_battle_share, 0
        if mid_battle_share is not None and not 0.0 < mid_battle_share <= 0.5:
            raise ValueError(f"mid_battle_share must be above 0 and at most 0.5, got {mid_battle_share!r}")
        if rust_game_threads is None and (mid_battle_share is not None or self.ppo_cfg.value_lambda is not None):
            raise ValueError("mid_battle_share and ppo.value_lambda: only the games in Rust have them (rust_game_threads)")
        if rust_game_threads is not None and (look_ahead or profile is None):
            raise ValueError("training games in Rust need an input profile, and have no look-ahead")
        self.max_in_flight = int(max_in_flight)
        self.device = str(device or model_api.play_device())
        self.actor_device = str(actor_device or self.device)
        self.actor_options = check_options(actor_options)
        self.learner_options = check_learner_options(learner_options)
        if self.actor_device == "mps" and "fast_gpu" in self.learner_options:
            net.FAST_GPU = self.learner_options["fast_gpu"]      # (the learner's process sets its own)
        self.amp = bool(amp)
        self.compile = bool(compile)
        self.advice = None
        if look_ahead:                           # nothing of it is loaded otherwise
            from vespasian.lookahead.advice import Advice
            self.advice = Advice(look_ahead, self.run_seed, log=self.tdir / "look-ahead.jsonl")
        self.lockstep = bool(lockstep)
        self.teams_batch = int(teams_batch)
        self.clock = clock
        self.bs = int(self.ppo_cfg.batch_size)
        self.init_seed = subseed(self.run_seed, "init")
        self.mix = mix.OpponentMix(seed=subseed(self.run_seed, "mix"), **(opponent_mix or {}))
        self.mix_settings = dict(opponent_mix or {})
        self.guard = guard.NanGuard(self.run_dir / "alerts", clock=clock)
        self.paths: dict = {}
        from_pack = isinstance(pool, dict) or str(pool).startswith(play.PACK)
        self.team_pool = teampool.TeamPool(self.run_dir) if from_pack else None      # teams added while it trains
        self.team_maker = play.TeamMaker(pool)
        self.teams = teamsupply.TeamSupply(lambda i, w: schedule.training_seed(self.run_seed, i, w),
                                           self._make_teams, batch=self.teams_batch)
        self.feed_counts: dict = {}
        self.traj_by_kind: dict = {}
        self.sampling: dict = {}
        self.updates = self.games = self.skipped = self.game_no = 0
        self.schedule_seeds_in_training = self.training_seeds_checked = 0
        self.lr, self.entropy_coef = float(self.ppo_cfg.lr), float(self.ppo_cfg.entropy_coef)
        # Phase 7's counters (reading 20)
        self.draws = self.capped = self.discarded = 0
        self._decisions_base = 0
        self.losses: dict = {}
        self.learner_wait_s = 0.0        # this session: no game was moved on because a full batch waited for the learner
        self.waits = None if rust_game_threads is None else waits.Waits(self.tdir / "waits.jsonl")
        self.paused = True
        self.srv = self.actor = self.program = None
        self.frozen = mix.FrozenPool(max_loaded=self.mix.max_loaded)
        self._threads = None
        self._last_good = self._last_skipped = 0
        self.ctx = mp.get_context("spawn")
        self.ring_record = self.tdir / "ring.json"
        self.stale_ring_removed = _remove_stale_ring(self.ring_record)
        self.model = model_api.build(self.config, seed=0)      # (the actor's copy; it gets the learner's weights below)
        self.ring = Ring.create(ring_bytes(self.bs, self.max_in_flight), self.ctx, extra=weights.room(self.model.state_dict()))
        self.shared = weights.SharedWeights(self.ring, self.model.state_dict())
        _atomic_json(self.ring_record, {"name": self.ring.shm.name, "pid": os.getpid(), "time": time.time()})
        mpath = self.tdir / "metrics.jsonl"
        self._metrics_pos = mpath.stat().st_size if mpath.exists() else 0   # an earlier session's rows are not ours
        spec = {"width": 0, "model": "full5", "arch": arch, "any_size": not self.full_size, "trainer": "fast",
                "init_seed": self.init_seed, "trainer_seed": subseed(self.run_seed, "trainer"),
                "ppo": dataclasses.asdict(self.ppo_cfg), "batch_size": self.bs, "device": self.device,
                "amp": self.amp, "compile": self.compile,
                "metrics_path": str(self.tdir / "metrics.jsonl"), "threads": int(learner_threads),
                "health_skip_s": T5["5.0c"]["health_skip_s"], "nan_updates": [int(x) for x in nan_updates],
                "learner_options": self.learner_options,
                **({"advice_weight": look_ahead["weight"]} if look_ahead else {})}
        self.learner = LearnerProc(spec, self.ring, self.ctx)
        self.learner.ctl["pause"].set()          # held until train_updates
        self.learner.set_until(0)
        try:
            self.learner.start()
            gpufault.mark(self.model)                # before it goes to the GPU: dropped work there can be computed again
            self.model = self.model.to(self.actor_device)
            self.loaded_version = -1
            self._refresh()
        except BaseException:
            self._close_learner()
            raise

    # ---- weights, teams, frozen opponents --------------------------------------------------------------------
    def _refresh(self) -> None:
        v = self.learner.version()
        if v != self.loaded_version and v >= 0:
            state = self.shared.read()
            gpufault.unmark_weights(self.model)
            self.model.load_state_dict(state)
            self.model.eval()
            gpufault.mark_weights(self.model, state)
            self.loaded_version = v

    def _make_teams(self, seeds, first_game: int) -> dict:
        from vespasian.league import play

        if self.team_pool is None:
            return self.team_maker.drawn(seeds)[0]
        return self.team_maker.drawn(seeds, self.team_pool.packs_for(first_game, self.teams_batch))[0]

    def _frozen_key(self, v) -> str:
        """The actor's key of past version v, loading it (frozen) when needed. The mix's set (at most 4) fills the
        pool's places; a version that left the set while its games are still in play stays loaded beside them until
        those games end (user decision 2026-12-23), and is then let go."""
        key = f"snap:V{v}"
        if key not in self.actor.models or len(self.frozen.keys()) > self.frozen.max_loaded:
            wanted = {f"snap:V{x}" for x in self.mix.loaded} | {key}
            busy = {r.model for G in self.actor.games.values() for r in G.sides.values()}
            finishing = 0
            for k in self.frozen.keys():
                if k in wanted:
                    continue
                if k in busy:
                    finishing += 1
                else:
                    self.frozen.drop(k)
                    self.actor.drop_model(k)
            if key not in self.actor.models:
                m = self.frozen.load(key, self.paths[v], finishing=finishing)
                self.actor.set_model(key, m.to(self.actor_device))
        return key

    def frozen_models(self) -> dict:
        return {k: self.frozen.get(k) for k in self.frozen.keys()}

    def _ring_wait(self) -> None:
        """Called while a finished game's records wait for room in the ring: only the learner frees room."""
        self.learner.check()
        if self.learner.ctl["idle"].is_set():
            now = time.monotonic()
            self._ring_wait_t0 = getattr(self, "_ring_wait_t0", None) or now
            if now - self._ring_wait_t0 > RING_FULL_WAIT_S:
                raise RuntimeError("the ring stayed full while the learner was held (no room for a finished training "
                                   "game's samples)")
        else:
            self._ring_wait_t0 = None

    def _observe(self) -> tuple[int, int]:
        """New learner updates since the last look: (good, skipped); skipped ones go to the not-a-number guard."""
        tot, sk = self.learner.updates(), self.learner.skipped()
        good = tot - sk
        dg, ds = good - self._last_good, sk - self._last_skipped
        self._last_good, self._last_skipped = good, sk
        self.updates += dg
        self.skipped += ds
        for _ in range(ds):
            self.guard.record("update skipped: a non-finite loss, gradient or weight (FastPPOTrainer restored the "
                              "weights and optimiser state from before the update)")
        return dg, ds

    def _hold(self) -> None:
        self.learner.set_until(self.learner.updates())
        self.learner.pause()
        self.learner.clock_stop()
        self._observe()
        self._refresh()

    # ---- the protocol --------------------------------------------------------------------------------------
    def resume(self) -> None:
        if not self.paused:
            return
        from vespasian.selfplay.actor import Actor, subseed

        self._threads = torch.get_num_threads()
        torch.set_num_threads(1)
        self.frozen = mix.FrozenPool(max_loaded=self.mix.max_loaded)
        if self.rust_game_threads is not None:
            from vespasian.rsbattles.actor import BatchActor as Actor
        self.actor = Actor(model_api.play_encoder(), self.actor_device,
                           subseed(self.run_seed, "actor", self.game_no), options=self.actor_options)
        self.actor.set_model("learner", self.model)
        self.program = _program_class()(self)
        self.actor.program = self.program
        self.srv = self._server()
        self.srv.start()
        self.srv.wait_ready(600)
        self.srv.go()
        self.paused = False

    def _server(self):
        if self.rust_game_threads is not None:
            from vespasian.rsbattles.pool import Server

            return Server(self.actor, self.actor, threads=self.rust_game_threads, games=self.max_in_flight, profile=self.profile,
                          beside=not self.lockstep, seconds=self.waits.seconds, decided=self.end_decided or 0.0)
        from vespasian.bridge.server import BridgeServer
        from vespasian.config import run_config
        from vespasian.selfplay.actor import subseed

        return BridgeServer(run_config(seed=subseed(self.run_seed, "bridge", self.game_no)), mode="match",
                            batch_policy=self.actor, scheduler=self.actor,
                            games_per_worker=max(1, -(-self.max_in_flight // FROZEN["workers"])),
                            log_dir=self.run_dir / "trainer-workers", **model_api.bridge_options("training"),
                            **self._profiles)

    def _worker_pids(self) -> list:
        """The live training bridge's Node workers; none while paused, or with the games in this process."""
        return [] if self.srv is None or self.rust_game_threads is not None else [p for p in self.srv.worker_pids() if p]

    def pause(self) -> None:
        if self.paused:
            return
        self.program.active = False
        t0 = time.monotonic()
        while self.program.in_flight:
            self.srv.pump(0.005)
            self.learner.check()
            if time.monotonic() - t0 > 900:
                raise RuntimeError("training games did not finish within 15 minutes of pause()")
        for tag, modes in self.actor.sampling.items():
            if modes:
                self.sampling[tag] = sorted(set(self.sampling.get(tag, [])) | set(modes))
        self._decisions_base += int(self.actor.c.get("decisions", 0))
        if self.advice:
            self.advice.flush()
        self.srv.stop()
        self.srv = self.actor = self.program = None
        self._hold()
        if self._threads:
            torch.set_num_threads(self._threads)
        self.paused = True

    def _work_done(self) -> dict:
        c = self.actor.c
        return {"games": self.games, "decisions": c["decisions"], "calls": c["forward_passes"], "waits_teams": self.teams.wait_s}

    def _pump(self) -> None:
        self._refresh()
        self.srv.pump(0.005)

    def train_updates(self, n: int, ahead: int = 0) -> dict:
        """Until n more updates were made. ahead: the learner may go on with that many more while the caller does what it does
        between two calls, instead of being held until the next one; they count in the next call's answer, or settle()'s."""
        if self.paused:
            raise RuntimeError("train_updates while paused: resume() first")
        u0, g0, s0 = self.updates, self.games, self.skipped
        target = u0 + int(n)
        bad_in_a_row = 0
        if self.lockstep:
            self.learner.set_until(self.learner.updates())
        self.learner.resume()
        self.learner.clock_run()
        if self.waits is not None:
            self.waits.begin(self._work_done())
        while self.updates < target:
            if not self.lockstep:               # (counted from the updates seen here: one made since then is one of them)
                self.learner.set_until(self._last_good + self._last_skipped + (target - self.updates) + ahead)
            self.learner.check()
            dg, ds = self._observe()
            if self.waits is not None and dg + ds:
                self.waits.line(self.updates, dg + ds, self._work_done(), self.learner.last_update_s())
            if dg:
                bad_in_a_row = 0
            elif ds:
                bad_in_a_row += ds
            if bad_in_a_row >= MAX_SKIPPED_IN_A_ROW:
                raise RuntimeError(f"{bad_in_a_row} updates in a row were skipped as non-finite")
            if self.updates >= target:
                break
            if self.lockstep:
                tot = self.learner.updates()
                if self.ring.backlog() >= self.bs:          # one update's data is there: train it, play nothing
                    self.learner.set_until(tot + 1)
                    while self.learner.updates() < tot + 1:
                        self.learner.check()
                        time.sleep(0.005)
                    continue
                self._pump()
            else:
                self._refresh()
                if self.ring.backlog() >= self.bs:          # back-pressure, as Phase 5's runs
                    t0 = time.perf_counter()
                    time.sleep(0.002)
                    held = time.perf_counter() - t0
                    self.learner_wait_s += held
                    if self.waits is not None:
                        self.waits.seconds["waits_learner"] += held
                else:
                    self.srv.pump(0.005)
        if not ahead or self.lockstep:
            self.learner.set_until(self.learner.updates())
            self.learner.clock_stop()           # the training clock stands still while the league's games are played
        self._refresh()
        self._read_losses()
        return {"updates": self.updates - u0, "games": self.games - g0, "skipped": self.skipped - s0}

    def settle(self) -> int:
        """Holds the learner if train_updates let it go on: how many updates it made since that call answered."""
        u0 = self.updates
        self._hold()
        self._read_losses()
        return self.updates - u0

    def snapshot(self) -> dict:
        self._hold()
        p = self.tdir / "snapshot.pt"
        self.lr = float(self.learner.command({"t": "save", "path": str(p)})["lr"])
        raw = torch.load(p, map_location="cpu", weights_only=True)
        return {"weights": raw["weights"], "optimizer": raw["optimizer"], "shuffle": raw["shuffle"],
                "step": self.updates}

    def load(self, weights, optimizer_state, shuffle=None) -> None:
        """New weights (a rollback or a restart), with the learning rate their optimiser state was saved with. Samples
        played by the weights being replaced are dropped (the ring's and the learner's carried-over ones). shuffle: a
        restart's saved minibatch-shuffle state; None (a rollback) leaves the learner's generator running."""
        if not self.paused:
            raise RuntimeError("load() while training games run: pause() first")
        self._hold()
        p = self.tdir / "load.pt"
        guard.atomic_torch_save({"weights": guard._cpu(dict(weights)),
                                 "optimizer": None if optimizer_state is None else guard._cpu(optimizer_state),
                                 "shuffle": shuffle}, p)
        self.lr = float(self.learner.command({"t": "load", "path": str(p)})["lr"])
        if self.ring.backlog():
            self.ring.get(self.ring.backlog())
        self._refresh()

    def learner_hparams(self) -> dict:
        self._hold()
        r = self.learner.command({"t": "hparams?"})
        return {k: r[k] for k in ("lr", "entropy_coef", "param_group_lrs", "lr_schedule", "target_kl", "lr_min",
                                  "lr_max")}

    def add_opponent(self, version, path) -> None:
        meta = versions.read_meta(path)              # a readable version file of this build
        if self.sheets and self.sheets["closed_share"] and versions._open_only(meta["schema_version"]):
            raise ValueError(f"{path}: this past version may play open sheets only, but {self.sheets['closed_share']:.0%} of "
                             f"the training games have closed ones")
        self.mix.add_version(version)
        self.paths[version] = str(path)

    def state(self) -> dict:
        by_sheets = {} if self.sheets is None else {"games_by_sheets": dict(self.games_by_sheets)}
        mid = {} if self.mid_battle_share is None else {"mid_battle_games": self.mid_battle_games}
        return {**by_sheets, **mid, "kind": "phase5", "trainer": "fast", "model_config": dict(self.config), "params": self.params,
                "device": self.device, "lockstep": self.lockstep, "updates": self.updates, "games": self.games,
                "skipped": self.skipped, "learner_updates": self.learner.updates(), "game_no": self.game_no,
                "feed_counts": dict(self.feed_counts), "trajectories_by_kind": dict(self.traj_by_kind),
                "schedule_seeds_in_training": self.schedule_seeds_in_training,
                "training_seeds_checked": self.training_seeds_checked, "mix": self.mix.to_json(),
                "paths": {str(k): v for k, v in self.paths.items()}, "nan_guard": self.guard.to_json(),
                "lr": self.lr, "entropy_coef": self.entropy_coef, "sampling": dict(self.sampling),
                "mix_games": {"past": self.mix.past_games, "all": self.mix.i},
                "decisions": self.decisions(), "draws": self.draws, "capped": self.capped,
                "discarded": self.discarded, "losses": dict(self.losses),
                **({"look_ahead": self.advice.summary()} if self.advice else {})}

    # ---- Phase 7's additions (reading 20) ----------------------------------------------------------------------
    def decisions(self) -> int:
        """Decisions answered by the actor in training games (learner and frozen opponents), over the run."""
        live = int(self.actor.c.get("decisions", 0)) if self.actor is not None else 0
        return self._decisions_base + live

    def _read_losses(self) -> None:
        """The learner's newest metrics row (this session's rows only) as the last update's losses."""
        p = self.tdir / "metrics.jsonl"
        if not p.exists():
            return
        with open(p, "rb") as fh:
            fh.seek(self._metrics_pos)
            data = fh.read()
        cut = data.rfind(b"\n")
        if cut < 0:
            return
        self._metrics_pos += cut + 1
        lines = [x for x in data[:cut].split(b"\n") if x.strip()]
        if not lines:
            return
        r = json.loads(lines[-1])
        self.losses = {"policy": r.get("policy_loss"), "value": r.get("value_loss"), "pred": r.get("pred_loss"),
                       "entropy": r.get("train_entropy"), "opp_accuracy": r.get("pred_acc"),
                       "skipped": bool(r.get("skipped")), "approx_kl": r.get("approx_kl"),
                       "clip_frac": r.get("clip_frac"), "lr": r["lr"], "lr_next": r["lr_next"],
                       "lr_change": r["lr_change"], **{k: v for k, v in r.items() if k.startswith("la_")}}
        self.lr = float(r["lr_next"])

    def pids(self) -> dict:
        """The processes by role: the actor (inference) and the league's evaluation games (gate runner) run in this
        process; the learner (trainer) in its own; the Node workers are the live training bridge's (an evaluation
        bridge's are found by the run)."""
        me = [os.getpid()]
        lp = self.learner.proc.pid if self.learner is not None and self.learner.proc is not None else None
        return {"inference": me, "trainer": [lp] if lp else [], "gate_runner": me, "node_worker": self._worker_pids()}

    def live_settings(self) -> dict | None:
        """The settings the live training bridge and learner run under (7.8c), or None while paused."""
        if self.srv is None:
            return None
        from vespasian.model5 import frames, net
        from vespasian.selfplay.actor import option_defaults
        out = dict(FROZEN)                      # (the bridge refuses any other)
        out["workers"] = len(self._worker_pids())
        out["ppo_passes"] = self.ppo_cfg.passes
        info = self.learner.info
        out["learner"] = {"pid": self.learner.proc.pid, "alive": self.learner.proc.is_alive(),
                          "device": info.get("device"), "model": info.get("model"), "trainer": info.get("trainer"),
                          "params": info.get("params"), "options": info.get("options")}
        out["actor"] = {"device": self.actor_device, **{k: getattr(self.actor, k) for k in option_defaults()},
                        "keep_tables": net.KEEP_TABLES, "from_blocks": frames.FROM_BLOCKS,
                        "fast_end": frames.FAST_END, "merge_inputs": net.MERGE_INPUTS, "lean_play": net.LEAN_PLAY}
        if self.rust_game_threads is not None:
            from vespasian.rsbattles.build import build_hash
            out["rust_games"] = {"threads": self.rust_game_threads, "build": build_hash(), "end_decided": self.end_decided,
                                 "mid_battle_share": self.mid_battle_share}
        else:
            out["event_shortcut"] = self.srv.event_shortcut
        if self.profile is not None:
            out["profile"], out["sheets"] = dict(self.profile), self.sheets
        out["source"] = "Phase 5's trainer (Trainer5): the live bridge of its training games and its live learner"
        return out

    def _full_log(self, meta: dict, msg: dict) -> None:
        p = self.run_dir / "gamelogs" / "train" / f"game-{int(meta['game_no']):09d}.log"
        _atomic_json(p, {"game": int(meta["game_no"]), "kind": "train", "type": meta.get("type"),
                         "seeds": meta.get("seeds"), "result": msg.get("result"), "reason": msg.get("reason"),
                         "replay": msg.get("record"), **({"rules": meta["rules"]} if "rules" in meta else {})})

    def restore(self, d: dict) -> None:
        self.updates, self.games, self.skipped = int(d["updates"]), int(d["games"]), int(d["skipped"])
        self.game_no = int(d["game_no"])
        self.feed_counts = dict(d["feed_counts"])
        self.traj_by_kind = dict(d.get("trajectories_by_kind", {}))
        self.sampling = {k: list(v) for k, v in d.get("sampling", {}).items()}
        self.schedule_seeds_in_training = int(d["schedule_seeds_in_training"])
        self.training_seeds_checked = int(d["training_seeds_checked"])
        self.mix = mix.OpponentMix.from_json(d["mix"], **self.mix_settings)
        self.paths = {int(k) if k.isdecimal() else k: v for k, v in d["paths"].items()}
        self.guard = guard.NanGuard.from_json(d["nan_guard"], self.run_dir / "alerts", clock=self.guard.clock)
        self._decisions_base = int(d.get("decisions", 0) or 0)
        self.draws, self.capped = int(d.get("draws", 0) or 0), int(d.get("capped", 0) or 0)
        self.discarded = int(d.get("discarded", 0) or 0)
        self.losses = dict(d.get("losses") or {})
        self.mid_battle_games = int(d.get("mid_battle_games", 0))
        self.games_by_sheets = dict(d.get("games_by_sheets") or {"open": 0, "closed": 0})

    def _close_learner(self) -> None:
        try:
            self.learner.stop()
        finally:
            if self.ring is not None:
                name = self.ring.shm.name
                self.ring.close()
                self.ring.unlink()
                self.ring = None
                try:
                    if json.loads(self.ring_record.read_text()).get("name") == name:
                        self.ring_record.unlink()
                except (OSError, ValueError):
                    pass

    def close(self) -> None:
        try:
            if self.srv is not None:
                try:
                    self.srv.stop()
                finally:
                    self.srv = self.actor = self.program = None
                    self.paused = True
        finally:
            self.teams.close()
            self.team_maker.close()
            if self.ring is not None:
                self._close_learner()
            if self._threads:
                torch.set_num_threads(self._threads)
                self._threads = None


__all__ = ["Trainer5", "MAX_SKIPPED_IN_A_ROW"]
