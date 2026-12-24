"""Live mode, tested only against this Mac (written before the code; docs/verification/phase-8.md, Part B; checks
8.5c, 8.11d, 8.11e, 8.12). Nothing here ever connects to the real Showdown server or any address but 127.0.0.1.

    vespasian/bot/live.py
        KEYCHAIN_SERVICE = "vespasian-showdown"; PASSWORD_ENV = "VESPASIAN_BOT_PASSWORD"
        keychain_command(account) -> ["security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-a", account, "-w"]
        preflight(*, confirm, account, env, keychain_cmd=None) -> password      LiveRefused when confirm is False, the
            account is empty, or neither the environment nor the keychain gives a password
        LiveConfig(server, login_server, account, *, allow_remote=False, chat_win_chance=False)
            refuses (LiveRefused) any server or login address other than 127.0.0.1/localhost unless allow_remote;
            only the `live` command with --confirm-live sets allow_remote
        bot_args(config) -> the bot client's arguments; the win-chance line is off unless chat_win_chance
        server_facts(ws_url, timeout=30) -> {"version", "formats": {id: {"name", "rules": [...]}}}
        local_facts() -> the same, read from the pinned Showdown in node_modules
        guard(facts, expected) -> {"ok", "differences": [text]}
        LoginStub(): a login server on 127.0.0.1 that signs assertions with a key made for this run (the local
            server is started trusting that key); .url, .close(); it never keeps a password
    python -m vespasian.bot live --account NAME --confirm-live [--chat-win-chance] [--server URL] [--login-server URL]
"""
from __future__ import annotations

import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def test_live_needs_the_explicit_flag():
    from showdown_live import run as live

    with pytest.raises(live.LiveRefused, match="--confirm-live"):
        live.preflight(confirm=False, account="vbot", env={live.PASSWORD_ENV: "x"})


def test_live_needs_a_password_from_env_or_keychain(tmp_path):
    from showdown_live import run as live

    fail = tmp_path / "security-fail"
    fail.write_text("#!/bin/sh\nexit 44\n")
    fail.chmod(fail.stat().st_mode | stat.S_IEXEC)
    with pytest.raises(live.LiveRefused, match="password"):
        live.preflight(confirm=True, account="vbot", env={}, keychain_cmd=[str(fail)])
    assert live.preflight(confirm=True, account="vbot", env={live.PASSWORD_ENV: "from-env"},
                          keychain_cmd=[str(fail)]) == "from-env"
    ok = tmp_path / "security-ok"
    ok.write_text("#!/bin/sh\necho from-keychain\n")
    ok.chmod(ok.stat().st_mode | stat.S_IEXEC)
    assert live.preflight(confirm=True, account="vbot", env={}, keychain_cmd=[str(ok)]) == "from-keychain"


def test_keychain_command_shape():
    from showdown_live import run as live

    assert live.keychain_command("vbot") == ["security", "find-generic-password", "-s", "vespasian-showdown",
                                             "-a", "vbot", "-w"]


def test_cli_refuses_without_the_flag_and_connects_nowhere():
    r = subprocess.run([sys.executable, "-m", "vespasian.bot", "live", "--account", "vbot"], cwd=ROOT,
                       capture_output=True, text=True, timeout=60,
                       env={**os.environ, "VESPASIAN_BOT_PASSWORD": "never-used"})
    assert r.returncode == 2 and "--confirm-live" in r.stderr
    assert "never-used" not in r.stdout + r.stderr


def test_remote_addresses_refused_unless_allowed():
    from showdown_live import run as live

    with pytest.raises(live.LiveRefused):
        live.LiveConfig("wss://example.invalid/showdown/websocket", "http://127.0.0.1:1/action.php", "vbot")
    with pytest.raises(live.LiveRefused):
        live.LiveConfig("ws://127.0.0.1:1/showdown/websocket", "https://example.invalid/api/login", "vbot")
    live.LiveConfig("ws://127.0.0.1:1/showdown/websocket", "http://127.0.0.1:2/action.php", "vbot")


def test_win_chance_off_by_default_in_live_mode():
    from showdown_live import run as live

    off = live.bot_args(live.LiveConfig("ws://127.0.0.1:1/showdown/websocket", "http://127.0.0.1:2/a", "vbot"))
    on = live.bot_args(live.LiveConfig("ws://127.0.0.1:1/showdown/websocket", "http://127.0.0.1:2/a", "vbot",
                                       chat_win_chance=True))
    assert "--no-chat" in off and "--no-chat" not in on


def test_guard_refuses_a_different_version_with_different_rules_and_names_it():
    from showdown_live import run as live

    expected = {"version": "24c80eefdadc02bbcac1d3a3e69c9f89dad244f7",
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


def test_server_facts_of_the_local_server_match_the_pinned_copy(tmp_path):
    """The proceed case on a real (local) server: the facts read over the protocol equal the pinned copy's."""
    from showdown_live import run as live
    from livetest.session import start_server

    srv = start_server(tmp_path / "rt")
    try:
        facts = live.server_facts(f"ws://127.0.0.1:{srv.port}/showdown/websocket")
        rep = live.guard(facts, live.local_facts())
        assert rep == {"ok": True, "differences": []}
    finally:
        srv.stop()


def test_stub_login_leaves_the_planted_password_nowhere(tmp_path):
    """8.11e: a live-mode login against the local server and the login stub with a planted test password; afterwards
    the password is in 0 files (the session's runtime folder, the project's runs/ and games/ folders, the logs) and
    in 0 lines of output."""
    from showdown_live import run as live
    from showdown_live import safety
    from livetest.session import start_server

    secret = "planted-test-password-" + os.urandom(6).hex()
    stub = live.LoginStub()
    srv = start_server(tmp_path / "rt", login_stub=stub)
    try:
        cfg = live.LiveConfig(f"ws://127.0.0.1:{srv.port}/showdown/websocket", stub.url, "vbottest")
        out = live.login_only(cfg, password=secret, runtime=tmp_path / "rt", timeout=60)
        assert out["logged_in"] is True and out["name"] == "vbottest"
        assert secret not in repr(out)
    finally:
        srv.stop()
        stub.close()
    roots = [tmp_path, ROOT / "runs", ROOT / "games"]
    assert safety.find_secret(secret, [r for r in roots if r.exists()]) == []
