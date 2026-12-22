"""The manifest from a focused re-check (user decision 2026-12-22, decisions.md "Re-check after the Electro Shot fix:
focused only" and "Four approvals after the overnight run"), written before the code. The full and combined routes
(test_manifest.py, test_manifest_combined.py) are unchanged.

vespasian/calc/focused.py:
    APPROVED: {basis: {"from_build", "reviewed_commit", "to_build", "checks": {id: title}}}   what was approved, fixed in
        the code: a record cannot shorten the list, choose its marks, or approve another change
    make_record(directory, build_hash, basis, root) -> record    every check judged from its attempts and evidence files
    refusal(record, build_hash, current_manifest, root) -> str | None
    write_focused_manifest(path, record_path, build_hash, sources, root) -> dict   raises ManifestRefused, writes nothing
vespasian/verify/phase3_focused.py:
    enter / finish / classify: the ledger of attempts; claim_seeds: fresh seeds, registered; take_420: phase-4's result;
    read_tap / read_cargo / read_junit: the fast tests' counts; require_bot_tests: the 3.8 tests before the pins
    update_pins(root, old, new, write) -> {path: count}   the live pins of the calculator build; raises Refused, writes nothing
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

NEW, OTHER = "c" * 64, "d" * 64
COMMIT = "a" * 40
SOURCES = {"showdown_commit": "24c80eefdadc02bbcac1d3a3e69c9f89dad244f7", "files": {"data/items.ts": "b" * 64}}
DIR = "docs/verification/recheck"
ILLUSION = "a possibly disguised Pokemon (Illusion) on the opponent's side [C12]"


def sha(p) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


@pytest.fixture(autouse=True)
def reviewed(monkeypatch):
    """The approval as it stands once the review is done: for build NEW."""
    from vespasian.calc import focused

    monkeypatch.setitem(focused.APPROVED[focused.BASIS], "reviewed_commit", COMMIT)
    monkeypatch.setitem(focused.APPROVED[focused.BASIS], "to_build", NEW)


def _basis():
    from vespasian.calc import focused

    return focused.BASIS, focused.APPROVED[focused.BASIS]


def _group(hits, outside=0, moves=()):
    return {"hits": hits, "crits": 3, "outside": outside, "byMove": {m: hits // max(1, len(moves)) for m in moves},
            "notComputed": {ILLUSION: 1}}


def _evidence(root, build=NEW) -> dict:
    from vespasian.calc.buildhash import planted_hash

    quiet = {"truthRuledOut": 0, "errors": 0, "truthChecked": 6000}
    shot = {"check": "electroshot", "plant": 0, "build": build, "needed": 5000, "seed": 1, "games": 9, "passed": True,
            "fired": _group(5000), "charged": _group(40), "narrowing": quiet}
    legal = {"check": "charged", "arm": "legal", "plant": 0, "build": build, "needed": 5000, "seed": 2, "games": 9,
             "passed": True, "boosted": _group(5000, moves=("fly", "dig", "phantomforce")), "other": _group(900), "narrowing": quiet}
    given = {**legal, "arm": "given", "needed": 2000, "boosted": _group(2000, moves=("dive", "bounce"))}
    planted = planted_hash(build)
    out = {
        "electroshot": shot,
        "electroshot-control": {**shot, "plant": 824, "build": planted, "passed": False, "fired": _group(300, outside=290)},
        "charged-legal": legal,
        "charged-legal-control": {**legal, "plant": 829, "build": planted, "passed": False, "boosted": _group(300, outside=280)},
        "charged-given": given,
        "charged-given-control": {**given, "plant": 829, "build": planted, "passed": False, "boosted": _group(300, outside=280)},
        "calc-fast-tests": {"check": "calc-fast-tests", "build": build, "build_after": build, "suites": [
            {"name": n, "command": n, "returncode": 0, "pass": 10, "fail": 0, "skipped": 0, "skipped_names": []}
            for n in ("node", "cargo", "pytest")]},
        "3.1c": {"check": "3.1c", "build": build, "reviewProblems": [], "notAffectingNoReason": [], "rows": 400,
                 "files": {f: sha(root / f) for f in ("calc/data/handler-table.json", "calc/data/handler-review.json")}},
        "4.20": {"check": "4.20", "attempt_status": "pass", "row": {"formal": True, "status": "pass", "run_seed": 0, "measured": {
            "build_hash": build, "games": 2000, "observations": 90000, "truthRuledOut": 0, "unusualNotContained": 0, "errors": 0}}},
    }
    return json.loads(json.dumps(out))  # no part shared between two checks


def _enter(d, check, evidence, seed, **more):
    """One finished attempt, its evidence made with the ledger's seed."""
    from vespasian.verify import phase3_focused as pf

    if check == "4.20":
        if evidence["row"]:
            evidence["row"]["run_seed"] = seed
    elif check in ("3.1c", "calc-fast-tests"):
        seed = None
    else:
        evidence["seed"] = seed
    pf.finish(d, pf.enter(d, check, NEW, seed, **more), evidence)


def _record(tmp_path) -> dict:
    from vespasian.calc import focused

    rec = focused.make_record(tmp_path / DIR, NEW, focused.BASIS, tmp_path)
    (tmp_path / DIR / "record.json").write_text(json.dumps(rec))
    return rec


def _setup(tmp_path, change=None):
    """A project root with one attempt of every check, the record made from them and the current manifest."""
    d = tmp_path / DIR
    d.mkdir(parents=True)
    data = tmp_path / "calc" / "data"
    data.mkdir(parents=True)
    (data / "handler-table.json").write_text("table")
    (data / "handler-review.json").write_text("review")
    ev = _evidence(tmp_path)
    if change:
        change(ev)
    for i, (k, v) in enumerate(ev.items()):
        _enter(d, k, v, 1000 + i)
    man = tmp_path / "calc" / "manifest.json"
    man.write_text(json.dumps({"build_hash": _basis()[1]["from_build"], "verify_run_seed": 7, **SOURCES}))
    return man, d / "record.json", _record(tmp_path)


def _write(tmp_path, man, rec_path, build=NEW):
    from vespasian.calc import focused

    return focused.write_focused_manifest(man, rec_path, build, SOURCES, tmp_path)


def _refused(tmp_path, man, rec_path, words, build=NEW):
    from vespasian.calc.manifest import ManifestRefused

    before = man.read_bytes() if man.exists() else None
    with pytest.raises(ManifestRefused, match=words):
        _write(tmp_path, man, rec_path, build)
    assert (man.read_bytes() if man.exists() else None) == before


def test_what_the_user_approved_is_fixed_in_the_code(tmp_path):
    basis, approved = _basis()
    assert basis == "focused re-check, user decision 2026-12-22"
    assert approved["from_build"] == "0b970865ed1f662362bca15063f6ad9be261ffa5317145e17bbf8c70477e3f52"
    # real battles, the fast tests and 4.20 again (decisions.md), the controls, and the handler review
    assert set(approved["checks"]) == {"electroshot", "electroshot-control", "charged-legal", "charged-legal-control",
                                       "charged-given", "charged-given-control", "calc-fast-tests", "3.1c", "4.20"}


def test_the_marks_file_is_what_was_agreed():
    from vespasian.calc import focused

    m = focused.MARKS
    assert m["minTruthChecked"] == {"electroshot": 5000, "charged-legal": 1000, "charged-given": 1000}
    assert set(m["notComputedAllowed"]) == {ILLUSION} and m["maxNotComputedShare"] == 0.05
    assert all(len(r) > 20 for r in [*m["notComputedAllowed"].values(), *m["skippedAllowed"].values()])


def test_a_clean_record_writes_the_manifest_with_its_basis_and_evidence(tmp_path):
    man, rec_path, rec = _setup(tmp_path)
    assert {c["status"] for c in rec["checks"].values()} == {"pass"}
    m = _write(tmp_path, man, rec_path)
    assert json.loads(man.read_text()) == m
    basis, approved = _basis()
    assert m["build_hash"] == NEW and m["files"] == SOURCES["files"] and m["showdown_commit"] == SOURCES["showdown_commit"]
    # no full formal run was made on this build: its seed is not claimed
    assert m["verify_run_seed"] is None
    f = m["focused_recheck"]
    assert f["basis"] == basis and f["previous_build"] == approved["from_build"] and f["previous_verify_run_seed"] == 7
    assert f["reviewed"] == {"commit": COMMIT, "calc_source_hash": NEW}
    assert f["record"] == {"path": f"{DIR}/record.json", "sha256": sha(rec_path)}
    assert {e["check"] for e in f["evidence"]} == set(approved["checks"]) and f["earlier_attempts"] == []
    for e in f["evidence"]:
        assert e["sha256"] == sha(tmp_path / e["path"])
    assert "generator" in json.loads(rec_path.read_text())["notes"][0]


def _set(*path, value):
    def f(ev):
        x = ev
        for k in path[:-1]:
            x = x[k]
        x[path[-1]] = value
    return f


M420 = ("4.20", "row", "measured")


@pytest.mark.parametrize("check,change", [
    ("electroshot", _set("electroshot", "fired", "outside", value=1)),
    ("electroshot", _set("electroshot", "fired", "hits", value=4999)),
    ("electroshot", _set("electroshot", "charged", "outside", value=1)),
    ("electroshot", _set("electroshot", "narrowing", "truthRuledOut", value=1)),
    ("electroshot", _set("electroshot", "narrowing", "errors", value=1)),
    ("electroshot", _set("electroshot", "narrowing", "truthChecked", value=4999)),
    ("electroshot", _set("electroshot", "charged", "notComputed", value={"another cause": 1})),
    ("electroshot", _set("electroshot", "fired", "notComputed", value={ILLUSION: 300})),
    ("electroshot", _set("electroshot", "passed", value=False)),
    ("electroshot", _set("electroshot", "build", value=OTHER)),
    ("electroshot", _set("electroshot", "plant", value=824)),
    ("electroshot-control", _set("electroshot-control", "fired", "outside", value=0)),
    ("electroshot-control", _set("electroshot-control", "build", value=NEW)),
    ("electroshot-control", _set("electroshot-control", "plant", value=829)),
    ("charged-legal", _set("charged-legal", "boosted", "outside", value=1)),
    ("charged-legal", _set("charged-legal", "other", "outside", value=1)),
    ("charged-legal", _set("charged-legal", "boosted", "byMove", "phantomforce", value=0)),
    ("charged-legal", _set("charged-legal", "boosted", "notComputed", value={"another cause": 1})),
    ("charged-legal", _set("charged-legal", "arm", value="given")),
    ("charged-given", _set("charged-given", "boosted", "hits", value=1999)),
    ("charged-given", _set("charged-given", "narrowing", "truthChecked", value=999)),
    ("charged-given-control", _set("charged-given-control", "boosted", "outside", value=0)),
    ("calc-fast-tests", _set("calc-fast-tests", "suites", 0, "fail", value=1)),
    ("calc-fast-tests", _set("calc-fast-tests", "suites", 1, "returncode", value=101)),
    ("calc-fast-tests", _set("calc-fast-tests", "suites", 2, "pass", value=0)),
    ("calc-fast-tests", _set("calc-fast-tests", "suites", 0, "skipped", value=1)),
    ("calc-fast-tests", lambda ev: ev["calc-fast-tests"]["suites"][0].update(skipped=1, skipped_names=["a test"])),
    ("calc-fast-tests", _set("calc-fast-tests", "build_after", value=OTHER)),
    ("calc-fast-tests", lambda ev: ev["calc-fast-tests"]["suites"].pop()),
    ("3.1c", _set("3.1c", "reviewProblems", value=["move:burnup is not confirmed"])),
    ("3.1c", _set("3.1c", "build", value=OTHER)),
    ("3.1c", _set("3.1c", "files", "calc/data/handler-table.json", value="0" * 64)),
    ("3.1c", lambda ev: ev["3.1c"].pop("reviewProblems")),
    ("4.20", _set("4.20", "row", "formal", value=False)),
    ("4.20", _set("4.20", "row", "status", value="fail")),
    ("4.20", _set("4.20", "row", value=None)),
    ("4.20", _set(*M420, "build_hash", value=OTHER)),
    ("4.20", _set(*M420, "build_hash", value=None)),
    ("4.20", _set(*M420, "games", value=1999)),
    ("4.20", _set(*M420, "truthRuledOut", value=1)),
    ("4.20", _set(*M420, "errors", value=1)),
    ("4.20", lambda ev: ev.pop("4.20")),
    ("charged-legal", lambda ev: ev.pop("charged-legal")),
])
def test_any_check_short_of_its_mark_is_refused(tmp_path, check, change):
    man, rec_path, rec = _setup(tmp_path, change)
    assert [c for c, r in rec["checks"].items() if r["status"] != "pass"] == [check]
    _refused(tmp_path, man, rec_path, f"check {check}")
    # a record that claims the pass anyway: the evidence itself is judged again
    rec["checks"][check].update(status="pass", reason=None)
    rec_path.write_text(json.dumps(rec))
    _refused(tmp_path, man, rec_path, f"check {check}")


@pytest.mark.parametrize("words,edit", [
    ("checks", lambda r: r["checks"].pop("3.1c")),
    ("checks", lambda r: r["checks"].update(extra=dict(r["checks"]["3.1c"]))),
    ("checks", lambda r: r["checks"]["electroshot"]["attempts"][0]["evidence"].update(sha256="0" * 64)),
    ("checks", lambda r: r["checks"]["electroshot"].update(attempts=[])),
    ("record is of build", lambda r: r.update(build_hash=OTHER)),
    ("basis", lambda r: r.update(basis="because I say so")),
    ("previous_build", lambda r: r.update(previous_build=OTHER)),
    ("reviewed", lambda r: r["reviewed"].update(commit="f" * 40)),
    ("ledger", lambda r: r.update(ledger_sha256="0" * 64)),
    ("format", lambda r: r.update(format="x")),
    ("directory", lambda r: r.update(directory="../elsewhere")),
])
def test_an_edited_record_is_refused(tmp_path, words, edit):
    man, rec_path, rec = _setup(tmp_path)
    edit(rec)
    rec_path.write_text(json.dumps(rec))
    _refused(tmp_path, man, rec_path, words)


def test_files_changed_after_the_record_are_refused(tmp_path):
    man, rec_path, _ = _setup(tmp_path)
    p = tmp_path / DIR / "electroshot-1.json"
    old = p.read_text()
    p.write_text(old + "\n")
    _refused(tmp_path, man, rec_path, "changed after")
    p.write_text(old)
    for rel in ("calc/data/handler-table.json", "calc/data/handler-review.json"):
        q = tmp_path / rel
        old = q.read_text()
        q.write_text(old + " ")
        _refused(tmp_path, man, rec_path, "check 3.1c")
        q.write_text(old)
    _write(tmp_path, man, rec_path)


def test_only_the_reviewed_build_can_be_approved(tmp_path, monkeypatch):
    from vespasian.calc import focused

    man, rec_path, _ = _setup(tmp_path)
    _refused(tmp_path, man, rec_path, "reviewed build", build=OTHER)
    _refused(tmp_path, man, rec_path, "64 hex", build="abc")
    for key in ("reviewed_commit", "to_build"):
        with monkeypatch.context() as mp:
            mp.setitem(focused.APPROVED[focused.BASIS], key, None)
            _refused(tmp_path, man, rec_path, "names no reviewed commit")


def test_the_approval_covers_one_step_from_the_named_build_only(tmp_path):
    man, rec_path, _ = _setup(tmp_path)
    _write(tmp_path, man, rec_path)
    # the manifest now holds the new build: the same approval cannot be used again
    _refused(tmp_path, man, rec_path, "approval")
    man.unlink()
    _refused(tmp_path, man, rec_path, "no current manifest")


def test_the_full_route_still_refuses_a_focused_record(tmp_path):
    from vespasian.calc.manifest import refusal

    _, _, rec = _setup(tmp_path)
    assert refusal(rec, NEW) is not None


# ------------------------------------------------------------------------------------------------- no re-rolling
def _classify(tmp_path, n, cls, why="why", who="R", fault=None):
    from vespasian.verify import phase3_focused as pf

    pf.classify(tmp_path / DIR, "electroshot", n, cls, why, who, fault, root=tmp_path)


def _with_bad_attempt(tmp_path, kind):
    """Attempt 1 passed (or, 'wrong' and 'short', failed), attempt 2 of the other kinds did not pass."""
    from vespasian.verify import phase3_focused as pf

    def bad(ev):
        if kind == "wrong":
            ev["electroshot"]["fired"]["outside"] = 1
        if kind == "truth":
            ev["electroshot"]["narrowing"]["truthRuledOut"] = 1
        if kind == "short":
            ev["electroshot"]["fired"]["hits"] = 4999

    man, rec_path, _ = _setup(tmp_path, bad)
    if kind in ("wrong", "truth", "short"):
        return man, rec_path, 1
    a = pf.enter(tmp_path / DIR, "electroshot", NEW, 5, pid=None)
    if kind == "error":
        pf.finish(tmp_path / DIR, a, None, "it broke")
    return man, rec_path, 2


@pytest.mark.parametrize("kind,cls,fault", [("wrong", "invalid_test", "the watcher read the wrong slot"), ("short", "flaky", None),
                                            ("error", "flaky", None), ("interrupted", "interrupted", None)])
def test_an_earlier_attempt_that_did_not_pass_blocks_until_a_reviewer_classifies_it(tmp_path, kind, cls, fault):
    man, rec_path, n = _with_bad_attempt(tmp_path, kind)
    status = kind if kind in ("error", "interrupted") else "fail"
    # a last attempt that failed, broke or was interrupted is no pass
    assert _record(tmp_path)["checks"]["electroshot"]["status"] == status
    _refused(tmp_path, man, rec_path, "check electroshot")
    # run again, and it passes: still refused
    _enter(tmp_path / DIR, "electroshot", _evidence(tmp_path)["electroshot"], 6)
    assert _record(tmp_path)["checks"]["electroshot"]["status"] == "blocked"
    _refused(tmp_path, man, rec_path, "blocked")
    _classify(tmp_path, n, "invalid_test", "first reading", fault="x")
    _classify(tmp_path, n, cls, "second reading", fault=fault)
    # the record made before the classification is stale
    _refused(tmp_path, man, rec_path, "changed after")
    _record(tmp_path)
    m = _write(tmp_path, man, rec_path)
    earlier = [a for a in m["focused_recheck"]["earlier_attempts"] if a["status"] != "pass"]
    assert [(a["check"], a["n"], a["status"]) for a in earlier] == [("electroshot", n, status)]
    assert [c["reason"] for c in earlier[0]["classifications"]] == ["first reading", "second reading"]


@pytest.mark.parametrize("kind,args,words", [
    ("short", ("flaky", " "), "reason and a reviewer"),
    ("short", ("flaky", "why", ""), "reason and a reviewer"),
    ("short", ("fine",), "class is one of"),
    ("short", ("interrupted",), "never finished"),
    ("error", ("interrupted",), "never finished"),
    ("wrong", ("flaky",), "never flaky"),
    ("truth", ("flaky",), "never flaky"),
    ("wrong", ("invalid_test",), "test_fault"),
])
def test_a_classification_that_may_not_stand_is_refused(tmp_path, kind, args, words):
    from vespasian.calc import focused
    from vespasian.verify import phase3_focused as pf

    man, rec_path, n = _with_bad_attempt(tmp_path, kind)
    with pytest.raises(pf.Refused, match=words):
        _classify(tmp_path, n, *args)
    # written into the ledger by hand it releases nothing either
    p = tmp_path / DIR / "attempts.json"
    v = json.loads(p.read_text())
    a = [x for x in v["attempts"] if (x["check"], x["n"]) == ("electroshot", n)][0]
    assert a["classifications"] == []
    a["classifications"] = [{"class": args[0], "reason": (*args, "why")[1], "reviewer": (*args, "why", "R")[2] if len(args) == 3 else "R"}]
    p.write_text(json.dumps(v))
    _enter(tmp_path / DIR, "electroshot", _evidence(tmp_path)["electroshot"], 6)
    assert _record(tmp_path)["checks"]["electroshot"]["status"] == "blocked"


def test_real_is_final_and_a_passing_or_running_attempt_is_not_classified(tmp_path):
    from vespasian.verify import phase3_focused as pf

    man, rec_path, n = _with_bad_attempt(tmp_path, "short")
    _classify(tmp_path, n, "real")
    with pytest.raises(pf.Refused, match="final"):
        _classify(tmp_path, n, "invalid_test", fault="x")
    _enter(tmp_path / DIR, "electroshot", _evidence(tmp_path)["electroshot"], 6)
    assert _record(tmp_path)["checks"]["electroshot"]["status"] == "blocked"
    with pytest.raises(pf.Refused, match="passed"):
        _classify(tmp_path, 2, "real")
    pf.enter(tmp_path / DIR, "electroshot", NEW, 7)  # this very process
    with pytest.raises(pf.Refused, match="still running"):
        _classify(tmp_path, 3, "interrupted")


def test_evidence_made_with_another_seed_than_the_ledgers_is_refused(tmp_path):
    from vespasian.verify import phase3_focused as pf

    man, rec_path, _ = _setup(tmp_path)
    ev = {**_evidence(tmp_path)["electroshot"], "seed": 77}
    pf.finish(tmp_path / DIR, pf.enter(tmp_path / DIR, "electroshot", NEW, 78), ev)
    assert "seed 77" in _record(tmp_path)["checks"]["electroshot"]["reason"]
    _refused(tmp_path, man, rec_path, "check electroshot")


def test_attempts_entered_at_the_same_time_are_all_kept(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    from vespasian.calc import focused
    from vespasian.verify import phase3_focused as pf

    d = tmp_path / DIR
    with ThreadPoolExecutor(8) as ex:
        list(ex.map(lambda i: pf.finish(d, pf.enter(d, "electroshot", NEW, i), {"seed": i}), range(40)))
    got = focused.load_ledger(d)
    assert sorted(a["n"] for a in got) == list(range(1, 41)) and {a["seed"] for a in got} == set(range(40))
    assert all(a["status"] == "finished" for a in got)
    assert all(json.loads((d / a["evidence"]).read_text())["seed"] == a["seed"] for a in got)


def test_an_attempt_on_another_build_is_not_this_builds(tmp_path):
    from vespasian.verify import phase3_focused as pf

    man, rec_path, _ = _setup(tmp_path)
    pf.enter(tmp_path / DIR, "electroshot", OTHER, 5)
    _record(tmp_path)
    _write(tmp_path, man, rec_path)


# ------------------------------------------------------------------------------------------------- seeds
def test_seeds_are_registered_before_the_run_and_never_used_twice(tmp_path, monkeypatch):
    from vespasian.calc import seeds as seedlib
    from vespasian.verify import phase3_focused as pf

    monkeypatch.setattr(pf.p3, "REGISTER", tmp_path / "reg.jsonl")
    monkeypatch.setattr(pf, "_other_registers", lambda: [tmp_path / "other.jsonl"])
    seedlib.SeedRegister(tmp_path / "other.jsonl").add(9_000_000_000_111, "elsewhere")
    d = tmp_path / DIR
    d.mkdir(parents=True)
    got = pf.claim_seeds(d, 9_000_000_000_222, ["electroshot", "3.1c"])
    assert set(got) == {"electroshot"}
    assert {9_000_000_000_222, got["electroshot"]} <= seedlib.SeedRegister(tmp_path / "reg.jsonl").used_all()
    for used in (9_000_000_000_222, 9_000_000_000_111):
        with pytest.raises(pf.Refused, match="used before"):
            pf.claim_seeds(d, used, ["electroshot"])
    # the committed ledger alone is enough (runs/ may be gone)
    (tmp_path / "reg.jsonl").unlink()
    pf.enter(d, "electroshot", NEW, got["electroshot"])
    with pytest.raises(pf.Refused, match="used before"):
        pf.claim_seeds(d, 9_000_000_000_222, ["electroshot"])


# ------------------------------------------------------------------------------------------------- 4.20
def _phase4(tmp_path, attempts, row, history=(), finished="t9"):
    src = tmp_path / "phase-4"
    src.mkdir(exist_ok=True)
    (src / "verify.json").write_text(json.dumps({"finished": finished, "git": {"head": "h"}, "checks": {"4.20": row},
                                                 "history": list(history)}))
    (src / "attempts.json").write_text(json.dumps({"checks": {"4.20": attempts}}))
    return src


def test_4_20_is_taken_with_every_attempt_under_the_build_that_ran_it(tmp_path):
    from vespasian.calc import focused
    from vespasian.verify import phase3_focused as pf

    d = tmp_path / DIR
    d.mkdir(parents=True)
    row = {**_evidence_row(), "run_seed": 3, "started": "t3"}
    old = {"run_seed": 8, "started": "s1", "status": "fail"}  # from before Phase 4 recorded the build
    theirs = {"run_seed": 7, "started": "s2", "status": "fail", "build_hash": OTHER}
    fail = {"run_seed": 1, "started": "t1", "status": "fail", "build_hash": NEW}
    ok = {"run_seed": 3, "started": "t3", "status": "pass", "build_hash": NEW}
    killed = {"formal": True, "started": "t2", "finished": None, "run_seed": 2, "command": "x phase-4 --only 4.20", "build_hash": NEW}
    other = {"formal": True, "started": "t0", "finished": None, "run_seed": 9, "command": "x phase-4 --only 4.16", "build_hash": NEW}
    src = _phase4(tmp_path, [old, theirs, fail, ok], row, [other, killed])
    assert pf.take_420(d, src) == {"entered": 4, "no_build": ["s1"]}
    assert pf.take_420(d, src) == {"entered": 0, "no_build": ["s1"]}
    assert [a["build_hash"] for a in focused.load_ledger(d)] == [OTHER, NEW, NEW, NEW]
    got = focused.make_record(d, NEW, focused.BASIS, tmp_path)["checks"]["4.20"]
    assert [a["status"] for a in got["attempts"]] == ["fail", "interrupted", "pass"] and got["status"] == "blocked"
    # the failed one's numbers are gone: it counts as a ruled-out truth
    with pytest.raises(pf.Refused, match="never flaky"):
        pf.classify(d, "4.20", 2, "flaky", "why", "R", root=tmp_path)
    pf.classify(d, "4.20", 2, "invalid_test", "why", "R", "the harness's own fault", root=tmp_path)
    pf.classify(d, "4.20", 3, "interrupted", "why", "R", root=tmp_path)
    assert focused.make_record(d, NEW, focused.BASIS, tmp_path)["checks"]["4.20"]["status"] == "pass"


def _evidence_row():
    return {"formal": True, "status": "pass", "measured": {"build_hash": NEW, "games": 2000, "observations": 9,
                                                            "truthRuledOut": 0, "unusualNotContained": 0, "errors": 0}}


def test_an_unfinished_4_20_call_cannot_be_taken(tmp_path):
    from vespasian.verify import phase3_focused as pf

    d = tmp_path / DIR
    d.mkdir(parents=True)
    with pytest.raises(pf.Refused, match="not finished"):
        pf.take_420(d, _phase4(tmp_path, [], _evidence_row(), finished=None))
    with pytest.raises(pf.Refused, match="no phase-4 result"):
        pf.take_420(d, tmp_path / "nowhere")


# ------------------------------------------------------------------------------------------------- the fast tests' counts
def test_the_three_reports_are_read(tmp_path):
    from vespasian.verify import phase3_focused as pf

    x = tmp_path / "r.xml"
    x.write_text('''<?xml version="1.0"?><testsuites><testsuite name="pytest" tests="5">
      <testcase classname="tests.a" name="test_ok"/><testcase classname="tests.a" name="test_ok2[x y]"/>
      <testcase classname="tests.a" name="test_bad"><failure message="m">t</failure></testcase>
      <testcase classname="tests.a" name="test_err"><error message="m">t</error></testcase>
      <testcase classname="tests.b" name="test_skip"><skipped type="pytest.skip" message="why"/></testcase>
      </testsuite></testsuites>''')
    assert pf.read_junit(x) == (2, 2, 1, ["tests.b::test_skip"])
    assert pf.read_junit(tmp_path / "none.xml") == (0, 0, 0, [])
    tap = "ok 1 - a\nok 2 - b # SKIP why\nnot ok 3 - c # TODO\n# tests 3\n# pass 1\n# fail 0\n# skipped 1\n# todo 1\n"
    assert pf.read_tap(tap) == (1, 0, 2, ["b", "c"])
    cargo = ("test x::y ... ok\ntest x::z ... ignored\ntest result: ok. 1 passed; 0 failed; 1 ignored; 0 measured\n"
             "test result: ok. 4 passed; 0 failed; 0 ignored; 0 measured\n")
    assert pf.read_cargo(cargo) == (5, 0, 1, ["x::z"])


def test_the_pins_wait_for_the_3_8_bot_tests_on_the_new_build(tmp_path):
    from vespasian.verify import phase3_focused as pf

    p = tmp_path / "bot-tests.json"
    for r in (None, {"ok": False, "build_hash": NEW}, {"ok": True, "build_hash": OTHER}):
        if r is not None:
            p.write_text(json.dumps(r))
        with pytest.raises(pf.Refused, match="bot tests"):
            pf.require_bot_tests(tmp_path, NEW)
    p.write_text(json.dumps({"ok": True, "build_hash": NEW}))
    pf.require_bot_tests(tmp_path, NEW)


def test_the_reviewed_files_exist():
    from vespasian.calc import focused
    from vespasian.verify import phase3_focused as pf

    assert all((pf.ROOT / f).exists() for f in focused.REVIEWED_FILES)
    # the product's readers of the same log, and the state the calculator is asked on
    assert {"engine/src/calc/ingame.js", "engine/src/calc/state.js", "engine/src/bot/protocol_narrowing.js",
            "engine/src/harness/calc_narrow.js"} <= set(focused.REVIEWED_FILES)


# ------------------------------------------------------------------------------------------------- live pins
def _pin_root(tmp_path, old):
    from vespasian.verify import phase3_focused as pf

    for rel, n in pf.LIVE_PINS.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("".join(f"x = '{old}'\n" for _ in range(n)))
    return pf


def test_pins_are_updated_everywhere_or_nowhere(tmp_path):
    pf = _pin_root(tmp_path, OTHER)
    assert pf.update_pins(tmp_path, OTHER, NEW, write=False) == dict(pf.LIVE_PINS)
    assert all(OTHER in (tmp_path / rel).read_text() for rel in pf.LIVE_PINS)
    pf.update_pins(tmp_path, OTHER, NEW, write=True)
    for rel, n in pf.LIVE_PINS.items():
        t = (tmp_path / rel).read_text()
        assert t.count(NEW) == n and OTHER not in t
    last = tmp_path / list(pf.LIVE_PINS)[-1]
    first = tmp_path / list(pf.LIVE_PINS)[0]
    first.write_text(first.read_text().replace(NEW, OTHER))
    last.write_text("no pin here\n")
    before = first.read_text()
    with pytest.raises(pf.Refused):
        pf.update_pins(tmp_path, OTHER, NEW, write=True)
    assert first.read_text() == before


def test_every_live_pin_is_the_manifests_build():
    """The repository itself: the pins of the approved calculator build name calc/manifest.json's build."""
    from vespasian.verify import phase3_focused as pf

    build = json.loads((pf.ROOT / "calc/manifest.json").read_text())["build_hash"]
    for rel, n in pf.LIVE_PINS.items():
        assert (pf.ROOT / rel).read_text().count(build) == n, rel
