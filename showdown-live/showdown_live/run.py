"""The bot on Showdown: everything `python showdown-live start` does after its arguments are read (cli.py).

One Python process holds the model (on the CPU) and answers the Node client (src/main.js) on 127.0.0.1. The client is
one connection: when the connection is lost it ends, and a new one is started here after a pause. A newer version of the
model (models.py Follow) is taken between games: the client ends, and the next one plays with the new version.

    addresses(server, login_server, env) -> (server, login_server)      the real ones when neither is given; the two
        test addresses go together and must be on this computer; with SHOWDOWN_LIVE_LOOPBACK_ONLY=1 nothing else is
    check_team(path)                           Refused unless the pinned validator finds the team legal in both formats
    load_model(model, model_file, league, seed, name) -> (model, label, hash)      Refused with the store's own words
    LiveConfig(server, login_server, account, chat_win_chance=False)         bot_args(config) -> the client's arguments
    start_client(args, password, log) -> the client's process: the password goes in on its standard input, and nowhere
        else (not an argument, not the environment, not a file, not a line of output)
    login_only(config, *, password, timeout) -> {"logged_in", "name"[, "error"]}          one login, then the end
    rated_format(fmt, sheets) -> "bo1" or "bo3"; Refused when that format cannot have those team sheets
    server_facts(ws_url) / local_facts() / guard(facts, expected)            the version and rules guard (8.12)
    Lock(path)                                 one session per games folder
    redactor(password) -> text -> the same text with every written form of the password replaced
    Stop() counts the stop signals; a closed terminal (SIGHUP) counts as a first one, never as a second
    say(event) -> the line for one event of the client, or None
    keep_connected(attempt, stop) -> exit code            the pauses between connections
    run(config, ...) -> exit code: 0 stopped or done, 1 an error, 2 the login was refused, 3 the version guard

While VESPASIAN_CALC_VERIFY is set (development only; vespasian/calc/mode.py) addresses(), run() and login_only() refuse
every server that is not on this computer: a bot people play uses the approved calculator only.

Nothing in any test connects to the real Showdown server: they run with SHOWDOWN_LIVE_LOOPBACK_ONLY=1.
"""
from __future__ import annotations

import html
import json
import os
import queue
import random
import re
import signal
import subprocess
import threading
import time
from pathlib import Path
from typing import NamedTuple
from urllib.parse import quote, urlsplit

from showdown_live import Refused
from showdown_live.wsclient import WsClient, WsError

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "showdown-live" / "src"
MAIN_JS = SRC / "main.js"
NODE = "node"
HOST = "127.0.0.1"

LOOPBACK = ("127.0.0.1", "localhost", "::1")
DEFAULT_SERVER = "wss://sim3.psim.us/showdown/websocket"
DEFAULT_LOGIN_SERVER = "https://play.pokemonshowdown.com/action.php"
FORMAT_IDS = ("gen9championsvgc2026regmd", "gen9championsvgc2026regmdbo3")
FORMATS = dict(zip(("bo1", "bo3"), FORMAT_IDS))

LOST = 75                                              # the client's exit code for a lost connection, or none
LOGIN_REFUSED = 2
BACKOFF_S = (5, 10, 20, 40, 80, 160, 300)              # the last one again and again
SPREAD = 0.2                                           # each pause is up to this much longer, at random
GOOD_S = 60                                            # a connection that held this long starts the pauses again
ONLINE_WITHIN_S = 90
NEWER_EVERY_S = 30                                     # how often an idle bot looks for a newer version
LEAVE_S = 10                                           # what the second stop signal leaves the client
UNFINISHED = ("dropped", "stopped", "unknown")         # units that do not count towards --max-games
MAY_BE_LOST = "Stopped while not connected: a game that was open may be lost on time."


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


def terminate(proc: subprocess.Popen, grace: float = 10.0) -> None:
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


def json_lines(proc: subprocess.Popen, want, timeout: float, log=None):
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


# ------------------------------------------------------------------------------------------------- before the start
def _is_local(address: str) -> bool:
    return (urlsplit(address).hostname or "").lower() in LOOPBACK


def _refuse_unapproved(*servers: str) -> None:
    """Development runs may load a calculator build that is not approved; a bot on a real server never does."""
    from vespasian.calc import mode

    why = mode.refusal("a bot on a real server")
    if why and not all(_is_local(s) for s in servers):
        raise Refused(why)


def addresses(server, login_server, env) -> tuple[str, str]:
    if (server is None) != (login_server is None):
        raise Refused("--server and --login-server go together (they are for tests on this computer)")
    if server is None:
        if env.get("SHOWDOWN_LIVE_LOOPBACK_ONLY") == "1":
            raise Refused("this is a test run (SHOWDOWN_LIVE_LOOPBACK_ONLY=1): it may only connect to this "
                          "computer")
        _refuse_unapproved(DEFAULT_SERVER, DEFAULT_LOGIN_SERVER)
        return DEFAULT_SERVER, DEFAULT_LOGIN_SERVER
    for addr in (server, login_server):
        if not _is_local(addr):
            raise Refused(f"{addr!r} is not on this computer; --server and --login-server are for tests only")
    return server, login_server


def check_team(path) -> None:
    path = Path(path)
    if not path.is_file():
        raise Refused(f"no {path.name} in {path.parent}: paste your team there (Showdown's Import/Export text)")
    for fmt in FORMAT_IDS:
        r = subprocess.run([NODE, str(SRC / "check_team.js"), "--team", str(path.resolve()), "--format", fmt],
                           cwd=ROOT, capture_output=True, text=True, timeout=120)
        try:
            rep = json.loads(r.stdout.splitlines()[-1])
        except (IndexError, ValueError):
            raise Refused(f"the team in {path} could not be checked: {r.stderr[-500:]}") from None
        if not rep["ok"]:
            raise Refused(f"the team in {path} is not legal in {fmt}:\n  - " + "\n  - ".join(rep["problems"]))


def _model_block(meta: dict) -> dict | None:
    """The "look_ahead" block of the settings the model was trained with: from its file, else from its run folder."""
    from vespasian.league import export

    if "look_ahead" in meta or meta.get("source") == "file" or not meta.get("file"):
        return meta.get("look_ahead")
    return (export.run_settings(meta["file"]) or {}).get("look_ahead")


def load_model(model, model_file, league, seed, name=None) -> tuple:
    """(model, label, the first 12 digits of its weights' hash). The label is written with every game. model.look_ahead: its
    own look-ahead settings, or None."""
    from vespasian.league import model_api, names, sources, versions
    from vespasian.ops import pin

    try:
        mdl, meta = sources.from_file(model_file) if model_file else sources.load(model, league, seed)
    except sources.ModelSourceError as e:
        text = str(e)
        league = Path(league or sources.DEFAULT_LEAGUE)
        if isinstance(e.__context__, versions.VersionMismatch) and not model_file:
            try:
                rec = pin.record(league)
            except pin.PinError:
                rec = None
            if rec:
                text += (f"\nThe run in {league} is pinned to commit {str(rec.get('commit'))[:12]} and makes its "
                         "versions with that code. This folder's code reads other model inputs, so it cannot play this "
                         "version. Nothing was connected.")
        raise Refused(text) from None
    mdl.look_ahead = _model_block(meta)
    return mdl, f"{name + ' ' if name else ''}{names.of_meta(meta)}", model_api.weights_sha256(mdl)[:12]


def named(label: str, sha: str, look_ahead: dict | None) -> tuple:
    """(label, hash) as they are written with a game. A model that looks ahead is reported apart from the same model without:
    results.py takes games with one hash for one model's."""
    if not look_ahead:
        return label, sha
    n = look_ahead["depth"]
    return f"{label} + {n} turn{'s' if n > 1 else ''}", f"{sha}+la{n}"


class Lock:
    """<games>/session.lock holds the pid of the `start` that uses the folder. One left by a crash is taken over."""

    def __init__(self, path):
        self.path = Path(path)
        for _ in range(2):
            try:
                with open(self.path, "x") as f:
                    f.write(f"{os.getpid()}\n")
                return
            except FileExistsError:
                text = self.path.read_text().strip()
                if text.isdigit() and alive(int(text)):
                    break
                self.path.unlink(missing_ok=True)
        raise Refused(f"the bot is already running from this folder (process {text}); if it is not, delete {self.path}")

    def release(self) -> None:
        self.path.unlink(missing_ok=True)


# ------------------------------------------------------------------------------------------------- the client
class LiveConfig(NamedTuple):
    server: str
    login_server: str
    account: str
    chat_win_chance: bool = False


def bot_args(config: LiveConfig) -> list[str]:
    """The client's arguments for this config. The password is never one of them."""
    args = ["--url", config.server, "--name", config.account, "--login-server", config.login_server, "--password-stdin"]
    if not config.chat_win_chance:
        args.append("--no-chat")
    return args


def redactor(password: str):
    """As in src/client.js: as it is, URL-, HTML- and JSON-encoded."""
    page = html.escape(password, quote=False).replace('"', "&quot;")
    forms = {password, page, *(page.replace("'", q) for q in ("&#39;", "&#x27;", "&apos;")),
             json.dumps(password)[1:-1], json.dumps(password, ensure_ascii=False)[1:-1]}
    # every encoder leaves other signs as they are, writes a space as %20 or +, and its hex digits large or small
    for safe in ("", "*", "!'()*", "/"):
        u = quote(password, safe=safe)
        for v in (u, u.replace("~", "%7E")):
            for x in (v, v.replace("%20", "+")):
                forms |= {x, re.sub("%[0-9A-F]{2}", lambda m: m[0].lower(), x)}
    forms = sorted(forms - {""}, key=len, reverse=True)

    def redact(text: str) -> str:
        for f in forms:
            text = text.replace(f, "***")
        return text

    return redact


def start_client(args: list[str], password: str, log) -> subprocess.Popen:
    proc = subprocess.Popen([NODE, str(MAIN_JS), *args], cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=log, text=True, start_new_session=True)
    try:
        proc.stdin.write(password + "\n")
        proc.stdin.close()
    except BrokenPipeError:          # it ended first; its exit code says why
        pass
    return proc


def login_only(config: LiveConfig, *, password: str, timeout: float = 60.0) -> dict:
    """Logs the bot's account in once and disconnects: proves the login path without playing."""
    _refuse_unapproved(config.server, config.login_server)
    p = start_client([*bot_args(config), "--login-only"], password, subprocess.STDOUT)
    p.stdin = None                   # already closed; communicate() must not touch it
    try:
        out, _ = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        terminate(p, grace=3.0)
        return {"logged_in": False, "name": config.account, "error": "timed out"}
    online = any(json.loads(x).get("event") == "online" for x in out.splitlines() if x.startswith("{"))
    res = {"logged_in": bool(online and p.returncode == 0), "name": config.account}
    if not res["logged_in"]:
        res["error"] = redactor(password)(out)[-500:]
    return res


# ------------------------------------------------------------------------------------------------ version guard
def _facts_from_replybox(box: str) -> tuple[str, dict]:
    name = re.search(r"<h2>(.*?)</h2>", box)
    out = {"name": html.unescape(name.group(1)) if name else None, "rules": []}
    for label, key in (("Ruleset", "rules"), ("Bans", "bans"), ("Unbans", "unbans"), ("Restricted", "restricted")):
        m = re.search(rf"<b>{label}</b> - (.*?)(?:<br />|</details>)", box)
        if m:
            out[key] = [x for x in html.unescape(m.group(1)).split(", ") if x]
    return out


def server_facts(ws_url: str, timeout: float = 30.0) -> dict:
    """The server's version and the rules of the two formats the bot plays, read over the protocol with /version and
    /formathelp (as an unnamed guest; nothing is changed on the server). OSError or WsError when it cannot be
    reached."""
    ws = WsClient(ws_url, timeout=timeout)
    try:
        if not ws.wait_for(lambda m: "|challstr|" in m, timeout):
            raise WsError("the server sent no greeting")
        ws.send("|/version")
        m = ws.wait_for(lambda m: "Server version:" in m, timeout)
        if m is None:
            raise WsError("the server did not answer")
        v = re.search(r"Server version: <b>([^<(]+)", m)
        facts = {"version": v.group(1).strip() if v else None, "formats": {}}
        for fid in FORMAT_IDS:
            ws.send(f"|/formathelp {fid}")
            box = ws.wait_for(lambda m: "<h2>" in m and "/raw" in m, timeout)
            if box:
                facts["formats"][fid] = _facts_from_replybox(box)
                continue
            ws.send("|/version")         # a format the server does not have, or a server that is gone?
            if ws.wait_for(lambda m: "Server version:" in m, timeout) is None:
                raise WsError("the server did not answer")
        return facts
    finally:
        ws.close()


def local_facts() -> dict:
    """The same facts, read from the pinned Showdown in node_modules."""
    r = subprocess.run([NODE, str(SRC / "pinned_facts.js")], cwd=ROOT, capture_output=True, text=True,
                       timeout=120)
    if r.returncode != 0:
        raise RuntimeError(f"could not read the pinned server's facts: {r.stderr[-500:]}")
    d = json.loads(r.stdout.splitlines()[-1])
    return {"version": d["version"], "formats": d["formats"]}


def guard(facts: dict, expected: dict) -> dict:
    """Compares what a server reports with what the bot was built and trained for."""
    diffs: list[str] = []
    if facts.get("version") != expected.get("version"):
        diffs.append(f"server version is {facts.get('version')!r}, expected {expected.get('version')!r}")
    for fid, want in expected.get("formats", {}).items():
        got = facts.get("formats", {}).get(fid)
        if got is None:
            diffs.append(f"format {fid} is missing from the server")
            continue
        if got.get("name") != want.get("name"):
            diffs.append(f"format {fid} is named {got.get('name')!r}, expected {want.get('name')!r}")
        for key in sorted(set(want) | set(got)):
            if key == "name":
                continue
            a, b = list(got.get(key, [])), list(want.get(key, []))
            extra, missing = [x for x in a if x not in b], [x for x in b if x not in a]
            if extra:
                diffs.append(f"format {fid} {key}: the server has {', '.join(extra)} that was not expected")
            if missing:
                diffs.append(f"format {fid} {key}: the server lacks {', '.join(missing)}")
    return {"ok": not diffs, "differences": diffs}


# ------------------------------------------------------------------------------------------------- the session
def say(e: dict) -> str | None:
    kind = e.get("event")
    if kind == "online":
        return f"online as {e['name']}"
    if kind == "mode":
        return None if e["rated"] else f"rated games: off ({e['reason']}); challenges only"
    if kind == "searching":
        return "searching for a rated game"
    if kind == "challenge":
        fmt = next((k for k, v in FORMATS.items() if v == e["format"]), e["format"])
        return f"challenge from {e['from']} ({fmt}): {e['action']}" + (f" ({e['reason']})" if e["reason"] else "")
    if kind == "battle":
        return f"{e['room']}: {e['kind']} game against {e['opponent']}" + (" (taken up again)" if e["resumed"] else "")
    if kind == "unit":
        line = f"{e['room']}: {'no winner' if e['won'] is None else 'won' if e['won'] else 'lost'}"
        line += (f" ({e['ended']})" if e["ended"] != "win" else "") + f", {e['sheets']} sheets"
        if e["kind"] == "rated":
            line += (", no rating seen" if e["rating_after"] is None
                     else f", rating {e['rating_before']} -> {e['rating_after']}")
        if e.get("resumed_by"):
            line += f", begun by model {e['model']}, which it counts for"
        return line
    return None


class Stop:
    """Counts the stop signals. A plain counter: the code a signal interrupts may hold an Event's own lock."""

    def __init__(self):
        self.count = 0

    def __call__(self, *_):
        self.count += 1

    def hangup(self, *_):
        self.count = max(self.count, 1)

    def wait(self, seconds: float) -> bool:
        end = time.monotonic() + seconds
        while not self.count and (left := end - time.monotonic()) > 0:
            time.sleep(min(0.2, left))
        return self.count > 0


def keep_connected(attempt, stop, *, steps=BACKOFF_S, log=print, rnd=random.random) -> int:
    """attempt() -> (exit code, how many seconds it was online). A lost connection is tried again after a pause that
    grows; any other code ends the session."""
    k = 0
    while True:
        code, up = attempt()
        if code != LOST:
            return code
        if up >= GOOD_S:
            k = 0
        pause = steps[min(k, len(steps) - 1)] * (1 + SPREAD * rnd())
        k += 1
        if not stop.count:
            log(f"{'connection lost' if up else 'no connection'}; trying again in {pause:.0f} s")
        if stop.count or stop.wait(pause):
            log(MAY_BE_LOST)
            return 0


def _events(proc, log, redact=str) -> queue.Queue:
    """The client's JSON lines as they come, then None; every line also goes to the log file."""
    q: queue.Queue = queue.Queue()

    def read():
        for line in proc.stdout:
            log.write(redact(line))
            log.flush()
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if isinstance(e, dict):
                q.put(e)
        q.put(None)

    threading.Thread(target=read, daemon=True).start()
    return q


class _Session:
    """The connections of one `start`: the guard, then one client process, each time."""

    def __init__(self, config, password, args, expected, max_games, stop, logfile, log, brain=None, follow=None, look_ahead=None):
        self.config, self.password, self.args, self.expected = config, password, args, expected
        self.left, self.stop, self.logfile, self.log = max_games, stop, logfile, log
        self.redact = redactor(password)
        self.look_ahead = look_ahead
        self.brain, self.follow, self.next = brain, follow, None       # next: the version to play once no game is open

    def attempt(self) -> tuple[int, float]:
        while True:
            code, up = self._connection()
            # a lost connection may have left a game open: the version that began it finishes it
            if code or self.next is None or self.stop.count or self.left == 0:
                return code, up
            model, label, sha = self.next
            self.brain.use(model)
            label, sha = named(label, sha, self.look_ahead)
            for flag, value in (("--model-label", label), ("--model-sha", sha)):
                self.args[self.args.index(flag) + 1] = value
            self.next = None

    def _connection(self) -> tuple[int, float]:
        code = self._guard()
        if code is not None:
            return code, 0.0
        args = [*self.args, *(["--max-games", str(self.left)] if self.left is not None else [])]
        proc = start_client(args, self.password, self.logfile)
        try:
            code, up = self._follow(proc)
        finally:
            terminate(proc)
        if code == LOST and self.left == 0:          # the last game ended just before the connection did
            return 0, up
        return code, up

    def _guard(self) -> int | None:
        """None: the server is the one the bot was built for. Asked in a thread, so that a stop need not wait."""
        got: list = []

        def ask():
            try:
                got.append(server_facts(self.config.server))
            except Exception as e:                # an answer that is no answer raises anything: tried again like silence
                got.append(e)

        t = threading.Thread(target=ask, daemon=True)
        t.start()
        while t.is_alive() and not self.stop.count:
            t.join(0.1)
        if self.stop.count:
            return LOST
        if not isinstance(got[0], dict):
            self.log(f"cannot reach {self.config.server}: {str(got[0]) or type(got[0]).__name__}")
            return LOST
        rep = guard(got[0], self.expected)
        if rep["ok"]:
            return None
        self.log("This server is not the one the bot was built for; it will not play here:")
        for d in rep["differences"]:
            self.log("  - " + d)
        return 3

    def _follow(self, proc) -> tuple[int, float]:
        """One client from its start to its end, with the stop signals handed on: the first lets an open game finish,
        the second ends at once."""
        events, t0 = _events(proc, self.logfile, self.redact), time.monotonic()
        online, sent, leave_by, error, playing, unanswered = None, 0, None, None, False, False
        look_at, switching = None, False
        while True:
            now = time.monotonic()
            if online is None and (self.stop.count or now - t0 > ONLINE_WITHIN_S):
                return LOST, 0.0
            while sent < min(2, self.stop.count):
                sent += 1
                if sent == 1:
                    self.log("Stopping: the open game is finished first. Ctrl-C again to leave at once." if playing else
                             "Stopping: no game is open. One that is starting right now is still played; Ctrl-C again to "
                             "leave at once.")
                else:
                    leave_by = now + LEAVE_S
                # two different signals, so that two quick presses cannot arrive as one
                proc.send_signal(signal.SIGTERM if sent == 1 else signal.SIGINT)
            if leave_by is not None and now > leave_by:
                return 1, now - online
            if self.follow and online is not None and not (playing or switching or sent) and now >= look_at:
                look_at = now + NEWER_EVERY_S
                self.next = self.next or self.follow.newer()
                if self.next:
                    switching = True
                    self.log(f"{self.next[1]} was promoted: the bot goes on with it, and logs in again for that.")
                    proc.send_signal(signal.SIGUSR2)          # ends once no game is open, one that starts now included
            try:
                e = events.get(timeout=0.2)
            except queue.Empty:
                continue
            if e is None:
                break
            if e.get("event") == "online":
                online = time.monotonic()
                look_at = online + NEWER_EVERY_S
            elif e.get("event") == "battle":
                playing = True
            elif e.get("event") == "unit":
                playing, look_at = False, 0.0
                if e["ended"] not in UNFINISHED and self.left is not None:
                    self.left -= 1
            elif e.get("event") == "end":
                error, unanswered = e.get("error"), e.get("unanswered")
            line = say(e)
            if line:
                self.log(line)
        code = proc.wait()
        if error and not (code == LOST and online is not None):      # a lost connection is said by keep_connected
            self.log(self.redact(error))
        if code not in (0, 1, LOGIN_REFUSED, LOST):
            self.log(f"the Showdown client ended by itself (code {code}); see {self.logfile.name}")
            code = 1
        up = time.monotonic() - online if online is not None else 0.0
        return code, min(up, GOOD_S - 1) if unanswered else up      # a server that ignores the search: longer pauses too


def rated_format(fmt: str | None, sheets: str | None) -> str:
    """The rated games' format. In best of one the opponent can keep the sheets closed, and only after the match is made;
    in best of three they are always open. So one kind of sheets means one format."""
    want = {"open": "bo3", "closed": "bo1"}.get(sheets)
    if want and fmt not in (None, want):
        raise Refused("--open plays best of three only: in best of one the opponent can keep the sheets closed"
                      if sheets == "open" else "--close plays best of one only: best of three always shows the sheets")
    return want or fmt or "bo1"


def run(config: LiveConfig, *, password: str, model, label: str, sha: str, home, team, fmt: str = "bo1",
        rated: bool = True, max_games=None, stop_grace_s=None, calc_mode="production", mode="trimmed", seed=0,
        steps=BACKOFF_S, quiet_s=None, look_ahead=None, log=print, follow=None, sheets=None) -> int:
    label, sha = named(label, sha, look_ahead)
    from showdown_live import brain as brain_mod

    _refuse_unapproved(config.server, config.login_server)
    expected = local_facts()
    games = Path(home) / "games"
    games.mkdir(parents=True, exist_ok=True)
    lock = Lock(games / "session.lock")
    stop = Stop()
    handlers = {signal.SIGINT: stop, signal.SIGTERM: stop}
    if signal.getsignal(signal.SIGHUP) != signal.SIG_IGN:           # under nohup a closed terminal means nothing
        handlers[signal.SIGHUP] = stop.hangup
    before = {s: signal.signal(s, h) for s, h in handlers.items()}
    try:
        player = brain_mod.Brain(model, mode=mode, games_dir=games, chat=config.chat_win_chance, seed=seed,
                                 look_ahead=look_ahead)
        brain = brain_mod.serve(player, HOST, 0)
        try:
            args = [*bot_args(config), "--games-dir", str(games), "--brain-port", str(brain.port), "--calc-mode",
                    calc_mode, "--parent", str(os.getpid()), "--team", str(team), "--ladder", FORMATS[fmt],
                    "--model-label", label, "--model-sha", sha]
            if sheets:
                args += ["--sheets", sheets]
            if not rated:
                args.append("--challenges-only")
            if stop_grace_s is not None:
                args += ["--stop-grace-s", str(stop_grace_s)]
            if quiet_s is not None:
                args += ["--quiet-ms", str(round(1000 * quiet_s))]
            what = f"rated {fmt} + challenges" if rated else "challenges only"
            if sheets:
                what += f" ({fmt}), {sheets} team sheets only"
            log(f"{config.account}: model {label} ({sha}), team {team}, {what}, one game at a time.")
            if look_ahead:
                log("looking ahead: " + ", ".join(f"{k}={v}" for k, v in look_ahead.items()))
            if follow:
                log("It goes on with a newer version by itself when one is promoted, between games.")
            with open(games / "bot.log", "a") as logfile:
                s = _Session(config, password, args, expected, max_games, stop, logfile, log, player, follow, look_ahead)
                return keep_connected(s.attempt, stop, steps=steps, log=log)
        finally:
            brain.close()
    finally:
        lock.release()
        for s, h in before.items():
            signal.signal(s, h)
