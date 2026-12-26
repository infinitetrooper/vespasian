"""The Python end of the bridge: TCP server, worker launcher and supervisor (checks 1.5, 1.7).

Python is the TCP server on 127.0.0.1 (the frozen transport, "tcp-loopback" [B5]); each Node worker
(engine/src/worker.js) connects once. One thread runs everything with a selector loop: it accepts
workers, decodes their frames, answers every 'decide' frame with the policy's index at once, and checks
on the worker processes. If a worker process dies, its games are discarded (counted) and a replacement
is launched (architecture.md, "Python <-> Node bridge").

    srv = BridgeServer(cfg, mode="play" | "echo", policy=..., ...)   cfg from vespasian.config.run_config
    with srv:                     # launches cfg["workers"] Node workers at default priority, no pinning
        srv.wait_ready()          # every worker connected and set up (play: its team pool built)
        srv.go()                  # start play / echo
        srv.pump(timeout)         # run the loop once (also called by run_for / run_until)
    counters: srv.totals() and srv.slots[i] (per worker slot: pid, gen, open games, last stats, ...)

Mode "match" (Phase 2) lets Python choose every game and answer decisions in batches:

    srv = BridgeServer(cfg, mode="match", batch_policy=..., scheduler=..., games_per_worker=G)
    batch_policy(msgs) -> list of indices, one per decide frame; called once per loop pass with every
        decide frame that has arrived (many games share one call). An answer of None holds its frame: it is not
        answered or counted now and is offered again on the next pass, before the frames that arrive meanwhile
        (self.held counts these; a frame whose worker is gone or whose game has ended is dropped)
    scheduler.next_game(worker) -> game spec or None; spec {g, seed, teams: {p1, p2} (packed), players:
        {p1, p2} each 'py' | 'random' | 'maxdamage', botSeeds: {p1, p2}, shuffle, record?, inputs?}; each worker
        keeps up to G games in flight; None means "nothing to start now" (asked again on the next pass)
    scheduler.on_begin(msg), scheduler.on_end(msg): the worker's begin and end frames; when a worker
        dies, on_end gets {t:'end', g, reason:'crash', result: None, trace: [], worker_died: True} for each
        of its unfinished games
    srv.run_until(predicate, timeout_s): predicate() (or predicate(srv)); raises TimeoutError in match mode
Look-ahead (docs/think-ahead-plan.md 4.5; only in games whose spec names `la`): the workers' `la_eval` and `la_done` frames
go to batch_policy like decide frames, and an answer may also be a frame (a dict, sent to that worker) or a tuple of
indices and frames (() = nothing to send). vespasian/lookahead/driver.py makes these answers.
Decide frames carry rq, obs, opts, actions and request; end frames carry reason, result and trace
(engine/src/worker.js). Play and echo modes are unchanged.

Phase 3 (U12, check 3.7): `facts={"mode": "verify" | "production", ...}` is passed to every worker as its
`facts` option; in play mode each decide frame then carries the deciding player's facts, and
totals()["fact_decisions"] counts the answered decide frames that carried them.

Phase 4 (check 4.16): `obs4={"rules": "open" | "closed"}` makes play-mode workers draw their teams from the Phase 4
generator and add `obs4` and `opts4` (the deciding player's observation and structured options, engine/src/obs4) to
every decide frame; the policy encodes them (vespasian/bench/throughput4.py).

Phase 4 (check 4.28; decisions.md "Phase 4 encoder in Rust, inside the game workers"):
`encoder={"rules": "open" | "closed", "purpose": "training" | "evaluation", "echo": bool}` makes play-mode workers
encode every decision in Rust (engine/src/encoder4) and send binary 'VESB' decide frames: a small JSON head
{t, w, g, s, q, f, kind, n, hidden} and the wire block, which the policy sees as m["enc"] (bytes; decode it with
vespasian.rsenc.wire.decode). With echo the head also carries gs, obs4, opts4 and facts (tests and identity runs only).
Each worker's hello frame carries its encoder's info; wait_ready raises EncoderMismatch when a worker's schema
identity (schema sha256, schema version, wire version) differs from vespasian.rsenc.wire.expected().
The same option works in match mode (self-play, training and evaluation games): every game's teams are shuffled
first (the game spec's shuffle, from its seed), each 'py' side's decisions with more than one option arrive as VESB
frames with the head {t, w, g, s, q, f, kind, rq, n, hidden} (echo: also gs, obs4, opts4, facts) and m["enc"]; a game
spec may carry purpose ('training' | 'evaluation') and rules ('open' | 'closed') for that game (default: the encoder
option's). With facts={...} the match-mode workers also compute facts for these decisions (inside the arrays). End
frames' trace entries of Python-answered choices then carry a (the index Python sent). vespasian.selfplay.actor.Actor
consumes these frames (decoded with vespasian.rsenc.wire, through an arrays encoder such as vespasian.rsenc.Arrays4).

Phase 5 (check 5.12b/c): `count_steps=True` (match mode, games_per_worker=1) sets the workers' countSteps: every end
frame then carries steps (engine steps the worker process made during that game), copies (battle copies) and record
(engine/src/stepcount.js). In match mode with the encoder every decide head also carries tk, the deciding player's 12
token keys (vespasian/model5/opp.py).

MD V2 (docs/v2-plan.md 2.7): `profiles={name: {"buckets", "sets", "closed"}}` (match mode with `encoder` and `facts`; the
values of vespasian.models.profile() are accepted as they are) gives the workers the input profiles of the models that
play, and a game spec's optional `inputs` = {"p1": name, "p2": name} the profile of each player; `default_profile` is for
a player without one. A profile's facts use its own spread odds; in a closed game "believed" makes that player's inputs
from the view lines alone with the likeliest hidden sets filled in, and "neutral" is as without profiles
(engine/src/profiles.js). Every worker's stats frame then has closed: {decisions, ns, narrowingErrors}. A wrong
option raises ValueError here, a spec with a wrong name when it is scheduled.
`event_shortcut="on" | "off" | "check"` (play and match modes) is passed to every worker as eventShortcut: whether
Showdown finds an event's handlers through engine/src/eventshortcut.js (the same handlers either way; docs/decisions.md,
"Showdown event lookup speed work"). Without it: the environment variable VESPASIAN_EVENT_SHORTCUT, else
EVENT_SHORTCUT below.

Decisions are counted as S0 counted them: every choice sent to a battle, both sides, forced ones
included. Python sees each bridged decision when it sends the reply, and the worker reports its forced
(single-option) decisions in the 'f' field of its next frame, so totals()["decisions"] is exact and
current without waiting for the periodic stats frames.
"""
from __future__ import annotations

import inspect
import json
import os
import re
import selectors
import signal
import socket
import subprocess
import time
from pathlib import Path

from vespasian.bridge.protocol import FrameDecoder, FrameError, encode


class EncoderMismatch(RuntimeError):
    """A worker's Rust encoder writes arrays for another schema than this Python side reads."""
from vespasian.config import FROZEN, OPERATING_POINT

ROOT = Path(__file__).resolve().parents[2]
WORKER_JS = ROOT / "engine" / "src" / "worker.js"
SOCK_BUF = 4 * 1024 * 1024
MAX_RESPAWNS_PER_MIN = 10
EVENT_SHORTCUT = "on"  # the workers' eventShortcut when neither the caller nor VESPASIAN_EVENT_SHORTCUT names one
EVENT_SHORTCUT_MODES = ("on", "off", "check")


def worker_seed(seed: int, w: int, gen: int) -> int:
    x = (seed * 0x9E3779B1 + w * 0x85EBCA6B + gen * 0xC2B2AE35 + 0x27D4EB2F) & 0xFFFFFFFF
    x ^= x >> 16
    x = (x * 0x7FEB352D) & 0xFFFFFFFF
    x ^= x >> 15
    return x


def rss_bytes(pids) -> dict:
    """Resident memory of each live pid, in bytes (`ps -o pid=,rss=`; rss is reported in KiB)."""
    pids = [str(p) for p in pids if p]
    if not pids:
        return {}
    out = subprocess.run(["ps", "-o", "pid=,rss=", "-p", ",".join(pids)], capture_output=True, text=True).stdout
    res = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            res[int(parts[0])] = int(parts[1]) * 1024
    return res


class _Conn:
    __slots__ = ("sock", "dec", "out", "slot", "writing", "closed")

    def __init__(self, sock: socket.socket) -> None:
        self.sock = sock
        self.dec = FrameDecoder()
        self.out = bytearray()
        self.slot: _Slot | None = None
        self.writing = False
        self.closed = False


class _Slot:
    def __init__(self, index: int) -> None:
        self.index = index
        self.gen = -1
        self.proc: subprocess.Popen | None = None
        self.pid: int | None = None
        self.conn: _Conn | None = None
        self.reset()

    def reset(self) -> None:
        self.ready = False
        self.going = False
        self.spawned_at = time.monotonic()
        self.ready_at: float | None = None
        self.first_reply_at: float | None = None
        self.last_q = 0
        self.open_games: set[str] = set()
        self.decides = 0
        self.forced = 0
        self.games_finished = 0
        self.last_stats: dict | None = None
        self.done: dict | None = None
        self.ready_info: dict | None = None
        self.issued: set[str] = set()  # match mode: games sent to this worker and not yet ended
        self.encoder_info: dict | None = None  # Phase 4 (4.28): the worker's Rust encoder (its hello frame)


class BridgeServer:
    def __init__(self, cfg: dict, mode: str = "play", policy=None, *, games_per_worker: int = 32,
                 teams_per_worker: int = 100, quotas=None, fault: str | None = None, fault_every: int = 1000,
                 lost_ms: int | None = None, respawn: bool = True, stats_every_ms: int = 1000,
                 log_dir=None, node: str = "node", batch_policy=None, scheduler=None,
                 facts: dict | None = None, obs4: dict | None = None, encoder: dict | None = None,
                 count_steps: bool = False, profiles: dict | None = None, default_profile: str | None = None,
                 event_shortcut: str | None = None) -> None:
        if mode not in ("play", "echo", "match"):
            raise ValueError(f"mode must be 'play', 'echo' or 'match', got {mode!r}")
        if mode == "match" and (batch_policy is None or scheduler is None):
            raise ValueError("match mode needs a batch_policy and a scheduler")
        # The frozen settings this server relies on (run_config already refused any other value).
        for k in ("workers", "transport", "operating_point", "format_id"):
            if cfg.get(k) != FROZEN[k]:
                raise ValueError(f"bridge needs the frozen {k} {FROZEN[k]!r}, got {cfg.get(k)!r}")
        if policy is None:
            from vespasian.bridge.policy import DoNothingPolicy
            policy = DoNothingPolicy(cfg.get("seed", 0) or 0)
        self.cfg = cfg
        self.mode = mode
        self.policy = policy
        self.batch_policy = batch_policy
        self.scheduler = scheduler
        self._decides: list[tuple[_Conn, dict]] = []  # match mode: decide frames waiting for the batch
        self.batch_sizes: list[int] = []
        self.held = 0                                 # match mode: frames the policy held, once per pass
        self.n_workers = cfg["workers"]
        self.seed = int(cfg.get("seed", 0) or 0)
        self.games_per_worker = games_per_worker
        self.teams_per_worker = teams_per_worker
        self.quotas = quotas
        self.fault = fault
        self.fault_every = fault_every
        self.lost_ms = lost_ms
        self.respawn = respawn
        self.stats_every_ms = stats_every_ms
        self.facts = dict(facts) if facts else None  # Phase 3 (U12): the workers' fact option, passed through
        self.obs4 = dict(obs4) if obs4 else None  # Phase 4 (4.16): decide frames also carry obs4 and opts4
        self.encoder = dict(encoder) if encoder else None  # Phase 4 (4.28): the workers encode in Rust
        if self.encoder is not None:
            if mode not in ("play", "match"):
                raise ValueError("the Rust encoder option is for play and match modes")
            if self.encoder.get("rules", "open") not in ("open", "closed"):
                raise ValueError(f"encoder rules must be 'open' or 'closed', got {self.encoder.get('rules')!r}")
            if self.encoder.get("purpose", "training") not in ("training", "evaluation"):
                raise ValueError(f"encoder purpose must be 'training' or 'evaluation', got "
                                 f"{self.encoder.get('purpose')!r}")
            from vespasian.rsenc import wire
            self._encoder_expected = wire.expected()
        self.encoder_mismatch: str | None = None
        self.count_steps = bool(count_steps)  # Phase 5 (5.12b/c): end frames carry steps, copies and record
        if self.count_steps and (mode != "match" or games_per_worker != 1):
            raise ValueError("count_steps counts one game at a time: it needs mode 'match' and games_per_worker=1")
        self.profiles = check_profiles(profiles, default_profile)  # MD V2: the players' input profiles
        self.default_profile = default_profile
        if self.profiles and not (mode == "match" and self.encoder and self.facts):
            raise ValueError("profiles need mode 'match', the encoder option and the facts option")
        self.event_shortcut = event_shortcut or os.environ.get("VESPASIAN_EVENT_SHORTCUT") or EVENT_SHORTCUT
        if self.event_shortcut not in EVENT_SHORTCUT_MODES:
            raise ValueError(f"the event shortcut must be one of {EVENT_SHORTCUT_MODES}, got {self.event_shortcut!r}")
        self.log_dir = Path(log_dir) if log_dir else None
        self.node = node
        self.slots = [_Slot(i) for i in range(self.n_workers)]
        self.sel: selectors.BaseSelector | None = None
        self.lsock: socket.socket | None = None
        self.port: int | None = None
        self.started = False
        self.stopping = False
        self.c = {"replies": 0, "forced": 0, "decides": 0, "fact_decides": 0, "begins": 0, "games_finished": 0,
                  "bad_seq": 0, "frame_errors": 0, "deaths": 0, "respawns": 0, "discarded_games": 0}
        self.ends: dict[str, int] = {}
        self.events: list[dict] = []
        self._respawn_times: list[float] = []
        self._stderr_files: list = []

    # ------------------------------------------------------------ life cycle
    def __enter__(self) -> "BridgeServer":
        self.start()
        return self

    def __exit__(self, *exc) -> None:
        self.stop()

    def start(self) -> None:
        self.sel = selectors.DefaultSelector()
        ls = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        ls.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        ls.bind(("127.0.0.1", 0))
        ls.listen(64)
        ls.setblocking(False)
        self.lsock = ls
        self.port = ls.getsockname()[1]
        self.sel.register(ls, selectors.EVENT_READ, None)
        if self.log_dir:
            self.log_dir.mkdir(parents=True, exist_ok=True)
        for slot in self.slots:
            self._spawn(slot)

    def _spawn(self, slot: _Slot) -> None:
        slot.gen += 1
        slot.reset()
        wcfg = {
            "mode": self.mode, "worker": slot.index, "gen": slot.gen, "host": "127.0.0.1", "port": self.port,
            "seed": worker_seed(self.seed, slot.index, slot.gen), "games": self.games_per_worker,
            "teams": self.teams_per_worker, "statsEveryMs": self.stats_every_ms,
        }
        if self.mode == "echo":
            wcfg["quota"] = int(self.quotas[slot.index]) if self.quotas else 0
            wcfg["fault"] = self.fault
            wcfg["faultEvery"] = self.fault_every
        if self.lost_ms:
            wcfg["lostMs"] = int(self.lost_ms)
        if self.facts:
            wcfg["facts"] = self.facts
        if self.obs4:
            wcfg["obs4"] = self.obs4
        if self.encoder:
            wcfg["encoder"] = {"rules": self.encoder.get("rules", "open"),
                               "purpose": self.encoder.get("purpose", "training"),
                               "echo": bool(self.encoder.get("echo", False))}
        if self.count_steps:
            wcfg["countSteps"] = True
        if self.profiles:
            wcfg["profiles"] = self.profiles
            wcfg["defaultProfile"] = self.default_profile
        if self.mode != "echo":
            wcfg["eventShortcut"] = self.event_shortcut
        stderr = None
        if self.log_dir:
            stderr = open(self.log_dir / f"worker{slot.index}.gen{slot.gen}.stderr.log", "w")
            self._stderr_files.append(stderr)
        # Default priority, no core pinning: the frozen "full-load" operating point [B8].
        slot.proc = subprocess.Popen([self.node, str(WORKER_JS), json.dumps(wcfg)], cwd=ROOT,
                                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=stderr)
        slot.pid = slot.proc.pid
        slot.spawned_at = time.monotonic()

    def stop(self, wait_s: float = 5.0) -> None:
        if self.sel is None:
            return
        self.stopping = True
        for slot in self.slots:
            if slot.conn and not slot.conn.closed:
                self._send(slot.conn, {"t": "stop"})
        deadline = time.monotonic() + wait_s
        while time.monotonic() < deadline and any(s.proc and s.proc.poll() is None for s in self.slots):
            self.pump(0.05)
        for slot in self.slots:
            if slot.proc and slot.proc.poll() is None:
                slot.proc.kill()
                slot.proc.wait()
        for key in list(self.sel.get_map().values()):
            try:
                key.fileobj.close()
            except OSError:
                pass
        self.sel.close()
        self.sel = None
        for f in self._stderr_files:
            f.close()

    # ------------------------------------------------------------ control
    def all_ready(self) -> bool:
        return all(s.ready for s in self.slots)

    def wait_ready(self, timeout_s: float = 120.0) -> None:
        deadline = time.monotonic() + timeout_s
        while not self.all_ready():
            if self.encoder_mismatch:
                raise EncoderMismatch(self.encoder_mismatch)
            if time.monotonic() > deadline:
                raise TimeoutError(f"workers not ready after {timeout_s} s: "
                                   f"{[s.index for s in self.slots if not s.ready]}")
            self.pump(0.05)

    def go(self) -> None:
        self.started = True
        for slot in self.slots:
            if slot.ready and not slot.going and slot.conn:
                self._send(slot.conn, {"t": "go"})
                slot.going = True
        if self.mode == "match":
            self._schedule()
        self._flush_all()

    def run_for(self, seconds: float, tick=None, tick_every_s: float = 1.0) -> None:
        end = time.monotonic() + seconds
        next_tick = time.monotonic() + tick_every_s
        while True:
            now = time.monotonic()
            if now >= end:
                break
            self.pump(min(0.05, end - now))
            if tick and time.monotonic() >= next_tick:
                tick(self)
                next_tick += tick_every_s

    def run_until(self, cond, timeout_s: float) -> bool:
        """Pumps until cond is true. cond takes the server or no argument. On timeout: False (play, echo);
        TimeoutError (match)."""
        call = _call_with_server(cond)
        deadline = time.monotonic() + timeout_s
        while not call(self):
            if time.monotonic() > deadline:
                if self.mode == "match":
                    raise TimeoutError(f"condition not met after {timeout_s} s")
                return False
            self.pump(0.05)
        return True

    def totals(self) -> dict:
        t = dict(self.c)
        t["decisions"] = self.c["replies"] + self.c["forced"]
        t["bridged"] = self.c["replies"]
        t["fact_decisions"] = self.c["fact_decides"]
        t["ends"] = dict(self.ends)
        t["open_games"] = sum(len(s.open_games) for s in self.slots)
        return t

    def worker_pids(self) -> list[int]:
        return [s.pid for s in self.slots if s.proc and s.proc.poll() is None]

    # ------------------------------------------------------------ the loop
    def pump(self, timeout: float = 0.05) -> None:
        sel = self.sel
        for key, mask in sel.select(timeout):
            if key.data is None:
                self._accept()
                continue
            conn: _Conn = key.data
            if mask & selectors.EVENT_READ:
                self._read(conn)
            if mask & selectors.EVENT_WRITE and not conn.closed:
                self._flush(conn)
        if self.mode == "match":
            self._answer_batch()
            self._schedule()
        self._flush_all()
        self._supervise()

    # ------------------------------------------------------------ match mode
    def _answer_batch(self) -> None:
        if not self._decides:
            return
        batch, self._decides = self._decides, []
        msgs = [m for _, m in batch]
        idx = list(self.batch_policy(msgs))
        if len(idx) != len(msgs):
            raise RuntimeError(f"batch_policy returned {len(idx)} answers for {len(msgs)} decide frames")
        held = [x for x, a in zip(batch, idx) if a is None]
        if len(held) < len(msgs):
            self.batch_sizes.append(len(msgs) - len(held))
        self._decides = [(conn, m) for conn, m in held if not conn.closed]
        self.held += len(self._decides)
        for (conn, m), a in zip(batch, idx):
            if a is None or conn.closed:
                continue
            if isinstance(a, (dict, tuple)):  # a look-ahead's frames, with the index if it is there
                a, frames = _split_answer(a)
                conn.out += b"".join(map(encode, frames))
                if a is None:
                    continue
            conn.out += encode({"t": "act", "w": m["w"], "g": m["g"], "s": m["s"], "q": m["q"], "a": int(a)})
            self.c["replies"] += 1
            if conn.slot is not None and conn.slot.first_reply_at is None:
                conn.slot.first_reply_at = time.monotonic()

    def _schedule(self) -> None:
        if not self.started or self.stopping:
            return
        for slot in self.slots:
            conn = slot.conn
            if not (slot.going and conn and not conn.closed):
                continue
            while len(slot.issued) < self.games_per_worker:
                spec = self.scheduler.next_game(slot.index)
                if spec is None:
                    break
                self._check_inputs(spec)
                g = str(spec["g"])
                slot.issued.add(g)
                self._send(conn, {"t": "game", **spec})

    def _check_inputs(self, spec: dict) -> None:
        inputs = spec.get("inputs") or {}
        if inputs and not self.profiles:
            raise ValueError(f"game {spec['g']} names inputs, but the server has no profiles")
        if not self.profiles:
            return
        for side, player in spec["players"].items():
            name = inputs.get(side) or self.default_profile or (next(iter(self.profiles)) if len(self.profiles) == 1 else None)
            if name is None and player == "py":
                raise ValueError(f"game {spec['g']} names no profile for {side}, and there is no default")
            if name is not None and name not in self.profiles:
                raise ValueError(f"game {spec['g']}: no profile {name!r} for {side} (there are {sorted(self.profiles)})")

    def _accept(self) -> None:
        while True:
            try:
                s, _ = self.lsock.accept()
            except BlockingIOError:
                return
            s.setblocking(False)
            s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, SOCK_BUF)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, SOCK_BUF)
            conn = _Conn(s)
            self.sel.register(s, selectors.EVENT_READ, conn)

    def _close(self, conn: _Conn) -> None:
        if conn.closed:
            return
        conn.closed = True
        try:
            self.sel.unregister(conn.sock)
        except (KeyError, ValueError):
            pass
        conn.sock.close()
        if conn.slot and conn.slot.conn is conn:
            conn.slot.conn = None

    def _read(self, conn: _Conn) -> None:
        try:
            data = conn.sock.recv(1 << 20)
        except (BlockingIOError, InterruptedError):
            return
        except OSError:
            data = b""
        if not data:
            self._close(conn)
            return
        try:
            msgs = conn.dec.feed(data)
        except FrameError as e:
            self.c["frame_errors"] += 1
            self.events.append({"event": "frame_error", "worker": conn.slot.index if conn.slot else None,
                                "error": str(e), "at": time.time()})
            self._close(conn)
            return
        for m in msgs:
            self._handle(conn, m)

    def _send(self, conn: _Conn, obj) -> None:
        if not conn.closed:
            conn.out += encode(obj)

    def _flush(self, conn: _Conn) -> None:
        if conn.out:
            try:
                n = conn.sock.send(conn.out)
                del conn.out[:n]
            except (BlockingIOError, InterruptedError):
                pass
            except OSError:
                conn.out.clear()
                self._close(conn)
                return
        want_write = bool(conn.out)
        if want_write != conn.writing:
            conn.writing = want_write
            ev = selectors.EVENT_READ | (selectors.EVENT_WRITE if want_write else 0)
            self.sel.modify(conn.sock, ev, conn)

    def _flush_all(self) -> None:
        for slot in self.slots:
            conn = slot.conn
            if conn and conn.out and not conn.closed:
                self._flush(conn)

    def _handle(self, conn: _Conn, m: dict) -> None:
        t = m.get("t")
        slot = conn.slot
        if t == "decide" and self.mode == "match":
            if slot is None:
                return
            f = m.get("f", 0)
            self.c["forced"] += f
            slot.forced += f
            q = m["q"]
            if q <= slot.last_q:
                self.c["bad_seq"] += 1
            slot.last_q = q
            self.c["decides"] += 1
            slot.decides += 1
            if "facts" in m or ("enc" in m and self.facts):  # encoder mode: the facts are inside the arrays
                self.c["fact_decides"] += 1
            self._decides.append((conn, m))
            return
        if t == "decide":
            if slot is None:
                return
            f = m.get("f", 0)
            self.c["forced"] += f
            slot.forced += f
            q = m["q"]
            if q <= slot.last_q:
                self.c["bad_seq"] += 1  # a request out of order or repeated: counted as cross-wired
            slot.last_q = q
            self.c["decides"] += 1
            slot.decides += 1
            if "facts" in m or ("enc" in m and self.facts):  # encoder mode: the facts are inside the arrays
                self.c["fact_decides"] += 1
            a = self.policy(m)
            conn.out += encode({"t": "act", "w": m["w"], "g": m["g"], "s": m["s"], "q": q, "a": a})
            self.c["replies"] += 1
            if slot.first_reply_at is None:
                slot.first_reply_at = time.monotonic()
            return
        if t == "hello":
            w, gen = m.get("w"), m.get("gen")
            if not (isinstance(w, int) and 0 <= w < self.n_workers) or self.slots[w].gen != gen:
                self._close(conn)  # a stale or unknown worker
                return
            if self.encoder is not None:
                got = m.get("encoder") or {}
                want = self._encoder_expected
                have = {"schema_sha256": got.get("schemaSha256"), "schema_version": got.get("schemaVersion"),
                        "wire_version": got.get("wireVersion")}
                if have != want:
                    self.encoder_mismatch = (f"worker {w}'s Rust encoder writes {have}, but this side reads {want}: "
                                             f"rebuild the encoder or regenerate the schema")
                    self._close(conn)
                    return
            s = self.slots[w]
            s.conn = conn
            conn.slot = s
            s.encoder_info = m.get("encoder")
            return
        if slot is None:
            return
        f = m.get("f", 0)
        self.c["forced"] += f
        slot.forced += f
        if t == "begin":
            slot.open_games.add(m["g"])
            self.c["begins"] += 1
            if self.mode == "match":
                self.scheduler.on_begin(m)
        elif t == "end":
            slot.open_games.discard(m["g"])
            reason = m.get("reason")
            self.ends[reason] = self.ends.get(reason, 0) + 1
            if reason in ("win", "tie", "turncap"):
                self.c["games_finished"] += 1
                slot.games_finished += 1
            if self.mode == "match":
                slot.issued.discard(str(m["g"]))
                # advice that came in the same read as the end belongs to the game: hand it over first (no answer is due)
                advice = [d for c, d in self._decides if c is conn and d["g"] == m["g"] and d.get("t") == "la_done"]
                if advice:
                    self.batch_policy(advice)
                # a frame of this game that is still held has no game to answer
                self._decides = [(c, d) for c, d in self._decides if c is not conn or d["g"] != m["g"]]
                self.scheduler.on_end(m)
        elif t in ("la_eval", "la_done") and self.mode == "match":
            self._decides.append((conn, m))
        elif t == "stats":
            slot.last_stats = m
        elif t == "ready":
            slot.ready = True
            slot.ready_at = time.monotonic()
            slot.ready_info = {"setup_ms": m.get("setupMs"), "team_stats": m.get("teamStats")}
            if self.started and not slot.going:
                self._send(conn, {"t": "go"})
                slot.going = True
        elif t == "done":
            slot.done = m

    # ------------------------------------------------------------ supervisor
    def _supervise(self) -> None:
        for slot in self.slots:
            if slot.proc is None or slot.proc.poll() is None:
                continue
            if self.stopping:
                continue
            self._on_death(slot)

    def _on_death(self, slot: _Slot) -> None:
        code = slot.proc.returncode
        if slot.conn:
            self._close(slot.conn)
        discarded = len(slot.open_games)
        self.c["deaths"] += 1
        self.c["discarded_games"] += discarded
        ev = {"event": "worker_died", "worker": slot.index, "gen": slot.gen, "pid": slot.pid,
              "returncode": code, "discarded_games": discarded, "at": time.time(), "t": time.monotonic(),
              "last_stats": slot.last_stats}
        self.events.append(ev)
        slot.open_games = set()
        if self.mode == "match":
            lost = sorted(slot.issued)
            slot.issued = set()
            self._decides = [(c, m) for c, m in self._decides if not c.closed]
            for g in lost:
                self.scheduler.on_end({"t": "end", "w": slot.index, "g": g, "reason": "crash", "result": None,
                                       "decisions": 0, "trace": [], "worker_died": True})
        slot.proc = None
        if not self.respawn:
            return
        now = time.monotonic()
        self._respawn_times = [x for x in self._respawn_times if now - x < 60] + [now]
        if len(self._respawn_times) > MAX_RESPAWNS_PER_MIN:
            raise RuntimeError(f"more than {MAX_RESPAWNS_PER_MIN} worker deaths in a minute; last: {ev}")
        self._spawn(slot)
        self.c["respawns"] += 1
        self.events.append({"event": "worker_replaced", "worker": slot.index, "gen": slot.gen, "pid": slot.pid,
                            "at": time.time(), "t": time.monotonic()})

    def kill_worker(self, index: int) -> int:
        """SIGKILL (kill -9) one worker; returns its pid."""
        slot = self.slots[index]
        pid = slot.pid
        os.kill(pid, signal.SIGKILL)
        return pid


def _split_answer(a) -> tuple:
    """(the index or None, the frames) of an answer that is a frame or a tuple of frames and at most one index."""
    parts = (a,) if isinstance(a, dict) else a
    index = [x for x in parts if not isinstance(x, dict)]
    return (index[0] if index else None), [x for x in parts if isinstance(x, dict)]


def check_profiles(profiles: dict | None, default: str | None) -> dict | None:
    """The workers' profiles option: a copy, or ValueError naming the first thing wrong with it."""
    if not profiles:
        if default is not None:
            raise ValueError(f"default_profile {default!r} without profiles")
        return None
    keys = {"buckets", "sets", "closed", "buckets_sha256", "sets_sha256", "name"}
    for name, p in profiles.items():
        if not re.fullmatch(r"[\w.-]+", str(name), re.ASCII):
            raise ValueError(f"bad profile name {name!r}")
        if set(p) - keys:
            raise ValueError(f"profile {name}: unknown {sorted(set(p) - keys)}")
        if p.get("closed") not in ("neutral", "believed"):
            raise ValueError(f"profile {name}: closed must be 'neutral' or 'believed', got {p.get('closed')!r}")
        for key, needed in (("buckets", True), ("sets", p["closed"] == "believed")):
            if needed and not p.get(key):
                raise ValueError(f"profile {name}: no {key} file")
            if p.get(key) and not (ROOT / p[key]).is_file():
                raise ValueError(f"profile {name}: no such {key} file: {p[key]}")
    if default is not None and default not in profiles:
        raise ValueError(f"default_profile {default!r} is not one of {sorted(profiles)}")
    return {name: dict(p) for name, p in profiles.items()}


def _call_with_server(cond):
    """cond(server) if cond takes an argument, else cond()."""
    try:
        params = inspect.signature(cond).parameters.values()
    except (TypeError, ValueError):
        return cond
    takes = any(p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD, p.VAR_POSITIONAL) for p in params)
    return cond if takes else (lambda _srv: cond())


def settings_of(cfg: dict) -> dict:
    """The settings a bridge run reports (asserted equal to the frozen values before it starts)."""
    return {"workers": cfg["workers"], "transport": cfg["transport"],
            "operating_point": cfg["operating_point"], "format_id": cfg["format_id"]}


__all__ = ["BridgeServer", "rss_bytes", "settings_of", "worker_seed", "OPERATING_POINT"]
