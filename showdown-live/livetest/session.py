"""Test tools: the pinned Showdown server on this computer, a login server for it, and a bot session on them
(docs/verification/phase-8.md, Part B; checks 8.0a, 8.1b, 8.7). The product never loads this folder; the server and the session
themselves are the product's own (showdown_live/local_session.py).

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
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from showdown_live import local_session
from showdown_live.local_session import BOT_NAME, Server, start_server  # noqa: F401 (the tests take them from here)
from showdown_live.run import HOST, NODE, ROOT, json_lines, terminate
from showdown_live.wsclient import WsClient, WsError

TOOLS = Path(__file__).resolve().parent
TEAMS = ROOT / "engine" / "test" / "fixtures" / "bot-teams"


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


class LocalSession(local_session.LocalSession):
    """The local session with what only the tests need: standin (the uniform brain and pipeline instead of the real ones),
    record_inputs (each decision's full inputs, for 8.4a), bot_online() and server_log(room)."""

    def __init__(self, runtime, *, standin=False, record_inputs=False, **options):
        super().__init__(runtime, **options)
        self.standin, self.record_inputs = bool(standin), bool(record_inputs)
        if self.standin:
            self.pipeline = "stand-in"

    def _load_brain(self):
        if not self.standin:
            return super()._load_brain()
        return _UniformBrain(self.seed, self.games_dir), {
            "version": 0, "source": "none", "device": "cpu", "note": "test helper: the uniform stand-in brain and pipeline"}

    def _more_bot_options(self) -> list[str]:
        return ["--standin-pipeline"] * self.standin + ["--record-inputs"] * self.record_inputs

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
