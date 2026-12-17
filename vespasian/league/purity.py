"""Checks 6.5c, 6.6b and 6.13c: what may enter training data [A10, C3, C23].

Only training games are trained on: learner-vs-learner games ("train_self", both seats) and learner-vs-past-version
games ("train_past", the learner's seat only). Gate, yardstick, rating, final-test, top-choice and same-versus-same
games never are; anything else is refused too (an unknown kind is never trainable).

    TRAINABLE = {"train_self", "train_past"}
    NEVER_TRAINED = {"gate", "yardstick", "rating", "final", "top_choice", "same_vs_same"}
    PurityError (AssertionError)
    assert_trainable(game)                raises PurityError unless game["kind"] is trainable
    training_positions(game) -> list      both seats' positions of a "train_self" game (p1's then p2's), only
                                          game["learner_seat"]'s of a "train_past" game; PurityError otherwise
                                          game = {"kind", "learner_seat", "positions": {"p1": [...], "p2": [...]}}
    TrainingFeed()   .add(game) goes through training_positions; .counts {kind: games}; .positions (all added)
                     The counts of every never-trained kind stay 0 by construction (add refuses them first).
"""
from __future__ import annotations

TRAINABLE = frozenset({"train_self", "train_past"})
NEVER_TRAINED = frozenset({"gate", "yardstick", "rating", "final", "top_choice", "same_vs_same"})
SEATS = ("p1", "p2")


class PurityError(AssertionError):
    """A game that must never be trained on reached the training data."""


def assert_trainable(game: dict) -> None:
    kind = game.get("kind")
    if kind not in TRAINABLE:
        why = "an evaluation game" if kind in NEVER_TRAINED else "not a training game"
        raise PurityError(f"game kind {kind!r} is {why}; only {sorted(TRAINABLE)} games enter training data")


def training_positions(game: dict) -> list:
    assert_trainable(game)
    pos = game["positions"]
    if game["kind"] == "train_self":
        return list(pos.get("p1", [])) + list(pos.get("p2", []))
    seat = game.get("learner_seat")
    if seat not in SEATS:
        raise PurityError(f"a train_past game needs the learner's seat (p1 or p2), got {seat!r}")
    return list(pos.get(seat, []))


class TrainingFeed:
    def __init__(self) -> None:
        self.counts: dict[str, int] = {}
        self.positions: list = []

    def add(self, game: dict) -> list:
        got = training_positions(game)
        self.counts[game["kind"]] = self.counts.get(game["kind"], 0) + 1
        self.positions.extend(got)
        return got

    def never_trained_counts(self) -> dict:
        return {k: self.counts.get(k, 0) for k in sorted(NEVER_TRAINED)}


__all__ = ["TRAINABLE", "NEVER_TRAINED", "PurityError", "assert_trainable", "training_positions", "TrainingFeed"]


def run_checks(seed: int = 0, out_dir=None, dev: bool = True) -> list:
    """6.6b and 6.13c: yardstick and rating games (and every other evaluation kind) never enter training data.
    -> [{"id", "pass", "measured", "threshold"}]"""
    feed = TrainingFeed()
    refused = {}
    for kind in sorted(NEVER_TRAINED):
        try:
            feed.add({"kind": kind, "learner_seat": "p1", "positions": {"p1": ["a"], "p2": ["b"]}})
            refused[kind] = False
        except PurityError:
            refused[kind] = True
    feed.add({"kind": "train_self", "learner_seat": "p1", "positions": {"p1": ["a"], "p2": ["b"]}})
    counts = feed.never_trained_counts()
    out = []
    for cid, kinds in (("6.6b", ("yardstick",)), ("6.13c", ("rating",))):
        ok = all(refused[k] and counts[k] == 0 for k in kinds) and feed.counts.get("train_self") == 1
        out.append({"id": cid, "pass": bool(ok), "measured": {"refused": refused, "never_trained_counts": counts},
                    "threshold": {"training_games": 0}})
    return out
