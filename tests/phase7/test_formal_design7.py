"""The formal design changes of 2026-12-20 (user decisions, docs/decisions.md), written before the code.

7.2: the engine run waits for one gate cycle after the resume, not two: it ends after updates // K + 1 checks
     (checks7.stop_checks_7_2), so the gate is shown to fire and act once during training after the kill.
"""
from __future__ import annotations


def test_7_2_ends_one_gate_cycle_after_the_checks_reached_by_the_kill():
    from vespasian.ops import checks7

    assert checks7.stop_checks_7_2(50, 100) == 1        # formal: K above 50 -> killed before check 1; check 1 after
    assert checks7.stop_checks_7_2(10, 2) == 6          # development: 5 checks by the kill, one more after it
    assert checks7.stop_checks_7_2(50, 50) == 2
