"""The Python side of a look-ahead: which decisions get one, the frames to the worker, the model rows it asks for and the
move that comes out (docs/think-ahead-plan.md 4.2, 4.5). The caller is a bridge batch policy (vespasian.league.play,
vespasian.selfplay.actor) or the bot. Nothing here runs a model or a simulator.

What a batch policy does, all in one call per batch:

    look = Driver(keep=None)                       keep: a list that gets one record per look-ahead. It replays: looked(
                                                   prior, range(len(cand)), worlds, block) gives its probs again
    look.open(spec, {"p1": block or None, ...}, mode="play" | "advice")     at a new game: adds `la` to the game frame.
                                                   block: vespasian.lookahead.settings play() or train()
    look.frame(m, group, at) -> answer             for every frame that is not a decide: `la_eval` (a row for the next
                                                   forward pass of `group`; answer() fills answers[at]), `la_done`
    look.groups(), look.rows(group) -> [Row]       the rows waiting; Row.pos goes into the batch, Row.key into "_keys"
    look.answer(rows, logits, value, first, answers)    after the pass: the rows are first, first + 1, ... of its output
    look.predict(run, answers)                     the rows for the prediction head (opp_model "predict"), a pass of their
                                                   own for each group; run(group, positions, opp, keys) -> pred_logits
    look.decide(m, policy, value, sampling, raw=a, then=f, entry=e) -> answer   for a decision the pass has just answered (a
                                                   turn decision, or team preview when the block's `preview` is above 0):
                                                   raw (no look-ahead), the `la` frame (play: the move comes later) or
                                                   (the `la` frame, raw) (advice). f(action) is called once, when the action
                                                   is known; e: 5.12's record of the decision, kept up to date
    look.close(g)                                  at a game's end, also a discarded one: drops what is under way

An answer is what BridgeServer sends for a frame: a legal index (an `act`), a frame, or a tuple of those (() = nothing).

The parts the plan names: wants(key, cfg, kind, policy), start(...) -> the `la` frame, done(la_done) -> ("act", index,
info), ("target", idx, p, info) or ("fallback", reason, info). key = (game id, side, q).

    looked(policy, cand, worlds, cfg) -> (candidates kept, probs)      from the table to the policy. Incomplete when fewer than
        two candidates have a complete row. The world with most complete rows sets the candidates; another world counts
        only if it is complete for all of them.
    Driver.summary() -> counts, reasons and the time of the look-aheads; by_sheets: {"open" | "closed": {"decisions", "looked"}} for
        the kinds of games there were

`raw` is the move the raw policy gives at depth 0, drawn before anything is known of the look-ahead. Whatever goes wrong
(skipped, unsupported, an engine error, too little of the table), that move is played and counted by its reason.

Reproducibility [A14]: the look-ahead's seed and the draw of the move come from the game's seed, the seat and the number of
the look-ahead in the game, never from the batch, the clock or a running number. What is left is the model's own rounding:
a row's output can move by up to about 5e-7 with the batch it shares. The averages and the ranking of the options are
rounded to 1e-5, so options that are equal stay equal. The probabilities still move in their last digits, so a move can
differ when a draw falls that close to the border between two: about one look-ahead in 100,000. The records of what was
played (looks.jsonl of vespasian.league.compare, a game's replay record) are exact.
"""
from __future__ import annotations

import hashlib
import time
from collections import Counter, defaultdict, deque

import numpy as np

from vespasian.lookahead import select

Q_STEP = 5                                              # decimals the averages and the ranking keep
ENGINE_KEYS = ("depth", "opp_width", "worlds", "opp_model", "max_leaves", "budget_ms", "preview", "preview_worlds", "replies", "switches")   # what the worker needs


class Incomplete(ValueError):
    """Too little of the table to choose from."""


def _top(scores, k: int) -> list[int]:
    """The k best indices, best first; equal up to rounding: the lower index."""
    return np.argsort(-np.round(np.asarray(scores, np.float64), Q_STEP), kind="stable")[:k].tolist()


def _digest(text: str) -> bytes:
    return hashlib.sha256(f"vespasian/la|{text}".encode()).digest()


def looked(policy, cand, worlds, cfg):
    tables = [w["table"] for w in worlds]
    whole = [[a for a, row in enumerate(t) if all(v is not None for v in row)] for t in tables]
    base = max(whole, key=len, default=[])
    if len(base) < 2:
        raise Incomplete
    use = [w for w, rows in enumerate(whole) if set(base) <= set(rows)]
    kept = np.asarray(cand)[base]
    tables = [np.asarray([tables[w][a] for a in base], np.float64) for w in use]
    sigmas = [worlds[w]["sigma"] for w in use]
    rule, temperature = cfg.get("rule", "reweight"), cfg["temperature"]
    q = select.average_worlds(tables, sigmas)           # (checks every table)
    if rule in ("equilibrium", "anchored"):             # the opponent answers: one table, averaged over the worlds
        sigma, table = pooled([worlds[w].get("names", worlds[w]["opp"]) for w in use], sigmas, tables)
        return kept, select.improved(policy, kept, sigma, np.round(table, Q_STEP), rule=rule, temperature=temperature,
                                     opp_temperature=cfg.get("opp_temperature", 0.1))
    return kept, select.improved(policy, kept, [1.0], np.round(q, Q_STEP)[:, None], rule=rule, temperature=temperature)


def pooled(names, sigmas, tables):
    """One table over the worlds: the opponent's options matched by name, each cell the mean over the worlds that have it. The
    opponent is then not taken to know the world, nor the luck that was drawn in it."""
    column: dict = {}
    for w, opts in enumerate(names):
        for j, name in enumerate(opts):
            column.setdefault(name, []).append((w, j))
    sigma = np.array([sum(sigmas[w][j] for w, j in at) for at in column.values()]) / len(tables)
    return sigma, np.stack([np.mean([tables[w][:, j] for w, j in at], axis=0) for at in column.values()], axis=1)


def gain(prior, probs, temperature: float) -> float:
    """sum over the candidates of (probs - prior) x q, the looked-ahead win chances. From probs = prior x exp(q / temperature) /
    Z: q is temperature x log(probs / prior) plus a constant, and the constant drops out."""
    prior = np.asarray(prior, np.float64)
    prior = prior / prior.sum()
    on = (prior > 0) & (probs > 0)
    return float(temperature * ((probs - prior)[on] * np.log(probs[on] / prior[on])).sum())


class Row:
    """One position the look-ahead asks the model about."""

    __slots__ = ("at", "m", "pos", "opp", "key")

    def __init__(self, at, m, pos, opp, key):
        self.at, self.m, self.pos, self.opp, self.key = at, m, pos, opp, key


class _Game:
    __slots__ = ("cfg", "mode", "seed", "n", "rules")

    def __init__(self, cfg, mode, seed, rules):
        self.cfg, self.mode, self.seed, self.n, self.rules = cfg, mode, seed, Counter(), rules


class _Pending:
    __slots__ = ("cfg", "cand", "policy", "value", "mode", "sampling", "seed", "raw", "then", "entry", "t0")


class Driver:
    def __init__(self, keep: list | None = None) -> None:
        self.games: dict = {}
        self.pending: dict = {}                         # (g, side, q) -> _Pending
        self.waiting: dict = defaultdict(list)          # group -> [Row]
        self.predicting: dict = defaultdict(list)
        self.keep = keep
        self.on_target = None                           # advice: f(key, idx, p, info)
        self.picked = None                              # advice: f(battle seed, side, round) -> bool; None = every turn decision
        self.c = Counter(started=0, looked=0, raw=0, lost=0, rows=0, steps=0, stale=0,
                         turns=0, picked=0)             # advice: the learner's turn decisions, those chosen
        self.skipped: Counter = Counter()               # reason -> decisions played from the raw policy
        self.sheets: dict = {}                          # "open" | "closed" -> {"decisions", "looked"}
        self.errors: list[str] = []                     # the first few, in full
        self.ms: deque = deque(maxlen=100_000)          # worker's wall time of each look-ahead with a table

    # ---- games
    def open(self, spec: dict, cfg: dict, mode: str = "play") -> None:
        if not any(cfg.values()):
            return
        spec["la"] = {s: ({k: c[k] for k in ENGINE_KEYS if k in c} if (c := cfg.get(s)) else None) for s in ("p1", "p2")}
        self.games[str(spec["g"])] = _Game(cfg, mode, int(spec["seed"]), spec.get("rules", "open"))

    def close(self, g) -> None:
        if self.games.pop(str(g), None) is None:
            return
        for key in [k for k in self.pending if k[0] == str(g)]:
            p = self.pending.pop(key)
            self.c["lost"] += 1
            if p.entry is not None:
                p.entry["look"]["status"] = "lost"
        for waiting in (self.waiting, self.predicting):
            for group in waiting:
                waiting[group] = [r for r in waiting[group] if r.key[0] != str(g)]

    # ---- a decision
    @staticmethod
    def looks_at(cfg, kind: str) -> bool:
        """Turn decisions, and team preview when the settings' `preview` is above 0 (play only: advice has no such key)."""
        return bool(cfg) and (kind == "move" or (kind == "preview" and bool(cfg.get("preview"))))

    def wants(self, key, cfg, kind: str, policy) -> bool:
        if not cfg or not cfg["depth"] or not self.looks_at(cfg, kind):
            return False
        return cfg["skip_top_prob"] >= 1 or float(max(policy)) < cfg["skip_top_prob"]

    def start(self, key, cfg, policy, value: float, mode: str, *, seed: str, sampling: str = "trimmed", raw=None, then=None,
              entry=None, w: int = 0) -> dict:
        p = _Pending()
        p.cfg, p.value, p.mode, p.sampling, p.seed = cfg, value, mode, sampling, seed
        p.policy = np.asarray(policy, np.float64)
        p.cand = _top(p.policy, cfg["my_width"])
        p.raw, p.then, p.entry, p.t0 = raw, then, entry, time.monotonic()
        self.pending[key] = p
        self.c["started"] += 1
        frame = {"t": "la", "w": w, "g": key[0], "s": key[1], "q": key[2], "cand": p.cand, "value": value, "seed": seed,
                 "mode": mode}
        if cfg.get("replies") == "cover":      # the worker picks among all my choices
            with np.errstate(divide="ignore"):
                lp = np.maximum(np.log(p.policy), -50.0)
            frame["prior"] = [[i, float(lp[i])] for i in _top(p.policy, len(p.policy))]
        return frame

    def decide(self, m: dict, policy, value: float, sampling: str, *, raw: int, then=None, entry=None):
        g, s = str(m["g"]), m["s"]
        G = self.games.get(g)
        key, cfg = (g, s, int(m["q"])), G and G.cfg.get(s)
        go = self.looks_at(cfg, m["kind"])
        if go and G.mode == "advice":
            self.c["turns"] += 1
            go = self.picked is None or self.picked(G.seed, s, int(m["rq"]))
            self.c["picked"] += go
        if go and not self.wants(key, cfg, m["kind"], policy):
            self.skipped["top_prob"] += 1
            go = False
        if not go or G.mode == "advice":                # the acting path is not touched by advice
            if then is not None:
                then(raw)
            if not go:
                return raw
        G.n[s] += 1
        self.sheets.setdefault(G.rules, {"decisions": 0, "looked": 0})["decisions"] += 1
        frame = self.start(key, cfg, policy, float(value), G.mode, seed=_digest(f"{G.seed}|{s}|{G.n[s]}").hex()[:32],
                           sampling=sampling, raw=raw, w=m["w"], entry=entry if G.mode == "play" else None,
                           then=then if G.mode == "play" else None)
        if entry is not None:
            entry["look"] = {"max_leaves": cfg["max_leaves"], "mode": G.mode, "cand": self.pending[key].cand, "status": "open"}
        return frame if G.mode == "play" else (frame, raw)

    # ---- the worker's frames
    def frame(self, m: dict, group, at: int):
        key = (str(m["g"]), m["s"], int(m["q"]))
        if key not in self.pending:                     # its game has ended here
            self.c["stale"] += 1
            return ()
        if m["t"] == "la_done":
            return self._finish(key, m)
        if m["t"] != "la_eval":
            raise RuntimeError(f"unexpected frame {m['t']!r}")
        self.c["rows"] += 1
        predict = m["want"] == "predict"
        try:
            pos, opp = self._decode_pair(m) if predict else (self._decode(m), None)
        except ValueError as e:                         # (WireError, OppMapError)
            self._error(f"{type(e).__name__}: {e}")
            return self._val(m, None, None)
        (self.predicting if predict else self.waiting)[group].append(Row(at, m, pos, opp, (*key, "la", int(m["id"]))))
        return ()

    def _finish(self, key, m):
        entry, then, raw = (p := self.pending[key]).entry, p.then, p.raw
        kind, *rest = self.done(m)
        if kind == "target":
            if self.on_target is not None:
                self.on_target(key, *rest)
            return ()
        if p.mode == "advice":
            return ()
        action = rest[0] if kind == "act" else raw
        if entry is not None:
            entry["action"] = action
            entry["look"]["status"] = "looked" if kind == "act" else "raw"
        if then is not None:
            then(action)
        return action

    def done(self, m: dict) -> tuple:
        p = self.pending.pop((str(m["g"]), m["s"], int(m["q"])))
        if m.get("worlds"):                             # the worker may have added candidates
            p.cand = [int(i) for i in m.get("cand", p.cand)]
            if p.entry is not None:
                p.entry["look"]["cand"] = p.cand
        info = {k: m.get(k) for k in ("rows", "steps", "finished", "refused", "cut", "ms", "check") if k in m}
        info["wait_ms"] = 1000 * (time.monotonic() - p.t0)
        self.c["steps"] += m.get("steps") or 0
        reason = m.get("skipped")
        kept = probs = None
        if not reason:
            try:
                kept, probs = looked(p.policy, p.cand, m["worlds"], p.cfg)
            except Incomplete:
                reason = f"incomplete:{m.get('cut')}"
            except (ValueError, TypeError) as e:
                reason = f"error:{e}"
        if reason and reason.startswith("error"):
            self._error(reason)
            reason = "error"
        if reason:
            self.skipped[reason] += 1
            self.c["raw"] += 1
            out = ("fallback", reason, info)
        else:
            self.c["looked"] += 1
            if (G := self.games.get(str(m["g"]))) and G.rules in self.sheets:
                self.sheets[G.rules]["looked"] += 1
            self.ms.append(float(m.get("ms") or 0))
            if p.mode == "advice":
                prior = p.policy[kept]
                info["differs"] = int(np.argmax(probs)) != int(np.argmax(prior))
                info["gain"] = gain(prior, probs, p.cfg["temperature"])
                out = ("target", *select.target(kept, probs), info)
            else:
                rng = np.random.default_rng(int.from_bytes(_digest(f"{p.seed}|choice")[:16], "big"))
                out = ("act", select.choose(p.policy, kept, probs, p.sampling, rng), info)
        if self.keep is not None:
            self.keep.append({"game_seed": self.games[str(m["g"])].seed, "g": str(m["g"]), "s": m["s"], "q": int(m["q"]), "mode": p.mode, "seed": p.seed,
                              "sampling": p.sampling, "value": p.value, "cand": p.cand, "prior": p.policy[p.cand].tolist(),
                              "worlds": m.get("worlds"), "kept": None if reason else kept.tolist(),
                              "probs": None if reason else probs.tolist(), "raw": p.raw, "reason": reason,
                              "action": out[1] if out[0] == "act" else p.raw, **info})
        return out

    def _error(self, text: str) -> None:
        if len(self.errors) < 20:
            self.errors.append(text)

    @staticmethod
    def has_index(answer) -> bool:
        """Whether an answer plays a move (see the module docstring)."""
        return any(not isinstance(x, dict) for x in answer) if isinstance(answer, tuple) else not (
            answer is None or isinstance(answer, dict))

    # ---- the model's answers
    @staticmethod
    def _decode(m: dict, block=None, n=None):
        from vespasian.rsenc import wire

        a = wire.decode(bytes(m["enc"] if block is None else block))
        a.n = int(m["n"] if n is None else n)
        a.kind = "turn"
        return a

    def _decode_pair(self, m: dict):
        from vespasian.model5.opp import opp_arrays

        cut = int(m["split"])                           # my position, then the opponent's
        theirs = self._decode(m, m["enc"][cut:], m["on"])
        return self._decode(m, m["enc"][:cut]), opp_arrays(theirs, m["otk"], m["tk"], m["on"])

    def groups(self) -> list:
        return [g for g, rows in self.waiting.items() if rows]

    def rows(self, group) -> list:
        return self.waiting.pop(group, [])

    @staticmethod
    def _val(m: dict, v, top) -> dict:
        return {"t": "la_val", "w": m["w"], "q": m["q"], "id": m["id"], "v": v, "top": top}

    @staticmethod
    def _best(logits, k: int):
        """The k best options with their log-probabilities, or None when a score is not a finite number."""
        x = np.asarray(logits, np.float64)
        if not np.isfinite(x).all():
            return None
        x = x - x.max()
        lp = x - np.log(np.exp(x).sum())
        return [[i, float(lp[i])] for i in _top(lp, k)]

    def answer(self, rows: list, logits, value, first: int, answers: list) -> None:
        if not rows:
            return
        logits = logits.detach()[first:first + len(rows)].float().cpu().numpy()
        value = value.detach()[first:first + len(rows)].float().cpu().numpy()
        for r, lg, v in zip(rows, logits, value):
            m = r.m
            top = None if m["want"] == "value" else self._best(lg[:int(m["n"])], int(m["m"]))
            ok = m["want"] != "policy" and np.isfinite(v)
            answers[r.at] = self._val(m, min(1.0, max(0.0, float(v))) if ok else None, top)

    def predict(self, run, answers: list) -> None:
        for group in [g for g, rows in self.predicting.items() if rows]:
            rows = self.predicting.pop(group)
            logits = run(group, [r.pos for r in rows], [r.opp for r in rows], [r.key for r in rows])
            for r, lg in zip(rows, logits.detach().float().cpu().numpy()):
                answers[r.at] = self._val(r.m, None, self._best(lg[:int(r.m["on"])], int(r.m["m"])))

    # ---- what happened
    def summary(self) -> dict:
        ms = np.asarray(self.ms) if self.ms else None
        return {"decisions": self.c["started"] + self.skipped["top_prob"], "looked": self.c["looked"], "raw": self.c["raw"], "lost": self.c["lost"], "skipped": dict(self.skipped),
                "by_sheets": {k: dict(v) for k, v in sorted(self.sheets.items(), reverse=True)}, "rows": self.c["rows"], "steps": self.c["steps"], "stale": self.c["stale"], "errors": list(self.errors),
                "ms_mean": None if ms is None else float(ms.mean()),
                "ms_p90": None if ms is None else float(np.percentile(ms, 90))}
