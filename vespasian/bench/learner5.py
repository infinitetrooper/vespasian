"""The learner benchmark and the speed-up identity proof (standing rule "Speed up long runs before running them"; check
5.14, added). Timings taken while the machine is shared are information only; the real comparison is run on the quiet
machine later with the command below.

    run(trainer="fast" | "reference", model="thin" | "full5", width=32, duration_s=60, batch_size=8192,
        device="cpu", amp=False, compile=False, seed=0, out_dir=None, arch=None, positions=2000,
        what_if_minibatch=None) -> dict
        Trains from fresh weights on fixed data for duration_s seconds (after one warm-up update that is not timed:
        compilation) and reports learner samples per second. thin: Phase 2's ThinNet on synthetic batches (data made
        beforehand, not timed). full5: FullNet on real Rust-frame positions (see real_pool); each update's rollout is
        built from raw ring-record samples (decode + collate are timed, as in the learner process).
        Keys: updates, samples, samples_per_s, update_s (mean), prep_s (mean), trainer, model, device, amp, compile,
        batch_size, minibatch, passes, params, env (power and heat), formal (always False: information only),
        what_if (the learning-changing option measured, or None).
        what_if_minibatch: measures the speed of another minibatch size (an option for the user; it changes learning
        and is never used by the learner).
    identity(model="thin", width=32, updates=20, batch_size=8192, device="cpu", amp=False, compile=False, seed=0,
             arch=None, positions=2000, n_outputs=1000) -> dict
        The fast trainer (vespasian.train.ppo5.FastPPOTrainer) and the reference (vespasian.train.ppo.PPOTrainer) from
        the same weights on the same batches: per update the losses and statistics, after the last update every
        weight, and the two final models' outputs (policy logits, value, prediction logits) on n_outputs positions
        must agree within 1e-4 at full precision (absolute, or relative to the value when it is larger than 1).
        "skipped", "passes" and "minibatches" must be equal. This is the proof of "same maths".
        Pass mark (tolerance_for): 1e-4 at full precision on any device; 0 (exactly equal) with fp16 autocast on the
        CPU; none with fp16 autocast on the Mac's GPU (passed is None: information only, see half_gpu_info).
        The old fixed 1e-2 figure is reported as information only at half precision (within_old_mark_info).
        Keys: passed, updates, tolerance, max_stat_diff, max_weight_diff, max_output_diff, worst (where the largest
        difference was), per_update, device, amp, compile, model, seed, positions, noise_floor, structure_ok.
        noise_floor=True also runs the reference against itself on the same data and reports its differences.
    identity_half(model="full5", updates=5, batch_size=1024, seed=0, threads=None, ...) -> dict
        5.14 at half precision, the orchestrator's second decision of 2026-12-18 (option (a)): fp16 autocast with the
        float16 format (the GPU's), full model, fast vs reference on the CPU, where numbers repeat exactly; every
        statistic, weight and output must be exactly equal (tolerance 0). Same keys as identity, plus threads, time_s.
        Why the CPU: the Mac GPU's fp16 backward is not repeatable (PyTorch's embedding backward there has no
        deterministic version); on the full model the reference against itself drifted 2.5e-1 to 7.8e-1 in the outputs,
        so any GPU fp16 mark is a coin flip.
    half_gpu_info(seeds=(0, 1), model="full5", updates=20, batch_size=8192, device="mps", ...) -> dict
        Information only (passed is None): on each seed, fast vs reference beside reference vs reference on the same
        data, fp16 autocast on the Mac's GPU.
    real_pool(n, seed) -> list of raw samples (block, n, opp, ...) from engine/tools/positions4.js sample (random-bot
        games, both seats) through the Rust encoder (engine/tools/encoder_rs.js filter); the opponent arrays of a
        position come from the other seat's position of the same game and turn (vespasian.model5.opp), when there is
        one; actions, labels and the other numbers are drawn from the seed.

Command line (on the quiet machine; one process, nothing else running):
    python -m vespasian.bench.learner5 compare --model full5 --device mps --amp --duration 600 --out runs/phase-5/bench
    python -m vespasian.bench.learner5 identity --model full5 --device mps --updates 20            (full precision)
    python -m vespasian.bench.learner5 identity --model full5 --device cpu --amp --threads 1      (half: exact, CPU)
    python -m vespasian.bench.learner5 identity --model full5 --device mps --amp --seeds 1,2       (half on GPU: info)
    python -m vespasian.bench.learner5 run --trainer fast --model full5 --device mps --amp --what-if-minibatch 1024
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import random
import time
from pathlib import Path

import numpy as np
import torch

ROOT = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------------------------------------- data
def real_pool(n: int, seed: int, rules: str = "open") -> list:
    """n raw samples (block, n, opp, action, logp, value, adv, ret, opp_label, entropy) from real positions."""
    import base64
    import subprocess

    from vespasian.model5.opp import opp_arrays, token_keys
    from vespasian.rsenc import client, wire

    rng = random.Random(f"learner5-pool:{seed}")
    rows = []
    games = max(2, n // 40 + 1)
    call = 0
    usable = lambda r: "rs" in r and len(r["opts"]) > 1   # noqa: E731
    while sum(map(usable, rows)) < n:
        p = subprocess.run(["node", str(ROOT / "engine" / "tools" / "positions4.js"), "sample", "--games", str(games),
                            "--seed", str(rng.getrandbits(31)), "--rules", rules], cwd=ROOT, capture_output=True,
                           text=True, timeout=7200)
        if p.returncode != 0:
            raise RuntimeError(f"positions4.js sample failed: {p.stderr[-2000:]}")
        got = client.filter_rows([json.loads(x) for x in p.stdout.splitlines() if x.strip()])
        for r in got:   # every decision, kept with its call number (game numbers restart in every call)
            r["_call"] = call
        rows += got
        call += 1
    pair = _pair_rows(rows)   # paired before filtering, so a dropped row never shifts a pair
    keep = [i for i, r in enumerate(rows) if usable(r)][:n]
    out = []
    for i in keep:
        r = rows[i]
        block = base64.b64decode(r["rs"])
        n_i = len(r["opts"])
        j = pair[i] if pair[i] is not None and "rs" in rows[pair[i]] else None
        opp, label = None, -1
        if j is not None:
            o = rows[j]
            opp = opp_arrays(wire.decode(base64.b64decode(o["rs"])), token_keys(o["obs4"]), token_keys(r["obs4"]),
                             len(o["opts"]))
            label = rng.randrange(len(o["opts"]))
        out.append((block, n_i, opp, rng.randrange(n_i), -math.log(n_i), 0.5, rng.gauss(0.0, 1.0),
                    rng.choice((0.0, 0.5, 1.0)), label, math.log(n_i)))
    return out


def _pair_rows(rows: list) -> list:
    """For each row, the index of the other seat's decision at the start of the same turn of the same game (same
    positions4.js call), or None. Only the first decision of each seat per (call, game, turn) is a turn-start one; a
    later one with the same turn number (a forced switch) is not paired."""
    first = {}
    for i, r in enumerate(rows):
        m = r.get("meta") or {}
        first.setdefault((r.get("_call"), m.get("game"), m.get("turn")), {}).setdefault(m.get("side"), i)
    out = []
    for i, r in enumerate(rows):
        m = r.get("meta") or {}
        seats = first.get((r.get("_call"), m.get("game"), m.get("turn")), {})
        other = {"p1": "p2", "p2": "p1"}.get(m.get("side"))
        out.append(seats.get(other) if seats.get(m.get("side")) == i else None)
    return out


def _thin_rollout(n: int, seed: int):
    from vespasian.model.batch import synthetic_batch
    from vespasian.train.ppo import Rollout

    b, t = synthetic_batch(n, seed)
    g = torch.Generator().manual_seed(seed + 1)
    return Rollout(batch=b, actions=t["action"], old_logp=-torch.rand(n, generator=g) * 2,
                   old_value=torch.rand(n, generator=g), advantages=torch.randn(n, generator=g),
                   returns=t["value"], opp_label=t["opp_label"])


def _pick(pool: list, batch_size: int, seed: int) -> list:
    g = random.Random(f"learner5-batch:{seed}")
    return [pool[g.randrange(len(pool))] for _ in range(batch_size)]


class _Data:
    """The rollouts of a benchmark or identity run: rollout(k) is the same for every trainer."""

    def __init__(self, model: str, batch_size: int, seed: int, positions: int):
        self.model, self.bs, self.seed = model, int(batch_size), int(seed)
        self.pool = real_pool(int(positions), seed) if model == "full5" else None
        self._thin = {}

    def raw(self, k: int):
        return _pick(self.pool, self.bs, self.seed + 1000 * k)

    def rollout(self, k: int):
        if self.model == "thin":
            if k not in self._thin:
                self._thin[k] = _thin_rollout(self.bs, self.seed + 10 * k)
            return self._thin[k]
        from vespasian.selfplay.learner import rollout5_from_raw

        return rollout5_from_raw(self.raw(k))[0]

    def eval_batch(self, n: int):
        if self.model == "thin":
            return _thin_rollout(n, self.seed + 999_999).batch
        from vespasian.selfplay.learner import rollout5_from_raw

        return rollout5_from_raw(self.pool[:n])[0].batch


def _make(model: str, width: int, seed: int, arch, device):
    from vespasian.selfplay.learner import make_model

    m = make_model(width, seed, kind=model, arch=arch)
    return m.to(device)


def _trainer(name: str, model, cfg, device, amp, compile, seed):
    from vespasian.train.ppo import PPOTrainer
    from vespasian.train.ppo5 import FastPPOTrainer

    cls = {"fast": FastPPOTrainer, "reference": PPOTrainer}[name]
    return cls(model, cfg, device=device, amp=amp, compile=compile, seed=seed)


def _weight_diff(ma, mb):
    wd, wname = 0.0, ""
    for (n1, p1), (n2, p2) in zip(ma.named_parameters(), mb.named_parameters()):
        if n1 != n2 or p1.shape != p2.shape:
            return float("inf"), n1
        d = float((p1.detach().float() - p2.detach().float()).abs().max())
        if d > wd:
            wd, wname = d, n1
    return wd, wname


def _sync(device):
    if torch.device(device).type == "mps":
        torch.mps.synchronize()


def _env() -> dict:
    try:
        from vespasian.envlog import snapshot

        s = snapshot()
        return {k: s.get(k) for k in ("at", "ac", "thermal_state", "low_power_mode")}
    except Exception as e:  # pragma: no cover - information only
        return {"error": str(e)}


# ---------------------------------------------------------------------------------------------- run
def run(trainer: str = "fast", model: str = "thin", width: int = 32, duration_s: float = 60.0,
        batch_size: int = 8192, device: str = "cpu", amp: bool = False, compile: bool = False, seed: int = 0,
        out_dir=None, arch=None, positions: int = 2000, what_if_minibatch: int | None = None, data=None) -> dict:
    from vespasian.train import ppo5
    from vespasian.train.ppo import MINIBATCH, PPO_PASSES, PPOConfig

    if trainer not in ("fast", "reference"):
        raise ValueError(f"unknown trainer {trainer!r}")
    data = data or _Data(model, batch_size, seed, positions)
    env_before = _env()
    saved_mb = ppo5.MINIBATCH
    if what_if_minibatch is not None:   # an option for the user, measured only here
        if trainer != "fast":
            raise ValueError("what_if_minibatch is measured with the fast trainer")
        ppo5.MINIBATCH = int(what_if_minibatch)
    try:
        net = _make(model, width, seed, arch, device)
        cfg = PPOConfig(lr=3e-4, entropy_coef=0.01, batch_size=int(batch_size), gae_lambda=0.95)
        tr = _trainer(trainer, net, cfg, device, amp, compile, seed)
        ro = data.rollout(0)
        tr.update(ro)          # warm-up (compilation), not timed
        _sync(device)
        prep, upd, samples, k = [], [], 0, 0
        t_start = time.perf_counter()
        while time.perf_counter() - t_start < duration_s or k == 0:
            k += 1
            t0 = time.perf_counter()
            ro = data.rollout(k) if model == "full5" else data.rollout(k % 2)
            t1 = time.perf_counter()
            st = tr.update(ro)
            _sync(device)
            t2 = time.perf_counter()
            if model == "full5":
                prep.append(t1 - t0)
            upd.append(t2 - t1)
            samples += st["samples"]
        total = sum(prep) + sum(upd)
    finally:
        ppo5.MINIBATCH = saved_mb
    out = {"trainer": trainer, "model": model, "device": str(device), "amp": bool(amp), "compile": bool(compile),
           "batch_size": int(batch_size), "minibatch": int(what_if_minibatch or MINIBATCH), "passes": PPO_PASSES,
           "updates": k, "samples": samples, "samples_per_s": samples / total if total > 0 else 0.0,
           "update_s": float(np.mean(upd)), "prep_s": float(np.mean(prep)) if prep else 0.0,
           "params": int(sum(p.numel() for p in net.parameters())), "seed": int(seed),
           "what_if": ({"minibatch": int(what_if_minibatch)} if what_if_minibatch is not None else None),
           "env": {"before": env_before, "after": _env()}, "formal": False,
           "note": "information only: timed on a shared machine unless run alone on the quiet machine"}
    if out_dir is not None:
        d = Path(out_dir)
        d.mkdir(parents=True, exist_ok=True)
        name = f"learner5-{model}-{trainer}-{torch.device(device).type}{'-amp' if amp else ''}"
        if what_if_minibatch is not None:
            name += f"-mb{int(what_if_minibatch)}"
        (d / f"{name}.json").write_text(json.dumps(out, indent=1))
    return out


# ---------------------------------------------------------------------------------------------- identity
def _diff(a, b) -> float:
    if a is None or b is None:
        return 0.0 if a is None and b is None else float("inf")
    a, b = float(a), float(b)
    if a == b:
        return 0.0
    if not (math.isfinite(a) and math.isfinite(b)):
        return float("inf")
    return abs(a - b) / max(1.0, abs(a))


def _out_diff(oa, ob) -> tuple[float, str]:
    worst, where = 0.0, ""
    for name in ("logits", "value", "pred_logits"):
        x, y = getattr(oa, name, None), getattr(ob, name, None)
        if x is None and y is None:
            continue
        if x is None or y is None or x.shape != y.shape:
            return float("inf"), name
        x, y = x.detach().float().cpu(), y.detach().float().cpu()
        fx, fy = torch.isfinite(x), torch.isfinite(y)
        if not torch.equal(fx, fy):
            return float("inf"), f"{name} (masking)"
        if fx.any():
            d = float((x[fx] - y[fx]).abs().max())
            if d > worst:
                worst, where = d, name
    return worst, where


def identity(model: str = "thin", width: int = 32, updates: int = 20, batch_size: int = 8192, device: str = "cpu",
             amp: bool = False, compile: bool = False, seed: int = 0, arch=None, positions: int = 2000,
             n_outputs: int = 1000, data=None, noise_floor: bool = False, _pair=("reference", "fast")) -> dict:
    from vespasian.train.ppo import PPOConfig

    tol = tolerance_for(device, amp)
    data = data or _Data(model, batch_size, seed, positions)
    base = _make(model, width, seed, arch, "cpu")
    ma, mb = copy.deepcopy(base).to(device), copy.deepcopy(base).to(device)
    cfg = PPOConfig(lr=3e-4, entropy_coef=0.01, batch_size=int(batch_size), gae_lambda=0.95)
    ref = _trainer(_pair[0], ma, cfg, device, amp, compile, seed)
    fast = _trainer(_pair[1], mb, cfg, device, amp, compile, seed)
    keys = ("policy_loss", "value_loss", "pred_loss", "entropy", "approx_kl", "clip_frac", "grad_norm", "pred_acc",
            "pred_acc_first_pass")
    per, worst_stat, worst = [], 0.0, ""
    ok = True
    for k in range(int(updates)):
        ro = data.rollout(k)
        share = k == 0
        sa = ref.update(ro, measure_share=share)
        sb = fast.update(ro, measure_share=share)
        row = {"update": k, "skipped": [sa["skipped"], sb["skipped"]]}
        if (sa["skipped"] != sb["skipped"] or sa["passes"] != sb["passes"] or sa["minibatches"] != sb["minibatches"]
                or sa["nonfinite"] != sb["nonfinite"] or set(sa) != set(sb)):
            ok = False
            row["structure"] = "differs"
        for key in keys + (("grad_share",) if share else ()):
            d = _diff(sa[key], sb[key])
            row[key] = d
            if d > worst_stat:
                worst_stat, worst = d, f"update {k} {key}"
        per.append(row)
    wd, wname = _weight_diff(ma, mb)
    if wd == float("inf"):
        ok = False
    ma.eval()
    mb.eval()
    eb = data.eval_batch(int(n_outputs)).to(device)
    with torch.no_grad():
        oa, ob = ma(eb), mb(eb)
    od, oname = _out_diff(oa, ob)
    within = lambda t: bool(ok and worst_stat <= t and wd <= t and od <= t)   # noqa: E731
    passed = None if tol is None else within(tol)
    floor = None
    if noise_floor:   # information: the reference against itself on the same data (the GPU is not bit-repeatable)
        f = identity(model, width, updates, batch_size, device, amp, compile, seed, arch, positions, n_outputs,
                     data=data, _pair=("reference", "reference"))
        floor = {k: f[k] for k in ("max_stat_diff", "max_weight_diff", "max_output_diff", "worst")}
    return {"passed": passed, "noise_floor": floor, "updates": int(updates), "tolerance": tol, "max_stat_diff": worst_stat,
            "max_weight_diff": wd, "max_output_diff": od,
            "worst": {"stat": worst, "weight": wname, "output": oname}, "per_update": per, "device": str(device),
            "amp": bool(amp), "compile": bool(compile), "model": model, "seed": int(seed),
            "positions": (len(data.pool) if data.pool is not None else None), "outputs_on": int(len(eb)),
            "batch_size": int(batch_size), "structure_ok": bool(ok),
            "within_old_mark_info": (within(OLD_HALF_MARK_INFO) if amp else None)}


# 5.14's marks (vespasian/verify/thresholds5.py pins the same numbers): 1e-4 at full precision on any device; at half
# precision (the orchestrator's second decision of 2026-12-18, option (a)) exactly equal with fp16 autocast on the CPU,
# full model, batch 1,024, 5 updates; the GPU's fp16 numbers are information only. The old 1e-2 is information only.
TOL_FP32 = 1e-4
HALF_TOLERANCE = 0.0
HALF_DEVICE = "cpu"
HALF_MODEL = "full5"
HALF_BATCH = 1024
HALF_UPDATES = 5
OLD_HALF_MARK_INFO = 1e-2
_MEASURES = ("stat", "weight", "output")


def tolerance_for(device, amp: bool):
    """5.14's pass mark: 1e-4 at full precision; 0 with fp16 autocast on the CPU (repeatable); None (no mark,
    information only) with fp16 autocast on any other device."""
    if not amp:
        return TOL_FP32
    return HALF_TOLERANCE if torch.device(device).type == "cpu" else None


def _measures(r: dict) -> dict:
    return {"stat": float(r["max_stat_diff"]), "weight": float(r["max_weight_diff"]),
            "output": float(r["max_output_diff"])}


def identity_half(model: str = HALF_MODEL, width: int = 32, updates: int = HALF_UPDATES,
                  batch_size: int = HALF_BATCH, seed: int = 0, arch=None, positions: int = 2000,
                  n_outputs: int = 1000, threads: int | None = None, compile: bool = False, data=None) -> dict:
    """5.14 at half precision: fp16 autocast (float16) on the CPU, fast vs reference, tolerance 0 (see module doc)."""
    saved = torch.get_num_threads()
    if threads is not None:
        torch.set_num_threads(int(threads))
    t0 = time.perf_counter()
    try:
        r = identity(model=model, width=width, updates=updates, batch_size=batch_size, device=HALF_DEVICE, amp=True,
                     compile=compile, seed=seed, arch=arch, positions=positions, n_outputs=n_outputs, data=data)
    finally:
        used = torch.get_num_threads()
        torch.set_num_threads(saved)
    r["threads"] = int(used)
    r["time_s"] = time.perf_counter() - t0
    r["rule"] = "fp16 autocast (float16) on the CPU: fast vs reference exactly equal (tolerance 0)"
    return r


def half_gpu_info(seeds=(0, 1), model: str = HALF_MODEL, width: int = 32, updates: int = 20,
                  batch_size: int = 8192, device: str = "mps", compile: bool = False, arch=None,
                  positions: int = 2000, n_outputs: int = 1000) -> dict:
    """Information only: fp16 autocast on the GPU, fast vs reference beside reference vs reference (same data per
    seed). No pass mark (the GPU's fp16 backward is not repeatable). Keys: passed (None), information_only (True),
    per_seed (seed, structure_ok, fast_vs_reference, reference_vs_reference, worst), old_mark_info, updates, device,
    amp, model, batch_size, outputs_on."""
    rows = []
    for sd in seeds:
        data = _Data(model, batch_size, int(sd), positions)
        common = dict(model=model, width=width, updates=updates, batch_size=batch_size, device=device, amp=True,
                      compile=compile, seed=int(sd), arch=arch, positions=positions, n_outputs=n_outputs, data=data)
        f = identity(**common)
        g = identity(**common, _pair=("reference", "reference"))
        rows.append({"seed": int(sd), "structure_ok": bool(f["structure_ok"] and g["structure_ok"]),
                     "fast_vs_reference": _measures(f), "reference_vs_reference": _measures(g),
                     "worst": {"fast_vs_reference": f["worst"], "reference_vs_reference": g["worst"]}})
    return {"passed": None, "information_only": True, "per_seed": rows, "old_mark_info": OLD_HALF_MARK_INFO,
            "updates": int(updates), "device": str(device), "amp": True, "model": model,
            "batch_size": int(batch_size), "outputs_on": int(n_outputs)}


# ---------------------------------------------------------------------------------------------- command line
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m vespasian.bench.learner5", description=__doc__.split("\n\n")[0])
    ap.add_argument("what", choices=("run", "identity", "compare"))
    ap.add_argument("--trainer", default="fast", choices=("fast", "reference"))
    ap.add_argument("--model", default="full5", choices=("thin", "full5"))
    ap.add_argument("--width", type=int, default=32)
    ap.add_argument("--device", default="mps" if torch.backends.mps.is_available() else "cpu")
    ap.add_argument("--amp", action="store_true")
    ap.add_argument("--compile", action="store_true")
    ap.add_argument("--duration", type=float, default=300.0)
    ap.add_argument("--batch-size", type=int, default=None, help="default 8192 (1024 for identity --amp on the CPU)")
    ap.add_argument("--updates", type=int, default=None, help="default 20 (5 for identity --amp on the CPU)")
    ap.add_argument("--threads", type=int, default=None, help="identity --amp on the CPU: torch threads")
    ap.add_argument("--positions", type=int, default=2000)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--what-if-minibatch", type=int, default=None)
    ap.add_argument("--out", default=None)
    ap.add_argument("--noise-floor", action="store_true", help="identity: also run the reference against itself "
                    "(information; always done with --amp on the GPU)")
    ap.add_argument("--seeds", default=None, help="identity --amp on the GPU (information only): comma-separated "
                    "seeds (default SEED,SEED+1)")
    a = ap.parse_args(argv)
    half_cpu = a.what == "identity" and a.amp and torch.device(a.device).type == "cpu"
    if a.batch_size is None:
        a.batch_size = HALF_BATCH if half_cpu else 8192
    if a.updates is None:
        a.updates = HALF_UPDATES if half_cpu else 20
    common = dict(model=a.model, width=a.width, batch_size=a.batch_size, device=a.device, amp=a.amp,
                  compile=a.compile, seed=a.seed, positions=a.positions)
    if half_cpu:
        r = identity_half(model=a.model, width=a.width, updates=a.updates, batch_size=a.batch_size, seed=a.seed,
                          positions=a.positions, threads=a.threads, compile=a.compile)
        r = {k: v for k, v in r.items() if k != "per_update"}
    elif a.what == "identity" and a.amp:
        seeds = [int(x) for x in a.seeds.split(",")] if a.seeds else [a.seed, a.seed + 1]
        r = half_gpu_info(seeds=seeds, updates=a.updates, model=a.model, width=a.width, batch_size=a.batch_size,
                          device=a.device, compile=a.compile, positions=a.positions)
    elif a.what == "identity":
        r = identity(updates=a.updates, noise_floor=a.noise_floor, **common)
        r = {k: v for k, v in r.items() if k != "per_update"}
    elif a.what == "run":
        r = run(trainer=a.trainer, duration_s=a.duration, out_dir=a.out, what_if_minibatch=a.what_if_minibatch,
                **common)
    else:
        data = _Data(a.model, a.batch_size, a.seed, a.positions)
        ref = run(trainer="reference", duration_s=a.duration, out_dir=a.out, data=data, **common)
        fast = run(trainer="fast", duration_s=a.duration, out_dir=a.out, data=data, **common)
        r = {"reference": ref, "fast": fast, "speedup": fast["samples_per_s"] / ref["samples_per_s"]}
    print(json.dumps(r, indent=1, default=str))
    return 0 if r.get("passed", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
