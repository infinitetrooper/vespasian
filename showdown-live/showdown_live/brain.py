"""The bot's brain: the model, one forward pass per decision, and the move choice (docs/verification/phase-8.md,
Part C and reading 10; checks 8.4b, 8.5a, 8.6, 8.8b).

    Brain(model, *, mode="trimmed", games_dir, chat=True, seed=0, look_ahead=None, lock=None)
        look_ahead: look_ahead.settings(...), or None: every decision is the one forward pass described here, and the
        module look_ahead.py, which describes the rest, is not even loaded
        .decide(head, block) -> reply
            head  {"t": "decide", "g": room id, "q": decision number, "n": legal count, "kind": "preview" | "turn",
                   "turn": turn number (0 at preview)}; block = the Rust encoder's wire block (a VESB frame's body)
            reply {"t": "act", "g", "q", "i", "value", "chat"} and no other key
                  i: the chosen legal index (0 <= i < n); value: the value output (the win chance, 0-1);
                  chat: "I think I win X%" or None
        The block is decoded with vespasian.rsenc.wire.decode and collated with vespasian.model5.batch.collate5, as
        the self-play actor does; the model is wrapped in 5.12's PassCounter and given batch["_keys"] = [(g, "bot",
        q)], so every forward pass is counted against its decision. A decision with n > 1 gets exactly one forward
        pass and the action is drawn from that pass alone with .choose = vespasian.model.sampling.choose (the
        function 2.8 measured) in .mode: "trimmed" by default [C4], "top" = the favourite. A decision with n == 1 is
        answered i = 0 with no pass, value None and no chat (the bot normally never asks).
        Chat (when chat=True): the win-chance line at the game's preview decision and at the first model decision
        of each turn; None at every other decision.
        Writes one line per decision to <games_dir>/<g>/odds.jsonl: {"q", "n", "kind", "turn", "probs" (the policy's
        probabilities over the legal options), "value", "mode", "i", "passes"}. The odds go nowhere else: the reply
        carries only the index, the value and the chat text; nothing else is written.
        .profile   the model's input profile (model.input_profile, set by vespasian/league/sources.py) with absolute paths,
                   or None; the bot client asks for it and loads that model's odds. A closed-sheet game is on inputs
                   the model never trained on ("off_training" in odds.jsonl) unless its profile plays closed sheets
        .use(model)   plays with another model, and its profile, from now on (run.py: only between games)
        lock: shared by the brains of one process, so that one forward pass runs at a time
        .counter (the PassCounter), .played ([{"key", "n", "action", "mode"}], for one_pass_report), .model
    serve(brain, host="127.0.0.1", port=0) -> BrainServer (.host, .port, .close())
        answers each VESB frame (bridge protocol) with a VESP reply, over TCP on the loopback address only (any other
        host is refused). A frame that cannot be answered gets {"t": "error", "g", "q", "error"}. {"t": "ping"} gets
        {"t": "pong"}; {"t": "profile"} gets {"t": "profile", "profile": Brain.profile} (with the engine's settings
        as "look_ahead" when it is on).

The bot's process imports no trainer, ring, actor, run or training store (8.8b): this module uses only the model,
the batch, the wire decoder, the counter and the sampler.
"""
from __future__ import annotations

import json
import math
import re
import socket
import threading
from pathlib import Path

import torch

from showdown_live.chat import win_chance_text
from vespasian.bridge import protocol
from vespasian.model.sampling import MODES, choose, full_probs
from vespasian.model5.batch import collate5
from vespasian.model5.onepass import PassCounter
from vespasian.rsenc import wire

ROOT = Path(__file__).resolve().parents[2]
BOT_SIDE = "bot"
PLAY_MODES = ("trimmed", "top")        # the bot never plays with the training distribution [C4]
LOOPBACK = ("127.0.0.1", "::1")
_ROOM = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_\-]{0,199}$")


def _located(profile: dict | None) -> dict | None:
    return profile and {**profile, **{k: profile[k] and str(ROOT / profile[k]) for k in ("buckets", "sets")}}


class BrainError(RuntimeError):
    """A decision the brain cannot answer correctly (a bad head, a block that does not decode, a non-finite output)."""


class Brain:
    def __init__(self, model, *, mode: str = "trimmed", games_dir, chat: bool = True, seed: int = 0,
                 look_ahead: dict | None = None, lock=None):
        self.lock = lock or threading.Lock()
        if mode not in PLAY_MODES:
            raise ValueError(f"unknown play mode {mode!r} (expected one of {PLAY_MODES})")
        assert mode in MODES
        self.use(model)
        self.mode = mode
        self.choose = choose
        self.chat = bool(chat)
        self.games_dir = Path(games_dir)
        self.seed = int(seed)
        self.gen = torch.Generator().manual_seed(self.seed)
        self.played: list[dict] = []
        self._chatted: dict[str, set] = {}
        self.look_ahead = self.looks = None
        if look_ahead:
            from showdown_live import look_ahead as la

            self.look_ahead, self.looks = la.engine(look_ahead), la.Looks(self, look_ahead)

    def use(self, model) -> None:
        """Every decision from now on is this model's. For between games."""
        with self.lock:
            self.model = model
            self.profile = _located(getattr(model, "input_profile", None))
            self.counter = PassCounter(model).eval()

    # ------------------------------------------------------------------------------------------------ one decision
    def _head(self, head: dict):
        try:
            g, q, n = str(head["g"]), int(head["q"]), int(head["n"])
        except (KeyError, TypeError, ValueError) as e:
            raise BrainError(f"bad decide head {head!r}: {e}") from None
        if not _ROOM.match(g):
            raise BrainError(f"bad room id {g!r}")
        kind = str(head.get("kind") or "turn")
        if kind in ("move", "switch"):   # the legal list's kinds (engine/src/actions.js): a decision inside a turn
            kind = "turn"
        if kind not in ("preview", "turn"):
            raise BrainError(f"bad decision kind {kind!r}")
        rules = str(head.get("rules") or "open")
        if rules not in ("open", "closed"):
            raise BrainError(f"bad rules {rules!r}")
        turn = int(head.get("turn") or 0)
        if n < 1:
            raise BrainError(f"game {g} q {q}: legal count {n}")
        return g, q, n, kind, turn, rules

    def write(self, g: str, line: dict) -> None:
        d = self.games_dir / g
        d.mkdir(parents=True, exist_ok=True)
        with (d / "odds.jsonl").open("a") as f:
            f.write(json.dumps(line) + "\n")

    def _chat_now(self, g: str, kind: str, turn: int) -> bool:
        if not self.chat:
            return False
        done = self._chatted.setdefault(g, set())
        key = ("preview", 0) if kind == "preview" else ("turn", turn)
        if key in done:
            return False
        done.add(key)
        return True

    def decide(self, head: dict, block) -> dict:
        with self.lock:
            return self._decide(head, block)

    def _decide(self, head: dict, block) -> dict:
        g, q, n, kind, turn, rules = self._head(head)
        key = (g, BOT_SIDE, q)
        # a closed-sheet game is played on inputs V1 never trained on (user decision 2026-12-18): its odds lines say
        # so, as its other records do. A model that plays closed sheets by its guesses trained on them.
        tag = {"rules": rules, "off_training": rules == "closed" and (self.profile or {}).get("closed") != "believed"}
        if n == 1:   # forced: no model call
            self.played.append({"key": key, "n": 1, "action": 0, "mode": self.mode})
            self.write(g, {"q": q, "n": 1, "kind": kind, "turn": turn, "probs": [1.0], "value": None,
                           "mode": self.mode, "i": 0, "passes": self.counter.passes_for(key), **tag})
            return {"t": "act", "g": g, "q": q, "i": 0, "value": None, "chat": None}
        try:
            a = wire.decode(bytes(block))
        except wire.WireError as e:
            raise BrainError(f"game {g} q {q}: the block does not decode: {e}") from None
        a.n = n
        # as the training actor (vespasian.model5.frames.Frames5.position): the kind is read from the block itself
        a.kind = "preview" if a["preview_mask"].any() else "turn"
        if a.kind != kind:
            raise BrainError(f"game {g} q {q}: the head says {kind!r} but the block is a {a.kind!r} position")
        batch = collate5([a])
        batch["_keys"] = [key]
        with torch.no_grad():
            out = self.counter(batch, predict=False)
        logits = out.logits.detach()[0, :n].float().cpu()
        value = float(out.value.detach()[0].float().cpu())
        if not (math.isfinite(value) and bool(torch.isfinite(logits).all())):
            raise BrainError(f"game {g} q {q}: the model's output is not finite (value {value})")
        probs = full_probs(logits)
        i = int(self.choose(probs, self.mode, self.gen))
        if not 0 <= i < n:
            raise BrainError(f"game {g} q {q}: chose {i} of {n}")
        self.played.append({"key": key, "n": n, "action": i, "mode": self.mode})
        text = win_chance_text(value) if self._chat_now(g, kind, turn) else None
        line = {"q": q, "n": n, "kind": kind, "turn": turn, "probs": [float(p) for p in probs.tolist()],
                "value": value, "mode": self.mode, "i": i, "passes": self.counter.passes_for(key), **tag}
        reply = {"t": "act", "g": g, "q": q, "i": i, "value": value, "chat": text}
        if self.looks is not None and head.get("look"):
            if head["look"] is True:
                return self.looks.begin(line, reply, self.played[-1])
            line["look_ahead"] = {"reason": str(head["look"])[:200]}
        self.write(g, line)
        return reply


# ---------------------------------------------------------------------------------------------------- the link
class BrainServer:
    def __init__(self, brain: Brain, host: str, port: int):
        if host not in LOOPBACK:
            raise ValueError(f"the brain listens on the loopback address only (127.0.0.1 or ::1), not {host!r}")
        self.brain = brain
        fam = socket.AF_INET6 if ":" in host else socket.AF_INET
        self.sock = socket.socket(fam, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind((host, int(port)))
        self.sock.listen(8)
        self.sock.settimeout(0.25)   # so close() is seen promptly (a blocked accept is not woken by close on macOS)
        self.host = host
        self.port = self.sock.getsockname()[1]
        self._closed = threading.Event()
        self._conns: set = set()
        self._t = threading.Thread(target=self._accept, name="brain-accept", daemon=True)
        self._t.start()

    def _accept(self):
        while not self._closed.is_set():
            try:
                c, _addr = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            c.setblocking(True)
            self._conns.add(c)
            threading.Thread(target=self._serve, args=(c,), name="brain-conn", daemon=True).start()

    def closed(self) -> bool:
        return self._closed.is_set()

    def reply(self, m) -> dict:
        if not isinstance(m, dict):
            return {"t": "error", "error": "not an object"}
        if m.get("t") == "ping":
            return {"t": "pong"}
        if m.get("t") == "profile":
            look = getattr(self.brain, "look_ahead", None)
            return {"t": "profile", "profile": getattr(self.brain, "profile", None), **({"look_ahead": look} if look else {})}
        if m.get("t") != "decide" or "enc" not in m:
            return {"t": "error", "g": m.get("g"), "q": m.get("q"), "error": "expected a decide frame with a block"}
        head = {k: v for k, v in m.items() if k != "enc"}
        try:
            return self.brain.decide(head, m["enc"])
        except (BrainError, ValueError) as e:
            return {"t": "error", "g": m.get("g"), "q": m.get("q"), "error": str(e)[:500]}

    def _serve(self, c: socket.socket):
        dec = protocol.FrameDecoder()
        try:
            if getattr(self.brain, "looks", None) is not None:
                from showdown_live import look_ahead

                return look_ahead.serve(self, c)
            while not self._closed.is_set():
                data = c.recv(1 << 16)
                if not data:
                    return
                for m in dec.feed(data):
                    c.sendall(protocol.encode(self.reply(m)))
        except (OSError, protocol.FrameError):
            return
        finally:
            self._conns.discard(c)
            try:
                c.close()
            except OSError:
                pass

    def close(self):
        self._closed.set()
        try:
            self.sock.close()
        except OSError:
            pass
        for c in list(self._conns):
            try:
                c.shutdown(socket.SHUT_RDWR)
                c.close()
            except OSError:
                pass
        self._t.join(timeout=5)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


def serve(brain: Brain, host: str = "127.0.0.1", port: int = 0) -> BrainServer:
    return BrainServer(brain, host, port)


__all__ = ["Brain", "BrainError", "BrainServer", "serve", "PLAY_MODES", "BOT_SIDE"]
