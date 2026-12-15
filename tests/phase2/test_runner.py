"""Smoke run of the self-play runner (U6): the whole actor/learner loop with a tiny model at small counts.
The formal runs (2.3 in verify phase-2, 2.4-2.7 in phase-2-attempt) use the same code with profile "formal".

Contract (vespasian/selfplay/run.py):
  run_attempt(k, cfg, out_dir, seed, profile="formal" | "smoke") -> result (also out_dir/attempt-k/result.json)
      writes out_dir/attempt-k/{config.json, metrics.jsonl, evals.jsonl, curves.md, result.json}
      result: {"attempt", "profile", "formal", "seed", "config", "checks": {id: {"status", "measured", ...}},
               "start_weights_sha256", "fresh_init_sha256", "sampling": {"learner_train", "snapshot",
               "eval", "top_choice"} (the sampling modes actually used), "env": {"max_gap_s", "on_battery", ...},
               "c9": {"share_mean", "trigger"}}
  run_diagnostic(out_dir, seed, profile) -> result with "evals" and "checks" {"2.3a", "2.3b"}; deletes
      out_dir/diag when it ends (2.3b)
  The "smoke" profile shrinks every count and duration (it is not a formal result) and keeps the whole suite
  inside its 5-minute target.
"""
from __future__ import annotations

import dataclasses
import json

ATTEMPT_CHECKS = {"2.0c", "2.3b", "2.4a", "2.4b", "2.4c", "2.5", "2.6", "2.7a", "2.7b", "2.7c", "2.8c", "2.9c",
                  "2.9d", "c9", "curves"}


def test_smoke_attempt_writes_every_attempt_check(tmp_path):
    from vespasian.selfplay.attempt import ATTEMPT_1
    from vespasian.selfplay.run import run_attempt

    cfg = dataclasses.replace(ATTEMPT_1, width=32, batch_size=512)
    r = run_attempt(1, cfg, out_dir=tmp_path, seed=1, profile="smoke")
    d = tmp_path / "attempt-1"
    for name in ("config.json", "metrics.jsonl", "evals.jsonl", "curves.md", "result.json"):
        assert (d / name).exists(), name
    assert json.loads((d / "result.json").read_text())["attempt"] == 1
    assert json.loads((d / "config.json").read_text()) == dataclasses.asdict(cfg)
    assert r["formal"] is False and r["profile"] == "smoke"
    assert ATTEMPT_CHECKS <= set(r["checks"])
    for cid in ATTEMPT_CHECKS:
        assert r["checks"][cid]["status"] in ("pass", "fail", "error"), cid
        assert "measured" in r["checks"][cid], cid
    # 2.3b: the attempt starts from fresh random weights, never from 2.3's
    assert r["start_weights_sha256"] == r["fresh_init_sha256"]
    # 2.8c: who sampled how [C4]
    assert r["sampling"]["learner_train"] == ["train"]
    assert r["sampling"]["snapshot"] == ["trimmed"]
    assert r["sampling"]["eval"] == ["trimmed"] and r["sampling"]["top_choice"] == ["top"]
    # 2.0c: frozen settings asserted, power and heat logged at least once a minute
    assert r["checks"]["2.0c"]["status"] == "pass" and r["env"]["max_gap_s"] <= 60
    rows = [json.loads(x) for x in (d / "metrics.jsonl").read_text().splitlines() if x.strip()]
    assert rows and all({"update", "entropy", "nonfinite"} <= set(x) for x in rows)
    assert any(x.get("grad_share") is not None for x in rows)  # 2.9d logged
    evals = [json.loads(x) for x in (d / "evals.jsonl").read_text().splitlines() if x.strip()]
    assert evals and all({"vs_random", "vs_maxdamage", "pred_acc", "training_s"} <= set(e) for e in evals)
    assert 0.0 <= r["c9"]["share_mean"] <= 1.0 and isinstance(r["c9"]["trigger"], bool)


def test_smoke_diagnostic_discards_its_weights(tmp_path):
    from vespasian.selfplay.run import run_diagnostic

    r = run_diagnostic(out_dir=tmp_path, seed=2, profile="smoke")
    assert r["formal"] is False and r["evals"]
    assert {"2.3a", "2.3b"} <= set(r["checks"])
    assert not (tmp_path / "diag").exists()
    assert r["checks"]["2.3b"]["status"] == "pass"
