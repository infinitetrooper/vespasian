"""Check 4.16 [C18], smoke form (written before the code; built in the "after" step). The formal 4.16 (10 minutes,
8 workers, >= F = 800 decisions per second over the whole window and the last 5 minutes, started cool, caching off)
runs only in `verify phase-4` after Phase 3 has committed. This test only proves the bench runs and reports its
figures; it has no pass mark.

Contract (vespasian/bench/throughput4.py):
    run(duration_s, workers, seed, out_dir, warmup_s=0) -> {"decisions_per_s", "last_window_per_s",
        "all_decisions_per_s", "encode_us_per_decision", "facts_us_per_decision", "workers", "caching",
        "power": [...], "thermal": [...], "encoder_schema_version"}
    Simulator + facts (the worker's fact path, uncached, as Phase 3 recorded) + the Phase 4 encoder on every
    decision with more than one legal option.
"""
from __future__ import annotations


def test_bench_smoke(tmp_path):
    from vespasian.bench import throughput4
    from vespasian.encoder import schema

    r = throughput4.run(duration_s=15, workers=2, seed=4161, out_dir=tmp_path, warmup_s=0)
    assert r["workers"] == 2
    assert r["caching"] is False
    assert r["decisions_per_s"] > 0 and r["encode_us_per_decision"] > 0 and r["facts_us_per_decision"] > 0
    assert r["power"] and r["thermal"]
    assert r["encoder_schema_version"] == schema.SCHEMA_VERSION
