"""Counted checks of the Rust-frame path on real match-mode workers (checks 5.1i, 5.13, 5.8a, 5.12b/c worker half).
Test machinery that part C's `verify phase-5` calls at the formal counts; the fast tests run them at small counts.

    opp_check(decisions, seed, *, workers=1, games_per_worker=8, n_teams=200, facts=None, timeout_s=7200,
              progress=None, min_paired_rounds=1) -> summary   (formal: 20,000 decisions, min_paired_rounds=5000)                                                         (5.13 and 5.1i)
        Python-vs-Python match-mode games with the Rust encoder (echo on, so every frame also carries the observation
        and options it was encoded from), the per-game shuffle on, rules alternating open / closed, purpose training
        (names hidden by the game's own draw). Every decide frame: its tk must equal token_keys(obs4) (the head's keys),
        its n must equal the option-row count of its block and the length of its option list (5.1i: legal choice i is
        option row i). Every round where both sides sent a frame, both ways: the opponent arrays built the product way
        (opp_arrays of the opponent's decoded Rust block, matched by the two heads' tk) must equal the answer key's
        (opp_arrays of Python's Encoder4 on the opponent's echoed observation and options, facts put back and the same
        name hiding, matched by the keys of the two observations): 0 differences, 0 refusals.
        Summary: decisions, games_finished, games_crashed, paired_rounds, compared, differing, map_errors,
        tk_mismatches, legal_row_mismatches, n_mismatches, open, closed, hidden, preview_pairs, turn_pairs,
        encode_errors, fact_errors, worker_deaths, first_diffs, seconds, seed, workers, passed.
    label_check5(n_decisions, seed, model, *, device="cpu", workers=1, games_per_worker=4, n_teams=60, facts=None,
                 timeout_s=7200) -> summary                                                     (5.8a)
        The actor with Frames5 and `model` as the learner plays learner-vs-learner training games (records on, echo on)
        and writes pack5 records to a ring. Every finished game is replayed with Showdown from its record
        (engine/src/harness/rqchoices.js, which does not read the worker's trace); every stored label must name the
        opponent's accepted choice at that round in the opponent's echoed option list, every unlabelled step must be
        one where the opponent had no choice or a single option, every action must be the side's own accepted choice,
        and the labels read back from the ring records must be the trajectory builder's labels, in order.
        Summary: like vespasian.selfplay.trajectory.label_check (match_fraction etc.) plus ring_records,
        ring_label_mismatches.
"""
from __future__ import annotations

import random
import time
from collections import defaultdict
from pathlib import Path

import numpy as np

from vespasian.calc import seeds as seedlib
from vespasian.calc.mode import facts_option

ROOT = Path(__file__).resolve().parents[2]


def _facts(facts):
    if facts is not None:
        return facts
    return facts_option(ROOT / "calc" / "manifest.json")


def _server(cfg_seed, sched, policy, workers, games_per_worker, facts, encoder, **kw):
    from vespasian.bridge.server import BridgeServer, _Slot
    from vespasian.config import FROZEN, run_config

    srv = BridgeServer(run_config(seed=int(cfg_seed) % 2**31), mode="match", batch_policy=policy, scheduler=sched,
                       games_per_worker=games_per_worker, facts=_facts(facts), encoder=encoder, **kw)
    if workers != FROZEN["workers"]:  # a development or build-ahead run on fewer workers
        srv.n_workers = workers
        srv.slots = [_Slot(i) for i in range(workers)]
    return srv


# ---------------------------------------------------------------------------------------------- 5.13 and 5.1i
class _OppRun:
    def __init__(self, decisions: int, seed: int, teams: list):
        from vespasian.encoder import Encoder4

        self.want = int(decisions)
        self.teams = teams
        self.sched = random.Random(seedlib.derive(seed, "games"))
        self.pick = random.Random(seedlib.derive(seed, "answers"))
        self.enc = Encoder4()
        self.issued = 0
        self.rules: dict = {}
        self.rounds: dict = defaultdict(dict)
        self.r = {"decisions": 0, "games_finished": 0, "games_crashed": 0, "paired_rounds": 0, "compared": 0,
                  "differing": 0, "map_errors": 0, "tk_mismatches": 0, "legal_row_mismatches": 0, "n_mismatches": 0,
                  "open": 0, "closed": 0, "hidden": 0, "preview_pairs": 0, "turn_pairs": 0, "first_diffs": []}

    def next_game(self, worker):
        if self.r["decisions"] >= self.want:
            return None
        k = self.issued
        self.issued += 1
        i, j = self.sched.sample(range(len(self.teams)), 2)
        self.rules[f"oc{k}"] = "open" if k % 2 == 0 else "closed"
        return {"g": f"oc{k}", "seed": self.sched.getrandbits(32), "teams": {"p1": self.teams[i], "p2": self.teams[j]},
                "players": {"p1": "py", "p2": "py"}, "botSeeds": {"p1": 0, "p2": 0}, "shuffle": True,
                "rules": self.rules[f"oc{k}"], "purpose": "training"}

    def on_begin(self, msg):
        pass

    def on_end(self, msg):
        if msg.get("reason") in ("win", "tie", "turncap"):
            self.r["games_finished"] += 1
        elif msg.get("reason") == "crash":
            self.r["games_crashed"] += 1
        g = str(msg["g"])
        for key in [k for k in self.rounds if k[0] == g]:
            del self.rounds[key]

    def _diff(self, what: dict) -> None:
        self.r["differing"] += 1
        if len(self.r["first_diffs"]) < 20:
            self.r["first_diffs"].append(what)

    def __call__(self, msgs):
        return [self.one(m) for m in msgs]

    def one(self, m) -> int:
        from vespasian.model5.layout import TOKEN_KEYS
        from vespasian.model5.opp import token_keys
        from vespasian.rsenc import wire

        n = int(m["n"])
        if self.r["decisions"] >= self.want:
            return self.pick.randrange(n)
        r = self.r
        r["decisions"] += 1
        r[self.rules[str(m["g"])]] += 1
        r["hidden"] += bool(m.get("hidden"))
        rs = wire.decode(bytes(m["enc"]))
        if m.get(TOKEN_KEYS) != token_keys(m["obs4"]):
            r["tk_mismatches"] += 1
            if len(r["first_diffs"]) < 20:
                r["first_diffs"].append({"g": m["g"], "q": m["q"], "tk": m.get(TOKEN_KEYS)})
        rows = rs["preview_mask"] if rs["preview_mask"].any() else rs["joint_mask"]
        if int(rows.sum()) != n or not bool(rows[:n].all()):
            r["legal_row_mismatches"] += 1
        if n != len(m["opts4"]):
            r["n_mismatches"] += 1
        m = dict(m, _rs=rs)
        key = (str(m["g"]), int(m["rq"]))
        side = self.rounds[key]
        side[m["s"]] = m
        if len(side) == 2:
            self.r["paired_rounds"] += 1
            self._pair(side["p1"], side["p2"])
            self._pair(side["p2"], side["p1"])
        return self.pick.randrange(n)

    def _pair(self, me, op) -> None:
        from vespasian.model5.layout import TOKEN_KEYS
        from vespasian.model5.opp import OppMapError, opp_arrays, token_keys

        r = self.r
        n = int(op["n"])
        r["preview_pairs" if op["obs4"].get("preview") else "turn_pairs"] += 1
        r["compared"] += 1
        try:
            got = opp_arrays(op["_rs"], op[TOKEN_KEYS], me[TOKEN_KEYS], n)
        except OppMapError as e:
            r["map_errors"] += 1
            self._diff({"g": op["g"], "rq": op["rq"], "product_error": str(e)})
            return
        obs4 = dict(op["obs4"], facts=op.get("facts"))
        try:
            py = self.enc.encode(obs4, op["opts4"], hide_names=bool(op.get("hidden")))
            want = opp_arrays(py, token_keys(op["obs4"]), token_keys(me["obs4"]), n)
        except Exception as e:  # the answer key refused what the product mapped: a difference
            self._diff({"g": op["g"], "rq": op["rq"], "answer_key_error": f"{type(e).__name__}: {e}"})
            return
        bad = [k for k in want if not np.array_equal(np.asarray(got[k]), np.asarray(want[k]))
               or np.asarray(got[k]).dtype != np.asarray(want[k]).dtype]
        if bad:
            self._diff({"g": op["g"], "rq": op["rq"], "s": op["s"], "tensors": bad})


def opp_check(decisions: int, seed: int, *, workers: int = 1, games_per_worker: int = 8, n_teams: int = 200,
              facts=None, timeout_s: float = 7200.0, progress=None, min_paired_rounds: int = 1) -> dict:
    from vespasian.rsenc import match_identity

    if progress:
        progress(0, 0)
    teams = match_identity.gen_teams(n_teams, seedlib.derive(seed, "teams"))
    st = _OppRun(decisions, seed, teams)
    srv = _server(seedlib.derive(seed, "bridge"), st, st, workers, games_per_worker, facts,
                  {"rules": "open", "purpose": "training", "echo": True})
    t0 = time.time()

    def done(_srv):
        if progress:
            progress(st.r["decisions"], st.r["differing"])
        return st.r["decisions"] >= st.want

    with srv:
        srv.wait_ready(600)
        srv.go()
        srv.run_until(done, timeout_s)
        counters = [(s.last_stats or {}).get("c") or {} for s in srv.slots]
        deaths = srv.c["deaths"]
    out = dict(st.r)
    out["encode_errors"] = sum(c.get("encodeErrors", 0) for c in counters)
    out["fact_errors"] = sum(c.get("factErrors", 0) for c in counters)
    out["worker_deaths"] = deaths
    out["seconds"] = round(time.time() - t0, 1)
    out.update(seed=int(seed), workers=int(workers))
    out["passed"] = bool(out["decisions"] >= decisions and out["compared"] > 0 and out["differing"] == 0
                         and out["map_errors"] == 0 and out["tk_mismatches"] == 0 and out["legal_row_mismatches"] == 0
                         and out["n_mismatches"] == 0 and out["encode_errors"] == 0 and out["fact_errors"] == 0
                         and out["games_crashed"] == 0 and out["worker_deaths"] == 0
                         and out["preview_pairs"] > 0 and out["turn_pairs"] > 0
                         and out["paired_rounds"] >= int(min_paired_rounds))
    return out


# ---------------------------------------------------------------------------------------------- 5.8a
def _check_game(trajs, replayed: list, frames: dict) -> dict:
    """2.9a's comparison for Rust frames: the frames' echoed option lists (opts4) name the choices."""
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
            f = frames.get(s.q)
            if own is not None and f is not None and f["opts4"][s.action]["choice"] == own["choice"]:
                r["action_ok"] += 1
            elif len(r["problems"]) < 20:
                r["problems"].append({"g": t.game, "q": s.q, "what": "action"})
            o = acc.get((foe, s.rq))
            if s.opp_label >= 0:
                r["labelled"] += 1
                of = frames.get(s.opp_q)
                ok = (o is not None and of is not None and of["s"] == foe and int(of["rq"]) == s.rq
                      and 0 <= s.opp_label < len(of["opts4"]) and of["opts4"][s.opp_label]["choice"] == o["choice"])
                if ok:
                    r["label_ok"] += 1
                elif len(r["problems"]) < 20:
                    r["problems"].append({"g": t.game, "q": s.q, "what": "label", "label": s.opp_label,
                                          "expected": o and o["choice"]})
            else:
                r["unlabelled"] += 1
                if o is None or o["n"] == 1:
                    r["unlabelled_ok"] += 1
                elif len(r["problems"]) < 20:
                    r["problems"].append({"g": t.game, "q": s.q, "what": "no label", "expected": o["choice"]})
    return r


def label_check5(n_decisions: int, seed: int, model, *, device: str = "cpu", workers: int = 1,
                 games_per_worker: int = 4, n_teams: int = 60, facts=None, timeout_s: float = 7200.0) -> dict:
    import multiprocessing as mp

    from vespasian.model5.frames import Frames5
    from vespasian.model5.pack import unpack5_raw
    from vespasian.rsenc import match_identity
    from vespasian.selfplay.actor import Actor, TrainProgram
    from vespasian.selfplay.ring import Ring
    from vespasian.selfplay.trajectory import FINISH_REASONS, replay_choices

    teams = match_identity.gen_teams(n_teams, seedlib.derive(seed, "teams"))
    enc = Frames5()
    actor = Actor(enc, device, seedlib.derive(seed, "actor"))
    actor.set_model("learner", model)
    ring = Ring.create(256 << 20, mp.get_context("spawn"))
    frames: dict = {}
    ends: list = []
    trajs_of: dict = {}
    labelled = [0]
    try:
        prog = TrainProgram("selfplay", teams, seedlib.derive(seed, "train"), 0.95, ring=ring)
        prog.record_games = True
        prog.audit = []
        builder_end = prog.builder.end

        def end_and_keep(msg):   # the builder's trajectories of each game, kept for the comparison
            t = builder_end(msg)
            trajs_of[str(msg["g"])] = t
            ends.append(msg)
            labelled[0] += sum(1 for x in t for s in x.steps if s.opp_label >= 0)
            return t

        prog.builder.end = end_and_keep
        decide = actor.__call__

        class _Policy:
            def __call__(self, msgs):
                for m in msgs:
                    frames[(str(m["g"]), int(m["q"]))] = {"s": m["s"], "rq": m["rq"], "opts4": m["opts4"]}
                return decide(msgs)

            def next_game(self, w):
                return actor.next_game(w)

            def on_begin(self, msg):
                actor.on_begin(msg)

            def on_end(self, msg):
                actor.on_end(msg)

        pol = _Policy()
        actor.program = prog
        srv = _server(seedlib.derive(seed, "bridge"), pol, pol, workers, games_per_worker, facts,
                      {"rules": "open", "purpose": "training", "echo": True})
        with srv:
            srv.wait_ready(600)
            srv.go()
            srv.run_until(lambda: labelled[0] >= n_decisions, timeout_s)
            prog.active = False
        records = [p for p, _n in ring.get(10**12)]
    finally:
        ring.close()
        ring.unlink()
    finished = [e for e in ends if e.get("reason") in FINISH_REASONS and e.get("result") is not None
                and e.get("record")]
    by_id = replay_choices([e["record"] for e in finished])
    tot = {"steps": 0, "labelled": 0, "label_ok": 0, "unlabelled": 0, "unlabelled_ok": 0, "action_ok": 0,
           "expected_steps": 0}
    problems = []
    for e in finished:
        g = str(e["g"])
        fr = {q: f for (gg, q), f in frames.items() if gg == g}
        r = _check_game(trajs_of.get(g, []), by_id[e["record"]["gameId"]], fr)
        for k in tot:
            tot[k] += r[k]
        problems += r["problems"][: max(0, 20 - len(problems))]
    # the ring records hold exactly the builder's labels, in order (tainted games are not written)
    ring_labels = [list(unpack5_raw(p)[3]["opp_label"]) for p in records]
    want = [labels for (_g, _side, labels) in prog.audit]
    ring_bad = sum(1 for a, b in zip(ring_labels, want) if list(map(int, a)) != list(map(int, b)))
    ring_bad += abs(len(ring_labels) - len(want))
    frac = (lambda a, b: a / b if b else 0.0)
    out = {**tot, "games": len(finished), "discarded": len(ends) - len(finished),
           "match_fraction": frac(tot["label_ok"], tot["labelled"]),
           "unlabelled_ok_fraction": frac(tot["unlabelled_ok"], tot["unlabelled"]) if tot["unlabelled"] else 1.0,
           "action_ok_fraction": frac(tot["action_ok"], tot["steps"]),
           "steps_complete": tot["steps"] == tot["expected_steps"], "ring_records": len(records),
           "ring_label_mismatches": ring_bad, "tainted_games": prog.c["tainted"], "problems": problems,
           "seed": int(seed), "workers": int(workers)}
    out["passed"] = bool(tot["labelled"] >= n_decisions and out["match_fraction"] == 1.0
                         and out["unlabelled_ok_fraction"] == 1.0 and out["action_ok_fraction"] == 1.0
                         and out["steps_complete"] and ring_bad == 0 and len(records) > 0 and not problems)
    return out


__all__ = ["opp_check", "label_check5"]
