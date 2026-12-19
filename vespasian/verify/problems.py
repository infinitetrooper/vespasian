"""Problems found by a Phase 3 check, one record each, with a cause signature so repeats group together
(user decision 2026-12-16, the bug hunt; decisions.md row "Phase 3 bug hunt before the clean formal run").

A problem is a mismatch, an error, a cap breach or a crash. A check's record (the dict `verify phase-3` writes per
check: status, measured, error, ...) is read here; nothing is run.

    problems_of(cid, rec) -> list[dict]
        [] for a passing check. A check that errored gives one problem of kind "error" (its exception). A failed
        check gives one problem per example it reports (every list under a key such as "examples", "failed",
        "drift", "missed", "differing", "changed": kind "error" for an example whose type or kind names an error,
        otherwise "mismatch"); a capped quantity over its cap (3.12d) gives kind "cap"; a failed check with no
        example gives one problem of kind "fail" naming the measured fields that show the failure.
    crash_problem(job, message, example) -> dict      a job that died (kind "crash", check "job:<kind>")
    signature(p) -> str                                 "<check>|<kind>|<subject>|<pattern>"
    signature_id(p) -> str                              12 hex characters of sha1(signature)
Each problem: {"check", "kind", "subject", "pattern", "message", "signature", "signature_id", "example"}.
  subject: what the example names (move, item, ability, handler or row, species, field, part), e.g.
           "move=icywind field=rolls"; pattern: the message with every number replaced by N (so "4 random draws"
           and "8 random draws" group together), at most 160 characters.
"""
from __future__ import annotations

import hashlib
import json
import re

from vespasian.verify.thresholds3 import THRESHOLDS

# capped quantities: (field in the check's measured, the cap) [3.12d: the 'not computed' share, at most 1%]
CAPPED = {"3.12d": ("share_toward_cap", THRESHOLDS["3.12d"]["max_share"])}
# lists of problem examples inside a check's measured
EXAMPLE_KEYS = re.compile(r"(^|_)examples?$|Examples$|^(failed|drift|missed|differing|changed|errors|error_examples|"
                          r"jobs_wrong|other_path|failedDealt|not_contained|stale_rows)$", re.I)
# fields of a failed check's measured that show what failed (for a "fail" problem with no example)
FAIL_FIELDS = re.compile(r"mismatch|error|uncounted|notContained|not_contained|ruled_?out|changed|differ|missing|"
                         r"failed|stale|wrong|below|short|drift|leak|refused|other_path|never_", re.I)
SUBJECT_KEYS = ("move", "item", "ability", "handler", "row", "species", "attacker_species", "scenario", "name", "id",
                "part", "group")
_NUM = re.compile(r"\d+(\.\d+)?")
_HEX = re.compile(r"\b[0-9a-f]{12,}\b")


def _pattern(text) -> str:
    s = str(text if text is not None else "")
    s = _HEX.sub("H", s)
    s = _NUM.sub("N", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:160]


def _subject(ex) -> str:
    if not isinstance(ex, dict):
        return _pattern(ex)[:80]
    parts = []
    pools = [ex] + [ex[k] for k in ("context", "request", "situation", "detail") if isinstance(ex.get(k), dict)]
    for key in SUBJECT_KEYS:
        for pool in pools:
            v = pool.get(key)
            if isinstance(v, (str, int)) and not isinstance(v, bool) and str(v):
                parts.append(f"{key}={v}")
                break
    field = None
    for k in ("diffs", "fields"):
        v = ex.get(k)
        if isinstance(v, list) and v:
            first = v[0]
            field = first.get("field") if isinstance(first, dict) else first
            break
    if field is None and isinstance(ex.get("field"), str):
        field = ex["field"]
    if field is not None:
        parts.append(f"field={field}")
    return " ".join(parts)[:200]


def signature(p: dict) -> str:
    return f"{p['check']}|{p['kind']}|{p['subject']}|{p['pattern']}"


def signature_id(p: dict) -> str:
    return hashlib.sha1(signature(p).encode()).hexdigest()[:12]


def _make(check, kind, subject, message, example) -> dict:
    p = {"check": check, "kind": kind, "subject": subject or "", "pattern": _pattern(message),
         "message": str(message)[:2000], "example": example}
    p["signature"] = signature(p)
    p["signature_id"] = signature_id(p)
    return p


def _examples(x, path=(), depth=0):
    """(key path, example) for every example list under x (recursively, a few levels deep)."""
    if depth > 5:
        return
    if isinstance(x, dict):
        for k, v in x.items():
            if isinstance(v, list) and v and EXAMPLE_KEYS.search(str(k)):
                for e in v:
                    if isinstance(e, (dict, str)):
                        yield path + (str(k),), e
            elif isinstance(v, dict):
                yield from _examples(v, path + (str(k),), depth + 1)


def _kind_of(path, ex) -> str:
    label = ""
    if isinstance(ex, dict):
        label = f"{ex.get('type', '')} {ex.get('kind', '')}"
    if "error" in label.lower() or any("error" in k.lower() for k in path):
        return "error"
    return "mismatch"


def _fail_fields(measured) -> list[str]:
    out = []
    if not isinstance(measured, dict):
        return out
    for k, v in measured.items():
        if not FAIL_FIELDS.search(str(k)):
            continue
        if isinstance(v, bool):
            if v and re.search(r"differ|changed|stale|wrong|leak", str(k), re.I):
                out.append(k)
        elif isinstance(v, (int, float)) and v:
            out.append(k)
        elif isinstance(v, (list, dict)) and v:
            out.append(k)
    return sorted(out)


def problems_of(cid: str, rec: dict) -> list[dict]:
    status = rec.get("status")
    if status == "error":
        err = rec.get("error") or "error"
        return [_make(cid, "error", err.split(":", 1)[0][:80], err,
                      {"error": err, "traceback": rec.get("traceback")})]
    if status != "fail":
        return []
    measured = rec.get("measured")
    out = []
    for path, ex in _examples(measured):
        if isinstance(ex, dict) and ex.get("type") == "notComputed":
            continue
        kind = _kind_of(path, ex)
        msg = (ex.get("message") or ex.get("error") or ex.get("type") or ex.get("kind") or "/".join(path)) \
            if isinstance(ex, dict) else f"{'/'.join(path)}: {ex}"
        out.append(_make(cid, kind, _subject(ex), msg, {"where": "/".join(path), "example": ex}))
    cap = CAPPED.get(cid)
    if cap and isinstance(measured, dict) and isinstance(measured.get(cap[0]), (int, float)) and measured[cap[0]] > cap[1]:
        out.append(_make(cid, "cap", cap[0], f"{cap[0]} over its cap {cap[1]}",
                         {"value": measured[cap[0]], "cap": cap[1]}))
    if not out:
        fields = _fail_fields(measured)
        summary = {k: measured[k] for k in fields} if isinstance(measured, dict) else measured
        out.append(_make(cid, "fail", ",".join(fields)[:120], "check failed: " + (", ".join(fields) or "see measured"),
                         {"measured_fields": json.loads(json.dumps(summary, default=str))}))
    return out


def crash_problem(kind: str, message: str, example: dict) -> dict:
    return _make(f"job:{kind}", "crash", kind, message, example)
