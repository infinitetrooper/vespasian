"""The bot's look-ahead on the brain's side (docs/think-ahead-plan.md, LA5). Loaded only when it is on: at depth 0 the brain
is exactly the brain without it.

    settings(text, block, model=None) -> dict | None     what `--look-ahead` and the model's own "look_ahead" block ask for:
        text None: the block's `play` part, off without one. "off" or "0": off. A number: that depth. "key=value,...": these
        keys over the block's (vespasian/lookahead/settings.py PLAY). No budget_ms, or 0, means BUDGET_MS: a look-ahead of
        the bot always has a time limit. Refused names what is wrong
    engine(cfg) -> dict                                  the part the bot client needs (it runs the simulated turns)
    Looks(brain, cfg)                                    the look-aheads of one Brain
    serve(server, conn)                                  one client's frames, for BrainServer: decisions first, then the rows
                                                         that are waiting, one forward pass between two looks at the socket

What goes over the link, for a turn decision (g, q), and for the team-preview decision when `preview` is above 0. The raw policy has answered it before any of this, as at depth 0: the
win chance that is said and saved is the raw one, and so is the move whenever something is missing.

    decide {..., "look": true}  ->  la {g, q, cand, value, seed, prior?, i, chat}      i: the raw policy's move
    la_eval {g, q, id, want, n, m, ...} + block  ->  la_val {g, q, id, v, top}     the rows of a round are answered from shared
                                                       forward passes (up to ROWS each)
    la_done {g, q, worlds, skipped, ...}  ->  act {g, q, i, ...}                   the move from the table
    la_played {g, q, i}                      no answer: the move that was sent. Only now odds.jsonl gets its line
    la_end {g}                               no answer: the game is over

    decide {..., "look": "budget"}: the client had no time left for one; an ordinary answer, and the reason in odds.jsonl.
"""
from __future__ import annotations

import hashlib
import json
import select

import torch

from showdown_live import Refused
from vespasian.bridge import protocol
from vespasian.lookahead import settings as look_settings
from vespasian.lookahead.driver import ENGINE_KEYS, Driver

BUDGET_MS = 5000
BUDGET_MOST_MS = 30_000           # a turn is played by Showdown itself after 55 s or less
ROWS = 32                         # rows of one forward pass
SIDE = "bot"
FRAMES = ("la_eval", "la_done", "la_played", "la_end")


def settings(text: str | None, block: dict | None, model=None) -> dict | None:
    own = dict((block or {}).get("play") or {})
    if text is not None:
        text = text.strip()
        if text in ("off", "0"):
            return None
        given = {"depth": int(text)} if text.isdigit() else {}
        for part in [] if given else text.split(","):
            key, eq, value = (x.strip() for x in part.partition("="))
            if not eq or not key or key in given:
                raise Refused(f"--look-ahead {text!r}: write off, a depth from 1 to 3, or key=value,... with each key once")
            try:
                given[key] = json.loads(value)
            except ValueError:
                given[key] = value
        own.update(given)
        if "depth" not in own:
            raise Refused(f"--look-ahead {text!r}: this model has no look-ahead of its own, so a depth is needed (depth=1)")
    try:
        cfg = look_settings.play({"play": own})
    except ValueError as e:                              # SettingsError names the key
        raise Refused(f"--look-ahead: {e}") from None
    if cfg is None:
        return None
    cfg["budget_ms"] = cfg["budget_ms"] or BUDGET_MS
    if cfg["budget_ms"] > BUDGET_MOST_MS:
        raise Refused(f"--look-ahead: budget_ms {cfg['budget_ms']} is too long for a Showdown game (at most {BUDGET_MOST_MS})")
    if cfg["opp_model"] == "predict" and model is not None:
        from vespasian.league import model_api

        if model_api.config_of(model).get("predict") is False:
            raise Refused("--look-ahead: opp_model 'predict' needs a model with the prediction head")
    return cfg


def engine(cfg: dict) -> dict:
    return {k: cfg[k] for k in ENGINE_KEYS}


class Looks:
    def __init__(self, brain, cfg: dict):
        self.brain, self.cfg = brain, dict(cfg)
        self.keep: list = []                             # the driver's record of the look-ahead that has just ended
        self.driver = Driver(keep=self.keep)
        self.open: dict = {}                             # (g, q) -> {line, reply (the raw one), played, record}

    # ---- the decision's own answer
    def begin(self, line: dict, reply: dict, played: dict) -> dict:
        """The answer to a decision that wants a look-ahead: its odds.jsonl line, its raw answer, its entry in Brain.played."""
        g, q = reply["g"], reply["q"]
        if g not in self.driver.games:
            seed = int.from_bytes(hashlib.sha256(f"{self.brain.seed}|{g}".encode()).digest()[:6], "big")
            self.driver.open({"g": g, "seed": seed}, {SIDE: self.cfg})
        kind = "preview" if line["kind"] == "preview" else "move"
        frame = self.driver.decide({"g": g, "s": SIDE, "q": q, "w": 0, "kind": kind}, line["probs"], reply["value"],
                                   self.brain.mode, raw=reply["i"], entry=played)
        if not isinstance(frame, dict):                  # skip_top_prob
            self.brain.write(g, {**line, "look_ahead": {"reason": "top_prob"}})
            return reply
        for old in [k for k in self.open if k[0] == g]:  # (its la_played never came)
            self._played(*old, None)
        self.open[g, q] = {"line": line, "reply": reply, "played": played, "record": None}
        return {**{k: frame[k] for k in ("cand", "value", "seed", "prior") if k in frame}, "t": "la", "g": g, "q": q, "i": reply["i"],
                "chat": reply["chat"]}

    # ---- the other frames
    def frame(self, m: dict) -> dict | None:
        """The answer to a frame that is not a row, if it has one."""
        g, q = str(m.get("g")), int(m.get("q") or 0)
        if m["t"] == "la_done":
            return self._done(g, q, m)
        if m["t"] == "la_played":
            self._played(g, q, int(m["i"]))
        else:
            self._end(g)
        return None

    def wanted(self, m: dict) -> bool:
        return (str(m["g"]), SIDE, int(m["q"])) in self.driver.pending

    def _done(self, g, q, m):
        entry = self.open.get((g, q))
        if entry is None:
            return None
        self.keep.clear()
        i = self.driver.frame({**m, "g": g, "q": q, "s": SIDE}, None, 0)
        entry["record"] = self.keep[-1] if self.keep else None
        self.keep.clear()
        return {**entry["reply"], "i": entry["reply"]["i"] if i == () else int(i)}

    def _played(self, g, q, i):
        entry = self.open.pop((g, q), None)
        if entry is None:
            return
        rec = entry["record"] or {}
        raw = entry["reply"]["i"]
        i = raw if i is None else i
        reason = rec.get("reason") if rec else "lost"
        if not reason and i != rec["action"]:
            reason = "late"                              # the table's move came after the time was up
        look = {k: rec.get(k) for k in ("cand", "worlds", "kept", "probs", "rows", "steps", "cut", "ms", "wait_ms")}
        for p in [k for k in self.driver.pending if k[:3] == (g, SIDE, q)]:
            del self.driver.pending[p]
        entry["played"]["action"] = i
        if reason:
            entry["played"]["look"]["status"] = "raw"
        self.brain.write(g, {**entry["line"], "i": i, "look_ahead": {"raw": raw, "reason": reason, **look}})

    def _end(self, g):
        for key in [k for k in self.open if k[0] == g]:
            self._played(*key, None)
        self.driver.close(g)

    def rows(self, rows: list) -> list:
        """One forward pass (and one of the prediction head) for the rows of look-aheads that are still open."""
        answers: list = [None] * len(rows)
        for at, m in enumerate(rows):
            a = self.driver.frame({**m, "g": str(m["g"]), "s": SIDE, "w": 0}, "m", at)
            if isinstance(a, dict):
                answers[at] = a
        self.driver.predict(self._predict, answers)
        more = self.driver.rows("m")
        if more:
            batch = self._batch([r.pos for r in more], [r.key for r in more])
            with torch.no_grad():
                out = self.brain.counter(batch, predict=False)
            self.driver.answer(more, out.logits, out.value, 0, answers)
        return [{**a, "g": str(m["g"])} for a, m in zip(answers, rows) if a]

    @staticmethod
    def _batch(positions, keys) -> dict:
        from vespasian.model5.batch import collate5

        batch = collate5(positions)
        batch["_keys"] = list(keys)
        return batch

    def _predict(self, _group, positions, opp, keys):
        from vespasian.league import model_api

        return model_api.predict(self.brain.counter, _Collate, positions, opp, keys)


class _Collate:
    @staticmethod
    def collate(positions, *a, **kw):
        from vespasian.model5.batch import collate5

        return collate5(positions, *a, **kw)


def serve(server, conn) -> None:
    """BrainServer._serve with a look-ahead: the rows of many cells and games share forward passes, and a game's own
    decision never waits for more than one of them."""
    looks, lock = server.brain.looks, server.brain.lock
    dec = protocol.FrameDecoder()
    waiting: list = []
    while not server.closed():
        while not waiting or (conn.fileno() >= 0 and select.select([conn], [], [], 0)[0]):
            data = conn.recv(1 << 16)
            if not data:
                return
            for m in dec.feed(data):
                kind = m.get("t") if isinstance(m, dict) else None
                if kind == "la_eval":
                    waiting.append(m)
                    continue
                if kind in FRAMES:
                    with lock:
                        reply = looks.frame(m)
                else:
                    reply = server.reply(m)
                if reply is not None:
                    conn.sendall(protocol.encode(reply))
        waiting = [m for m in waiting if looks.wanted(m)]
        now, waiting = waiting[:ROWS], waiting[ROWS:]
        if now:
            with lock:
                answers = looks.rows(now)
            conn.sendall(b"".join(protocol.encode(a) for a in answers))
