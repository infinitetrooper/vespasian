"""A game server and the bot on this computer only: what `python showdown-live play` (local.py) runs on. The tests' own
session (livetest/session.py) is built on it. `start`, the bot that goes online, does not use it.

    start_server(runtime, login_stub=None) -> Server      the pinned Showdown server (src/bot_server.js) on 127.0.0.1, a free
        port; login_stub: the tests' login server
        .host .port .pid .runtime .url .settings() .stop()
    LocalSession(runtime, *, model="latest", seed=0, league=None, team=None, games_dir=None, calc_mode="production",
                 chat=True, mode="trimmed", model_file=None, look_ahead=None)
        the server, the brain (in this process, on the CPU) and the bot "Vespasian", which accepts every challenge;
        model_file: a model file to play instead of model and league; look_ahead: as `start --look-ahead`
        .start(timeout=60) -> info
        .info .games_dir .pids() .stop() -> {"left": [pid, ...]}

Everything listens on 127.0.0.1 only. Every process started here gets its own process group and is stopped by its process id.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import time
from pathlib import Path

from showdown_live.run import HOST, MAIN_JS, NODE, ROOT, SRC, alive, json_lines, terminate

BOT_NAME = "Vespasian"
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
        args = [NODE, str(SRC / "bot_server.js"), "--runtime", str(runtime), "--port", str(port),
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


class LocalSession:
    """The server, the brain and the bot, on this computer only."""

    def __init__(self, runtime, *, model="latest", seed=0, league=None, team=None, games_dir=None,
                 calc_mode="production", chat=True, mode="trimmed", model_file=None, look_ahead=None):
        self.runtime = Path(runtime).resolve()
        self.model_spec, self.seed, self.league, self.team = model, int(seed), league, team
        self.model_file = model_file
        self.look_ahead = look_ahead
        self.games_dir = Path(games_dir).resolve() if games_dir else self.runtime / "games"
        self.calc_mode, self.chat, self.mode = calc_mode, bool(chat), mode
        self.info: dict = {}
        self.server: Server | None = None
        self.bot: subprocess.Popen | None = None
        self.brain_server = None
        self._bot_log = None
        self._stopped = False
        self._started: list[int] = []

    # ------------------------------------------------------------------------ what the tests' session does its own way
    pipeline = "real"

    def _load_brain(self):
        """The model and what it is; it runs in this process, on the CPU."""
        from showdown_live import brain as brain_mod
        from vespasian.league import sources

        model, meta = (sources.from_file(self.model_file) if self.model_file
                       else sources.load(self.model_spec, self.league, self.seed))
        look = None
        if self.look_ahead:
            from showdown_live import look_ahead

            look = look_ahead.settings(self.look_ahead, None, model)
        self.brain = brain_mod.Brain(model, mode=self.mode, games_dir=self.games_dir, chat=self.chat, seed=self.seed,
                                     look_ahead=look)
        return self.brain, dict(meta, device=next(model.parameters()).device.type)

    def _more_bot_options(self) -> list[str]:
        return []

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

        the_brain, meta = self._load_brain()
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
        bot_args += self._more_bot_options()
        self._bot_log = open(self.runtime / "bot.log", "a")
        self.bot = subprocess.Popen(bot_args, cwd=ROOT, stdout=subprocess.PIPE, stderr=self._bot_log, text=True,
                                    start_new_session=True)
        json_lines(self.bot, lambda o: o.get("event") == "online", max(10.0, timeout - (time.time() - t0)),
                   log=self._bot_log)
        self.info = {"pids": self.pids(), "server_port": self.server.port,
                     "brain_port": self.brain_server.port, "bot": BOT_NAME, "model": meta,
                     "server_commit": self.server.commit, "runtime": str(self.runtime),
                     "games_dir": str(self.games_dir), "pipeline": self.pipeline,
                     "calc_mode": self.calc_mode, "started": time.time(), "owner": os.getpid()}
        return self.info

    # ----------------------------------------------------------------------------------------------- the rest
    def pids(self) -> list[int]:
        return [p.pid for p in (self.server.proc if self.server else None, self.bot) if p is not None]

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
