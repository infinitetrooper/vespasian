"""Checks 5.3 (end-to-end speed with the learner running) and 5.4 (closed sheets): the judging arithmetic, and a
tiny development smoke of the benchmark harness. Written before the code. The real 30-minute (5.3) and 10-minute
(5.4) runs are timed checks: they run only on a quiet machine, later (Sonnet runs them; docs/verification/phase-5.md).

Contract (vespasian/bench/throughput5.py, part C):
    judge_5_3(samples, *, e0, duration_s) -> {"decisions_per_s", "peak_memory_gb", "growth", "passed", "why"}
        samples: [{"t", "decisions", "rss_total_gb"}] taken every minute over the measured window (all processes of
        the run: Python main, learner, 8 workers). decisions_per_s = decisions over the whole window / its length;
        passed = window >= duration_s and decisions_per_s >= 0.70 x e0 and every sample < 12 GB and growth over the
        last 20 minutes (last sample vs the sample 20 minutes before it, relative) < 5%.
    judge_5_4(metrics, shapes) -> {"finite", "same_shapes", "updates", "passed"}: every logged loss finite, at least one
        update, and every batch's array shapes equal the open-sheet schema's.
    run(duration_s, workers, seed, out_dir, *, rules="open", dev=False, learner=True, model="full5") -> report
        the real system (bridge + actor + learner on the full model, generated teams); the report holds the
        settings it ran with (workers, transport, operating point, PPO passes) and "formal": not dev.
"""
from __future__ import annotations

import math

import pytest


def _samples(rate, minutes, mem0=6.0, growth_per_min=0.0):
    return [{"t": 60.0 * i, "decisions": int(rate * 60 * i), "rss_total_gb": mem0 * (1 + growth_per_min) ** i}
            for i in range(minutes + 1)]


def test_judge_5_3_passes_at_the_mark():
    from vespasian.bench.throughput5 import judge_5_3

    r = judge_5_3(_samples(215.0, 30), e0=651.6, duration_s=1800)
    assert r["passed"] and r["decisions_per_s"] == pytest.approx(215.0, rel=1e-3)


def test_judge_5_3_fails_slow_heavy_growing_or_short():
    from vespasian.bench.throughput5 import judge_5_3

    assert not judge_5_3(_samples(213.0, 30), e0=651.6, duration_s=1800)["passed"]
    assert not judge_5_3(_samples(500.0, 30, mem0=12.1), e0=651.6, duration_s=1800)["passed"]
    g = math.exp(math.log(1.06) / 20) - 1  # 6% over the last 20 minutes
    assert not judge_5_3(_samples(500.0, 30, growth_per_min=g), e0=651.6, duration_s=1800)["passed"]
    g = math.exp(math.log(1.04) / 20) - 1  # 4%: fine
    assert judge_5_3(_samples(500.0, 30, growth_per_min=g), e0=651.6, duration_s=1800)["passed"]
    assert not judge_5_3(_samples(500.0, 29), e0=651.6, duration_s=1800)["passed"]


def test_judge_5_4():
    from vespasian.bench.throughput5 import judge_5_4

    shapes = [{"fact_cat": (288, 9), "mon_num": (12, 58)}]
    ok = judge_5_4([{"update": 1, "policy_loss": 0.3, "value_loss": 0.2, "pred_loss": 1.1}], shapes)
    assert ok["passed"] and ok["updates"] == 1
    assert not judge_5_4([{"update": 1, "policy_loss": float("nan"), "value_loss": 0.2, "pred_loss": 1.1}],
                         shapes)["passed"]
    assert not judge_5_4([], shapes)["passed"]
    assert not judge_5_4([{"update": 1, "policy_loss": 0.3, "value_loss": 0.2, "pred_loss": 1.1}],
                         [{"fact_cat": (100, 9)}])["passed"]
