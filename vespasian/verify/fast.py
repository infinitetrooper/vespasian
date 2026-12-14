"""`verify fast`: the fast suite (standing rule "Regression"; check `reg`).

Every earlier phase's fast tests, run one suite after another from the project root:
    pytest                                   tests/ (Phase 1's Python fast tests)
    node --test engine/test                  Phase 1's Node fast tests
    python -I tools/phase0/verify_phase0.py  Phase 0's check script (its data checks read "skipped" after cleanup)
run(out_path=runs/phase-1/fast.json) -> {"suites": [{"name", "command", "returncode", "passed", "seconds",
    "summary", "tail"}], "passed", "seconds", "target_s", "within_target", "started", "finished", "env"}
The target is the whole suite under 5 minutes (THRESHOLDS["reg"]); the time is reported against it.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from vespasian.envlog import snapshot
from vespasian.verify.thresholds import THRESHOLDS

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT = ROOT / "runs" / "phase-1" / "fast.json"

# (name, command shown to the user, argv)
SUITES = (
    ("pytest", "pytest  (tests/, Python fast tests)", [sys.executable, "-m", "pytest", "tests"]),
    ("node", "node --test engine/test  (Node fast tests)", ["node", "--test", "engine/test"]),
    ("phase0", "python -I tools/phase0/verify_phase0.py  (Phase 0's check script)",
     [sys.executable, "-I", "tools/phase0/verify_phase0.py"]),
)


def list_suites() -> list[str]:
    return [cmd for _, cmd, _ in SUITES]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _summary(name: str, out: str) -> str:
    lines = [ln for ln in out.splitlines() if ln.strip()]
    if name == "pytest":
        m = [ln for ln in lines if re.search(r"\d+ (passed|failed|error)", ln)]
        return m[-1].strip("= ") if m else ""
    if name == "node":
        keep = [ln.strip() for ln in lines if re.match(r"^\s*[ℹ#] (tests|pass|fail|cancelled|skipped|todo) \d+", ln)]
        return ", ".join(keep)
    try:  # Phase 0's script prints one JSON object: each check's status
        d = json.loads(out[out.index("{"):])
        return ", ".join(f"{k}: {v.get('status')}" for k, v in d.items() if isinstance(v, dict)) + f"; pass: {d.get('pass')}"
    except (ValueError, AttributeError):
        return lines[-1] if lines else ""


def run(out_path=DEFAULT_OUT) -> dict:
    started = _now()
    env_start = snapshot()
    t0 = time.monotonic()
    suites = []
    for name, cmd, argv in SUITES:
        t = time.monotonic()
        p = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True)
        out = (p.stdout or "") + (p.stderr or "")
        suites.append({"name": name, "command": cmd, "returncode": p.returncode, "passed": p.returncode == 0,
                       "seconds": round(time.monotonic() - t, 2), "summary": _summary(name, out),
                       "tail": out[-3000:] if p.returncode else out[-600:]})
        print(f"[fast] {name}: {'pass' if p.returncode == 0 else 'FAIL'} in {suites[-1]['seconds']} s "
              f"({suites[-1]['summary']})", file=sys.stderr, flush=True)
    seconds = round(time.monotonic() - t0, 2)
    target = THRESHOLDS["reg"]["fast_suite_target_s"]
    res = {"suites": suites, "passed": all(s["passed"] for s in suites), "seconds": seconds, "target_s": target,
           "within_target": seconds < target, "started": started, "finished": _now(),
           "env": {"start": env_start, "end": snapshot()}}
    if out_path is not None:
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(res, indent=1))
        res["path"] = str(out_path)
    return res
