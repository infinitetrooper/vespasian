"""A run is pinned to the commit it was launched from: it keeps its own copy of the code and never reads the project
folder's again, so merging, pulling, rebuilding and testing there cannot change or stop it.

`ops.launch` makes the copy; everything the run starts, and every restart, comes from it. A plain copy, not a git
worktree: it needs no branch, and it is deleted with the run folder.

    RUN_DIR/code/      the committed files of one commit, the project's .venv and node_modules, and the four built libraries
                       (on the Mac's disk an APFS clone, which takes no space until a file changes)
    RUN_DIR/pin.json   {"format", "commit", "project_root", "created", "tree_sha256", "earlier": [the pins before it]}

    hand_over(run_dir, module, argv, verify=False) -> Path(run_dir)
        the first step of the commands that take a run folder (supervisor, run, status). In a run without a
        pin, or already inside the copy, it returns. Otherwise this process becomes the same command started from the
        copy (exec: same pid, same output files). PinError when the copy is missing or, with verify, was changed
    create(root, run_dir)      makes the copy and the record; PinError (nothing left behind) when tracked files have
                               uncommitted changes, or the packages or an add-on are missing
    check(run_dir, code, want) asks the copy itself whether it can run this run's configuration
    update(run_dir, root)      moves a stopped run to the project folder's present commit (a bug fix), or pins one that
                               was launched without a pin; refused when it would change the run's configuration hash
                               (settings and lock files). The record keeps naming the folder the run was launched from.
                               ops.switch moves a run whose calculator build changes, which this refuses; its undo still
                               works after an update
    commit(root), project_root(root)    of the code at root: the pin's when root is a copy, else git's and root

    python -m vespasian.ops.pin update RUN_DIR
    python -m vespasian.ops.pin exec RUN_DIR MODULE [ARGS...]     any command, run with the run's own code

The Showdown bot (showdown-live) is not one of these commands: it plays a run's versions with the project folder's code,
and the version store refuses a version made for other model inputs.

Not pinned: the Python and Node programs themselves (the copy names the exact Python file, but does not hold it), so
neither is to be removed while a run is going. This module imports only the standard library: it must start even when
the project folder is half way through a merge.
"""
from __future__ import annotations

import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FORMAT = "vespasian-pin/1"
SWITCHING = "vespasian-switch/1"        # pin.json while ops.switch moves the run: nothing starts, in any version of this file
CODE = "code"
RECORD = "pin.json"
PACKAGES = (".venv", "node_modules")
ADDONS = ("calc/target/release/vespasian_calc.node", "encoder/target/release/vespasian_encoder.node",
          "chooser/target/release/vespasian_chooser.so", "battles/target/release/vespasian_battles.so")
NOT_CODE = {*PACKAGES, "runs", ".cache", "__pycache__"}      # not in tree_sha256: too large, or written while running
FINDER = ".DS_Store"                    # the Finder writes one into any folder someone opens in it: never part of the code
RUNNERS = ("vespasian.ops.supervisor", "vespasian.ops.run", "vespasian.bot")
BOT = "showdown-live"                   # `python showdown-live start`; without --league it plays from runs/final

_LOAD_ADDONS_JS = """
const root = process.argv[1];
// asked(): production, except in development with VESPASIAN_CALC_VERIFY=1; check_settings then refuses a real run
require(root + '/engine/src/calc/binding').load({mode: require(root + '/engine/src/calc/mode').asked('production')});
require(root + '/engine/src/encoder4/index').load();
"""


class PinError(RuntimeError):
    """The run cannot be pinned, or cannot run from its pinned copy."""


# ---------------------------------------------------------------------------------------------- reading a pin
def record(run_dir) -> dict | None:
    """The run's pin, or None for a run without one."""
    p = Path(run_dir) / RECORD
    try:
        rec = json.loads(p.read_text())
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        raise PinError(f"{p}: unreadable ({e})") from None
    if isinstance(rec, dict) and rec.get("format") == SWITCHING:
        raise PinError(rec["why"])
    if not isinstance(rec, dict) or rec.get("format") != FORMAT:
        raise PinError(f"{p}: not a pin of this format ({FORMAT})")
    return rec


def _own(root) -> dict | None:
    root = Path(root)
    return record(root.parent) if root.name == CODE else None


def project_root(root) -> Path:
    """The project folder a copy was made from (the disk limits cover all of it); root itself when it is not a copy."""
    rec = _own(root)
    return Path(rec["project_root"]) if rec and Path(rec["project_root"]).is_dir() else Path(root)


def commit(root) -> str | None:
    rec = _own(root)
    if rec:
        return rec["commit"]
    try:
        return _git(root, "rev-parse", "HEAD").strip() or None
    except PinError:
        return None


def _git(root, *args) -> str:
    try:
        # without the option `git status` may write its index again, and these commands only look
        p = subprocess.run(["git", "--no-optional-locks", *args], cwd=root, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as e:
        raise PinError(f"git {args[0]} could not run: {e}") from None
    if p.returncode != 0:
        raise PinError(f"git {args[0]} failed: {p.stderr.strip()}")
    return p.stdout


def _tree_sha256(code: Path) -> str:
    lines = []
    for d, dirs, files in os.walk(code):
        dirs[:] = [x for x in dirs if x not in NOT_CODE]
        for name in files:
            if name == FINDER:
                continue
            p = Path(d) / name
            data = os.readlink(p).encode() if p.is_symlink() else p.read_bytes()
            lines.append(f"{p.relative_to(code).as_posix()}\t{hashlib.sha256(data).hexdigest()}\n")
    return hashlib.sha256("".join(sorted(lines)).encode()).hexdigest()


def changed(run_dir) -> bool:
    """Whether the copy's code or add-ons differ from what was launched."""
    return _tree_sha256(Path(run_dir) / CODE) != record(run_dir)["tree_sha256"]


def finder_note(run_dir) -> str:
    """"" or what to do about the Finder's files in the copy, when the copy's own version of this file takes them for a change
    of the code (it did until 2026-12-24) and so will not start the run."""
    code = Path(run_dir).resolve() / CODE
    try:
        if "DS_Store" in (code / "vespasian/ops/pin.py").read_text():
            return ""
    except OSError:
        return ""
    n = 0
    for _, dirs, files in os.walk(code):
        dirs[:] = [x for x in dirs if x not in NOT_CODE]
        n += FINDER in files
    return "" if not n else (f"the Finder left {n} {FINDER} file(s) in the run's code. They change nothing, but the run's own older code takes "
                             f"them for a change and refuses to start; remove them:  find {shlex.quote(str(code))} -name {FINDER} -delete")


# ---------------------------------------------------------------------------------------------- running from the copy
def command(code, module: str, argv) -> list:
    # -P: the working folder (often the project folder) is not searched for modules; PYTHONPATH names the copy
    return [str(Path(code) / ".venv" / "bin" / "python"), "-P", "-m", module, *map(str, argv)]


def environment(code) -> dict:
    # PYTHONSAFEPATH: the same as -P for every Python the command starts
    return {**os.environ, "PYTHONPATH": str(code), "PYTHONSAFEPATH": "1"}


def _exec(code: Path, module: str, argv) -> None:
    sys.stdout.flush()
    sys.stderr.flush()
    cmd = command(code, module, argv)
    os.execve(cmd[0], cmd, environment(code))


def hand_over(run_dir, module: str, argv, verify: bool = False) -> Path:
    run_dir = Path(run_dir)
    rec = record(run_dir)
    code = run_dir.resolve() / CODE
    if rec is None or ROOT == code:
        return run_dir
    if not (code / ".venv" / "bin" / "python").exists():
        raise PinError(f"this run is pinned to commit {rec['commit'][:12]}, but its copy is missing or its Python is "
                       f"gone ({code}); it is not run with other code")
    if verify and changed(run_dir):
        raise PinError(f"the run's own copy of the code ({code}) was changed after it was made from commit "
                       f"{rec['commit'][:12]}; undo that, or move the run to the project folder's commit with "
                       f"`python -m vespasian.ops.pin update {run_dir}`")
    whole = str(run_dir.resolve())
    _exec(code, module, [whole if str(a) == str(run_dir) else a for a in argv])
    raise AssertionError("exec returned")


# ---------------------------------------------------------------------------------------------- making the copy
def problems(root) -> list:
    """Why the project folder cannot be pinned as it is; [] when it can."""
    root = Path(root)
    out = [f"{rel} is missing" for rel in (*PACKAGES, *ADDONS) if not (root / rel).exists()]
    edits = _git(root, "status", "--porcelain", "--untracked-files=no").splitlines()
    if edits:
        out.append(f"{len(edits)} tracked file(s) have uncommitted changes, which a pinned run would not get: "
                   + ", ".join(x[3:] for x in edits[:5]))
    return out


def _copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    src = src.resolve()
    if sys.platform == "darwin":
        if subprocess.run(["cp", "-cRp", str(src), str(dst)], capture_output=True).returncode == 0:
            return
        if dst.is_dir():
            shutil.rmtree(dst)                      # what a refused clone (not an APFS disk) left
        cmd = ["cp", "-Rp", str(src), str(dst)]
    else:
        cmd = ["cp", "-a", "--reflink=auto", str(src), str(dst)]
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise PinError(f"copying {src} failed: {p.stderr.strip()[-500:]}")


def _own_links(root: Path, code: Path) -> None:
    """Absolute links into the project folder are pointed at the copy's own file."""
    for name in PACKAGES:
        src = (root / name).resolve()
        for d, dirs, files in os.walk(code / name):
            for p in (Path(d) / x for x in dirs + files):
                if not p.is_symlink() or not os.path.isabs(os.readlink(p)):
                    continue
                target = Path(os.readlink(p))
                if target.is_relative_to(src):
                    target = code / name / target.relative_to(src)
                elif target.is_relative_to(root):
                    target = code / target.relative_to(root)
                else:
                    continue
                p.unlink()
                p.symlink_to(os.path.relpath(target, p.parent))


def _own_python(root: Path, code: Path) -> None:
    """The copy names the Python program by its real file: uv's folder for "3.15" is a link that moves to a newer
    patch release when Python is upgraded."""
    real = Path(os.path.realpath(root / ".venv" / "bin" / "python"))
    link = code / ".venv" / "bin" / "python"
    link.unlink()
    link.symlink_to(real)
    cfg = code / ".venv" / "pyvenv.cfg"
    cfg.write_text("".join(f"home = {real.parent}\n" if x.split("=")[0].strip() == "home" else x
                           for x in cfg.read_text().splitlines(keepends=True)))


def _build(root: Path, code: Path, old: dict | None = None) -> dict:
    """The copy at `code`, and its record (not written). `old`: the pin it follows. The run stays the project folder's it
    was launched from: its records may name files relative to that one, and the disk limits measure it. A run that ops.switch
    moved keeps the way back ("switch" names the snapshot): an update cannot change a setting, so the calculator is still the
    one it was switched to, and `undo` compares the settings, the snapshot and the newest save itself before it moves anything."""
    why = problems(root)
    if why:
        raise PinError("; ".join(why))
    head = _git(root, "rev-parse", "HEAD").strip()
    code.mkdir()
    with tempfile.TemporaryDirectory() as tmp:
        tar = Path(tmp) / "code.tar"
        _git(root, "archive", "--format=tar", "-o", str(tar), head)
        with tarfile.open(tar) as t:
            t.extractall(code, filter="tar")
    for rel in (*PACKAGES, *ADDONS):
        _copy(root / rel, code / rel)
    _own_links(root, code)
    _own_python(root, code)
    return {"format": FORMAT, "commit": head, "project_root": old["project_root"] if old else str(root),
            "created": time.time(), "tree_sha256": _tree_sha256(code),
            "earlier": [*old["earlier"], {k: old[k] for k in ("commit", "created")}] if old else [],
            **({"switch": old["switch"]} if old and old.get("switch") else {})}


def _write_record(run_dir: Path, rec: dict) -> None:
    tmp = run_dir / f"{RECORD}.tmp{os.getpid()}"
    tmp.write_text(json.dumps(rec, indent=1) + "\n")
    os.replace(tmp, run_dir / RECORD)


def create(root, run_dir) -> dict:
    root, run_dir = Path(root).resolve(), Path(run_dir).resolve()
    code = run_dir / CODE
    if code.exists() or (run_dir / RECORD).exists():
        raise PinError(f"{run_dir} is already pinned")
    try:
        rec = _build(root, code)
        _write_record(run_dir, rec)
    except BaseException:
        shutil.rmtree(code, ignore_errors=True)
        raise
    return rec


# ---------------------------------------------------------------------------------------------- checking and moving it
def _check_here(run_dir) -> str:
    """Run inside a copy: its add-ons load, and it accepts the run's configuration. -> the configuration's hash"""
    from vespasian.ops import audit, run, runcfg

    p = subprocess.run(["node", "-e", _LOAD_ADDONS_JS, str(ROOT)], capture_output=True, text=True, timeout=300)
    if p.returncode != 0:
        raise PinError(f"an add-on does not load: {p.stderr.strip()[-800:]}")
    cfg = runcfg.load(Path(run_dir) / "run-config.json")
    run.check_settings(cfg, ROOT)
    trainer = cfg.get("trainer") or {}
    if (trainer.get("actor") or {}).get("rust"):
        from vespasian.rschooser import chooser

        chooser.library()
    if trainer.get("rust_game_threads") is not None:
        from vespasian.rsbattles import pool

        pool.library()
    audit.assert_no_cache(cfg, ROOT)
    return runcfg.config_hash(cfg, ROOT)


def check(run_dir, code, want: str | None = None) -> None:
    p = subprocess.run(command(code, "vespasian.ops.pin", ["check", str(run_dir)]), cwd=code, env=environment(code),
                       capture_output=True, text=True, timeout=900)
    if p.returncode != 0:
        raise PinError(f"the pinned copy cannot run this configuration: {(p.stderr or p.stdout).strip()[-1000:]}")
    got = p.stdout.split()[-1]
    if want is not None and got != want:
        raise PinError(f"the configuration hash is {want}, but with the pinned copy's lock files it is {got}")


def _names(word: str, whole: Path) -> bool:
    parts = Path(word).parts
    return Path(word) == whole if os.path.isabs(word) else \
        len(parts) > 1 and ".." not in parts and whole.parts[-len(parts):] == parts


def _bot_of(words: list, whole: Path) -> bool:
    """`python showdown-live start` playing a version of this run: the default run is not named on its command line."""
    at = next((i for i, w in enumerate(words[:-1]) if Path(w).name == BOT and words[i + 1] == "start"), None)
    if at is None or any(w.split("=")[0] == "--model-file" for w in words):
        return False
    if not any(w.split("=")[0] == "--league" for w in words):
        return whole.parts[-2:] == ("runs", "final")
    return any(_names(w.removeprefix("--league="), whole) for w in words)


def running(run_dir, bots: bool = True) -> list:
    """The pids of the supervisor, run and (unless bots is False) bot processes of this run. A pinned run's always name its whole path; one
    started by hand without a pin may name it as `runs/final`, so the end of the path is enough."""
    whole = Path(run_dir).resolve()
    out = subprocess.run(["ps", "-axww", "-o", "pid=,command="], capture_output=True, text=True, timeout=60).stdout
    pids = []
    for line in out.splitlines():
        pid, _, cmd = line.strip().partition(" ")
        words = cmd.split()
        ours = any(m in words for m in RUNNERS) and any(_names(w, whole) for w in words)
        if (ours or bots and _bot_of(words, whole)) and int(pid) != os.getpid():
            pids.append(int(pid))
    return pids


def _run_hash(run_dir) -> str:
    from vespasian.ops import runcfg

    cur = runcfg.History(run_dir).current()
    if cur is None:
        raise PinError(f"{run_dir} has not started yet; launch it again instead")
    return cur["config_hash"]


def update(run_dir, root=ROOT) -> dict:
    run_dir = Path(run_dir).resolve()
    old = record(run_dir)
    if not run_dir.is_dir():
        raise PinError(f"{run_dir} does not exist")
    pids = running(run_dir)
    if pids:
        raise PinError(f"{run_dir} is still running (pids {pids}); stop it first")
    code, new, gone = (run_dir / x for x in (CODE, f"{CODE}.new", f"{CODE}.old"))
    if gone.exists() and not code.exists():
        gone.rename(code)                               # an update that was cut off between its two renames
    for d in (new, gone):
        shutil.rmtree(d, ignore_errors=True)
    try:
        rec = _build(Path(root).resolve(), new, old)
        check(run_dir, new, _run_hash(run_dir))
    except BaseException:
        shutil.rmtree(new, ignore_errors=True)
        raise
    if code.exists():
        code.rename(gone)
    new.rename(code)
    _write_record(run_dir, rec)
    shutil.rmtree(gone, ignore_errors=True)
    return rec


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    try:
        if len(argv) == 2 and argv[0] == "update":
            rec = update(argv[1], project_root(ROOT))
            print(f"the run is now pinned to commit {rec['commit'][:12]}; start it with "
                  f"`python -m vespasian.ops.supervisor {argv[1]}`")
            return 0
        if len(argv) >= 3 and argv[0] == "exec":
            if record(argv[1]) is None:
                raise PinError(f"{argv[1]} is not pinned")
            hand_over(argv[1], argv[2], argv[3:])
            raise PinError("already running from this run's copy")
        if len(argv) == 2 and argv[0] == "check":
            print(_check_here(argv[1]))
            return 0
    except (PinError, ValueError, RuntimeError) as e:       # a refused configuration is one of the last two
        print(f"refused: {e}", file=sys.stderr)
        return 2
    print("usage: python -m vespasian.ops.pin update RUN_DIR | exec RUN_DIR MODULE [ARGS...]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
