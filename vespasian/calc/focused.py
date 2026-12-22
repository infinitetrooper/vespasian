"""The manifest from a focused re-check: the narrow second route beside vespasian/calc/manifest.py's full and combined
ones, which it leaves as they are.

The user approved one step (decisions.md 2026-12-22, "Re-check after the Electro Shot fix: focused only" and "Four
approvals after the overnight run"): the calculator build with the Electro Shot fix and the two-turn-move fix replaces
Phase 3's formal build on a focused re-check, with no Phase 3 re-run. APPROVED fixes that decision in code: the build it
replaces, the one reviewed build it may write (reviewed_commit, to_build), and every check that must have passed on
exactly that build. The marks are the judges below and engine/src/harness/focused_marks.json. A record can only point at
evidence: it cannot shorten the list, set a mark or leave an attempt out. Once written, the manifest holds the new build,
so the approval is used up.

DIRECTORY/attempts.json, the ledger: one entry per run of a check, written BEFORE the run starts and finished after it:
    {check, n, build_hash, seed, started, finished, status: "started" | "finished" | "error", error, evidence: "<id>-<n>.json",
     classifications: [{class, reason, reviewer, test_fault, at}]}
An entry still "started" is an interrupted run. An attempt on the build that did not pass (failed, error, interrupted)
blocks the approval until a reviewer classifies it (class_problem has the rules). Every classification is kept, the last one
counts, and 'real' is final: it always blocks.
The check's result is its last attempt, judged from its evidence file.

    make_record(directory, build_hash, basis, root) -> record
    refusal(record, build_hash, current_manifest, root) -> str | None
        None only if the current manifest is the approved starting build, build_hash is the reviewed build, and the record
        equals what the ledger and the evidence files on disk give now, with every approved check passed
    write_focused_manifest(path, record_path, build_hash, sources, root) -> dict     raises ManifestRefused, writes nothing;
        otherwise the usual manifest with verify_run_seed null (no full run was made on this build) and focused_recheck
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from vespasian.calc.buildhash import planted_hash
from vespasian.calc.manifest import _HEX64, ManifestRefused, put_manifest

FORMAT = "vespasian-focused-recheck/2"
BASIS = "focused re-check, user decision 2026-12-22"
EACH_MOVE = 300
APPROVED = {
    BASIS: {
        "from_build": "0b970865ed1f662362bca15063f6ad9be261ffa5317145e17bbf8c70477e3f52",
        # the change the approval is for: the commit the independent reviewer confirmed and the calculator source hash
        # (vespasian/calc/buildhash.py) of its tree. While None, nothing can be written.
        "reviewed_commit": "fc085b78d97da33b788dc7e68ab599a7ec70bdc1",
        "to_build": "731bab52526f0878004727fddd8c8a77d878ce0e50b171031b3cfc013de8e9da",
        "checks": {
            "electroshot": "Electro Shot in rain against real Showdown games: 5,000 same-action hits, none outside the calculator's values",
            "electroshot-control": "The same check catches the old error (planted error 824)",
            "charged-legal": "Electrified Fly, Dig and Phantom Force under Electric Terrain, legal teams: 5,000 hits, at least 300 for each move",
            "charged-legal-control": "The same check catches the old error (planted error 829)",
            "charged-given": "Electrified Dive and Bounce under Electric Terrain, No Guard given to the user: 2,000 hits, at least 300 for each move",
            "charged-given-control": "The same check catches the old error (planted error 829)",
            "calc-fast-tests": "The calculator's fast tests (engine/test/calc_*.test.js but 3.8's, cargo test, tests/phase3)",
            "3.1c": "Every 'not affecting' row has its reason, confirmed by an independent reviewer",
            "4.20": "Narrowing holds on the real generator: the formal check, 2,000 games",
        },
    },
}
NOTES = ("Phase 3's random situation generator never puts a user between a move's two turns: the second turns of Electro "
         "Shot, Fly, Dig, Dive, Bounce and Phantom Force are covered by the named tests (engine/test/calc_electroshot.test.js, "
         "calc_charged.test.js), the scenarios (calc/scenarios/weather, terrain: *_second_turn) and this re-check's games, "
         "not by the generator.",)
FAST_SUITES = ("node", "cargo", "pytest")
CLASSES = ("flaky", "invalid_test", "interrupted", "real")  # 'real' never releases an attempt
# besides the calculator's own sources: what the reviewed commit must still hold when the manifest is written
REVIEWED_FILES = ("engine/src/harness/electroshot_check.js", "engine/src/harness/charged_check.js",
                  "engine/src/harness/calc_narrow.js", "engine/src/harness/gen_narrow.js",
                  "engine/src/harness/focused_marks.json", "engine/src/reference",
                  "engine/src/calc/ingame.js", "engine/src/calc/state.js", "engine/src/bot/protocol_narrowing.js")
TABLE, REVIEW = "calc/data/handler-table.json", "calc/data/handler-review.json"
MARKS = json.loads((Path(__file__).resolve().parents[2] / "engine/src/harness/focused_marks.json").read_text())


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


# ------------------------------------------------------------------------------- the judges: (evidence, build, root)
def _games(check: str, fixed: str, other: str, need: int, floor: str, moves=(), arm: str | None = None):
    def judge(ev: dict, bh: str, root: Path) -> str | None:
        if ev["check"] != check or ev.get("arm") != arm or ev["plant"] != 0:
            return "the evidence is of another check"
        if ev["build"] != bh:
            return f"it ran on build {ev['build']}"
        a, b = ev[fixed], ev[other]
        without = sum([*a["notComputed"].values(), *b["notComputed"].values()])
        watched = a["hits"] + b["hits"] + without
        if without > MARKS["maxNotComputedShare"] * watched:
            return f"{without} of {watched} watched hits not computed"
        if a["hits"] < need:
            return f"{a['hits']} hits of the fixed case, {need} needed"
        for m in moves:
            if a["byMove"].get(m, 0) < EACH_MOVE:
                return f"{a['byMove'].get(m, 0)} hits of {m}, {EACH_MOVE} needed"
        if a["outside"] != 0 or b["outside"] != 0:
            return f"{a['outside']} + {b['outside']} hits outside the calculator's values"
        for cause in [*a["notComputed"], *b["notComputed"]]:
            if cause not in MARKS["notComputedAllowed"]:
                return f"hits not computed for a cause that is not allowed: {cause}"
        n = ev["narrowing"]
        if n["truthRuledOut"] != 0 or n["errors"] != 0:
            return f"the narrowing ruled out the truth {n['truthRuledOut']} times, {n['errors']} errors"
        if n["truthChecked"] < MARKS["minTruthChecked"][floor]:
            return f"truthChecked {n['truthChecked']}, {MARKS['minTruthChecked'][floor]} needed"
        return None if ev["passed"] is True else "the check says it did not pass"
    return judge


def _control(check: str, fixed: str, plant: int, arm: str | None = None):
    def judge(ev: dict, bh: str, root: Path) -> str | None:
        if ev["check"] != check or ev.get("arm") != arm or ev["plant"] != plant:
            return "the evidence is of another check"
        if ev["build"] != planted_hash(bh):
            return f"it ran on build {ev['build']}, not the planted-errors build of {bh}"
        if ev[fixed]["outside"] < 1 or ev["passed"] is not False:
            return "the planted error was not caught"
        return None
    return judge


def _fast(ev: dict, bh: str, root: Path) -> str | None:
    if ev["check"] != "calc-fast-tests" or ev["build"] != bh or ev["build_after"] != bh:
        return f"it ran on build {ev['build']} (after: {ev['build_after']})"
    suites = {s["name"]: s for s in ev["suites"]}
    for name in FAST_SUITES:
        s = suites.get(name)
        if s is None:
            return f"the {name} tests were not run"
        if s["returncode"] != 0 or s["fail"] != 0 or s["pass"] < 1:
            return f"the {name} tests: exit {s['returncode']}, {s['pass']} passed, {s['fail']} failed"
        if s["skipped"] != len(s["skipped_names"]):
            return f"the {name} tests: {s['skipped']} skipped, {len(s['skipped_names'])} of them named"
        for t in s["skipped_names"]:
            if t not in MARKS["skippedAllowed"]:
                return f"the {name} tests: skipped without an allowed reason: {t}"
    return None


def _review(ev: dict, bh: str, root: Path) -> str | None:
    if ev["check"] != "3.1c" or ev["build"] != bh:
        return f"it ran on build {ev['build']}"
    problems = list(ev["reviewProblems"]) + list(ev["notAffectingNoReason"])
    if problems:
        return f"{len(problems)} problems: {str(problems[0])[:200]}"
    if not ev["rows"] > 0:
        return "no handler rows"
    # the two files as they are now
    for rel in (TABLE, REVIEW):
        now = _sha((root / rel).read_bytes()) if (root / rel).is_file() else None
        if ev["files"][rel] != now:
            return f"{rel} changed after the check: sha256 {now}, the evidence says {ev['files'][rel]}"
    return None


def _narrow420(ev: dict, bh: str, root: Path) -> str | None:
    if ev["check"] != "4.20":
        return "the evidence is of another check"
    row = ev["row"]
    if not isinstance(row, dict):
        return f"no result row (the attempt's status: {ev.get('attempt_status')!r})"
    if row["formal"] is not True or row["status"] != "pass":
        return f"formal {row['formal']}, status {row['status']!r}"
    m = row["measured"]
    if m["build_hash"] != bh:
        return f"it ran on build {m['build_hash']}"
    if m["games"] < 2000 or m["observations"] < 1:
        return f"{m['games']} games, 2000 needed"
    bad = {k: m[k] for k in ("truthRuledOut", "unusualNotContained", "errors") if m[k] != 0}
    return f"not zero: {bad}" if bad else None


JUDGES = {
    BASIS: {
        "electroshot": _games("electroshot", "fired", "charged", 5000, "electroshot"),
        "electroshot-control": _control("electroshot", "fired", 824),
        "charged-legal": _games("charged", "boosted", "other", 5000, "charged-legal", ("fly", "dig", "phantomforce"), "legal"),
        "charged-legal-control": _control("charged", "boosted", 829, "legal"),
        "charged-given": _games("charged", "boosted", "other", 2000, "charged-given", ("dive", "bounce"), "given"),
        "charged-given-control": _control("charged", "boosted", 829, "given"),
        "calc-fast-tests": _fast,
        "3.1c": _review,
        "4.20": _narrow420,
    },
}


def judge(basis: str, check: str, evidence: bytes, build_hash: str, root, seed=None) -> str | None:
    """None when the evidence passes the check's mark on build_hash and ran with the ledger's seed; otherwise why not."""
    try:
        ev = json.loads(evidence)
        reason = JUDGES[basis][check](ev, build_hash, Path(root))
        used = ev["row"]["run_seed"] if reason is None and check == "4.20" else ev.get("seed")
        if reason is None and used != seed:
            return f"it ran with seed {used}, the attempt was entered with {seed}"
        return reason
    except (KeyError, TypeError, ValueError, AttributeError) as e:
        return f"the evidence is not readable as this check's ({type(e).__name__}: {e})"


def wrong_values(check: str, evidence: bytes) -> bool:
    """Whether a failed attempt shows a wrong hit or a ruled-out truth (never 'flaky'). A failed 4.20 whose numbers are
    gone counts as one. The controls' wrong hits are the planted error's."""
    try:
        ev = json.loads(evidence)
        if check == "4.20":
            if not isinstance(ev["row"], dict):
                return ev["attempt_status"] == "fail"
            m = ev["row"]["measured"] or {}
            return bool(m.get("truthRuledOut") or m.get("unusualNotContained"))
        if ev.get("plant") != 0:
            return False
        return bool(ev["narrowing"]["truthRuledOut"] or any(
            ev[g]["outside"] for g in ("fired", "charged", "boosted", "other") if g in ev))
    except (KeyError, TypeError, ValueError, AttributeError):
        return True


# ------------------------------------------------------------------------------------------------- the record
def _rel(p: Path, root) -> str:
    return Path(p).resolve().relative_to(Path(root).resolve()).as_posix()


def load_ledger(directory) -> list[dict]:
    p = Path(directory) / "attempts.json"
    return json.loads(p.read_text())["attempts"] if p.exists() else []


def class_problem(row: dict, c: dict) -> str | None:
    """Why this classification may not stand for this attempt (`row`: attempt_row's), or None."""
    if row["status"] == "pass":
        return "the attempt passed"
    if c.get("class") not in CLASSES:
        return f"the class is one of {', '.join(CLASSES)}"
    if not all(isinstance(c.get(k), str) and c[k].strip() for k in ("reason", "reviewer")):
        return "a classification needs a reason and a reviewer"
    if c["class"] == "interrupted" and row["status"] != "interrupted":
        return "'interrupted' is only for a run that never finished"
    if row["wrong_values"]:
        if c["class"] == "flaky":
            return "a wrong hit or a ruled-out truth is never flaky"
        if c["class"] == "invalid_test" and not str(c.get("test_fault") or "").strip():
            return "a wrong hit or a ruled-out truth is an invalid test only with the test's own fault named (test_fault)"
    return None


def released(row: dict) -> bool:
    cs = row["classifications"]
    return bool(cs) and all(c.get("class") != "real" for c in cs) and class_problem(row, cs[-1]) is None


def attempt_row(a: dict, d: Path, basis: str, root) -> dict:
    """One ledger entry as the record holds it, its status judged from its evidence file."""
    out = {k: a.get(k) for k in ("n", "seed", "started", "finished")}
    out.update(classifications=a.get("classifications") or [], wrong_values=False)
    p = d / str(a.get("evidence"))
    if a.get("status") == "started":
        out.update(status="interrupted", reason="the run never finished")
    elif a.get("status") != "finished":
        out.update(status="error", reason=str(a.get("error") or a.get("status")))
    elif p.parent != d or not p.is_file():
        out.update(status="fail", reason=f"no evidence file {a.get('evidence')}", wrong_values=True)
    else:
        raw = p.read_bytes()
        reason = judge(basis, a["check"], raw, a["build_hash"], root, a.get("seed"))
        out.update(status="pass" if reason is None else "fail", reason=reason,
                   wrong_values=reason is not None and a["check"] not in ("calc-fast-tests", "3.1c") and wrong_values(a["check"], raw),
                   evidence={"path": _rel(p, root), "sha256": _sha(raw)})
    return out


def make_record(directory, build_hash: str, basis: str, root) -> dict:
    d, approved, checks = Path(directory), APPROVED[basis], {}
    ledger = load_ledger(d)
    for cid, title in approved["checks"].items():
        mine = [attempt_row(a, d, basis, root) for a in ledger if a["check"] == cid and a["build_hash"] == build_hash]
        row = {"title": title, "status": "not run", "reason": "no attempt on this build", "attempts": mine}
        if mine:
            row.update(status=mine[-1]["status"], reason=mine[-1]["reason"])
            blocked = [a["n"] for a in mine if a["status"] != "pass" and not released(a)]
            if blocked and row["status"] == "pass":
                row.update(status="blocked", reason=f"attempt {blocked[0]} did not pass and no reviewer classified it")
        checks[cid] = row
    p = d / "attempts.json"
    return {"format": FORMAT, "name": d.name, "directory": _rel(d, root), "basis": basis, "previous_build": approved["from_build"],
            "reviewed": {"commit": approved["reviewed_commit"], "calc_source_hash": approved["to_build"]},
            "build_hash": build_hash, "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "ledger_sha256": _sha(p.read_bytes()) if p.exists() else None, "checks": checks, "notes": list(NOTES)}


def refusal(record, build_hash, current_manifest, root) -> str | None:
    if not isinstance(build_hash, str) or not _HEX64.match(build_hash):
        return f"build hash {build_hash!r} is not 64 hex characters"
    if not isinstance(record, dict) or record.get("format") != FORMAT:
        return f"the record's format is not {FORMAT}"
    basis = record.get("basis")
    if basis not in APPROVED:
        return f"the record's basis {basis!r} is not a decision this command knows"
    approved = APPROVED[basis]
    if not isinstance(current_manifest, dict):
        return "there is no current manifest: a focused re-check only replaces a build that passed Phase 3"
    if current_manifest.get("build_hash") != approved["from_build"]:
        return (f"the current manifest holds build {current_manifest.get('build_hash')}; the approval covers one step, from "
                f"build {approved['from_build']}")
    if not approved["reviewed_commit"] or not approved["to_build"]:
        return "the approval names no reviewed commit and calculator source hash yet"
    if build_hash != approved["to_build"]:
        return f"the approval is for the reviewed build {approved['to_build']}, not for {build_hash}"
    if record.get("build_hash") != build_hash:
        return f"the record is of build {record.get('build_hash')}, the current build is {build_hash}"
    base = Path(root).resolve()
    d = (base / str(record.get("directory"))).resolve()
    if not d.is_relative_to(base) or not d.is_dir():
        return f"the record's directory {record.get('directory')} is outside the project or does not exist"
    now = make_record(d, build_hash, basis, base)
    for cid, row in now["checks"].items():
        if row["status"] != "pass":
            return f"check {cid} did not pass: {row['status']} ({row['reason']})"
    for k in now:
        if k != "created" and record.get(k) != now[k]:
            return f"the record's {k} is not what the attempts and evidence files on disk give now: changed after it was made"
    return None


def write_focused_manifest(path, record_path, build_hash, sources, root) -> dict:
    path, record_path = Path(path), Path(record_path)
    try:
        raw = record_path.read_bytes()
        record = json.loads(raw)
    except (OSError, ValueError) as e:
        raise ManifestRefused(f"no readable record at {record_path} ({e})") from None
    current = json.loads(path.read_text()) if path.exists() else None
    reason = refusal(record, build_hash, current, root)
    if reason is not None:
        raise ManifestRefused(reason)
    extra = {"focused_recheck": {
        "basis": record["basis"], "previous_build": current["build_hash"],
        "previous_verify_run_seed": current.get("verify_run_seed"), "reviewed": record["reviewed"],
        "record": {"path": _rel(record_path, root), "sha256": _sha(raw)},
        "evidence": [{"check": cid, **row["attempts"][-1]["evidence"]} for cid, row in record["checks"].items()],
        "earlier_attempts": [{"check": cid, **a} for cid, row in record["checks"].items() for a in row["attempts"][:-1]]}}
    return put_manifest(path, build_hash, sources, None, extra)
