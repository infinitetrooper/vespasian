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
mix. Opponent-prediction arrays and packing positions for the learner are Phase 2-only here; with arrays the
opponent's frames are kept for the round but no opponent arrays are built, and TrainProgram refuses to write
Rust-frame positions to the ring until the Phase 5 learner defines their packing.

The model acts on encode(obs, opts, opp=None): the opponent's options are never an input when acting (2.9b).
For training games the opponent-prediction arrays are added afterwards from the opponent's decide frame of
the same round (Encoder.opp_part), and full frames are dropped once their round is over, so memory stays
small. Every model output is checked for NaN or infinity (2.7a); a bad row is answered uniformly at random,
counted, and its game is not trained on.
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
from vespasian.selfplay.learner import pack_samples
from vespasian.selfplay.trajectory import FINISH_REASONS, TrajectoryBuilder, reward_for

SAMPLING_TAGS = ("learner_train", "snapshot", "eval", "top_choice")
_SLIM = ("t", "g", "s", "q", "rq", "kind", "actions", "n")
PAD_ROWS = 32


@dataclasses.dataclass
class SideRole:
    model: str            # "learner" or "snap:<id>" / any key of actor.models
    mode: str             # 'train' | 'trimmed' | 'top'
    tag: str              # SAMPLING_TAGS entry
    train: bool = False   # this side's decisions are training data (the learner in a training game)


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


def n_options(m) -> int:
    """The number of legal options of a decide frame: n (Rust frames) or the length of its legal list."""
    return int(m["n"]) if "n" in m else len(m["actions"])


def subseed(seed: int, *names) -> int:
    import hashlib
    h = hashlib.sha256(("|".join([str(int(seed))] + [str(n) for n in names])).encode()).digest()
    return int.from_bytes(h[:4], "little")


class Actor:
    def __init__(self, encoder, device, seed: int):
        self.enc = encoder
        self.arrays = bool(getattr(encoder, "arrays", False))  # reads Rust-encoded frames (vespasian.rsenc.frames)
        self.device = torch.device(device)
        self.gen = torch.Generator().manual_seed(subseed(seed, "actor-sampling"))
        self.rng = random.Random(subseed(seed, "actor-fallback"))
        self.models: dict = {}
        self.games: dict[str, _Game] = {}
        self.program = None
        self.sampling = {t: set() for t in SAMPLING_TAGS}
        self.c = {"decisions": 0, "forward_passes": 0, "rows_nonfinite": 0, "encode_errors": 0,
                  "opp_encode_errors": 0, "games_issued": 0, "games_ended": 0, "infer_s": 0.0, "encode_s": 0.0}
        self._n = 0

    # ---- models
    def set_model(self, key: str, model) -> None:
        model.eval()
        self.models[key] = model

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
        G = _Game(g=g, program=self.program, sides=sides, meta=meta, track=track, arrays=self.arrays)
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
        self.c["games_ended"] += 1
        G.program.on_end(G, msg)

    # ---- batch policy
    def __call__(self, msgs):
        answers = [0] * len(msgs)
        groups: dict[str, list] = defaultdict(list)
        t0 = time.perf_counter()
        for i, m in enumerate(msgs):
            G = self.games[str(m["g"])]
            role = G.sides[m["s"]]
            if ("enc" in m) != self.arrays:
                raise RuntimeError(f"game {m['g']}: a {'Rust-encoded' if 'enc' in m else 'observation'} decide frame "
                                   f"reached an actor whose encoder reads {'arrays' if self.arrays else 'observations'}")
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
        for key, rows in groups.items():
            model = self.models[key]
            batch, mask = self._batch([r[4] for r in rows])
            with torch.no_grad():
                out = model(batch, predict=False)
            self.c["forward_passes"] += 1
            nr = len(rows)
            logits = out.logits.detach()[:nr, :mask.shape[1]].float().cpu()
            value = out.value.detach()[:nr].float().cpu()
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
            for j, (i, m, G, role, pos) in enumerate(rows):
                n = n_options(m)
                if not bool(ok[j]):
                    self.c["rows_nonfinite"] += 1
                    G.tainted += 1
                    a, lp, v, ent = self.rng.randrange(n), -math.log(n), 0.5, math.log(n)
                else:
                    p = probs[j, :n]
                    a = int(acts[j])
                    lp = float(torch.log(p[a]))
                    nz = p[p > 0]
                    ent = float(-(nz * nz.log()).sum())
                    v = float(value[j])
                answers[i] = a
                self._record(G, m, role, pos, a, lp, v, ent)
        self.c["infer_s"] += time.perf_counter() - t1
        self.c["decisions"] += len(msgs)
        return answers

    def _batch(self, positions):
        """Collates for inference. On the GPU the batch is padded (rows to a multiple of 32 with copies of
        the first row, option lists to multiples of 64 / 16, masked out) so few distinct shapes reach the
        MPS kernels; only the real rows and options are read back. -> (batch on the device, real mask)."""
        batch = self.enc.collate(positions)
        mask = batch.opt_mask
        if self.arrays:  # Rust-frame positions: no Phase 2 padding (the Phase 5 model sets its own shapes)
            return batch.to(self.device), mask
        if self.device.type != "cpu":
            from vespasian.selfplay.learner import pad_batch
            B = len(positions)
            extra = (-B) % PAD_ROWS
            if extra:
                batch = self.enc.collate(list(positions) + [positions[0]] * extra)
            batch = pad_batch(batch)
        return batch.to(self.device), mask

    def _record(self, G: _Game, m, role: SideRole, pos, a, lp, v, ent) -> None:
        self.sampling[role.tag].add(role.mode)
        if G.track:
            self._track(G, m)
            q = int(m["q"])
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
        if self.arrays:  # no opponent arrays from Rust frames yet (Phase 5's learner defines them)
            same.append(m)
            return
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


class TrainProgram:
    prefix = "tr"

    def __init__(self, kind: str, teams, seed: int, lam: float, ring, snapshot_share: float = 0.0,
                 snapshots=None, wait=None):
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
        self.builder = TrajectoryBuilder(labels=True)
        self.active = True
        self.collect = True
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
        ti, tj = _two_teams(self.rng, len(self.teams))
        seed = self.rng.getrandbits(32)
        learner_seat = self.rng.choice(("p1", "p2"))
        other = "p2" if learner_seat == "p1" else "p1"
        L = SideRole("learner", mode_for("learner", "train"), "learner_train", train=True)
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
        spec = {"seed": seed, "teams": {"p1": self.teams[ti], "p2": self.teams[tj]}, "players": players,
                "botSeeds": {"p1": self.rng.getrandbits(32), "p2": self.rng.getrandbits(32)}, "shuffle": True}
        return spec, sides, meta, True

    def on_issue(self, G: _Game) -> None:
        roles = {s: ("learner" if r.train else "snapshot") for s, r in G.sides.items()}
        self.builder.begin(G.g, roles)
        self.in_flight.add(G.g)

    def on_decision(self, G, m, role, a, lp, v) -> None:
        pass

    def on_end(self, G: _Game, msg) -> None:
        self.in_flight.discard(G.g)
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
            raise NotImplementedError("training on Rust-encoded positions: packing them (and the opponent arrays "
                                      "[C9]) for the learner is the Phase 5 learner's; build it before collecting")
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
        teams = {sa: self.teams[game["team_of"]["A"]], sb: self.teams[game["team_of"]["B"]]}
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
        ti, tj = _two_teams(self.rng, len(self.teams))
        role = SideRole(self.key, mode_for("learner", "eval"), "eval")
        spec = {"seed": self.rng.getrandbits(32), "teams": {"p1": self.teams[ti], "p2": self.teams[tj]},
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
