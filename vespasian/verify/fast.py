"""`verify fast`: the fast suite (standing rule "Regression"; check `reg`).

Every earlier phase's fast tests, run one suite after another from the project root:
    pytest                                   tests/ and showdown-live/tests/ (the Python fast tests)
    node --test engine/test showdown-live/tests    the Node fast tests
    python -I tools/phase0/verify_phase0.py  Phase 0's check script (its data checks read "skipped" after cleanup)
    cargo test --release --locked            Phase 3's Rust tests (calc/; CARGO_HOME=.cache/cargo,
                                             CARGO_TARGET_DIR=calc/target, as vespasian/calc/hygiene.py sets them)
run(out_path=runs/phase-1/fast.json, node_skip=None) -> {"suites": [{"name", "command", "returncode", "passed",
    "seconds", "summary", "tail"}], "passed", "seconds", "target_s", "within_target", "node_skip", "started",
    "finished", "env"}
The target is the whole suite under 5 minutes (THRESHOLDS["reg"]); the time is reported against it.
node_skip: a Node test-name pattern passed as `--test-skip-pattern` (default None: every test runs, as `verify fast`
and Phases 1-2 run it). Only Phase 3's `reg` passes one: the tests of check 3.8, which run after the formal pass and
are run by `verify phase-3-bot` instead (vespasian/verify/phase3.py, BOT_TEST_PATTERN; Node leaves tests filtered
this way out of its report, so phase3.py lists their names from the test sources).
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from vespasian.calc.hygiene import build_env
from vespasian.envlog import snapshot
from vespasian.verify.thresholds import THRESHOLDS

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT = ROOT / "runs" / "phase-1" / "fast.json"

# (name, command shown to the user, argv)
SUITES = (
    ("pytest", "pytest  (tests/ and showdown-live/tests/, Python fast tests)",
     [sys.executable, "-m", "pytest", "tests", "showdown-live/tests"]),
    ("node", "node --test engine/test showdown-live/tests  (Node fast tests)",
     ["node", "--test", "engine/test", "showdown-live/tests"]),
    ("phase0", "python -I tools/phase0/verify_phase0.py  (Phase 0's check script)",
     [sys.executable, "-I", "tools/phase0/verify_phase0.py"]),
    ("cargo", "cargo test --release --locked  (calc/, the fact calculator's Rust tests)",
     ["cargo", "test", "--manifest-path", "calc/Cargo.toml", "--release", "--locked"]),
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
    if name == "cargo":
        m = [ln.strip() for ln in lines if ln.strip().startswith("test result:")]
        return "; ".join(m)
    if name == "node":
        keep = [ln.strip() for ln in lines if re.match(r"^\s*[ℹ#] (tests|pass|fail|cancelled|skipped|todo) \d+", ln)]
        return ", ".join(keep)
    try:  # Phase 0's script prints one JSON object: each check's status
        d = json.loads(out[out.index("{"):])
        return ", ".join(f"{k}: {v.get('status')}" for k, v in d.items() if isinstance(v, dict)) + f"; pass: {d.get('pass')}"
    except (ValueError, AttributeError):
        return lines[-1] if lines else ""


def run(out_path=DEFAULT_OUT, node_skip: str | None = None) -> dict:
    started = _now()
    env_start = snapshot()
    t0 = time.monotonic()
    suites = []
    for name, cmd, argv in SUITES:
        t = time.monotonic()
        env = build_env(ROOT) if name == "cargo" else None
        if name == "node" and node_skip:
            argv = [argv[0], "--test", f"--test-skip-pattern={node_skip}", *argv[2:]]
            cmd = (f"node --test --test-skip-pattern='{node_skip}' {' '.join(argv[3:])}  (Node fast tests; the skipped "
                   f"ones are run elsewhere)")
        p = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True, env=env)
        out = (p.stdout or "") + (p.stderr or "")
        suites.append({"name": name, "command": cmd, "returncode": p.returncode, "passed": p.returncode == 0,
                       "seconds": round(time.monotonic() - t, 2), "summary": _summary(name, out),
                       "tail": out[-3000:] if p.returncode else out[-600:]})
        print(f"[fast] {name}: {'pass' if p.returncode == 0 else 'FAIL'} in {suites[-1]['seconds']} s "
              f"({suites[-1]['summary']})", file=sys.stderr, flush=True)
    seconds = round(time.monotonic() - t0, 2)
    target = THRESHOLDS["reg"]["fast_suite_target_s"]
    res = {"suites": suites, "passed": all(s["passed"] for s in suites), "seconds": seconds, "target_s": target,
           "within_target": seconds < target, "node_skip": node_skip, "started": started, "finished": _now(),
           "env": {"start": env_start, "end": snapshot()}}
    if out_path is not None:
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(res, indent=1))
        res["path"] = str(out_path)
    return res
