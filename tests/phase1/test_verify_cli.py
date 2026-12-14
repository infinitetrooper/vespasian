"""The `verify` entry point (python -m vespasian.verify).

Contract:
  python -m vespasian.verify phase-1 --list           prints every check id, one per line, in report order
  python -m vespasian.verify phase-1 [--only a,b] [--out DIR] [--fast]
      runs the checks (formal counts unless --fast) and writes DIR/verify.json (default runs/phase-1/);
      --only merges into an existing verify.json. Exit code 0 only if every run check passed.
  python -m vespasian.verify phase-1 --exit-check     after cleanup: runs/phase-1/ absent and git status clean
  python -m vespasian.verify fast [--list]            the fast suite: pytest, node --test engine/test,
      tools/phase0/verify_phase0.py; writes runs/phase-1/fast.json with each suite's result and seconds.
verify.json: {"phase", "started", "finished", "git", "frozen", "checks": {id: {"title", "status", "measured",
  "threshold", "counts", "seeds", "env", "started", "finished", "seconds", "artifacts"}}, "summary": {...}}
  status is one of pass | fail | error | not_run.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys


def _ids_in_report(root):
    text = (root / "docs/verification/phase-1.md").read_text()
    section = text.split("## Every check", 1)[1].split("\n## ", 1)[0]
    return [m.group(1) for m in re.finditer(r"^\| (\S+) \| (?:Plan|Added)", section, re.M)]


def _run(root, *args):
    env = dict(os.environ)
    return subprocess.run([sys.executable, "-m", "vespasian.verify", *args], cwd=root, capture_output=True,
                          text=True, env=env, timeout=600)


def test_check_ids_match_the_report(root):
    ids = _ids_in_report(root)
    assert len(ids) >= 38 and "1.1a" in ids and "exit" in ids
    r = _run(root, "phase-1", "--list")
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == ids


def test_only_writes_machine_readable_result(root, tmp_path):
    r = _run(root, "phase-1", "--only", "1.1b", "--out", str(tmp_path))
    assert r.returncode == 0, r.stderr
    v = json.loads((tmp_path / "verify.json").read_text())
    assert v["phase"] == 1
    assert v["frozen"]["format_id"] == "gen9championsvgc2026regmd"
    c = v["checks"]["1.1b"]
    assert c["status"] == "pass"
    for k in ("title", "measured", "threshold", "counts", "seeds", "env", "started", "finished", "seconds", "artifacts"):
        assert k in c, k
    assert "thermal_state" in json.dumps(c["env"])
    others = [cid for cid, x in v["checks"].items() if cid != "1.1b"]
    assert others and all(v["checks"][cid]["status"] == "not_run" for cid in others)


def test_unknown_check_id_is_an_error(root, tmp_path):
    r = _run(root, "phase-1", "--only", "9.9z", "--out", str(tmp_path))
    assert r.returncode == 2, r.stderr
    assert "unknown check id: 9.9z" in r.stderr


def test_fast_suite_lists_all_earlier_phases(root):
    r = _run(root, "fast", "--list")
    assert r.returncode == 0, r.stderr
    out = r.stdout
    assert "pytest" in out and "node --test engine/test" in out and "tools/phase0/verify_phase0.py" in out
