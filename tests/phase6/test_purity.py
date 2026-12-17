"""Checks 6.6 and 6.13 (their training-data parts): yardstick and rating games never enter training data, and only the
learner's side of a game against a frozen version does [A10, C3, C23]. Written before the code
(vespasian/league/purity.py).

Interface:
    purity.TRAINABLE = {"train_self", "train_past"}
    purity.NEVER_TRAINED = {"gate", "yardstick", "rating", "final", "top_choice", "same_vs_same"}
    purity.PurityError (AssertionError)
    purity.assert_trainable(game)                     raises PurityError unless game["kind"] is trainable
    purity.training_positions(game) -> list           the positions of a finished game that may be trained on:
        both seats of a "train_self" game, only game["learner_seat"]'s of a "train_past" game; PurityError for any
        other kind. game = {"kind", "learner_seat", "positions": {"p1": [...], "p2": [...]}}
    purity.TrainingFeed()  .add(game) (through training_positions) and .counts -> {kind: games}; the counts of every
        never-trained kind stay 0 by construction
"""
from __future__ import annotations

import pytest


def _game(kind, seat="p1"):
    return {"kind": kind, "learner_seat": seat, "positions": {"p1": ["a1", "a2"], "p2": ["b1"]}}


@pytest.mark.parametrize("kind", ["gate", "yardstick", "rating", "final", "top_choice", "same_vs_same", "other"])
def test_evaluation_games_are_refused(kind):
    from vespasian.league import purity

    with pytest.raises(purity.PurityError):
        purity.assert_trainable(_game(kind))
    with pytest.raises(purity.PurityError):
        purity.training_positions(_game(kind))
    feed = purity.TrainingFeed()
    with pytest.raises(purity.PurityError):
        feed.add(_game(kind))
    assert feed.counts.get(kind, 0) == 0


def test_self_play_trains_both_seats_past_version_games_only_the_learner():
    from vespasian.league import purity

    assert purity.training_positions(_game("train_self")) == ["a1", "a2", "b1"]
    assert purity.training_positions(_game("train_past", "p2")) == ["b1"]
    assert purity.training_positions(_game("train_past", "p1")) == ["a1", "a2"]
    feed = purity.TrainingFeed()
    feed.add(_game("train_self"))
    feed.add(_game("train_past", "p2"))
    assert feed.counts == {"train_self": 1, "train_past": 1}
    assert feed.positions == ["a1", "a2", "b1", "b1"]
    assert purity.NEVER_TRAINED.isdisjoint(purity.TRAINABLE)
