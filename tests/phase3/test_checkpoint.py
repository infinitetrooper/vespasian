"""The clean formal run's stop rule (user decision 2026-12-16, decisions.md row "Phase 3 clean formal run: stop at the
next 100,000 checkpoint"): a failure stops the run at the next 100,000-situation checkpoint, so a few more problems
are gathered first; a capped quantity stops it only above 1.5x its cap, at a checkpoint. Written before the code;
fake progress lines, nothing is run."""
from __future__ import annotations

import json

from vespasian.verify import problems as problemslib
from vespasian.verify.checkpoint import Checkpoints


def _line(check, seed, done, situations=None, mismatches=0, errors=0):
    x = {"time": 1.0, "check": check, "run_seed": seed, "done": done, "target": 10, "mismatches": mismatches,
         "errors": errors, "rate_per_s": 0.0, "build_hash": "h"}
    if situations is not None:
        x["situations"] = situations
    return x


def _append(path, *lines):
    with path.open("a") as f:
        for x in lines:
            f.write(json.dumps(x) + "\n")


def test_no_failure_never_stops(tmp_path):
    prog, stop = tmp_path / "progress.jsonl", tmp_path / "STOP"
    c = Checkpoints(prog, stop)
    c.track("3.14a/0", 5)
    for done in (50_000, 150_000, 450_000):
        _append(prog, _line("3.14a/0", 5, done))
        assert c.poll() is None
    assert c.total == 450_000 and not stop.exists() and c.stopped is None


def test_a_mismatch_stops_at_the_next_checkpoint_not_at_once(tmp_path):
    prog, stop = tmp_path / "progress.jsonl", tmp_path / "STOP"
    c = Checkpoints(prog, stop)
    c.track("3.14a/0", 5)
    c.track("3.14a/50000", 5)
    _append(prog, _line("3.14a/0", 5, 120_000, mismatches=1))  # first mismatch at 120,000
    assert c.poll() is None and c.armed and c.stop_at == 200_000
    _append(prog, _line("3.14a/0", 5, 150_000, mismatches=3), _line("3.14a/50000", 5, 40_000, mismatches=3))
    assert c.poll() is None and not stop.exists()  # 190,000: not yet
    _append(prog, _line("3.14a/50000", 5, 52_000, mismatches=4))  # 202,000
    s = c.poll()
    assert s is not None and s["checkpoint"] == 200_000 and s["total"] == 202_000 and stop.exists()
    assert json.loads(stop.read_text())["checkpoint"] == 200_000
    assert c.poll() is s  # stopped once


def test_untracked_lines_and_situations_field(tmp_path):
    prog, stop = tmp_path / "progress.jsonl", tmp_path / "STOP"
    c = Checkpoints(prog, stop)
    c.track("3.2/b0/s0", 7)
    # another call's line (other seed) is ignored; a games line counts its `situations`, not its games
    _append(prog, _line("3.2/b0/s0", 8, 40, situations=99_000, mismatches=5), _line("3.2/b0/s0", 7, 3, situations=2_500))
    assert c.poll() is None and c.total == 2_500 and not c.armed


def test_a_failed_check_arms_the_stop(tmp_path):
    prog, stop = tmp_path / "progress.jsonl", tmp_path / "STOP"
    c = Checkpoints(prog, stop)
    c.track("x", 1)
    _append(prog, _line("x", 1, 30_000))
    c.poll()
    c.arm("3.1a: fail")
    assert c.stop_at == 100_000
    _append(prog, _line("x", 1, 100_000))
    assert c.poll()["reasons"] == ["3.1a: fail"]


def test_a_cap_stops_only_above_one_and_a_half_times_at_a_checkpoint(tmp_path):
    prog, stop = tmp_path / "progress.jsonl", tmp_path / "STOP"
    c = Checkpoints(prog, stop)
    c.track("x", 1)
    c.cap("3.12d", 0.014, 0.01)  # over the cap but under 1.5x: never a stop by itself
    for done in (90_000, 110_000, 250_000):
        _append(prog, _line("x", 1, done))
        assert c.poll() is None
    c.cap("3.12d", 0.016, 0.01)  # over 1.5x, but only judged at a checkpoint
    _append(prog, _line("x", 1, 280_000))
    assert c.poll() is None
    _append(prog, _line("x", 1, 301_000))
    s = c.poll()
    assert s is not None and s["checkpoint"] == 300_000 and "3.12d" in s["reasons"][0]


def test_problems_of_reads_examples_errors_caps_and_plain_failures():
    assert problemslib.problems_of("3.2a", {"status": "pass", "measured": {}}) == []
    rec = {"status": "fail", "measured": {"mismatches": 2, "examples": [
        {"type": "mismatch", "diffs": [{"field": "rolls", "ref": 10, "calc": 8}],
         "context": {"gameId": "cg36", "turn": 6, "move": "icywind"}},
        {"type": "error", "message": "reference speed: 4 random draws while reading speeds",
         "context": {"gameId": "cg37", "turn": 0, "part": "3.9b"}},
        {"type": "notComputed", "cause": "illusion"}]}}
    ps = problemslib.problems_of("3.2a", rec)
    assert [p["kind"] for p in ps] == ["mismatch", "error"]
    assert ps[0]["subject"] == "move=icywind field=rolls"
    assert ps[1]["pattern"] == "reference speed: N random draws while reading speeds" and ps[1]["subject"] == "part=3.9b"
    other = problemslib.problems_of("3.2a", {"status": "fail", "measured": {"examples": [
        {"type": "error", "message": "reference speed: 8 random draws while reading speeds", "context": {"part": "3.9b"}}]}})
    assert other[0]["signature_id"] == ps[1]["signature_id"]  # repeats group together
    cap = problemslib.problems_of("3.12d", {"status": "fail", "measured": {"share_toward_cap": 0.02}})
    assert [p["kind"] for p in cap] == ["cap"]
    plain = problemslib.problems_of("3.14b", {"status": "fail", "measured": {"below": {"move:growth": 3}, "needed": 6}})
    assert plain[0]["kind"] == "fail" and plain[0]["subject"] == "below"
    err = problemslib.problems_of("3.4c", {"status": "error", "error": "JobError: node failed (exit 1)"})
    assert err[0]["kind"] == "error" and err[0]["subject"] == "JobError"
