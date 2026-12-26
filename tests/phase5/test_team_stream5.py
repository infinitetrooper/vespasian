"""The team stream (vespasian/teams5.py) and the one process it starts."""
from __future__ import annotations

from vespasian.pool.frozen import frozen_pool
from vespasian.teams5 import TeamStream

SEED = 5902


def test_teams_come_in_order_from_the_listed_pool():
    pool = [r["entry"] for r in frozen_pool() if r["rank"] <= 22]
    with TeamStream(SEED, pool=pool, require_any=pool[:3]) as ts:
        teams = ts.take(10)
    assert [t["i"] for t in teams] == sorted({t["i"] for t in teams})
    assert all(set(t["species"]) <= set(pool) and set(t["species"]) & set(pool[:3]) for t in teams)


def test_the_stream_process_is_closed():
    """Only the process this test started is looked at."""
    ts = TeamStream(SEED + 2)
    ts.next()
    proc = ts.proc
    ts.close()
    assert proc.poll() is not None
