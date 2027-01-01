"""Moves a stopped, pinned run to a newer commit when the only setting that changes is the calculator's build stamp, and
back. (A fix that leaves the calculator alone is `ops.pin update`, which refuses any changed setting.)
With --node-packages: when the only thing that changes is pnpm-lock.yaml, and every Node package the game workers load
holds the very same files in both copies. No setting changes then, only the configuration's hash, which covers the lock files.
With --model: to the settings that models/<name>.json holds in the new commit, with the run's own seed. Only settings in MAY_CHANGE
may differ; the shape of the model, what its inputs mean, its teams, and its sheets never do. The builds of the Rust libraries may
change with it. This one also runs from the folder the run was launched from:
    ./stop.sh, commit the new settings to main, pull, then
    python -m vespasian.ops.switch to RUN_DIR --commit HEAD --model models/<name>.json [--k N] --reason TEXT
A saved learning rate outside the new settings' range is refused; inside it, the run goes on with the saved one.

Without --model, run from a second folder checked out at the new commit, with its packages and add-ons built; never from
the folder the run was launched from:

    python -m vespasian.ops.switch plan RUN_DIR --commit SHA [--snapshots DIR] [--node-packages]
        every check, a line each; changes nothing
    python -m vespasian.ops.switch to   RUN_DIR --commit SHA --reason TEXT [--snapshots DIR] [--node-packages]
        the checks, a snapshot of the run folder, then the move. DIR (default: runs/snapshots in the project folder, which git
        ignores) lies outside the run folder and on the run's own volume. The disk limits count what is in the project folder
    python -m vespasian.ops.switch undo RUN_DIR
        no save since the move: the run folder exactly as it was. With new saves: they stay, and the old code and the old
        stamp come back under another segment of the run's history
    Exit codes: 0 done; 2 refused, nothing changed; 1 failed: the last lines say what state the run is in and what to do

How a cut-off (kill -9, a closed window) stays safe. What the run is, is always what RUN_DIR/pin.json says, and that file is
only ever replaced whole:
    the old pin        the run starts on the old code. Copying and checking happen here, in RUN_DIR/switch-new and beside the
                       snapshots; what is left of them is thrown away by the next command
    a journal          (format pin.SWITCHING, which no version of ops/pin.py takes for a pin) nothing starts. Only now do the
                       code, run-config.json and run-history.json move, one rename each. "phase": "checking" = none has yet
    the new pin        the run starts on the new code; "switch" in it names the snapshot, for undo
A cut-off `to` is always taken back by the next command (`to` then begins again), a cut-off `undo` is always finished by it.

    SNAPSHOT/run/            the run folder before the move; the old code/ is moved here, so it is a whole run folder
    SNAPSHOT/snapshot.json   every file's size and sha256, the newest save, the two commits
    SNAPSHOT/after-switch/   what undo took out of the run folder. Nothing but copies of the code is ever deleted
    SNAPSHOT/UNDO.txt        how to go back, also by hand

VESPASIAN_SWITCH_CUT=N (tests only): the process ends at once at its Nth step.
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from vespasian.ops import ctl, pin, runcfg
from vespasian.ops.ckpt import RollingStore, sha256_file
from vespasian.ops.disk import project_bytes

ROOT = Path(__file__).resolve().parents[2]
STAGE = "switch-new"
CONFIG, HISTORY, SETTINGS = "run-config.json", "run-history.json", "settings.json"
STAMP = "calculator_build_hash"
# what --model may change, by its place in the run's configuration (a name ending in "." is everything below it)
MAY_CHANGE = (STAMP, *runcfg.RUST_BUILDS, "k_updates", "ppo.", "opponent_mix.", "trainer.", "gate.plateau", "gate.min_gain.", "gate.first_updates",
              "gate.record_every", "settings.sha256", "settings.plateau", "settings.min_gain.", "settings.first_updates",
              "settings.record_every", "settings.speed.", "settings.gate_benchmark.", "settings.gate_benchmark_also")
SNAPSHOT_FORMAT = "vespasian-switch-snapshot/1"
NODE_LOCK = "pnpm-lock.yaml"
SERVER_WRITES = ("config/avatars.json", "config/suspects.json")     # a Showdown server that ran here leaves them (also .NEW)
NOT_RUN = {pin.CODE, STAGE, pin.RECORD}          # top-level names in a run folder that are not the run's own files


class Refused(RuntimeError):
    """Nothing was changed."""


class Failed(RuntimeError):
    """Something was changed; the message says what state the run is in."""


def say(text: str) -> None:
    print(text, flush=True)


# ---------------------------------------------------------------------------------------------- small steps
_steps = 0


def _cut(name: str) -> None:
    """After every change on disk: the place where a test ends the process."""
    global _steps
    _steps += 1
    if os.environ.get("VESPASIAN_SWITCH_CUT") == str(_steps):
        print(f"cut after: {name}", file=sys.stderr, flush=True)
        os._exit(99)


def _sync(d: Path) -> None:
    fd = os.open(d, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _move(src: Path, dst: Path, name: str) -> None:
    os.rename(src, dst)
    _sync(dst.parent)
    _sync(src.parent)
    _cut(name)


def _set_pin(rd: Path, text: str, name: str) -> None:
    """pin.json replaced whole. The temporary file lies in RUN_DIR/switch-new, which every command clears."""
    (rd / STAGE).mkdir(exist_ok=True)
    tmp = rd / STAGE / "pin.tmp"
    with open(tmp, "w") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    _move(tmp, rd / pin.RECORD, name)


def _clear(rd: Path) -> bool:
    if not (rd / STAGE).exists():
        return False
    shutil.rmtree(rd / STAGE)
    _cut("switch-new removed")
    return True


@contextlib.contextmanager
def _lock(rd: Path):
    """The lock ./start.sh takes, so neither runs while the other does."""
    fd = os.open(rd, os.O_RDONLY)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Refused(f"a ./start.sh or another switch is working on {rd} right now") from None
        yield
    finally:
        os.close(fd)


def live(rd: Path) -> list:
    """The pids of everything of this run: supervisor, run, bot, and whatever runs from its copy of the code."""
    found = {*pin.running(rd), *(pid for _, pid, d in ctl.processes() if d == rd)}
    for line in ctl._ps("-axww", "-o", "pid=", "-o", "command=").splitlines():
        pid, _, cmd = line.strip().partition(" ")
        if f"{rd}/{pin.CODE}/" in cmd and int(pid) != os.getpid():
            found.add(int(pid))
    return sorted(found)


def _refuse_live(rd: Path) -> None:
    pids = live(rd)
    if pids:
        raise Refused(f"something of this run is still going (pids {pids}); ./stop.sh first, and end the bot")


def _command(*args) -> str:
    return f"cd {shlex.quote(str(ROOT))} && {shlex.quote(sys.executable)} -m vespasian.ops.switch {shlex.join(map(str, args))}"


def _why(output: str) -> str:
    """The line of a failed Python or Node program that says what was wrong, without its trace."""
    lines = [x.strip() for x in output.splitlines() if x.strip()] or ["no message"]
    named = re.compile(r"[\w.]*(Error|Refused|Mismatch|Halted|NonFinite|Checkpoint|Caching\w*)\w*: ")
    return next((x for x in reversed(lines) if named.match(x)), lines[-1])


# ---------------------------------------------------------------------------------------------- what is in a folder
def _walk(top: Path):
    """(relative path, path) of everything of a run's in a folder, not its code, its pin or what the Finder leaves."""
    for d, dirs, files in os.walk(top):
        if Path(d) == top:
            dirs[:] = [x for x in dirs if x not in NOT_RUN]
            files = [x for x in files if x not in NOT_RUN]
        for name in dirs + [x for x in files if x != ".DS_Store"]:
            p = Path(d) / name
            yield p.relative_to(top).as_posix(), p


def _tree(top: Path) -> dict:
    out = {}
    for rel, p in _walk(top):
        if p.is_symlink():
            out[rel] = {"link": os.readlink(p)}
        elif p.is_dir():
            out[rel] = {"dir": True}
        else:
            out[rel] = {"bytes": p.stat().st_size, "sha256": sha256_file(p)}
    return out


def _stats(rd: Path) -> dict:
    """Cheap: whether anything was written since. Not folders (their times move when switch-new comes and goes)."""
    return {rel: (st.st_size, st.st_mtime_ns, st.st_ino) for rel, p in _walk(rd)
            if p.is_symlink() or not p.is_dir() for st in [p.lstat()]}


def _newest(rd: Path) -> dict:
    saves = RollingStore(rd / "rolling").valid()
    if not saves:
        raise Refused(f"{rd} holds no valid save")
    return {"seq": saves[0]["seq"], "sha256": saves[0]["sha256"]}


# ---------------------------------------------------------------------------------------------- asking a copy of the code
def _check(conf_dir: str, run_dir: str) -> dict:
    """Run by _inside with another tree's code, which may be older than this file: whether that code takes the
    configuration in conf_dir and can go on from run_dir's newest save, as the run's own start does it (ops/run.py,
    league/loop.py, selfplay/learner.py). Reads only."""
    import torch

    from vespasian.league import guard, loop, model_api, versions
    from vespasian.league.state import LeagueState
    from vespasian.ops import run
    from vespasian.train.ppo import saved_lr
    from vespasian.train.ppo5 import FastPPOTrainer

    h = pin._check_here(conf_dir)                       # the add-ons, the settings, the live builds
    cfg = runcfg.load(Path(conf_dir) / CONFIG)
    meta, payload = RollingStore(Path(run_dir) / "rolling").latest()
    if payload["format"] != loop.PAYLOAD_FORMAT:
        raise RuntimeError(f"the newest save's format is {payload['format']!r}")
    doc, tr, g = payload["league"], payload["trainer"], cfg["gate"]
    want = loop.LoopConfig(run_seed=cfg["run_seed"], k_updates=cfg["k_updates"], pairs=g["pairs"], eval_pairs=g["eval_pairs"],
                           rating_pairs=g["rating_pairs"], pool=run.pool_of(cfg), model_config=run.model_config_of(cfg),
                           **getattr(run, "league_options", lambda _: {})(cfg))         # (code from before MD V2 has none)
    if doc["config"] != loop._jsonable(want.identity()):
        raise RuntimeError(f"the save belongs to {doc['config']}, not to {want.identity()}")
    LeagueState.from_json(doc["state"])
    guard.assert_finite(tr["weights"], "the save's weights")
    guard.assert_finite(tr["optimizer"], "the save's optimiser state")
    getattr(run, "check_early_ending", lambda *_: None)(cfg, int((tr["state"] or {}).get("games") or 0))      # (undo: older code)
    ppo = runcfg.ppo_config(cfg["ppo"])
    lr = saved_lr(tr["optimizer"])
    if ppo.lr_schedule == "adaptive" and not ppo.lr_min <= lr <= ppo.lr_max:
        raise RuntimeError(f"the save's learning rate {lr!r} is outside {ppo.lr_min!r} to {ppo.lr_max!r}")
    if (tr["state"] or {}).get("lr", lr) != lr:
        raise RuntimeError(f"the save names two learning rates, {tr['state']['lr']!r} and {lr!r}")
    model = model_api.build(run.model_config_of(cfg), seed=0)
    model.load_state_dict(tr["weights"])
    trainer = FastPPOTrainer(model, ppo, device="cpu")
    trainer.opt.load_state_dict(tr["optimizer"])
    for p in trainer.params:
        for k, v in trainer.opt.state.get(p, {}).items():
            if torch.is_tensor(v) and v.dim() and v.shape != p.shape:
                raise RuntimeError(f"the save's optimiser state {k} has shape {tuple(v.shape)}, its weight {tuple(p.shape)}")
    if tr.get("shuffle") is not None:
        trainer.load_shuffle_state(tr["shuffle"])
    # version files, by the paths the run itself will use from this working folder
    paths = {r["path"] for r in doc["records"]} | set(((tr["state"] or {}).get("paths") or {}).values())
    for path in sorted(paths):
        versions.check_meta(versions.read_meta(path), path)
    best = next(r["path"] for r in doc["records"] if r["version"] == doc["best"])
    if versions.load_optimizer_state(best) is None:
        raise RuntimeError(f"the best version's optimiser state is missing ({best})")
    if doc["in_progress"]:
        versions.load_version(doc["in_progress"]["path"])
    return {"config_hash": h, "seq": meta["seq"], "updates": int((tr["state"] or {}).get("updates") or tr["step"]), "lr": lr,
            "next_lr": lr if ppo.lr_schedule == "adaptive" else ppo.lr,        # (a steady rate is the settings')
            "versions": len(doc["records"])}


def _inside(code: Path, conf_dir: Path, rd: Path, want: str, project: str) -> dict:
    """_check with the code at `code`, from the folder the run works in. RuntimeError with the reason when it says no."""
    cmd = [str(code / ".venv/bin/python"), "-P", str(Path(__file__).resolve()), "_check", str(conf_dir), str(rd)]
    p = subprocess.run(cmd, cwd=project, env=pin.environment(code), capture_output=True, text=True, timeout=1800)
    if p.returncode != 0:
        raise RuntimeError(f"the code at {code} cannot go on with this run: {_why(p.stderr or p.stdout)}")
    out = json.loads(p.stdout.splitlines()[-1])
    if out["config_hash"] != want:
        raise RuntimeError(f"the code at {code} gives the configuration hash {out['config_hash']}, not {want}")
    return out


# ---------------------------------------------------------------------------------------------- the Node packages
# Loads every module of the engine a run uses and all of Showdown's data; prints {package: {file: sha256}} for each package
# a loaded file lies in: ALL files of the package, so what it would load later is compared too. A module that does not
# load ends it with an error. engine/src/harness, reference and bot are for tests and for playing on Showdown, not for a run.
_PACKAGES_JS = r"""
const fs = require('fs'), path = require('path'), crypto = require('crypto'), root = fs.realpathSync(process.argv[1]);
const skip = new Set(['harness', 'reference', 'gen', 'bot', 'worker.js']);
const files = (d, out = []) => {
	for (const e of fs.readdirSync(d, {withFileTypes: true}).sort((a, b) => a.name < b.name ? -1 : 1)) {
		if (e.name === 'node_modules' || e.name === '.DS_Store') continue;
		if (e.isDirectory()) files(path.join(d, e.name), out); else out.push(path.join(d, e.name));
	}
	return out;
};
const load = d => {
	for (const e of fs.readdirSync(d, {withFileTypes: true})) {
		if (skip.has(e.name)) continue;
		if (e.isDirectory()) load(path.join(d, e.name)); else if (e.name.endsWith('.js')) require(path.join(d, e.name));
	}
};
require(require.resolve('pokemon-showdown', {paths: [root]})).Dex.includeData();
load(path.join(root, 'engine/src'));
const out = {};
for (const f of Object.keys(require.cache).map(x => fs.realpathSync(x)).sort()) {
	const m = /^(.*\/node_modules\/((?:@[^/]+\/)?[^/]+))\//.exec(f);
	if (!m || out[m[2]]) continue;
	out[m[2]] = {};
	for (const x of files(m[1])) {
		const what = fs.lstatSync(x).isSymbolicLink() ? fs.readlinkSync(x) : fs.readFileSync(x);
		out[m[2]][path.relative(m[1], x)] = crypto.createHash('sha256').update(what).digest('hex');
	}
}
fs.writeSync(1, JSON.stringify(out));
process.exit(0);
"""


def _node_packages(root: Path) -> dict:
    with tempfile.TemporaryFile() as out:                       # a file: a pipe may take less than all of it at once
        p = subprocess.run(["node", "-e", _PACKAGES_JS, str(root)], stdout=out, stderr=subprocess.PIPE, text=True, timeout=600)
        if p.returncode != 0:
            raise Refused(f"the engine at {root} does not load: {_why(p.stderr)}")
        out.seek(0)
        got = json.loads(out.read())
    if not got.get("pokemon-showdown"):
        raise Refused(f"the engine at {root} loaded no Showdown")
    return got


def _same_packages(old: Path, new: Path) -> str:
    a, b = ({k: {x: h for x, h in v.items() if k != "pokemon-showdown" or not x.startswith(SERVER_WRITES)}
             for k, v in _node_packages(root).items()} for root in (old, new))
    if a.keys() != b.keys():
        raise Refused(f"the game workers load other packages: {', '.join(sorted(a.keys() ^ b.keys()))}")
    bad = [f"{k}/{x}" for k in a for x in sorted(a[k].keys() | b[k].keys()) if a[k].get(x) != b[k].get(x)]
    if bad:
        raise Refused(f"{len(bad)} file(s) of the packages the game workers load differ, such as {bad[0]}")
    return f"the {len(a)} packages the game workers load are the same, {sum(map(len, a.values()))} files compared"


# ---------------------------------------------------------------------------------------------- the checks
class _NotReached(Exception):
    pass


class _Facts(dict):
    def __missing__(self, key):
        raise _NotReached


def _bytes(p: Path) -> int:
    out = subprocess.run(["du", "-sk", str(p.resolve())], capture_output=True, text=True).stdout.split()
    return int(out[0]) * 1024


def _differs(a: dict, b: dict) -> list:
    x, y = (dict(runcfg._leaves(c)) for c in (a, b))
    return [".".join(k) for k in sorted({*x, *y}) if k not in x or k not in y or x[k] != y[k]]


def _may_change(key: str) -> bool:
    return any(key == m or key == m.rstrip(".") or m.endswith(".") and key.startswith(m) for m in MAY_CHANGE)


def survey(rd: Path, commit: str, snapshots=None, packages: bool = False, model=None, k=None) -> tuple:
    """-> ([(ok, what, detail)], facts). Reads only. Every check runs, also after one that fails."""
    rows, f = [], _Facts()

    def refuse_if(bad, why) -> None:
        if bad:
            raise Refused(why)

    def pinned():
        rec = pin.record(rd)
        refuse_if(rec is None, "the run has no pin")
        refuse_if(not (rd / pin.CODE / ".venv/bin/python").exists(), "its copy of the code, or that copy's Python, is missing")
        refuse_if(pin.changed(rd), "its copy of the code was changed after it was made")
        f["old"], f["project"] = rec, rec["project_root"]
        refuse_if(not Path(f["project"]).is_dir(), f"the folder it was launched from is gone ({f['project']})")
        note = pin.finder_note(rd)
        return f"commit {rec['commit'][:12]}, launched from {f['project']}" + (f"\n    ! {note}" if note else "")

    def stopped():
        _refuse_live(rd)
        return "nothing of it is going"

    def source():
        why = pin.problems(ROOT)
        refuse_if(why, "; ".join(why))
        head = pin._git(ROOT, "rev-parse", "HEAD").strip()
        want = pin._git(ROOT, "rev-parse", "--verify", f"{commit}^{{commit}}").strip()
        refuse_if(head != want, f"{ROOT} is at {head[:12]}, not at {want[:12]}")
        refuse_if(head == f["old"]["commit"], "the run is on this commit already")
        refuse_if(model is None and ROOT == Path(f["project"]).resolve(), "this is the folder the run was launched from; use a second folder")
        try:
            pin._git(ROOT, "merge-base", "--is-ancestor", f["old"]["commit"], head)
        except pin.PinError:
            raise Refused(f"{head[:12]} does not come after the run's commit {f['old']['commit'][:12]}") from None
        if model is not None:
            try:
                pin._git(ROOT, "ls-files", "--error-unmatch", str(Path(model).resolve()))
            except pin.PinError:
                raise Refused(f"{model} is not in the commit") from None
        f["new"] = head
        return f"{ROOT}, clean, at {head[:12]}, which comes after {f['old']['commit'][:12]}"

    def locks():
        a, b = runcfg.lock_hashes(rd / pin.CODE), runcfg.lock_hashes(ROOT)
        bad = [k for k in a if a[k] != b[k]]
        if packages:
            refuse_if(NODE_LOCK not in bad, f"{NODE_LOCK} equals the run's: leave out --node-packages")
            bad.remove(NODE_LOCK)
            refuse_if(bad, f"these differ from the run's too: {', '.join(bad)}")
            return f"only {NODE_LOCK} differs; {_same_packages(rd / pin.CODE, ROOT)}"
        refuse_if(bad, f"these differ from the run's: {', '.join(bad)}")
        return f"all {len(a)} equal the run's"

    def history():
        f["cfg"] = runcfg.load(rd / CONFIG)
        f["old_hash"] = runcfg.config_hash(f["cfg"], rd / pin.CODE)
        cur = runcfg.History(rd).current()
        refuse_if(cur is None or cur["config_hash"] != f["old_hash"],
                  f"the configuration's hash {f['old_hash']} is not the run history's last ({cur and cur['config_hash']})")
        return f"segment {cur['n']}, hash {f['old_hash'][:12]}"

    def asked(cfg):
        from vespasian import models

        s = models.load(model)
        cand = models.render(s, run_seed=cfg["run_seed"], k_updates=k or cfg["k_updates"], dev=cfg["dev"], dev_run=cfg.get("dev_run"), root=ROOT)
        if cfg["dev"]:
            cand.update({x: cfg[x] for x in ("checkpoint_every_s", "disk")})        # a development run's own
            cand["trainer"].update({x: cfg["trainer"][x] for x in ("lockstep", "device")})
        diff = _differs(cfg, cand)
        refuse_if(not diff, "no setting and no build changes: `python -m vespasian.ops.pin update` is the command for that")
        bad = [x for x in diff if not _may_change(x)]
        refuse_if(bad, f"these can't change in a run that has begun: {', '.join(bad)}")
        f["cand"], f["new_hash"], f["model"] = cand, runcfg.config_hash(cand, ROOT), models.dumps(s)
        old, new = (dict(runcfg._leaves(c)) for c in (cfg, cand))
        show = lambda v: str(v)[:12] if isinstance(v, str) else json.dumps(v)
        at = [(x, tuple(x.split("."))) for x in diff if x != "settings.sha256"]
        return f"new hash {f['new_hash'][:12]}; changes:" + "".join(
            f"\n    {x}: {show(old[p]) if p in old else 'not set'} -> {show(new[p]) if p in new else 'not set'}" for x, p in at)

    def settings():
        old, new = runcfg.live_builds(rd / pin.CODE), runcfg.live_builds(ROOT)
        cfg = f["cfg"]
        for k, v in old.items():
            refuse_if(cfg[k] != v, f"the run's {k} is {cfg[k]}, but its own code is build {v}")
        if model is not None:
            return asked(cfg)
        cand = {**cfg, **new}
        diff = [k for k in cand if cand[k] != cfg.get(k)]
        if packages:
            refuse_if(diff, f"with --node-packages no setting may change, and these would: {', '.join(diff)}")
            f["cand"], f["new_hash"] = cand, runcfg.config_hash(cand, ROOT)
            return f"none changes; new hash {f['new_hash'][:12]}, for the lock file"
        refuse_if(not diff, "the calculator's build is the same: `python -m vespasian.ops.pin update` is the command for that")
        refuse_if(diff != [STAMP], f"these settings would change: {', '.join(diff)}")
        f["cand"], f["new_hash"] = cand, runcfg.config_hash(cand, ROOT)
        return f"only {STAMP} changes, {cfg[STAMP][:12]} to {cand[STAMP][:12]}; new hash {f['new_hash'][:12]}"

    def manifest():
        m = json.loads((ROOT / "calc/manifest.json").read_text())
        new, old = f["cand"][STAMP], f["cfg"][STAMP]
        prev = (m.get("focused_recheck") or {}).get("previous_build")
        refuse_if(m.get("build_hash") != new, f"calc/manifest.json approves build {m.get('build_hash')}, not {new}")
        if new == old:
            return f"build {new[:12]}, the run's own, is the approved one"
        refuse_if(prev != old, f"calc/manifest.json's approval replaces build {prev}, not the run's {old}")
        return f"approves {new[:12]} in place of {prev[:12]}"

    def addons():
        p = subprocess.run(["node", "-e", pin._LOAD_ADDONS_JS, str(ROOT)], capture_output=True, text=True, timeout=300)
        refuse_if(p.returncode != 0, _why(p.stderr))
        return "both load in production mode"

    def disk():
        project = Path(f["project"]).resolve()
        out = Path(snapshots).resolve() if snapshots else project / "runs" / "snapshots"
        refuse_if(out.is_relative_to(rd), f"{out} lies in the run folder, which is what gets copied; name another with --snapshots")
        there = next(p for p in (out, *out.parents) if p.exists())
        refuse_if(os.stat(there).st_dev != os.stat(rd).st_dev, f"{out} is not on the run's volume")
        need = sum(_bytes(p) for p in rd.iterdir() if p.name not in NOT_RUN) + \
            sum(_bytes(ROOT / x) for x in pin.PACKAGES) + 100_000_000
        free, floor = shutil.disk_usage(there).free, f["cfg"]["disk"]["min_free_bytes"]
        refuse_if(free - need < floor, f"{need / 1e9:.1f} GB may be needed and {floor / 1e9:.1f} GB must stay free; "
                                       f"{free / 1e9:.1f} GB are free")
        used, cap = project_bytes(project), f["cfg"]["disk"]["cap_bytes"]
        refuse_if(out.is_relative_to(project) and used + need >= cap, f"{need / 1e9:.1f} GB may be needed, the project folder holds "
                  f"{used / 1e9:.1f} GB, and the run stops at {cap / 1e9:.1f} GB")
        f["out"] = out
        return f"at most {need / 1e9:.1f} GB needed, {free / 1e9:.1f} GB free; the snapshot goes to {out}"

    def save():
        with tempfile.TemporaryDirectory() as tmp:
            runcfg.write(Path(tmp) / CONFIG, f["cand"])
            got = _inside(ROOT, Path(tmp), rd, f["new_hash"], f["project"])
        f["save"] = _newest(rd)
        return (f"save {got['seq']} ({got['updates']} updates, learning rate {got['lr']:.4g}) and {got['versions']} version "
                f"file(s) load in the new code")

    for what, check in (("pin", pinned), ("stopped", stopped), ("new code", source), ("lock files", locks),
                        ("history", history), ("settings", settings), ("approval", manifest), ("add-ons", addons),
                        ("disk", disk), ("newest save", save)):
        try:
            rows.append((True, what, check()))
        except _NotReached:
            rows.append((False, what, "not checked: it needs a check above that failed"))
        except Exception as e:  # noqa: BLE001  whatever a check stumbles over is a refusal
            rows.append((False, what, str(e) if isinstance(e, (Refused, RuntimeError)) else f"{type(e).__name__}: {e}"))
    return rows, f


def _show(rows) -> bool:
    for ok, what, detail in rows:
        say(f"{'ok ' if ok else 'NO '} {what + ':':<13}{detail}")
    return all(ok for ok, _, _ in rows)


# ---------------------------------------------------------------------------------------------- the snapshot
UNDO = """How to take back the switch of {rd}
from commit {old} to {new}.

1. The command (the run must be stopped):
     {undo}
   No save since the switch: the run folder is exactly as before. With new saves: the training since then stays, on the old
   code. Then start the run as usual.

2. By hand, to exactly before the switch although it has trained since (stop the run first; the training since the switch
   is put aside, not deleted). Two moves:
     mv {run} {snap}/run-after-switch
     mv {snap}/run {run}
   If {snap}/run/code is not there (the undo command has put the old code back already), then also, before
   the start:
     mv {snap}/run-after-switch/code {run}/code
"""


def _snapshot(rd: Path, f: dict) -> Path:
    name = f"{rd.name}-before-{f['new'][:12]}-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}"
    part, final = f["out"] / f"{rd.name}.partial", f["out"] / name
    shutil.rmtree(part, ignore_errors=True)
    try:
        (part / "run").mkdir(parents=True)
        for p in sorted(rd.iterdir()):
            if p.name in (pin.CODE, STAGE):
                continue
            if p.is_symlink():
                raise Refused(f"{p} is a link; a run folder holds none")
            pin._copy(p, part / "run" / p.name)
        _cut("files copied to the snapshot")
        files = _tree(rd)
        if _tree(part / "run") != files or (part / "run" / pin.RECORD).read_bytes() != (rd / pin.RECORD).read_bytes():
            raise Refused("the snapshot is not equal to the run folder")
        if _newest(part / "run") != f["save"]:
            raise Refused("the newest save is not the one that was checked")
        size = sum(x.get("bytes", 0) for x in files.values())
        (part / "snapshot.json").write_text(json.dumps(
            {"format": SNAPSHOT_FORMAT, "run_dir": str(rd), "from": f["old"]["commit"], "to": f["new"], "created": time.time(),
             "pin": (rd / pin.RECORD).read_text(), "save": f["save"], "count": len(files), "bytes": size, "files": files}, indent=1) + "\n")
        q = {"rd": rd, "run": shlex.quote(str(rd)), "snap": shlex.quote(str(final))}
        (part / "UNDO.txt").write_text(UNDO.format(old=f["old"]["commit"], new=f["new"], undo=_command("undo", rd), **q))
        os.sync()
        _move(part, final, "snapshot complete")
    except BaseException:
        shutil.rmtree(part, ignore_errors=True)
        raise
    say(f"snapshot: {final} ({len(files)} entries, {size / 1e9:.2f} GB, every file compared)")
    return final


def _open_snapshot(rd: Path, snap: Path) -> dict:
    """snapshot.json, after comparing the snapshot with it: undo never starts from a damaged one."""
    try:
        d = json.loads((snap / "snapshot.json").read_text())
    except (OSError, ValueError) as e:
        raise Refused(f"the snapshot {snap} cannot be read ({e})") from None
    if d.get("format") != SNAPSHOT_FORMAT or d["run_dir"] != str(rd):
        raise Refused(f"{snap} is not a snapshot of {rd}")
    if _tree(snap / "run") != d["files"] or (snap / "run" / pin.RECORD).read_text() != d["pin"]:
        raise Refused(f"the snapshot {snap} was changed after it was made")
    return d


# ---------------------------------------------------------------------------------------------- the moves
def _journal(rd: Path) -> dict | None:
    try:
        j = json.loads((rd / pin.RECORD).read_text())
    except (OSError, ValueError):
        return None
    return j if isinstance(j, dict) and j.get("format") == pin.SWITCHING else None


def _block(rd: Path, doing: str, snap: Path, before: str, phase: str) -> None:
    """From here to the next pin the run does not start. `before`: pin.json's text until now."""
    why = f"a switch of this run to other code was cut off. Finish it: {_command('undo', rd)}"
    _set_pin(rd, json.dumps({"format": pin.SWITCHING, "why": why, "doing": doing, "phase": phase, "snapshot": str(snap),
                             "pin": before}, indent=1) + "\n", f"journal: {doing}, {phase}")


def _swap_code(rd: Path, new_home: Path, code: Path, name: str) -> None:
    """The copy at `code` becomes the run's; the one it replaces goes to new_home. Goes on after a cut between the two."""
    if not code.exists():
        return
    if (rd / pin.CODE).exists():
        _move(rd / pin.CODE, new_home, f"{name}: the present code out")
    _move(code, rd / pin.CODE, f"{name}: the other code in")


def _put_back(rd: Path, snap: Path) -> None:
    """The run folder as it was before the switch, byte for byte. Can be cut off and run again any number of times. What
    was written since goes to SNAPSHOT/after-switch."""
    stage, run, aside = rd / STAGE, snap / "run", snap / "after-switch"
    stage.mkdir(exist_ok=True)
    want = json.loads((snap / "snapshot.json").read_text())["files"]
    old = json.loads((run / pin.RECORD).read_text())
    _swap_code(rd, stage / "dropped", run / pin.CODE, "back")
    have = _tree(rd)
    for rel in sorted(have, reverse=True):                          # a folder's files before the folder
        if have[rel] == want.get(rel):
            continue
        if "dir" in have[rel]:
            (rd / rel / ".DS_Store").unlink(missing_ok=True)
            (rd / rel).rmdir()
            continue
        (aside / rel).parent.mkdir(parents=True, exist_ok=True)
        if rel in want:                                             # replaced below in one step: never missing meanwhile
            shutil.copy2(rd / rel, aside / rel, follow_symlinks=False)
            _cut("back: a later file copied aside")
        else:
            _move(rd / rel, aside / rel, "back: a later file put aside")
    for rel in sorted(want):
        if have.get(rel) == want[rel]:
            continue
        if "dir" in want[rel]:
            (rd / rel).mkdir()
        else:
            shutil.copy2(run / rel, stage / "file.tmp", follow_symlinks=False)
            _move(stage / "file.tmp", rd / rel, "back: an earlier file put back")
    os.sync()
    if _tree(rd) != want or pin._tree_sha256(rd / pin.CODE) != old["tree_sha256"]:
        raise RuntimeError("the run folder is not yet as it was before the switch")
    _set_pin(rd, (run / pin.RECORD).read_text(), "back: the old pin")
    _clear(rd)


def _keep_training(rd: Path, snap: Path) -> None:
    """The old code and stamp under the run as it is now, from what undo prepared in switch-new. Can be run again."""
    stage = rd / STAGE
    old = json.loads((stage / pin.RECORD).read_text())
    _swap_code(rd, stage / "dropped", snap / "run" / pin.CODE, "undo")
    for name in (CONFIG, HISTORY, SETTINGS):
        if (stage / name).exists():
            _move(stage / name, rd / name, f"undo: {name}")
    if pin._tree_sha256(rd / pin.CODE) != old["tree_sha256"]:
        raise RuntimeError("the old code is not as it was before the switch")
    _inside(rd / pin.CODE, rd, rd, runcfg.History(rd).current()["config_hash"], old["project_root"])
    _move(stage / pin.RECORD, rd / pin.RECORD, "undo: the old pin")
    _clear(rd)


def _finish(rd: Path) -> str | None:
    """What a cut-off command left: a `to` is taken back, an `undo` is finished. -> what was done, None for nothing."""
    j = _journal(rd)
    if j is None:
        return "leftovers" if _clear(rd) else None
    snap = Path(j["snapshot"])
    _refuse_live(rd)
    try:
        if j["phase"] == "checking":                                # nothing had been moved
            _set_pin(rd, j["pin"], "back: the pin of before")
            _clear(rd)
            return "leftovers"
        if j["doing"] == "keep":
            _keep_training(rd, snap)
            say("The undo that was cut off is finished: the old code and stamp are back, all training is kept.")
        else:
            _put_back(rd, snap)
            say(f"The {'switch' if j['doing'] == 'to' else 'undo'} that was cut off is taken care of: the run is exactly as it "
                f"was before the switch.")
        return j["doing"]
    except Exception as e:  # noqa: BLE001
        raise Failed(f"could not finish what was cut off: {type(e).__name__}: {e}") from e


# ---------------------------------------------------------------------------------------------- the commands
def plan(rd: Path, commit: str, **how) -> int:
    ok = _show(survey(rd, commit, **how)[0])
    say("Ready: `to` would go ahead. Nothing was changed." if ok else "Not ready. Nothing was changed.")
    return 0 if ok else 2


def _prepare(rd: Path, f: dict, reason: str) -> tuple:
    """The snapshot and, in switch-new, everything of the new pin. The run itself is not touched."""
    before = _stats(rd)
    snap = _snapshot(rd, f)
    stage = rd / STAGE
    stage.mkdir()
    try:
        say("copying the new code")
        rec = pin._build(ROOT, stage / pin.CODE, f["old"])
        if rec["commit"] != f["new"]:
            raise Refused(f"{ROOT} moved to {rec['commit'][:12]} meanwhile")
        runcfg.write(stage / CONFIG, f["cand"])
        if "model" in f:
            (stage / SETTINGS).write_text(f["model"])
        shutil.copy2(rd / HISTORY, stage / HISTORY)
        runcfg.History(stage).check(f["new_hash"], reason)
        pin._write_record(stage, {**rec, "switch": {"snapshot": str(snap), "config_hash": f["new_hash"]}})
        os.sync()
        _cut("the new copy is made")
        _inside(stage / pin.CODE, stage, rd, f["new_hash"], f["project"])
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    return snap, before


def to(rd: Path, commit: str, reason: str, **how) -> int:
    if not reason.strip():
        raise Refused("--reason needs a text: it goes into the run's history")
    with _lock(rd):
        _finish(rd)
        rec = pin.record(rd)
        if rec and rec.get("switch") and rec["commit"] == pin._git(ROOT, "rev-parse", "--verify", f"{commit}^{{commit}}").strip():
            say(f"The run is on commit {rec['commit'][:12]} already; nothing to do. Its snapshot: {rec['switch']['snapshot']}")
            return 0
        rows, f = survey(rd, commit, **how)
        if not _show(rows):
            raise Refused("see the lines marked NO")
        try:
            snap, before = _prepare(rd, f, reason)
        except (Exception, KeyboardInterrupt) as e:
            raise Refused(f"before anything was moved: {type(e).__name__}: {e}") from e
        stage, text = rd / STAGE, (rd / pin.RECORD).read_text()
        new = json.loads((stage / pin.RECORD).read_text())
        _block(rd, "to", snap, text, "checking")
        try:
            # a supervisor started by hand does not know the lock: whatever it did before the journal is seen here
            if live(rd) or _stats(rd) != before:
                raise Refused("the run was started or changed while it was being copied; stop it and begin again")
        except BaseException:
            _set_pin(rd, text, "back: the pin of before")
            _clear(rd)
            raise
        try:
            _block(rd, "to", snap, text, "moving")
            _move(rd / pin.CODE, snap / "run" / pin.CODE, "to: the old code into the snapshot")
            _move(stage / pin.CODE, rd / pin.CODE, "to: the new code in")
            _move(stage / CONFIG, rd / CONFIG, "to: run-config.json")
            _move(stage / HISTORY, rd / HISTORY, "to: run-history.json")
            if (stage / SETTINGS).exists():
                _move(stage / SETTINGS, rd / SETTINGS, "to: settings.json")
            got = _inside(rd / pin.CODE, rd, rd, f["new_hash"], f["project"])
            now = _stats(rd)
            if pin._tree_sha256(rd / pin.CODE) != new["tree_sha256"] or got["seq"] != f["save"]["seq"] or \
                    any(now.get(k) != before.get(k) for k in {*now, *before} - {CONFIG, HISTORY, SETTINGS}) or \
                    runcfg.History(rd).current()["config_hash"] != f["new_hash"]:
                raise RuntimeError("the run folder is not what the switch should have made it")
            _move(stage / pin.RECORD, rd / pin.RECORD, "to: the new pin")
        except (Exception, KeyboardInterrupt) as e:
            _put_back(rd, snap)
            raise Failed(f"the switch failed and was taken back: {type(e).__name__}: {e}") from e
        _clear(rd)
    say(f"Done. The run is on commit {f['new'][:12]} (update {got['updates']}, learning rate {got['next_lr']:.4g}"
        f"{', as before' if got['next_lr'] == got['lr'] else f', was {got["lr"]:.4g}'}).\n"
        f"Start it:  cd {shlex.quote(f['project'])} && ./start.sh {shlex.quote(str(rd))}\n"
        f"Take it back:  {_command('undo', rd)}\n"
        f"Every way back is written down in {snap / 'UNDO.txt'}")
    return 0


def undo(rd: Path) -> int:
    with _lock(rd):
        done = _finish(rd)
        if done in ("to", "undo", "keep"):
            return 0
        rec = pin.record(rd)
        if not (rec or {}).get("switch"):
            if done:
                say(f"What a cut-off command left is removed. There is no switch to undo. {_state(rd)}")
                return 0
            raise Refused("this run's pin was not made by a switch, so there is nothing to undo")
        _refuse_live(rd)
        snap = Path(rec["switch"]["snapshot"])
        d = _open_snapshot(rd, snap)
        text, old = (rd / pin.RECORD).read_text(), json.loads((snap / "run" / pin.RECORD).read_text())
        if pin._tree_sha256(snap / "run" / pin.CODE) != old["tree_sha256"]:
            raise Refused(f"the old code in {snap} is missing or was changed")
        saves = RollingStore(rd / "rolling").valid()
        keep = bool(saves) and saves[0]["seq"] > d["save"]["seq"]
        stage = rd / STAGE
        stage.mkdir()
        if keep:
            try:
                then, now = (runcfg.load(p / CONFIG) for p in (snap / "run", rd))
                want = rec["switch"].get("config_hash")             # a switch made before 2026-12-31 changed only the stamp
                if runcfg.config_hash(now, rd / pin.CODE) != want if want else {**now, STAMP: then[STAMP]} != then:
                    raise Refused("the run's settings were changed after the switch; an undo would change them back")
                for name in (CONFIG, SETTINGS):
                    if (snap / "run" / name).exists():
                        shutil.copy2(snap / "run" / name, stage / name)
                shutil.copy2(rd / HISTORY, stage / HISTORY)
                h = runcfg.config_hash(then, snap / "run" / pin.CODE)
                runcfg.History(stage).check(h, f"undo of the switch: back to commit {old['commit'][:12]}")
                pin._write_record(stage, {**old, "earlier": [*rec["earlier"], {k: rec[k] for k in ("commit", "created")}]})
                _inside(snap / "run" / pin.CODE, stage, rd, h, old["project_root"])
            except BaseException as e:
                shutil.rmtree(stage, ignore_errors=True)
                if isinstance(e, (Exception, KeyboardInterrupt)):
                    raise Refused(f"before anything was moved: {type(e).__name__}: {e}") from e
                raise
        os.sync()
        doing = "keep" if keep else "undo"
        _block(rd, doing, snap, text, "checking")
        if live(rd):
            _set_pin(rd, text, "back: the pin of before")
            _clear(rd)
            raise Refused("the run was started meanwhile; stop it and begin again")
        try:
            _block(rd, doing, snap, text, "moving")
            (_keep_training if keep else _put_back)(rd, snap)
        except (Exception, KeyboardInterrupt) as e:
            raise Failed(f"the undo did not get to its end: {type(e).__name__}: {e}") from e
    if keep:
        say(f"Done. Kept: all training, up to save {saves[0]['seq']}. Back: the code of commit {old['commit'][:12]} and its "
            f"settings, as a new segment of the run's history. Lost: nothing.\n"
            f"To go to exactly before the switch instead, without the training since: part 2 of {snap / 'UNDO.txt'}")
    else:
        say(f"Done. There was no save since the switch: the run folder is exactly as it was before it (save {d['save']['seq']}). "
            f"Lost: only what ran since then without reaching a save; its files are in {snap / 'after-switch'}, if any.")
    if note := pin.finder_note(rd):
        say(f"! Before the start: {note}")
    say(f"Start it:  cd {shlex.quote(old['project_root'])} && ./start.sh {shlex.quote(str(rd))}")
    return 0


# ---------------------------------------------------------------------------------------------- command line
def _state(rd: Path) -> str:
    if _journal(rd):
        return ("The run refuses to start, on purpose, until this is finished; its saves are untouched and its snapshot is "
                f"whole. Next:  {_command('undo', rd)}")
    try:
        rec = pin.record(rd)
        return f"The run is on commit {rec['commit'][:12]} and starts as usual." if rec else "The run has no pin."
    except pin.PinError as e:
        return str(e)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m vespasian.ops.switch",
                                 description="Move a stopped, pinned run to the commit of this folder, or back.")
    sub = ap.add_subparsers(dest="action", required=True)
    for name, text in (("plan", "every check; changes nothing"), ("to", "move the run"), ("undo", "move it back")):
        s = sub.add_parser(name, description=text, help=text)
        s.add_argument("run_dir")
        if name != "undo":
            s.add_argument("--commit", required=True, help="the commit to move to; this folder must be checked out at it")
            s.add_argument("--snapshots", help="where snapshots go (default: runs/snapshots in the project folder)")
            s.add_argument("--node-packages", action="store_true",
                           help=f"only {NODE_LOCK} changes, and what the game workers load is compared file by file")
            s.add_argument("--model", help="move to the settings of this file, models/NAME.json")
            s.add_argument("--k", type=int, help="with --model: updates between two self-tests (default: the run's)")
        if name == "to":
            s.add_argument("--reason", required=True, help="goes into the run's history")
    a = ap.parse_args(argv)
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"                     # the checks leave nothing in a copy of the code
    rd = Path(a.run_dir).resolve()
    if not (rd / CONFIG).is_file() and not _journal(rd):
        print(f"refused: {rd} is not a run folder (it has no {CONFIG})", file=sys.stderr)
        return 2
    if a.action != "undo" and (a.model and a.node_packages or a.k is not None and not a.model):
        ap.error("--model and --node-packages are two different moves" if a.model else "--k needs --model")
    try:
        if a.action == "undo":
            return undo(rd)
        how = {"snapshots": a.snapshots, "packages": a.node_packages, "model": a.model, "k": a.k}
        return plan(rd, a.commit, **how) if a.action == "plan" else to(rd, a.commit, a.reason, **how)
    except (Exception, KeyboardInterrupt) as e:
        clean = isinstance(e, (Refused, pin.PinError)) and _journal(rd) is None
        text = str(e) if isinstance(e, (Refused, Failed, pin.PinError)) else f"{type(e).__name__}: {e}"
        print(f"{'refused, nothing was changed' if clean else 'FAILED'}: {text}\n{_state(rd)}", file=sys.stderr)
        return 2 if clean else 1


if __name__ == "__main__":
    if sys.argv[1:2] == ["_check"]:
        print(json.dumps(_check(*sys.argv[2:4])))
        sys.exit(0)
    sys.exit(main())
