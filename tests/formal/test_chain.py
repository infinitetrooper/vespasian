"""The formal chain's pure parts (tools/formal/chain.py; user decision 2026-12-21, the five cuts to the formal schedule).
Written before the code.

    provisional_k(metrics_path, window=(120, 900)) -> {"k", "updates_per_hour", "arithmetic", ...}
        the steady-state rate of a system trial: updates whose training_s is in the window, (n - 1) x 3600 / (last -
        first) updates per hour of training time; K = 2 x that rate rounded to whole updates (halves up), so K is even
        like every K 5.11 can measure (a whole number of updates x 2).
    except_ids(all_ids, drop) -> the ids in order, without drop (verify has --only and no exclude flag)
    k_decision(provisional, measured) -> "match" | "differs"
    steps() -> the chain's step ids in order; every K-dependent step after the soak's first hour, the timing block
        last, nothing that deletes runs/ or launches.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _chain():
    spec = importlib.util.spec_from_file_location("formal_chain", ROOT / "tools" / "formal" / "chain.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_provisional_k_is_even_and_from_the_steady_window(tmp_path):
    c = _chain()
    p = tmp_path / "metrics.jsonl"
    times = [47.0, 70.0, 100.0] + [130.0 + 40.0 * i for i in range(20)] + [950.0]   # 130 ... 890 in the window
    p.write_text("\n".join(json.dumps({"update": i, "training_s": t}) for i, t in enumerate(times)) + "\n")
    r = c.provisional_k(p, window=(120.0, 900.0))
    assert r["updates_in_window"] == 20
    assert r["updates_per_hour"] == pytest.approx(19 * 3600 / 760.0)      # 90.0
    assert r["k"] == 180 and r["k"] % 2 == 0


def test_provisional_k_rounds_whole_updates_halves_up(tmp_path):
    c = _chain()
    p = tmp_path / "metrics.jsonl"
    # a steady rate of 86.6 updates per training hour -> 87 whole updates -> K 174
    dt = 3600.0 / 86.6
    times = [200.0 + dt * i for i in range(3)]
    p.write_text("\n".join(json.dumps({"update": i, "training_s": t}) for i, t in enumerate(times)) + "\n")
    assert c.provisional_k(p, window=(120.0, 900.0))["k"] == 174


def test_except_ids_and_k_decision():
    c = _chain()
    assert c.except_ids(["a", "b", "reg", "exit"], {"b", "exit"}) == ["a", "reg"]
    assert c.k_decision(174, 174) == "match"
    assert c.k_decision(174, 172) == "differs"


def test_step_order():
    c = _chain()
    s = c.step_ids()
    assert s.index("5.5") < s.index("soak") and s.index("prepare-config") < s.index("soak")
    assert s.index("soak") < s.index("5.10-score") < s.index("phase-7") < s.index("9.5-rejudge")
    timing = [x for x in s if x.startswith("timing:")]
    assert timing and s.index(timing[0]) > s.index("9.5-rejudge")
    assert s.index("timing:6.9") > s.index("soak")                 # 6.9 needs K
    assert all(x not in s for x in ("9.10", "launch", "cleanup"))  # manual, after the chain stops


def test_5_3_is_judged_right_after_the_soak_and_5_4_is_not_chained():
    """User decision 2026-12-21, "yes, judge 5.3 from the soak and move 5.4": 5.3a-c are read from the soak's hour 2
    by a step right after the soak (before phase-7); 5.4 is run by hand beside 5.5; the timing block is 3.7 (+3.18),
    4.16, 6.9 (and 8.7a/b only with Phase 8)."""
    c = _chain()
    s = c.step_ids()
    assert s.index("5.3-from-soak") == s.index("soak") + 1
    assert s.index("5.3-from-soak") < s.index("phase-7")
    assert "timing:5.3" not in s and "timing:5.4" not in s and not any("5.4" in x for x in s)
    assert [x for x in s if x.startswith("timing:")] == ["timing:3.7", "timing:4.16", "timing:6.9", "timing:8.7a",
                                                          "timing:8.7b"]
    args = c.judge_5_3_args(Path("/co"))
    assert args == ["phase-5", "--only", "5.3a,5.3b,5.3c", "--soak", str(Path("/co") / "runs" / "phase-9" / "soak")]
    assert {"5.3a", "5.3b", "5.3c", "5.4"} <= c.NOT_IN_LANE["5"]           # the lane's phase-5 call leaves them out


def test_the_5_3_stop_message_names_the_rate_and_the_user():
    c = _chain()
    v = {"checks": {"5.3a": {"status": "fail", "measured": {"decisions_per_s": 212.4, "wall_decisions_per_s": 190.0,
                                                            "why": ["212.4 decisions/s of training time < 214 (5.3a)"]}},
                    "5.3b": {"status": "pass", "measured": {}}, "5.3c": {"status": "pass", "measured": {}}}}
    m = c.message_5_3(v)
    assert "212.4" in m and "214" in m and "user" in m and "5.3b pass" in m
    v["checks"]["5.3a"] = {"status": "pass", "measured": {"decisions_per_s": 230.0}}
    v["checks"]["5.3b"] = {"status": "fail", "measured": {"why": ["memory grew 6.00% over 20 minutes"]}}
    m = c.message_5_3(v)
    assert "5.3b fail" in m and "grew" in m
    assert "missing" in c.message_5_3(None)


A = "a" * 40
LOG = """2026-12-21T18:25:27 STEP lane-B:phase-5 START cmd=x
2026-12-21T18:25:27 STEP lane-B:phase-5 END SKIP dry-run
2026-12-21T18:54:46 STEP lane-B:phase-3-reruns START cmd=x
2026-12-21T21:23:04 STEP lane-B:phase-3-reruns END FAIL rc=1 hours=2.47 (2 = refused before running; see y)
2026-12-21T21:23:04 STEP lane-B:phase-5 START cmd=x
2026-12-21T23:00:00 STEP lane-B:phase-5 END PASS rc=0 hours=1.6 code_commit=AAA
2026-12-21T23:00:00 STEP lane-B:phase-4 START cmd=x
2026-12-22T01:00:00 STEP lane-B:phase-4 END PASS rc=0 hours=2.0 code_commit=AAA
2026-12-22T01:00:00 STEP lane-B:phase-6 START cmd=x
2026-12-22T02:00:00 STEP lane-B:phase-6 END PASS rc=0 hours=1.0 code_commit=AAA
""".replace("AAA", A)


def _same(commit):
    return []


def test_a_resume_past_the_lane_needs_every_lane_step_passed_and_none_running():
    """On resume (--from a step after the lane, e.g. 5.10-standalone) the lane is never run again. The chain starts
    only when each lane step's last END in chain.log is PASS, except the Phase 3 re-run step (replaced by the separate
    Illusion check, which the user confirms), and no lane command is still running."""
    c = _chain()
    assert c.last_ends(LOG)["lane-B:phase-5"] == "PASS"
    assert c.last_ends(LOG)["lane-B:phase-3-reruns"] == "FAIL"
    assert c.lane_problems(LOG, running=[], changes=_same) == []
    assert c.lane_problems(LOG.replace("phase-6 END PASS", "phase-6 END FAIL"), running=[], changes=_same)
    assert c.lane_problems("\n".join(LOG.splitlines()[:-1]), running=[], changes=_same)          # phase-6 has no END yet
    later_fail = LOG + "2026-12-22T03:00:00 STEP lane-B:phase-4 END FAIL rc=1\n"
    assert any("phase-4" in p for p in c.lane_problems(later_fail, running=[], changes=_same))
    assert any("still running" in p for p in c.lane_problems(LOG, running=["123 python -m vespasian.verify phase-6"],
                                                           changes=_same))
    assert "lane-B:phase-3-reruns" in c.LANE_REPLACED


def test_a_pass_of_other_code_or_of_unnamed_code_is_refused_by_step_name():
    """Review finding 2026-12-22: an old PASS says nothing about the code a resume would go on with."""
    c = _chain()
    assert c.end_records(LOG)["lane-B:phase-4"] == {"word": "PASS", "commit": A, "why_not": None}
    probs = c.lane_problems(LOG, running=[], changes=lambda commit: ["calc/core/src/lib.rs"])
    assert len(probs) == 3 and all("calc/core/src/lib.rs" in p for p in probs) and "lane-B:phase-4" in probs[1]
    # user decision 2026-12-22: a PASS of other code may be accepted, by name only; the other steps stay refused, a
    # running command always refuses, and the reason (for chain.log) names every file that differs
    left = c.lane_problems(LOG, running=[], changes=lambda commit: ["x"], confirmed=["lane-B:phase-4"])
    assert len(left) == 2 and not any("lane-B:phase-4" in p for p in left)
    assert len(c.lane_problems(LOG, running=["r"], changes=_same, confirmed=["lane-B:phase-4"])) == 1
    many = [f"engine/src/f{i}.js" for i in range(9)]
    why = c.lane_doubts(LOG, changes=lambda commit: many)["lane-B:phase-4"]
    assert A[:12] in why and all(f in why for f in many)
    assert c.lane_doubts(LOG, changes=_same) == {}
    old = LOG.replace(f"hours=2.0 code_commit={A}", "hours=2.0")
    (p,) = c.lane_problems(old, running=[], changes=_same)
    assert "lane-B:phase-4" in p and "no commit" in p and "--confirm-step" in p
    assert c.lane_problems(old, running=[], changes=_same, confirmed=["lane-B:phase-4"]) == []
    assert c.lane_problems(old, running=[], changes=_same, confirmed=["lane-B:phase-5"]) == [p]
    # tested with uncommitted changes, or the checkout moved while it ran: the commit does not name the code
    for extra in (" code_dirty=vespasian/x.py", f" code_commit_at_end={'b' * 40}"):
        (p,) = c.lane_problems(LOG.replace(f"hours=2.0 code_commit={A}", f"hours=2.0 code_commit={A}{extra}"),
                               running=[], changes=_same)
        assert "lane-B:phase-4" in p


def _git(root, *a):
    import subprocess

    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=root, check=True,
                          capture_output=True, text=True).stdout.strip()


def test_code_changes_and_the_commit_on_every_end_line(tmp_path, monkeypatch, capsys):
    import argparse

    c = _chain()
    root = tmp_path / "co"
    files = {"vespasian/a.py": "1", "engine/src/w.js": "1", "engine/test/w.test.js": "1", "calc/core/tests/t.rs": "1",
             "docs/x.md": "1", "tests/t.py": "1",
             "config/final-run-config.json": json.dumps({"config": {"k_updates": None, "ppo": {"lr": 1}}, "sources": {},
                                                         "unconfirmed": {"k_updates": "x"}})}
    for k, v in files.items():
        (root / k).parent.mkdir(parents=True, exist_ok=True)
        (root / k).write_text(v)
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "one")
    one = _git(root, "rev-parse", "HEAD")
    assert c.code_changes(one, root) == []
    for k in ("docs/x.md", "tests/t.py", "engine/test/w.test.js", "calc/core/tests/t.rs"):
        (root / k).write_text("2")
    # what prepare-config itself writes into the final configuration is not another code
    (root / "config/final-run-config.json").write_text(json.dumps(
        {"config": {"k_updates": 174, "ppo": {"lr": 1}, "calculator_build_hash": "h"}, "sources": {"k_updates": "p"},
         "unconfirmed": {}}))
    _git(root, "commit", "-qam", "docs, tests, K")
    assert c.code_changes(one, root) == []
    (root / "config/final-run-config.json").write_text(json.dumps({"config": {"k_updates": 174, "ppo": {"lr": 2}}}))
    (root / "engine/src/w.js").write_text("2")                       # not even committed: still other code
    (root / "vespasian/new.py").write_text("1")
    assert c.code_changes(one, root) == ["config/final-run-config.json", "engine/src/w.js", "vespasian/new.py"]
    assert c.code_changes("f" * 40, root) and c.code_changes("nonsense", root)
    # the log lines
    monkeypatch.setattr(c, "CHECKOUT", root)
    ch = c.Chain(argparse.Namespace(log_dir=str(tmp_path / "log"), dry_run=False))
    head = _git(root, "rev-parse", "HEAD")
    ch.log("STEP lane-B:phase-4 START cmd=x")
    ch.log("STEP lane-B:phase-4 END PASS rc=0")
    r = c.end_records(ch.log_path.read_text())["lane-B:phase-4"]
    assert r["word"] == "PASS" and r["commit"] == head and "vespasian/new.py" in r["why_not"]
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "two")
    ch.log("STEP lane-B:phase-5 START cmd=x")
    two = _git(root, "rev-parse", "HEAD")
    ch.log("STEP lane-B:phase-5 END PASS rc=0")
    assert c.end_records(ch.log_path.read_text())["lane-B:phase-5"] == {"word": "PASS", "commit": two, "why_not": None}
    ch.log("STEP lane-B:phase-6 START cmd=x")
    (root / "vespasian/a.py").write_text("3")
    _git(root, "commit", "-qam", "moved under the running step")
    ch.log("STEP lane-B:phase-6 END PASS rc=0")
    r = c.end_records(ch.log_path.read_text())["lane-B:phase-6"]
    assert r["commit"] == two and "changed while" in r["why_not"]


def test_running_lane_commands_are_found_in_ps_output():
    c = _chain()
    steps = [("lane-B:phase-5", ["phase-5", "--only", "5.0a,5.0b,reg"]), ("lane-B:phase-4", ["phase-4", "--only", "4.1"])]
    ps = ("  101 /x/.venv/bin/python -m vespasian.verify phase-5 --only 5.0a,5.0b,reg\n"
          "  102 /x/.venv/bin/python -m vespasian.verify phase-5 --only 5.4\n"            # the by-hand 5.4: not lane
          "  103 /x/.venv/bin/python -m vespasian.verify phase-5-attempt 1\n")
    found = c.lane_running(ps, steps)
    assert len(found) == 1 and found[0].startswith("lane-B:phase-5") and "101" in found[0]
    assert c.lane_running("", steps) == []


def test_finalize_needs_5_4_passed():
    c = _chain()
    assert c.check_passed({"checks": {"5.4": {"status": "pass"}}}, "5.4")
    assert not c.check_passed({"checks": {"5.4": {"status": "not_run"}}}, "5.4")
    assert not c.check_passed(None, "5.4")


class _StopChain:
    def __init__(self):
        self.logs = []

    def stop(self, why):
        raise SystemExit(why)

    def log(self, line):
        self.logs.append(line)


def _final_cfg(tmp_path, ppo):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "final-run-config.json").write_text(json.dumps({"config": {"ppo": ppo}, "unconfirmed": {}}))


def _attempt(tmp_path, k, passed, menu):
    d = tmp_path / "runs" / "phase-5" / f"attempt-{k}"
    d.mkdir(parents=True)
    (d / "result.json").write_text(json.dumps({"attempt": k, "formal": True, "passed": passed, "menu": menu}))


FIXED = {"lr": 3e-4, "entropy_coef": 0.01, "batch_size": 8192, "gae_lambda": 0.95}
ADAPTIVE = dict(FIXED, lr_schedule="adaptive", target_kl=0.015, lr_min=1e-5, lr_max=1e-3)


def test_prepare_config_checks_the_attempt_that_passed_with_its_adaptive_settings(tmp_path, monkeypatch):
    """The reviewer's scenario (2026-12-22): attempt 1 (fixed 3e-4) failed and attempt 3 passed with the adaptive rate;
    a configuration still on the fixed rate must stop the chain, not pass because it matches attempt 1."""
    c = _chain()
    monkeypatch.setattr(c, "CHECKOUT", tmp_path)
    _final_cfg(tmp_path, dict(FIXED))
    _attempt(tmp_path, 1, False, dict(FIXED))
    _attempt(tmp_path, 2, False, dict(FIXED, lr=1e-4))
    _attempt(tmp_path, 3, True, dict(ADAPTIVE))
    with pytest.raises(SystemExit, match="lr_schedule"):
        c.prepare_config(_StopChain(), 174)


def test_prepare_config_passes_when_the_configuration_holds_the_passing_settings(tmp_path, monkeypatch):
    c = _chain()
    monkeypatch.setattr(c, "CHECKOUT", tmp_path)
    monkeypatch.setattr("vespasian.ops.runcfg.live_builds", lambda root: {})
    _final_cfg(tmp_path, dict(ADAPTIVE))
    _attempt(tmp_path, 1, False, dict(FIXED))
    _attempt(tmp_path, 3, True, dict(ADAPTIVE))
    ch = _StopChain()
    c.prepare_config(ch, 174)
    assert any("prepare-config END PASS" in x for x in ch.logs)


def test_prepare_config_names_where_k_came_from():
    """A K measured by the standalone 5.10 (5.11) is not called provisional in the final configuration."""
    c = _chain()
    assert "5.11" in c.K_FROM_5_11 and "provisional" not in c.K_FROM_5_11 and "{k}" in c.K_FROM_5_11


def test_prepare_config_stops_when_no_attempt_passed(tmp_path, monkeypatch):
    c = _chain()
    monkeypatch.setattr(c, "CHECKOUT", tmp_path)
    _final_cfg(tmp_path, dict(FIXED))
    _attempt(tmp_path, 1, False, dict(FIXED))
    with pytest.raises(SystemExit, match="no formal 5.5 attempt has passed"):
        c.prepare_config(_StopChain(), 174)
