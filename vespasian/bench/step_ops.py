"""How many operations a training step and a move chooser's forward pass send to the device, and how long they take on this
machine's CPU, with the model-input switches off and on (docs/decisions.md, "Model inputs worked out once"). On the Mac's GPU
every operation is a job with a fixed cost, so the count matters there as well as the size; the times say nothing about a Mac.

    python -m vespasian.bench.step_ops [--positions 2000] [--batch 8192] [--steps 6] [--threads 2] [--out FILE]

Counted: every torch operation that is not a view of its input, by part of the step, on the shapes and the path the GPU gets
(padded index lists; below 128 positions every row computed), forced on the CPU. The grouped (foreach) operations of the clip
and Adam count once here; the Mac's GPU runs most of them once per parameter. Data: real positions of random games
(vespasian.bench.learner5.real_pool), full model, fresh weights.
"""
from __future__ import annotations

import argparse
import collections
import contextlib
import json
import statistics
import time
from pathlib import Path

import torch
from torch.utils._python_dispatch import TorchDispatchMode

OFF = {"merge_inputs": False, "inputs_once": False, "lean_loss": False}
ARMS = {"off": OFF, "on": dict.fromkeys(OFF, True)}
NO_WORK = {"_unsafe_view", "detach", "lift_fresh", "_local_scalar_dense", "_record_function_enter_new", "_record_function_exit"}
PARTS = ("gather", "forward", "loss", "backward", "clip", "adam")


class Count(TorchDispatchMode):
    def __init__(self):
        super().__init__()
        self.part, self.n = "", collections.Counter()

    def __torch_dispatch__(self, func, types, args=(), kwargs=None):
        if not func.is_view and func.overloadpacket.__name__ not in NO_WORK:
            self.n[self.part] += 1
        return func(*args, **(kwargs or {}))


@contextlib.contextmanager
def as_on_a_gpu():
    """The model takes the GPU's path on the CPU: its padding, its small batches unpacked, no check that would stop it."""
    from vespasian.model5 import net

    names = ("PAD_ON_CPU", "_checks_itself", "packs", "merges_moves")
    was = {k: getattr(net, k) for k in names}
    net.PAD_ON_CPU, net._checks_itself = True, lambda device: False
    net.packs = lambda device, rows: rows >= net.PACK_MIN_ROWS or net.PACK_SMALL_GPU
    net.merges_moves = lambda device, rows: rows >= net.PACK_MIN_ROWS
    try:
        yield
    finally:
        for k, v in was.items():
            setattr(net, k, v)


@contextlib.contextmanager
def switches(arm: dict):
    from vespasian.selfplay.learner import learner_options, set_learner_options

    was = learner_options()
    set_learner_options(arm)
    try:
        yield
    finally:
        set_learner_options(was)


def _steps(model, ro, steps: int, count: Count | None) -> dict:
    """The trainer's step written out, `steps` times -> {part: median ms}, and the set-up's seconds."""
    from vespasian.model5 import inputs
    from vespasian.train import ppo, ppo5

    tr = ppo5.FastPPOTrainer(model, ppo.PPOConfig(), seed=1)
    tr.opt = torch.optim.Adam(tr.params, lr=3e-4, foreach=True)            # what it picks on the GPU
    dev, n = torch.device("cpu"), len(ro)
    perms = torch.stack([torch.randperm(n, generator=tr.gen) for _ in range(ppo.PPO_PASSES)])
    t0 = time.perf_counter()
    once = ppo5.INPUTS_ONCE and ppo5._net.MERGE_INPUTS
    ready = inputs.RolloutInputs(ro.batch, perms, ppo5.MINIBATCH, dev) if once else None
    plans = None if once else ppo5.plans_ahead(ro.batch, perms, dev)
    out = {"set-up s": time.perf_counter() - t0}
    if once:
        out["tables MB"], out["index lists MB"] = ready.table_bytes / 1e6, ready.list_bytes / 1e6
    whole = torch.stack([ro.actions, ro.opp_label])
    floats = torch.stack([ro.old_logp, ro.advantages, ro.returns])
    model.train()
    took = collections.defaultdict(list)
    for i in range(steps + 1):                                              # (the first one also makes Adam's state)
        idx = perms.reshape(-1)[i * ppo5.MINIBATCH:(i + 1) * ppo5.MINIBATCH]
        with count if count is not None and i else contextlib.nullcontext():
            last = time.perf_counter()

            def part(name):
                nonlocal last
                now = time.perf_counter()
                if count is not None:
                    count.part = name
                elif i and part.name:
                    took[part.name].append(1000 * (now - last))
                part.name, last = name, now

            part.name = None
            part("gather")
            if once:
                mb = ready.minibatch(i, idx)
            else:
                mb = ro.batch.index(idx)
                mb.update(plans[i])
            (act, lab), (old, adv, ret) = whole.index_select(1, idx).unbind(0), floats.index_select(1, idx).unbind(0)
            tr.opt.zero_grad(set_to_none=True)
            part("forward")
            o = model(mb)
            part("loss")
            if ppo5.LEAN_LOSS:
                total = ppo5._lean_total(ppo5.lean_losses(o, act, old, adv, ret, lab), 0.01)
            else:
                total = ppo._total(ppo.ppo_losses(o, act, old, adv, ret, lab), 0.01)[0]
            part("backward")
            total.backward()
            part("clip")
            ppo5._clip_grad_norm(tr.params, ppo.MAX_GRAD_NORM)
            part("adam")
            tr.opt.step()
            part("")
    if count is None:
        out["ms"] = {k: round(statistics.median(took[k]), 1) for k in PARTS}
        out["step ms"] = round(statistics.median(sum(x) for x in zip(*(took[k] for k in PARTS))), 1)
    return out


def _ask(model, batch, repeats: int) -> dict:
    """The chooser's call: operations on the GPU's path (inputs worked out in the pass, and on the CPU before it), and its
    time here on both paths."""
    from vespasian.model5 import inputs, net

    out = {}
    with torch.inference_mode(), as_on_a_gpu():
        model(batch, predict=False)                                         # makes the kept tables
        with Count() as c:
            model(batch, predict=False)
        out["operations"] = sum(c.n.values())
        if net.MERGE_INPUTS:
            ready = inputs.make_inputs(batch, "cpu")                        # as the actor does (Actor.cpu_inputs)
            with Count() as c:
                model(ready, predict=False)
            out["operations, inputs ready"] = sum(c.n.values())
    for name, path in (("GPU path ms", as_on_a_gpu), ("CPU path ms", contextlib.nullcontext)):
        with torch.inference_mode(), path():
            ms = []
            for _ in range(repeats):
                t0 = time.perf_counter()
                model(batch, predict=False)
                ms.append(1000 * (time.perf_counter() - t0))
        out[name] = round(statistics.median(ms), 1)
    return out


def measure(raw: list, steps: int, arch=None, any_size: bool = False, sizes=(100, 3), repeats: int = 15) -> dict:
    from vespasian.model5.batch import Batch5
    from vespasian.model5.net import make_model5
    from vespasian.selfplay.learner import rollout5_from_raw

    ro = rollout5_from_raw(raw)[0]
    out = {"decisions": len(ro), "rollout MB": sum(v.numel() * v.element_size() for v in ro.batch.values()) / 1e6}
    for name, arm in ARMS.items():
        with switches(arm):
            with as_on_a_gpu():
                c = Count()
                _steps(make_model5(1, arch, any_size=any_size), ro, 1, c)
                r = {"operations per step": {k: c.n[k] for k in PARTS}}
                r["operations per step"]["all"] = sum(c.n[k] for k in PARTS)
                r.update(_steps(make_model5(1, arch, any_size=any_size), ro, steps, None))
            play = make_model5(1, arch, any_size=any_size).eval()
            for n in sizes:
                b = Batch5({k: v[:n] for k, v in ro.batch.items() if not k.startswith("o_")})
                r[f"chooser, {n} positions"] = _ask(play, b, repeats)
            out[name] = r
    return out


def main(argv=None) -> int:
    from vespasian.bench.learner5 import _pick, real_pool

    ap = argparse.ArgumentParser(prog="python -m vespasian.bench.step_ops", description=__doc__.split("\n\n")[0])
    ap.add_argument("--positions", type=int, default=2000)
    ap.add_argument("--batch", type=int, default=8192)
    ap.add_argument("--steps", type=int, default=6)
    ap.add_argument("--threads", type=int, default=2)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)
    torch.set_num_threads(a.threads)
    r = measure(_pick(real_pool(a.positions, a.seed), a.batch, a.seed), a.steps)
    text = json.dumps({"torch_threads": a.threads, **r}, indent=1)
    if a.out:
        Path(a.out).write_text(text)
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
