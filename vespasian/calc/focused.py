"""The manifest from a focused re-check: the narrow second route beside vespasian/calc/manifest.py's full and combined
ones, which it leaves as they are.

The user approved one step (decisions.md 2026-12-22, "Re-check after the Electro Shot fix: focused only" and "Four
approvals after the overnight run"): the calculator build with the Electro Shot fix and the two-turn-move fix replaces
Phase 3's formal build on a focused re-check, with no Phase 3 re-run. APPROVED fixes that decision in code: the build it
replaces, the one reviewed build it may write (reviewed_commit, to_build), and every check that must have passed on
exactly that build. The marks are the judges below and engine/src/harness/focused_marks.json. A record can only point at
evidence: it cannot shorten the list, set a mark or leave an attempt out. Once written, the manifest holds the new build,
so the approval is used up.

A second entry, SPEED_BASIS (2026-12-24): the faster calculator in place of the build above. It adds four checks of the new
build against the old one (oldnew-*, marks in engine/src/harness/speed_marks.json) to the same nine. The user has not said
yes: its reviewed_commit is None, so nothing can be written from it.

A third entry, SHOWDOWN_BASIS (2026-12-26): the build stays, Showdown moves from from_showdown to to_showdown. The nine checks
run again on the new Showdown, and showdown-games plays the same games on both commits. Its old side is a whole checkout with
the old Showdown installed.

A fourth entry, V3_BASIS (2026-12-30): V3's calculator, which shares work between guesses, in place of the build SPEED_BASIS
approved. The same thirteen checks as SPEED_BASIS.

A fifth entry, V3_LESS_BASIS (2026-12-31): the same calculator doing less work, in place of the build V3_BASIS approved. The same
thirteen checks. The user has not said yes: its reviewed_commit is None, so nothing can be written from it.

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
from vespasian.calc.seeds import derive

FORMAT = "vespasian-focused-recheck/2"
BASIS = "focused re-check, user decision 2026-12-22"
SPEED_BASIS = "speed re-check, user decision 2026-12-24"
SHOWDOWN_BASIS = "the same build on another Showdown commit, user decision 2026-12-26"
V3_BASIS = "V3's calculator, user decision 2026-12-31"
V3_LESS_BASIS = "V3's calculator with less work, waiting for the user's approval"
EACH_MOVE = 300
APPROVED = {
    BASIS: {
        "from_build": "0b970865ed1f662362bca15063f6ad9be261ffa5317145e17bbf8c70477e3f52",
        # the change the approval is for: the commit the independent reviewer confirmed and the calculator source hash
        # (vespasian/calc/buildhash.py) of its tree. While None, nothing can be written.
        "reviewed_commit": "9a60ccf09907e1d5c26447af66715ae9dd9b00cd",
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

_M = json.loads((Path(__file__).resolve().parents[2] / "engine/src/harness/speed_marks.json").read_text())
SPEED_MARKS = _M
# showdown-games: games and teams over all its parts, at least a fifth of the games from each source
SAME_GAMES, SAME_TEAMS = 2000, 20_000
APPROVED[SPEED_BASIS] = {
    "from_build": APPROVED[BASIS]["to_build"],
    # the code the old build came with, V1's (exported by git for oldnew-games)
    "old_commit": "b08c1b7f8ce4e2b388d74d764076568b9f9871c1",
    # the commit the independent reviewer read; the user approved the build on 2026-12-24
    "reviewed_commit": "815fab76bcbf7ed73c62ae82aa07069e605f8988",
    "to_build": "609b198a74e328dd91d948d1ede1abbbe6de717f5298441efb25770a1a0bc0c1",
    "checks": {
        "oldnew-legal": f"Old against new, call by call: every species, ability, item and move legal in Reg M-D, at least {_M['minLegalCalls']:,} calls, all equal",
        "oldnew-diff": f"Old against new on generated situations: {_M['minGenerated']['damage']:,} damage, {_M['minGenerated']['speed']:,} speed, all equal",
        "oldnew-games": f"The old tree's narrowing and calculator against the new one's after every action: {_M['minGames']:,} games, all equal",
        "oldnew-control": "The same comparisons catch a planted calculator error and two planted narrowing errors",
        **APPROVED[BASIS]["checks"],
    },
    "reviewed_files": (*REVIEWED_FILES, "engine/src/harness/speed_marks.json", "engine/src/harness/speed_shadow.js",
                       "engine/src/harness/speed_legal.js", "engine/src/harness/speed_situations.js",
                       "engine/src/harness/speed_recheck.js", "engine/src/harness/speed_games.js",
                       "engine/src/harness/bot_calc.js", "engine/src/calc", "engine/src/bot"),
    "notes": (*NOTES,
              "The oldnew-* checks compare two builds: an error both share is not seen by them. Showdown itself is the measure in "
              "oldnew-diff's generated situations, the six game checks and 4.20.",
              "narrow_order, the move-order walk in one call, exists only in the new build: oldnew-games compares its answers with "
              "the old tree's JavaScript walk."),
}

APPROVED[SHOWDOWN_BASIS] = {
    "from_build": APPROVED[SPEED_BASIS]["to_build"],
    "to_build": APPROVED[SPEED_BASIS]["to_build"],
    "from_showdown": "24c80eefdadc02bbcac1d3a3e69c9f89dad244f7",
    "to_showdown": "54ec6f0868122a11932f820f89494ad6acb0f733",
    # this project before the update, for the checks that play old against new
    "old_commit": "172cb6f6b3d14ee4682293568eb702002d275280",
    "reviewed_commit": "6977f452aba1ae33ec6285395234f96ea61dc64f",
    "checks": {
        "showdown-games": f"The same games on both Showdown commits: {SAME_GAMES:,} games, every event, request and HP equal; {SAME_TEAMS:,} teams, the same verdict",
        "showdown-control": "The same comparison catches one changed move (Earthquake with 5 more power)",
        "oldnew-games": f"State input, facts and narrowing on both Showdown commits after every action: {_M['minGames']:,} games, all equal",
        "oldnew-diff": f"The calculator against the new Showdown on generated situations: {_M['minGenerated']['damage']:,} damage, {_M['minGenerated']['speed']:,} speed, all equal",
        **APPROVED[BASIS]["checks"],
        "calc-fast-tests": APPROVED[BASIS]["checks"]["calc-fast-tests"] + " Left out, by name: the two tests of where this machine's Rust came from",
    },
    # they judge the machine (the Mac's Homebrew), not the calculator, which this step doesn't change; no cloud machine can pass them
    "left_out": ("tests/phase3/test_hygiene.py::test_rust_comes_from_homebrew_on_the_path_and_is_the_recorded_version",
                 "tests/phase3/test_hygiene.py::test_the_project_has_no_forbidden_rust_commands_or_toolchain_files"),
    "reviewed_files": (*APPROVED[SPEED_BASIS]["reviewed_files"], "engine/src/harness/showdown_same.js", "engine/src/harness/legal_teams.js",
                       "engine/tools/showdown_rules.js", "data/showdown-rules.json", "pnpm-lock.yaml"),
    "notes": (*NOTES, "The calculator is the same build before and after. What is checked is that the new Showdown still gives its answers."),
}

APPROVED[V3_BASIS] = {
    "from_build": APPROVED[SPEED_BASIS]["to_build"],
    "to_build": "c945519410ae7a40c7a7ef6281fc82085432f7ec3e5ca21125b1eff1e8c91f47",
    # main as it was with the build it replaces (exported by git for oldnew-games)
    "old_commit": "607b31fb31b188200f1a07c957731a3512100f14",
    "reviewed_commit": "5075a34939d1127d53791003aad06d91563c1467",
    "checks": {**APPROVED[SPEED_BASIS]["checks"], "calc-fast-tests": APPROVED[SHOWDOWN_BASIS]["checks"]["calc-fast-tests"]},
    "left_out": APPROVED[SHOWDOWN_BASIS]["left_out"],
    "reviewed_files": APPROVED[SPEED_BASIS]["reviewed_files"],
    "notes": (*NOTES, APPROVED[SPEED_BASIS]["notes"][-2]),
}

APPROVED[V3_LESS_BASIS] = {
    **APPROVED[V3_BASIS],
    "from_build": APPROVED[V3_BASIS]["to_build"],
    "to_build": "345271cadc769b6c6cacb7ccf242ddc93356170838c503408125f61ac5ec8e88",
    "old_commit": "63b9b14f1b64f8d7c239b5e07611553596b259e7",
    "reviewed_commit": None,
}


def reviewed_files(basis: str) -> tuple:
    return tuple(APPROVED[basis].get("reviewed_files", REVIEWED_FILES))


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


def _fast(ev: dict, bh: str, root: Path, left_out: tuple = ()) -> str | None:
    if sorted(ev.get("left_out") or []) != sorted(left_out):
        return f"it left out {ev.get('left_out') or 'no tests'}, the approval names {list(left_out) or 'none'}"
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


# ---- the speed re-check: evidence {"check", "build", "old_build", "seed", "parts": [one harness's result with its "name"]}
def _parts(ev: dict, bh: str, basis: str, planted: bool = False) -> str | None:
    """What every part must show: the two builds, a seed made from the check's own, one part per name."""
    if ev["build"] != bh or ev["old_build"] != APPROVED[basis]["from_build"]:
        return f"it compared build {ev['build']} with {ev['old_build']}"
    names = [p["name"] for p in ev["parts"]]
    if not names or len(set(names)) != len(names):
        return "no parts, or two under one name"
    for p in ev["parts"]:
        if p["seed"] != derive(ev["seed"], p["name"]):
            return f"part {p['name']} ran with seed {p['seed']}, not one made from the check's"
        want = planted_hash(bh) if p.get("plant_build") else bh
        if p["newBuild"] != want or p["oldBuild"] != ev["old_build"]:
            return f"part {p['name']} compared build {p['newBuild']} with {p['oldBuild']}"
        if not planted and (p["plant"] is not None or p.get("plant_build")):
            return f"part {p['name']} ran with a planted error"
    return None


def _calls(parts: list, legal: bool = False) -> str | None:
    """Every compared call was equal, and nothing was left out but what the marks file names."""
    for p in parts:
        if p["mismatches"] != 0 or any(x["mismatches"] for x in p["per"].values()):
            return f"part {p['name']}: {p['mismatches']} calls with another answer"
        if p["compared"] < 1 or p["compared"] != sum(x["calls"] for x in p["per"].values()):
            return f"part {p['name']}: {p['compared']} calls do not add up"
        odd = (set(p["onlyNew"]) - set(_M["onlyNewAllowed"])) | (set(p["notCompared"]) - set(_M["notComparedAllowed"]))
        if odd:
            return f"part {p['name']}: not compared, and not named in the marks: {sorted(odd)}"
        if legal:
            odd = set(p["counts"]["jsErrors"]) - set(_M["errorsAllowed"])
            if odd:
                return f"part {p['name']}: calls ended in an error the marks do not name: {sorted(odd)[:3]}"
    return None


def _oldnew(basis: str, check: str):
    def legal(ev):
        bad = _calls(ev["parts"], legal=True)
        if bad:
            return bad
        n = sum(p["compared"] for p in ev["parts"])
        if n < _M["minLegalCalls"]:
            return f"{n} calls, {_M['minLegalCalls']} needed"
        for kind, want in _M["legal"].items():
            all_ = set(ev["legal"][kind])
            if len(all_) != want:
                return f"{len(all_)} legal {kind}, {want} expected"
            missing = all_ - {x for p in ev["parts"] for x in p["reached"][kind]}
            if missing:
                return f"{len(missing)} legal {kind} not reached by a compared call: {sorted(missing)[:10]}"
        return None

    def diff(ev):
        bad = _calls(ev["parts"])
        if bad:
            return bad
        for kind, want in _M["minGenerated"].items():
            mine = [p for p in ev["parts"] if p["part"] == kind]
            n = sum(p["showdown"]["n"] for p in mine)
            if n < want:
                return f"{n} {kind} situations, {want} needed"
            for p in mine:
                w = p["showdown"]
                if w["passed"] is not True or w["mismatches"] != 0 or w["errors"] != 0:
                    return f"part {p['name']}: against Showdown {w['mismatches']} differ, {w['errors']} errors"
        return None

    def games(ev):
        if ev["old_commit"] != APPROVED[basis]["old_commit"]:
            return f"the old tree was {ev['old_commit']}"
        for p in ev["parts"]:
            if p["passed"] is not True or p["diff"] is not None or p["totals"]["games"] != p["games"]:
                return f"part {p['name']}: a difference: {json.dumps([p['where'], p['diff']])[:300]}"
        by = {}
        for p in ev["parts"]:
            by[p["source"]] = by.get(p["source"], 0) + p["totals"]["games"]
        if sum(by.values()) < _M["minGames"]:
            return f"{sum(by.values())} games, {_M['minGames']} needed"
        for source, want in _M["minGamesBySource"].items():
            if by.get(source, 0) < want:
                return f"{by.get(source, 0)} games of {source}, {want} needed"
        for key, want in (("actions", _M["minActions"]), ("observations", _M["minObservations"])):
            n = sum(p["totals"][key] for p in ev["parts"])
            if n < want:
                return f"{n} {key}, {want} needed"
        return None

    def control(ev):
        p = {x["name"].split(":")[0]: x for x in ev["parts"]}
        if set(p) != {"calc-clean", "calc-planted", "games-clean", "games-buckets", "games-order"}:
            return f"the parts are {sorted(p)}"
        bad = _calls([p["calc-clean"]])
        if bad or p["calc-clean"]["plant"] != 0 or p["games-clean"]["passed"] is not True or p["games-clean"]["plant"] is not None:
            return f"without the planted error the same comparison does not pass: {bad}"
        if not p["calc-planted"]["plant"] or p["calc-planted"]["mismatches"] < 1:
            return "the planted calculator error was not caught"
        for k, plant in (("games-buckets", "kept"), ("games-order", "skip")):
            if p[k]["plant"] != plant or p[k]["passed"] is not False or p[k]["diff"] is None:
                return f"the planted narrowing error {plant!r} was not caught"
        return None

    inner = {"oldnew-legal": legal, "oldnew-diff": diff, "oldnew-games": games, "oldnew-control": control}[check]

    def judge(ev: dict, bh: str, root: Path) -> str | None:
        if ev["check"] != check:
            return "the evidence is of another check"
        return _parts(ev, bh, basis, planted=check == "oldnew-control") or inner(ev)
    return judge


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


def _same(planted: bool):
    """showdown_same.js on the two commits: parts {"name", "seed", "source", "passed", "where", "totals", ...}"""
    def judge(ev: dict, bh: str, root: Path) -> str | None:
        a = APPROVED[SHOWDOWN_BASIS]
        if ev["check"] != ("showdown-control" if planted else "showdown-games") or ev["build"] != bh:
            return f"the evidence is of another check, or ran on build {ev['build']}"
        if ev["old_commit"] != a["old_commit"]:
            return f"the old checkout was {ev['old_commit']}"
        names = [p["name"] for p in ev["parts"]]
        if not names or len(set(names)) != len(names):
            return "no parts, or two under one name"
        for p in ev["parts"]:
            if p["seed"] != derive(ev["seed"], p["name"]):
                return f"part {p['name']} ran with seed {p['seed']}, not one made from the check's"
            if (p["oldShowdown"], p["newShowdown"]) != (a["from_showdown"], a["to_showdown"]):
                return f"part {p['name']} compared Showdown {p['newShowdown']} with {p['oldShowdown']}"
            if bool(p["plant"]) != planted:
                return f"part {p['name']}: plant {p['plant']}"
            if planted and (p["passed"] is not False or not p["where"]):
                return "the planted change was not caught"
            if not planted and (p["passed"] is not True or p["where"] is not None or p["totals"]["games"] != p["games"]):
                return f"part {p['name']}: a difference: {json.dumps(p['where'])[:300]}"
        if planted:
            return None
        games = {s: sum(p["totals"]["games"] for p in ev["parts"] if p["source"] == s) for s in ("v1", "legal")}
        teams = sum(p["totals"]["teams"] for p in ev["parts"])
        if sum(games.values()) < SAME_GAMES or min(games.values()) < SAME_GAMES // 5:
            return f"{games} games, {SAME_GAMES} needed"
        return None if teams >= SAME_TEAMS else f"{teams} teams, {SAME_TEAMS} needed"
    return judge


JUDGES[SHOWDOWN_BASIS] = {"showdown-games": _same(False), "showdown-control": _same(True),
                          **{c: _oldnew(SHOWDOWN_BASIS, c) for c in ("oldnew-games", "oldnew-diff")}, **JUDGES[BASIS],
                          "calc-fast-tests": lambda ev, bh, root: _fast(ev, bh, root, APPROVED[SHOWDOWN_BASIS]["left_out"])}
JUDGES[SPEED_BASIS] = {**{c: _oldnew(SPEED_BASIS, c) for c in ("oldnew-legal", "oldnew-diff", "oldnew-games", "oldnew-control")},
                       **JUDGES[BASIS]}
for _basis in (V3_BASIS, V3_LESS_BASIS):
    JUDGES[_basis] = {**{c: _oldnew(_basis, c) for c in ("oldnew-legal", "oldnew-diff", "oldnew-games", "oldnew-control")}, **JUDGES[BASIS],
                      "calc-fast-tests": lambda ev, bh, root: _fast(ev, bh, root, APPROVED[V3_BASIS]["left_out"])}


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
        if check.startswith("showdown-"):
            return check == "showdown-games" and any(p.get("where") for p in ev["parts"])
        if check.startswith("oldnew-"):
            return check != "oldnew-control" and any(p.get("mismatches") or p.get("diff") is not None or
                                                     (p.get("showdown") or {}).get("mismatches") for p in ev["parts"])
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
            "ledger_sha256": _sha(p.read_bytes()) if p.exists() else None, "checks": checks, "notes": list(approved.get("notes", NOTES))}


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
    if current_manifest.get("showdown_commit") != approved.get("from_showdown", current_manifest.get("showdown_commit")):
        return (f"the current manifest is of Showdown {current_manifest.get('showdown_commit')}; the approval covers one step, "
                f"from {approved['from_showdown']}")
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
