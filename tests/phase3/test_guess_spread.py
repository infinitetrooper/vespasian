"""Bug hunt round 1 (2026-12-16): the 'every guess' situations of 3.14d (diff) and 3.16a (speeddiff) are spread
evenly over the chunks instead of filling the first chunks, so the slow all-guess work runs on every process at
once. The count is unchanged: the chunks' guesses always add up to exactly the asked count (capped by n)."""
from __future__ import annotations

import pytest

from vespasian.verify import phase3


@pytest.mark.parametrize("total,sizes", [
    (25_000, [12_500] * 8),                 # the hunt's diff slice
    (500_000, [50_000] * 40),               # the clean formal call's diff (2,000,000 in chunks of 50,000)
    (20_000, [12_500] * 8),                 # the hunt's speeddiff slice
    (600, [5000, 5000, 5000]),              # development counts
    (7, [3, 3, 1]),                         # uneven remainder and a short last chunk
    (10, [3, 3, 1]),                        # more asked than situations: every situation, capped by n
    (0, [5, 5]),
])
def test_guesses_are_spread_over_every_chunk_and_add_up(total, sizes):
    g = phase3.spread_guesses(total, sizes)
    assert len(g) == len(sizes)
    assert sum(g) == min(total, sum(sizes))
    assert all(0 <= x <= s for x, s in zip(g, sizes))
    full = [x for x, s in zip(g, sizes) if s >= -(-min(total, sum(sizes)) // len(sizes))]
    if full:
        assert max(full) - min(full) <= 1      # even: no chunk carries more than one extra


def test_hunt_diff_slice_puts_guesses_on_all_eight_processes():
    g = phase3.spread_guesses(25_000, [12_500] * 8)
    assert g == [3125] * 8
