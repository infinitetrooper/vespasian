"""Which mix of game workers trains fastest? One command, started by hand while no training runs
(tools/speed/mac-trial.sh is this; owner's page: docs/speed-trial.md).

    python -m vespasian.bench.speed_trial [--quick] [--arms AUVXYZA] [--minutes M] [--run RUN_FOLDER] [--dry-run] [--smoke]

On 2026-12-27 the Mac (4 fast cores, 4 slow ones) trained 361 decisions/s with today's 8 workers, 389 with all 8 under macOS's
"utility" clamp and 383 with 4 workers. With all 8 under the "background" clamp the learner was nearly as fast as alone, but
the games starved. So it matters where the workers sit, and a mix of clamped and free ones may do better. Every arm here runs
MD V2's own settings (models/md-v2.json) for M minutes after 2 updates of warm-up, with 256 games in flight in all, spread evenly
over its workers. It changes only the workers, from outside, without touching the product's code or settings:

    A  today's settings: 8 workers, all free (first and last)
    U  8 workers, all under "utility" (taskpolicy -c utility): the fast cores rather go to others
    V  6 workers, all under "utility"
    X  7 workers: 4 under "background" (taskpolicy -c background: only the slow cores) and 3 free
    Y  7 workers: 4 under "utility" and 3 free
    Z  6 workers: 4 under "background" and 2 free

It only reads: the model starts from the newest iteration in RUN_FOLDER (default runs/md-v2 when it is there, else from
fresh weights) and plays 1 game in 5 against the four before it. It refuses to start (exit 2) while anything of this project
trains, checks or benches on this machine, or when macOS does not take what an arm asks of it; it stops when such a process
appears, and never starts, stops or changes a run. The Showdown bot (showdown-live) may go on.

Everything it writes is under .cache/speed-trial/DATE-TIME. At its end, also after an error or Ctrl-C, only table.txt and
summary.json are left there, and every process it started and its shared memory are gone.
Exit 1: an arm failed (the table says which) or it was stopped.

    --smoke    tiny model on the CPU, seconds per arm: tests the tool, measures nothing. Off macOS nothing is clamped
               and the table says so

Every measurement runs in a process of its own (`--job FILE`), so no arm inherits another's memory or threads.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import os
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

# each arm's workers, one launch class a worker: None (free, as today) or the name of a taskpolicy clamp
ARMS = {"A": [None] * 8, "U": ["utility"] * 8, "V": ["utility"] * 6, "X": ["background"] * 4 + [None] * 3,
        "Y": ["utility"] * 4 + [None] * 3, "Z": ["background"] * 4 + [None] * 2}
ORDER = "AUVXYZA"

# the reading's rules, fixed before any number was seen (docs/speed-trial.md has them in words)
GAIN = 0.03                         # an arm wins only by more than this (and by more than the two A runs differ)
BUSY = 0.9                          # a learner busy for less of the time also rests the GPU
FREE = 0.05                         # a chooser that waited for less of the time played all it could

# (minutes counted per arm, seconds of rest before an arm)
FULL = {"minutes": 5.0, "rest_s": 30.0}
QUICK = {"minutes": 3.0, "rest_s": 15.0}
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
def mix(arm: str) -> str:
    """The arm's workers in words: "4 background + 3 free"."""
    return " + ".join(f"{ARMS[arm].count(c)} {c or 'free'}" for c in dict.fromkeys(ARMS[arm]))


def clamped(cls: str) -> list:
    """What goes in front of `node` for a worker of this class. Off macOS a stand-in that changes nothing, so that the way in
    is tested."""
    if not MAC:
        return ["nice", "-n", "0"]
    tool = shutil.which("taskpolicy", path=os.environ.get("PATH", "") + ":/usr/sbin:/usr/bin")
    if tool is None:
        raise Refused("this Mac has no taskpolicy, which every arm but A needs")
    return [tool, "-c", cls]


def check_knobs(arms) -> None:
    """Refused now, not after the arms before it, when this machine does not take what an arm asks of it,
    or its ps does not say what a process used."""
    meter = Meter()
    meter.look({"me": [os.getpid()]})
    if not meter.used["me"] or not meter.most:
        raise Refused("ps does not say how much processor time and memory a process used here")
    for cls in dict.fromkeys(c for a in arms for c in ARMS[a] if c):
        need = f"arms {', '.join(dict.fromkeys(a for a in arms if cls in ARMS[a]))} cannot start their workers here"
        cmd = [*clamped(cls), "node", "-e", "process.stdout.write(String(process.pid))"]
        try:
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                out, err = p.communicate(timeout=30)
            except subprocess.TimeoutExpired:
                p.kill()
                out, err = p.communicate()
        except OSError as e:
            raise Refused(f"{need}: {e}") from None
        # (the same process number: the workers are found, measured and ended by it)
        if p.returncode or out != str(p.pid):
            raise Refused(f"{need} (leave them out with --arms): {shlex.join(cmd[:4])} ended with "
                          f"{p.returncode}, process {out!r} for {p.pid}: {err.strip()[:300]}")


def turn(arm: str, folder: Path) -> dict:
    """Gives the bridge the arm's workers, in this process (which runs nothing else) -> {process number: class}, filled as the
    clamped workers start. The bridge starts each worker by its slot, also a replacement, so the slot decides its class."""
    from vespasian.bridge import server

    classes, class_of = ARMS[arm], {}
    if arm == "A":                                       # (the product's own bridge, untouched)
        return class_of
    node = {}
    for cls in {c for c in classes if c}:
        start = folder / f"node-{cls}"
        start.write_text(f'#!/bin/sh\nexec {shlex.join(clamped(cls))} node "$@"\n')
        start.chmod(0o755)
        node[cls] = str(start)

    class Share:
        """The trainer's scheduler; a worker that has its share of the games gets no other."""

        def __init__(self, scheduler, srv, share):
            self.scheduler, self.srv, self.share = scheduler, srv, share

        def __getattr__(self, name):
            return getattr(self.scheduler, name)

        def next_game(self, worker):
            return self.scheduler.next_game(worker) if len(self.srv.slots[worker].issued) < self.share[worker] else None

    class Workers(server.BridgeServer):
        def __init__(self, cfg, *args, scheduler, games_per_worker=32, **kw):
            n, games = len(classes), cfg["workers"] * games_per_worker
            share = [games // n + (i < games % n) for i in range(n)]
            super().__init__(cfg, *args, scheduler=Share(scheduler, self, share), games_per_worker=max(share), **kw)
            self.n_workers, self.slots, self.free_node = n, self.slots[:n], self.node

        def _spawn(self, slot):
            cls = classes[slot.index]
            self.node = node.get(cls, self.free_node)
            super()._spawn(slot)
            if cls:
                class_of[slot.pid] = cls

    server.BridgeServer = Workers
    return class_of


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
    """What an arm measured. marks: one per finished update, {t, updates, cpu, wait, decisions}; rows: the
    learner's metrics. Counted: from the end of the second update to the last mark."""
    first, last = next(m for m in marks if m["updates"] >= WARM), marks[-1]
    seconds, updates = last["t"] - first["t"], last["updates"] - first["updates"]
    each = [r["update_s"] for r in rows][first["updates"]:last["updates"]]
    return {"trained_per_s": updates * batch / seconds, "played_per_s": (last["decisions"] - first["decisions"]) / seconds,
            "seconds": seconds, "updates": updates, "s_per_update": seconds / updates, "learner_s": statistics.mean(each), "each": each,
            "learner_busy": sum(each) / seconds, "chooser_waited": (last["wait"] - first["wait"]) / seconds,
            "cpu_s": {k: (last["cpu"][k] - first["cpu"][k]) / updates for k in last["cpu"]},
            "priority": meter.priority, "memory_gb": meter.most / 2 ** 30, "heat": heat}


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


def _system(job: dict) -> dict:
    """One whole-system arm."""
    meter, marks, heat, began = Meter(), [], [], time.monotonic()
    folder = Path(job["folder"])
    class_of, classes = turn(job["arm"], folder), ARMS[job["arm"]]

    def tick(tr):
        new = tr.updates > (marks[-1]["updates"] if marks else 0)
        if new or time.monotonic() - meter.looked > 10:
            t, p = time.monotonic(), tr.pids()
            roles = {"learner": p["trainer"], "main": p["inference"], "workers": p["node_worker"]}
            if any(classes):
                roles["clamped"] = [w for w in p["node_worker"] if w in class_of]
            if None in classes:
                roles["free"] = [w for w in p["node_worker"] if w not in class_of]
            cpu = meter.look(roles)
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
            "workers": len(meter.used["workers"]), "applied": MAC or not any(classes)}


def _job(path: Path) -> None:
    job, parent = json.loads(path.read_text()), os.getppid()

    def stop(*_):
        raise SystemExit("stopped")                  # (so that the trainer and its learner are closed on the way out)

    def watch():
        while os.getppid() == parent:
            time.sleep(1)
        os.kill(os.getpid(), signal.SIGTERM)

    signal.signal(signal.SIGTERM, stop)
    threading.Thread(target=watch, daemon=True).start()           # the trial itself was killed: this ends as well
    result = _system(job)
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

    def one(self, name: str, arm: str) -> dict:
        """One arm in its own process -> its result, or {"error"}. Its folder goes when it ends."""
        folder = self.out / name
        folder.mkdir()
        job = {"arm": arm, "minutes": self.a.minutes, "folder": str(folder), "result": str(folder / "result.json"), "smoke": self.a.smoke,
               "files": [str(f) for f in self.files]}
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
            self.rest()
            say(f"\n{arm} ({mix(arm)}): {self.a.minutes:g} minutes after its warm-up")
            r = self.one(f"arm-{i}", arm)
            self.summary["arms"].append({"arm": arm, "mix": mix(arm), **r})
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
    out, A = [], good.pop("A", [])
    rate = [r["trained_per_s"] for r in A]
    bar = None                                           # what an arm must train more than, to win
    if len(A) < 2:
        out.append("No arm can win: that needs two good runs of A, before and after the others.")
    else:
        apart = max(rate) / min(rate) - 1
        bar = max(rate) * (1 + max(apart, GAIN))
        out.append(f"The two runs of A differ by {100 * apart:.1f}%. An arm wins only if it trains on more decisions per second than both, "
                   f"by more than that and by more than {100 * GAIN:.0f}%.")

    # each arm
    for k in [k for k in ARMS if k in good]:
        for r in good[k]:
            text = f"{k} ({r['mix']})"
            if not r["applied"]:
                out.append(f"{text} says nothing: its workers were not clamped, because this is not macOS.")
                continue
            if bar:
                text += (f" {'WINS' if r['trained_per_s'] > bar else 'does not win'}: "
                         f"{100 * (r['trained_per_s'] / max(rate) - 1):+.1f}% against the better A")
            text += f". Learner: {r['learner_s']:.1f} s per update"
            if A:
                text += f" against {statistics.mean(a['learner_s'] for a in A):.1f} s in A"
            if r["learner_busy"] < BUSY:
                text += f" (but it was busy only {_pct(r['learner_busy'])} of the time, which also rests the GPU)"
            text += f". Games: {r['played_per_s']:.0f} decisions/s played"
            if A:
                text += f" against {statistics.mean(a['played_per_s'] for a in A):.0f}"
            out.append(text + ("; this is all they can play this way." if r["chooser_waited"] < FREE else "; the learner held them back."))

    # the best one, and whether it is worth more than the simplest change (U)
    mean = {k: statistics.mean(r["trained_per_s"] for r in rs) for k, rs in good.items() if all(r["applied"] for r in rs)}
    if not mean:
        return out
    best = max(mean, key=mean.get)
    wins = {k: bar is not None and all(r["trained_per_s"] > bar for r in good[k]) for k in mean}
    text = f"Best: {best} ({good[best][0]['mix']}), {mean[best]:.1f} decisions/s trained"
    if best == "U":
        text += "; no mix beats it."
    elif "U" in mean:
        above = mean[best] / mean["U"] - 1
        text += f", {100 * above:.1f}% above U."
        if above < GAIN and wins[best]:
            text += f" That is less than {100 * GAIN:.0f}%, so U is the simpler choice" + ("." if wins["U"] else ", but U does not win by itself.")
    else:
        text += ". U was not measured."
    if bar and not wins[best]:
        text += " It does not win, so today's settings stay."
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
        rows = [[r["arm"], r["mix"], "failed", *[""] * 6] if "error" in r else
                [r["arm"], r["mix"], f"{r['trained_per_s']:.1f}",
                 f"{100 * (r['trained_per_s'] / first - 1):+.1f}%" if first else "-", _num(r["played_per_s"], 1),
                 f"{r['s_per_update']:.1f}", f"{r['learner_s']:.1f}", _pct(r["learner_busy"]), _pct(r["chooser_waited"])]
                for r in arms]
        out += ["", "1. Speed: decisions per second, and seconds per update of 8,192 decisions (the smoke run: 256)", *_lines(
            ["arm", "workers", "trained/s", "against A", "played/s", "s/update", "learner s", "learner busy", "chooser waited"], rows)]
    if good:
        rows = [[r["arm"], r["mix"] if r["applied"] else "not applied: not macOS",
                 *(_num(r["cpu_s"].get(k), 1) for k in ("learner", "main", "clamped", "free")),
                 _num(r["priority"].get("learner")),
                 " / ".join(_num(r["priority"].get(k)) for k in ("clamped", "free")), f"{r['memory_gb']:.1f}", "-".join(r["heat"])]
                for r in good]
        out += ["", "2. Processor seconds per update, priority as ps shows it (of the workers: clamped / free), memory and heat",
                *_lines(["arm", "clamps", "learner s", "main s", "clamped s", "free s", "learner prio", "worker prio",
                         "memory GB", "heat"], rows)]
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
    lines += [f"    {k}  {mix(k)}" for k in dict.fromkeys(a.arms)]
    return lines, len(a.arms) * each


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="tools/speed/mac-trial.sh", formatter_class=argparse.RawDescriptionHelpFormatter,
                                 description="Finds out which mix of game workers trains fastest (docs/speed-trial.md).")
    ap.add_argument("--quick", action="store_true", help=f"{QUICK['minutes']:g} minutes per arm")
    ap.add_argument("--arms", default=ORDER, help=f"the arms and their order (default {ORDER}): "
                    + "; ".join(f"{k} {mix(k)}" for k in ARMS))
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
