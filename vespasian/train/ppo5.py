"""The learner speed-up with the maths unchanged (standing rule "Speed up long runs before running them"; check 5.14,
added; decisions.md "Phase 5 learner speed-up (maths unchanged)").

    FastPPOTrainer(model, cfg, device="cpu", amp=False, compile=False, seed=None)
        Exactly PPOTrainer's constructor and update() result; vespasian.train.ppo.PPOTrainer stays the answer key.
        Every fixed value is the reference module's own object (PPO_PASSES, MINIBATCH, CLIP, the loss weights,
        MAX_GRAD_NORM, ADV_EPS); the loss is ppo.ppo_losses and ppo._total; Adam's settings, the advantage
        normalisation, the gradient clip and the not-a-number guard are the same, and the random minibatch orders are
        drawn from the same generator in the same order, so the same weights and data give the same updates.

What is faster (none of it changes a number the reference computes, except where noted and proven):
  - Host-to-device copies: the rollout's six per-sample tensors travel as two stacked tensors (floats, integers)
    instead of five, once per update; every minibatch index order of every pass is drawn on the CPU generator as the
    reference draws it and copied to the device in one go (the reference copies 32 index tensors one by one).
  - The not-a-number guard's snapshot of the weights and of Adam's state goes into buffers allocated once and filled
    by one grouped copy (the reference clones every tensor and deep-copies the optimizer state each update); restoring
    copies them back (the same values). The finite check of the weights after the update is one kernel over all of
    them (the reference runs one per parameter).
  - Gradient clipping computes the same per-parameter norms and the same total norm with grouped (foreach) kernels
    and scales the gradients with one grouped multiply (the reference loops in Python when the device has no foreach
    support, as the Mac's GPU in PyTorch's list does not).
  - On the Mac's GPU (MPS) only: Adam runs with grouped (foreach) kernels instead of the per-parameter loop PyTorch
    picks there by default; it gives bit-for-bit the loop's numbers (tests/phase5/test_ppo5.py). PyTorch's fused Adam
    was tried first and dropped: its rounding differs in the last bits, which on the full model took fast vs reference
    to 9.2e-5 in the outputs at full precision (dev run, 10 updates), three times the GPU's own drift and close to
    5.14's 1e-4. On the CPU the reference's own Adam is kept unchanged.
  - FullNet batches: each minibatch's distinct move rows (vespasian.model5.net.unique_move_rows) are found on the CPU
    from the rollout's CPU copy and handed to the model with the minibatch, so the model does not stop the GPU to find
    them (the model embeds each distinct move row once; same numbers). So are its packed index lists (the options,
    fact rows and preview rows the model computes: net.row_masks once per update, net.plan_from_masks per minibatch),
    padded to the fixed-shape grid (net.FIXED_SHAPES; same numbers, tests/phase5/test_fixed_shapes5.py).
  - PLAN_AHEAD (on): all of an update's minibatches get these lists before the first step (plans_ahead) and they reach the
    device in one copy, so no copy makes the CPU wait for the GPU between two steps. The same lists
    (tests/phase5/test_plan_ahead5.py).
  - DEFER_STATS (on): a minibatch's statistics stay on the device as one row; the rows are read once, with the finite
    check of the weights, and added up on the CPU: the same float32 sums in the same order.
  - FLAT_ADAM (off, waiting for a trial on the M1): the clip's scaling and Adam's step run on flat tensors, one GPU kernel
    per operation instead of one per parameter (vespasian/train/flatadam.py). The same numbers, bit for bit, on x86 and the M1's GPU;
    there is nothing to gain there.
  - INPUTS_ONCE (on): everything the model computes from the batch alone (one-hot rows, scaled numbers, masks, index
    arithmetic) is worked out once per update, on the CPU, for the whole rollout (vespasian/model5/inputs.py), and a
    minibatch reads its rows of it, in every pass. The rollout's own tensors then stay on the CPU. With one pass, each
    optimizer step's are worked out while the GPU is on the step before (inputs.InputsAhead).
  - prepare(rollout): all of an update that needs neither the weights nor the GPU, for a thread beside the update before
    (selfplay/ahead.py). update() takes its result; without it update() calls it itself. The advantages are normalised on the
    CPU, so on the GPU they may differ from the reference's in the last bit.
  - LEAN_LOSS (on): the same losses and statistics with fewer operations (lean_losses).
  - net.FAST_GPU (off): our own GPU kernels in the model (vespasian/model5/metal.py), the same numbers up to rounding.
  - PPOConfig.keep (1 = all): not the same training. Learn from this share of a batch, the decisions that teach most, each
    weighted so that the average step is that of the whole batch (ppo.pick_rows).
  - PPOConfig.side_share (0 = none): with keep, this share of the decisions left out still trains the two side heads, the
    opponent guess and the win estimate (side_weights). They take a forward pass only: nothing flows into the rest.
  - SCALE_LOSS (off): not for speed. With half precision, keeps small gradients from being rounded away (LOSS_SCALE).
Losses and statistics stay on the device and are read once per update, as in the reference.

Not done here (they change how the model learns; listed for the user in docs/verification/phase-5.md with the
benchmark's numbers): a larger minibatch, a smaller model, precision beyond the decided fp16
autocast, and taking the next batch out of the ring while the current one trains (it would let the actor run one
more batch ahead, so training data would be one weight version older; selfplay/ahead.py leaves it in the ring).
"""
from __future__ import annotations

import dataclasses

import torch
import torch.nn.functional as F

from vespasian.model5 import inputs as _inputs
from vespasian.model5 import net as _net
from vespasian.model5.net import MOVE_FIRST, MOVE_INV, unique_move_rows
from vespasian.train import ppo
from vespasian.train.flatadam import FlatAdam
from vespasian.train.ppo import (ADV_EPS, CLIP, MAX_GRAD_NORM, MINIBATCH, POLICY_WEIGHT, PPO_PASSES, PRED_WEIGHT,
                                 VALUE_WEIGHT, PPOConfig, PPOTrainer, Rollout, _Advised, pick_rows, step_part)


def _clip_scale(grads, max_norm: float, scale: float = 1.0) -> tuple[torch.Tensor, torch.Tensor]:
    """torch.nn.utils.clip_grad_norm_'s total norm and factor, from the same per-parameter 2-norms (grouped kernels): the
    2-norm of their stack, and max_norm / (total + 1e-6) clamped at 1. scale: what the gradients are too large by (SCALE_LOSS);
    the norm is the true one and the factor takes the scale out too."""
    norms = torch._foreach_norm(grads, 2.0)
    total = torch.linalg.vector_norm(torch.stack([n.to(grads[0].device) for n in norms]), 2.0)
    if scale != 1.0:
        total = total / scale
        return total, torch.clamp(max_norm / (total + 1e-6), max=1.0) / scale
    return total, torch.clamp(max_norm / (total + 1e-6), max=1.0)


def _clip_grad_norm(params, max_norm: float, scale: float = 1.0) -> torch.Tensor:
    """torch.nn.utils.clip_grad_norm_(params, max_norm) with grouped kernels: the same norms, total and factor."""
    grads = [p.grad for p in params if p.grad is not None]
    if not grads:
        return torch.tensor(0.0)
    total, coef = _clip_scale(grads, max_norm, scale)
    torch._foreach_mul_(grads, coef.to(grads[0].device))
    return total


def _clip_and_step(params, opt, max_norm: float, scale: float = 1.0) -> torch.Tensor:
    """The gradient clip and the optimiser's step -> the total norm. A FlatAdam gets the scaled gradients as one tensor and
    the parameters' own .grad stay as backward left them (nothing reads them after this)."""
    grad = opt.flat_grad() if isinstance(opt, FlatAdam) else None
    if grad is None:
        total = _clip_grad_norm(params, max_norm, scale)
        opt.step()
        return total
    total, coef = _clip_scale([p.grad for p in params], max_norm, scale)
    opt.step_flat(grad.mul_(coef))
    return total


# Switches (module level: the trainer takes no setting the reference does not take). See the module docstring.
PLAN_AHEAD = True
DEFER_STATS = True
FLAT_ADAM = False
INPUTS_ONCE = True      # needs net.MERGE_INPUTS, PLAN_AHEAD, an eager trainer and a FullNet; else the batch goes the old way
LEAN_LOSS = True
SCALE_LOSS = False      # half precision only: see LOSS_SCALE
# Half precision holds no number below 6e-8 and few digits below 6e-5. One position's share of a mean over 1,024 is there, so
# without this small gradients lose their digits or become 0, and Adam, which divides by each weight's usual gradient, makes those
# errors as large as any other. The loss is multiplied by this before the backward pass and the gradients divided by it after.
LOSS_SCALE = 1024.0


def lean_losses(out, actions, old_logp, adv, ret, label, weight=None):
    """ppo.ppo_losses, the same eight numbers and gradients to the last bit, in fewer operations: nothing is computed twice,
    masked twice or multiplied by one. weight: what each row counts (ppo.pick_rows); None = all the same."""
    mean = torch.mean if weight is None else lambda x: (x * weight).mean()
    logits = out.logits.float()
    zero = _net._const("zero", logits.device, lambda d: torch.zeros((), device=d))
    logp_all = F.log_softmax(logits, dim=-1)
    diff = logp_all.gather(-1, actions.unsqueeze(-1)).squeeze(-1) - old_logp
    safe = torch.where(logits - logits == 0, logp_all, zero)            # (x - x is 0 exactly when x is finite)
    entropy = -mean((safe.exp() * safe).sum(-1))
    ratio = torch.exp(diff)
    pg = -mean(torch.minimum(ratio * adv, ratio.clamp(1.0 - CLIP, 1.0 + CLIP) * adv))
    value_loss = mean((out.value.float() - ret).pow(2))
    with torch.no_grad():
        off = ratio - 1.0
        approx_kl = mean(off - diff)
        clip_frac = mean((off.abs() > CLIP).float())
    pl = out.pred_logits
    if pl is None or pl.shape[-1] == 0:
        z = value_loss.new_zeros(())
        return pg, entropy, value_loss, z, z, z, approx_kl, clip_frac
    pl = pl.float()
    has = label >= 0
    ce = F.cross_entropy(torch.where(has.unsqueeze(-1), pl, zero), label.clamp(min=0), reduction="none")
    n_lab = has.sum().float()
    if weight is None:
        pred_loss = torch.where(has, ce, zero).sum() / n_lab.clamp(min=1.0)
    else:
        pred_loss = torch.where(has, ce * weight, zero).sum() / torch.where(has, weight, zero).sum().clamp(min=1e-6)
    with torch.no_grad():
        correct = (pl.argmax(-1) == label).sum().float()                # (no row's best option is a missing label's -1)
    return pg, entropy, value_loss, pred_loss, correct, n_lab, approx_kl, clip_frac


def side_weights(weight, label, other, ratio: float) -> tuple:
    """What each decision counts for in side_loss, so that with the kept rows' own losses every decision of the batch counts the
    same in the side heads' step: ((win estimate, guess) of the kept rows, the same of the rows left out). weight, label: the kept
    rows' (pick_rows); other: the labels of the rows left out; ratio: how many left out each of these stands for. The kept rows
    already count by their weight, so theirs is what is missing (or too much: below 0)."""
    has, more = (label >= 0).float(), (other >= 0).float()
    rows, labels = len(label) + ratio * len(other), (has.sum() + ratio * more.sum()).clamp(min=1e-6)
    return ((1.0 / rows - weight / len(label), has / labels - has * weight / (has * weight).sum().clamp(min=1e-6)),
            (torch.full_like(more, ratio / rows), more * ratio / labels))


def side_loss(out, ret, label, each: tuple, value_weight=VALUE_WEIGHT):
    """The win estimate's and the guess's losses, each row by its own weight (side_weights), added up."""
    loss = value_weight * (each[0] * (out.value.float() - ret).pow(2)).sum()
    if out.pred_logits is None or out.pred_logits.shape[-1] == 0:
        return loss
    pl, has = out.pred_logits.float(), label >= 0
    ce = F.cross_entropy(torch.where(has.unsqueeze(-1), pl, pl.new_zeros(())), label.clamp(min=0), reduction="none")
    return loss + PRED_WEIGHT * (each[1] * ce).sum()


def _lean_total(parts, entropy_coef, value_weight=VALUE_WEIGHT):
    """ppo._total without the products with a weight of 1."""
    if (POLICY_WEIGHT, value_weight) != (1.0, 1.0):
        return ppo._total(parts, entropy_coef, value_weight)[0]
    return parts[0] - entropy_coef * parts[1] + parts[2] + PRED_WEIGHT * parts[3]


def plans_ahead(batch, perms: torch.Tensor, dev: torch.device, size: int | None = None) -> list:
    """The index lists of every minibatch of an update, in the order they are trained on: {batch key: Long on dev} each (and
    net.PROPS_ONE when it holds for the whole rollout), the same lists as unique_move_rows, pad_index and plan_from_masks
    give one minibatch at a time. batch: the rollout's on the CPU; perms Long[passes, n] on the CPU. The whole rollout's move
    rows get their ids once (one pass over them in Python instead of one per minibatch); all lists go to dev in one copy and
    are cut there. size: rows per minibatch (MINIBATCH)."""
    ids, count = _net.move_row_ids(batch["move_cat"], batch["move_num"])
    masks = _net.row_masks(batch)
    pad = _net.pads(dev)
    plans = []
    for perm in perms:
        for ic in perm.split(size or MINIBATCH):
            first, inv = _net.first_inv(ids[ic.numpy()].reshape(-1), count)
            plans.append({MOVE_FIRST: _net.pad_index(first, inv.shape[0], pad), MOVE_INV: inv,
                          **_net.plan_from_masks({k: m[ic] for k, m in masks.items()}, dev)})
    lists = [v for p in plans for v in p.values()]
    cut = iter(torch.cat(lists).to(dev).split([v.shape[0] for v in lists]))
    says = {_net.PROPS_ONE: True} if _net.PROPS_SINGLE and _net.props_one(batch) else {}
    return [{**{k: next(cut).clone() for k in p}, **says} for p in plans]


def _add_up(rows: torch.Tensor, passes: int) -> tuple[list, float, list]:
    """The sums the trainer keeps when it adds up on the device, from the minibatches' rows [M, 10] (total loss, pg, vl, pr,
    ent, correct, nlab, kl, clip, gnorm) read to the CPU: the nine statistics, how many minibatches had a non-finite loss or
    gradient, and correct and nlab over the first pass. float32, one row after the other, as there."""
    acc, first = torch.zeros(9, dtype=torch.float32), torch.zeros(2, dtype=torch.float32)
    for i, r in enumerate(rows):
        acc += r[1:]
        if i < len(rows) // passes:
            first += r[5:7]
    bad = (~torch.isfinite(rows[:, 0]) | ~torch.isfinite(rows[:, 9])).sum().float()
    return acc.tolist(), float(bad), first.tolist()


def _cpu_move_rows(batch):
    """(move_cat, move_num) of a FullNet batch held on the CPU, else None (another model's batch, or already on a
    device: the model then finds the distinct move rows itself)."""
    if not isinstance(batch, dict) or "move_cat" not in batch or batch["move_cat"].device.type != "cpu":
        return None
    return batch["move_cat"], batch["move_num"]


@dataclasses.dataclass(eq=False)
class SideRows:
    """The decisions left out by keep that still train the side heads: `size` with every minibatch."""
    ret: torch.Tensor
    label: torch.Tensor
    ready: object                # their inputs
    size: int
    ratio: float                 # how many left out each stands for


@dataclasses.dataclass(eq=False)
class Prepared:
    """An update ready to be made (FastPPOTrainer.prepare), all of it on the CPU."""
    batch: object                # the decisions learned from
    t: tuple                     # their actions, old log-probabilities, normalised advantages, returns and labels
    weight: torch.Tensor | None  # with keep: what each counts
    la: tuple | None
    share: tuple | None          # the sample the prediction's share of the gradient is measured on: (batch, t)
    perms: torch.Tensor          # Long[passes, n]
    ready: object                # its inputs, worked out (INPUTS_ONCE)
    before: torch.Tensor         # the generator's state before this update's draws
    side: SideRows | None = None

    def __len__(self) -> int:
        return len(self.batch)


class FastPPOTrainer(PPOTrainer):
    def __init__(self, model, cfg: PPOConfig, device="cpu", amp: bool = False, compile: bool = False,
                 seed: int | None = None):
        super().__init__(model, cfg, device=device, amp=amp, compile=compile, seed=seed)
        if FLAT_ADAM:
            self.opt = FlatAdam(self.params, lr=cfg.lr)
        elif self.device.type == "mps":
            self.opt = torch.optim.Adam(self.params, lr=cfg.lr, foreach=True)
        self._saved_params = None   # the guard's buffers, allocated at the first update
        self._saved_state = None
        self._eager = not compile

    def _loss_eager(self, batch, actions, old_logp, adv, ret, label, entropy_coef, la=None, weight=None):
        if not LEAN_LOSS:
            if weight is not None:
                raise ValueError("learning from a share of the decisions (keep) needs LEAN_LOSS")
            return super()._loss_eager(batch, actions, old_logp, adv, ret, label, entropy_coef, la)
        out = self.model(batch)
        parts = lean_losses(out, actions, old_logp, adv, ret, label, weight)
        total = _lean_total(parts, entropy_coef, self.cfg.value_weight)
        if la is not None:
            extra, stats = ppo._advice_parts(out.logits, actions, old_logp, *la)
            total, parts = total + self.advice_weight * extra, (*parts, stats)
        return total, parts

    def _loss_sides(self, mb, actions, old_logp, adv, ret, label, entropy_coef, weight, each):
        """_loss_eager for a minibatch of kept rows, with what their side heads' step still misses."""
        out, again = self.model.with_sides(mb)
        parts = lean_losses(out, actions, old_logp, adv, ret, label, weight)
        v = self.cfg.value_weight
        return _lean_total(parts, entropy_coef, v) + side_loss(again, ret, label, each, v), parts

    def _side_rows(self, rollout, kept, minibatches: int) -> SideRows | None:
        """Some of the rows of the rollout that are not in kept, drawn at random (None: fewer than one a minibatch)."""
        if not (LEAN_LOSS and self._inputs_once_can()):
            raise ValueError("side_share needs a FullNet, an eager trainer, and the inputs made ahead (INPUTS_ONCE, LEAN_LOSS)")
        left = torch.ones(len(rollout), dtype=torch.bool)
        left[kept] = False
        left = left.nonzero().squeeze(1)
        size = min(max(1, int(self.cfg.side_share * len(left) / minibatches + 0.5)), len(left) // minibatches)
        if not size:
            return None
        rows = left[torch.randperm(len(left), generator=self.gen)[:size * minibatches]]
        ready = _inputs.InputsAhead(rollout.batch.index(rows), torch.arange(len(rows)), size, self.cfg.accumulate, self.device,
                                    bool(self.model.skip_empty))
        return SideRows(rollout.returns.to(torch.float32)[rows], rollout.opp_label.to(torch.long)[rows], ready, size,
                        len(left) / len(rows))

    def _inputs_once_can(self) -> bool:
        return bool(INPUTS_ONCE and _net.MERGE_INPUTS and PLAN_AHEAD and self._eager and isinstance(self.model, _net.FullNet))

    def _inputs_once(self, batch) -> bool:
        return self._inputs_once_can() and _cpu_move_rows(batch) is not None

    # ---- the not-a-number guard's snapshot, without new allocations after the first update
    def _snapshot(self) -> None:
        with torch.no_grad():
            if self._saved_params is None:
                self._saved_params = [torch.empty_like(p) for p in self.params]
            torch._foreach_copy_(self._saved_params, [p.detach() for p in self.params])
            st = self.opt.state
            if not st:
                self._saved_state = None   # Adam has no state before its first step: restoring = clearing it
                return
            if self._saved_state is None or set(self._saved_state) != {id(p) for p in self.params if p in st}:
                self._saved_state = {id(p): {k: (v.detach().clone() if torch.is_tensor(v) else v)
                                             for k, v in st[p].items()} for p in self.params if p in st}
                return
            src, dst = [], []
            for p in self.params:
                for k, v in st[p].items():
                    b = self._saved_state[id(p)][k]
                    if torch.is_tensor(v):
                        src.append(v.detach())
                        dst.append(b)
                    else:
                        self._saved_state[id(p)][k] = v
            by_dev: dict = {}
            for s, d in zip(src, dst):
                by_dev.setdefault((s.device, s.dtype), ([], []))
                by_dev[(s.device, s.dtype)][0].append(d)
                by_dev[(s.device, s.dtype)][1].append(s)
            for d, s in by_dev.values():
                torch._foreach_copy_(d, s)

    def _restore(self) -> None:
        with torch.no_grad():
            torch._foreach_copy_([p.data for p in self.params], self._saved_params)
            clear = getattr(self.model, "clear_tables", None)   # torch does not count a write through .data
            if clear is not None:
                clear()
            if self._saved_state is None:
                self.opt.state.clear()
                return
            for p in self.params:
                saved = self._saved_state.get(id(p))
                if saved is None:
                    self.opt.state.pop(p, None)
                    continue
                cur = self.opt.state[p]
                for k, v in saved.items():
                    if torch.is_tensor(v) and k in cur and torch.is_tensor(cur[k]):
                        cur[k].copy_(v)
                    else:
                        cur[k] = v.clone() if torch.is_tensor(v) else v

    def _update(self, rollout, measure_share: bool = False) -> dict:   # PPOTrainer.update calls it
        return self._run(rollout if isinstance(rollout, Prepared) else self.prepare(rollout, measure_share))

    def prepare(self, rollout: Rollout, measure_share: bool = False) -> Prepared:
        """All of an update that needs neither the weights nor the GPU: which decisions are learned from and in which order, and the
        first inputs. update() takes the result in place of the rollout. It may be made on a thread beside the update before,
        while the one before runs. It draws from the generator, so updates are prepared in the order they are made;
        .before is the generator's state without this one's draws, for a save made or an update dropped before it runs."""
        before = self.gen.get_state()
        rollout.validate()
        n = len(rollout)
        if n == 0:
            raise ValueError("empty rollout")
        dev, size = self.device, self.cfg.minibatch or MINIBATCH
        if rollout.la is not None and size != MINIBATCH:
            raise ValueError("another minibatch does not go with look-ahead targets")
        adv = rollout.advantages.to(torch.float32)
        adv = (adv - adv.mean()) / (adv.std(unbiased=False) + ADV_EPS)   # normalised once per batch (as the reference)
        t = (rollout.actions.to(torch.long), rollout.old_logp.to(torch.float32), adv, rollout.returns.to(torch.float32),
             rollout.opp_label.to(torch.long))
        # the generator is drawn in the reference's order: the share's sample first, then one order per pass
        share = None
        if measure_share:
            idx = torch.randperm(n, generator=self.gen)[:MINIBATCH]
            share = rollout.batch.index(idx), tuple(x[idx] for x in t)
        batch, weight, step, kept = rollout.batch, None, size * self.cfg.accumulate, None
        want = self.cfg.keep * n                                     # to the nearest whole step; too few for one: kept whole
        m = int(want / step + 0.5) * step if self.cfg.keep < 1.0 and want >= step else 0
        if 0 < m < n:
            if rollout.la is not None:
                raise ValueError("learning from a share of the decisions (keep) does not go with look-ahead targets")
            teaches = (adv.double().abs() * (1.0 - rollout.old_logp.double().exp())
                       + (rollout.returns - rollout.old_value).double().abs())
            # (a number gone bad is kept, so that the update sees it and is skipped)
            kept, weight = pick_rows(teaches.nan_to_num(1e6, 1e6), m, self.gen)
            batch, t, n = batch.index(kept), tuple(x[kept] for x in t), m
        elif hasattr(batch, "whole"):                                    # (blocks not decoded yet: learner.RawBatch)
            batch = batch.whole()
        perms = torch.stack([torch.randperm(n, generator=self.gen) for _ in range(self.cfg.passes)])
        # each minibatch's index lists (padded to the fixed-shape grid), so the model never stops the GPU to find them:
        # all found now, or (PLAN_AHEAD off) at each step from the whole rollout's masks
        ready, skip = None, bool(getattr(self.model, "skip_empty", False))
        if self._inputs_once(batch) and self.cfg.passes == 1:            # (made while the GPU works on the step before)
            ready = _inputs.InputsAhead(batch, perms[0], size, self.cfg.accumulate, dev, skip)
        elif self._inputs_once(batch):
            ready = _inputs.RolloutInputs(batch, perms, size, dev, send=False, skip_empty=skip)
        side = self._side_rows(rollout, kept, n // size) if self.cfg.side_share and kept is not None else None
        return Prepared(batch, t, weight, rollout.la, share, perms, ready, before, side)

    def _run(self, p: Prepared) -> dict:
        dev, size, n, perms_cpu, ready = self.device, self.cfg.minibatch or MINIBATCH, len(p.batch), p.perms, p.ready
        once, weight = ready is not None, p.weight
        batch = None if once else p.batch.to(dev)
        la = _Advised(self, p.la) if p.la is not None else None          # look-ahead targets (ppo's docstring)
        actions, old_logp, adv, ret, label = p.t
        floats = torch.stack([old_logp, adv, ret] + ([] if weight is None else [weight])).to(dev)          # (one read by index each)
        whole = torch.stack([actions, label]).to(dev)
        t = (whole[0], floats[0], floats[1], floats[2], whole[1])
        side = p.side
        if side is not None:
            side_ret, side_label = side.ret.to(dev), side.label.to(dev)
        grad_share = None
        if p.share is not None:
            few, x = p.share
            grad_share = self._measure_share(few.to(dev), tuple(v.to(dev) for v in x), torch.arange(len(few), device=dev))
        if isinstance(ready, _inputs.RolloutInputs):
            ready.send()
        perms = perms_cpu.to(dev)
        moves = _cpu_move_rows(p.batch)
        look = moves is not None and not once
        plans = plans_ahead(p.batch, perms_cpu, dev, size) if look and PLAN_AHEAD else None
        masks = _net.row_masks(p.batch) if look and plans is None else None

        scale = LOSS_SCALE if SCALE_LOSS and self.amp else 1.0
        self._snapshot()
        self.model.train()
        acc = torch.zeros(9, dtype=torch.float32, device=dev)  # pg, vl, pr, ent, correct, nlab, kl, clip, gnorm
        first = torch.zeros(2, dtype=torch.float32, device=dev)
        bad = torch.zeros((), dtype=torch.float32, device=dev)
        rows = []            # DEFER_STATS: one row per minibatch instead of the three sums
        minibatches = steps = 0
        for pass_no in range(self.cfg.passes):
            perm = perms[pass_no]
            for start in range(0, n, size):
                idx = perm[start:start + size]
                mb = ready.minibatch(minibatches, idx) if once else batch.index(idx)
                if plans is not None:
                    mb.update(plans[minibatches])
                elif masks is not None:   # the minibatch's distinct move rows, found on the CPU ahead of the GPU
                    ic = perms_cpu[pass_no, start:start + size]
                    mv_first, mv_inv = unique_move_rows(moves[0][ic], moves[1][ic])
                    mv_first = _net.pad_index(mv_first, mv_inv.shape[0], _net.pads(dev))
                    mb[MOVE_FIRST], mb[MOVE_INV] = mv_first.to(dev), mv_inv.to(dev)
                    for k, v in _net.plan_from_masks({k: m[ic] for k, m in masks.items()}, dev).items():
                        mb[k] = v.to(dev)
                more = la.args(mb, t, idx) if la is not None else ()
                begins, ends, share = step_part(start, n, size, self.cfg.accumulate)
                if begins:
                    self.opt.zero_grad(set_to_none=True)
                with self._autocast():
                    act, lab = whole.index_select(1, idx).unbind(0)
                    old, gain, won, *each = floats.index_select(1, idx).unbind(0)
                    if side is None:
                        total, parts = self._step_loss(mb, act, old, gain, won, lab, self.cfg.entropy_coef, *more,
                                                       **({"weight": each[0]} if each else {}))
                    else:
                        cut = slice(minibatches * side.size, (minibatches + 1) * side.size)
                        missing, others = side_weights(each[0], lab, side_label[cut], side.ratio)
                        total, parts = self._loss_sides(mb, act, old, gain, won, lab, self.cfg.entropy_coef, each[0], missing)
                by = share * scale
                (total if by == 1 else total * by).backward()
                if side is not None:                        # (its own backward pass: the kept rows' memory is free again)
                    few = side.ready.minibatch(minibatches, side_label[cut])            # (asks for its length only)
                    with self._autocast():
                        extra = side_loss(self.model.sides(few), side_ret[cut], side_label[cut], others, self.cfg.value_weight)
                    (extra if by == 1 else extra * by).backward()
                    total = total.detach() + extra.detach()
                gnorm = total.new_zeros(())
                if ends:
                    gnorm = _clip_and_step(self.params, self.opt, MAX_GRAD_NORM, scale)
                    steps += 1
                pg, ent, vl, pr, correct, nlab, kl, clip = parts[:8]
                if more:
                    la.stats.append(parts[8])
                stats = [pg.detach(), vl.detach(), pr.detach(), ent.detach(), correct, nlab, kl, clip,
                         gnorm.detach().float()]
                if DEFER_STATS:
                    rows.append(torch.stack([total.detach().float(), *stats]).float())
                else:
                    bad = bad + (~torch.isfinite(total) | ~torch.isfinite(gnorm)).float()
                    acc += torch.stack(stats).float()
                    if pass_no == 0:
                        first += torch.stack([correct, nlab]).float()
                minibatches += 1
        with torch.no_grad():
            params_ok = torch.isfinite(torch.cat([p.detach().reshape(-1) for p in self.params])).all()
        if DEFER_STATS:
            got = torch.cat([*rows, params_ok.float().reshape(1)]).cpu()                                 # one sync
            sums, n_bad, sums_first = _add_up(got[:-1].reshape(minibatches, -1), self.cfg.passes)
            vals = [*sums, n_bad, float(got[-1]), *sums_first]
        else:
            vals = torch.cat([acc, bad.reshape(1), params_ok.float().reshape(1), first]).tolist()        # one sync
        nonfinite = int(round(vals[9]))
        if vals[10] < 1.0 and nonfinite == 0:
            nonfinite = 1
        skipped = nonfinite > 0
        if skipped:
            self._restore()
            self.skipped_updates += 1
        self.updates += 1
        m = float(minibatches)
        st = {
            "passes": self.cfg.passes,
            "minibatches": minibatches,
            "optimizer_steps": steps,
            "policy_loss": vals[0] / m,
            "value_loss": vals[1] / m,
            "pred_loss": vals[2] / m,
            "entropy": vals[3] / m,
            "pred_acc": (vals[4] / vals[5]) if vals[5] > 0 else None,
            "pred_acc_first_pass": (vals[11] / vals[12]) if vals[12] > 0 else None,
            "pred_labels": int(round(vals[12])),
            "nonfinite": nonfinite,
            "skipped": skipped,
            "grad_share": grad_share,
            "approx_kl": vals[6] / m,
            "clip_frac": vals[7] / m,
            "grad_norm": vals[8] / steps,
            "samples": n,
        }
        return st if la is None else la.report(st)


__all__ = ["FastPPOTrainer", "Prepared", "PPO_PASSES", "MINIBATCH", "CLIP", "POLICY_WEIGHT", "VALUE_WEIGHT", "PRED_WEIGHT",
           "MAX_GRAD_NORM", "ADV_EPS", "ppo"]
