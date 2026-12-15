"""Added (U7): how the proof command's results are merged into verify.json, and when it refuses to start.

Contract (vespasian/verify/phase2.py):
  merge_attempt(out, k, result) -> verify.json with "attempts"[K] and the top-level rows of the attempt's checks;
      a check run by both commands (2.0c, 2.3b, 2.8c, 2.9d) keeps both parts, its status is the worst of the parts
      present and "parts_missing" names a part not yet run.
  prepare_attempt(k, config, out, profile) raises AttemptRefused when attempt K-1 is missing, passed, showed the
      c9 trigger, or (for a formal attempt) was not formal.
"""
from __future__ import annotations

import json

import pytest


def _result(k, passed=False, trigger=False, formal=True, status="pass"):
    checks = {cid: {"status": status, "measured": {"x": 1}, "threshold": {}}
              for cid in ("2.0c", "2.3b", "2.4a", "2.8c", "2.9d", "c9", "curves")}
    return {"attempt": k, "profile": "formal" if formal else "smoke", "formal": formal, "seed": 5, "config": {},
            "passed": passed, "c9": {"share_mean": 0.6 if trigger else 0.2, "trigger": trigger}, "checks": checks,
            "started": 1.0, "finished": 2.0, "env": {}}


def test_merge_keeps_both_parts_and_takes_the_worst(tmp_path):
    from vespasian.verify.phase2 import BOTH, merge_attempt

    v = merge_attempt(tmp_path, 1, _result(1))
    assert v["phase"] == 2 and "1" in v["attempts"]
    for cid in BOTH:
        assert v["checks"][cid]["status"] == "pass" and v["checks"][cid]["parts_missing"] == ["verify"]
    assert v["checks"]["2.4a"]["attempt"] == 1 and v["checks"]["2.4a"]["status"] == "pass"
    assert v["summary"]["all_pass"] is False and set(BOTH) <= set(v["summary"]["parts_missing"])
    # a verify part that failed makes the row fail, whatever the attempt part says
    v["checks"]["2.0c"]["parts"]["verify"] = {"status": "fail"}
    (tmp_path / "verify.json").write_text(json.dumps(v))
    v = merge_attempt(tmp_path, 2, _result(2))
    assert v["checks"]["2.0c"]["status"] == "fail" and v["checks"]["2.0c"]["parts_missing"] == []
    assert v["checks"]["2.0c"]["latest_attempt"] == 2 and sorted(v["attempts"]) == ["1", "2"]


@pytest.mark.parametrize("prev,why", [
    (None, "no result"),
    (_result(1, passed=True), "passed"),
    (_result(1, trigger=True), "phase-2-QUESTION.md"),
    (_result(1, formal=False), "not a formal one"),
])
def test_attempt_refusals(tmp_path, prev, why):
    from vespasian.verify.phase2 import AttemptRefused, prepare_attempt

    if prev is not None:
        (tmp_path / "attempt-1").mkdir()
        (tmp_path / "attempt-1" / "result.json").write_text(json.dumps(prev))
    with pytest.raises(AttemptRefused, match=why):
        prepare_attempt(2, None, tmp_path, "formal")
    assert not (tmp_path / "attempt-2").exists()


def test_attempt_after_a_failed_attempt_may_start(tmp_path):
    from vespasian.selfplay.attempt import ATTEMPT_1
    from vespasian.verify.phase2 import prepare_attempt

    (tmp_path / "attempt-1").mkdir()
    (tmp_path / "attempt-1" / "result.json").write_text(json.dumps(_result(1)))
    cfg_path = tmp_path / "a2.json"
    cfg_path.write_text(json.dumps({"lr": 1e-4, "snapshot_share": 0.1}))
    k, cfg, out = prepare_attempt(2, cfg_path, tmp_path, "formal")
    assert k == 2 and cfg.lr == 1e-4 and cfg.snapshot_share == 0.1 and cfg.width == ATTEMPT_1.width


def test_verify_only_refuses_attempt_checks(tmp_path):
    from vespasian.verify.phase2 import NotAVerifyCheck, run

    with pytest.raises(NotAVerifyCheck):
        run(only=["2.4a"], out_dir=tmp_path)
