"""Disk policy (check 7.7, A13, C22): the 50 GB project cap and the 10 GB free-disk floor, the files a run keeps,
the sampled full game logs and the growth projection.

  - DiskGuard measures the project folder (`du -sk`) and the volume's free space at most once every 10 minutes and
    answers None (fine) or a reason, "disk_cap" (project use >= 50 GB) or "low_disk" (free < 10 GB). The run then
    pauses cleanly: a checkpoint, an alert file, exit code 3; nothing is deleted, and a restart while still over the
    limit is refused.
  - keep_full_log(run_seed, game_no) is a seeded draw (sha256 of the run seed and the game number) that keeps the full
    log of 1 training game in 1,000; it never looks at the game. gate_full_log(i) keeps the first 20 games of a gate
    check's schedule against the best.
  - expected_files / prune: the files A13 keeps, read from the run folder's own records (league.json, run-config.json),
    and the deletion of the rest. Only files in a known deletable category are ever deleted (failed snapshots,
    optimiser states other than the best's, unselected full logs, empty process logs); anything else stays. Nothing
    outside the run folder is touched, and symbolic links are never followed.
  - growth(samples) is the least-squares disk growth per training hour and the days until the cap at that rate.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from vespasian.ops import pin
from vespasian.verify.thresholds7 import THRESHOLDS

_T = THRESHOLDS["7.7"]
CAP_BYTES = int(_T["cap_bytes"])
MIN_FREE_BYTES = int(_T["min_free_bytes"])
MEASURE_EVERY_S = float(_T["measure_every_s"])
GATE_FULL_LOGS = int(_T["gate_full_logs"])
TRAIN_FULL_LOG_EVERY = round(1 / _T["train_full_log_rate"])          # 1,000


# ---- measuring ------------------------------------------------------------------------------------------------
def project_bytes(root) -> int:
    """Disk use of the whole folder, from `du -sk` (kilobyte blocks), in bytes."""
    out = subprocess.run(["du", "-sk", str(root)], capture_output=True, text=True, timeout=3600)
    first = out.stdout.strip().split()
    if not first:
        raise RuntimeError(f"du -sk {root} gave no answer: {out.stderr.strip()}")
    return int(first[0]) * 1024


def free_bytes(path) -> int:
    """Free bytes on the volume holding path (what an ordinary user may still write)."""
    return int(shutil.disk_usage(str(path)).free)


class DiskGuard:
    def __init__(self, root, *, cap_bytes=CAP_BYTES, min_free_bytes=MIN_FREE_BYTES, measure=project_bytes,
                 free=free_bytes, every_s=MEASURE_EVERY_S, clock=time.monotonic):
        self.root = Path(root)
        self.cap_bytes = int(cap_bytes)
        self.min_free_bytes = int(min_free_bytes)
        self.measure = measure
        self.free = free
        self.every_s = float(every_s)
        self.clock = clock
        self._last_t = None
        self._last = None
        self.last_measure: dict | None = None

    def check(self, force: bool = False):
        now = float(self.clock())
        if not force and self._last_t is not None and now - self._last_t < self.every_s:
            return self._last
        used = int(self.measure(self.root))
        free = int(self.free(self.root))
        self._last_t = now
        self.last_measure = {"t": now, "project_bytes": used, "free_bytes": free}
        reason = "disk_cap" if used >= self.cap_bytes else ("low_disk" if free < self.min_free_bytes else None)
        self._last = None if reason is None else {
            "reason": reason, "project_bytes": used, "free_bytes": free, "cap_bytes": self.cap_bytes,
            "min_free_bytes": self.min_free_bytes}
        return self._last


# ---- full-log sampling ----------------------------------------------------------------------------------------
def keep_full_log(run_seed, game_no) -> bool:
    """A seeded draw: True for about 1 training game in 1,000. It depends on the run seed and game number only."""
    h = hashlib.sha256(f"vespasian-full-log/{int(run_seed)}/{int(game_no)}".encode()).digest()
    return int.from_bytes(h[:8], "big") % TRAIN_FULL_LOG_EVERY == 0


def gate_full_log(game_index) -> bool:
    """A gate check keeps the full logs of the first 20 games of its schedule against the best."""
    return 0 <= int(game_index) < GATE_FULL_LOGS


# ---- retention ------------------------------------------------------------------------------------------------
_VERSION = re.compile(r"^(?:iterations/I|versions/V)(\d+)\.pt$")          # league/names.py
_VERSION_OPT = re.compile(r"^(?:iterations/I|versions/V)(\d+)\.pt\.optim\.pt$")
_CHECK = re.compile(r"^checks/check-(\d+)\.pt(\.optim\.pt)?$")
_TRAIN_LOG = re.compile(r"^gamelogs/train/game-(\d+)\.log$")
_GATE_LOG = re.compile(r"^gamelogs/gate/check-(\d+)/game-(\d+)\.log$")
_WORKER_LOG = re.compile(r"^workers/[^/]+\.log$")


def _read_json(p: Path):
    try:
        return json.loads(p.read_text())
    except FileNotFoundError:
        return None


def _rel(run_dir: Path, p) -> str:
    """A league record's path relative to the run folder. The loop writes str(run_dir / "iterations" / ...), so with a
    relative run folder the path is relative to the working folder it ran in (not to the run folder): try it as
    written, then resolved against the working folder; a path that is neither is taken as already run-relative."""
    p = Path(p)
    try:
        return p.relative_to(run_dir).as_posix()
    except ValueError:
        pass
    if p.is_absolute():
        return p.resolve().relative_to(run_dir.resolve()).as_posix()
    try:
        return p.resolve().relative_to(run_dir.resolve()).as_posix()
    except ValueError:
        return p.as_posix()


def _files(run_dir: Path) -> list:
    """Every regular file (and symbolic link, not followed) under run_dir, as relative POSIX paths; not the run's own
    copy of the code (ops/pin.py)."""
    out = []
    for dirpath, dirnames, filenames in os.walk(run_dir, followlinks=False):
        if Path(dirpath) == run_dir:
            dirnames[:] = [d for d in dirnames if d != pin.CODE]
        for name in filenames:
            full = Path(dirpath) / name
            out.append(full.relative_to(run_dir).as_posix())
    return sorted(out)


class _Records:
    def __init__(self, run_dir: Path):
        self.run_dir = run_dir
        league = _read_json(run_dir / "league.json")
        if league is None:
            raise FileNotFoundError(f"{run_dir / 'league.json'}: no league file, so nothing can be judged")
        cfg = _read_json(run_dir / "run-config.json") or {}
        seed = cfg.get("run_seed")
        if seed is None:
            seed = (league.get("config") or {}).get("run_seed")
        if seed is None:
            raise ValueError(f"{run_dir}: no run seed in run-config.json or league.json")
        self.run_seed = int(seed)
        self.best = int(league["best"])
        self.versions = {int(r["version"]): _rel(run_dir, r["path"]) for r in league.get("records", [])}
        self.opponents = {int(c["check"]) for c in league.get("checks", []) if c.get("joined")}     # gate.misses_join
        self.keep_checks = set()
        ip = league.get("in_progress")
        if ip:
            self.keep_checks.add(int(ip["check"]))
        st = league.get("state") or {}
        if st.get("stopped") is not None and st.get("last_check") is not None:
            self.keep_checks.add(int(st["last_check"]))

    def deletable(self, rel: str, size: int) -> bool:
        m = _VERSION_OPT.match(rel)
        if m:
            return int(m.group(1)) != self.best
        m = _CHECK.match(rel)
        if m:
            check = int(m.group(1))
            return check not in self.keep_checks and (check not in self.opponents or rel.endswith(".optim.pt"))
        m = _TRAIN_LOG.match(rel)
        if m:
            return not keep_full_log(self.run_seed, int(m.group(1)))
        m = _GATE_LOG.match(rel)
        if m:
            return not gate_full_log(int(m.group(2)))
        if _WORKER_LOG.match(rel):
            return size == 0
        return False

    def required(self) -> set:
        """Files that must exist: every promoted version, the best version's optimiser state, and the past opponents that
        missed their check."""
        req = set(self.versions.values()) | {f"checks/check-{c:04d}.pt" for c in self.opponents}
        if self.best in self.versions:
            req.add(self.versions[self.best] + ".optim.pt")
        return req


def _size(run_dir: Path, rel: str) -> int:
    return os.lstat(run_dir / rel).st_size


def expected_files(run_dir) -> set:
    """The relative paths A13 keeps: every file not in a deletable category, plus the files the records require
    (a required file that is missing is still listed, so a comparison with the folder shows it)."""
    run_dir = Path(run_dir)
    rec = _Records(run_dir)
    keep = {f for f in _files(run_dir) if not rec.deletable(f, _size(run_dir, f))}
    return keep | rec.required()


def prune(run_dir) -> dict:
    run_dir = Path(run_dir)
    root = run_dir.resolve()
    rec = _Records(run_dir)
    deleted = []
    for f in _files(run_dir):
        if not rec.deletable(f, _size(run_dir, f)):
            continue
        p = run_dir / f
        parent = p.parent.resolve()
        if parent != root and root not in parent.parents:
            raise RuntimeError(f"refusing to delete {p}: outside the run folder {root}")
        p.unlink()
        deleted.append(f)
    return {"deleted": deleted, "kept": len(_files(run_dir))}


# ---- growth ---------------------------------------------------------------------------------------------------
def growth(samples, training_hours=None, cap_bytes=CAP_BYTES) -> dict:
    """samples: [(training seconds, project bytes)]. Least-squares bytes per training hour, and the days until the
    cap at that rate from the last sample (None when the slope is not positive)."""
    pts = [(float(t) / 3600.0, float(b)) for t, b in samples]
    if len(pts) < 2:
        raise ValueError("growth needs at least two samples")
    n = len(pts)
    mx = sum(x for x, _ in pts) / n
    my = sum(y for _, y in pts) / n
    sxx = sum((x - mx) ** 2 for x, _ in pts)
    if sxx == 0:
        raise ValueError("growth needs samples at different training times")
    slope = sum((x - mx) * (y - my) for x, y in pts) / sxx
    end = pts[-1][1]
    days = (cap_bytes - end) / slope / 24.0 if slope > 0 else None
    span = pts[-1][0] - pts[0][0]
    return {"bytes_per_hour": slope, "days_to_cap": days, "start_bytes": pts[0][1], "end_bytes": end,
            "training_hours": float(training_hours) if training_hours is not None else span, "samples": n,
            "cap_bytes": cap_bytes}
