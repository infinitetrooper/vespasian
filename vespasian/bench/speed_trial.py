"""Does a learner step split over the GPU and the processor make training faster on this Mac? One command, started by hand
while no training runs (tools/speed/mac-trial.sh is this; owner's page: docs/speed-trial.md; what is tried:
vespasian/train/split.py).

    python -m vespasian.bench.speed_trial [--quick] [--parts 1,2,3] [--arms ASCPA] [--split split50-4] [--minutes M]
        [--run RUN_FOLDER] [--dry-run] [--smoke]

    part 1, engines       how many GFLOPS the GPU and the processor make on the products a step is made of, each alone and both
                          at once: what the whole idea rests on
    part 2, learner       a real learner process on real V2 decisions, one arm after the other, from the same weights on the
                          same data: one update to warm up, then 3 that count
    part 3, whole system  games and learning together with MD V2's own settings (models/md-v2.json), M minutes an arm:
                          A today's settings, S the best split of part 2 (or --split), C the whole learner on the processor (only
                          if part 2 found that faster than the GPU), P only play (the decisions are thrown away: the most the
                          game side can make), A again

It only reads: the model starts from the newest iteration in RUN_FOLDER (default runs/md-v2 when it is there, else from
fresh weights) and plays 1 game in 5 against the four before it. It refuses to start (exit 2) while anything of this project
trains, checks or benches on this machine, stops when such a process appears, and never starts, stops or changes a run. The
Showdown bot (showdown-live) may go on.

Everything it writes is under .cache/speed-trial/DATE-TIME. At its end, also after an error or Ctrl-C, only table.txt and
summary.json are left there, and every process it started and its shared memory are gone.
Exit 1: an arm failed (the table says which) or it was stopped.

    --smoke    tiny model on the CPU, seconds per part: tests the tool, measures nothing

Every measurement runs in a process of its own (`--job FILE`), so no arm inherits another's memory or threads.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import os
import pickle
import re
import shutil
import signal
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / ".cache" / "speed-trial"
MODEL = ROOT / "models" / "md-v2.json"
RUN = ROOT / "runs" / "md-v2"
EXIT_REFUSED = 2
SEED = 90_421                       # the trial's own games: every arm gets the same teams and battle seeds
PAST = 4
WARM = 2                            # updates before a whole-system arm is counted
GAIN = 0.03                         # an arm wins only by more than this (and by more than the two A runs differ)
BUSY = 0.9                          # a learner busier than this is the limit; a game side this close to P is, too
GRACE_S = 90                        # how long a stopped arm may take to close its processes

# part 2: name -> (what it is, what differs from today's learner)
LEARNERS = {
    "gpu": ("today: all on the GPU", {}),
    "cpu2": ("all on the processor, 2 threads", {"device": "cpu", "threads": 2}),
    "cpu4": ("all on the processor, 4 threads", {"device": "cpu", "threads": 4}),
    "split50-2": ("half on each, 2 threads", {"split": {"device": "cpu", "share": 0.5, "threads": 2}}),
    "split50-4": ("half on each, 4 threads", {"split": {"device": "cpu", "share": 0.5, "threads": 4}}),
    "split67-4": ("two thirds on the GPU, 4 threads", {"split": {"device": "cpu", "share": 0.67, "threads": 4}}),
}
ORDER = [*LEARNERS, "gpu"]
SPLITS = [k for k, (_, d) in LEARNERS.items() if "split" in d]
CPUS = [k for k, (_, d) in LEARNERS.items() if "device" in d]
SYSTEMS = {"A": "today's V2 settings", "S": "the learner's step split", "C": "the whole learner on the processor",
           "P": "only play, no learning"}
# (seconds a product is timed for, counted updates per learner arm, minutes per whole-system arm, seconds of rest before an arm)
FULL = {"engine_s": 4.0, "updates": 3, "minutes": 8.0, "rest_s": 30.0}
QUICK = {"engine_s": 2.0, "updates": 1, "minutes": 4.0, "rest_s": 15.0}
SMOKE = {"engine_s": 0.02, "updates": 1, "minutes": 0.1, "rest_s": 0.0}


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


# ---------------------------------------------------------------------------------------------- the jobs, each in its own process
SHAPES = (((10240, 224), (224, 896)), ((10240, 896), (896, 224)),          # a trunk layer's two products, forward
          ((224, 10240), (10240, 896)), ((896, 10240), (10240, 224)))      # and their weights' gradients


def _rate(device: str, shape, seconds: float, until=None) -> float:
    """GFLOPS of one float32 product, repeated for `seconds` (or until the event is set)."""
    import torch

    def ready():
        if device == "mps":
            torch.mps.synchronize()

    (m, k), (_, n) = shape
    # (the gradients' products read a transposed matrix, as the backward pass does)
    a = torch.rand(k, m, device=device).t() if m < k else torch.rand(m, k, device=device)
    b = torch.rand(k, n, device=device)
    for _ in range(3):
        a @ b
    ready()
    t0, count = time.perf_counter(), 0
    while not count or (time.perf_counter() - t0 < seconds if until is None else not until.is_set()):
        for _ in range(4):
            a @ b
        ready()
        count += 4
    return 2e-9 * m * k * n * count / (time.perf_counter() - t0)


def _engines(job: dict) -> dict:
    import torch

    gpu, s = job["gpu"], job["engine_s"]
    rows = {}
    if gpu:
        rows["GPU"] = [_rate("mps", x, s) for x in SHAPES]
    for n in (1, 2, 4):
        torch.set_num_threads(n)
        rows[f"processor, {n} thread{'s' * (n > 1)}"] = [_rate("cpu", x, s) for x in SHAPES]
    beside = []
    for x in SHAPES if gpu else ():                  # the processor (4 threads) while the GPU works, and the GPU meanwhile
        done, got = threading.Event(), []
        t = threading.Thread(target=lambda x=x: got.append(_rate("mps", x, s, until=done)))
        t.start()
        try:
            cpu = _rate("cpu", x, s)
        finally:
            done.set()
            t.join()
        beside.append((got[0], cpu))
    if beside:
        rows["GPU, while the processor works too"], rows["processor, 4 threads, while the GPU works"] = map(list, zip(*beside))
    blas = re.findall(r"BLAS_INFO=\w+|[^\n,]*Accelerate[^\n,]*", torch.__config__.show())
    return {"gflops": rows, "blas": "; ".join(blas) or "not named", "torch": torch.__version__}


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


def _no_learner(keep: list | None, specs: list):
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
                got = self.ring.get(bs)
                if keep is not None:
                    keep.extend(got)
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


def _memory(pids) -> int:
    """The resident bytes of these processes together."""
    out = subprocess.run(["ps", "-o", "rss=", "-p", ",".join(str(p) for p in pids if p)], capture_output=True, text=True).stdout
    return 1024 * sum(int(x) for x in out.split())


def _play(job: dict, folder: Path, tick, learner_class=None, **changes):
    """The league's trainer with V2's settings and `changes`, playing and learning until tick(trainer) raises _TimeUp."""
    from vespasian.league import versions
    from vespasian.league.trainer5 import Trainer5
    from vespasian.selfplay import learner

    class Timed(Trainer5):
        """Trainer5 itself; tick is called at every turn of its training loop."""

        going = False

        def _observe(self):
            got = super()._observe()
            if self.going:
                tick(self)
            return got

    if learner_class is not None:
        learner.LearnerProc = learner_class          # (this process runs nothing else)
    files = [Path(f) for f in job["files"]]
    tr = Timed(folder, SEED, **{**trial_options(job["smoke"]), **changes})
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
    """Two batches of real V2 decisions, as the games wrote them for the learner, and the learner's settings, for part 2."""
    keep, specs = [], []

    def tick(tr):
        if tr.updates >= 2:
            raise _TimeUp

    _play(job, Path(job["folder"]) / "run", tick, _no_learner(keep, specs))
    Path(job["pool"]).write_bytes(pickle.dumps({"records": keep, "spec": specs[0]}))
    return {"decisions": sum(n for _, n in keep), "records": len(keep)}


def _learner(job: dict) -> dict:
    """One learner arm: the learner's own process (selfplay.learner), fed the same records from the same weights."""
    import multiprocessing as mp

    from vespasian.league import versions
    from vespasian.ops.procs import atomic_json
    from vespasian.selfplay import learner
    from vespasian.selfplay.ring import Ring

    folder = Path(job["folder"])
    kept = pickle.loads(Path(job["pool"]).read_bytes())            # (written by _decisions, minutes ago, in our own folder)
    change = dict(job["change"])
    if job["smoke"]:
        change.pop("device", None)
    spec = {**kept["spec"], **change, "weights_path": str(folder / "learner.pt"), "metrics_path": str(folder / "metrics.jsonl")}
    records, updates = kept["records"], 1 + job["updates"]
    ctx = mp.get_context("spawn")
    ring = Ring.create(max(16 << 20, int(2.5 * sum(len(p) for p, _ in records) / 2)), ctx)
    atomic_json(folder / "ring.json", {"name": ring.shm.name})      # (removed by the parent if this process is killed)
    lp = learner.LearnerProc(spec, ring, ctx)
    most = 0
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
        lp.set_until(updates)
        lp.resume()
        put, looked, start = 0, 0.0, _thermal()
        while lp.updates() < updates:
            lp.check()
            payload, n = records[put % len(records)]
            if ring.put(payload, n):
                put += 1
                continue
            time.sleep(0.02)
            if time.monotonic() - looked > 5:
                looked = time.monotonic()
                most = max(most, _memory([lp.proc.pid]))
        lp.stop()
    finally:
        if lp.proc is not None and lp.proc.is_alive():
            lp.proc.kill()
            lp.proc.join()
        ring.close()
        ring.unlink()
    rows = [json.loads(x) for x in (folder / "metrics.jsonl").read_text().splitlines()]
    took = [r["update_s"] for r in rows[1:]]
    return {"update_s": statistics.median(took), "each": took, "warm_up_s": rows[0]["update_s"],
            "decisions_per_s": spec["batch_size"] / statistics.median(took), "skipped": sum(r["skipped"] for r in rows),
            "memory_gb": most / 2 ** 30, "heat": [start, _thermal()], "split": rows[-1].get("split")}


def _system(job: dict) -> dict:
    """One whole-system arm. Counted: from the end of its second update to the end of the last one within the time."""
    marks, most, looked, heat = [], 0, 0.0, []

    def tick(tr):
        nonlocal most, looked
        now = time.monotonic()
        if tr.updates > (marks[-1]["updates"] if marks else 0):
            marks.append({"t": now, "updates": tr.updates, "wait": tr.learner_wait_s, "decisions": tr.decisions()})
            if tr.updates >= WARM and not heat:
                heat.append(_thermal())
                say(f"    warm after {tr.updates} updates; counting")
        if now - looked > 10:
            looked = now
            most = max(most, _memory({p for role in tr.pids().values() for p in role}))
        counted = [m for m in marks if m["updates"] >= WARM]
        if len(counted) > 1 and now - counted[0]["t"] >= 60 * job["minutes"]:
            heat.append(_thermal())
            raise _TimeUp

    change, folder = dict(job["change"]), Path(job["folder"]) / "run"
    tr = _play(job, folder, tick, _no_learner(None, []) if job["arm"] == "P" else None, **change)
    first, last = next(m for m in marks if m["updates"] >= WARM), marks[-1]
    seconds, updates = last["t"] - first["t"], last["updates"] - first["updates"]
    metrics = folder / "trainer" / "metrics.jsonl"
    rows = [json.loads(x) for x in metrics.read_text().splitlines()] if metrics.is_file() else []
    # (rows also has the update that was under way when the time was up)
    mine = [r["update_s"] for r in rows if not r["skipped"]][first["updates"]:last["updates"]]
    return {"decisions_per_s": updates * tr.bs / seconds, "seconds": seconds, "updates": updates,
            "s_per_update": seconds / updates, "learner_busy": sum(mine) / seconds if mine else None,
            "chooser_waited": (last["wait"] - first["wait"]) / seconds,
            "played_per_s": (last["decisions"] - first["decisions"]) / seconds, "memory_gb": most / 2 ** 30, "heat": heat,
            "skipped": tr.skipped, "discarded": tr.discarded, "split": rows[-1].get("split") if rows else None}


JOBS = {"engines": _engines, "decisions": _decisions, "learner": _learner, "system": _system}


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
        self.summary = {"started": time.strftime("%Y-%m-%d %H:%M:%S"), "smoke": a.smoke, "quick": a.quick, "parts": a.parts,
                        "weights": str(files[0]) if files else "fresh", "engines": None, "learner": [], "system": [], "notes": []}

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
        a, s = self.a, self.summary
        if 1 in a.parts:
            say("\n== part 1: the two engines")
            s["engines"] = self.one("engines", "engines", engine_s=a.engine_s, gpu=not a.smoke)
            self.save()
        if 2 in a.parts:
            say("\n== part 2: the learner alone")
            say("  playing two batches of games for it")
            got = self.one("decisions", "decisions")
            if "error" in got:
                raise RuntimeError(f"no decisions to learn from: {got['error']}\n{got['log']}")
            for i, name in enumerate(ORDER):
                self.rest()
                r = self.one("learner", f"learner-{i}", change=LEARNERS[name][1], updates=a.updates)
                s["learner"].append({"arm": name, **r})
                say(f"  {name}: " + (f"{r['update_s']:.1f} s per update" if "error" not in r else f"failed: {r['error']}"))
                self.save()
            (self.out / "decisions.pickle").unlink()
        if 3 in a.parts:
            say("\n== part 3: the whole system")
            for i, arm in enumerate(a.arms):
                name, change = system_change(arm, s["learner"], a.split)
                if change is None:
                    s["notes"].append(name)
                    say(f"  {arm}: {name}")
                    continue
                self.rest()
                say(f"  {arm} ({name}): {a.minutes:g} minutes after its warm-up")
                r = self.one("system", f"system-{i}", arm=arm, change=change, minutes=a.minutes)
                s["system"].append({"arm": arm, "what": name, **r})
                say("    " + (f"{r['decisions_per_s']:.1f} decisions/s" if "error" not in r else f"failed: {r['error']}"))
                self.save()

    def clean(self) -> None:
        for p in self.out.iterdir():
            if p.name in ("table.txt", "summary.json"):
                continue
            shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink()


def _times(learner: list) -> dict:
    """{arm: [seconds per update of each time it ran]}"""
    out: dict = {}
    for r in learner:
        if "error" not in r:
            out.setdefault(r["arm"], []).append(r["update_s"])
    return out


def best(learner: list, among: list) -> str | None:
    """The fastest of these arms in part 2."""
    t = _times(learner)
    return min((k for k in among if k in t), key=lambda k: min(t[k]), default=None)


def system_change(arm: str, learner: list, split: str | None) -> tuple:
    """-> (what the arm is, Trainer5's changed arguments), or (why it is left out, None)."""
    if arm in "AP":
        return SYSTEMS[arm], {}
    if arm == "S":
        name = split or best(learner, SPLITS)
        if name is None:
            return "S is left out: no split arm of part 2 ran", None
        return name, {"learner_split": LEARNERS[name][1]["split"]}
    name, t = best(learner, CPUS), _times(learner)
    if name is None or "gpu" not in t or min(t[name]) >= min(t["gpu"]):
        return "C is left out: part 2 did not find the whole learner on the processor faster than on the GPU", None
    d = LEARNERS[name][1]
    return name, {"device": d["device"], "learner_threads": d["threads"]}


# ---------------------------------------------------------------------------------------------- the table and the reading
def _lines(head: list, rows: list) -> list:
    w = [max(len(str(r[i])) for r in [head, *rows]) for i in range(len(head))]
    put = lambda r: "  ".join(f"{str(x):<{w[i]}}" if i < 2 else f"{str(x):>{w[i]}}" for i, x in enumerate(r)).rstrip()   # noqa: E731
    return [put(head), "-" * (sum(w) + 2 * len(w) - 2), *map(put, rows)]


def _pct(x) -> str:
    return "-" if x is None else f"{100 * x:.0f}%"


def verdict(system: list) -> list:
    """What part 3 says, by rules fixed before any number was seen."""
    rate = {}
    for r in system:
        if "error" not in r:
            rate.setdefault(r["arm"], []).append(r)
    A = [r["decisions_per_s"] for r in rate.get("A", ())]
    out, top = [], rate.get("A", [None])[-1]
    if len(A) < 2:
        out.append("No arm can win: that needs two good runs of A, before and after the others.")
    else:
        apart = max(A) / min(A) - 1
        out.append(f"The two runs of A differ by {100 * apart:.1f}%. An arm wins only if it beats both by more than that and by "
                   f"more than {100 * GAIN:.0f}%.")
        for k in "SC":
            for r in rate.get(k, ()):
                gain = r["decisions_per_s"] / max(A) - 1
                wins = gain > max(apart, GAIN)
                out.append(f"{k} ({r['what']}) {'WINS' if wins else 'does not win'}: {100 * gain:+.1f}% against the better A.")
                if wins and r["decisions_per_s"] > top["decisions_per_s"]:
                    top = r
    if top is None:
        return out
    name, ceiling = top["arm"], max((r["decisions_per_s"] for r in rate.get("P", ())), default=None)
    if ceiling:
        out.append(f"Play alone makes {ceiling:.0f} decisions/s; {name} trains on {_pct(top['decisions_per_s'] / ceiling)} of that.")
    if (top["learner_busy"] or 0) >= BUSY:
        out.append(f"Next limit for {name}: still the learner (busy {_pct(top['learner_busy'])} of the time; the chooser waited "
                   f"{_pct(top['chooser_waited'])}).")
    elif ceiling and top["decisions_per_s"] >= BUSY * ceiling:
        out.append(f"Next limit for {name}: the games and the move chooser (the learner is busy {_pct(top['learner_busy'])} of the "
                   f"time, and play alone is hardly faster).")
    else:
        out.append(f"Next limit for {name}: the two share the machine (the learner is busy {_pct(top['learner_busy'])} of the time, the "
                   f"chooser waited {_pct(top['chooser_waited'])}); neither alone is the limit.")
    return out


def report(s: dict) -> str:
    out = [f"Speed trial, started {s['started']}; weights: {s['weights']}"]
    if s["smoke"]:
        out.append("! a smoke run (tiny model, CPU only): it measures nothing")
    if e := s["engines"]:
        out += ["", "1. The engines: GFLOPS on a training step's own matrix products"]
        if "error" in e:
            out.append(f"failed: {e['error']}")
        else:
            cols = ["x".join(map(str, a)) + " x " + "x".join(map(str, b)) for a, b in SHAPES]
            out += _lines(["engine", "", *cols], [[k, "", *(f"{x:.0f}" for x in v)] for k, v in e["gflops"].items()])
            out.append(f"torch {e['torch']}; {e['blas']}")
    if s["learner"]:
        out += ["", "2. The learner alone: seconds per update of 8,192 decisions (the smoke run: 256)"]
        t = _times(s["learner"])
        rows = []
        for r in s["learner"]:
            what = LEARNERS[r["arm"]][0]
            rows.append([r["arm"], what, "failed", "", "", "", ""] if "error" in r else
                        [r["arm"], what, f"{r['update_s']:.2f}", f"{r['decisions_per_s']:.0f}",
                         f"{100 * (t['gpu'][0] / r['update_s'] - 1):+.0f}%" if "gpu" in t else "-", f"{r['memory_gb']:.1f}",
                         "-".join(r["heat"])])
        out += _lines(["arm", "", "s/update", "decisions/s it could take", "against gpu", "memory GB", "heat"], rows)
        if len(t.get("gpu", ())) == 2:
            x, y = t["gpu"]
            out.append(f"The two gpu runs differ by {100 * (max(x, y) / min(x, y) - 1):.1f}%: a gain no larger says nothing.")
    if s["system"]:
        out += ["", "3. The whole system: decisions trained on per second"]
        first = next((r["decisions_per_s"] for r in s["system"] if r["arm"] == "A" and "error" not in r), None)
        rows = [[r["arm"], r["what"], "failed", *[""] * 6] if "error" in r else
                [r["arm"], r["what"], f"{r['decisions_per_s']:.1f}",
                 f"{100 * (r['decisions_per_s'] / first - 1):+.1f}%" if first else "-", f"{r['s_per_update']:.1f}",
                 _pct(r["learner_busy"]), _pct(r["chooser_waited"]), f"{r['memory_gb']:.1f}", "-".join(r["heat"])]
                for r in s["system"]]
        out += _lines(["arm", "", "decisions/s", "against A", "s/update", "learner busy", "chooser waited", "memory GB", "heat"], rows)
        out += ["", *verdict(s["system"])]
    bad = [(r["arm"], k, r[k]) for r in (*s["learner"], *s["system"]) for k in ("skipped", "discarded") if r.get(k)]
    out += [f"! {arm}: {n} {'updates skipped as not finite' if k == 'skipped' else 'games discarded'}" for arm, k, n in bad]
    out += [f"! {r['arm']} failed: {r['error']}" for r in (*s["learner"], *s["system"]) if "error" in r]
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
    """(what the parts will do, about how many minutes)"""
    lines, minutes = [], 0.0
    if 1 in a.parts:
        m = 27 * a.engine_s / 60
        lines.append(f"part 1, the engines: about {max(1, m):.0f} minutes")
        minutes += m
    if 2 in a.parts:
        m = 2 + len(ORDER) * (a.rest_s + 20 + 30 * (1 + a.updates)) / 60
        lines.append(f"part 2, the learner alone: {', '.join(ORDER)}; {a.updates} counted updates each: about {m:.0f} minutes")
        minutes += m
    if 3 in a.parts:
        m = len(a.arms) * (a.rest_s / 60 + 1.5 + a.minutes)
        lines.append(f"part 3, the whole system: {', '.join(a.arms)}; {a.minutes:g} minutes each: at most about {m:.0f} minutes")
        lines += [f"    {k}  {SYSTEMS[k]}{f' ({a.split})' if k == 'S' and a.split else ''}" for k in dict.fromkeys(a.arms)]
        minutes += m
    return lines, minutes


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="tools/speed/mac-trial.sh", formatter_class=argparse.RawDescriptionHelpFormatter,
                                 description="Times a learner step split over the GPU and the processor (docs/speed-trial.md).")
    ap.add_argument("--quick", action="store_true", help="1 counted update per learner arm, 4 minutes per whole-system arm")
    ap.add_argument("--parts", default="1,2,3", help="which parts to run (default 1,2,3)")
    ap.add_argument("--arms", default="ASCPA", help="part 3's arms and their order: " + "; ".join(f"{k} {v}" for k, v in SYSTEMS.items()))
    ap.add_argument("--split", choices=SPLITS, help="the split S uses (default: the best one of part 2)")
    ap.add_argument("--minutes", type=float, help="counted minutes per whole-system arm (default 8)")
    ap.add_argument("--run", help="the run's folder, only read (default runs/md-v2 when it is there)")
    ap.add_argument("--dry-run", action="store_true", help="say what it would do, and stop")
    ap.add_argument("--smoke", action="store_true", help="tiny model, CPU, seconds per part: tests the tool")
    ap.add_argument("--job", type=Path, help=argparse.SUPPRESS)
    return ap


def settle(a):
    """The options checked, with the mode's own numbers filled in."""
    for k, v in (SMOKE if a.smoke else QUICK if a.quick else FULL).items():
        if getattr(a, k, None) is None:
            setattr(a, k, v)
    if not re.fullmatch(r"[123](,[123])*", a.parts):
        raise Refused(f"--parts takes numbers of 1 to 3 with commas between, got {a.parts!r}")
    a.parts = sorted({int(x) for x in a.parts.split(",")})
    a.arms = list(re.sub(r"[\s,]", "", a.arms).upper())
    if not a.arms or set(a.arms) - set(SYSTEMS):
        raise Refused(f"--arms takes letters of {', '.join(SYSTEMS)}, got {''.join(a.arms)!r}")
    if not a.minutes > 0:
        raise Refused("--minutes must be above 0")
    if 3 in a.parts and 2 not in a.parts and "S" in a.arms and not a.split:
        raise Refused("without part 2 nothing says which split is best: name it with --split")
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
    say("a smoke run: about three minutes in all" if a.smoke else f"about {max(1, minutes):.0f} minutes in all")
    say(f"weights: {files[0] if files else 'fresh ones'}; plays against: {', '.join(f.stem for f in files[1:]) or 'itself only'}")
    if a.dry_run:
        try:
            _live(folders)
        except Refused as e:
            say(f"it would not start now: {e}")
        return 0
    _live(folders)
    if not a.smoke and model_api.play_device() != "mps":
        raise Refused("this machine has no Mac GPU to time (--smoke tests the tool on the CPU)")
    out = OUT / time.strftime("%Y%m%d-%H%M%S")
    out.mkdir(parents=True)
    trial, code = Trial(a, out, files, folders), 0
    was = {k: signal.signal(k, _on_signal) for k in (signal.SIGTERM, signal.SIGHUP)}
    try:
        trial.run()
        code = int(any("error" in r for r in (*trial.summary["learner"], *trial.summary["system"], trial.summary["engines"] or {})))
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
