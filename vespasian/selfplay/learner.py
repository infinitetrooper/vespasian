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
                                             batch), one PPOTrainer.update (2 passes [B5], or the settings' 1),
                                             publish (selfplay.weights), log one metrics.jsonl row. The next batch
                                             is made on a thread meanwhile (selfplay.ahead)
    make_model(width, seed, kind="thin", arch=None) / weights_sha256(model)
    pack_samples(...) / unpack_samples(...)  the ring's record format: one trajectory's positions and arrays

Phase 5 (the full model on Rust frames; docs/verification/phase-5.md, part B):
    make_model(width, seed, kind="full5", arch)  vespasian.model5.net.make_model5(seed, arch) (width ignored)
    make_rollout5(payloads) -> (Rollout, mean entropy)   from pack5 ring records (vespasian.model5.pack): the batch
                                             is collate5 of the decoded wire blocks with the opponent arrays [C9]
                                             (opp_label -1 where there is no label)
    rollout5_from_samples(samples)           the same from unpack5's samples (what learner_main carries over)
    learner_main: spec["learner_options"] ({} default) turns the learner's speed switches on or off in its process
        (LEARNER_OPTIONS, check_learner_options); the start message says which it runs with.
    learner_main: spec["model"] ("thin" default, or "full5" with spec["arch"]) picks the model and the record
        format (pack_samples or pack5); spec["trainer"] ("fast" default = vespasian.train.ppo5.FastPPOTrainer, the
        learner speed-up with the maths unchanged; "reference" = PPOTrainer) picks the trainer. Both trainers give
        the same updates (check 5.14).

Every update logs a row in metrics.jsonl: update, training_s (the training clock: evaluation pauses don't
count), wall_s, decisions (total trained on), entropy (mean entropy in nats of the full policy that chose the
batch's moves, over its decisions, all of which are non-forced: 2.7b), train_entropy (the trainer's), nonfinite
(minibatches with NaN or infinity: 2.7a), skipped, the losses, pred_acc (pass 1 only: each minibatch scored
by weights that haven't trained on it yet), pred_acc_train (both passes), grad_share (every 100 updates,
counting from update 0: 2.9d; None otherwise), approx_kl, clip_frac, grad_norm, lr (this update's learning rate),
lr_next, lr_change (the adaptive rule's step: ppo.next_lr; "fixed" on the fixed schedule), update_s (the update alone), version,
wait_s (how long the learner had nothing to do before it, not counting a hold), wait_data_s (the part of that before its data
was in the ring), batch_s (making its batch, on a thread, mostly beside the update before). An update
with look-ahead targets adds la_*: ppo.PPOTrainer.update's "la" (docs/think-ahead-plan.md 3.7; spec["advice_weight"]).

Phase 6 (the league's trainer, vespasian/league/trainer5.py; docs/verification/phase-6.md "Integration with Phase 5").
Additions that change nothing for a run that does not use them:
    ctl "until" (-1 = no limit): the learner holds, as if paused, once it has made that many updates (skipped ones
        included), so the league trains exactly K updates; ctl "updates" and "skipped" count every update and the
        skipped ones (non-finite: the trainer restored the state from before the update and nothing was published)
    LearnerProc.command(cmd) while the learner holds (paused or at its limit), answered in order:
        {"t": "save", "path"}       writes {"weights", "optimizer", "shuffle" (PPOTrainer.shuffle_state: the minibatch
                                    orders' generator), "update", "version"} (CPU tensors; refused, nothing
                                    written, when any value is not finite) -> {"ok", "update", "version", "lr"}
        {"t": "load", "path"}       loads {"weights", "optimizer" (or None: the optimiser state is kept)} into the
                                    model and the trainer, drops the carried-over samples (they were played by the
                                    weights being replaced) and publishes the weights at once (a new version);
                                    the learning rate is part of the optimiser state, so it comes back with it -> "lr"
                                    "shuffle", when the file has it, continues the minibatch orders where the save left
                                    them (a resume); without it the generator runs on (a rollback)
                                    the first update after a load may lower the rate but not raise it (ppo.next_lr, fresh)
        {"t": "hparams?"}           -> {"lr" (the current rate), "entropy_coef", "param_group_lrs", "lr_schedule",
                                    "target_kl", "lr_min", "lr_max"} as the trainer holds them
        No command sets the learning rate or the entropy bonus (user decision 2026-12-22): ppo.next_lr is the only thing
        that changes the rate.
    spec "any_size": True lets the full model be built at any width and depth (the league's development runs use the
        smallest); the 4.5-5.5M size rule stays the default [B6]
    spec "nan_updates": update numbers at which one return of the batch is set to NaN before the update (checks 6.12
        and their tests only: "a NaN injected into one update"; empty in every training run)

Health watch (added after the first 2.4 run, which went on for hours with every update thrown away; see
docs/verification/phase-2.md "2.4 run stopped for a defect"): SkipWatch follows the metrics rows; when every
update for HEALTH_SKIP_S seconds of training time in a row (30 minutes; spec "health_skip_s") was skipped as
non-finite, the learner stops itself, sends a "health_stop" message with the reason, and LearnerProc.check()
raises LearnerHealthStop with it, which ends the run early (run.py records ended_by "health_stop" and the
reason). One update that trains normally starts the count again.
"""
from __future__ import annotations

import hashlib
import importlib
import json
import math
import pickle
import queue
import time
import traceback

import numpy as np
import torch

from vespasian.model5.layout import LA_WIDTH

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


def make_model(width: int, seed: int, kind: str = "thin", arch=None, any_size: bool = False):
    """Fresh random weights from the seed, on the CPU (the same in every process). kind "thin": Phase 2's ThinNet of
    that width; "full5": Phase 5's FullNet (vespasian.model5.net.make_model5(seed, arch); width is not used;
    any_size: no 4.5-5.5M size check, for the league's development runs)."""
    if kind not in MODEL_KINDS:
        raise ValueError(f"unknown model kind {kind!r} (expected one of {MODEL_KINDS})")
    if kind == "full5":
        from vespasian.model5.net import make_model5
        return make_model5(seed=int(seed), arch=arch, any_size=bool(any_size))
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
    if not samples:
        raise ValueError("no samples")
    arrays = [s[0] for s in samples]
    opp = [s[1] if s[7] >= 0 else None for s in samples]
    return _rollout5(collate5(arrays, opp=opp), [s[2:] for s in samples])


def advice_tensors(targets):
    """Per row a look-ahead's target (option indices, probabilities) or None -> (Long[B, LA_WIDTH], -1 past the last option,
    Float[B, LA_WIDTH]): Rollout.la."""
    idx, p = np.full((len(targets), LA_WIDTH), -1, dtype=np.int64), np.zeros((len(targets), LA_WIDTH), dtype=np.float32)
    for i, t in enumerate(targets):
        if t is not None:
            idx[i, :len(t[0])], p[i, :len(t[1])] = t
    return torch.from_numpy(idx), torch.from_numpy(p)


def _rollout5(batch, nums):
    """A Batch5 and its rows' (action, logp, value, adv, ret, opp_label, entropy, and a look-ahead's target or None when
    the sample has that place) -> (Rollout, mean entropy)."""
    from vespasian.train.ppo import Rollout
    targets = [x[7] if len(x) > 7 else None for x in nums]
    col = list(zip(*nums))
    ro = Rollout(batch=batch, actions=torch.tensor(col[0], dtype=torch.long),
                 old_logp=torch.tensor(col[1], dtype=torch.float32),
                 old_value=torch.tensor(col[2], dtype=torch.float32),
                 advantages=torch.tensor(col[3], dtype=torch.float32),
                 returns=torch.tensor(col[4], dtype=torch.float32),
                 opp_label=torch.tensor(col[5], dtype=torch.long),
                 la=advice_tensors(targets) if any(t is not None for t in targets) else None)
    return ro, float(np.mean(col[6]))


def raw_samples5(payload) -> list:
    """One record of pack5 or of V3's games -> [(block, n, opp, action, logp, value, adv, ret, opp_label, entropy, target), ...] without decoding
    the wire blocks (the learner's carry-over holds these: a block is about a fifth of its decoded arrays) or the opponent's
    rows (opp as pack5 keeps them). target: a look-ahead's (option indices, probabilities) or None."""
    from vespasian.model5.pack import FLAT, read_flat, unpack5_raw
    if payload[:len(FLAT)] == FLAT:
        return read_flat(payload)
    blocks, ns, opp, nums = unpack5_raw(payload, expand=False)
    la = nums.get("la", {})
    return [(blocks[i], ns[i], opp[i], int(nums["action"][i]), float(nums["logp"][i]), float(nums["value"][i]),
             float(nums["adv"][i]), float(nums["ret"][i]), int(nums["opp_label"][i]), float(nums["entropy"][i]),
             la.get(i)) for i in range(len(blocks))]


def samples5(payload) -> list:
    """The samples the learner's own process holds: raw_samples5's, or for a record of V3's games (record, step), which
    rollout5_from_raw reads in Rust."""
    from vespasian.model5.pack import FLAT
    if payload[:len(FLAT)] != FLAT:
        return raw_samples5(payload)
    return [(payload, i) for i in range(int.from_bytes(payload[4:8], "little"))]


def _from_records(raw):
    """rollout5_from_raw for samples5's (record, step) samples."""
    from vespasian.rsbattles.batch import batch_from_records
    from vespasian.train.ppo import Rollout
    payloads, last = [], None
    for p, _ in raw:
        if p is not last:
            payloads.append(p)
            last = p
    made = batch_from_records(payloads, raw[0][1], len(raw)) if FAST_COLLATE else None
    if made is None:                    # the way that says what is wrong
        steps = {id(p): raw_samples5(p) for p in payloads}
        return rollout5_from_raw([steps[id(p)][i] for p, i in raw])
    batch, x = made
    return (Rollout(batch=batch, actions=x["action"], old_logp=x["logp"], old_value=x["value"], advantages=x["adv"],
                    returns=x["ret"], opp_label=x["label"]), float(np.mean(x["entropy"].numpy().astype(np.float64))))


# Switch (default on; decisions.md "Learner speed work"): the batch is made from the wire blocks in one pass
# (vespasian.model5.fastbatch) instead of decoding each block and stacking the results. The same batch, and anything wrong is
# refused by the old way, which stays the reference.
FAST_COLLATE = True


class RawBatch:
    """A batch whose blocks are decoded only for the rows asked for: index(rows) and whole() are those of rollout5_from_raw's
    Batch5, tensor for tensor and at the same padded sizes. With ppo.keep half of the blocks are never decoded."""

    def __init__(self, raw, facts):
        self.raw = raw
        self.least = (max(s[1] for s in raw), int(facts.max()), max(s[2][0] if s[8] >= 0 else 0 for s in raw))

    def __len__(self) -> int:
        return len(self.raw)

    def index(self, rows):
        return _batch5([self.raw[i] for i in rows.tolist()], self.least)

    def whole(self):
        return _batch5(self.raw, self.least)


def _batch5(raw, least=(0, 0, 0)):
    from vespasian.model5 import fastbatch
    from vespasian.model5.pack import _expand
    return fastbatch.batch_from_blocks([s[0] for s in raw], [s[1] for s in raw],
                                       [_expand(s[2]) if s[8] >= 0 else None for s in raw], least)


def rollout5_from_raw(raw, later: bool = False):
    """raw_samples5 or samples5 samples, in the records' order -> (Rollout, mean entropy): each block decoded with
    vespasian.rsenc.wire.decode (the same decoder the actor used), then rollout5_from_samples; or, the same, in one pass
    (FAST_COLLATE). later: with FAST_COLLATE and raw_samples5's, the batch is a RawBatch."""
    from vespasian.model5 import fastbatch
    from vespasian.model5.pack import _expand
    from vespasian.rsenc import wire
    if raw and len(raw[0]) == 2:
        return _from_records(raw)
    if FAST_COLLATE and raw:
        if later:
            facts = fastbatch.fact_counts([s[0] for s in raw], [s[1] for s in raw])
            batch = None if facts is None else RawBatch(raw, facts)
        else:
            batch = _batch5(raw)
        if batch is not None:
            return _rollout5(batch, [s[3:] for s in raw])
    samples = []
    for b, n, opp, *rest in raw:
        a = wire.decode(b)
        a.n = int(n)
        a.kind = "preview" if a["preview_mask"].any() else "turn"
        samples.append((a, _expand(opp), *rest))
    return rollout5_from_samples(samples)


def make_rollout5(payloads):
    """pack5 ring records -> (Rollout, mean entropy) (see rollout5_from_samples)."""
    return rollout5_from_raw([s for p in payloads for s in raw_samples5(p)])


# ---------------------------------------------------------------------------------------------- the speed switches
# The learner's speed switches by name: (module, attribute). None changes what is learned (decisions.md "Learner speed work").
# They are module-level, so an option holds in the learner's own process and the move chooser's model is not touched.
LEARNER_OPTIONS = {"plan_ahead": ("vespasian.train.ppo5", "PLAN_AHEAD"), "defer_stats": ("vespasian.train.ppo5", "DEFER_STATS"),
                   "flat_adam": ("vespasian.train.ppo5", "FLAT_ADAM"), "adam_kernel": ("vespasian.train.ppo5", "ADAM_KERNEL"),
                   "fast_collate": (__name__, "FAST_COLLATE"),
                   "props_single": ("vespasian.model5.net", "PROPS_SINGLE"),
                   "merge_inputs": ("vespasian.model5.net", "MERGE_INPUTS"),
                   "inputs_once": ("vespasian.train.ppo5", "INPUTS_ONCE"), "lean_loss": ("vespasian.train.ppo5", "LEAN_LOSS"),
                   "fast_gpu": ("vespasian.model5.net", "FAST_GPU"),
                   "scorer_kernel": ("vespasian.model5.net", "SCORER_KERNEL"), "scale_loss": ("vespasian.train.ppo5", "SCALE_LOSS")}


def learner_options() -> dict:
    """Every speed switch as this process has it: the code's defaults unless set_learner_options changed them."""
    return {k: getattr(importlib.import_module(m), a) for k, (m, a) in LEARNER_OPTIONS.items()}


def check_learner_options(options: dict | None) -> dict:
    """{name: bool} for some of LEARNER_OPTIONS, checked."""
    out = dict(options or {})
    unknown = sorted(set(out) - set(LEARNER_OPTIONS))
    if unknown:
        raise ValueError(f"unknown learner options {unknown} (known: {sorted(LEARNER_OPTIONS)})")
    for k, v in out.items():
        if not isinstance(v, bool):
            raise ValueError(f"learner option {k} must be true or false, got {v!r}")
    if out.get("adam_kernel") and not out.get("flat_adam"):
        raise ValueError("learner option adam_kernel needs flat_adam")
    if out.get("scorer_kernel") and not out.get("fast_gpu"):
        raise ValueError("learner option scorer_kernel needs fast_gpu")
    return out


def set_learner_options(options: dict | None) -> None:
    """In this process, for models and trainers made from now on."""
    for k, v in check_learner_options(options).items():
        m, a = LEARNER_OPTIONS[k]
        setattr(importlib.import_module(m), a, v)


# ---------------------------------------------------------------------------------------------- the process
def training_s(clock) -> float:
    acc, start = clock[0].value, clock[1].value
    return acc + (time.monotonic() - start if start >= 0 else 0.0)


def learner_main(spec: dict, ring_handle, ctl: dict, msgq) -> None:
    """The learner process. spec: width, init_seed, trainer_seed, ppo (PPOConfig fields), batch_size,
    device, amp, compile, metrics_path, threads; Phase 5: model ("thin" | "full5"), arch (full5),
    trainer ("fast" | "reference")."""
    from vespasian.config import FROZEN
    from vespasian.selfplay.ahead import Ahead
    from vespasian.selfplay.ring import Ring
    from vespasian.selfplay.weights import SharedWeights
    from vespasian.train.ppo import PPO_PASSES, PPOConfig, PPOTrainer

    ring = ahead = None
    try:
        torch.set_num_threads(int(spec.get("threads", 2)))
        assert PPO_PASSES == FROZEN["ppo_passes"] == 2
        set_learner_options(spec.get("learner_options"))
        kind = spec.get("model", "thin")
        tname = spec.get("trainer", "fast")
        if tname not in TRAINERS:
            raise ValueError(f"unknown trainer {tname!r} (expected one of {TRAINERS})")
        model = make_model(spec["width"], spec["init_seed"], kind=kind, arch=spec.get("arch"),
                           any_size=bool(spec.get("any_size", False)))
        start_sha = weights_sha256(model)
        dev = spec["device"]
        model.to(dev)
        if tname == "fast":
            from vespasian.train.ppo5 import FastPPOTrainer as Trainer
        else:
            Trainer = PPOTrainer
        trainer = Trainer(model, PPOConfig(**spec["ppo"]), device=dev, amp=bool(spec["amp"]),
                          compile=bool(spec["compile"]), seed=int(spec["trainer_seed"]))
        trainer.advice_weight = float(spec.get("advice_weight", trainer.advice_weight))
        if kind == "full5":
            unpack = samples5 if trainer.cfg.keep >= 1.0 else raw_samples5
        else:
            unpack = unpack_samples
        ring = Ring.attach(ring_handle)
        shared = SharedWeights(ring, model.state_dict())
        shared.write(model.state_dict())
        ctl["version"].value = 0
        msgq.put({"t": "start", "sha256": start_sha, "params": model.param_count(), "device": dev, "model": kind,
                  "trainer": tname, "options": learner_options()})
        bs = int(spec["batch_size"])
        mfh = open(spec["metrics_path"], "a", encoding="utf-8")
        update = 0
        decisions = 0
        offset = 0                         # published version = update + 1 + offset (offset grows only at a load)
        nan_updates = {int(x) for x in spec.get("nan_updates", ())}
        t_start = time.monotonic()
        watch = SkipWatch(float(spec.get("health_skip_s", HEALTH_SKIP_S)))
        stop, pause, idle = ctl["stop"], ctl["pause"], ctl["idle"]
        until, cmdq = ctl.get("until"), ctl.get("cmdq")

        def build(samples, number: int, share: bool):
            """Update `number`'s batch, and all of the update that needs neither the weights nor the GPU."""
            if kind == "full5":
                ro, entropy = rollout5_from_raw(samples, later=trainer.cfg.keep < 1.0)
            else:
                ro, entropy = make_rollout(samples, pad=bool(spec["compile"]))
            if number in nan_updates:      # checks 6.12 only (see the module docstring)
                ro.returns[0] = float("nan")
            return (trainer.prepare(ro, share) if hasattr(trainer, "prepare") else ro), entropy

        # trainer.updates, not `update`: it continues over a resume, and the measurement draws from the generator
        share_at = lambda later=0: (trainer.updates + later) % GRAD_SHARE_EVERY == 0      # noqa: E731
        ahead = Ahead(ring, bs, unpack, build)
        if hasattr(trainer, "while_gpu_works"):        # the next batch's first copies wait in the GPU's queue, not after it
            trainer.while_gpu_works = lambda: ahead.pending[0].send(trainer.device) if ahead.pending is not None else None
        free_at = None                     # since when the learner could have begun the next update (None: it is held)
        while not stop.is_set():
            if pause.is_set() or (until is not None and 0 <= until.value <= update):
                ahead.rest()
                free_at = None
                idle.set()
                while (pause.is_set() or (until is not None and 0 <= until.value <= update)) and not stop.is_set():
                    if cmdq is not None:
                        try:
                            cmd = cmdq.get(timeout=0.005)
                        except queue.Empty:
                            continue
                        reply = _command(cmd, model, trainer, shared, ctl, ahead, update)
                        if reply.pop("_published", False):
                            offset = ctl["version"].value - update
                        msgq.put({"t": "reply", "id": cmd.get("id"), **reply})
                    else:
                        time.sleep(0.005)
                idle.clear()
                continue
            free_at = free_at or time.monotonic()
            ahead.start(update, share_at())
            if not ahead.ready():
                continue
            t0 = time.monotonic()
            ro, entropy = ahead.take()
            waited = {"wait_s": t0 - free_at, "wait_data_s": max(0.0, ahead.data_at - free_at), "batch_s": ahead.made_s}
            share = share_at()
            ahead.start(update + 1, share_at(1))
            st = trainer.update(ro, measure_share=share)
            if not st["skipped"]:
                shared.write(model.state_dict())
                ctl["version"].value = update + 1 + offset
            elif "skipped" in ctl:
                ctl["skipped"].value += 1
            decisions += bs
            dt = time.monotonic() - t0
            ctl["last_update_s"].value = dt
            free_at = time.monotonic()
            row = {"update": update, "training_s": round(training_s(ctl["clock"]), 3),
                   "wall_s": round(time.monotonic() - t_start, 3), "decisions": decisions,
                   "samples": st["samples"], "passes": st["passes"], "entropy": entropy,
                   "train_entropy": st["entropy"], "nonfinite": st["nonfinite"], "skipped": st["skipped"],
                   "policy_loss": st["policy_loss"], "value_loss": st["value_loss"], "pred_loss": st["pred_loss"],
                   "pred_acc": st["pred_acc_first_pass"], "pred_labels": st["pred_labels"],
                   "pred_acc_train": st["pred_acc"], "grad_share": st["grad_share"], "approx_kl": st["approx_kl"],
                   "clip_frac": st["clip_frac"], "grad_norm": st["grad_norm"], "lr": st["lr"],
                   "lr_next": st["lr_next"], "lr_change": st["lr_change"], "update_s": round(dt, 4),
                   "version": ctl["version"].value, **{k: round(v, 4) for k, v in waited.items()}}
            if "la" in st:                 # the update had rows with a look-ahead's target
                row.update({f"la_{k}": v for k, v in st["la"].items()})
            mfh.write(json.dumps(_finite_json(row)) + "\n")
            mfh.flush()
            update += 1
            if "updates" in ctl:
                ctl["updates"].value = update
            reason = watch.see(row["update"], row["training_s"], bool(st["skipped"]))
            if reason is not None:
                msgq.put({"t": "health_stop", "reason": reason, "update": row["update"],
                          "training_s": row["training_s"]})
                break
        mfh.close()
        msgq.put({"t": "stopped", "updates": update, "decisions": decisions, "carry": len(ahead.carry)})
    except BaseException:
        msgq.put({"t": "error", "traceback": traceback.format_exc()})
        raise
    finally:
        if ahead is not None:
            ahead.close()
        if ring is not None:
            ring.close()


def _command(cmd: dict, model, trainer, shared, ctl, ahead, update: int) -> dict:
    """One league command while the learner holds (see the module docstring). -> the reply (without its id)."""
    from vespasian.league import guard
    t = cmd.get("t")
    try:
        ahead.settle()                    # a batch may be ready for the next update, its draws from the generator made
        ready = ahead.pending[0] if ahead.pending is not None and hasattr(trainer, "prepare") else None
        if t == "save":
            shuffle = trainer.shuffle_state()
            if ready is not None:
                shuffle["generator"] = ready.before
            weights = cpu_state(model)
            opt = guard._cpu(trainer.opt.state_dict())
            guard.assert_finite(weights, "learner weights")
            guard.assert_finite(opt, "learner optimiser state")
            guard.atomic_torch_save({"weights": weights, "optimizer": opt, "shuffle": shuffle,
                                     "update": update,
                                     "version": int(ctl["version"].value)}, cmd["path"])
            return {"ok": True, "update": update, "version": int(ctl["version"].value), "lr": trainer.current_lr()}
        if t == "load":
            raw = torch.load(cmd["path"], map_location="cpu", weights_only=True)
            guard.assert_finite(raw["weights"], "weights to load")
            model.load_state_dict(raw["weights"])
            if raw.get("optimizer") is not None:
                guard.assert_finite(raw["optimizer"], "optimiser state to load")
                trainer.opt.load_state_dict(raw["optimizer"])
            if ready is not None:
                trainer.gen.set_state(ready.before)
            if raw.get("shuffle") is not None:
                trainer.load_shuffle_state(raw["shuffle"])
            dropped = len(ahead.carry)
            ahead.drop()
            trainer.fresh = True          # no sample of older weights is left: the next KL reads low (ppo.next_lr)
            shared.write(model.state_dict())
            ctl["version"].value = int(ctl["version"].value) + 1
            return {"ok": True, "dropped": dropped, "version": int(ctl["version"].value), "_published": True,
                    "lr": trainer.current_lr()}
        if t == "hparams?":
            c = trainer.cfg
            return {"ok": True, "lr": trainer.current_lr(), "entropy_coef": c.entropy_coef,
                    "param_group_lrs": [g["lr"] for g in trainer.opt.param_groups], "lr_schedule": c.lr_schedule,
                    "target_kl": c.target_kl, "lr_min": c.lr_min, "lr_max": c.lr_max}
        return {"ok": False, "error": f"unknown command {t!r}"}
    except Exception as e:     # the command fails, the learner goes on; the caller raises
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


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
                    "clock": (ctx.Value("d", 0.0, lock=False), ctx.Value("d", -1.0, lock=False)),
                    "until": ctx.Value("q", -1, lock=False), "updates": ctx.Value("q", 0, lock=False),
                    "skipped": ctx.Value("q", 0, lock=False), "cmdq": ctx.Queue()}
        self.msgq = ctx.Queue()
        self.replies: dict = {}
        self._cmd_id = 0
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
            elif m["t"] == "reply":
                self.replies[m["id"]] = m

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

    # ---- the league's additions (see the module docstring)
    def updates(self) -> int:
        return int(self.ctl["updates"].value)

    def skipped(self) -> int:
        return int(self.ctl["skipped"].value)

    def set_until(self, n: int) -> None:
        self.ctl["until"].value = int(n)

    def command(self, cmd: dict, timeout_s: float = 600.0) -> dict:
        """Sends a command (the learner must be held: pause() first) and waits for its answer; LearnerError when
        it fails."""
        if not self.ctl["idle"].is_set():
            raise LearnerError("a learner command needs the learner held (pause() first)")
        self._cmd_id += 1
        cid = self._cmd_id
        self.ctl["cmdq"].put(dict(cmd, id=cid))
        deadline = time.monotonic() + timeout_s
        while cid not in self.replies:
            self.check()
            self._drain(block_s=0.05)
            if time.monotonic() > deadline:
                raise LearnerError(f"the learner did not answer {cmd.get('t')!r} in time")
        r = self.replies.pop(cid)
        if not r.get("ok"):
            raise LearnerError(f"learner command {cmd.get('t')!r} failed: {r.get('error')}")
        return r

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
