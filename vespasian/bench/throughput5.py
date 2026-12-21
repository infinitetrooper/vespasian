"""Checks 5.3 (end-to-end speed with the learner running) and 5.4 (closed sheets): the judging arithmetic and the
benchmark itself (docs/verification/phase-5.md).

    judge_5_3(samples, *, e0, duration_s) -> {"decisions_per_s", "peak_memory_gb", "growth", "window_s", "passed",
                                              "why", "mark"}
        samples: [{"t", "decisions", "rss_total_gb"}], one every minute over the measured window (memory: every process
        of the run, reading 10). decisions_per_s = the decisions over the whole window / the window's length.
        passed = window >= duration_s and decisions_per_s >= 214 (5.3a, user decision 2026-12-21) and every sample < 12 GB and growth < 5%, where
        growth = (last sample's memory / the memory of the sample 20 minutes before it) - 1 (the latest sample taken at
        or before last t - 20 minutes; the first sample when the window is shorter).
    judge_5_4(metrics, shapes) -> {"finite", "same_shapes", "updates", "passed", "bad_losses", "bad_shapes"}
        metrics: the learner's rows (metrics.jsonl); every key ending in "_loss" must be finite. shapes: one dict per
        batch {tensor name: shape of one position} (a leading batch dimension is allowed and ignored); each must equal
        the open-sheet schema's shape (vespasian/encoder/schema.json): closed sheets change values, never shapes.
    run(duration_s, workers, seed, out_dir, *, rules="open", dev=False, learner=True, model="full5",
        sample_every_s=60, warmup_s=0) -> report
        The real system: bridge (8 workers on the frozen TCP loopback unless a development run narrows it), the actor
        on the full model with Rust frames, the learner process training with 2 PPO passes on generated teams (full
        pool), training games only (80/20 snapshot mix). Every sample_every_s: the multi-option decisions that crossed
        the bridge, all decisions, and the memory of the whole process tree this run started (this process and its
        descendants: the learner and the workers; reading 10). The report holds the settings it ran with (workers,
        transport, operating point, PPO passes, caching), the judged 5.3 result (rules "open") or 5.4 result (rules
        "closed": every batch's shapes, recorded by the actor) and "formal": not dev (a development run is never formal;
        nor is a run on fewer than 8 workers).

What "decisions" counts: decide frames with more than one legal option that crossed the bridge (the decisions the
learner can train on), as 3.7 and 4.16 count them; every decision (forced ones too) is reported beside it.
"""
from __future__ import annotations

import json
import math
import os
import subprocess
import time
from pathlib import Path

from vespasian.config import FROZEN, OPERATING_POINT
from vespasian.verify.thresholds5 import THRESHOLDS

T = THRESHOLDS
GB = 1024 ** 3


# ------------------------------------------------------------------------------------------------- judging
def judge_5_3(samples, *, e0: float, duration_s: float) -> dict:
    th3a, th3b = T["5.3a"], T["5.3b"]
    mark = float(th3a["min_decisions_per_s"])          # e0 kept in the signature; unused since 2026-12-21
    why = []
    if len(samples) < 2:
        return {"decisions_per_s": None, "peak_memory_gb": None, "growth": None, "window_s": 0.0, "passed": False,
                "why": ["fewer than 2 samples"], "mark": mark}
    s = sorted(samples, key=lambda r: r["t"])
    first, last = s[0], s[-1]
    window = float(last["t"] - first["t"])
    dps = (last["decisions"] - first["decisions"]) / window if window > 0 else 0.0
    mem = [float(r["rss_total_gb"]) for r in s]
    peak = max(mem)
    ref_t = last["t"] - th3b["growth_window_s"]
    before = [r for r in s if r["t"] <= ref_t + 1e-6]
    ref = before[-1] if before else first
    growth = float(last["rss_total_gb"]) / float(ref["rss_total_gb"]) - 1 if ref["rss_total_gb"] else math.inf
    if window + 1e-6 < duration_s:
        why.append(f"window {window:.0f} s < {duration_s:.0f} s")
    if not dps >= mark:
        why.append(f"{dps:.1f} decisions/s < {mark:.2f} (5.3a)")
    if not all(m < th3b["max_memory_gb"] for m in mem):
        why.append(f"memory {peak:.2f} GB reached the {th3b['max_memory_gb']} GB mark")
    if not growth < th3b["max_growth"]:
        why.append(f"memory grew {100 * growth:.2f}% over the last {th3b['growth_window_s'] / 60:.0f} minutes")
    return {"decisions_per_s": dps, "peak_memory_gb": peak, "growth": growth, "growth_from_t": ref["t"],
            "window_s": window, "passed": not why, "why": why, "mark": mark, "samples": len(s)}


def _shape_ok(got, want) -> bool:
    got, want = tuple(int(x) for x in got), tuple(int(x) for x in want)
    return got == want or (len(got) == len(want) + 1 and got[1:] == want)


def judge_5_4(metrics, shapes) -> dict:
    from vespasian.encoder import schema

    tensors = schema.load()["tensors"]
    bad_losses = []
    for r in metrics:
        for k, v in r.items():
            if k.endswith("_loss") and not (isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)):
                bad_losses.append({"update": r.get("update"), "key": k, "value": repr(v)})
    bad_shapes = []
    for i, b in enumerate(shapes):
        for name, shp in b.items():
            if name not in tensors:
                bad_shapes.append({"batch": i, "tensor": name, "shape": list(shp), "want": None})
            elif not _shape_ok(shp, tensors[name]["shape"]):
                bad_shapes.append({"batch": i, "tensor": name, "shape": list(shp), "want": tensors[name]["shape"]})
    finite = not bad_losses
    same = bool(shapes) and not bad_shapes
    n = len(metrics)
    return {"finite": finite, "same_shapes": same, "updates": n, "batches_checked": len(shapes),
            "bad_losses": bad_losses[:20], "bad_shapes": bad_shapes[:20],
            "passed": bool(finite and same and n >= 1)}


# ------------------------------------------------------------------------------------------------- memory
def tree_rss_gb(root_pid: int | None = None) -> tuple[float, int]:
    """The resident memory of a process and all its descendants (reading 10), in GB, and how many processes.
    Reads `ps` once; looks only at the tree this run started."""
    root = int(root_pid or os.getpid())
    out = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,rss="], capture_output=True, text=True, timeout=20).stdout
    kids: dict[int, list[int]] = {}
    rss: dict[int, int] = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) != 3:
            continue
        pid, ppid, kb = (int(x) for x in parts)
        kids.setdefault(ppid, []).append(pid)
        rss[pid] = kb
    todo, seen = [root], set()
    while todo:
        p = todo.pop()
        if p in seen:
            continue
        seen.add(p)
        todo.extend(kids.get(p, []))
    return sum(rss.get(p, 0) for p in seen) * 1024 / GB, len(seen)


# ------------------------------------------------------------------------------------------------- the run
class ShapeTap:
    """Wraps the actor's model call to record the shapes of the arrays of up to `keep` batches (5.4)."""

    def __init__(self, keep: int = 64):
        self.keep = keep
        self.shapes: list[dict] = []

    def record(self, positions) -> None:
        if len(self.shapes) >= self.keep:
            return
        for p in positions[:1]:
            arr = p if isinstance(p, dict) else getattr(p, "__dict__", {})
            got = {k: tuple(v.shape) for k, v in arr.items() if hasattr(v, "shape") and k in _schema_names()}
            if got:
                self.shapes.append(got)


_NAMES = None


def _schema_names():
    global _NAMES
    if _NAMES is None:
        from vespasian.encoder import schema
        _NAMES = set(schema.load()["tensors"])
    return _NAMES


def run(duration_s: float, workers: int, seed: int, out_dir, *, rules: str = "open", dev: bool = False,
        learner: bool = True, model: str = "full5", sample_every_s: float = 60.0, warmup_s: float = 0.0) -> dict:
    from vespasian.selfplay import run5

    if rules not in ("open", "closed"):
        raise ValueError(f"rules must be 'open' or 'closed', got {rules!r}")
    if model != "full5":
        raise ValueError("5.3/5.4 run the full model")
    if not learner:
        raise ValueError("5.3/5.4 run with the learner (the point of the check)")
    workers = int(workers)
    if not 1 <= workers <= FROZEN["workers"]:
        raise ValueError(f"workers must be 1..{FROZEN['workers']}, got {workers}")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    formal = (not dev) and workers == FROZEN["workers"]
    cfg5 = run5.run_config5({}, seed, pool="full", dev=not formal)
    profile = "formal" if formal else "dev"
    P = dict(run5.PROFILES5[profile], workers=workers)
    R = run5._Run5(out, cfg5, seed, profile, pool_list=None, held_out=None)
    R.P = P
    if not formal:
        R.bs = int(P["batch_size"] or cfg5["menu"]["batch_size"])
    tap = ShapeTap()
    samples: list[dict] = []
    error = None
    t_start = time.time()
    try:
        R.start()
        run5._start_snapshots(R, out, seed)   # the real 80/20 mix: snapshots every 15 minutes of training
        R.train_prog = run5.Train5("selfplay", R.train_teams, seed, cfg5["menu"]["gae_lambda"], R.ring,
                                   run5.SNAPSHOT_SHARE, R.snapshots, wait=R.wait_for_ring)
        R.train_prog.rules = rules
        _wrap_actor(R.actor, tap)
        tp = R.train_prog
        tp.active, tp.collect = True, True
        R.actor.program = tp
        R.learner.resume()
        R.learner.clock_run()
        t_end_warm = time.monotonic() + warmup_s
        while time.monotonic() < t_end_warm:
            R._maybe_snapshot(R.learner.training_s())
            R.step(backpressure=True)
        t0 = time.monotonic()
        sfh = open(out / "samples.jsonl", "w")

        def sample():
            tot = R.srv.totals()
            gb, nproc = tree_rss_gb()
            rec = {"t": time.monotonic() - t0, "decisions": tot["bridged"], "all_decisions": tot["decisions"],
                   "games": tot["games_finished"], "deaths": tot["deaths"], "rss_total_gb": gb, "processes": nproc,
                   "updates": len(R.metrics()), "at": time.time()}
            samples.append(rec)
            sfh.write(json.dumps(rec) + "\n")
            sfh.flush()

        sample()
        nxt = t0 + sample_every_s
        end = t0 + duration_s
        while time.monotonic() < end:
            R._maybe_snapshot(R.learner.training_s())
            R.step(backpressure=True)
            if time.monotonic() >= nxt and nxt < end - 1e-6:
                sample()
                nxt += sample_every_s
        sample()
        sfh.close()
        tp.active = False
        R.learner.pause()
        R.learner.clock_stop()
    except Exception:  # noqa: BLE001
        import traceback
        error = traceback.format_exc()
    finally:
        R.close()
    metrics = R.metrics()
    rep = {"rules": rules, "formal": formal, "dev": bool(dev), "workers": workers, "frozen_workers": FROZEN["workers"],
           "transport": FROZEN["transport"], "operating_point": dict(OPERATING_POINT),
           "ppo_passes": FROZEN["ppo_passes"], "caching": cfg5["caching"], "model": model, "seed": int(seed),
           "duration_s": duration_s, "warmup_s": warmup_s, "params": getattr(R, "params", None),
           "updates": len(metrics), "samples": samples, "started": t_start, "finished": time.time(),
           "error": error, "settings": cfg5["frozen"], "batch_size": R.bs, "env_records": len(R.env.records) if R.env
           else 0}
    if samples and len(samples) >= 2:
        w = samples[-1]["t"] - samples[0]["t"]
        rep["all_decisions_per_s"] = (samples[-1]["all_decisions"] - samples[0]["all_decisions"]) / w if w else None
    if rules == "open":
        rep["judge_5_3"] = judge_5_3(samples, e0=FROZEN["e0"], duration_s=T["5.3a"]["duration_s"] if formal
                                     else duration_s)
        rep["settings_ok"] = bool(workers == FROZEN["workers"] and FROZEN["ppo_passes"] == 2
                                  and FROZEN["transport"] == "tcp-loopback")
    else:
        rep["judge_5_4"] = judge_5_4(metrics, tap.shapes)
    (out / "result.json").write_text(json.dumps(rep, indent=1, default=str))
    return rep


def _wrap_actor(actor, tap: ShapeTap) -> None:
    """Records the arrays' shapes of the positions the actor encodes (5.4), without changing what it does."""
    enc = actor.enc
    pos = getattr(enc, "position", None)
    if pos is None:
        return

    def position(m, *a, **k):
        p = pos(m, *a, **k)
        tap.record([p])
        return p
    enc.position = position


__all__ = ["judge_5_3", "judge_5_4", "run", "tree_rss_gb"]
