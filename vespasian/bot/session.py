"""Local mode: the pinned Showdown server, the page, the brain and the bot, started together and stopped together
(docs/verification/phase-8.md, Part B; checks 8.0a, 8.1a, 8.1b, 8.7).

    start_server(runtime, login_stub=None) -> Server      the pinned server on 127.0.0.1, a free port
        .host .port .pid .runtime .settings() .stop()
    LocalSession(runtime, *, model="latest", seed=0, league=None, team=None, games_dir=None,
                 calc_mode="production", page=True, chat=True, mode="trimmed", standin=False,
                 model_file=None)      model_file: a model file to play instead of model and league
        .start(timeout=60) -> info      the server, the page server, the brain (in this process, on the CPU) and the bot
        .info .games_dir .server_log(room) .pids() .bot_online() .stop() -> {"left": [pid, ...]}
    probe_online(server_port, name) -> bool       asks the server (/cmd userdetails) whether a name is connected
    reply_time_report(times, limit_s) -> {"count", "p95_s", "limit_s", "passed"}     the 8.7 measurement

Everything listens on 127.0.0.1 only. Every process this module starts gets its own process group and is stopped by
its process id; nothing here looks at, signals or counts any process it did not start.
"""
from __future__ import annotations

import json
import math
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

from vespasian.bot.wsclient import WsClient, WsError

ROOT = Path(__file__).resolve().parents[2]
ENGINE_TOOLS = ROOT / "engine" / "tools"
HOST = "127.0.0.1"
BOT_NAME = "Vespasian"
SERVER_COMMIT = "24c80eefdadc02bbcac1d3a3e69c9f89dad244f7"
NODE = "node"
PS_DIR = Path(os.path.realpath(ROOT / "node_modules" / "pokemon-showdown"))   # the pinned server copy


def free_port() -> int:
    s = socket.socket()
    s.bind((HOST, 0))
    port = s.getsockname()[1]
    s.close()
    return port


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:   # a zombie that has already exited counts as gone
        out = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
        return bool(out) and not out.startswith("Z")
    except OSError:
        return True


def _terminate(proc: subprocess.Popen, grace: float = 10.0) -> None:
    """Stops one process this module started (its own process group), first politely, then for certain."""
    if proc.poll() is not None:
        return
    for sig, wait in ((signal.SIGTERM, grace), (signal.SIGKILL, 10.0)):
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            break
        try:
            proc.wait(timeout=wait)
            return
        except subprocess.TimeoutExpired:
            continue


def _json_lines(proc: subprocess.Popen, want, timeout: float, log=None):
    """Reads the child's stdout until a JSON line for which want(obj) is true; other lines go to `log`."""
    end = time.time() + timeout
    got: dict = {}

    def reader():
        for line in proc.stdout:
            if log is not None:
                log.write(line)
                log.flush()
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if isinstance(obj, dict) and want(obj) and not got:
                got.update(obj)
                if log is None:
                    return

    t = threading.Thread(target=reader, daemon=True)
    t.start()
    while time.time() < end and not got and proc.poll() is None:
        time.sleep(0.05)
    if not got:
        raise RuntimeError(f"no ready line within {timeout:.0f} s" if proc.poll() is None
                           else f"the process exited with code {proc.returncode} before it was ready")
    return got, t


class Server:
    """The pinned Showdown server this module started."""

    host = HOST

    def __init__(self, proc: subprocess.Popen, port: int, runtime: Path, commit: str):
        self.proc, self.port, self.runtime, self.commit = proc, port, Path(runtime), commit
        self.pid = proc.pid

    def settings(self) -> dict:
        return json.loads((self.runtime / "settings.json").read_text())

    def stop(self) -> None:
        _terminate(self.proc)


def start_server(runtime, login_stub=None, *, timeout: float = 240.0) -> Server:
    """Starts the pinned server (bot_server.js) on 127.0.0.1 and a free port; returns once it answers a first
    connection (the first one takes a few seconds: the server loads its data then)."""
    runtime = Path(runtime).resolve()
    runtime.mkdir(parents=True, exist_ok=True)
    last = None
    for _ in range(3):
        port = free_port()
        args = [NODE, str(ENGINE_TOOLS / "bot_server.js"), "--runtime", str(runtime), "--port", str(port),
                "--parent", str(os.getpid())]
        if login_stub is not None:
            args += ["--login-url", login_stub.url, "--login-key-id", str(login_stub.key_id),
                     "--login-key-file", str(login_stub.key_file)]
        log = open(runtime / "server.log", "a")
        # cwd is the pinned copy itself: the server reads its package.json by a relative path
        proc = subprocess.Popen(args, cwd=PS_DIR, stdout=subprocess.PIPE, stderr=log, text=True, start_new_session=True)
        try:
            ready, _t = _json_lines(proc, lambda o: o.get("ready") is True, timeout, log=log)
            return Server(proc, int(ready["port"]), runtime, ready.get("commit", SERVER_COMMIT))
        except Exception as e:   # a port taken between choosing and binding: choose again
            last = e
            _terminate(proc)
    raise RuntimeError(f"the server did not start: {last}")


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
    client and the session that do not need the model. The product path (`play`, `live`, verify) never uses it."""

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
                 calc_mode="production", page=True, chat=True, mode="trimmed", standin=False, record_inputs=False,
                 model_file=None):
        self.runtime = Path(runtime).resolve()
        self.model_spec, self.seed, self.league, self.team = model, int(seed), league, team
        self.model_file = model_file
        self.games_dir = Path(games_dir).resolve() if games_dir else self.runtime / "games"
        self.calc_mode, self.page, self.chat, self.mode = calc_mode, bool(page), bool(chat), mode
        self.record_inputs = bool(record_inputs)   # development / verify: each decision's full inputs, for 8.4a
        self.standin = bool(standin)   # test helper only: the uniform brain and pipeline instead of the real ones
        self.info: dict = {}
        self.server: Server | None = None
        self.bot: subprocess.Popen | None = None
        self.brain_server = None
        self.page_server = None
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
        from vespasian.bot import brain as brain_mod
        from vespasian.bot import models

        if self.standin:
            meta = {"version": 0, "source": "none", "device": "cpu",
                    "note": "test helper: the uniform stand-in brain and pipeline"}
            the_brain = _UniformBrain(self.seed, self.games_dir)
        else:
            model, meta = (models.from_file(self.model_file) if self.model_file
                           else models.load(self.model_spec, self.league, self.seed))
            meta = dict(meta, device=next(model.parameters()).device.type)   # the model runs in this process, on the CPU
            the_brain = brain_mod.Brain(model, mode=self.mode, games_dir=self.games_dir, chat=self.chat, seed=self.seed)
        self.brain_server = brain_mod.serve(the_brain, HOST, 0)
        self.server = start_server(self.runtime, timeout=max(30.0, timeout))
        bot_args = [NODE, str(ENGINE_TOOLS / "bot_client.js"), "--url",
                    f"ws://{HOST}:{self.server.port}/showdown/websocket", "--name", BOT_NAME, "--games-dir",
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
        _json_lines(self.bot, lambda o: o.get("event") == "online", max(10.0, timeout - (time.time() - t0)),
                    log=self._bot_log)
        page_port, url = None, None
        from vespasian.bot import webclient

        client_commit = webclient.CLIENT_COMMIT   # the page this session serves (or would serve, with --no-page)
        if self.page:
            build = webclient.build()
            stamp = json.loads((build / "BUILD.json").read_text())
            if stamp.get("client_commit") != webclient.CLIENT_COMMIT:
                raise RuntimeError(f"the page build is stamped {stamp.get('client_commit')}, not {webclient.CLIENT_COMMIT}")
            self.page_server = webclient.serve(build, self.server.port)
            page_port, url = self.page_server.port, self.page_server.url
        self.info = {"pids": self.pids(), "server_port": self.server.port, "page_port": page_port,
                     "brain_port": self.brain_server.port, "url": url, "bot": BOT_NAME, "model": meta,
                     "server_commit": self.server.commit, "client_commit": client_commit, "runtime": str(self.runtime),
                     "games_dir": str(self.games_dir), "pipeline": "stand-in" if self.standin else "real",
                     "calc_mode": self.calc_mode, "started": time.time(), "owner": os.getpid()}
        tmp = self.runtime / "session.json.tmp"
        tmp.write_text(json.dumps(self.info, indent=1, default=str))
        tmp.replace(self.runtime / "session.json")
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
        if self.page_server is not None:
            self.page_server.close()
        if self.bot is not None:
            _terminate(self.bot)
        if self.brain_server is not None:
            self.brain_server.close()
        if self.server is not None:
            self.server.stop()
        if self._bot_log is not None:
            self._bot_log.close()
        marker = self.runtime / "session.json"
        if marker.exists():
            marker.unlink()
        return {"left": [p for p in self._started if alive(p)]}



def read_session(runtime) -> dict | None:
    f = Path(runtime) / "session.json"
    try:
        return json.loads(f.read_text())
    except (OSError, ValueError):
        return None
