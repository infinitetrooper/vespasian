"""Check 7.1: rolling checkpoints that a crash can never corrupt [A11, A13].

A rolling checkpoint is two files in the run's `rolling/` folder:

    ckpt-<seq:08d>.pt     the payload (torch.save of a dict: the trainer's weights and optimiser state, the league
                          document, the training segment in progress, the run time, the configuration hash)
    ckpt-<seq:08d>.json   its sidecar {"format", "seq", "sha256", "bytes", "time", "run_time_s", "config_hash"}

Both are written the same crash-safe way: into a temporary file beside the target (`<name>.tmp-<pid>`), flushed,
fsynced, renamed over the target, and then the folder itself is fsynced so the rename is on disk. The sidecar is
written only after the data file is complete, so a kill at any moment leaves either a complete checkpoint (data and
sidecar agree) or one without a valid sidecar, which is never loaded. A checkpoint counts as valid only if its sidecar
exists and the data file's size and sha256 equal the sidecar's.

Sequence numbers are never reused: the next one is 1 + the highest number of any checkpoint file on disk (valid,
invalid, or a leftover temporary file of a killed writer). After each write the `keep` (3) newest valid checkpoints
stay; every older one, every invalid one and every stray temporary file is deleted (and a witness file of a deleted
checkpoint with it, see loop.py's witness option).

    FORMAT, NoValidCheckpoint, sha256_file(path)
    RollingStore(dir, keep=3)
        .write(payload, before_sidecar=None) -> sidecar dict + "path"
            payload must hold "config_hash" (a non-empty str) or ValueError (7.9: every checkpoint is stamped).
            before_sidecar(seq), when given, runs after the data file is on disk and before its sidecar is written
            (the loop writes its witness file there, so a valid checkpoint always has its witness).
        .next_seq() -> the number the next write will use
        .valid() -> [sidecar + "path"], newest first, each verified (size and sha256)
        .verify(seq) -> bool
        .latest() -> (sidecar + "path", payload) of the newest checkpoint that verifies and loads
                     (torch.load(weights_only=True)); NoValidCheckpoint when there is none

Command line (used by the 7.1 kill test, which kills the writer with SIGKILL at random moments):
    python -m vespasian.ops.ckpt write-loop DIR --mb MB --seed S [--keep 3]
        writes checkpoints forever; each payload is seeded random float32 tensors of about MB megabytes, "n" and
        "config_hash": "test"; prints "BEGIN <seq>" before and "END <seq> <seconds>" after each write, flushed
    python -m vespasian.ops.ckpt latest DIR
        prints {"seq", "sha256", "ok": true} of the newest valid checkpoint (exit 0), or {"ok": false} (exit 1)
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import sys
import time
from pathlib import Path

FORMAT = "vespasian-rolling/1"
_NAME = re.compile(r"^ckpt-(\d{8})\.(pt|json)(\.tmp-\d+)?$")
_WITNESS = re.compile(r"^witness-(\d{8})\.json(\.tmp-\d+)?$")
_CHUNK = 1 << 20


class NoValidCheckpoint(RuntimeError):
    """The rolling folder holds no checkpoint whose checksum verifies and whose payload loads."""


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            b = fh.read(_CHUNK)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def _fsync_dir(d: Path) -> None:
    fd = os.open(str(d), os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _atomic_bytes(path: Path, data: bytes) -> None:
    """Write `data` to a temporary file beside `path`, flush, fsync, rename over `path`, fsync the folder."""
    tmp = path.with_name(f"{path.name}.tmp-{os.getpid()}")
    try:
        with open(tmp, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()
    _fsync_dir(path.parent)


class RollingStore:
    def __init__(self, dir, keep: int = 3):
        if isinstance(keep, bool) or not isinstance(keep, int) or keep < 1:
            raise ValueError(f"keep must be a positive integer, got {keep!r}")
        self.dir = Path(dir)
        self.keep = keep

    # ---- names --------------------------------------------------------------------------------------------------
    def data_path(self, seq: int) -> Path:
        return self.dir / f"ckpt-{int(seq):08d}.pt"

    def sidecar_path(self, seq: int) -> Path:
        return self.dir / f"ckpt-{int(seq):08d}.json"

    def witness_path(self, seq: int) -> Path:
        return self.dir / f"witness-{int(seq):08d}.json"

    def write_witness(self, seq: int, obj) -> Path:
        """witness-<seq>.json (loop.py's witness option), written the same crash-safe way; pruned with its checkpoint."""
        p = self.witness_path(seq)
        _atomic_bytes(p, (json.dumps(obj, sort_keys=True) + "\n").encode())
        return p

    def _entries(self) -> list:
        if not self.dir.is_dir():
            return []
        out = []
        for p in self.dir.iterdir():
            m = _NAME.match(p.name)
            if m:
                out.append((int(m.group(1)), m.group(2), m.group(3) is not None, p))
        return out

    def next_seq(self) -> int:
        """1 + the highest sequence number of any checkpoint file on disk (valid, invalid or temporary)."""
        return 1 + max((seq for seq, _, _, _ in self._entries()), default=0)

    # ---- reading ------------------------------------------------------------------------------------------------
    def _sidecar(self, seq: int) -> dict | None:
        sp = self.sidecar_path(seq)
        try:
            d = json.loads(sp.read_text())
        except (OSError, ValueError):
            return None
        if not isinstance(d, dict) or d.get("format") != FORMAT or d.get("seq") != seq:
            return None
        if not isinstance(d.get("sha256"), str) or isinstance(d.get("bytes"), bool) \
                or not isinstance(d.get("bytes"), int):
            return None
        return d

    def _verified(self, seq: int) -> dict | None:
        d = self._sidecar(seq)
        if d is None:
            return None
        dp = self.data_path(seq)
        try:
            size = dp.stat().st_size
        except OSError:
            return None
        if size != d["bytes"]:
            return None
        try:
            if sha256_file(dp) != d["sha256"]:
                return None
        except OSError:
            return None
        return dict(d, path=str(dp))

    def verify(self, seq: int) -> bool:
        return self._verified(int(seq)) is not None

    def valid(self) -> list:
        seqs = sorted({seq for seq, ext, tmp, _ in self._entries() if ext == "json" and not tmp}, reverse=True)
        out = []
        for s in seqs:
            v = self._verified(s)
            if v is not None:
                out.append(v)
        return out

    def latest(self):
        import torch

        for v in self.valid():
            try:
                payload = torch.load(v["path"], map_location="cpu", weights_only=True)
            except Exception:           # noqa: BLE001  a checkpoint that does not load is skipped, never used
                continue
            return v, payload
        raise NoValidCheckpoint(f"no valid rolling checkpoint in {self.dir}")

    # ---- writing ------------------------------------------------------------------------------------------------
    def write(self, payload: dict, before_sidecar=None) -> dict:
        import torch

        if not isinstance(payload, dict):
            raise ValueError("a checkpoint payload is a dict")
        h = payload.get("config_hash")
        if not isinstance(h, str) or not h:
            raise ValueError("a rolling checkpoint must carry the run configuration's hash (payload['config_hash'], "
                             "check 7.9)")
        self.dir.mkdir(parents=True, exist_ok=True)
        seq = self.next_seq()
        buf = io.BytesIO()
        torch.save(payload, buf)
        data = buf.getvalue()
        digest = hashlib.sha256(data).hexdigest()
        _atomic_bytes(self.data_path(seq), data)
        # the new checkpoint is not valid until its sidecar exists: make room first, so that at no moment (a kill
        # included) more than `keep` valid checkpoints are on disk, and at least one always is
        self._prune(max(self.keep - 1, 1))
        if before_sidecar is not None:
            before_sidecar(seq)
        rt = payload.get("run_time_s")
        side = {"format": FORMAT, "seq": seq, "sha256": digest, "bytes": len(data), "time": time.time(),
                "run_time_s": float(rt) if isinstance(rt, (int, float)) and not isinstance(rt, bool) else None,
                "config_hash": h}
        _atomic_bytes(self.sidecar_path(seq), (json.dumps(side, sort_keys=True) + "\n").encode())
        self._prune(self.keep)
        return dict(side, path=str(self.data_path(seq)))

    def _prune(self, keep: int) -> None:
        """Delete every checkpoint older than the `keep` newest valid ones (valid or not), every temporary file and
        the witness files that go with deleted checkpoints. A file newer than the newest valid checkpoint (one being
        written) is left alone."""
        kept = {v["seq"] for v in self.valid()[:keep]}
        newest = max(kept, default=0)
        for seq, _ext, tmp, p in self._entries():
            if tmp or (seq not in kept and seq <= newest):
                p.unlink(missing_ok=True)
        for p in self.dir.iterdir():
            m = _WITNESS.match(p.name)
            if m and (m.group(2) is not None or (int(m.group(1)) not in kept and int(m.group(1)) <= newest)):
                p.unlink(missing_ok=True)
        _fsync_dir(self.dir)


# ---------------------------------------------------------------------------------------------- verify jobs (7.1)
def _result(cid: str, ok: bool, measured, threshold) -> dict:
    return {"id": cid, "pass": bool(ok), "measured": measured, "threshold": threshold}


def kill_trial(d, seed: int, mb: float = 8.0, rng=None, min_seq: int = 4, timeout_s: float = 120.0,
               record_pid=None) -> dict:
    """One 7.1a trial: start a writer child (`write-loop`), wait for its write number `min_seq` (or later) to BEGIN,
    sleep a random part of the last write's duration, SIGKILL the child (this trial's own child, by its pid), then
    load the newest checkpoint in a fresh process (`latest`). -> {"begun", "latest", "valid", "sha_ok", "ok"}"""
    import random
    import signal
    import subprocess

    rng = rng or random.Random(seed)
    d = Path(d)
    root = Path(__file__).resolve().parents[2]
    child = subprocess.Popen([sys.executable, "-u", "-m", "vespasian.ops.ckpt", "write-loop", str(d), "--mb",
                              str(mb), "--seed", str(seed)], cwd=root, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, text=True)
    if record_pid is not None:
        record_pid(child.pid, "7.1a checkpoint writer child")
    begun, last_dur = None, None
    try:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            line = child.stdout.readline()
            if not line:
                break
            parts = line.split()
            if parts[0] == "END":
                last_dur = float(parts[2])
            elif parts[0] == "BEGIN" and last_dur is not None and int(parts[1]) >= min_seq:
                begun = int(parts[1])
                time.sleep(rng.uniform(0.0, last_dur))
                os.kill(child.pid, signal.SIGKILL)
                break
    finally:
        if child.poll() is None:
            child.kill()
        child.wait()
    p = subprocess.run([sys.executable, "-m", "vespasian.ops.ckpt", "latest", str(d)], cwd=root,
                       capture_output=True, text=True, timeout=timeout_s)
    try:
        out = json.loads(p.stdout)
    except ValueError:
        out = {"ok": False, "stdout": p.stdout[-500:], "stderr": p.stderr[-500:]}
    st = RollingStore(d)
    valid = [v["seq"] for v in st.valid()]
    sha_ok = bool(out.get("ok")) and out.get("sha256") == sha256_file(st.data_path(out["seq"]))
    ok = (begun is not None and bool(out.get("ok")) and sha_ok and out["seq"] >= begun - 1
          and 1 <= len(valid) <= st.keep)
    return {"begun": begun, "latest": out, "valid": valid, "sha_ok": sha_ok, "ok": ok, "child_pid": child.pid}


def _payload(n: int, numel: int = 20_000) -> dict:
    import torch

    g = torch.Generator().manual_seed(n)
    return {"config_hash": "h", "n": n, "run_time_s": 10.0 * n, "weights": {"w": torch.randn(numel, generator=g)}}


def keep_three(d) -> dict:
    """7.1b on a folder: many writes, a write killed before its sidecar, a leftover temporary file and damaged
    checkpoints; after each later write exactly the 3 newest valid checkpoints remain, no number is reused and no
    temporary file is left."""
    d = Path(d)
    st = RollingStore(d)
    seen, problems = [], []
    for n in range(1, 8):
        seen.append(st.write(_payload(n))["seq"])
    st.data_path(8).write_bytes(b"x" * 10)                            # killed before its sidecar
    (d / "ckpt-00000009.pt.tmp-99999").write_bytes(b"partial")        # killed mid-write
    seq = st.write(_payload(10))["seq"]
    seen.append(seq)
    if seq != 10:
        problems.append(f"after an unfinished write and a temporary file the next number was {seq}, not 10")
    bad = bytearray(st.data_path(seq).read_bytes())
    bad[len(bad) // 2] ^= 0xFF
    st.data_path(seq).write_bytes(bytes(bad))                         # the newest damaged on disk
    if st.verify(seq) or st.latest()[0]["seq"] != 7:
        problems.append("a damaged newest checkpoint was not skipped")
    seen.append(st.write(_payload(11))["seq"])
    valid = [v["seq"] for v in st.valid()]
    if valid != [11, 7, 6]:
        problems.append(f"kept {valid}, not the 3 newest valid [11, 7, 6]")
    if len(set(seen)) != len(seen):
        problems.append(f"a number was reused: {seen}")
    if any(".tmp" in p.name for p in d.iterdir()):
        problems.append("a temporary file was left")
    names = sorted(p.name for p in d.iterdir())
    want = sorted(f"ckpt-{s:08d}.{e}" for s in (6, 7, 11) for e in ("json", "pt"))
    if names != want:
        problems.append(f"folder holds {names}, not {want}")
    return {"ok": not problems, "problems": problems, "valid": valid, "numbers": seen}


def run_checks(seed: int, out_dir, dev: bool = True, trials: int | None = None, progress=None,
               record_pid=None) -> list:
    """7.1a (kill -9 during checkpoint writing, `trials` trials; the plan's 20, which development runs too) and
    7.1b (the 3 newest valid kept). -> [{"id", "pass", "measured", "threshold"}]"""
    import random

    from vespasian.verify.thresholds7 import THRESHOLDS as T

    M = T["7.1"]
    n = int(trials if trials is not None else M["trials"])
    out = Path(out_dir)
    rng = random.Random(seed)
    rows = []
    for i in range(n):
        r = kill_trial(out / f"7.1a-trial{i:02d}", seed=rng.randrange(2**31), rng=rng, record_pid=record_pid)
        rows.append({k: r[k] for k in ("begun", "latest", "valid", "sha_ok", "ok")})
        if progress:
            progress(f"7.1a trial {i + 1}/{n}: killed during write {r['begun']}, loaded {r['latest'].get('seq')}, "
                     f"{'ok' if r['ok'] else 'FAILED'}")
    good = sum(1 for r in rows if r["ok"])
    kb = keep_three(out / "7.1b")
    return [_result("7.1a", n >= 1 and good == n and n >= (1 if dev else M["trials"]),
                    {"trials": n, "valid_after_kill": good, "share": good / n if n else None, "rows": rows},
                    {"trials": M["trials"], "valid_share": M["valid_share"]}),
            _result("7.1b", kb["ok"], kb, {"keep": M["keep"]})]


# ---------------------------------------------------------------------------------------------- command line
def _write_loop(d: str, mb: float, seed: int, keep: int) -> int:
    import torch

    st = RollingStore(d, keep=keep)
    numel = max(1, int(mb * 1_000_000 / 4))
    n = 0
    while True:
        n += 1
        g = torch.Generator().manual_seed(seed * 1_000_003 + n)
        payload = {"config_hash": "test", "n": n, "run_time_s": float(n),
                   "weights": {"w": torch.rand(numel, generator=g, dtype=torch.float32)}}
        seq = st.next_seq()
        sys.stdout.write(f"BEGIN {seq}\n")
        sys.stdout.flush()
        t0 = time.monotonic()
        meta = st.write(payload)
        sys.stdout.write(f"END {meta['seq']} {time.monotonic() - t0:.6f}\n")
        sys.stdout.flush()


def main(argv=None) -> int:
    import argparse

    ap = argparse.ArgumentParser(prog="python -m vespasian.ops.ckpt")
    sub = ap.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("write-loop", help="write checkpoints forever (the 7.1 kill test's writer)")
    w.add_argument("dir")
    w.add_argument("--mb", type=float, required=True)
    w.add_argument("--seed", type=int, required=True)
    w.add_argument("--keep", type=int, default=3)
    lt = sub.add_parser("latest", help="print the newest valid checkpoint")
    lt.add_argument("dir")
    a = ap.parse_args(argv)
    if a.cmd == "write-loop":
        return _write_loop(a.dir, a.mb, a.seed, a.keep)
    try:
        meta, _payload_ = RollingStore(a.dir).latest()
    except NoValidCheckpoint:
        print(json.dumps({"ok": False}))
        return 1
    print(json.dumps({"seq": meta["seq"], "sha256": meta["sha256"], "ok": True}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
