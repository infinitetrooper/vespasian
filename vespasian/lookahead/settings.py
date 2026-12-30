"""The optional "look_ahead" block of a model settings file (docs/think-ahead-plan.md 4.1).

    "look_ahead": {"play": {"depth": 1}, "train": {"depth": 0}}

    PLAY, TRAIN                        key -> (default, check): every setting; a key left out has its default
    check(block, key="look_ahead") -> block    SettingsError names the first problem by its exact key
    filled(block) -> {"play", "train"}         a new, checked block with every key present
    play(block, depth=None) -> dict | None     what a seat plays with: every key, or None when it does not look ahead.
        `block` None is a model without a block; `depth` replaces the block's
    train(block) -> dict | None                the same for the learner's advice (None too when its share is 0)
    seats(blocks) -> dict | None               {"A": block or None, ...} -> each seat's play(); None when all are off
"""
from __future__ import annotations

from vespasian.models import SHARE, _fail, _number, _object, _one_of

RULES = ("reweight", "best_reply", "equilibrium", "anchored")
OPP_MODELS = ("seat", "predict")
REPLIES = ("top", "cover")


def _whole(low: int, high: int):
    def check_whole(v, key):
        if isinstance(v, bool) or not isinstance(v, int) or not low <= v <= high:
            _fail(key, f"must be a whole number from {low} to {high}, got {v!r}")
    return check_whole


BOTH = {
    "depth": (0, _whole(0, 3)),                         # turns looked ahead; 0 is off
    "my_width": (6, _whole(2, 12)),                     # how many of my options
    "opp_width": (3, _whole(1, 6)),                     # how many of the opponent's
    "worlds": (1, _whole(1, 4)),                        # sampled worlds a decision
    "temperature": (0.03, _number(0.005, 1)),           # in win chance; lower trusts the looked-ahead values more
    "skip_top_prob": (1.0, _number(0.5, 1)),            # no look-ahead when the favourite has this much; 1 = never skip
    "max_leaves": (150, _whole(1, 400)),                # model rows a decision
}
PLAY = {
    **BOTH,
    "rule": ("reweight", _one_of(*RULES)),              # select.improved
    "opp_model": ("seat", _one_of(*OPP_MODELS)),        # where the opponent's mix comes from
    "budget_ms": (0, _whole(0, 60_000)),                # 0 = no time limit
    "replies": ("top", _one_of(*REPLIES)),              # engine/src/lookahead/replies.js
    "switches": ("random", _one_of("random", "model")), # who comes in for a fainted Pokémon in a simulated turn
    "opp_temperature": (0.1, _number(0.005, 1)),        # rule "anchored": how strongly the opponent is taken to answer me
    # Team preview (open sheets only; docs/look-ahead.md). preview: 0 off; 1 both sides choose and the leads come in; 2, 3:
    # one or two turns are then played on by the model's own policy, as the deeper turns of `depth` are
    "preview": (0, _whole(0, 3)),
    "preview_worlds": (0, _whole(0, 16)),               # sampled worlds a team-preview decision; 0: as `worlds`
}
TRAIN = {
    **BOTH,
    # Three defaults differ from play's (docs/verification/look-ahead/LA6b.md). The opponent's favourite alone keeps 97% of
    # the advice's worth for a third of the simulated turns. At temperature 0.03 the target takes probability off the
    # policy's favourite wherever one look-ahead likes another option, and a network that cannot tell those positions
    # apart only gets softer (entropy +0.5 in 24 updates at share 0.25); 0.2 is nearly linear in the win chances, and
    # weight 0.3 gives it the gradient that 0.03 had at weight 0.1.
    "opp_width": (1, BOTH["opp_width"][1]),
    "temperature": (0.2, BOTH["temperature"][1]),
    "share": (0.05, SHARE),                             # of the learner's turn decisions that get advice
    "weight": (0.3, _number(0, 10)),                    # of the extra loss (LA6.md: at 1 with temperature 0.03 it drowns PPO's gradient)
}
PARTS = {"play": PLAY, "train": TRAIN}
_BLOCK = _object({}, {part: _object({}, {k: checker for k, (_, checker) in table.items()})
                      for part, table in PARTS.items()})


def check(block: dict, key: str = "look_ahead") -> dict:
    _BLOCK(block, key)
    return block


def filled(block: dict, key: str = "look_ahead") -> dict:
    check(block, key)
    return {part: {**{k: default for k, (default, _) in table.items()}, **block.get(part, {})}
            for part, table in PARTS.items()}


def play(block: dict | None, depth: int | None = None, key: str = "look_ahead") -> dict | None:
    out = filled({} if block is None else block, key)["play"]
    if depth is not None:
        PLAY["depth"][1](depth, f"{key}.play.depth")
        out["depth"] = depth
    return out if out["depth"] else None


def train(block: dict | None) -> dict | None:
    out = filled({} if block is None else block)["train"]
    return out if out["depth"] and out["share"] else None


def seats(blocks: dict | None) -> dict | None:
    out = {seat: play(block, key=f"look_ahead.{seat}") for seat, block in (blocks or {}).items()}
    return out if any(out.values()) else None
