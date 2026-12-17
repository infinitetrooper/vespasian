"""Check 6.9: gate cost arithmetic [A8, C20]. Written before the code (vespasian/league/cost.py). The measured times
come from real runs later (6.9 in `verify phase-6`); this is the arithmetic that judges them.

Interface:
    cost.check_games(league_size, best_passes=True) -> games in one check: 1,000 against the best, plus 1,000 against
        each older version gate.select_older picks when the check against the best passes
    cost.share(check_s, k_updates, updates_per_hour) -> check time / (check time + time to train K updates)
    cost.judge(check_s_by_size, k_updates, updates_per_hour) -> {"shares": {size: share}, "max_share", "ok"}
        ok when every measured league size's worst-case check (all older versions played) is at most 10% of time.
        Refuses (ValueError) a K that is missing or not positive: K comes from 5.11's run configuration.
"""
from __future__ import annotations

import pytest

from vespasian.verify.thresholds6 import THRESHOLDS as T


def test_games_per_check_by_league_size():
    from vespasian.league import cost

    assert cost.check_games(1) == 1000
    assert cost.check_games(2) == 2000
    assert cost.check_games(11) == 11_000
    assert cost.check_games(40) == 11_000
    assert cost.check_games(40, best_passes=False) == 1000


def test_share_arithmetic():
    from vespasian.league import cost

    # a 12-minute check after 2 hours of training (K = 600 updates at 300 updates/hour) is 12 / 132 of the time
    assert cost.share(720.0, 600, 300.0) == pytest.approx(720.0 / (720.0 + 7200.0))
    assert cost.share(0.0, 600, 300.0) == 0.0


def test_judge_uses_the_10_percent_mark_on_every_size():
    from vespasian.league import cost

    ok = cost.judge({1: 60.0, 11: 500.0, 40: 790.0}, k_updates=600, updates_per_hour=300.0)
    assert ok["ok"] is True and set(ok["shares"]) == {1, 11, 40}
    assert ok["max_share"] == pytest.approx(790.0 / 7990.0)
    bad = cost.judge({1: 60.0, 11: 500.0, 40: 801.0}, k_updates=600, updates_per_hour=300.0)  # 801 / 8001 > 10%
    assert bad["ok"] is False
    edge = cost.judge({1: 800.0}, k_updates=600, updates_per_hour=300.0)                       # exactly 10%
    assert edge["ok"] is True and edge["max_share"] == pytest.approx(T["6.9"]["max_share"])


def test_k_must_come_from_phase_5():
    from vespasian.league import cost

    for k in (None, 0, -5):
        with pytest.raises(ValueError):
            cost.judge({1: 60.0}, k_updates=k, updates_per_hour=300.0)
    with pytest.raises(ValueError):
        cost.judge({}, k_updates=600, updates_per_hour=300.0)
