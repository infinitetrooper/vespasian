"""./start.sh, ./stop.sh and ./status.sh (ops/ctl.py), run for real on scripted development runs.

Each test has its own project folder: this checkout's files by link, its own copy of the Python package (so that the
commands take that folder as the project) and its own runs/. No test can see or touch a run of the real one.
"""
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ("start.sh", "stop.sh", "status.sh")


@pytest.fixture
def project(tmp_path):
    root = (tmp_path / "project").resolve()
    (root / "runs").mkdir(parents=True)
    for p in ROOT.iterdir():
        if p.name not in {"vespasian", "runs", ".venv", ".git", *SCRIPTS}:
            (root / p.name).symlink_to(p)
    shutil.copytree(ROOT / "vespasian", root / "vespasian", ignore=shutil.ignore_patterns("__pycache__"))
    for s in SCRIPTS:
        shutil.copy2(ROOT / s, root / s)
    (root / ".venv").symlink_to(sys.prefix)
    yield root
    for _, pid in _live(root):                        # only processes that name this test's own folder
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def _live(root: Path) -> list:
    out = subprocess.run(["ps", "-axww", "-o", "pid=", "-o", "command="], capture_output=True, text=True).stdout
    return [(kind, int(line.split()[0])) for line in out.splitlines() for kind in ("supervisor", "run")
            if f"-m vespasian.ops.{kind} {root}/" in line]


def _make(root: Path, name: str, **dev_run) -> Path:
    from vespasian.ops import run, runcfg

    rd = root / "runs" / name
    rd.mkdir()
    dev_run = {"max_checks": 500, "scripted": {"update_sleep_s": 0.05}, **dev_run}
    runcfg.write(rd / "run-config.json", run.dev_config(7727, k_updates=50, checkpoint_every_s=1, trainer="scripted",
                                                        player="scripted", **dev_run))
    return rd


def _sh(root: Path, script: str, *args, cwd="/"):
    return subprocess.run([str(root / script), *args], cwd=cwd, capture_output=True, text=True, timeout=200)


def _events(rd: Path) -> list:
    return [json.loads(x)["event"] for x in (rd / "supervisor.jsonl").read_text().splitlines()]


def _updates(rd: Path) -> int:
    return json.loads((rd / "heartbeat.json").read_text())["updates"]


def test_start_status_stop_and_resume(project):
    rd = _make(project, "final")
    s = _sh(project, "status.sh")
    assert s.returncode == 0 and s.stdout.startswith("NOT RUNNING"), s.stdout + s.stderr
    s = _sh(project, "stop.sh")
    assert s.returncode == 0 and "Nothing to stop" in s.stdout

    s = _sh(project, "start.sh")
    assert s.returncode == 0 and "Training: runs/final" in s.stdout, s.stdout + s.stderr
    assert sorted(k for k, _ in _live(project)) == ["run", "supervisor"]
    assert _sh(project, "status.sh").stdout.startswith("RUNNING")
    again = _sh(project, "start.sh")
    assert again.returncode == 0 and "already running" in again.stdout
    assert len(_live(project)) == 2

    deadline = time.monotonic() + 60
    while not list((rd / "rolling").glob("ckpt-*.json")) or _updates(rd) < 40:
        assert time.monotonic() < deadline
        time.sleep(0.2)
    (rd / "rolling/ckpt-gone.json").symlink_to("nowhere")      # as a save the run deletes while stop.sh looks at it
    s = _sh(project, "stop.sh")
    assert s.returncode == 0 and "last save" in s.stdout and "Stopped." in s.stdout, s.stdout + s.stderr
    assert _live(project) == [] and _events(rd) == ["start", "exit", "stopped"]
    done = _updates(rd)
    s = _sh(project, "status.sh")
    assert s.stdout.startswith("NOT RUNNING") and "State: can be resumed" in s.stdout

    s = _sh(project, "start.sh", "runs/final")
    assert s.returncode == 0, s.stdout + s.stderr
    assert _updates(rd) > done / 2                    # from the save, not from zero
    assert len(json.loads((rd / "run-history.json").read_text())["segments"]) == 1
    assert _sh(project, "stop.sh").returncode == 0


def test_a_run_started_by_the_old_command_is_found_and_no_second_run_starts(project):
    """The hand-typed command names the run folder relative to the project folder."""
    _make(project, "final")
    _make(project, "v2")
    p = subprocess.Popen([".venv/bin/python", "-m", "vespasian.ops.supervisor", "runs/final"], cwd=project,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        time.sleep(1)
        assert "already running" in _sh(project, "start.sh").stdout
        for args in (["runs/v2"], ["--new", "runs/v3"]):
            s = _sh(project, "start.sh", *args)
            assert s.returncode == 2 and "runs/final is running" in s.stderr
        s = _sh(project, "stop.sh")                   # two runs in runs/, one going: that one
        assert s.returncode == 0 and "Stopped." in s.stdout, s.stdout + s.stderr
        assert p.wait(timeout=5) == 0
    finally:
        if p.poll() is None:
            p.terminate()
            p.wait()


def test_a_run_whose_supervisor_was_killed_is_reported_and_stopped(project):
    _make(project, "final")
    assert _sh(project, "start.sh").returncode == 0
    os.kill(dict(_live(project))["supervisor"], signal.SIGKILL)
    assert "without its supervisor" in _sh(project, "status.sh").stdout
    assert "already running" in _sh(project, "start.sh").stdout
    assert _sh(project, "stop.sh").returncode == 0
    assert _live(project) == []


def test_a_run_that_cannot_start_says_so(project):
    rd = _make(project, "final")
    cfg = json.loads((rd / "run-config.json").read_text())
    (rd / "run-config.json").write_text(json.dumps(dict(cfg, caching="on")))
    s = _sh(project, "start.sh")
    assert s.returncode == 1 and "The run is not going" in s.stdout and "refused" in s.stdout, s.stdout + s.stderr


def test_a_run_that_crashes_while_starting_says_so(project):
    rd = _make(project, "final")
    (rd / "inject").mkdir()
    (rd / "inject" / "crash.json").write_text("{}")
    s = _sh(project, "start.sh")
    assert s.returncode == 1 and "crashed while starting" in s.stdout and "injected crash" in s.stdout
    assert _sh(project, "stop.sh").returncode == 0    # while the supervisor waits to try again
    assert _live(project) == []


def test_what_is_refused(project):
    def refused(script, *args):
        s = _sh(project, script, *args)
        assert s.returncode == 2, s.stdout + s.stderr
        return s.stderr

    assert "no run in runs/" in refused("start.sh")
    assert "name the new run" in refused("start.sh", "--new")
    assert "not a run folder" in refused("start.sh", "runs/typo")
    assert not (project / "runs" / "typo").exists()
    _make(project, "final")
    _make(project, "v2")
    assert "exists already" in refused("start.sh", "--new", "runs/final")
    assert "--config and --model are for a new run" in refused("start.sh", "runs/final", "--config", "x.json")
    for script in SCRIPTS:
        assert "runs/final, runs/v2" in refused(script)
    assert _live(project) == []


def test_new_goes_through_the_launch_command(project):
    """--new hands over to ops.launch: its refusals come back unchanged, and nothing is left behind."""
    s = _sh(project, "start.sh", "--new", "runs/v2", "--config", str(project / "none.json"))
    assert s.returncode == 2 and "none.json: unreadable" in s.stderr, s.stdout + s.stderr
    assert not (project / "runs" / "v2").exists()


def test_new_waits_until_the_launched_run_trains(project):
    """The launch command replaced by its last step alone (a real configuration needs the Mac's GPU)."""
    cfg = _make(project, "source") / "run-config.json"
    (project / "vespasian" / "ops" / "launch.py").write_text(
        "import pathlib, shutil, subprocess, sys\n"
        "rd, cfg = pathlib.Path(sys.argv[2]), sys.argv[4]\n"
        "rd.mkdir()\n"
        "shutil.copy(cfg, rd / 'run-config.json')\n"
        "subprocess.Popen([sys.executable, '-m', 'vespasian.ops.supervisor', str(rd)], start_new_session=True,\n"
        "                 stdout=subprocess.DEVNULL, stderr=open(rd / 'supervisor.stderr.log', 'w'))\n")
    s = _sh(project, "start.sh", "--new", "runs/v2", "--config", str(cfg))
    assert s.returncode == 0 and "Training: runs/v2" in s.stdout, s.stdout + s.stderr
    assert _sh(project, "stop.sh").returncode == 0
    assert _live(project) == []


def test_a_shell_that_mentions_a_run_is_not_a_run(project):
    from vespasian.ops import ctl

    text = f"sleep 20; : python -m vespasian.ops.supervisor {project}/runs/final"
    p = subprocess.Popen(["bash", "-c", text])
    try:
        time.sleep(0.3)
        assert ctl.pids(project / "runs" / "final") == {"supervisor": [], "run": []}
    finally:
        p.kill()
        p.wait()
