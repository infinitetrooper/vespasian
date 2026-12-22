"""Resume and rollback on the Mac's GPU, full-size model, adaptive learning rate that has already moved (by hand, about 8
minutes of GPU; never run by `verify`; tests/phase7/test_gpu_resume.py runs it when VESPASIAN_GPU_TESTS=1).

    python -m vespasian.bench.gpu_resume run OUT [--updates-after 2] [--tiny]

What is real: the final configuration's trainer settings (config/final-run-config.json through ops.run.trainer_options:
fp32, eager, batch 8,192, adaptive rate), Trainer5 with its learner process, the shared-memory ring, snapshot() / load(),
league.loop.League with ops.ckpt.RollingStore (the write, the resume, the promotion, the rollback) and the witness of 7.2.
What is not: no training game is played. FedTrainer5 puts the same fixed batches (real positions, bench.learner5.real_pool)
into the ring; the gate results are scripted (league.scripted.ScriptedPlayer). K is 1 update per check.

Every arm is a new process with its own new learner process, one after another:
    whole-a   fresh start; updates 1, 2; check 2 promotes V1 and commits checkpoint C (copied aside); updates 3, 4 = the
              uninterrupted continuation; checks 3 and 4 are below 45%, so check 4 rolls back to V1 (its own rate); updates
              5, 6 train on update 3's and 4's batches again = the continuation after a rollback
    whole-b   fresh start, updates 1 to 4 again: the GPU's own drift between two uninterrupted runs
    resume-1, resume-2   resume from C, updates 3, 4 (two of them: the drift between two runs from the very same state)
    resume-as-is         one update without lining up the shuffle generator (below): what a real resume does
    control-guard        a resume whose load puts the starting rate back: the loop must refuse it
    control-rate         C edited to hold the starting rate in both places (so the guard cannot see it): the witness must
                         differ, and one update shows how large a lost rate looks beside the drift

The learner's minibatch shuffle generator (PPOTrainer.gen) is NOT in a checkpoint: a new learner process starts it from
the run's seed again, a rollback leaves it where it is. The tool records its state after every update, reports this
(`shuffle_generator`), and in the arms that are compared number by number sets it to the recorded state first (and skips
the prediction-share measurement a new process makes on its first update, which draws from it), so that a difference in
the numbers can only come from what was saved and loaded.

No tolerance is set: the report gives every distance beside the drift. `exact` (saved == loaded) and the controls are yes or no.
"""
from __future__ import annotations

import argparse
import json
import os
import pickle
import shutil
import subprocess
import sys
import time
from pathlib import Path

import torch

ROOT = Path(__file__).resolve().parents[2]
SEED = 71_207
STEPS = 32                     # decisions per ring record
OPTIONS = "VESPASIAN_GPU_RESUME_OPTIONS"
ARMS = ("whole-a", "whole-b", "resume-1", "resume-2", "resume-as-is", "control-guard", "control-rate")
SHORT = ("resume-as-is", "control-rate")      # one update is enough to show their size


def verify_running() -> list:
    out = subprocess.run(["ps", "-Ao", "pid,command"], capture_output=True, text=True).stdout
    found = []
    for line in out.splitlines():
        t = line.split()
        if len(t) > 3 and "python" in t[1].lower() and any(a == "-m" and b.split(".")[:2] == ["vespasian", "verify"]
                                                           for a, b in zip(t[2:6], t[3:7])):
            found.append(line.strip()[:200])
    return found


def _stop_if_verify_runs() -> None:
    if verify_running():
        raise SystemExit(f"a vespasian.verify run is active, the GPU is not ours: {verify_running()}")


# ---------------------------------------------------------------------------------------------- the learner, traced
def traced_learner_main(spec, ring_handle, ctl, msgq) -> None:
    """selfplay.learner.learner_main itself, with the fast trainer recording its shuffle generator after every update."""
    from vespasian.selfplay import learner
    from vespasian.train import ppo5

    opt = json.loads(os.environ[OPTIONS])
    base = ppo5.FastPPOTrainer
    states: list = []

    class Traced(base):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            states.append(self.gen.get_state().clone())        # as the production code starts it
            if opt.get("gen_from"):
                self.gen.set_state(torch.load(opt["gen_from"], weights_only=True)[opt["gen_index"]])
            self._save()

        def _save(self):
            torch.save(states, opt["trace"])

        def update(self, rollout, measure_share=False):
            back = opt.get("rewind", {}).get(str(self.updates))
            if back is not None:
                self.gen.set_state(states[back])
            r = super().update(rollout, measure_share=measure_share and not opt.get("gen_from"))
            states.append(self.gen.get_state().clone())
            self._save()
            return r

    ppo5.FastPPOTrainer = Traced
    learner.learner_main(spec, ring_handle, ctl, msgq)


# ---------------------------------------------------------------------------------------------- the trainer, fed
def _trainer_class():
    from vespasian.league.trainer5 import Trainer5

    class FedTrainer5(Trainer5):
        """Trainer5 without games: resume() and pause() start and stop no bridge; an update's batch comes from a file."""

        batches: list = []
        order: list = []             # the batch of each update (0-based over the run)
        lose_rate = False

        def resume(self) -> None:
            self.paused = False

        def pause(self) -> None:
            if not self.paused:
                self._hold()
                self.paused = True

        def train_updates(self, n: int) -> dict:
            assert not self.paused
            for _ in range(int(n)):
                _stop_if_verify_runs()
                for payload in self.batches[self.order[self.updates]]:
                    assert self.ring.put(payload, STEPS)
                want = self.learner.updates() + 1
                self.learner.set_until(want)
                self.learner.resume()
                while self.learner.updates() < want:
                    self.learner.check()
                    time.sleep(0.02)
                self._observe()
                self._refresh()
                self._read_losses()
                for _g in range(7):                   # the counters a real run moves
                    pick = self.mix.next_game()
                    if pick["opponent"] != "self":
                        self.mix.record(pick["opponent"], 1.0 if self.game_no % 2 else 0.0)
                    self.game_no += 1
                    self.games += 1
                    self.training_seeds_checked += 3
                    self.feed_counts["train_self"] = self.feed_counts.get("train_self", 0) + 1
                self._decisions_base += self.bs
                self.draws += 1
                if self.updates == 1:
                    self.guard.record("planted by gpu_resume: one not-a-number trigger to restore")
            return {"updates": int(n), "games": 7 * int(n), "skipped": 0}

        def load(self, weights, optimizer_state) -> None:
            if self.lose_rate:
                optimizer_state = dict(optimizer_state, param_groups=[dict(g, lr=self.ppo_cfg.lr) for g in
                                                                      optimizer_state["param_groups"]])
            super().load(weights, optimizer_state)

    return FedTrainer5


def _settings(tiny: bool) -> dict:
    """The final configuration's trainer settings; tiny: the smallest model and batch on the CPU (tests the tool)."""
    from vespasian.league import model_api
    from vespasian.ops import run

    cfg = json.loads((ROOT / "config" / "final-run-config.json").read_text())["config"]
    run.check_lr_settings(cfg)
    o = run.trainer_options(cfg)
    if tiny:
        import dataclasses

        o.update(model_config=model_api.tiny_config(), device="cpu", ppo=dataclasses.replace(o["ppo"], batch_size=1024))
    return o


def make_batches(out: Path, count: int, batch: int, positions: int) -> None:
    from vespasian.bench.learner5 import _pick, real_pool
    from vespasian.model5.pack import pack5

    pool = real_pool(positions, SEED)
    res = []
    for k in range(count):
        raw = _pick(pool, batch, SEED + 1000 * k)
        res.append([pack5(*[list(c) for c in zip(*raw[i:i + STEPS])]) for i in range(0, batch, STEPS)])
    (out / "batches.pkl").write_bytes(pickle.dumps(res, protocol=5))


# ---------------------------------------------------------------------------------------------- one arm
def _differences(a, b, at="") -> list:
    """Every place where two nested states are not exactly equal (type, dtype, shape and bits)."""
    if isinstance(a, torch.Tensor) and isinstance(b, torch.Tensor):
        x, y = a.detach().cpu(), b.detach().cpu()
        same = x.dtype == y.dtype and x.shape == y.shape and torch.equal(x, y)
        return [] if same else [at]
    if isinstance(a, dict) and isinstance(b, dict):
        if {str(k) for k in a} != {str(k) for k in b}:
            return [f"{at} keys"]
        return [d for k in a for d in _differences(a[k], b[k], f"{at}.{k}")]
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        if len(a) != len(b):
            return [f"{at} length"]
        return [d for i, (x, y) in enumerate(zip(a, b)) for d in _differences(x, y, f"{at}[{i}]")]
    return [] if type(a) is type(b) and a == b else [at]


def _rate(snap) -> float:
    from vespasian.train.ppo import saved_lr

    return saved_lr(snap["optimizer"])


def arm(out: Path, name: str, after: int, tiny: bool) -> dict:
    """One arm in this (new) process -> its record, also written to out/<name>.json; states in out/states/."""
    from vespasian.league import loop, versions
    from vespasian.league.scripted import ScriptedPlayer
    from vespasian.ops import resume
    from vespasian.ops.ckpt import RollingStore
    from vespasian.selfplay import learner

    _stop_if_verify_runs()
    torch.set_num_threads(2)
    saved, states = out / "saved", out / "states"
    states.mkdir(exist_ok=True)
    whole = name.startswith("whole")
    run_dir = out / name
    aligned = name.startswith("resume-") and name != "resume-as-is" or name == "control-rate"
    opt = {"trace": str(out / f"{name}-generator.pt")}
    if name == "whole-a":
        opt["rewind"] = {str(2 + after): 2}
    if aligned:
        opt.update(gen_from=str(out / "whole-a-generator.pt"), gen_index=2)
    os.environ[OPTIONS] = json.dumps(opt)
    learner.learner_main = traced_learner_main
    rec: dict = {"arm": name, "pid": os.getpid(), "skipped": 0}
    if not whole:
        shutil.copytree(saved, run_dir)
        meta, payload = RollingStore(run_dir / "rolling").latest()
        if name == "control-rate":
            start = _settings(tiny)["ppo"].lr
            for g in payload["trainer"]["optimizer"]["param_groups"]:
                g["lr"] = start
            payload["trainer"]["state"]["lr"] = start
            RollingStore(run_dir / "rolling").write(payload)
    o = _settings(tiny)
    tr = _trainer_class()(run_dir, SEED, **o)
    try:
        rec["learner_pid"] = tr.learner.proc.pid
        rec["settings"] = {"device": tr.device, "amp": tr.amp, "compile": tr.compile, "params": tr.params,
                           "ppo": dict(vars(tr.ppo_cfg)), "torch": str(torch.__version__)}
        tr.batches = pickle.loads((out / "batches.pkl").read_bytes())
        tr.order = list(range(2 + after)) + list(range(2, 2 + after))
        tr.lose_rate = name == "control-guard"
        steps: list = []

        class Hooks(loop.LoopHooks):
            def after_chunk(self, league, info):
                snap = tr.snapshot()
                torch.save(snap, states / f"{name}-u{info['step']}.pt")
                steps.append({"step": info["step"], **{k: tr.losses[k] for k in (
                    "policy", "value", "pred", "entropy", "approx_kl", "clip_frac", "lr", "lr_next", "lr_change")}})
                rec["skipped"] = tr.skipped

            def on_check(self, league, r):
                if name == "whole-a" and r["check"] == 2:
                    saved.mkdir()
                    shutil.copytree(league.store.dir, saved / "rolling")
                    for f in ("league.json", "run-history.json", "ratings.json"):
                        if (run_dir / f).exists():
                            shutil.copy2(run_dir / f, saved / f)
                    rec["saved_at"] = {"updates": tr.updates, "rate": tr.lr, "best": league.best}
                if r["actions"] == ["rollback"]:
                    before = torch.load(states / f"{name}-u{tr.updates}.pt", weights_only=True)
                    v = league._version_path(league.best)
                    vm = torch.load(v, map_location="cpu", weights_only=True)["weights"]
                    vo, live = versions.load_optimizer_state(v), tr.snapshot()
                    rec["rollback"] = {
                        "check": r["check"], "to": league.best, "rate_before": _rate(before), "rate_version": _rate(
                            {"optimizer": vo}), "rate_live": tr.learner_hparams()["param_group_lrs"],
                        "weights_differ": _differences(vm, live["weights"]),
                        "optimizer_differ": _differences(vo, live["optimizer"]),
                        "live_was_different": bool(_differences(before["weights"], live["weights"])),
                        "tensors": len(vm) + sum(len(s) for s in vo["state"].values()),
                        "against_the_state_when_promoted": _differences(
                            torch.load(out / "states" / "whole-a-u2.pt", weights_only=True)["optimizer"],
                            live["optimizer"]), "updates_kept": tr.updates}

        script = {2: 0.6, 3: 0.4} | {2 + after: 0.4} | {1 + after: 0.4}
        ppo = tr.ppo_cfg
        cfg = loop.LoopConfig(run_seed=SEED, k_updates=1, pairs=10, eval_pairs=1, rating_pairs=1, model_config=tr.config,
                              round_robin_pairs=0, top_choice=False, lr_bounds=(ppo.lr_min, ppo.lr_max))
        t0 = time.monotonic()
        try:
            lg = loop.League(run_dir, cfg, tr, player=ScriptedPlayer(tr, gate=script), hooks=Hooks(),
                             store=RollingStore(run_dir / "rolling", keep=3), config_hash="gpu-resume", witness=True)
        except loop.LeagueError as e:
            rec["refused"] = str(e)
            return rec
        if not whole:
            live = tr.snapshot()
            seq = lg.resumed_from["seq"]
            witness = resume.witness(saved, max(v["seq"] for v in RollingStore(saved / "rolling").valid()))
            was, now = payload["trainer"]["state"], tr.state()
            orig = torch.load(states / "whole-a-u2.pt", weights_only=True)
            rec["resumed"] = {
                "seq": seq, "updates": tr.updates, "rate_start": ppo.lr, "rate_saved": _rate(payload["trainer"]),
                "rate_live": tr.learner_hparams()["param_group_lrs"],
                "weights_differ": _differences(payload["trainer"]["weights"], live["weights"]),
                "optimizer_differ": _differences(payload["trainer"]["optimizer"], live["optimizer"]),
                "weights_differ_from_the_first_process": _differences(orig["weights"], live["weights"]),
                "optimizer_differ_from_the_first_process": _differences(orig["optimizer"], live["optimizer"]),
                "playing_model_differs": _differences(live["weights"], dict(tr.model.state_dict())),
                "tensors": len(live["weights"]) + sum(len(s) for s in live["optimizer"]["state"].values()),
                "witness_fields": len(witness),
                "witness_differ": [d["field"] for d in resume.compare(witness, resume.fields_of(lg))],
                "state_fields": sorted(set(was) - {"learner_updates"}),
                "state_differ": sorted(k for k in was if k != "learner_updates"
                                       and json.loads(json.dumps(now[k])) != was[k])}
        lg.run(checks=(2 + 2 * after if name == "whole-a" else 2 + after) if whole else 1 if name in SHORT else after)
        rec["seconds"] = round(time.monotonic() - t0, 1)
        rec["steps"] = steps
        rec["update_s"] = [round(json.loads(x)["update_s"], 1) for x in
                           (tr.tdir / "metrics.jsonl").read_text().splitlines()]
        return rec
    finally:
        tr.close()
        (out / f"{name}.json").write_text(json.dumps(rec, indent=1))


# ---------------------------------------------------------------------------------------------- the report
def distance(a: Path, b: Path) -> dict:
    """Two saved states: the largest and the root-mean-square weight difference, and the same for Adam's averages."""
    x, y = (torch.load(p, weights_only=True) for p in (a, b))

    def flat(s, what):
        if what == "weights":
            ts = [t for t in s["weights"].values() if t.is_floating_point()]
        else:
            ts = [st[what] for st in s["optimizer"]["state"].values()]
        return torch.cat([t.double().reshape(-1) for t in ts])

    out = {"rate": [_rate(x), _rate(y)]}
    for what in ("weights", "exp_avg", "exp_avg_sq"):
        d = flat(x, what) - flat(y, what)
        out[what] = {"max": float(d.abs().max()), "rms": float(d.pow(2).mean().sqrt())}
    return out


def _holds(state, t) -> bool:
    """Whether a nested state holds a tensor equal to t anywhere."""
    if isinstance(state, torch.Tensor):
        return state.dtype == t.dtype and state.shape == t.shape and torch.equal(state, t)
    if isinstance(state, (dict, list, tuple)):
        return any(_holds(v, t) for v in (state.values() if isinstance(state, dict) else state))
    return False


def report(out: Path, after: int) -> dict:
    from vespasian.ops.ckpt import RollingStore

    R = {n: json.loads((out / f"{n}.json").read_text()) for n in ARMS if (out / f"{n}.json").exists()}
    gens = {n: torch.load(out / f"{n}-generator.pt", weights_only=True) for n in R}
    S = out / "states"
    st = lambda n, u: S / f"{n}-u{u}.pt"                                                             # noqa: E731
    pairs: dict = {}
    for i in range(1, after + 1):
        u = 2 + i
        p = {"moved since the save": (st("whole-a", 2), st("whole-a", u)),
             "uninterrupted a vs b (from the start)": (st("whole-a", u), st("whole-b", u)),
             "resumed 1 vs resumed 2": (st("resume-1", u), st("resume-2", u)),
             "resumed 1 vs uninterrupted a": (st("resume-1", u), st("whole-a", u)),
             "resumed 2 vs uninterrupted a": (st("resume-2", u), st("whole-a", u)),
             "after the rollback vs uninterrupted a": (st("whole-a", u + after), st("whole-a", u)),
             "resumed as is (other shuffle) vs uninterrupted a": (st("resume-as-is", u), st("whole-a", u)),
             "starting rate vs uninterrupted a": (st("control-rate", u), st("whole-a", u))}
        pairs[f"update {i} after the save"] = {k: distance(*v) for k, v in p.items() if v[0].exists() and v[1].exists()}
    prefix = {f"update {u}": distance(st("whole-a", u), st("whole-b", u)) for u in (1, 2)}
    same = lambda a, b: bool(torch.equal(a, b))                                                      # noqa: E731
    r1, rb = R["resume-1"]["resumed"], R["whole-a"]["rollback"]
    exact_keys = ("weights_differ", "optimizer_differ", "weights_differ_from_the_first_process",
                  "optimizer_differ_from_the_first_process", "playing_model_differs", "witness_differ", "state_differ")
    ctl = R["control-rate"]["resumed"]
    out_ = {
        "exact": {
            "resume": all(not R[n]["resumed"][k] for n in ("resume-1", "resume-2", "resume-as-is") for k in exact_keys)
            and r1["rate_live"] == [r1["rate_saved"]],
            "first_update_trained_at_the_saved_rate": all(
                R[n]["steps"][0]["lr"] == R[n]["resumed"]["rate_saved"] for n in ("resume-1", "resume-2", "resume-as-is"))
            and R["whole-a"]["steps"][2 + after]["lr"] == rb["rate_version"],
            "rate_had_moved": r1["rate_saved"] != r1["rate_start"],
            "rollback": not (rb["weights_differ"] or rb["optimizer_differ"] or rb["against_the_state_when_promoted"])
            and rb["rate_live"] == [rb["rate_version"]] and rb["live_was_different"],
            "rollback_rate_differed": rb["rate_before"] != rb["rate_version"]},
        "controls": {"guard_refused": R["control-guard"].get("refused"),
                     "witness_saw": ctl["witness_differ"]},
        "shuffle_generator": {
            "saved_in_the_checkpoint": _holds(RollingStore(out / "saved" / "rolling").latest()[1], gens["whole-a"][2]),
            "new_process_continues_it": same(gens["resume-as-is"][0], gens["whole-a"][2]),
            "new_process_restarts_it_from_the_seed": same(gens["resume-as-is"][0], gens["whole-a"][0])},
        "no_update_skipped": all(r["skipped"] == 0 for r in R.values()),
        "drift_before_the_save (a vs b)": prefix, "distances": pairs, "arms": R}
    out_["ok"] = bool(all(out_["exact"].values()) and out_["controls"]["guard_refused"]
                      and set(ctl["witness_differ"]) == {"lr", "optimizer"} and out_["no_update_skipped"])
    (out / "report.json").write_text(json.dumps(out_, indent=1))
    return out_


def run(out, after: int = 2, tiny: bool = False, arms=ARMS, positions: int = 2000) -> dict:
    """Every arm, one process after another -> report() (also in out/report.json). The states are deleted at the end."""
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    _stop_if_verify_runs()
    if not (out / "batches.pkl").exists():
        make_batches(out, 2 + after, _settings(tiny)["ppo"].batch_size, positions)
    for n in arms:
        _stop_if_verify_runs()
        cmd = [sys.executable, "-m", "vespasian.bench.gpu_resume", "arm", str(out), "--name", n, "--updates-after",
               str(after)] + (["--tiny"] if tiny else [])
        subprocess.run(cmd, cwd=ROOT, check=True)
    r = report(out, after)
    for d in ("states", "saved", "batches.pkl", *arms):
        p = out / d
        shutil.rmtree(p) if p.is_dir() else p.unlink(missing_ok=True)
    return r


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m vespasian.bench.gpu_resume")
    ap.add_argument("what", choices=("run", "arm", "report"))
    ap.add_argument("out")
    ap.add_argument("--name", choices=ARMS)
    ap.add_argument("--updates-after", type=int, default=2)
    ap.add_argument("--tiny", action="store_true", help="the smallest model on the CPU (tests the tool itself)")
    a = ap.parse_args(argv)
    if a.what == "arm":
        r = arm(Path(a.out).resolve(), a.name, a.updates_after, a.tiny)
    else:
        r = (run(a.out, a.updates_after, a.tiny) if a.what == "run" else report(Path(a.out), a.updates_after))
        r = {k: v for k, v in r.items() if k != "arms"}
    print(json.dumps(r, indent=1), flush=True)
    return 0 if r.get("ok", True) else 1


if __name__ == "__main__":
    from vespasian.bench import gpu_resume      # the spawned learner finds traced_learner_main under its real name

    raise SystemExit(gpu_resume.main())
