"""The attempt configuration (check 2.0e): only the menu knobs may change between attempts of the learning
proof (implementation-plan.md, Phase 2, "Attempt menu").

    MENU            ("lr", "entropy_coef", "batch_size", "gae_lambda", "snapshot_share", "width")
    AttemptConfig   frozen dataclass whose fields are exactly MENU; checked when made
    ATTEMPT_1       the plan's starting values: lr 3e-4, entropy bonus 0.01, batch 8,192 decisions,
                    advantage smoothing 0.95, snapshot share 0.20 [A10], width = ThinNet's DEFAULT_WIDTH (U2)
    load_attempt_config(path) -> AttemptConfig
                    a JSON object holding any subset of MENU; missing knobs keep ATTEMPT_1's values. Any other
                    key (discount, passes, prediction weight, clip, workers, transport, reward, side tasks, ...)
                    or a bad value raises AttemptConfigError (a ValueError) naming the problem.
    cfg.ppo_config() -> PPOConfig with the four trainer knobs.

Not on the menu, so not here at all: thresholds, the evaluation method, "self-play only", the reward, the
discount (fixed at 1 [C2]), PPO passes (fixed at 2 [B5]), workers, transport, operating point [B5, B8],
side tasks and the prediction weight [C9].
"""
from __future__ import annotations

import dataclasses
import json
import math
from pathlib import Path

from vespasian.model.net import DEFAULT_WIDTH, HEAD_DIM
from vespasian.train.ppo import PPOConfig
from vespasian.verify.thresholds2 import THRESHOLDS

MENU = ("lr", "entropy_coef", "batch_size", "gae_lambda", "snapshot_share", "width")
_T = THRESHOLDS["2.0e"]
SNAPSHOT_SHARE_MIN = _T["snapshot_share_min"]
SNAPSHOT_SHARE_MAX = _T["snapshot_share_max"]


class AttemptConfigError(ValueError):
    """An attempt configuration with a key off the menu or a value outside what the plan allows."""


def _number(name, v) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise AttemptConfigError(f"{name} must be a finite number, got {v!r}")
    return float(v)


def _pos_int(name, v) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or v <= 0:
        raise AttemptConfigError(f"{name} must be a positive integer, got {v!r}")
    return v


@dataclasses.dataclass(frozen=True)
class AttemptConfig:
    lr: float
    entropy_coef: float
    batch_size: int
    gae_lambda: float
    snapshot_share: float
    width: int

    def __post_init__(self):
        lr = _number("lr", self.lr)
        if lr <= 0:
            raise AttemptConfigError(f"lr must be > 0, got {self.lr!r}")
        ent = _number("entropy_coef", self.entropy_coef)
        if ent < 0:
            raise AttemptConfigError(f"entropy_coef must be >= 0, got {self.entropy_coef!r}")
        _pos_int("batch_size", self.batch_size)
        lam = _number("gae_lambda", self.gae_lambda)
        if not 0.0 <= lam <= 1.0:
            raise AttemptConfigError(f"gae_lambda must be in [0, 1], got {self.gae_lambda!r}")
        share = _number("snapshot_share", self.snapshot_share)
        if not SNAPSHOT_SHARE_MIN <= share <= SNAPSHOT_SHARE_MAX:
            raise AttemptConfigError(
                f"snapshot_share must be in [{SNAPSHOT_SHARE_MIN}, {SNAPSHOT_SHARE_MAX}] [A10], got {self.snapshot_share!r}")
        _pos_int("width", self.width)
        if self.width % HEAD_DIM:
            raise AttemptConfigError(f"width must be a multiple of {HEAD_DIM} (the model's head size), got {self.width}")
        for name in ("lr", "entropy_coef", "gae_lambda", "snapshot_share"):
            object.__setattr__(self, name, float(getattr(self, name)))

    def ppo_config(self) -> PPOConfig:
        return PPOConfig(lr=self.lr, entropy_coef=self.entropy_coef, batch_size=self.batch_size,
                         gae_lambda=self.gae_lambda)

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)


ATTEMPT_1 = AttemptConfig(lr=_T["lr"], entropy_coef=_T["entropy_coef"], batch_size=_T["batch_size"],
                          gae_lambda=_T["gae_lambda"], snapshot_share=_T["snapshot_share"], width=DEFAULT_WIDTH)

assert tuple(f.name for f in dataclasses.fields(AttemptConfig)) == MENU == _T["menu"]


def attempt_config_from_dict(d) -> AttemptConfig:
    if not isinstance(d, dict):
        raise AttemptConfigError(f"an attempt configuration must be a JSON object, got {type(d).__name__}")
    off = sorted(k for k in d if k not in MENU)
    if off:
        raise AttemptConfigError(f"not on the attempt menu: {off} (the menu is {list(MENU)})")
    return dataclasses.replace(ATTEMPT_1, **d)


def load_attempt_config(path) -> AttemptConfig:
    try:
        d = json.loads(Path(path).read_text())
    except json.JSONDecodeError as e:
        raise AttemptConfigError(f"{path}: not valid JSON ({e})") from None
    return attempt_config_from_dict(d)
