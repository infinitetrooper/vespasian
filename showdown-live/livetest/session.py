"""Test tools, and what `python showdown-live play` runs on (showdown_live/local.py): the pinned
Showdown server on this computer, a login server for it, and a bot session on them
(docs/verification/phase-8.md, Part B; checks 8.0a, 8.1b, 8.7). `start`, the bot that goes online, never loads this folder.

    start_server(runtime, login_stub=None) -> Server      the pinned server on 127.0.0.1, a free port
        .host .port .pid .runtime .url .settings() .stop()
    LoginStub()        a login server on 127.0.0.1 with a key made for this run; .url .key_id .key_file .close()
    LocalSession(runtime, *, model="latest", seed=0, league=None, team=None, games_dir=None, calc_mode="production",
                 chat=True, mode="trimmed", standin=False, model_file=None, look_ahead=None)
        the server, the brain (in this process, on the CPU) and the bot "Vespasian", which accepts every challenge;
        model_file: a model file to play instead of model and league; look_ahead: as `start --look-ahead`
        .start(timeout=60) -> info
        .info .games_dir .server_log(room) .pids() .bot_online() .stop() -> {"left": [pid, ...]}
    make_home(folder, name, password="local-test-password", team=None) -> folder      a home folder for `start`: .env
        and team.txt (a legal test team when none is given)
    start_command(home, server, stub, *more) -> [arg, ...]      `python showdown-live start` on that server
    descendants(pid) -> [pid, ...]        every live process below pid, found by parent id
    probe_online(server_port, name) -> bool       asks the server (/cmd userdetails) whether a name is connected
    reply_time_report(times, limit_s) -> {"count", "p95_s", "limit_s", "passed"}     the 8.7 measurement

Everything listens on 127.0.0.1 only. Every process this module starts gets its own process group and is stopped by
its process id; nothing here looks at, signals or counts any process it did not start.
"""
from __future__ import annotations

import json
import math
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from showdown_live.run import HOST, MAIN_JS, NODE, ROOT, alive, json_lines, terminate
from showdown_live.wsclient import WsClient, WsError

TOOLS = Path(__file__).resolve().parent
BOT_NAME = "Vespasian"
TEAMS = ROOT / "engine" / "test" / "fixtures" / "bot-teams"
SERVER_COMMIT = "54ec6f0868122a11932f820f89494ad6acb0f733"
PS_DIR = Path(os.path.realpath(ROOT / "node_modules" / "pokemon-showdown"))   # the pinned server copy


def free_port() -> int:
    s = socket.socket()
    s.bind((HOST, 0))
    port = s.getsockname()[1]
    s.close()
    return port


class Server:
    """The pinned Showdown server this module started."""

    host = HOST

    def __init__(self, proc: subprocess.Popen, port: int, runtime: Path, commit: str):
        self.proc, self.port, self.runtime, self.commit = proc, port, Path(runtime), commit
        self.pid = proc.pid
        self.url = f"ws://{HOST}:{port}/showdown/websocket"

    def settings(self) -> dict:
        return json.loads((self.runtime / "settings.json").read_text())

    def stop(self) -> None:
        terminate(self.proc)


def start_server(runtime, login_stub=None, *, timeout: float = 240.0) -> Server:
    """Starts the pinned server (bot_server.js) on 127.0.0.1 and a free port; returns once it answers a first
    connection (the first one takes a few seconds: the server loads its data then)."""
    runtime = Path(runtime).resolve()
    runtime.mkdir(parents=True, exist_ok=True)
    last = None
    for _ in range(3):
        port = free_port()
        args = [NODE, str(TOOLS / "bot_server.js"), "--runtime", str(runtime), "--port", str(port),
                "--parent", str(os.getpid())]
        if login_stub is not None:
            args += ["--login-url", login_stub.url, "--login-key-id", str(login_stub.key_id),
                     "--login-key-file", str(login_stub.key_file)]
        log = open(runtime / "server.log", "a")
        # cwd is the pinned copy itself: the server reads its package.json by a relative path
        proc = subprocess.Popen(args, cwd=PS_DIR, stdout=subprocess.PIPE, stderr=log, text=True, start_new_session=True)
        try:
            ready, _t = json_lines(proc, lambda o: o.get("ready") is True, timeout, log=log)
            return Server(proc, int(ready["port"]), runtime, ready.get("commit", SERVER_COMMIT))
        except Exception as e:   # a port taken between choosing and binding: choose again
            last = e
            terminate(proc)
    raise RuntimeError(f"the server did not start: {last}")


class LoginStub:
    """A login server for tests: it listens on 127.0.0.1 only, signs assertions with a key made for this run, and
    never keeps a password. The local server is started trusting that key (start_server(login_stub=...))."""

    def __init__(self):
        self.dir = Path(tempfile.mkdtemp(prefix="vespasian-loginstub-"))
        self.proc = subprocess.Popen([NODE, str(TOOLS / "bot_loginstub.js"), "--runtime", str(self.dir)],
                                     cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                                     start_new_session=True)
        try:
            ready, _ = json_lines(self.proc, lambda o: o.get("ready") is True, 30)
        except Exception:
            self.close()
            raise
        self.url, self.key_id, self.key_file, self.port = ready["url"], ready["key_id"], ready["key_file"], ready["port"]

    def close(self) -> None:
        terminate(self.proc, grace=5.0)
        shutil.rmtree(self.dir, ignore_errors=True)


def make_home(folder, name: str, password: str = "local-test-password", team=None) -> Path:
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    env = folder / ".env"
    env.write_text(f"SHOWDOWN_USERNAME={name}\nSHOWDOWN_PASSWORD={password}\n")
    env.chmod(0o600)
    team = team or json.loads((TEAMS / "legal.json").read_text())[0]["team"]
    (folder / "team.txt").write_text(team + "\n")
    return folder


def start_command(home, server, stub, *more) -> list[str]:
    return [sys.executable, str(ROOT / "showdown-live"), "start", "--home", str(home), "--server", server.url,
            "--login-server", stub.url, *map(str, more)]


def descendants(pid: int) -> list[int]:
    """Every live process below pid, children in their own sessions included. Read before pid is stopped: its children
    get another parent once it is gone."""
    rows = subprocess.run(["ps", "-Ao", "pid=,ppid="], capture_output=True, text=True).stdout.split("\n")
    kids: dict[int, list[int]] = {}
    for row in rows:
        parts = row.split()
        if len(parts) == 2:
            kids.setdefault(int(parts[1]), []).append(int(parts[0]))
    out, todo = [], [pid]
    while todo:
        for c in kids.get(todo.pop(), []):
            out.append(c)
            todo.append(c)
    return out


def probe_online(server_port: int, name: str, timeout: float = 15.0) -> bool:
    """True when `name` is connected to the server on this Mac (/cmd userdetails: "rooms" is false for a name that is
    not online)."""
    try:
        ws = WsClient(f"ws://{HOST}:{server_port}/showdown/websocket", timeout=timeout)
    except (OSError, WsError):
        return False
    try:
        ws.wait_for(lambda m: "|challstr|" in m, timeout)
        ws.send("|/cmd userdetails " + "".join(c for c in name.lower() if c.isalnum()))
        m = ws.wait_for(lambda m: "|queryresponse|userdetails|" in m, timeout)
        if not m:
            return False
        body = m.split("|queryresponse|userdetails|", 1)[1].splitlines()[0]
        return json.loads(body).get("rooms") is not False
    except (OSError, WsError, ValueError):
        return False
    finally:
        ws.close()


def reply_time_report(times, limit_s: float) -> dict:
    """The 95th percentile (nearest rank) of the bot's reply times, and whether it is within the limit (8.7)."""
    xs = sorted(float(t) for t in times)
    if not xs:
        return {"count": 0, "p95_s": None, "limit_s": limit_s, "passed": False}
    rank = max(1, math.ceil(round(0.95 * len(xs), 9)))
    p95 = xs[rank - 1]
    return {"count": len(xs), "p95_s": p95, "limit_s": limit_s, "passed": p95 <= limit_s}


class _UniformBrain:
    """TEST HELPER ONLY (standin=True): answers every decision with a uniformly drawn legal index, for tests of the
    client and the session that do not need the model. `start` and verify never use it."""

    def __init__(self, seed: int, games_dir):
        import random

        self.rng = random.Random(seed)
        self.games_dir = Path(games_dir)

    def decide(self, head, block):
        n = int(head["n"])
        i = self.rng.randrange(n)
        d = self.games_dir / str(head["g"])
        d.mkdir(parents=True, exist_ok=True)
        with (d / "odds.jsonl").open("a") as f:   # the same file the real brain writes, with uniform odds
            f.write(json.dumps({"q": head["q"], "n": n, "kind": head.get("kind"), "turn": head.get("turn"),
                                "probs": [1.0 / n] * n, "value": 0.5, "mode": "uniform", "i": i, "passes": 0}) + "\n")
        return {"t": "act", "g": head["g"], "q": head["q"], "i": i, "value": 0.5, "chat": None}


class LocalSession:
    def __init__(self, runtime, *, model="latest", seed=0, league=None, team=None, games_dir=None,
                 calc_mode="production", chat=True, mode="trimmed", standin=False, record_inputs=False,
                 model_file=None, look_ahead=None):
        self.runtime = Path(runtime).resolve()
        self.model_spec, self.seed, self.league, self.team = model, int(seed), league, team
        self.model_file = model_file
        self.look_ahead = look_ahead
        self.games_dir = Path(games_dir).resolve() if games_dir else self.runtime / "games"
        self.calc_mode, self.chat, self.mode = calc_mode, bool(chat), mode
        self.record_inputs = bool(record_inputs)   # development / verify: each decision's full inputs, for 8.4a
        self.standin = bool(standin)   # test helper only: the uniform brain and pipeline instead of the real ones
        self.info: dict = {}
        self.server: Server | None = None
        self.bot: subprocess.Popen | None = None
        self.brain_server = None
        self._bot_log = None
        self._stopped = False
        self._started: list[int] = []

    # ---------------------------------------------------------------------------------------------------- start
    def start(self, timeout: float = 60.0) -> dict:
        t0 = time.time()
        self.runtime.mkdir(parents=True, exist_ok=True)
        self.games_dir.mkdir(parents=True, exist_ok=True)
        try:
            return self._start(t0, timeout)
        except BaseException:
            self.stop()
            raise

    def _start(self, t0: float, timeout: float) -> dict:
        from showdown_live import brain as brain_mod
        from vespasian.league import sources

        if self.standin:
            meta = {"version": 0, "source": "none", "device": "cpu",
                    "note": "test helper: the uniform stand-in brain and pipeline"}
            the_brain = _UniformBrain(self.seed, self.games_dir)
        else:
            model, meta = (sources.from_file(self.model_file) if self.model_file
                           else sources.load(self.model_spec, self.league, self.seed))
            meta = dict(meta, device=next(model.parameters()).device.type)   # the model runs in this process, on the CPU
            look = None
            if self.look_ahead:
                from showdown_live import look_ahead

                look = look_ahead.settings(self.look_ahead, None, model)
            self.brain = the_brain = brain_mod.Brain(model, mode=self.mode, games_dir=self.games_dir, chat=self.chat,
                                                     seed=self.seed, look_ahead=look)
        self.brain_server = brain_mod.serve(the_brain, HOST, 0)
        self.server = start_server(self.runtime, timeout=max(30.0, timeout))
        bot_args = [NODE, str(MAIN_JS), "--url",
                    self.server.url, "--name", BOT_NAME, "--games-dir",
                    str(self.games_dir), "--brain-port", str(self.brain_server.port), "--team-seed", str(self.seed),
                    "--calc-mode", self.calc_mode, "--parent", str(os.getpid())]
        if self.team:
            bot_args += ["--team", str(self.team)]
        if not self.chat:
            bot_args += ["--no-chat"]
        if self.standin:
            bot_args += ["--standin-pipeline"]
        if self.record_inputs:
            bot_args += ["--record-inputs"]
        self._bot_log = open(self.runtime / "bot.log", "a")
        self.bot = subprocess.Popen(bot_args, cwd=ROOT, stdout=subprocess.PIPE, stderr=self._bot_log, text=True,
                                    start_new_session=True)
        json_lines(self.bot, lambda o: o.get("event") == "online", max(10.0, timeout - (time.time() - t0)),
                   log=self._bot_log)
        self.info = {"pids": self.pids(), "server_port": self.server.port,
                     "brain_port": self.brain_server.port, "bot": BOT_NAME, "model": meta,
                     "server_commit": self.server.commit, "runtime": str(self.runtime),
                     "games_dir": str(self.games_dir), "pipeline": "stand-in" if self.standin else "real",
                     "calc_mode": self.calc_mode, "started": time.time(), "owner": os.getpid()}
        return self.info

    # ----------------------------------------------------------------------------------------------- the rest
    def pids(self) -> list[int]:
        return [p.pid for p in (self.server.proc if self.server else None, self.bot) if p is not None]

    def bot_online(self) -> bool:
        return bool(self.server) and probe_online(self.server.port, BOT_NAME)

    def server_log(self, room: str, timeout: float = 15.0) -> Path:
        """The server's own record of a battle (logchallenges): <runtime>/logs/<month>/<format>/<day>/<id>.log.json."""
        rid = room[len("battle-"):] if room.startswith("battle-") else room
        end = time.time() + timeout
        while True:
            hits = sorted((self.runtime / "logs").rglob(f"{rid}.log.json"))
            if hits or time.time() > end:
                break
            time.sleep(0.3)
        if not hits:
            raise FileNotFoundError(f"no server log for {room} under {self.runtime / 'logs'}")
        return hits[0]

    def stop(self) -> dict:
        if self._stopped:
            return {"left": [p for p in self._started if alive(p)]}
        self._stopped = True
        self._started = self.pids()
        if self.bot is not None:
            terminate(self.bot)
        if self.brain_server is not None:
            self.brain_server.close()
        if self.server is not None:
            self.server.stop()
        if self._bot_log is not None:
            self._bot_log.close()
        return {"left": [p for p in self._started if alive(p)]}
