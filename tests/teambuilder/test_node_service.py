"""The pool of Node services (plan 3.5). Needs Node: run with VESPASIAN_TB_ENGINE=1."""
from __future__ import annotations

import os

import pytest

pytestmark = pytest.mark.skipif(os.environ.get("VESPASIAN_TB_ENGINE") != "1", reason="VESPASIAN_TB_ENGINE is not 1")


@pytest.fixture(scope="module")
def universe(tmp_path_factory):
    from vespasian.teambuilder import universe as un
    return un.load(un.build(tmp_path_factory.mktemp("u") / "universe.json"))


@pytest.fixture(scope="module")
def pool():
    from vespasian.teambuilder.nodeproc import NodePool
    with NodePool(2) as p:
        yield p


@pytest.fixture(scope="module")
def teams(universe):
    from vespasian.teambuilder.generate import random_team
    from vespasian.teambuilder.universe import rng_for
    return [random_team(universe, rng_for(1, "node-test", i)) for i in range(150)]


def test_replies_come_back_in_request_order(pool, teams):
    replies = pool.validate(teams)
    assert len(replies) == 150 and all(r["ok"] for r in replies)
    assert [r["packed"] for r in replies] == [pool.validate([t])[0]["packed"] for t in teams]
    assert pool.validate([]) == []


def test_export_and_import_round_trip(pool, teams):
    packed = [r["packed"] for r in pool.validate(teams)]
    back = pool.import_texts(pool.export(packed))
    assert [r["packed"] for r in back] == packed
    assert [r["team"] for r in back] == teams


def test_an_error_names_the_cause_and_the_pool_stays_usable(pool, teams):
    from vespasian.teambuilder.nodeproc import NodeError
    with pytest.raises(NodeError, match="validate: TypeError"):
        pool.validate([{"nothing": 1}])
    assert pool.validate(teams[:1])[0]["ok"]


def test_close_stops_its_own_processes_only():
    from vespasian.teambuilder.nodeproc import NodePool
    a, b = NodePool(1), NodePool(1)
    a.close()
    assert a.processes[0].poll() is not None and b.processes[0].poll() is None
    b.close()


def test_a_dead_process_is_reported(teams):
    from vespasian.teambuilder.nodeproc import NodeError, NodePool
    with NodePool(1) as p:
        p.processes[0].kill()
        p.processes[0].wait()
        with pytest.raises(NodeError, match="exited"):
            p.validate(teams[:1])
