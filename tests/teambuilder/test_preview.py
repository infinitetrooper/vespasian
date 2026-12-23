"""Real team-preview positions from the Node service through the real model (plan 3.5, 4.1; check C11 at full size).
Needs Node and both add-ons: run with VESPASIAN_TB_ENGINE=1."""
from __future__ import annotations

import os

import pytest

pytestmark = pytest.mark.skipif(os.environ.get("VESPASIAN_TB_ENGINE") != "1", reason="VESPASIAN_TB_ENGINE is not 1")


@pytest.fixture(scope="module")
def pool():
    from vespasian.teambuilder.nodeproc import NodePool
    with NodePool(2) as p:
        yield p


@pytest.fixture(scope="module")
def rows(pool, tmp_path_factory):
    from vespasian.teambuilder import universe as un
    from vespasian.teambuilder.generate import fill, random_team
    u = un.load(un.build(tmp_path_factory.mktemp("u") / "universe.json"))
    return fill(12, lambda i: (random_team(u, un.rng_for(1, "preview", i)), {}), pool.validate, set())[0]


def preview(pool, pairs, **kw):
    return [x for chunk in pool.preview(pairs, **kw) for x in chunk]


def test_order_is_kept_and_a_block_does_not_depend_on_seat_or_battle_seed(pool, rows):
    pairs = [(rows[i % 12].packed, rows[(i + 1 + i // 12) % 12].packed, None) for i in range(60)]
    blocks = preview(pool, pairs)
    assert len(blocks) == 60 and len({b for x in blocks for b in x}) > 100
    assert preview(pool, pairs, seed=77) == blocks
    assert [(b, a) for a, b in preview(pool, [(b, a, None) for a, b, _ in pairs])] == blocks
    assert preview(pool, []) == []


def test_a_shuffle_changes_the_blocks_and_is_seeded(pool, rows):
    a, b = rows[0].packed, rows[1].packed
    plain, one, two, again = preview(pool, [(a, b, None), (a, b, 5), (a, b, 6), (a, b, 5)])
    assert one == again and len({plain, one, two}) == 3


def test_the_model_reads_the_positions(pool, rows):
    from vespasian.teambuilder.judge import load_judge
    from vespasian.teambuilder.matchups import PreviewMatchups
    p = PreviewMatchups(load_judge("golden"), pool)
    p.roster.update({r.id: r for r in rows})
    pairs = [(rows[i].id, rows[j].id) for i in range(4) for j in range(4) if i != j]
    got = dict(zip(pairs, p.estimate(pairs)))
    assert all(0 <= m.score <= 1 and m.v_a is not None for m in got.values())
    assert all(got[a, b].score + got[b, a].score == pytest.approx(1, abs=1e-6) for a, b in pairs)
