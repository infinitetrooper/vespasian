"""The rules inside `verify phase-3` (U13): seeds, attempts, merging shards, not-built checks, the manifest command,
progress reviews. Fast: no harness is run."""
from __future__ import annotations

import json

import pytest

from vespasian.calc import seeds as seedlib
from vespasian.verify import phase3


def _p3(tmp_path, formal, taken=()):
    p = phase3.Phase3.__new__(phase3.Phase3)
    p.out, p.run_seed, p.formal = tmp_path, 1234567, formal
    p.seeds, p.taken = {}, set(taken)
    return p


def test_formal_seeds_are_derived_and_refused_when_used(tmp_path):
    p = _p3(tmp_path, True)
    s = p.seed_for("3.14:diff")
    assert s == seedlib.derive(1234567, "3.14:diff") and p.seeds == {"3.14:diff": s}
    q = _p3(tmp_path, True, taken={seedlib.derive(1234567, "3.2:games/b0/s0")})
    with pytest.raises(seedlib.SeedReused):
        q.seed_for("3.2:games/b0/s0")


def test_dev_seeds_are_the_run_seed_plus_the_process(tmp_path):
    p = _p3(tmp_path, False)
    assert p.seed_for("a") == 1234567 and p.seed_for("b", shard=2) == 1234569


def test_fast_test_seeds_are_read_from_the_tests():
    s = phase3.fast_test_seeds()
    assert {1, 7, 31} <= s
    assert not any(1300 <= x <= 1399 for x in s)


def test_every_check_has_its_function_and_not_built_ones_fail(tmp_path):
    for cid in phase3.VERIFY_IDS:
        assert hasattr(phase3.Phase3, "c_" + cid.replace(".", "_")), cid
    p = _p3(tmp_path, True)
    for cid in phase3.NOT_BUILT:
        r = p.fn_for(cid)()
        assert r["ok"] is False and r["not_built"], cid


def test_only_rules():
    assert phase3.parse_only(["3.1a,3.2b", "reg"]) == ["3.1a", "3.2b", "reg"]
    with pytest.raises(phase3.UnknownCheck):
        phase3.parse_only(["3.99z"])
    with pytest.raises(phase3.BotOnly):
        phase3.parse_only(["3.8"])


def test_attempts_count_failures_until_classified(tmp_path):
    path = tmp_path / "attempts.json"
    for seed, status in ((1, "fail"), (2, "error"), (3, "pass")):
        phase3.record_attempt("3.2a", {"run_seed": seed, "build_hash": "h", "status": status}, path)
    att = phase3.load_attempts(path)
    assert phase3.attempts_used(att, "3.2a") == 2
    phase3.classify("3.2a", 1, "flaky", "reviewer", path)
    assert phase3.attempts_used(phase3.load_attempts(path), "3.2a") == 1
    with pytest.raises(ValueError):
        phase3.classify("3.2a", 2, "fine", "reviewer", path)


def test_merging_differential_chunks_counts_everything():
    a = {"n": 10, "compared": 9, "mismatches": 0, "uncounted": 0, "errors": 0, "notComputed": 1, "otherRandom": 0,
         "redraws": 2, "valueErrors": 0, "threePlusShare": 0.5, "perHandler": {"x": 3}, "perHandlerComputed": {"x": 2},
         "values": {"tailwind": 4}, "path": "production", "portedRows": ["x"]}
    b = dict(a, n=30, compared=30, notComputed=0, threePlusShare=0.2, perHandler={"x": 1, "y": 5}, values={"tailwind": 1})
    m = phase3.merge_diff([a, b])
    assert m["situations"] == 40 and m["compared"] == 39 and m["notComputed"] == 1 and m["redraws"] == 4
    assert m["threePlus"] == 5 + 6 and m["threePlusShare"] == 11 / 40
    assert m["perHandler"] == {"x": 4, "y": 5} and m["values"] == {"tailwind": 5} and m["paths"] == ["production"]


def test_watched_window_finds_gaps():
    line = {k: 0 for k in phase3.PROGRESS_FIELDS}
    ok, _ = phase3.watched_window([dict(line, time=t) for t in (0, 60, 120)], 0, 130, 300)
    assert ok
    ok, why = phase3.watched_window([dict(line, time=t) for t in (0, 400)], 0, 410, 300)
    assert not ok and "gap" in why[0]


def test_manifest_command_refuses_a_dev_or_partial_call(tmp_path, monkeypatch):
    h = "a" * 64
    monkeypatch.setattr(phase3, "build_state", lambda: {"source_hash": h, "addon_hash": h})
    rows = {c: {"status": "pass", "formal": True, "build_hash": h, "run_seed": 5} for c in phase3.CHECK_IDS}
    v = {"phase": 3, "formal": True, "full_call": False, "run_seed": 5, "checks": rows}
    (tmp_path / "verify.json").write_text(json.dumps(v))
    with pytest.raises(phase3.Refused, match="full formal call"):
        phase3.write_manifest_cmd(tmp_path)
    v["full_call"], rows["3.2a"]["run_seed"] = True, 6
    (tmp_path / "verify.json").write_text(json.dumps(v))
    with pytest.raises(phase3.Refused, match="same formal call"):
        phase3.write_manifest_cmd(tmp_path)
    v["formal"] = False
    (tmp_path / "verify.json").write_text(json.dumps(v))
    with pytest.raises(phase3.Refused, match="not a formal run"):
        phase3.write_manifest_cmd(tmp_path)


def test_bot_refuses_before_the_formal_suite_passed(tmp_path, monkeypatch):
    h = "b" * 64
    monkeypatch.setattr(phase3, "build_state", lambda: {"source_hash": h, "addon_hash": h})
    with pytest.raises(phase3.Refused):
        phase3.bot(tmp_path)
    (tmp_path / "verify.json").write_text(json.dumps({"phase": 3, "formal": False, "checks": {}}))
    with pytest.raises(phase3.Refused, match="3.8 not run"):
        phase3.bot(tmp_path)


def test_progress_review_goes_under_its_heading(tmp_path):
    r = tmp_path / "r.md"
    r.write_text("# R\n\n## Progress reviews\n\nNone yet.\n\n## After\n")
    phase3.append_review("\n### Review 1\n- x\n", r)
    t = r.read_text()
    assert t.index("### Review 1") < t.index("## After") and t.index("## Progress reviews") < t.index("### Review 1")


def test_a_stale_or_missing_build_is_refused(monkeypatch):
    h = "c" * 64
    monkeypatch.setattr(phase3, "build_state", lambda: {"source_hash": h, "addon_hash": "d" * 64, "addon": "x.node",
                                                         "planted_hash": None, "planted_expected": "e" * 64,
                                                         "planted_addon": "p.node"})
    with pytest.raises(phase3.Refused, match="stale build"):
        phase3.preflight(["3.1a"], True)
    monkeypatch.setattr(phase3, "build_state", lambda: {"source_hash": h, "addon_hash": h, "addon": "x.node",
                                                         "planted_hash": None, "planted_expected": "e" * 64,
                                                         "planted_addon": "p.node"})
    assert phase3.preflight(["3.1a"], True)["source_hash"] == h
    with pytest.raises(phase3.Refused, match="planted addon"):
        phase3.preflight(["3.13b"], True)


def test_3_18_is_decided_by_3_7(tmp_path):
    """U12: 'caching not needed; not built' passes only when 3.7 reached F uncached (both means); otherwise 3.18
    fails until a cache is built and proven (it is never assumed)."""
    p = _p3(tmp_path, True)
    p.cache = {}
    f = phase3.T["3.7"]["min_decisions_per_s"]
    p.cache["3.7"] = {"caching": False, "fact_decisions_per_s": f + 1.0, "last_5min_fact_decisions_per_s": float(f)}
    r = p.c_3_18()
    assert r["ok"] is True and r["measured"]["status"] == "caching not needed; not built"
    for whole, last5 in ((f - 0.01, f + 50.0), (f + 50.0, f - 0.01), (451.0, 440.0)):
        p.cache["3.7"] = {"caching": False, "fact_decisions_per_s": whole, "last_5min_fact_decisions_per_s": last5}
        r = p.c_3_18()
        assert r["ok"] is False and r["measured"]["status"].startswith("caching needed"), (whole, last5)
    p.cache["3.7"] = {"caching": True, "fact_decisions_per_s": 5000.0, "last_5min_fact_decisions_per_s": 5000.0}
    assert p.c_3_18()["ok"] is False
    p.cache.pop("3.7")
    r = p.c_3_18()
    assert r["ok"] is False and "no result" in r["measured"]["status"]


# ---- the 3.8 tests run in 3.8, not in reg; the formal call's preflight gate (after the stopped formal run 1) ----
def test_reg_leaves_exactly_the_3_8_tests_to_3_8():
    import re
    listed = phase3.bot_test_names()
    assert len(listed) >= 3 and all(x["name"].startswith("3.8 ") for x in listed)
    assert {x["file"] for x in listed} == {"engine/test/calc_bot.test.js"}
    src = (phase3.ROOT / "engine/test/calc_bot.test.js").read_text()
    assert len(re.findall(r"\btest\(", src)) == len(listed)  # every test of that file is a 3.8 test, and listed
    # no test of any other file is caught by the pattern
    for f in (phase3.ROOT / "engine/test").rglob("*.js"):
        if f.name != "calc_bot.test.js":
            assert not re.search(r"\btest\(\s*['\"`]3\.8 ", f.read_text(errors="replace")), f


def test_reg_passes_the_skip_pattern_and_verify_fast_does_not(monkeypatch):
    from vespasian.verify import fast
    seen = []

    class P:
        returncode, stdout, stderr = 0, "", ""

    monkeypatch.setattr(fast.subprocess, "run", lambda argv, **k: seen.append(list(argv)) or P())
    fast.run(None)
    assert ["node", "--test", "engine/test"] in seen and not any("--test-skip-pattern" in " ".join(a) for a in seen)
    seen.clear()
    r = fast.run(None, node_skip=phase3.BOT_TEST_PATTERN)
    node = [a for a in seen if a[0] == "node"]
    assert node == [["node", "--test", "--test-skip-pattern=^3\\.8 ", "engine/test"]] and r["node_skip"] == "^3\\.8 "
    suites = [a for a in seen if a[0] in ("node", "cargo") or a[0] == fast.sys.executable]  # not envlog's pmset
    assert suites == [list(argv) if name != "node" else node[0] for name, _, argv in fast.SUITES]  # others unchanged


SEEDED = ("games", "reference", "planted", "diff", "speeddiff", "narrow", "viewpairs", "state", "pairs",
          "facts_positions", "_sharded", "purity", "processes_run", "statecheck", "determinism", "_marker_check",
          "_narrow_base_ok", "_scaled", "seed_for")


def test_preflight_gate_runs_no_timed_or_seeded_check():
    import inspect
    import re
    ids = phase3.PREFLIGHT_IDS
    assert set(ids) <= set(phase3.VERIFY_IDS) and len(set(ids)) == len(ids)
    assert not {"3.7", "3.18", "3.0b", "3.0c", "3.0d", "3.21", "exit", "3.8"} & set(ids)
    assert {"3.20a", "3.1c", "reg"} <= set(ids) and ids[-1] == "reg"
    for cid in ids:
        src = inspect.getsource(getattr(phase3.Phase3, "c_" + cid.replace(".", "_")))
        used = set(re.findall(r"self\.(\w+)\(", src))
        assert not used & set(SEEDED), (cid, used & set(SEEDED))
    with pytest.raises(RuntimeError, match="no seed"):
        phase3._GatePhase3.seed_for(None, "x")


def test_gate_names_each_failing_check_and_writes_its_file(tmp_path, monkeypatch):
    calls = []

    def fake(self, cid):
        def f():
            calls.append(cid)
            if cid == "3.1c":
                return phase3._res(False, {"reviewProblems": ["no review record calc/data/handler-review.json"],
                                           "notAffectingNoReason": []})
            if cid == "3.20a":
                raise RuntimeError("cargo exploded")
            return phase3._res(True, {"fine": True})
        return f

    monkeypatch.setattr(phase3._GatePhase3, "fn_for", fake)
    monkeypatch.setattr(phase3, "showdown_matches_port_list", lambda: (True, {"files": 3}))
    h = "f" * 64
    r = phase3.gate(["3.1c", "3.20a", "3.1b", "3.7", "3.14a"], True, {"source_hash": h}, tmp_path / "pf")
    assert calls == ["3.20a", "3.1b", "3.1c"]  # gate order; never 3.7 or a seeded check
    assert r["ok"] is False and r["failed"] == ["3.20a", "3.1c"]
    assert "handler-review.json" in r["items"]["3.1c"]["why"] and "cargo exploded" in r["items"]["3.20a"]["why"]
    assert r["items"]["manifest-prerequisite"]["status"] == "pass"
    assert json.loads((tmp_path / "pf" / "preflight.json").read_text())["failed"] == ["3.20a", "3.1c"]


def test_formal_call_is_refused_by_a_failing_gate_and_records_nothing(tmp_path, monkeypatch):
    h = "a" * 64
    monkeypatch.setattr(phase3, "preflight", lambda todo, formal: {"source_hash": h, "addon_hash": h})
    monkeypatch.setattr(phase3, "load_attempts", lambda *a: {"checks": {}})
    monkeypatch.setattr(phase3.seedlib, "check_fresh", lambda *a, **k: None)
    monkeypatch.setattr(phase3, "fast_test_seeds", lambda: set())
    monkeypatch.setattr(phase3, "record_attempt", lambda *a, **k: pytest.fail("an attempt was recorded"))
    seen = {}

    def gate(todo, full, build, out):
        seen.update(todo=list(todo), full=full, out=out)
        return {"ok": False, "failed": ["3.1c", "reg"], "seconds": 1.0,
                "items": {"3.1c": {"status": "fail", "why": "no review record"}, "reg": {"status": "fail", "why": "x"}}}

    monkeypatch.setattr(phase3, "gate", gate)
    with pytest.raises(phase3.Refused, match=r"preflight: .*3\.1c \(no review record\).*reg"):
        phase3.run(out_dir=tmp_path, run_seed=99)
    assert seen["full"] is True and "3.7" in seen["todo"] and seen["out"] == tmp_path / "preflight"
    assert not (tmp_path / "verify.json").exists()
    # --preflight alone returns the gate's result and its exit code; a dev call has no gate
    r, code = phase3.run(out_dir=tmp_path, run_seed=99, preflight_only=True)
    assert code == 1 and r["failed"] == ["3.1c", "reg"]
    with pytest.raises(phase3.Refused, match="no --dev"):
        phase3.run(out_dir=tmp_path, dev=True, preflight_only=True)
