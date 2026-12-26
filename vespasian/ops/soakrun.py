"""Phase 9: the soak driver (docs/verification/phase-9-design.md). It starts the run under the supervisor, samples
the machine every `every_s` seconds, makes 9.6's two planned kills, stops the run at the soak's end and plays 9.8's
final evaluation. The analysis of what it writes is vespasian/ops/soak.py.

    sample(run_dir, *, t0, now=time.time, ...) -> one samples.jsonl row (soak.py's docstring has its fields)
    KillPlan(soak_s, trainer_kill_at_s, kinds, need_saved=True).due(kind, elapsed_s, hb, roles, saved_exists) -> bool
    recovered(kill, hb, roles) -> bool        a Node worker: a new worker in roles and progress past the kill's, in the
                                              same session; the trainer: a new session whose progress moved past its
                                              first heartbeat
    run_soak(out_dir, cfg, *, soak_s, every_s, trainer_kill_at_s, seed, save_dir, kinds, final_pairs, final=True,
             record_pid=None, progress=None) -> summary
        out_dir/run/ is the run folder (run-config.json = cfg); out_dir/samples.jsonl, kills.jsonl, summary.json and
        final-eval.json are the watcher's. Kills go only to processes descending from the supervisor this call started
        (procs.kill_descendant); the supervisor is stopped with SIGTERM (it stops its run's process group).
    final_eval(run_dir, cfg, *, pairs, max_in_flight) -> {"games", "score", "rate", "opponent", "sampling",
        "schedule", "checkpoint_seq", "step"}: the newest rolling checkpoint's learner weights against the random bot,
        trimmed sampling, on the "final" schedule (index 0) of the run seed.
"""
from __future__ import annotations

import json
import os
import random
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

from vespasian.ops import procs

ROOT = Path(__file__).resolve().parents[2]
PY = sys.executable
FRESH_S = 30.0               # a heartbeat older than this (or from a dead pid) is stale: the run is down
POLL_S = 1.0                 # how often the watcher looks for a due kill or a recovery between samples
STOP_GRACE_S = 180.0


# ---------------------------------------------------------------------------------------------- sampling
def _sh(cmd: list) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def rss_by_pid(pids) -> dict:
    pids = sorted({int(p) for p in pids})
    if not pids:
        return {}
    out = {}
    for line in _sh(["ps", "-o", "pid=,rss=", "-p", ",".join(map(str, pids))]).splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            out[int(parts[0])] = int(parts[1]) * 1024
    return out


_UNITS = {"K": 2**10, "M": 2**20, "G": 2**30}


def parse_swapusage(text: str) -> int | None:
    """`sysctl -n vm.swapusage`: "total = 2048.00M  used = 1234.50M  free = 813.50M  (encrypted)" -> used bytes."""
    m = re.search(r"used\s*=\s*([\d.]+)([KMG])", text or "")
    return int(float(m.group(1)) * _UNITS[m.group(2)]) if m else None


def parse_speed_limit(pmset_therm: str) -> int | None:
    m = re.search(r"CPU_Speed_Limit\s*=\s*(\d+)", pmset_therm or "")
    return int(m.group(1)) if m else None


def pressure_level() -> str | None:
    from vespasian.ops.soak import PRESSURE

    v = _sh(["sysctl", "-n", "kern.memorystatus_vm_pressure_level"]).strip()
    return PRESSURE.get(int(v), f"level-{v}") if v.isdigit() else None


def folder_bytes(d) -> int:
    total = 0
    for dirpath, _, files in os.walk(d):
        for f in files:
            try:
                total += os.lstat(os.path.join(dirpath, f)).st_size
            except OSError:
                pass
    return total


def _hb(run_dir: Path, now: float) -> dict | None:
    hb = procs.read_heartbeat(run_dir / "heartbeat.json")
    if not hb:
        return None
    hb = dict(hb)
    hb["fresh"] = bool(now - float(hb.get("time") or 0) <= FRESH_S and procs.alive(hb.get("pid")))
    return hb


def _roles(run_dir: Path) -> dict:
    try:
        d = json.loads((run_dir / "roles.json").read_text())
    except (OSError, ValueError):
        return {}
    return {k: [int(p) for p in v] for k, v in d.items() if k != "time" and isinstance(v, list)}


def sample(run_dir, *, t0: float, now=time.time, env=None, swap=None, pressure=None, rss=None) -> dict:
    from vespasian import envlog

    rd = Path(run_dir)
    t = float(now())
    hb = _hb(rd, t)
    roles = _roles(rd)
    pid_role = {}
    for role, pids in roles.items():
        for p in pids:
            pid_role.setdefault(int(p), role)
    sizes = (rss or rss_by_pid)(list(pid_role))
    procs_ = {str(p): {"role": pid_role[p], "rss": b} for p, b in sizes.items()}
    snap = (env or envlog.snapshot)()
    return {"t": t, "elapsed_s": round(t - t0, 3), "hb": hb, "procs": procs_,
            "memory_bytes": int(sum(x["rss"] for x in procs_.values())),
            "swap_used_bytes": (swap or (lambda: parse_swapusage(_sh(["sysctl", "-n", "vm.swapusage"]))))(),
            "pressure": (pressure or pressure_level)(),
            "thermal": {"state": snap.get("thermal_state"), "speed_limit": parse_speed_limit(snap.get("pmset_therm"))},
            "ac": snap.get("ac"), "run_bytes": folder_bytes(rd)}


# ---------------------------------------------------------------------------------------------- kills
def _progress(hb: dict | None) -> int:
    hb = hb or {}
    return int(hb.get("updates") or 0) + int(hb.get("eval_done") or 0)


class KillPlan:
    """When each planned kill of 9.6 is due (design note): the Node worker during the first gate check, after it has
    played a game (and after the saved copy exists, when one was asked for); the trainer at or after
    trainer_kill_at_s of soak time while the run is training. Each kill happens once."""

    def __init__(self, soak_s: float, trainer_kill_at_s: float, kinds=("node_worker", "trainer"),
                 need_saved: bool = True):
        self.soak_s, self.at, self.kinds, self.need_saved = float(soak_s), float(trainer_kill_at_s), tuple(kinds), \
            bool(need_saved)
        self.done: set = set()

    def due(self, kind: str, *, elapsed_s: float, hb: dict | None, roles: dict, saved_exists: bool) -> bool:
        if kind not in self.kinds or kind in self.done or not hb or not hb.get("fresh"):
            return False
        if kind == "node_worker":
            return (hb.get("phase") == "gate" and int(hb.get("eval_done") or 0) >= 1 and bool(roles.get("node_worker"))
                    and (saved_exists or not self.need_saved))
        if kind == "trainer":
            return elapsed_s >= self.at and hb.get("phase") == "train" and bool(roles.get("trainer"))
        return False


def recovered(kill: dict, hb: dict | None, roles: dict, first_after: dict) -> bool:
    """first_after: a dict the caller keeps per kill ({"hb": the new session's first heartbeat})."""
    if not hb or not hb.get("fresh"):
        return False
    if kill["kind"] == "node_worker":
        new = set(roles.get("node_worker") or []) - set(kill["workers_before"]) - {kill["pid"]}
        return bool(new) and hb.get("session") == kill["session_before"] and _progress(hb) > kill["progress_at_kill"]
    if hb.get("session") == kill["session_before"] or hb.get("phase") not in ("train", "gate"):
        return False
    f = first_after.get("hb")
    if f is None or f.get("session") != hb.get("session"):
        first_after["hb"] = hb
        return False
    return _progress(hb) > _progress(f)


def _append(path: Path, obj: dict) -> None:
    with open(path, "a") as fh:
        fh.write(json.dumps(obj, default=str) + "\n")
        fh.flush()


# ---------------------------------------------------------------------------------------------- the soak
READBACK_DIR = "worker-readback"


def supervisor_env(out_dir) -> dict:
    """The supervisor's environment: every Node worker of the run inherits VESPASIAN_READBACK_DIR through the bridge
    and writes its readback there (engine/src/readback.js, check 9.11)."""
    env = dict(os.environ)
    env["VESPASIAN_READBACK_DIR"] = str(Path(out_dir) / READBACK_DIR)
    return env


def write_readback(out_dir) -> list | None:
    """out/worker-readback.json: the workers' readback files merged per slot (soak.aggregate_readback)."""
    from vespasian.ops import soak

    out = Path(out_dir)
    agg = soak.aggregate_readback(out / READBACK_DIR)
    if agg is not None:
        (out / "worker-readback.json").write_text(json.dumps(agg, indent=1))
    return agg


def extension_decision(league: dict, *, checks_at_8h: int, until_version: int, max_checks: int) -> str | None:
    """Whether the soak's extension (orchestrator decision 2026-12-21) ends: "v3" once version `until_version` is in
    the league, "cap" once `max_checks` gate checks were finished after the 8-hour mark without it, None: go on."""
    if any(int(r.get("version", -1)) >= int(until_version) for r in league.get("records") or []):
        return "v3"
    if len(league.get("checks") or []) >= int(checks_at_8h) + int(max_checks):
        return "cap"
    return None


def _league(run_dir: Path) -> dict:
    try:
        return json.loads((Path(run_dir) / "league.json").read_text())
    except (OSError, ValueError):
        return {}


def mark_8h(out: Path, rd: Path) -> dict:
    """The run's state at the 8-hour mark, kept for the checks judged on the first 8 h: league.json as league-8h.json
    (9.7, 9.9) and the newest valid rolling checkpoint as at-8h/rolling (9.8's final evaluation)."""
    from vespasian.ops.ckpt import RollingStore

    lg = _league(rd)
    (out / "league-8h.json").write_text(json.dumps(lg))
    dst = out / "at-8h" / "rolling"
    shutil.rmtree(dst, ignore_errors=True)
    dst.mkdir(parents=True)
    seq = None
    for v in RollingStore(rd / "rolling").valid():
        pt = Path(v["path"])
        try:
            shutil.copy2(pt, dst / pt.name)
            shutil.copy2(pt.with_suffix(".json"), dst / pt.with_suffix(".json").name)
        except OSError:
            continue
        seq = int(pt.stem.split("-")[1])
        break
    return {"ran": False, "checks_at_8h": len(lg.get("checks") or []), "rolling_seq_at_8h": seq}


def run_soak(out_dir, cfg: dict, *, soak_s: float, every_s: float, trainer_kill_at_s: float, seed: int,
             save_dir=None, kinds=("node_worker", "trainer"), final_pairs: int = 500, final: bool = True,
             record_pid=None, progress=None, clock=time.time, extend_until_version: int | None = None,
             extend_max_checks: int = 2, extend_max_s: float | None = None) -> dict:
    """extend_until_version (6.8 at the real K; orchestrator decision 2026-12-21): at soak_s the run is not stopped;
    its state is kept (mark_8h) and it goes on until that version appears or extend_max_checks more gate checks are
    finished (or extend_max_s more seconds, default soak_s, pass: a stalled run). Kills happen inside soak_s only."""
    from vespasian.ops import runcfg

    out = Path(out_dir)
    rd = out / "run"
    rd.mkdir(parents=True, exist_ok=True)
    runcfg.write(rd / "run-config.json", cfg)
    for name in ("samples.jsonl", "kills.jsonl", "league-8h.json"):
        (out / name).unlink(missing_ok=True)
    shutil.rmtree(out / "at-8h", ignore_errors=True)
    run_args = ["--witness"] + (["--save-before-gate", str(save_dir)] if save_dir is not None else [])
    shutil.rmtree(out / READBACK_DIR, ignore_errors=True)
    sup = subprocess.Popen([PY, "-m", "vespasian.ops.supervisor", str(rd), "--", *run_args], cwd=ROOT,
                           env=supervisor_env(out), stdout=open(out / "supervisor.stdout.log", "w"),
                           stderr=open(out / "supervisor.stderr.log", "w"))
    if record_pid:
        record_pid(sup.pid, "phase-9 soak supervisor")
    t0 = float(clock())
    rng = random.Random(seed)
    plan = KillPlan(soak_s, trainer_kill_at_s, kinds, need_saved=save_dir is not None)
    pending: list = []
    kills: list = []
    next_sample = t0
    ended = None
    ended_at_8h = None
    ext = None
    ext_max = float(soak_s if extend_max_s is None else extend_max_s)
    say = progress or (lambda msg: None)
    try:
        while True:
            now = float(clock())
            el = now - t0
            if sup.poll() is not None:
                ended = f"run_exited_{sup.returncode}"
                if ext is not None:
                    ext["ended_because"] = ended
                break
            if el >= soak_s and ext is None:
                if extend_until_version is None:
                    ended = "stopped_by_watcher"
                    break
                ended_at_8h = "running"
                ext = mark_8h(out, rd)
                say(f"soak end ({el / 3600:.2f} h): the run goes on until V{extend_until_version} or "
                    f"{extend_max_checks} more gate checks (now {ext['checks_at_8h']})")
            if ext is not None:
                lg = _league(rd)
                why = extension_decision(lg, checks_at_8h=ext["checks_at_8h"], until_version=extend_until_version,
                                         max_checks=extend_max_checks)
                if why is None and el >= soak_s + ext_max:
                    why = "time"
                if why is None:
                    ext["ran"] = True
                else:
                    ext.update(ended_because=why, checks_added=len(lg.get("checks") or []) - ext["checks_at_8h"],
                               extension_s=round(el - soak_s, 3))
                    ended = "stopped_by_watcher"
                    say(f"extension ended ({why}) after {ext['checks_added']} more gate checks")
                    break
            hb = _hb(rd, now)
            roles = _roles(rd)
            if now >= next_sample:
                _append(out / "samples.jsonl", sample(rd, t0=t0, now=lambda: now))
                next_sample += every_s
                say(f"soak {el / 3600:.2f} h: phase {(hb or {}).get('phase')}, updates {(hb or {}).get('updates')}")
            saved_exists = save_dir is not None and (Path(save_dir) / "saved-copy.json").exists()
            for kind in (plan.kinds if el < soak_s else ()):
                if plan.due(kind, elapsed_s=el, hb=hb, roles=roles, saved_exists=saved_exists):
                    try:
                        k = _kill(kind, rd, sup, hb, roles, rng, now, t0)
                    except Exception as e:  # noqa: BLE001  a kill never ends the soak: recorded, judged failed
                        k = {"kind": kind, "t": now, "elapsed_s": round(el, 3), "pid": None, "ok": False,
                             "not_done": True, "error": f"not done: {type(e).__name__}: {e}"}
                    plan.done.add(kind)
                    if k.get("error"):
                        k["ok"] = False
                        kills.append(k)
                        _append(out / "kills.jsonl", k)
                    else:
                        pending.append((k, {}))
                    say(f"planned kill of the {kind} (pid {k.get('pid')}) at {el / 3600:.2f} h")
            for k, first in list(pending):
                if recovered(k, hb, roles, first):
                    k.update(ok=True, recovered_t=now, recovery_s=round(now - k["t"], 3), session_after=hb["session"])
                    pending.remove((k, first))
                    kills.append(k)
                    _append(out / "kills.jsonl", k)
                    say(f"the {k['kind']} kill recovered in {k['recovery_s']} s")
            time.sleep(POLL_S)
    finally:
        if sup.poll() is None:
            sup.send_signal(signal.SIGTERM)          # the supervisor stops its run's process group
            try:
                sup.wait(timeout=STOP_GRACE_S)
            except subprocess.TimeoutExpired:
                sup.kill()
                sup.wait()
        _append(out / "samples.jsonl", sample(rd, t0=t0, now=clock))
    for k, _ in pending:
        k.update(ok=False, error="no recovery before the soak ended")
        kills.append(k)
        _append(out / "kills.jsonl", k)
    write_readback(out)
    summary = {"ended": ended, "soak_s": soak_s, "every_s": every_s, "t0": t0, "t_end": float(clock()),
               "kills": [k["kind"] for k in kills], "supervisor_exit": sup.returncode, "seed": seed}
    if ext is not None:
        ext.setdefault("ended_because", ended)
        ext.setdefault("checks_added", len(_league(rd).get("checks") or []) - ext["checks_at_8h"])
        summary.update(ended_at_8h=ended_at_8h, extension=ext, until_version=extend_until_version,
                       extend_max_checks=extend_max_checks)
    if final:
        try:
            at8 = out / "at-8h" / "rolling"
            fe = final_eval(rd, cfg, pairs=final_pairs, rolling_dir=at8 if ext is not None else None)
        except Exception as e:  # noqa: BLE001  (9.8 then reads "final evaluation missing"; the error is kept)
            fe = None
            summary["final_eval_error"] = f"{type(e).__name__}: {e}"
        if fe is not None:
            (out / "final-eval.json").write_text(json.dumps(fe, indent=1, default=str))
    (out / "summary.json").write_text(json.dumps(summary, indent=1, default=str))
    return summary


KILL_TRIES = 5          # targets tried when the chosen one exited before the signal (short-lived Node workers)
KILL_RETRY_S = 0.2      # wait before reading roles.json again


def _kill(kind: str, rd: Path, sup, hb: dict, roles: dict, rng, now: float, t0: float, *, sleep=time.sleep) -> dict:
    """SIGKILL one process of `kind` that the soak's supervisor started. A target that exited between being chosen and
    being signalled (ProcessLookupError, or no longer alive) is replaced by another live one from a fresh roles.json,
    up to KILL_TRIES; with none left the kill is recorded as not done (ok False, not_done, error), never raised. A
    live process that is not the supervisor's descendant is never signalled and never retried."""
    k = {"kind": kind, "t": now, "elapsed_s": round(now - t0, 3), "pid": None, "session_before": hb.get("session"),
         "phase_at_kill": hb.get("phase"), "progress_at_kill": _progress(hb),
         "workers_before": sorted(roles.get("node_worker") or []), "ok": None}
    vanished: list = []
    for attempt in range(KILL_TRIES):
        if attempt:
            sleep(KILL_RETRY_S)
            roles = _roles(rd) or roles
        cands = sorted(p for p in (roles.get(kind) or []) if p not in vanished)
        if not cands:
            break
        target = rng.choice(cands) if kind == "node_worker" else cands[0]
        k["pid"] = target
        try:
            procs.kill_descendant(target, sup.pid, signal.SIGKILL)
        except ProcessLookupError:
            vanished.append(target)
            continue
        except procs.NotOurs as e:
            if not procs.alive(target):
                vanished.append(target)
                continue
            k.update(error=str(e), ok=False)
        break
    if vanished:
        k["vanished"] = vanished
    if "error" not in k and (k["pid"] is None or k["pid"] in vanished):
        k.update(ok=False, not_done=True, pid=None,
                 error=f"not done: every {kind} chosen ({vanished}) exited before the kill and no other was live")
    return k


# ---------------------------------------------------------------------------------------------- 9.8
def final_eval(run_dir, cfg: dict, *, pairs: int = 500, max_in_flight: int | None = None, rolling_dir=None) -> dict:
    """rolling_dir: the checkpoint folder to evaluate (the 8-hour copy when the soak was extended)."""
    from vespasian.league import gate, loop, play, schedule
    from vespasian.ops import run
    from vespasian.ops.ckpt import RollingStore

    rd = Path(run_dir)
    if (cfg.get("dev_run") or {}).get("trainer") == "scripted":
        return {"skipped": "a scripted development run has no model to evaluate", "games": 0, "score": 0.0,
                "opponent": "random", "sampling": "trimmed", "schedule": ["final", 0]}
    meta, payload = RollingStore(Path(rolling_dir) if rolling_dir is not None else rd / "rolling").latest()
    tr = payload["trainer"]
    model = loop._model_from(tr["weights"], run.model_config_of(cfg))
    sched = schedule.schedule(int(cfg["run_seed"]), "final", 0, pairs=int(pairs))
    out = play.play_games(model, "random", sched, sampling_a="trimmed", pool=run.pool_of(cfg), **run.evaluation_options(cfg),
                          max_in_flight=int(max_in_flight or run.max_in_flight_of(cfg)), log_dir=rd / "final-eval")
    s = gate.score(out["scores"])
    n = len(out["scores"])
    return {"games": n, "score": s, "rate": s / n if n else None, "opponent": "random", "sampling": "trimmed",
            "schedule": ["final", 0], "checkpoint_seq": meta.get("seq"), "step": int(tr.get("step") or 0),
            "one_pass_share": out.get("one_pass_share"), "seconds": out.get("seconds")}
