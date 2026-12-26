"""Check 5.5c: one training game in five is played against an earlier version [A10]."""
from __future__ import annotations


def test_the_trainprogram_spreads_snapshot_games_exactly():
    """The existing TrainProgram rule gives exactly 20% over any 5 consecutive games (reused unchanged)."""
    from vespasian.selfplay.actor import TrainProgram

    p = TrainProgram("selfplay", ["a", "b"], 1, 0.95, ring=None, snapshot_share=0.2)
    picks = []
    for i in range(1000):
        p.i = i
        picks.append(p._is_snapshot_game())
    assert sum(picks) == 200 and all(sum(picks[j:j + 5]) == 1 for j in range(0, 1000, 5))
