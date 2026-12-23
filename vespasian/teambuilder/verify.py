"""The team builder's cloud checks C1 to C20 (docs/team-builder-plan.md, section 2.1).

    run(only=None, fast=False, out=OUT) -> (rows, exit_code)
        rows = [{"id", "pass", "measured", "threshold"}], one per check asked for, merged by id into `out`.
        exit_code is 0 only if every one of them passed.

A check is a function of `fast` returning (passed, measured); its marks come from thresholds.py. `fast` uses the small
sizes: a smoke test, never a formal result, written to verify-fast.json instead. A check that raises has failed.
"""
from __future__ import annotations

import json
import sys
import time
import traceback
from pathlib import Path

from vespasian.teambuilder.thresholds import THRESHOLDS as T

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "runs" / "teambuilder" / "verify.json"


def plain(x):
    """Thresholds and measurements as plain JSON values."""
    if hasattr(x, "items"):
        return {str(k): plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [plain(v) for v in x]
    return x


def sizes(check: str, fast: bool) -> dict:
    return T[check]["fast" if fast else "full"]


# id, what it proves, the check (None: a later build phase)
CHECKS = {
    "C1": ("The legal list is complete and stable", None),
    "C2": ("Random teams are legal and cover everything", None),
    "C3": ("Each mutation makes only its own small change", None),
    "C4": ("Exports are real Showdown teams", None),
    "C5": ("Team identity and merge keys are right", None),
    "C6": ("The Elo fit recovers known strengths", None),
    "C7": ("The search finds a known best team", None),
    "C8": ("The search works at real scale and with a noisy judge", None),
    "C9": ("Merging does what was decided, and variety is reported correctly", None),
    "C10": ("Runs are reproducible and resumable", None),
    "C11": ("The preview estimate is wired correctly to the real model", None),
    "C12": ("The judge sees at preview exactly what it sees when it plays", None),
    "C13": ("Real games run on any legal team", None),
    "C14": ("The calibration verdict means what it says", None),
    "C15": ("The tournament simulator is right", None),
    "C16": ("The whole pipeline runs end to end on real model code", None),
    "C17": ("Speed is as planned", None),
    "C18": ("Nothing existing changed", None),
    "C19": ("The untrained-Pokemon flags and the pool filter are right", None),
    "C20": ("The judge is swappable with no code change", None),
}


def list_checks() -> list[str]:
    return [f"{i}  {title}{'' if fn else '  (not built yet)'}" for i, (title, fn) in CHECKS.items()]


def run(only=None, fast: bool = False, out=None) -> tuple[list[dict], int]:
    ids = list(only or CHECKS)
    unknown = [i for i in ids if i not in CHECKS]
    if unknown:
        raise ValueError(f"unknown checks: {', '.join(unknown)}")
    out = Path(out) if out else OUT.with_name("verify-fast.json") if fast else OUT
    rows = []
    for i in ids:
        t0 = time.monotonic()
        fn = CHECKS[i][1]
        try:
            passed, measured = fn(fast) if fn else (False, {"error": "not built yet"})
        except Exception as e:                      # a check that raises is a failed check, and the rest still run
            traceback.print_exc()
            passed, measured = False, {"error": f"{type(e).__name__}: {e}"}
        row = {"id": i, "pass": bool(passed), "measured": plain(measured), "threshold": plain(T[i])}
        row["measured"]["seconds"] = round(time.monotonic() - t0, 1)
        rows.append(row)
        print(f"{i} {'PASS' if passed else 'FAIL'} {json.dumps(row['measured'])}", file=sys.stderr, flush=True)
        stored = {r["id"]: r for r in json.loads(out.read_text())} if out.exists() else {}
        stored[i] = row
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps([stored[c] for c in CHECKS if c in stored], indent=1) + "\n")
    return rows, 0 if all(r["pass"] for r in rows) else 1
