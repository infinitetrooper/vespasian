"""Loading a judge, and the model's estimate of a pair (plan 3.6, 4.2). The model code is real, the weights small; no
Node: the positions are made-up bytes. The real positions are test_preview.py's."""
from __future__ import annotations

import pytest

from vespasian.teambuilder import judge as ju
from vespasian.teambuilder.generate import Row
from vespasian.teambuilder.matchups import Cache, PreviewMatchups

GOLDEN = str(ju.GOLDEN)


@pytest.fixture(scope="module")
def golden():
    return ju.load_judge("golden")


def test_a_model_judge_says_what_it_is(golden):
    d = golden.describe()
    assert d["spec"] == "golden" and d["kind"] == "model" and len(d["weights_sha256"]) == 64
    assert d["meta"]["version"] == 0
    by_path = ju.load_judge(GOLDEN).describe()
    assert by_path["spec"] == GOLDEN and by_path["weights_sha256"] == d["weights_sha256"]


def test_fresh_judges_are_seeded_and_full_size():
    a = ju.load_judge("fresh:1")
    assert sum(p.numel() for p in a.model.parameters()) > 4_500_000
    assert a.describe()["weights_sha256"] == ju.load_judge("fresh:1").describe()["weights_sha256"]
    assert a.describe()["weights_sha256"] != ju.load_judge("fresh:2").describe()["weights_sha256"]


def test_an_unknown_judge_is_a_clear_error(tmp_path):
    with pytest.raises(ValueError, match="no such judge"):
        ju.load_judge(str(tmp_path / "missing.pt"))
    with pytest.raises(ValueError, match="fresh"):
        ju.load_judge("fresh:x")


class FakePool:
    """Blocks that carry what they are of: (the pair's own team, the other team, the shuffle seed)."""

    def __init__(self):
        self.asked = []

    def preview(self, pairs):
        self.asked += pairs
        for k in range(0, len(pairs), 2):
            yield [((a, b, s), (b, a, s)) for a, b, s in pairs[k:k + 2]]


class FakeJudge:
    spec = "fake"
    STRENGTH = {"A": 0.5, "B": 0.1, "C": 0.3}

    def values(self, blocks):
        return [round(0.5 + self.STRENGTH[a] - self.STRENGTH[b] + (0 if s is None else (s % 7) / 100), 6)
                for a, b, s in blocks]


def provider(**kw):
    p = PreviewMatchups(FakeJudge(), FakePool(), **kw)
    p.roster.update({x.lower(): Row({}, {}, x, x.lower()) for x in "ABC"})
    return p


def test_the_estimate_is_the_mean_of_both_views():
    p = provider()
    got = p.estimate([("a", "b"), ("b", "c"), ("c", "b")])
    assert (got[0].v_a, got[0].v_b, got[0].score, got[0].weight) == (0.9, 0.1, 0.9, 1.0)
    assert got[1].score + got[2].score == pytest.approx(1)
    assert [s for *_, s in p.pool.asked] == [None] * 3, "one shuffle means the teams as they are"
    assert Cache(p).estimate([("b", "a")])[0].score == pytest.approx(0.1)


def test_several_shuffles_are_seeded_and_averaged():
    p = provider(shuffles=4)
    got = p.estimate([("a", "b"), ("a", "c")])
    seeds = [s for *_, s in p.pool.asked]
    assert len(seeds) == len(set(seeds)) == 8 and all(0 <= s < 2 ** 32 for s in seeds)
    extra = sum(s % 7 for s in seeds[:4]) / 400
    assert got[0].v_a == pytest.approx(0.9 + extra, abs=1e-6) and got[0].v_b == pytest.approx(0.1 + extra, abs=1e-6)
    assert got[0].score == pytest.approx(0.9, abs=1e-6)
    assert provider(shuffles=4).estimate([("a", "b")]) == got[:1], "the same pair, the same answer"
