"""`verify phase-7`: every Phase 7 check, written to one machine-readable file (docs/verification/phase-7.md, "Every
check" and "Verify entry point"). Same shape as vespasian/verify/phase6.py.

    run(only=None, out_dir=None, dev=False, run_seed=None) -> (verify, exit_code)
        FORMAL (dev=False): every check at its formal count (thresholds7.py) on fresh seeds -> runs/phase-7/verify.json.
        DEV (dev=True): development counts and seeds -> runs/phase-7/dev/verify.json ("formal": false; never an
        attempt). `only`: just those ids, merged into DIR/verify.json.
        Refused (Refused, exit 2, nothing run), formal calls only:
          - while model_api.KIND is the stand-in's (Phase 2's ThinNet; gone since integration step 2, the guard is
            kept): the formal runs train Phase 5's model;
          - without calc/manifest.json (Phase 3 writes it only after its whole formal suite passed);
          - without K fixed by Phase 5's check 5.11 (k_fixed() is None);
          - a seed already used in development (Phases 3, 4, 5, 6 and 7's registers, or the one named by
            VESPASIAN_DEV_SEED_REGISTER) or by a fast test (7.0b);
          - a formal check whose 3 attempts are used up (stop and ask) [A1].
    record_pid(pid, what)      every process a Phase 7 job starts, appended to runs/phase-7/pids.jsonl
    started_pids_alive()       the recorded processes still alive (same pid and same start time); nothing else is
                               looked at: never a global process list
    exit_check() -> (result, exit_code)   runs/phase-7/ gone, git status clean, no recorded process alive

How a call works (decisions.md "Made during build", block "Phase 7 (built ahead, alongside Phase 3's formal run)"):
  - Seeds: one run seed (fresh from the OS unless --seed); every job's seed is derived from it by name. A
    development call registers its run seed and every derived seed before use.
  - Progress: every job writes a progress line every 60 s to DIR/progress.jsonl, and the call itself writes one every
    60 s; 7.0c checks the gaps of every job longer than 300 s.
  - Processes: every process a job starts is recorded (PIDS); kills go only to a job's own children or process
    groups, or through procs.kill_descendant in the kill matrix.
  - FORMAL_ONLY: checks judged only at the formal count or in a proof run; a development call runs their small
    version and marks the result "info_only".
  - INTEGRATION: checks whose real version needs Phase 5's trainer; since integration step 2 they run on it (before,
    on the stand-in trainer, now removed).
  - NOT_APPLICABLE: 7.11's caching-on parts while caching is off (Phase 3, 3.18).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

from vespasian.calc import seeds as seedlib
from vespasian.calc.progress import read as read_progress
from vespasian.config import FROZEN
from vespasian.envlog import EnvLogger, snapshot
from vespasian.verify import phase6 as _p6
from vespasian.verify.phase4 import Heartbeat, env_summary, watched_window
from vespasian.verify.thresholds7 import THRESHOLDS

T = THRESHOLDS
ROOT = Path(__file__).resolve().parents[2]
RUNS_DIR = ROOT / "runs" / "phase-7"
DEV_DIR = RUNS_DIR / "dev"
DEV_REGISTER = RUNS_DIR / "seeds-dev.jsonl"
DEV_REGISTERS = (DEV_REGISTER, ROOT / "runs" / "phase-3" / "seeds-dev.jsonl",
                 ROOT / "runs" / "phase-4" / "seeds-dev.jsonl", ROOT / "runs" / "phase-5" / "seeds-dev.jsonl",
                 ROOT / "runs" / "phase-6" / "seeds-dev.jsonl")
ATTEMPTS = RUNS_DIR / "attempts.json"
PIDS = RUNS_DIR / "pids.jsonl"
REPORT = ROOT / "docs" / "verification" / "phase-7.md"
MANIFEST = ROOT / "calc" / "manifest.json"
STANDIN_KIND = "thin-standin"

ENV_EVERY_S = 30
PROGRESS_EVERY_S = T["7.0c"]["progress_every_s"]
MAX_ATTEMPTS = 3

CHECKS = (
    ("7.0a", "Frozen settings asserted by every run"),
    ("7.0b", "Fresh seeds"),
    ("7.0c", "Long runs are watched"),
    ("7.1a", "kill -9 at a random moment of a checkpoint write"),
    ("7.1b", "The last 3 rolling checkpoints are kept"),
    ("7.2a", "Resume restores every field"),
    ("7.2b", "Work lost at most one checkpoint interval"),
    ("7.2c", "No duplicated or skipped version numbers"),
    ("7.2d", "Metrics continue without a gap in step numbers"),
    ("7.3a", "kill -9 of a Node worker"),
    ("7.3b", "kill -9 of the inference process"),
    ("7.3c", "kill -9 of the trainer"),
    ("7.3d", "kill -9 of the gate runner mid-check"),
    ("7.4a", "Restarts with back-off"),
    ("7.4b", "5 crashes in 10 minutes stop it"),
    ("7.5a", "Every stop and alert is a file and a status line"),
    ("7.5b", "No keep-awake, notification or backup code"),
    ("7.6", "Throughput alert"),
    ("7.7a", "Retention after 50 snapshots with 10 promotions"),
    ("7.7b", "Disk cap (project use at least 50 GB)"),
    ("7.7c", "Free disk under 10 GB"),
    ("7.7d", "Disk growth per training hour and the projection"),
    ("7.8a", "Every series has data after a 15-minute run"),
    ("7.8b", "One-screen status"),
    ("7.8c", "Settings logged at start equal the configured ones"),
    ("7.9a", "One configuration file; its hash in every checkpoint"),
    ("7.9b", "A different hash is refused unless overridden"),
    ("7.10", "Reboot helper provided, not installed"),
    ("7.11a", "Caching off: said, refused, not loaded"),
    ("7.11b", "1 in 1,000 audited decisions"),
    ("7.11c", "A planted cache difference stops the run"),
    ("reg", "Every earlier phase's fast tests pass"),
    ("exit", "runs/phase-7/ gone, git status clean, no recorded process alive"),
)
CHECK_IDS = tuple(c for c, _ in CHECKS)
TITLES = dict(CHECKS)
FIRST = ("7.8a",)          # the monitoring run first (it also gives 7.7d, 7.8b and 7.8c); it starts from the copy
                           # 7.2's engine run saves, so that run (shared with 7.2a-d) goes before it
LAST = ("7.0a", "7.0b", "7.0c", "reg", "exit")

# Every check is built. A check another step builds would be listed here and fail loudly as "not built yet".
NOT_BUILT: dict[str, str] = {}

_T5 = ("Phase 5's trainer (vespasian/league/trainer5.py, Trainer5: the actor and the league's evaluation games in the "
       "run's main process, the learner in its own process)")
INTEGRATION = {
    "7.2a": f"the run command on {_T5}: formal 50 updates at the 10-minute interval (development: 10 updates, 60-s "
            f"interval), kill -9, resume; and the scripted trainer (50 updates)",
    "7.2b": f"the run command on {_T5}, and the scripted trainer",
    "7.2c": f"the run command on {_T5}, and the scripted trainer",
    "7.2d": f"the run command on {_T5}, and the scripted trainer",
    "7.3b": f"{_T5}: 'inference' is the run's main process (the actor), so the supervisor restarts the run",
    "7.3c": f"{_T5}: 'trainer' is the learner's own process; its death ends the run as a crash and the supervisor "
            f"restarts it",
}
NOT_APPLICABLE = {
    "7.11b": "caching is off (Phase 3, check 3.18: not needed), so there are no cached facts to audit",
    "7.11c": "caching is off (Phase 3, check 3.18: not needed), so there is no cache difference to plant",
}
# Judged only at the formal count or in a proof run: a development result is information only.
FORMAL_ONLY = frozenset({"7.0b", "7.0c", "7.3a", "7.3b", "7.3c", "7.3d", "7.7d", "7.8a"})

FORMAL = {"ckpt_trials": T["7.1"]["trials"], "scripted_updates": T["7.2"]["updates"],
          "engine_updates": T["7.2"]["updates"], "engine_every_s": T["7.2"]["checkpoint_every_s"],
          "kill_trials": T["7.3"]["trials"], "monitor_s": T["7.8"]["run_s"], "real_waits": True}
DEV = {"ckpt_trials": T["7.1"]["trials"], "scripted_updates": T["7.2"]["updates"], "engine_updates": 10,
       "engine_every_s": 60, "engine_k": 2, "kill_trials": 1, "monitor_s": 300, "real_waits": False}
JOB_SEEDS = ("7.1", "7.2", "7.2:engine", "7.3", "7.4", "7.5", "7.7a", "7.7bc", "7.8", "7.9")
# 7.2's engine run saves its folder here (inside its job folder) just before its first gate check; 7.3d's trials and
# 7.8a start from copies of it (ops/saved.py; user decision 2026-12-20)
SAVED_DIR = "saved-before-gate"
# Judged on the Phase 9 8-hour soak (user decision 2026-12-21, "Combine into the soak";
# docs/verification/phase-9-design.md): a formal call reports them as "judged in phase-9" (nothing run, no attempt, not
# a failure); a development call keeps their short versions. 7.2's kill is the soak's planned trainer kill (9.6).
PHASE9_POINTER = ("judged on the Phase 9 8-hour soak in the final configuration: `python -m vespasian.verify phase-9`, "
                  "runs/phase-9/verify.json and docs/verification/phase-9.md")
JUDGED_IN_PHASE9 = {
    "7.2a": "the soak's planned trainer kill (9.6) and its resume record, plus the scripted trainer's rows",
    "7.2b": "work lost at the soak's trainer kill, plus the scripted trainer's rows",
    "7.2c": "the soak's version numbers, plus the scripted trainer's rows",
    "7.2d": "the soak's loss steps, plus the scripted trainer's rows",
    "7.8a": "the soak's metric series (the planned restart's gap excused)",
}
# A formal call's 7.3d trials and 15-minute monitoring run (7.7d, 7.8b, 7.8c) start from the copy the soak's run saved
# just before its first gate check
SOAK_SAVED = ROOT / "runs" / "phase-9" / "soak" / "saved-before-gate"


class Refused(RuntimeError):
    """The command refuses to start (exit 2)."""


class UnknownCheck(ValueError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _log(msg: str) -> None:
    print(f"[verify phase-7 {datetime.now().strftime('%H:%M:%S')}] {msg}", file=sys.stderr, flush=True)


_jsonable = _p6._jsonable
git_info = _p6.git_info
k_record_path = _p6.k_record_path
k_record = _p6.k_record


def _res(ok: bool, measured, counts=None, note: str | None = None) -> dict:
    out = {"ok": bool(ok), "measured": measured, "counts": counts or {}}
    if note:
        out["note"] = note
    return out


def _tkey(cid: str) -> str:
    import re
    return cid if cid in T else re.sub(r"[a-z]$", "", cid)


def k_fixed() -> int | None:
    """K from Phase 5's check 5.11 (VESPASIAN_K_RECORD, or Phase 5's kfix record once merged); None until then."""
    d = k_record()
    return None if d is None else int(d["k"])


# ------------------------------------------------------------------------------------------------- seeds
def fixed_test_seeds() -> set[int]:
    """Every fixed seed the fast tests use (tests/**, engine tests and harness defaults), read from their sources."""
    return _p6.fixed_test_seeds()


def _registers() -> list[Path]:
    regs = [Path(p) for p in DEV_REGISTERS]
    ext = os.environ.get("VESPASIAN_DEV_SEED_REGISTER")
    if ext and Path(ext).resolve() not in {p.resolve() for p in regs}:
        regs.append(Path(ext))
    return regs


def taken_seeds() -> set[int]:
    out = set(fixed_test_seeds())
    for p in _registers():
        out |= seedlib.SeedRegister(p).used_all()
    return out


def check_seeds(run_seed: int, names=()) -> None:
    taken = taken_seeds()
    if int(run_seed) in taken:
        raise Refused(f"7.0b: run seed {run_seed} was already used in development or by a fast test")
    for name in names:
        s = seedlib.derive(run_seed, name)
        if s in taken:
            raise Refused(f"7.0b: seed {s} derived for {name!r} from run seed {run_seed} was already used")


def register_dev_seed(run_seed: int, purpose: str, derived: dict | None = None) -> None:
    paths = [Path(DEV_REGISTER)]
    ext = os.environ.get("VESPASIAN_DEV_SEED_REGISTER")
    if ext and Path(ext).resolve() != Path(DEV_REGISTER).resolve():
        paths.append(Path(ext))
    for p in paths:
        seedlib.SeedRegister(p).add(int(run_seed), purpose, derived=derived)


# ------------------------------------------------------------------------------------------------- processes
def _start_time(pid: int) -> str | None:
    try:
        p = subprocess.run(["ps", "-o", "lstart=", "-p", str(int(pid))], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    out = p.stdout.strip()
    return out or None


def record_pid(pid: int, what: str) -> None:
    """Append a process this phase started (its pid, what it is, and its start time, so a reused pid is never taken
    for it) to PIDS."""
    path = Path(PIDS)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as fh:
        fh.write(json.dumps({"pid": int(pid), "what": str(what), "started": _start_time(pid),
                             "time": time.time()}) + "\n")


def started_pids_alive() -> list[int]:
    """The recorded processes that are still alive: the same pid with the same start time. Nothing else is looked
    at."""
    path = Path(PIDS)
    if not path.exists():
        return []
    alive = []
    for line in path.read_text().splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        pid = int(d["pid"])
        if pid in alive:
            continue
        now = _start_time(pid)
        if now is not None and (d.get("started") is None or now == d["started"]):
            alive.append(pid)
    return alive


# ---------------------------------------------------------------------------------------------- attempts
def load_attempts(path: Path | None = None) -> dict:
    return _p6.load_attempts(Path(path or ATTEMPTS))


attempts_used = _p6.attempts_used


def record_attempt(cid: str, rec: dict, path: Path | None = None) -> None:
    _p6.record_attempt(cid, rec, Path(path or ATTEMPTS))


# ---------------------------------------------------------------------------------------------- the checks
class Phase7:
    def __init__(self, out_dir: Path, run_seed: int, formal: bool):
        self.out = Path(out_dir)
        self.progress = self.out / "progress.jsonl"
        self.run_seed = int(run_seed)
        self.formal = formal
        self.n = dict(FORMAL if formal else DEV)
        self.cache: dict[str, object] = {}
        self.jobs: list[dict] = []
        self.seeds: dict[str, int] = {}
        self.taken = taken_seeds() if formal else set()

    # ---- helpers ------------------------------------------------------------------------------------------
    def seed_for(self, name: str) -> int:
        s = seedlib.derive(self.run_seed, name)
        if self.formal and s in self.taken:
            raise seedlib.SeedReused(f"seed {s} derived for {name!r} was already used in development or by a test")
        self.seeds[name] = s
        return s

    def k(self) -> int:
        if not self.formal:
            return int(self.n["engine_k"])
        k = k_fixed()
        if k is None:
            raise Refused("K is not fixed by Phase 5's check 5.11")
        return int(k)

    def job(self, name: str, fn, target: int = 1):
        """A job (a whole-run check): progress lines every 60 s while it runs, plus one per message the job sends;
        its window is recorded for 7.0c."""
        started = time.time()
        box = {"done": 0}

        def progress(msg):
            box["done"] += 1
            with open(self.progress, "a") as fh:
                fh.write(json.dumps({"time": time.time(), "check": name, "run_seed": self.run_seed,
                                     "done": box["done"], "target": target, "note": str(msg)}) + "\n")
            _log(f"  {name}: {msg}")
        with Heartbeat(self.progress, name, self.run_seed, target, done_fn=lambda: box["done"]):
            r = fn(progress)
        ended = time.time()
        self.jobs.append({"name": name, "started": started, "ended": ended, "seconds": round(ended - started, 2)})
        return r

    def rows(self, key: str, fn, target: int = 1) -> dict:
        """The rows of a job, run once per call and shared by the checks it answers."""
        if key not in self.cache:
            import shutil
            d = self.out / "jobs" / key
            shutil.rmtree(d, ignore_errors=True)         # a job starts from an empty folder (no earlier call's files)
            d.mkdir(parents=True, exist_ok=True)
            got = self.job(key, lambda progress: fn(d, progress), target=target)
            got = got if isinstance(got, list) else [got]
            self.cache[key] = {r["id"]: r for r in got}
        return self.cache[key]

    def from_rows(self, key: str, cid: str, fn, target: int = 1) -> dict:
        r = self.rows(key, fn, target)[cid]
        meas = _jsonable(r["measured"])
        m = {"job": key, **(meas if isinstance(meas, dict) else {"value": meas}),
             "threshold": _jsonable(r.get("threshold"))}
        return _res(r["pass"], m)

    # ---- the jobs ---------------------------------------------------------------------------------------------
    def _ckpt(self, d, progress):
        from vespasian.ops import ckpt
        return ckpt.run_checks(self.seed_for("7.1"), d, dev=not self.formal, trials=self.n["ckpt_trials"],
                               progress=progress, record_pid=record_pid)

    def _runcfg(self, d, progress):
        from vespasian.ops import runcfg
        return runcfg.run_checks(self.seed_for("7.9"), d, dev=not self.formal, root=ROOT)

    def _resume_scripted(self, d, progress):
        from vespasian.ops import resume
        return resume.run_checks(self.seed_for("7.2"), d, dev=not self.formal, updates=self.n["scripted_updates"],
                                 record_pid=record_pid, progress=progress)

    def _resume_engine(self, d, progress):
        from vespasian.ops import checks7
        m = checks7.j_7_2_engine(d, self.seed_for("7.2:engine"), formal=self.formal,
                                 updates=self.n["engine_updates"], every_s=self.n["engine_every_s"], k=self.k(),
                                 record_pid=record_pid, progress=progress, save_before_gate=d / SAVED_DIR)
        return [{"id": "engine", "pass": True, "measured": m, "threshold": None}]

    def saved_before_gate(self) -> Path:
        """The run folder saved just before a first gate check (ops/saved.py); 7.3d's trials and the monitoring run
        start from copies of it (user decision 2026-12-20, "Start from a saved copy"). A formal call takes the copy
        the Phase 9 soak's run saved (SOAK_SAVED; the soak runs before the rest of Phase 7, decision 2026-12-21) and
        fails loudly without it or if it changed; a development call runs 7.2's engine run first if this call has not
        run it yet and takes its copy."""
        if self.formal:
            from vespasian.ops import saved
            sd = Path(SOAK_SAVED)
            if not (sd / saved.IDENTITY).exists():
                raise RuntimeError(f"no saved copy from the Phase 9 soak at {sd}: a formal Phase 7 call runs after "
                                   "`verify phase-9` (7.3d and the monitoring run start from the soak's copy)")
            saved.identity(sd)                  # SavedCopyError when the folder no longer hashes to its identity
            return sd
        e = self.rows("7.2-engine", self._resume_engine, target=self.n["engine_updates"])["engine"]["measured"]
        ident = e.get("saved_copy")
        if not ident:
            raise RuntimeError("7.2's engine run made no saved copy before its first gate check; 7.3d and 7.8a start "
                               "from it")
        return Path(ident["path"])

    def _seven_two(self, cid: str) -> dict:
        """7.2a-d: the scripted trainer's rows (vespasian/ops/resume.py) and the run command on the engine with the
        trainer it builds (Phase 5's); both must pass."""
        s = self.rows("7.2-scripted", self._resume_scripted, target=self.n["scripted_updates"])[cid]
        e = self.rows("7.2-engine", self._resume_engine, target=self.n["engine_updates"])["engine"]["measured"]
        every = float(self.n["engine_every_s"])
        if cid == "7.2a":
            eng_ok = e["field_differences"] == [] and e["exit_after_resume"] == 0
            what = {"field_differences": e["field_differences"], "shuffle_generator": e.get("shuffle_generator"),
                    "resumed_from_seq": e["resumed_from_seq"],
                    "killed_at_updates": e["killed_at_updates"], "resumed_at_updates": e["resumed_at_updates"],
                    "learning_rate": e["learning_rate"]}
        elif cid == "7.2b":
            eng_ok = e["work_lost_wall_s"] <= every
            what = {"work_lost_wall_s (an upper bound of the run time lost)": e["work_lost_wall_s"],
                    "interval_s": every}
        elif cid == "7.2c":
            eng_ok = not e["version_gaps_or_duplicates"]
            what = {"versions": e["versions"], "version_files": e["version_files"]}
        else:
            eng_ok = e["loss_step_gaps"] == []
            what = {"loss_steps": e["loss_steps"], "gaps": e["loss_step_gaps"]}
        return _res(s["pass"] and eng_ok, {"scripted": {"pass": s["pass"], **_jsonable(s["measured"])},
                                           "engine": {"pass": eng_ok, "trainer": e["trainer"], **_jsonable(what)}})

    def _kills(self, d, progress):
        from vespasian.ops import checks7
        return checks7.j_7_3(d, self.seed_for("7.3"), formal=self.formal, trials=self.n["kill_trials"], k=self.k(),
                             record_pid=record_pid, progress=progress, saved=self.saved_before_gate())

    def _supervisor(self, d, progress):
        from vespasian.ops import checks7
        return checks7.j_7_4(d, real_waits=self.n["real_waits"], record_pid=record_pid)

    def _alerts(self, d, progress):
        from vespasian.ops import checks7
        return checks7.j_7_5a(d, self.seed_for("7.5"), record_pid=record_pid)

    def _monitor(self, d, progress):
        from vespasian.ops import checks7
        return checks7.j_7_8(d, self.seed_for("7.8"), formal=self.formal, run_s=self.n["monitor_s"], k=self.k(),
                             record_pid=record_pid, progress=progress, saved=self.saved_before_gate())

    def note_dev(self, cid: str) -> str | None:
        if self.formal or cid not in FORMAL_ONLY:
            return None
        return ("development call: judged at development counts only; the formal mark is judged at the formal count "
                "or in the proof run (information only)")

    # ---- 7.0 ------------------------------------------------------------------------------------------------
    def c_7_0a(self):
        return self.from_rows("7.9-config", "7.0a", self._runcfg)

    def c_7_0b(self):
        used = {self.run_seed, *self.seeds.values()}
        if self.formal:
            overlap = sorted(used & taken_seeds())
            return _res(len(overlap) <= T["7.0b"]["max_overlap"], {"run_seed": self.run_seed, "seeds": self.seeds,
                                                                  "overlap": overlap,
                                                                  "registers": [str(p) for p in _registers()]})
        registered = set()
        for p in _registers():
            registered |= seedlib.SeedRegister(p).used_all()
        missing = sorted(used - registered)
        return _res(not missing, {"mode": "dev: every seed this call used is in the development registers",
                                  "run_seed": self.run_seed, "seeds": self.seeds, "not_registered": missing,
                                  "registers": [str(p) for p in _registers()]})

    def c_7_0c(self):
        lines = read_progress(self.progress)
        long_s, gap = T["7.0c"]["long_run_s"], T["7.0c"]["max_gap_s"]
        checked, bad = [], []
        for j in self.jobs:
            if j["seconds"] <= long_s:
                continue
            # only this call's lines for this job (the file is appended to by every call into the same folder)
            own = [x for x in lines if x.get("check") == j["name"] and x.get("run_seed") == self.run_seed
                   and j["started"] - 5 <= float(x.get("time", 0)) <= j["ended"] + 5]
            ok, why = watched_window(own, j["started"], j["ended"], gap)
            checked.append({"job": j["name"], "seconds": j["seconds"], "lines": len(own), "ok": ok})
            if not ok:
                bad.append({"job": j["name"], "why": why})
        return _res(not bad, {"jobs": self.jobs, "long_jobs_checked": checked, "bad": bad,
                              "progress_lines": len(lines)})

    # ---- 7.1 ------------------------------------------------------------------------------------------------
    def c_7_1a(self):
        return self.from_rows("7.1", "7.1a", self._ckpt, target=self.n["ckpt_trials"])

    def c_7_1b(self):
        return self.from_rows("7.1", "7.1b", self._ckpt, target=self.n["ckpt_trials"])

    # ---- 7.2 ------------------------------------------------------------------------------------------------
    def c_7_2a(self):
        return self._seven_two("7.2a")

    def c_7_2b(self):
        return self._seven_two("7.2b")

    def c_7_2c(self):
        return self._seven_two("7.2c")

    def c_7_2d(self):
        return self._seven_two("7.2d")

    # ---- 7.3 ------------------------------------------------------------------------------------------------
    def c_7_3a(self):
        self.saved_before_gate()
        return self.from_rows("7.3", "7.3a", self._kills, target=4 * self.n["kill_trials"])

    def c_7_3b(self):
        self.saved_before_gate()
        return self.from_rows("7.3", "7.3b", self._kills, target=4 * self.n["kill_trials"])

    def c_7_3c(self):
        self.saved_before_gate()
        return self.from_rows("7.3", "7.3c", self._kills, target=4 * self.n["kill_trials"])

    def c_7_3d(self):
        self.saved_before_gate()
        return self.from_rows("7.3", "7.3d", self._kills, target=4 * self.n["kill_trials"])

    # ---- 7.4 ------------------------------------------------------------------------------------------------
    def c_7_4a(self):
        return self.from_rows("7.4", "7.4a", self._supervisor)

    def c_7_4b(self):
        return self.from_rows("7.4", "7.4b", self._supervisor)

    # ---- 7.5 ------------------------------------------------------------------------------------------------
    def c_7_5a(self):
        return self.from_rows("7.5a", "7.5a", self._alerts)

    def c_7_5b(self):
        from vespasian.ops import codesearch
        hits = codesearch.search(ROOT)
        return _res(len(hits) <= T["7.5"]["max_code_hits"], {"hits": hits[:50], "scope": list(codesearch.SCOPE),
                                                            "categories": list(T["7.5"]["categories"])})

    # ---- 7.6 ------------------------------------------------------------------------------------------------
    def c_7_6(self):
        from vespasian.ops import checks7
        return self.from_rows("7.6", "7.6", lambda d, progress: checks7.j_7_6(d))

    # ---- 7.7 ------------------------------------------------------------------------------------------------
    def c_7_7a(self):
        from vespasian.ops import checks7
        start = self.seed_for("7.7a")
        seed = checks7.full_log_seed(start, taken=self.taken)
        if seed != start:
            # the derived seed draws no training full log in 300 games: the next seed that does (7.0b sees it)
            self.seeds["7.7a:run"] = seed
            if not self.formal:
                register_dev_seed(seed, f"verify phase-7 --dev 7.7a run seed (searched from {start} for a training "
                                        "full log)")
        return self.from_rows("7.7a", "7.7a", lambda d, progress: checks7.j_7_7a(d, seed))

    def _disk_pauses(self, d, progress):
        from vespasian.ops import checks7
        return checks7.j_7_7bc(d, self.seed_for("7.7bc"))

    def c_7_7b(self):
        return self.from_rows("7.7bc", "7.7b", self._disk_pauses)

    def c_7_7c(self):
        return self.from_rows("7.7bc", "7.7c", self._disk_pauses)

    def c_7_7d(self):
        self.saved_before_gate()
        return self.from_rows("7.8", "7.7d", self._monitor)

    # ---- 7.8 ------------------------------------------------------------------------------------------------
    def c_7_8a(self):
        self.saved_before_gate()
        return self.from_rows("7.8", "7.8a", self._monitor)

    def c_7_8b(self):
        self.saved_before_gate()
        return self.from_rows("7.8", "7.8b", self._monitor)

    def c_7_8c(self):
        self.saved_before_gate()
        return self.from_rows("7.8", "7.8c", self._monitor)

    # ---- 7.9 ------------------------------------------------------------------------------------------------
    def _seven_nine(self, cid: str) -> dict:
        c = self.rows("7.9-config", self._runcfg)[cid]
        loop = self.rows("7.2-scripted", self._resume_scripted, target=self.n["scripted_updates"]).get(f"{cid}:loop")
        ok = c["pass"] and (loop is None or loop["pass"])
        return _res(ok, {"config": {"pass": c["pass"], **_jsonable(c["measured"])},
                         "loop": None if loop is None else {"pass": loop["pass"], **_jsonable(loop["measured"])}})

    def c_7_9a(self):
        return self._seven_nine("7.9a")

    def c_7_9b(self):
        return self._seven_nine("7.9b")

    # ---- 7.10 -----------------------------------------------------------------------------------------------
    def c_7_10(self):
        """The plist in this checkout: lint, contents point at the main checkout's runs/final, one install line, no
        product code runs launchctl, nothing installed. Nothing is written or installed here."""
        import plistlib

        from vespasian.ops import launchd
        M = T["7.10"]
        path = ROOT / M["plist"]
        exists = path.exists()
        ok_lint, lint_out = launchd.lint(path) if exists else (False, "missing")
        try:
            have = plistlib.loads(path.read_bytes()) if exists else None
        except Exception as e:  # noqa: BLE001
            have = {"error": str(e)}
        want = launchd.plist_dict(launchd.main_root(), M["run_dir"])
        line = launchd.install_command(path)
        product = _grep_product("launchctl")
        installed = (Path.home() / "Library" / "LaunchAgents" / f"{M['label']}.plist").exists()
        ok = (exists and ok_lint and have == want and len(line.splitlines()) <= M["max_install_lines"]
              and not product and not installed)
        return _res(ok, {"plist": str(path), "lint": lint_out, "contents_equal": have == want,
                         "install_command": line, "launchctl_in_product_code": product, "installed": installed})

    # ---- 7.11 -----------------------------------------------------------------------------------------------
    def c_7_11a(self):
        import tempfile

        from vespasian.ops import audit, run, runcfg, status
        cfg = runcfg.template(run_seed=1, k_updates=2)
        said = cfg.get("caching") == "off"
        state = audit.assert_no_cache(cfg, ROOT)
        refused = None
        with tempfile.TemporaryDirectory() as td:
            rd = Path(td) / "on"
            on = dict(cfg, caching="on")
            rd.mkdir()
            (rd / "run-config.json").write_text(json.dumps(on))
            import contextlib
            import io
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                code = run.main([str(rd)])
            refused = {"exit": code, "message": err.getvalue().strip()[:300]}
            rd2 = Path(td) / "off"
            run_cfg = run.dev_config(1, k_updates=2, trainer="scripted", max_checks=1)
            runcfg.write(rd2 / "run-config.json", run_cfg)
            text = status.render(status.status(rd2))
        ok = (said and state["cache_code_files"] == [] and state["loaded_cache_modules"] == [] and
              refused["exit"] == 3 and "3.18" in refused["message"] and "caching: off" in text)
        return _res(ok, {"caching": cfg.get("caching"), "audit": state, "caching_on": refused,
                         "status_line": [x for x in text.splitlines() if "caching" in x]})

    def c_7_11b(self):
        raise AssertionError("not applicable: handled by run()")

    def c_7_11c(self):
        raise AssertionError("not applicable: handled by run()")

    # ---- reg, exit ------------------------------------------------------------------------------------------
    def c_reg(self):
        from vespasian.verify import fast as fast_suite
        r = fast_suite.run(out_path=self.out / "fast.json") if self.formal else self._fast_dev(fast_suite)
        return _res(r["passed"], {"seconds": r["seconds"], "target_s": T["reg"]["fast_suite_target_s"],
                                  "suites": [{k: s.get(k) for k in ("name", "passed", "seconds", "summary")}
                                             for s in r["suites"]]})

    def _fast_dev(self, fast_suite) -> dict:
        p6 = _p6.Phase6.__new__(_p6.Phase6)
        p6.out = self.out
        return _p6.Phase6._fast_dev(p6, fast_suite)

    def c_exit(self):
        r, _ = exit_check()
        return _res(r["status"] == "pass", r["measured"])

    def fn_for(self, cid: str):
        return getattr(self, "c_" + cid.replace(".", "_"))


def _grep_product(word: str) -> list:
    """Lines of product code (codesearch's scope and skips, this file left out) that would run `word` as a command:
    the word as a quoted argument of its own, or inside a call that starts a process. Mentions in text (a docstring,
    the printed install line) are not runs."""
    import re

    from vespasian.ops import codesearch
    pats = (re.compile(rf"""["']{re.escape(word)}["']"""),
            re.compile(rf"(system|popen|Popen|run|call|check_output|exec\w*|spawn\w*)\s*\(.*\b{re.escape(word)}\b"))
    me = Path(__file__).resolve()
    hits = []
    for p, rel in codesearch._files(ROOT, codesearch.SCOPE):
        if p.resolve() == me:
            continue
        try:
            for n, text in enumerate(p.read_text(errors="replace").splitlines(), 1):
                if word in text and any(rx.search(text) for rx in pats):
                    hits.append({"path": rel, "line": n, "text": text.strip()[:160]})
        except OSError:
            continue
    return hits


# ------------------------------------------------------------------------------------- verify.json helpers
def exit_check() -> tuple[dict, int]:
    status = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True)
    lines = status.stdout.splitlines() if status.returncode == 0 else None
    alive = started_pids_alive()
    runs_absent = not Path(RUNS_DIR).exists()
    ok = runs_absent and lines == [] and not alive
    res = {"title": TITLES["exit"], "status": "pass" if ok else "fail",
           "measured": {"runs_phase_7_absent": runs_absent, "git_status_clean": lines == [],
                        "git_status": (lines or [])[:50], "recorded_processes_alive": alive},
           "at": _now(), "env": snapshot()}
    return res, 0 if ok else 1


def _blank(cid: str) -> dict:
    return _jsonable({"title": TITLES[cid], "status": "not_run", "not_built": NOT_BUILT.get(cid), "measured": None,
                      "threshold": dict(T.get(_tkey(cid), {})), "counts": {}, "seeds": {}, "run_seed": None,
                      "formal": None, "env": None, "started": None, "finished": None, "seconds": None,
                      "integration": INTEGRATION.get(cid), "not_applicable": NOT_APPLICABLE.get(cid)})


def _summary(checks: dict) -> dict:
    by = {s: [c for c, x in checks.items() if x["status"] == s]
          for s in ("pass", "fail", "error", "not_run", "not applicable", "judged in phase-9")}
    return {"pass": len(by["pass"]), "fail": len(by["fail"]), "error": len(by["error"]), "not_run": len(by["not_run"]),
            "not_applicable": by["not applicable"], "judged_in_phase9": by["judged in phase-9"],
            "failed": by["fail"], "errors": by["error"],
            "not_run_ids": by["not_run"], "not_built": [c for c, x in checks.items() if x.get("not_built")],
            "info_only": [c for c, x in checks.items() if x.get("info_only")]}


def _load(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        v = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return v if v.get("phase") == 7 else None


def _write(v: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(v, indent=1, default=str, ensure_ascii=False))
    tmp.replace(path)


def parse_only(only) -> list[str] | None:
    if only is None:
        return None
    ids = [x.strip() for part in (only if isinstance(only, (list, tuple)) else [only]) for x in part.split(",")
           if x.strip()]
    for x in ids:
        if x not in CHECK_IDS:
            raise UnknownCheck(x)
    return ids


def _order(todo: list[str]) -> list[str]:
    first = [c for c in FIRST if c in todo]
    last = [c for c in LAST if c in todo]
    return first + [c for c in todo if c not in first and c not in last] + last


def refusals(todo: list[str], run_seed: int | None) -> int:
    """A formal call's refusals (Refused); returns the run seed it will use."""
    from vespasian.league import model_api
    if model_api.KIND == STANDIN_KIND:
        raise Refused("the model behind vespasian/league/model_api.py is still the stand-in (Phase 2's ThinNet, KIND "
                      f"{STANDIN_KIND!r}): a formal Phase 7 call runs Phase 5's trainer, after the integration step")
    if not Path(MANIFEST).exists():
        raise Refused(f"calc/manifest.json does not exist ({MANIFEST}): Phase 3's formal suite has not passed and "
                      "committed yet")
    if k_fixed() is None:
        raise Refused("K is not fixed by Phase 5's check 5.11 (no K record: set VESPASIAN_K_RECORD or merge Phase 5's "
                      "kfix with its record path); the runs need it and it is never guessed")
    att = load_attempts()
    done_for = [c for c in todo if c not in JUDGED_IN_PHASE9 and attempts_used(att, c) >= MAX_ATTEMPTS]
    if done_for:
        raise Refused(f"attempts used up for {', '.join(done_for)} ({MAX_ATTEMPTS} real failures each) [A1]: stop "
                      "and ask")
    if run_seed is None:
        run_seed = seedlib.fresh_run_seed()
    check_seeds(run_seed, names=JOB_SEEDS)
    return int(run_seed)


# ---------------------------------------------------------------------------------------------------- run
def run(only=None, out_dir=None, dev: bool = False, run_seed: int | None = None) -> tuple[dict, int]:
    from vespasian.league import model_api
    ids = parse_only(only)
    formal = not dev
    todo = list(CHECK_IDS) if ids is None else ids
    if ids is None:
        todo.remove("exit")  # run with --exit-check after cleanup
    if formal:
        run_seed = refusals(todo, run_seed)
    else:
        if run_seed is None:
            run_seed = seedlib.fresh_run_seed() % 2**31
        register_dev_seed(run_seed, f"verify phase-7 --dev ({','.join(ids) if ids else 'all'})",
                          derived={n: seedlib.derive(run_seed, n) for n in JOB_SEEDS})
    out = Path(out_dir) if out_dir else (Path(RUNS_DIR) if formal else Path(DEV_DIR))
    out.mkdir(parents=True, exist_ok=True)
    path = out / "verify.json"
    p7 = Phase7(out, run_seed, formal)
    prev = _load(path)
    v = {"phase": 7, "started": _now(), "finished": None, "formal": formal, "full_call": formal and ids is None,
         "run_seed": run_seed, "seeds": {}, "git": git_info(), "frozen": dict(FROZEN), "model_kind": model_api.KIND,
         "counts": dict(FORMAL if formal else DEV), "k": k_fixed(),
         "command": " ".join(["python -m vespasian.verify", *sys.argv[1:]]), "env": {"start": snapshot()},
         "checks": {cid: _blank(cid) for cid in CHECK_IDS}, "jobs": [], "summary": None, "history": []}
    if prev:
        if ids is not None:
            for cid in CHECK_IDS:
                if cid in prev.get("checks", {}):
                    v["checks"][cid] = prev["checks"][cid]
        v["history"] = prev.get("history", []) + [{k: prev.get(k) for k in ("started", "finished", "run_seed", "formal",
                                                                             "full_call", "command")}]
    order = _order(todo)
    run_ids: list[str] = []

    def save():
        v["seeds"] = dict(p7.seeds)
        v["jobs"] = _jsonable(p7.jobs)
        v["summary"] = _summary(v["checks"])
        v["summary"]["this_call"] = {"ran": run_ids,
                                     "passed": [c for c in run_ids if v["checks"][c]["status"] == "pass"]}
        _write(v, path)

    _log(f"{'FORMAL' if formal else 'development'} call, run seed {run_seed}, model {model_api.KIND}, "
         f"{len(order)} checks -> {path}")
    save()
    with Heartbeat(p7.progress, "verify phase-7", run_seed, len(order), done_fn=lambda: len(run_ids)):
        for cid in order:
            rec = _blank(cid)
            rec.update(started=_now(), formal=formal, run_seed=run_seed)
            _log(f"{cid} {TITLES[cid]}")
            t0 = time.monotonic()
            if formal and cid in JUDGED_IN_PHASE9:
                rec.update(status="judged in phase-9", measured={"pointer": PHASE9_POINTER,
                                                                 "judged_on": JUDGED_IN_PHASE9[cid]})
                rec["finished"] = _now()
                rec["seconds"] = 0.0
                v["checks"][cid] = rec
                run_ids.append(cid)
                _log(f"{cid}: judged in phase-9 ({JUDGED_IN_PHASE9[cid]})")
                save()
                continue
            if cid in NOT_APPLICABLE:
                rec.update(status="not applicable", measured={"reason": NOT_APPLICABLE[cid]})
                rec["finished"] = _now()
                rec["seconds"] = 0.0
                v["checks"][cid] = rec
                run_ids.append(cid)
                _log(f"{cid}: NOT APPLICABLE ({NOT_APPLICABLE[cid]})")
                save()
                continue
            log = out / "env" / f"{cid}.jsonl"
            log.parent.mkdir(parents=True, exist_ok=True)
            log.unlink(missing_ok=True)
            before = set(p7.seeds)
            env = EnvLogger(log, every_s=ENV_EVERY_S)
            try:
                with env:
                    r = p7.fn_for(cid)()
                rec.update(status="pass" if r["ok"] else "fail", measured=_jsonable(r["measured"]),
                           counts=_jsonable(r["counts"]))
                if r.get("note"):
                    rec["note"] = r["note"]
            except Exception as e:  # recorded as an error; the other checks still run
                rec.update(status="error", error=f"{type(e).__name__}: {e}", traceback=traceback.format_exc()[-4000:])
            if not formal and cid in FORMAL_ONLY:
                rec["info_only"] = True
                rec["note"] = p7.note_dev(cid)
            rec["seeds"] = {"run_seed": run_seed, **{k: p7.seeds[k] for k in p7.seeds if k not in before}}
            rec["env"] = {"check": env_summary(env.records, log)}
            rec["finished"] = _now()
            rec["seconds"] = round(time.monotonic() - t0, 2)
            v["checks"][cid] = rec
            run_ids.append(cid)
            if formal:
                record_attempt(cid, rec)
            _log(f"{cid}: {rec['status'].upper()} ({rec['seconds']} s)" +
                 (" [information only in a dev call]" if rec.get("info_only") else "") +
                 (f" [{rec['error']}]" if rec.get("error") else ""))
            save()
    v["finished"] = _now()
    v["env"]["end"] = snapshot()
    save()
    code = 0 if run_ids and all(v["checks"][c]["status"] in ("pass", "not applicable", "judged in phase-9")
                                for c in run_ids) else 1
    return v, code
