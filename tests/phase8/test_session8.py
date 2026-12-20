"""Local mode, one command up and down (written before the code; docs/verification/phase-8.md, Part B; checks 8.0a,
8.1a, 8.1b, 8.7).

    python -m vespasian.bot play [--model latest|v0|golden|N] [--league DIR] [--team FILE] [--seed N]
                                 [--runtime DIR] [--games-dir DIR] [--calc-mode production|verify] [--no-page] [--top]
        starts the pinned server (127.0.0.1, a free port, no login security), the page server and the bot (name
        "Vespasian"; the model on the CPU in this process), prints "Open http://127.0.0.1:<port>/ in your browser",
        writes <runtime>/session.json {"pids", "server_port", "page_port", "brain_port", "url", "bot", "model",
        "server_commit", "client_commit"} and runs until Ctrl-C or `stop`
    python -m vespasian.bot stop [--runtime DIR]        stops that session; exit 0
    vespasian.bot.session.LocalSession(runtime, *, model="latest", seed=0, league=None, team=None, games_dir=None,
        calc_mode="production", page=True, chat=True, mode="trimmed")
        .start(timeout=60) -> info (the session.json content); .bot_online() -> bool; .stop() -> {"left": [pid]};
        .pids() -> every process it started (itself excluded)
Each test checks only the processes its own session started.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SEED_SESSION = 81003


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:  # a zombie child of a process that already exited counts as gone
        out = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
        return bool(out) and not out.startswith("Z")
    except OSError:
        return True


def wait_gone(pids, timeout=20):
    end = time.time() + timeout
    while time.time() < end and any(alive(p) for p in pids):
        time.sleep(0.2)
    return [p for p in pids if alive(p)]


def play(runtime, *extra):
    return subprocess.Popen([sys.executable, "-m", "vespasian.bot", "play", "--model", "v0", "--seed",
                             str(SEED_SESSION), "--runtime", str(runtime), "--calc-mode", "verify", *extra],
                            cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            start_new_session=True)


def wait_session(runtime, proc, timeout=60):
    end = time.time() + timeout
    f = Path(runtime) / "session.json"
    while time.time() < end:
        if f.exists():
            try:
                return json.loads(f.read_text())
            except json.JSONDecodeError:
                pass
        assert proc.poll() is None, proc.stderr.read()
        time.sleep(0.2)
    raise AssertionError("no session.json within 60 s")


def _descendants(pid):
    """Every live process below pid, found by parent id (children in their own sessions included)."""
    rows = subprocess.run(["ps", "-Ao", "pid=,ppid="], capture_output=True, text=True).stdout.split("\n")
    kids = {}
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


def _cleanup(proc, pids):
    """Only ever the processes this test started: the session, its descendants and the pids it reported. The
    descendants are read before the session is stopped, because its children run in their own sessions and are
    re-parented once it is gone."""
    for p in [*_descendants(proc.pid), proc.pid, *pids]:
        if alive(p):
            try:
                os.kill(p, signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_cleanup_reaches_children_in_their_own_sessions(tmp_path):
    """A test that fails before session.json exists knows no child pids; the session starts its children (the login
    stub, the server) in their own sessions, so killing the parent alone left them running. _cleanup finds the parent's
    descendants itself."""
    code = ("import subprocess,sys,time;"
            "c=subprocess.Popen([sys.executable,'-c','import time; time.sleep(120)'],start_new_session=True);"
            "print(c.pid,flush=True);time.sleep(120)")
    proc = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True, start_new_session=True)
    child = int(proc.stdout.readline())
    assert alive(child)
    _cleanup(proc, [])
    assert wait_gone([proc.pid, child]) == []


def test_play_up_within_60_s_and_ctrl_c_leaves_nothing(tmp_path):
    t0 = time.time()
    proc = play(tmp_path / "rt")
    info = {"pids": []}
    try:
        info = wait_session(tmp_path / "rt", proc)
        line = proc.stdout.readline()
        assert line.startswith("Open http://127.0.0.1:") and "in your browser" in line, line
        assert info["url"].startswith("http://127.0.0.1:")
        assert info["bot"] == "Vespasian" and info["model"]["version"] == 0
        assert info["server_commit"] == "24c80eefdadc02bbcac1d3a3e69c9f89dad244f7"
        assert info["client_commit"] == "568a884b42d6bda8da7952180afdf560aa51e162"
        from vespasian.bot.session import probe_online

        while not probe_online(info["server_port"], info["bot"]):
            assert time.time() - t0 < 60, "bot not online within 60 s"
            time.sleep(0.5)
        with urllib.request.urlopen(info["url"], timeout=10) as r:
            assert r.status == 200 and b"<html" in r.read().lower()
        assert time.time() - t0 < 60
        assert info["pids"] and all(alive(p) for p in info["pids"])
        os.killpg(proc.pid, signal.SIGINT)
        proc.wait(timeout=30)
        assert wait_gone([proc.pid, *info["pids"]]) == []
    finally:
        _cleanup(proc, info["pids"])


def test_stop_command_leaves_nothing(tmp_path):
    proc = play(tmp_path / "rt", "--no-page")
    info = {"pids": []}
    try:
        info = wait_session(tmp_path / "rt", proc)
        r = subprocess.run([sys.executable, "-m", "vespasian.bot", "stop", "--runtime", str(tmp_path / "rt")],
                           cwd=ROOT, capture_output=True, text=True, timeout=60)
        assert r.returncode == 0, r.stderr
        proc.wait(timeout=30)
        assert wait_gone([proc.pid, *info["pids"]]) == []
    finally:
        _cleanup(proc, info["pids"])


def test_stop_without_a_session_says_so(tmp_path):
    r = subprocess.run([sys.executable, "-m", "vespasian.bot", "stop", "--runtime", str(tmp_path / "none")],
                       cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert r.returncode == 1 and "no session" in r.stderr.lower()


def test_latest_is_the_default_model():
    from vespasian.bot import __main__ as cli

    args = cli.parser().parse_args(["play"])
    assert args.model == "latest"
    assert args.calc_mode == "production"
    assert args.top is False


def test_server_listens_on_loopback_only_with_its_own_settings(tmp_path):
    """The launcher's generated settings (reading 15) and the real listening sockets of the server it started."""
    from vespasian.bot import safety
    from vespasian.bot.session import start_server

    srv = start_server(tmp_path / "rt")
    try:
        assert srv.host == "127.0.0.1" and srv.port > 0
        cfg = srv.settings()
        assert cfg["bindaddress"] == "127.0.0.1"
        assert cfg["noguestsecurity"] is True and cfg["logchallenges"] is True
        assert cfg["loginserver"].startswith("http://127.0.0.1:")
        ents = safety.listening([srv.pid])
        assert any(e["port"] == srv.port for e in ents)
        assert safety.loopback_only(ents) == (True, [])
    finally:
        srv.stop()
    assert wait_gone([srv.pid]) == []


def test_reply_time_measurement_is_built(tmp_path):
    """8.7: the measurement exists and reports a 95th percentile over a list of reply times; the timed check itself
    runs only on a quiet machine, later."""
    from vespasian.bot.session import reply_time_report

    rep = reply_time_report([0.1] * 95 + [2.0] * 5, limit_s=1.0)
    assert rep["count"] == 100 and rep["p95_s"] == pytest.approx(0.1, abs=1e-9) and rep["passed"]
    rep = reply_time_report([0.1] * 94 + [2.0] * 6, limit_s=1.0)
    assert not rep["passed"]
