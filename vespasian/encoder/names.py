"""Name hiding [C5, C15a] (check 4.24).

    NAME_HIDDEN_SHARE = 0.25
    hides_names(game_seed, purpose) -> bool     'training': a seeded draw, pure in the game seed, at the share;
                                                'evaluation': always False; anything else raises ValueError
    check_purpose(purpose, hide_names)          raises ValueError if names would be hidden in an evaluation game
    mask_names(pos, schema) -> pos              every name-ID column (schema field name_id) that holds an ID (not
                                                0 = none) set to the dictionary's reserved 2 ("name hidden"); every
                                                other column, and the input arrays, unchanged (a new dict is returned)

A "name" is a learned ID of a species, move, item or ability; types, properties and description-vector rows are not
names and stay (decisions.md, "Phase 4 name hiding"). A game that hides names hides them in every decision of the
game, because the draw depends only on the game seed. The unknown ID (1, closed sheets) is hidden too: it is still
the name column, and its known/unknown marker, which is not a name, keeps saying it is unknown.
"""
from __future__ import annotations

import numpy as np

NAME_HIDDEN_SHARE = 0.25
HIDDEN = 2  # the dictionary's reserved "name hidden" ID (vespasian/dictionary: reserved["hidden"])
PURPOSES = ("training", "evaluation")
_SALT = 0x4E414D45_48494445  # "NAMEHIDE": keeps this draw independent of the game's other seeded draws
_M64 = (1 << 64) - 1


def _mix64(x: int) -> int:
    """splitmix64's finaliser: a fixed, well-mixed function of a 64-bit integer."""
    x = (x + 0x9E3779B97F4A7C15) & _M64
    x = ((x ^ (x >> 30)) * 0xBF58476D1CE4E5B9) & _M64
    x = ((x ^ (x >> 27)) * 0x94D049BB133111EB) & _M64
    return x ^ (x >> 31)


def hides_names(game_seed: int, purpose: str) -> bool:
    if purpose not in PURPOSES:
        raise ValueError(f"hides_names: purpose must be one of {PURPOSES}, not {purpose!r}")
    if isinstance(game_seed, bool) or not isinstance(game_seed, (int, np.integer)):
        raise ValueError(f"hides_names: game seed must be an integer, not {game_seed!r}")
    if purpose == "evaluation":
        return False
    u = _mix64((int(game_seed) ^ _SALT) & _M64) >> 11  # 53 uniform bits
    return u < int(NAME_HIDDEN_SHARE * (1 << 53))


def check_purpose(purpose: str, hide_names: bool) -> None:
    if purpose not in PURPOSES:
        raise ValueError(f"check_purpose: purpose must be one of {PURPOSES}, not {purpose!r}")
    if purpose == "evaluation" and hide_names:
        raise ValueError("names are never hidden in an evaluation game (4.24)")


def mask_names(pos: dict, schema: dict) -> dict:
    out = dict(pos)
    copied = set()
    for f in schema["fields"]:
        if not f.get("name_id"):
            continue
        t = f["tensor"]
        if t not in out:
            continue
        if t not in copied:
            out[t] = np.array(out[t], copy=True)
            copied.add(t)
        col = out[t][..., f["column"]]
        col[col != 0] = HIDDEN
        out[t][..., f["column"]] = col
    return out
