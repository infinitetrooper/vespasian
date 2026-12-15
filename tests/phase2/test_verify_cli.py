"""The `verify` entry point for Phase 2 (python -m vespasian.verify).

Contract:
  python -m vespasian.verify phase-2 --list           every check id, one per line, in report order
  python -m vespasian.verify phase-2 [--only a,b] [--out DIR] [--fast] [--seed N]
      the non-attempt checks (formal counts unless --fast) -> DIR/verify.json (default runs/phase-2/);
      --only merges into an existing verify.json; exit 0 only if every check run passed; unknown id -> exit 2
  python -m vespasian.verify phase-2 --exit-check     after cleanup: runs/phase-2/ absent and git status clean
  python -m vespasian.verify phase-2-attempt K [--config FILE] [--out DIR] [--seed N] [--profile smoke]
      one 2.4 attempt (K in 1-3) from the attempt config (menu knobs only; default ATTEMPT_1) ->
      DIR/attempt-K/ and its checks merged into DIR/verify.json; a config with a key off the menu, or K
      outside 1-3, exits 2 and writes nothing; attempt K+1 is refused (exit 2) when attempt K's result shows
      the c9 trigger (prediction loss above 50% of the shared-layer gradient).
verify.json: {"phase": 2, "started", "finished", "git", "frozen", "formal", "run_seed", "checks": {id: {"title",
  "status", "measured", "threshold", "counts", "seeds", "env", "started", "finished", "seconds", "artifacts"}},
  "attempts": {K: {...}}, "summary"}
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys


def _ids_in_report(root):
    text = (root / "docs/verification/phase-2.md").read_text()
    section = text.split("## Every check", 1)[1].split("\n## ", 1)[0]
    return [m.group(1) for m in re.finditer(r"^\| (\S+) \| (?:Plan|Added)", section, re.M)]


def _run(root, *args, timeout=600):
    return subprocess.run([sys.executable, "-m", "vespasian.verify", *args], cwd=root, capture_output=True,
                          text=True, env=dict(os.environ), timeout=timeout)


def test_check_ids_match_the_report(root):
    ids = _ids_in_report(root)
    assert len(ids) >= 38 and ids[0] == "2.0a" and "2.4a" in ids and "c9" in ids and ids[-1] == "exit"
    r = _run(root, "phase-2", "--list")
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == ids


def test_only_writes_machine_readable_result(root, tmp_path):
    r = _run(root, "phase-2", "--only", "2.0e", "--out", str(tmp_path))
    assert r.returncode == 0, r.stderr
    v = json.loads((tmp_path / "verify.json").read_text())
    assert v["phase"] == 2 and v["frozen"]["ppo_passes"] == 2
    c = v["checks"]["2.0e"]
    assert c["status"] == "pass"
    for k in ("title", "measured", "threshold", "counts", "seeds", "env", "started", "finished", "seconds", "artifacts"):
        assert k in c, k
    others = [cid for cid in v["checks"] if cid != "2.0e"]
    assert others and all(v["checks"][cid]["status"] == "not_run" for cid in others)


def test_unknown_check_id_is_an_error(root, tmp_path):
    r = _run(root, "phase-2", "--only", "9.9z", "--out", str(tmp_path))
    assert r.returncode == 2
    assert "unknown check id: 9.9z" in r.stderr


def test_attempt_refuses_a_config_off_the_menu(root, tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"lr": 1e-4, "gamma": 0.99}))
    out = tmp_path / "out"
    r = _run(root, "phase-2-attempt", "2", "--config", str(bad), "--out", str(out))
    assert r.returncode == 2
    assert "gamma" in r.stderr and "menu" in r.stderr
    assert not out.exists() or not any(out.iterdir())


def test_attempt_number_must_be_one_to_three(root, tmp_path):
    h = _run(root, "phase-2-attempt", "--help")
    assert h.returncode == 0 and "--config" in h.stdout, h.stderr
    for k in ("0", "4"):
        r = _run(root, "phase-2-attempt", k, "--out", str(tmp_path / k))
        assert r.returncode == 2, k
        assert "1-3" in r.stderr, r.stderr
        assert not (tmp_path / k).exists()


def test_attempt_after_a_c9_trigger_is_refused(root, tmp_path):
    d = tmp_path / "attempt-1"
    d.mkdir(parents=True)
    (d / "result.json").write_text(json.dumps({"attempt": 1, "formal": True, "passed": False,
                                               "c9": {"share_mean": 0.61, "trigger": True}}))
    r = _run(root, "phase-2-attempt", "2", "--out", str(tmp_path))
    assert r.returncode == 2
    assert "phase-2-QUESTION.md" in r.stderr
    assert not (tmp_path / "attempt-2").exists()
