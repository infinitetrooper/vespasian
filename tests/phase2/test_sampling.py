"""Trimmed sampling (checks 2.8a-c) [C4].

Contract (vespasian/model/sampling.py):
  TRIM_RATIO = 0.05
  trimmed(probs, ratio=TRIM_RATIO) -> probs with every option strictly under ratio x the favourite's set to
      exactly 0 and the rest rescaled to sum to 1 (works on the last dimension; zeros stay zero)
  choose(probs, mode, generator) -> Long indices; mode 'train' samples the full distribution, 'trimmed'
      samples trimmed(probs), 'top' takes the most likely option
  mode_for(player, purpose) -> 'train' for the learner in a training game, 'trimmed' otherwise
      (player 'learner' | 'snapshot'; purpose 'train' | 'eval'); unknown values raise ValueError
  fixed_distributions() -> the 20 fixed distributions of check 2.8 (each a 1-D float64 tensor summing to 1,
      each with at least one option under 5% of the favourite and at least two kept)
"""
from __future__ import annotations

import pytest
import torch


def test_twenty_fixed_distributions_trimmed_exactly():
    """Check 2.8a."""
    from vespasian.model.sampling import TRIM_RATIO, fixed_distributions, trimmed

    ds = fixed_distributions()
    assert len(ds) == 20 and TRIM_RATIO == 0.05
    for p in ds:
        assert p.dim() == 1 and abs(float(p.sum()) - 1.0) <= 1e-12
        t = trimmed(p)
        drop = p < TRIM_RATIO * p.max()
        assert drop.any() and (~drop).sum() >= 2
        assert torch.all(t[drop] == 0.0)
        assert abs(float(t.sum()) - 1.0) <= 1e-6
        kept = ~drop
        assert torch.allclose(t[kept], p[kept] / p[kept].sum(), atol=1e-12)


def test_exactly_five_percent_is_kept():
    from vespasian.model.sampling import trimmed

    p = torch.tensor([0.80, 0.04, 0.16], dtype=torch.float64)  # 0.04 == 5% of 0.80: kept
    t = trimmed(p)
    assert float(t[1]) > 0
    q = torch.tensor([0.80, 0.0399, 0.1601], dtype=torch.float64)
    assert float(trimmed(q)[1]) == 0.0


def test_trimmed_works_on_batches_with_padding():
    from vespasian.model.sampling import trimmed

    p = torch.tensor([[0.7, 0.3, 0.0, 0.0], [0.97, 0.01, 0.02, 0.0]])
    t = trimmed(p)
    assert torch.allclose(t[0], p[0])
    assert torch.allclose(t[1], torch.tensor([1.0, 0.0, 0.0, 0.0]))


def test_sampled_frequencies_match():
    """Check 2.8b: chi-square p > 0.01 on 10,000 draws for each of the 20 distributions."""
    from vespasian.eval.stats import chisquare_p
    from vespasian.model.sampling import choose, fixed_distributions, trimmed

    g = torch.Generator().manual_seed(1234)
    for i, p in enumerate(fixed_distributions()):
        t = trimmed(p)
        draws = choose(p.expand(10_000, -1), "trimmed", g)
        counts = torch.bincount(draws, minlength=len(p))
        assert int(counts[t == 0].sum()) == 0, i
        keep = t > 0
        pv = chisquare_p(counts[keep].tolist(), (t[keep] * 10_000).tolist())
        assert pv > 0.01, (i, pv)


def test_train_mode_uses_the_full_distribution_and_top_takes_the_favourite():
    from vespasian.eval.stats import chisquare_p
    from vespasian.model.sampling import choose

    p = torch.tensor([0.90, 0.03, 0.07], dtype=torch.float64)
    g = torch.Generator().manual_seed(5)
    counts = torch.bincount(choose(p.expand(20_000, -1), "train", g), minlength=3)
    assert int(counts[1]) > 0  # the 3% option is sampled in training
    assert chisquare_p(counts.tolist(), (p * 20_000).tolist()) > 0.01
    assert choose(p.expand(5, -1), "top", g).tolist() == [0] * 5
    with pytest.raises(ValueError):
        choose(p.expand(1, -1), "greedy", g)


def test_who_samples_how():
    """Check 2.8c: only the learner in a training game samples the full distribution."""
    from vespasian.model.sampling import mode_for

    assert mode_for("learner", "train") == "train"
    assert mode_for("snapshot", "train") == "trimmed"  # frozen opponents inside training games [C4]
    assert mode_for("learner", "eval") == "trimmed"
    assert mode_for("snapshot", "eval") == "trimmed"
    for bad in (("bot", "train"), ("learner", "gate")):
        with pytest.raises(ValueError):
            mode_for(*bad)
