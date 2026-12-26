"""The self-play actor (Phase 2): the bridge's scheduler and batch policy for training and evaluation games.

The actor runs in the main process next to the bridge server (vespasian/bridge/server.py, mode "match"): the
server calls `actor.next_game(worker)` for new games, `actor(msgs)` with every decide frame that has arrived
(one batched forward pass per model) and `actor.on_end(msg)` when a game ends. What games are played is set by
the current *program*:

    TrainProgram(kind="selfplay" | "vs_random", ...)  training games. selfplay: the training mix of reading
        "Phase 2 training games and snapshots" [A10]: of every 1 / snapshot_share games one is learner vs a
        frozen snapshot (learner seat only), the others learner vs learner (both seats); the snapshot
        games are spread evenly (game i is a snapshot game when floor((i+1) x share) > floor(i x share), so
        the share is exact, not a random draw). vs_random: learner vs the random bot (check 2.3 only). Two
        different fixed teams per game, seats drawn at random, team and move order shuffled (agreed
        default). Finished games go through the TrajectoryBuilder (rewards [C2], opponent labels [C9]),
        get their advantages (ppo.gae, discount 1, advantage smoothing from the attempt config) and are
        written to the ring for the learner.
    MatchProgram(schedule, a, b, ...)     evaluation games from eval/schedule.py's team-swapped pairs: side A
        is a model (`learner` or a snapshot), side B a bot ('random' | 'maxdamage') or a model. Scores are
        side A's (draws half). A discarded game is replayed (same spec, new id) and counted.
    HoldoutProgram(n_positions, ...)      2.6: the final model plays itself in games never trained on, both
        seats trimmed; every non-forced decision's predicted win chance is kept with its side's result.

Sampling [C4] (check 2.8c): each Python side has a role and its mode comes from sampling.mode_for(player,
purpose): the learner in a training game samples its full distribution ('train'); a snapshot inside a
training game and every side of every evaluation game sample trimmed ('trimmed'); the top-choice games of
2.4c take the favourite ('top'). The modes actually used are recorded in `actor.sampling` under
learner_train / snapshot / eval / top_choice, and asserted when a side is set up.

Frames from the Rust encoder (Phase 4, check 4.28d; decisions.md "Phase 4 encoder in Rust, inside the game workers"):
when the bridge runs the workers in encoder mode (BridgeServer(mode="match", encoder=Arrays4.server_option(...))),
decide frames carry the wire block m["enc"] and n instead of obs, opts and actions. The actor then needs an arrays
encoder (vespasian.rsenc.frames.Arrays4 or one built on it: `arrays = True`, position(m), collate(positions)): each
position is the decoded block (no encoding in Python), the legal count is m["n"], and the end frame's trace carries
the index Python answered (a), which the trajectory builder uses instead of the legal lists. A Rust frame reaching an
observation encoder, or an observation frame reaching an arrays encoder, is refused (RuntimeError): the two never
mix.

Phase 5 (decisions.md "Phase 5 opponent-prediction arrays from Rust frames", "Phase 5 ring records for Rust frames"):
with vespasian.model5.frames.Frames5 as the arrays encoder, every Python side's decide frame of a training game is kept
as a small record (its wire block, n, token keys tk and the few arrays the prediction target needs: Frames5.slim)
until the game ends. TrainProgram then builds each labelled step's opponent-prediction arrays [C9] from the
opponent's frame of the same round (Frames5.opp_from: the opponent's options moved into the learner's tokens by the
keys; a key the learner cannot see raises OppMapError and stops the run) and writes one pack5 record per trajectory
(the wire blocks exactly as sent, the opponent arrays and the numbers) to the ring; Frames5.record makes the same record
in one go from the blocks (frames.FAST_END) and leaves whatever it does not take to the steps above. A plain Arrays4
(Phase 4) cannot train: TrainProgram refuses with a message. With arrays every game spec also says its purpose ('training' for
training games, 'evaluation' otherwise, unless the program set one) so evaluation never hides names, and every
batch given to a model carries batch["_keys"], the (game, side, q) of each row (the one-pass counter of 5.12 reads it).

Team sources (Phase 5): TrainProgram and HoldoutProgram take `teams` as a list of packed teams (Phase 2: two drawn by
index per game) or as a callable teams(k) -> k packed teams (a stream, such as part C's TeamStream); MatchProgram
takes a list or a callable teams(i) -> the packed team of index i of its schedules.

The model acts on encode(obs, opts, opp=None): the opponent's options are never an input when acting (2.9b).
For training games the opponent-prediction arrays are added afterwards from the opponent's decide frame of
the same round (Encoder.opp_part), and full frames are dropped once their round is over, so memory stays
small. Every model output is checked for NaN or infinity (2.7a); a bad row is answered uniformly at random,
counted, and its game is not trained on.

Holding rows for larger batches (off by default; decisions.md "Move chooser speed work"): Actor(..., options={...}) may
name hold_rows / hold_ms (a past version's rows wait until that version has hold_rows of them or its oldest has waited
hold_ms) and min_rows / min_ms (every row waits until min_rows are there or the oldest has waited min_ms). The answer to a
held frame is None: the bridge offers the same frame again on its next pass, before newer ones. Only rows of training
games of a program that still issues games ever wait; evaluation and hold-out games and a program that is draining
(pause()) never do. Nothing of a forward pass is kept for a held row, only its decoded position: it is computed, sampled
and recorded once, by the weights loaded when it is answered.

On a GPU (decisions.md "Fewer GPU waits and operations per chooser call"): what a batch's inputs need that depends on no weight
is worked out on the CPU (cpu_inputs), the batch goes over in one copy per number type that nobody waits for (one_copy), and
the answers of every model asked in one call come back together (one_read): the CPU waits for the GPU once per call. The same
numbers either way; each is on by default and none matters on the CPU. Option past_device="cpu" (default None, off): the past
versions ("snap:...") play on the processor while the learner's copy stays on the GPU. Their scores then differ from the GPU's
in the last bits, so it is for a trial and the user's to decide.

GPU work that macOS drops is computed again, with the same weights and before anything is sampled (gpufault.py): the answers,
the random draws and the records are those of a pass that was not dropped.
Look-ahead (docs/think-ahead-plan.md; off unless a SideRole has a `look` block): a turn decision of such a side gets a
look-ahead after its forward pass (vespasian.lookahead.driver, which is loaded only then), and the positions it asks about
join the next passes of the side's model. In an evaluation game the move waits for it (mode "play"). In a training game
(mode "advice") the action is sampled, answered and recorded as without it, and the target goes to actor.look.on_target:
TrainProgram(advice=vespasian.lookahead.advice.Advice) keeps it until the game ends and writes it into the ring record.
Side quizzes (docs/side-quizzes.md; off by default): TrainProgram(quizzes=[...]) makes their labels when a game ends, from the
kept frames and the result (vespasian.model5.quiz), and writes them into the ring record; it needs Rust frames.
"""
from __future__ import annotations

import dataclasses
import math
import random
import time
from collections import defaultdict

import numpy as np
import torch

from vespasian.model.encoder import EncodeError
from vespasian.model.sampling import choose, full_probs, mode_for
from vespasian.rsenc.wire import WireError
from vespasian.selfplay import gpufault
from vespasian.selfplay.learner import pack_samples
from vespasian.selfplay.trajectory import FINISH_REASONS, TrajectoryBuilder, reward_for

SAMPLING_TAGS = ("learner_train", "snapshot", "eval", "top_choice")
_SLIM = ("t", "g", "s", "q", "rq", "kind", "actions", "n")
PAD_ROWS = 32
_HELD = "_held"          # on a held frame: (its decoded position, when it first came)


@dataclasses.dataclass
class SideRole:
    model: str            # "learner" or "snap:<id>" / any key of actor.models
    mode: str             # 'train' | 'trimmed' | 'top'
    tag: str              # SAMPLING_TAGS entry
    train: bool = False   # this side's decisions are training data (the learner in a training game)
    look: dict | None = None   # look-ahead: a block of vespasian.lookahead.settings.play() (training: train())


@dataclasses.dataclass
class _Game:
    g: str
    program: object
    sides: dict                      # side -> SideRole (Python sides only)
    meta: dict
    track: bool = False              # keep positions and opponent arrays for training
    cur_rq: int = -1
    full: dict = dataclasses.field(default_factory=lambda: defaultdict(list))   # rq -> full frames
    pos: dict = dataclasses.field(default_factory=dict)       # q -> Position (learner sides)
    ent: dict = dataclasses.field(default_factory=dict)       # q -> entropy of the full policy
    opp: dict = dataclasses.field(default_factory=dict)       # (q, opp_q) -> (osopt, oopt_ix, opv) or None
    values: list = dataclasses.field(default_factory=list)    # holdout: (side, value)
    tainted: int = 0                 # rows answered at random (encode error or non-finite output)
    arrays: bool = False             # its decide frames are Rust-encoded (the actor's encoder reads arrays)
    lite: dict = dataclasses.field(default_factory=dict)      # arrays: q -> _Lite (every Python side's frame)
    enc: object = None               # arrays: the actor's encoder (Frames5 builds the opponent arrays at the end)


@dataclasses.dataclass
class _Lite:
    """What a training game keeps of one Rust decide frame until the game ends (Phase 5)."""
    side: str
    rq: int
    n: int
    tk: list
    block: bytes
    slim: object                     # Frames5.slim: what the opponent arrays need (FAST_END: the block itself)


def n_options(m) -> int:
    """The number of legal options of a decide frame: n (Rust frames) or the length of its legal list."""
    return int(m["n"]) if "n" in m else len(m["actions"])


def subseed(seed: int, *names) -> int:
    import hashlib
    h = hashlib.sha256(("|".join([str(int(seed))] + [str(n) for n in names])).encode()).digest()
    return int.from_bytes(h[:4], "little")


_SWITCHES = ("inference", "vector", "cpu_inputs", "one_copy", "one_read")
_COUNTS, _TIMES = ("hold_rows", "min_rows"), ("hold_ms", "min_ms")


def check_options(options: dict | None) -> dict:
    """Actor's options, checked: {"inference", "vector", "cpu_inputs", "one_copy", "one_read": bool, "hold_rows",
    "min_rows": int, "hold_ms", "min_ms": milliseconds, "past_device": None or "cpu"}. A count needs its time limit and the
    other way round: a row must never wait for ever."""
    out = dict(options or {})
    unknown = sorted(set(out) - set(option_defaults()))
    if unknown:
        raise ValueError(f"unknown actor options {unknown} (known: {sorted(option_defaults())})")
    for k, v in out.items():
        if k in _COUNTS + _TIMES:
            whole = isinstance(v, int) or (k in _TIMES and isinstance(v, float))
            if isinstance(v, bool) or not whole or not 0 <= v < math.inf:
                raise ValueError(f"actor option {k} must be a {'whole ' if k in _COUNTS else ''}number of 0 or more, "
                                 f"got {v!r}")
        elif k == "past_device":
            if v is not None and v != "cpu":
                raise ValueError(f"actor option past_device must be \"cpu\" or null (where the actor is), got {v!r}")
        elif not isinstance(v, bool):
            raise ValueError(f"actor option {k} must be true or false, got {v!r}")
    for count, ms in zip(_COUNTS, _TIMES):
        if bool(out.get(count)) != bool(out.get(ms)):
            raise ValueError(f"actor options {count} and {ms} go together (0 and 0 = off), got {out.get(count, 0)!r} "
                             f"and {out.get(ms, 0)!r}")
    if out.get("hold_rows") and out.get("min_rows"):
        raise ValueError("actor options hold_rows and min_rows are two ways to batch: use one (a past version's row held "
                         "past min_ms would let every row go at once)")
    return out


def option_defaults() -> dict:
    return {k: getattr(Actor, k) for k in _SWITCHES + _COUNTS + _TIMES + ("past_device",)}


class Actor:
    # Switch (default on; decisions.md "Move chooser speed work"): the forward pass runs in torch.inference_mode(), which
    # skips the bookkeeping torch.no_grad() still does; the same numbers. Nothing after it needs a gradient or writes
    # into its outputs: they are read into new tensors and Python numbers below.
    inference = True
    # Switch (default on): a batch's log-probs, entropies and values are read with one tensor operation each instead of
    # one row at a time. The sampling before it is untouched. The entropy's sum runs in another order, so its last
    # float64 bit may differ; the ring holds float32.
    vector = True
    # A GPU's batches (default on; see the module docstring): inputs worked out on the CPU, one copy there, one read back.
    cpu_inputs = True
    one_copy = True
    one_read = True
    past_device = None            # "cpu": the past versions' models run on the processor (off by default: other last bits)
    # Holding rows (see the module docstring); 0 = never, the default.
    hold_rows = 0
    hold_ms = 0.0
    min_rows = 0
    min_ms = 0.0
    clock = staticmethod(time.monotonic)

    def __init__(self, encoder, device, seed: int, options: dict | None = None):
        for k, v in check_options(options).items():
            setattr(self, k, v)
        self.enc = encoder
        self.arrays = bool(getattr(encoder, "arrays", False))  # reads Rust-encoded frames (vespasian.rsenc.frames)
        self.device = torch.device(device)
        self.gen = torch.Generator().manual_seed(subseed(seed, "actor-sampling"))
        self.rng = random.Random(subseed(seed, "actor-fallback"))
        self.models: dict = {}
        self.retry = gpufault.Retry(self.device)
        self.games: dict[str, _Game] = {}
        self.program = None
        self.look = None      # vespasian.lookahead.driver.Driver, from the first game with a side that looks ahead
        self.sampling = {t: set() for t in SAMPLING_TAGS}
        self.c = {"decisions": 0, "forward_passes": 0, "rows_nonfinite": 0, "encode_errors": 0,
                  "opp_encode_errors": 0, "games_issued": 0, "games_ended": 0, "infer_s": 0.0, "encode_s": 0.0,
                  # held frames, counted once per pass they wait; past versions' rows let go by count and by time
                  "held": 0, "released_full": 0, "released_late": 0,
                  # copies to and from the GPU, and how many of them the CPU waited for
                  "gpu_copies": 0, "gpu_waits": 0}
        self.passes: dict[str, list] = {}         # model key -> [forward passes, rows computed]
        self._n = 0

    # ---- models
    def set_model(self, key: str, model) -> None:
        model.eval()
        if self._device(key) != self.device:
            model.to(self._device(key))
        self.models[key] = model

    def _device(self, key) -> torch.device:
        """Where model `key` runs."""
        return torch.device(self.past_device) if self.past_device and str(key).startswith("snap:") else self.device

    @staticmethod
    def _gpu(device: torch.device) -> bool:
        return device.type != "cpu"

    def drop_model(self, key: str) -> None:
        self.models.pop(key, None)

    # ---- scheduler (BridgeServer interface)
    def next_game(self, worker):
        if self.program is None:
            return None
        got = self.program.next_game()
        if got is None:
            return None
        spec, sides, meta, track = got
        g = f"{self.program.prefix}{self._n}"
        self._n += 1
        spec = dict(spec, g=g)
        for s, role in sides.items():
            self._assert_role(role, meta.get("purpose"))
        if self.arrays and "purpose" not in spec:  # the worker's per-game purpose: evaluation never hides names
            spec["purpose"] = "training" if meta.get("purpose") == "train" else "evaluation"
        if any(r.look for r in sides.values()):
            if self.look is None:
                from vespasian.lookahead.driver import Driver
                adv = getattr(self.program, "advice", None)
                self.look = adv.driver if adv is not None else Driver()
            self.look.open(spec, {s: r.look for s, r in sides.items()}, "advice" if meta.get("purpose") == "train" else "play")
        G = _Game(g=g, program=self.program, sides=sides, meta=meta, track=track, arrays=self.arrays, enc=self.enc)
        self.games[g] = G
        self.program.on_issue(G)
        self.c["games_issued"] += 1
        return spec

    def _assert_role(self, role: SideRole, purpose) -> None:
        """2.8c: the learner samples its full distribution only in training games; snapshots and every side
        of an evaluation game sample trimmed; top-choice games take the favourite (information only)."""
        if role.tag == "learner_train":
            assert role.model == "learner" and role.mode == mode_for("learner", "train") == "train", role
        elif role.tag == "snapshot":
            assert purpose == "train" and role.mode == mode_for("snapshot", "train") == "trimmed", role
        elif role.tag == "eval":
            assert purpose == "eval" and role.mode == mode_for("learner", "eval") == "trimmed", role
        elif role.tag == "top_choice":
            assert purpose == "eval" and role.mode == "top", role
        else:
            raise AssertionError(f"unknown sampling tag {role.tag!r}")

    def on_begin(self, msg) -> None:
        pass

    def on_end(self, msg) -> None:
        G = self.games.pop(str(msg["g"]), None)
        if G is None:
            return
        if self.look is not None:
            self.look.close(G.g)
        self.c["games_ended"] += 1
        G.program.on_end(G, msg)

    # ---- batch policy
    @staticmethod
    def _may_wait(G: _Game) -> bool:
        """Only a training game's rows may wait, and only while its program issues games (never while it drains)."""
        return G.meta.get("purpose") == "train" and bool(getattr(G.program, "active", False))

    def _hold(self, groups: dict) -> dict:
        """Holding on: the rows to compute now, by model; the others wait (their position and the time they first came
        stay on the frame)."""
        now = self.clock()
        waited = {}
        for key, rows in groups.items():
            waited[key] = 1000.0 * (now - min(r[1].setdefault(_HELD, (r[4], now))[1] for r in rows))
        wait = set()
        if (self.min_rows and sum(map(len, groups.values())) < self.min_rows and max(waited.values()) < self.min_ms
                and all(self._may_wait(r[2]) for rows in groups.values() for r in rows)):
            wait = set(groups)
        elif self.hold_rows:
            for key, rows in groups.items():
                if not all(r[3].tag == "snapshot" and self._may_wait(r[2]) for r in rows):
                    continue
                if len(rows) >= self.hold_rows:
                    self.c["released_full"] += len(rows)
                elif waited[key] >= self.hold_ms:
                    self.c["released_late"] += len(rows)
                else:
                    wait.add(key)
        self.c["held"] += sum(len(groups[k]) for k in wait)
        return {k: rows for k, rows in groups.items() if k not in wait}

    def __call__(self, msgs):
        """The index to answer for every decide frame, or None for a frame that is held (holding on only)."""
        answers = [None] * len(msgs)
        groups: dict[str, list] = defaultdict(list)
        t0 = time.perf_counter()
        for i, m in enumerate(msgs):
            G = self.games[str(m["g"])]
            role = G.sides[m["s"]]
            if self.look is not None and m["t"] != "decide":
                answers[i] = self.look.frame(m, role.model, i)
                continue
            if ("enc" in m) != self.arrays:
                raise RuntimeError(f"game {m['g']}: a {'Rust-encoded' if 'enc' in m else 'observation'} decide frame "
                                   f"reached an actor whose encoder reads {'arrays' if self.arrays else 'observations'}")
            if _HELD in m:                       # offered again: decoded when it first came
                groups[role.model].append((i, m, G, role, m[_HELD][0]))
                continue
            n = n_options(m)
            try:
                pos = self.enc.position(m) if self.arrays else self.enc.encode(m["obs"], m["opts"], None)
            except (EncodeError, WireError):
                self.c["encode_errors"] += 1
                G.tainted += 1
                answers[i] = self.rng.randrange(n)
                self._record(G, m, role, None, answers[i], -math.log(n), 0.5, math.log(n))
                continue
            groups[role.model].append((i, m, G, role, pos))
        self.c["encode_s"] += time.perf_counter() - t0
        t1 = time.perf_counter()
        if groups and (self.hold_rows or self.min_rows):
            groups = self._hold(groups)
        more: dict = {}         # the look-ahead's rows by model: taken once, so that a pass computed again has them too
        if self.look is not None:
            groups = self._look_groups(groups, answers)
            more = {key: self.look.rows(key) for key in groups}
        for key, (rows, mask, logits, value) in zip(groups, self._answers(groups, more)):
            if more.get(key):
                nr = len(rows)
                self.look.answer(more[key], logits, value, nr, answers)
                # the width the decisions alone would have: a draw uses as many random numbers as its row is wide
                from vespasian.model5.layout import ROW_BUCKETS
                wide = ROW_BUCKETS["legal"]
                mask = mask[:nr, :-(-max((n_options(r[1]) for r in rows), default=1) // wide) * wide]
                logits, value = logits[:nr, :mask.shape[1]], value[:nr]
            # 2.7a: every legal option's score and the win chance must be finite
            ok = (torch.isfinite(value) & mask.any(-1)
                  & torch.isfinite(torch.where(mask, logits, torch.zeros_like(logits))).all(-1))
            probs = full_probs(logits)
            modes = [r[3].mode for r in rows]
            acts = torch.zeros(len(rows), dtype=torch.long)
            for mode in set(modes):
                idx = [j for j, md in enumerate(modes) if md == mode and bool(ok[j])]
                if idx:
                    acts[idx] = choose(probs[idx], mode, self.gen)
            if self.vector:
                # columns past a row's options hold exactly 0 (full_probs), and xlogy(0, 0) = 0
                good, act = ok.tolist(), acts.tolist()
                logps = torch.log(probs.gather(1, acts.unsqueeze(1)).squeeze(1)).tolist()
                ents, vals = (-torch.xlogy(probs, probs).sum(-1)).tolist(), value.tolist()
            for j, (i, m, G, role, pos) in enumerate(rows):
                n = n_options(m)
                if not (good[j] if self.vector else bool(ok[j])):
                    self.c["rows_nonfinite"] += 1
                    G.tainted += 1
                    a, lp, v, ent = self.rng.randrange(n), -math.log(n), 0.5, math.log(n)
                elif self.vector:
                    a, lp, v, ent = act[j], logps[j], vals[j], ents[j]
                else:
                    p = probs[j, :n]
                    a = int(acts[j])
                    lp = float(torch.log(p[a]))
                    nz = p[p > 0]
                    ent = float(-(nz * nz.log()).sum())
                    v = float(value[j])
                answers[i] = a
                if role.look and (good[j] if self.vector else bool(ok[j])):
                    p = probs[j, :n]
                    answers[i] = self.look.decide(m, p, v, role.mode, raw=a, then=lambda a, r=(G, m, role, pos, p, v, ent):
                                                  self._record(*r[:4], a, float(torch.log(r[4][a])), *r[5:]))
                    continue
                self._record(G, m, role, pos, a, lp, v, ent)
        self.c["infer_s"] += time.perf_counter() - t1
        self.c["decisions"] += sum(a is not None if self.look is None else self.look.has_index(a) for a in answers)
        return answers

    def _answers(self, groups: dict, more: dict | None = None):
        """The models' answers to every group, in the groups' order: (rows, real mask, logits, value), the last two fp32 on
        the CPU. one_read: every group is computed first, the GPU's before the CPU's, so that the GPU works while the CPU does,
        and all the GPU's answers come back in one copy. The sampling that follows sees the same numbers in the same order.
        more: {key: look-ahead rows}, which follow the group's own rows in the same pass and in its answers.
        A drop of GPU work computes everything that waited in the same read again (gpufault.Retry)."""
        more = more or {}

        def ask(key, rows):
            batch, mask = self._batch([r[4] for r in rows] + [r.pos for r in more.get(key, ())], key)
            if self.arrays:  # which decision each row is (5.12's one-pass counter); real rows only
                batch["_keys"] = [(G.g, m["s"], int(m["q"])) for (_i, m, G, _role, _pos) in rows] + [r.key for r in more.get(key, ())]
            with torch.inference_mode() if self.inference else torch.no_grad():
                out = self.models[key](batch, predict=False)
            nr = len(rows) + len(more.get(key, ()))
            return mask, out.logits.detach()[:nr, :mask.shape[1]].float(), out.value.detach()[:nr].float()

        def asked(key, rows):
            self.c["forward_passes"] += 1
            done = self.passes.setdefault(key, [0, 0])
            done[0] += 1
            done[1] += len(rows) + len(more.get(key, ()))

        gpu = {key for key in groups if self._gpu(self._device(key))}
        if not (self.one_read and gpu):
            for key, rows in groups.items():
                def one():
                    mask, logits, value = ask(key, rows)
                    return mask, logits.cpu(), value.cpu()

                got = self.retry.run(one, [self.models[key]])
                asked(key, rows)
                if key in gpu:
                    self.c["gpu_copies"] += 2
                    self.c["gpu_waits"] += 2
                yield (rows, *got)
            return
        rest = [key for key in groups if key not in gpu]

        def together():
            got = {key: ask(key, groups[key]) for key in groups if key in gpu}
            with torch.inference_mode() if self.inference else torch.no_grad():
                flat = torch.cat([x.reshape(-1) for _, logits, value in got.values() for x in (logits, value)])
            # with models on the CPU to ask too, the copy is only started here: that sends the GPU its work
            flat = flat.to("cpu", non_blocking=bool(rest))
            got.update({key: ask(key, groups[key]) for key in rest})
            if rest and self.device.type == "mps":
                torch.mps.synchronize()
            return got, flat

        got, flat = self.retry.run(together, [self.models[key] for key in groups if key in gpu])
        for key in groups:
            asked(key, groups[key])
        self.c["gpu_copies"] += 1
        self.c["gpu_waits"] += 1
        at = 0
        for key in got:
            if key in gpu:
                mask, logits, value = got[key]
                n, k = logits.numel(), value.shape[0]
                got[key] = mask, flat[at:at + n].view(logits.shape), flat[at + n:at + n + k]
                at += n + k
        for key, rows in groups.items():
            yield (rows, *got[key])

    def _look_groups(self, groups: dict, answers: list) -> dict:
        """The groups with one for every model the look-ahead has rows for; the prediction head's rows are answered."""
        from vespasian.league.model_api import predict

        def ask(key, *a):
            model = self.models[key]
            return self.retry.run(lambda: predict(model, self.enc, *a).float().cpu(), [model])

        self.look.predict(ask, answers)
        return {**{k: [] for k in self.look.groups()}, **groups}

    def _batch(self, positions, key="learner"):
        """Collates for inference. On the GPU the batch is padded (rows to a multiple of 32 with copies of
        the first row, option lists to multiples of 64 / 16, masked out) so few distinct shapes reach the
        MPS kernels; only the real rows and options are read back. -> (batch on model `key`'s device, real mask)."""
        batch = self.enc.collate(positions)
        dev = self._device(key)
        if self.arrays:  # Rust-frame positions: no Phase 2 padding (the Phase 5 model sets its own shapes)
            from vespasian.model5.layout import OPT_MASK
            mask = batch[OPT_MASK] if OPT_MASK in batch else batch.opt_mask
            if not self._gpu(dev):
                return batch.to(dev), mask
            from vespasian.model5 import inputs, net as net5
            from vespasian.model5.batch import Batch5
            if isinstance(batch, Batch5):
                if self.cpu_inputs and net5.MERGE_INPUTS and getattr(self.models.get(key), "reads_inputs", False):
                    # everything that depends on no weight, the packed index lists too
                    with torch.inference_mode() if self.inference else torch.no_grad():
                        batch = inputs.make_inputs(batch, dev)
                elif net5.packs(dev, len(positions)):
                    # the packed index lists, found on the CPU before the copy (no host sync in the forward pass)
                    batch.update(net5.plan_rows(batch, dev))
            if self.one_copy:
                batch, n = inputs.one_copy(batch, dev)
                self.c["gpu_copies"] += n
            else:
                n = sum(torch.is_tensor(v) for v in batch.values())
                self.c["gpu_copies"] += n
                self.c["gpu_waits"] += n
                batch = batch.to(dev)
            return batch, mask
        mask = batch.opt_mask
        if self._gpu(dev):
            from vespasian.selfplay.learner import pad_batch
            B = len(positions)
            extra = (-B) % PAD_ROWS
            if extra:
                batch = self.enc.collate(list(positions) + [positions[0]] * extra)
            batch = pad_batch(batch)
        return batch.to(dev), mask

    def _record(self, G: _Game, m, role: SideRole, pos, a, lp, v, ent) -> None:
        self.sampling[role.tag].add(role.mode)
        if G.track:
            q = int(m["q"])
            if self.arrays:
                if pos is not None and hasattr(self.enc, "slim"):
                    G.lite[q] = _Lite(side=m["s"], rq=int(m["rq"]), n=int(pos.n), tk=pos.tk, block=pos.block,
                                      slim=self.enc.slim(pos))
                if role.train and pos is not None:
                    G.ent[q] = ent
            else:
                self._track(G, m)
                if role.train and pos is not None:
                    G.pos[q] = pos
                    G.ent[q] = ent
            G.program.builder.decide({k: m[k] for k in _SLIM if k in m})
            G.program.builder.act(G.g, q, a, lp, v)
        G.program.on_decision(G, m, role, a, lp, v)

    def _track(self, G: _Game, m) -> None:
        """Keeps full frames for the current round only; computes the opponent-prediction arrays for every
        pair of the two sides' frames of a round as soon as both are there."""
        rq = int(m["rq"])
        if rq > G.cur_rq:
            for old in [k for k in G.full if k < rq]:
                del G.full[old]
            G.cur_rq = rq
        same = G.full[rq]
        for f in same:
            if f["s"] == m["s"]:
                continue
            for me, op in ((m, f), (f, m)):
                if G.sides[me["s"]].train:
                    try:
                        G.opp[(int(me["q"]), int(op["q"]))] = self.enc.opp_part(me["obs"], me["opts"], op)
                    except EncodeError:
                        self.c["opp_encode_errors"] += 1
                        G.opp[(int(me["q"]), int(op["q"]))] = None
        same.append(m)


# ---------------------------------------------------------------------------------------------- programs
def _two_teams(rng, n):
    i, j = rng.sample(range(n), 2)
    return i, j


def _pair_of_teams(teams, rng):
    """Two packed teams for a game: drawn by index from a list (Phase 2), or the next two from a team source."""
    if callable(teams):
        got = list(teams(2))
        if len(got) != 2:
            raise RuntimeError(f"the team source gave {len(got)} teams, not 2")
        return got[0], got[1]
    ti, tj = _two_teams(rng, len(teams))
    return teams[ti], teams[tj]


class TrainProgram:
    prefix = "tr"

    def __init__(self, kind: str, teams, seed: int, lam: float, ring, snapshot_share: float = 0.0,
                 snapshots=None, wait=None, advice=None, quizzes=()):
        if kind not in ("selfplay", "vs_random"):
            raise ValueError(kind)
        self.kind = kind
        self.teams = teams
        self.rng = random.Random(subseed(seed, "train-games", kind))
        self.lam = float(lam)
        self.ring = ring
        self.share = float(snapshot_share)
        self.snapshots = snapshots
        self.wait = wait
        self.advice = advice        # look-ahead in training: vespasian.lookahead.advice.Advice
        self.quizzes = tuple(quizzes or ())     # side quizzes (docs/side-quizzes.md); none: nothing of them is loaded
        if self.quizzes:
            from vespasian.model5 import quiz
            self.quizzes = quiz.check(self.quizzes)
        self.builder = TrajectoryBuilder(labels=True)
        self.active = True
        self.collect = True
        self.record_games = False   # Phase 5 checks (5.8a): every game spec asks for its replay record
        self.audit = None           # Phase 5 checks: a list -> (game, side, labels) of every record written, in order
        self.in_flight: set[str] = set()
        self.i = 0
        self.c = {"games": 0, "snapshot_games": 0, "selfplay_games": 0, "bot_games": 0, "discarded": 0,
                  "not_collected": 0, "tainted": 0, "trajectories": 0, "decisions_written": 0, "draws": 0,
                  "bytes_written": 0}
        self.p1_scores: list[float] = []      # learner-vs-learner games: p1's result (2.7c)
        self.learner_scores: list[float] = []  # vs snapshot / vs random: the learner's result

    def _is_snapshot_game(self) -> bool:
        i = self.i
        return math.floor((i + 1) * self.share + 1e-12) > math.floor(i * self.share + 1e-12)

    def next_game(self):
        if not self.active:
            return None
        team_p1, team_p2 = _pair_of_teams(self.teams, self.rng)
        seed = self.rng.getrandbits(32)
        learner_seat = self.rng.choice(("p1", "p2"))
        other = "p2" if learner_seat == "p1" else "p1"
        L = SideRole("learner", mode_for("learner", "train"), "learner_train", train=True,
                     look=self.advice.cfg if self.advice else None)
        if self.kind == "vs_random":
            players = {learner_seat: "py", other: "random"}
            sides = {learner_seat: L}
            meta = {"type": "bot", "learner": learner_seat}
            self.c["bot_games"] += 1
        elif self.snapshots is not None and self.share > 0 and self._is_snapshot_game():
            k = self.snapshots.pick()
            players = {"p1": "py", "p2": "py"}
            sides = {learner_seat: L, other: SideRole(f"snap:{k}", mode_for("snapshot", "train"), "snapshot")}
            meta = {"type": "snapshot", "learner": learner_seat, "snapshot": k}
            self.c["snapshot_games"] += 1
        else:
            players = {"p1": "py", "p2": "py"}
            sides = {"p1": L, "p2": L}
            meta = {"type": "selfplay"}
            self.c["selfplay_games"] += 1
        self.i += 1
        meta["purpose"] = "train"
        spec = {"seed": seed, "teams": {"p1": team_p1, "p2": team_p2}, "players": players,
                "botSeeds": {"p1": self.rng.getrandbits(32), "p2": self.rng.getrandbits(32)}, "shuffle": True}
        if self.record_games:
            spec["record"] = True
        return spec, sides, meta, True

    def on_issue(self, G: _Game) -> None:
        roles = {s: ("learner" if r.train else "snapshot") for s, r in G.sides.items()}
        self.builder.begin(G.g, roles)
        self.in_flight.add(G.g)

    def on_decision(self, G, m, role, a, lp, v) -> None:
        pass

    def on_end(self, G: _Game, msg) -> None:
        self.in_flight.discard(G.g)
        targets = self.advice.take(G.g) if self.advice else {}
        trajs = self.builder.end(msg)
        if msg.get("reason") not in FINISH_REASONS or msg.get("result") is None:
            self.c["discarded"] += 1
            return
        self.c["games"] += 1
        res = msg["result"]
        if res.get("draw"):
            self.c["draws"] += 1
        if G.meta["type"] == "selfplay":
            self.p1_scores.append(reward_for(res, "p1"))
        else:
            self.learner_scores.append(reward_for(res, G.meta["learner"]))
        if G.tainted:
            self.c["tainted"] += 1
            return
        if not self.collect:
            self.c["not_collected"] += 1
            return
        if G.arrays:
            return self._write_arrays(G, trajs, targets, res)
        if self.quizzes:
            raise RuntimeError("the side quizzes need the Rust-encoded frames (vespasian.model5.frames.Frames5)")
        from vespasian.train.ppo import gae
        out = []
        for t in trajs:
            if not t.steps:
                continue
            positions, labels = [], []
            for s in t.steps:
                p = G.pos[s.q]
                lab = s.opp_label
                if s.opp_q is not None:
                    part = G.opp.get((s.q, s.opp_q), "missing")
                    if part == "missing":
                        raise RuntimeError(f"game {G.g}: no opponent arrays for q {s.q} / opp q {s.opp_q}")
                    if part is None:   # the opponent's options could not be encoded: game not used
                        self.c["tainted"] += 1
                        return
                    p = dataclasses.replace(p, osopt=part[0], oopt_ix=part[1], opv=part[2])
                    if not 0 <= lab < part[1].shape[0]:
                        raise RuntimeError(f"game {G.g}: label {lab} outside the opponent's options")
                positions.append(p)
                labels.append(lab)
            values = [s.value for s in t.steps]
            adv, ret = gae(values, t.reward, self.lam)
            out.append((positions, [s.action for s in t.steps], [s.logp for s in t.steps], values,
                        adv.tolist(), ret.tolist(), labels, [G.ent[s.q] for s in t.steps]))
        for o in out:
            payload = pack_samples(*o)
            self.ring.put(payload, len(o[0]), wait=self.wait or (lambda: None))
            self.c["trajectories"] += 1
            self.c["decisions_written"] += len(o[0])
            self.c["bytes_written"] += len(payload)


    def _write_arrays(self, G: _Game, trajs, targets: dict | None = None, result: dict | None = None) -> None:
        """Phase 5: one pack5 record per trajectory from the game's kept Rust frames (see the module docstring)."""
        from vespasian.train.ppo import gae
        enc = G.enc
        if not (hasattr(enc, "opp_from") and hasattr(enc, "pack")):
            raise RuntimeError("training on Rust frames needs the Phase 5 arrays encoder (vespasian.model5.frames."
                               "Frames5): it builds the opponent-prediction arrays and the ring records")
        out = []
        for t in trajs:
            if not t.steps:
                continue
            made, extra = None, {}
            if self.quizzes:
                from vespasian.model5 import quiz
                extra = {"quiz": quiz.labels(self.quizzes, G.lite, t.steps, t.side, result)}
            if hasattr(enc, "record") and not targets:      # (a record with look-ahead targets takes the steps below)
                made = enc.record(G.lite, t.steps, t.reward, self.lam, G.ent, **extra)
            if made is not None:
                labels, payload = made
                if self.audit is not None:
                    self.audit.append((G.g, t.side, labels))
                out.append((len(labels), payload))
                continue
            blocks, ns, opp, labels = [], [], [], []
            for s in t.steps:
                me = G.lite.get(s.q)
                if me is None:
                    raise RuntimeError(f"game {G.g}: no kept frame for the learner's q {s.q}")
                blocks.append(me.block)
                ns.append(me.n)
                if s.opp_q is None:
                    opp.append(None)
                    labels.append(-1)
                    continue
                op = G.lite.get(s.opp_q)
                if op is None:
                    raise RuntimeError(f"game {G.g}: no kept frame for the opponent's q {s.opp_q}")
                if op.rq != s.rq or op.side == me.side:
                    raise RuntimeError(f"game {G.g}: opponent frame q {s.opp_q} is not the other side's of round "
                                       f"{s.rq}")
                opp.append(enc.opp_from(op.slim, op.tk, me.tk, op.n))   # OppMapError stops the run
                labels.append(int(s.opp_label))
            values = [s.value for s in t.steps]
            adv, ret = gae(values, t.reward, self.lam)
            if self.audit is not None:
                self.audit.append((G.g, t.side, list(labels)))
            out.append((len(blocks), enc.pack(blocks, ns, opp, [s.action for s in t.steps], [s.logp for s in t.steps],
                                             values, adv.tolist(), ret.tolist(), labels,
                                             [G.ent[s.q] for s in t.steps],
                                             **({"la": [targets.get(s.q) for s in t.steps]} if targets else {}), **extra)))
        for n, payload in out:
            self.ring.put(payload, n, wait=self.wait or (lambda: None))
            self.c["trajectories"] += 1
            self.c["decisions_written"] += n
            self.c["bytes_written"] += len(payload)


class MatchProgram:
    """Plays the games of one or more team-swapped schedules. Each entry of `plan` is (label, schedule, a, b)
    with a = SideRole of side A and b = a bot name or a SideRole. Games of all entries are interleaved."""
    prefix = "ev"

    def __init__(self, plan, teams, max_replays: int = 3):
        self.teams = teams
        self.queue = []
        for label, sched, a, b in plan:
            for game in sched:
                self.queue.append((label, game, a, b))
        self.queue.reverse()
        self.scores: dict[str, list] = defaultdict(list)
        self.in_flight: set[str] = set()
        self.replays = 0
        self.max_replays = max_replays
        self.replay_of: dict[int, int] = {}
        self.c = {"games": 0, "discarded": 0, "tainted": 0}

    def done(self) -> bool:
        return not self.queue and not self.in_flight

    def next_game(self):
        if not self.queue:
            return None
        label, game, a, b = self.queue.pop()
        sa, sb = game["seat_of"]["A"], game["seat_of"]["B"]
        pick = self.teams if callable(self.teams) else self.teams.__getitem__
        teams = {sa: pick(game["team_of"]["A"]), sb: pick(game["team_of"]["B"])}
        players = {sa: "py", sb: "py" if isinstance(b, SideRole) else b}
        sides = {sa: a}
        if isinstance(b, SideRole):
            sides[sb] = b
        bs = game["battle_seed"]
        spec = {"seed": bs, "teams": teams, "players": players,
                "botSeeds": {"p1": subseed(bs, "bot", "p1"), "p2": subseed(bs, "bot", "p2")}, "shuffle": True}
        meta = {"purpose": "eval", "label": label, "game": game, "a": a, "b": b, "A": sa}
        return spec, sides, meta, False

    def on_issue(self, G):
        self.in_flight.add(G.g)

    def on_decision(self, G, m, role, a, lp, v):
        pass

    def on_end(self, G, msg):
        self.in_flight.discard(G.g)
        meta = G.meta
        if msg.get("reason") not in FINISH_REASONS or msg.get("result") is None:
            self.c["discarded"] += 1
            key = id(meta["game"])
            self.replay_of[key] = self.replay_of.get(key, 0) + 1
            if self.replay_of[key] > self.max_replays:
                raise RuntimeError(f"evaluation game {meta['game']} discarded {self.replay_of[key]} times")
            self.replays += 1
            self.queue.append((meta["label"], meta["game"], meta["a"], meta["b"]))
            return
        if G.tainted:
            self.c["tainted"] += 1
        self.c["games"] += 1
        self.scores[meta["label"]].append(reward_for(msg["result"], meta["A"]))


class HoldoutProgram:
    """2.6: the model `key` plays itself (both seats trimmed) in fresh games until at least n_positions
    non-forced positions of finished games are collected."""
    prefix = "ho"

    def __init__(self, key: str, n_positions: int, teams, seed: int):
        self.key = key
        self.n = int(n_positions)
        self.teams = teams
        self.rng = random.Random(subseed(seed, "holdout"))
        self.pred: list[float] = []
        self.outcome: list[float] = []
        self.in_flight: set[str] = set()
        self.c = {"games": 0, "discarded": 0, "tainted": 0}

    def done(self) -> bool:
        return len(self.pred) >= self.n and not self.in_flight

    def next_game(self):
        if len(self.pred) >= self.n:
            return None
        team_p1, team_p2 = _pair_of_teams(self.teams, self.rng)
        role = SideRole(self.key, mode_for("learner", "eval"), "eval")
        spec = {"seed": self.rng.getrandbits(32), "teams": {"p1": team_p1, "p2": team_p2},
                "players": {"p1": "py", "p2": "py"}, "botSeeds": {"p1": 0, "p2": 0}, "shuffle": True}
        return spec, {"p1": role, "p2": role}, {"purpose": "eval"}, False

    def on_issue(self, G):
        self.in_flight.add(G.g)

    def on_decision(self, G, m, role, a, lp, v):
        G.values.append((m["s"], v))

    def on_end(self, G, msg):
        self.in_flight.discard(G.g)
        if msg.get("reason") not in FINISH_REASONS or msg.get("result") is None:
            self.c["discarded"] += 1
            return
        if G.tainted:
            self.c["tainted"] += 1
            return
        self.c["games"] += 1
        for side, v in G.values:
            self.pred.append(min(1.0, max(0.0, float(v))))
            self.outcome.append(reward_for(msg["result"], side))


__all__ = ["Actor", "SideRole", "TrainProgram", "MatchProgram", "HoldoutProgram", "subseed", "SAMPLING_TAGS"]
