"""Is the new code really faster on this Mac, and does V1 go on under it? One command, run by hand while V1 is stopped, from
the second folder that holds the new code (tools/switch/mac-prepare.sh makes it ready; tools/switch/mac-test.sh is this).

    python -m vespasian.bench.switch_trial --commit SHA [--main FOLDER] [--run FOLDER/runs/final] [--out DIR] [--short]
        [--not-approved] [--no-rehearsal] [--smoke]

The steps, each recorded in DIR/steps.json when it is done:
    copies      V1's run folder and its pinned code copied into DIR; every path in the copy that names V1 is rewritten
    gpu-tests   the tests that run on the Mac's GPU
    save        V1's newest save (the copy) loaded by the new code: a few updates of real training
    rehearsal   `python -m vespasian.ops.switch` on another copy: plan, to, start, kill, restart, stop, undo
    probe, alone    vespasian.bench.learner_trial: the learner's switches measured alone (not with --short)
    arm-...     the whole loop, timed (vespasian/bench/loop_arm.py): old, new, new with flat_adam, old again;
                --short: old, new, old again
Then DIR/REPORT.md, one page. It is also written when a step fails.

It refuses to start (exit 2) while V1 or anything else of this project runs, when this folder is not clean at --commit, when
DIR lies in the main folder, this folder or a run's folder, when an add-on does not load in production mode (--not-approved:
takes a calculator build that is not approved yet; then without the rehearsal, which needs the approval), and while something
that an earlier trial started still goes on (after a kill -9 of it): it names the processes and the line that ends them.
It stops at the first step that fails (exit 1), and when a run starts meanwhile. The same command again goes on after the last
finished step; the folder of a step that did not finish is kept beside it as NAME.unfinished-N.

V1's folder is only read. Every file's size and time, and the contents of the small ones, are compared before and after.

The verdict is on decisions per second over the counted time: FASTER only when the new arm is above both old arms, its gain is
more than 10% of their mean, and more than they differ from each other; NOT FASTER when it is not above the slower old arm;
otherwise UNCLEAR, and the report says which condition failed. An arm that did not run to its end, or in which more went wrong
than in the old ones, never makes FASTER. flat_adam is FASTER when it is more than 5% above the new arm, more (in percent) than
the old arms differ, and learner_trial says so too.
    --smoke     tiny model, CPU, seconds per arm; looks only for processes of --main. Tests the tool, measures nothing

VESPASIAN_TRIAL_SMALL=1 (tests only): --smoke's sizes, but the rules of a real trial for what may run beside it.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

from vespasian.bench import chooser_trial
from vespasian.bench.chooser_trial import Refused
from vespasian.ops import pin

ROOT = Path(__file__).resolve().parents[2]
MAIN = Path("/Users/akhilvarma/Developer/vespasian")
FORMAT = "vespasian-switch-trial/1"
LEAST, FLAT_LEAST = 0.10, 0.05                 # a gain that is not above this is never called faster
SMALL_ENV = "VESPASIAN_TRIAL_SMALL"
SMALL = 1 << 20                                # files up to this size are compared by content too
AGAIN_S = 5.0
FREE_BYTES = 15_000_000_000                    # V1's own 10 GB floor and room for the copies
PAST = 4
FLAT = {"flat_adam": True}
# The tests that run on the GPU. Everything else in these files and in the trainer's, the plans' and the model switches' runs on
# the processor only, so mac-prepare.sh runs it while V1 still trains; `save` is the trainer's own test on the GPU.
TESTS = ("tests/phase5/test_kept_tables5.py", "tests/phase5/test_flatadam5.py")
ON_GPU = "mps or on_the_gpu"
NO_APPROVAL = ("tests/phase5/test_flatadam5.py",)                   # the others' positions need the approved calculator
FULL = {"first_warmup_s": 600, "warmup_s": 300, "minutes": 18, "every_s": 60, "gap_s": 60, "tests_cap_s": 1800,
        "updates": 3, "wait_s": 1200}
SHORT = {**FULL, "first_warmup_s": 480, "warmup_s": 240, "minutes": 14}
SMOKE = {**FULL, "first_warmup_s": 6, "warmup_s": 3, "minutes": 0.2, "every_s": 4, "gap_s": 0, "tests_cap_s": 600, "updates": 2,
         "wait_s": 300}
ABOUT_MIN = {"copies": 2, "gpu-tests": 2, "save": 7, "rehearsal": 15, "probe": 3, "alone": 13}      # guesses, for the screen


class Failed(RuntimeError):
    """A step did not do what it had to."""


def say(text: str = "") -> None:
    print(text, flush=True)


def _write(path: Path, obj) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, indent=1, sort_keys=True) + "\n")
    os.replace(tmp, path)


# ---------------------------------------------------------------------------------------------- the verdict
def _wrong(arm: dict, against) -> list:
    """What rules an arm out: not finished, or something went wrong more often than in the arms it is read against."""
    if not arm.get("complete") or not arm.get("decisions_per_s"):
        return ["it did not run to its end"]
    return [f"{k}: {n}" for k, n in arm["bad"].items() if n > max((x.get("bad", {}).get(k, 0) for x in against), default=0)]


def _missed(gain: float, spread: float, least: float) -> list:
    """The conditions of FASTER that a gain does not meet."""
    out = [f"the gain ({gain:.1%}) is not over {least:.0%}"] if not gain > least else []
    return out + ([f"the gain ({gain:.1%}) is not more than the two old runs differ from each other ({spread:.1%})"]
                  if not gain > spread else [])


def verdict(new: dict, old1: dict, old2: dict) -> dict:
    """{"word", "gain", "spread", "why"} of the new arm against the two old ones (loop_arm summaries)."""
    for name, arm in (("the first old arm", old1), ("the second old arm", old2), ("the new arm", new)):
        if not arm.get("complete") or not arm.get("decisions_per_s"):
            return {"word": "UNCLEAR", "gain": None, "spread": None, "why": f"{name} did not run to its end"}
    a, b, n = old1["decisions_per_s"], old2["decisions_per_s"], new["decisions_per_s"]
    mean = (a + b) / 2
    out = {"gain": (n - mean) / mean, "spread": abs(a - b) / mean}
    wrong = _wrong(new, (old1, old2))
    if n <= min(a, b):
        return {**out, "word": "NOT FASTER", "why": "it is not above the slower old arm"}
    missed = [] if n > max(a, b) else ["it is not above both old runs"]
    missed += _missed(out["gain"], out["spread"], LEAST)
    missed += [f"more went wrong than in the old runs ({', '.join(wrong)})"] if wrong else []
    if missed:
        return {**out, "word": "UNCLEAR", "why": "; ".join(missed)}
    return {**out, "word": "FASTER", "why": f"it is above both old runs, by over {LEAST:.0%} and by more than they differ"}


def flat_verdict(flat: dict, new: dict, old1: dict, old2: dict, alone: str) -> dict:
    """flat_adam against the new code without it. `alone`: learner_trial's word on it (faster, slower, ...)."""
    for name, arm in (("the flat_adam arm", flat), ("the new arm", new), ("an old arm", old1), ("an old arm", old2)):
        if not arm.get("complete") or not arm.get("decisions_per_s"):
            return {"word": "UNCLEAR", "gain": None, "spread": None, "why": f"{name} did not run to its end"}
    a, b = old1["decisions_per_s"], old2["decisions_per_s"]
    base = new["decisions_per_s"]
    out = {"gain": (flat["decisions_per_s"] - base) / base, "spread": abs(a - b) / ((a + b) / 2)}
    wrong = _wrong(flat, (new,))
    if out["gain"] <= 0:
        return {**out, "word": "NOT FASTER", "why": "it is not above the new code without it"}
    if alone == "slower":
        return {**out, "word": "NOT FASTER", "why": "measured alone, the learner is slower with it"}
    missed = _missed(out["gain"], out["spread"], FLAT_LEAST)
    missed += [f"the learner measured alone says: {alone}"] if alone != "faster" else []
    missed += [f"more went wrong than without it ({', '.join(wrong)})"] if wrong else []
    if missed:
        return {**out, "word": "UNCLEAR", "why": "; ".join(missed)}
    return {**out, "word": "FASTER", "why": f"over {FLAT_LEAST:.0%}, more than the old runs differ, and the learner measured alone is faster too"}


def alone_word(lines) -> str:
    """learner_trial's word on flat_adam, from what its comparison says."""
    line = next((x for x in lines if x.startswith("default+flat_adam against default")), "")
    word = re.search(r"per update, (faster|slower|no difference shown)", line)
    return "nothing" if not word else "something went wrong" if "but see above" in line else word[1]


# ---------------------------------------------------------------------------------------------- V1's folder is only read
def listing(folder: Path) -> dict:
    """{path: [bytes, time, sha256 of a small file]} of everything in a folder; the packages by size and time only."""
    out = {}
    for d, dirs, files in os.walk(folder):
        rel = Path(d).relative_to(folder)
        packages = any(p in pin.PACKAGES for p in rel.parts)
        out.update({f"{rel / x}/": [] for x in dirs})
        for name in files:
            if name == ".DS_Store":
                continue
            p = Path(d) / name
            st = p.lstat()
            row = [st.st_size, st.st_mtime_ns]
            if p.is_symlink():
                row.append(os.readlink(p))
            elif st.st_size <= SMALL and not packages:
                row.append(hashlib.sha256(p.read_bytes()).hexdigest())
            out[str(rel / name)] = row
    return out


def differences(before: dict, after: dict) -> list:
    return sorted(k for k in {*before, *after} if before.get(k) != after.get(k))


# ---------------------------------------------------------------------------------------------- copying V1
def _names(old: Path) -> re.Pattern:
    """`old` as a folder's name in a file's bytes: not the start of a longer name (vespasian-speed)."""
    return re.compile(re.escape(str(old).encode()) + rb"(?![\w.\-])")


def paths_left(run: Path, old: Path) -> list:
    """The files of a copied run (not its code) that still name `old`."""
    import torch

    from vespasian.ops.saved import _strings

    found, inside = [], re.compile(re.escape(str(old).encode()) + rb"/")
    for p in sorted(x for x in run.rglob("*") if x.is_file() and run / pin.CODE not in x.parents):
        if (inside if p.suffix == ".pt" else _names(old)).search(p.read_bytes()):
            found.append(p.relative_to(run).as_posix())
        elif p.suffix == ".pt" and p.parent.name == "rolling":
            d = torch.load(p, map_location="cpu", weights_only=True)
            if any(s == str(old) or s.startswith(f"{old}/") for s in _strings(d)):
                found.append(p.relative_to(run).as_posix())
    return found


def copy_run(run: Path, main: Path, project: Path) -> Path:
    """The run at `run`, launched from `main`, as PROJECT/runs/NAME, with nothing in it that names `main`: its saves, its
    league file, its pin, its logs. The files of V1's last process (heartbeat, pids) are left out. -> the copy."""
    import torch

    from vespasian.ops import ckpt, saved

    new = project / "runs" / run.name
    pin._copy(run, new)
    for rel in saved.PROCESS_FILES - {pin.CODE, pin.RECORD}:
        (new / rel).unlink(missing_ok=True)
    olds = list(dict.fromkeys((main, main.resolve())))
    for old in olds:
        store = ckpt.RollingStore(new / "rolling")
        for side in store.valid():
            count = [0]
            data = Path(side.pop("path"))
            payload = saved._move(torch.load(data, map_location="cpu", weights_only=True), str(old), str(project), count)
            if not count[0]:
                continue
            torch.save(payload, data)
            _write(store.sidecar_path(side["seq"]), {**side, "bytes": data.stat().st_size, "sha256": ckpt.sha256_file(data)})
        name = _names(old)
        for p in (x for x in new.rglob("*") if x.is_file() and new / pin.CODE not in x.parents and x.suffix != ".pt"):
            text = p.read_bytes()
            moved = name.sub(lambda _: str(project).encode(), text)
            if moved != text:
                p.write_bytes(moved)
    left = sorted({x for old in olds for x in paths_left(new, old)})
    if left:
        raise Failed(f"these files of the copy still name {main}: {', '.join(left[:5])}")
    if pin.changed(new):
        raise Failed("the copy of V1's pinned code is not what its pin says (its checksum differs)")
    if not ckpt.RollingStore(new / "rolling").valid():
        raise Failed(f"{run} holds no valid save")
    return new


def version_files(run: Path) -> list:
    """The version files, newest first."""
    found = [(int(m[1]), p) for p in (run / "versions").glob("V*.pt") if (m := re.fullmatch(r"V(\d+)\.pt", p.name))]
    return [p for _, p in sorted(found, reverse=True)]


# ---------------------------------------------------------------------------------------------- whose process is it?
def _table() -> list:
    """[(pid, parent, group, command)] of every process."""
    out = subprocess.run(["ps", "-A", "-ww", "-o", "pid=", "-o", "ppid=", "-o", "pgid=", "-o", "command="], capture_output=True,
                         text=True, errors="replace").stdout
    rows = [line.split(None, 3) for line in out.splitlines()]
    return [(int(r[0]), int(r[1]), int(r[2]), r[3]) for r in rows if len(r) == 4]


def _above(rows, pid: int) -> set:
    """`pid` and every parent above it."""
    parent, seen = {p: pp for p, pp, _, _ in rows}, {pid}
    while (pid := parent.get(pid)) is not None and pid not in seen:
        seen.add(pid)
    return seen


def _below(rows, tops) -> set:
    """`tops` and everything they started, and those started, ..."""
    seen, more = set(tops), True
    while more:
        new = {p for p, pp, _, _ in rows if pp in seen and p not in seen}
        seen |= new
        more = bool(new)
    return seen


class Own:
    """What this process started, however deep. A process whose parent has died (its parent is then process 1) is still known:
    it was seen below this one before, or it is in the process group of one that was. What it returns may be ended, so a
    command's text alone (someone's `tail -f` of a log) never makes a process ours."""

    def __init__(self):
        self.known, self.groups = {}, set()

    def look(self, rows=None) -> set:
        """The pids that go on now. Called often, so that nothing is orphaned unseen."""
        rows = _table() if rows is None else rows
        command = {p: c for p, _, _, c in rows}
        self.groups &= {g for _, _, g, _ in rows}                       # a number that is free may be another's next time
        me = os.getpid()
        tops = {p for p, c in self.known.items() if command.get(p) == c} | {p for p, _, g, _ in rows if g in self.groups}
        above = _above(rows, me)
        mine = _below(rows, tops - above | {me}) - above
        self.known = {p: command[p] for p in mine}
        self.groups |= {g for p, _, g, _ in rows if p in mine} - {g for p, _, g, _ in rows if p in above}
        return mine


def live(main: Path, out: Path, smoke: bool = False, own: Own | None = None) -> list:
    """Whatever of this project runs besides the trial: not this process, those above it, what it started (`own`), and what
    runs from its folder."""
    rows = _table()                                                     # all of them: who started whom is read from this
    mine, above = (own or Own()).look(rows), _above(rows, os.getpid())
    mine |= _below(rows, {p for p, _, _, c in rows if f"{out}/" in c} - above)
    others = [(p, pp, c) for p, pp, _, c in rows if p not in mine and (not smoke or p in above or f"{main}/" in c)]
    return chooser_trial.live_runs((main / "runs").glob("*/"), others)


def _ps(field: str, pid: int) -> str:
    return subprocess.run(["ps", "-ww", "-o", f"{field}=", "-p", str(pid)], capture_output=True, text=True, errors="replace").stdout.strip()


def _program(pid: int) -> str:
    """The name of the program a process runs, whatever its command line says (an editor's may name this folder too)."""
    try:
        return Path(os.readlink(f"/proc/{pid}/exe")).name.lower()       # Linux, where a program may rename itself for ps
    except OSError:
        return Path(_ps("comm", pid)).name.lower()


def _cwd(pid: int) -> str:
    """The folder a process works in, with a "/" behind it; "" when that cannot be found out."""
    try:
        return os.readlink(f"/proc/{pid}/cwd") + "/"
    except OSError:
        pass
    exe = "/usr/sbin/lsof" if os.path.exists("/usr/sbin/lsof") else "lsof"              # (a short PATH may leave it out)
    try:
        out = subprocess.run([exe, "-a", "-p", str(pid), "-d", "cwd", "-Fn"], capture_output=True, text=True, errors="replace",
                             timeout=30).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return next((x[1:] + "/" for x in out.splitlines() if x.startswith("n/")), "")


HELPER = re.compile(r"multiprocessing[. ]|engine/src/worker\.js")        # what an arm starts may not name its folder


def leftovers(out: Path) -> tuple:
    """([(pid, command)], the line that ends them) of what an earlier trial started, from `out` or from this folder, and what is
    still going: it lives in sessions of its own, so it outlives a trial that was killed."""
    rows = _table()
    skip = _above(rows, os.getpid())
    skip |= _below(rows, {os.getpid()})
    places = (f"{out}/", f"{ROOT}/")
    tops = set()
    for p, _, _, c in rows:
        if p in skip or not (any(x in c for x in places) or HELPER.search(c)) or not re.match(r"python|node", _program(p)):
            continue
        if any(x in c for x in places) or _cwd(p).startswith(places):
            tops.add(p)
    pids = _below(rows, tops) - skip
    if not pids:
        return [], ""
    parent = {p: pp for p, pp, _, _ in rows}
    first = sorted(p for p in pids if parent[p] not in pids)
    ordered = first + sorted(pids - set(first))                         # a supervisor before what it would start again
    words = lambda x: " ".join(map(str, x))                                                             # noqa: E731
    return [(p, c) for p, _, _, c in rows if p in pids], f"kill {words(first)}; sleep 20; kill -9 {words(ordered)} 2>/dev/null"


# ---------------------------------------------------------------------------------------------- what may stop a start


def _inside(a: Path, b: Path) -> bool:
    return a == b or a.is_relative_to(b)


def _git(*args) -> str:
    p = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
    if p.returncode:
        raise Refused(f"git {args[0]} says: {p.stderr.strip()[-300:]}")
    return p.stdout.rstrip()


def preflight(a) -> dict:
    """Every reason not to start is a Refused. -> {"commit", "facts"}. Writes nothing."""
    out, main, run = a.out, a.main, a.run
    for folder, name in ((run, "V1's folder"), (main, "the main folder"), (ROOT, "this folder")):
        if _inside(out, folder) or _inside(folder, out):
            raise Refused(f"--out {out} and {name} {folder} lie in each other; give a folder of its own")
    if chooser_trial._run_folder(out) is not None:
        raise Refused(f"--out {out} lies in a run's folder ({chooser_trial._run_folder(out)})")
    if _inside(ROOT, main) or _inside(main, ROOT):
        raise Refused(f"this folder ({ROOT}) is the main folder or lies in it; run it from the second folder")
    rec = pin.record(run)
    if rec is None or not (run / pin.CODE / ".venv/bin/python").exists():
        raise Refused(f"{run} is not a pinned run (no pin.json, or its code is missing)")
    if Path(rec["project_root"]).resolve() != main:
        raise Refused(f"{run} was launched from {rec['project_root']}, not from {main}: name that folder with --main")
    want, head = _git("rev-parse", "--verify", f"{a.commit}^{{commit}}"), _git("rev-parse", "HEAD")
    if want != head:
        raise Refused(f"this folder is at {head[:12]}, not at {want[:12]}")
    edits = _git("status", "--porcelain").splitlines()
    if edits:
        raise Refused(f"this folder has {len(edits)} changed or new file(s), such as {edits[0][3:]}")
    left, end = leftovers(out)
    if left:
        raise Refused("something that was started from this folder or by an earlier trial is still going, and would slow what is timed. "
                      f"End it with this line, then give the same command again:\n    {end}\n  "
                      + "\n  ".join(f"process {p}: {c[:160]}" for p, c in left))
    going = live(main, out, a.smoke)
    if going:
        raise Refused("something of this project is running; stop V1 first (./stop.sh in the main folder):\n  " + "\n  ".join(going))
    missing = [x for x in (*pin.PACKAGES, *pin.ADDONS) if not (ROOT / x).exists()]
    if missing:
        raise Refused(f"{', '.join(missing)} missing here: run tools/switch/mac-prepare.sh first")
    js = pin._LOAD_ADDONS_JS
    p = subprocess.run(["node", "-e", js.replace("'production'", "'verify'") if a.not_approved else js, str(ROOT)],
                       capture_output=True, text=True)
    if p.returncode:
        raise Refused(f"the add-ons do not load in {'verify' if a.not_approved else 'production'} mode"
                      f"{'' if a.not_approved else ' (is the new calculator approved in this commit?)'}: "
                      f"{p.stderr.strip()[-400:]}")
    if not a.smoke:
        from vespasian.league import model_api

        if not a.small and model_api.play_device() != "mps":
            raise Refused("this computer has no Apple GPU (--smoke tests the tool elsewhere)")
        there = next(p for p in (out, *out.parents) if p.exists())
        if os.stat(there).st_dev != os.stat(run).st_dev:
            raise Refused(f"{out} is on another disk than V1: the copies would take their full size")
        if (free := shutil.disk_usage(there).free) < FREE_BYTES:
            raise Refused(f"{free / 1e9:.0f} GB are free; {FREE_BYTES / 1e9:.0f} GB are needed")
    return {"commit": head, "facts": "verify" if a.not_approved else "production"}


# ---------------------------------------------------------------------------------------------- the steps' record
class Steps:
    """DIR/steps.json: the settings, and every step with how it ended."""

    def __init__(self, out: Path, settings: dict):
        self.out, self.path = out, out / "steps.json"
        if self.path.exists():
            self.d = json.loads(self.path.read_text())
            other = [k for k in {*settings, *self.d.get("settings", {})} if self.d["settings"].get(k) != settings.get(k)]
            if self.d.get("format") != FORMAT or other:
                raise Refused(f"{out} holds a trial with other settings ({', '.join(sorted(other))}); give a new --out")
        elif out.exists() and any(out.iterdir()):
            raise Refused(f"{out} exists and holds something else; give a new --out")
        else:
            out.mkdir(parents=True, exist_ok=True)
            self.d = {"format": FORMAT, "settings": settings, "steps": {}}
            self._save()
        self.call = 1 + max((s.get("call", 0) for s in self.d["steps"].values()), default=0)

    def _save(self) -> None:
        _write(self.path, self.d)

    def done(self, name: str) -> bool:
        return self.d["steps"].get(name, {}).get("status") == "done"

    def result(self, name: str) -> dict:
        return self.d["steps"][name]["result"] if self.done(name) else {}

    def run(self, name: str, f) -> dict:
        """f(DIR/name) -> a JSON-able result. A finished step is not run again."""
        if self.done(name):
            say(f"\n== {name}: done before")
            return self.result(name)
        folder = self.out / name
        if folder.exists():
            n = next(i for i in range(1, 10_000) if not (self.out / f"{name}.unfinished-{i}").exists())
            folder.rename(self.out / f"{name}.unfinished-{n}")
        folder.mkdir()
        say(f"\n== {name} ({time.strftime('%H:%M')})")
        rec = self.d["steps"][name] = {"status": "running", "started": time.time(), "call": self.call}
        self._save()
        try:
            rec["result"] = f(folder)
            rec["status"] = "done"
        except BaseException as e:
            rec["status"] = "failed" if isinstance(e, Exception) else "interrupted"
            rec["why"] = str(e) or type(e).__name__
            raise
        finally:
            rec["minutes"] = round((time.time() - rec["started"]) / 60, 1)
            self._save()
        return rec["result"]


# ---------------------------------------------------------------------------------------------- running one thing
def _tail(log: Path, n: int = 15) -> str:
    return "\n".join(log.read_text(errors="replace").splitlines()[-n:])


def _end(p: subprocess.Popen, own: Own, before: set, grace: float = 90.0) -> None:
    """Asks the process to end (it closes what it started), then ends its whole group and whatever else of `own` came up since
    `before`: nothing goes on beside the next step."""
    own.look()
    try:
        if p.poll() is None:
            p.send_signal(signal.SIGTERM)
            try:
                p.wait(grace)
            except subprocess.TimeoutExpired:
                pass
    finally:                                                            # also when Ctrl-C is pressed a second time
        try:
            os.killpg(p.pid, signal.SIGKILL)            # its own group (start_new_session): only what it started
        except (ProcessLookupError, PermissionError):
            pass
        p.wait()
        for pid in own.look() - before:
            try:
                os.kill(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass


class Runner:
    """Runs a command in a session of its own, shows and logs what it prints, and stops it when a run starts meanwhile."""

    def __init__(self, watch, every: float = 10.0, own: Own | None = None, note: float = 5.0):
        self.watch, self.every, self.own, self.note = watch, every, own or Own(), note

    def __call__(self, cmd, log: Path, *, tree: Path, cwd: Path | None = None, cap_s: float | None = None, ok=(0,),
                 show: bool = True) -> str:
        cmd = [str(x) for x in cmd]
        t0 = looked = noted = time.monotonic()
        before = self.own.look()
        with open(log, "ab") as fh, open(log, "rb") as back:
            back.seek(0, 2)
            first = back.tell()
            p = subprocess.Popen(cmd, cwd=cwd or tree, env=pin.environment(tree), stdin=subprocess.DEVNULL, stdout=fh,
                                 stderr=subprocess.STDOUT, start_new_session=True)
            try:
                while True:
                    ended = p.poll() is not None
                    text = back.read()
                    if show and text:
                        sys.stdout.write(text.decode(errors="replace"))
                        sys.stdout.flush()
                    if ended:
                        break
                    now = time.monotonic()
                    if cap_s and now - t0 > cap_s:
                        raise Failed(f"not finished after {cap_s / 60:.0f} minutes: {' '.join(cmd[:4])} (log: {log})")
                    if now - noted > self.note:             # so that what outlives its parent is known as ours
                        noted = now
                        self.own.look()
                    if now - looked > self.every:
                        looked = now
                        self.watch()
                    time.sleep(0.5)
            finally:
                _end(p, self.own, before)
            back.seek(first)
            printed = back.read().decode(errors="replace")
        if p.returncode not in ok:
            raise Failed(f"exit {p.returncode} from {' '.join(cmd[:6])} (log: {log}); its last lines:\n{_tail(log)}")
        return printed


def _python(tree: Path) -> list:
    return [tree / ".venv/bin/python", "-P"]


# ---------------------------------------------------------------------------------------------- the steps
class Trial:
    def __init__(self, a, facts: str, steps: Steps):
        self.a, self.facts, self.steps, self.t = a, facts, steps, a.times
        self.project = a.out / "copies" / "project"
        self.v1 = self.project / "runs" / a.run.name                   # the copy every step reads
        self.old = a.out / "copies" / "old-code"
        self.own = Own()
        self.run = Runner(self.watch, own=self.own)
        self.arms_run = 0

    def watch(self) -> None:
        going = live(self.a.main, self.a.out, self.a.smoke, self.own)
        if going:                                       # ./status.sh and the like are gone a moment later: no reason to stop
            time.sleep(AGAIN_S)
            pid, seen = lambda x: re.search(r"process (\d+)", x)[1], going                               # noqa: E731
            going = [x for x in live(self.a.main, self.a.out, self.a.smoke, self.own) if pid(x) in map(pid, seen)]
        if going:
            raise Failed("stopped: something of this project started meanwhile:\n  " + "\n  ".join(going))

    def plan(self) -> list:
        """[(step, about how many minutes, what runs it)]"""
        a, t = self.a, self.t
        out = [("copies", self.copies), ("gpu-tests", self.gpu_tests), ("save", self.save)]
        if self.rehearses():
            out.append(("rehearsal", self.rehearsal))
        if not a.short:
            out += [("probe", self.probe), ("alone", self.alone)]
        arms = [("arm-1-old", self.old, None), ("arm-2-new", ROOT, None)]
        arms += [] if a.short else [("arm-3-new-flat-adam", ROOT, FLAT)]
        arms.append((f"arm-{len(arms) + 1}-old-again", self.old, None))
        out += [(name, lambda d, tree=tree, sw=sw: self.arm(d, tree, sw)) for name, tree, sw in arms]
        minutes = lambda n: ABOUT_MIN.get(n) or t["minutes"] + (t["warmup_s"] + t["gap_s"]) / 60           # noqa: E731
        return [(n, minutes(n), f) for n, f in out]

    def rehearses(self) -> bool:
        a = self.a
        return (ROOT / "vespasian/ops/switch.py").exists() and not a.no_rehearsal and not a.not_approved

    def copies(self, d: Path) -> dict:
        rd = copy_run(self.a.run, self.a.main, self.project)
        pin._copy(rd / pin.CODE, self.old)
        versions = version_files(rd)
        if not versions:
            raise Failed(f"{self.a.run} holds no version file")
        rec = pin.record(rd)
        return {"commit": rec["commit"], "versions": [p.name for p in versions[:1 + PAST]]}

    def gpu_tests(self, d: Path) -> dict:
        """Small: the same files' tests on the processor instead."""
        a = self.a
        pick = f"not ({ON_GPU}) and (bit_identical or learning_rate)" if a.small else ON_GPU
        text = self.run([*_python(ROOT), "-m", "pytest", "-x", "-rs", "-p", "no:cacheprovider", "--basetemp", d / "tmp", "-k", pick,
                         *(NO_APPROVAL if a.not_approved and not a.small else TESTS)], d / "log.txt", tree=ROOT, cap_s=self.t["tests_cap_s"])
        shutil.rmtree(d / "tmp", ignore_errors=True)
        said = text.strip().splitlines()[-1].strip("= ")
        if " passed" not in said or "skipped" in said:
            raise Failed(f"every test here must run and pass; pytest says: {said}")
        return {"said": said}

    def save(self, d: Path) -> dict:
        self.run([*_python(ROOT), "-m", "vespasian.bench.switch_trial", "_save", self.v1, d / "trainer", self.t["updates"], self.facts],
                 d / "log.txt", tree=ROOT, cwd=self.project, cap_s=self.t["wait_s"])
        got = json.loads((d / "trainer" / "save-check.json").read_text())
        bad = [x["what"] for x in got["checks"] if not x["ok"]]
        if bad:
            raise Failed("the new code does not go on from V1's save as it should: " + "; ".join(bad))
        return got

    # ---- the switch command on a copy ---------------------------------------------------------------------------
    def rehearsal(self, d: Path) -> dict:
        """Everything the real switch will do, on a copy: V1's old code goes, the new code trains, is killed, restarts, stops,
        and the old code comes back."""
        project = d / "project"
        rd = copy_run(self.v1, self.project, project)
        before = pin.record(rd)
        log = d / "log.txt"

        def switch(what, *more):
            self.run([*_python(ROOT), "-m", "vespasian.ops.switch", what, rd, *more], log, tree=ROOT, cap_s=1800)
        aim = ("--commit", self.steps.d["settings"]["commit"])
        place = ("--snapshots", d / "snapshots")
        switch("plan", *aim, *place)
        switch("to", *aim, "--reason", "rehearsal on a copy", *place)
        now = pin.record(rd)
        if now["commit"] != aim[1] or pin.changed(rd):
            raise Failed(f"after the switch the copy is on {now['commit'][:12]}")
        saved = json.loads((rd / "league.json").read_text())
        updates = int(((saved.get("trainer") or {}).get("updates")) or 0)
        already = self.own.look()
        with open(d / "run.txt", "ab") as fh:
            p = subprocess.Popen([str(x) for x in (*_python(rd / pin.CODE), "-m", "vespasian.ops.supervisor", rd)], cwd=project,
                                 env=pin.environment(rd / pin.CODE), stdin=subprocess.DEVNULL, stdout=fh, stderr=fh,
                                 start_new_session=True)
        try:
            say("  the copy is started on the new code")
            first = self._trains(rd, p, None, d)
            say(f"  it trains ({first['updates']} updates); its process is killed now")
            self.own.look()                             # what it started is orphaned now
            os.kill(first["pid"], signal.SIGKILL)
            second = self._trains(rd, p, first["pid"], d)
            say(f"  restarted by itself, and it trains again ({second['updates']} updates)")
        finally:
            _end(p, self.own, already)
            self._clean(rd)
        switch("undo")
        back = pin.record(rd)
        if back["commit"] != before["commit"] or back["tree_sha256"] != before["tree_sha256"] or pin.changed(rd):
            raise Failed("after the undo the copy is not on V1's old code")
        shutil.rmtree(d / "snapshots", ignore_errors=True)
        return {"save_updates": updates, "after_start": first, "after_kill": second, "back_on": back["commit"]}

    def _clean(self, rd: Path) -> None:
        """Whatever still runs from this copy of the run (its own folder names it)."""
        for pid, _, cmd in chooser_trial._processes():
            if str(rd) in cmd and re.search(r"python|node", cmd, re.I) and pid != os.getpid():      # (macOS shows a Python by its framework's path, not the copy's)
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass

    def _trains(self, rd: Path, sup: subprocess.Popen, not_pid, d: Path) -> dict:
        """Waits until the run (another process than not_pid) makes progress: an update, or a game of a self-test."""
        from vespasian.ops import procs

        end, seen, looked = time.monotonic() + self.t["wait_s"], None, time.monotonic()
        while time.monotonic() < end:
            hb = procs.read_heartbeat(rd / "heartbeat.json") or {}
            if hb.get("pid") not in (None, not_pid) and hb.get("phase") in ("train", "gate"):
                at = hb["pid"], hb["phase"], hb.get("updates") or 0, hb.get("eval_done") or 0
                if seen and at[0] == seen[0] and at[1:] != seen[1:]:
                    return {"pid": at[0], "phase": at[1], "updates": at[2], "eval_done": at[3]}
                seen = seen if seen and seen[0] == at[0] else at
            if sup.poll() is not None:
                raise Failed(f"the copy's run ended by itself (exit {sup.returncode}):\n{_tail(d / 'run.txt')}")
            if time.monotonic() - looked > self.run.every:
                looked = time.monotonic()
                self.watch()
            time.sleep(1)
        raise Failed(f"the copy did not train within {self.t['wait_s'] / 60:.0f} minutes:\n{_tail(d / 'run.txt')}")

    # ---- the learner alone ----------------------------------------------------------------------------------------
    def _learner_trial(self, d: Path, what: str, *more) -> None:
        cmd = [*_python(ROOT), "-m", "vespasian.bench.learner_trial"]
        if self.a.smoke:                    # beside other work on a shared machine: its own look at the processes is left out
            cmd = [*_python(ROOT), "-c", "import sys; from vespasian.bench import chooser_trial as c, learner_trial as t; "
                                         "c.live_runs = lambda *a, **k: []; sys.exit(t.main(sys.argv[1:]))"]
        self.run([*cmd, what, "--out", d / "out", *more, *(["--smoke"] if self.a.small else [])], d / "log.txt", tree=ROOT,
                 cap_s=3600)

    def probe(self, d: Path) -> dict:
        self._learner_trial(d, "probe")
        return json.loads((d / "out" / "probe.json").read_text())

    def alone(self, d: Path) -> dict:
        from vespasian.bench import learner_trial

        self._learner_trial(d, "alone", "--updates", 3, "--arms", "today,default,default+flat_adam,today again",
                            "--wait-cool", 0 if self.a.small else 20, "--facts", self.facts)
        said = learner_trial._says(json.loads((d / "out" / "summary.json").read_text()))
        return {"said": said, "flat_adam": alone_word(said)}

    # ---- the whole loop, timed ------------------------------------------------------------------------------------
    def arm(self, d: Path, tree: Path, switches) -> dict:
        t, files = self.t, version_files(self.v1)
        if self.arms_run:
            time.sleep(t["gap_s"])
        warm = t["warmup_s"] if self.arms_run else t["first_warmup_s"]         # the Mac has cooled before this call's first
        self.arms_run += 1
        cmd = [*_python(tree), ROOT / "vespasian/bench/loop_arm.py", "--tree", tree, "--config", self.v1 / "run-config.json",
               "--out", d / "out", "--weights", files[0], "--past", *files[1:1 + PAST], "--warmup-s", warm, "--minutes", t["minutes"],
               "--every-s", t["every_s"], "--facts", self.facts, *(["--learner", json.dumps(switches)] if switches else []),
               *(["--smoke"] if self.a.small else [])]
        self.run(cmd, d / "log.txt", tree=tree, cap_s=2 * (warm + 60 * t["minutes"]) + 1200)
        s = json.loads((d / "out" / "summary.json").read_text())
        if not s["complete"]:
            raise Failed(f"the arm did not run to its end: {s['error']}")
        return {**s, "warmup_s": warm}


def save_check(run: Path, out: Path, updates: int, facts: str) -> dict:
    """The new code goes on from the run's newest save as its own restart does (league/loop.py), for a few updates."""
    import torch

    from vespasian.league import guard, model_api
    from vespasian.league.trainer5 import Trainer5
    from vespasian.ops import ckpt, run as ops_run, runcfg
    from vespasian.train.ppo import saved_lr

    out.mkdir(parents=True)
    model_api.facts_option = lambda: {"mode": facts}
    cfg = runcfg.load(run / "run-config.json")
    meta, payload = ckpt.RollingStore(run / "rolling").latest()
    t = payload["trainer"]
    state, rate = t["state"] or {}, saved_lr(t["optimizer"])
    checks = []

    def check(what, ok, detail) -> None:
        checks.append({"what": what, "ok": bool(ok), "detail": str(detail)})
        say(f"  {'ok ' if ok else 'NO '} {what}: {detail}")
    tr = Trainer5(out / "run", cfg["run_seed"], **ops_run.trainer_options(cfg))
    try:
        t0 = time.monotonic()
        tr.load(t["weights"], t["optimizer"], t.get("shuffle"))
        if t["state"]:
            tr.restore(t["state"])
        snap = tr.snapshot()
        same = all(torch.equal(v.cpu(), snap["weights"][k].cpu()) for k, v in t["weights"].items())
        check("the weights are the save's", same, f"{len(t['weights'])} tables")
        check("the learning rate is the save's", saved_lr(snap["optimizer"]) == rate, f"{rate:.6g}")
        was = int(state.get("updates") or 0), int(state.get("skipped") or 0)
        check("the update count is the save's", tr.updates == was[0], tr.updates)
        if t.get("shuffle"):
            check("the order of the samples goes on where it stopped",
                  torch.equal(snap["shuffle"]["generator"], t["shuffle"]["generator"]), f"after {snap['shuffle']['updates']} updates")
        tr.resume()
        tr.train_updates(updates)
        end = tr.snapshot()
        check("the update count goes on", tr.updates == was[0] + updates, f"{was[0]} -> {tr.updates}")
        check("no update was skipped", tr.skipped == was[1], tr.skipped - was[1])
        rows = [json.loads(x) for x in (tr.tdir / "metrics.jsonl").read_text().splitlines()]
        check("the first new update used the save's learning rate", rows[0]["lr"] == rate, f"{rows[0]['lr']:.6g}")
        guard.assert_finite(end["weights"], "the weights after training")
        check("the weights moved and are finite", any(not torch.equal(v.cpu(), end["weights"][k].cpu())
                                                     for k, v in t["weights"].items()), f"{updates} updates")
        c = tr.actor.c
        check("no decision went wrong", not (c["rows_nonfinite"] or c["encode_errors"]), f"{c['decisions']} decisions")
        out_rows = [round(r["update_s"], 2) for r in rows]
    finally:
        tr.close()
    d = {"seq": meta["seq"], "updates_before": was[0], "updates_after": was[0] + updates, "learning_rate": rate,
         "losses_before": state.get("losses"), "losses_after": dict(tr.losses), "rates_after": [r["lr_next"] for r in rows], "update_s": out_rows, "seconds": round(time.monotonic() - t0, 1),
         "device": tr.device, "checks": checks}
    _write(out / "save-check.json", d)
    return d


# ---------------------------------------------------------------------------------------------- the report
ARMS = {"arm-1-old": "old", "arm-2-new": "new", "arm-3-new-flat-adam": "new + flat_adam", "arm-3-old-again": "old again",
        "arm-4-old-again": "old again"}


def _arms(steps: Steps) -> dict:
    return {ARMS[k]: steps.result(k) for k in ARMS if steps.done(k)}


def verdicts(steps: Steps) -> dict:
    a = _arms(steps)
    out = {}
    if {"old", "new", "old again"} <= set(a):
        out["new"] = verdict(a["new"], a["old"], a["old again"])
        if "new + flat_adam" in a:
            out["flat_adam"] = flat_verdict(a["new + flat_adam"], a["new"], a["old"], a["old again"],
                                            steps.result("alone").get("flat_adam", "nothing"))
    return out


def _calls(steps: Steps) -> str:
    """"" when every timed run was made in one go, else which was made when."""
    by = {}
    for key, name in ARMS.items():
        if steps.done(key):
            by.setdefault(steps.d["steps"][key].get("call"), []).append((name, steps.d["steps"][key]["started"]))
    if len(by) < 2:
        return ""
    at = lambda t: time.strftime("%Y-%m-%d %H:%M", time.localtime(t))                                   # noqa: E731
    return ("**The timed runs were not made in one go**: " + "; then ".join(
        f"{', '.join(n for n, _ in rows)} (from {at(rows[0][1])})" for rows in by.values())
        + ". The Mac's heat and what else ran on it may differ between them, so read a small gain with care.")


def _than(gain: float) -> str:
    return f"{abs(gain):.1%} {'more' if gain >= 0 else 'fewer'}"


def report(steps: Steps, planned: list, changed: list | None, stopped: str | None) -> str:
    """One page in plain words. changed: what differs in V1's folder (None: not looked at)."""
    st, v, arms = steps.d["settings"], verdicts(steps), _arms(steps)
    num = lambda x, f: "-" if x is None else format(x, f)                                               # noqa: E731
    out = ["# Is the new code faster?", ""]
    if st["smoke"]:
        out += ["**A smoke run: it tests the tool. Its numbers and its verdict mean nothing.**", ""]
    if changed:
        out += [f"**V1's folder changed while this ran** ({len(changed)} entries, such as `{changed[0]}`). This trial only reads it, so "
                f"find out what else wrote there before you trust V1's folder or this page.", ""]
    if "new" in v:
        r = v["new"]
        out += [f"**{r['word']}.** The new code made {_than(r['gain'])} decisions per second than the old code: {r['why']}. "
                f"The two old runs differ from each other by {r['spread']:.1%}."
                if r["gain"] is not None else f"**{r['word']}.** {r['why']}.", ""]
    else:
        out += ["**No verdict yet**: not every timed run is done.", ""]
    if stopped:
        out += [f"It stopped before its end: {stopped.splitlines()[0]}", "", "The same command goes on after the last finished step.", ""]
    if "flat_adam" in v:
        r = v["flat_adam"]
        out += [f"The extra switch (flat_adam) on top of the new code: **{r['word']}**"
                + (f" ({r['gain']:+.1%}): {r['why']}." if r["gain"] is not None else f": {r['why']}."),
                "It is off unless someone turns it on.", ""]
    if arms:
        out += ["| Run, in this order | Decisions/s | First half, second half | Seconds per update, whole loop | Learner's work per update, s | "
                "Updates | Heat, worst | Went wrong |", "|---|---|---|---|---|---|---|---|"]
        for name, s in arms.items():
            out.append(f"| {name} | {s['decisions_per_s']:.1f} | {num(s['first_half_per_s'], '.1f')}, {num(s['second_half_per_s'], '.1f')} | "
                       f"{num(s['seconds_per_update'], '.1f')} | {num(s['learner_s_per_update'], '.1f')} | {s['updates']} | "
                       f"{s['thermal_worst']} | {', '.join(f'{k} {n}' for k, n in s['bad'].items() if n) or 'nothing'} |")
        out += ["", "The old code runs first and last: if the Mac got slower from heat, the two old rows show it.", ""]
        out += [_calls(steps), ""] if _calls(steps) else []
    out += ["## Does V1 go on under the new code?", ""]
    if steps.done("save"):
        s = steps.result("save")
        out.append(f"- Yes, on a copy: save {s['seq']} loaded on {s['device']}, training went from update {s['updates_before']} to "
                   f"{s['updates_after']}, the learning rate ({s['learning_rate']:.4g}) carried over, no update was skipped.")
    else:
        out.append("- Not shown: that step has not finished.")
    if steps.done("rehearsal"):
        out.append("- The switch command was rehearsed on a copy: switched, trained, killed, restarted by itself, stopped, undone.")
    else:
        out.append("- The switch command was not rehearsed.")
    if steps.done("gpu-tests"):
        out.append(f"- The tests on this Mac's GPU: {steps.result('gpu-tests')['said']}.")
    out += ["- V1's own folder: " + ("not compared." if changed is None else "CHANGED, see above." if changed else
                                    "unchanged (every file's size and time, and the small files' contents)."), "",
            "## The steps", ""]
    for name, _, _ in planned:
        s = steps.d["steps"].get(name)
        why = f": {s['why'].splitlines()[0]}" if s and s.get("why") and s["status"] != "done" else ""
        how = f"{s['status']}, {s.get('minutes', 0)} min" if s else "not done"
        out.append(f"- {name}: {how}{why}")
    out += ["", f"Old code: commit {steps.result('copies').get('commit', '?')[:12]}. New code: commit {st['commit'][:12]}"
            + (", with a calculator that is not approved yet." if st["facts"] == "verify" else "."),
            "This times training only. V1's self-tests between versions are not in these numbers."]
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------------------------------------- the command
def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="tools/switch/mac-test.sh", description="Is the new code really faster on this Mac?")
    ap.add_argument("--commit", required=True, help="the commit this folder must be at")
    ap.add_argument("--main", type=Path, default=MAIN, help="the folder V1 was launched from")
    ap.add_argument("--run", type=Path, help="V1's run folder (default: runs/final in the main folder)")
    ap.add_argument("--out", type=Path, help="where everything goes (default: this folder's name with -trial)")
    ap.add_argument("--short", action="store_true", help="no learner trial, three timed runs of about 18 minutes")
    ap.add_argument("--not-approved", action="store_true", help="take a calculator build that is not approved yet")
    ap.add_argument("--no-rehearsal", action="store_true", help="leave the switch command out")
    ap.add_argument("--smoke", action="store_true", help="tiny, on the CPU: tests the tool")
    return ap


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["_save"]:
        signal.signal(signal.SIGTERM, lambda *_: sys.exit("stopped"))       # so that the trainer is closed on the way out
        save_check(Path(argv[1]), Path(argv[2]), int(argv[3]), argv[4])
        return 0
    a = parser().parse_args(argv)
    a.main = a.main.expanduser().resolve()
    a.run = (a.run or a.main / "runs/final").expanduser().resolve()
    a.out = (a.out or ROOT.with_name(ROOT.name + "-trial")).expanduser().resolve()
    a.small = a.smoke or os.environ.get(SMALL_ENV) == "1"
    a.times = SMOKE if a.small else SHORT if a.short else FULL
    try:
        ok = preflight(a)
        steps = Steps(a.out, {**ok, "main": str(a.main), "run": str(a.run), "short": a.short, "smoke": a.small, "times": a.times,
                              "rehearsal": not a.no_rehearsal})
    except (Refused, pin.PinError) as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    def ended(*_):                                          # the window was closed, or someone ended this: like Ctrl-C
        raise KeyboardInterrupt

    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, ended)
    trial = Trial(a, ok["facts"], steps)
    planned = trial.plan()
    left = [(n, m) for n, m, _ in planned if not steps.done(n)]
    extra = (a.times["first_warmup_s"] - a.times["warmup_s"]) / 60 if any(n.startswith("arm") for n, _ in left) else 0
    say(f"{len(left)} steps to do, about {sum(m for _, m in left) + extra:.0f} minutes: {', '.join(n for n, _ in left)}\n"
        f"Leave the Mac open, plugged in and alone; V1 must stay stopped. Everything goes to {a.out}\n"
        f"Ctrl-C stops it; the same command goes on from there.")
    if not trial.rehearses():
        say("The switch command is not rehearsed: " + ("not asked for" if a.no_rehearsal else "the calculator is not approved" if
                                                       a.not_approved else "vespasian/ops/switch.py is not in this folder"))
    if not a.smoke:
        from vespasian import envlog

        now = envlog.snapshot()
        if not now["ac"]:
            say("! The Mac runs on its battery: plug it in, or it is slower and may sleep.")
        if now["low_power_mode"]:
            say("! Low Power Mode is on: V1 is not timed as it usually runs.")
    if note := pin.finder_note(a.run):
        say(f"! For later, when V1 is started again: {note}")
    before, stopped, code = listing(a.run), None, 0
    try:
        for name, _, f in planned:
            trial.watch()
            steps.run(name, f)
    except KeyboardInterrupt:
        stopped, code = "stopped by hand", 130
    except Exception as e:                                  # noqa: BLE001  any reason ends the trial, and is told
        stopped, code = (str(e) if isinstance(e, Failed) else f"{type(e).__name__}: {e}"), 1
    changed = differences(before, listing(a.run))
    text = report(steps, planned, changed, stopped)
    (a.out / "REPORT.md").write_text(text)
    say("\n" + text)
    if stopped:
        print(f"STOPPED: {stopped}", file=sys.stderr)
    if changed:
        print(f"V1's folder changed: {', '.join(changed[:10])}", file=sys.stderr)
    say(f"The report: {a.out / 'REPORT.md'}")
    return code or (1 if changed else 0)


if __name__ == "__main__":
    raise SystemExit(main())
