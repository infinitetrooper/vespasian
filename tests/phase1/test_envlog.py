"""Every timing measurement logs `pmset -g batt` and the thermal state (standing rule; check 1.7c).

Contract (vespasian/envlog.py):
    snapshot() -> {"at", "pmset_batt", "pmset_therm", "thermal_state", "ac", "low_power_mode"}
        thermal_state: NSProcessInfo.thermalState as "nominal" | "fair" | "serious" | "critical".
    EnvLogger(path, every_s=60): context manager; writes one JSON line per snapshot to `path`
        (one at start, then every `every_s` seconds, one at stop).
"""
from __future__ import annotations

import json
import time


def test_snapshot_fields():
    from vespasian.envlog import snapshot

    s = snapshot()
    for k in ("at", "pmset_batt", "pmset_therm", "thermal_state", "ac", "low_power_mode"):
        assert k in s, k
    assert "drawing from" in s["pmset_batt"]
    assert s["thermal_state"] in {"nominal", "fair", "serious", "critical"}
    assert isinstance(s["ac"], bool)


def test_logger_writes_periodically(tmp_path):
    from vespasian.envlog import EnvLogger

    p = tmp_path / "env.jsonl"
    with EnvLogger(p, every_s=0.3):
        time.sleep(1.0)
    lines = [json.loads(x) for x in p.read_text().splitlines()]
    assert len(lines) >= 4  # start + >= 2 periodic + stop
    assert all("thermal_state" in x for x in lines)
