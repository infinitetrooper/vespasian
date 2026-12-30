"""The focused re-checks of a new calculator build, and the manifest written from one (the rules and the marks:
vespasian/calc/focused.py). --basis names which; it goes before the command:
    fixes   the two fixes of 2026-12-22 (user decision, decisions.md "Four approvals after the overnight run"); used up
    speed   the faster calculator of 2026-12-23; used up
    showdown  the same calculator on Showdown 54ec6f0 (2026-12-26)
    v3        V3's calculator (2026-12-30); used up
    v3-less   the same calculator doing less work (2026-12-31)

    python -m vespasian.verify.phase3_focused --basis B run [--only id,id] [--old-addon FILE] [--jobs N]
        runs the approved checks but 4.20 on the current build (both addons built, neither stale). Every run is a new
        attempt in DIR/attempts.json, entered before it starts with its seed; its evidence is DIR/<id>-<n>.json. Fresh seeds,
        registered before use, refused if any register or attempt holds them.
        speed, v3, v3-less: --old-addon (or VESPASIAN_OLD_ADDON) is the add-on of the build it replaces, for this machine; that build's
        tree is exported fresh from git. --jobs: how many processes at once (2)
        showdown: --old-tree (or VESPASIAN_OLD_TREE) is a checkout of old_commit with its own Showdown installed and its
        calculator built (tools/v2/cloud_env.sh)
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
    python -m vespasian.verify.phase3_focused pins [--write]  the live pins of the old build -> the manifest's build, and
        config/final-run-config.hash.json made again (the configuration names the build, so its hash changes); refused until
        bot-tests passed on it
    DIR: docs/verification/phase-3-focused-recheck-2026-12-22 (fixes), phase-3-speed-recheck-2026-12-24 (speed),
        phase-3-showdown-2026-12-24 (showdown), phase-3-v3-calculator-2026-12-30 (v3),
        phase-3-v3-less-work-2026-12-31 (v3-less); committed: the manifest names these files

LIVE_PINS are the places that must name the approved build now. Left alone on purpose, as records of past results: the
rows of docs/decisions.md, docs/verification/phase-3*.
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from vespasian.calc import focused
from vespasian.calc import seeds as seedlib
from vespasian.calc.buildhash import hashed_files
from vespasian.calc.hygiene import build_env
from vespasian.calc.manifest import ManifestRefused
from vespasian.verify import phase3 as p3

ROOT = p3.ROOT
DIR = ROOT / "docs" / "verification" / "phase-3-focused-recheck-2026-12-22"
BASES = {"fixes": (focused.BASIS, DIR),
         "speed": (focused.SPEED_BASIS, ROOT / "docs" / "verification" / "phase-3-speed-recheck-2026-12-24"),
         "showdown": (focused.SHOWDOWN_BASIS, ROOT / "docs" / "verification" / "phase-3-showdown-2026-12-24"),
         "v3": (focused.V3_BASIS, ROOT / "docs" / "verification" / "phase-3-v3-calculator-2026-12-30"),
         "v3-less": (focused.V3_LESS_BASIS, ROOT / "docs" / "verification" / "phase-3-v3-less-work-2026-12-31")}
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
# the speed re-check's checks: name -> (script, arguments); every part gets a seed made from the check's by its name
SPEED, SPEED_GAMES = "engine/src/harness/speed_recheck.js", "engine/src/harness/speed_games.js"


def _sit(topic: str, n: int, *more) -> tuple:
    return SPEED, ["--part", "situations", "--topic", topic, "--n", str(n), *more]


def _play(source: str, games: int, *more) -> tuple:
    return SPEED_GAMES, ["--source", source, "--games", str(games), *more]


PREFER = ("--bots", "prefer")
OLDNEW = {
    "oldnew-legal": {
        "sweepSpecies": _sit("sweepSpecies", 3312), "sweepAbilities": _sit("sweepAbilities", 2280),
        "sweepItems": _sit("sweepItems", 1068), "sweepMoves": _sit("sweepMoves", 1560),
        "hpreads": _sit("hpreads", 6000), "damagestep": _sit("damagestep", 6000), "modifiers": _sit("modifiers", 4000),
        "mirror": _sit("mirror", 4000), "speed": _sit("speed", 4000)},
    "oldnew-diff": {
        **{f"damage-{i}": (SPEED, ["--part", "damage", "--n", "10000", "--guesses", "1000"]) for i in range(4)},
        **{f"speed-{i}": (SPEED, ["--part", "speed", "--n", "10000", "--guesses", "1000"]) for i in range(2)}},
    "oldnew-games": {
        "gen-0": _play("gen", 300), "gen-1": _play("gen", 300), "gen-nick": _play("gen", 150, "--names", "nick"),
        "gen-strip": _play("gen", 100, "--names", "strip"), "illusion-0": _play("illusion", 200),
        "illusion-1": _play("illusion", 200), "illusion-nick": _play("illusion", 100, "--names", "nick"),
        "stress-0": _play("stress", 200, *PREFER), "stress-1": _play("stress", 200, *PREFER),
        "stress-nick": _play("stress", 50, *PREFER, "--names", "nick"), "phase3": _play("phase3", 100),
        "norow": _play("norow", 100)},
    # planted error 14: the base damage's division by 50 rounds up; kept, skip: speed_games.js
    "oldnew-control": {
        "calc-clean": _sit("damagestep", 100, "--plant", "0"), "calc-planted": _sit("damagestep", 100, "--plant", "14"),
        "games-clean": _play("gen", 20), "games-buckets": _play("gen", 20, "--plant", "kept"),
        "games-order": _play("gen", 20, "--plant", "skip")},
}
SAME = "engine/src/harness/showdown_same.js"
SAMES = {
    "showdown-games": {
        **{f"v1-{i}": (SAME, ["--source", "v1", "--games", "500", "--teams", "5000"]) for i in range(2)},
        **{f"legal-{i}": (SAME, ["--source", "legal", "--games", "500", "--teams", "5000"]) for i in range(2)}},
    "showdown-control": {"v1": (SAME, ["--source", "v1", "--games", "200", "--plant", "1"]),
                         "legal": (SAME, ["--source", "legal", "--games", "200", "--plant", "1"])},
}
FINAL_CONFIG, FINAL_HASH = "config/final-run-config.json", "config/final-run-config.hash.json"
# path -> how many times the calculator's build hash stands in it
LIVE_PINS = {
    "config/final-run-config.json": 1,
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


def old_side(basis: str, addon) -> dict:
    """The build this one replaces, ready to run: its tree exported from git into .cache (made new every time) and its add-on
    beside it, which the harnesses load. {"tree", "addon"}"""
    a = focused.APPROVED[basis]
    if not addon or not Path(addon).is_file():
        raise Refused("the old build's add-on for this machine is needed: --old-addon FILE or VESPASIAN_OLD_ADDON")
    tree = ROOT / ".cache" / "speed-recheck" / f"old-{a['old_commit'][:7]}"
    if tree.exists():
        shutil.rmtree(tree)
    tree.mkdir(parents=True)
    with tempfile.TemporaryFile() as f:
        if subprocess.run(["git", "archive", a["old_commit"]], cwd=ROOT, stdout=f).returncode != 0:
            raise Refused(f"commit {a['old_commit']} is not in this repository")
        f.seek(0)
        with tarfile.open(fileobj=f) as t:
            t.extractall(tree, filter="data")
    (tree / "node_modules").symlink_to((ROOT / "node_modules").resolve())
    here = tree / "calc" / "target" / "release" / "vespasian_calc.node"
    here.parent.mkdir(parents=True)
    shutil.copyfile(addon, here)
    p = subprocess.run(["node", "-e", "process.stdout.write(require(process.argv[1]).buildHash())", str(here)],
                       capture_output=True, text=True)
    if p.stdout != a["from_build"]:
        raise Refused(f"{addon} is not an add-on of build {a['from_build']}: {p.stdout or p.stderr[-300:]}")
    return {"tree": tree, "addon": here}


def old_checkout(basis: str, tree) -> dict:
    """The project before a Showdown update, with the old Showdown installed -> {"tree", "addon", "same_build"}"""
    a = focused.APPROVED[basis]
    if not tree or not Path(tree).is_dir():
        raise Refused("a checkout from before the update is needed: --old-tree DIR or VESPASIAN_OLD_TREE")
    tree = Path(tree).resolve()
    git = ["git", "-C", str(tree)]
    head = subprocess.run([*git, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    changed = subprocess.run([*git, "status", "--porcelain", "--untracked-files=no"], capture_output=True, text=True).stdout.strip()
    if head != a["old_commit"] or changed:
        raise Refused(f"{tree} is at {head or 'no commit'}{' with changes' if changed else ''}, not at {a['old_commit']}")
    js = "process.stdout.write(require('./engine/src/format').installedShowdownCommit() + ' ' + require('./engine/src/calc/binding').load({mode: 'verify'}).buildHash())"
    p = subprocess.run(["node", "-e", js], cwd=tree, capture_output=True, text=True)
    if p.stdout.split() != [a["from_showdown"], a["from_build"]]:
        raise Refused(f"{tree} has Showdown and calculator {p.stdout or p.stderr[-300:]}, not {a['from_showdown']} {a['from_build']}")
    return {"tree": tree, "addon": tree / "calc" / "target" / "release" / "vespasian_calc.node", "same_build": True}


def _one_part(name: str, script: str, args: list, seed: int | None, old: dict) -> dict:
    where = old["tree"] if script in (SPEED_GAMES, SAME) else old["addon"]
    same = ["--same-build", "1"] if script == SPEED and old.get("same_build") else []
    argv = ["node", "--max-old-space-size=4096", script, "--old", str(where), *args, *same, *([] if seed is None else ["--seed", str(seed)])]
    p = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True)
    if p.returncode != 0 or not p.stdout.strip():
        raise RuntimeError(f"part {name}: no result (exit {p.returncode}): {p.stderr[-2000:]}")
    r = {"name": name, **json.loads(p.stdout)}
    if "--plant" in args and script == SPEED:
        r["plant_build"] = True  # the planted-errors add-on
    return r


def _oldnew(cid: str, bh: str, seed: int, old: dict, basis: str, jobs: int) -> dict:
    with ThreadPoolExecutor(jobs) as ex:
        futures = [ex.submit(_one_part, n, script, args, seedlib.derive(seed, n), old) for n, (script, args) in {**OLDNEW, **SAMES}[cid].items()]
        parts = [f.result() for f in futures]
    out = {"check": cid, "build": bh, "old_build": focused.APPROVED[basis]["from_build"],
           "old_commit": focused.APPROVED[basis]["old_commit"], "seed": seed, "jobs": jobs, "parts": parts}
    if cid == "oldnew-legal":
        out["legal"] = _one_part("legal", SPEED, ["--part", "legal"], None, old)["legal"]
    return out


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


def _fast_tests(bh: str, left_out: tuple = ()) -> dict:
    """The 3.8 tests load the bot's calculator in production mode, so they can only pass once the manifest holds this
    build; they are left out here as in Phase 3's formal call (phase3.BOT_TEST_PATTERN), named, and run after it."""
    files = sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "engine" / "test").glob("calc_*.test.js"))
    with tempfile.TemporaryDirectory(dir=ROOT / ".cache") as td:
        xml = Path(td) / "pytest.xml"
        suites = [
            _suite("node", ["node", "--test", "--test-concurrency=5", "--test-reporter=tap", f"--test-skip-pattern={p3.BOT_TEST_PATTERN}", *files], read_tap),
            _suite("cargo", ["cargo", "test", "--manifest-path", "calc/Cargo.toml", "--release", "--locked", "--offline"], read_cargo),
            _suite("pytest", [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", f"--junitxml={xml}", *(x for t in left_out for x in ("--deselect", t)), "tests/phase3"],
                   lambda out: read_junit(xml)),
        ]
    return {"check": "calc-fast-tests", "build": bh, "build_after": current_build(), "suites": suites,
            **({"left_out": list(left_out)} if left_out else {}),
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
             root: Path = ROOT, basis: str = focused.BASIS) -> None:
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
        why = focused.class_problem(focused.attempt_row(a, Path(directory), basis, root), c)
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
    seeds = {c: seedlib.derive(run_seed, f"focused:{c}") for c in ids if c in GAMES or c in OLDNEW or c in SAMES}
    reused = {run_seed, *seeds.values()} & used_seeds(directory)
    if reused:
        raise Refused(f"seeds used before: {sorted(reused)}")
    if seeds:
        seedlib.SeedRegister(p3.REGISTER).add(run_seed, "phase3_focused run", derived=seeds)
    return seeds


def write_record(bh: str, basis: str = focused.BASIS, directory: Path = DIR) -> dict:
    with _locked(directory):
        rec = focused.make_record(directory, bh, basis, ROOT)
        _put(directory / "record.json", rec)
    return rec


def run(only=None, basis: str = focused.BASIS, directory: Path = DIR, old_addon=None, jobs: int = 2, old_tree=None) -> dict:
    ids = [c for c in focused.APPROVED[basis]["checks"] if c != "4.20"]
    if only and set(only) - set(ids):
        raise Refused(f"not a check of this command: {sorted(set(only) - set(ids))} (4.20: verify phase-4, then take-4.20)")
    todo = [c for c in ids if not only or c in only]
    bh = current_build()
    if bh != focused.APPROVED[basis]["to_build"]:
        raise Refused(f"this tree's calculator is build {bh}; {basis!r} is about build {focused.APPROVED[basis]['to_build']}")
    old = None
    if set(todo) & {*OLDNEW, *SAMES}:
        old = old_checkout(basis, old_tree) if "from_showdown" in focused.APPROVED[basis] else old_side(basis, old_addon)
    rs = seedlib.fresh_run_seed()
    seeds = claim_seeds(directory, rs, todo)
    for cid in todo:
        a, t0 = enter(directory, cid, bh, seeds.get(cid)), time.monotonic()
        try:
            ev = (_games(cid, seeds[cid]) if cid in GAMES else _oldnew(cid, bh, seeds[cid], old, basis, jobs) if cid in OLDNEW or cid in SAMES
                  else _fast_tests(bh, focused.APPROVED[basis].get("left_out", ())) if cid == "calc-fast-tests" else _review(bh))
            ev["run"] = {"run_seed": rs, "seconds": round(time.monotonic() - t0, 1)}
            if current_build() != bh:
                raise RuntimeError("the calculator changed while it ran")
        except Exception as e:  # noqa: BLE001  an attempt that broke is kept as one; Ctrl-C leaves it "started" (interrupted)
            finish(directory, a, None, f"{type(e).__name__}: {e}"[:2000])
        else:
            finish(directory, a, ev)
        row = write_record(bh, basis, directory)["checks"][cid]
        print(f"{cid:24} {row['status']} ({time.monotonic() - t0:.0f} s)" + (f": {row['reason']}" if row["reason"] else ""), flush=True)
    return write_record(bh, basis, directory)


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


def write_manifest(basis: str = focused.BASIS, directory: Path = DIR) -> dict:
    bh = current_build()
    commit = focused.APPROVED[basis]["reviewed_commit"]
    if commit:
        # the calculator's sources, the check scripts, the marks and the reference are byte for byte the reviewed commit's
        files = [*(p.relative_to(ROOT).as_posix() for p in hashed_files(ROOT)), *focused.reviewed_files(basis)]
        p = subprocess.run(["git", "diff", "--quiet", commit, "--", *files], cwd=ROOT, capture_output=True, text=True)
        if p.returncode != 0:
            raise Refused(f"the calculator's sources or the check's scripts are not those of the reviewed commit {commit} {p.stderr.strip()}")
    if not p3.showdown_matches_port_list()[0]:
        raise Refused("the installed Showdown does not match the port list calc/data/sources.json")
    try:
        return focused.write_focused_manifest(p3.MANIFEST, directory / "record.json", bh, json.loads(p3.SOURCES.read_text()), ROOT)
    except ManifestRefused as e:
        raise Refused(f"manifest not written: {e}") from None


def _manifest_of(basis: str) -> dict:
    """The current manifest, refused unless it was written from this re-check."""
    m = json.loads(p3.MANIFEST.read_text())
    if (m.get("focused_recheck") or {}).get("basis") != basis:
        raise Refused(f"calc/manifest.json was not written from {basis!r} yet")
    return m


def bot_tests(basis: str = focused.BASIS, directory: Path = DIR) -> dict:
    """The fast tests of check 3.8, which load the bot's calculator in production mode: run once the manifest names this build."""
    bh = current_build()
    if _manifest_of(basis)["build_hash"] != bh:
        raise Refused(f"calc/manifest.json was not written for build {bh} yet")
    r = {"build_hash": bh, "finished": p3._now(), **p3.run_bot_tests()}
    _put(directory / "bot-tests.json", r)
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


def update_config_hash(root, before: str) -> dict:
    """config/final-run-config.hash.json for the configuration as it is now (ops/launch.py's own hash; the locks, the note and
    `final` kept). before: the hash the file must still hold."""
    from vespasian.ops import launch

    root = Path(root)
    p = root / FINAL_HASH
    old = json.loads(p.read_text())
    if old["config_hash"] != before:
        raise Refused(f"{FINAL_HASH} holds {old['config_hash']}, not {before}")
    new = {**old, "config_hash": launch.wrapper_hash(json.loads((root / FINAL_CONFIG).read_text()), root)}
    p.write_text(json.dumps(new, indent=1, sort_keys=True) + "\n")
    return {"from": before, "to": new["config_hash"]}


def move_pins(root, old: str, new: str, write: bool) -> dict:
    """The pins and the configuration's hash, both or neither: made on a copy first. Refused when the configuration or a lock
    file is not what the present hash was made with: then more than the calculator's build changed."""
    from vespasian.ops import launch, runcfg

    with tempfile.TemporaryDirectory() as td:
        for rel in {*LIVE_PINS, FINAL_CONFIG, FINAL_HASH, *runcfg.LOCK_FILES}:
            (Path(td) / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(Path(root) / rel, Path(td) / rel)
        h = json.loads((Path(td) / FINAL_HASH).read_text())
        now = launch.wrapper_hash(json.loads((Path(td) / FINAL_CONFIG).read_text()), Path(td))
        if h["config_hash"] != now or h["locks"] != runcfg.lock_hashes(td):
            raise Refused(f"{FINAL_HASH} says {h['config_hash']}, the configuration and the lock files give {now}: nothing changed")
        pins = update_pins(td, old, new, write=True)
        config = update_config_hash(td, now)
        if write:
            for rel in [*LIVE_PINS, FINAL_HASH]:
                shutil.copyfile(Path(td) / rel, Path(root) / rel)
    return {"pins": pins, "config_hash": config}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m vespasian.verify.phase3_focused")
    ap.add_argument("--basis", choices=sorted(BASES), required=True)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--only", default=None)
    r.add_argument("--old-addon", default=os.environ.get("VESPASIAN_OLD_ADDON"))
    r.add_argument("--old-tree", default=os.environ.get("VESPASIAN_OLD_TREE"))
    r.add_argument("--jobs", type=int, default=2)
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
    basis, directory = BASES[a.basis]
    try:
        if a.cmd in ("run", "record", "take-4.20", "classify"):
            if a.cmd == "take-4.20":
                print(json.dumps(take_420(directory, Path(a.source))))
            if a.cmd == "classify":
                classify(directory, a.check, a.n, a.cls, a.reason, a.reviewer, a.test_fault, basis=basis)
            if a.cmd == "run":
                rec = run(a.only.split(",") if a.only else None, basis, directory, a.old_addon, a.jobs, a.old_tree)
            else:
                rec = write_record(current_build(), basis, directory)
            left = {c: x["status"] for c, x in rec["checks"].items() if x["status"] != "pass"}
            print(json.dumps({"build_hash": rec["build_hash"], "not_passed": left}, indent=1))
            return 1 if left else 0
        if a.cmd == "write-manifest":
            print(json.dumps(write_manifest(basis, directory), indent=1))
            return 0
        if a.cmd == "bot-tests":
            r = bot_tests(basis, directory)
            print(json.dumps({k: r.get(k) for k in ("build_hash", "ok", "pass", "fail", "failed")}, indent=1))
            return 0 if r["ok"] else 1
        m = _manifest_of(basis)
        require_bot_tests(directory, m["build_hash"])
        got = move_pins(ROOT, m["focused_recheck"]["previous_build"], m["build_hash"], a.write)
        print(json.dumps({"written": a.write, "new_build": m["build_hash"], **got}, indent=1))
        return 0
    except Refused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
