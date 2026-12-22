"""The focused re-check of the calculator build with the two fixes of 2026-12-22, and the manifest written from it (user
decision, decisions.md "Four approvals after the overnight run"; the rule and the marks: vespasian/calc/focused.py).

    python -m vespasian.verify.phase3_focused run [--only id,id]
        runs the approved checks but 4.20 on the current build (both addons built, neither stale). Every run is a new
        attempt in DIR/attempts.json, entered before it starts with its seed; its evidence is DIR/<id>-<n>.json. Fresh seeds,
        registered before use, refused if any register or attempt holds them.
    python -m vespasian.verify.phase3_focused take-4.20 [--from runs/phase-4]
        enters every formal 4.20 attempt of `python -m vespasian.verify phase-4 --only 4.20` run in this checkout
        (attempts.json, and a call that never finished) and the last one's full row, each under the build Phase 4 recorded
        with it. An attempt with no recorded build is left out and named: it counts for no build
    python -m vespasian.verify.phase3_focused classify --check ID --n N --class flaky|invalid_test|interrupted|real --reason R
        --reviewer W [--test-fault F]     the independent reviewer's class for an attempt that did not pass (focused.class_problem)
    python -m vespasian.verify.phase3_focused record          only makes DIR/record.json again
    python -m vespasian.verify.phase3_focused write-manifest  writes calc/manifest.json from DIR/record.json, or refuses (exit 2)
    python -m vespasian.verify.phase3_focused bot-tests       right after it: the 3.8 bot tests, which need the manifest to
        name this build -> DIR/bot-tests.json
    python -m vespasian.verify.phase3_focused pins [--write]  the live pins of the old build -> the manifest's build; refused
        until bot-tests passed on it
    DIR: docs/verification/phase-3-focused-recheck-2026-12-22 (committed: the manifest names these files)

LIVE_PINS are the places that must name the approved build now. Left alone on purpose, as records of past results: the
rows of docs/decisions.md, docs/verification/phase-3*, vespasian/verify/phase3_combine.py (formal-r6's build).
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

from vespasian.calc import focused
from vespasian.calc import seeds as seedlib
from vespasian.calc.buildhash import hashed_files
from vespasian.calc.hygiene import build_env
from vespasian.calc.manifest import ManifestRefused
from vespasian.verify import phase3 as p3

ROOT = p3.ROOT
DIR = ROOT / "docs" / "verification" / "phase-3-focused-recheck-2026-12-22"
SHOT, CHARGED = "engine/src/harness/electroshot_check.js", "engine/src/harness/charged_check.js"
# (script, arguments); a control stops at 300 hits of the fixed case, which the planted error gets wrong
GAMES = {
    "electroshot": (SHOT, ["--hits", "5000"]),
    "electroshot-control": (SHOT, ["--hits", "300", "--plant", "824"]),
    "charged-legal": (CHARGED, ["--arm", "legal", "--hits", "5000", "--each", str(focused.EACH_MOVE)]),
    "charged-legal-control": (CHARGED, ["--arm", "legal", "--hits", "300", "--plant", "829"]),
    "charged-given": (CHARGED, ["--arm", "given", "--hits", "2000", "--each", str(focused.EACH_MOVE)]),
    "charged-given-control": (CHARGED, ["--arm", "given", "--hits", "300", "--plant", "829"]),
}
# path -> how many times the calculator's build hash stands in it
LIVE_PINS = {
    "vespasian/verify/thresholds9.py": 1,
    "config/final-run-config.json": 1,
    "tests/phase9/test_thresholds9.py": 1,
    "tests/phase9/test_cleanstart.py": 1,
    "tests/phase9/test_readback9.py": 1,
    "tests/phase9/test_soak_analysis.py": 2,
}
Refused = p3.Refused


def current_build() -> str:
    b = p3.build_state()
    if b["addon_hash"] != b["source_hash"]:
        raise Refused(f"stale build: the addon is {b['addon_hash']}, the source tree {b['source_hash']}")
    if b["planted_hash"] != b["planted_expected"]:
        raise Refused(f"stale planted-errors addon: {b['planted_hash']}, expected {b['planted_expected']}")
    return b["source_hash"]


# ------------------------------------------------------------------------------------------------- the checks
def _games(cid: str, seed: int) -> dict:
    script, args = GAMES[cid]
    p = subprocess.run(["node", script, *args, "--seed", str(seed)], cwd=ROOT, capture_output=True, text=True)
    if not p.stdout.strip():
        raise RuntimeError(f"{cid}: no result (exit {p.returncode}): {p.stderr[-2000:]}")
    return json.loads(p.stdout)


def _suite(name: str, argv: list[str], read) -> dict:
    """read(output) -> (passed, failed, skipped, the skipped tests' names)"""
    t0 = time.monotonic()
    p = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True, env=build_env(ROOT))
    out = (p.stdout or "") + (p.stderr or "")
    passed, failed, skipped, names = read(out)
    shown = [a if a != sys.executable else "python" for a in argv]
    return {"name": name, "command": " ".join(shown), "returncode": p.returncode, "pass": passed, "fail": failed,
            "skipped": skipped, "skipped_names": names, "seconds": round(time.monotonic() - t0, 1),
            "tail": out[-3000:] if p.returncode else None}


def _numbers(out: str, *patterns: str) -> tuple[int, ...]:
    return tuple(sum(int(x) for x in re.findall(pat, out, re.M)) for pat in patterns)


def read_tap(out: str) -> tuple:
    passed, failed = _numbers(out, r"^# pass (\d+)", r"^# fail (\d+)")
    return (passed, failed, sum(_numbers(out, r"^# skipped (\d+)", r"^# todo (\d+)")),
            re.findall(r"^\s*(?:not )?ok \d+ - (.*?) # (?:SKIP|TODO)", out, re.M))


def read_cargo(out: str) -> tuple:
    return (*_numbers(out, r"^test result: .*?(\d+) passed", r"^test result: .*?(\d+) failed", r"^test result: .*?(\d+) ignored"),
            re.findall(r"^test (\S+) \.\.\. ignored", out, re.M))


def read_junit(path: Path) -> tuple:
    """pytest's JUnit report: its printed lines depend on pyproject.toml's options."""
    if not Path(path).is_file():
        return 0, 0, 0, []
    cases = list(ET.parse(path).getroot().iter("testcase"))
    bad = [c for c in cases if c.find("failure") is not None or c.find("error") is not None]
    skipped = [c for c in cases if c not in bad and c.find("skipped") is not None]
    return len(cases) - len(bad) - len(skipped), len(bad), len(skipped), [f"{c.get('classname')}::{c.get('name')}" for c in skipped]


def _fast_tests(bh: str) -> dict:
    """The 3.8 tests load the bot's calculator in production mode, so they can only pass once the manifest holds this
    build; they are left out here as in Phase 3's formal call (phase3.BOT_TEST_PATTERN), named, and run after it."""
    files = sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "engine" / "test").glob("calc_*.test.js"))
    with tempfile.TemporaryDirectory(dir=ROOT / ".cache") as td:
        xml = Path(td) / "pytest.xml"
        suites = [
            _suite("node", ["node", "--test", "--test-concurrency=5", "--test-reporter=tap", f"--test-skip-pattern={p3.BOT_TEST_PATTERN}", *files], read_tap),
            _suite("cargo", ["cargo", "test", "--manifest-path", "calc/Cargo.toml", "--release", "--locked", "--offline"], read_cargo),
            _suite("pytest", [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", f"--junitxml={xml}", "tests/phase3"],
                   lambda out: read_junit(xml)),
        ]
    return {"check": "calc-fast-tests", "build": bh, "build_after": current_build(), "suites": suites,
            "left_until_the_manifest": [x["name"] for x in p3.bot_test_names() if Path(x["file"]).name.startswith("calc_")]}


def _review(bh: str) -> dict:
    p = subprocess.run(["node", p3.RUNNER, "--job", "coverage"], cwd=ROOT, capture_output=True, text=True)
    lines = [ln for ln in p.stdout.splitlines() if ln.startswith("{")]
    if p.returncode or not lines:
        raise RuntimeError(f"3.1c: no result (exit {p.returncode}): {p.stderr[-2000:]}")
    c = json.loads(lines[-1])
    rec = json.loads((ROOT / "calc" / "data" / "handler-review.json").read_text())
    return {"check": "3.1c", "build": bh, "rows": c["rows"], "byStatus": c["byStatus"], "reviewProblems": c["reviewProblems"],
            "notAffectingNoReason": c["notAffectingNoReason"], "reviewer": rec.get("reviewer"),
            "reviewedAt": rec.get("reviewedAt"), "tableSha256": rec.get("tableSha256"),
            "files": {rel: focused._sha((ROOT / rel).read_bytes()) for rel in (focused.TABLE, focused.REVIEW)}}


# ------------------------------------------------------------------------------------------------- the attempts
def _put(p: Path, x) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(x, indent=1) + "\n")
    os.replace(tmp, p)


@contextlib.contextmanager
def _locked(directory: Path):
    """One command at a time reads and writes the ledger (a lock on the folder itself; it ends with the process)."""
    Path(directory).mkdir(parents=True, exist_ok=True)
    fd = os.open(directory, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _alive(pid) -> bool:
    try:
        os.kill(int(pid), 0)
    except (TypeError, ValueError, ProcessLookupError):
        return False
    except PermissionError:
        return True
    return True


def enter(directory: Path, check: str, build_hash: str, seed: int | None, **more) -> dict:
    """A new attempt in the ledger, on disk before anything runs."""
    with _locked(directory):
        ledger = focused.load_ledger(directory)
        n = 1 + sum(1 for a in ledger if a["check"] == check)
        a = {"check": check, "n": n, "build_hash": build_hash, "seed": seed, "started": p3._now(), "finished": None,
             "status": "started", "pid": os.getpid(), "error": None, "evidence": f"{check}-{n}.json", "classifications": [], **more}
        _put(directory / "attempts.json", {"attempts": [*ledger, a]})
    return a


def finish(directory: Path, a: dict, evidence: dict | None, error: str | None = None) -> None:
    if evidence is not None:
        _put(directory / a["evidence"], evidence)
    with _locked(directory):
        ledger = focused.load_ledger(directory)
        for x in ledger:
            if (x["check"], x["n"]) == (a["check"], a["n"]):
                x.update(finished=p3._now(), status="error" if evidence is None else "finished", error=error)
        _put(directory / "attempts.json", {"attempts": ledger})


def classify(directory: Path, check: str, n: int, cls: str, reason: str, reviewer: str, test_fault: str | None = None,
             root: Path = ROOT) -> None:
    with _locked(directory):
        ledger = focused.load_ledger(directory)
        hit = [a for a in ledger if a["check"] == check and a["n"] == n]
        if not hit:
            raise Refused(f"no attempt {n} of {check}")
        a = hit[0]
        if a["status"] == "started" and _alive(a.get("pid")):
            raise Refused(f"attempt {n} of {check} is still running (process {a['pid']})")
        if any(c["class"] == "real" for c in a["classifications"]):
            raise Refused(f"attempt {n} of {check} is classified real: that is final")
        c = {"class": cls, "reason": reason, "reviewer": reviewer, "test_fault": test_fault, "at": p3._now()}
        why = focused.class_problem(focused.attempt_row(a, Path(directory), focused.BASIS, root), c)
        if why:
            raise Refused(f"attempt {n} of {check} not classified: {why}")
        a["classifications"].append(c)
        _put(directory / "attempts.json", {"attempts": ledger})


def _other_registers() -> list[Path]:
    """The seed registers of the main checkout and its worktrees (only read): this checkout's own runs/ may be empty."""
    p = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=ROOT, capture_output=True, text=True)
    if p.returncode != 0:
        return []
    main_root = Path(p.stdout.strip()).parent
    return sorted({*main_root.glob("runs/*/seeds-*.jsonl"), *main_root.glob(".cache/worktrees/*/runs/*/seeds-*.jsonl")})


def used_seeds(directory: Path) -> set[int]:
    out = set(p3.used_seeds()) | {int(a["seed"]) for a in focused.load_ledger(directory) if a.get("seed") is not None}
    for p in _other_registers():
        out |= seedlib.SeedRegister(p).used_all()
    return out


def claim_seeds(directory: Path, run_seed: int, ids) -> dict:
    """The seeds of a call, refused if any was used before, registered before anything runs (phase 4's own seed check reads
    the same register)."""
    seeds = {c: seedlib.derive(run_seed, f"focused:{c}") for c in ids if c in GAMES}
    reused = {run_seed, *seeds.values()} & used_seeds(directory)
    if reused:
        raise Refused(f"seeds used before: {sorted(reused)}")
    if seeds:
        seedlib.SeedRegister(p3.REGISTER).add(run_seed, "phase3_focused run", derived=seeds)
    return seeds


def write_record(bh: str) -> dict:
    with _locked(DIR):
        rec = focused.make_record(DIR, bh, focused.BASIS, ROOT)
        _put(DIR / "record.json", rec)
    return rec


def run(only=None) -> dict:
    ids = [c for c in focused.APPROVED[focused.BASIS]["checks"] if c != "4.20"]
    if only and set(only) - set(ids):
        raise Refused(f"not a check of this command: {sorted(set(only) - set(ids))} (4.20: verify phase-4, then take-4.20)")
    todo = [c for c in ids if not only or c in only]
    bh = current_build()
    rs = seedlib.fresh_run_seed()
    seeds = claim_seeds(DIR, rs, todo)
    for cid in todo:
        a, t0 = enter(DIR, cid, bh, seeds.get(cid)), time.monotonic()
        try:
            ev = _games(cid, seeds[cid]) if cid in GAMES else _fast_tests(bh) if cid == "calc-fast-tests" else _review(bh)
            ev["run"] = {"run_seed": rs, "seconds": round(time.monotonic() - t0, 1)}
            if current_build() != bh:
                raise RuntimeError("the calculator changed while it ran")
        except Exception as e:  # noqa: BLE001  an attempt that broke is kept as one; Ctrl-C leaves it "started" (interrupted)
            finish(DIR, a, None, f"{type(e).__name__}: {e}"[:2000])
        else:
            finish(DIR, a, ev)
        row = write_record(bh)["checks"][cid]
        print(f"{cid:24} {row['status']} ({time.monotonic() - t0:.0f} s)" + (f": {row['reason']}" if row["reason"] else ""), flush=True)
    return write_record(bh)


def take_420(directory: Path, source: Path) -> dict:
    """Every formal 4.20 attempt under `source` (a phase-4 run folder of this checkout) that the ledger does not hold yet,
    under the calculator build Phase 4 recorded with it -> {"entered": n, "no_build": [started, ...]}."""
    path = Path(source) / "verify.json"
    if not path.exists():
        raise Refused(f"no phase-4 result at {path}")
    v = json.loads(path.read_text())
    if v.get("finished") is None:
        raise Refused(f"{path}: that call has not finished (or was killed: start it again, then take both)")
    att = json.loads((Path(source) / "attempts.json").read_text()) if (Path(source) / "attempts.json").exists() else {}
    held = {(a["seed"], a.get("phase4_started")) for a in focused.load_ledger(directory) if a["check"] == "4.20"}
    row = v["checks"]["4.20"]
    found = [{"seed": x["run_seed"], "started": x["started"], "status": x["status"], "build": x.get("build_hash")}
             for x in att.get("checks", {}).get("4.20", [])]
    ran = {x["seed"] for x in found}
    for h in v.get("history", []):
        # a formal call that never finished: 4.20 may have been cut short, or never reached
        only = re.search(r"--only[ =](\S+)", h.get("command") or "")
        asked = only is None or "4.20" in only.group(1).split(",")
        if h.get("formal") and h.get("finished") is None and asked and h["run_seed"] not in ran:
            found.append({"seed": h["run_seed"], "started": h["started"], "status": "interrupted", "build": h.get("build_hash")})
    found.sort(key=lambda x: x["started"])
    no_build = [x["started"] for x in found if not x["build"]]
    new = [x for x in found if x["build"] and (x["seed"], x["started"]) not in held]
    for x in new:
        a = enter(directory, "4.20", x["build"], x["seed"], phase4_started=x["started"], pid=None)
        if x["status"] == "interrupted":
            continue  # stays "started": an interrupted run
        full = row if (row.get("run_seed"), row.get("started")) == (x["seed"], x["started"]) else None
        finish(directory, a, {"check": "4.20", "attempt_status": x["status"], "row": full, "git": v.get("git") if full else None})
    return {"entered": len(new), "no_build": no_build}


def write_manifest() -> dict:
    bh = current_build()
    commit = focused.APPROVED[focused.BASIS]["reviewed_commit"]
    if commit:
        # the calculator's sources, the check scripts, the marks and the reference are byte for byte the reviewed commit's
        files = [*(p.relative_to(ROOT).as_posix() for p in hashed_files(ROOT)), *focused.REVIEWED_FILES]
        p = subprocess.run(["git", "diff", "--quiet", commit, "--", *files], cwd=ROOT, capture_output=True, text=True)
        if p.returncode != 0:
            raise Refused(f"the calculator's sources or the check's scripts are not those of the reviewed commit {commit} {p.stderr.strip()}")
    if not p3.showdown_matches_port_list()[0]:
        raise Refused("the installed Showdown does not match the port list calc/data/sources.json")
    try:
        return focused.write_focused_manifest(p3.MANIFEST, DIR / "record.json", bh, json.loads(p3.SOURCES.read_text()), ROOT)
    except ManifestRefused as e:
        raise Refused(f"manifest not written: {e}") from None


def bot_tests() -> dict:
    """The fast tests of check 3.8, which load the bot's calculator in production mode: run once the manifest names this build."""
    bh = current_build()
    m = json.loads(p3.MANIFEST.read_text())
    if not m.get("focused_recheck") or m["build_hash"] != bh:
        raise Refused(f"calc/manifest.json was not written for build {bh} yet")
    r = {"build_hash": bh, "finished": p3._now(), **p3.run_bot_tests()}
    _put(DIR / "bot-tests.json", r)
    return r


def require_bot_tests(directory: Path, build_hash: str) -> None:
    p = Path(directory) / "bot-tests.json"
    r = json.loads(p.read_text()) if p.exists() else {}
    if r.get("ok") is not True or r.get("build_hash") != build_hash:
        raise Refused(f"the 3.8 bot tests have not passed on build {build_hash}: run bot-tests first")


def update_pins(root, old: str, new: str, write: bool) -> dict:
    texts = {}
    for rel, n in LIVE_PINS.items():
        t = (Path(root) / rel).read_text()
        if t.count(old) != n:
            raise Refused(f"{rel} holds {old[:12]}... {t.count(old)} times, {n} expected: nothing changed")
        texts[rel] = t.replace(old, new)
    if write:
        for rel, t in texts.items():
            (Path(root) / rel).write_text(t)
    return dict(LIVE_PINS)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m vespasian.verify.phase3_focused")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--only", default=None)
    t = sub.add_parser("take-4.20")
    t.add_argument("--from", dest="source", default=str(ROOT / "runs" / "phase-4"))
    c = sub.add_parser("classify")
    for name in ("--check", "--reason", "--reviewer"):
        c.add_argument(name, required=True)
    c.add_argument("--class", dest="cls", required=True)
    c.add_argument("--n", type=int, required=True)
    c.add_argument("--test-fault", default=None)
    sub.add_parser("record")
    sub.add_parser("write-manifest")
    sub.add_parser("bot-tests")
    sub.add_parser("pins").add_argument("--write", action="store_true")
    a = ap.parse_args(argv)
    try:
        if a.cmd in ("run", "record", "take-4.20", "classify"):
            if a.cmd == "take-4.20":
                print(json.dumps(take_420(DIR, Path(a.source))))
            if a.cmd == "classify":
                classify(DIR, a.check, a.n, a.cls, a.reason, a.reviewer, a.test_fault)
            rec = run(a.only.split(",") if a.only else None) if a.cmd == "run" else write_record(current_build())
            left = {c: x["status"] for c, x in rec["checks"].items() if x["status"] != "pass"}
            print(json.dumps({"build_hash": rec["build_hash"], "not_passed": left}, indent=1))
            return 1 if left else 0
        if a.cmd == "write-manifest":
            print(json.dumps(write_manifest(), indent=1))
            return 0
        if a.cmd == "bot-tests":
            r = bot_tests()
            print(json.dumps({k: r.get(k) for k in ("build_hash", "ok", "pass", "fail", "failed")}, indent=1))
            return 0 if r["ok"] else 1
        m = json.loads(p3.MANIFEST.read_text())
        if not m.get("focused_recheck"):
            raise Refused("calc/manifest.json was not written from the focused re-check yet")
        require_bot_tests(DIR, m["build_hash"])
        got = update_pins(ROOT, m["focused_recheck"]["previous_build"], m["build_hash"], a.write)
        print(json.dumps({"written": a.write, "new_build": m["build_hash"], "pins": got}, indent=1))
        return 0
    except Refused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
