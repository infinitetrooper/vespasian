"""The formal chain's pure parts (tools/formal/chain.py; user decision 2026-12-21, the five cuts to the formal schedule).
Written before the code.

    provisional_k(metrics_path, window=(120, 900)) -> {"k", "updates_per_hour", "arithmetic", ...}
        the steady-state rate of a system trial: updates whose training_s is in the window, (n - 1) x 3600 / (last -
        first) updates per hour of training time; K = 2 x that rate rounded to whole updates (halves up), so K is even
        like every K 5.11 can measure (a whole number of updates x 2).
    except_ids(all_ids, drop) -> the ids in order, without drop (verify has --only and no exclude flag)
    k_decision(provisional, measured) -> "match" | "differs"
    steps() -> the chain's step ids in order; every K-dependent step after the soak's first hour, the timing block
        last, nothing that deletes runs/ or launches.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _chain():
    spec = importlib.util.spec_from_file_location("formal_chain", ROOT / "tools" / "formal" / "chain.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_provisional_k_is_even_and_from_the_steady_window(tmp_path):
    c = _chain()
    p = tmp_path / "metrics.jsonl"
    times = [47.0, 70.0, 100.0] + [130.0 + 40.0 * i for i in range(20)] + [950.0]   # 130 ... 890 in the window
    p.write_text("\n".join(json.dumps({"update": i, "training_s": t}) for i, t in enumerate(times)) + "\n")
    r = c.provisional_k(p, window=(120.0, 900.0))
    assert r["updates_in_window"] == 20
    assert r["updates_per_hour"] == pytest.approx(19 * 3600 / 760.0)      # 90.0
    assert r["k"] == 180 and r["k"] % 2 == 0


def test_provisional_k_rounds_whole_updates_halves_up(tmp_path):
    c = _chain()
    p = tmp_path / "metrics.jsonl"
    # a steady rate of 86.6 updates per training hour -> 87 whole updates -> K 174
    dt = 3600.0 / 86.6
    times = [200.0 + dt * i for i in range(3)]
    p.write_text("\n".join(json.dumps({"update": i, "training_s": t}) for i, t in enumerate(times)) + "\n")
    assert c.provisional_k(p, window=(120.0, 900.0))["k"] == 174


def test_except_ids_and_k_decision():
    c = _chain()
    assert c.except_ids(["a", "b", "reg", "exit"], {"b", "exit"}) == ["a", "reg"]
    assert c.k_decision(174, 174) == "match"
    assert c.k_decision(174, 172) == "differs"


def test_step_order():
    c = _chain()
    s = c.step_ids()
    assert s.index("5.5") < s.index("soak") and s.index("prepare-config") < s.index("soak")
    assert s.index("soak") < s.index("5.10-score") < s.index("phase-7") < s.index("9.5-rejudge")
    timing = [x for x in s if x.startswith("timing:")]
    assert timing and s.index(timing[0]) > s.index("9.5-rejudge")
    assert s.index("timing:6.9") > s.index("soak")                 # 6.9 needs K
    assert all(x not in s for x in ("9.10", "launch", "cleanup"))  # manual, after the chain stops
