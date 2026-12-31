"""What ./start.sh, ./stop.sh and ./status.sh do: start or resume a run, stop it, and show how it is doing.

    ./start.sh [RUN_DIR]                       resume a stopped run from its last save, and wait until it trains
    ./start.sh --new RUN_DIR [--config PATH]   start a brand-new run (ops/launch.py, with all its checks)
    ./stop.sh [RUN_DIR]                        stop a run cleanly, and wait until it has ended
    ./status.sh [RUN_DIR]                      whether it is running, then the status screen (ops/status.py)

Without RUN_DIR: the run that is going; when none is, the only run in runs/; otherwise RUN_DIR has to be named. A
relative RUN_DIR is read from the project folder.

Which processes belong to a run is read from `ps` (the supervisor's and the run's command lines name the run folder),
not from a pid file, so a run started any other way is found too and a stale file cannot name a stranger's process. Only the
supervisor and run commands themselves are used, so a run pinned to its own copy of the code keeps that copy.
Stopping sends SIGTERM to the supervisor, which stops the run (SIGKILL after its own 60 s grace); nothing here sends
SIGKILL.

Exit codes: 0 done (also when there was nothing to do), 1 it did not work, 2 refused.
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

from vespasian.ops import procs

ROOT = Path(__file__).resolve().parents[2]
POLL_S = 1.0
STOP_WAIT_S = 90.0            # the supervisor's 60 s grace, and time to end
START_WAIT_S = 600.0          # loading the real model takes about 3 minutes
COMMAND = re.compile(r" -m vespasian\.ops\.(supervisor|run) (.+?)(?: --.*)?$")


class Refused(RuntimeError):
    pass


def say(text: str) -> None:
    print(text, flush=True)


# ---------------------------------------------------------------------------------------------- finding runs
def _ps(*args) -> str:
    return subprocess.run(["ps", *args], capture_output=True, text=True, timeout=30).stdout


def _cwd(pid: int) -> Path:
    try:
        out = subprocess.run(["lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn"], capture_output=True, text=True,
                             timeout=30).stdout
    except (OSError, subprocess.TimeoutExpired):
        out = ""
    return next((Path(x[1:]) for x in out.splitlines() if x.startswith("n/")), ROOT)


def processes() -> list:
    """[(kind, pid, run folder)] of every supervisor and run command alive on this computer."""
    out = []
    for line in _ps("-axww", "-o", "pid=", "-o", "command=").splitlines():
        pid, _, cmd = line.strip().partition(" ")
        m = COMMAND.search(cmd.rstrip())
        # a shell whose command text holds the same words is not a run
        if not m or not Path(_ps("-o", "comm=", "-p", pid).strip()).name.lower().startswith("python"):
            continue
        d = Path(m[2])
        out.append((m[1], int(pid), (d if d.is_absolute() else _cwd(int(pid)) / d).resolve()))
    return out


def pids(run_dir: Path) -> dict:
    found = {"supervisor": [], "run": []}
    for kind, pid, d in processes():
        if d == run_dir:
            found[kind].append(pid)
    return found


def going() -> list:
    """The run folders under runs/ with a live process."""
    return sorted({d for _, _, d in processes() if d.is_relative_to(ROOT / "runs")})


def show(run_dir: Path) -> str:
    return str(run_dir.relative_to(ROOT)) if run_dir.is_relative_to(ROOT) else str(run_dir)


def choose(given: str | None) -> Path:
    if given is not None:
        rd = (ROOT / given).resolve()
        if not (rd / "run-config.json").is_file():
            raise Refused(f"{show(rd)} is not a run folder (it has no run-config.json)")
        return rd
    dirs = going() or sorted(p.parent.resolve() for p in (ROOT / "runs").glob("*/run-config.json"))
    if len(dirs) == 1:
        return dirs[0]
    if not dirs:
        raise Refused("there is no run in runs/ yet; a new one starts with ./start.sh --new RUN_DIR")
    raise Refused("which run? Name one of: " + ", ".join(show(d) for d in dirs))


# ---------------------------------------------------------------------------------------------- start
def _size(p: Path) -> int:
    return p.stat().st_size if p.exists() else 0


def _since(p: Path, offset: int) -> str:
    if not p.exists():
        return ""
    with open(p, "rb") as fh:
        fh.seek(offset)
        return fh.read().decode(errors="replace")


def _wait_training(rd: Path, events_from: int, errors_from: int) -> int:
    say("Waiting until it trains; the real model takes about 3 minutes to load. Ctrl-C only stops the waiting.")
    end = time.monotonic() + START_WAIT_S
    while time.monotonic() < end:
        live = pids(rd)                               # before the events: an exit seen here is already logged there
        events = [json.loads(x) for x in _since(rd / "supervisor.jsonl", events_from).splitlines()]
        hb = procs.read_heartbeat(rd / "heartbeat.json") or {}
        if any(e["event"] == "crash" for e in events) or not live["supervisor"]:
            error = _since(rd / "supervisor.stderr.log", errors_from).strip().splitlines()[-15:]
            say("\n".join(error))
            say("The run crashed while starting; its supervisor is trying again. Check ./status.sh in a few minutes."
                if live["supervisor"] else f"The run is not going: it ended right after it started. Alerts are in "
                                           f"./status.sh {show(rd)}")
            return 1
        if hb.get("pid") in live["run"] and hb.get("phase") in ("train", "gate"):
            say(f"Training: {show(rd)}, {hb.get('updates')} updates done. It keeps going when this window closes.")
            return 0
        time.sleep(POLL_S)
    say("It is still loading after 10 minutes, which is longer than usual. Check ./status.sh.")
    return 1


def start(a) -> int:
    if a.new:
        if a.run_dir is None:
            raise Refused("name the new run's folder: ./start.sh --new runs/NAME")
        rd = (ROOT / a.run_dir).resolve()
        if rd.exists():
            raise Refused(f"{show(rd)} exists already; ./start.sh {show(rd)} resumes it")
    else:
        if a.config is not None or a.model is not None:
            raise Refused("--config and --model are for a new run (--new); a resumed run keeps its own settings")
        rd = choose(a.run_dir)
        if any(pids(rd).values()):
            say(f"{show(rd)} is already running. Nothing was started.")
            return 0
    others = [d for d in going() if d != rd]
    if others:
        raise Refused(f"{', '.join(map(show, others))} is running; stop it first (./stop.sh), two runs would slow "
                      f"each other down")
    if a.new:
        cmd = [sys.executable, "-m", "vespasian.ops.launch", "--run-dir", str(rd)]
        for name in ("config", "model"):
            if getattr(a, name):
                cmd += [f"--{name}", str(Path(getattr(a, name)).resolve())]
        code = subprocess.run(cmd, cwd=ROOT).returncode
        return code or _wait_training(rd, 0, 0)
    lock = os.open(rd, os.O_RDONLY)                   # two ./start.sh at once must not start two supervisors
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise Refused(f"another ./start.sh is starting {show(rd)}") from None
    if any(pids(rd).values()):
        raise Refused(f"another ./start.sh has just started {show(rd)}")
    err = rd / "supervisor.stderr.log"
    offsets = _size(rd / "supervisor.jsonl"), _size(err)
    with open(rd / "supervisor.stdout.log", "a") as out_fh, open(err, "a") as err_fh:
        p = subprocess.Popen([sys.executable, "-m", "vespasian.ops.supervisor", str(rd)], cwd=ROOT,
                             stdin=subprocess.DEVNULL, stdout=out_fh, stderr=err_fh, start_new_session=True)
    say(f"Resuming {show(rd)} from its last save.")
    while p.poll() is None and p.pid not in pids(rd)["supervisor"]:
        time.sleep(0.1)                               # until `ps` shows it
    return _wait_training(rd, *offsets)


# ---------------------------------------------------------------------------------------------- stop
def stop(a) -> int:
    rd = choose(a.run_dir)
    live = pids(rd)
    if not any(live.values()):
        say(f"{show(rd)} is not running. Nothing to stop.")
        return 0
    hb = procs.read_heartbeat(rd / "heartbeat.json") or {}
    saves = []
    for p in (rd / "rolling").glob("ckpt-*.json"):
        with contextlib.suppress(FileNotFoundError):  # the run may delete an old save just now
            saves.append(p.stat().st_mtime)
    say(f"Stopping {show(rd)} (up to a minute)."
        + (f" Its last save is {max(0, time.time() - max(saves)) / 60:.0f} min old; training since then is redone."
           if saves else " It has no save yet, so it will start over.")
        + (" A self-test is going on; it starts over too." if hb.get("phase") == "gate" else ""))
    for pid in live["supervisor"]:
        os.kill(pid, signal.SIGTERM)
    if not live["supervisor"]:                        # its supervisor was killed: the run leads its own group
        for pid in live["run"]:
            os.killpg(os.getpgid(pid), signal.SIGTERM)
    end = time.monotonic() + STOP_WAIT_S
    while any(pids(rd).values()):
        if time.monotonic() > end:
            say(f"It has not ended after {STOP_WAIT_S:.0f} s; still there: {pids(rd)}")
            return 1
        time.sleep(POLL_S)
    say(f"Stopped. ./start.sh {show(rd)} resumes it.")
    return 0


# ---------------------------------------------------------------------------------------------- status
def headline(rd: Path) -> str:
    live = pids(rd)
    hb = procs.read_heartbeat(rd / "heartbeat.json") or {}
    if not any(live.values()):
        return f"NOT RUNNING. ./start.sh {show(rd)} resumes it."
    if not live["supervisor"]:
        return "RUNNING, but without its supervisor: a crash would not be restarted. ./stop.sh, then ./start.sh."
    if not live["run"]:
        return "WAITING to restart after a crash."
    if hb.get("pid") not in live["run"] or hb.get("phase") == "start":
        return "STARTING (loading takes about 3 minutes)."
    return "RUNNING, in a self-test." if hb.get("phase") == "gate" else "RUNNING."


def status(a) -> int:
    rd = choose(a.run_dir)
    head = headline(rd)
    say(head)
    p = subprocess.run([sys.executable, "-m", "vespasian.ops.status", str(rd)], cwd=ROOT, stdout=subprocess.PIPE,
                       text=True)
    # the screen reads files only: its "not stopped" means the run did not end by a rule of its own
    say(p.stdout.replace("State: not stopped", "State: can be resumed").rstrip() if head.startswith("NOT")
        else p.stdout.rstrip())
    return p.returncode


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="./start.sh, ./stop.sh, ./status.sh", description="Start, stop, or check a run.")
    sub = ap.add_subparsers(dest="action", required=True)
    where = "the run folder, such as runs/final (default: the run that is going, or the only one in runs/)"
    s = sub.add_parser("start", prog="./start.sh", description="Resume a stopped run, or start a new one with --new.")
    s.add_argument("run_dir", nargs="?", metavar="RUN_DIR", help=where)
    s.add_argument("--new", action="store_true", help="start a brand-new run in RUN_DIR, which must not exist yet")
    s.add_argument("--config", help="with --new: its configuration (default: config/final-run-config.json)")
    s.add_argument("--model", help="with --new: its settings file, models/NAME.json (its configuration: config/NAME-run-config.json)")
    s.set_defaults(go=start)
    for name, go, text in (("stop", stop, "Stop a run cleanly. ./start.sh resumes it from its last save."),
                           ("status", status, "Show whether a run is going, and how it is doing.")):
        s = sub.add_parser(name, prog=f"./{name}.sh", description=text)
        s.add_argument("run_dir", nargs="?", metavar="RUN_DIR", help=where)
        s.set_defaults(go=go)
    a = ap.parse_args(argv)
    try:
        return a.go(a)
    except Refused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        say("\nNo longer waiting. ./status.sh shows how the run is doing.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
