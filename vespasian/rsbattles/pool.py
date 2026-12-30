"""Many battles per call (battles/, docs/battles.md).

    pool = Pool(threads=4)                  one set of games. `profile`: the input profile, as vespasian.models.profile() gives it
                                            (default: MD V2's); every player's inputs are made with it
    batch = pool.step(answers, games)       gives the answers, starts the games, and plays each of these games on until it waits for
                                            the model or ends. Python's lock is free meanwhile, so another thread can run the model on
                                            the decisions of the step before. One step at a time per pool
        answers     (game, q, choice) rows, or an array of dtype ANSWER, for any of the decisions that wait
        games       dicts {id, seed, teams: (p1, p2) packed, closed, training = True, shuffle = True, record = False}. id: a number of
                    the caller's (0 to 2^64 - 1). training: names are hidden in a quarter of the games, by the seed
        ValueError  an answer or a game that can't be; nothing was played
    batch.rows      an array of dtype ROW, a row per new decision: game, side (0, 1), kind (KINDS), round (what is asked of both
                    players at one moment has one), q (the decision's number in its game, from 1), n (its choices), hidden
    batch.block(i)  its input rows (vespasian.rsenc.wire reads them), a view that lasts as long as the batch
    batch.places(i) its 12 token keys ('own:<species>', 'opp:<species>', '')
    batch.ends      the end frame of each game that ended (engine/src/worker.js); reason 'crash' comes with its `error`
    batch.forced    how many choices were the only one: they are made without the model
    len(pool)       the games being played

What comes back is the same for any number of threads.

    Server(batch_policy, scheduler, ...)    the pool behind BridgeServer's match mode: a scheduler and a batch policy of
                                            vespasian.selfplay.actor work with it unchanged (league/trainer5.py, rust_game_threads)
"""
from __future__ import annotations

import ctypes
import gzip
import json
from concurrent.futures import Future, ThreadPoolExecutor
from functools import cached_property, lru_cache

import numpy as np

from vespasian.rsbattles.build import LIBRARY, build_hash
from vespasian.rsenc.build import ROOT

ANSWER = np.dtype([("game", "<u8"), ("q", "<u4"), ("choice", "<u4")])
ROW = np.dtype([("game", "<u8"), ("at", "<u8"), ("len", "<u4"), ("round", "<u4"), ("q", "<u4"), ("n", "<u4"), ("side", "u1"),
                ("kind", "u1"), ("hidden", "u1")], align=True)
KINDS = ("move", "switch", "preview")
SIDES = ("p1", "p2")
PROFILE = {"buckets": "data/packs/md-v2/buckets.json.gz", "sets": "data/packs/md-v2/sets.json.gz"}


class _Out(ctypes.Structure):
    _fields_ = [(f"{p}{name}", ctypes.c_void_p if not p else ctypes.c_uint64)
                for name in ("rows", "blocks", "places", "ends", "error") for p in ("", "n_")] + [("forced", ctypes.c_uint64)]


@lru_cache(maxsize=1)
def library() -> ctypes.CDLL:
    if not LIBRARY.exists():
        raise RuntimeError(f"{LIBRARY} does not exist: python -m vespasian.rsbattles.build")
    lib = ctypes.CDLL(str(LIBRARY))
    lib.vb_build_hash.restype = ctypes.c_char_p
    if lib.vb_build_hash().decode() != build_hash():
        raise RuntimeError(f"{LIBRARY} was built from other sources: python -m vespasian.rsbattles.build")
    ptr, n = ctypes.c_void_p, ctypes.c_uint64
    lib.vb_open.argtypes = [ctypes.c_char_p, n, ctypes.c_char_p, n, ctypes.c_char_p, n, ctypes.c_uint32, ctypes.POINTER(ptr)]
    lib.vb_open.restype = ptr
    lib.vb_step.argtypes = [ptr, ptr, n, ctypes.c_char_p, n]
    lib.vb_step.restype = ctypes.POINTER(_Out)
    lib.vb_games.argtypes, lib.vb_games.restype = [ptr], n
    for f in (lib.vb_free, lib.vb_free_text, lib.vb_close):
        f.argtypes, f.restype = [ptr], None
    return lib


class _Memory:
    """What a step gave, freed when nothing looks at it any more."""

    def __init__(self, lib, out) -> None:
        self._lib, self.out = lib, out

    def __del__(self) -> None:
        self._lib.vb_free(self.out)


class Batch:
    def __init__(self, memory: _Memory) -> None:
        self._memory = memory
        self.forced = memory.out.contents.forced
        self.rows = np.frombuffer(self._view("rows", ROW.itemsize), dtype=ROW)
        self.blocks = self._view("blocks")
        self.ends = [json.loads(line) for line in bytes(self._view("ends")).splitlines()]

    def _view(self, name: str, size: int = 1) -> memoryview:
        o = self._memory.out.contents
        n = getattr(o, f"n_{name}") * size
        if not n:
            return memoryview(b"")
        held = (ctypes.c_uint8 * n).from_address(getattr(o, name))
        held.memory = self._memory  # (whoever has the view keeps it)
        return memoryview(held).cast("B").toreadonly()

    @cached_property
    def _places(self) -> list[str]:
        return bytes(self._view("places")).decode().split("\n")

    def block(self, i: int) -> memoryview:
        row = self.rows[i]
        return self.blocks[int(row["at"]):int(row["at"]) + int(row["len"])]

    def places(self, i: int) -> list[str]:
        return self._places[i].split("\t")

    def __len__(self) -> int:
        return len(self.rows)


class Pool:
    def __init__(self, threads: int, profile: dict | None = None) -> None:
        self._pool = None
        self._lib = library()
        profile = profile or PROFILE
        if not profile["sets"] or profile.get("closed", "believed") != "believed":
            raise ValueError("the pool's players fill in the likeliest hidden sets of a closed game: the profile needs set odds and closed "
                             "\"believed\"")
        texts = [str(ROOT).encode()] + [gzip.decompress((ROOT / profile[k]).read_bytes()) for k in ("buckets", "sets")]
        error = ctypes.c_void_p()
        pool = self._lib.vb_open(*(x for t in texts for x in (t, len(t))), threads, ctypes.byref(error))
        if not pool:
            why = ctypes.string_at(error).decode()
            self._lib.vb_free_text(error)
            raise RuntimeError(f"the pool can't be opened: {why}")
        self._pool = pool

    def _open(self) -> int:
        if self._pool is None:
            raise RuntimeError("the pool is closed")
        return self._pool

    def step(self, answers=(), games=()) -> Batch:
        if not isinstance(answers, np.ndarray):
            answers = np.array([tuple(a) for a in answers], dtype=ANSWER)
        if answers.dtype != ANSWER:
            raise ValueError(f"answers of dtype {answers.dtype}")
        answers = np.ascontiguousarray(answers)
        new = json.dumps([{"training": True, "shuffle": True, "record": False, **g} for g in games]).encode()
        batch = Batch(_Memory(self._lib, self._lib.vb_step(self._open(), answers.ctypes.data, len(answers), new, len(new))))
        if error := bytes(batch._view("error")):
            raise ValueError(error.decode())
        return batch

    def __len__(self) -> int:
        return self._lib.vb_games(self._open())

    def close(self) -> None:
        if self._pool:
            self._lib.vb_close(self._pool)
            self._pool = None

    __del__ = close


class Server:
    """A pool with the face of vespasian.bridge.server.BridgeServer's match mode: `batch_policy(msgs) -> indices` gets every waiting
    decision as a decide frame, `scheduler.next_game(0)` gives the games (as many as `games` at a time), and its on_begin and on_end
    hear of them. All of a game's players are the model's ('py'); rules and purpose are the server's unless the game names its own.

    `beside`: the games are played on in a thread of their own while the policy answers. They then fall into two halves by themselves: one
    half's decisions are answered while the other half plays on, and they swap when both are done. Scheduler and policy are called from
    the pumping thread only, and in an order that no timing changes."""

    def __init__(self, batch_policy, scheduler, *, threads: int, games: int, profile: dict | None = None, rules: str = "open",
                 purpose: str = "training", beside: bool = False) -> None:
        self.batch_policy, self.scheduler, self.games = batch_policy, scheduler, games
        self.threads, self.profile, self.rules, self.purpose = threads, profile, rules, purpose
        self.pool: Pool | None = None
        self.batch: Batch | None = None     # its decisions wait for the policy
        self.beside = beside
        self.thread: ThreadPoolExecutor | None = None
        self.step: Future | None = None     # beside: the step that is being played
        self.names: dict[int, object] = {}  # the scheduler's name of each game
        self.started = 0
        self.going = False
        self.c = {"replies": 0, "forced": 0, "begins": 0, "games_finished": 0, "ends": {}}

    def __enter__(self) -> "Server":
        self.start()
        return self

    def __exit__(self, *exc) -> None:
        self.stop()

    def start(self) -> None:
        self.pool = Pool(self.threads, self.profile)
        if self.beside:
            self.thread = ThreadPoolExecutor(1)

    def wait_ready(self, timeout_s: float = 0.0) -> None:
        """(the pool is ready once it is made)"""

    def go(self) -> None:
        self.going = True

    def stop(self) -> None:
        if self.thread is not None:
            self.thread.shutdown()          # (the pool closes after its last step)
            self.thread = self.step = None
        if self.pool is not None:
            self.pool.close()
        self.pool = self.batch = None
        self.names.clear()

    def totals(self) -> dict:
        return {**self.c, "ends": dict(self.c["ends"]), "decisions": self.c["replies"] + self.c["forced"], "bridged": self.c["replies"],
                "open_games": len(self.names)}

    def _game(self, g: dict) -> dict:
        if set(g["players"].values()) != {"py"} or g.get("la"):
            raise ValueError(f"game {g['g']}: every player here is the model's, without look-ahead")
        if set((g.get("inputs") or {}).values()) - {(self.profile or {}).get("name")}:
            raise ValueError(f"game {g['g']} names other inputs: every player's are made with the pool's profile")
        rules, purpose = g.get("rules", self.rules), g.get("purpose", self.purpose)
        if rules not in ("open", "closed") or purpose not in ("training", "evaluation"):
            raise ValueError(f"game {g['g']}: bad rules {rules!r} or purpose {purpose!r}")
        self.started += 1
        self.names[self.started] = g["g"]
        self.c["begins"] += 1
        self.scheduler.on_begin({"t": "begin", "w": 0, "g": g["g"]})
        return {"id": self.started, "seed": g["seed"] & 0xFFFFFFFF, "teams": [g["teams"][s] for s in SIDES],
                "closed": rules == "closed", "training": purpose == "training",
                "shuffle": bool(g.get("shuffle")), "record": bool(g.get("record"))}

    def _answers(self):
        """The policy's answers to the decisions that wait."""
        b = self.batch
        if b is None or not len(b):
            return ()
        msgs = [{"t": "decide", "w": 0, "g": self.names[g], "s": SIDES[side], "q": q, "kind": KINDS[kind], "rq": rq, "n": n,
                 "hidden": bool(hidden), "tk": b.places(i), "enc": bytes(b.block(i))}
                for i, (g, _, _, rq, q, n, side, kind, hidden) in enumerate(b.rows.tolist())]
        choices = list(self.batch_policy(msgs))
        if len(choices) != len(msgs):
            raise RuntimeError(f"batch_policy returned {len(choices)} answers for {len(msgs)} decide frames")
        answers = np.empty(len(msgs), dtype=ANSWER)
        answers["game"], answers["q"], answers["choice"] = b.rows["game"], b.rows["q"], choices
        self.c["replies"] += len(msgs)
        return answers

    def _new(self) -> list[dict]:
        most = -(-self.games // 2) if self.beside else self.games  # (each half starts its own)
        new = []
        while self.going and len(new) < most and len(self.names) < self.games and (g := self.scheduler.next_game(0)) is not None:
            new.append(self._game(g))
        return new

    def _take(self, batch: Batch) -> None:
        self.batch = batch
        self.c["forced"] += batch.forced
        for end in batch.ends:
            reason = end["reason"]
            self.c["ends"][reason] = self.c["ends"].get(reason, 0) + 1
            self.c["games_finished"] += reason in ("win", "tie", "turncap")
            self.scheduler.on_end({**end, "w": 0, "g": self.names.pop(int(end["g"]))})

    def pump(self, timeout: float = 0.0) -> None:
        """Has the waiting decisions answered, and plays on. Every game of a step plays until it waits or ends, so a batch has all there
        is to ask of them."""
        answers = self._answers()
        if not self.beside:
            return self._take(self.pool.step(answers, self._new()))
        done = None if self.step is None else self.step.result()
        self.step = self.thread.submit(self.pool.step, answers, self._new())
        self.batch = None
        if done is not None:  # (after the submit: the next half plays on while the ended games are written down)
            self._take(done)
