"""Check 5.9a (the hold-out assertion) and 5.5's reduced pool. Written before the code.

Contract (vespasian/teams5.py, part C):
    top25() -> the 25 frozen pool entries of rank 1-25 (vespasian.pool.frozen.frozen_pool, in rank order)
    pick_holdout(seed) -> {"seed", "top25", "held_out": 3 entries, "trained": the other 22 (rank order)}
        a pure function of the seed (random.Random(f"holdout:{seed}").sample), recorded in the run's config.
    TeamStream(seed, pool=None, require_any=None)   a long-lived `node engine/tools/teams5.js stream` process
        .next() -> {"i", "seed", "packed", "species", "source"}; .close(); a context manager. pool None = full pool.
    assert_no_holdout(species_lists, held_out) -> number of teams checked; raises HoldoutError naming the team and the
        species if any held-out entry appears (5.9a: 0 appearances, asserted over every training game's two teams).
"""
from __future__ import annotations

import pytest

SEED_HOLDOUT = 5902


def test_top25_are_ranks_1_to_25():
    from vespasian.pool.frozen import frozen_pool
    from vespasian.teams5 import top25

    assert top25() == [r["entry"] for r in frozen_pool() if r["rank"] <= 25]


def test_holdout_is_fixed_by_its_seed():
    from vespasian.teams5 import pick_holdout, top25

    a, b = pick_holdout(SEED_HOLDOUT), pick_holdout(SEED_HOLDOUT)
    assert a == b and a["seed"] == SEED_HOLDOUT
    assert len(a["held_out"]) == 3 and len(a["trained"]) == 22
    assert set(a["held_out"]) | set(a["trained"]) == set(top25()) and not set(a["held_out"]) & set(a["trained"])
    assert any(pick_holdout(s)["held_out"] != a["held_out"] for s in range(SEED_HOLDOUT + 1, SEED_HOLDOUT + 6))


def test_training_teams_never_hold_a_held_out_species():
    from vespasian.teams5 import TeamStream, assert_no_holdout, pick_holdout

    h = pick_holdout(SEED_HOLDOUT)
    with TeamStream(SEED_HOLDOUT, pool=h["trained"]) as ts:
        teams = [ts.next() for _ in range(20)]
    assert [t["i"] for t in teams] == list(range(20))
    assert assert_no_holdout([t["species"] for t in teams], h["held_out"]) == 20
    with pytest.raises(Exception, match=h["held_out"][0]):
        assert_no_holdout([t["species"] for t in teams] + [[h["held_out"][0]] * 6], h["held_out"])


def test_holdout_evaluation_teams_each_hold_one():
    from vespasian.teams5 import TeamStream, pick_holdout

    h = pick_holdout(SEED_HOLDOUT)
    with TeamStream(SEED_HOLDOUT + 1, pool=h["top25"], require_any=h["held_out"]) as ts:
        teams = [ts.next() for _ in range(6)]
    assert all(set(t["species"]) & set(h["held_out"]) for t in teams)


def test_the_stream_process_is_closed():
    """Only the process this test started is looked at."""
    from vespasian.teams5 import TeamStream

    ts = TeamStream(SEED_HOLDOUT + 2)
    ts.next()
    proc = ts.proc
    ts.close()
    assert proc.poll() is not None
