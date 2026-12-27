"""The learner's step in two parts at the same time: the first rows of every minibatch on the learner's own device (the Mac's
GPU), the rest on the processor, then one optimiser step with the sum of the two gradients (docs/decisions.md, "The learner's
step split over the GPU and the processor"). Off unless the learner's spec has a "split" block.

    SplitPPOTrainer(model, cfg, device="cpu", amp=False, compile=False, seed=None, *, second="cpu", share=0.5)
        FastPPOTrainer with flat_adam, but for the order in which float32 sums are added up: the same minibatches, losses,
        statistics, gradient clip, Adam, not-a-number guard, saved states and shuffle. share: the part of a minibatch's rows
        that `device` takes, rounded to whole rows; at 1.0 it takes all.
    check_split(block) -> the "split" block, checked: {"device": "cpu", "share": 0.5, "threads": 4}. threads (may be left out:
        the learner's own number) is how many the processor's part runs on; the learner sets it (selfplay/learner.py)

Why: a step is mostly products of large matrices, and an M1's processor cores have a matrix unit of their own (reached through
Apple's Accelerate) that stands idle while the GPU works. What that gains is for tools/speed/mac-trial.sh to find.

How a step goes. Each part's losses are its rows' sums divided by the counts of the whole minibatch (ppo5.lean_losses, `whole`),
so gradients and statistics of the two add up to the minibatch's. One helper thread, kept for the trainer's life, runs the first
part: forward, backward, and the gradient to the CPU in one copy, which is where it waits for the GPU. The main thread runs the
second part, adds the two, and clips and steps on the CPU (ppo5._clip_and_step).

There are two copies of the model. `model`, on `device`, is the one the learner saves, publishes and loads into. `copy`, on the
CPU, holds the parameters the optimiser steps (`params`), so its state is the one every other trainer saves and loads. After each
step the new weights go to `model` in one copy. An update starts by reading `model`'s weights: a load may have changed them.

Not done, and refused: half precision, compilation, look-ahead targets, any model but the full one.
"""
from __future__ import annotations

import copy
import math
from concurrent.futures import ThreadPoolExecutor

import torch

from vespasian.model5 import inputs as _inputs
from vespasian.model5 import net as _net
from vespasian.train import ppo5
from vespasian.train.flatadam import FlatAdam
from vespasian.train.ppo import ADV_EPS, MAX_GRAD_NORM, PPO_PASSES, PPOConfig, Rollout


def check_split(block) -> dict:
    """The block, or ValueError. The second device is the processor: the optimiser's tensors are there."""
    if not isinstance(block, dict):
        raise ValueError(f"split must be an object with device and share, got {block!r}")
    unknown = sorted(set(block) - {"device", "share", "threads"})
    if unknown:
        raise ValueError(f"split has unknown keys {unknown} (known: device, share, threads)")
    if block.get("device") != "cpu":
        raise ValueError(f"split device must be \"cpu\", got {block.get('device')!r}")
    share = block.get("share")
    if isinstance(share, bool) or not isinstance(share, (int, float)) or not 0 < share <= 1:
        raise ValueError(f"split share must be a number above 0 and at most 1, got {share!r}")
    if share < 1 and not 0 < _first_rows(share, ppo5.MINIBATCH) < ppo5.MINIBATCH:
        raise ValueError(f"split share {share!r} leaves one of the two devices without a row of a minibatch")
    threads = block.get("threads", 1)
    if isinstance(threads, bool) or not isinstance(threads, int) or threads < 1:
        raise ValueError(f"split threads must be a whole number of at least 1, got {threads!r}")
    return dict(block)


def _first_rows(share: float, rows: int) -> int:
    return math.floor(share * rows + 0.5)


class _Part:
    """One device's rows of every minibatch of an update."""

    def __init__(self, model, params, ready, chunks: list, floats: torch.Tensor, whole: torch.Tensor):
        dev = params[0].device
        self.model, self.params, self.ready = model, params, ready
        self.floats, self.whole = floats.to(dev), whole.to(dev)          # old_logp, adv, ret; actions, label
        self.rows = torch.cat(chunks).to(dev).split([len(ic) for ic in chunks])


class SplitPPOTrainer(ppo5.FastPPOTrainer):
    def __init__(self, model, cfg: PPOConfig, device="cpu", amp: bool = False, compile: bool = False,
                 seed: int | None = None, *, second="cpu", share: float = 0.5):
        self.share = check_split({"device": second, "share": share})["share"]
        if amp or compile:
            raise ValueError("the split trainer runs in full precision and eager only (amp and compile off)")
        if not isinstance(model, _net.FullNet):
            raise ValueError(f"the split trainer trains the full model only, not a {type(model).__name__}")
        super().__init__(model, cfg, device=device, seed=seed)
        self.model_params = self.params
        self.copy = copy.deepcopy(model).to("cpu")
        self.params = [p for p in self.copy.parameters() if p.requires_grad]
        self.opt = FlatAdam(self.params, lr=cfg.lr)
        self.parts: tuple = ()
        self._helper = ThreadPoolExecutor(max_workers=1, thread_name_prefix="split-learner")

    @torch.no_grad()
    def _spread(self) -> None:
        """The optimiser's weights into `model`, in one copy."""
        flat = torch.cat([p.reshape(-1) for p in self.params]).to(self.device)
        new = flat.split([p.numel() for p in self.params])
        torch._foreach_copy_(self.model_params, [x.view(p.shape) for x, p in zip(new, self.params)])

    def _restore(self) -> None:
        super()._restore()
        self._spread()

    def _gradient(self, part: _Part, i: int) -> torch.Tensor:
        """A part's share of the i-th minibatch's gradient, all parameters one after the other, and behind it the total loss and
        the eight numbers of lean_losses; on the CPU, by one copy."""
        rows = part.rows[i]
        for p in part.params:
            p.grad = None
        out = part.model(part.ready.minibatch(i, rows))
        actions, label = part.whole.index_select(1, rows).unbind(0)
        losses = ppo5.lean_losses(out, actions, *part.floats.index_select(1, rows).unbind(0), label, whole=self._counts[i])
        total = ppo5._lean_total(losses, self.cfg.entropy_coef)
        total.backward()
        with torch.no_grad():
            numbers = torch.stack([total, *losses]).to(part.params[0].dtype)
            return torch.cat([*(p.grad.reshape(-1) for p in part.params), numbers]).cpu()

    def _both(self, i: int) -> torch.Tensor:
        """The two parts' _gradient of the i-th minibatch, at the same time, added up. A part without a row is left out."""
        first, second = (p if len(p.rows[i]) else None for p in self.parts)
        started = self._helper.submit(self._gradient, first, i) if first else None
        try:
            mine = self._gradient(second, i) if second else None
        finally:
            theirs = started.result() if started else None               # (also after an error here: nothing runs on)
        return mine if theirs is None else theirs if mine is None else theirs.add_(mine)

    def _update(self, rollout: Rollout, measure_share: bool = False) -> dict:
        rollout.validate()
        n = len(rollout)
        if n == 0:
            raise ValueError("empty rollout")
        if rollout.la is not None:
            raise ValueError("the split trainer does not train on look-ahead targets")
        if not self._inputs_once(rollout.batch):
            raise ValueError("the split trainer needs the learner's switches merge_inputs, inputs_once and plan_ahead on, and "
                             "the rollout on the CPU")
        with torch.no_grad():
            torch._foreach_copy_(self.params, [x.view(p.shape) for x, p in zip(
                torch.cat([p.reshape(-1) for p in self.model_params]).cpu().split([p.numel() for p in self.params]),
                self.params)])
        old_logp, adv, ret = (x.to(torch.float32) for x in (rollout.old_logp, rollout.advantages, rollout.returns))
        adv = (adv - adv.mean()) / (adv.std(unbiased=False) + ADV_EPS)   # normalised once per batch (as the reference)
        actions, label = rollout.actions.to(torch.long), rollout.opp_label.to(torch.long)

        # the generator is drawn in the reference's order: the share's sample first, then one order per pass
        grad_share = None
        if measure_share:
            idx = torch.randperm(n, generator=self.gen)[:ppo5.MINIBATCH]
            grad_share = self._measure_share(rollout.batch.index(idx).to(self.device), tuple(
                x[idx].to(self.device) for x in (actions, old_logp, adv, ret, label)), torch.arange(len(idx), device=self.device))
        perms = [torch.randperm(n, generator=self.gen) for _ in range(PPO_PASSES)]
        minibatches = [ic for perm in perms for ic in perm.split(ppo5.MINIBATCH)]
        self._counts = [(len(ic), float((label[ic] >= 0).sum())) for ic in minibatches]
        cut = [_first_rows(self.share, len(ic)) for ic in minibatches]
        chunks = [ic[:c] for ic, c in zip(minibatches, cut)], [ic[c:] for ic, c in zip(minibatches, cut)]
        ready = _inputs.rollout_parts(rollout.batch, list(zip(chunks, (self.device, "cpu"))))
        floats, whole = torch.stack([old_logp, adv, ret]), torch.stack([actions, label])
        self.parts = tuple(_Part(m, ps, r, ic, floats, whole) for m, ps, r, ic in zip(
            (self.model, self.copy), (self.model_params, self.params), ready, chunks))

        self._snapshot()
        self.model.train()
        self.copy.train()
        sizes, rows = [p.numel() for p in self.params], []
        for i in range(len(minibatches)):
            *grads, numbers = self._both(i).split([*sizes, 9])
            for p, g in zip(self.params, grads):
                p.grad = g.view(p.shape)
            gnorm = ppo5._clip_and_step(self.params, self.opt, MAX_GRAD_NORM)
            self._spread()
            total, pg, ent, vl, pr, *rest = numbers
            rows.append(torch.stack([total, pg, vl, pr, ent, *rest, gnorm]).float())
        self.parts = ()                                                  # (the rollout's tables go)
        finite = float(all(bool(torch.isfinite(p).all()) for p in self.params))
        sums, n_bad, first = ppo5._add_up(torch.stack(rows))
        return self._finish([*sums, n_bad, finite, *first], len(minibatches), n, grad_share)


__all__ = ["SplitPPOTrainer", "check_split"]
