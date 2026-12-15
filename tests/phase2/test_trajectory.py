"""From game frames to training data: opponent labels (check 2.9a, unit level) and rewards (2.9e) [C2, C9].

Frames are those of the worker's 'match' mode (engine/src/worker.js):
  decide {t, w, g, s, q, f, kind, rq, obs, opts, actions, request}: a Python side owes a choice with more
         than one option; rq is the decision round (both sides' requests made together share a round)
  end    {t, w, g, reason ('win' | 'tie' | 'turncap' | 'crash' | 'hang' | 'lost'), result {winner, draw, turns},
          decisions, trace: [{s, rq, choice, outcome ('accepted' | 'unavailable' | 'invalid'), forced, q}]}
         trace lists every choice either side sent, in order (bots' and forced ones included; q only for
         choices answered by Python).

Contract (vespasian/selfplay/trajectory.py):
  reward_for(result, side) -> 1.0 win, 0.0 loss, 0.5 draw (an engine tie or the 150-turn cap)
  TrajectoryBuilder(labels=True)
    .begin(g, roles)        roles {"p1": "learner" | "snapshot", "p2": ...} (bot sides are not given)
    .decide(msg)            every decide frame of the game
    .act(g, q, action, logp, value)   what Python answered for decide q
    .end(msg) -> [Trajectory]  one per learner side of a finished game; [] for a discarded game
  Trajectory: .game, .side, .reward, .steps
  Step: .q, .rq, .action, .logp, .value, .opp_label (index into the opponent's options, -1 = none), .opp_q
  Only the learner's decisions whose choice was accepted become steps (a refused one changed nothing in the
  game [C1]). The label is the opponent's accepted choice at the same round, as an index into the options
  list of the opponent's decide frame it was chosen from (opp_q); -1 when the opponent had no choice that
  round or a single (forced) option. labels=False gives the same steps and rewards with every label -1.
  .stats: {"games", "discarded", "steps", "labelled"}
"""
from __future__ import annotations

import pytest


def _decide(g, s, q, rq, actions, kind="move"):
    return {"t": "decide", "w": 0, "g": g, "s": s, "q": q, "f": 0, "kind": kind, "rq": rq, "obs": {},
            "opts": [{} for _ in actions], "actions": list(actions), "request": {}}


def _game(tb, g="G1", roles=None, winner="p1", reason="win", labels_q=True):
    roles = roles or {"p1": "learner", "p2": "learner"}
    tb.begin(g, roles)
    frames = [
        _decide(g, "p1", 1, 1, ["team 12", "team 13", "team 14"], "preview"),
        _decide(g, "p2", 2, 1, ["team 12", "team 23", "team 34"], "preview"),
        _decide(g, "p1", 3, 2, ["move 1 1, move 1 1", "move 2 1, move 1 2"]),
        _decide(g, "p2", 4, 2, ["move 1 1, move 2 1", "move 3 2, move 1 1", "switch 3, move 1 1"]),
        _decide(g, "p2", 5, 2, ["move 3 2, move 1 1", "switch 3, move 1 1"]),   # after a refusal [C1]
        _decide(g, "p1", 6, 4, ["move 1 2, pass", "move 2 2, pass"]),
    ]
    answers = {1: 1, 2: 2, 3: 1, 4: 0, 5: 1, 6: 1}
    for f in frames:
        tb.decide(f)
        tb.act(g, f["q"], answers[f["q"]], -0.1 * f["q"], 0.05 * f["q"])
    trace = [
        {"s": "p1", "rq": 1, "choice": "team 13", "outcome": "accepted", "forced": False, "q": 1},
        {"s": "p2", "rq": 1, "choice": "team 34", "outcome": "accepted", "forced": False, "q": 2},
        {"s": "p1", "rq": 2, "choice": "move 2 1, move 1 2", "outcome": "accepted", "forced": False, "q": 3},
        {"s": "p2", "rq": 2, "choice": "move 1 1, move 2 1", "outcome": "unavailable", "forced": False, "q": 4},
        {"s": "p2", "rq": 2, "choice": "switch 3, move 1 1", "outcome": "accepted", "forced": False, "q": 5},
        {"s": "p2", "rq": 3, "choice": "switch 4, pass", "outcome": "accepted", "forced": True, "q": None},
        {"s": "p1", "rq": 4, "choice": "move 2 2, pass", "outcome": "accepted", "forced": False, "q": 6},
        {"s": "p2", "rq": 4, "choice": "move 1 1, pass", "outcome": "accepted", "forced": True, "q": None},
    ]
    result = None if reason in ("crash", "hang", "lost") else {
        "winner": winner, "draw": winner is None, "turns": 3}
    return tb.end({"t": "end", "w": 0, "g": g, "reason": reason, "result": result, "decisions": 8, "trace": trace})


def test_labels_are_the_opponents_actual_joint_action():
    """Check 2.9a at unit level."""
    from vespasian.selfplay.trajectory import TrajectoryBuilder

    tb = TrajectoryBuilder()
    trajs = {t.side: t for t in _game(tb)}
    assert set(trajs) == {"p1", "p2"}
    p1, p2 = trajs["p1"], trajs["p2"]
    assert [s.q for s in p1.steps] == [1, 3, 6]
    assert [(s.opp_label, s.opp_q) for s in p1.steps] == [(2, 2), (1, 5), (-1, None)]
    # p2's refused decision (q 4) is not a step; its forced round 3 has no decide frame at all
    assert [s.q for s in p2.steps] == [2, 5]
    assert [(s.opp_label, s.opp_q) for s in p2.steps] == [(1, 1), (1, 3)]
    assert [s.rq for s in p1.steps] == [1, 2, 4]
    s = p1.steps[1]
    assert (s.action, s.logp, s.value) == (1, pytest.approx(-0.3), pytest.approx(0.15))
    assert tb.stats["games"] == 1 and tb.stats["labelled"] == 4 and tb.stats["steps"] == 5


def test_rewards_win_loss_draw():
    """Win 1, loss 0, draw 0.5 [C2]."""
    from vespasian.selfplay.trajectory import TrajectoryBuilder, reward_for

    assert reward_for({"winner": "p1", "draw": False}, "p1") == 1.0
    assert reward_for({"winner": "p1", "draw": False}, "p2") == 0.0
    assert reward_for({"winner": None, "draw": True}, "p1") == 0.5
    assert reward_for({"winner": None, "draw": True}, "p2") == 0.5
    trajs = {t.side: t for t in _game(TrajectoryBuilder())}
    assert (trajs["p1"].reward, trajs["p2"].reward) == (1.0, 0.0)
    trajs = {t.side: t for t in _game(TrajectoryBuilder(), g="G2", winner=None, reason="turncap")}
    assert (trajs["p1"].reward, trajs["p2"].reward) == (0.5, 0.5)


def test_snapshot_games_train_the_learner_seat_only():
    from vespasian.selfplay.trajectory import TrajectoryBuilder

    trajs = _game(TrajectoryBuilder(), roles={"p1": "learner", "p2": "snapshot"})
    assert [t.side for t in trajs] == ["p1"]
    assert [(s.opp_label, s.opp_q) for s in trajs[0].steps] == [(2, 2), (1, 5), (-1, None)]


def test_discarded_games_are_dropped_whole():
    from vespasian.selfplay.trajectory import TrajectoryBuilder

    tb = TrajectoryBuilder()
    for i, reason in enumerate(("crash", "hang", "lost")):
        assert _game(tb, g=f"D{i}", reason=reason) == []
    assert tb.stats["discarded"] == 3 and tb.stats["games"] == 0 and tb.stats["steps"] == 0


def test_reward_and_training_data_are_unchanged_by_the_prediction():
    """Check 2.9e at unit level: with labels off, the same steps, actions and rewards."""
    from vespasian.selfplay.trajectory import TrajectoryBuilder

    a = {t.side: t for t in _game(TrajectoryBuilder(labels=True))}
    b = {t.side: t for t in _game(TrajectoryBuilder(labels=False))}
    for side in ("p1", "p2"):
        assert a[side].reward == b[side].reward
        key = lambda s: (s.q, s.rq, s.action, s.logp, s.value)  # noqa: E731
        assert [key(s) for s in a[side].steps] == [key(s) for s in b[side].steps]
        assert all(s.opp_label == -1 for s in b[side].steps)
