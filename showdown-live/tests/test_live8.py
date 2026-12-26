"""`python showdown-live start`: what it refuses, where the password goes, and the version guard. Everything runs
against this computer only (docs/verification/phase-8.md, Part B; checks 8.5c, 8.11d, 8.11e, 8.12).

    showdown_live/run.py
        addresses(server, login_server, env) -> (server, login_server)      the real ones when neither is given; the two
            test addresses go together and must be on this computer; with SHOWDOWN_LIVE_LOOPBACK_ONLY nothing else is
        LiveConfig(server, login_server, account, chat_win_chance=False); bot_args(config)
        server_facts(ws_url, timeout=30) -> {"version", "formats": {id: {"name", "rules": [...]}}}
        local_facts() -> the same, read from the pinned Showdown in node_modules
        guard(facts, expected) -> {"ok", "differences": [text]}
        login_only(config, *, password, timeout) -> {"logged_in", "name"[, "error"]}
"""
from __future__ import annotations

import http.server
import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from livetest.session import LoginStub, make_home, start_command, start_server
from showdown_live import Refused, safety
from showdown_live import run as live

ROOT = Path(__file__).resolve().parents[2]
FX = ROOT / "engine" / "test" / "fixtures" / "bot-teams"
SECRET = "planted-test-password-" + os.urandom(6).hex()


class Listener:
    """A port nobody should connect to."""

    def __init__(self):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen()
        self.sock.setblocking(False)
        at = f"127.0.0.1:{self.sock.getsockname()[1]}"
        self.args = ["--server", f"ws://{at}/showdown/websocket", "--login-server", f"http://{at}/action.php"]

    def untouched(self):
        try:
            self.sock.accept()
            return False
        except BlockingIOError:
            return True
        finally:
            self.sock.close()


def start(home, *args, env=None):
    return subprocess.run([sys.executable, "showdown-live", "start", "--home", str(home), *map(str, args)], cwd=ROOT,
                          capture_output=True, text=True, timeout=120, env={**os.environ, **(env or {})})


# ------------------------------------------------------------------------------------------------- refusals
def _no_env(home):
    (home / ".env").unlink()


def _empty_password(home):
    (home / ".env").write_text("SHOWDOWN_USERNAME=vbot\nSHOWDOWN_PASSWORD=\n")


def _no_team(home):
    (home / "team.txt").unlink()


def _illegal_team(home):
    (home / "team.txt").write_text(json.loads((FX / "illegal.json").read_text())[0]["team"])


@pytest.mark.parametrize("change, args, says", [
    (_no_env, [], "no .env in"),
    (_empty_password, [], "SHOWDOWN_PASSWORD is empty in"),
    (_no_team, [], "no team.txt in"),
    (_illegal_team, [], "Species Clause"),
    (None, ["--max-games", "0"], "--max-games"),
    (None, ["--stop-grace-s", "-1"], "--stop-grace-s"),
    (None, ["--backoff-s", "abc"], "--backoff-s 'abc' is not a list of seconds"),
    (None, ["--backoff-s", ""], "--backoff-s"),
    (None, ["--backoff-s", "5,-1"], "--backoff-s"),
    (None, ["--backoff-s", "nan"], "--backoff-s"),
    (None, ["--league", "no-such-league"], "no promoted iteration"),
    (None, ["--model-file", "none.safetensors"], "none.safetensors"),
])
def test_each_missing_piece_refuses_before_connecting(tmp_path, change, args, says):
    home, lis = make_home(tmp_path / "home", "vbot", SECRET), Listener()
    if change:
        change(home)
    # a password that is only in the environment is never used
    r = start(home, *lis.args, *args, env={"SHOWDOWN_PASSWORD": SECRET})
    assert r.returncode == 2 and r.stderr.startswith("refused: ") and says in r.stderr, r.stderr
    assert "Traceback" not in r.stderr and SECRET not in r.stdout + r.stderr
    assert lis.untouched() and not (home / "games").exists()


def test_a_home_folder_inside_the_league_is_refused(tmp_path):
    lis = Listener()
    home = make_home(tmp_path / "league" / "bot", "vbot")
    r = start(home, *lis.args, "--league", tmp_path / "league", "--model", "v0")
    assert r.returncode == 2 and "inside the league folder" in r.stderr
    assert lis.untouched() and not (home / "games").exists()


def test_the_test_addresses_go_together_and_are_on_this_computer(monkeypatch):
    monkeypatch.delenv("VESPASIAN_CALC_VERIFY", raising=False)      # (set: tests/v2/test_w0b.py)
    ws, login = "ws://127.0.0.1:1/showdown/websocket", "http://localhost:2/action.php"
    assert live.addresses(ws, login, {}) == (ws, login)
    assert live.addresses(None, None, {}) == (live.DEFAULT_SERVER, live.DEFAULT_LOGIN_SERVER)
    for a, b in ((ws, None), (None, login), ("wss://example.invalid/x", login), (ws, "https://example.invalid/x")):
        with pytest.raises(Refused):
            live.addresses(a, b, {})
    with pytest.raises(Refused, match="this is a test run"):
        live.addresses(None, None, {"SHOWDOWN_LIVE_LOOPBACK_ONLY": "1"})


def test_a_test_run_never_reaches_the_real_server(tmp_path):
    """The guard every test inherits from conftest.py, through the command itself."""
    assert os.environ["SHOWDOWN_LIVE_LOOPBACK_ONLY"] == "1"
    r = start(make_home(tmp_path / "home", "vbot"))
    assert r.returncode == 2 and "it may only connect to this computer" in r.stderr
    assert not (tmp_path / "home" / "games").exists()


def test_win_chance_off_by_default():
    ws, login = "ws://127.0.0.1:1/showdown/websocket", "http://127.0.0.1:2/a"
    off = live.bot_args(live.LiveConfig(ws, login, "vbot"))
    on = live.bot_args(live.LiveConfig(ws, login, "vbot", chat_win_chance=True))
    assert "--no-chat" in off and "--no-chat" not in on


# ------------------------------------------------------------------------------------------------- the version guard
def test_guard_refuses_a_different_version_with_different_rules_and_names_it():
    expected = {"version": "54ec6f0868122a11932f820f89494ad6acb0f733",
                "formats": {"gen9championsvgc2026regmd": {"name": "[Gen 9 Champions] VGC 2026 Reg M-D",
                                                          "rules": ["Flat Rules", "VGC Timer",
                                                                    "Open Team Sheets"]}}}
    other = {"version": "0000000000000000000000000000000000000000",
             "formats": {"gen9championsvgc2026regmd": {"name": "[Gen 9 Champions] VGC 2026 Reg M-D",
                                                       "rules": ["Flat Rules", "VGC Timer", "Open Team Sheets",
                                                                 "Item Clause = 2"]}}}
    rep = live.guard(other, expected)
    assert rep["ok"] is False
    text = " ".join(rep["differences"])
    assert "Item Clause = 2" in text and "0000000" in text
    assert live.guard(expected, expected) == {"ok": True, "differences": []}


@pytest.fixture(scope="module")
def local(tmp_path_factory):
    base = tmp_path_factory.mktemp("live8")
    stub = LoginStub()
    srv = start_server(base / "rt", login_stub=stub)
    yield {"base": base, "srv": srv, "stub": stub}
    srv.stop()
    stub.close()


def test_server_facts_of_the_local_server_match_the_pinned_copy(local):
    """The proceed case on a real (local) server: the facts read over the protocol equal the pinned copy's."""
    facts = live.server_facts(local["srv"].url)
    assert live.guard(facts, live.local_facts()) == {"ok": True, "differences": []}


# ------------------------------------------------------------------------------------------------- the password
def test_stub_login_leaves_the_planted_password_nowhere(local, tmp_path):
    """8.11e: `start` on the local server and the login stub with a planted password in `.env`. While it runs, the
    password is in no argument and no environment of its processes; afterwards it is in 0 files but `.env` itself and in
    0 lines of output."""
    from livetest.session import descendants, probe_online

    home = make_home(tmp_path / "home", "vbottest", SECRET)
    out = open(tmp_path / "out.txt", "w+")
    p = subprocess.Popen(start_command(home, local["srv"], local["stub"], "--model", "v0", "--calc-mode", "verify",
                                       "--challenges-only"), cwd=ROOT, stdout=out, stderr=subprocess.STDOUT)
    try:
        end = time.time() + 90
        while not probe_online(local["srv"].port, "vbottest"):
            assert time.time() < end and p.poll() is None, Path(out.name).read_text()
            time.sleep(0.3)
        pids = [p.pid, *descendants(p.pid)]
        assert len(pids) >= 2
        for pid in pids:
            assert SECRET not in subprocess.run(["ps", "-ww", "-o", "args=", "-p", str(pid)], capture_output=True,
                                                text=True).stdout
            if Path("/proc").is_dir():
                assert SECRET.encode() not in Path(f"/proc/{pid}/environ").read_bytes()
        # started with it in the environment, both checks above would find it (the negative control)
        planted = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", SECRET],
                                   env={**os.environ, "X": SECRET})
        try:
            time.sleep(0.5)
            assert SECRET in subprocess.run(["ps", "-ww", "-o", "args=", "-p", str(planted.pid)], capture_output=True,
                                            text=True).stdout
            if Path("/proc").is_dir():
                assert SECRET.encode() in Path(f"/proc/{planted.pid}/environ").read_bytes()
        finally:
            planted.kill()
            planted.wait()
        p.terminate()
        assert p.wait(timeout=30) == 0
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()
        out.close()
    roots = [tmp_path, local["base"], ROOT / "runs", ROOT / "showdown-live" / "games"]
    found = safety.find_secret(SECRET, [r for r in roots if r.exists()])
    assert [str(f) for f in found] == [str(home / ".env")]


def test_login_only(local):
    cfg = live.LiveConfig(local["srv"].url, local["stub"].url, "vbotonly")
    out = live.login_only(cfg, password=SECRET, timeout=60)
    assert out == {"logged_in": True, "name": "vbotonly"}


@pytest.mark.parametrize("trouble", [None, b"<html>down for maintenance</html>"])
def test_a_refused_login_ends_with_2_and_is_not_tried_again(local, tmp_path, trouble):
    """Nor is it confused with a login server in trouble, which is named and tried again after the pause."""
    asked = []

    class No(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            asked.append(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(trouble if trouble and len(asked) == 1 else b']{"actionsuccess":false,"assertion":";"}')

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), No)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    home = make_home(tmp_path / "home", "vbotrefused", SECRET)
    try:
        r = start(home, "--server", local["srv"].url, "--login-server", f"http://127.0.0.1:{srv.server_port}/", "--model",
                  "v0", "--calc-mode", "verify", "--backoff-s", "0.1")
    finally:
        srv.shutdown()
        srv.server_close()
    assert r.returncode == 2 and "the login server refused the login" in r.stdout + r.stderr, r.stdout + r.stderr
    assert len(asked) == (2 if trouble else 1)
    said = f"the login server (127.0.0.1:{srv.server_port}) gave no proper answer (HTTP 200); it may be down\n" \
           "no connection; trying again in 0 s\n"
    assert (said in r.stdout) is bool(trouble), r.stdout
    assert SECRET not in r.stdout + r.stderr
    assert not (home / "games" / "session.lock").exists()
