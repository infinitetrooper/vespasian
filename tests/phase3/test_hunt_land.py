"""The bug hunt's landing tool (python -m vespasian.verify.hunt_land <worktree>; user decision 2026-12-16).
Written before the code. A throwaway git repository stands in for main and a worktree for the fix; the build and the
smoke check are fakes."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from vespasian.verify import hunt_land


def _git(cwd, *args):
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True,
                       env=dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
                                GIT_COMMITTER_EMAIL="t@t"))
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@pytest.fixture
def repo(tmp_path):
    main = tmp_path / "main"
    main.mkdir()
    _git(main, "init", "-q", "-b", "main")
    (main / ".gitignore").write_text("runs/\ntarget/\n")
    (main / "a.py").write_text("x = 1\n")
    _git(main, "add", "-A")
    _git(main, "commit", "-qm", "base")
    (main / "wip.py").write_text("uncommitted on main\n")  # main's uncommitted work, carried by the snapshot commit
    wt = tmp_path / "wt"
    _git(main, "worktree", "add", "-q", "-b", "wip/fix", str(wt))
    (wt / "wip.py").write_text("uncommitted on main\n")
    _git(wt, "add", "-A")
    _git(wt, "commit", "-qm", "Snapshot of main's uncommitted work")
    (wt / "a.py").write_text("x = 2\n")             # the fix: a change, a new untracked file, an ignored file
    (wt / "new.py").write_text("y = 3\n")
    (wt / "runs").mkdir()
    (wt / "runs" / "out.json").write_text("{}")
    addons = tmp_path / "target"
    addons.mkdir()
    for n in ("calc.node", "planted.node"):
        (addons / n).write_text("old " + n)
    hunt_dir = tmp_path / "hunt"
    hunt_dir.mkdir()
    return {"main": main, "wt": wt, "addons": [addons / "calc.node", addons / "planted.node"], "hunt": hunt_dir}


def _builder(repo, ok=True):
    def build(root):
        if not ok:
            raise hunt_land.LandingError("cargo build failed (fake)")
        out = []
        for a in repo["addons"]:
            staged = a.with_name(a.stem + ".staged.node")
            staged.write_text("new " + a.name)
            out.append((staged, a))
        return out
    return build


def _land(repo, **kw):
    kw.setdefault("build_fn", _builder(repo))
    kw.setdefault("smoke_fn", lambda root, out: {"ok": True})
    return hunt_land.land(repo["wt"], root=repo["main"], hunt_dir=repo["hunt"], addons=repo["addons"],
                          settle_s=0, poll_s=0.05, **kw)


def test_a_landing_applies_the_fix_rebuilds_and_lifts_the_pause(repo):
    seen = {}

    def smoke(root, out):
        seen["paused"] = (repo["hunt"] / "PAUSE").exists()
        seen["a"] = (root / "a.py").read_text()
        return {"ok": True}
    r = _land(repo, smoke_fn=smoke)
    assert r["ok"] and seen == {"paused": True, "a": "x = 2\n"}
    m = repo["main"]
    assert (m / "a.py").read_text() == "x = 2\n" and (m / "new.py").read_text() == "y = 3\n"
    assert not (m / "runs").exists()  # ignored files never travel
    assert (m / "wip.py").read_text() == "uncommitted on main\n"  # the snapshot base: main's own work is untouched
    assert [a.read_text() for a in repo["addons"]] == ["new calc.node", "new planted.node"]
    assert not any(a.with_name(a.stem + ".staged.node").exists() for a in repo["addons"])
    assert not (repo["hunt"] / "PAUSE").exists() and not (repo["hunt"] / "LANDING").exists()
    line = json.loads((repo["hunt"] / "landings.jsonl").read_text().splitlines()[-1])
    assert line["ok"] and sorted(line["files"]) == ["a.py", "new.py"]
    assert _git(m, "status", "--porcelain", "a.py") == "M a.py"  # the working tree only: nothing staged or committed


@pytest.mark.parametrize("where", ["build", "smoke"])
def test_a_failed_build_or_smoke_check_restores_everything(repo, where):
    kw = {"build_fn": _builder(repo, ok=False)} if where == "build" else {"smoke_fn": lambda root, out: {"ok": False, "problems": ["3.14a fail"]}}
    r = _land(repo, **kw)
    m = repo["main"]
    assert not r["ok"] and r["rolled_back"]
    assert (m / "a.py").read_text() == "x = 1\n" and not (m / "new.py").exists()
    assert [a.read_text() for a in repo["addons"]] == ["old calc.node", "old planted.node"]
    assert not (repo["hunt"] / "PAUSE").exists() and not (repo["hunt"] / "LANDING").exists()
    assert not json.loads((repo["hunt"] / "landings.jsonl").read_text().splitlines()[-1])["ok"]


def test_a_patch_that_does_not_apply_changes_nothing(repo):
    (repo["main"] / "a.py").write_text("x = 99\n")  # main moved on: the fix's context is gone
    r = _land(repo)
    assert not r["ok"] and "apply" in r["error"]
    assert (repo["main"] / "a.py").read_text() == "x = 99\n" and not (repo["main"] / "new.py").exists()
    assert [a.read_text() for a in repo["addons"]] == ["old calc.node", "old planted.node"]
    assert not (repo["hunt"] / "PAUSE").exists()


def test_a_running_job_is_waited_for(repo):
    job = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(1.0)"])
    (repo["hunt"] / "pid").write_text(str(os.getpid()))  # a live hunt
    (repo["hunt"] / "current.json").write_text(json.dumps({"job_id": "j1", "pid": job.pid, "state": "running"}))

    def reap():  # the hunt removes current.json once its job ends
        job.wait()
        (repo["hunt"] / "current.json").unlink()
    import threading
    threading.Thread(target=reap).start()
    t0 = time.time()
    r = _land(repo, wait_s=30)
    assert r["ok"] and time.time() - t0 >= 0.9 and r["job"]["outcome"] == "finished"
    assert not (repo["hunt"] / "discard" / "j1.json").exists()


def test_a_job_still_running_after_the_wait_is_stopped_and_discarded(repo):
    code = "import signal, sys, time\nsignal.signal(signal.SIGTERM, lambda *a: sys.exit(0))\ntime.sleep(60)\n"
    job = subprocess.Popen([sys.executable, "-c", code], start_new_session=True)
    (repo["hunt"] / "pid").write_text(str(os.getpid()))
    (repo["hunt"] / "current.json").write_text(json.dumps({"job_id": "j2", "pid": job.pid, "state": "running"}))

    def reap():
        job.wait()
        (repo["hunt"] / "current.json").unlink()
    import threading
    threading.Thread(target=reap).start()
    r = _land(repo, wait_s=0.5, kill_grace_s=10)
    assert r["ok"] and r["job"]["outcome"] == "stopped"
    marker = json.loads((repo["hunt"] / "discard" / "j2.json").read_text())
    assert "landing" in marker["reason"]
    assert job.poll() is not None


def test_a_pause_set_by_hand_is_left_in_place(repo):
    (repo["hunt"] / "PAUSE").write_text("by hand\n")
    r = _land(repo)
    assert r["ok"] and (repo["hunt"] / "PAUSE").read_text() == "by hand\n"


def test_two_landings_never_overlap(repo):
    (repo["hunt"] / "LANDING").write_text(json.dumps({"pid": os.getpid()}))
    r = _land(repo)
    assert not r["ok"] and "another landing" in r["error"]
    assert (repo["main"] / "a.py").read_text() == "x = 1\n"
