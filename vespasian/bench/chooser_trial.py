"""A timed trial of the move chooser on the real system, one arm per call, and the arms side by side (by hand, on the
Mac, while no training run is live; docs/decisions.md, "Move chooser speed work").

    python -m vespasian.bench.chooser_trial run --out DIR --weights V.pt [--past V.pt ...] [--minutes 15]
        [--warmup-s 180] [--wait-cool 300] [--facts verify] [the arm's switches]
    python -m vespasian.bench.chooser_trial compare DIR DIR ...

What runs is the league's trainer (league.trainer5.Trainer5) with the final configuration's settings (config/
final-run-config.json through ops.run.trainer_options: 256 games in flight, the full pool, batch 8,192, the learner on
the GPU really training, the actor waiting for it when a full batch is ready). It starts from the weights of --weights (a
version file; its optimiser state too when it lies beside it) and plays 1 game in 5 against the --past versions. The games
come from a seed of the trial's own, so every arm gets the same teams and battle seeds in the same order.

The arm's switches (none = the code's defaults):
    --no-keep-tables --no-inference --no-vector --no-from-blocks --no-fast-end --no-merge-inputs --no-lean-play
    --no-cpu-inputs --no-one-copy --no-one-read    the ten speed-ups off; all ten = the chooser before them
    --event-shortcut on|off|check                  the Node workers' event lookup (engine/src/eventshortcut.js)
    --actor-device cpu|mps                         the actor and its models there; the learner stays where it is
    --past-device cpu                              only the past versions there (the actor's option past_device)
    --hold-rows N --hold-ms T | --min-rows N --min-ms T    rows held for larger batches
    --pack-small                                   small GPU batches compute only the rows that matter (net.PACK_SMALL_GPU)
    --learner k=on,k=off,...                       the learner's speed switches (selfplay.learner.LEARNER_OPTIONS), such as
                                                   flat_adam=on; vespasian.bench.learner_trial measures them alone
    --facts verify | production                    how the workers load the calculator. verify (the default) loads a build
                                                   that is not approved yet; the calculator is the same code either way

Order: --wait-cool seconds of rest, then up to as long again until the Mac says "nominal"; the trainer starts; --warmup-s
seconds that are recorded but not counted; --minutes minutes that are. DIR gets settings.json, minutes.jsonl (one row a
minute, also printed), summary.json and the trainer's own files (DIR/run).

It refuses to start (exit 2) while anything of this project trains, checks or benches on this machine (live_runs), and
stops itself if such a process appears. It only reads the version files given, and refuses an --out that is not empty or
lies in a run's folder.

    --smoke    the tiny model on the CPU, small batches and short times: tests the tool, measures nothing
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import os
import platform
import re
import statistics
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "config" / "final-run-config.json"
SEED = 90_417
RUN_MARKS = ("run-config.json", "league.json", "heartbeat.json", "run-history.json", "supervisor.jsonl", "rolling")
GB = 1024 ** 3
EXIT_REFUSED = 2
EVENT_ENV = "VESPASIAN_EVENT_SHORTCUT"


class Refused(RuntimeError):
    pass


class _TimeUp(Exception):
    pass


# ---------------------------------------------------------------------------------------------- is a run live?
def _processes() -> list:
    """[(pid, parent pid, command)] of every process."""
    # (-ww: macOS cuts the command to the terminal's width without it)
    out = subprocess.run(["ps", "-A", "-ww", "-o", "pid=,ppid=,command="], capture_output=True, text=True).stdout
    rows = [line.split(None, 2) for line in out.splitlines()]
    return [(int(r[0]), int(r[1]), r[2]) for r in rows if len(r) == 3]


def live_runs(folders=(), processes=None) -> list:
    """What of this project is running besides this process and what it started: `python -m vespasian...` (the run, its
    supervisor, a verify or a bench), a game worker, or a run folder (runs/* and `folders`) whose heartbeat's process is
    alive. A supervisor between two restarts counts: its own process is there."""
    from vespasian.ops import procs

    ps = _processes() if processes is None else processes
    parent = {p: pp for p, pp, _ in ps}

    def chain(p):
        seen = []
        while p in parent and p not in seen:
            seen.append(p)
            p = parent[p]
        return seen

    me, above = os.getpid(), set(chain(os.getpid()))
    found = []
    for pid, _, cmd in ps:
        if pid in above or me in chain(pid):
            continue
        if re.search(r"python\S*\s+(\S+\s+)*?-m\s+vespasian\.", cmd, re.I) \
                or re.search(r"\bnode\b.*engine/src/worker\.js", cmd):
            found.append(f"process {pid}: {cmd[:120]}")
    commands = {p: c for p, _, c in ps}
    for d in sorted({*(ROOT / "runs").glob("*/"), *(Path(f).resolve() for f in folders)}):
        hb = procs.read_heartbeat(d / "heartbeat.json") or {}
        pid = hb.get("pid")
        if pid not in above and "python" in commands.get(pid, "").lower():
            found.append(f"run folder {d}: its process {pid} is alive (phase {hb.get('phase')})")
    return found


def _run_folder(path: Path):
    """The run folder `path` lies in, or None."""
    return next((d for d in (path, *path.parents) if any((d / m).exists() for m in RUN_MARKS)), None)


def refuse(out: Path, files) -> None:
    if _run_folder(out) is not None:
        raise Refused(f"{out} lies in a run's folder ({_run_folder(out)}): the trial writes nowhere near a run")
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise Refused(f"{out} exists and is not empty: give every arm a new folder")
    for f in files:
        if not f.is_file():
            raise Refused(f"{f}: no such version file")
    live = live_runs([d for d in map(_run_folder, files) if d])
    if live:
        raise Refused("something of this project is running on this machine; the trial would slow it down and measure "
                      "nothing:\n  " + "\n  ".join(live))


# ---------------------------------------------------------------------------------------------- the arm
def arm_options(a) -> dict:
    """The actor's options the switches name (Actor.check_options judges them)."""
    out = {}
    if a.no_inference:
        out["inference"] = False
    if a.no_vector:
        out["vector"] = False
    for k in ("cpu_inputs", "one_copy", "one_read"):
        if getattr(a, f"no_{k}"):
            out[k] = False
    if a.past_device:
        out["past_device"] = a.past_device
    for k in ("hold_rows", "hold_ms", "min_rows", "min_ms"):
        if getattr(a, k):
            out[k] = getattr(a, k)
    return out


def learner_arm(text: str | None) -> dict:
    """"k=on,k=off" -> {k: bool} (selfplay.learner.check_learner_options judges the names)."""
    from vespasian.selfplay.learner import check_learner_options

    out = {}
    for part in filter(None, (text or "").split(",")):
        k, _, v = part.partition("=")
        if v not in ("on", "off") or k in out:
            raise Refused(f"--learner takes name=on or name=off, each name once, separated by commas; got {part!r}")
        out[k] = v == "on"
    try:
        return check_learner_options(out)
    except ValueError as e:
        raise Refused(str(e)) from None


def trainer_settings(a) -> dict:
    """The final configuration's trainer settings with the arm's; --smoke: the tiny model on the CPU, small batches."""
    from vespasian.league import model_api
    from vespasian.ops import run

    o = run.trainer_options(json.loads(CONFIG.read_text())["config"])
    o.update(actor_device=a.actor_device, actor_options=arm_options(a))
    if a.learner:
        o["learner_options"] = learner_arm(a.learner)
    if a.smoke:
        o.update(model_config=model_api.tiny_config(), device="cpu", pool="top25", max_in_flight=16,
                 ppo=dataclasses.replace(o["ppo"], batch_size=256))
    elif o["device"] != model_api.play_device():
        raise Refused(f"the final configuration trains on {o['device']!r}, which this machine does not have (--smoke "
                      f"tests the tool on the CPU)")
    return o


def _seconds(t: str) -> float:
    """ps's CPU time ([[days-]hours:]minutes:seconds[.hundredths]) in seconds."""
    days, _, rest = t.rpartition("-")
    s = 0.0
    for part in rest.split(":"):
        s = 60 * s + float(part)
    return s + 86400 * int(days or 0)


def _usage(pids) -> dict:
    """{pid: (CPU seconds, resident bytes)}"""
    pids = [str(p) for p in pids if p]
    if not pids:
        return {}
    out = subprocess.run(["ps", "-o", "pid=,time=,rss=", "-p", ",".join(pids)], capture_output=True, text=True).stdout
    return {int(p): (_seconds(t), 1024 * int(r)) for p, t, r in (x.split() for x in out.splitlines() if x.strip())}


def _thermal() -> str:
    from vespasian import envlog

    return envlog.THERMAL_NAMES.get(envlog.thermal_state_raw(), "unknown")


def _rest(seconds: float, say) -> dict:
    """Lets the Mac cool: `seconds` of rest, then at most as long again until it says "nominal"."""
    before, t0 = _thermal(), time.monotonic()
    if seconds > 0:
        say(f"resting {seconds:.0f} s (thermal state {before})")
        time.sleep(seconds)
        while _thermal() not in ("nominal", "unknown") and time.monotonic() - t0 < 2 * seconds:
            time.sleep(5)
    return {"before": before, "after": _thermal(), "rested_s": round(time.monotonic() - t0, 1)}


def _trial_class():
    from vespasian.league.trainer5 import Trainer5

    class TrialTrainer(Trainer5):
        """Trainer5 itself; `tick` is called at every turn of its training loop."""

        tick = None

        def _observe(self):
            got = super()._observe()
            if self.tick is not None:
                self.tick()
            return got

    return TrialTrainer


class Recorder:
    """One row per minute from the trainer's own counters."""

    def __init__(self, tr, out: Path, a, say, watch):
        self.tr, self.a, self.say, self.watch = tr, a, say, watch
        self.fh = open(out / "minutes.jsonl", "w", encoding="utf-8")
        self.metrics = tr.tdir / "metrics.jsonl"
        self.pos = 0
        self.rows: list = []
        self.t0 = time.monotonic()
        self.edges = self._edges(a.warmup_s, 60.0 * a.minutes, a.every_s)
        self.last = self._read()

    @staticmethod
    def _edges(warm: float, counted: float, every: float) -> list:
        """The times rows end at: every `every` seconds of the warm-up and of the counted time; each ends with a row of its
        own, half a step longer at most."""
        out = []
        for start, length in ((0.0, warm), (warm, counted)):
            if length > 0:
                whole = max(1, int(length / every + 0.5))
                out += [start + k * every for k in range(1, whole)] + [start + length]
        return out

    def _read(self) -> dict:
        tr, A, S = self.tr, self.tr.actor, self.tr.srv
        me, learner = os.getpid(), tr.learner.proc.pid
        use = _usage([me, learner, *S.worker_pids()])
        tot = S.totals()
        return {"t": time.monotonic(), "c": dict(A.c), "passes": {k: list(v) for k, v in A.passes.items()},
                "all": tot["decisions"], "updates": tr.updates, "skipped": tr.skipped, "wait": tr.learner_wait_s,
                "deaths": tot["deaths"], "discarded": tr.discarded, "games": tr.games, "main_cpu": time.process_time(),
                "learner_cpu": use.get(learner, (0.0, 0))[0], "bridge_batches": len(S.batch_sizes),
                "workers_cpu": {p: c for p, (c, _) in use.items() if p not in (me, learner)},
                "memory": sum(r for _, r in use.values())}

    def _updates(self) -> list:
        """The learner's metrics rows since the last look."""
        if not self.metrics.exists():
            return []
        with open(self.metrics, "rb") as fh:
            fh.seek(self.pos)
            data = fh.read()
        data = data[:data.rfind(b"\n") + 1]
        self.pos += len(data)
        return [json.loads(x) for x in data.splitlines() if x.strip()]

    def tick(self) -> None:
        if time.monotonic() - self.t0 < self.edges[0]:
            return
        self.row(counted=self.edges.pop(0) > self.a.warmup_s)
        if not self.edges:
            raise _TimeUp
        self.watch()

    def row(self, counted: bool) -> None:
        import torch

        old, new, ups = self.last, self._read(), self._updates()
        self.last = new
        dt = new["t"] - old["t"]
        c = {k: new["c"][k] - old["c"][k] for k in new["c"]}
        passes = {k: [v[i] - old["passes"].get(k, (0, 0))[i] for i in (0, 1)] for k, v in new["passes"].items()}
        workers = sum(v - old["workers_cpu"].get(p, 0.0) for p, v in new["workers_cpu"].items())
        r = {"at_s": round(new["t"] - self.t0, 1), "counted": counted, "seconds": round(dt, 3),
             "decisions": c["decisions"], "decisions_forced_too": new["all"] - old["all"], "games": new["games"] - old["games"],
             "updates": new["updates"] - old["updates"], "update_s": [u["update_s"] for u in ups],
             "learner_wait_s": round(new["wait"] - old["wait"], 3), "passes": passes, "infer_s": round(c["infer_s"], 3),
             "encode_s": round(c["encode_s"], 3), "gpu_copies": c["gpu_copies"], "gpu_waits": c["gpu_waits"],
             "update_at": [u["wall_s"] for u in ups], "bridge_batches": new["bridge_batches"] - old["bridge_batches"],
             "held": c["held"], "released_full": c["released_full"], "released_late": c["released_late"],
             "cpu_main_s": round(new["main_cpu"] - old["main_cpu"], 2),
             "cpu_learner_s": round(new["learner_cpu"] - old["learner_cpu"], 2), "cpu_workers_s": round(workers, 2),
             "thermal": _thermal(), "memory_gb": round(new["memory"] / GB, 3),
             "gpu_memory_gb": round(torch.mps.driver_allocated_memory() / GB, 3)
             if torch.backends.mps.is_available() else None,
             "rows_nonfinite": c["rows_nonfinite"], "encode_errors": c["encode_errors"],
             "updates_skipped": new["skipped"] - old["skipped"], "worker_deaths": new["deaths"] - old["deaths"],
             "games_discarded": new["discarded"] - old["discarded"], "kl": [u["approx_kl"] for u in ups]}
        self.rows.append(r)
        self.fh.write(json.dumps(r) + "\n")
        self.fh.flush()
        self.say(f"{r['at_s']:7.0f} s{'' if r['counted'] else ' (warm-up)'}: {r['decisions'] / dt:6.1f} decisions/s, "
                 f"{r['updates']} updates, waited {r['learner_wait_s']:.1f} s for the learner, {r['thermal']}")

    def close(self) -> None:
        self.fh.close()


def summarise(rows: list, settings: dict, *, complete: bool, error: str | None = None) -> dict:
    """The counted rows as one record."""
    rows = [r for r in rows if r["counted"]]
    s = {"arm": settings["arm"], "complete": bool(complete), "error": error, "settings": settings, "rows": len(rows)}
    if not rows:
        return s
    tot = lambda k: sum(r[k] for r in rows)                                              # noqa: E731
    secs, dec, wait = tot("seconds"), tot("decisions"), tot("learner_wait_s")
    per = [r["decisions"] / max(1e-9, r["seconds"] - r["learner_wait_s"]) for r in rows]
    kinds = {}
    for name, mine in (("learner", lambda k: k == "learner"), ("past", lambda k: k != "learner")):
        n = [sum(v[i] for r in rows for k, v in r["passes"].items() if mine(k)) for i in (0, 1)]
        kinds[name] = {"forwards": n[0], "rows": n[1], "rows_per_forward": n[1] / n[0] if n[0] else None}
    upd, at = [x for r in rows for x in r["update_s"]], [x for r in rows for x in r.get("update_at", ())]
    order = ("nominal", "fair", "serious", "critical")
    seen = [r["thermal"] for r in rows if r["thermal"] in order]
    s.update({
        "seconds": secs, "decisions": dec, "decisions_per_s": dec / secs,
        # what the game side does while the learner is not holding it back
        "decisions_per_s_while_playing": dec / max(1e-9, secs - wait),
        "per_row_while_playing": {"min": min(per), "max": max(per), "sd": statistics.pstdev(per)},
        "learner_wait_share": wait / secs, "updates": tot("updates"),
        "update_s": statistics.mean(upd) if upd else None,
        # from the end of one update to the end of the next
        "wall_s_per_update": (at[-1] - at[0]) / (len(at) - 1) if len(at) > 1 else None,
        "learner_busy_share": min(1.0, sum(upd) / secs), "passes": kinds,
        "infer_us_per_decision": 1e6 * tot("infer_s") / max(1, dec),
        "encode_us_per_decision": 1e6 * tot("encode_s") / max(1, dec),
        "gpu_waits_per_pump": tot("gpu_waits") / max(1, tot("bridge_batches")),
        "held": tot("held"), "released_full": tot("released_full"), "released_late": tot("released_late"),
        "cores_main": tot("cpu_main_s") / secs, "cores_learner": tot("cpu_learner_s") / secs,
        "cores_workers": tot("cpu_workers_s") / secs, "memory_gb_max": max(r["memory_gb"] for r in rows),
        "thermal_worst": max(seen, key=order.index) if seen else "unknown",
        "bad": {k: tot(k) for k in ("rows_nonfinite", "encode_errors", "updates_skipped", "worker_deaths",
                                    "games_discarded")}})
    return s


def run(a, say=lambda m: print(m, flush=True)) -> dict:
    """One arm -> its summary (also DIR/summary.json)."""
    from vespasian.league import model_api, versions
    from vespasian.model5 import frames, net
    from vespasian.ops import runcfg
    from vespasian.ops.procs import atomic_json
    from vespasian.selfplay.actor import check_options, option_defaults
    from vespasian.selfplay.learner import learner_options

    out = Path(a.out).resolve()
    files = [Path(f).resolve() for f in ([a.weights] if a.weights else []) + list(a.past)]
    try:
        opts = trainer_settings(a)
        check_options(opts["actor_options"])
    except ValueError as e:
        raise Refused(str(e)) from None
    refuse(out, files)
    if not a.weights and not a.smoke:
        raise Refused("--weights is needed: untrained weights play other games than the run does")
    start = versions.load_version(files[0]) if a.weights else None
    past = {}
    for f in files[1 if a.weights else 0:]:
        meta = versions.read_meta(f)
        versions.check_meta(meta, f.name)
        if meta["version"] in past:
            raise Refused(f"{f} and {past[meta['version']]} are both version {meta['version']}")
        past[meta["version"]] = f
    for m in ([start[1]] if start else []) + [versions.read_meta(f) for f in past.values()]:
        if m["model_config"] != opts["model_config"]:
            raise Refused(f"version {m['version']} is a {m['model_config']} model, the trial's is {opts['model_config']}")

    def watch():
        live = live_runs([d for d in map(_run_folder, files) if d])
        if live:
            raise Refused("stopped: a run of this project started meanwhile:\n  " + "\n  ".join(live))

    out.mkdir(parents=True, exist_ok=True)
    was = net.KEEP_TABLES, net.PACK_SMALL_GPU, net.MERGE_INPUTS, net.LEAN_PLAY, model_api.facts_option
    was_frames, was_event = (frames.FROM_BLOCKS, frames.FAST_END), os.environ.get(EVENT_ENV)
    net.KEEP_TABLES, net.PACK_SMALL_GPU = not a.no_keep_tables, bool(a.pack_small)
    frames.FROM_BLOCKS, frames.FAST_END = not a.no_from_blocks, not a.no_fast_end
    # (the learner's process has its own copy of these two: --learner merge_inputs=off)
    net.MERGE_INPUTS, net.LEAN_PLAY = not a.no_merge_inputs, not a.no_lean_play
    if a.event_shortcut:
        os.environ[EVENT_ENV] = a.event_shortcut            # (Trainer5's bridge reads it when it starts)
    model_api.facts_option = lambda: {"mode": a.facts}
    tr = rec = None
    settings = {
        "arm": a.name or out.name, "smoke": bool(a.smoke), "minutes": a.minutes, "warmup_s": a.warmup_s,
        "facts": a.facts, "seed": a.seed, "weights": str(files[0]) if a.weights else None,
        "past": {str(v): str(f) for v, f in past.items()}, "device": opts["device"],
        "actor": {"device": a.actor_device or opts["device"], **option_defaults(), **opts["actor_options"],
                  "keep_tables": net.KEEP_TABLES, "pack_small": net.PACK_SMALL_GPU,
                  "from_blocks": frames.FROM_BLOCKS, "fast_end": frames.FAST_END, "merge_inputs": net.MERGE_INPUTS,
                  "lean_play": net.LEAN_PLAY},
        "learner": {**learner_options(), **opts.get("learner_options", {})},
        "max_in_flight": opts["max_in_flight"], "ppo": dataclasses.asdict(opts["ppo"]),
        "model_config": opts["model_config"], "pool": opts["pool"] or "full", "builds": runcfg.live_builds(ROOT),
        "software": versions._software(), "machine": platform.platform()}
    error, complete = None, False
    try:
        settings["rest"] = _rest(a.wait_cool, say)
        watch()
        atomic_json(out / "settings.json", settings)
        tr = _trial_class()(out / "run", a.seed, **opts)
        if start:
            adam = versions.load_optimizer_state(files[0])
            settings["optimiser_state"] = adam is not None
            tr.load(start[0].state_dict(), adam)
        for v, f in past.items():
            tr.add_opponent(v, f)
        tr.resume()
        live = tr.live_settings()
        settings["live"] = {k: live[k] for k in ("workers", "learner", "actor", "event_shortcut")}
        settings["event_shortcut"] = live["event_shortcut"]
        atomic_json(out / "settings.json", settings)
        rec = Recorder(tr, out, a, say, watch)
        tr.tick = rec.tick
        try:
            tr.train_updates(10 ** 9)
        except _TimeUp:
            complete = True
    except BaseException as e:
        error = f"{type(e).__name__}: {e}"
        raise
    finally:
        try:
            if tr is not None:
                tr.tick = None
                tr.close()
        finally:
            net.KEEP_TABLES, net.PACK_SMALL_GPU, net.MERGE_INPUTS, net.LEAN_PLAY, model_api.facts_option = was
            if was_event is None:
                os.environ.pop(EVENT_ENV, None)
            else:
                os.environ[EVENT_ENV] = was_event
            frames.FROM_BLOCKS, frames.FAST_END = was_frames
            if rec is not None:
                rec.close()
            s = summarise(rec.rows if rec is not None else [], settings, complete=complete, error=error)
            atomic_json(out / "summary.json", s)
    return s


# ---------------------------------------------------------------------------------------------- the arms side by side
def _get(s: dict, path: str):
    for k in path.split("."):
        s = s.get(k) if isinstance(s, dict) else None
    return s


LINES = (("decisions/s", "decisions_per_s", 1), ("  while playing", "decisions_per_s_while_playing", 1),
         ("  its spread by minute", "per_row_while_playing.sd", 1), ("waiting for learner %", "learner_wait_share", -1),
         ("updates", "updates", 0), ("seconds per update", "wall_s_per_update", 1),
         ("learner's own s/update", "update_s", 1), ("learner busy %", "learner_busy_share", -1),
         ("rows/forward, learner", "passes.learner.rows_per_forward", 1),
         ("rows/forward, past", "passes.past.rows_per_forward", 1), ("forwards, learner", "passes.learner.forwards", 0),
         ("forwards, past", "passes.past.forwards", 0), ("chooser us/decision", "infer_us_per_decision", 0),
         ("GPU waits per answer", "gpu_waits_per_pump", 1), ("decoding us/decision", "encode_us_per_decision", 0), ("rows held (passes)", "held", 0),
         ("cores, main", "cores_main", 2), ("cores, workers", "cores_workers", 2), ("cores, learner", "cores_learner", 2),
         ("memory GB, most", "memory_gb_max", 1), ("heat, worst", "thermal_worst", None))


def compare(dirs) -> str:
    """One screen: a column per arm, in the order given."""
    S = []
    for d in dirs:
        p = Path(d) / "summary.json"
        if not p.is_file():
            raise Refused(f"{p}: no such summary (did the arm finish?)")
        S.append(json.loads(p.read_text()))
    w = 12
    line = lambda name, cells: f"{name:<24}" + "".join(f"{str(c)[:w - 1]:>{w}}" for c in cells)   # noqa: E731
    out = [line("", [s["arm"] for s in S])]
    for name, path, digits in LINES:
        cells = []
        for s in S:
            v = _get(s, path)
            cells.append("-" if v is None else v if digits is None else f"{100 * v:.0f}" if digits < 0
                         else f"{v:.{digits}f}")
        out.append(line(name, cells))
        if path in ("decisions_per_s", "decisions_per_s_while_playing"):
            first = _get(S[0], path)
            out.append(line("    against the first", ["-" if not first or _get(s, path) is None else
                                                     f"{100 * (_get(s, path) / first - 1):+.1f}%" for s in S]))
    out.append(line("things gone wrong", [sum(s["bad"].values()) if "bad" in s else "-" for s in S]))
    for s in S:
        if not s["complete"]:
            out.append(f"! {s['arm']} did not run to its end: {s['error']}")
        if s["settings"]["smoke"]:
            out.append(f"! {s['arm']} is a smoke run: it measures nothing")
        for k, v in s.get("bad", {}).items():
            if v:
                out.append(f"! {s['arm']}: {k} {v}")
    same = ("facts", "optimiser_state", "seed", "weights", "past", "minutes", "builds", "max_in_flight", "ppo", "model_config")
    for s in S[1:]:
        diff = [k for k in same if s["settings"].get(k) != S[0]["settings"].get(k)]
        if diff:
            out.append(f"! {s['arm']} is not comparable with {S[0]['arm']}: {', '.join(diff)} differ")
    for s in S[1:]:
        mine, first = (x["settings"].get("learner") or {} for x in (s, S[0]))
        if mine != first:
            out.append(f"{s['arm']}'s learner: " + ", ".join(f"{k} {'on' if v else 'off'}" for k, v in mine.items()
                                                             if v != first.get(k)))
    for s in S[1:]:
        mine, first = ({**(x["settings"].get("actor") or {}), "event_shortcut": x["settings"].get("event_shortcut")}
                       for x in (s, S[0]))
        if mine != first:
            say = lambda v: "on" if v is True else "off" if v is False or v is None else v                # noqa: E731
            out.append(f"{s['arm']}'s chooser: " + ", ".join(f"{k} {say(v)}" for k, v in mine.items() if v != first.get(k)))
    a, b = (_get(x, "decisions_per_s_while_playing") for x in (S[0], S[-1]))
    if len(S) > 1 and a and b and all(S[0]["settings"].get(k) == S[-1]["settings"].get(k) for k in ("actor", "learner", "event_shortcut")):
        out.append(f"The first and the last arm are the same chooser and differ by {100 * (b / a - 1):+.1f}%: a "
                   f"difference no larger than that says nothing.")
    return "\n".join(out)


# ---------------------------------------------------------------------------------------------- command line
def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="python -m vespasian.bench.chooser_trial",
                                 description="A timed trial of the move chooser on the real system.")
    sub = ap.add_subparsers(dest="what", required=True)
    r = sub.add_parser("run", help="one arm")
    r.add_argument("--out", required=True, help="a new folder for this arm")
    r.add_argument("--name", help="the arm's name in the comparison (default: the folder's)")
    r.add_argument("--weights", help="the version file the learner starts from")
    r.add_argument("--past", nargs="+", default=[], help="version files to play against (at most 4 loaded at a time)")
    r.add_argument("--minutes", type=float)
    r.add_argument("--warmup-s", type=float)
    r.add_argument("--wait-cool", type=float, help="seconds of rest before the start")
    r.add_argument("--facts", choices=("verify", "production"), default="verify")
    r.add_argument("--seed", type=int, default=SEED)
    r.add_argument("--no-keep-tables", action="store_true")
    r.add_argument("--no-inference", action="store_true")
    r.add_argument("--no-vector", action="store_true")
    r.add_argument("--no-from-blocks", action="store_true")
    r.add_argument("--no-fast-end", action="store_true")
    r.add_argument("--no-merge-inputs", action="store_true")
    r.add_argument("--no-lean-play", action="store_true")
    r.add_argument("--no-cpu-inputs", action="store_true")
    r.add_argument("--no-one-copy", action="store_true")
    r.add_argument("--no-one-read", action="store_true")
    r.add_argument("--event-shortcut", choices=("on", "off", "check"))
    r.add_argument("--past-device", choices=("cpu",))
    r.add_argument("--pack-small", action="store_true")
    r.add_argument("--actor-device", choices=("cpu", "mps"))
    r.add_argument("--hold-rows", type=int, default=0)
    r.add_argument("--hold-ms", type=float, default=0.0)
    r.add_argument("--min-rows", type=int, default=0)
    r.add_argument("--min-ms", type=float, default=0.0)
    r.add_argument("--learner", help="the learner's speed switches: name=on or name=off, separated by commas")
    r.add_argument("--smoke", action="store_true", help="the tiny model on the CPU, short: tests the tool")
    c = sub.add_parser("compare", help="arms side by side")
    c.add_argument("dirs", nargs="+")
    return ap


def main(argv=None) -> int:
    a = parser().parse_args(argv)
    try:
        if a.what == "compare":
            print(compare(a.dirs))
            return 0
        real, smoke = (15.0, 180.0, 300.0, 60.0), (0.2, 4.0, 0.0, 4.0)
        for k, v in zip(("minutes", "warmup_s", "wait_cool", "every_s"), smoke if a.smoke else real):
            if getattr(a, k, None) is None:
                setattr(a, k, v)
        if a.minutes <= 0 or a.warmup_s < 0 or a.wait_cool < 0:
            raise Refused("--minutes must be above 0, --warmup-s and --wait-cool 0 or more")
        run(a)
        print(compare([a.out]))
        return 0
    except Refused as e:
        print(f"refused: {e}", file=sys.stderr)
        return EXIT_REFUSED


if __name__ == "__main__":
    raise SystemExit(main())
