"""The learner process: PPO updates on the self-play data in the ring, weight publishing, the not-a-number
guard and the training log (Phase 2; checks 2.2b in a real run, 2.7a-b, 2.9c-d, c9).

    LearnerProc(spec, ring, ctx).start()     spawns learner_main in its own process (spawn context); the
                                             actor's process keeps the bridge and inference
        .start_sha256                        sha256 of the weights the learner starts from (fresh random
                                             weights from the seed; check 2.3b compares it with make_model)
        .version()                           number of the latest published weights (0 = the start weights)
        .pause() / .resume()                 pause() returns once the learner is idle (between updates)
        .stop()                              finishes the current update, publishes, exits
        .check()                             raises LearnerError if the process died or reported an error
    learner_main(...)                        the loop: wait for batch_size decisions in the ring, take exactly
                                             batch_size (whole trajectories; the rest is kept for the next
                                             batch), one PPOTrainer.update with exactly 2 passes [B5],
                                             publish, log one metrics.jsonl row
    make_model(width, seed, kind="thin", arch=None) / weights_sha256(model) / save_weights / load_weights
    pack_samples(...) / unpack_samples(...)  the ring's record format: one trajectory's positions and arrays

Phase 5 (the full model on Rust frames; docs/verification/phase-5.md, part B):
    make_model(width, seed, kind="full5", arch)  vespasian.model5.net.make_model5(seed, arch) (width ignored)
    make_rollout5(payloads) -> (Rollout, mean entropy)   from pack5 ring records (vespasian.model5.pack): the batch
                                             is collate5 of the decoded wire blocks with the opponent arrays [C9]
                                             (opp_label -1 where there is no label)
    rollout5_from_samples(samples)           the same from unpack5's samples (what learner_main carries over)
    learner_main: spec["model"] ("thin" default, or "full5" with spec["arch"]) picks the model and the record
        format (pack_samples or pack5); spec["trainer"] ("fast" default = vespasian.train.ppo5.FastPPOTrainer, the
        learner speed-up with the maths unchanged; "reference" = PPOTrainer) picks the trainer. Both trainers give
        the same updates (check 5.14).

Every update logs a row in metrics.jsonl: update, training_s (the training clock: evaluation pauses don't
count), wall_s, decisions (total trained on), entropy (mean entropy in nats of the full policy that chose the
batch's moves, over its decisions, all of which are non-forced: 2.7b), train_entropy (the trainer's), nonfinite
(minibatches with NaN or infinity: 2.7a), skipped, the losses, pred_acc (pass 1 only: each minibatch scored
by weights that haven't trained on it yet), pred_acc_train (both passes), grad_share (every 100 updates,
counting from update 0: 2.9d; None otherwise), approx_kl, clip_frac, grad_norm, update_s, version.

Health watch (added after the first 2.4 run, which went on for hours with every update thrown away; see
docs/verification/phase-2.md "2.4 run stopped for a defect"): SkipWatch follows the metrics rows; when every
update for HEALTH_SKIP_S seconds of training time in a row (30 minutes; spec "health_skip_s") was skipped as
non-finite, the learner stops itself, sends a "health_stop" message with the reason, and LearnerProc.check()
raises LearnerHealthStop with it, which ends the run early (run.py records ended_by "health_stop" and the
reason). One update that trains normally starts the count again.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import pickle
import queue
import time
import traceback
from pathlib import Path

import numpy as np
import torch

GRAD_SHARE_EVERY = 100   # thresholds2 "2.9d" every_updates
HEALTH_SKIP_S = 30 * 60  # health watch: stop after this much training time in a row of skipped updates

# compact dtypes for the ring (exact for the encoder's value ranges; restored to int64 by unpack)
_POS_INT16 = ("tok_cat", "mv_cat", "sopt", "opt_ix", "pv", "osopt", "oopt_ix", "opv")


class LearnerError(RuntimeError):
    pass


class LearnerHealthStop(LearnerError):
    """The health watch stopped the run (the message says why)."""


class SkipWatch:
    """Health watch over the learner's updates (training-clock seconds, as in metrics.jsonl).

    see(update, training_s, skipped) -> None, or the reason to stop: when every update since the end of the
    last update that trained (or since the start, training_s 0) was skipped as non-finite and that stretch
    has lasted at least limit_s seconds of training time. A normal update resets it."""

    def __init__(self, limit_s: float = HEALTH_SKIP_S):
        if not (isinstance(limit_s, (int, float)) and limit_s > 0):
            raise ValueError(f"limit_s must be a positive number of seconds, got {limit_s!r}")
        self.limit_s = float(limit_s)
        self.good_until_s = 0.0      # training time at the end of the last update that trained
        self.first_bad: int | None = None
        self.bad = 0

    def see(self, update: int, training_s: float, skipped: bool) -> str | None:
        if not skipped:
            self.good_until_s = float(training_s)
            self.first_bad, self.bad = None, 0
            return None
        if self.first_bad is None:
            self.first_bad = int(update)
        self.bad += 1
        stretch = float(training_s) - self.good_until_s
        if stretch < self.limit_s:
            return None
        return (f"health watch: every update from update {self.first_bad} to update {int(update)} ({self.bad} "
                f"updates, {stretch / 60:.1f} minutes of training time in a row) was skipped because its losses "
                f"or gradients were NaN or infinite, so the model stopped learning; the run stopped itself "
                f"(limit {self.limit_s / 60:g} minutes)")


# ---------------------------------------------------------------------------------------------- weights
MODEL_KINDS = ("thin", "full5")
TRAINERS = ("fast", "reference")


def make_model(width: int, seed: int, kind: str = "thin", arch=None):
    """Fresh random weights from the seed, on the CPU (the same in every process). kind "thin": Phase 2's ThinNet of
    that width; "full5": Phase 5's FullNet (vespasian.model5.net.make_model5(seed, arch); width is not used)."""
    if kind not in MODEL_KINDS:
        raise ValueError(f"unknown model kind {kind!r} (expected one of {MODEL_KINDS})")
    if kind == "full5":
        from vespasian.model5.net import make_model5
        return make_model5(seed=int(seed), arch=arch)
    if arch is not None:
        raise ValueError("arch is for the full model (kind 'full5')")
    from vespasian.model.net import ThinNet
    g = torch.random.get_rng_state()
    torch.manual_seed(int(seed))
    try:
        return ThinNet(width=int(width))
    finally:
        torch.random.set_rng_state(g)


def weights_sha256(model_or_state) -> str:
    sd = model_or_state.state_dict() if hasattr(model_or_state, "state_dict") else model_or_state
    h = hashlib.sha256()
    for k in sorted(sd):
        t = sd[k].detach().cpu().contiguous()
        h.update(k.encode())
        h.update(str(t.dtype).encode())
        h.update(str(tuple(t.shape)).encode())
        h.update(t.numpy().tobytes())
    return h.hexdigest()


def cpu_state(model) -> dict:
    return {k: v.detach().to("cpu", copy=True) for k, v in model.state_dict().items()}


def save_weights(state: dict, path) -> None:
    path = Path(path)
    tmp = path.with_name(path.name + f".tmp{os.getpid()}")
    torch.save(state, tmp)
    os.replace(tmp, path)


def load_weights(path) -> dict:
    return torch.load(path, map_location="cpu", weights_only=True)


# ---------------------------------------------------------------------------------------------- ring records
def pack_samples(positions, action, logp, value, adv, ret, opp_label, entropy) -> bytes:
    """One trajectory's samples -> bytes. positions: encoder Positions (opponent arrays filled where there is
    a label); the rest one number per position."""
    pos = []
    for p in positions:
        d = {}
        for name in ("tok_cat", "tok_num", "mv_cat", "mv_num", "mv_mask", "sopt", "opt_ix", "pv", "osopt",
                     "oopt_ix", "opv"):
            a = getattr(p, name)
            d[name] = a.astype(np.int16) if name in _POS_INT16 else a
        d["preview"] = bool(p.preview)
        pos.append(d)
    arr = {"action": np.asarray(action, dtype=np.int64), "logp": np.asarray(logp, dtype=np.float32),
           "value": np.asarray(value, dtype=np.float32), "adv": np.asarray(adv, dtype=np.float32),
           "ret": np.asarray(ret, dtype=np.float32), "opp_label": np.asarray(opp_label, dtype=np.int64),
           "entropy": np.asarray(entropy, dtype=np.float32)}
    return pickle.dumps((pos, arr), protocol=5)


def unpack_samples(payload: bytes) -> list[tuple]:
    """-> [(Position, action, logp, value, adv, ret, opp_label, entropy), ...]"""
    from vespasian.model.encoder import Position
    pos, arr = pickle.loads(payload)
    out = []
    for i, d in enumerate(pos):
        kw = {k: (v.astype(np.int64) if k in _POS_INT16 else v) for k, v in d.items()}
        out.append((Position(**kw), int(arr["action"][i]), float(arr["logp"][i]), float(arr["value"][i]),
                    float(arr["adv"][i]), float(arr["ret"][i]), int(arr["opp_label"][i]),
                    float(arr["entropy"][i])))
    return out


def _round_up(n: int, m: int) -> int:
    return max(m, (n + m - 1) // m * m)


def pad_batch(b, opt_mult: int = 64, slot_mult: int = 16):
    """Pads the option dimensions to multiples (padding = masked out), so torch.compile sees few shapes."""
    from vespasian.model.batch import OPT_PAD, EncodedBatch, _pad_dim
    N = _round_up(b.opt_ix.shape[1], opt_mult)
    P = _round_up(b.oopt_ix.shape[1], opt_mult)
    S = _round_up(b.sopt.shape[2], slot_mult)
    So = _round_up(b.osopt.shape[2], slot_mult)
    return EncodedBatch(
        tok_cat=b.tok_cat, tok_num=b.tok_num, mv_cat=b.mv_cat, mv_num=b.mv_num, mv_mask=b.mv_mask,
        preview=b.preview, sopt=_pad_dim(b.sopt, 2, S, OPT_PAD), opt_ix=_pad_dim(b.opt_ix, 1, N, 0),
        opt_mask=_pad_dim(b.opt_mask, 1, N, False), pv=_pad_dim(b.pv, 1, N, 0),
        osopt=_pad_dim(b.osopt, 2, So, OPT_PAD), oopt_ix=_pad_dim(b.oopt_ix, 1, P, 0),
        oopt_mask=_pad_dim(b.oopt_mask, 1, P, False), opv=_pad_dim(b.opv, 1, P, 0))


def make_rollout(samples, pad: bool):
    from vespasian.model.encoder import collate
    from vespasian.train.ppo import Rollout
    batch = collate([s[0] for s in samples])
    if pad:
        batch = pad_batch(batch)
    col = list(zip(*[s[1:] for s in samples]))
    ro = Rollout(batch=batch, actions=torch.tensor(col[0], dtype=torch.long),
                 old_logp=torch.tensor(col[1], dtype=torch.float32),
                 old_value=torch.tensor(col[2], dtype=torch.float32),
                 advantages=torch.tensor(col[3], dtype=torch.float32),
                 returns=torch.tensor(col[4], dtype=torch.float32),
                 opp_label=torch.tensor(col[5], dtype=torch.long))
    entropy = float(np.mean(col[6]))
    return ro, entropy


def rollout5_from_samples(samples):
    """unpack5 samples [(arrays, opp, action, logp, value, adv, ret, opp_label, entropy), ...] -> (Rollout with a
    Batch5 holding the opponent arrays, mean entropy). Positions without a label get no opponent rows (o_n = 0)."""
    from vespasian.model5.batch import collate5
    from vespasian.train.ppo import Rollout
    if not samples:
        raise ValueError("no samples")
    arrays = [s[0] for s in samples]
    opp = [s[1] if s[7] >= 0 else None for s in samples]
    batch = collate5(arrays, opp=opp)
    col = list(zip(*[s[2:] for s in samples]))
    ro = Rollout(batch=batch, actions=torch.tensor(col[0], dtype=torch.long),
                 old_logp=torch.tensor(col[1], dtype=torch.float32),
                 old_value=torch.tensor(col[2], dtype=torch.float32),
                 advantages=torch.tensor(col[3], dtype=torch.float32),
                 returns=torch.tensor(col[4], dtype=torch.float32),
                 opp_label=torch.tensor(col[5], dtype=torch.long))
    return ro, float(np.mean(col[6]))


def raw_samples5(payload) -> list:
    """One pack5 record -> [(block, n, opp, action, logp, value, adv, ret, opp_label, entropy), ...] without decoding
    the wire blocks (the learner's carry-over holds these: a block is about a fifth of its decoded arrays)."""
    from vespasian.model5.pack import unpack5_raw
    blocks, ns, opp, nums = unpack5_raw(payload)
    return [(blocks[i], ns[i], opp[i], int(nums["action"][i]), float(nums["logp"][i]), float(nums["value"][i]),
             float(nums["adv"][i]), float(nums["ret"][i]), int(nums["opp_label"][i]), float(nums["entropy"][i]))
            for i in range(len(blocks))]


def rollout5_from_raw(raw):
    """raw_samples5 samples -> (Rollout, mean entropy): each block decoded with vespasian.rsenc.wire.decode (the same
    decoder the actor used), then rollout5_from_samples."""
    from vespasian.rsenc import wire
    samples = []
    for b, n, *rest in raw:
        a = wire.decode(b)
        a.n = int(n)
        a.kind = "preview" if a["preview_mask"].any() else "turn"
        samples.append((a, *rest))
    return rollout5_from_samples(samples)


def make_rollout5(payloads):
    """pack5 ring records -> (Rollout, mean entropy) (see rollout5_from_samples)."""
    return rollout5_from_raw([s for p in payloads for s in raw_samples5(p)])


# ---------------------------------------------------------------------------------------------- the process
def training_s(clock) -> float:
    acc, start = clock[0].value, clock[1].value
    return acc + (time.monotonic() - start if start >= 0 else 0.0)


def learner_main(spec: dict, ring_handle, ctl: dict, msgq) -> None:
    """The learner process. spec: width, init_seed, trainer_seed, ppo (PPOConfig fields), batch_size,
    device, amp, compile, weights_path, metrics_path, threads; Phase 5: model ("thin" | "full5"), arch (full5),
    trainer ("fast" | "reference")."""
    from vespasian.config import FROZEN
    from vespasian.selfplay.ring import Ring
    from vespasian.train.ppo import PPO_PASSES, PPOConfig, PPOTrainer

    ring = None
    try:
        torch.set_num_threads(int(spec.get("threads", 2)))
        assert PPO_PASSES == FROZEN["ppo_passes"] == 2
        kind = spec.get("model", "thin")
        tname = spec.get("trainer", "fast")
        if tname not in TRAINERS:
            raise ValueError(f"unknown trainer {tname!r} (expected one of {TRAINERS})")
        model = make_model(spec["width"], spec["init_seed"], kind=kind, arch=spec.get("arch"))
        start_sha = weights_sha256(model)
        dev = spec["device"]
        model.to(dev)
        if tname == "fast":
            from vespasian.train.ppo5 import FastPPOTrainer as Trainer
        else:
            Trainer = PPOTrainer
        trainer = Trainer(model, PPOConfig(**spec["ppo"]), device=dev, amp=bool(spec["amp"]),
                          compile=bool(spec["compile"]), seed=int(spec["trainer_seed"]))
        if kind == "full5":
            unpack = raw_samples5
        else:
            unpack = unpack_samples
        wpath = Path(spec["weights_path"])
        save_weights(cpu_state(model), wpath)
        ctl["version"].value = 0
        msgq.put({"t": "start", "sha256": start_sha, "params": model.param_count(), "device": dev, "model": kind,
                  "trainer": tname})
        ring = Ring.attach(ring_handle)
        bs = int(spec["batch_size"])
        mfh = open(spec["metrics_path"], "a", encoding="utf-8")
        carry: list = []
        update = 0
        decisions = 0
        t_start = time.monotonic()
        watch = SkipWatch(float(spec.get("health_skip_s", HEALTH_SKIP_S)))
        stop, pause, idle = ctl["stop"], ctl["pause"], ctl["idle"]
        while not stop.is_set():
            if pause.is_set():
                idle.set()
                while pause.is_set() and not stop.is_set():
                    time.sleep(0.005)
                idle.clear()
                continue
            need = bs - len(carry)
            if need > 0:
                if ring.backlog() < need:
                    time.sleep(0.003)
                    continue
                for payload, _n in ring.get(need):
                    carry.extend(unpack(payload))
            samples, carry = carry[:bs], carry[bs:]
            t0 = time.monotonic()
            if kind == "full5":
                ro, entropy = rollout5_from_raw(samples)
            else:
                ro, entropy = make_rollout(samples, pad=bool(spec["compile"]))
            st = trainer.update(ro, measure_share=(update % GRAD_SHARE_EVERY == 0))
            if not st["skipped"]:
                save_weights(cpu_state(model), wpath)
                ctl["version"].value = update + 1
            decisions += len(samples)
            dt = time.monotonic() - t0
            ctl["last_update_s"].value = dt
            row = {"update": update, "training_s": round(training_s(ctl["clock"]), 3),
                   "wall_s": round(time.monotonic() - t_start, 3), "decisions": decisions,
                   "samples": st["samples"], "passes": st["passes"], "entropy": entropy,
                   "train_entropy": st["entropy"], "nonfinite": st["nonfinite"], "skipped": st["skipped"],
                   "policy_loss": st["policy_loss"], "value_loss": st["value_loss"], "pred_loss": st["pred_loss"],
                   "pred_acc": st["pred_acc_first_pass"], "pred_labels": st["pred_labels"],
                   "pred_acc_train": st["pred_acc"], "grad_share": st["grad_share"], "approx_kl": st["approx_kl"],
                   "clip_frac": st["clip_frac"], "grad_norm": st["grad_norm"], "update_s": round(dt, 4),
                   "version": ctl["version"].value}
            mfh.write(json.dumps(_finite_json(row)) + "\n")
            mfh.flush()
            update += 1
            reason = watch.see(row["update"], row["training_s"], bool(st["skipped"]))
            if reason is not None:
                msgq.put({"t": "health_stop", "reason": reason, "update": row["update"],
                          "training_s": row["training_s"]})
                break
        mfh.close()
        msgq.put({"t": "stopped", "updates": update, "decisions": decisions, "carry": len(carry)})
    except BaseException:
        msgq.put({"t": "error", "traceback": traceback.format_exc()})
        raise
    finally:
        if ring is not None:
            ring.close()


def _finite_json(row: dict) -> dict:
    """NaN / infinity are not JSON; they are written as strings so the log stays readable (and counted)."""
    out = {}
    for k, v in row.items():
        if isinstance(v, float) and not math.isfinite(v):
            out[k] = str(v)
        else:
            out[k] = v
    return out


class LearnerProc:
    def __init__(self, spec: dict, ring, ctx):
        self.spec = dict(spec)
        self.ctx = ctx
        self.ring = ring
        self.ctl = {"stop": ctx.Event(), "pause": ctx.Event(), "idle": ctx.Event(),
                    "version": ctx.Value("q", -1, lock=False), "last_update_s": ctx.Value("d", 0.0, lock=False),
                    "clock": (ctx.Value("d", 0.0, lock=False), ctx.Value("d", -1.0, lock=False))}
        self.msgq = ctx.Queue()
        self.proc = None
        self.start_sha256 = None
        self.info: dict = {}
        self.final: dict | None = None

    # the training clock (shared, so the learner can stamp its rows with it)
    def clock_run(self) -> None:
        if self.ctl["clock"][1].value < 0:
            self.ctl["clock"][1].value = time.monotonic()

    def clock_stop(self) -> None:
        acc, start = self.ctl["clock"]
        if start.value >= 0:
            acc.value += time.monotonic() - start.value
            start.value = -1.0

    def training_s(self) -> float:
        return training_s(self.ctl["clock"])

    def start(self, timeout_s: float = 600.0) -> None:
        self.proc = self.ctx.Process(target=learner_main, name="vespasian-learner",
                                     args=(self.spec, self.ring.handle(), self.ctl, self.msgq), daemon=True)
        self.proc.start()
        deadline = time.monotonic() + timeout_s
        while self.start_sha256 is None:
            self._drain(block_s=0.05)
            if self.proc.exitcode is not None and self.start_sha256 is None:
                self._drain(block_s=0.5)
                raise LearnerError(f"learner exited at start ({self.proc.exitcode}): {self.info.get('error')}")
            if time.monotonic() > deadline:
                raise LearnerError("learner did not start in time")

    def _drain(self, block_s: float = 0.0) -> None:
        while True:
            try:
                m = self.msgq.get(timeout=block_s) if block_s else self.msgq.get_nowait()
            except queue.Empty:
                return
            block_s = 0.0
            if m["t"] == "start":
                self.start_sha256 = m["sha256"]
                self.info.update(m)
            elif m["t"] == "error":
                self.info["error"] = m["traceback"]
            elif m["t"] == "stopped":
                self.final = m
            elif m["t"] == "health_stop":
                self.info["health_stop"] = m["reason"]

    def check(self) -> None:
        self._drain()
        if "health_stop" in self.info:
            raise LearnerHealthStop(self.info["health_stop"])
        if "error" in self.info:
            raise LearnerError("the learner failed:\n" + self.info["error"])
        if self.proc is not None and self.proc.exitcode is not None and self.final is None:
            raise LearnerError(f"the learner process died (exit code {self.proc.exitcode})")

    def version(self) -> int:
        return int(self.ctl["version"].value)

    def last_update_s(self) -> float:
        return float(self.ctl["last_update_s"].value)

    def pause(self, timeout_s: float = 1800.0) -> None:
        self.ctl["pause"].set()
        deadline = time.monotonic() + timeout_s
        while not self.ctl["idle"].wait(0.05):
            self.check()
            if time.monotonic() > deadline:
                raise LearnerError("the learner did not pause in time")

    def resume(self) -> None:
        self.ctl["pause"].clear()

    def stop(self, timeout_s: float = 600.0) -> None:
        if self.proc is None:
            return
        self.ctl["stop"].set()
        self.ctl["pause"].clear()
        deadline = time.monotonic() + timeout_s
        while self.proc.is_alive() and time.monotonic() < deadline:
            self._drain(block_s=0.05)     # keep the queue empty so the child can exit
            self.proc.join(0.05)
        self._drain(block_s=0.2)
        if self.proc.is_alive():
            self.proc.kill()
            self.proc.join()
        self.proc_exitcode = self.proc.exitcode
