"""The league loop (Phase 6; checks 6.7b, 6.8, 6.11b, 6.15e, and 6.5c / 6.6b / 6.13c asserted while it runs).

It ties the parts together: train K updates, take a snapshot (the challenger), pause training, play the gate check
(gate.py, on the gate schedule of its check number), measure the challenger against both yardsticks, feed the outcome
to the state machine (state.py) and do what it says (promote / roll back / stop), refresh the joint
rating (rating.py), write the weekly report (report.py) and, at a plateau, the summary (summary.py).

    LoopConfig(run_seed, k_updates, pairs=500, eval_pairs=500, rating_pairs=500, max_in_flight=1, pool=None,
               model_config=None, round_robin_pairs=50, max_checks=None, max_seconds=None, top_choice=True,
               report_every_days=7)
        pairs: team-swapped pairs per gate check (the plan's 500; development runs use fewer, the schedule is then the
        first pairs of the same gate schedule); eval_pairs: per yardstick measurement and top-choice measurement
        (reading 14: 500 pairs = 1,000 games); rating_pairs: per reference (the reading of C23: 1,000 games each).
    League(run_dir, config, trainer, player=play.play_games, clock=time.monotonic, progress=None)
        A fresh folder starts a run: I0 is the trainer's start weights (version file with its optimiser state), it is
        measured against both yardsticks and fixed as the first rating reference. A folder holding league.json resumes
        the run: the trainer gets its checkpoint and state back, and a check that was interrupted is played
        again from the first game of its schedule with the same challenger (6.15e).
        .run(checks=None) -> {"ended_by": "checks" | "max_checks" | "max_seconds" | "plateau" | "slice_floor" |
            "rating_gain", "checks",
            "versions"}
            raises state.Halted on a run that has stopped on the plateau rule (continue_after_plateau first).
        .continue_after_plateau(reason)
        .records / .checks / .state / .ratings / .best / .run_dir
            raises UnplayableGame (a PauseRun) when an evaluation game could not be played on any of its tries. Nothing is
            committed then: the last checkpoint has the check in progress, and it is played again from its start.
    games_log(run_dir) -> [logged game]          judge_6_8(run_dir, min_promotions=3) -> {"ok", ...}

The Trainer protocol (league/trainer5.py on Phase 5's real self-play; a stand-in on Phase 2's pieces before the
integration step):
    paused (bool attribute; every evaluation game asserts it)
    train_updates(n) -> {"updates", "games", ...}     snapshot() -> {"weights", "optimizer", "step"[, "shuffle"]}
    pause() / resume()                                load(weights, optimizer_state)
    add_opponent(version, path)   (a promoted version joins the mix; with misses_join also "C<check>")
    state() -> JSON-able, with "feed_counts" {kind: games} and "schedule_seeds_in_training"; "lr" (the rate the next
        update uses) and "entropy_coef" when the trainer reports them
    train_updates(n, ahead=k) and settle() -> updates  (optional, both) the trainer may go on with k more updates between two
        calls; settle() holds it and tells how many it made since its last answer. The loop never lets it past a segment's end
    learner_hparams()                                  (optional) the live learner's {"param_group_lrs", ...}
    saves_shuffle = True                               (optional) snapshot() carries "shuffle", the state of the trainer's
        minibatch-shuffle generator, and load() takes it as a third argument
The shuffle generator: every checkpoint holds it and a resume restores it, so a resumed run is a literal continuation; a
checkpoint without it is refused, never re-seeded silently. A rollback restores the weights, the optimiser state and the
rate, and leaves the generator running: rolled back it would repeat orders already used. So version files do not hold it.
The learning rate (user decision 2026-12-22): the loop never sets it, nor the entropy bonus. Both come from the trainer's own
configuration at the start; after that ppo.next_lr alone moves the rate, which is part of the optimiser state: a resume
continues from the checkpoint's rate and a rollback restores the best version's. After each load the live rate must equal the
saved one, else LeagueError. With LoopConfig.fixed_lr (a steady rate) every load sets that rate instead of the saved one. With LoopConfig.lr_bounds a saved rate outside them is refused too (a configuration changed with
an override can move them): at the resume, before the new segment is recorded, for the checkpoint's rate and for the best
version's, which a rollback would bring back. `segment_changed`: this resume started a new segment.
    restore(state)                                     (optional) its state() back after a restart
Phase 7 additions (docs/verification/phase-7.md; checks 7.2, 7.9). With store=None the loop is Phase 6's exactly:
    League(..., *, store=None, checkpoint_every_s=600, chunk_updates=1, hooks=None, config_hash=None,
           config_override=None, witness=False, session=None)
        store: an ops.ckpt.RollingStore (.store). Every persist point then writes one rolling checkpoint and mirrors
            league.json (no trainer-checkpoint.pt): the start, a check's begin, each attempt's start, each commit, a
            pause (PauseRun), a continue after a plateau, and during training whenever the run time since the last
            checkpoint plus the last chunk's duration would pass checkpoint_every_s. Payload: {"format",
            "config_hash", "session", "run_time_s", "reason", "league": the league document, "trainer": {"weights",
            "optimizer", "shuffle", "step", "state"}, "segment": {"check", "target", "done", "updates", "games"}}.
            Training runs in chunks of chunk_updates; a resumed segment trains only its remaining updates.
            A folder whose store holds a valid checkpoint resumes from the newest one (.resumed_from = its sidecar;
            None on a fresh start). Its configuration hash is checked through ops.runcfg.History: a different
            config_hash raises runcfg.ConfigMismatch unless config_override (a reason) is given, which starts the
            next numbered segment of run-history.json. A fresh start writes segment 1.
        session: unique to this League object ("<unix time>-<pid>"); every games.jsonl line and check record carries
            it beside the attempt number (in every mode).
        witness=True (tests and verify only): rolling/witness-<seq>.json = ops.resume.fields_of(league) at every
            checkpoint, written before the checkpoint's sidecar (so a valid checkpoint always has its witness).
        hooks: a LoopHooks (no-op base): before_chunk(league) and after_chunk(league, info) may raise PauseRun (a
            checkpoint is written, then it is re-raised; nothing is deleted); info = {"step" (the trainer's update
            count after the chunk), "session", "run_time_s", "chunk_s", "state"}; on_checkpoint(league, sidecar);
            on_check(league, record) after a check commits; on_event(league, event) for each league event.
MD V2 (docs/v2-plan.md 2.7); with the defaults the loop is what it was, files included:
    LoopConfig(..., closed_share=0.0, slice_floor=None, profile=None, start_from=None)
        closed_share, profile: every evaluation game gets its sheets from mix_rules.schedule_rules and every model the run's
            input profile. slice_floor {"open", "closed"}: a promotion also needs each kind of sheets at its floor against
            the best (gate.judge_slices). Any of the three: each measurement's record gains "slices" (a rating's:
            "rating_detail"), with open, closed and, for teams of a pack, common and rare; each logged game its "rules";
            and the three must match when a folder is resumed.
        start_from: a version file whose weights become I0's, with a fresh optimiser. Read at a fresh start only. I0 is a
            new version of this build, so it may play closed sheets even when the file is V1's.
    LoopConfig(..., plateau=12, gate_benchmark=None, min_gain=None, fixed_lr=None)
        min_gain {"points", "doublings", "first_games", "checks"}: the run also stops ("rating_gain") when that many doublings
        of its training games in a row each raised the learner's rating by less than `points` (rating.gains). Every check's
        record then has "training_games". Whichever stop rule fires first ends the run.
        fixed_lr: the steady rate of a configuration without the adaptive rule. A state saved with another one goes on with this one.
        plateau: the failed checks in a row that stop the run. gate_benchmark {"opponent", "opponent_weights_sha256", "teams",
            "sheets", "pairs"}: every check's challenger also plays that published model, as the benchmark plays it
            (benchmark.at_gate), and the check's record gains "benchmark". For the record only: nothing reads it but
            the progress line and `status`, and a match that can't be played is recorded as {"skipped": why}. Its games are not
            in games.jsonl or eval_games. gate_benchmark_also: more such models; the record then has "benchmark_also" too.
        first_updates: the updates before each of the first checks, [170, 170, 330] say; k_updates before every later one. Early
            checks give a run its first past versions. record_every: only one check in this many plays the bots and the published
            models, counted from the last of the first checks; the others have empty "yardsticks", but a promoted version always
            meets the bots. misses_join: a challenger that missed its check (but for a rollback) stays on disk and joins the past
            opponents of the training games as "C<check>", so their number grows when promotions get rare. Nothing else changes:
            promotion, the count of misses and rollbacks are what they were, and it is never an opponent in a check.
The Player: play.play_games's signature (a, b, schedule, *, sampling_a, sampling_b, max_in_flight, pool, record, label,
log_dir) -> {"scores", "games"}; the loop always asks for the record and checks every game against its schedule.

Bookkeeping (docs/decisions.md, Phase 6 block):
  - Everything the loop knows is in one file, league.json, written atomically at the end of every check (the commit);
    the trainer's checkpoint (trainer-checkpoint.pt, with the state machine's stamp) is written just before it.
  - A check's challenger is written to checks/check-NNNN.pt (with its optimiser state) before its first game, so an
    interrupted check replays with the same weights. When its check commits it is removed unless the check promoted
    it (the version file is then iterations/I<n>.pt; names.py) or the run stopped at that check (a halt deletes nothing).
  - Only the current best keeps its optimiser state beside its version file (agreed default [C22]); the previous
    best's is removed after the new one is on disk.
  - Training is paused from the first evaluation game of a check to its last (gate, yardsticks, rating, top-choice).
  - Every logged game must equal its schedule (battle seed, team seeds, seats, the seed the engine logged and the
    teams it played); a difference raises ScheduleMismatch. The trainer's training feed must count 0 games of every
    evaluation kind and 0 schedule seeds; otherwise purity.PurityError.
"""
from __future__ import annotations

import dataclasses
import json
import os
import time
from pathlib import Path

import torch

from vespasian.league import gate, guard, mix_rules, model_api, names, purity, rating, schedule, summary, versions
from vespasian.league.report import WeeklyReports
from vespasian.league.state import GAIN_STOP, PLATEAU, SLICE_STOP, Halted, LeagueState
from vespasian.train.ppo import saved_lr

FORMAT = "vespasian-league/1"
BOTS = ("random", "maxdamage")
BOT_INDEX = {"random": 0, "maxdamage": 1}
ROUND_ROBIN_NEWEST = 8
ROUND_ROBIN_INDEX0 = 100            # final-kind schedule indices 100+ are the plateau round robin (reading)


class LeagueError(RuntimeError):
    """The run folder does not belong to this configuration, or the loop cannot continue as asked."""


class ScheduleMismatch(AssertionError):
    """A played game's seed, teams or seats differ from its schedule (6.15e)."""


class PauseRun(RuntimeError):
    """A clean pause asked for by a hook (disk cap, low free disk, a stop alert): the loop writes a rolling
    checkpoint and re-raises; nothing is deleted and the run resumes from that checkpoint."""

    def __init__(self, reason: str = "pause", **data):
        super().__init__(reason)
        self.reason = str(reason)
        self.data = dict(data)


class UnplayableGame(PauseRun):
    """An evaluation game that was discarded on every try (play.UnplayableGame). Not a crash: after a restart the check would
    play the same game and end here again. Not skipped either: the check stays open, and is played from its start once the
    run is started again, after the cause is fixed."""

    def __init__(self, message: str, record: str | None):
        super().__init__("crash_loop", message=message, record=record)

    def __str__(self) -> str:
        return self.data["message"]


class LoopHooks:
    """Phase 7's hooks into the loop (no-op base class; ops/run.py wires the heartbeat, metrics, alerts and guards)."""

    def before_chunk(self, league) -> None:
        pass

    def after_chunk(self, league, info: dict) -> None:
        pass

    def on_checkpoint(self, league, sidecar: dict) -> None:
        pass

    def on_check(self, league, record: dict) -> None:
        pass

    def on_event(self, league, event: dict) -> None:
        pass


PAYLOAD_FORMAT = "vespasian-rolling-payload/1"
_SESSIONS: set = set()


def new_session() -> str:
    """'<unix time>-<pid>', unique within this process."""
    while True:
        s = f"{time.time():.6f}-{os.getpid()}"
        if s not in _SESSIONS:
            _SESSIONS.add(s)
            return s
        time.sleep(1e-6)


@dataclasses.dataclass
class LoopConfig:
    run_seed: int
    k_updates: int
    pairs: int = 500
    eval_pairs: int = 500
    rating_pairs: int = 500
    max_in_flight: int = 1
    pool: object = None
    model_config: dict | None = None
    round_robin_pairs: int = 50
    max_checks: int | None = None
    max_seconds: float | None = None
    top_choice: bool = True
    report_every_days: float = 7
    lr_bounds: tuple | None = None       # (lr_min, lr_max) of an adaptive configuration: a saved rate outside is refused
    closed_share: float = 0.0            # MD V2: the share of evaluation games with closed sheets
    slice_floor: dict | None = None
    profile: dict | None = None          # vespasian.models.profile: the inputs of every model in the run
    start_from: str | None = None
    plateau: int = PLATEAU               # failed checks in a row that stop the run
    min_gain: dict | None = None         # the rating a doubling of the training games must bring (rating.gains)
    fixed_lr: float | None = None
    gate_benchmark: dict | None = None   # a published model to play at the checks of record_every, for the record only
    gate_benchmark_also: list | None = None      # and more of them
    first_updates: list | None = None    # the updates before each of the first checks; k_updates before every later one
    misses_join: bool = False            # a challenger that missed its check joins the past opponents too
    record_every: int = 1                # the bots and the published models are played at one check in this many

    def __post_init__(self):
        if self.model_config is None:
            self.model_config = model_api.standard_config()
        for name in ("k_updates", "pairs", "eval_pairs", "rating_pairs", "max_in_flight", "plateau", "record_every"):
            v = getattr(self, name)
            if isinstance(v, bool) or not isinstance(v, int) or v < 1:
                raise ValueError(f"{name} must be a positive integer, got {v!r}")
        if isinstance(self.round_robin_pairs, bool) or not isinstance(self.round_robin_pairs, int) \
                or self.round_robin_pairs < 0:
            raise ValueError(f"round_robin_pairs must be an integer >= 0, got {self.round_robin_pairs!r}")
        mix_rules.check_share(self.closed_share)
        if self.slice_floor is not None:
            kinds = {self.rules_of({"pair": k}) for k in range(self.pairs)}
            for r in mix_rules.SHEETS:
                if r not in kinds:
                    raise ValueError(f"slice_floor asks for {r} sheets, but none of the {self.pairs} pairs of a check has them "
                                     f"(closed_share {self.closed_share}): no version could ever be promoted")

    @property
    def sheets(self) -> dict | None:
        """MD V2's part of the identity; None for a run without any of it."""
        if not self.closed_share and self.slice_floor is None and self.profile is None:
            return None
        return {"closed_share": self.closed_share, "slice_floor": self.slice_floor, "profile": self.profile}

    def updates_before(self, check: int) -> int:
        first = self.first_updates or []
        return int(first[check - 1] if check <= len(first) else self.k_updates)

    def for_the_record(self, check: int) -> bool:
        """Whether a check also plays the games that decide nothing: the last of the first checks, and one in record_every after it."""
        after = check - len(self.first_updates or [])
        return after >= 0 and after % self.record_every == 0

    def rules_of(self, game: dict) -> str:
        return mix_rules.schedule_rules(game, self.closed_share)

    def identity(self) -> dict:
        """What must match for a folder to be resumed with this configuration."""
        out = {"run_seed": int(self.run_seed), "pairs": self.pairs, "eval_pairs": self.eval_pairs,
               "rating_pairs": self.rating_pairs, "pool": self.pool, "model_config": dict(self.model_config)}
        return out if self.sheets is None else {**out, "sheets": self.sheets}


def _atomic_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp{os.getpid()}")
    with open(tmp, "w") as fh:
        json.dump(obj, fh, indent=1, sort_keys=True, default=lambda o: list(o) if isinstance(o, (tuple, set)) else str(o))
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def _jsonable(x):
    return json.loads(json.dumps(x, default=lambda o: list(o) if isinstance(o, (tuple, set)) else str(o)))


def disk_bytes(d: Path) -> int:
    return sum(p.stat().st_size for p in Path(d).rglob("*") if p.is_file())


def games_log(run_dir) -> list:
    p = Path(run_dir) / "games.jsonl"
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()]


def check_games_against(sched: list, games: list, where: str, rules_of=None) -> int:
    """6.15e: every played game equals its schedule entry; raises ScheduleMismatch naming the first difference. rules_of
    (MD V2): the sheets each game must have had."""
    if len(games) != len(sched):
        raise ScheduleMismatch(f"{where}: {len(games)} games played for a schedule of {len(sched)}")
    for i, (s, g) in enumerate(zip(sched, games)):
        for k in ("battle_seed", "team_seed", "seat_of"):
            if g.get(k) != s[k]:
                raise ScheduleMismatch(f"{where}, game {i}: {k} {g.get(k)!r} is not the schedule's {s[k]!r}")
        if "logged_seed" not in g or g["logged_seed"] != _seed_string(s["battle_seed"]):
            raise ScheduleMismatch(f"{where}, game {i}: the engine logged seed {g.get('logged_seed')!r}, the schedule "
                                   f"says {_seed_string(s['battle_seed'])!r}")
        if g.get("teams_ok") is not True:
            raise ScheduleMismatch(f"{where}, game {i}: the teams the engine played are not the scheduled teams")
        if rules_of is not None and g.get("rules") != rules_of(s):
            raise ScheduleMismatch(f"{where}, game {i}: played with {g.get('rules')!r} sheets, the schedule says "
                                   f"{rules_of(s)!r}")
    return len(games)


def _seed_string(n: int) -> str:
    from vespasian.league.play import seed_string

    return seed_string(n)


def _model_from(weights: dict, config: dict):
    m = model_api.build(config, seed=0)
    m.load_state_dict(weights)
    m.eval()
    return m


# ---------------------------------------------------------------------------------------------- the loop
class League:
    def __init__(self, run_dir, config: LoopConfig, trainer, player=None, clock=time.monotonic, progress=None, *,
                 store=None, checkpoint_every_s: float = 600, chunk_updates: int = 1, hooks=None,
                 config_hash: str | None = None, config_override: str | None = None, witness: bool = False,
                 session: str | None = None):
        from vespasian.league import play

        self.run_dir = Path(run_dir)
        self.cfg = config
        self.trainer = trainer
        self.player = player or play.play_games
        self.clock = clock
        self.progress = progress or (lambda msg: None)
        self.path = self.run_dir / "league.json"
        self.ckpt = self.run_dir / "trainer-checkpoint.pt"
        self.names = names.of_run(self.run_dir)            # iterations; a run that began with versions keeps them
        self.cdir = self.run_dir / "checks"
        self.reports = WeeklyReports(self.run_dir / "reports", every_days=config.report_every_days)
        self._t_mark = float(self.clock())
        self._drop_after_commit: list = []
        # ---- Phase 7
        if isinstance(chunk_updates, bool) or not isinstance(chunk_updates, int) or chunk_updates < 1:
            raise ValueError(f"chunk_updates must be a positive integer, got {chunk_updates!r}")
        if isinstance(checkpoint_every_s, bool) or not isinstance(checkpoint_every_s, (int, float)) \
                or not checkpoint_every_s > 0:
            raise ValueError(f"checkpoint_every_s must be a positive number, got {checkpoint_every_s!r}")
        self.store = store
        self.checkpoint_every_s = float(checkpoint_every_s)
        self.chunk_updates = chunk_updates
        self.hooks = hooks if hooks is not None else LoopHooks()
        self._hooked = hooks is not None
        self.config_hash = config_hash
        self.config_override = config_override
        self.witness = bool(witness)
        self.session = session if session is not None else new_session()
        self.resumed_from = None
        self.shuffle_saved = None           # the shuffle state of the checkpoint resumed from (ops.resume.shuffle_report)
        self.segment_changed = False
        self._seg = None                    # the training segment in progress {"check", "target", "done", ...}
        self._ckpt_run_time = 0.0           # run time at the last rolling checkpoint
        self._last_chunk_s = 0.0
        if store is not None:
            if not isinstance(config_hash, str) or not config_hash:
                raise ValueError("a League with a rolling store needs config_hash (the run configuration's hash, 7.9)")
            self._open_or_start_store()
        elif self.path.exists():
            self._open()
        else:
            self._start()

    # ---- persistence ------------------------------------------------------------------------------------------
    def _doc(self) -> dict:
        return {"format": FORMAT, "config": self.cfg.identity(), "k_updates": self.cfg.k_updates,
                "state": self.state.to_json(), "ratings": self.ratings.to_json(), "records": self.records,
                "checks": self.checks, "best": self.best, "in_progress": self.in_progress,
                "run_time_s": self.run_time_s, "eval_games": self.eval_games, "events": self.events,
                "reports": self.reports.to_json(), "trainer": self.trainer_state, "segments": self.segments}

    def _commit(self, reason: str = "commit") -> None:
        if self.store is not None:
            self._checkpoint(reason)
            return
        now = float(self.clock())
        self.run_time_s += max(0.0, now - self._t_mark)
        self._t_mark = now
        snap = self.trainer.snapshot()
        guard.save_checkpoint(self.ckpt, _model_from(snap["weights"], self.cfg.model_config),
                              _OptState(snap["optimizer"]), stamp={**self.state.stamp(), "step": snap["step"]},
                              shuffle=snap.get("shuffle"))
        _atomic_json(self.path, _jsonable(self._doc()))

    def _open(self) -> None:
        d = json.loads(self.path.read_text())
        if d.get("format") != FORMAT:
            raise LeagueError(f"{self.path}: not a league file ({d.get('format')!r})")
        self._load_doc(d)
        raw = torch.load(self.ckpt, map_location="cpu", weights_only=True)
        if raw.get("format") != guard.CHECKPOINT_FORMAT:
            raise LeagueError(f"{self.ckpt}: not a trainer checkpoint")
        guard.assert_finite(raw["model"], "trainer checkpoint weights")
        self._load_trainer(raw["model"], raw["optimizer"], f"resume from {self.ckpt}", resume=True,
                           shuffle=raw.get("shuffle"))
        if self.trainer_state is not None and hasattr(self.trainer, "restore"):
            self.trainer.restore(self.trainer_state)
        self._check_best_optimizer()
        self.progress(f"resumed {self.run_dir} at check {self.state.last_check}"
                      + (f" (check {self.in_progress['check']} is replayed from its start)" if self.in_progress else ""))

    def _load_doc(self, d: dict) -> None:
        if d.get("format") != FORMAT:
            raise LeagueError(f"{self.path}: not a league document ({d.get('format')!r})")
        if d["config"] != _jsonable(self.cfg.identity()):
            raise LeagueError(f"{self.path} was started with {d['config']}, not {self.cfg.identity()}; refused")
        try:
            self.state = LeagueState.from_json(d["state"])
        except ValueError as e:
            raise LeagueError(f"{self.path}: {e}") from None
        self.ratings = rating.Ratings.from_json(d["ratings"], self.run_dir / "ratings.json")
        self.records = d["records"]
        self.checks = d["checks"]
        self.best = d["best"]
        self.in_progress = d["in_progress"]
        self.run_time_s = float(d["run_time_s"])
        self.eval_games = d["eval_games"]
        self.events = d["events"]
        self.trainer_state = d["trainer"]
        self.segments = d.get("segments", [])
        self.reports = WeeklyReports.from_json(d["reports"], self.run_dir / "reports")

    def _check_bounds(self, optimizer_state, what: str) -> None:
        if self.cfg.lr_bounds is None:
            return
        lo, hi = self.cfg.lr_bounds
        try:
            rate = saved_lr(optimizer_state)
        except ValueError as e:
            raise LeagueError(f"{what}: {e}") from None
        if not lo <= rate <= hi:
            raise LeagueError(f"{what}: its saved learning rate {rate!r} is outside this configuration's lr_min {lo!r} to "
                              f"lr_max {hi!r}; refused (the run would train outside its bounds). Use bounds that hold it")

    def _load_trainer(self, weights, optimizer_state, what: str, recorded=None, *, resume: bool = False,
                      shuffle=None) -> None:
        """Loads a saved training state and checks that the live learning rate is the one saved with it (`recorded`: the
        rate the same checkpoint's trainer state names, which must agree too). resume: the state must hold the trainer's
        shuffle generator (`shuffle`) if it has one, and the live one must equal it; a rollback leaves it running."""
        shuffles = resume and getattr(self.trainer, "saves_shuffle", False)
        if shuffles and shuffle is None:
            raise LeagueError(f"{what}: the saved trainer state holds no shuffle generator (it was saved by an older "
                              f"version); refused, since a resume would silently start the minibatch orders again from "
                              f"the seed. Start a new run folder")
        try:
            saved = saved_lr(optimizer_state)
        except ValueError as e:
            raise LeagueError(f"{what}: {e}") from None
        if self.cfg.fixed_lr is not None and saved != self.cfg.fixed_lr and (recorded is None or float(recorded) == saved):
            self.progress(f"{what}: saved at learning rate {saved!r}; this configuration's steady rate {self.cfg.fixed_lr!r} is used")
            saved = recorded = self.cfg.fixed_lr
            optimizer_state = {**optimizer_state, "param_groups": [{**g, "lr": saved} for g in optimizer_state["param_groups"]]}
        if recorded is not None and float(recorded) != saved:
            raise LeagueError(f"{what}: the checkpoint's trainer state says learning rate {float(recorded)!r}, its "
                              f"optimiser state {saved!r}; refused")
        self._check_bounds(optimizer_state, what)
        if shuffles:
            self.trainer.load(weights, optimizer_state, shuffle)
            live = self.trainer.snapshot()["shuffle"]
            if live["updates"] != shuffle["updates"] or not torch.equal(live["generator"], shuffle["generator"]):
                raise LeagueError(f"{what}: the trainer's shuffle generator is not the saved one after loading; refused")
        else:
            self.trainer.load(weights, optimizer_state)
        if callable(getattr(self.trainer, "learner_hparams", None)):
            live = sorted({float(x) for x in self.trainer.learner_hparams()["param_group_lrs"]})
        else:
            lr = (self.trainer.state() or {}).get("lr")
            live = None if lr is None else [float(lr)]
        if live is not None and live != [saved]:
            raise LeagueError(f"{what}: the trainer's learning rate is {live} after loading a state saved at {saved!r}; "
                              f"refused (only the adaptive rule may change it)")

    def _check_best_optimizer(self) -> None:
        for r in self.records:
            if r["version"] != self.best:
                continue
            if not versions.optim_path(r["path"]).exists():
                raise LeagueError(f"the best {self.names.word} {self.names.name(self.best)}'s optimiser state is missing")

    # ---- Phase 7: the rolling store -------------------------------------------------------------------------------
    def _open_or_start_store(self) -> None:
        from vespasian.ops import runcfg
        from vespasian.ops.ckpt import NoValidCheckpoint

        hist = runcfg.History(self.run_dir)
        try:
            meta, payload = self.store.latest()
        except NoValidCheckpoint:
            meta, payload = None, None
        if meta is None:
            if self.path.exists():
                raise LeagueError(f"{self.path} exists but {self.store.dir} holds no valid rolling checkpoint; refused "
                                  f"(a fresh start would overwrite this run)")
            if hist.current() is None:
                hist.start(self.config_hash)
            else:                           # a fresh start killed before its first checkpoint
                hist.check(self.config_hash, self.config_override)
            self._start()
            return
        if payload.get("format") != PAYLOAD_FORMAT:
            raise LeagueError(f"{meta['path']}: not a rolling checkpoint of the league loop ({payload.get('format')!r})")
        if hist.current() is None:
            hist.start(payload["config_hash"])
        self.segment_changed = hist.current()["config_hash"] != self.config_hash
        if self.config_override is None:
            hist.check(self.config_hash)                         # runcfg.ConfigMismatch: refused without an override
        self.resumed_from = meta
        self._load_doc(payload["league"])
        tr = payload["trainer"]
        self._check_bounds(tr["optimizer"], f"resume from {meta['path']}")
        if self.segment_changed:
            path = self._version_path(self.best)
            opt = versions.load_optimizer_state(path) if versions.optim_path(path).exists() else None
            if opt is not None:
                self._check_bounds(opt, f"the best {self.names.word} {self.names.name(self.best)}, which a rollback goes back to")
        hist.check(self.config_hash, self.config_override)       # the new segment, once the resume is accepted
        guard.assert_finite(tr["weights"], "rolling checkpoint weights")
        guard.assert_finite(tr["optimizer"], "rolling checkpoint optimiser state")
        self._load_trainer(tr["weights"], tr["optimizer"], f"resume from {meta['path']}",
                           recorded=(tr["state"] or {}).get("lr"), resume=True, shuffle=tr.get("shuffle"))
        self.shuffle_saved = tr.get("shuffle")
        self.trainer_state = tr["state"]
        if self.trainer_state is not None and hasattr(self.trainer, "restore"):
            self.trainer.restore(self.trainer_state)
        self._check_best_optimizer()
        self.run_time_s = float(payload["run_time_s"])
        self._ckpt_run_time = self.run_time_s
        seg = payload.get("segment") or {}
        if self.in_progress is None and seg.get("check") == self.state.last_check + 1:
            self._seg = dict(seg)
        self.events.append({"check": self.state.last_check, "event": "resume", "session": self.session,
                            "from_seq": meta["seq"], "from_session": payload.get("session"),
                            "run_time_s": self.run_time_s})
        self.progress(f"resumed {self.run_dir} from rolling checkpoint {meta['seq']} at check {self.state.last_check}"
                      + (f" (check {self.in_progress['check']} is replayed from its start)" if self.in_progress else "")
                      + (f" ({seg.get('done')} of {seg.get('target')} updates of check {seg.get('check')} done)"
                         if self._seg else ""))

    def _run_time(self) -> float:
        return self.run_time_s + max(0.0, float(self.clock()) - self._t_mark)

    def _checkpoint(self, reason: str) -> dict:
        """One rolling checkpoint (and the league.json mirror after it)."""
        now = float(self.clock())
        self.run_time_s += max(0.0, now - self._t_mark)
        self._t_mark = now
        snap = self.trainer.snapshot()
        weights = guard._cpu(snap["weights"])
        opt = guard._cpu(snap["optimizer"])
        guard.assert_finite(weights, "rolling checkpoint weights")          # a bad value is never written (6.12)
        guard.assert_finite(opt, "rolling checkpoint optimiser state")
        self.trainer_state = self._trainer_state()
        doc = _jsonable(self._doc())
        seg = dict(self._seg) if self._seg else {"check": None, "target": None, "done": None}
        payload = {"format": PAYLOAD_FORMAT, "config_hash": self.config_hash, "session": self.session,
                   "run_time_s": self.run_time_s, "reason": reason, "league": doc,
                   "trainer": {"weights": weights, "optimizer": opt, "step": int(snap["step"]),
                               "state": self.trainer_state},
                   "segment": seg}
        before = None
        if self.witness:
            from vespasian.ops import resume

            fields = resume.fields_of(self)

            def before(seq):
                self.store.write_witness(seq, fields)
        if snap.get("shuffle") is not None:
            payload["trainer"]["shuffle"] = snap["shuffle"]
        side = self.store.write(payload, before_sidecar=before)
        _atomic_json(self.path, doc)
        self._ckpt_run_time = self.run_time_s
        self.hooks.on_checkpoint(self, side)
        return side

    def _checkpoint_due(self) -> bool:
        return (self._run_time() - self._ckpt_run_time) + self._last_chunk_s > self.checkpoint_every_s

    def _event(self, ev: dict) -> None:
        self.events.append(ev)
        self.hooks.on_event(self, ev)

    def _pause(self, e: "PauseRun") -> None:
        self.trainer.pause()
        self._event({"check": self.state.last_check, "event": "pause", "reason": e.reason, "session": self.session,
                     "data": _jsonable(e.data)})
        self._commit("pause")
        self.progress(f"paused: {e.reason} (a rolling checkpoint was written; the run resumes from it)")

    def _train_segment(self, c: int) -> dict:
        """Train check c's K updates in chunks (only the remaining ones after a resume), with the hooks around each
        chunk and a rolling checkpoint whenever the next chunk could take the run past the interval."""
        seg = self._seg
        if seg is None or seg.get("check") != c:
            seg = {"check": c, "target": self.cfg.updates_before(c), "done": 0, "updates": 0, "games": 0}
        self._seg = seg
        settle = getattr(self.trainer, "settle", None)          # a trainer that can go on training between two chunks

        def hold() -> None:
            """Before the trainer is held anyway: the updates it made since its last answer belong to this segment."""
            if settle is not None:
                more = settle()
                seg["done"] += more
                seg["updates"] = int(seg.get("updates") or 0) + more

        while seg["done"] < seg["target"]:
            if self.store is not None and self._checkpoint_due():
                hold()
                self._commit("interval")
            try:
                self.hooks.before_chunk(self)
            except PauseRun as e:
                hold()
                self._pause(e)
                raise
            n = min(self.chunk_updates, seg["target"] - seg["done"])
            t0 = float(self.clock())
            if settle is None:
                tr = self.trainer.train_updates(n) or {}
            else:                                               # (never past the segment's end)
                tr = self.trainer.train_updates(n, ahead=min(self.chunk_updates, seg["target"] - seg["done"] - n))
            chunk_s = max(0.0, float(self.clock()) - t0)
            self._last_chunk_s = chunk_s
            seg["done"] += n if settle is None else int(tr["updates"])
            seg["updates"] = int(seg.get("updates") or 0) + int(tr.get("updates", n) or 0)
            seg["games"] = int(seg.get("games") or 0) + int(tr.get("games", 0) or 0)
            if self._hooked:
                st = self.trainer.state()
                step = st.get("updates") if isinstance(st, dict) else None
                if step is None:
                    step = getattr(self.trainer, "updates", None)
                info = {"step": step, "session": self.session, "run_time_s": self._run_time(), "chunk_s": chunk_s,
                        "state": st}
                try:
                    self.hooks.after_chunk(self, info)
                except PauseRun as e:
                    hold()
                    self._pause(e)
                    raise
        self._seg = None
        return {"updates": seg["updates"], "games": seg["games"]}

    def _start(self) -> None:
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.state = LeagueState.new()
        self.ratings = rating.Ratings(self.run_dir / "ratings.json")
        self.records, self.checks, self.events, self.segments = [], [], [], []
        self.in_progress = None
        self.run_time_s = 0.0
        self.eval_games = {"gate": 0, "yardstick": 0, "rating": 0, "top_choice": 0, "final": 0}
        self.best = 0
        self.trainer.pause()
        snap = self.trainer.snapshot()
        if self.cfg.start_from is not None:
            snap = self._start_weights(snap)
        model = _model_from(snap["weights"], self.cfg.model_config)
        path, first = self.names.file(self.run_dir, 0), self.names.name(0)
        meta = versions.save_version(path, model, version=0, training_step=int(snap["step"]),
                                     optimizer_state=snap["optimizer"])
        yard = {bot: self._yardstick(model, first, bot, check=0, attempt=1) for bot in BOTS}
        top = {bot: self._yardstick(model, first, bot, check=0, attempt=1, top=True) for bot in BOTS} \
            if self.cfg.top_choice else {}
        self.ratings.fix_reference(0, meta["weights_sha256"])
        self.ratings.refresh(0)
        self.records.append({"version": 0, "promoted_at_check": 0, "training_step": int(snap["step"]),
                             "path": str(path), "weights_sha256": meta["weights_sha256"],
                             "games": {"gate": 0, "yardstick": sum(y["games"] for y in yard.values()),
                                       "rating": 0, "top_choice": sum(y["games"] for y in top.values())},
                             "vs_best": None, "vs_older": [], "yardsticks": {b: y["rate"] for b, y in yard.items()},
                             "yardstick_detail": yard, "top_choice": {b: y["rate"] for b, y in top.items()},
                             "rating": 0.0, "rating_references": [0], "optim_on_disk": versions.optim_path(path).exists(),
                             "reference": True})
        self.trainer.add_opponent(0, str(path))
        self.trainer_state = self._trainer_state()
        # the weekly reports' starting point is V0 at the start of the run, not check 1 (Phase 6). Only a fresh start
        # takes it: a resumed run never comes here and keeps the starting point its checkpoint holds (Phase 7 merge).
        self._tick_reports()
        self._commit("start")

    def _start_weights(self, fresh: dict) -> dict:
        """The trainer's snapshot once it holds the weights of cfg.start_from, with its fresh optimiser state."""
        model, meta = versions.load_version(self.cfg.start_from)
        if model_api.config_of(model) != dict(self.cfg.model_config):
            raise LeagueError(f"start_from {self.cfg.start_from}: its model is {model_api.config_of(model)}, the run's is "
                              f"{self.cfg.model_config}")
        self.trainer.load(model.state_dict(), fresh["optimizer"])
        snap = self.trainer.snapshot()
        if model_api.weights_sha256(snap["weights"]) != meta["weights_sha256"]:
            raise LeagueError(f"start_from {self.cfg.start_from}: the trainer does not hold its weights after loading them")
        self.progress(f"{self.names.name(0)} starts from {self.cfg.start_from} (weights {meta['weights_sha256'][:12]}), with a fresh optimiser")
        return snap

    def _trainer_state(self):
        st = self.trainer.state()
        return _jsonable(st)

    # ---- evaluation games -------------------------------------------------------------------------------------
    def _log_games(self, sched, out, *, check, attempt, a, b, purpose) -> None:
        where = f"check {check} {purpose} {a} vs {b}"
        v2 = self.cfg.sheets is not None
        depth = out.get("depth") or {"A": 0, "B": 0}
        if any(depth.values()):                     # promotion, yardsticks and rating are defined on the model alone
            raise LeagueError(f"{where}: a side looked ahead (depth {depth}); the league's own games are played without")
        check_games_against(sched, out["games"], where, self.cfg.rules_of if v2 else None)
        lines = []
        for i, (s, g, sc) in enumerate(zip(sched, out["games"], out["scores"])):
            lines.append(json.dumps({"check": check, "attempt": attempt, "session": self.session,
                                     "kind": s["kind"], "index": s["index"],
                                     "purpose": purpose, "a": a, "b": b, "game": i, "battle_seed": g["battle_seed"],
                                     "team_seed": g["team_seed"], "seat_of": g["seat_of"],
                                     "logged_seed": g["logged_seed"], "teams_ok": g["teams_ok"], "score": sc,
                                     **({"rules": g["rules"], "depth": depth} if v2 else {})}))
        with open(self.run_dir / "games.jsonl", "a") as fh:
            fh.write("\n".join(lines) + "\n")

    def _play(self, a_model, b, sched, *, check, attempt, a, b_label, purpose, role, sampling_a="trimmed") -> dict:
        from vespasian.league import play

        if not getattr(self.trainer, "paused", True):
            raise LeagueError("an evaluation game would be played while training runs (6.1d)")
        v2 = {}
        if self.cfg.sheets is not None:
            v2["rules"] = self.cfg.rules_of
            if self.cfg.profile is not None:
                v2["inputs"] = {s: self.cfg.profile for s in ("A" if isinstance(b, str) else "AB")}
        try:
            out = self.player(a_model, b, sched, sampling_a=sampling_a, sampling_b="trimmed",
                              max_in_flight=self.cfg.max_in_flight, pool=self.cfg.pool, record=True,
                              label={"a": a, "b": b_label, "role": role, "purpose": purpose},
                              log_dir=self.run_dir / "workers", **v2)
        except play.UnplayableGame as e:
            raise UnplayableGame(f"an evaluation game could not be played: check {check}, {purpose}, {a} against {b_label}, "
                                 f"{e}. Record: {e.path}. The run stopped; started again without a fix it stops at the same "
                                 f"game",
                                 None if e.path is None else str(e.path)) from e
        self._log_games(sched, out, check=check, attempt=attempt, a=a, b=b_label, purpose=purpose)
        kind = "top_choice" if purpose == "top_choice" else sched[0]["kind"]
        self.eval_games[kind] = self.eval_games.get(kind, 0) + len(sched)
        return out

    def _yardstick(self, model, a, bot, *, check, attempt, top=False) -> dict:
        sched = schedule.schedule(self.cfg.run_seed, "yardstick", BOT_INDEX[bot], pairs=self.cfg.eval_pairs)
        out = self._play(model, bot, sched, check=check, attempt=attempt, a=a, b_label=bot,
                         purpose="top_choice" if top else "yardstick", role="yardstick",
                         sampling_a="top" if top else "trimmed")
        s = gate.score(out["scores"])
        return {"games": len(out["scores"]), "score": s, "rate": gate.rate(s, len(out["scores"])),
                "sampling": "top" if top else "trimmed", **self._slices(sched, out)}

    def _slices(self, sched, out) -> dict:
        """{"slices": the open, closed, common and rare games apart} (MD V2), or {}."""
        if self.cfg.sheets is None:
            return {}
        return {"slices": mix_rules.slices([{**g, "pair": s["pair"]} for s, g in zip(sched, out["games"])], out["scores"])}

    def _version_path(self, v: int) -> str:
        for r in self.records:
            if r["version"] == v:
                return r["path"]
        raise LeagueError(f"no {self.names.word} {self.names.name(v)}")

    # ---- one check ------------------------------------------------------------------------------------------
    def _begin_check(self, c: int) -> None:
        snap = self.trainer.snapshot()
        model = _model_from(snap["weights"], self.cfg.model_config)
        path = self.cdir / f"check-{c:04d}.pt"
        meta = versions.save_version(path, model, version=len(self.records), training_step=int(snap["step"]),
                                     optimizer_state=snap["optimizer"])
        self.in_progress = {"check": c, "attempt": 0, "path": str(path), "challenger_sha256": meta["weights_sha256"],
                            "step": int(snap["step"])}
        self.trainer_state = self._trainer_state()
        self._commit("begin")

    def _play_check(self) -> list:
        ip = self.in_progress
        c = int(ip["check"])
        ip["attempt"] = int(ip["attempt"]) + 1
        attempt = ip["attempt"]
        if self.store is not None:                            # the attempt number, before any game
            self._commit("attempt")
        else:
            _atomic_json(self.path, _jsonable(self._doc()))
        cand, cmeta = versions.load_version(ip["path"])
        if cmeta["weights_sha256"] != ip["challenger_sha256"]:
            raise LeagueError(f"check {c}: the challenger file changed")
        cand_opt = versions.load_optimizer_state(ip["path"])
        label = f"C{c}"
        sched = schedule.schedule(self.cfg.run_seed, "gate", c, pairs=self.cfg.pairs)
        league = [r["version"] for r in self.records]
        t0 = time.monotonic()

        def play(opponent, s, sampling):
            if sampling != gate.SAMPLING:
                raise LeagueError(f"gate games sample {gate.SAMPLING!r}, not {sampling!r}")
            opp, _ = versions.load_version(self._version_path(opponent))
            out = self._play(cand, opp, s, check=c, attempt=attempt, a=label, b_label=self.names.name(opponent),
                             purpose="gate", role="best" if opponent == self.best else "older")
            return out["scores"]

        self.trainer.pause()
        res = gate.run_check(c, self.best, league, sched, play, pause=lambda: None, resume=lambda: None,
                             pairs=self.cfg.pairs, rules_of=self.cfg.rules_of, slice_floor=self.cfg.slice_floor)
        record = self.cfg.for_the_record(c)
        yard = {bot: self._yardstick(cand, label, bot, check=c, attempt=attempt) for bot in BOTS} if record or res["promoted"] else {}
        blocks = [b for b in (self.cfg.gate_benchmark, *(self.cfg.gate_benchmark_also or [])) if b is not None] if record else []
        published = [self._against_published(cand, c, b) for b in blocks]    # before anything of this check counts, and they count for nothing
        actions = self.state.on_gate(res, plateau=self.cfg.plateau)
        rec = {"check": c, "attempt": attempt, "session": self.session, "challenger_sha256": ip["challenger_sha256"], "step": ip["step"],
               "vs_best": res["vs_best"], "vs_older": res["vs_older"], "older_selected": res["older_selected"],
               "promoted": res["promoted"], "failed_rule": res["failed_rule"], "best": self.best,
               "yardsticks": {b: y["rate"] for b, y in yard.items()}, "yardstick_detail": yard,
               "actions": actions,
               "schedule_fingerprint": schedule.fingerprint(sched),
               **({"benchmark": published[0]} if published else {}),
               **({"benchmark_also": published[1:]} if published[1:] else {})}
        if self.cfg.min_gain is not None:
            rec["training_games"] = int(self.trainer_state["games"])
        keep_candidate = False
        if "promote" in actions:
            self._promote(c, attempt, cand, cand_opt, ip, res, yard)
        if "rollback" in actions:
            path = self._version_path(self.best)
            bm, bmeta = versions.load_version(path)
            bopt = versions.load_optimizer_state(path)
            if bopt is None:
                raise LeagueError(f"rollback: {self.names.name(self.best)}'s optimiser state is not on disk")
            self._load_trainer(bm.state_dict(), bopt, f"rollback to {self.names.name(self.best)}")
            self._event({"check": c, "event": "rollback", "to_version": self.best,
                                "weights_sha256": bmeta["weights_sha256"], "rollbacks": self.state.rollbacks})
        if "stop" not in actions and self.cfg.min_gain is not None and rating.too_little(self._gains([*self.checks, rec]), self.cfg.min_gain):
            self.state.halt(GAIN_STOP)
            actions.append("stop")
        if "stop" in actions:
            keep_candidate = True
            self._event({"check": c, "event": "stop", "reason": self.state.stopped})
        joins = self.cfg.misses_join and not {"promote", "rollback"} & set(actions)
        if joins:
            self.trainer.add_opponent(label, ip["path"])
            rec["joined"] = True                                      # ops/disk.py keeps its file
        rec["eval_seconds"] = round(time.monotonic() - t0, 3)
        self.trainer_state = self._trainer_state()
        self._assert_purity()
        rec["feed_counts"] = dict(self.trainer_state.get("feed_counts", {}))
        rec["lr"] = self.trainer_state.get("lr")              # what the next update uses (a rollback's restored rate)
        rec["entropy_coef"] = self.trainer_state.get("entropy_coef")
        self.checks.append(rec)
        self.in_progress = None
        if "stop" in actions:
            self._write_summary()
        self._tick_reports()
        self._commit("commit")
        drop = list(self._drop_after_commit)
        self._drop_after_commit.clear()
        if not keep_candidate:
            drop += [versions.optim_path(ip["path"]), *([] if joins else [Path(ip["path"])])]
        for p in drop:
            p.unlink(missing_ok=True)
        self.hooks.on_check(self, rec)
        self.progress(f"check {c}: vs best {res['vs_best']['rate']:.3f}, promoted {res['promoted']}, actions {actions}"
                      + "".join(f"; {names.published_line(r)}" for r in published))
        return actions

    def _gains(self, checks: list) -> list:
        return rating.gains(checks, self.ratings.latest(), self.cfg.min_gain, since=self.state.segments[-1]["from_check"])

    def gain_reason(self) -> str:
        last = self._gains(self.checks)[-self.cfg.min_gain["doublings"]:]
        return (f"the last {len(last)} doublings of the training games raised the rating by "
                f"{' and '.join(format(g['gain'], '.0f') for g in last)} points, each less than the {self.cfg.min_gain['points']:g} "
                f"asked for ({last[-1]['games']:,} training games so far)")

    def _against_published(self, cand, c: int, block: dict) -> dict:
        """The challenger against a published model. Never raises for a match that fails: a self-test must not stop a run over a
        number nobody decides by."""
        from vespasian.league import benchmark

        try:
            return benchmark.at_gate(cand, self.cfg.profile, block, run_seed=self.cfg.run_seed, check=c, player=self.player,
                                     max_in_flight=self.cfg.max_in_flight, log_dir=self.run_dir / "workers")
        except Exception as e:  # noqa: BLE001
            return {"opponent": block["opponent"], "skipped": f"{type(e).__name__}: {e}"[:500]}

    def _promote(self, c, attempt, cand, cand_opt, ip, res, yard) -> None:
        n = len(self.records)
        path, name = self.names.file(self.run_dir, n), self.names.name(n)
        meta = versions.save_version(path, cand, version=n, training_step=int(ip["step"]), optimizer_state=cand_opt)
        if meta["weights_sha256"] != ip["challenger_sha256"]:
            raise LeagueError(f"{name}: stored weights differ from the challenger's")
        rows = [{"a": n, "b": res["vs_best"]["opponent"], "score": res["vs_best"]["score"],
                 "games": res["vs_best"]["games"], "kind": "gate"}]
        rows += [{"a": n, "b": o["opponent"], "score": o["score"], "games": o["games"], "kind": "gate"}
                 for o in res["vs_older"]]
        top = {bot: self._yardstick(cand, name, bot, check=c, attempt=attempt, top=True) for bot in BOTS} \
            if self.cfg.top_choice else {}
        rgames, detail = 0, {}
        for ref in self.ratings.references:
            rs = schedule.schedule(self.cfg.run_seed, "rating", ref, pairs=self.cfg.rating_pairs)
            refm, _ = versions.load_version(self._version_path(ref))
            out = self._play(cand, refm, rs, check=c, attempt=attempt, a=name, b_label=self.names.name(ref),
                             purpose="rating", role="reference")
            s = gate.score(out["scores"])
            rows.append({"a": n, "b": ref, "score": s, "games": len(out["scores"]), "kind": "reference"})
            rgames += len(out["scores"])
            detail[str(ref)] = self._slices(rs, out).get("slices")
        self.ratings.add(rows)
        if n in rating.REFERENCES:
            self.ratings.fix_reference(n, meta["weights_sha256"])
        stored = self.ratings.refresh(n)
        prev_best = self.best
        self.records.append({"version": n, "promoted_at_check": c, "training_step": int(ip["step"]), "path": str(path),
                             "weights_sha256": meta["weights_sha256"],
                             "games": {"gate": sum(r["games"] for r in rows if r["kind"] == "gate"),
                                       "yardstick": sum(y["games"] for y in yard.values()), "rating": rgames,
                                       "top_choice": sum(y["games"] for y in top.values())},
                             "vs_best": res["vs_best"], "vs_older": res["vs_older"],
                             "yardsticks": {b: y["rate"] for b, y in yard.items()}, "yardstick_detail": yard,
                             "top_choice": {b: y["rate"] for b, y in top.items()}, "rating": None,
                             "rating_references": None, "optim_on_disk": versions.optim_path(path).exists(),
                             "reference": n in rating.REFERENCES,
                             **({} if self.cfg.sheets is None else {"rating_detail": detail})})
        for r in self.records:
            r["rating"] = stored[r["version"]]["rating"]
            r["rating_references"] = list(stored[r["version"]]["references"])
        self.best = n
        if prev_best != n:          # removed only after this check commits (a crash before it keeps the old best's)
            self._drop_after_commit.append(versions.optim_path(self._version_path(prev_best)))
        self.trainer.add_opponent(n, str(path))

    def _assert_purity(self) -> None:
        st = self.trainer_state or {}
        fc = st.get("feed_counts", {}) or {}
        bad = {k: v for k, v in fc.items() if k in purity.NEVER_TRAINED and v}
        unknown = {k: v for k, v in fc.items() if k not in purity.TRAINABLE and k not in purity.NEVER_TRAINED and v}
        if bad or unknown:
            raise purity.PurityError(f"the training feed holds evaluation games {bad or unknown}: gate, yardstick, "
                                     f"rating, final and top-choice games are never trained on (6.6b, 6.13c)")
        if int(st.get("schedule_seeds_in_training", 0) or 0):
            raise purity.PurityError(f"{st['schedule_seeds_in_training']} training games used a schedule seed (6.15f)")

    def _tick_reports(self) -> None:
        now = float(self.clock())
        run_time = self.run_time_s + max(0.0, now - self._t_mark)
        latest = self.ratings.latest()
        self.reports.tick({"rating": float(latest.get(self.best, 0.0)), "promotions": self.state.promotions,
                           "games": self.games_played(), "disk_bytes": disk_bytes(self.run_dir),
                           "rollbacks": self.state.rollbacks, **self._sheets_now()}, run_time)

    def _sheets_now(self) -> dict:
        best = next((r for r in self.records if r["version"] == self.best), None)
        if self.cfg.sheets is None or best is None:
            return {}
        by = best["yardstick_detail"]["maxdamage"]["slices"]
        return {"sheets": {"training_games": (self.trainer_state or {}).get("games_by_sheets") or {},
                           "maxdamage": mix_rules.rates(by)}}

    def games_played(self) -> int:
        tr = (self.trainer_state or {}).get("games", 0) or 0
        return int(tr) + int(sum(self.eval_games.values()))

    # ---- the plateau summary -----------------------------------------------------------------------------------
    def _round_robin(self) -> dict:
        vs = [r["version"] for r in self.records][-ROUND_ROBIN_NEWEST:]
        out = {"versions": vs, "pairs_per_pairing": self.cfg.round_robin_pairs, "results": []}
        if self.cfg.round_robin_pairs <= 0 or len(vs) < 2:
            return out
        k = 0
        for i, a in enumerate(vs):
            for b in vs[i + 1:]:
                sched = schedule.schedule(self.cfg.run_seed, "final", ROUND_ROBIN_INDEX0 + k,
                                          pairs=self.cfg.round_robin_pairs)
                am, _ = versions.load_version(self._version_path(a))
                bm, _ = versions.load_version(self._version_path(b))
                res = self._play(am, bm, sched, check=self.state.last_check, attempt=0, a=self.names.name(a),
                                 b_label=self.names.name(b), purpose="round_robin", role="round_robin")
                s = gate.score(res["scores"])
                out["results"].append({"a": a, "b": b, "games": len(sched), "score_a": s,
                                       "rate_a": gate.rate(s, len(sched))})
                k += 1
        return out

    def _write_summary(self) -> Path:
        hist = self.state.history
        latest = self.ratings.latest()
        rr = self._round_robin()
        ratings_now = [latest.get(r["version"], 0.0) for r in self.records]
        info = {
            "reason": f"{GAIN_STOP}: {self.gain_reason()}" if self.state.stopped == GAIN_STOP else
                      (f"plateau: {self.state.consecutive_failures} gate checks in a row failed (the rule stops the "
                       f"run after {self.cfg.plateau} [A9]); the best {self.names.word} is {self.names.name(self.best)}") if self.state.stopped != SLICE_STOP else
                      (f"{SLICE_STOP}: {self.state.slice_failures()} gate checks in a row beat {self.names.name(self.best)} overall "
                       f"and had less than the floor with one kind of sheets ({self.state.history[-1]['failed_rule']}); this is no plateau: "
                       f"the run learns one kind at the cost of the other"),
            "names": self.names.word,
            "versions": [{"version": r["version"], "rating": latest.get(r["version"]),
                          "promoted_at_check": r["promoted_at_check"], "path": r["path"]} for r in self.records],
            "yardsticks": [{"version": r["version"], "random": r["yardsticks"]["random"],
                            "maxdamage": r["yardsticks"]["maxdamage"]} for r in self.records],
            "gate_results": [{"check": h["check"], "promoted": h["promoted"], "best_rate": h["best_rate"],
                              "failed_rule": h["failed_rule"]} for h in hist],
            "days": round(self.run_time_s / 86_400, 3), "games": self.games_played(),
            "disk_bytes": disk_bytes(self.run_dir),
            "speed": {"updates": (self.trainer_state or {}).get("updates"),
                      "updates_per_hour": ((self.trainer_state or {}).get("updates") or 0)
                      / max(self.run_time_s / 3600, 1e-9)},
            "round_robin": rr,
            "commands": {
                "status": f"python -m vespasian.league.loop status {self.run_dir}",
                "continue": f"python -m vespasian.league.loop continue {self.run_dir} --reason \"...\"",
                "resume": "start the run's training command again on this folder: it resumes from league.json",
                "play": f"python showdown-live start --league {self.run_dir} (plays the best {self.names.word}, "
                        f"{self.names.name(self.best)}, on Showdown; --model N picks another)",
            },
            "next_steps": [
                f"continue as it is (learning rate now {(self.trainer_state or {}).get('lr')}, exploration bonus "
                f"{(self.trainer_state or {}).get('entropy_coef')}, {self.state.rollbacks} rollbacks so far)",
                f"a 10M model: the rating rose from {ratings_now[0]:.0f} ({self.names.name(0)}) to {max(ratings_now):.0f} over "
                f"{len(self.records) - 1} promotions",
                f"a closed-sheet run: the best {self.names.word} wins {self.records[-1]['yardsticks']['random']:.1%} against the "
                f"random bot and {self.records[-1]['yardsticks']['maxdamage']:.1%} against max-damage",
            ],
        }
        if self.cfg.sheets is not None:
            info["next_steps"].pop()                           # it advises a closed-sheet run
            info["sheets"] = [{"version": r["version"], **{b: mix_rules.rates(y["slices"])
                                                          for b, y in r["yardstick_detail"].items()}} for r in self.records]
        return summary.write(self.run_dir, info)

    # ---- driving -------------------------------------------------------------------------------------------
    def run(self, checks: int | None = None) -> dict:
        if self.state.stopped is not None:
            raise Halted(f"the run in {self.run_dir} stopped ({self.state.stopped}) at check {self.state.last_check}; "
                         f"continue it first (continue_after_plateau)")
        done = 0
        ended = None
        last_cycle = 0.0
        while True:
            if self.in_progress is None:
                if checks is not None and done >= checks:
                    ended = "checks"
                    break
                if self.cfg.max_checks is not None and self.state.checks >= self.cfg.max_checks:
                    ended = "max_checks"
                    break
                if self.cfg.max_seconds is not None and \
                        self.run_time_s + (float(self.clock()) - self._t_mark) + last_cycle > self.cfg.max_seconds:
                    ended = "max_seconds"
                    break
                t_cycle = float(self.clock())
                c = self.state.last_check + 1
                self.trainer.resume()
                if self.store is None and not self._hooked:          # Phase 6: one call per check
                    tr = self.trainer.train_updates(self.cfg.updates_before(c))
                else:                                                # Phase 7: chunks, hooks, rolling checkpoints
                    tr = self._train_segment(c)
                self.trainer.pause()
                self.segments.append({"check": c, "updates": tr.get("updates"), "games": tr.get("games")})
                self.trainer_state = self._trainer_state()
                self._assert_purity()
                self._begin_check(c)
            else:
                t_cycle = float(self.clock())
            self._play_check()
            last_cycle = float(self.clock()) - t_cycle
            done += 1
            if self.state.stopped is not None:
                ended = self.state.stopped
                break
        return {"ended_by": ended, "checks": self.state.checks, "versions": [r["version"] for r in self.records],
                "best": self.best, "run_time_s": self.run_time_s}

    def continue_after_plateau(self, reason: str) -> None:
        self.state.continue_after_plateau(reason)
        self._event({"check": self.state.last_check, "event": "continue", "reason": reason})
        if self.store is not None:
            self._commit("continue")
        else:
            _atomic_json(self.path, _jsonable(self._doc()))


class _OptState:
    """Lets guard.save_checkpoint write an optimiser state dict it was handed (it calls .state_dict())."""

    def __init__(self, sd):
        self._sd = sd

    def state_dict(self):
        return self._sd


# ---------------------------------------------------------------------------------------------- 6.8's judge
RECORD_FIELDS = ("games", "vs_best", "vs_older", "yardsticks", "rating")


def rates_seen(run_dir) -> dict | None:
    """The learning rates the run's updates trained with (the learner's own log); None without one. Information only."""
    p = Path(run_dir) / "trainer" / "metrics.jsonl"
    if not p.exists():
        return None
    lrs = []
    for line in p.read_text().splitlines():
        try:
            lr = json.loads(line).get("lr")
        except ValueError:
            continue                                     # a line cut short by a kill
        if isinstance(lr, (int, float)):
            lrs.append(float(lr))
    return {"updates": len(lrs), "distinct": len(set(lrs)), "rates": sorted(set(lrs))}


def judge_6_8(run_dir, min_promotions: int = 3) -> dict:
    """6.8 on a run folder: at least 3 promotions, each with a complete record; version numbers without gaps or
    duplicates; win rate vs random higher at V3 than at V0; the best's optimiser state on disk after every promotion;
    every version rated and V3 above V0 (6.13d); every logged game on its schedule (6.15e); 0 evaluation games and 0
    schedule seeds in the training feed."""
    d = json.loads((Path(run_dir) / "league.json").read_text())
    recs = d["records"]
    vs = [r["version"] for r in recs]
    gaps = [v for v in range(max(vs) + 1) if v not in vs] if vs else []
    dups = sorted({v for v in vs if vs.count(v) > 1})
    promos = len([r for r in recs if r["version"] > 0])
    incomplete = {}
    for r in recs[1:]:
        miss = [f for f in RECORD_FIELDS if r.get(f) is None]
        if r.get("yardsticks") and set(r["yardsticks"]) != set(BOTS):
            miss.append("yardsticks")
        if r.get("games") and not (r["games"].get("gate") and r["games"].get("rating")
                                   and r["games"].get("yardstick")):
            miss.append("games")
        if miss:
            incomplete[r["version"]] = miss
    by_v = {r["version"]: r for r in recs}
    v0r = by_v.get(0, {}).get("yardsticks", {}).get("random")
    v3r = by_v.get(3, {}).get("yardsticks", {}).get("random")
    log = games_log(run_dir)
    matched = sum(1 for g in log if g.get("teams_ok") is True and g.get("logged_seed") == _seed_string(g["battle_seed"]))
    feed = (d.get("trainer") or {}).get("feed_counts", {}) or {}
    feed_bad = {k: v for k, v in feed.items() if k in purity.NEVER_TRAINED and v}
    failed = []
    if promos < min_promotions:
        failed.append(f"promotions_{promos}_below_{min_promotions}")
    if gaps or dups:
        failed.append("version_numbers")
    if incomplete:
        failed.append("incomplete_records")
    if v0r is None or v3r is None or not v3r > v0r:
        failed.append("v3_random_not_above_v0")
    if not all(r.get("optim_on_disk") for r in recs):
        failed.append("optimiser_state_missing_at_a_promotion")
    if not versions.optim_path(by_v[d["best"]]["path"]).exists():
        failed.append("best_optimiser_state_missing_now")
    if any(not isinstance(r.get("rating"), (int, float)) for r in recs):
        failed.append("unrated_version")
    if 3 in by_v and not by_v[3]["rating"] > by_v[0]["rating"]:
        failed.append("v3_rating_not_above_v0")
    if not log or matched != len(log):
        failed.append("schedule_match")
    if feed_bad or (d.get("trainer") or {}).get("schedule_seeds_in_training"):
        failed.append("training_feed")
    return {"ok": not failed, "failed": failed, "promotions": promos, "versions": vs, "gaps": gaps,
            "duplicates": dups, "incomplete": incomplete, "v0_random": v0r, "v3_random": v3r,
            "ratings": {r["version"]: r.get("rating") for r in recs},
            "schedule_match": (matched / len(log)) if log else None, "games_logged": len(log),
            "feed_counts": feed, "learning_rates": rates_seen(run_dir), "checks": len(d["checks"]), "run_time_s": d["run_time_s"]}


# ---------------------------------------------------------------------------------------------- command line
def _store_of(run_dir):
    """The run folder's rolling store when it holds a valid checkpoint (Phase 7), else None (a Phase 6 folder)."""
    from vespasian.ops.ckpt import RollingStore

    st = RollingStore(Path(run_dir) / "rolling")
    return st if st.valid() else None


def main(argv=None) -> int:
    import argparse
    import sys

    ap = argparse.ArgumentParser(prog="python -m vespasian.league.loop")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("status", help="print a run folder's state")
    s.add_argument("run_dir")
    c = sub.add_parser("continue", help="continue a run that stopped on the plateau rule (resets the failed-check count)")
    c.add_argument("run_dir")
    c.add_argument("--reason", required=True)
    a = ap.parse_args(argv)
    path = Path(a.run_dir) / "league.json"
    d = json.loads(path.read_text())
    if a.cmd == "status":
        st = d["state"]
        print(json.dumps({"best": d["best"], "versions": [r["version"] for r in d["records"]],
                          "checks": st["checks"], "stopped": st["stopped"], "consecutive_failures":
                          st["consecutive_failures"], "rollbacks": st["rollbacks"],
                          "lr": (d["trainer"] or {}).get("lr"),
                          "entropy_coef": (d["trainer"] or {}).get("entropy_coef"), "run_days": d["run_time_s"] / 86_400,
                          "in_progress": d["in_progress"]}, indent=1))
        return 0
    store = _store_of(a.run_dir)
    if store is not None:
        # Phase 7: the run resumes from its newest rolling checkpoint, so the continue goes into a new checkpoint
        # (same configuration hash), and league.json mirrors it
        meta, payload = store.latest()
        d = payload["league"]
    try:
        st = LeagueState.from_json(d["state"])
        st.continue_after_plateau(a.reason)
    except ValueError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    d["state"] = st.to_json()
    d["events"].append({"check": st.last_check, "event": "continue", "reason": a.reason})
    if store is not None:
        payload["league"] = d
        payload["reason"] = "continue"
        store.write(payload)
    _atomic_json(path, d)
    print(f"continued: the next run of the training command on {a.run_dir} plays check {st.last_check + 1}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
