"""The real PPO trainer (checks 2.2a, 2.2b; the not-a-number guard used by 2.7a). Later phases keep it.

Fixed settings (not on the attempt menu; decisions.md "Phase 2 attempt knobs"):
    PPO_PASSES = 2       passes over each batch [B5] unless PPOConfig.passes says 1; asserted equal to FROZEN["ppo_passes"]
    CLIP = 0.2           PPO's clip on the probability ratio
    POLICY_WEIGHT = 1.0, VALUE_WEIGHT = 1.0, PRED_WEIGHT = 0.1   loss weights (prediction weight [C9])
    MINIBATCH = 512      samples per optimizer step [B6]
    MAX_GRAD_NORM = 0.5  gradient-norm clip (Phase 0's measured learner step, decisions.md "0.10 harness settings")
There is no discount anywhere: it is fixed at 1 [C2], so the value output stays a true win chance.

    gae(values, reward, lam) -> (advantages, returns)
        One side's decisions in one game, in order. The game's result (win 1, loss 0, draw 0.5) is the only
        reward and comes after the last decision; the value after the last decision is 0 (the game is over).
        delta_t = V(t+1) - V(t), delta_last = reward - V(last); A_t = delta_t + lam * A_(t+1); R_t = A_t + V(t).
    gae_rows(values[E, T], reward[E], lam)   the same for E equal-length games at once (the toy game uses it).

    PPOConfig(lr, entropy_coef, batch_size, gae_lambda, lr_schedule="fixed", target_kl=None, lr_min=None, lr_max=None,
              accumulate=1, passes=2)
        the trainer's menu knobs only (frozen dataclass). lr_schedule "fixed" (the default and the only behaviour before
        2026-12-22): the learning rate never changes. "adaptive" (user decision 2026-12-22, decisions.md "Adaptive
        learning rate"): cfg.lr is the starting rate and after every update next_lr() sets the next one from the
        update's mean approx_kl, within [lr_min, lr_max].
        passes: how often an update goes over its batch, 2 [B5] or 1.
        accumulate: how many minibatches one optimiser step averages over (their gradients, by rows; the prediction loss is a
        mean over each minibatch's labelled rows). The same step as from one larger minibatch, in the memory of one of 512.
    next_lr(lr, kl, cfg, fresh=False) -> (new_lr, change)   the standard KL-adaptive rule (RSL-RL's and rl_games' constants):
        kl > KL_HIGH x target_kl -> lr / LR_FACTOR, not below lr_min ("down"; "floor" if already there);
        kl < KL_LOW x target_kl  -> lr x LR_FACTOR, not above lr_max ("up"; "ceiling" if already there);
        otherwise unchanged ("keep"); kl not finite or None -> unchanged ("hold"); the fixed schedule -> "fixed".
        fresh=True: the batch is the first after a load, all of it played by the very weights being trained. approx_kl is
        measured against the weights that played, and normally part of a batch was played by older ones, so this KL reads
        low: it never raises the rate ("hold"); a KL above the band still lowers it.
    saved_lr(optimizer_state) -> the one learning rate a saved optimiser state holds (ValueError when its groups disagree)
    Rollout(batch, actions, old_logp, old_value, advantages, returns, opp_label)
        batch: any object with __len__, index(idx) and to(device); opp_label -1 = no label.
        value_loss: "squared", MSE(value, return), or "log", the cross-entropy between the win chance and the return (value_log_loss),
        whose gradient on the win chance's score is (value - return) however sure the model is. The squared one's is
        2 (value - return) value (1 - value). value_weight: what the value loss is multiplied by, VALUE_WEIGHT unless it says otherwise.
    PPOTrainer(model, cfg, device="cpu", amp=False, compile=False, seed=None).update(rollout, measure_share=False)

The model is called as model(batch) and returns (logits [B, N] with -inf where illegal, value [B] in 0-1,
pred_logits [B, P] with -inf where not an opponent option, or None). Per minibatch the loss is
    POLICY_WEIGHT x clipped surrogate - entropy_coef x entropy + value_weight x MSE(value, return)
    + PRED_WEIGHT x cross-entropy(pred_logits, opp_label) over the rows that have a label.
Advantages are normalised once over the whole batch (mean 0, standard deviation 1). The value loss is not
clipped (as Phase 0's measured learner step). Adam on full-precision weights; with amp=True the forward
pass runs under fp16 autocast (no loss scaling, as Phase 0's learner step) [B6].

Look-ahead in training (docs/think-ahead-plan.md 3.7, way B; docs/verification/look-ahead/LA6.md). Rollout.la, None by
default, gives some rows a target: probabilities over a few of the row's options, the candidates. The loss then gets
    + advice_weight x KL(target || the policy renormalised over the candidates)
whose gradient on a candidate's logit is (policy - target) and on every other logit exactly 0. PPO's own parts keep all
their rows. The KL is summed over a minibatch's rows and divided by the update's MEAN number of advised rows a minibatch
(at least ADVICE_MIN_SHARE of its rows), so every advised row weighs the same and a few alone cannot carry the full weight.
    advice_kl(logits, idx, p) -> Float[B], 0 where a row has no target;  advice_loss(logits, idx, p, rows) -> sum / rows
    advice_rows_per_minibatch(idx) -> (advised rows of the update, that divisor)
    PPOTrainer.advice_weight    1.0 unless the learner sets it (look_ahead.train.weight)
approx_kl, which sets the learning rate, is then taken over the rows WITHOUT a target: it goes on measuring how far the
policy moved where nothing pulled it on purpose (with fewer than half the rows left, over all rows). update()'s result
gets "la": rows, loss (the KL in pass 1, before training on the row) and loss_second (pass 2, None without one), differs (pass 1: the policy's
favourite option is not the target's), grad_share (of the shared layers' gradient, as gradshare; every ADVICE_SHARE_EVERY
updates, else None), approx_kl_all and approx_kl_advised. Without targets nothing here runs.

Not-a-number guard: every minibatch's loss and gradient norm, and the parameters after the last step, are
checked. If any is NaN or infinite, the whole update is undone: parameters and optimizer state are put
back exactly as they were before it, "skipped" is True and "nonfinite" counts the bad minibatches ("passes",
"minibatches" and "optimizer_steps" still say what was run before it was undone). The
check is made once at the end of the update (one GPU sync, not one per minibatch); steps taken after a bad
one are undone with it.
"""
from __future__ import annotations

import copy
import dataclasses
import math
from typing import Any

import torch
import torch.nn.functional as F

from vespasian.config import FROZEN
from vespasian.devmem import release_cache

PPO_PASSES = 2
CLIP = 0.2
POLICY_WEIGHT = 1.0
VALUE_WEIGHT = 1.0
PRED_WEIGHT = 0.1
MINIBATCH = 512
KEEP_FLOOR = 0.15        # pick_rows: the smallest chance a decision has of being learned from, so no weight is over 1 / it
KEEP_MIN = 0.25          # the smallest share of a batch that may be learned from
MAX_GRAD_NORM = 0.5
ADV_EPS = 1e-8
ADVICE_MIN_SHARE = 0.01      # of a minibatch's rows: the least the extra loss is averaged over
ADVICE_SHARE_EVERY = 10     # updates between two measurements of the extra loss's share of the gradient (under 1% of the time)
LR_SCHEDULES = ("fixed", "adaptive")
VALUE_LOSSES = ("squared", "log")
KL_HIGH = 2.0      # the adaptive rule's band: above 2 x target_kl the rate goes down, below half of it up
KL_LOW = 0.5
TARGET_KL_MAX = 0.1   # sanity bounds only (a percent typo like target_kl 15 is refused); far above any real setting
LR_MAX_MAX = 0.01     # the libraries' own ceiling
LR_FACTOR = 1.5    # each change divides or multiplies the rate by 1.5 (RSL-RL and rl_games use the same constants)

_RESULTS = (0.0, float(FROZEN["draw_value"]), 1.0)   # loss, draw, win [C2]


# ---------------------------------------------------------------------------------------------- advantages
def gae_rows(values, reward, lam: float) -> tuple[torch.Tensor, torch.Tensor]:
    """values [E, T] (old value estimates, in order), reward [E] (each game's result) -> (adv, ret), [E, T]
    each, float64. Discount fixed at 1; the value after the last decision is 0."""
    if not (0.0 <= float(lam) <= 1.0):
        raise ValueError(f"lambda must be in [0, 1], got {lam}")
    v = torch.as_tensor(values, dtype=torch.float64)
    if v.dim() != 2:
        raise ValueError(f"values must be [games, decisions], got shape {tuple(v.shape)}")
    r = torch.as_tensor(reward, dtype=torch.float64).reshape(-1)
    if r.shape[0] != v.shape[0]:
        raise ValueError("one reward per game")
    ok = (r == _RESULTS[0]) | (r == _RESULTS[1]) | (r == _RESULTS[2])
    if not bool(ok.all()):
        raise ValueError(f"the only reward is the game's result (win 1, loss 0, draw 0.5); got {r[~ok][:5].tolist()}")
    E, T = v.shape
    adv = torch.zeros_like(v)
    nxt_v = r.clone()                    # reward + value after the end (0); no reward before the end
    nxt_a = torch.zeros(E, dtype=torch.float64)
    for t in range(T - 1, -1, -1):
        delta = nxt_v - v[:, t]
        nxt_a = delta + lam * nxt_a
        adv[:, t] = nxt_a
        nxt_v = v[:, t]
    return adv, adv + v


def gae(values, reward, lam: float) -> tuple[torch.Tensor, torch.Tensor]:
    """One side's decisions in one game -> (advantages, returns), float64 [T]. No discount argument [C2]."""
    v = torch.as_tensor(values, dtype=torch.float64).reshape(1, -1)
    a, r = gae_rows(v, [float(reward)], lam)
    return a[0], r[0]


# ---------------------------------------------------------------------------------------------- config
@dataclasses.dataclass(frozen=True)
class PPOConfig:
    """The trainer's menu knobs only. No discount (fixed at 1 [C2])."""
    lr: float = 3e-4
    entropy_coef: float = 0.01
    batch_size: int = 8192
    gae_lambda: float = 0.95
    lr_schedule: str = "fixed"
    target_kl: float | None = None
    lr_min: float | None = None
    lr_max: float | None = None
    accumulate: int = 1
    passes: int = PPO_PASSES
    keep: float = 1.0                # the share of a batch's decisions that is learned from (pick_rows)
    minibatch: int | None = None     # decisions the GPU takes at once: MINIBATCH, or twice as many
    value_loss: str = "squared"      # how a miss of the win chance is counted: VALUE_LOSSES
    value_weight: float = VALUE_WEIGHT

    def __post_init__(self):
        if isinstance(self.passes, bool) or not isinstance(self.passes, int) or not 1 <= self.passes <= PPO_PASSES:
            raise ValueError(f"passes must be 1 or {PPO_PASSES}, got {self.passes!r}")
        if isinstance(self.keep, bool) or not isinstance(self.keep, (int, float)) or not KEEP_MIN <= self.keep <= 1.0:
            raise ValueError(f"keep must be between {KEEP_MIN} and 1, got {self.keep!r}")
        if self.value_loss not in VALUE_LOSSES:
            raise ValueError(f"value_loss must be one of {VALUE_LOSSES}, got {self.value_loss!r}")
        w = self.value_weight
        if isinstance(w, bool) or not isinstance(w, (int, float)) or not (math.isfinite(w) and w > 0):
            raise ValueError(f"value_weight must be a positive number, got {w!r}")
        if isinstance(self.accumulate, bool) or not isinstance(self.accumulate, int) or self.accumulate < 1:
            raise ValueError(f"accumulate must be a whole number of minibatches, 1 or more, got {self.accumulate!r}")
        if not (isinstance(self.lr, (int, float)) and math.isfinite(self.lr) and self.lr > 0):
            raise ValueError(f"lr must be a positive number, got {self.lr!r}")
        if not (isinstance(self.entropy_coef, (int, float)) and math.isfinite(self.entropy_coef)
                and self.entropy_coef >= 0):
            raise ValueError(f"entropy_coef must be a number >= 0, got {self.entropy_coef!r}")
        if isinstance(self.batch_size, bool) or not isinstance(self.batch_size, int) or self.batch_size <= 0:
            raise ValueError(f"batch_size must be a positive integer, got {self.batch_size!r}")
        if self.minibatch is not None and (isinstance(self.minibatch, bool) or self.minibatch not in (MINIBATCH, 2 * MINIBATCH)):
            raise ValueError(f"minibatch must be {MINIBATCH} or {2 * MINIBATCH}, got {self.minibatch!r}")
        step = self.accumulate * (self.minibatch or MINIBATCH)
        if step > MINIBATCH and self.batch_size % step:
            raise ValueError(f"accumulate {self.accumulate} needs a batch_size of whole steps of {step} rows, "
                             f"got {self.batch_size}: the rows of a short last step would count for more")
        if not (isinstance(self.gae_lambda, (int, float)) and 0.0 <= self.gae_lambda <= 1.0):
            raise ValueError(f"gae_lambda must be in [0, 1], got {self.gae_lambda!r}")
        if self.lr_schedule not in LR_SCHEDULES:
            raise ValueError(f"lr_schedule must be one of {LR_SCHEDULES}, got {self.lr_schedule!r}")
        extra = {"target_kl": self.target_kl, "lr_min": self.lr_min, "lr_max": self.lr_max}
        if self.lr_schedule == "fixed":
            set_ = sorted(k for k, v in extra.items() if v is not None)
            if set_:
                raise ValueError(f"{set_} apply only to lr_schedule 'adaptive'; the fixed schedule takes none")
            return
        for k, v in extra.items():
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0:
                raise ValueError(f"lr_schedule 'adaptive' needs {k} as a positive finite number, got {v!r}")
        if self.target_kl > TARGET_KL_MAX or self.lr_max > LR_MAX_MAX:
            raise ValueError(f"adaptive settings out of any sensible range (a typo?): target_kl {self.target_kl!r} "
                             f"(at most {TARGET_KL_MAX}), lr_max {self.lr_max!r} (at most {LR_MAX_MAX})")
        if not self.lr_min <= self.lr <= self.lr_max:
            raise ValueError(f"the adaptive learning rate must start within [lr_min, lr_max]: "
                             f"{self.lr_min!r} <= {self.lr!r} <= {self.lr_max!r} fails")


def next_lr(lr: float, kl, cfg: PPOConfig, fresh: bool = False) -> tuple[float, str]:
    """The next update's learning rate from this update's mean approx_kl (the module docstring has the rule)."""
    if cfg.lr_schedule != "adaptive":
        return lr, "fixed"
    if kl is None or isinstance(kl, bool) or not math.isfinite(kl):
        return lr, "hold"
    if kl > KL_HIGH * cfg.target_kl:
        new = max(cfg.lr_min, lr / LR_FACTOR)
        return new, ("down" if new < lr else "floor")
    if kl < KL_LOW * cfg.target_kl:
        new = min(cfg.lr_max, lr * LR_FACTOR)
        if fresh and new > lr:
            return lr, "hold"
        return new, ("up" if new > lr else "ceiling")
    return lr, "keep"


def saved_lr(optimizer_state: dict) -> float:
    """The learning rate inside an optimiser's state_dict: every parameter group holds the same one."""
    lrs = {float(g["lr"]) for g in (optimizer_state or {}).get("param_groups", ())}
    if len(lrs) != 1:
        raise ValueError(f"an optimiser state must hold exactly one learning rate, got {sorted(lrs)}")
    return lrs.pop()


@dataclasses.dataclass
class Rollout:
    """One PPO batch. Every tensor is 1-D with one entry per sample; opp_label -1 = no label."""
    batch: Any
    actions: torch.Tensor
    old_logp: torch.Tensor
    old_value: torch.Tensor
    advantages: torch.Tensor
    returns: torch.Tensor
    opp_label: torch.Tensor
    la: tuple | None = None      # look-ahead targets: (Long[B, K] option indices, -1 = none; Float[B, K] probabilities)

    def __len__(self) -> int:
        return len(self.batch)

    def validate(self) -> None:
        n = len(self.batch)
        for name in ("actions", "old_logp", "old_value", "advantages", "returns", "opp_label"):
            t = getattr(self, name)
            if not isinstance(t, torch.Tensor) or t.dim() != 1 or t.shape[0] != n:
                raise ValueError(f"Rollout.{name} must be a 1-D tensor of length {n}")
        if self.la is not None and not (self.la[0].shape == self.la[1].shape and self.la[0].shape[0] == n):
            raise ValueError(f"Rollout.la must be two tensors of one shape with {n} rows")


# ---------------------------------------------------------------------------------------------- losses
def _spread_loss(score, ret) -> torch.Tensor:
    """value_log_loss for a spread (FullNet's win_bins): the return is shared between the two bins beside it, so that the target's
    mean is the return itself."""
    from vespasian.model5.net import win_places

    k = score.shape[-1]
    near = (1.0 - (ret.unsqueeze(-1) - win_places(k, score.device)).abs() * (k - 1)).clamp(min=0.0)
    return (torch.xlogy(near, near) - near * F.log_softmax(score, dim=-1)).sum(-1)


def value_log_loss(score, ret) -> torch.Tensor:
    """Each row's cross-entropy between the win chance sigmoid(score) and the return, less the return's own (so 0 at a perfect fit).
    From the score, not from the chance: a chance that rounds to 0 or 1 would have no gradient."""
    ret = ret.clamp(0.0, 1.0)            # (a return is a mean of chances and the result: outside only by rounding)
    if score.dim() == 2:
        return _spread_loss(score, ret)
    return F.binary_cross_entropy_with_logits(score, ret, reduction="none") + torch.xlogy(ret, ret) + torch.xlogy(1 - ret, 1 - ret)


def ppo_losses(out, actions, old_logp, adv, ret, label, value_loss="squared"):
    """-> (policy loss, entropy, value loss, prediction loss, prediction correct count, label count,
    approx kl, clip fraction), all 0-d float32 tensors. -inf logits are handled so that no NaN can enter
    the gradient: masked entries contribute exactly 0."""
    logits = out.logits.float()
    legal = torch.isfinite(logits)
    logp_all = F.log_softmax(logits, dim=-1)
    logp = logp_all.gather(-1, actions.unsqueeze(-1)).squeeze(-1)
    safe = torch.where(legal, logp_all, torch.zeros_like(logp_all))
    entropy = -(safe.exp() * safe).where(legal, torch.zeros_like(safe)).sum(-1).mean()
    diff = logp - old_logp
    ratio = torch.exp(diff)
    pg = -torch.minimum(ratio * adv, ratio.clamp(1.0 - CLIP, 1.0 + CLIP) * adv).mean()
    miss = value_log_loss(out.value_score, ret) if value_loss == "log" else (out.value.float() - ret).pow(2)
    value_loss = miss.mean()
    with torch.no_grad():
        approx_kl = ((ratio - 1.0) - diff).mean()
        clip_frac = ((ratio - 1.0).abs() > CLIP).float().mean()
    pl = out.pred_logits
    if pl is None or pl.shape[-1] == 0:   # no prediction head, or no opponent options in this batch at all
        z = value_loss.new_zeros(())
        return pg, entropy, value_loss, z, z, z, approx_kl, clip_frac
    pl = pl.float()
    has = label >= 0
    tgt = label.clamp(min=0)
    # rows without a label are replaced by zeros (finite), so an all -inf row can't put NaN in the gradient
    pl_safe = torch.where(has.unsqueeze(-1), pl, torch.zeros_like(pl))
    ce = F.cross_entropy(pl_safe, tgt, reduction="none")
    ce = torch.where(has, ce, torch.zeros_like(ce))
    n_lab = has.sum().float()
    pred_loss = ce.sum() / n_lab.clamp(min=1.0)
    with torch.no_grad():
        correct = ((pl.argmax(-1) == label) & has).sum().float()
    return pg, entropy, value_loss, pred_loss, correct, n_lab, approx_kl, clip_frac


def advice_rows_per_minibatch(idx) -> tuple[int, float]:
    n = idx.shape[0]
    rows = int((idx[:, 0] >= 0).sum())
    return rows, max(rows / math.ceil(n / MINIBATCH), ADVICE_MIN_SHARE * min(n, MINIBATCH))


def advice_kl(logits, idx, p) -> torch.Tensor:
    on = idx >= 0
    x = logits.float().gather(-1, idx.clamp(min=0))
    logq = F.log_softmax(torch.where(on, x, torch.full_like(x, -1e9)), dim=-1)      # finite also in a row without a target
    each = torch.where(on, torch.xlogy(p, p) - p * logq, torch.zeros_like(p))
    return each.sum(-1)


def advice_loss(logits, idx, p, rows) -> torch.Tensor:
    return advice_kl(logits, idx, p).sum() / rows


def _advice_parts(logits, actions, old_logp, idx, p, rows):
    """-> (the loss, [its KL's sum, advised rows, those whose favourites differ, approx_kl's sum over the advised rows, over
    the others, the others])."""
    kl = advice_kl(logits, idx, p)
    with torch.no_grad():
        has = idx[:, 0] >= 0
        best = idx.gather(-1, p.argmax(-1, keepdim=True)).squeeze(-1)
        diff = F.log_softmax(logits.float(), dim=-1).gather(-1, actions.unsqueeze(-1)).squeeze(-1) - old_logp
        moved = torch.exp(diff) - 1.0 - diff
        zero = torch.zeros_like(moved)
        stats = torch.stack([kl.detach().sum(), has.sum().float(), (has & (logits.argmax(-1) != best)).sum().float(),
                             torch.where(has, moved, zero).sum(), torch.where(has, zero, moved).sum(), (~has).sum().float()])
    return kl.sum() / rows, stats


def _total(parts, entropy_coef, value_weight=VALUE_WEIGHT):
    pg, ent, vl, pr = parts[0], parts[1], parts[2], parts[3]
    rest = POLICY_WEIGHT * pg - entropy_coef * ent + value_weight * vl
    return rest + PRED_WEIGHT * pr, rest


# ---------------------------------------------------------------------------------------------- trainer
class _Advised:
    """An update's look-ahead targets on the trainer's device and what is measured about them (the module docstring)."""

    def __init__(self, trainer, la):
        self.trainer = trainer
        self.n = la[0].shape[0]
        self.rows, per = advice_rows_per_minibatch(la[0])
        dev = trainer.device
        self.idx, self.p = la[0].to(dev), la[1].to(dev, torch.float32)
        self.per = torch.tensor(per, dtype=torch.float32, device=dev)
        self.stats, self.share = [], None
        self.measure = trainer.updates % ADVICE_SHARE_EVERY == 0

    def args(self, mb, t, idx) -> tuple:
        """The loss's last argument for the minibatch `idx`; nothing when no row of the update has a target."""
        if not self.rows:
            return ()
        la = (self.idx[idx], self.p[idx], self.per)
        if self.measure:                 # once, on the update's first minibatch, before its step
            self.measure = False
            self.share = self._share(mb, [x[idx] for x in t], la)
        return (la,)

    def _share(self, mb, t, la) -> float:
        from vespasian.train.gradshare import prediction_share
        tr = self.trainer
        with torch.autocast(device_type=tr.device.type, enabled=False):      # full precision, as _measure_share
            out = tr.model(mb)
            rest, _ = _total(ppo_losses(out, *t, tr.cfg.value_loss), tr.cfg.entropy_coef, tr.cfg.value_weight)
            extra, _ = _advice_parts(out.logits, t[0], t[1], *la)
        return float(prediction_share(tr.model.shared_parameters(), tr.advice_weight * extra, rest))

    def report(self, st: dict) -> dict:
        la = {"rows": self.rows, "loss": None, "loss_second": None, "differs": None, "grad_share": self.share,
              "approx_kl_all": st["approx_kl"], "approx_kl_advised": None}
        if self.stats:
            s = torch.stack(self.stats).cpu().double()
            each = len(s) // self.trainer.cfg.passes
            first, second = s[:each].sum(0), s[each:].sum(0)
            both = first + second
            la.update(loss=float(first[0] / first[1]), loss_second=float(second[0] / second[1]) if len(s) > each else None,
                      differs=float(first[2] / first[1]), approx_kl_advised=float(both[3] / both[1]))
            if 2 * self.rows <= self.n:
                st["approx_kl"] = float(both[4] / both[5])
        return {**st, "la": la}


def step_part(start: int, n: int, size: int, accumulate: int) -> tuple[bool, bool, float]:
    """The minibatch of `size` rows from row `start` of a pass over n rows: (it begins an optimiser step, it ends one, its
    share of that step's rows). Without accumulation: (True, True, 1)."""
    step = accumulate * size
    first = start - start % step
    end, rows = min(start + size, n), min(step, n - first)
    return start == first, end == first + rows, (end - start) / rows


def pick_rows(score: torch.Tensor, m: int, gen: torch.Generator) -> tuple[torch.Tensor, torch.Tensor]:
    """m of the n rows, each kept with a chance in proportion to its score (>= 0, how much it teaches), never under KEEP_FLOOR nor
    over 1 -> (Long[m] in random order, Float[m] weights). A mean of weight x loss over the kept rows is, on average over the draws,
    the mean of the loss over all n. The number kept is exact (one draw, systematic sampling over the shuffled rows)."""
    n = len(score)
    s = score.double().clamp(min=1e-12)
    lo, hi = 1e-12 / float(s.max()), 1.0 / float(s.min())         # between these is the factor that makes the chances add up to m
    for _ in range(100):
        mid = (lo * hi) ** 0.5
        lo, hi = (mid, hi) if float((s * mid).clamp(KEEP_FLOOR, 1.0).sum()) < m else (lo, mid)
    p = (s * hi).clamp(KEEP_FLOOR, 1.0)
    order = torch.randperm(n, generator=gen)
    ends = p[order].cumsum(0)
    ends = ends * (m / ends[-1])                                  # (rounding: exactly m whole numbers are passed)
    at = torch.searchsorted(ends, torch.arange(m, dtype=torch.float64) + torch.rand((), generator=gen, dtype=torch.float64), right=True)
    rows = order[at.clamp(max=n - 1)]
    rows = rows[torch.randperm(m, generator=gen)]
    return rows, (m / n / p[rows]).float()


class PPOTrainer:
    """PPO with exactly cfg.passes passes per batch."""

    def __init__(self, model, cfg: PPOConfig, device="cpu", amp: bool = False, compile: bool = False,
                 seed: int | None = None):
        if PPO_PASSES != FROZEN["ppo_passes"]:
            raise AssertionError(f"PPO passes per batch is fixed at {FROZEN['ppo_passes']} [B5]; got {PPO_PASSES}")
        if not isinstance(cfg, PPOConfig):
            raise TypeError("cfg must be a PPOConfig")
        self.model = model
        self.cfg = cfg
        self.device = torch.device(device)
        self.amp = bool(amp)
        self.params = [p for p in model.parameters() if p.requires_grad]
        self.opt = torch.optim.Adam(self.params, lr=cfg.lr)
        self.gen = torch.Generator()
        self.gen.manual_seed(int(seed) if seed is not None else int(torch.randint(0, 2**62, (1,))))
        self.updates = 0
        self.skipped_updates = 0
        self.advice_weight = 1.0
        self.fresh = False      # the next batch was all played by the present weights: set by the learner's load command
        self._step_loss = self._loss_eager
        if compile:
            self._step_loss = torch.compile(self._loss_eager)

    # forward + losses for one minibatch (compiled when compile=True) [B6]
    def _loss_eager(self, batch, actions, old_logp, adv, ret, label, entropy_coef, la=None):
        out = self.model(batch)
        parts = ppo_losses(out, actions, old_logp, adv, ret, label, self.cfg.value_loss)
        total, _ = _total(parts, entropy_coef, self.cfg.value_weight)
        if la is not None:
            extra, stats = _advice_parts(out.logits, actions, old_logp, *la)
            total = total + self.advice_weight * extra
            parts = (*parts, stats)
        return total, parts

    def _autocast(self):
        if self.amp:
            return torch.autocast(device_type=self.device.type, dtype=torch.float16)
        return torch.autocast(device_type=self.device.type, enabled=False)

    def _measure_share(self, batch, t, idx) -> float:
        """Check 2.9d's number, measured in full precision (fp32) even when training runs under fp16 autocast:
        it is a measurement, and in fp16 without loss scaling the separate backward passes it needs overflow
        or underflow (the first 2.4 run logged NaN at every measurement after update 0)."""
        from vespasian.train.gradshare import prediction_share
        with torch.autocast(device_type=self.device.type, enabled=False):
            out = self.model(batch.index(idx))
            parts = ppo_losses(out, *(x[idx] for x in t), self.cfg.value_loss)
        _, rest = _total(parts, self.cfg.entropy_coef, self.cfg.value_weight)
        share = prediction_share(self.model.shared_parameters(), PRED_WEIGHT * parts[3], rest)
        return float(share)

    def update(self, rollout: Rollout, measure_share: bool = False) -> dict:
        """One PPO update (cfg.passes passes over the rollout); every trainer goes through here. On the Mac's GPU
        the allocator's cached blocks are released at the end (vespasian.devmem.release_cache): without it the
        driver's memory grows with every update (each minibatch's shapes differ). Frees memory only, no result
        changes."""
        lr = self.current_lr()
        try:
            st = self._update(rollout, measure_share)
        finally:
            release_cache(self.device)
        # the adaptive learning rate: once per update, after it, from its mean approx_kl; a skipped update (the
        # not-a-number guard restored the weights and the optimiser) changes nothing. Both trainers pass here.
        new, change = (lr, "hold") if st["skipped"] else next_lr(lr, st["approx_kl"], self.cfg, self.fresh)
        if not st["skipped"]:
            self.fresh = False
        if change == "hold" and self.cfg.lr_schedule != "adaptive":
            change = "fixed"
        self.set_lr(new)
        st.update(lr=lr, lr_next=new, lr_change=change)
        return st

    def current_lr(self) -> float:
        """The optimiser's learning rate: every parameter group holds the same one (the only place it lives, so a
        saved optimiser state carries it)."""
        lrs = {float(g["lr"]) for g in self.opt.param_groups}
        if len(lrs) != 1:
            raise RuntimeError(f"the optimiser's parameter groups disagree on the learning rate: {sorted(lrs)}")
        return lrs.pop()

    def shuffle_state(self) -> dict:
        """The minibatch-shuffle generator's state and the updates made (which decide when the prediction share is
        measured, and that measurement draws from the generator): with the weights and the optimiser state, everything
        the next update depends on. "generator" is a CPU tensor on every device."""
        return {"generator": self.gen.get_state().clone(), "updates": int(self.updates)}

    def load_shuffle_state(self, d: dict) -> None:
        self.gen.set_state(d["generator"])
        self.updates = int(d["updates"])

    def set_lr(self, lr: float) -> None:
        for g in self.opt.param_groups:
            g["lr"] = float(lr)

    def _update(self, rollout: Rollout, measure_share: bool = False) -> dict:
        rollout.validate()
        n = len(rollout)
        if n == 0:
            raise ValueError("empty rollout")
        if self.cfg.keep < 1.0:
            raise ValueError("only the fast trainer learns from a share of the decisions (keep)")
        if self.cfg.minibatch not in (None, MINIBATCH):
            raise ValueError("only the fast trainer takes another minibatch")
        dev = self.device
        batch = rollout.batch.to(dev)
        la = _Advised(self, rollout.la) if rollout.la is not None else None
        adv = rollout.advantages.to(dev, torch.float32)
        adv = (adv - adv.mean()) / (adv.std(unbiased=False) + ADV_EPS)   # normalised once per batch
        t = (rollout.actions.to(dev, torch.long), rollout.old_logp.to(dev, torch.float32), adv,
             rollout.returns.to(dev, torch.float32), rollout.opp_label.to(dev, torch.long))

        grad_share = None
        if measure_share:
            idx = torch.randperm(n, generator=self.gen)[:MINIBATCH].to(dev)
            grad_share = self._measure_share(batch, t, idx)

        # snapshot for the not-a-number guard
        saved_params = [p.detach().clone() for p in self.params]
        saved_opt = copy.deepcopy(self.opt.state_dict())

        self.model.train()
        acc = torch.zeros(9, dtype=torch.float32, device=dev)  # pg, vl, pr, ent, correct, nlab, kl, clip, gnorm
        first = torch.zeros(2, dtype=torch.float32, device=dev)  # correct, nlab in pass 1 (before training on them)
        bad = torch.zeros((), dtype=torch.float32, device=dev)
        minibatches = steps = 0
        for pass_no in range(self.cfg.passes):
            perm = torch.randperm(n, generator=self.gen)
            for start in range(0, n, MINIBATCH):
                idx = perm[start:start + MINIBATCH].to(dev)
                mb = batch.index(idx)
                more = la.args(mb, t, idx) if la is not None else ()
                begins, ends, share = step_part(start, n, MINIBATCH, self.cfg.accumulate)
                if begins:
                    self.opt.zero_grad(set_to_none=True)
                with self._autocast():
                    total, parts = self._step_loss(mb, *(x[idx] for x in t), self.cfg.entropy_coef, *more)
                (total if share == 1 else total * share).backward()
                gnorm = torch.zeros((), device=dev)
                if ends:
                    gnorm = torch.nn.utils.clip_grad_norm_(self.params, MAX_GRAD_NORM)
                    self.opt.step()
                    steps += 1
                bad = bad + (~torch.isfinite(total) | ~torch.isfinite(gnorm)).float()
                pg, ent, vl, pr, correct, nlab, kl, clip = parts[:8]
                if more:
                    la.stats.append(parts[8])
                acc += torch.stack([pg.detach(), vl.detach(), pr.detach(), ent.detach(), correct, nlab,
                                    kl, clip, gnorm.detach().float()]).float()
                if pass_no == 0:
                    first += torch.stack([correct, nlab]).float()
                minibatches += 1
        with torch.no_grad():
            params_ok = torch.stack([torch.isfinite(p).all() for p in self.params]).all()
        vals = torch.cat([acc, bad.reshape(1), params_ok.float().reshape(1), first]).tolist()   # one sync
        nonfinite = int(round(vals[9]))
        if vals[10] < 1.0 and nonfinite == 0:
            nonfinite = 1
        skipped = nonfinite > 0
        if skipped:
            with torch.no_grad():
                for p, s in zip(self.params, saved_params):
                    p.copy_(s)
            self.opt.load_state_dict(saved_opt)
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
            # pass 1 only: each minibatch is scored by weights that have not yet trained on it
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
