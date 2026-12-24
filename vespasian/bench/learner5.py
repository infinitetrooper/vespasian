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
             arch=None, positions=2000, n_outputs=1000, menu=None) -> dict
        The fast trainer (vespasian.train.ppo5.FastPPOTrainer) and the reference (vespasian.train.ppo.PPOTrainer) from
        the same weights on the same batches, one after the other (one trainer in memory at a time): per update the
        losses and statistics, after the last update every weight, and the two final models' outputs (policy logits,
        value, prediction logits) on n_outputs positions. "skipped", "passes" and "minibatches" must be equal.
        Pass mark (tolerance_for): 0 (exactly equal) on the CPU, at full and at half precision; none on the Mac's GPU
        (passed is None: information only, see gpu_info). The old fixed fp16 figure 1e-2 is reported as information
        only at half precision (within_old_mark_info). menu: PPOConfig values (default: fixed learning rate 3e-4).
        Keys: passed, updates, tolerance, max_stat_diff, max_weight_diff, max_output_diff, worst (where the largest
        difference was), per_update, device, amp, compile, model, seed, positions, noise_floor, structure_ok,
        skipped_updates (the reference's), weights_moved (how far training moved the reference's weights).
        noise_floor=True also runs the reference against itself on the same data and reports its differences.
    identity_fp32(model="full5", updates=10, batch_size=1024, seed=0, threads=2, ...) -> dict
        5.14 at full precision (user decision 2026-12-22, docs/decisions.md "5.14 is judged on the CPU"): the real
        run's settings (fp32, eager, REAL_MENU with the adaptive learning rate, both passes, fixed shapes on, the
        grouped Adam the fast trainer picks on the GPU) on the CPU, tolerance 0. Five trainings on the same data:
        reference, reference again (control: must also be exactly 0), fast, flat_adam (the fast trainer with
        ppo5.FLAT_ADAM's optimiser: must be exactly 0 whether or not the switch is on), and planted (the fast trainer with
        its learning rate off by one part in a million: must be caught). passed needs all four comparisons to come out
        right, no skipped update and weights that moved. Keys as identity, plus control, planted, flat_adam, fixed_shapes,
        foreach_adam, menu, threads, time_s, rule.
    identity_half(model="full5", updates=5, batch_size=1024, seed=0, threads=None, ...) -> dict
        5.14 at half precision, the orchestrator's second decision of 2026-12-18 (option (a)): fp16 autocast with the
        float16 format (the GPU's), full model, fast vs reference on the CPU, where numbers repeat exactly; every
        statistic, weight and output must be exactly equal (tolerance 0), and the same for the fast trainer with
        ppo5.FLAT_ADAM's optimiser. Same keys as identity, plus flat_adam, threads, time_s.
        Why the CPU: the Mac GPU is not repeatable (PyTorch's embedding backward there has no deterministic version)
        and training amplifies it, so any GPU mark is a coin flip.
    gpu_info(seeds=(0, 1), amp=False, model="full5", updates=20, batch_size=8192, device="mps", ...) -> dict
        Information only (passed is None), never run by `verify`: on each seed, fast vs reference beside reference vs
        reference on the same data on the Mac's GPU.
    real_pool(n, seed) -> list of raw samples (block, n, opp, ...) from engine/tools/positions4.js sample (random-bot
        games, both seats) through the Rust encoder (engine/tools/encoder_rs.js filter); the opponent arrays of a
        position come from the other seat's position of the same game and turn (vespasian.model5.opp), when there is
        one; actions, labels and the other numbers are drawn from the seed.

Command line (on the quiet machine; one process, nothing else running):
    python -m vespasian.bench.learner5 compare --model full5 --device mps --amp --duration 600 --out runs/phase-5/bench
    python -m vespasian.bench.learner5 identity --model full5 --device cpu --threads 2            (5.14 fp32: exact)
    python -m vespasian.bench.learner5 identity --model full5 --device cpu --amp --threads 2      (5.14 half: exact)
    python -m vespasian.bench.learner5 identity --model full5 --device mps --seeds 1,2 --out DIR   (GPU fp32: info)
    python -m vespasian.bench.learner5 identity --model full5 --device mps --amp --seeds 1,2       (GPU half: info)
    python -m vespasian.bench.learner5 run --trainer fast --model full5 --device mps --amp --what-if-minibatch 1024
MallocLargeCache=0 in the environment keeps the CPU proofs' memory about 0.4 GB lower on macOS (no number changes).
"""
from __future__ import annotations

import argparse
import contextlib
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
def real_pool(n: int, seed: int, rules: str = "open", facts: str | None = None) -> list:
    """n raw samples (block, n, opp, action, logp, value, adv, ret, opp_label, entropy) from real positions. facts "verify":
    with a calculator build that is not approved yet (a speed trial's data; None or "production" = the approved one)."""
    import base64
    import subprocess

    from vespasian.model5.opp import opp_arrays, token_keys
    from vespasian.rsenc import client, wire

    if facts not in (None, "production", "verify"):
        raise ValueError(f"facts is verify, production or None, not {facts!r}")
    rng = random.Random(f"learner5-pool:{seed}")
    rows = []
    games = max(2, n // 40 + 1)
    call = 0
    usable = lambda r: "rs" in r and len(r["opts"]) > 1   # noqa: E731
    while sum(map(usable, rows)) < n:
        p = subprocess.run(["node", str(ROOT / "engine" / "tools" / "positions4.js"), "sample", "--games", str(games),
                            "--seed", str(rng.getrandbits(31)), "--rules", rules, *(["--facts", facts] if facts == "verify" else [])],
                           cwd=ROOT, capture_output=True, text=True, timeout=7200)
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

    def __init__(self, model: str, batch_size: int, seed: int, positions: int, facts: str | None = None):
        self.model, self.bs, self.seed = model, int(batch_size), int(seed)
        self.pool = real_pool(int(positions), seed, facts=facts) if model == "full5" else None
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
    from vespasian.train.flatadam import FlatAdam
    from vespasian.train.ppo import PPOTrainer
    from vespasian.train.ppo5 import FastPPOTrainer

    t = (PPOTrainer if name == "reference" else FastPPOTrainer)(model, cfg, device=device, amp=amp, compile=compile,
                                                                seed=seed)
    if name == "flat_adam":
        t.opt = FlatAdam(t.params, lr=t.current_lr())
    if name == "planted":   # identity_fp32's planted difference
        t.set_lr(t.current_lr() * (1 + PLANT))
    return t


def _weights_diff(wa: dict, wb: dict) -> tuple[float, str]:
    """The largest absolute difference between two {name: CPU tensor}; inf when names, shapes or finiteness differ."""
    wd, wname = 0.0, ""
    if list(wa) != list(wb):
        return float("inf"), "names"
    for n, a in wa.items():
        b = wb[n]
        if a.shape != b.shape or not bool(torch.isfinite(a).all() and torch.isfinite(b).all()):
            return float("inf"), n
        d = float((a - b).abs().max())
        if d > wd:
            wd, wname = d, n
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


def _out_diff(oa: dict, ob: dict) -> tuple[float, str]:
    worst, where = 0.0, ""
    for name in OUTPUTS:
        x, y = oa.get(name), ob.get(name)
        if x is None and y is None:
            continue
        if x is None or y is None or x.shape != y.shape:
            return float("inf"), name
        fx, fy = torch.isfinite(x), torch.isfinite(y)
        if not torch.equal(fx, fy):
            return float("inf"), f"{name} (masking)"
        if fx.any():
            d = float((x[fx] - y[fx]).abs().max())
            if d > worst:
                worst, where = d, name
    return worst, where


OUTPUTS = ("logits", "value", "pred_logits")
_STATS = ("policy_loss", "value_loss", "pred_loss", "entropy", "approx_kl", "clip_frac", "grad_norm", "pred_acc",
          "pred_acc_first_pass", "lr_next")


def _cpu_weights(m) -> dict:
    return {n: p.detach().float().cpu().clone() for n, p in m.named_parameters()}


def _train(name: str, base, cfg, data, updates: int, n_outputs: int, device, amp, compile, seed,
           foreach_adam: bool = False) -> dict:
    """One trainer from base's weights over data's batches -> {stats (one dict per update), weights, outputs} on the
    CPU; the trainer is freed before returning, so only one is ever in memory. foreach_adam: the fast trainer steps
    with grouped Adam on this device too (what FastPPOTrainer picks on the Mac's GPU)."""
    net = copy.deepcopy(base).to(device)
    tr = _trainer(name, net, cfg, device, amp, compile, seed)
    if foreach_adam and name not in ("reference", "flat_adam"):
        lr = tr.current_lr()
        tr.opt = torch.optim.Adam(tr.params, lr=lr, foreach=True)
    stats = [tr.update(data.rollout(k), measure_share=k == 0) for k in range(int(updates))]
    weights = _cpu_weights(net)
    optimiser = {"kind": type(tr.opt).__name__, "fallbacks": dict(getattr(tr.opt, "fallbacks", {}))}
    del tr
    for p in net.parameters():
        p.grad = None
    net.eval()
    eb = data.eval_batch(int(n_outputs)).to(device)
    with torch.no_grad():
        o = net(eb)
    outs = {k: getattr(o, k).detach().float().cpu() for k in OUTPUTS if getattr(o, k, None) is not None}
    return {"stats": stats, "weights": weights, "outputs": outs, "outputs_on": int(len(eb)), "optimiser": optimiser}


def _compare(a: dict, b: dict) -> dict:
    """The differences between two _train results."""
    per, worst_stat, worst, ok = [], 0.0, "", True
    for k, (sa, sb) in enumerate(zip(a["stats"], b["stats"], strict=True)):
        row = {"update": k, "skipped": [sa["skipped"], sb["skipped"]]}
        if (sa["skipped"] != sb["skipped"] or sa["passes"] != sb["passes"] or sa["minibatches"] != sb["minibatches"]
                or sa["nonfinite"] != sb["nonfinite"] or set(sa) != set(sb)):
            ok = False
            row["structure"] = "differs"
        for key in _STATS + (("grad_share",) if k == 0 else ()):
            d = _diff(sa[key], sb[key])
            row[key] = d
            if d > worst_stat:
                worst_stat, worst = d, f"update {k} {key}"
        per.append(row)
    wd, wname = _weights_diff(a["weights"], b["weights"])
    od, oname = _out_diff(a["outputs"], b["outputs"])
    return {"structure_ok": bool(ok and wd != float("inf")), "max_stat_diff": worst_stat, "max_weight_diff": wd,
            "max_output_diff": od, "worst": {"stat": worst, "weight": wname, "output": oname}, "per_update": per}


def cpu_rounds_ends_alike() -> bool:
    """Whether this processor rounds a tensor's last numbers as it rounds the ones before them. An M1's does not, so on it the
    flat Adam (other tensor ends) cannot equal the grouped one to the last bit; its GPU and x86 processors do."""
    g = torch.Generator().manual_seed(1)
    v, d = torch.rand(400, 35, generator=g), torch.randn(400, 35, generator=g)
    alone = [x.clone().addcmul_(y, y, value=0.001) for x, y in zip(v, d)]
    inside = [torch.cat([x, x]).addcmul_(torch.cat([y, y]), torch.cat([y, y]), value=0.001)[:35] for x, y in zip(v, d)]
    return all(torch.equal(x, y) for x, y in zip(alone, inside))


def _flat_arm(ref: dict, flat: dict, tol: float) -> dict:
    """The flat_adam arm's comparison with the reference; "exact" also needs every step to have been a flat one. "judged": it
    counts for the proof (not where the processor makes exact equality impossible while the switch is off)."""
    from vespasian.train import ppo5

    c = _compare(ref, flat)
    del c["per_update"]
    return {**c, "optimiser": flat["optimiser"],
            "judged": bool(ppo5.FLAT_ADAM or cpu_rounds_ends_alike()),
            "exact": bool(_within(c, tol) and flat["optimiser"] == {"kind": "FlatAdam", "fallbacks": {}})}


def _within(c: dict, tol: float) -> bool:
    return bool(c["structure_ok"] and max(c["max_stat_diff"], c["max_weight_diff"], c["max_output_diff"]) <= tol)


def _config(batch_size: int, menu=None):
    from vespasian.train.ppo import PPOConfig

    return PPOConfig(batch_size=int(batch_size), **(menu or {"lr": 3e-4, "entropy_coef": 0.01, "gae_lambda": 0.95}))


def identity(model: str = "thin", width: int = 32, updates: int = 20, batch_size: int = 8192, device: str = "cpu",
             amp: bool = False, compile: bool = False, seed: int = 0, arch=None, positions: int = 2000,
             n_outputs: int = 1000, data=None, noise_floor: bool = False, _pair=("reference", "fast"),
             menu=None, flat_adam: bool = False) -> dict:
    tol = tolerance_for(device, amp)
    data = data or _Data(model, batch_size, seed, positions)
    base = _make(model, width, seed, arch, "cpu")
    args = (base, _config(batch_size, menu), data, updates, n_outputs, device, amp, compile, seed)
    a = _train(_pair[0], *args)
    c = _compare(a, _train(_pair[1], *args))
    ok = None if tol is None else _within(c, tol)
    if flat_adam:
        c["flat_adam"] = _flat_arm(a, _train("flat_adam", *args), tol or 0.0)
        ok = ok and (c["flat_adam"]["exact"] or not c["flat_adam"]["judged"])
    floor = None
    if noise_floor:   # information: the reference against itself on the same data (the GPU is not bit-repeatable)
        f = _compare(a, _train("reference", *args))
        floor = {k: f[k] for k in ("max_stat_diff", "max_weight_diff", "max_output_diff", "worst")}
    return {"passed": ok, "noise_floor": floor, "updates": int(updates),
            "tolerance": tol, **c, "device": str(device), "amp": bool(amp), "compile": bool(compile), "model": model,
            "seed": int(seed), "positions": (len(data.pool) if data.pool is not None else None),
            "outputs_on": a["outputs_on"], "batch_size": int(batch_size),
            "skipped_updates": sum(bool(s["skipped"]) for s in a["stats"]),
            "weights_moved": _weights_diff(_cpu_weights(base), a["weights"])[0],
            "within_old_mark_info": (_within(c, OLD_HALF_MARK_INFO) if amp else None)}


@contextlib.contextmanager
def _cpu_settings(threads: int | None, pad: bool):
    """torch's thread count, and the fixed-shape padding on the CPU too when pad (net.PAD_ON_CPU); both put back."""
    from vespasian.model5 import net

    saved = torch.get_num_threads(), net.PAD_ON_CPU
    if threads is not None:
        torch.set_num_threads(int(threads))
    if pad:
        net.PAD_ON_CPU = True
    try:
        yield torch.get_num_threads()
    finally:
        torch.set_num_threads(saved[0])
        net.PAD_ON_CPU = saved[1]


# 5.14's marks (vespasian/verify/thresholds5.py pins the same numbers): exactly equal on the CPU, at full precision
# (user decision 2026-12-22) and with fp16 autocast (the orchestrator's second decision of 2026-12-18, option (a)); the
# GPU's numbers are information only. The old fp16 mark 1e-2 is information only.
FP32_TOLERANCE = 0.0
FP32_DEVICE = "cpu"
FP32_MODEL = "full5"
FP32_BATCH = 1024
FP32_UPDATES = 10
PLANT = 1e-6   # the planted trainer's learning rate is off by one part in a million
# the real run's trainer settings (config/final-run-config.json "ppo"; tests/phase5/test_ppo5.py keeps them equal)
REAL_MENU = {"lr": 3e-4, "entropy_coef": 0.01, "gae_lambda": 0.95, "lr_schedule": "adaptive", "target_kl": 0.015,
             "lr_min": 1e-5, "lr_max": 1e-3}
HALF_TOLERANCE = 0.0
HALF_DEVICE = "cpu"
HALF_MODEL = "full5"
HALF_BATCH = 1024
HALF_UPDATES = 5
OLD_HALF_MARK_INFO = 1e-2


def tolerance_for(device, amp: bool):
    """5.14's pass mark: 0 on the CPU (repeatable); None (no mark, information only) on any other device."""
    if torch.device(device).type != "cpu":
        return None
    return HALF_TOLERANCE if amp else FP32_TOLERANCE


def _measures(r: dict) -> dict:
    return {"stat": float(r["max_stat_diff"]), "weight": float(r["max_weight_diff"]),
            "output": float(r["max_output_diff"])}


def identity_fp32(model: str = FP32_MODEL, width: int = 32, updates: int = FP32_UPDATES,
                  batch_size: int = FP32_BATCH, seed: int = 0, arch=None, positions: int = 2000,
                  n_outputs: int = 1000, threads: int | None = 2, data=None) -> dict:
    """5.14 at full precision: the real run's settings on the CPU, tolerance 0, with the reference-against-itself
    control and the planted difference (see module doc)."""
    from vespasian.model5 import net

    t0 = time.perf_counter()
    with _cpu_settings(threads, pad=True) as used:
        fixed = net.pads(FP32_DEVICE)
        data = data or _Data(model, batch_size, seed, positions)
        base = _make(model, width, seed, arch, "cpu")
        args = (base, _config(batch_size, REAL_MENU), data, updates, n_outputs, FP32_DEVICE, False, False, seed)
        ref = _train("reference", *args)
        moved = _weights_diff(_cpu_weights(base), ref["weights"])[0]
        got = {n: _compare(ref, _train(n, *args, foreach_adam=True)) for n in ("reference", "fast", "planted")}
        flat = _flat_arm(ref, _train("flat_adam", *args), FP32_TOLERANCE)
    main, control, planted = got["fast"], got["reference"], got["planted"]
    for c in (control, planted):
        del c["per_update"]
    control["exact"] = _within(control, FP32_TOLERANCE)
    planted["caught"] = bool(not _within(planted, FP32_TOLERANCE) and planted["max_weight_diff"] > 0.0
                             and planted["max_output_diff"] > 0.0)
    planted["what"] = f"the fast trainer with its learning rate x (1 + {PLANT:g})"
    skipped = sum(bool(s["skipped"]) for s in ref["stats"])
    ok = (_within(main, FP32_TOLERANCE) and control["exact"] and (flat["exact"] or not flat["judged"]) and planted["caught"] and fixed
          and skipped == 0 and 0.0 < moved < float("inf"))
    return {"passed": bool(ok), "tolerance": FP32_TOLERANCE, **main, "control": control, "planted": planted,
            "flat_adam": flat,
            "updates": int(updates), "batch_size": int(batch_size),
            "minibatches": sum(s["minibatches"] for s in ref["stats"]), "passes": ref["stats"][0]["passes"],
            "device": FP32_DEVICE, "amp": False, "compile": False, "model": model, "seed": int(seed),
            "positions": (len(data.pool) if data.pool is not None else None), "outputs_on": ref["outputs_on"],
            "skipped_updates": skipped, "weights_moved": moved, "fixed_shapes": bool(fixed), "foreach_adam": True,
            "menu": dict(REAL_MENU), "learning_rates": [s["lr"] for s in ref["stats"]], "threads": int(used),
            "time_s": time.perf_counter() - t0,
            "rule": "fp32 on the CPU, the real run's settings: fast vs reference exactly equal (tolerance 0), the "
                    "reference against itself exactly equal, the fast trainer with the flat Adam too, the planted "
                    "difference caught"}


def identity_half(model: str = HALF_MODEL, width: int = 32, updates: int = HALF_UPDATES,
                  batch_size: int = HALF_BATCH, seed: int = 0, arch=None, positions: int = 2000,
                  n_outputs: int = 1000, threads: int | None = None, compile: bool = False, data=None) -> dict:
    """5.14 at half precision: fp16 autocast (float16) on the CPU, fast vs reference, tolerance 0 (see module doc)."""
    t0 = time.perf_counter()
    with _cpu_settings(threads, pad=False) as used:
        r = identity(model=model, width=width, updates=updates, batch_size=batch_size, device=HALF_DEVICE, amp=True,
                     compile=compile, seed=seed, arch=arch, positions=positions, n_outputs=n_outputs, data=data,
                     flat_adam=True)
    r["threads"] = int(used)
    r["time_s"] = time.perf_counter() - t0
    r["rule"] = "fp16 autocast (float16) on the CPU: fast vs reference exactly equal (tolerance 0), the flat Adam too"
    return r


def gpu_info(seeds=(0, 1), amp: bool = False, model: str = "full5", width: int = 32, updates: int = 20,
             batch_size: int = 8192, device: str = "mps", compile: bool = False, arch=None,
             positions: int = 2000, n_outputs: int = 1000) -> dict:
    """Information only: fast vs reference beside reference vs reference on the GPU (same data per seed). No pass mark
    (the GPU is not repeatable). Keys: passed (None), information_only (True), per_seed (seed, structure_ok,
    fast_vs_reference, reference_vs_reference, worst), old_mark_info (fp16 only), updates, device, amp, model,
    batch_size, outputs_on."""
    rows = []
    for sd in seeds:
        r = identity(model=model, width=width, updates=updates, batch_size=batch_size, device=device, amp=amp,
                     compile=compile, seed=int(sd), arch=arch, positions=positions, n_outputs=n_outputs,
                     noise_floor=True, menu=None if amp else REAL_MENU)
        rows.append({"seed": int(sd), "structure_ok": bool(r["structure_ok"]), "fast_vs_reference": _measures(r),
                     "reference_vs_reference": _measures(r["noise_floor"]),
                     "worst": {"fast_vs_reference": r["worst"], "reference_vs_reference": r["noise_floor"]["worst"]}})
    return {"passed": None, "information_only": True, "per_seed": rows,
            "old_mark_info": OLD_HALF_MARK_INFO if amp else None, "updates": int(updates), "device": str(device),
            "amp": bool(amp), "model": model, "batch_size": int(batch_size), "outputs_on": int(n_outputs)}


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
    ap.add_argument("--batch-size", type=int, default=None, help="default 8192 (1024 for identity on the CPU)")
    ap.add_argument("--updates", type=int, default=None, help="default 20 (identity on the CPU: 10, with --amp 5)")
    ap.add_argument("--threads", type=int, default=None, help="identity on the CPU: torch threads")
    ap.add_argument("--positions", type=int, default=2000)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--what-if-minibatch", type=int, default=None)
    ap.add_argument("--out", default=None)
    ap.add_argument("--seeds", default=None, help="identity on the GPU (information only): comma-separated "
                    "seeds (default SEED,SEED+1)")
    a = ap.parse_args(argv)
    on_cpu = a.what == "identity" and torch.device(a.device).type == "cpu"
    if a.batch_size is None:
        a.batch_size = (HALF_BATCH if a.amp else FP32_BATCH) if on_cpu else 8192
    if a.updates is None:
        a.updates = (HALF_UPDATES if a.amp else FP32_UPDATES) if on_cpu else 20
    common = dict(model=a.model, width=a.width, batch_size=a.batch_size, device=a.device, amp=a.amp,
                  compile=a.compile, seed=a.seed, positions=a.positions)
    if on_cpu:
        kw = dict(model=a.model, width=a.width, updates=a.updates, batch_size=a.batch_size, seed=a.seed,
                  positions=a.positions, threads=a.threads)
        r = identity_half(compile=a.compile, **kw) if a.amp else identity_fp32(**kw)
        r = {k: v for k, v in r.items() if k != "per_update"}
    elif a.what == "identity":
        seeds = [int(x) for x in a.seeds.split(",")] if a.seeds else [a.seed, a.seed + 1]
        r = gpu_info(seeds=seeds, updates=a.updates, **{k: v for k, v in common.items() if k != "seed"})
    elif a.what == "run":
        r = run(trainer=a.trainer, duration_s=a.duration, out_dir=a.out, what_if_minibatch=a.what_if_minibatch,
                **common)
    else:
        data = _Data(a.model, a.batch_size, a.seed, a.positions)
        ref = run(trainer="reference", duration_s=a.duration, out_dir=a.out, data=data, **common)
        fast = run(trainer="fast", duration_s=a.duration, out_dir=a.out, data=data, **common)
        r = {"reference": ref, "fast": fast, "speedup": fast["samples_per_s"] / ref["samples_per_s"]}
    if a.what == "identity" and a.out:
        d = Path(a.out)
        d.mkdir(parents=True, exist_ok=True)
        name = f"identity5-{torch.device(a.device).type}{'-amp' if a.amp else ''}.json"
        (d / name).write_text(json.dumps(r, indent=1, default=str))
    print(json.dumps(r, indent=1, default=str))
    return 1 if r.get("passed") is False else 0


if __name__ == "__main__":
    raise SystemExit(main())
