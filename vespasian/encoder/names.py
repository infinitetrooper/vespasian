"""Name hiding [C5, C15a] (check 4.24). STUB: track E2 builds it.

    NAME_HIDDEN_SHARE = 0.25
    hides_names(game_seed, purpose) -> bool     'training': a seeded draw, pure in the game seed, at the share;
                                                'evaluation': always False; anything else raises ValueError
    check_purpose(purpose, hide_names)          raises ValueError if names would be hidden in an evaluation game
    mask_names(pos, schema) -> pos              every name-ID column (schema field name_id) that holds a real ID
                                                (not 0 = none) set to the dictionary's reserved 2 ("name hidden")
"""
from __future__ import annotations


def hides_names(game_seed: int, purpose: str) -> bool:
    raise NotImplementedError("STUB: track E2")


def check_purpose(purpose: str, hide_names: bool) -> None:
    raise NotImplementedError("STUB: track E2")


def mask_names(pos: dict, schema: dict) -> dict:
    raise NotImplementedError("STUB: track E2")
