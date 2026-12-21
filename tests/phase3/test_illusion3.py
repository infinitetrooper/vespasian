"""The focused Illusion re-check's driver (vespasian/verify/illusion3.py; user decision 2026-12-21: "just limit to
illusion tests only, limited focused test"). Written before the code. Fast: no harness is run."""
from __future__ import annotations

import json

import pytest

from vespasian.calc import seeds as seedlib
from vespasian.verify import illusion3


def _chk(tmp_path, taken=()):
    c = illusion3.IllusionCheck.__new__(illusion3.IllusionCheck)
    c.out, c.run_seed, c.formal = tmp_path, 987654321, False
    c.seeds, c.taken = {}, set(taken)
    return c


def test_seeds_are_derived_by_name_and_refused_when_used(tmp_path):
    c = _chk(tmp_path)
    s = c.seed_for("3.11:narrow/s0", shard=0)
    assert s == seedlib.derive(987654321, "illusion3:3.11:narrow/s0") and c.seeds == {"3.11:narrow/s0": s}
    assert c.seed_for("3.11:narrow/s1", shard=1) != s
    q = _chk(tmp_path, taken={seedlib.derive(987654321, "illusion3:3.15:state")})
    with pytest.raises(seedlib.SeedReused):
        q.seed_for("3.15:state")


def test_the_hunts_seed_ranges_are_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(illusion3.seedlib, "derive", lambda run_seed, name: 9_300_123)
    with pytest.raises(seedlib.SeedReused):
        _chk(tmp_path).seed_for("x")
    monkeypatch.setattr(illusion3.seedlib, "derive", lambda run_seed, name: 11_012_345)
    with pytest.raises(seedlib.SeedReused):
        _chk(tmp_path).seed_for("x")


def test_used_seeds_read_every_register_and_formal_seed(tmp_path):
    (tmp_path / "runs" / "phase-3").mkdir(parents=True)
    (tmp_path / "runs" / "phase-3" / "seeds-dev.jsonl").write_text(
        json.dumps({"run_seed": 11, "derived": {"a": 12}}) + "\n")
    (tmp_path / "wt" / "runs" / "phase-4").mkdir(parents=True)
    (tmp_path / "wt" / "runs" / "phase-4" / "seeds-hunt.jsonl").write_text(json.dumps({"run_seed": 13}) + "\n")
    (tmp_path / "runs" / "phase-3" / "verify.json").write_text(json.dumps({"run_seed": 14, "seeds": {"x": 15}}))
    got = illusion3.used_seeds([tmp_path / "runs", tmp_path / "wt" / "runs"], fixed={16})
    assert {11, 12, 13, 14, 15, 16} <= got


def test_narrow_and_state_jobs_get_the_illusion_flag_and_nothing_else(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(illusion3.phase3.Phase3, "node_job",
                        lambda self, job, args, **kw: seen.append((job, dict(args))) or {})
    c = _chk(tmp_path)
    c.node_job("narrow", {"games": 2}, name="n", seed=1)
    c.node_job("state", {"points": 5}, name="s", seed=2)
    c.node_job("scenarios", {}, name="sc", seed=None)
    assert seen == [("narrow", {"games": 2, "illusion": 1}), ("state", {"points": 5, "illusion": 1}),
                    ("scenarios", {})]


def test_count_marks_are_the_focused_counts(tmp_path):
    c = _chk(tmp_path)
    assert c.count_mark("3.11a", "min_games", 100) == 100
    assert c.count_mark("3.10b", "min_pairs", 1) == 1


def test_illusion_coverage_mark():
    ok = {"games": 4, "illusion": {"teams": {"pairs": 4}, "events": {"games": 4, "sides": 5}}}
    assert illusion3.coverage_ok(ok, 4)
    assert not illusion3.coverage_ok({**ok, "games": 3}, 4)
    assert not illusion3.coverage_ok({"games": 4, "illusion": {"teams": {"pairs": 3}, "events": {"games": 4, "sides": 4}}}, 4)
    assert not illusion3.coverage_ok({"games": 4}, 4)
