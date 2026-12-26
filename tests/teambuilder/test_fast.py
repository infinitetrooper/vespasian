"""The fast preview estimate says what the slow one says (vespasian/teambuilder/fast.py). The comparisons need the
engine: VESPASIAN_TB_ENGINE=1."""
import os
import tempfile
from pathlib import Path

import numpy as np
import pytest

from vespasian.teambuilder import universe as un
from vespasian.teambuilder.fast import FastPreview, PairTable
from vespasian.teambuilder.generate import Row, fill, random_team
from vespasian.teambuilder.matchups import PreviewMatchups
from vespasian.teambuilder.universe import rng_for

engine = pytest.mark.skipif(os.environ.get("VESPASIAN_TB_ENGINE") != "1", reason="VESPASIAN_TB_ENGINE is not 1")


def test_the_pair_table_finds_what_was_added_and_nothing_else():
    rng = np.random.default_rng(1)
    keys = rng.permutation(np.unique(rng.integers(0, 1 << 60, 30_000)))
    table = PairTable(len(keys))
    for i in range(0, 20_000, 777):
        part = keys[:20_000][i:i + 777]
        table.add(part, np.arange(i, i + len(part)))
    found = table.find(keys)
    assert (found[:20_000] == np.arange(20_000)).all() and (found[20_000:] == -1).all()
    assert (table.find(np.repeat(keys[:3], 2)) == [0, 0, 1, 1, 2, 2]).all()


@pytest.fixture(scope="module")
def world():
    """A full-size model with random weights, and teams that share sets in every way a search makes them: random ones,
    mixtures of them in another order, and teams with Illusion or Mega Stones."""
    from vespasian.teambuilder.judge import load_judge
    from vespasian.teambuilder.nodeproc import NodePool
    with tempfile.TemporaryDirectory() as d:
        universe = un.load(un.build(Path(d) / "universe.json"))
    with NodePool() as pool:
        rows, _ = fill(1500, lambda i: (random_team(universe, rng_for(11, "fast", i)), {}), pool.validate, set())
        # Rivalry reads genders, which the battle draws for each seat: the slow judge gives two answers itself
        rows = [r for r in rows if not any(m["ability"] == "rivalry" for m in r.team["mons"])]
        tricky = [r for r in rows if any(m["ability"] == "illusion" for m in r.team["mons"])]
        assert len(tricky) >= 3
        base = tricky[:3] + rows[:11]
        rng, mixed = rng_for(12, "mix"), []
        while len(mixed) < 30:
            a, b = rng.sample(base, 2)
            sets = rng.sample(list(zip(a.team["mons"], a.packed.split("]"))), 3) + \
                rng.sample(list(zip(b.team["mons"], b.packed.split("]"))), 3)
            if len({universe.species[m["species"]]["base"] for m, _ in sets}) == 6 == len({m["item"] for m, _ in sets}):
                mixed.append(Row({}, {}, "]".join(p for _, p in sets), f"mixed{len(mixed)}"))
        yield load_judge("fresh:1"), pool, {r.id: r for r in base + mixed}, tricky[:3]


@engine
def test_the_fast_estimate_is_the_slow_one(world):
    judge, pool, roster, tricky = world
    ids = list(roster)
    rng = rng_for(13, "pairs")
    pairs = [tuple(rng.sample(ids, 2)) for _ in range(250)] + [(t.id, i) for t in tricky for i in ids if i != t.id]
    slow = np.array([m[2:] for m in PreviewMatchups(judge, pool, roster).estimate(pairs)])
    assert slow.std() > 1e-3, "the model tells teams apart"
    fast = FastPreview(judge, pool, roster, exact=True, capacity=50_000)
    assert abs(np.array([m[2:] for m in fast.estimate(pairs[:100])]) - slow[:100]).max() < 5e-6
    asked = fast.counts["blocks"]
    assert abs(np.array([m[2:] for m in fast.estimate(pairs)]) - slow).max() < 5e-6
    learned = fast.counts["blocks"]
    assert fast.estimate(pairs) == fast.estimate(pairs)
    assert asked > 0 and fast.counts["blocks"] == learned, "what is known is not asked again"
    quick = FastPreview(judge, pool, roster)
    assert abs(np.array([m[2:] for m in quick.estimate(pairs)]) - slow).max() < 5e-3


@engine
def test_a_full_memory_starts_again(world):
    judge, pool, roster, _ = world
    ids = list(roster)
    pairs = list(zip(ids[:12], ids[12:24]))
    small, large = (FastPreview(judge, pool, roster, exact=True, capacity=c) for c in (450, 50_000))
    for part in (pairs[:6], pairs[6:], pairs[:6]):
        assert np.allclose([m.score for m in small.estimate(part)], [m.score for m in large.estimate(part)], atol=2e-6)
    assert small.used <= 450 < large.used


@engine
def test_prepared_sets_need_no_engine(world):
    judge, pool, roster, tricky = world
    teams = list(roster.values())
    ours, theirs = [*tricky, *teams[3:9]], teams[9:14]
    fast = FastPreview(judge, pool, roster, exact=True, capacity=50_000)
    fast.prepare([s for r in ours for s in r.packed.split("]")], [r.packed for r in theirs])
    blocks, pairs = fast.counts["blocks"], [(a.id, b.id) for a in ours for b in theirs]
    slow = PreviewMatchups(judge, pool, roster).estimate(pairs)
    assert abs(np.array([m[2:] for m in fast.estimate(pairs)]) - np.array([m[2:] for m in slow])).max() < 5e-6
    assert fast.counts["blocks"] == blocks


@engine
def test_sets_of_the_same_pokemon_may_share_a_block(world):
    """A search asks about many sets of one Pokemon at once."""
    judge, pool, roster, _ = world
    teams = list(roster.values())[3:9]
    changed = [Row({}, {}, r.packed.replace("|" + r.packed.split("|", 6)[5] + "|", f"|{nature}|", 1), f"{r.id}-{nature}")
               for r in teams for nature in ("Adamant", "Timid")]
    roster = {r.id: r for r in teams + changed}
    pairs = [(a.id, b.id) for a in changed for b in teams]
    slow = np.array([m[2:] for m in PreviewMatchups(judge, pool, roster).estimate(pairs)])
    fast = FastPreview(judge, pool, roster, exact=True, capacity=50_000)
    assert abs(np.array([m[2:] for m in fast.estimate(pairs)]) - slow).max() < 5e-6
    assert fast.counts["blocks"] < fast.counts["facts"] / 18, "most of a block is new"
