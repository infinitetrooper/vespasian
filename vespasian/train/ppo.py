"""The real PPO trainer (checks 2.2a, 2.2b; the not-a-number guard used by 2.7a). Later phases keep it.

Fixed settings (not on the attempt menu; decisions.md "Phase 2 attempt knobs"):
    PPO_PASSES = 2       passes over each batch [B5]; asserted equal to FROZEN["ppo_passes"] when a trainer is made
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

    PPOConfig(lr, entropy_coef, batch_size, gae_lambda, lr_schedule="fixed", target_kl=None, lr_min=None, lr_max=None)
        the trainer's menu knobs only (frozen dataclass). lr_schedule "fixed" (the default and the only behaviour before
        2026-12-22): the learning rate never changes. "adaptive" (user decision 2026-12-22, decisions.md "Adaptive
        learning rate"): cfg.lr is the starting rate and after every update next_lr() sets the next one from the
        update's mean approx_kl, within [lr_min, lr_max].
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
    PPOTrainer(model, cfg, device="cpu", amp=False, compile=False, seed=None).update(rollout, measure_share=False)

The model is called as model(batch) and returns (logits [B, N] with -inf where illegal, value [B] in 0-1,
pred_logits [B, P] with -inf where not an opponent option, or None). Per minibatch the loss is
    POLICY_WEIGHT x clipped surrogate - entropy_coef x entropy + VALUE_WEIGHT x MSE(value, return)
    + PRED_WEIGHT x cross-entropy(pred_logits, opp_label) over the rows that have a label.
Advantages are normalised once over the whole batch (mean 0, standard deviation 1). The value loss is not
clipped (as Phase 0's measured learner step). Adam on full-precision weights; with amp=True the forward
pass runs under fp16 autocast (no loss scaling, as Phase 0's learner step) [B6].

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
MAX_GRAD_NORM = 0.5
ADV_EPS = 1e-8
LR_SCHEDULES = ("fixed", "adaptive")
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
    """The trainer's menu knobs only. No discount (fixed at 1 [C2]) and no passes (fixed at 2 [B5])."""
    lr: float = 3e-4
    entropy_coef: float = 0.01
    batch_size: int = 8192
    gae_lambda: float = 0.95
    lr_schedule: str = "fixed"
    target_kl: float | None = None
    lr_min: float | None = None
    lr_max: float | None = None

    def __post_init__(self):
        if not (isinstance(self.lr, (int, float)) and math.isfinite(self.lr) and self.lr > 0):
            raise ValueError(f"lr must be a positive number, got {self.lr!r}")
        if not (isinstance(self.entropy_coef, (int, float)) and math.isfinite(self.entropy_coef)
                and self.entropy_coef >= 0):
            raise ValueError(f"entropy_coef must be a number >= 0, got {self.entropy_coef!r}")
        if isinstance(self.batch_size, bool) or not isinstance(self.batch_size, int) or self.batch_size <= 0:
            raise ValueError(f"batch_size must be a positive integer, got {self.batch_size!r}")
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

    def __len__(self) -> int:
        return len(self.batch)

    def validate(self) -> None:
        n = len(self.batch)
        for name in ("actions", "old_logp", "old_value", "advantages", "returns", "opp_label"):
            t = getattr(self, name)
            if not isinstance(t, torch.Tensor) or t.dim() != 1 or t.shape[0] != n:
                raise ValueError(f"Rollout.{name} must be a 1-D tensor of length {n}")


# ---------------------------------------------------------------------------------------------- losses
def ppo_losses(out, actions, old_logp, adv, ret, label):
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
    value_loss = (out.value.float() - ret).pow(2).mean()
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


def _total(parts, entropy_coef):
    pg, ent, vl, pr = parts[0], parts[1], parts[2], parts[3]
    rest = POLICY_WEIGHT * pg - entropy_coef * ent + VALUE_WEIGHT * vl
    return rest + PRED_WEIGHT * pr, rest


# ---------------------------------------------------------------------------------------------- trainer
class PPOTrainer:
    """PPO with exactly PPO_PASSES passes per batch. No setting changes the number of passes."""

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
        self.fresh = False      # the next batch was all played by the present weights: set by the learner's load command
        self._step_loss = self._loss_eager
        if compile:
            self._step_loss = torch.compile(self._loss_eager)

    # forward + losses for one minibatch (compiled when compile=True) [B6]
    def _loss_eager(self, batch, actions, old_logp, adv, ret, label, entropy_coef):
        out = self.model(batch)
        parts = ppo_losses(out, actions, old_logp, adv, ret, label)
        total, _ = _total(parts, entropy_coef)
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
            parts = ppo_losses(out, *(x[idx] for x in t))
        _, rest = _total(parts, self.cfg.entropy_coef)
        share = prediction_share(self.model.shared_parameters(), PRED_WEIGHT * parts[3], rest)
        return float(share)

    def update(self, rollout: Rollout, measure_share: bool = False) -> dict:
        """One PPO update (PPO_PASSES passes over the rollout); every trainer goes through here. On the Mac's GPU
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
        dev = self.device
        batch = rollout.batch.to(dev)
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
        minibatches = 0
        for pass_no in range(PPO_PASSES):
            perm = torch.randperm(n, generator=self.gen)
            for start in range(0, n, MINIBATCH):
                idx = perm[start:start + MINIBATCH].to(dev)
                mb = batch.index(idx)
                self.opt.zero_grad(set_to_none=True)
                with self._autocast():
                    total, parts = self._step_loss(mb, *(x[idx] for x in t), self.cfg.entropy_coef)
                total.backward()
                gnorm = torch.nn.utils.clip_grad_norm_(self.params, MAX_GRAD_NORM)
                bad = bad + (~torch.isfinite(total) | ~torch.isfinite(gnorm)).float()
                self.opt.step()
                pg, ent, vl, pr, correct, nlab, kl, clip = parts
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
        return {
            "passes": PPO_PASSES,
            "minibatches": minibatches,
            "optimizer_steps": minibatches,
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
            "grad_norm": vals[8] / m,
            "samples": n,
        }
