"""The trial of smaller steps and of more games per step (vespasian/bench/step_trial.py): the rules of its verdict, what each
copy changes, what it refuses, and the whole of it on a tiny run of MD V2's kind, killed in the middle."""
from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import signal
import subprocess
import sys
import time
from multiprocessing import shared_memory
from pathlib import Path

import pytest
import torch

from tests.v2.test_league_mix import v2_config
from vespasian.bench import step_trial as S
from vespasian.ops import ctl, run, runcfg

ROOT = Path(__file__).resolve().parents[2]
BATCH = 512


@pytest.mark.parametrize("rate,ci,want", [(0.53, (0.508, 0.552), "BETTER"), (0.529, (0.507, 0.551), "SAME"),
                                          (0.54, (0.499, 0.58), "SAME"), (0.50, (0.478, 0.522), "SAME"),
                                          (0.47, (0.448, 0.4999), "WORSE")])
def test_the_verdict(rate, ci, want):
    assert S.verdict(rate, ci) == want


def test_what_each_copy_changes_of_v2s_settings():
    ppo = run.trainer_options(v2_config())["ppo"]
    assert (ppo.target_kl, ppo.entropy_coef, ppo.batch_size, ppo.accumulate) == (0.015, 0.01, 8192, 1)

    def changed(arm):
        a, b = dataclasses.asdict(ppo), dataclasses.asdict(S.arm_ppo(ppo, arm))
        return {k: b[k] for k in a if a[k] != b[k]}
    assert changed("A") == {}
    assert changed("B") == {"target_kl": 0.005, "entropy_coef": 0.003}
    assert changed("C") == {"batch_size": 16384, "accumulate": 2}
    assert S.DECISIONS % 16384 == 0


def command(*args) -> list:
    return [sys.executable, "-m", "vespasian.bench.step_trial", *map(str, args)]


def tree(d: Path) -> dict:
    return {str(p.relative_to(d)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(d.rglob("*")) if p.is_file()}


@pytest.fixture(scope="module")
def stopped(tmp_path_factory) -> Path:
    """A tiny run of V2's kind that ended after one self-test."""
    rd = tmp_path_factory.mktemp("trial") / "run"
    rd.mkdir()
    runcfg.write(rd / "run-config.json", v2_config(pairs=4, dev_run={"batch": BATCH, "max_in_flight": 8, "max_checks": 1}))
    subprocess.run([sys.executable, "-m", "vespasian.ops.run", str(rd)], cwd=ROOT, check=True, capture_output=True, timeout=600)
    return rd


def test_refusals(stopped, tmp_path, monkeypatch, capsys):
    def refused(*args) -> str:
        assert S.main([str(x) for x in args]) == 2
        return capsys.readouterr().err
    assert "not a run folder" in refused(tmp_path)
    assert "only read" in refused(stopped, "--out", stopped / "trial")
    assert "multiple of 1,024" in refused(stopped, "--out", tmp_path / "o", "--decisions", 3 * BATCH)
    (tmp_path / "mine").mkdir()
    (tmp_path / "mine" / "notes.txt").write_text("x")
    assert "something else" in refused(stopped, "--out", tmp_path / "mine", "--decisions", 2 * BATCH)
    assert (tmp_path / "mine" / "notes.txt").is_file()
    monkeypatch.setattr(ctl, "processes", lambda: [("run", 1, stopped)])
    assert "a training run is going on" in refused(stopped, "--out", tmp_path / "o")


def test_the_whole_trial_goes_on_after_a_kill_and_leaves_the_run_alone(stopped, tmp_path):
    out, before = tmp_path / "trial", tree(stopped)
    args = command(stopped, "--out", out, "--decisions", 4 * BATCH, "--pairs", 2)
    log = tmp_path / "log"
    with open(log, "w") as fh:
        p = subprocess.Popen(args, cwd=ROOT, stdout=fh, stderr=fh, start_new_session=True)
        until = time.monotonic() + 600
        while not (out / "B" / "trainer" / "metrics.jsonl").is_file() and p.poll() is None and time.monotonic() < until:
            time.sleep(0.05)
        assert p.poll() is None, log.read_text()
        os.killpg(p.pid, signal.SIGKILL)                                   # A is done, B is under way
        p.wait()
    ring = json.loads((out / "B" / "trainer" / "ring.json").read_text())["name"]
    first = (out / "A" / "final.pt").stat().st_mtime_ns
    done = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=600)
    assert done.returncode == 0, done.stdout + done.stderr
    assert (out / "A" / "final.pt").stat().st_mtime_ns == first and tree(stopped) == before

    with pytest.raises(FileNotFoundError):                                 # the killed copy's memory was given back
        shared_memory.SharedMemory(name=ring, track=False)

    got = json.loads((out / "summary.json").read_text())
    assert {a: r["updates"] for a, r in got["arms"].items()} == {"A": 4, "B": 4, "C": 2}
    assert {k: m["games"] for k, m in got["matches"].items()} == dict.fromkeys(
        ("B-vs-A", "C-vs-A", "A-vs-start", "B-vs-start", "C-vs-start"), 4)
    assert "verdict" in got["matches"]["B-vs-A"] and "verdict" not in got["matches"]["B-vs-start"]
    assert "| C: more games per step | 2 |" in (out / "table.txt").read_text()
    start = torch.load(out / "start.pt", weights_only=True)
    for a, batch in (("A", BATCH), ("B", BATCH), ("C", 2 * BATCH)):
        rows = [json.loads(x) for x in (out / a / "trainer" / "metrics.jsonl").read_text().splitlines()]
        assert [r["samples"] for r in rows] == [batch] * got["arms"][a]["updates"]
        assert rows[0]["lr"] == start["state"]["lr"]                       # the save's rate, not the first one of a new run
        state = torch.load(out / a / "save.pt", weights_only=True)["state"]
        assert state["updates"] == start["state"]["updates"] + len(rows) and state["game_no"] > start["state"]["game_no"]
        assert all(Path(x).parent == out / "past" for x in state["paths"].values())

    other = subprocess.run([*args, "--pairs", "3"], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert other.returncode == 2 and "other settings" in other.stderr


def test_a_copy_goes_on_from_its_save_and_keeps_no_later_update(stopped, tmp_path, monkeypatch):
    """Stopped after its second save: the rows after it are dropped and the updates made again."""
    out = tmp_path / "trial"
    monkeypatch.setattr(S, "SAVE_EVERY_S", 0.0)
    monkeypatch.setattr(S, "MATCHES", ())
    monkeypatch.setattr(S, "ARMS", {"A": "today's settings"})
    args = [str(stopped), "--out", str(out), "--decisions", str(4 * BATCH), "--pairs", "1"]
    real, calls = S.refuse_live, []
    monkeypatch.setattr(S, "WATCH_EVERY_S", -1.0)

    def stop_at_the_third():
        calls.append(1)
        if len(calls) == 4:                                                # (one at the start, then one an update)
            raise S.Refused("a run has started")
        real()
    monkeypatch.setattr(S, "refuse_live", stop_at_the_third)
    assert S.main(args) == 2
    at, log = torch.load(out / "A" / "save.pt", weights_only=True), out / "A" / "trainer" / "metrics.jsonl"
    assert (at["done"], at["rows"]) == (2, 2) and len(log.read_text().splitlines()) == 3
    monkeypatch.setattr(S, "refuse_live", real)
    assert S.main(args) == 0
    assert len(log.read_text().splitlines()) == 4 and torch.load(out / "A" / "save.pt", weights_only=True)["done"] == 4
