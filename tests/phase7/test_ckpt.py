"""Check 7.1: checkpoints can't be corrupted (vespasian/ops/ckpt.py). Part A. Written before the code.

Interface:
    ckpt.FORMAT = "vespasian-rolling/1"
    ckpt.NoValidCheckpoint (RuntimeError)
    ckpt.sha256_file(path) -> hex str
    ckpt.RollingStore(dir, keep=3)
        .write(payload: dict) -> {"seq", "path", "sha256", "bytes", "time", "run_time_s", "config_hash"}
            payload must hold "config_hash" (str) or ValueError (7.9: the hash is stamped into every checkpoint);
            "run_time_s" is copied into the sidecar when present. The data file ckpt-<seq:08d>.pt is written to a
            temporary file, flushed, fsynced and renamed; then the sidecar ckpt-<seq:08d>.json {"format", "seq",
            "sha256", "bytes", "time", "run_time_s", "config_hash"} is written the same way. A checkpoint is valid
            only if its sidecar exists and the data file's size and sha256 equal the sidecar's. seq = 1 + the
            highest seq of any ckpt file on disk (valid, invalid or a leftover temporary file
            ckpt-<seq>.pt.tmp-<pid>): a number is never reused. After a write the
            `keep` newest valid checkpoints stay; older ones, invalid ones older than the newest valid, and stray
            temporary files are deleted.
        .valid() -> [sidecar dicts + "path"], newest first, each verified (size and sha256)
        .verify(seq) -> bool
        .latest() -> (sidecar dict, payload) of the newest checkpoint that verifies and loads
            (torch.load(weights_only=True)); raises NoValidCheckpoint when there is none
    python -m vespasian.ops.ckpt write-loop DIR --mb MB --seed S [--keep 3]
        writes checkpoints forever (payload: seeded random float32 tensors of about MB megabytes, "n", and
        "config_hash": "test"); prints "BEGIN <seq>" before and "END <seq> <seconds>" after each write, flushed
    python -m vespasian.ops.ckpt latest DIR
        prints {"seq", "sha256", "ok": true} of the newest valid checkpoint (exit 0), or {"ok": false} (exit 1)
"""
from __future__ import annotations

import json
import os
import random
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
import torch

ROOT = Path(__file__).resolve().parents[2]


def _payload(n: int, numel: int = 50_000) -> dict:
    g = torch.Generator().manual_seed(n)
    return {"config_hash": "h", "n": n, "run_time_s": 10.0 * n,
            "weights": {"w": torch.randn(numel, generator=g), "b": torch.arange(10, dtype=torch.float32) + n}}


def _store(tmp_path, keep=3):
    from vespasian.ops import ckpt

    return ckpt.RollingStore(tmp_path / "rolling", keep=keep)


def test_write_then_latest_round_trips_and_keeps_three(tmp_path):
    from vespasian.ops import ckpt

    st = _store(tmp_path)
    metas = [st.write(_payload(i)) for i in range(1, 6)]
    assert [m["seq"] for m in metas] == [1, 2, 3, 4, 5]
    assert [v["seq"] for v in st.valid()] == [5, 4, 3]
    meta, got = st.latest()
    assert meta["seq"] == 5 and got["n"] == 5 and meta["config_hash"] == "h" and meta["run_time_s"] == 50.0
    assert torch.equal(got["weights"]["w"], _payload(5)["weights"]["w"])
    assert meta["sha256"] == ckpt.sha256_file(meta["path"])
    names = sorted(p.name for p in (tmp_path / "rolling").iterdir())
    assert names == [f"ckpt-{i:08d}.{ext}" for i in (3, 4, 5) for ext in ("json", "pt")]


def test_the_config_hash_is_required(tmp_path):
    st = _store(tmp_path)
    with pytest.raises(ValueError):
        st.write({"n": 1})
    roll = tmp_path / "rolling"
    assert not roll.exists() or not list(roll.glob("ckpt-*.pt"))


def test_no_checkpoint_raises(tmp_path):
    from vespasian.ops import ckpt

    with pytest.raises(ckpt.NoValidCheckpoint):
        _store(tmp_path).latest()


@pytest.mark.parametrize("damage", ["truncate", "flip_byte", "drop_sidecar", "empty_file"])
def test_a_damaged_newest_checkpoint_is_skipped(tmp_path, damage):
    st = _store(tmp_path)
    for i in (1, 2, 3):
        st.write(_payload(i))
    pt = tmp_path / "rolling" / "ckpt-00000003.pt"
    if damage == "truncate":
        data = pt.read_bytes()
        pt.write_bytes(data[: len(data) // 2])
    elif damage == "flip_byte":
        data = bytearray(pt.read_bytes())
        data[len(data) // 2] ^= 0xFF
        pt.write_bytes(bytes(data))
    elif damage == "drop_sidecar":
        pt.with_suffix(".json").unlink()
    else:
        pt.write_bytes(b"")
    assert st.verify(3) is False
    meta, got = st.latest()
    assert meta["seq"] == 2 and got["n"] == 2


def test_sequence_numbers_are_never_reused(tmp_path):
    st = _store(tmp_path)
    st.write(_payload(1))
    st.write(_payload(2))
    (tmp_path / "rolling" / "ckpt-00000002.json").unlink()          # as if killed before the sidecar
    m = _store(tmp_path).write(_payload(3))
    assert m["seq"] == 3
    assert [v["seq"] for v in _store(tmp_path).valid()] == [3, 1]


def test_three_valid_are_kept_when_the_newest_write_failed(tmp_path):
    st = _store(tmp_path)
    for i in (1, 2, 3, 4):
        st.write(_payload(i))
    roll = tmp_path / "rolling"
    (roll / "ckpt-00000005.pt.tmp-99999").write_bytes(b"partial")    # a writer killed mid-write
    assert [v["seq"] for v in st.valid()] == [4, 3, 2]
    st.write(_payload(6))
    assert [v["seq"] for v in st.valid()] == [6, 4, 3]
    assert not list(roll.glob("*.tmp*")), "stray temporary files are removed after a good write"


def test_latest_in_a_fresh_process(tmp_path):
    st = _store(tmp_path)
    for i in (1, 2):
        st.write(_payload(i))
    p = subprocess.run([sys.executable, "-m", "vespasian.ops.ckpt", "latest", str(tmp_path / "rolling")],
                       cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stderr
    out = json.loads(p.stdout)
    assert out["ok"] is True and out["seq"] == 2
    from vespasian.ops import ckpt

    assert out["sha256"] == ckpt.sha256_file(tmp_path / "rolling" / "ckpt-00000002.pt")


def _kill_during_write(tmp_path, trial: int, rng: random.Random) -> dict:
    d = tmp_path / f"trial{trial}"
    child = subprocess.Popen([sys.executable, "-u", "-m", "vespasian.ops.ckpt", "write-loop", str(d), "--mb", "8",
                              "--seed", str(trial)], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             text=True)
    try:
        last_dur, begun = None, None
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            line = child.stdout.readline()
            if not line:
                raise AssertionError("the writer ended on its own")
            parts = line.split()
            if parts[0] == "END":
                last_dur = float(parts[2])
            elif parts[0] == "BEGIN" and last_dur is not None and int(parts[1]) >= 4:
                begun = int(parts[1])
                time.sleep(rng.uniform(0.0, last_dur))
                os.kill(child.pid, signal.SIGKILL)          # the test's own child, by its pid
                break
        assert begun is not None, "no write to interrupt within 120 s"
    finally:
        if child.poll() is None:
            child.kill()
        child.wait()
    p = subprocess.run([sys.executable, "-m", "vespasian.ops.ckpt", "latest", str(d)], cwd=ROOT,
                       capture_output=True, text=True, timeout=120)
    out = json.loads(p.stdout)
    from vespasian.ops import ckpt

    valid = ckpt.RollingStore(d).valid()
    return {"begun": begun, "latest": out, "valid": [v["seq"] for v in valid],
            "sha_ok": out.get("ok") and out["sha256"] == ckpt.sha256_file(d / f"ckpt-{out['seq']:08d}.pt")}


def test_kill_9_during_checkpoint_writing_always_leaves_a_valid_checkpoint(tmp_path):
    """The fast-suite version of 7.1 (5 trials; `verify phase-7` runs the plan's 20): kill -9 at a random moment
    of a write; a fresh process loads a checkpoint whose checksum verifies, and it is the one being written, the
    one before it, or (if the kill landed after that write ended) a later one: a finished checkpoint is never lost; at most 3 valid checkpoints remain."""
    rng = random.Random(7_1)
    for trial in range(5):
        r = _kill_during_write(tmp_path, trial, rng)
        assert r["latest"]["ok"] is True, r
        assert r["sha_ok"], r
        assert r["latest"]["seq"] >= r["begun"] - 1, r           # a finished checkpoint is never lost
        assert 1 <= len(r["valid"]) <= 3, r


# ---- added with the code (Part A) -------------------------------------------------------------------------------
def test_never_more_than_keep_valid_checkpoints_at_any_moment(tmp_path):
    """While a new checkpoint is being written (data on disk, sidecar not yet) at most keep - 1 older valid ones
    remain, so a kill at that moment leaves at most 3 valid and at least 1."""
    st = _store(tmp_path)
    seen = []
    for i in range(1, 7):
        st.write(_payload(i), before_sidecar=lambda seq: seen.append([v["seq"] for v in st.valid()]))
    assert all(1 <= len(v) <= 2 for v in seen[2:]), seen
    assert [v["seq"] for v in st.valid()] == [6, 5, 4]


def test_witness_files_follow_their_checkpoints(tmp_path):
    st = _store(tmp_path)
    for i in range(1, 6):
        st.write(_payload(i), before_sidecar=lambda seq: st.witness_path(seq).write_text("{}"))
    roll = tmp_path / "rolling"
    assert sorted(p.name for p in roll.glob("witness-*")) == [f"witness-{i:08d}.json" for i in (3, 4, 5)]


def test_the_7_1b_job_passes_and_can_fail(tmp_path, monkeypatch):
    from vespasian.ops import ckpt

    assert ckpt.keep_three(tmp_path / "a")["ok"] is True
    monkeypatch.setattr(ckpt.RollingStore, "_prune", lambda self, keep: None)        # a store that never prunes
    r = ckpt.keep_three(tmp_path / "b")
    assert r["ok"] is False and r["problems"]


def test_the_7_1a_job_runs_a_real_kill(tmp_path):
    from vespasian.ops import ckpt

    rows = ckpt.run_checks(71, tmp_path, dev=True, trials=1)
    assert [r["id"] for r in rows] == ["7.1a", "7.1b"]
    assert all(r["pass"] for r in rows), rows
    assert rows[0]["measured"]["trials"] == 1
