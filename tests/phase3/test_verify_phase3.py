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


def test_watched_window_leaves_out_sleep():
    line = {k: 0 for k in phase3.PROGRESS_FIELDS}
    lines = [dict(line, time=t) for t in (0, 1000)]
    ok, why = phase3.watched_window(lines, 0, 1010, 300, [(100, 950)])   # 150 s awake: fine
    assert ok, why
    ok, why = phase3.watched_window(lines, 0, 1010, 300, [(100, 500)])   # 600 s awake: a real stall
    assert not ok and "asleep" in why[0]


def test_asleep_intervals_from_pmset_log():
    log = ("2026-12-19 17:46:22 +0530 Sleep               \tEntering DarkWake state due to 'x'\n"
           "2026-12-19 17:47:02 +0530 Sleep               \tEntering Sleep state due to 'Maintenance Sleep'\n"
           "2026-12-19 17:47:04 +0530 Wake Requests       \t[process=dasd]\n"
           "2026-12-19 17:59:10 +0530 Wake                \tWake from Deep Idle\n"
           "2026-12-19 18:00:00 +0530 Sleep               \tEntering Sleep state due to 'Idle Sleep'\n")
    got = phase3.asleep_intervals(log)
    assert len(got) == 1 and round(got[0][1] - got[0][0]) == 12 * 60 + 8   # dark wake and unended sleep left out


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
    for f in [*(phase3.ROOT / "engine/test").rglob("*.js"), *(phase3.ROOT / "showdown-live/tests").glob("*.js")]:
        if f.name != "calc_bot.test.js":
            assert not re.search(r"\btest\(\s*['\"`]3\.8 ", f.read_text(errors="replace")), f


def test_reg_passes_the_skip_pattern_and_verify_fast_does_not(monkeypatch):
    from vespasian.verify import fast
    seen = []

    class P:
        returncode, stdout, stderr = 0, "", ""

    monkeypatch.setattr(fast.subprocess, "run", lambda argv, **k: seen.append(list(argv)) or P())
    fast.run(None)
    assert ["node", "--test", "engine/test", "showdown-live/tests"] in seen and not any("--test-skip-pattern" in " ".join(a) for a in seen)
    seen.clear()
    r = fast.run(None, node_skip=phase3.BOT_TEST_PATTERN)
    node = [a for a in seen if a[0] == "node"]
    assert node == [["node", "--test", "--test-skip-pattern=^3\\.8 ", "engine/test", "showdown-live/tests"]] and r["node_skip"] == "^3\\.8 "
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


# ---- 3.7 starts cool (user decision 2026-12-16: F = 800, measured cool) ---------------------------------------
_CHARGING = "Now drawing from 'AC Power'\n -InternalBattery-0 (id=54329443)\t81%; charging; 0:49 remaining present: true"
_FINISHING = "Now drawing from 'AC Power'\n -InternalBattery-0 (id=1)\t99%; finishing charge; 0:05 remaining present: true"
_NOT_CHARGING = "Now drawing from 'AC Power'\n -InternalBattery-0 (id=1)\t80%; AC attached; not charging present: true"
_CHARGED = "Now drawing from 'AC Power'\n -InternalBattery-0 (id=1)\t100%; charged; 0:00 remaining present: true"
_BATTERY = "Now drawing from 'Battery Power'\n -InternalBattery-0 (id=1)\t72%; discharging; 3:12 remaining present: true"


def _snap(batt, thermal):
    return {"at": "t", "pmset_batt": batt, "thermal_state": thermal, "ac": "'AC Power'" in batt, "low_power_mode": 0}


def test_battery_state_reads_pmset():
    assert phase3.battery_state(_CHARGING) == {"percent": 81, "state": "charging; 0:49 remaining", "charging": True}
    assert phase3.battery_state(_FINISHING)["charging"] is True
    for text in (_NOT_CHARGING, _CHARGED, _BATTERY):
        assert phase3.battery_state(text)["charging"] is False, text
    assert phase3.battery_state("Now drawing from 'AC Power'") == {"percent": None, "state": "no battery",
                                                                    "charging": False}
    assert phase3.battery_state("<pmset failed: x>")["charging"] is None
    assert phase3.battery_state(None)["charging"] is None


def test_cool_conditions_need_both_not_charging_and_nominal():
    assert phase3.cool_conditions(_snap(_NOT_CHARGING, "nominal"))["met"] is True
    assert phase3.cool_conditions(_snap(_BATTERY, "nominal"))["met"] is True
    assert phase3.cool_conditions(_snap(_CHARGED, "nominal"))["met"] is True
    c = phase3.cool_conditions(_snap(_CHARGING, "nominal"))
    assert c["met"] is False and c["why"] == ["battery charging (charging; 0:49 remaining; 81%)"]
    for t in ("fair", "serious", "critical", "unknown", None):
        c = phase3.cool_conditions(_snap(_NOT_CHARGING, t))
        assert c["met"] is False and "not 'nominal'" in c["why"][0]
    c = phase3.cool_conditions(_snap("<pmset failed>", "fair"))
    assert c["met"] is False and len(c["why"]) == 2


def test_wait_until_cool_polls_until_met_and_writes_a_line_per_poll(tmp_path):
    readings = iter([_snap(_CHARGING, "nominal"), _snap(_NOT_CHARGING, "fair"), RuntimeError("pmset hung"),
                     _snap(_CHARGED, "nominal"), _snap(_CHARGING, "critical")])

    def read():
        x = next(readings)
        if isinstance(x, Exception):
            raise x
        return x

    slept, now = [], [1000.0]

    def sleep(s):
        slept.append(s)
        now[0] += s

    prog = tmp_path / "progress.jsonl"
    r = phase3.wait_until_cool(prog, 99, "h" * 64, read=read, sleep=sleep, clock=lambda: now[0], procs=lambda: [])
    assert r["met"] is True and r["polls"] == 4 and r["waited_s"] == 180.0 and slept == [60, 60, 60]
    assert r["at_start"]["battery"]["state"].startswith("charged") and r["at_start"]["thermal_state"] == "nominal"
    assert r["first_reading"]["why"][0].startswith("battery charging")
    lines = [json.loads(x) for x in prog.read_text().splitlines()]
    assert [x["done"] for x in lines] == [0, 0, 0, 1] and {x["check"] for x in lines} == {"3.7:cool-wait"}
    assert all(set(phase3.PROGRESS_FIELDS) <= set(x) for x in lines)  # the 3.0c fields, so a watcher can read them
    assert "reading failed" in lines[2]["why"][0]
    assert phase3.COOL_POLL_S == 60


def test_quiet_marker_exists_only_inside_and_is_removed_on_error(tmp_path):
    q = tmp_path / "runs" / "QUIET-3.7"
    with phase3.quiet_marker(q, 5, "test"):
        assert json.loads(q.read_text())["pid"] == phase3.os.getpid()
    assert not q.exists()
    with pytest.raises(ValueError):
        with phase3.quiet_marker(q, 5, "test"):
            raise ValueError("boom")
    assert not q.exists()


def test_formal_call_waits_for_cool_before_3_7_and_records_it(tmp_path, monkeypatch):
    h = "a" * 64
    monkeypatch.setattr(phase3, "preflight", lambda todo, formal: {"source_hash": h, "addon_hash": h})
    monkeypatch.setattr(phase3, "build_state", lambda: {"source_hash": h, "addon_hash": h})  # 3.7: the same build
    monkeypatch.setattr(phase3, "load_attempts", lambda *a: {"checks": {}})
    monkeypatch.setattr(phase3.seedlib, "check_fresh", lambda *a, **k: None)
    monkeypatch.setattr(phase3, "fast_test_seeds", lambda: set())
    monkeypatch.setattr(phase3, "gate", lambda *a, **k: {"ok": True, "failed": [], "items": {}, "seconds": 0})
    attempts = []
    monkeypatch.setattr(phase3, "record_attempt", lambda cid, rec, *a, **k: attempts.append(cid))
    q = tmp_path / "QUIET-3.7"
    monkeypatch.setattr(phase3, "QUIET", q)
    monkeypatch.setattr(phase3, "COOL_POLL_S", 0)
    monkeypatch.setattr(phase3, "other_heavy_processes", lambda: [])
    readings = iter([_snap(_CHARGING, "fair"), _snap(_CHARGING, "nominal"), _snap(_NOT_CHARGING, "nominal")])
    calls = []
    monkeypatch.setattr(phase3, "_cool_reading", lambda: (calls.append("read"), next(readings))[1])
    seen = {}

    def c_3_7(self):
        calls.append("3.7")
        seen["quiet_during_run"] = q.exists()
        return {"ok": True, "measured": {}, "counts": {}, "artifacts": {}}

    def c_3_18(self):
        calls.append("3.18")
        seen["quiet_during_3_18"] = q.exists()
        return {"ok": True, "measured": {}, "counts": {}, "artifacts": {}}

    monkeypatch.setattr(phase3.Phase3, "c_3_7", c_3_7)
    monkeypatch.setattr(phase3.Phase3, "c_3_18", c_3_18)
    v, code = phase3.run(only=["3.18", "3.7"], out_dir=tmp_path, run_seed=99)
    assert code == 0 and calls == ["read", "read", "read", "3.7", "3.18"]  # 3.7, only after the third reading
    assert seen == {"quiet_during_run": True, "quiet_during_3_18": False} and not q.exists()
    sc = v["checks"]["3.7"]["start_conditions"]
    assert sc["met"] is True and sc["polls"] == 3 and sc["at_start"]["thermal_state"] == "nominal"
    assert sc["at_start"]["battery"]["charging"] is False and "start_conditions" not in v["checks"]["3.18"]
    on_disk = json.loads((tmp_path / "verify.json").read_text())
    assert on_disk["checks"]["3.7"]["start_conditions"]["met"] is True
    waits = [json.loads(x) for x in (tmp_path / "progress.jsonl").read_text().splitlines()
             if json.loads(x)["check"] == "3.7:cool-wait"]
    assert [x["done"] for x in waits] == [0, 0, 1]


def test_dev_call_does_not_wait_for_cool(tmp_path, monkeypatch):
    h = "a" * 64
    monkeypatch.setattr(phase3, "preflight", lambda todo, formal: {"source_hash": h, "addon_hash": h})
    monkeypatch.setattr(phase3, "REGISTER", tmp_path / "seeds-dev.jsonl")
    q = tmp_path / "QUIET-3.7"
    monkeypatch.setattr(phase3, "QUIET", q)
    monkeypatch.setattr(phase3, "_cool_reading", lambda: pytest.fail("a dev call read the start conditions"))
    monkeypatch.setattr(phase3.Phase3, "c_3_7", lambda self: {"ok": True, "measured": {}, "counts": {},
                                                               "artifacts": {}})
    v, code = phase3.run(only=["3.7"], out_dir=tmp_path, dev=True, run_seed=4242)
    assert code == 0 and "start_conditions" not in v["checks"]["3.7"] and not q.exists()


def test_3_7_label_and_mark_read_f_from_config():
    from vespasian.config import FROZEN
    assert FROZEN["f"] == 800
    assert phase3.T["3.7"]["min_decisions_per_s"] == FROZEN["f"]
    assert f"F = {FROZEN['f']} decisions/s" in phase3.TITLES["3.7"] and "started cool" in phase3.TITLES["3.7"]
