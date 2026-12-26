"""The learner's speed switches measured alone, without games (by hand, on the Mac, while no training run is live;
docs/decisions.md, "Learner speed work"). chooser_trial --learner measures them in the whole system.

    python -m vespasian.bench.learner_trial probe --out DIR                                          (a few minutes)
        What single things cost on this GPU, on made-up data: a small kernel, the gradient clip and Adam on the real
        model's parameters (grouped, flat, PyTorch's fused one), whether a copy to the device waits for the work queued
        before it, attention written three ways, a joint option's parts by one-hot products or by index, the matched
        move's row out of four or alone. Explains the arms' result; decides nothing.
    python -m vespasian.bench.learner_trial alone --out DIR [--updates 3] [--arms today,default,...] [--facts verify]
        The real trainer (final configuration: full model, batch 8,192, the learner's 2 CPU threads) on real positions,
        one arm after the other from the same fresh weights on the same data:
            today                 every speed switch off (what has no switch stays: the kept constants, net.option_used)
            default               the code's defaults
            default+flat_adam, default+joint_gather, all    with the switches that wait for this trial
            today again           the first arm once more: how far two equal arms differ on this machine
        Per arm: a warm-up update, --updates counted ones, one with the GPU drained at every step's start (the step
        times) and one with it drained around every section (the split; draining makes it slower, so read its shares).
    python -m vespasian.bench.learner_trial compare DIR ...     what alone measured, side by side, and what it says

The rule for a switch: it is worth turning on only if its median update is faster than the default's by more than "today"
and "today again" differ (and than 1%), each of its updates beats each of the default's, and nothing went wrong. The arms
run in one fixed order, so a machine that heats up slows the later ones: read the heat column, and confirm a winner in the
whole system. Turning one on is a decision, not this tool's.

It refuses as chooser_trial does: exit 2 while anything of this project trains, checks or benches on this machine, for an
--out that is not empty or lies in a run's folder, and when such a process appears meanwhile.

    --smoke    the CPU, a tiny model and little data: tests the tool, measures nothing
"""
from __future__ import annotations

import argparse
import contextlib
import copy
import dataclasses
import gc
import json
import platform
import statistics
import sys
import time
from pathlib import Path

import torch

from vespasian.bench import chooser_trial
from vespasian.bench.chooser_trial import CONFIG, EXIT_REFUSED, GB, Refused, _rest, _thermal

SEED = 90_418
AGAIN = "today again"
ARMS = ("today", "default", "default+flat_adam", "default+joint_gather", "all", AGAIN)
LEAST = 0.01      # a smaller share of the update's time is never called a difference
SECTIONS = ("plan", "batch", "forward", "loss", "backward", "clip", "adam", "rest")


def speed_switches() -> dict:
    """The learner's options that change only its speed, as this process has them (not the samples per step)."""
    from vespasian.selfplay.learner import WHOLE_NUMBERS, learner_options

    return {k: v for k, v in learner_options().items() if k not in WHOLE_NUMBERS}


def arm_switches(arm: str, defaults: dict) -> dict:
    """Every speed switch's value in an arm."""
    if arm not in ARMS:
        raise Refused(f"unknown arm {arm!r} (known: {', '.join(ARMS)})")
    if arm in ("today", AGAIN):
        return dict.fromkeys(defaults, False)
    more = [k for k, v in defaults.items() if not v] if arm == "all" else arm.split("+")[1:]
    return {**defaults, **dict.fromkeys(more, True)}


def _sync(dev: torch.device) -> None:
    if dev.type == "mps":
        torch.mps.synchronize()


def _watch() -> None:
    live = chooser_trial.live_runs()
    if live:
        raise Refused("stopped: something of this project started meanwhile:\n  " + "\n  ".join(live))


# ---------------------------------------------------------------------------------------------- one arm
class Clock:
    """Times an update from outside: when each step starts, and (sections) the time in each section. The device is drained
    at every mark, so a kernel's time falls into the section that asked for it. A section inside another counts once."""

    def __init__(self, dev: torch.device, sections: bool):
        self.dev, self.sections = dev, sections
        self.t = dict.fromkeys(SECTIONS, 0.0)
        self.starts: list = []
        self.open: list = []
        self.last = self._now()

    def _now(self) -> float:
        _sync(self.dev)
        return time.perf_counter()

    def _mark(self) -> None:
        now = self._now()
        self.t[self.open[-1] if self.open else ("rest" if self.starts else "plan")] += now - self.last
        self.last = now

    def wrap(self, f, name: str):
        def timed(*a, **k):
            if name == "batch":
                self._mark()
                self.starts.append(self.last)
                if not self.sections:
                    return f(*a, **k)
            elif not self.sections:
                return f(*a, **k)
            else:
                self._mark()
            self.open.append(name)
            try:
                return f(*a, **k)
            finally:
                self._mark()
                self.open.pop()
        return timed

    @contextlib.contextmanager
    def on(self, trainer):
        """The trainer's parts wrapped, and put back."""
        from vespasian.model5.batch import Batch5
        from vespasian.model5.inputs import RolloutInputs
        from vespasian.train import ppo, ppo5

        opt, model = trainer.opt, trainer.model
        places = [(Batch5, "index", "batch"), (RolloutInputs, "minibatch", "batch"), (ppo, "ppo_losses", "loss"),
                  (ppo5, "lean_losses", "loss"), (torch.Tensor, "backward", "backward"),
                  (ppo5, "_clip_and_step", "clip")]
        was = [(o, a, getattr(o, a)) for o, a, _ in places]
        own = [(model, "forward", "forward"), (opt, "step", "adam")]
        own += [(opt, "step_flat", "adam")] if hasattr(opt, "step_flat") else []
        try:
            for o, a, name in places + own:
                setattr(o, a, self.wrap(getattr(o, a), name))
            self.last = self._now()
            yield self
            self._mark()
        finally:
            for o, a, f in was:
                setattr(o, a, f)
            for o, a, _ in own:                         # these were set on the object, over its class's
                vars(o).pop(a, None)

    def steps_ms(self) -> list:
        """Each step's time but the last one's, which ends with the update."""
        return [1e3 * (b - a) for a, b in zip(self.starts, self.starts[1:])]


def _weights(model) -> dict:
    return {k: v.detach().to("cpu", copy=True) for k, v in model.state_dict().items()}


def _arm(arm: str, switches: dict, base, data, o: dict, a, say) -> tuple[dict, dict]:
    """One arm -> its record and its last weights."""
    from vespasian.selfplay.learner import rollout5_from_raw, set_learner_options
    from vespasian.train.ppo5 import FastPPOTrainer

    dev = torch.device(o["device"])
    set_learner_options(switches)
    gc.collect()
    if dev.type == "mps":
        torch.mps.empty_cache()
    rest = _rest(a.wait_cool, say)
    trainer = FastPPOTrainer(copy.deepcopy(base).to(dev), o["ppo"], device=dev, amp=bool(o["amp"]),
                             compile=bool(o["compile"]), seed=a.seed)
    r = {"arm": arm, "switches": switches, "rest": rest, "prep_s": [], "update_s": [], "skipped": 0, "driver_gb": None,
         "allocated_gb": None}
    clock = None
    for k in range(a.updates + 3):
        _watch()
        t0 = time.perf_counter()
        ro = rollout5_from_raw(data.raw(k))[0]
        t1 = time.perf_counter()
        if k > a.updates:
            clock = Clock(dev, sections=k == a.updates + 2)
        with clock.on(trainer) if clock else contextlib.nullcontext():
            st = trainer.update(ro)
        _sync(dev)
        t2 = time.perf_counter()
        r["skipped"] += bool(st["skipped"])
        if k == 0:
            r["warmup_s"] = t2 - t1
        elif not clock:
            r["prep_s"].append(t1 - t0)
            r["update_s"].append(t2 - t1)
        elif not clock.sections:
            ms = clock.steps_ms()
            r["steps"], r["before_steps_ms"] = len(clock.starts), 1e3 * clock.t["plan"]
            r["first_step_ms"], r["step_ms"] = ms[0], statistics.median(ms[1:])
        else:
            n = len(clock.starts)
            r["sections_ms"] = {s: 1e3 * t / (1 if s == "plan" else n) for s, t in clock.t.items()}
        if dev.type == "mps":
            for key, now in (("driver_gb", torch.mps.driver_allocated_memory()),
                             ("allocated_gb", torch.mps.current_allocated_memory())):
                r[key] = max(r[key] or 0.0, now / GB)
    r["last_stats"] = {k: st[k] for k in ("policy_loss", "value_loss", "pred_loss", "approx_kl", "grad_norm")}
    r["fallbacks"] = dict(getattr(trainer.opt, "fallbacks", {}))
    r["thermal"] = _thermal()
    say(f"{arm}: {statistics.median(r['update_s']):.2f} s per update, {r['step_ms']:.0f} ms per step, {r['thermal']}")
    return r, _weights(trainer.model)


def alone(a, say=lambda m: print(m, flush=True)) -> dict:
    """Every arm -> the record (also DIR/summary.json, written after each arm)."""
    from vespasian import envlog
    from vespasian.bench.learner5 import _Data, _weights_diff
    from vespasian.league import model_api, versions
    from vespasian.ops import run, runcfg
    from vespasian.ops.procs import atomic_json
    from vespasian.selfplay.learner import set_learner_options

    out, defaults = Path(a.out).resolve(), speed_switches()
    arms = {x: arm_switches(x, defaults) for x in (a.arms.split(",") if a.arms else ARMS)}
    o = run.trainer_options(json.loads(CONFIG.read_text())["config"])
    positions = a.positions
    if a.smoke:
        o.update(model_config=model_api.tiny_config(), device="cpu",
                 ppo=dataclasses.replace(o["ppo"], batch_size=1536))
    elif o["device"] != model_api.play_device():
        raise Refused(f"the final configuration trains on {o['device']!r}, which this machine does not have (--smoke "
                      f"tests the tool on the CPU)")
    chooser_trial.refuse(out, [])
    out.mkdir(parents=True, exist_ok=True)
    s = {"what": "alone", "complete": False, "error": None, "smoke": bool(a.smoke), "updates": a.updates, "seed": a.seed,
         "positions": positions, "facts": a.facts, "device": o["device"], "amp": o["amp"], "compile": o["compile"],
         "ppo": dataclasses.asdict(o["ppo"]), "model_config": o["model_config"], "defaults": defaults,
         "builds": runcfg.live_builds(chooser_trial.ROOT), "software": versions._software(), "machine": platform.platform(),
         "environment": envlog.snapshot() if sys.platform == "darwin" else None, "arms": []}
    threads = torch.get_num_threads()
    try:
        say(f"making {positions} positions")
        data = _Data("full5", o["ppo"].batch_size, a.seed, positions, facts=a.facts)
        base = model_api.build(o["model_config"], a.seed)
        torch.set_num_threads(2)                                                        # the learner process's
        first = None
        for arm, switches in arms.items():
            r, w = _arm(arm, switches, base, data, o, a, say)
            first = first or w
            r["weights_from_first_arm"] = _weights_diff(first, w)[0]
            s["arms"].append(r)
            atomic_json(out / "summary.json", s)
        s["complete"] = True
    except BaseException as e:
        s["error"] = f"{type(e).__name__}: {e}"
        raise
    finally:
        torch.set_num_threads(threads)
        set_learner_options(defaults)
        atomic_json(out / "summary.json", s)
    return s


# ---------------------------------------------------------------------------------------------- the probe
def _median_ms(f, dev, reps: int, warm: int = 2) -> float:
    for _ in range(warm):
        f()
    _sync(dev)
    ts = []
    for _ in range(reps):
        t = time.perf_counter()
        f()
        _sync(dev)
        ts.append(time.perf_counter() - t)
    return 1e3 * statistics.median(ts)


def _probe_kernels(dev, quick, reps) -> dict:
    n = 100 if quick else 3000
    xs = [torch.randn(224, device=dev) for _ in range(n)]
    one = torch.randn(224 * n, device=dev)
    m, idx = torch.randn(64, 64, device=dev), torch.randint(0, 64, (64,), device=dev)
    each = {"add_ on 224 numbers": lambda x: x.add_(1.0), "clone of 224": lambda x: x.clone(),
            "norm of 224": torch.linalg.vector_norm, "64 x 64 product": lambda x: m @ m,
            "64 rows by index": lambda x: m.index_select(0, idx)}
    out = {f"{k}, us": 1e3 * _median_ms(lambda f=f: [f(x) for x in xs], dev, 5, 1) / n for k, f in each.items()}
    out[f"all {n} add_ as one tensor, us"] = 1e3 * _median_ms(lambda: one.add_(1.0), dev, reps)
    return out


def _probe_optimiser(dev, config, reps) -> dict:
    from vespasian.league import model_api
    from vespasian.train.flatadam import FlatAdam
    from vespasian.train.ppo5 import MAX_GRAD_NORM, _clip_and_step

    kinds = {"grouped (today)": lambda ps: torch.optim.Adam(ps, lr=3e-4, foreach=True),
             "flat (flat_adam)": lambda ps: FlatAdam(ps, lr=3e-4),
             "PyTorch's fused (other last bits, for information)": lambda ps: torch.optim.Adam(ps, lr=3e-4, fused=True)}
    out = {}
    for name, make in kinds.items():
        params = list(model_api.build(config, 1).to(dev).parameters())
        g = torch.Generator().manual_seed(0)
        grads = [(torch.randn(p.shape, generator=g) * 1e-3).to(dev) for p in params]

        def step():
            for p, x in zip(params, grads):
                p.grad = x
            _clip_and_step(params, opt, MAX_GRAD_NORM)
        try:
            opt = make(params)
            out[f"{name}, ms"] = _median_ms(step, dev, reps)
        except (RuntimeError, ValueError) as e:                  # a kernel this device does not have
            out[name] = f"{type(e).__name__}: {e}"
    return out


def _probe_copy(dev, quick, reps) -> dict:
    n = 256 if quick else 2048
    w, small = torch.randn(n, n, device=dev), torch.arange(8000)

    def busy():
        y = w
        for _ in range(6):
            y = y @ w * 1e-3
        return y

    def asked(f):
        ts = []
        for _ in range(reps):
            _sync(dev)
            t = time.perf_counter()
            f()
            ts.append(time.perf_counter() - t)
        return 1e3 * statistics.median(ts)
    return {"6 products asked for, ms": asked(busy), "the same and a small copy to the device, ms": asked(lambda: (busy(), small.to(dev))),
            "the 6 products done, ms": _median_ms(busy, dev, reps)}


def _probe_ways(dev, quick, reps) -> dict:
    """The same maths written several ways, at the full model's sizes, forward and backward."""
    b = 32 if quick else 512
    h, t, d = 7, 20, 32
    q, k, v = (torch.randn(b, h, t, d, device=dev, requires_grad=True) for _ in range(3))
    head = torch.arange(h * t, device=dev) // t

    def wide():
        x, y, z = (u.reshape(b, h * t, d) for u in (q, k, v))
        s = (torch.bmm(x, y.transpose(1, 2)) * d ** -0.5).masked_fill(head[:, None] != head[None, :], float("-inf"))
        return torch.bmm(torch.softmax(s, dim=-1), z)

    n, s = 384, 26
    ix = torch.randint(0, s, (b, n, 2), device=dev)
    ta, tb = (torch.randn(b, s, 17, device=dev, requires_grad=True) for _ in range(2))
    ar = torch.arange(s, device=dev)

    def one_hot():
        ha, hb = ((ix[..., i].unsqueeze(-1) == ar).float() for i in (0, 1))
        both = (torch.bmm(ha, torch.bmm(ta[..., 1:], tb[..., 1:].transpose(1, 2))) * hb).sum(-1)
        return torch.bmm(ha, ta[..., :1]).squeeze(-1) + torch.bmm(hb, tb[..., :1]).squeeze(-1) + both

    def by_index():
        i, j = ix[..., 0], ix[..., 1]
        both = torch.bmm(ta[..., 1:], tb[..., 1:].transpose(1, 2)).reshape(b, s * s).gather(1, i * s + j)
        return ta[..., 0].gather(1, i) + tb[..., 0].gather(1, j) + both

    rows, p = 48 * b, 16 * b
    mv = torch.randn(rows, 224, device=dev, requires_grad=True)
    base, j = torch.randint(0, rows // 4, (p,), device=dev) * 4, torch.randint(0, 4, (p,), device=dev)
    four = torch.arange(4, device=dev)
    ok = (four[None, :] == j[:, None]).unsqueeze(-1)
    ways = {"attention": {"written out (today)": lambda: torch.softmax((q @ k.transpose(-1, -2)) * d ** -0.5, dim=-1) @ v,
                          "scaled_dot_product_attention": lambda: torch.nn.functional.scaled_dot_product_attention(q, k, v),
                          "one wide product": wide},
            "joint parts": {"one-hot products (today)": one_hot, "index reads (joint_gather)": by_index},
            "matched move": {"four masked rows": lambda: torch.where(
                ok, mv.index_select(0, (base[:, None] + four).reshape(-1)).reshape(p, 4, 224),
                torch.zeros((), device=dev)).sum(1), "its one row (props_single)": lambda: mv.index_select(0, base + j)}}
    return {f"{what}: {name}, ms": _median_ms(lambda f=f: f().sum().backward(), dev, reps)
            for what, fs in ways.items() for name, f in fs.items()}


def probe(a, say=lambda m: print(m, flush=True)) -> dict:
    from vespasian.league import model_api
    from vespasian.ops import run
    from vespasian.ops.procs import atomic_json

    o = run.trainer_options(json.loads(CONFIG.read_text())["config"])
    dev = torch.device("cpu" if a.smoke else o["device"])
    if not a.smoke and o["device"] != model_api.play_device():
        raise Refused(f"the final configuration trains on {o['device']!r}, which this machine does not have (--smoke "
                      f"tests the tool on the CPU)")
    out = Path(a.out).resolve()
    chooser_trial.refuse(out, [])
    out.mkdir(parents=True, exist_ok=True)
    reps = 3 if a.smoke else 30
    config = model_api.tiny_config() if a.smoke else o["model_config"]
    s = {"what": "probe", "smoke": bool(a.smoke), "device": str(dev), "torch": torch.__version__, "thermal": [_thermal()]}
    for name, f in (("small kernels", lambda: _probe_kernels(dev, a.smoke, reps)),
                    ("clip and Adam on the model's parameters", lambda: _probe_optimiser(dev, config, reps)),
                    ("does a copy to the device wait", lambda: _probe_copy(dev, a.smoke, reps)),
                    ("the same maths, forward and backward", lambda: _probe_ways(dev, a.smoke, reps))):
        _watch()
        s[name] = f()
        say(name)
        for k, v in s[name].items():
            say(f"    {k:<66}{v if isinstance(v, str) else format(v, '.2f')}")
        atomic_json(out / "probe.json", s)
    s["thermal"].append(_thermal())
    atomic_json(out / "probe.json", s)
    return s


# ---------------------------------------------------------------------------------------------- side by side
def _says(s: dict) -> list:
    """What one `alone` says, in words."""
    arms = {r["arm"]: r for r in s["arms"]}
    med = {k: statistics.median(r["update_s"]) for k, r in arms.items()}
    out = []
    if s["smoke"]:
        out.append("! a smoke run: it measures nothing")
    if not s["complete"]:
        out.append(f"! it did not run to its end: {s['error']}")
    for k, r in arms.items():
        if r["skipped"]:
            out.append(f"! {k}: {r['skipped']} updates skipped as non-finite")
        if r["fallbacks"]:
            out.append(f"! {k}: the flat Adam fell back: {r['fallbacks']}")
    if "today" not in med or AGAIN not in med:
        return out + ["No verdict: it takes both \"today\" arms to know what this machine's noise is."]
    gap = abs(med[AGAIN] - med["today"])
    noise = max(gap, LEAST * med["today"])
    out.append(f"Two equal arms differ by {gap:.2f} s per update. A difference counts when it is larger than that and than "
               f"{LEAST:.0%}, and every counted update of one arm beats every one of the other.")
    for name, base in [("default", "today")] + [(k, "default") for k in ARMS[2:5]]:
        if name in med and base in med:
            gain = med[base] - med[name]
            bad = arms[name]["skipped"] or arms[name]["fallbacks"]
            new, old = arms[name]["update_s"], arms[base]["update_s"]
            word = ("faster" if gain > noise and max(new) < min(old) and not bad else
                    "slower" if -gain > noise and min(new) > max(old) else "no difference shown")
            out.append(f"{name} against {base}: {-100 * gain / med[base]:+.1f}% time per update, {word}"
                       f"{' (but see above)' if bad else ''}")
    if s["device"] != "cpu":
        out.append(f"The weights of {AGAIN!r} end {arms[AGAIN]['weights_from_first_arm']:.1e} from today's: the GPU's own "
                   f"drift, which the other arms' weights are read against.")
    return out


def compare(dirs) -> str:
    """A table per folder: a row per arm."""
    out = []
    for d in dirs:
        p = Path(d) / "summary.json"
        if not p.is_file():
            raise Refused(f"{p}: no such summary (did `alone` finish an arm?)")
        s = json.loads(p.read_text())
        if s.get("what") != "alone":
            raise Refused(f"{p} is not what `learner_trial alone` writes")
        out += [f"{Path(d).name}: {s['ppo']['batch_size']} decisions per update on {s['device']}, {s['updates']} counted",
                f"{'':<22}{'s/update':>9}{'(min-max)':>15}{'prep s':>8}{'ms/step':>9}{'first':>7}{'driver GB':>10}"
                f"{'weights':>9}  heat"]
        for r in s["arms"]:
            u, gb = r["update_s"], r["driver_gb"]
            out.append(f"{r['arm']:<22}{statistics.median(u):>9.2f}{f'{min(u):.2f}-{max(u):.2f}':>15}"
                       f"{statistics.median(r['prep_s']):>8.2f}{r['step_ms']:>9.1f}{r['first_step_ms']:>7.0f}"
                       f"{'-' if gb is None else f'{gb:.1f}':>10}{r['weights_from_first_arm']:>9.1e}  {r['thermal']}")
        out.append(f"{'split, ms per step':<22}" + "".join(f"{x:>9}" for x in SECTIONS[1:]) + f"{'plan, once':>12}")
        for r in s["arms"]:
            out.append(f"{r['arm']:<22}" + "".join(f"{r['sections_ms'][x]:>9.1f}" for x in SECTIONS[1:])
                       + f"{r['sections_ms']['plan']:>12.1f}")
        out += [*_says(s), ""]
    return "\n".join(out)


# ---------------------------------------------------------------------------------------------- command line
def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="python -m vespasian.bench.learner_trial",
                                 description="The learner's speed switches measured alone.")
    sub = ap.add_subparsers(dest="what", required=True)
    for name, text in (("probe", "what single things cost on this GPU"), ("alone", "every arm on the real trainer")):
        r = sub.add_parser(name, help=text)
        r.add_argument("--out", required=True, help="a new folder")
        r.add_argument("--smoke", action="store_true", help="the CPU, tiny and short: tests the tool")
    r.add_argument("--updates", type=int, default=3, help="counted updates per arm")
    r.add_argument("--arms", help=f"some of: {','.join(ARMS)}")
    r.add_argument("--positions", type=int, help="distinct real positions the batches are drawn from")
    r.add_argument("--wait-cool", type=float, help="seconds of rest before every arm")
    r.add_argument("--facts", choices=("verify", "production"), default="verify",
                   help="how the calculator is loaded for the positions (verify: also a build not approved yet)")
    r.add_argument("--seed", type=int, default=SEED)
    c = sub.add_parser("compare", help="what alone measured")
    c.add_argument("dirs", nargs="+")
    return ap


def main(argv=None) -> int:
    a = parser().parse_args(argv)
    try:
        if a.what == "compare":
            print(compare(a.dirs))
        elif a.what == "probe":
            probe(a)
        else:
            for k, real, smoke in (("positions", 3000, 100), ("wait_cool", 60.0, 0.0)):
                if getattr(a, k) is None:
                    setattr(a, k, smoke if a.smoke else real)
            if a.updates < 1 or a.positions < 1 or a.wait_cool < 0:
                raise Refused("--updates and --positions must be 1 or more, --wait-cool 0 or more")
            alone(a)
            print(compare([a.out]))
        return 0
    except Refused as e:
        print(f"refused: {e}", file=sys.stderr)
        return EXIT_REFUSED


if __name__ == "__main__":
    raise SystemExit(main())
