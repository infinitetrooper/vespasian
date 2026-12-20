"""Check 7.7: disk policy (vespasian/ops/disk.py): the 50 GB project cap and the 10 GB free-disk floor [A13], the
files a run keeps [A13, C22], the sampled full game logs and the growth projection. Part B. Written before the code.

Interface:
    disk.CAP_BYTES = 50 * 10**9, disk.MIN_FREE_BYTES = 10 * 10**9, disk.MEASURE_EVERY_S = 600 (thresholds7 "7.7")
    disk.project_bytes(root) -> int     disk use of the whole project folder (`du -sk` of root, in bytes)
    disk.free_bytes(path) -> int        free bytes on the volume holding path
    disk.DiskGuard(root, *, cap_bytes=CAP_BYTES, min_free_bytes=MIN_FREE_BYTES, measure=project_bytes,
                   free=free_bytes, every_s=MEASURE_EVERY_S, clock=time.monotonic)
        .check(force=False) -> None (fine) or {"reason": "disk_cap" | "low_disk", "project_bytes", "free_bytes",
            "cap_bytes", "min_free_bytes"}: disk_cap when project use >= the cap, low_disk when free < the floor
            (disk_cap first when both). It measures at most once every every_s (unless force) and otherwise repeats
            its last answer. The caller pauses the run cleanly on a reason (checkpoint, alert file, exit code 3).
    disk.keep_full_log(run_seed, game_no) -> bool   a seeded draw (sha256 of the run seed and the game number) that
        keeps the full log of 1 in 1,000 training games; it never looks at the game
    disk.GATE_FULL_LOGS = 20; disk.gate_full_log(game_index) -> bool  the first 20 games of a check's schedule
        against the best (index < 20)
    disk.expected_files(run_dir) -> set of relative paths A13 keeps, read from the run folder's own records
        (league.json: versions, best, in_progress, stopped check; the run seed from run-config.json)
    disk.prune(run_dir) -> {"deleted": [relative paths], "kept": n}
        deletes: failed snapshots (checks/check-NNNN.pt and .pt.optim.pt not in progress and not the check the run
        stopped at), every version's optimiser state except the best's, training full logs not selected by
        keep_full_log, gate full logs past the first 20 of a check, empty process logs (workers/*.log); keeps every
        promoted version, the rolling checkpoints (pruned by the rolling store itself), league.json, games.jsonl,
        metrics/, reports/, alerts/, run-config.json, run-history.json, heartbeat.json, roles.json,
        supervisor.jsonl, non-empty process logs, plateau-summary.*. Never deletes outside run_dir.
    disk.growth(samples, training_hours=None) -> {"bytes_per_hour", "days_to_cap", "start_bytes", "end_bytes"}
        samples: [(training seconds, project bytes)]; least-squares slope per training hour; days until the cap
        at that rate from the last sample (None if the slope is <= 0)

Run folder layout the retention test builds (the loop's, docs/verification/phase-7.md "Contracts"):
    versions/V<n>.pt, versions/V<n>.pt.optim.pt (best only), checks/check-NNNN.pt (+ .optim.pt), rolling/ckpt-*,
    gamelogs/train/game-<game_no>.log, gamelogs/gate/check-NNNN/game-<index>.log, workers/*.log
"""
from __future__ import annotations

import inspect
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
GB = 10**9


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def _guard(project, free, clock=None):
    from vespasian.ops import disk

    calls = {"measure": 0}

    def measure(root):
        calls["measure"] += 1
        return project[0]

    return disk.DiskGuard(Path("/unused"), measure=measure, free=lambda p: free[0], clock=clock or Clock()), calls


def test_the_cap_and_the_free_disk_floor_at_their_boundaries():
    project, free = [50 * GB - 1], [10 * GB]
    g, _ = _guard(project, free)
    assert g.check(force=True) is None
    project[0] = 50 * GB
    r = g.check(force=True)
    assert r["reason"] == "disk_cap" and r["cap_bytes"] == 50 * GB
    project[0] = 1 * GB
    free[0] = 10 * GB - 1
    assert g.check(force=True)["reason"] == "low_disk"
    project[0], free[0] = 60 * GB, 1 * GB
    assert g.check(force=True)["reason"] == "disk_cap"


def test_the_guard_measures_at_most_every_10_minutes():
    clock = Clock()
    project, free = [1 * GB], [100 * GB]
    g, calls = _guard(project, free, clock)
    assert g.check() is None and calls["measure"] == 1
    project[0] = 70 * GB
    clock.t = 599.0
    assert g.check() is None and calls["measure"] == 1
    clock.t = 600.0
    assert g.check()["reason"] == "disk_cap" and calls["measure"] == 2
    assert g.check(force=True)["reason"] == "disk_cap" and calls["measure"] == 3


def test_project_bytes_counts_the_folder(tmp_path):
    from vespasian.ops import disk

    (tmp_path / "a").mkdir()
    sizes = [10_000, 250_000, 1_000_000]
    for i, n in enumerate(sizes):
        (tmp_path / "a" / f"f{i}").write_bytes(b"x" * n)
    got = disk.project_bytes(tmp_path)
    assert sum(sizes) <= got <= sum(sizes) + 64 * 4096
    assert disk.free_bytes(tmp_path) > 0


def test_one_training_game_in_1000_keeps_its_full_log():
    from vespasian.ops import disk

    assert list(inspect.signature(disk.keep_full_log).parameters) == ["run_seed", "game_no"]
    n = 1_000_000
    kept = sum(disk.keep_full_log(1234, i) for i in range(n))
    assert 900 <= kept <= 1100
    a = [disk.keep_full_log(1234, i) for i in range(20_000)]
    b = [disk.keep_full_log(1235, i) for i in range(20_000)]
    assert a != b
    code = "from vespasian.ops import disk; print([i for i in range(20000) if disk.keep_full_log(1234, i)])"
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert json.loads(out.stdout) == [i for i, k in enumerate(a) if k]


def test_twenty_games_per_gate_check_keep_their_full_logs():
    from vespasian.ops import disk

    assert disk.GATE_FULL_LOGS == 20
    assert [i for i in range(1000) if disk.gate_full_log(i)] == list(range(20))


def _touch(p: Path, data: bytes = b"x") -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)


def _simulated_run(rd: Path, run_seed: int = 77) -> set:
    """50 checks, 10 promotions (V1-V10, best V10), check 50 in progress; returns the files A13 keeps."""
    from vespasian.ops import disk

    promoted = [3, 8, 12, 17, 21, 26, 30, 35, 41, 47]
    keep = set()
    records = [{"version": 0, "path": str(rd / "versions" / "V0.pt")}]
    for v, c in enumerate(promoted, start=1):
        records.append({"version": v, "promoted_at_check": c, "path": str(rd / "versions" / f"V{v}.pt")})
    for r in records:
        _touch(Path(r["path"]))
        keep.add(f"versions/V{r['version']}.pt")
        _touch(Path(r["path"] + ".optim.pt"))                        # only the best's must stay
    keep.add("versions/V10.pt.optim.pt")
    for c in range(1, 51):
        _touch(rd / "checks" / f"check-{c:04d}.pt")
        _touch(rd / "checks" / f"check-{c:04d}.pt.optim.pt")
        for i in range(30):
            _touch(rd / "gamelogs" / "gate" / f"check-{c:04d}" / f"game-{i:04d}.log")
            if i < 20:
                keep.add(f"gamelogs/gate/check-{c:04d}/game-{i:04d}.log")
    keep |= {"checks/check-0050.pt", "checks/check-0050.pt.optim.pt"}
    for g in range(0, 30_000, 7):
        _touch(rd / "gamelogs" / "train" / f"game-{g}.log")
        if disk.keep_full_log(run_seed, g):
            keep.add(f"gamelogs/train/game-{g}.log")
    for s in (48, 49, 50):
        for ext in ("pt", "json"):
            _touch(rd / "rolling" / f"ckpt-{s:08d}.{ext}")
            keep.add(f"rolling/ckpt-{s:08d}.{ext}")
    for name in ("league.json", "games.jsonl", "run-config.json", "run-history.json", "heartbeat.json", "roles.json",
                 "supervisor.jsonl", "metrics/losses.jsonl", "metrics/memory.jsonl", "reports/report-week-001.json",
                 "reports/report-week-001.md", "alerts/alert-throughput_drop-20261218T000000000000Z-1-1.json"):
        keep.add(name)
    _touch(rd / "workers" / "worker0.gen1.stderr.log", b"")
    _touch(rd / "workers" / "worker1.gen1.stderr.log", b"Error: something\n")
    keep.add("workers/worker1.gen1.stderr.log")
    league = {"best": 10, "records": records, "in_progress": {"check": 50, "attempt": 1,
                                                              "path": str(rd / "checks" / "check-0050.pt")},
              "state": {"stopped": None, "last_check": 49}}
    files = {"league.json": json.dumps(league), "run-config.json": json.dumps({"run_seed": run_seed})}
    for name in keep - {f for f in keep if "/" in f and not f.startswith(("metrics", "reports", "alerts"))}:
        if name not in files and not (rd / name).exists():
            _touch(rd / name)
    for name, text in files.items():
        (rd / name).write_text(text)
    return keep


def test_retention_after_50_snapshots_with_10_promotions_keeps_exactly_a13s_files(tmp_path):
    from vespasian.ops import disk

    rd = tmp_path / "run"
    keep = _simulated_run(rd)
    outside = tmp_path / "outside.txt"
    outside.write_text("not the run's")
    assert disk.expected_files(rd) == keep
    res = disk.prune(rd)
    left = {str(p.relative_to(rd)) for p in rd.rglob("*") if p.is_file()}
    assert left == keep
    assert res["kept"] == len(keep) and all(not Path(d).is_absolute() for d in res["deleted"])
    assert outside.exists()
    assert disk.prune(rd)["deleted"] == []                          # idempotent


def test_retention_keeps_the_check_a_run_stopped_at(tmp_path):
    from vespasian.ops import disk

    rd = tmp_path / "run"
    _simulated_run(rd)
    league = json.loads((rd / "league.json").read_text())
    league["in_progress"] = None
    league["state"] = {"stopped": "plateau", "last_check": 49}
    (rd / "league.json").write_text(json.dumps(league))
    disk.prune(rd)
    assert (rd / "checks" / "check-0049.pt").exists()
    assert not (rd / "checks" / "check-0050.pt").exists() and not (rd / "checks" / "check-0048.pt").exists()


def test_growth_per_training_hour_and_the_projection():
    from vespasian.ops import disk

    samples = [(h * 3600.0, 2 * GB + h * 100 * 10**6) for h in range(0, 6)]   # 100 MB per training hour
    g = disk.growth(samples)
    assert g["bytes_per_hour"] == pytest.approx(100e6, rel=1e-6)
    assert g["days_to_cap"] == pytest.approx((50 * GB - g["end_bytes"]) / 100e6 / 24, rel=1e-6)
    assert disk.growth([(0.0, GB), (3600.0, GB)])["days_to_cap"] is None


def test_prune_never_follows_a_link_out_of_the_run_folder(tmp_path):
    """A symbolic link inside the run folder to an outside folder of deletable-looking files: nothing outside is
    touched."""
    import os

    from vespasian.ops import disk

    rd = tmp_path / "run"
    _simulated_run(rd)
    outside = tmp_path / "elsewhere" / "train"
    for g in range(50):
        _touch(outside / f"game-{g}.log")
    os.symlink(outside, rd / "gamelogs" / "linked")
    disk.prune(rd)
    assert len(list(outside.iterdir())) == 50


def test_a_missing_promoted_version_shows_in_expected_files(tmp_path):
    from vespasian.ops import disk

    rd = tmp_path / "run"
    keep = _simulated_run(rd)
    (rd / "versions" / "V4.pt").unlink()
    exp = disk.expected_files(rd)
    assert "versions/V4.pt" in exp and exp == keep


def test_retention_reads_version_paths_the_loop_wrote_relative_to_its_working_folder(tmp_path, monkeypatch):
    """The loop records each version's path as str(run_dir / "versions" / ...), so a run started with a relative run
    folder (as verify does, under runs/) holds paths relative to the working folder, not to the run folder. Found by
    the 2026-12-20 hunt: 7.7a failed on every round whose output folder was under runs/. expected_files must still
    list versions/V<n>.pt, whether it is given the run folder as written or as an absolute path."""
    from vespasian.ops import disk

    monkeypatch.chdir(tmp_path)
    rd = Path("runs") / "phase-7" / "x" / "run"
    keep = _simulated_run(rd)
    league = json.loads((rd / "league.json").read_text())
    assert league["records"][0]["path"] == "runs/phase-7/x/run/versions/V0.pt"
    assert disk.expected_files(rd) == keep
    assert disk.expected_files(rd.resolve()) == keep
    assert disk.prune(rd)["deleted"] and {str(p.relative_to(rd)) for p in rd.rglob("*") if p.is_file()} == keep
