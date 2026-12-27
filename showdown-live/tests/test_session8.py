"""`python showdown-live start`, up and down, against the pinned server and the login stub on this computer; and the
session and server the other tests and `verify phase-8` use (docs/verification/phase-8.md, Part B; checks 8.0a, 8.1a,
8.1b, 8.7). Each test checks only the processes it started itself.
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from livetest.session import LoginStub, descendants, make_home, probe_online, start_command, start_server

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


def _cleanup(proc, pids):
    """Only ever the processes this test started: the session, its descendants and the pids it reported. The
    descendants are read before the session is stopped, because its children run in their own sessions and are
    re-parented once it is gone."""
    for p in [*descendants(proc.pid), proc.pid, *pids]:
        if alive(p):
            try:
                os.kill(p, signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_cleanup_reaches_children_in_their_own_sessions(tmp_path):
    """A test that fails early knows no child pids; the session starts its children (the login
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


@pytest.fixture(scope="module")
def local(tmp_path_factory):
    stub = LoginStub()
    srv = start_server(tmp_path_factory.mktemp("session8") / "rt", login_stub=stub)
    yield srv, stub
    srv.stop()
    stub.close()


@pytest.mark.parametrize("sig", [signal.SIGINT, signal.SIGTERM])
def test_start_up_within_60_s_at_nice_10_and_a_stop_leaves_nothing(local, tmp_path, sig):
    srv, stub = local
    name = f"vspup{int(sig)}"
    home = make_home(tmp_path / "home", name)
    t0 = time.time()
    proc = subprocess.Popen(start_command(home, srv, stub, "--model", "v0", "--seed", SEED_SESSION, "--calc-mode",
                                          "verify", "--challenges-only"), cwd=ROOT, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, start_new_session=True)
    pids = []
    try:
        while not probe_online(srv.port, name):
            assert time.time() - t0 < 60 and proc.poll() is None, "bot not online within 60 s"
            time.sleep(0.3)
        pids = descendants(proc.pid)
        assert pids and all(alive(p) for p in pids)
        nice = lambda p: int(subprocess.run(["ps", "-o", "ni=", "-p", str(p)], capture_output=True, text=True).stdout)
        here = nice(os.getpid())
        assert [nice(p) for p in (proc.pid, *pids)] == [min(19, here + 10)] * (1 + len(pids))
        # a second start on the same folder is refused while this one lives
        r = subprocess.run(start_command(home, srv, stub, "--model", "v0"), cwd=ROOT, capture_output=True, text=True,
                           timeout=60)
        assert r.returncode == 2 and str(proc.pid) in r.stderr and "session.lock" in r.stderr, r.stderr
        os.killpg(proc.pid, sig)
        out, err = proc.communicate(timeout=30)
        assert proc.returncode == 0, err
        assert out.splitlines()[0].startswith(f"{name}: model V0 (") and "challenges only" in out.splitlines()[0]
        assert f"online as {name}" in out
        assert wait_gone([proc.pid, *pids]) == []
        assert not (home / "games" / "session.lock").exists()
    finally:
        _cleanup(proc, pids)


def test_latest_is_the_default_model():
    from showdown_live import cli, models, run

    args = cli.parser().parse_args(["start"])
    assert args.model is None and models.pick(args.which, models.read_models()) == ("MD-V1", "latest")
    assert args.calc_mode == "production"
    assert args.top is False
    assert (run.rated_format(args.format, args.sheets), args.sheets) == ("bo1", None)
    assert (args.challenges_only, args.max_games, args.chat_win_chance) == (False, None, False)


def test_server_listens_on_loopback_only_with_its_own_settings(tmp_path):
    """The launcher's generated settings (reading 15) and the real listening sockets of the server it started."""
    from showdown_live import safety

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
    from livetest.session import reply_time_report

    rep = reply_time_report([0.1] * 95 + [2.0] * 5, limit_s=1.0)
    assert rep["count"] == 100 and rep["p95_s"] == pytest.approx(0.1, abs=1e-9) and rep["passed"]
    rep = reply_time_report([0.1] * 94 + [2.0] * 6, limit_s=1.0)
    assert not rep["passed"]
