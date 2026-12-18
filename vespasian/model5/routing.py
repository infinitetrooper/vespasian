"""Check 5.2b: no reply ever goes to the wrong game (1,000,000 requests through the real bridge at the formal count;
docs/verification/phase-5.md, check 5.2b).

    probe_action(block, n) -> int      the action the probe gives a decision: sha256 of its wire block (the arrays the
                                       worker's Rust encoder sent, exactly as received) modulo n. A function of that
                                       position's own arrays only, so the action a game receives tells which position
                                       it was computed from.
    ProbeModel()                       a stand-in model with the actor's model interface: forward(batch) reads the
                                       batch's wire blocks (batch["_blocks"], one bytes per row) and legal counts
                                       (batch["n"]) and returns logits that are 0 at probe_action(block, n), -1 at the
                                       other legal options and -inf past n (so the favourite, "top", is the probe's
                                       action), value 0.5, no prediction.
    RoutingAudit()                     the checker around the reply path:
        .request(g, s, q, h, n, expected, w=None)   a decide frame arrived (game, side, the worker's q, the block's
                                                    hash, n, the probe's action for it)
        .reply(g, s, q, a)                          the action Python sent back for it
        .applied_from_end(end_frame)                reads the worker's end frame: every trace entry of a choice Python
                                                    answered carries the worker's own q and the index it applied (a);
                                                    matched to the request by (worker, q)
        .report(applied=None) -> {"requests", "replies", "applied", "wrong", "crosswired", "duplicated", "lost",
                                  "discarded_requests", "passed"}
            wrong       a reply whose action is not the probe's action for that request's block
            crosswired  an action applied in a game other than the one that asked (or another action applied than the
                        one sent back), or an applied choice that matches no request
            duplicated  a request answered more than once (each extra answer counts)
            lost        a request never answered, or answered and never applied (its game ended without it)
            discarded_requests (information) requests of games the engine discarded as a crash or hang: their last
                        answer can't be applied; not counted as lost, and every such game is reported
        applied: {(g, s, q): (game applied in, action)}; None = what applied_from_end collected.
    run_routing(requests, workers, seed, out_dir=None, *, games_per_worker=32, progress=None, facts=None)
        -> the report (+ "games", "seconds", "workers", "seed", "worker_deaths", "teams"), from a real bridge in match
        mode with real Rust frames (facts on: production with calc/manifest.json, else the verify path), Python
        playing both sides with the probe until at least `requests` decide frames were answered; then no new game
        starts and the games in flight finish. Teams: the Phase 4 generator's full-pool stream (vespasian.teams5).
"""
from __future__ import annotations

import hashlib
import json
import random
import time
from collections import Counter, defaultdict
from pathlib import Path
from types import SimpleNamespace

import torch

from vespasian.calc import seeds as seedlib

ROOT = Path(__file__).resolve().parents[2]
FINISHED = ("win", "tie", "turncap")
DISCARDED = ("crash", "hang")


def block_hash(block: bytes) -> str:
    return hashlib.sha256(bytes(block)).hexdigest()


def probe_action(block, n: int) -> int:
    n = int(n)
    if n < 1:
        raise ValueError(f"a decision needs at least one option, got n={n}")
    return int.from_bytes(hashlib.sha256(bytes(block)).digest()[:8], "big") % n


class ProbeModel(torch.nn.Module):
    def __init__(self):
        super().__init__()
        self.calls = 0

    def forward(self, batch, predict=False):
        blocks = batch["_blocks"]
        n = [int(x) for x in batch["n"]]
        N = max(n) if n else 0
        logits = torch.full((len(blocks), N), float("-inf"))
        for r, (b, k) in enumerate(zip(blocks, n)):
            logits[r, :k] = -1.0
            logits[r, probe_action(b, k)] = 0.0
        self.calls += 1
        return SimpleNamespace(logits=logits, policy=logits, value=torch.full((len(blocks),), 0.5), pred_logits=None)


class RoutingAudit:
    def __init__(self):
        self.req: dict = {}                       # (g, s, q) -> {"h", "n", "expected", "w"}
        self.by_wq: dict = defaultdict(list)       # (w, q) -> [(g, s, q)]
        self.replies: dict = defaultdict(list)     # (g, s, q) -> [a, ...]
        self.applied: dict = {}                    # (g, s, q) -> (game applied in, a)
        self.stray: list = []                      # applied choices that match no request
        self.discarded_games: set = set()
        self.n_replies = 0

    def request(self, g, s, q, h, n, expected, w=None) -> None:
        key = (str(g), str(s), int(q))
        if key in self.req:
            self.stray.append({"repeated_request": list(key)})
        self.req[key] = {"h": h, "n": int(n), "expected": int(expected), "w": w}
        if w is not None:
            self.by_wq[(int(w), int(q))].append(key)

    def reply(self, g, s, q, a) -> None:
        self.replies[(str(g), str(s), int(q))].append(int(a))
        self.n_replies += 1

    def applied_from_end(self, m: dict) -> int:
        G, w = str(m["g"]), m.get("w")
        if m.get("reason") in DISCARDED:
            self.discarded_games.add(G)
        n = 0
        for e in m.get("trace") or []:
            if e.get("q") is None or e.get("forced"):
                continue
            q = int(e["q"])
            cands = self.by_wq.get((int(w), q), []) if w is not None else []
            key = next((k for k in cands if k[0] == G), cands[0] if cands else None)
            if key is None:
                self.stray.append({"g": G, "s": e.get("s"), "q": q, "a": e.get("a")})
                continue
            if key in self.applied:
                self.stray.append({"applied_twice": list(key)})
            self.applied[key] = (G, None if e.get("a") is None else int(e["a"]))
            n += 1
        return n

    def report(self, applied=None) -> dict:
        applied = self.applied if applied is None else {tuple(k): v for k, v in applied.items()}
        wrong = duplicated = lost = crossed = discarded = 0
        examples: dict = defaultdict(list)
        for key, r in self.req.items():
            ans = self.replies.get(key, [])
            if len(ans) > 1:
                duplicated += len(ans) - 1
                examples["duplicated"].append(list(key))
            if ans and ans[0] != r["expected"]:
                wrong += 1
                examples["wrong"].append(list(key))
            got = applied.get(key)
            if not ans or got is None:
                if ans and key[0] in self.discarded_games:
                    discarded += 1
                    continue
                lost += 1
                examples["lost"].append(list(key))
                continue
            g_applied, a_applied = got
            if g_applied != key[0] or (a_applied is not None and a_applied != ans[0]):
                crossed += 1
                examples["crosswired"].append(list(key))
        for key in applied:
            if key not in self.req:
                crossed += 1
                examples["crosswired"].append(list(key))
        crossed += len(self.stray)
        out = {"requests": len(self.req), "replies": self.n_replies, "applied": len(applied), "wrong": wrong,
               "crosswired": crossed, "duplicated": duplicated, "lost": lost, "discarded_requests": discarded,
               "discarded_games": len(self.discarded_games),
               "examples": {k: v[:5] for k, v in examples.items()}, "stray": self.stray[:5]}
        out["passed"] = bool(self.req) and wrong == crossed == duplicated == lost == 0
        return out


class _Driver:
    """Scheduler and batch policy for the bridge: Python plays both sides with the probe; every request audited."""

    def __init__(self, want: int, seed: int, teams: list[str], games_cap: int | None = None):
        self.want = int(want)
        self.rng = random.Random(seedlib.derive(seed, "routing-games"))
        self.teams = teams
        self.model = ProbeModel()
        self.audit = RoutingAudit()
        self.k = 0
        self.open: set = set()
        self.ends = Counter()
        self.games_cap = games_cap
        self.requests = 0

    def next_game(self, worker):
        if self.requests >= self.want or (self.games_cap is not None and self.k >= self.games_cap):
            return None
        self.k += 1
        i, j = self.rng.sample(range(len(self.teams)), 2)
        g = f"rt{self.k}"
        self.open.add(g)
        return {"g": g, "seed": self.rng.getrandbits(32), "teams": {"p1": self.teams[i], "p2": self.teams[j]},
                "players": {"p1": "py", "p2": "py"}, "botSeeds": {"p1": 0, "p2": 0}, "shuffle": True,
                "purpose": "training" if self.k % 4 else "evaluation", "rules": "closed" if self.k % 2 else "open"}

    def on_begin(self, m):
        pass

    def on_end(self, m):
        self.open.discard(str(m["g"]))
        self.ends[m.get("reason")] += 1
        self.audit.applied_from_end(m)

    def __call__(self, msgs):
        if not msgs:
            return []
        blocks = [bytes(m["enc"]) for m in msgs]
        ns = [int(m["n"]) for m in msgs]
        for m, b, n in zip(msgs, blocks, ns):
            self.audit.request(m["g"], m["s"], m["q"], block_hash(b), n, probe_action(b, n), w=m.get("w"))
        with torch.no_grad():
            out = self.model({"_blocks": blocks, "n": torch.tensor(ns)})
        acts = [int(x) for x in out.logits.argmax(-1)]
        for m, a in zip(msgs, acts):
            self.audit.reply(m["g"], m["s"], m["q"], a)
        self.requests += len(msgs)
        return acts


def run_routing(requests: int, workers: int, seed: int, out_dir=None, *, games_per_worker: int = 32, progress=None,
                facts: dict | None = None, n_teams: int = 64, timeout_s: float = 6 * 3600) -> dict:
    from vespasian.bridge.server import BridgeServer, _Slot
    from vespasian.config import FROZEN, run_config
    from vespasian.teams5 import TeamStream

    if facts is None:
        manifest = ROOT / "calc" / "manifest.json"
        facts = {"mode": "production" if manifest.exists() else "verify"}
    with TeamStream(seedlib.derive(seed, "routing-teams")) as ts:
        teams = [t["packed"] for t in ts.take(n_teams)]
    drv = _Driver(requests, seed, teams)
    cfg = run_config(seed=seedlib.derive(seed, "routing-bridge") % 2**31)
    log_dir = Path(out_dir) / "workers" if out_dir else None
    srv = BridgeServer(cfg, mode="match", batch_policy=drv, scheduler=drv, games_per_worker=games_per_worker,
                       facts=facts, encoder={"rules": "open", "purpose": "training", "echo": False}, log_dir=log_dir)
    if workers != FROZEN["workers"]:   # a development run on fewer workers
        srv.n_workers = workers
        srv.slots = [_Slot(i) for i in range(workers)]
    t0 = time.time()

    def done(_srv):
        if progress:
            progress(drv.requests, 0)
        return drv.requests >= drv.want and not drv.open

    with srv:
        srv.wait_ready(600)
        srv.go()
        srv.run_until(done, timeout_s)
        deaths = srv.c["deaths"]
        bad_seq = srv.c["bad_seq"]
        stats = [s.last_stats or {} for s in srv.slots]
    counters = [x.get("c") or {} for x in stats]
    rep = drv.audit.report()
    worker_side = {k: sum(c.get(k, 0) for c in counters) for k in ("lost", "duplicated", "crosswired", "badIndex")}
    rep.update(games=drv.k, ends=dict(drv.ends), seconds=round(time.time() - t0, 1), workers=workers, seed=int(seed),
               worker_deaths=deaths, bridge_bad_seq=bad_seq, worker_counters=worker_side, teams=len(teams),
               facts=facts, probe_calls=drv.model.calls)
    rep["passed"] = bool(rep["passed"] and rep["requests"] >= requests and deaths == 0 and bad_seq == 0
                         and not any(worker_side.values()))
    if out_dir:
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        (Path(out_dir) / "routing.json").write_text(json.dumps(rep, indent=1, default=str))
    return rep


__all__ = ["probe_action", "block_hash", "ProbeModel", "RoutingAudit", "run_routing"]
