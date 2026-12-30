"""Moving a stopped, pinned run to a commit with another calculator build, and back (vespasian/ops/switch.py).

On a planted pair of folders: `proj`, the folder a small scripted run was launched and trained from (pinned), and `new`, a
second clone at a later commit whose calculator source, and so its build stamp, differs. Everything is this repository's own
code and really runs (start.sh, the supervisor, the run command, the add-ons); only the calculator add-on's build hash is
made up, because the tests cannot build a second calculator.

What must hold:
  - `plan` changes nothing, and each thing that must stop a switch does, with nothing changed;
  - `to` leaves the run on the new code under a new segment, going on from its save, without an override;
  - ended at any step (a process that vanishes at its Nth change on disk), the run starts on the old code, or refuses to
    start and trains nothing, or, after the last step, starts on the new code; `to` run again completes; `undo` gives the
    earlier state back byte for byte;
  - a failed last check rolls back; undo without new saves is exact, with new saves it keeps them.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import sysconfig
import time
import venv
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CALC = "calc/target/release/vespasian_calc.node"
ENCODER = "encoder/target/release/vespasian_encoder.node"
LIBRARIES = ("chooser/target/release/vespasian_chooser.so", "battles/target/release/vespasian_battles.so")
SHOWDOWN = ROOT / "node_modules/pokemon-showdown"
pytestmark = pytest.mark.skipif(not all((ROOT / x).exists() for x in (CALC, ENCODER, *LIBRARIES, SHOWDOWN)),
                                reason="needs the packages and the built libraries")


# ---------------------------------------------------------------------------------------------- the planted folders
def _git(root, *a) -> str:
    # no housekeeping: git would go on tidying a new repository in the background while the files are compared
    return subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "-c", "gc.auto=0", "-c", "maintenance.auto=false", *a],
                          cwd=root, check=True,
                          capture_output=True, text=True).stdout.strip()


def _packages(root: Path) -> None:
    """Small stand-ins that lead to the real packages by absolute links, so that a copy of them is quick."""
    venv.create(root / ".venv", with_pip=False, symlinks=True)
    site = next((root / ".venv").glob("lib/python*/site-packages"))
    (site / "real.pth").write_text(sysconfig.get_paths()["purelib"] + "\n")
    (root / "node_modules").mkdir()
    (root / "node_modules/pokemon-showdown").symlink_to(SHOWDOWN.resolve())


def _build(root: Path) -> str:
    """What building both add-ons gives: the calculator's "add-on" names the build of its source."""
    from vespasian.calc.buildhash import build_hash

    h = build_hash(root)
    (root / CALC).parent.mkdir(parents=True, exist_ok=True)
    (root / CALC).write_text(h)
    for rel in (ENCODER, *LIBRARIES):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, root / rel)
    return h


def _approve(root: Path, build: str, previous: str) -> None:
    m = json.loads((ROOT / "calc/manifest.json").read_text())
    m = {k: m[k] for k in ("showdown_commit", "files")} | {"build_hash": build, "verify_run_seed": None,
                                                           "focused_recheck": {"previous_build": previous}}
    (root / "calc/manifest.json").write_text(json.dumps(m, indent=1) + "\n")


def _plant(w: Path) -> None:
    proj, new = w / "proj", w / "new"
    skip = shutil.ignore_patterns("target", "scenarios", "fixtures", "tests", "__pycache__", ".DS_Store")
    proj.mkdir(parents=True)
    for d in ("vespasian", "engine/src", "engine/tools", "calc", "encoder", "chooser", "battles", "inputs", "sim", "data", "config", "models"):
        shutil.copytree(ROOT / d, proj / d, ignore=skip)
    for name in ("package.json", "pnpm-lock.yaml", "pnpm-workspace.yaml", "pyproject.toml", "uv.lock", ".gitignore",
                 "start.sh", "stop.sh", "status.sh"):
        shutil.copy2(ROOT / name, proj / name)
    binding = proj / "engine/src/calc/binding.js"
    old = "return require(addonPath);"
    text = binding.read_text()
    assert text.count(old) == 1
    binding.write_text(text.replace(old, "return Object.assign({}, require(%s), {buildHash: () => "
                                         "fs.readFileSync(addonPath, 'utf8').trim()});" % json.dumps(str(ROOT / CALC))))
    # the run's own code knows nothing of switches, as the code V1 was launched with
    pin, st = proj / "vespasian/ops/pin.py", proj / "vespasian/ops/status.py"
    now = pin.read_text(), st.read_text()
    a = now[0].index('    if isinstance(rec, dict) and rec.get("format") == SWITCHING:')
    b = now[0].index('    if not isinstance(rec, dict) or rec.get("format") != FORMAT:')
    pin.write_text(now[0][:a] + now[0][b:])
    (proj / "vespasian/ops/switch.py").rename(w / "switch.py")
    first = _build(proj)
    _approve(proj, first, "0" * 64)
    _git(proj, "init", "-q")
    _git(proj, "add", "-A")
    _git(proj, "commit", "-qm", "the code the run was launched with")
    _packages(proj)
    _git(w, "clone", "-q", str(proj), str(new))
    lib = new / "calc/core/src/lib.rs"
    lib.write_text(lib.read_text() + "// faster\n")
    (new / "vespasian/ops/pin.py").write_text(now[0])
    (w / "switch.py").rename(new / "vespasian/ops/switch.py")
    _approve(new, _build(new), first)
    _git(new, "add", "-A")
    _git(new, "commit", "-qm", "a faster calculator")
    _packages(new)


def _launch(proj: Path) -> Path:
    from vespasian.ops import pin, run, runcfg

    rd = proj / "runs/final"
    rd.mkdir(parents=True)
    cfg = run.dev_config(7727, k_updates=6, checkpoint_every_s=1, trainer="scripted", player="scripted",
                         scripted={"update_sleep_s": 0.05}, max_checks=500)
    cfg.update(runcfg.live_builds(proj))
    runcfg.write(rd / "run-config.json", cfg)
    pin.create(proj, rd)
    return rd


class World:
    def __init__(self, w: Path):
        self.w, self.proj, self.new, self.rd = w, w / "proj", w / "new", w / "proj/runs/final"
        self.snaps = w / "proj-snapshots"

    def sh(self, script, *args, env=None):
        return subprocess.run([str(self.proj / script), *args], cwd="/", capture_output=True, text=True, timeout=200)

    def switch(self, *args, cut=None):
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONSAFEPATH")}
        if cut is not None:
            env["VESPASIAN_SWITCH_CUT"] = str(cut)
        return subprocess.run([str(self.new / ".venv/bin/python"), "-m", "vespasian.ops.switch", *map(str, args)],
                              cwd=self.new, env=env, capture_output=True, text=True, timeout=300)

    def plan(self, *more):
        return self.switch("plan", self.rd, "--commit", "HEAD", *more)

    def to(self, *more, cut=None):
        return self.switch("to", self.rd, "--commit", "HEAD", "--reason", "faster calculator", *more, cut=cut)

    def undo(self, cut=None):
        return self.switch("undo", self.rd, cut=cut)

    def train(self, saves: int = 2) -> None:
        """Started as the user does, until it has made `saves` more saves, then stopped."""
        first = self.seq()
        s = self.sh("start.sh")
        assert s.returncode == 0, s.stdout + s.stderr
        end = time.monotonic() + 90
        while self.seq() < first + saves:
            assert time.monotonic() < end
            time.sleep(0.1)
        assert self.sh("stop.sh").returncode == 0

    def seq(self) -> int:
        return max((int(p.stem[5:]) for p in (self.rd / "rolling").glob("ckpt-*.json")), default=0)

    def pin(self) -> dict:
        return json.loads((self.rd / "pin.json").read_text())

    def segments(self) -> list:
        return json.loads((self.rd / "run-history.json").read_text())["segments"]

    def commit(self, which) -> str:
        return _git(which, "rev-parse", "HEAD")


def _files(top: Path) -> dict:
    """Every path below a folder and what it holds, for "byte for byte". Python's own caches aside."""
    out = {}
    for d, dirs, files in os.walk(top):
        dirs[:] = [x for x in dirs if x != "__pycache__"]
        for name in dirs + files:
            p = Path(d) / name
            out[p.relative_to(top).as_posix()] = (
                os.readlink(p) if p.is_symlink() else "dir" if p.is_dir() else hashlib.sha256(p.read_bytes()).hexdigest())
    return out


def _live(w: Path) -> list:
    out = subprocess.run(["ps", "-axww", "-o", "pid=", "-o", "command="], capture_output=True, text=True).stdout
    return [int(x.split()[0]) for x in out.splitlines() if f"{w}/proj/runs/" in x and "-m vespasian" in x]


def _copy(src: Path, dst: Path) -> None:
    subprocess.run(["cp", "-Rp", str(src), str(dst)], check=True)


@pytest.fixture(scope="module")
def planted(tmp_path_factory):
    """Planted once, at the place every test uses it (the run's records hold absolute paths), and kept beside it."""
    top = tmp_path_factory.mktemp("switch").resolve()
    w = World(top / "w")
    _plant(w.w)
    _launch(w.proj)
    w.train(4)
    assert len(w.segments()) == 1
    _copy(w.w, top / "kept")
    return w


@pytest.fixture()
def world(planted):
    shutil.rmtree(planted.w)
    _copy(planted.w.parent / "kept", planted.w)
    yield planted
    for pid in _live(planted.w):
        os.kill(pid, signal.SIGKILL)


def _on_the_old_code(w: World) -> None:
    assert w.pin()["commit"] == w.commit(w.proj) and not (w.rd / "switch-new").exists()


def _on_the_new_code(w: World) -> None:
    from vespasian.ops import pin, runcfg

    rec, cfg = w.pin(), runcfg.load(w.rd / "run-config.json")
    assert rec["commit"] == w.commit(w.new) and [x["commit"] for x in rec["earlier"]] == [w.commit(w.proj)]
    assert rec["project_root"] == str(w.proj)
    assert not pin.changed(w.rd) and not (w.rd / "switch-new").exists()
    assert (w.rd / "code/calc/core/src/lib.rs").read_text().endswith("// faster\n")
    assert cfg["calculator_build_hash"] == (w.new / CALC).read_text()
    last = w.segments()[-1]
    assert last["config_hash"] == runcfg.config_hash(cfg, w.rd / "code") and last["reason"] == "faster calculator"


# ---------------------------------------------------------------------------------------------- plan, and what is refused
def test_plan_changes_nothing(world):
    before = _files(world.w)
    p = world.plan()
    assert p.returncode == 0, p.stdout + p.stderr
    assert p.stdout.count("ok ") == 10 and "NO " not in p.stdout and "Ready" in p.stdout
    assert _files(world.w) == before


def _edit_json(p: Path, **kw) -> None:
    p.write_text(json.dumps({**json.loads(p.read_text()), **kw}, indent=1, sort_keys=True) + "\n")


def _commit_new(w: World, rel: str, text: str) -> None:
    (w.new / rel).write_text(text)
    _git(w.new, "commit", "-qam", "changed")


def _no_pin(w):
    (w.rd / "pin.json").unlink()


def _edited_copy(w):
    (w.rd / "code/vespasian/config.py").write_text("x = 1\n")


def _dirty(w):
    p = w.new / "vespasian/config.py"
    p.write_text(p.read_text() + "# not committed\n")


def _elsewhere(w):
    _git(w.new, "commit", "-q", "--allow-empty", "-m", "one more")


def _unrelated(w):
    _git(w.proj, "commit", "-q", "--amend", "-m", "another history")
    shutil.rmtree(w.new / ".git")
    _git(w.new, "init", "-q")
    _git(w.new, "add", "-A")
    _git(w.new, "commit", "-qm", "no ancestor")


def _lock_file(w):
    _commit_new(w, "uv.lock", (w.new / "uv.lock").read_text() + "\n")


def _config_edited(w):
    _edit_json(w.rd / "run-config.json", k_updates=7)


def _not_approved(w):
    _commit_new(w, "calc/manifest.json", (w.proj / "calc/manifest.json").read_text())


def _approved_over_another(w):
    _approve(w.new, (w.new / CALC).read_text(), "1" * 64)
    _git(w.new, "commit", "-qam", "changed")


def _addon_of_another_build(w):
    (w.new / CALC).write_text("2" * 64)


def _encoder_changed(w):
    p = w.new / "encoder/core/src/lib.rs"
    _commit_new(w, "encoder/core/src/lib.rs", p.read_text() + "// changed\n")


def _same_calculator(w):
    _commit_new(w, "calc/core/src/lib.rs", (w.proj / "calc/core/src/lib.rs").read_text())
    _build(w.new)


def _version_gone(w):
    (w.rd / "iterations/I0.pt").unlink()


def _saves_gone(w):
    for p in (w.rd / "rolling").glob("ckpt-*.json"):
        p.unlink()


REFUSALS = {"no pin": (_no_pin, "pin:", "no pin"), "copy edited": (_edited_copy, "pin:", "was changed"),
            "uncommitted": (_dirty, "new code:", "uncommitted"), "another commit": (_elsewhere, "new code:", "is at"),
            "no ancestor": (_unrelated, "new code:", "does not come after"),
            "lock file": (_lock_file, "lock files:", "uv.lock"), "configuration": (_config_edited, "history:", "not the run history's"),
            "not approved": (_not_approved, "approval:", "approves build"),
            "approved over another": (_approved_over_another, "approval:", "replaces build"),
            "add-on": (_addon_of_another_build, "add-ons:", "not loaded"),
            "encoder": (_encoder_changed, "settings:", "encoder_build_hash"),
            "same calculator": (_same_calculator, "settings:", "pin update"),
            "version file": (_version_gone, "newest save:", "I0.pt"), "no save": (_saves_gone, "newest save:", "no valid")}


@pytest.mark.parametrize("what", REFUSALS)
def test_what_is_refused_changes_nothing(world, what):
    plant, line, why = REFUSALS[what]
    commit = world.commit(world.new)
    plant(world)
    commit = commit if what == "another commit" else "HEAD"
    before = _files(world.w)
    for p in (world.switch("plan", world.rd, "--commit", commit),
              world.switch("to", world.rd, "--commit", commit, "--reason", "x")):
        assert p.returncode == 2, p.stdout + p.stderr
        row = next(x for x in p.stdout.splitlines() if x.startswith("NO "))
        assert line in row and why in p.stdout, p.stdout
        assert _files(world.w) == before


def test_more_refusals(world):
    before = _files(world.w)

    def refused(p, why):
        assert p.returncode == 2 and why in p.stdout + p.stderr, p.stdout + p.stderr
        assert _files(world.w) == before

    refused(world.to("--snapshots", world.proj / "backups"), "lies in the project folder")
    refused(world.switch("to", world.rd, "--commit", "HEAD", "--reason", " "), "--reason")
    refused(world.switch("to", world.rd, "--commit", "nonsense", "--reason", "x"), "rev-parse")
    refused(world.undo(), "nothing to undo")
    refused(world.switch("undo", world.proj), "not a run folder")
    # anything of the run: its supervisor, a process of the copy of its code
    for cmd in ([sys.executable, "-c", "import time; time.sleep(60)", "vespasian.ops.supervisor", str(world.rd)],
                [sys.executable, "-c", "import time; time.sleep(60)", "vespasian.bot", "play", "--league", "runs/final"],
                [sys.executable, "-c", "import time; time.sleep(60)", "showdown-live", "start"],
                [sys.executable, "-c", "import time; time.sleep(60)", "showdown-live", "start", "--league", str(world.rd)],
                [sys.executable, "-c", "import time; time.sleep(60)", f"{world.rd}/code/engine/src/worker.js"]):
        child = subprocess.Popen(cmd, cwd=world.proj)
        try:
            refused(world.to(), str(child.pid))
        finally:
            child.kill()
            child.wait()


def test_too_little_disk_is_refused(world, monkeypatch, capsys):
    from vespasian.ops import switch

    monkeypatch.setattr(switch, "ROOT", world.new)
    monkeypatch.setattr(switch.shutil, "disk_usage", lambda p: shutil._ntuple_diskusage(10**12, 10**12, 10**10 + 1))
    assert switch.main(["plan", str(world.rd), "--commit", "HEAD"]) == 2
    assert "must stay free" in capsys.readouterr().out


def test_the_folder_the_run_was_launched_from_is_refused(world):
    shutil.copy2(world.new / "vespasian/ops/switch.py", world.proj / "vespasian/ops/switch.py")
    _edit_json(world.rd / "pin.json", project_root=str(world.new))
    p = world.plan()
    assert p.returncode == 2 and "use a second folder" in p.stdout


# ---------------------------------------------------------------------------------------------- the move and the way back
def test_to_moves_the_run_and_undo_gives_the_very_same_folder_back(world):
    before, seq = _files(world.rd), world.seq()
    p = world.to()
    assert p.returncode == 0, p.stdout + p.stderr
    _on_the_new_code(world)
    snap = Path(world.pin()["switch"]["snapshot"])
    assert snap.parent == world.snaps and f"switch undo {world.rd}" in p.stdout + (snap / "UNDO.txt").read_text()
    assert _files(snap / "run") == before                                        # a whole run folder
    now = _files(world.rd)
    moved = {"pin.json", "run-config.json", "run-history.json"}
    assert {k: v for k, v in now.items() if not k.startswith("code") and k not in moved} == \
        {k: v for k, v in before.items() if not k.startswith("code") and k not in moved}
    s = world.sh("status.sh")
    assert f"commit {world.commit(world.new)[:12]}, moved from {world.commit(world.proj)[:12]}" in s.stdout
    again = world.to()                                                           # twice
    assert again.returncode == 0 and "already" in again.stdout and _files(world.rd) == now
    p = world.undo()
    assert p.returncode == 0 and "exactly as it was" in p.stdout, p.stdout + p.stderr
    assert _files(world.rd) == before
    assert world.undo().returncode == 2
    world.train()
    assert len(world.segments()) == 1 and world.seq() > seq
    p = world.to()                                                               # and once more after an undo
    assert p.returncode == 0, p.stdout + p.stderr
    _on_the_new_code(world)


def _only_the_node_lock(w):
    """The new folder with the run's own calculator, and another pnpm-lock.yaml: a package update."""
    _commit_new(w, "calc/core/src/lib.rs", (w.proj / "calc/core/src/lib.rs").read_text())
    _approve(w.new, _build(w.new), "3" * 64)
    _commit_new(w, "pnpm-lock.yaml", (w.new / "pnpm-lock.yaml").read_text() + "\n# newer\n")


def _showdown_copy(w, change) -> None:
    """The new folder's Showdown as a copy of its own, under pnpm's folder name (it holds the commit), with one change."""
    real, nm = SHOWDOWN.resolve(), w.new / "node_modules"
    (nm / "pokemon-showdown").unlink()
    home = nm / ".pnpm" / real.parent.parent.name / "node_modules"
    home.mkdir(parents=True)
    for p in real.parent.iterdir():
        if p.name != "pokemon-showdown" and not p.name.startswith("."):
            (home / p.name).symlink_to(p.resolve())
    shutil.copytree(real, home / "pokemon-showdown", symlinks=True, ignore=shutil.ignore_patterns("node_modules"))
    (nm / "pokemon-showdown").symlink_to(home / "pokemon-showdown")
    change(home / "pokemon-showdown")


def test_a_node_package_update_moves_the_run_only_when_asked_and_undo_brings_it_back(world):
    from vespasian.ops import runcfg

    _only_the_node_lock(world)
    before, old = _files(world.rd), runcfg.load(world.rd / "run-config.json")
    p = world.to()
    assert p.returncode == 2 and "pnpm-lock.yaml" in p.stdout and _files(world.rd) == before
    p = world.plan("--node-packages")
    assert p.returncode == 0 and "files compared" in p.stdout and _files(world.rd) == before, p.stdout + p.stderr
    p = world.to("--node-packages")
    assert p.returncode == 0, p.stdout + p.stderr
    first, last = world.segments()
    assert world.pin()["commit"] == world.commit(world.new) and runcfg.load(world.rd / "run-config.json") == old
    assert last["config_hash"] == runcfg.config_hash(old, world.rd / "code") != first["config_hash"]
    world.train()                                                                # start.sh, and no override
    seq = world.seq()
    p = world.undo()
    assert p.returncode == 0 and "Kept: all training" in p.stdout, p.stdout + p.stderr
    _on_the_old_code(world)
    assert world.segments()[-1]["config_hash"] == first["config_hash"]
    world.train()
    assert world.seq() > seq


def test_a_package_update_that_the_games_would_notice_is_refused(world):
    _only_the_node_lock(world)
    _showdown_copy(world, lambda d: (d / "config/avatars.json").write_text("{}"))              # a server's leftover
    p = world.plan("--node-packages")
    assert p.returncode == 0, p.stdout + p.stderr
    moves = world.new / "node_modules/pokemon-showdown/dist/data/moves.js"
    moves.write_text(moves.read_text() + "// changed\n")
    before = _files(world.rd)
    for p in (world.plan("--node-packages"), world.to("--node-packages")):
        assert p.returncode == 2 and "dist/data/moves.js" in p.stdout and _files(world.rd) == before, p.stdout + p.stderr


@pytest.mark.parametrize("what", ["nothing differs", "another lock", "calculator"])
def test_node_packages_allows_nothing_else(world, what):
    if what != "calculator":
        _only_the_node_lock(world)
    if what == "nothing differs":
        _commit_new(world, "pnpm-lock.yaml", (world.proj / "pnpm-lock.yaml").read_text())
    elif what == "another lock":
        _lock_file(world)
    else:
        _commit_new(world, "pnpm-lock.yaml", (world.new / "pnpm-lock.yaml").read_text() + "\n# newer\n")
    before = _files(world.rd)
    p = world.to("--node-packages")
    why = {"nothing differs": "leave out --node-packages", "another lock": "uv.lock", "calculator": "no setting may change"}[what]
    assert p.returncode == 2 and why in p.stdout and _files(world.rd) == before, p.stdout + p.stderr


def test_undo_after_new_training_keeps_it(world):
    config, code = (world.rd / "run-config.json").read_bytes(), _files(world.rd / "code")
    assert world.to().returncode == 0
    world.train()                                                                # start.sh, and no override
    assert [s["n"] for s in world.segments()] == [1, 2]
    seq, league = world.seq(), (world.rd / "league.json").read_bytes()
    p = world.undo()
    assert p.returncode == 0 and "Kept: all training" in p.stdout, p.stdout + p.stderr
    assert world.seq() == seq and (world.rd / "league.json").read_bytes() == league
    assert (world.rd / "run-config.json").read_bytes() == config and _files(world.rd / "code") == code
    old, new, back = world.segments()
    assert back["config_hash"] == old["config_hash"] and back["previous_hash"] == new["config_hash"]
    _on_the_old_code(world)
    world.train()
    assert len(world.segments()) == 3
    p = world.to()
    assert p.returncode == 0, p.stdout + p.stderr
    world.train()
    assert len(world.segments()) == 4


def _update(w: World) -> str:
    """A bug fix that leaves the calculator alone, taken by the usual `pin update`. -> the commit"""
    _commit_new(w, "package.json", (w.new / "package.json").read_text() + "\n")
    p = subprocess.run([str(w.new / ".venv/bin/python"), "-m", "vespasian.ops.pin", "update", str(w.rd)], cwd=w.new, capture_output=True,
                       text=True, env={k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONSAFEPATH")})
    assert p.returncode == 0, p.stdout + p.stderr
    return w.commit(w.new)


@pytest.mark.parametrize("trained", [False, True])
def test_undo_still_works_after_a_pin_update(world, trained):
    before, first = _files(world.rd), world.pin()["commit"]
    assert world.to().returncode == 0
    switched = world.pin()
    if trained:
        world.train()
    fixed = _update(world)
    assert world.pin()["switch"] == switched["switch"] and world.pin()["commit"] == fixed != switched["commit"]
    if trained:
        world.train()
    seq = world.seq()
    p = world.undo()
    assert p.returncode == 0, p.stdout + p.stderr
    if trained:
        assert "Kept: all training" in p.stdout and world.seq() == seq
        assert [x["commit"] for x in world.pin()["earlier"]] == [first, switched["commit"], fixed]
    else:
        assert _files(world.rd) == before
    _on_the_old_code(world)
    world.train()


def test_the_finders_files_in_the_runs_code_are_told_not_refused(world):
    pin = world.rd / "code/vespasian/ops/pin.py"
    assert "DS_Store" in pin.read_text()                                         # (the planted old code is today's)
    (world.rd / "code/vespasian/.DS_Store").write_text("x")
    p = world.plan()
    assert p.returncode == 0 and "Finder" not in p.stdout, p.stdout + p.stderr


def test_undo_after_a_start_that_reached_no_save(world):
    before = _files(world.rd)
    assert world.to().returncode == 0
    snap = Path(world.pin()["switch"]["snapshot"])
    log = world.rd / "metrics/losses.jsonl"
    log.write_text(log.read_text() + "more\n")
    (world.rd / "workers/deep").mkdir(parents=True)
    (world.rd / "workers/deep/w.log").write_text("x")
    (world.rd / "heartbeat.json").unlink()
    (world.rd / "rolling/ckpt-99999999.pt").write_text("half a save")            # no sidecar: not a save
    p = world.undo()
    assert p.returncode == 0, p.stdout + p.stderr
    assert _files(world.rd) == before
    assert (snap / "after-switch/workers/deep/w.log").read_text() == "x"
    assert (snap / "after-switch/metrics/losses.jsonl").read_text().endswith("more\n")


def test_the_moves_by_hand_in_undo_txt(world):
    before = _files(world.rd)
    assert world.to().returncode == 0
    world.train()
    text = (Path(world.pin()["switch"]["snapshot"]) / "UNDO.txt").read_text()
    mv = [x.strip() for x in text.splitlines() if x.strip().startswith("mv ")]
    assert len(mv) == 3
    _copy(world.w, world.w.parent / "aside")
    for x in mv[:2]:
        subprocess.run(x, shell=True, check=True)
    assert _files(world.rd) == before
    shutil.rmtree(world.w)
    (world.w.parent / "aside").rename(world.w)
    assert world.undo().returncode == 0                                          # the same after the undo command
    for x in mv:
        subprocess.run(x, shell=True, check=True)
    assert _files(world.rd) == before
    world.train()


def test_a_failed_last_check_takes_the_switch_back(world, monkeypatch, capsys):
    from vespasian.ops import switch

    before, real = _files(world.rd), switch._inside

    def refuse(code, conf_dir, rd, want, project):
        if conf_dir == rd:
            raise RuntimeError("planted")
        return real(code, conf_dir, rd, want, project)
    monkeypatch.setattr(switch, "ROOT", world.new)
    monkeypatch.setattr(switch, "_inside", refuse)
    assert switch.main(["to", str(world.rd), "--commit", "HEAD", "--reason", "x"]) == 1
    err = capsys.readouterr().err
    assert "taken back" in err and "planted" in err and "starts as usual" in err
    assert _files(world.rd) == before


def test_a_run_started_by_hand_while_it_is_copied_is_left_alone(world, monkeypatch):
    """The supervisor's own command does not take ./start.sh's lock."""
    from vespasian.ops import switch

    real = switch._prepare

    def meanwhile(rd, f, reason):
        out = real(rd, f, reason)
        with open(rd / "metrics/losses.jsonl", "a") as fh:
            fh.write("trained on\n")
        return out
    monkeypatch.setattr(switch, "ROOT", world.new)
    monkeypatch.setattr(switch, "_prepare", meanwhile)
    before = _files(world.rd)
    assert switch.main(["to", str(world.rd), "--commit", "HEAD", "--reason", "x"]) == 2
    now = _files(world.rd)
    assert {k for k in now if now[k] != before.get(k)} == {"metrics/losses.jsonl"} and now.keys() == before.keys()


def test_a_damaged_snapshot_is_never_used(world):
    assert world.to().returncode == 0
    now = _files(world.rd)
    f = Path(world.pin()["switch"]["snapshot"]) / "run/league.json"
    f.write_text(f.read_text() + " ")
    p = world.undo()
    assert p.returncode == 2 and "was changed" in p.stderr and _files(world.rd) == now


def test_the_lock_works_both_ways(world):
    fd = os.open(world.rd, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        for p in (world.to(), world.undo()):
            assert p.returncode == 2 and "start.sh" in p.stderr
        s = world.sh("start.sh")                                                 # what a switch holds stops ./start.sh
        assert s.returncode == 2 and "another ./start.sh" in s.stderr
    finally:
        os.close(fd)


# ---------------------------------------------------------------------------------------------- ended at every step
def _start_attempt(w: World) -> str:
    """What ./start.sh does in this state: "old" or "new" (it trains on that code) or "refused" (and nothing trained)."""
    held = {k: v for k, v in _files(w.rd).items() if not k.startswith(("code", "switch-new", "supervisor.std"))}
    journal = "vespasian-switch" in (w.rd / "pin.json").read_text()
    if not journal:
        w.train(1)
        cmd = json.loads((w.rd / "supervisor.jsonl").read_text().splitlines()[-1])
        assert cmd["event"] == "stopped"
        return "new" if w.pin()["commit"] == w.commit(w.new) else "old"
    s = w.sh("start.sh")
    assert s.returncode == 1 and "The run is not going" in s.stdout and "pin.json" in s.stdout, s.stdout + s.stderr
    p = subprocess.run([str(w.proj / ".venv/bin/python"), "-m", "vespasian.ops.run", str(w.rd)], cwd=w.proj,
                       capture_output=True, text=True, timeout=100)
    assert p.returncode == 3 and "refused" in p.stderr
    # the new code says what to do
    p = subprocess.run([str(w.new / ".venv/bin/python"), "-m", "vespasian.ops.supervisor", str(w.rd)], cwd=w.new,
                       capture_output=True, text=True, timeout=100)
    assert p.returncode == 3 and "switch undo" in p.stderr, p.stderr
    assert {k: v for k, v in _files(w.rd).items() if not k.startswith(("code", "switch-new", "supervisor.std"))} == held
    for name in ("supervisor.stderr.log", "supervisor.stdout.log"):
        (w.rd / name).write_bytes((w.logs / name).read_bytes())                  # the refusal's own line in the log
    return "refused"


def _matrix(world, begin, command, after):
    """`command` ended at its 1st, 2nd, ... step until it gets through; `after(state, name)` judges each."""
    base = world.w.parent / "at"
    shutil.rmtree(base, ignore_errors=True)
    begin()
    _copy(world.w, base)
    seen = []
    for n in range(1, 60):
        shutil.rmtree(world.w)
        _copy(base, world.w)
        p = command(n)
        if p.returncode == 0:
            break
        assert p.returncode == 99, p.stdout + p.stderr
        seen.append(p.stderr.strip().splitlines()[-1].removeprefix("cut after: "))
        cut = world.w.parent / "cut"
        shutil.rmtree(cut, ignore_errors=True)
        _copy(world.w, cut)
        after(seen[-1], cut)
    shutil.rmtree(base)
    return seen


def _again(world, cut: Path) -> None:
    shutil.rmtree(world.w)
    _copy(cut, world.w)


def test_to_ended_at_every_step(world):
    before = _files(world.rd)
    world.logs = world.w.parent / "kept/proj/runs/final"
    states = {}

    def after(name, cut):
        states[name] = _start_attempt(world)
        if states[name] == "old":                                                # it trained on: a new `to` takes that along
            seq = world.seq()
            assert world.to().returncode == 0 and world.seq() == seq
            _on_the_new_code(world)
        if states[name] != "refused":
            _again(world, cut)
        p = world.undo()                                                         # undo: byte for byte the earlier state
        assert p.returncode in (0, 2), (name, p.stdout + p.stderr)
        _on_the_old_code(world)
        assert _files(world.rd) == before, name
        _again(world, cut)
        p = world.to()                                                           # the same command again: done
        assert p.returncode == 0, (name, p.stdout + p.stderr)
        _on_the_new_code(world)
        assert len(world.segments()) == 2

    seen = _matrix(world, lambda: None, lambda n: world.to(cut=n), after)
    _on_the_new_code(world)
    print(json.dumps(states, indent=1))
    order = [states[x] for x in seen]
    assert order == sorted(order, key=["old", "refused", "new"].index) and set(order) == {"old", "refused", "new"}
    assert len(seen) >= 10


@pytest.mark.parametrize("trained", [False, True])
def test_undo_ended_at_every_step(world, trained):
    before = _files(world.rd)
    world.logs = world.w.parent / "kept/proj/runs/final"
    states, kept = {}, {}

    def begin():
        assert world.to().returncode == 0
        if trained:
            world.train(1)
            world.logs = world.w.parent / "logs"
            world.logs.mkdir(exist_ok=True)
            for name in ("supervisor.stderr.log", "supervisor.stdout.log"):
                shutil.copy2(world.rd / name, world.logs / name)
        else:
            (world.rd / "metrics/losses.jsonl").write_text("no save was reached\n")
        kept.update({k: v for k, v in _files(world.rd).items() if not k.startswith("code")})

    def check(name):
        _on_the_old_code(world)
        now = _files(world.rd)
        if not trained:
            assert now == before, name
            return
        assert {k: v for k, v in now.items() if k.startswith("code")} == {k: v for k, v in before.items() if k.startswith("code")}
        mine = {"pin.json", "run-config.json", "run-history.json"}
        assert {k: v for k, v in now.items() if not k.startswith("code") and k not in mine} == \
            {k: v for k, v in kept.items() if k not in mine}, name
        assert now["run-config.json"] == before["run-config.json"] and [s["n"] for s in world.segments()] == [1, 2, 3]

    def after(name, cut):
        states[name] = _start_attempt(world)
        if states[name] != "refused":
            _again(world, cut)
        p = world.undo()
        assert p.returncode in (0, 2), (name, p.stdout + p.stderr)
        check(name)

    seen = _matrix(world, begin, lambda n: world.undo(cut=n), after)
    check("the end")
    print(json.dumps(states, indent=1))
    order = [states[x] for x in seen]
    assert order == sorted(order, key=["new", "refused", "old"].index) and "refused" in order


def test_the_way_back_can_itself_be_ended_at_every_step(world):
    """`to` ended in the middle of its moves; the command that takes it back ended at every step of its own."""
    before = _files(world.rd)
    world.logs = world.w.parent / "kept/proj/runs/final"

    def begin():
        for n in range(1, 60):
            p = world.to(cut=n)
            if "to: run-history.json" in p.stderr:
                return
            _again(world, world.w.parent / "kept")
        raise AssertionError("that step was not found")

    def after(name, cut):
        if "vespasian-switch" in (world.rd / "pin.json").read_text():
            assert _start_attempt(world) == "refused"
        p = world.undo()
        assert p.returncode in (0, 2), (name, p.stdout + p.stderr)
        assert _files(world.rd) == before, name

    seen = _matrix(world, begin, lambda n: world.undo(cut=n), after)
    assert len(seen) >= 5 and _files(world.rd) == before
