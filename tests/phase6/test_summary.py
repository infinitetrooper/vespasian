"""Check 6.7 (summary part): the plateau summary has its required contents [A9, C23]. Written before the code
(vespasian/league/summary.py).

Interface:
    summary.REQUIRED = ("reason", "versions_with_ratings", "yardstick_table", "last_12_gate_results_with_rule")
    summary.build(info) -> {"json": dict, "markdown": str}
        info: {"reason", "versions": [{"version", "rating", "promoted_at_check", ...}], "yardsticks":
        [{"version", "random", "maxdamage"}], "gate_results": [{"check", "promoted", "best_rate", "failed_rule"}],
        and, when known (the plan's agreed defaults): "days", "games", "speed", "disk_bytes", "round_robin",
        "commands", "next_steps"}. Only the last 12 gate results are listed.
    summary.write(dir, info) -> path of plateau-summary.json (and plateau-summary.md beside it)
    summary.missing(doc) -> list of the REQUIRED names a summary (its json) lacks; [] when complete
"""
from __future__ import annotations

import copy
import json

import pytest

from vespasian.verify.thresholds6 import THRESHOLDS as T


def _info():
    return {
        "reason": "plateau: 12 failed gate checks in a row",
        "versions": [{"version": v, "rating": 40.0 * v, "promoted_at_check": 3 * v} for v in range(5)],
        "yardsticks": [{"version": v, "random": 0.5 + 0.1 * v, "maxdamage": 0.3 + 0.1 * v} for v in range(5)],
        "gate_results": [{"check": c, "promoted": c in (3, 6, 9, 12), "best_rate": 0.5,
                          "failed_rule": None if c in (3, 6, 9, 12) else "best"} for c in range(1, 26)],
        "days": 3.5, "games": 1_234_567, "speed": 640.0, "disk_bytes": 3_000_000_000,
        "round_robin": {"versions": [0, 1, 2, 3, 4], "table": []},
        "commands": {"resume": "python -m vespasian.league resume", "continue": "python -m vespasian.league continue"},
        "next_steps": ["resume with smaller steps", "a 10M model", "a closed-sheet run"],
    }


def test_a_complete_summary_misses_nothing(tmp_path):
    from vespasian.league import summary

    assert tuple(summary.REQUIRED) == T["6.7"]["summary_items"]
    doc = summary.build(_info())
    assert summary.missing(doc["json"]) == []
    last = doc["json"]["last_12_gate_results_with_rule"]
    assert [g["check"] for g in last] == list(range(14, 26))
    assert all("failed_rule" in g for g in last)
    assert all(isinstance(v["rating"], float) for v in doc["json"]["versions_with_ratings"])
    p = summary.write(tmp_path, _info())
    assert json.loads(p.read_text()) == json.loads(json.dumps(doc["json"]))
    assert (tmp_path / "plateau-summary.md").read_text().strip()


@pytest.mark.parametrize("item", T["6.7"]["summary_items"])
def test_a_missing_item_is_named(item):
    from vespasian.league import summary

    doc = copy.deepcopy(summary.build(_info())["json"])
    del doc[item]
    assert summary.missing(doc) == [item]


def test_a_version_without_a_rating_or_a_result_without_its_rule_counts_as_missing():
    from vespasian.league import summary

    doc = copy.deepcopy(summary.build(_info())["json"])
    del doc["versions_with_ratings"][2]["rating"]
    assert summary.missing(doc) == ["versions_with_ratings"]
    doc = copy.deepcopy(summary.build(_info())["json"])
    del doc["last_12_gate_results_with_rule"][0]["failed_rule"]
    assert summary.missing(doc) == ["last_12_gate_results_with_rule"]
    doc = copy.deepcopy(summary.build(_info())["json"])
    doc["last_12_gate_results_with_rule"] = doc["last_12_gate_results_with_rule"][:11]
    assert summary.missing(doc) == ["last_12_gate_results_with_rule"]
