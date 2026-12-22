"""4.15b: Encore, Disable and Taunt last one turn more or less depending on whether their target still acts in the turn they
land, which the player sees. Two games that differ in a hidden spread may therefore differ by exactly one turn there, and
by nothing else outside the observed columns."""
import copy

from vespasian.verify.phase4_checks import order_only_lock

NONE = {"choice": None, "choiceKnown": True, "encore": None, "disable": None, "taunt": None, "rampage": None}


def _obs(**locks):
    return {"history": {"mons": {"opp:sylveon": {"locks": {**NONE, **locks}}, "own:camerupt": {"locks": dict(NONE)}}}}


def test_one_turn_of_the_same_lock_is_turn_order():
    for kind, move in (("encore", {"move": "mysticalfire"}), ("disable", {"move": "psychic"}), ("taunt", {})):
        a, b = _obs(**{kind: {**move, "turnsLeft": 2}}), _obs(**{kind: {**move, "turnsLeft": 1}})
        assert order_only_lock(f"lock_{kind}_turns_left", a, b) and order_only_lock(f"lock_{kind}_turns_left", b, a)


def test_anything_else_is_still_a_difference():
    a = _obs(encore={"move": "mysticalfire", "turnsLeft": 3})
    assert not order_only_lock("lock_encore_turns_left", a, _obs(encore={"move": "mysticalfire", "turnsLeft": 1}))
    assert not order_only_lock("lock_encore_turns_left", a, _obs(encore={"move": "psychic", "turnsLeft": 2}))
    assert not order_only_lock("lock_encore_turns_left", a, _obs())
    assert not order_only_lock("lock_encore_move", a, _obs(encore={"move": "mysticalfire", "turnsLeft": 2}))
    c = copy.deepcopy(a)
    c["history"]["mons"]["own:other"] = {"locks": dict(NONE)}
    assert not order_only_lock("lock_encore_turns_left", a, c)
