"""The calculator's manifest (check 3.19c, 3.19d; decisions.md, "Phase 3 manifest files").

calc/manifest.json ties the verified calculator build to the pinned Showdown: the Showdown commit, the sha256 of
every Showdown source file the calculator was ported from (calc/data/sources.json, the port list), the build hash
that passed, and the formal run's seed. Production workers load the calculator only when it matches
(engine/src/calc/binding.js, 'production' mode). It can only be written after the command that runs this phase's
full suite at the full formal counts has passed on the current build (the one exception, approved by the user by name, is
the focused re-check of 2026-12-22: vespasian/calc/focused.py):

    REQUIRED_CHECKS             every id in thresholds3.THRESHOLDS except "3.8" (run after the formal pass) and
                                "exit"
    refusal(verify, build_hash) -> str | None
        None (may write) only if: verify["formal"] is True; every REQUIRED_CHECKS row is present with status
        "pass" and "formal": True; every row's build_hash equals build_hash (a 64-character hex string).
        Otherwise a reason naming the first problem found.
    write_manifest(path, verify, build_hash, sources) -> dict
        raises ManifestRefused(reason) when refusal() gives a reason (nothing is written); otherwise writes
        {showdown_commit, files: {relPath: sha256}, build_hash, verify_run_seed, written} and returns it.
    missing_sources(table_rows, sources) -> list[str]   Showdown files of ported rows not in sources (3.19d)
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from vespasian.verify.thresholds3 import THRESHOLDS

REQUIRED_CHECKS = tuple(cid for cid in THRESHOLDS if cid not in ("3.8", "exit"))
_HEX64 = re.compile(r"^[0-9a-f]{64}$")


class ManifestRefused(RuntimeError):
    """The manifest may not be written: the full formal suite has not passed on this build (3.19c)."""


def refusal(verify, build_hash) -> str | None:
    if not isinstance(build_hash, str) or not _HEX64.match(build_hash):
        return f"build hash {build_hash!r} is not 64 hex characters"
    if not isinstance(verify, dict) or verify.get("formal") is not True:
        return "the verify result is not a formal run (development runs never write the manifest)"
    checks = verify.get("checks")
    if not isinstance(checks, dict):
        return "the verify result has no checks"
    for cid in REQUIRED_CHECKS:
        row = checks.get(cid)
        if not isinstance(row, dict):
            return f"check {cid} is missing from the verify result"
        if row.get("status") != "pass":
            return f"check {cid} did not pass (status {row.get('status')!r})"
        if row.get("formal") is not True:
            return f"check {cid} was not run formally (full count, fresh seeds)"
        if row.get("build_hash") != build_hash:
            return (f"check {cid} ran on build {row.get('build_hash')!r}, not the current build {build_hash} "
                    "(3.21: every formal result must be on one build)")
    return None


def write_manifest(path, verify, build_hash, sources) -> dict:
    reason = refusal(verify, build_hash)
    if reason is not None:
        raise ManifestRefused(reason)
    return put_manifest(path, build_hash, sources, verify.get("run_seed"))


def put_manifest(path, build_hash, sources, run_seed, extra: dict | None = None) -> dict:
    """The file itself, for a caller whose own rule has already passed: write_manifest above (a full or combined formal
    pass), or vespasian/calc/focused.py (a focused re-check the user approved by name)."""
    if not sources.get("showdown_commit") or not sources.get("files"):
        raise ManifestRefused("the port list has no Showdown commit or no files")
    manifest = {
        "showdown_commit": sources["showdown_commit"],
        "files": dict(sorted(sources["files"].items())),
        "build_hash": build_hash,
        "verify_run_seed": run_seed,
        "written": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        **(extra or {}),
    }
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(manifest, indent=1) + "\n")
    os.replace(tmp, path)
    return manifest


def missing_sources(table_rows, sources) -> list[str]:
    files = (sources or {}).get("files") or {}
    out = set()
    for r in table_rows:
        if r.get("status") != "ported":
            continue
        f = (r.get("source") or {}).get("file")
        if not f or f not in files:
            out.add(f or f"(no source file: {r.get('kind')}:{r.get('id')})")
    return sorted(out)
