"""From game frames to training data: rewards [C2], opponent labels [C9], and real positions for the checks.

Frames are those of the worker's 'match' mode (engine/src/worker.js; tests/phase2/test_trajectory.py). In encoder
mode (Phase 4, check 4.28d) a decide frame has n and the wire block instead of obs, opts and actions, and every trace
entry of a choice Python answered carries a (the index sent): answers are then checked against a, and a label is the
opponent's a.
  decide {t, w, g, s, q, f, kind, rq, obs, opts, actions, request}  a Python side owes a choice with more than
         one option; rq = the decision round (both sides' requests made together share one)
  end    {t, w, g, reason, result {winner, draw, turns}, decisions, trace: [{s, rq, choice, outcome, forced, q}],
          record?}   trace = every choice either side sent, in order; q only for choices Python answered

    reward_for(result, side) -> 1.0 win, 0.0 loss, 0.5 draw (an engine tie or the 150-turn cap) [C2]
    TrajectoryBuilder(labels=True)
        .begin(g, roles)                  roles {"p1": "learner" | "snapshot", "p2": ...} (bot sides not given)
        .decide(msg)                      every decide frame of the game (both Python sides)
        .act(g, q, action, logp, value)   what Python answered for decide q
        .end(msg) -> [Trajectory]         one per learner side of a finished game; [] for a discarded game
        .stats                            {"games", "discarded", "steps", "labelled"}
    Trajectory(game, side, reward, steps, reason);  Step(q, rq, action, logp, value, opp_label, opp_q, kind,
        frame, opp_frame): frame is the step's decide frame, opp_frame the opponent's decide frame the label
        indexes into (None when there is no label).

Rules:
  - Only the learner's decisions whose choice was accepted become steps (a refused one changed nothing in the
    game [C1]; the choice made from the updated list is a step of its own). Forced (single-option)
    decisions never reach Python and are not steps (agreed default).
  - The label is the opponent's accepted choice at the same round, as an index into the options list of the
    opponent's decide frame it was chosen from (opp_q); -1 when the opponent had no choice that round or a
    single option (answered in the worker, so no frame), and for bot opponents. labels=False gives the same
    steps and rewards with every label -1: the prediction changes neither the reward nor the training
    games (2.9e).
  - A discarded game (crash, hang, lost reply) is dropped whole. Only learner seats produce trajectories:
    against a frozen snapshot only the learner's seat is trained on (agreed default).
  - Every accepted Python choice must have its decide frame and answer, and the answer must name the choice
    the trace shows; anything else raises TrajectoryError (never silently mislabelled).

Real positions (games between two uniformly random players on the 8 fixed teams through the match-mode
bridge, both seats Python, teams and moves shuffled per game) for the formal checks:
    collect_positions(n, seed, labelled_only=False, distinct=False) -> list of rows      (2.2c-e, 2.9b)
    fit_examples(n=512, seed) -> (EncodedBatch, targets, rows)                            (2.1a-c)
    label_check(n_decisions=1000, seed) -> result                                         (2.9a)
    labels_off_check(n_games, seed) -> result                                             (2.9e, real games)
A row is {g, side, q, rq, kind, obs, opts, actions, action, reward, opp, opp_label, opp_q}, with opp the
opponent's decide frame (or None), ready for Encoder.encode(row["obs"], row["opts"], row["opp"]).
"""
from __future__ import annotations

import json
import math
import random
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parents[2]
RQCHOICES = ROOT / "engine" / "src" / "harness" / "rqchoices.js"
DISCARD_REASONS = ("crash", "hang", "lost")
FINISH_REASONS = ("win", "tie", "turncap")
SIDES = ("p1", "p2")
ROLES = ("learner", "snapshot")


class TrajectoryError(RuntimeError):
    """Frames, answers and trace of a game that don't fit together."""


def reward_for(result: dict, side: str) -> float:
    """Win 1, loss 0, draw 0.5 (an engine tie or the 150-turn cap) [C2]."""
    if side not in SIDES:
        raise ValueError(f"unknown side {side!r}")
    if result.get("draw"):
        return 0.5
    winner = result.get("winner")
    if winner == side:
        return 1.0
    if winner in SIDES:
        return 0.0
    raise ValueError(f"a result with neither a winner nor a draw: {result!r}")


@dataclass
class Step:
    q: int
    rq: int
    action: int
    logp: float
    value: float
    opp_label: int = -1
    opp_q: Optional[int] = None
    kind: str = ""
    frame: Optional[dict] = field(default=None, repr=False)
    opp_frame: Optional[dict] = field(default=None, repr=False)


@dataclass
class Trajectory:
    game: str
    side: str
    reward: float
    steps: list
    reason: str = ""


@dataclass
class _Game:
    roles: dict
    frames: dict = field(default_factory=dict)   # q -> decide frame
    acts: dict = field(default_factory=dict)     # q -> (action, logp, value)


class TrajectoryBuilder:
    def __init__(self, labels: bool = True):
        self.labels = bool(labels)
        self._games: dict[str, _Game] = {}
        self.stats = {"games": 0, "discarded": 0, "steps": 0, "labelled": 0}

    def begin(self, g, roles: dict) -> None:
        g = str(g)
        for s, r in roles.items():
            if s not in SIDES or r not in ROLES:
                raise ValueError(f"bad role {s!r}: {r!r}")
        self._games[g] = _Game(roles=dict(roles))

    def decide(self, msg: dict) -> None:
        st = self._games.get(str(msg["g"]))
        if st is None:
            raise TrajectoryError(f"decide frame for game {msg['g']} that was never begun")
        st.frames[int(msg["q"])] = msg

    def act(self, g, q: int, action: int, logp: float, value: float) -> None:
        st = self._games.get(str(g))
        if st is None:
            raise TrajectoryError(f"answer for game {g} that was never begun")
        st.acts[int(q)] = (int(action), float(logp), float(value))

    def open_games(self) -> int:
        return len(self._games)

    def drop(self, g) -> None:
        """Forget a game that will never end (for example when its server is stopped)."""
        self._games.pop(str(g), None)

    def end(self, msg: dict) -> list:
        g = str(msg["g"])
        st = self._games.pop(g, None)
        reason = msg.get("reason")
        result = msg.get("result")
        if reason in DISCARD_REASONS or result is None:
            self.stats["discarded"] += 1
            return []
        if reason not in FINISH_REASONS:
            raise TrajectoryError(f"game {g}: unknown end reason {reason!r}")
        if st is None:
            raise TrajectoryError(f"end frame for game {g} that was never begun")
        self.stats["games"] += 1
        trace = msg.get("trace") or []
        accepted = {}
        for e in trace:
            if e.get("outcome") != "accepted":
                continue
            key = (e["s"], int(e["rq"]))
            if key in accepted:
                raise TrajectoryError(f"game {g}: two accepted choices for {key}")
            accepted[key] = e
        out = []
        for side in SIDES:
            if st.roles.get(side) != "learner":
                continue
            foe = "p2" if side == "p1" else "p1"
            steps = []
            for e in trace:
                if e["s"] != side or e.get("outcome") != "accepted" or e.get("q") is None:
                    continue
                q = int(e["q"])
                frame, act = st.frames.get(q), st.acts.get(q)
                if frame is None or act is None:
                    raise TrajectoryError(f"game {g}: accepted choice q {q} has no decide frame or no answer")
                action, logp, value = act
                if "actions" in frame:
                    named = 0 <= action < len(frame["actions"]) and frame["actions"][action] == e["choice"]
                else:  # a Rust-encoded frame: no legal list; the trace carries the index Python sent
                    named = 0 <= action < int(frame["n"]) and e.get("a") == action
                if not named:
                    raise TrajectoryError(f"game {g}: answer {action} to q {q} is not the traced choice "
                                          f"{e['choice']!r}")
                rq = int(e["rq"])
                if int(frame["rq"]) != rq or frame["s"] != side:
                    raise TrajectoryError(f"game {g}: q {q} frame (side {frame['s']}, round {frame['rq']}) "
                                          f"does not match its trace entry ({side}, {rq})")
                step = Step(q=q, rq=rq, action=action, logp=logp, value=value, kind=frame.get("kind", ""),
                            frame=frame)
                if self.labels:
                    o = accepted.get((foe, rq))
                    if o is not None and o.get("q") is not None:
                        oq = int(o["q"])
                        of = st.frames.get(oq)
                        if of is None:
                            raise TrajectoryError(f"game {g}: the opponent's accepted q {oq} has no decide frame")
                        if of["s"] != foe or int(of["rq"]) != rq:
                            raise TrajectoryError(f"game {g}: opponent frame q {oq} is not ({foe}, round {rq})")
                        if "actions" in of:
                            try:
                                label = of["actions"].index(o["choice"])
                            except ValueError:
                                raise TrajectoryError(f"game {g}: the opponent's choice {o['choice']!r} is not in "
                                                      f"its frame q {oq}") from None
                        else:  # Rust-encoded: the index Python sent for the opponent's decision
                            label = o.get("a")
                            if not isinstance(label, int) or not 0 <= label < int(of["n"]):
                                raise TrajectoryError(f"game {g}: the opponent's traced answer {label!r} is not an "
                                                      f"option of its frame q {oq}")
                        step.opp_label, step.opp_q, step.opp_frame = label, oq, of
                steps.append(step)
            self.stats["steps"] += len(steps)
            self.stats["labelled"] += sum(1 for s in steps if s.opp_label >= 0)
            out.append(Trajectory(game=g, side=side, reward=reward_for(result, side), steps=steps,
                                  reason=reason))
        return out


def rows_of(traj: Trajectory) -> list[dict]:
    """A trajectory's steps as position rows (see the module docstring)."""
    out = []
    for s in traj.steps:
        f = s.frame
        out.append({"g": traj.game, "side": traj.side, "q": s.q, "rq": s.rq, "kind": s.kind, "obs": f["obs"],
                    "opts": f["opts"], "actions": f["actions"], "action": s.action, "reward": traj.reward,
                    "opp": s.opp_frame, "opp_label": s.opp_label, "opp_q": s.opp_q})
    return out


def encode_trajectory(encoder, traj: Trajectory) -> list:
    """Encoded positions of a trajectory's steps (opponent options included where there is a label)."""
    return [encoder.encode(s.frame["obs"], s.frame["opts"], s.opp_frame) for s in traj.steps]


# ---------------------------------------------------------------------------------------- real positions
class RandomSelfPlay:
    """Scheduler and batch policy for games between two uniformly random Python players on the fixed teams
    (two different teams per game, seats drawn at random, team and move order shuffled per game). Every
    finished or discarded game is fed to each builder; `on_game(end_msg, {builder index: trajectories})` is
    called for each, and `want_more()` is asked before each new game."""

    def __init__(self, teams, seed: int, builders, on_game, want_more, record: bool = False):
        if len(teams) < 2:
            raise ValueError("need at least two teams")
        self.teams = list(teams)
        self.sched = random.Random(int(seed))
        self.pick = random.Random(int(seed) ^ 0x5BD1E995)
        self.builders = list(builders)
        self.on_game, self.want_more, self.record = on_game, want_more, record
        self.issued = 0
        self.open: set[str] = set()
        self.ended = 0

    # scheduler
    def next_game(self, worker):
        if not self.want_more():
            return None
        i, j = self.sched.sample(range(len(self.teams)), 2)
        g = f"rp{self.issued}"
        self.issued += 1
        spec = {"g": g, "seed": self.sched.getrandbits(32), "teams": {"p1": self.teams[i], "p2": self.teams[j]},
                "players": {"p1": "py", "p2": "py"}, "botSeeds": {"p1": 0, "p2": 0}, "shuffle": True}
        if self.record:
            spec["record"] = True
        for b in self.builders:
            b.begin(g, {"p1": "learner", "p2": "learner"})
        self.open.add(g)
        return spec

    def on_begin(self, msg):
        pass

    def on_end(self, msg):
        g = str(msg["g"])
        self.open.discard(g)
        self.ended += 1
        trajs = {k: b.end(msg) for k, b in enumerate(self.builders)}
        self.on_game(msg, trajs)

    # batch policy
    def __call__(self, msgs):
        out = []
        for m in msgs:
            n = len(m["actions"])
            a = self.pick.randrange(n)
            for b in self.builders:
                b.decide(m)
                b.act(m["g"], m["q"], a, -math.log(n), 0.5)
            out.append(a)
        return out


def play_random_games(seed: int, enough, *, builders=None, record: bool = False, games_per_worker: int = 4,
                      timeout_s: float = 3600.0, teams=None):
    """Plays random-vs-random games through the match-mode bridge (all frozen settings: 8 workers, TCP
    loopback) until enough(games) is true, where games is the list of {"end": end frame, "trajs": {k:
    trajectories}} of the games ended so far (discarded ones included). No new game starts once enough() is
    true; games still running then are left unfinished and ignored. Returns (games, builders)."""
    from vespasian.bridge.server import BridgeServer
    from vespasian.config import run_config

    if teams is None:
        from vespasian.thin.teams import load_fixed_teams
        teams = [t["packed"] for t in load_fixed_teams()]
    builders = builders if builders is not None else [TrajectoryBuilder(labels=True)]
    games: list[dict] = []
    state = {"done": False}

    def on_game(msg, trajs):
        games.append({"end": msg, "trajs": trajs})
        if not state["done"] and enough(games):
            state["done"] = True

    rp = RandomSelfPlay(teams, seed, builders, on_game, want_more=lambda: not state["done"], record=record)
    srv = BridgeServer(run_config(seed=int(seed)), mode="match", batch_policy=rp, scheduler=rp,
                       games_per_worker=games_per_worker)
    with srv:
        srv.wait_ready()
        srv.go()
        srv.run_until(lambda: state["done"], timeout_s=timeout_s)
    for g in list(rp.open):
        for b in builders:
            b.drop(g)
    return games, builders


def collect_positions(n: int, seed: int, *, labelled_only: bool = False, distinct: bool = False, encoder=None,
                      timeout_s: float = 3600.0) -> list[dict]:
    """n real non-forced positions (rows, see the module docstring) from random-vs-random games, in the order
    their games ended. labelled_only: only positions whose opponent had a choice with more than one option
    that round. distinct: no two positions are the same input to the model (Position.key(): the same
    whatever the order of Pokémon, moves and options); later duplicates are dropped and counted in
    the encoder's counts["duplicates"]."""
    if n < 1:
        raise ValueError("n must be at least 1")
    if distinct and encoder is None:
        from vespasian.model.encoder import Encoder
        encoder = Encoder()
    rows: list[dict] = []
    seen: set[str] = set()
    dup = [0]

    def enough(games):
        for t in games[-1]["trajs"][0]:
            for r in rows_of(t):
                if labelled_only and r["opp_label"] < 0:
                    continue
                if distinct:
                    k = encoder.encode(r["obs"], r["opts"], None).key()
                    if k in seen:
                        dup[0] += 1
                        continue
                    seen.add(k)
                rows.append(r)
        return len(rows) >= n

    play_random_games(seed, enough, timeout_s=timeout_s)
    if encoder is not None:
        encoder.counts["duplicates"] = encoder.counts.get("duplicates", 0) + dup[0]
    return rows[:n]


def fit_examples(n: int = 512, seed: int = 0, encoder=None, timeout_s: float = 3600.0):
    """Check 2.1's examples (reading "Phase 2 2.1 examples"): n distinct non-forced positions with an opponent
    label, from random-vs-random games on the fixed teams. Targets: the action played, the side's result
    (1 / 0 / 0.5), the opponent's actual joint action. -> (EncodedBatch, targets, rows)."""
    import torch

    from vespasian.model.encoder import Encoder

    encoder = encoder or Encoder()
    rows = collect_positions(n, seed, labelled_only=True, distinct=True, encoder=encoder, timeout_s=timeout_s)
    batch = encoder.collate([encoder.encode(r["obs"], r["opts"], r["opp"]) for r in rows])
    targets = {"action": torch.tensor([r["action"] for r in rows], dtype=torch.long),
               "value": torch.tensor([r["reward"] for r in rows], dtype=torch.float32),
               "opp_label": torch.tensor([r["opp_label"] for r in rows], dtype=torch.long)}
    return batch, targets, rows


# ---------------------------------------------------------------------------------------- 2.9a and 2.9e
def replay_choices(records: list[dict]) -> dict:
    """{gameId: [{side, rq, choice, outcome, n}]} by replaying each Game record with Showdown
    (engine/src/harness/rqchoices.js, an independent source: it does not read the worker's trace)."""
    if not records:
        return {}
    payload = "".join(json.dumps(r) + "\n" for r in records)
    out = subprocess.run(["node", str(RQCHOICES)], cwd=ROOT, input=payload, capture_output=True, text=True,
                         timeout=1800)
    if out.returncode != 0:
        raise RuntimeError(f"rqchoices.js failed: {out.stderr.strip()}")
    res = {}
    for line in out.stdout.splitlines():
        if not line.strip():
            continue
        x = json.loads(line)
        if "error" in x:
            raise RuntimeError(f"rqchoices.js could not replay {x['gameId']}: {x['error']}")
        res[x["gameId"]] = x["choices"]
    return res


def check_labels(trajs: list, replayed: list[dict]) -> dict:
    """Compares one game's trajectories with the replay of its record. -> counts and up to 20 problems:
    labelled (steps with a label), label_ok (the label names exactly the opponent's accepted choice at that
    round, in the opponent frame of that side and round), unlabelled, unlabelled_ok (the opponent had no
    accepted choice that round, or its list had a single option), action_ok (the step's action is the
    side's own accepted choice at that round), steps, expected_steps (accepted choices made from more than
    one option, per learner side, in the replay)."""
    acc = {}
    for c in replayed:
        if c["outcome"] == "accepted":
            acc[(c["side"], int(c["rq"]))] = c
    r = {"steps": 0, "labelled": 0, "label_ok": 0, "unlabelled": 0, "unlabelled_ok": 0, "action_ok": 0,
         "expected_steps": 0, "problems": []}
    for t in trajs:
        foe = "p2" if t.side == "p1" else "p1"
        r["expected_steps"] += sum(1 for c in replayed if c["side"] == t.side and c["outcome"] == "accepted"
                                   and c["n"] > 1)
        for s in t.steps:
            r["steps"] += 1
            own = acc.get((t.side, s.rq))
            if own is not None and s.frame["actions"][s.action] == own["choice"]:
                r["action_ok"] += 1
            elif len(r["problems"]) < 20:
                r["problems"].append({"g": t.game, "side": t.side, "q": s.q, "rq": s.rq, "what": "action"})
            o = acc.get((foe, s.rq))
            if s.opp_label >= 0:
                r["labelled"] += 1
                f = s.opp_frame
                ok = (o is not None and f is not None and f["s"] == foe and int(f["rq"]) == s.rq
                      and 0 <= s.opp_label < len(f["actions"]) and f["actions"][s.opp_label] == o["choice"])
                if ok:
                    r["label_ok"] += 1
                elif len(r["problems"]) < 20:
                    r["problems"].append({"g": t.game, "side": t.side, "q": s.q, "rq": s.rq, "what": "label",
                                          "label": s.opp_label, "expected": o and o["choice"]})
            else:
                r["unlabelled"] += 1
                if o is None or o["n"] == 1:
                    r["unlabelled_ok"] += 1
                elif len(r["problems"]) < 20:
                    r["problems"].append({"g": t.game, "side": t.side, "q": s.q, "rq": s.rq, "what": "no label",
                                          "expected": o["choice"], "n": o["n"]})
    return r


def label_check(n_decisions: int = 1000, seed: int = 0, timeout_s: float = 3600.0) -> dict:
    """Check 2.9a: plays random-vs-random games (both seats learners, records on) until at least n_decisions
    labelled decisions are logged, replays every finished game's record with Showdown (rqchoices.js) and
    compares each logged decision with it (check_labels). Every game whose decisions are counted is checked
    whole. match_fraction = label_ok / labelled; the other fractions must be 1 as well for "all_ok"."""
    from vespasian.verify.thresholds2 import THRESHOLDS

    labelled = [0]

    def enough(games):
        labelled[0] += sum(s.opp_label >= 0 for t in games[-1]["trajs"][0] for s in t.steps)
        return labelled[0] >= n_decisions

    games, builders = play_random_games(seed, enough, record=True, timeout_s=timeout_s)
    finished = [x for x in games if x["end"].get("result") is not None and x["end"].get("reason") in FINISH_REASONS]
    records = [x["end"]["record"] for x in finished]
    by_id = replay_choices(records)
    tot = {"steps": 0, "labelled": 0, "label_ok": 0, "unlabelled": 0, "unlabelled_ok": 0, "action_ok": 0,
           "expected_steps": 0}
    problems = []
    for x in finished:
        g = x["end"]["g"]
        rec_id = x["end"]["record"]["gameId"]
        r = check_labels(x["trajs"][0], by_id[rec_id])
        for k in tot:
            tot[k] += r[k]
        problems += r["problems"][: max(0, 20 - len(problems))]
        if rec_id != g:
            problems.append({"g": g, "what": f"record gameId {rec_id}"})
    frac = (lambda a, b: a / b if b else 0.0)
    out = {
        **tot,
        "games": len(finished), "discarded": len(games) - len(finished),
        "match_fraction": frac(tot["label_ok"], tot["labelled"]),
        "unlabelled_ok_fraction": frac(tot["unlabelled_ok"], tot["unlabelled"]) if tot["unlabelled"] else 1.0,
        "action_ok_fraction": frac(tot["action_ok"], tot["steps"]),
        "steps_complete": tot["steps"] == tot["expected_steps"],
        "builder_stats": dict(builders[0].stats),
        "problems": problems,
        "seed": seed,
    }
    th = THRESHOLDS["2.9a"]
    out["all_ok"] = bool(tot["labelled"] >= th["decisions"] and out["match_fraction"] >= th["match_fraction"]
                         and out["unlabelled_ok_fraction"] == 1.0 and out["action_ok_fraction"] == 1.0
                         and out["steps_complete"] and not problems)
    return out


def _step_key(s: Step):
    return (s.q, s.rq, s.action, s.logp, s.value, s.kind)


def labels_off_check(n_games: int = 50, seed: int = 0, timeout_s: float = 3600.0) -> dict:
    """Check 2.9e on real games: the same frames and answers go to a builder with labels on and one with
    labels off; every game must give the same trajectories (sides, rewards, steps, actions, logp, value)
    and the labels-off builder must have no label at all. The games themselves are chosen by a policy that
    never sees a label (the prediction is computed only in the training loss)."""
    on, off = TrajectoryBuilder(labels=True), TrajectoryBuilder(labels=False)
    games, _ = play_random_games(seed, lambda gs: len(gs) >= n_games, builders=[on, off], timeout_s=timeout_s)
    same = differ = 0
    labels_off = 0
    for x in games:
        a, b = x["trajs"][0], x["trajs"][1]
        ka = [(t.side, t.reward, [_step_key(s) for s in t.steps]) for t in a]
        kb = [(t.side, t.reward, [_step_key(s) for s in t.steps]) for t in b]
        if ka == kb:
            same += 1
        else:
            differ += 1
        labels_off += sum(1 for t in b for s in t.steps if s.opp_label != -1 or s.opp_frame is not None)
    return {"games": len(games), "same": same, "differ": differ, "labels_with_labels_off": labels_off,
            "steps": on.stats["steps"], "labelled_on": on.stats["labelled"], "labelled_off": off.stats["labelled"],
            "all_ok": differ == 0 and labels_off == 0 and len(games) >= n_games, "seed": seed}
