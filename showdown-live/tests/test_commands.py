"""start.command and stop.command: what a double click in Finder runs. Copies of the two in a temp project, with a stand-in
for the bot."""
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]
BOT = """import os, signal, sys, time
if sys.argv[1:2] != ["start"]:
    sys.exit(9)
print("started", sys.argv[2:], os.getcwd(), flush=True)
got = []
for s in (signal.SIGHUP, signal.SIGTERM):
    signal.signal(s, lambda n, f: got.append(signal.Signals(n).name))
lock = os.path.join(os.path.dirname(os.path.abspath(__file__)), "games", "session.lock")
open(lock, "w").write(f"{os.getpid()}\\n")
finish = None
while "SIGTERM" not in got and (finish is None or time.time() < finish):
    if got and finish is None:
        finish = time.time() + float(os.environ.get("GAME_S", "1"))
    time.sleep(0.02)
os.unlink(lock)
print("ended", got, flush=True)
"""


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "my project"                       # a space in the path
    (root / "showdown-live/games").mkdir(parents=True)
    (root / ".venv/bin").mkdir(parents=True)
    (root / ".venv/bin/python").symlink_to(sys.executable)
    (root / "showdown-live/__main__.py").write_text(BOT)
    for n in ("start.command", "stop.command"):
        shutil.copy2(HERE / n, root / "showdown-live" / n)
    return root / "showdown-live"


def start(project, *args, **env):
    p = subprocess.Popen([project / "start.command", *args], cwd="/", text=True, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, env={**os.environ, **env})
    end = time.time() + 20
    while not (project / "games/session.lock").exists():
        assert time.time() < end and p.poll() is None
        time.sleep(0.02)
    time.sleep(0.1)
    return p


def stop(project, *args):
    return subprocess.run([project / "stop.command", *args], cwd="/", text=True, capture_output=True, timeout=30)


def test_both_can_be_run_and_git_keeps_that():
    for n in ("start.command", "stop.command"):
        assert os.access(HERE / n, os.X_OK)
        assert "caffeinate" not in (HERE / n).read_text()


def test_start_runs_the_bot_in_the_project_and_hands_options_on(project):
    p = start(project, "--challenges-only")
    r = stop(project)
    out = p.communicate(timeout=20)[0]
    assert out.startswith(f"started ['--challenges-only'] {project.parent}\n")
    assert (r.returncode, p.returncode) == (0, 0)


def test_stop_waits_for_the_open_game_and_twice_is_not_a_hurry(project):
    p = start(project, GAME_S="3")
    first = subprocess.Popen([project / "stop.command"], text=True, stdout=subprocess.PIPE)
    time.sleep(0.5)
    r = stop(project)
    assert p.communicate(timeout=20)[0].splitlines()[-1] == "ended ['SIGHUP', 'SIGHUP']"
    assert "The bot has stopped." in r.stdout and "The bot has stopped." in first.communicate(timeout=20)[0]


def test_stop_now_leaves_at_once(project):
    p = start(project, GAME_S="60")
    t = time.time()
    assert stop(project, "--now").returncode == 0
    assert time.time() - t < 10
    assert p.communicate(timeout=20)[0].splitlines()[-1] == "ended ['SIGHUP', 'SIGTERM']"


@pytest.mark.parametrize("lock", [None, "", "rubbish\n", "999999999\n"])
def test_stop_says_so_when_no_bot_runs(project, lock):
    if lock is not None:
        (project / "games/session.lock").write_text(lock)
    r = stop(project)
    assert (r.returncode, r.stdout) == (0, "The bot is not running.\n")


def test_stop_never_touches_another_program(project):
    other = subprocess.Popen(["sleep", "30"])
    try:
        (project / "games/session.lock").write_text(f"{other.pid}\n")
        assert stop(project).stdout == "The bot is not running.\n"
        assert other.poll() is None
    finally:
        other.kill()
        other.wait()


def test_start_without_the_setup_says_what_to_do(project):
    (project.parent / ".venv/bin/python").unlink()
    r = subprocess.run([project / "start.command"], text=True, capture_output=True, timeout=20)
    assert r.returncode == 1 and "docs/setup.md" in r.stdout
