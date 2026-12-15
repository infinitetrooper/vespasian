"""Check 1.7 (smoke only: the 20-minute formal run and its pass mark are in `verify phase-1`).

Contract (vespasian/bench/throughput.py):
    run(duration_s, warmup_s=60, sample_every_s=60, formal=True, out_dir=None) -> {
        "decisions_per_s",            # all decisions, both players, forced ones included (as S0 counted)
        "bridged_decisions_per_s",    # decisions that crossed the bridge (more than one legal option)
        "games", "samples": [{"t", "decisions", "rss_bytes"}], "env": [snapshot, ...],
        "settings": {"workers", "transport", "operating_point", "format_id"},
        "memory_growth_last_window",  # fraction, over the last 15 minutes in the formal run
    }
    Settings always come from vespasian.config.run_config (frozen: 8 workers, TCP loopback, full load).
"""
from __future__ import annotations

import pytest


def test_smoke_run_uses_frozen_settings_and_logs_env(tmp_path):
    from vespasian.bench.throughput import run

    # out_dir under pytest's tmp_path so the fast suite leaves nothing in runs/phase-1/ (closed phase)
    r = run(duration_s=6, warmup_s=1, sample_every_s=1, out_dir=tmp_path)
    assert r["settings"] == {
        "workers": 8, "transport": "tcp-loopback", "operating_point": "full-load",
        "format_id": "gen9championsvgc2026regmd",
    }
    assert r["decisions_per_s"] > 0
    assert 0 < r["bridged_decisions_per_s"] <= r["decisions_per_s"]
    assert r["games"] > 0
    assert len(r["samples"]) >= 4
    assert len(r["env"]) >= 2 and all("thermal_state" in e for e in r["env"])


def test_other_settings_are_refused():
    from vespasian.bench.throughput import run
    from vespasian.config import FrozenSettingError

    with pytest.raises(FrozenSettingError):
        run(duration_s=1, workers=4)
    with pytest.raises(FrozenSettingError):
        run(duration_s=1, transport="unix-socket")
