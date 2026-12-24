"""A run is pinned to the commit it was launched from (vespasian/ops/pin.py). Written before the code.

What must hold, on a planted project (this repository's Python package with a small stand-in run command, its own git
history, .venv and node_modules):
  - the copy holds the committed files, the packages and the two built add-ons; nothing in it is a link back into the
    project folder; uncommitted edits, a missing package folder or add-on refuse the launch;
  - after the launch the project folder may change, or be broken, and the run keeps starting from the copy: started,
    restarted after a crash, or restarted by hand with the usual command from the project folder;
  - a missing or edited copy is refused, never replaced by the project folder's code;
  - status and the other readers work from the project folder, and a run without a pin behaves as before;
  - `update` moves a stopped run to the project folder's commit, and refuses a running one or changed settings; it
    also pins a run that was launched before pins existed, whose saved records may name files relative to the project.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import venv
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
CALC = "calc/target/release/vespasian_calc.node"
ENCODER = "encoder/target/release/vespasian_encoder.node"

# the stand-in run command: notes what it is running from, crashes on its first start, then finishes
FAKE_RUN = '''
import json, sys
from pathlib import Path
from vespasian.ops import pin
MARK = "launched"
def main(argv=None):
    rd = pin.hand_over(sys.argv[1], "vespasian.ops.run", sys.argv[1:])
    seen = Path(rd) / "seen.jsonl"
    n = len(seen.read_text().splitlines()) if seen.exists() else 0
    with open(seen, "a") as fh:
        fh.write(json.dumps({"mark": MARK, "file": __file__, "python": sys.executable, "prefix": sys.prefix,
                             "project": str(pin.project_root(pin.ROOT)), "commit": pin.commit(pin.ROOT),
                             "relative": Path("runs").is_dir()}) + "\\n")
    return 1 if n == 0 else 0
if __name__ == "__main__":
    sys.exit(main())
'''


def _git(root, *a) -> str:
    return subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *a], cwd=root, check=True,
                          capture_output=True, text=True).stdout.strip()


@pytest.fixture()
def project(tmp_path) -> Path:
    root = tmp_path / "proj"
    shutil.copytree(ROOT / "vespasian", root / "vespasian", ignore=shutil.ignore_patterns("__pycache__"))
    (root / "vespasian/ops/run.py").write_text(FAKE_RUN)
    (root / ".gitignore").write_text(".venv/\nnode_modules/\ntarget/\nruns/\n__pycache__/\n")
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "one")
    venv.create(root / ".venv", with_pip=False, symlinks=True)
    (root / "node_modules/.pnpm/a").mkdir(parents=True)
    (root / "node_modules/.pnpm/a/index.js").write_text("1")
    (root / "node_modules/a").symlink_to(".pnpm/a")                                  # as pnpm makes them
    (root / "node_modules/b").symlink_to(root / "node_modules/.pnpm/a")              # an absolute one
    for rel in (CALC, ENCODER):
        (root / rel).parent.mkdir(parents=True)
        (root / rel).write_bytes(b"addon")
    (root / "runs").mkdir()
    return root


def _pin(root: Path) -> Path:
    from vespasian.ops import pin

    rd = root / "runs/final"
    rd.mkdir()
    pin.create(root, rd)
    return rd


def _python(root: Path, *args, cwd=None):
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONSAFEPATH")}
    return subprocess.run([str(root / ".venv/bin/python"), *args], cwd=cwd or root, env=env, capture_output=True,
                          text=True, timeout=120)


def _seen(rd: Path) -> list:
    return [json.loads(x) for x in (rd / "seen.jsonl").read_text().splitlines()]


def _break_the_project(root: Path) -> None:
    """What a merge can do to the project folder: other code, other packages, other add-ons."""
    (root / "vespasian/ops/run.py").write_text(FAKE_RUN.replace('"launched"', '"merged later"'))
    (root / "node_modules/.pnpm/a/index.js").write_text("2")
    (root / CALC).write_bytes(b"rebuilt")
    _git(root, "commit", "-aqm", "two")


# ---- the copy
def test_the_copy_holds_the_commit_the_packages_and_the_addons(project):
    from vespasian.ops import pin

    (project / "notes.txt").write_text("not committed")
    head = _git(project, "rev-parse", "HEAD")
    rd = _pin(project)
    code = rd / "code"
    rec = json.loads((rd / "pin.json").read_text())
    assert rec["commit"] == head and rec["project_root"] == str(project)
    assert (code / "vespasian/ops/run.py").read_text() == FAKE_RUN
    assert not (code / "notes.txt").exists() and not (code / ".git").exists()
    assert (code / CALC).read_bytes() == b"addon" and (code / ENCODER).read_bytes() == b"addon"
    assert (code / "node_modules/a/index.js").read_text() == "1"
    for p in code.rglob("*"):
        if p.is_symlink():
            real = Path(os.path.realpath(p))
            assert real.is_relative_to(code) or not real.is_relative_to(project), f"{p} -> {real}"
    # the interpreter is named by its real file, so moving a "python3.15" link to a newer patch release changes nothing
    py = code / ".venv/bin/python"
    assert os.readlink(py) == os.path.realpath(project / ".venv/bin/python")
    assert pin.problems(project) == []


def test_the_addon_paths_are_the_builds_own():
    from vespasian.calc import build as calc
    from vespasian.ops import pin
    from vespasian.rsenc import build as encoder

    assert pin.ADDONS == (calc.ADDON, encoder.ADDON)


@pytest.mark.parametrize("what", ["edit", "node_modules", ".venv", CALC])
def test_what_cannot_be_pinned_is_refused_and_leaves_nothing(project, what):
    from vespasian.ops import pin

    if what == "edit":
        (project / "vespasian/config.py").write_text("changed = 1\n")
        what = "vespasian/config.py"
    elif (project / what).is_dir():
        shutil.rmtree(project / what)
    else:
        (project / what).unlink()
    rd = project / "runs/final"
    rd.mkdir()
    with pytest.raises(pin.PinError, match=what.replace(".", r"\.")):
        pin.create(project, rd)
    assert list(rd.iterdir()) == []


# ---- running from it
def test_start_crash_restart_and_a_restart_by_hand_all_use_the_copy(project):
    rd = _pin(project)
    head = json.loads((rd / "pin.json").read_text())["commit"]
    _break_the_project(project)
    p = _python(project, "-m", "vespasian.ops.supervisor", "runs/final")       # the usual command, a relative folder
    assert p.returncode == 0, p.stderr
    seen = _seen(rd)
    assert len(seen) == 2                                                       # a crash, then the restart
    for s in seen:
        assert s["mark"] == "launched" and s["commit"] == head
        assert Path(s["file"]) == rd / "code/vespasian/ops/run.py"
        assert Path(s["prefix"]) == rd / "code/.venv"
        assert s["project"] == str(project)                                     # the disk guard still sees everything
    # the run command itself, and a project folder that does not even compile
    (project / "vespasian/league/loop.py").write_text("def broken(:\n")
    (project / "vespasian/ops/runcfg.py").write_text("def broken(:\n")
    assert _python(project, "-m", "vespasian.ops.run", str(rd)).returncode == 0
    assert _seen(rd)[-1]["mark"] == "launched"


def test_a_missing_or_edited_copy_is_refused_and_the_projects_code_never_runs(project):
    rd = _pin(project)
    f = rd / "code/vespasian/config.py"
    old = f.read_text()
    f.write_text(old + "\n# edited\n")
    p = _python(project, "-m", "vespasian.ops.supervisor", "runs/final")
    assert p.returncode == 3 and "changed" in p.stderr
    f.write_text(old)
    (rd / "code").rename(rd / "elsewhere")
    p = _python(project, "-m", "vespasian.ops.supervisor", "runs/final")
    assert p.returncode == 3 and "code" in p.stderr
    assert not (rd / "seen.jsonl").exists()


def test_a_run_without_a_pin_runs_from_the_project_folder(project):
    rd = project / "runs/old"
    rd.mkdir()
    p = _python(project, "-m", "vespasian.ops.supervisor", "runs/old")
    assert p.returncode == 0, p.stderr
    assert {s["file"] for s in _seen(rd)} == {str(project / "vespasian/ops/run.py")}
    assert {s["project"] for s in _seen(rd)} == {str(project)}


def test_status_works_from_the_project_folder_and_names_the_commit(project):
    rd = _pin(project)
    head = json.loads((rd / "pin.json").read_text())["commit"]
    p = _python(project, "-m", "vespasian.ops.status", "runs/final")
    assert p.returncode == 0, p.stderr
    assert f"Code: pinned copy of commit {head[:12]}" in p.stdout
    shutil.rmtree(rd / "code")                                                   # no copy: the files can still be read
    p = _python(project, "-m", "vespasian.ops.status", "runs/final")
    assert p.returncode == 0 and "copy is missing" in p.stdout


def test_any_command_can_be_run_from_the_copy(project):
    rd = _pin(project)
    (project / "vespasian/hello.py").write_text("print('project')\n")
    p = _python(project, "-m", "vespasian.ops.pin", "exec", "runs/final", "vespasian.hello")
    assert p.returncode != 0 and "project" not in p.stdout
    (rd / "code/vespasian/hello.py").write_text("import os, sys; print('copy', os.getcwd(), sys.argv[1:])\n")
    p = _python(project, "-m", "vespasian.ops.pin", "exec", "runs/final", "vespasian.hello", "--x", "1")
    assert p.stdout.strip() == f"copy {project} ['--x', '1']"


# ---- the bot
def test_play_hands_a_pinned_leagues_versions_to_its_copy(project, monkeypatch, tmp_path):
    from vespasian.bot import __main__ as bot
    from vespasian.ops import pin

    rd = _pin(project)
    calls = []
    monkeypatch.setattr(pin, "_exec", lambda code, module, argv: calls.append((code, module, argv)) or sys.exit(99))
    monkeypatch.setattr(bot, "cmd_play", lambda a: 0)
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit):
        bot.main(["play", "--league", str(rd), "--model", "3", "--no-page"])
    code, module, argv = calls.pop()
    a = bot.parser().parse_args(argv)
    assert (code, module) == (rd / "code", "vespasian.bot")
    assert (a.cmd, a.model, a.no_page, a.league) == ("play", "3", True, str(rd))
    assert a.runtime == str(tmp_path / bot.DEFAULT_RUNTIME)                      # games stay where they were saved
    for spec in ("v0", "golden"):                                                # not from the league: no copy needed
        assert bot.main(["play", "--league", str(rd), "--model", spec]) == 0
    assert bot.main(["play", "--league", str(tmp_path)]) == 0                    # no pin
    assert calls == []


# ---- moving a stopped run to a newer commit
def test_update_moves_a_stopped_run_and_refuses_a_running_one(project, monkeypatch):
    from vespasian.ops import pin

    rd = _pin(project)
    old = json.loads((rd / "pin.json").read_text())["commit"]
    _break_the_project(project)
    monkeypatch.setattr(pin, "check", lambda run_dir, code, want=None: None)
    monkeypatch.setattr(pin, "_run_hash", lambda run_dir: "h")
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "vespasian.ops.supervisor", str(rd)])
    try:
        with pytest.raises(pin.PinError, match="running"):
            pin.update(rd, project)
    finally:
        child.kill()
        child.wait()
    rec = pin.update(rd, project)
    assert rec["commit"] == _git(project, "rev-parse", "HEAD") and [x["commit"] for x in rec["earlier"]] == [old]
    assert sorted(p.name for p in rd.iterdir()) == ["code", "pin.json"]
    assert _python(project, "-m", "vespasian.ops.supervisor", "runs/final").returncode == 0
    assert {s["mark"] for s in _seen(rd)} == {"merged later"}


def test_an_update_from_a_second_folder_keeps_the_runs_own_project_folder(project, monkeypatch, tmp_path):
    """The run's records may name files relative to the folder it was launched from, and the disk limits measure that one."""
    from vespasian.ops import pin

    rd = _pin(project)
    old = json.loads((rd / "pin.json").read_text())["commit"]
    second = tmp_path / "second"
    shutil.copytree(project, second, symlinks=True, ignore=shutil.ignore_patterns("runs"))
    _break_the_project(second)
    monkeypatch.setattr(pin, "check", lambda run_dir, code, want=None: None)
    monkeypatch.setattr(pin, "_run_hash", lambda run_dir: "h")
    rec = pin.update(rd, second)
    assert rec["commit"] == _git(second, "rev-parse", "HEAD") != old and rec["project_root"] == str(project)
    assert _python(project, "-m", "vespasian.ops.supervisor", "runs/final").returncode == 0
    assert {(s["mark"], s["project"], s["relative"]) for s in _seen(rd)} == {("merged later", str(project), True)}
    p = _python(project, "-m", "vespasian.ops.status", "runs/final")
    assert f"commit {rec['commit'][:12]}, moved from {old[:12]}" in p.stdout


def test_an_update_after_a_switch_keeps_the_way_back(project, monkeypatch):
    from vespasian.ops import pin

    rd = _pin(project)
    rec = json.loads((rd / "pin.json").read_text())
    (rd / "pin.json").write_text(json.dumps({**rec, "switch": {"snapshot": "/x/snap"}}))
    _break_the_project(project)
    monkeypatch.setattr(pin, "check", lambda run_dir, code, want=None: None)
    monkeypatch.setattr(pin, "_run_hash", lambda run_dir: "h")
    assert pin.update(rd, project)["switch"] == {"snapshot": "/x/snap"} == pin.record(rd)["switch"]


def test_the_tree_hash_is_what_the_first_version_made(tmp_path):
    """V1's pin holds a hash that b08c1b7's version made of its code."""
    import hashlib

    from vespasian.ops import pin

    for rel, text in (("a.py", "1"), ("b/c.py", "2"), ("node_modules/x", "3"), ("b/__pycache__/y", "4")):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    (tmp_path / "l").symlink_to("a.py")
    h = lambda b: hashlib.sha256(b).hexdigest()                                                         # noqa: E731
    want = h(f"a.py\t{h(b'1')}\nb/c.py\t{h(b'2')}\nl\t{h(b'a.py')}\n".encode())
    assert pin._tree_sha256(tmp_path) == want
    (tmp_path / "b/.DS_Store").write_text("the Finder's")
    assert pin._tree_sha256(tmp_path) == want
    (tmp_path / "b/new.py").write_text("")
    assert pin._tree_sha256(tmp_path) != want


def test_a_run_in_the_middle_of_a_switch_does_not_start_and_says_why(project):
    """ops/switch.py puts its journal in the pin's place."""
    rd = _pin(project)
    (rd / "pin.json").write_text(json.dumps({"format": "vespasian-switch/1", "why": "finish it with X"}))
    p = _python(project, "-m", "vespasian.ops.supervisor", "runs/final")
    assert p.returncode == 3 and "refused: finish it with X" in p.stderr
    assert not (rd / "seen.jsonl").exists()
    assert "finish it with X" in _python(project, "-m", "vespasian.ops.status", "runs/final").stdout


def test_a_failed_update_leaves_the_run_as_it_was(project, monkeypatch):
    from vespasian.ops import pin

    rd = _pin(project)
    before = (rd / "pin.json").read_text()
    _break_the_project(project)

    def refuse(run_dir, code, want=None):
        raise pin.PinError("the settings hash changed")
    monkeypatch.setattr(pin, "check", refuse)
    monkeypatch.setattr(pin, "_run_hash", lambda run_dir: "h")
    with pytest.raises(pin.PinError):
        pin.update(rd, project)
    assert (rd / "pin.json").read_text() == before and sorted(p.name for p in rd.iterdir()) == ["code", "pin.json"]
    assert pin.changed(rd) is False


def test_update_pins_a_run_that_was_launched_without_one(project, monkeypatch):
    from vespasian.ops import pin

    rd = project / "runs/final"
    rd.mkdir()
    (rd / "league.json").write_text("{}")
    monkeypatch.setattr(pin, "check", lambda run_dir, code, want=None: None)
    monkeypatch.setattr(pin, "_run_hash", lambda run_dir: "h")
    # it was started by hand with the usual command, which names the folder relative to the project
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "vespasian.ops.supervisor", "runs/final"],
                             cwd=project)
    try:
        with pytest.raises(pin.PinError, match="running"):
            pin.update(rd, project)
    finally:
        child.kill()
        child.wait()
    assert sorted(p.name for p in rd.iterdir()) == ["league.json"]
    rec = pin.update(rd, project)
    assert rec["earlier"] == [] and rec["commit"] == _git(project, "rev-parse", "HEAD")
    _break_the_project(project)
    p = _python(project, "-m", "vespasian.ops.supervisor", "runs/final")
    assert p.returncode == 0, p.stderr
    assert {(s["mark"], s["relative"]) for s in _seen(rd)} == {("launched", True)}    # "runs/..." still finds its files
    # undone by removing the copy and its record: the project folder's code again
    shutil.rmtree(rd / "code")
    (rd / "pin.json").unlink()
    assert _python(project, "-m", "vespasian.ops.supervisor", "runs/final").returncode == 0
    assert _seen(rd)[-1]["mark"] == "merged later"


# ---- the launch
def test_launch_starts_the_copy_and_a_refused_launch_leaves_no_run_folder(project, monkeypatch):
    from vespasian.ops import launch, pin, runcfg

    monkeypatch.setattr(launch, "ROOT", project)
    monkeypatch.setattr(runcfg, "config_hash", lambda cfg, root: "h")
    cfg = runcfg.template(run_seed=11, k_updates=40)
    rd = project / "runs/final"
    started = []
    monkeypatch.setattr(launch, "subprocess", SimpleNamespace(
        Popen=lambda argv, **kw: started.append((argv, kw)) or SimpleNamespace(pid=1)))

    def refuse(run_dir, code, want=None):
        raise pin.PinError("an add-on does not load")
    monkeypatch.setattr(pin, "check", refuse)
    assert launch._start(rd, cfg) == 2
    assert not rd.exists() and started == []
    monkeypatch.setattr(pin, "check", lambda run_dir, code, want=None: None)
    assert launch._start(rd, cfg) == 0
    argv, kw = started[0]
    assert argv[0] == str(rd / "code/.venv/bin/python") and argv[-2:] == ["vespasian.ops.supervisor", str(rd)]
    assert kw["cwd"] == rd / "code" and kw["env"]["PYTHONPATH"] == str(rd / "code")


# ---- the parts of the run that look at folders
def test_retention_and_the_saved_copy_leave_the_code_out(tmp_path):
    from vespasian.ops import disk, saved

    rd = tmp_path / "run"
    (rd / "code/workers").mkdir(parents=True)
    (rd / "code/workers/x.log").write_text("")
    (rd / "metrics").mkdir()
    (rd / "metrics/a.jsonl").write_text("{}\n")
    assert disk._files(rd) == ["metrics/a.jsonl"]
    (rd / "pin.json").write_text("{}")
    shutil.copytree(rd, tmp_path / "copy", ignore=saved._ignore(rd))
    assert sorted(p.name for p in (tmp_path / "copy").iterdir()) == ["metrics"]
