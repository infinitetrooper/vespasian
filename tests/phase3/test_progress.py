"""Check 3.0c (written before the code): long runs are watched through runs/phase-3/progress.jsonl.

vespasian/calc/progress.py:
    FIELDS = ("time", "check", "run_seed", "done", "target", "mismatches", "errors", "rate_per_s", "build_hash")
    ProgressWriter(path, check, run_seed, target, build_hash, every_s=60, clock=time.time)
        .update(done, mismatches=0, errors=0)   appends a line when every_s seconds have passed since the last
        .close(done, mismatches=0, errors=0)    always appends a final line
    read(path, check=None) -> list[dict]
    watched(path, check, started, ended, max_gap_s=300) -> (ok: bool, reasons: list[str])
        ok only if the first line is within max_gap_s of `started`, no two lines are more than max_gap_s
        apart, and the last line is within max_gap_s of `ended`.
The Node harnesses write the same lines (engine/src/calc/progress.js).
"""
from __future__ import annotations

import json


class FakeClock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


def test_writer_lines_have_every_field_and_respect_the_interval(tmp_path):
    from vespasian.calc.progress import FIELDS, ProgressWriter, read

    clock = FakeClock()
    p = tmp_path / "progress.jsonl"
    w = ProgressWriter(p, "3.14a", run_seed=42, target=5_000_000, build_hash="ab" * 32, every_s=60, clock=clock)
    w.update(10)
    clock.t += 30
    w.update(20)  # under 60 s since the first line: no new line
    clock.t += 31
    w.update(30, mismatches=0, errors=0)
    clock.t += 5
    w.close(40)
    lines = read(p)
    assert [x["done"] for x in lines] == [10, 30, 40]
    for x in lines:
        assert set(FIELDS) <= set(x)
        assert x["check"] == "3.14a" and x["target"] == 5_000_000 and x["run_seed"] == 42
    for raw in p.read_text().splitlines():
        json.loads(raw)


def test_watched_finds_gaps(tmp_path):
    from vespasian.calc.progress import watched

    p = tmp_path / "progress.jsonl"
    rows = [{"time": t, "check": "3.14a", "run_seed": 1, "done": i, "target": 9, "mismatches": 0, "errors": 0,
             "rate_per_s": 1.0, "build_hash": "x"} for i, t in enumerate([100, 160, 220, 280])]
    p.write_text("".join(json.dumps(r) + "\n" for r in rows))
    ok, reasons = watched(p, "3.14a", started=90, ended=300)
    assert ok, reasons
    ok, reasons = watched(p, "3.14a", started=90, ended=900)
    assert not ok and reasons
    gap = rows[:2] + [dict(rows[2], time=700)]
    p.write_text("".join(json.dumps(r) + "\n" for r in gap))
    ok, reasons = watched(p, "3.14a", started=90, ended=710)
    assert not ok


def test_node_writer_writes_the_same_lines(tmp_path):
    """Added in U1: engine/src/calc/progress.js (the Node harnesses' writer) writes lines Python reads and
    checks with the same rules: every field, the same interval, a final line."""
    import subprocess
    from pathlib import Path

    from vespasian.calc.progress import FIELDS, read, watched

    root = Path(__file__).resolve().parents[2]
    p = tmp_path / "progress.jsonl"
    script = f"""
const {{ProgressWriter, FIELDS}} = require({json.dumps(str(root / 'engine/src/calc/progress.js'))});
let t = 1000;
const w = new ProgressWriter({json.dumps(str(p))}, {{check: '3.14a', runSeed: 42, target: 90, buildHash: 'x',
  everyS: 60, clock: () => t}});
w.update(10); t += 30; w.update(20); t += 31; w.update(30, {{mismatches: 0, errors: 0}}); t += 5; w.close(40);
process.stdout.write(JSON.stringify(FIELDS));
"""
    out = subprocess.run(["node", "-e", script], cwd=root, capture_output=True, text=True, check=True).stdout
    assert tuple(json.loads(out)) == FIELDS
    lines = read(p)
    assert [x["done"] for x in lines] == [10, 30, 40]
    for x in lines:
        assert set(FIELDS) <= set(x) and x["check"] == "3.14a" and x["run_seed"] == 42 and x["target"] == 90
    ok, reasons = watched(p, "3.14a", started=1000, ended=1066)
    assert ok, reasons
