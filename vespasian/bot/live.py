"""Live mode: the bot on a Showdown server other than the one on this Mac, only when the person asks for it by name
(docs/verification/phase-8.md, Part B; checks 8.5c, 8.11d, 8.11e, 8.12).

Nothing in this file or in any test connects to the real Showdown server. Every test uses 127.0.0.1.

    KEYCHAIN_SERVICE, PASSWORD_ENV, keychain_command(account)
    preflight(*, confirm, account, env, keychain_cmd=None) -> password     refuses unless confirm and a password exists
        (the environment variable first, then the macOS keychain item); the password is returned to the caller and
        goes nowhere else: not to a file, a log, an argument list or a line of output
    LiveConfig(server, login_server, account, *, allow_remote=False, chat_win_chance=False)
    bot_args(config) -> the bot client's arguments
    server_facts(ws_url) / local_facts() / guard(facts, expected)        the version and rules guard (8.12)
    LoginStub()        a login server on 127.0.0.1 with a key made for this run; .url .key_id .key_file .close()
    login_only(config, *, password, runtime, timeout) -> {"logged_in", "name"}
    run(config, ...)   the `live` command's loop
"""
from __future__ import annotations

import html
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from vespasian.bot.session import (ENGINE_TOOLS, HOST, NODE, ROOT, _json_lines, _terminate)
from vespasian.bot.wsclient import WsClient, WsError

KEYCHAIN_SERVICE = "vespasian-showdown"
PASSWORD_ENV = "VESPASIAN_BOT_PASSWORD"
LOOPBACK = ("127.0.0.1", "localhost", "::1")
DEFAULT_SERVER = "wss://sim3.psim.us/showdown/websocket"
DEFAULT_LOGIN_SERVER = "https://play.pokemonshowdown.com/action.php"
FORMAT_IDS = ("gen9championsvgc2026regmd", "gen9championsvgc2026regmdbo3")


class LiveRefused(Exception):
    """Live mode was asked for in a way it will not allow; the message says what is missing."""


def keychain_command(account: str) -> list[str]:
    return ["security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-a", account, "-w"]


def preflight(*, confirm: bool, account: str, env, keychain_cmd=None) -> str:
    if not confirm:
        raise LiveRefused("live mode connects to a real server and needs --confirm-live; nothing was started")
    if not account or not str(account).strip():
        raise LiveRefused("live mode needs --account NAME (the bot's own Showdown account)")
    pw = env.get(PASSWORD_ENV)
    if pw:
        return pw
    cmd = keychain_cmd if keychain_cmd is not None else keychain_command(account)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    raise LiveRefused(f"no password: set {PASSWORD_ENV} or store it in the keychain with "
                      f"`security add-generic-password -s {KEYCHAIN_SERVICE} -a {account} -w`")


def _host(address: str) -> str:
    return (urlsplit(address).hostname or "").lower()


class LiveConfig:
    def __init__(self, server: str, login_server: str, account: str, *, allow_remote: bool = False,
                 chat_win_chance: bool = False):
        for what, addr in (("server", server), ("login server", login_server)):
            if _host(addr) not in LOOPBACK and not allow_remote:
                raise LiveRefused(f"the {what} address {addr!r} is not on this Mac; only `live --confirm-live` "
                                  f"connects anywhere else")
        self.server, self.login_server, self.account = server, login_server, account
        self.allow_remote, self.chat_win_chance = allow_remote, chat_win_chance


def bot_args(config: LiveConfig) -> list[str]:
    """The bot client's arguments for this config. The password is never an argument: the client reads it from its
    own environment (VESPASIAN_BOT_PASSWORD) at start-up and drops it."""
    args = ["--url", config.server, "--name", config.account, "--login-server", config.login_server,
            "--use-password-env"]
    if not config.chat_win_chance:
        args.append("--no-chat")
    return args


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
    /formathelp (as an unnamed guest; nothing is changed on the server)."""
    ws = WsClient(ws_url, timeout=timeout)
    try:
        if not ws.wait_for(lambda m: "|challstr|" in m, timeout):
            raise WsError("the server sent no greeting")
        ws.send("|/version")
        m = ws.wait_for(lambda m: "Server version:" in m, timeout)
        v = re.search(r"Server version: <b>([^<(]+)", m or "")
        facts = {"version": v.group(1).strip() if v else None, "formats": {}}
        for fid in FORMAT_IDS:
            ws.send(f"|/formathelp {fid}")
            box = ws.wait_for(lambda m: "<h2>" in m and "/raw" in m, timeout)
            if box:
                facts["formats"][fid] = _facts_from_replybox(box)
        return facts
    finally:
        ws.close()


def local_facts() -> dict:
    """The same facts, read from the pinned Showdown in node_modules."""
    r = subprocess.run([NODE, str(ENGINE_TOOLS / "bot_server.js"), "facts"], cwd=ROOT, capture_output=True, text=True,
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


# ----------------------------------------------------------------------------------------------- login stub
class LoginStub:
    """A login server for tests: it listens on 127.0.0.1 only, signs assertions with a key made for this run, and
    never keeps a password. The local server is started trusting that key (start_server(login_stub=...))."""

    def __init__(self):
        self.dir = Path(tempfile.mkdtemp(prefix="vespasian-loginstub-"))
        self.proc = subprocess.Popen([NODE, str(ENGINE_TOOLS / "bot_loginstub.js"), "--runtime", str(self.dir)],
                                     cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                                     start_new_session=True)
        try:
            ready, _ = _json_lines(self.proc, lambda o: o.get("ready") is True, 30)
        except Exception:
            self.close()
            raise
        self.url, self.key_id, self.key_file, self.port = ready["url"], ready["key_id"], ready["key_file"], ready["port"]

    def close(self) -> None:
        _terminate(self.proc, grace=5.0)
        shutil.rmtree(self.dir, ignore_errors=True)


def login_only(config: LiveConfig, *, password: str, runtime, timeout: float = 60.0) -> dict:
    """Logs the bot's account in once and disconnects: proves the login path without playing. The password reaches
    the client only through that child's environment."""
    runtime = Path(runtime)
    runtime.mkdir(parents=True, exist_ok=True)
    args = [NODE, str(ENGINE_TOOLS / "bot_client.js"), *bot_args(config), "--login-only"]
    env = {**os.environ, PASSWORD_ENV: password}
    p = subprocess.Popen(args, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
                         start_new_session=True)
    try:
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _terminate(p, grace=3.0)
        return {"logged_in": False, "name": config.account, "error": "timed out"}
    online = any(json.loads(x).get("event") == "online" for x in out.splitlines() if x.startswith("{"))
    res = {"logged_in": bool(online and p.returncode == 0), "name": config.account}
    if not res["logged_in"]:
        res["error"] = (err or out).replace(password, "***")[-500:]
    return res


# ------------------------------------------------------------------------------------------------- the loop
def run(config: LiveConfig, *, password: str, model="latest", league=None, games_dir, runtime, calc_mode="production",
        mode="trimmed", seed=0, team=None, log=print, model_file=None) -> int:
    """The `live` command: checks the server against the pinned copy, then plays challenges until Ctrl-C."""
    from vespasian.bot import brain as brain_mod
    from vespasian.bot import models

    from_file = models.from_file(model_file) if model_file else None      # refused before anything connects
    facts = server_facts(config.server)
    rep = guard(facts, local_facts())
    if not rep["ok"]:
        log("This server is not the one the bot was built for; it will not play here:")
        for d in rep["differences"]:
            log("  - " + d)
        return 3
    runtime, games_dir = Path(runtime), Path(games_dir)
    runtime.mkdir(parents=True, exist_ok=True)
    games_dir.mkdir(parents=True, exist_ok=True)
    mdl, meta = from_file or models.load(model, league, seed)
    brain = brain_mod.Brain(mdl, mode=mode, games_dir=games_dir, chat=config.chat_win_chance, seed=seed)
    bs = brain_mod.serve(brain, HOST, 0)
    args = [NODE, str(ENGINE_TOOLS / "bot_client.js"), *bot_args(config), "--games-dir", str(games_dir),
            "--brain-port", str(bs.port), "--team-seed", str(seed), "--calc-mode", calc_mode, "--parent",
            str(os.getpid())]
    if team:
        args += ["--team", str(team)]
    stop = threading.Event()
    prev = {s: signal.signal(s, lambda *_: stop.set()) for s in (signal.SIGINT, signal.SIGTERM)}
    logf = open(runtime / "bot.log", "a")
    proc = subprocess.Popen(args, cwd=ROOT, stdout=subprocess.PIPE, stderr=logf, text=True,
                            env={**os.environ, PASSWORD_ENV: password}, start_new_session=True)
    try:
        _json_lines(proc, lambda o: o.get("event") == "online", 90, log=logf)
        log(f"{config.account} is online on {config.server}, model version {meta.get('version')}. "
            f"Challenge it; press Ctrl-C to stop.")
        while not stop.is_set() and proc.poll() is None:
            time.sleep(0.5)
        return 0 if stop.is_set() else 1
    finally:
        _terminate(proc)
        bs.close()
        logf.close()
        for s, h in prev.items():
            signal.signal(s, h)
