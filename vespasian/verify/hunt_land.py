"""Lands a fix from a worktree into main's working tree while the bug hunt runs (user decision 2026-12-16;
decisions.md row "Phase 3 bug hunt before the clean formal run").

    python -m vespasian.verify.hunt_land <worktree> [--base COMMIT] [--wait-s 600]

Steps:
  1. LANDING lock (runs/phase-3/hunt/LANDING): two landings never overlap.
  2. PAUSE (runs/phase-3/hunt/PAUSE): the hunt starts no new job.
  3. The running job (current.json) is waited for, up to --wait-s (10 minutes). If it is still running then, it is
     marked discarded (discard/<job_id>.json), asked to stop (SIGTERM: it saves its output and ends), and killed
     after 2 minutes if it has not ended.
  4. The worktree's change is applied to main's working tree (git apply; nothing is staged or committed). The change
     is every file of the worktree (untracked files too; git-ignored files never) against its base: the worktree's
     "Snapshot of main's uncommitted ..." commit when it has one (the fix worktrees are made that way), otherwise
     the merge base with main, or --base.
  5. The addon and the planted addon are rebuilt to staging paths (python -m vespasian.calc.build --stage), and both
     moved into place, each in one rename, only once both builds succeeded.
  6. The smoke check (python -m vespasian.verify.hunt smoke, about a minute) runs on the new code.
  7. PAUSE is removed (unless it was there before the landing: a pause set by hand stays).
If the patch does not apply, nothing changes. If the build or the smoke check fails, every touched file and both
addons are restored to what they were, then PAUSE is removed. Each landing is a line in landings.jsonl and a folder
landings/<time>/ (the patch, the backups, the build and smoke output). Exit 0 landed, 1 not landed.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HUNT_DIR = ROOT / "runs" / "phase-3" / "hunt"
ADDONS = (ROOT / "calc/target/release/vespasian_calc.node", ROOT / "calc/target/release/vespasian_calc_planted.node")
WAIT_S = 600
KILL_GRACE_S = 120


class LandingError(RuntimeError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _log(msg: str) -> None:
    print(f"[hunt_land {datetime.now().strftime('%H:%M:%S')}] {msg}", file=sys.stderr, flush=True)


def _git(cwd, *args, env=None, check=True) -> subprocess.CompletedProcess:
    p = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, env=env)
    if check and p.returncode != 0:
        raise LandingError(f"git {' '.join(args)} failed: {p.stderr.strip()[-1500:]}")
    return p


def _alive(pid) -> bool:
    try:
        os.kill(int(pid), 0)
    except (ProcessLookupError, ValueError, TypeError):
        return False
    except PermissionError:
        return True
    return True


# ------------------------------------------------------------------------------------------------ the patch
def find_base(worktree: Path, main_ref: str = "main") -> str:
    commits = _git(worktree, "rev-list", "--reverse", f"{main_ref}..HEAD").stdout.split()
    if commits:
        subject = _git(worktree, "log", "-1", "--format=%s", commits[0]).stdout.strip()
        if subject.startswith("Snapshot"):
            return commits[0]
    return _git(worktree, "merge-base", main_ref, "HEAD").stdout.strip()


def make_patch(worktree: Path, base: str) -> bytes:
    """The worktree's whole state (tracked and untracked files, git-ignored ones left out) against `base`, through a
    throwaway index (the worktree's own index is never touched)."""
    with tempfile.TemporaryDirectory() as d:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(d) / "index"))
        _git(worktree, "read-tree", "HEAD", env=env)
        _git(worktree, "add", "-A", env=env)
        p = subprocess.run(["git", "diff", "--cached", "--binary", "--no-renames", "--no-color", base],
                           cwd=worktree, capture_output=True, env=env)
        if p.returncode != 0:
            raise LandingError(f"git diff failed: {p.stderr.decode(errors='replace')[-1500:]}")
        return p.stdout


def patch_files(root: Path, patch: Path) -> list[str]:
    p = subprocess.run(["git", "apply", "--numstat", "-z", "--binary", str(patch)], cwd=root, capture_output=True)
    if p.returncode != 0:
        raise LandingError(f"git apply --numstat failed: {p.stderr.decode(errors='replace')[-1500:]}")
    out = []
    for rec in p.stdout.decode().split("\0"):
        if rec.strip():
            out.append(rec.split("\t", 2)[2])
    return out


# ------------------------------------------------------------------------------------------------ defaults
def default_build(root: Path) -> list[tuple[Path, Path]]:
    """Both addons built to their staging paths (a fresh process: the new code). Returns (staged, place) pairs."""
    out = []
    for flags in ([], ["--planted"]):
        p = subprocess.run([sys.executable, "-m", "vespasian.calc.build", "--stage", "--json", *flags], cwd=root,
                           capture_output=True, text=True)
        if p.returncode != 0:
            raise LandingError(f"build {' '.join(flags) or '(production)'} failed: {(p.stderr or p.stdout)[-3000:]}")
        r = json.loads(p.stdout)
        out.append((Path(r["staged"]), Path(r["addon"])))
    return out


def default_smoke(root: Path, out: Path) -> dict:
    p = subprocess.run([sys.executable, "-m", "vespasian.verify.hunt", "smoke", "--out", str(out)], cwd=root,
                       capture_output=True, text=True)
    try:
        res = json.loads(p.stdout)
    except ValueError:
        res = {"ok": False, "problems": ["the smoke check printed no result"]}
    res["returncode"] = p.returncode
    res["stderr_tail"] = (p.stderr or "")[-3000:]
    res["ok"] = bool(res.get("ok")) and p.returncode == 0
    return res


# ------------------------------------------------------------------------------------------------ the job
def settle_job(hunt_dir: Path, wait_s: float, kill_grace_s: float, poll_s: float) -> dict:
    """Waits for the hunt's running job; past wait_s it is marked discarded, asked to stop, then killed."""
    cur_path = hunt_dir / "current.json"
    pidf = hunt_dir / "pid"
    hunt_alive = pidf.exists() and _alive(pidf.read_text().strip() or 0)
    if not cur_path.exists() or not hunt_alive:
        return {"outcome": "none"}
    try:
        cur = json.loads(cur_path.read_text())
    except (OSError, ValueError):
        return {"outcome": "none"}
    rec = {"job_id": cur.get("job_id"), "pid": cur.get("pid")}
    t0 = time.time()
    while cur_path.exists() and time.time() - t0 < wait_s:
        time.sleep(poll_s)
    if not cur_path.exists():
        rec.update(outcome="finished", waited_s=round(time.time() - t0, 1))
        return rec
    with contextlib.suppress(OSError, ValueError):
        cur = json.loads(cur_path.read_text())
        rec.update(job_id=cur.get("job_id"), pid=cur.get("pid"))
    marker = hunt_dir / "discard" / f"{rec['job_id']}.json"
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(json.dumps({"reason": f"stopped by a landing after {wait_s:.0f} s (its build was about to "
                                            "change)", "at": _now()}) + "\n")
    _log(f"job {rec['job_id']} still running after {wait_s:.0f} s: marked discarded and asked to stop")
    pid = rec.get("pid")
    if pid:
        with contextlib.suppress(ProcessLookupError):
            os.kill(int(pid), signal.SIGTERM)
    t1 = time.time()
    while cur_path.exists() and time.time() - t1 < kill_grace_s:
        if pid and not _alive(pid):
            break
        time.sleep(poll_s)
    if pid and _alive(pid):
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(int(pid), signal.SIGKILL)
        rec["killed"] = True
    rec.update(outcome="stopped", waited_s=round(time.time() - t0, 1))
    return rec


# ------------------------------------------------------------------------------------------------ landing
def land(worktree, *, root=ROOT, hunt_dir=HUNT_DIR, base: str | None = None, wait_s: float = WAIT_S,
         kill_grace_s: float = KILL_GRACE_S, addons=ADDONS, build_fn=None, smoke_fn=None, settle_s: float = 3.0,
         poll_s: float = 1.0) -> dict:
    root, hunt_dir, worktree = Path(root), Path(hunt_dir), Path(worktree).resolve()
    build_fn = build_fn or default_build
    smoke_fn = smoke_fn or default_smoke
    hunt_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
    ldir = hunt_dir / "landings" / stamp
    res = {"worktree": str(worktree), "started": _now(), "ok": False, "rolled_back": False, "dir": str(ldir)}
    lock = hunt_dir / "LANDING"
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        try:
            other = json.loads(lock.read_text()).get("pid")
        except (OSError, ValueError):
            other = None
        res["error"] = f"another landing is in progress (pid {other}; {lock})"
        return res
    os.write(fd, json.dumps({"pid": os.getpid(), "worktree": str(worktree), "at": _now()}).encode())
    os.close(fd)
    pause = hunt_dir / "PAUSE"
    paused_before = pause.exists()
    if not paused_before:
        pause.write_text(json.dumps({"by": "hunt_land", "worktree": str(worktree), "at": _now()}) + "\n")
    backups: dict[str, Path | None] = {}
    addon_backups: list[tuple[Path, Path | None]] = []
    applied = False
    try:
        time.sleep(settle_s)  # a job the hunt was starting as PAUSE appeared shows in current.json by now
        res["job"] = settle_job(hunt_dir, wait_s, kill_grace_s, poll_s)
        ldir.mkdir(parents=True, exist_ok=True)
        base = base or find_base(worktree)
        res["base"] = base
        patch = ldir / "change.patch"
        patch.write_bytes(make_patch(worktree, base))
        if not patch.read_bytes().strip():
            res.update(ok=True, files=[], note="the worktree has no change against its base")
            return res
        files = patch_files(root, patch)
        res["files"] = files
        chk = subprocess.run(["git", "apply", "--check", "--binary", str(patch)], cwd=root, capture_output=True, text=True)
        if chk.returncode != 0:
            raise LandingError(f"the change does not apply to main's working tree: {chk.stderr.strip()[-2000:]}")
        bdir = ldir / "backup"
        for rel in files:
            src = root / rel
            if src.exists():
                dst = bdir / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                backups[rel] = dst
            else:
                backups[rel] = None
        for i, a in enumerate(addons):
            a = Path(a)
            if a.exists():
                dst = ldir / "addons" / f"{i}-{a.name}"
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(a, dst)
                addon_backups.append((a, dst))
            else:
                addon_backups.append((a, None))
        ap = subprocess.run(["git", "apply", "--binary", str(patch)], cwd=root, capture_output=True, text=True)
        applied = True
        if ap.returncode != 0:
            raise LandingError(f"git apply failed: {ap.stderr.strip()[-2000:]}")
        _log(f"applied {len(files)} files from {worktree}; building")
        staged = build_fn(root)
        for s, dest in staged:  # both built: each moved into place in one rename
            os.replace(s, dest)
        res["built"] = [str(d) for _, d in staged]
        _log("built; smoke check")
        smoke = smoke_fn(root, ldir / "smoke")
        res["smoke"] = smoke
        if not smoke.get("ok"):
            raise LandingError(f"the smoke check failed: {smoke.get('problems')}")
        res["ok"] = True
        _log("landed")
    except Exception as e:  # anything: nothing half-landed stays
        res["error"] = f"{type(e).__name__}: {e}"
        _log(f"NOT landed: {res['error']}")
        if applied or any(Path(a).with_name(Path(a).stem + ".staged.node").exists() for a, _ in addon_backups):
            _rollback(root, backups, addon_backups)
            res["rolled_back"] = True
    finally:
        if not paused_before:
            pause.unlink(missing_ok=True)
        lock.unlink(missing_ok=True)
        res["finished"] = _now()
        with (hunt_dir / "landings.jsonl").open("a") as f:
            f.write(json.dumps(res, default=str) + "\n")
    return res


def _rollback(root: Path, backups: dict, addon_backups: list) -> None:
    for rel, saved in backups.items():
        dst = root / rel
        if saved is None:
            dst.unlink(missing_ok=True)
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)
            tmp = dst.with_name(dst.name + ".restore")
            shutil.copy2(saved, tmp)
            os.replace(tmp, dst)
    for dest, saved in addon_backups:
        Path(dest).with_name(Path(dest).stem + ".staged.node").unlink(missing_ok=True)
        if saved is not None:
            tmp = Path(dest).with_name(Path(dest).name + ".restore")
            shutil.copy2(saved, tmp)
            os.replace(tmp, dest)
    _log("rolled back: every touched file and both addons restored")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m vespasian.verify.hunt_land", description=__doc__.split("\n\n")[0])
    ap.add_argument("worktree")
    ap.add_argument("--base", default=None, help="the commit the worktree's change is taken against")
    ap.add_argument("--wait-s", type=float, default=WAIT_S, help="how long to wait for the running job (seconds)")
    a = ap.parse_args(argv)
    res = land(a.worktree, base=a.base, wait_s=a.wait_s)
    print(json.dumps({k: res.get(k) for k in ("ok", "error", "files", "job", "rolled_back", "dir")}, indent=1,
                     default=str))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
