"""What slows the learner while games are played? One command, started by hand while no training runs
(tools/speed/mac-trial.sh is this; owner's page: docs/speed-trial.md).

    python -m vespasian.bench.speed_trial [--quick] [--arms LAQUBWA] [--minutes M] [--run RUN_FOLDER] [--dry-run] [--smoke]

On 2026-12-27 the Mac learned 8,192 decisions in 14.7 s alone and played as many in 11.1 s alone, but both at once took about
24 s: the sum, although one is on the GPU and the other on the processor. Every arm here runs MD V2's own settings
(models/md-v2.json) for M minutes after 2 updates of warm-up, and changes one thing from outside, without touching the
product's code or settings:

    L  the learner alone, fed the same real decisions again and again: nothing else runs
    A  today's settings (first and last of the whole-system arms)
    Q  the learner's threads ask macOS for the highest class of service (QOS_CLASS_USER_INTERACTIVE)
    U  every game worker is started under macOS's "utility" clamp (taskpolicy -c utility): the fast cores rather go to others
    B  every game worker is started under the "background" clamp (taskpolicy -c background): only the slow cores
    W  4 game workers in place of 8, with as many games in flight

It only reads: the model starts from the newest iteration in RUN_FOLDER (default runs/md-v2 when it is there, else from
fresh weights) and plays 1 game in 5 against the four before it. It refuses to start (exit 2) while anything of this project
trains, checks or benches on this machine, or when macOS does not take what an arm asks of it; it stops when such a process
appears, and never starts, stops or changes a run. The Showdown bot (showdown-live) may go on.

Everything it writes is under .cache/speed-trial/DATE-TIME. At its end, also after an error or Ctrl-C, only table.txt and
summary.json are left there, and every process it started and its shared memory are gone.
Exit 1: an arm failed (the table says which) or it was stopped.

    --smoke    tiny model on the CPU, seconds per arm: tests the tool, measures nothing. Off macOS, Q, U and B change nothing
               and the table says so

Every measurement runs in a process of its own (`--job FILE`), so no arm inherits another's memory or threads.
"""
from __future__ import annotations

import argparse
import ctypes
import dataclasses
import json
import os
import pickle
import re
import shlex
import shutil
import signal
import statistics
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / ".cache" / "speed-trial"
MODEL = ROOT / "models" / "md-v2.json"
RUN = ROOT / "runs" / "md-v2"
MAC = sys.platform == "darwin"
EXIT_REFUSED = 2
SEED = 90_421                       # the trial's own games: every arm gets the same teams and battle seeds
PAST = 4
WARM = 2                            # updates before an arm is counted
GRACE_S = 90                        # how long a stopped arm may take to close its processes
USER_INTERACTIVE = 0x21             # macOS's QOS_CLASS_USER_INTERACTIVE (sys/qos.h)

ARMS = {"L": "the learner alone", "A": "today's V2 settings", "Q": "learner's threads first in line",
        "U": "workers rather on slow cores", "B": "workers only on slow cores", "W": "4 workers in place of 8"}
ORDER = "LAQUBWA"
CLAMP = {"U": "utility", "B": "background"}
WORKERS = {"W": 4}

# the reading's rules, fixed before any number was seen (docs/speed-trial.md has them in words)
GAIN = 0.03                         # an arm wins only by more than this (and by more than the two A runs differ)
HEAT = 0.15                         # L's last updates slower than its first by more: heat alone slows the learner
SAME = 0.10                         # numbers this close count as the same
MORE = 0.25                         # a rise beyond this is one to explain
BACK = 0.5                          # an arm that gives back this share of what the games take frees the learner
BUSY = 0.9                          # a learner busy for less of the time also rests the GPU
FREE = 0.05                         # a chooser that waited for less of the time played all it could

# (minutes counted per arm, seconds of rest before an arm)
FULL = {"minutes": 6.0, "rest_s": 30.0}
QUICK = {"minutes": 4.0, "rest_s": 15.0}
SMOKE = {"minutes": 0.1, "rest_s": 0.0}


class Refused(RuntimeError):
    pass


class _TimeUp(Exception):
    pass


def say(text: str = "") -> None:
    print(text, flush=True)


# ---------------------------------------------------------------------------------------------- is anything running?
def _processes() -> list:
    """[(pid, parent pid, command)] of every process."""
    # (-ww: macOS cuts the command to the terminal's width without it)
    out = subprocess.run(["ps", "-A", "-ww", "-o", "pid=,ppid=,command="], capture_output=True, text=True).stdout
    rows = [line.split(None, 2) for line in out.splitlines()]
    return [(int(r[0]), int(r[1]), r[2]) for r in rows if len(r) == 3]


def live_runs(folders=(), processes=None) -> list:
    """What of this project runs besides this process and what it started: `python -m vespasian...` (a run, its supervisor, a
    verify or a bench), a game worker, or a run folder (runs/* and `folders`) whose heartbeat's process is alive. The Showdown
    bot and everything it started do not count."""
    from vespasian.ops import procs

    ps = _processes() if processes is None else processes
    parent, commands = {p: pp for p, pp, _ in ps}, {p: c for p, _, c in ps}

    def chain(p):
        seen = []
        while p in parent and p not in seen:
            seen.append(p)
            p = parent[p]
        return seen

    me, above, found = os.getpid(), set(chain(os.getpid())), []
    for pid, _, cmd in ps:
        line = chain(pid)
        if pid in above or me in line or any("showdown-live" in commands[p] for p in line):
            continue
        if re.search(r"python\S*\s+(\S+\s+)*?-m\s+vespasian\.", cmd, re.I) or re.search(r"\bnode\b.*engine/src/worker\.js", cmd):
            found.append(f"process {pid}: {cmd[:120]}")
    for d in sorted({*(ROOT / "runs").glob("*/"), *(Path(f).resolve() for f in folders)}):
        hb = procs.read_heartbeat(d / "heartbeat.json") or {}
        pid = hb.get("pid")
        if pid not in above and "python" in commands.get(pid, "").lower():
            found.append(f"run folder {d}: its process {pid} is alive (phase {hb.get('phase')})")
    return found


def _live(folders) -> None:
    if live := live_runs(folders):
        raise Refused("something of this project is running on this machine; the trial would slow it down and measure nothing:\n  "
                      + "\n  ".join(live))


# ---------------------------------------------------------------------------------------------- what an arm changes
def clamped(arm: str) -> list:
    """What goes in front of `node` for the arm's workers. Off macOS a stand-in that changes nothing, so that the way in is
    tested."""
    if not MAC:
        return ["nice", "-n", "0"]
    tool = shutil.which("taskpolicy", path=os.environ.get("PATH", "") + ":/usr/sbin:/usr/bin")
    if tool is None:
        raise Refused(f"this Mac has no taskpolicy, which arm {arm} needs (leave it out with --arms)")
    return [tool, "-c", CLAMP[arm]]


def first_in_line() -> bool:
    """macOS gives the calling thread its highest class of service. False: this is not macOS, nothing was done."""
    if not MAC:
        return False
    lib = ctypes.CDLL(None)
    lib.pthread_set_qos_class_self_np.argtypes = [ctypes.c_uint, ctypes.c_int]
    lib.qos_class_self.restype = ctypes.c_uint
    code, now = lib.pthread_set_qos_class_self_np(USER_INTERACTIVE, 0), lib.qos_class_self()
    if code or now != USER_INTERACTIVE:
        raise RuntimeError(f"macOS did not raise the thread's class of service (answer {code}, class {now:#x})")
    return True


def check_knobs(arms) -> None:
    """Refused now, not after the arms before it, when this machine does not take what an arm asks of it,
    or its ps does not say what a process used."""
    meter = Meter()
    meter.look({"me": [os.getpid()]})
    if not meter.used["me"] or not meter.most:
        raise Refused("ps does not say how much processor time and memory a process used here")
    for arm in dict.fromkeys(a for a in arms if a in CLAMP):
        cmd = [*clamped(arm), "node", "-e", "process.stdout.write(String(process.pid))"]
        try:
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                out, err = p.communicate(timeout=30)
            except subprocess.TimeoutExpired:
                p.kill()
                out, err = p.communicate()
        except OSError as e:
            raise Refused(f"arm {arm} cannot start its workers here: {e}") from None
        # (the same process number: the workers are found, measured and ended by it)
        if p.returncode or out != str(p.pid):
            raise Refused(f"arm {arm} cannot start its workers here (leave it out with --arms): {shlex.join(cmd[:4])} ended with "
                          f"{p.returncode}, process {out!r} for {p.pid}: {err.strip()[:300]}")
    if "Q" in arms:
        wrong = []

        def ask():                                   # (in a thread of its own: this process's others stay as they are)
            try:
                first_in_line()
            except (RuntimeError, AttributeError) as e:
                wrong.append(e)

        t = threading.Thread(target=ask)
        t.start()
        t.join()
        if wrong:
            raise Refused(f"arm Q does not work here (leave it out with --arms): {wrong[0]}")


def learner_first(spec: dict, ring_handle, ctl: dict, msgq) -> None:
    """Arm Q's learner process: selfplay.learner.learner_main with this thread and autograd's first in line. (On a GPU the
    backward pass is run by a thread of autograd's own, which lives as long as the process; a hook reaches it.) torch's helper
    threads for work on the processor are not reached."""
    import torch

    from vespasian.selfplay import learner

    got = {"main": first_in_line()}

    def hook(_grad):
        got["backward"], got["own_thread"] = first_in_line(), threading.get_ident() != me

    me = threading.get_ident()
    x = torch.ones(1, device=spec["device"], requires_grad=True) * 2
    x.register_hook(hook)
    x.sum().backward()
    Path(spec["metrics_path"]).with_name("first.json").write_text(json.dumps(got))
    learner.learner_main(spec, ring_handle, ctl, msgq)


def turn(arm: str, folder: Path) -> None:
    """Sets the arm's one change, in this process (which runs nothing else)."""
    from vespasian.bridge import server
    from vespasian.selfplay import learner

    if arm == "Q":
        from vespasian.bench import speed_trial          # (by its name: the learner's process has another __main__)

        learner.learner_main = speed_trial.learner_first
    if arm not in CLAMP and arm not in WORKERS:
        return
    how = {}
    if arm in CLAMP:
        start = folder / "node"
        start.write_text(f'#!/bin/sh\nexec {shlex.join(clamped(arm))} node "$@"\n')
        start.chmod(0o755)
        how["node"] = str(start)

    class Workers(server.BridgeServer):
        def __init__(self, cfg, *args, games_per_worker=32, **kw):
            most = cfg["workers"]
            n = WORKERS.get(arm, most)
            super().__init__(cfg, *args, games_per_worker=games_per_worker * most // n, **{**kw, **how})
            self.n_workers, self.slots = n, self.slots[:n]

    server.BridgeServer = Workers


def knob(arm: str, folder: Path) -> str:
    """What the arm's change came to, for the table."""
    if arm == "Q":
        got = json.loads((folder / "first.json").read_text())
        if not got["main"]:
            return "not applied: this is not macOS"
        return "main thread and " + ("the backward pass's thread" if got["own_thread"] else "backward pass (same thread)")
    if arm in CLAMP:
        return f"taskpolicy -c {CLAMP[arm]}" if MAC else "not applied: this is not macOS"
    return "4 workers" if arm in WORKERS else "-"


# ---------------------------------------------------------------------------------------------- the jobs, each in its own process
def trial_options(smoke: bool) -> dict:
    """Trainer5's keyword arguments as a real run of MD V2 has them; --smoke: the tiny model on the CPU, small batches."""
    from vespasian import models
    from vespasian.league import model_api
    from vespasian.ops import run

    cfg = models.render(models.load(MODEL), run_seed=SEED, k_updates=1)
    o = run.trainer_options(cfg)
    if smoke:
        o.update(model_config=model_api.tiny_config(), device="cpu", max_in_flight=16,
                 ppo=dataclasses.replace(o["ppo"], batch_size=256))
    return o


def _no_learner(keep: list, specs: list):
    """A stand-in for learner.LearnerProc that learns nothing: it takes full batches from the ring at once (into `keep`) and
    hands out the weights it was given as each next version. specs: gets the settings a real learner would have started with."""
    from vespasian.selfplay import learner

    class NoLearner(learner.LearnerProc):
        def __init__(self, spec, ring, ctx):
            super().__init__(spec, ring, ctx)
            specs.append(self.spec)
            self.done, self.limit = 0, 0

        def start(self, timeout_s=0.0):
            s = self.spec
            m = learner.make_model(s["width"], s["init_seed"], kind=s["model"], arch=s["arch"], any_size=s["any_size"])
            learner.save_weights(learner.cpu_state(m), s["weights_path"])
            self.proc = argparse.Namespace(pid=os.getpid(), is_alive=lambda: True)

        def check(self):
            pass

        def version(self):
            return self.done

        def updates(self):
            bs = self.spec["batch_size"]
            while self.done < self.limit and self.ring.backlog() >= bs:
                keep.extend(self.ring.get(bs))
                self.done += 1
            return self.done

        def set_until(self, n):
            self.limit = n

        def pause(self, timeout_s=0.0):
            pass

        resume = stop = pause

        def command(self, cmd, timeout_s=0.0):
            import torch

            assert cmd["t"] == "load"
            learner.save_weights(torch.load(cmd["path"], map_location="cpu", weights_only=True)["weights"],
                                 self.spec["weights_path"])
            return {"lr": self.spec["ppo"]["lr"]}

    return NoLearner


def _thermal() -> str:
    from vespasian import envlog

    return envlog.THERMAL_NAMES.get(envlog.thermal_state_raw(), "unknown")


def cpu_seconds(text: str) -> float:
    """ps's `time`: macOS writes minutes:seconds.hundredths, Linux [days-]hours:minutes:seconds."""
    days, _, clock = text.rpartition("-")
    s = 0.0
    for part in clock.split(":"):
        s = 60 * s + float(part)
    return 86_400 * int(days or 0) + s


class Meter:
    """What the arm's processes used, by ps: needs no administrator. A worker that died still counts, up to its last look."""

    def __init__(self):
        self.used, self.priority, self.most, self.looked = {}, {}, 0, 0.0

    def look(self, roles: dict) -> dict:
        """roles: {name: pids} -> {name: processor seconds since each process began, together}"""
        self.looked = time.monotonic()
        pids = sorted({p for r in roles.values() for p in r if p})
        out = subprocess.run(["ps", "-o", "pid=,rss=,time=,pri=", "-p", ",".join(map(str, pids))], capture_output=True, text=True).stdout
        rows = {int(r[0]): r for r in (line.split() for line in out.splitlines()) if len(r) > 2}
        self.most = max(self.most, 1024 * sum(int(r[1]) for r in rows.values()))
        for name, mine in roles.items():
            used = self.used.setdefault(name, {})
            used.update({p: cpu_seconds(rows[p][2]) for p in mine if p in rows})
            pri = [int(m[0]) for p in mine if p in rows and len(rows[p]) > 3 and (m := re.match(r"-?\d+", rows[p][3]))]
            self.priority[name] = statistics.median(pri) if pri else None
        return {name: sum(self.used[name].values()) for name in roles}


def _numbers(marks: list, rows: list, batch: int, meter: Meter, heat: list) -> dict:
    """What an arm measured. marks: one per finished update, {t, updates, cpu} and, with games, {wait, decisions}; rows: the
    learner's metrics. Counted: from the end of the second update to the last mark."""
    first, last = next(m for m in marks if m["updates"] >= WARM), marks[-1]
    seconds, updates = last["t"] - first["t"], last["updates"] - first["updates"]
    each = [r["update_s"] for r in rows][first["updates"]:last["updates"]]
    out = {"trained_per_s": updates * batch / seconds, "played_per_s": None, "seconds": seconds, "updates": updates,
           "s_per_update": seconds / updates, "learner_s": statistics.mean(each), "each": each,
           "learner_busy": sum(each) / seconds, "chooser_waited": None,
           "cpu_s": {k: (last["cpu"][k] - first["cpu"][k]) / updates for k in last["cpu"]},
           "priority": meter.priority, "memory_gb": meter.most / 2 ** 30, "heat": heat, "skipped": sum(r["skipped"] for r in rows)}
    if "wait" in last:
        out["chooser_waited"] = (last["wait"] - first["wait"]) / seconds
        out["played_per_s"] = (last["decisions"] - first["decisions"]) / seconds
    return out


def _done(marks: list, minutes: float, began: float) -> bool:
    """Whether the counted time is over (at least one counted update)."""
    now, counted = time.monotonic(), [m for m in marks if m["updates"] >= WARM]
    if len(counted) > 1 and now - counted[0]["t"] >= 60 * minutes:
        return True
    if now - began > 60 * (4 * minutes + 15):
        raise RuntimeError(f"given up: {marks[-1]['updates'] if marks else 0} updates in {(now - began) / 60:.0f} minutes")
    return False


def _play(job: dict, folder: Path, tick):
    """The league's trainer with V2's settings, playing and learning until tick(trainer) raises _TimeUp."""
    from vespasian.league import versions
    from vespasian.league.trainer5 import Trainer5

    class Timed(Trainer5):
        """Trainer5 itself; tick is called at every turn of its training loop."""

        going = False

        def _observe(self):
            got = super()._observe()
            if self.going:
                tick(self)
            return got

    files = [Path(f) for f in job["files"]]
    tr = Timed(folder, SEED, **trial_options(job["smoke"]))
    try:
        if files:
            tr.load(versions.load_version(files[0])[0].state_dict(), versions.load_optimizer_state(files[0]))
            for f in files[1:]:
                tr.add_opponent(versions.read_meta(f)["version"], f)
        tr.resume()
        tr.going = True
        try:
            tr.train_updates(10 ** 9)
        except _TimeUp:
            pass
        tr.going = False
        return tr
    finally:
        tr.close()


def _decisions(job: dict) -> dict:
    """Two batches of real V2 decisions, as the games wrote them for the learner, and the learner's settings, for arm L."""
    from vespasian.selfplay import learner

    keep, specs = [], []

    def tick(tr):
        if tr.updates >= 2:
            raise _TimeUp

    learner.LearnerProc = _no_learner(keep, specs)                  # (this process runs nothing else)
    _play(job, Path(job["folder"]) / "run", tick)
    Path(job["pool"]).write_bytes(pickle.dumps({"records": keep, "spec": specs[0]}))
    return {"decisions": sum(n for _, n in keep), "records": len(keep)}


def _learner(job: dict) -> dict:
    """Arm L: the learner's own process (selfplay.learner), fed the same records over and over."""
    import multiprocessing as mp

    from vespasian.league import versions
    from vespasian.ops.procs import atomic_json
    from vespasian.selfplay import learner
    from vespasian.selfplay.ring import Ring

    folder = Path(job["folder"])
    kept = pickle.loads(Path(job["pool"]).read_bytes())            # (written by _decisions, minutes ago, in our own folder)
    spec = {**kept["spec"], "weights_path": str(folder / "learner.pt"), "metrics_path": str(folder / "metrics.jsonl")}
    records = kept["records"]
    ctx = mp.get_context("spawn")
    ring = Ring.create(max(16 << 20, int(2.5 * sum(len(p) for p, _ in records) / 2)), ctx)
    atomic_json(folder / "ring.json", {"name": ring.shm.name})      # (removed by the parent if this process is killed)
    lp = learner.LearnerProc(spec, ring, ctx)
    meter, marks, heat, put, began = Meter(), [], [], 0, time.monotonic()
    try:
        lp.ctl["pause"].set()
        lp.start()
        if job["files"]:
            import torch

            f = Path(job["files"][0])
            torch.save({"weights": versions.load_version(f)[0].state_dict(), "optimizer": versions.load_optimizer_state(f)},
                       folder / "load.pt")
            lp.pause()
            lp.command({"t": "load", "path": str(folder / "load.pt")})
        lp.resume()
        while not _done(marks, job["minutes"], began):
            lp.check()
            n = lp.updates()
            if n > (marks[-1]["updates"] if marks else 0):
                t = time.monotonic()
                marks.append({"t": t, "updates": n, "cpu": meter.look({"learner": [lp.proc.pid]})})
                if n >= WARM and not heat:
                    heat.append(_thermal())
            payload, size = records[put % len(records)]
            if ring.put(payload, size):
                put += 1
            else:
                time.sleep(0.02)
        heat.append(_thermal())
        lp.stop()
    finally:
        if lp.proc is not None and lp.proc.is_alive():
            lp.proc.kill()
            lp.proc.join()
        ring.close()
        ring.unlink()
    rows = [json.loads(x) for x in (folder / "metrics.jsonl").read_text().splitlines()]
    return {**_numbers(marks, rows, spec["batch_size"], meter, heat), "knob": knob("L", folder), "discarded": 0}


def _system(job: dict) -> dict:
    """One whole-system arm."""
    meter, marks, heat, began = Meter(), [], [], time.monotonic()
    folder = Path(job["folder"])
    turn(job["arm"], folder)

    def tick(tr):
        new = tr.updates > (marks[-1]["updates"] if marks else 0)
        if new or time.monotonic() - meter.looked > 10:
            t, p = time.monotonic(), tr.pids()
            cpu = meter.look({"learner": p["trainer"], "main": p["inference"], "workers": p["node_worker"]})
            if new:
                marks.append({"t": t, "updates": tr.updates, "wait": tr.learner_wait_s, "decisions": tr.decisions(), "cpu": cpu})
                if tr.updates >= WARM and not heat:
                    heat.append(_thermal())
        if _done(marks, job["minutes"], began):
            heat.append(_thermal())
            raise _TimeUp

    tr = _play(job, folder / "run", tick)
    rows = [json.loads(x) for x in (folder / "run" / "trainer" / "metrics.jsonl").read_text().splitlines()]
    rows = [r for r in rows if not r["skipped"]]                    # (tr.updates counts these)
    return {**_numbers(marks, rows, tr.bs, meter, heat), "skipped": tr.skipped, "discarded": tr.discarded,
            "workers": len(meter.used["workers"]), "knob": knob(job["arm"], folder / "run" / "trainer")}


JOBS = {"decisions": _decisions, "learner": _learner, "system": _system}


def _job(path: Path) -> None:
    job, parent = json.loads(path.read_text()), os.getppid()

    def stop(*_):
        raise SystemExit("stopped")                  # (so that the trainer and the learner are closed on the way out)

    def watch():
        while os.getppid() == parent:
            time.sleep(1)
        os.kill(os.getpid(), signal.SIGTERM)

    signal.signal(signal.SIGTERM, stop)
    threading.Thread(target=watch, daemon=True).start()           # the trial itself was killed: this ends as well
    result = JOBS[job["kind"]](job)
    Path(job["result"]).write_text(json.dumps(result))


# ---------------------------------------------------------------------------------------------- the trial
class Trial:
    def __init__(self, a, out: Path, files: list, folders: list):
        self.a, self.out, self.files, self.folders = a, out, files, folders
        self.summary = {"started": time.strftime("%Y-%m-%d %H:%M:%S"), "smoke": a.smoke, "minutes": a.minutes,
                        "weights": str(files[0]) if files else "fresh", "arms": [], "notes": []}

    def save(self) -> str:
        text = report(self.summary)
        (self.out / "summary.json").write_text(json.dumps(self.summary, indent=1) + "\n")
        (self.out / "table.txt").write_text(text + "\n")
        return text

    def one(self, kind: str, name: str, **more) -> dict:
        """One job in its own process -> its result, or {"error"}. Its folder goes when it ends."""
        folder = self.out / name
        folder.mkdir()
        job = {"kind": kind, "folder": str(folder), "result": str(folder / "result.json"), "smoke": self.a.smoke,
               "files": [str(f) for f in self.files], "pool": str(self.out / "decisions.pickle"), **more}
        (folder / "job.json").write_text(json.dumps(job))
        with open(folder / "log.txt", "w+") as log:
            p = subprocess.Popen([sys.executable, "-m", "vespasian.bench.speed_trial", "--job", str(folder / "job.json")],
                                 cwd=ROOT, stdout=log, stderr=log, start_new_session=True)      # (Ctrl-C reaches only the trial)
            try:
                looked = time.monotonic()
                while p.poll() is None:
                    time.sleep(0.1)
                    if time.monotonic() - looked > 10:
                        _live(self.folders)
                        looked = time.monotonic()
            finally:
                self._end(p, folder)
            log.seek(0)
            said = log.read()
        try:
            return json.loads((folder / "result.json").read_text())
        except (OSError, ValueError):
            return {"error": (said.strip().splitlines() or ["no word"])[-1][:300], "log": said[-4000:]}
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    @staticmethod
    def _end(p, folder: Path) -> None:
        """Nothing the job started is left: its processes (they share its process group) and its shared memory."""
        from vespasian.league.trainer5 import _remove_stale_ring

        if p.poll() is None:
            p.terminate()
            try:
                p.wait(GRACE_S)
            except (subprocess.TimeoutExpired, KeyboardInterrupt):      # (a second Ctrl-C: do not wait for it)
                pass
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):               # (macOS says the second of a group that has ended)
            pass
        p.wait()
        for ring in folder.rglob("ring.json"):
            _remove_stale_ring(ring)

    def rest(self) -> None:
        """Lets the Mac cool: rest_s, then at most twice as long again until it says "nominal"."""
        t0, s = time.monotonic(), self.a.rest_s
        time.sleep(s)
        while _thermal() not in ("nominal", "unknown") and time.monotonic() - t0 < 3 * s:
            time.sleep(5)

    def run(self) -> None:
        for i, arm in enumerate(self.a.arms):
            r = {}
            if arm == "L" and not (self.out / "decisions.pickle").exists():
                say("\nplaying two batches of games for L to learn from")
                r = self.one("decisions", "decisions")
            if "error" not in r:
                self.rest()
                say(f"\n{arm} ({ARMS[arm]}): {self.a.minutes:g} minutes after its warm-up")
                r = self.one("learner" if arm == "L" else "system", f"arm-{i}", arm=arm, minutes=self.a.minutes)
            self.summary["arms"].append({"arm": arm, "what": ARMS[arm], **r})
            say("    " + (f"{r['trained_per_s']:.1f} decisions/s trained" if "error" not in r else f"failed: {r['error']}"))
            self.save()

    def clean(self) -> None:
        for p in self.out.iterdir():
            if p.name in ("table.txt", "summary.json"):
                continue
            shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink()


# ---------------------------------------------------------------------------------------------- the table and the reading
def _lines(head: list, rows: list) -> list:
    w = [max(len(str(r[i])) for r in [head, *rows]) for i in range(len(head))]
    put = lambda r: "  ".join(f"{str(x):<{w[i]}}" if i < 2 else f"{str(x):>{w[i]}}" for i, x in enumerate(r)).rstrip()   # noqa: E731
    return [put(head), "-" * (sum(w) + 2 * len(w) - 2), *map(put, rows)]


def _pct(x) -> str:
    return "-" if x is None else f"{100 * x:.0f}%"


def _num(x, digits=0) -> str:
    return "-" if x is None else f"{x:.{digits}f}"


def reading(arms: list) -> list:
    """What the arms say, by the rules above, which were fixed before any number was seen."""
    good: dict = {}
    for r in arms:
        if "error" not in r:
            good.setdefault(r["arm"], []).append(r)
    out, alone, A = [], good.get("L", [None])[0], good.get("A", [])

    # 1. heat with nothing else running
    if alone:
        if len(alone["each"]) < 6:
            out.append(f"Heat alone (L): only {len(alone['each'])} counted updates; that needs 6.")
        else:
            a, b = statistics.median(alone["each"][:3]), statistics.median(alone["each"][-3:])
            slows = b / a - 1 > HEAT
            out.append(f"Heat alone (L): {a:.1f} s per update at first, {b:.1f} s at the end ({100 * (b / a - 1):+.0f}%). Heat "
                       + ("SLOWS the learner even with nothing else running." if slows else
                          f"by itself does not slow the learner (that needs more than {100 * HEAT:.0f}%)."))

    # 2. what the games take from the learner
    today = statistics.mean(r["learner_s"] for r in A) if A else None
    gap = None
    if alone and A:
        cpu = statistics.mean(r["cpu_s"]["learner"] for r in A)
        slower, more = today / alone["learner_s"] - 1, cpu / alone["cpu_s"]["learner"] - 1 if alone["cpu_s"]["learner"] else 0.0
        gap = today - alone["learner_s"] if slower > MORE else None
        text = (f"With the games (A) an update takes the learner {today:.1f} s against {alone['learner_s']:.1f} s alone "
                f"({100 * slower:+.0f}%), and {cpu:.1f} s of processor time against {alone['cpu_s']['learner']:.1f} s ({100 * more:+.0f}%). ")
        if more > MORE:
            text += "Its own threads ran on slower or slowed cores (or waited for memory, which counts as processor time too)."
        elif slower <= MORE:
            text += "The games take little from the learner here: there is no gap to explain."
        elif abs(more) <= SAME:
            text += ("It needed no more processor time, so the GPU answered later: that points to heat and energy, or to memory. (Or its "
                     "thread stood in line for a core, which uses no processor time: then Q brings the time down.)")
        else:
            text += "The rules do not settle which it is: the processor time is neither the same nor clearly more."
        out.append(text)

    # 3. each arm
    apart = None
    if len(A) < 2:
        out.append("No arm can win: that needs two good runs of A, before and after the others.")
    else:
        rate = [r["trained_per_s"] for r in A]
        apart = max(rate) / min(rate) - 1
        out.append(f"The two runs of A differ by {100 * apart:.1f}%. An arm wins only if it trains on more decisions per second than both, "
                   f"by more than that and by more than {100 * GAIN:.0f}%.")
    for k in "QUBW":
        for r in good.get(k, ()) if A else ():
            text, won = f"{k} ({r['what']})", False
            if r["knob"].startswith("not applied"):
                out.append(f"{text} says nothing: its change was not made, because this is not macOS.")
                continue
            if apart is not None:
                gain = r["trained_per_s"] / max(rate) - 1
                won = gain > max(apart, GAIN)
                text += f" {'WINS' if won else 'does not win'}: {100 * gain:+.1f}% against the better A"
            text += f". Learner: {r['learner_s']:.1f} s per update against {today:.1f} s in A"
            back = None
            if gap:
                back = (today - r["learner_s"]) / gap
                text += f"; {round(100 * back)}% of what the games take is given back"
            if r["learner_busy"] < BUSY:
                text += f" (but it was busy only {_pct(r['learner_busy'])} of the time, which also rests the GPU)"
            before = statistics.mean(a["played_per_s"] for a in A)
            full = r["chooser_waited"] < FREE
            text += (f". Games: {r['played_per_s']:.0f} decisions/s played against {before:.0f}; "
                     + ("this is all they can play this way." if full else "the learner held them back."))
            if back is not None and back >= BACK and not won and full and r["played_per_s"] < before:
                text += " It frees the learner but starves the games."
            if k == "B" and gap:
                text += (" The learner is back near its time alone, so what the two share is heat and energy, or the fast cores. (Memory is not "
                         "ruled out where less was played: that also moves less data.)"
                         if r["learner_s"] <= (1 + SAME) * alone["learner_s"] else
                         " The learner is not back near its time alone, so the workers' use of the fast cores is not all of it: memory, "
                         "or the move chooser, which stays on the fast cores.")
            out.append(text)
    return out


def report(s: dict) -> str:
    out = [f"Speed trial, started {s['started']}; {s['minutes']:g} minutes per arm; weights: {s['weights']}"]
    if s["smoke"]:
        out.append("! a smoke run (tiny model, CPU only): it measures nothing")
    arms = s["arms"]
    good = [r for r in arms if "error" not in r]
    if arms:
        first = next((r["trained_per_s"] for r in good if r["arm"] == "A"), None)
        rows = [[r["arm"], r["what"], "failed", *[""] * 6] if "error" in r else
                [r["arm"], r["what"], f"{r['trained_per_s']:.1f}",
                 f"{100 * (r['trained_per_s'] / first - 1):+.1f}%" if first and r["arm"] != "L" else "-", _num(r["played_per_s"], 1),
                 f"{r['s_per_update']:.1f}", f"{r['learner_s']:.1f}", _pct(r["learner_busy"]), _pct(r["chooser_waited"])]
                for r in arms]
        out += ["", "1. Speed: decisions per second, and seconds per update of 8,192 decisions (the smoke run: 256)", *_lines(
            ["arm", "", "trained/s", "against A", "played/s", "s/update", "learner's own s", "learner busy", "chooser waited"], rows)]
    if good:
        rows = [[r["arm"], r["knob"], *(_num(r["cpu_s"].get(k), 1) for k in ("learner", "main", "workers")),
                 *(_num(r["priority"].get(k)) for k in ("learner", "workers")), f"{r['memory_gb']:.1f}", "-".join(r["heat"])] for r in good]
        out += ["", "2. Processor seconds per update, priority as ps shows it, memory and heat", *_lines(
            ["arm", "changed", "learner", "main process", "workers", "learner prio", "worker prio", "memory GB", "heat"], rows)]
        out += [x for r in good if r["arm"] == "L" for x in textwrap.wrap(
            "L, each update in seconds: " + " ".join(f"{x:.1f}" for x in r["each"]), 120)]
        out += ["", "3. What it says"]
        out += [x for text in reading(arms) for x in textwrap.wrap(text, 120, initial_indent="- ", subsequent_indent="  ")]
    bad = [(r["arm"], k, r[k]) for r in good for k in ("skipped", "discarded") if r.get(k)]
    out += [f"! {arm}: {n} {'updates skipped as not finite' if k == 'skipped' else 'games discarded'}" for arm, k, n in bad]
    out += [f"! {r['arm']} failed: {r['error']}" for r in arms if "error" in r]
    return "\n".join([*out, *(f"! {n}" for n in s["notes"])])


# ---------------------------------------------------------------------------------------------- command line
def files_of(run: str | None, smoke: bool) -> list:
    """The newest iteration, then up to PAST older ones; [] = fresh weights."""
    from vespasian.league import names, versions

    if smoke:
        return []
    folder = Path(run).resolve() if run else RUN
    found = names.of_run(folder).files(folder)
    if not found:
        if run:
            raise Refused(f"{folder} holds no saved iteration")
        return []
    files = [found[n] for n in sorted(found, reverse=True)[:1 + PAST]]
    for f in files:
        try:
            versions.check_meta(versions.read_meta(f), f.name)
        except versions.VersionMismatch as e:
            raise Refused(str(e)) from None
    return files


def plan(a) -> tuple:
    """(what will run, about how many minutes)"""
    each = a.rest_s / 60 + 1.2 + a.minutes           # (1.2: starting, and two updates of warm-up)
    lines = [f"{len(a.arms)} arms, one after the other, {a.minutes:g} minutes each after a warm-up of {WARM} updates: {', '.join(a.arms)}"]
    lines += [f"    {k}  {ARMS[k]}{' (first two batches of games are played for it)' * (k == 'L')}" for k in dict.fromkeys(a.arms)]
    return lines, len(a.arms) * each + 1.5 * ("L" in a.arms)


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="tools/speed/mac-trial.sh", formatter_class=argparse.RawDescriptionHelpFormatter,
                                 description="Finds out what slows the learner while games are played (docs/speed-trial.md).")
    ap.add_argument("--quick", action="store_true", help=f"{QUICK['minutes']:g} minutes per arm")
    ap.add_argument("--arms", default=ORDER, help=f"the arms and their order (default {ORDER}): "
                    + "; ".join(f"{k} {v}" for k, v in ARMS.items()))
    ap.add_argument("--minutes", type=float, help=f"counted minutes per arm (default {FULL['minutes']:g})")
    ap.add_argument("--run", help="the run's folder, only read (default runs/md-v2 when it is there)")
    ap.add_argument("--dry-run", action="store_true", help="say what it would do, and stop")
    ap.add_argument("--smoke", action="store_true", help="tiny model, CPU, seconds per arm: tests the tool")
    ap.add_argument("--job", type=Path, help=argparse.SUPPRESS)
    return ap


def settle(a):
    """The options checked, with the mode's own numbers filled in."""
    for k, v in (SMOKE if a.smoke else QUICK if a.quick else FULL).items():
        if getattr(a, k, None) is None:
            setattr(a, k, v)
    a.arms = list(re.sub(r"[\s,]", "", a.arms).upper())
    if not a.arms or set(a.arms) - set(ARMS):
        raise Refused(f"--arms takes letters of {', '.join(ARMS)}, got {''.join(a.arms)!r}")
    if not a.minutes > 0:
        raise Refused("--minutes must be above 0")
    return a


def _on_signal(*_):
    raise KeyboardInterrupt


def run(a) -> int:
    from vespasian.league import model_api

    settle(a)
    files = files_of(a.run, a.smoke)
    folders = [files[0].parents[1]] if files else []
    lines, minutes = plan(a)
    say("\n".join(lines))
    say("a smoke run: a few minutes in all" if a.smoke else f"about {max(1, minutes):.0f} minutes in all")
    say(f"weights: {files[0] if files else 'fresh ones'}; plays against: {', '.join(f.stem for f in files[1:]) or 'itself only'}")
    if a.dry_run:
        try:
            _live(folders)
            check_knobs(a.arms)
        except Refused as e:
            say(f"it would not start now: {e}")
        return 0
    _live(folders)
    if not a.smoke and model_api.play_device() != "mps":
        raise Refused("this machine has no Mac GPU to time (--smoke tests the tool on the CPU)")
    check_knobs(a.arms)
    out = OUT / time.strftime("%Y%m%d-%H%M%S")
    out.mkdir(parents=True)
    trial, code = Trial(a, out, files, folders), 0
    was = {k: signal.signal(k, _on_signal) for k in (signal.SIGTERM, signal.SIGHUP)}
    try:
        trial.run()
        code = int(any("error" in r for r in trial.summary["arms"]))
    except Refused as e:                             # (something of the project was started meanwhile)
        trial.summary["notes"].append(f"stopped early: {e}")
        code = EXIT_REFUSED
    except KeyboardInterrupt:
        trial.summary["notes"].append("stopped early, by hand")
        code = 1
    except RuntimeError as e:
        trial.summary["notes"].append(f"stopped early: {e}")
        code = 1
    finally:
        for k in was:                                # (a second Ctrl-C does not leave the folder half cleaned)
            signal.signal(k, signal.SIG_IGN)
        keep = signal.signal(signal.SIGINT, signal.SIG_IGN)
        text = trial.save()
        trial.clean()
        for k, h in {**was, signal.SIGINT: keep}.items():
            signal.signal(k, h)
    say("\n" + text)
    say(f"\nkept: {out / 'table.txt'} and summary.json beside it")
    return code


def main(argv=None) -> int:
    a = parser().parse_args(argv)
    if a.job:
        _job(a.job)
        return 0
    try:
        return run(a)
    except Refused as e:
        print(f"refused: {e}", file=sys.stderr)
        return EXIT_REFUSED


if __name__ == "__main__":
    raise SystemExit(main())
