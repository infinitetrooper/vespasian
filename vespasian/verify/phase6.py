"""`verify phase-6`: every Phase 6 check, written to one machine-readable file (docs/verification/phase-6.md,
"Every check" and "Verify entry point").

    run(only=None, out_dir=None, dev=False, run_seed=None) -> (verify, exit_code)
        FORMAL (dev=False): every check at its formal count (thresholds6.py) on fresh seeds -> runs/phase-6/verify.json.
        DEV (dev=True): development counts and seeds -> runs/phase-6/dev/verify.json (marked "formal": false; never an
        attempt). `only`: just those ids, merged into DIR/verify.json.
        Refused (Refused, exit 2, nothing run), formal calls only:
          - while model_api.KIND is the stand-in (Phase 2's ThinNet; gone since the integration step, the refusal
            stays as a guard): the formal checks judge Phase 5's model;
          - without calc/manifest.json (Phase 3 writes it only after its whole formal suite passed);
          - without K fixed by Phase 5's check 5.11 (k_fixed() is None);
          - a seed already used in development (this phase's register, Phases 3 and 4's, or the one named by
            VESPASIAN_DEV_SEED_REGISTER) or by a fast test (6.0b);
          - a formal check whose 3 attempts are used up (stop and ask) [A1].
    check_seeds(run_seed, names)   register_dev_seed(run_seed, purpose, derived=None)   fixed_test_seeds()
    k_fixed() -> int | None        K from 5.11's record (see K_RECORD_ENV and k_record_path())
    exit_check() -> (result, exit_code)

How a call works (decisions.md "Made during build", block "Phase 6 (built ahead, alongside Phase 3's formal run)"):
  - Seeds: one run seed (fresh from the OS unless --seed); every job's seed is derived from it by name
    (vespasian/calc/seeds.py derive). A development call registers its run seed and every derived seed before use.
  - Games on the engine always go through the frozen bridge (8 Node workers, TCP loopback); a development call keeps
    one game in flight (DEV["in_flight"]), a formal call FORMAL["in_flight"].
  - Progress: every long job (6.3, 6.8, 6.9) writes a progress line every 60 s to DIR/progress.jsonl, and the call
    itself writes one every 60 s; 6.0c checks the gaps of every job longer than 300 s.
  - Power and heat: every check runs inside an EnvLogger (pmset -g batt and the thermal state every 30 s).
  - Attempts: every formal check's result is appended to runs/phase-6/attempts.json [A1].
  - FORMAL_ONLY: checks that can only be judged at the formal count, on a quiet machine or in a proof run; a
    development call runs their small version and marks the result "info_only" (its numbers are information).
  - INTEGRATION: checks that run on Phase 5's model or trainer, and which Phase 5 part each uses (since the
    integration step; before it they ran on stand-ins, docs/verification/phase-6.md "Integration with Phase 5").
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

from vespasian.calc import seeds as seedlib
from vespasian.calc.progress import read as read_progress
from vespasian.config import FROZEN, OPERATING_POINT, run_config
from vespasian.envlog import EnvLogger, snapshot
from vespasian.verify.phase4 import Heartbeat, env_summary, watched_window
from vespasian.verify.thresholds6 import THRESHOLDS

T = THRESHOLDS
ROOT = Path(__file__).resolve().parents[2]
RUNS_DIR = ROOT / "runs" / "phase-6"
DEV_DIR = RUNS_DIR / "dev"
DEV_REGISTER = RUNS_DIR / "seeds-dev.jsonl"
PHASE3_REGISTER = ROOT / "runs" / "phase-3" / "seeds-dev.jsonl"
PHASE4_REGISTER = ROOT / "runs" / "phase-4" / "seeds-dev.jsonl"
PHASE5_REGISTER = ROOT / "runs" / "phase-5" / "seeds-dev.jsonl"     # Phase 5 is on this branch (integration step 3)
DEV_REGISTERS = (DEV_REGISTER, PHASE3_REGISTER, PHASE4_REGISTER, PHASE5_REGISTER)
ATTEMPTS = RUNS_DIR / "attempts.json"
REPORT = ROOT / "docs" / "verification" / "phase-6.md"
MANIFEST = ROOT / "calc" / "manifest.json"
STANDIN_KIND = "thin-standin"
K_RECORD_ENV = "VESPASIAN_K_RECORD"

ENV_EVERY_S = 30
PROGRESS_EVERY_S = T["6.0c"]["progress_every_s"]
REVIEW_EVERY_S = 4 * 3600
MAX_ATTEMPTS = 3

CHECKS = (
    ("6.0a", "Frozen settings asserted by every run"),
    ("6.0b", "Fresh seeds"),
    ("6.0c", "Long runs are watched"),
    ("6.1a", "Gate boundaries"),
    ("6.1b", "Every check is 500 team-swapped pairs"),
    ("6.1c", "Older versions only after the best passes; A7's choice"),
    ("6.1d", "Trimmed sampling, one forward pass, training paused"),
    ("6.2a", "Gate statistics"),
    ("6.2b", "Margin of error"),
    ("6.3", "Same versus same on the real engine"),
    ("6.4a", "Stored version carries its details"),
    ("6.4b", "Reload reproduces outputs"),
    ("6.4c", "Mismatch refused"),
    ("6.4d", "Golden fixture"),
    ("6.5a", "Shares 80/20"),
    ("6.5b", "Weighting"),
    ("6.5c", "Only the learner's side"),
    ("6.5d", "Frozen means frozen"),
    ("6.5e", "Who samples how"),
    ("6.6a", "Yardsticks logged"),
    ("6.6b", "Yardsticks out of training"),
    ("6.6c", "One pass in yardstick play"),
    ("6.7a", "Plateau rule"),
    ("6.7b", "Clean halt"),
    ("6.7c", "Summary contents"),
    ("6.8", "The whole loop end to end"),
    ("6.9", "Gate cost"),
    ("6.10", "No step-down: only the adaptive rule changes the learning rate"),
    ("6.11a", "Rollback rule"),
    ("6.11b", "Rollback restores the best exactly, its learning rate included"),
    ("6.12", "Not-a-number guard"),
    ("6.13a", "Rating maths"),
    ("6.13b", "One joint rating, fixed references"),
    ("6.13c", "Rating games out of training"),
    ("6.13d", "Ratings in the real loop"),
    ("6.14", "Weekly report"),
    ("6.15a", "Schedules survive a restart"),
    ("6.15b", "Gate checks use fresh pairs"),
    ("6.15c", "One fixed yardstick set and one fixed rating set"),
    ("6.15d", "Final evaluations on a fixed schedule"),
    ("6.15e", "Real games follow the schedule"),
    ("6.15f", "No schedule seed in training"),
    ("reg", "Every earlier phase's fast tests pass"),
    ("exit", "runs/phase-6/ gone, git status clean"),
)
CHECK_IDS = tuple(c for c, _ in CHECKS)
TITLES = dict(CHECKS)
FIRST = ("6.9", "6.8", "6.3")      # 6.9's timed measurement first (formal: started cool); then the long engine runs
LAST = ("6.0a", "6.0b", "6.0c", "reg", "exit")

# Every check is built. A check another step builds would be listed here and fail loudly as "not built yet".
NOT_BUILT: dict[str, str] = {}

_M5 = "Phase 5's model (vespasian/model5 FullNet behind vespasian/league/model_api.py, KIND 'full5')"
_T5 = ("Phase 5's training system (vespasian/league/trainer5.py: Phase 5's actor with the Rust encoder and its "
       "learner process with FastPPOTrainer)")
_C5 = "5.12's one-forward-pass counter (vespasian/model5/onepass.py)"
INTEGRATION = {
    "6.1d": f"{_M5}, counted by {_C5} and the league's own ledger; formal: 1,000 games",
    "6.3": f"{_M5}; formal: 5 checks of 1,000 games on a Phase 5 checkpoint",
    "6.4a": f"versions of {_M5}",
    "6.4b": f"versions of {_M5}",
    "6.4d": f"the golden fixture is {_M5} at its smallest shape, without the opponent-prediction head",
    "6.5c": f"asserted per game inside {_T5}",
    "6.5d": f"frozen copies of {_M5} beside its PPO updates",
    "6.6a": f"the 6.8 run's yardsticks on {_T5}",
    "6.6b": f"asserted per game inside {_T5}",
    "6.6c": f"{_M5}, counted by {_C5}; formal: a 1,000-game yardstick measurement",
    "6.8": f"the loop on {_T5}; formal: the at most 3-hour proof run",
    "6.9": f"{_M5}; formal: timed at K from 5.11, started cool and alone",
    "6.12": f"the guard on {_M5}, and the same NaN injections inside Phase 5's PPO trainer (FastPPOTrainer)",
    "6.13c": f"asserted per game inside {_T5}",
    "6.13d": f"the 6.8 run's ratings on {_T5}",
    "6.15d": "Phase 5's learning proofs record the fingerprint; the loop records the final schedule's",
    "6.15e": f"the scripted loop and the 6.8 run on {_T5}",
    "6.15f": f"asserted per game inside {_T5}",
}
# Judged only at the formal count, on a quiet machine or in a proof run: a dev result is information only.
FORMAL_ONLY = frozenset({"6.0b", "6.0c", "6.1d", "6.3", "6.6a", "6.6c", "6.8", "6.9", "6.13d"})
# Judged on the Phase 9 soak (user decision 2026-12-21, "Combine into the soak"; docs/verification/phase-9-design.md):
# a formal call reports them as "judged in phase-9" (nothing run, no attempt, not a failure); a development call keeps
# their short versions.
PHASE9_POINTER = ("judged on the Phase 9 8-hour soak in the final configuration: `python -m vespasian.verify phase-9`, "
                  "runs/phase-9/verify.json and docs/verification/phase-9.md")
JUDGED_IN_PHASE9 = {
    "6.6a": "the soak's checks and records: two yardsticks per snapshot, 1,000 games each, trimmed",
    "6.8": "the whole soak at the real K on the full pool (judge_6_8 on its run folder)",
    "6.13d": "the soak's ratings",
    "6.15e": "the soak's games.jsonl and the scripted interrupted-check test (interrupted_check_replay)",
}

FORMAL = {"gatestats_trials": T["6.2"]["trials"], "pairs": T["6.1"]["pairs"], "eval_pairs": T["6.1"]["pairs"],
          "rating_pairs": T["6.13"]["reference_games"] // 2, "same_checks": T["6.3"]["checks"],
          "in_flight": FROZEN["workers"] * 32, "loop_seconds": T["6.8"]["max_hours"] * 3600,
          "round_robin_pairs": 50, "model": "standard", "schedule_checks": T["6.15"]["gate_checks"]}
DEV = {"gatestats_trials": T["6.2"]["trials"], "pairs": 10, "eval_pairs": 1, "rating_pairs": 1, "same_checks": 1,
       "in_flight": 1, "loop_seconds": 420, "loop_pairs": 2, "loop_k": 2, "loop_batch": 128,
       "round_robin_pairs": 1, "model": "tiny", "schedule_checks": T["6.15"]["gate_checks"]}
# Every job seed a call derives from its run seed (registered up front by a development call).
JOB_SEEDS = ("6.3", "6.3:model", "6.8", "6.9", "6.9:model", "6.1d", "6.2", "6.4", "6.5", "6.12", "6.4d", "purity",
             "6.7b", "6.11b", "6.15e", "6.15")

_SEED_PATTERNS = (r"\bseed\w*\s*[:=]\s*(\d+)", r"--seed['\",\s]+(\d+)", r"\bseed\w*',\s*(\d+)", r"Seed\((\d+)\)",
                  r"seeds?\s*:\s*\[([\d,\s]+)\]", r"seed\(\s*(\d+)\s*\)", r"\bSEED\s*=\s*(\d+)")


class Refused(RuntimeError):
    """The command refuses to start (exit 2)."""


class UnknownCheck(ValueError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _log(msg: str) -> None:
    print(f"[verify phase-6 {datetime.now().strftime('%H:%M:%S')}] {msg}", file=sys.stderr, flush=True)


def _jsonable(x):
    return json.loads(json.dumps(x, default=lambda o: list(o) if isinstance(o, (tuple, set, frozenset)) else str(o)))


def _res(ok: bool, measured, counts=None, note: str | None = None) -> dict:
    out = {"ok": bool(ok), "measured": measured, "counts": counts or {}}
    if note:
        out["note"] = note
    return out


def _tkey(cid: str) -> str:
    return cid if cid in T else re.sub(r"[a-z]$", "", cid)


def git_info() -> dict:
    def g(*a):
        p = subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True)
        return p.stdout.strip() if p.returncode == 0 else None
    status = g("status", "--porcelain")
    return {"head": g("rev-parse", "HEAD"), "branch": g("rev-parse", "--abbrev-ref", "HEAD"),
            "dirty": bool(status), "status_lines": len(status.splitlines()) if status else 0}


# ------------------------------------------------------------------------------------------------- K from 5.11
def k_record_path() -> Path | None:
    """Where 5.11's K record is: the file named by VESPASIAN_K_RECORD, else the path Phase 5's kfix module exposes
    (K_PATH or K_RECORD) once it is merged. None when neither exists."""
    env = os.environ.get(K_RECORD_ENV)
    if env:
        return Path(env)
    try:
        from vespasian.selfplay import kfix  # Phase 5, after integration
    except ImportError:
        return None
    p = getattr(kfix, "K_PATH", None) or getattr(kfix, "K_RECORD", None)
    return Path(p) if p else None


def k_record() -> dict | None:
    p = k_record_path()
    if p is None or not p.exists():
        return None
    try:
        d = json.loads(p.read_text())
    except (OSError, ValueError):
        return None
    k = d.get("k")
    if isinstance(k, bool) or not isinstance(k, int) or k <= 0:
        return None
    return d


def k_fixed() -> int | None:
    d = k_record()
    return None if d is None else int(d["k"])


# ------------------------------------------------------------------------------------------------- seeds
def fixed_test_seeds() -> set[int]:
    """Every fixed seed the fast tests (and the harness defaults they rely on) use, read from their sources (6.0b)."""
    files = [*ROOT.glob("tests/**/*.py"), *ROOT.glob("engine/test/**/*.js"), *ROOT.glob("engine/src/harness/*.js")]
    out: set[int] = set()
    for f in files:
        text = f.read_text(errors="replace")
        for pat in _SEED_PATTERNS:
            for m in re.finditer(pat, text, flags=re.I):
                for x in re.findall(r"\d+", m.group(1)):
                    out.add(int(x))
    return out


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
        raise Refused(f"6.0b: run seed {run_seed} was already used in development or by a fast test")
    for name in names:
        s = seedlib.derive(run_seed, name)
        if s in taken:
            raise Refused(f"6.0b: seed {s} derived for {name!r} from run seed {run_seed} was already used")


def register_dev_seed(run_seed: int, purpose: str, derived: dict | None = None) -> None:
    paths = [Path(DEV_REGISTER)]
    ext = os.environ.get("VESPASIAN_DEV_SEED_REGISTER")
    if ext and Path(ext).resolve() != Path(DEV_REGISTER).resolve():
        paths.append(Path(ext))
    for p in paths:
        seedlib.SeedRegister(p).add(int(run_seed), purpose, derived=derived)


# ---------------------------------------------------------------------------------------------- attempts
def load_attempts(path: Path | None = None) -> dict:
    path = Path(path or ATTEMPTS)
    if path.exists():
        try:
            return json.loads(path.read_text())
        except ValueError:
            pass
    return {"checks": {}}


def attempts_used(att: dict, cid: str) -> int:
    return sum(1 for a in att.get("checks", {}).get(cid, [])
               if a.get("status") in ("fail", "error") and a.get("classification") in (None, "real"))


def record_attempt(cid: str, rec: dict, path: Path | None = None) -> None:
    path = Path(path or ATTEMPTS)
    att = load_attempts(path)
    att.setdefault("checks", {}).setdefault(cid, []).append(
        {"run_seed": rec.get("run_seed"), "status": rec.get("status"), "started": rec.get("started"),
         "finished": rec.get("finished"), "classification": None, "reviewer": None})
    att["updated"] = _now()
    att["used"] = {c: attempts_used(att, c) for c in att["checks"]}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(att, indent=1))
    tmp.replace(path)


# ---------------------------------------------------------------------------------------------- the checks
class Phase6:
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

    def shared(self, key: str, fn):
        if key not in self.cache:
            self.cache[key] = fn()
        return self.cache[key]

    def job(self, name: str, fn, target: int = 1, done_fn=None):
        """A long job: progress lines every 60 s while it runs; its window is recorded for 6.0c."""
        started = time.time()
        box = {"done": 0}
        with Heartbeat(self.progress, name, self.run_seed, target, done_fn=done_fn or (lambda: box["done"])):
            r = fn()
        ended = time.time()
        self.jobs.append({"name": name, "started": started, "ended": ended, "seconds": round(ended - started, 2)})
        return r

    def mod_results(self, mod: str, seed_name: str, **kw) -> dict:
        def run_mod():
            import importlib
            m = importlib.import_module(f"vespasian.league.{mod}")
            d = self.out / "modules" / mod
            d.mkdir(parents=True, exist_ok=True)
            return {r["id"]: r for r in m.run_checks(self.seed_for(seed_name), d, dev=not self.formal, **kw)}
        return self.shared(f"mod:{mod}", run_mod)

    def from_mod(self, mod: str, seed_name: str, cid: str, **kw) -> dict:
        r = self.mod_results(mod, seed_name, **kw)[cid]
        return _res(r["pass"], {"module": f"vespasian.league.{mod}", **_jsonable(r["measured"]),
                                "threshold": _jsonable(r.get("threshold"))})

    def model(self, name: str):
        from vespasian.league import model_api
        cfg = model_api.standard_config() if self.n["model"] == "standard" else model_api.tiny_config()
        return model_api.build(cfg, seed=self.seed_for(name))

    def note_dev(self, cid: str) -> str | None:
        if self.formal or cid not in FORMAL_ONLY:
            return None
        return ("development call: judged at development counts only; the formal mark is judged at the formal count, "
                "on a quiet machine or in the proof run (information only)")

    # ---- 6.0 ------------------------------------------------------------------------------------------------
    def c_6_0a(self):
        from vespasian.train.ppo import PPO_PASSES
        cfg = run_config()
        keys = T["6.0a"]["frozen_keys"]
        have = {k: (cfg.get(k) if k in cfg else FROZEN.get(k)) for k in keys}
        exp = {k: FROZEN.get(k) for k in keys}
        exp["operating_point"] = FROZEN.get("operating_point", OPERATING_POINT["name"])
        have["operating_point"] = cfg.get("operating_point", OPERATING_POINT["name"])
        missing = [k for k in keys if exp.get(k) is None]
        wrong = {k: (have[k], exp[k]) for k in keys if have[k] != exp[k]}
        ok = not missing and not wrong and PPO_PASSES == FROZEN["ppo_passes"] and \
            OPERATING_POINT["workers"] == FROZEN["workers"]
        return _res(ok, {"settings": have, "missing": missing, "wrong": wrong, "ppo_passes": PPO_PASSES,
                         "in_flight": self.n["in_flight"],
                         "note": None if self.formal else "dev call: one game in flight through the frozen bridge"})

    def c_6_0b(self):
        used = {self.run_seed, *self.seeds.values()}
        if self.formal:
            overlap = sorted(used & taken_seeds())
            return _res(len(overlap) <= T["6.0b"]["max_overlap"], {"run_seed": self.run_seed, "seeds": self.seeds,
                                                                  "overlap": overlap,
                                                                  "registers": [str(p) for p in _registers()]})
        registered = set()
        for p in _registers():
            registered |= seedlib.SeedRegister(p).used_all()
        missing = sorted(used - registered)
        return _res(not missing, {"mode": "dev: every seed this call used is in the development registers",
                                  "run_seed": self.run_seed, "seeds": self.seeds, "not_registered": missing,
                                  "registers": [str(p) for p in _registers()]})

    def c_6_0c(self):
        lines = read_progress(self.progress)
        long_s, gap = T["6.0c"]["long_run_s"], T["6.0c"]["max_gap_s"]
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

    # ---- 6.1 ------------------------------------------------------------------------------------------------
    def c_6_1a(self):
        from vespasian.league import gate
        M = T["6.1"]
        g = M["games"]
        cases = {"best_fail": gate.passes_best(M["best_fail_score"], g) is False,
                 "best_pass": gate.passes_best(M["best_pass_score"], g) is True,
                 "older_fail": gate.passes_older(M["older_fail_score"], g) is False,
                 "older_pass": gate.passes_older(M["older_pass_score"], g) is True,
                 "draw_half": gate.score([1, 0.5, 0, 0.5]) == 2.0,
                 "exact_not_float": gate.passes_best(0.55 * g - 1e-9, g) is False}
        try:
            gate.score([0.7])
            cases["odd_result_refused"] = False
        except ValueError:
            cases["odd_result_refused"] = True
        return _res(all(cases.values()), cases)

    def c_6_1b(self):
        from vespasian.league import gate, schedule
        s = schedule.schedule(self.run_seed, "gate", 1, pairs=T["6.1"]["pairs"])
        gate.validate_pairs(s)
        seen = {}
        for gm in s:
            seen.setdefault(gm["pair"], []).append(gm)
        swapped = all(len(v) == 2 and v[0]["team_seed"]["A"] == v[1]["team_seed"]["B"]
                      and v[0]["team_seed"]["B"] == v[1]["team_seed"]["A"] for v in seen.values())
        seats = [seen[k][0]["seat_of"]["A"] for k in sorted(seen)]
        alternate = all(seats[i] != seats[i + 1] for i in range(len(seats) - 1))
        broken = [dict(x, team_seed=dict(x["team_seed"])) for x in s]
        broken[1]["team_seed"]["A"] = broken[1]["team_seed"]["A"] ^ 1
        try:
            gate.validate_pairs(broken)
            refused = False
        except gate.ScheduleError:
            refused = True
        return _res(swapped and alternate and refused and len(s) == T["6.1"]["games"],
                    {"games": len(s), "pairs": len(seen), "swapped": swapped, "seats_alternate": alternate,
                     "broken_refused": refused})

    def c_6_1c(self):
        from vespasian.league import gate, schedule
        M = T["6.1"]
        lists = {}
        ok = True
        for size in M["league_sizes"]:
            league = list(range(size))
            best = league[-1]
            got = gate.select_older(league, best)
            # independent: the 5 newest below the best, plus 5 spread through the rest (A7)
            older = league[:-1]
            newest = older[-M["newest"]:]
            rest = older[:-M["newest"]]
            m = len(rest)
            spread = sorted({rest[(i * (m - 1) + 2) // 4] for i in range(M["spread"])}) if m > M["spread"] else rest
            want = sorted(set(newest) | set(spread))
            lists[size] = {"got": got, "want": want}
            ok = ok and sorted(got) == want and len(got) <= M["max_older"]
        calls = []
        s = schedule.schedule(self.run_seed, "gate", 3, pairs=2)

        def play(o, sched, sampling):
            calls.append((o, sampling))
            return [0.0] * len(sched)
        gate.run_check(3, 10, list(range(11)), s, play, lambda: None, lambda: None, pairs=2)
        only_best = calls == [(10, "trimmed")]
        return _res(ok and only_best, {"selections": lists, "failed_best_plays_only_best": only_best})

    def c_6_1d(self):
        if not self.formal:
            r = self.from_mod("play", "6.1d", "6.1d", pairs=2, max_in_flight=self.n["in_flight"])
            r["measured"]["training_paused"] = "asserted by the loop before every evaluation game (6.8, 6.15e)"
            r["note"] = self.note_dev("6.1d")
            return r
        from vespasian.league import play, schedule
        a, b = self.model("6.1d"), self.model("6.1d:b")
        s = schedule.schedule(self.run_seed, "gate", 1, pairs=T["6.1"]["pairs"])
        r = self.job("6.1d", lambda: play.play_games(a, b, s, max_in_flight=self.n["in_flight"], record=True,
                                                      log_dir=self.out / "workers"))
        return _res(r["one_pass_share"] == 1.0 and r["decisions"] > 0 and len(r["scores"]) == len(s),
                    {"games": len(r["scores"]), "decisions": r["decisions"], "one_pass_share": r["one_pass_share"],
                     "seconds": r["seconds"]})

    # ---- 6.2 ------------------------------------------------------------------------------------------------
    def gatestats(self):
        from vespasian.league import gatestats
        return self.shared("gatestats", lambda: gatestats.run(self.seed_for("6.2"),
                                                              trials=self.n["gatestats_trials"]))

    def c_6_2a(self):
        r = self.gatestats()
        m = {k: {x: r[k][x] for x in ("rate", "ok", "mark", "trials", "games")} for k in ("p50", "p55", "p60")}
        return _res(r["p50"]["ok"] and r["p55"]["ok"] and r["p60"]["ok"], m)

    def c_6_2b(self):
        r = self.gatestats()
        return _res(r["margin"]["ok"], r["margin"])

    # ---- 6.3 ------------------------------------------------------------------------------------------------
    def c_6_3(self):
        from vespasian.league import loop, model_api
        model = self.model("6.3:model")
        seed = self.seed_for("6.3")
        n, pairs = self.n["same_checks"], self.n["pairs"]
        r = self.job("6.3", lambda: loop.same_vs_same(model, seed, checks=n, pairs=pairs,
                                                      max_in_flight=self.n["in_flight"],
                                                      log_dir=self.out / "workers"), target=n)
        games = sum(c["games"] for c in r["checks"])
        if self.formal:
            ok = r["ok"] and len(r["checks"]) == T["6.3"]["checks"] and all(
                c["games"] == T["6.3"]["games"] for c in r["checks"])
        else:
            ok = games == n * 2 * pairs     # every game played on its schedule (check_games_against inside)
        return _res(ok, {**r, "model": self.n["model"], "model_kind": model_api.KIND, "stand_in": False},
                    {"games": games}, self.note_dev("6.3"))

    # ---- 6.4, 6.5, 6.12 (Part B's jobs) ------------------------------------------------------------------
    def c_6_4a(self):
        return self.from_mod("versions", "6.4", "6.4a")

    def c_6_4b(self):
        return self.from_mod("versions", "6.4", "6.4b")

    def c_6_4c(self):
        return self.from_mod("versions", "6.4", "6.4c")

    def c_6_4d(self):
        return self.from_mod("golden", "6.4d", "6.4d")

    def c_6_5a(self):
        return self.from_mod("mix", "6.5", "6.5a")

    def c_6_5b(self):
        return self.from_mod("mix", "6.5", "6.5b")

    def c_6_5c(self):
        r = self.from_mod("mix", "6.5", "6.5c")
        return self._with_loop_feed(r, ("train_past",), "only the learner's seat of a past-version game was trained "
                                                        "on (the trainer's on_end asserts it per game)")

    def c_6_5d(self):
        return self.from_mod("mix", "6.5", "6.5d")

    def c_6_5e(self):
        return self.from_mod("mix", "6.5", "6.5e")

    def c_6_12(self):
        return self.from_mod("guard", "6.12", "6.12")

    # ---- 6.6 ------------------------------------------------------------------------------------------------
    def _with_loop_feed(self, r: dict, kinds, what: str) -> dict:
        lp = self.cache.get("loop68")
        if lp is None:
            r["measured"]["loop"] = "the 6.8 loop did not run in this call"
            return r
        feed = lp.get("judge", {}).get("feed_counts", {})
        from vespasian.league import purity
        bad = {k: v for k, v in feed.items() if k in purity.NEVER_TRAINED and v}
        r["measured"]["loop_training_feed"] = feed
        r["measured"]["loop_note"] = what
        r["ok"] = r["ok"] and not bad
        return r

    def c_6_6a(self):
        lp = self.loop68()
        d = lp["league"]
        want = 2 * lp["config"]["eval_pairs"]
        bad = []
        for c in d["checks"]:
            for bot in ("random", "maxdamage"):
                y = c.get("yardstick_detail", {}).get(bot)
                if not y or y["games"] != want or y["sampling"] != "trimmed":
                    bad.append({"check": c["check"], "bot": bot, "got": y})
        for r in d["records"]:
            for bot in ("random", "maxdamage"):
                y = r.get("yardstick_detail", {}).get(bot)
                if not y or y["games"] != want:
                    bad.append({"version": r["version"], "bot": bot, "got": y})
                if r["version"] > 0 and bot not in (r.get("top_choice") or {}):
                    bad.append({"version": r["version"], "top_choice_missing": bot})
        ok = not bad and (want == T["6.6"]["games"] or not self.formal)
        return _res(ok, {"checks": len(d["checks"]), "versions": len(d["records"]), "games_each": want,
                         "bad": bad[:20], "yardstick_version": T["6.6"]["yardstick_version"]}, {},
                    self.note_dev("6.6a"))

    def c_6_6b(self):
        r = self.from_mod("purity", "purity", "6.6b")
        return self._with_loop_feed(r, ("yardstick",), "0 yardstick games in the loop's training feed")

    def c_6_6c(self):
        if not self.formal:
            r = self.from_mod("play", "6.1d", "6.6c", pairs=2, max_in_flight=self.n["in_flight"])
            r["note"] = self.note_dev("6.6c")
            return r
        from vespasian.league import play, schedule
        a = self.model("6.1d")
        out = {}
        for i, bot in enumerate(("random", "maxdamage")):
            s = schedule.schedule(self.run_seed, "yardstick", i, pairs=T["6.1"]["pairs"])
            r = self.job(f"6.6c:{bot}", lambda s=s, bot=bot: play.play_games(
                a, bot, s, max_in_flight=self.n["in_flight"], record=True, log_dir=self.out / "workers"))
            out[bot] = {"games": len(r["scores"]), "decisions": r["decisions"], "one_pass_share": r["one_pass_share"]}
        return _res(all(v["one_pass_share"] == 1.0 and v["decisions"] > 0 and v["games"] == T["6.6"]["games"]
                        for v in out.values()), out)

    # ---- 6.7, 6.11a (the state machine, scripted outcomes) and 6.10 -------------------------------------------
    @staticmethod
    def _outcome(check, promoted, rate=None, games=1000):
        rate = (0.6 if promoted else 0.5) if rate is None else rate
        return {"check": check, "promoted": promoted, "best_score": rate * games, "best_games": games,
                "failed_rule": None if promoted else "best"}

    def c_6_7a(self):
        from vespasian.league.state import Halted, LeagueState
        s = LeagueState.new()
        stops = []
        for c in range(1, 13):
            a = s.on_gate(self._outcome(c, False))
            stops.append("stop" in a)
        stop_at_12 = stops == [False] * 11 + [True]
        try:
            s.on_gate(self._outcome(13, False))
            halted = False
        except Halted:
            halted = True
        s2 = LeagueState.new()
        for c in range(1, 12):
            s2.on_gate(self._outcome(c, False))
        s2.on_gate(self._outcome(12, True))
        reset = s2.consecutive_failures == 0 and s2.stopped is None
        s3 = LeagueState.new()
        for c in range(1, 8):
            s3.on_gate(self._outcome(c, False, rate=0.4))   # rollbacks from 2
        no_reset = s3.consecutive_failures == 7 and s3.rollbacks > 0
        s4 = LeagueState.from_json(json.loads(json.dumps(s3.to_json())))
        for c in range(8, 13):
            a = s4.on_gate(self._outcome(c, False))
        restart = "stop" in a and s4.consecutive_failures == 12
        return _res(stop_at_12 and halted and reset and no_reset and restart,
                    {"stops_after_exactly_12": stop_at_12, "halted_after_stop": halted, "promotion_resets": reset,
                     "rollback_does_not_reset": no_reset, "count_survives_restart": restart})

    def c_6_7c(self):
        from vespasian.league import summary
        info = {"reason": "plateau", "versions": [{"version": 0, "rating": 0.0}, {"version": 1, "rating": 50.0}],
                "yardsticks": [{"version": 0, "random": 0.5, "maxdamage": 0.4}],
                "gate_results": [{"check": c, "promoted": False, "best_rate": 0.5, "failed_rule": "best"}
                                 for c in range(1, 13)]}
        full = summary.build(info)["json"]
        named = {}
        for k in ("reason", "versions", "yardsticks", "gate_results"):
            part = {x: y for x, y in info.items() if x != k}
            named[k] = summary.missing(summary.build(part)["json"])
        ok = summary.missing(full) == [] and all(len(v) == 1 for v in named.values())
        return _res(ok, {"complete_missing": summary.missing(full), "named_when_removed": named,
                         "required": list(summary.REQUIRED)})

    def c_6_10(self):
        """User decision 2026-12-22 (it replaces C21's step-down): failed checks change no training setting. The loop with
        a scripted trainer whose rate moves by the real ppo.next_lr: through 11 failed checks in a row, with a restart in
        the middle, every update's rate is next_lr's alone and the entropy bonus stays; the 12th failure still stops the
        run; a fixed schedule never moves; a restart that loses the adapted rate is refused."""
        from vespasian.league import loop, scripted
        from vespasian.ops.scripted7 import ADAPTIVE, scripted_kl
        from vespasian.train.ppo import PPOConfig
        M = T["6.10"]
        last = M["plateau"] - 1
        out, ok = {}, True
        for name, ppo in (("adaptive", PPOConfig(**ADAPTIVE)), ("fixed", PPOConfig(lr=4e-4, entropy_coef=0.02))):
            kl = scripted_kl if name == "adaptive" else (lambda u: 0.05)
            lg, tr, _pl, d, cfg = self._scripted_league(f"6.10-{name}", {}, ppo=ppo, kl=kl)
            lg.run(checks=M["min_failed_checks"])

            class Loses(scripted.ScriptedTrainer):          # a restart that puts the starting rate back
                def load(self, weights, optimizer_state):
                    super().load(weights, optimizer_state)
                    for g in self.opt.param_groups:
                        g["lr"] = ppo.lr * 2
            bad = Loses(seed=2, ppo=ppo, kl=kl)
            try:
                loop.League(d, cfg, bad, player=scripted.ScriptedPlayer(bad))
                refused = False
            except loop.LeagueError as e:
                refused = "learning rate" in str(e)
            tr2 = scripted.ScriptedTrainer(seed=3, ppo=ppo, kl=kl)
            lg2 = loop.League(d, cfg, tr2, player=scripted.ScriptedPlayer(tr2))
            lg2.run(checks=last - M["min_failed_checks"])
            rates = tr.rates + tr2.rates
            want = self._next_lr_only(ppo, kl, last * cfg.k_updates)
            changed = sum(1 for x, y in zip(rates, want) if x != y) + abs(len(rates) - len(want)) \
                + sum(1 for c in lg2.checks if c["entropy_coef"] != ppo.entropy_coef or c["actions"])
            distinct = len({r for _, r in rates})
            stop = lg2.run(checks=1)
            good = changed == M["max_setting_changes"] and refused and stop["ended_by"] == "plateau" \
                and stop["checks"] == M["plateau"] and (distinct > 2 if name == "adaptive" else distinct == 1)
            ok = ok and good
            out[name] = {"failed_checks": last, "updates": len(rates), "rates_not_from_next_lr_or_entropy_changes": changed,
                         "distinct_rates": distinct, "lost_rate_refused_at_restart": refused, "stops_at": stop["checks"]}
        return _res(ok, out)

    def c_6_11a(self):
        from vespasian.league.state import LeagueState

        def run(rates):
            s = LeagueState.new()
            out = []
            for c, r in enumerate(rates, 1):
                out.append("rollback" in s.on_gate(self._outcome(c, r >= 0.55, rate=r)))
            return out, s
        two, s = run([0.44, 0.44])
        one, _ = run([0.44, 0.5])
        apart, _ = run([0.44, 0.5, 0.44])
        exact, _ = run([0.45, 0.45])
        ok = two == [False, True] and not any(one) and not any(apart) and not any(exact) \
            and s.consecutive_failures == 2
        return _res(ok, {"two_in_a_row": two, "one": one, "not_consecutive": apart, "exactly_45": exact,
                         "both_count_as_failed": s.consecutive_failures})

    # ---- 6.7b, 6.11b, 6.15e: the loop with a scripted trainer and player ------------------------------------
    def _scripted_league(self, name, gate_rates, **kw):
        from vespasian.league import loop, model_api, scripted
        clock = scripted.Clock()
        tr = scripted.ScriptedTrainer(seed=self.seed_for(name) % 2**31, clock=clock, ppo=kw.get("ppo"), kl=kw.get("kl"))
        pl = scripted.ScriptedPlayer(tr, gate=gate_rates, **{k: v for k, v in kw.items() if k in ("older",
                                                                                                    "crash_at")})
        d = self.out / "scripted" / name
        shutil.rmtree(d, ignore_errors=True)
        cfg = loop.LoopConfig(run_seed=self.seed_for(name), k_updates=2, pairs=5, eval_pairs=2, rating_pairs=2,
                              model_config=model_api.tiny_config(), round_robin_pairs=1)
        return loop.League(d, cfg, tr, player=pl, clock=clock), tr, pl, d, cfg

    @staticmethod
    def _next_lr_only(cfg, kl, n: int) -> list:
        """[(update, rate)] for updates 1..n from ppo.next_lr alone (the answer 6.10 compares the loop with)."""
        from vespasian.train.ppo import next_lr
        lr, out = cfg.lr, []
        for u in range(1, n + 1):
            out.append((u, lr))
            lr, _ = next_lr(lr, kl(u), cfg)
        return out

    def c_6_7b(self):
        from vespasian.league import summary
        from vespasian.league.state import Halted
        lg, tr, pl, d, cfg = self._scripted_league("6.7b", {1: 0.6})
        lg.run(checks=1)
        before = sorted(str(p.relative_to(d)) for p in d.rglob("*") if p.is_file())
        out = lg.run()
        after = {str(p.relative_to(d)) for p in d.rglob("*") if p.is_file()}
        kept = [p for p in before if p not in after and not p.startswith("checks/")]
        doc = json.loads((d / summary.JSON_NAME).read_text())
        from vespasian.league import loop, scripted
        tr2 = scripted.ScriptedTrainer(seed=1)
        lg2 = loop.League(d, cfg, tr2, player=scripted.ScriptedPlayer(tr2))
        try:
            lg2.run()
            refused = False
        except Halted:
            refused = True
        lg2.continue_after_plateau("verify 6.7b: resumable")
        lg2.cfg.max_checks = lg2.state.checks + 1
        r2 = lg2.run()
        ok = out["ended_by"] == "plateau" and lg.state.checks == 13 and not kept and summary.missing(doc) == [] \
            and refused and r2["ended_by"] == "max_checks"
        return _res(ok, {"ended_by": out["ended_by"], "checks": lg.state.checks, "files_deleted": kept,
                         "summary_missing": summary.missing(doc), "stopped_run_refuses_to_play": refused,
                         "continued_and_played": r2})

    def c_6_11b(self):
        import torch
        from vespasian.league import model_api, versions
        from vespasian.ops.scripted7 import ADAPTIVE
        from vespasian.train.ppo import PPOConfig, saved_lr
        lg, tr, pl, d, cfg = self._scripted_league(
            "6.11b", {1: 0.6, 2: 0.4, 3: 0.4}, ppo=PPOConfig(**ADAPTIVE), kl=lambda u: 0.05)      # the rate falls each update
        lg.run(checks=1)
        rec = lg.records[1]
        stored, _ = versions.load_version(rec["path"])
        best_opt = versions.load_optimizer_state(rec["path"])
        opt_on_disk = versions.optim_path(rec["path"]).exists()
        lg.run(checks=2)
        loads = [c for c in tr.calls if c[0] == "load"]
        same_w = model_api.weights_sha256(tr.model) == model_api.weights_sha256(stored)
        st = tr.opt.state_dict()["state"]
        same_opt = all(torch.equal(st[k]["exp_avg"], best_opt["state"][k]["exp_avg"]) and
                       torch.equal(st[k]["exp_avg_sq"], best_opt["state"][k]["exp_avg_sq"]) for k in st)
        best_lr, before = saved_lr(best_opt), tr.rates[-1][1]
        same_lr = tr.lr == best_lr and before != best_lr and lg.checks[-1]["lr"] == best_lr
        ok = lg.state.rollbacks == 1 and bool(loads) and same_w and same_opt and opt_on_disk and same_lr \
            and tr.entropy_coef == ADAPTIVE["entropy_coef"]
        return _res(ok, {"rollbacks": lg.state.rollbacks, "weights_byte_identical": same_w,
                         "optimiser_state_identical": same_opt, "best_optimiser_state_on_disk": opt_on_disk,
                         "learning_rate_is_the_bests": same_lr, "lr_before": before, "lr_after": tr.lr,
                         "entropy_coef": tr.entropy_coef})

    def c_6_15e(self):
        ok, scripted_part = interrupted_check_replay(self.out / "scripted" / "6.15e", self.seed_for("6.15e"))
        r = {"scripted": scripted_part}
        lp = self.loop68()
        j = lp["judge"]
        r["engine_loop"] = {"games_logged": j["games_logged"], "schedule_match": j["schedule_match"]}
        ok = ok and j["games_logged"] > 0 and j["schedule_match"] == T["6.8"]["seeds_match_schedule"]
        return _res(ok, r)

    # ---- 6.8 and the checks read from its run -----------------------------------------------------------------
    def loop68(self) -> dict:
        return self.shared("loop68", self._loop68)

    def _loop68(self) -> dict:
        from vespasian.league import loop, model_api
        from vespasian.league.trainer5 import Trainer5
        from vespasian.ops import runcfg
        real_ppo = runcfg.template()["ppo"]               # the real run's settings: the adaptive learning rate
        seed = self.seed_for("6.8")
        d = self.out / "loop68"
        shutil.rmtree(d, ignore_errors=True)
        if self.formal:
            krec = k_record() or {}
            uph = float(krec.get("updates_per_hour") or 0)
            if uph <= 0:
                raise RuntimeError("6.8 needs the updates per hour of 5.11's record for its shortened K")
            k = max(1, round(uph * T["6.8"]["check_every_min"] / 60))
            cfg = loop.LoopConfig(run_seed=seed, k_updates=k, pairs=self.n["pairs"], eval_pairs=self.n["eval_pairs"],
                                  rating_pairs=self.n["rating_pairs"], max_in_flight=self.n["in_flight"],
                                  pool=T["6.8"]["pool"], model_config=model_api.standard_config(),
                                  round_robin_pairs=self.n["round_robin_pairs"], max_seconds=self.n["loop_seconds"])
            ppo, dev_opts = runcfg.ppo_config(real_ppo), {}
        else:
            cfg = loop.LoopConfig(run_seed=seed, k_updates=self.n["loop_k"], pairs=self.n["loop_pairs"],
                                  eval_pairs=self.n["eval_pairs"], rating_pairs=self.n["rating_pairs"],
                                  max_in_flight=self.n["in_flight"], pool=T["6.8"]["pool"],
                                  model_config=model_api.tiny_config(), round_robin_pairs=self.n["round_robin_pairs"],
                                  max_seconds=self.n["loop_seconds"])
            ppo = runcfg.ppo_config(real_ppo, batch_size=self.n["loop_batch"])
            # development: the tiny model on the CPU, the learner training only while no game is played (at most one
            # busy process besides the workers); formal: the standard model on the Mac's GPU, overlapped, as Phase 5
            dev_opts = {"device": "cpu", "lockstep": True}
        tr = Trainer5(d, seed, model_config=cfg.model_config, ppo=ppo, pool=cfg.pool,
                      max_in_flight=cfg.max_in_flight, **dev_opts)
        t0 = time.monotonic()
        try:
            lg = loop.League(d, cfg, tr, progress=_log)
            out = self.job("6.8", lg.run, target=int(cfg.max_seconds),
                           done_fn=lambda: int(time.monotonic() - t0))
        finally:
            tr.close()
        judge = loop.judge_6_8(d, min_promotions=T["6.8"]["min_promotions"])
        league = json.loads((d / "league.json").read_text())
        return {"run": out, "judge": judge, "league": league, "seconds": round(time.monotonic() - t0, 1),
                "config": {k: getattr(cfg, k) for k in ("run_seed", "k_updates", "pairs", "eval_pairs",
                                                        "rating_pairs", "max_in_flight", "pool", "max_seconds")},
                "trainer": tr.state()}

    def c_6_8(self):
        lp = self.loop68()
        j = lp["judge"]
        info_only = {f for f in j["failed"] if f.startswith("promotions_") or f.startswith("v3_")}
        ok = j["ok"] if self.formal else not (set(j["failed"]) - info_only)
        if self.formal:
            ok = ok and lp["seconds"] <= T["6.8"]["max_hours"] * 3600          # "a run of at most 3 h", exactly
        m = {"judge": j, "ended_by": lp["run"]["ended_by"], "seconds": lp["seconds"], "config": lp["config"],
             "trainer": {k: lp["trainer"].get(k) for k in ("updates", "games", "skipped", "feed_counts",
                                                            "schedule_seeds_in_training", "mix_games",
                                                            "trajectories_by_kind", "kind", "device")},
             "stand_in": False}
        note = self.note_dev("6.8")
        if note and info_only:
            note += f"; not reached at development scale: {sorted(info_only)}"
        return _res(ok, m, {"checks": j["checks"], "games_logged": j["games_logged"]}, note)

    def c_6_13d(self):
        lp = self.loop68()
        j = lp["judge"]
        unrated = [v for v, r in j["ratings"].items() if not isinstance(r, (int, float))]
        v3 = j["ratings"].get(3) if 3 in j["ratings"] else j["ratings"].get("3")
        v0 = j["ratings"].get(0) if 0 in j["ratings"] else j["ratings"].get("0")
        above = v3 is not None and v0 is not None and v3 > v0
        ok = not unrated and (above or not self.formal)
        return _res(ok, {"ratings": j["ratings"], "unrated": unrated, "v3_above_v0": above if v3 is not None
                         else "no V3 at this scale"}, {}, self.note_dev("6.13d"))

    # ---- 6.9 ------------------------------------------------------------------------------------------------
    def c_6_9(self):
        from vespasian.league import cost
        sizes = T["6.9"]["league_sizes"]
        games = {s: cost.check_games(s) for s in sizes}
        example = cost.judge({1: 100.0, 11: 1100.0, 40: 1100.0}, 10, 3.0)       # 10 updates at 3/h = 12,000 s
        arith = games == {1: 1000, 11: 11000, 40: 11000} and abs(example["shares"][11] - 1100 / 13100) < 1e-12 \
            and example["ok"] is True
        if not self.formal:
            return _res(arith, {"check_games": games, "example": example, "timed": False}, {}, self.note_dev("6.9"))
        from vespasian.league import loop, play, schedule
        k = k_fixed()
        uph = float((k_record() or {}).get("updates_per_hour") or 0)
        model = self.model("6.9:model")
        seed = self.seed_for("6.9")
        meas = self.job("6.9", lambda: loop.measure_gate_cost(model, seed, self.out / "gatecost", sizes=sizes,
                                                              pairs=T["6.1"]["pairs"],
                                                              max_in_flight=self.n["in_flight"],
                                                              log_dir=self.out / "workers"))
        t0 = time.monotonic()
        for ref in (0,):
            s = schedule.schedule(seed, "rating", ref, pairs=T["6.13"]["reference_games"] // 2)
            play.play_games(model, model, s, max_in_flight=self.n["in_flight"], record=True)
        rating_s = time.monotonic() - t0
        t0 = time.monotonic()
        for i, bot in enumerate(("random", "maxdamage")):
            s = schedule.schedule(seed, "yardstick", i, pairs=T["6.1"]["pairs"])
            play.play_games(model, bot, s, sampling_a="top", max_in_flight=self.n["in_flight"], record=True)
        top_s = time.monotonic() - t0
        t0 = time.monotonic()
        for i, bot in enumerate(("random", "maxdamage")):
            s = schedule.schedule(seed, "yardstick", i, pairs=T["6.1"]["pairs"])
            play.play_games(model, bot, s, max_in_flight=self.n["in_flight"], record=True)
        yard_s = time.monotonic() - t0
        # judged on the gate games (6.9 is the gate's cost); the per-promotion rating and top-choice time and the
        # per-check yardstick time are reported beside it, as information
        j = cost.judge(meas["check_s"], k, uph, {"rating_per_reference": rating_s, "top_choice": top_s,
                                                  "yardsticks_per_check": yard_s})
        return _res(arith and j["ok"], {"judge": j, "measured": meas, "k": k})

    # ---- 6.13 -----------------------------------------------------------------------------------------------
    def c_6_13a(self):
        from vespasian.league import rating
        M = T["6.13"]
        gap = rating.gap_for_rate(M["gap_rate"])
        true = [i * 40.0 for i in range(M["players"])]
        rows = []
        for i in range(M["players"]):
            for j in range(i + 1, M["players"]):
                p = 1 / (1 + 10 ** ((true[j] - true[i]) / M["elo_scale"]))
                n = 1000
                rows.append({"a": i, "b": j, "score": round(p * n * 2) / 2, "games": n, "kind": "gate"})
        fit = rating.fit(rows)
        order = sorted(fit, key=fit.get) == list(range(M["players"]))
        again = rating.fit(json.loads(json.dumps(rows)))
        ok = abs(gap - M["gap_points"]) <= M["gap_tolerance"] and order and again == fit
        return _res(ok, {"gap_for_60": gap, "order_recovered": order, "refit_identical": again == fit,
                         "fit": fit})

    def c_6_13b(self):
        from vespasian.league import rating
        st = rating.Ratings(self.out / "ratings-613b.json")
        st.fix_reference(0, "a" * 64)
        rows_all = []
        ok_refresh = True
        for v in range(1, 17):
            rows = [{"a": v, "b": v - 1, "score": 550.0, "games": 1000, "kind": "gate"}]
            rows += [{"a": v, "b": r, "score": 500.0 + 10 * (v - r), "games": 1000, "kind": "reference"}
                     for r in st.references]
            st.add(rows)
            rows_all += rows
            if v in rating.REFERENCES:
                st.fix_reference(v, f"{v:064x}")
            out = st.refresh(v)
            indep = rating.fit(rows_all)
            ok_refresh = ok_refresh and all(out[k]["rating"] == indep[k] for k in indep)
        stored = st.stored
        refs_ok = stored[3][0]["references"] == [0] and stored[16][-1]["references"] == [0, 5, 15]
        try:
            st.fix_reference(5, "f" * 64)
            unchanged = False
        except ValueError:
            unchanged = True
        again = rating.Ratings.from_json(json.loads(json.dumps(st.to_json())), st.path)
        restart = again.references == st.references and again.latest() == st.latest()
        ok = ok_refresh and refs_ok and unchanged and restart
        return _res(ok, {"refresh_equals_independent": ok_refresh, "stored_references": refs_ok,
                         "reference_never_changes": unchanged, "survives_restart": restart,
                         "references": list(st.references)})

    def c_6_13c(self):
        r = self.from_mod("purity", "purity", "6.13c")
        return self._with_loop_feed(r, ("rating",), "0 rating games in the loop's training feed")

    # ---- 6.14 -----------------------------------------------------------------------------------------------
    def c_6_14(self):
        from vespasian.league.report import DAY, WeeklyReports
        d = self.out / "reports-614"
        shutil.rmtree(d, ignore_errors=True)
        w = WeeklyReports(d, every_days=T["6.14"]["every_days"])
        written = []
        st = {"rating": 0.0, "promotions": 0, "games": 0, "disk_bytes": 1, "rollbacks": 0}
        for day in range(0, 30):
            st = dict(st, rating=st["rating"] + 3, games=st["games"] + 100, promotions=st["promotions"] + day % 2)
            p = w.tick(st, day * DAY + 1)
            if p:
                written.append((day, p.name))
        docs = [json.loads((d / n).read_text()) for _, n in written]
        items = all(all(k in doc for k in T["6.14"]["items"]) for doc in docs)
        ok = [x[0] for x in written] == [7, 14, 21, 28] and items
        return _res(ok, {"written_on_days": [x[0] for x in written], "items_present": items,
                         "last": docs[-1] if docs else None})

    # ---- 6.15 -----------------------------------------------------------------------------------------------
    def c_6_15a(self):
        from vespasian.league import schedule
        n = self.n["schedule_checks"]
        code = ("import json,sys\nfrom vespasian.league import schedule\nrs=int(sys.argv[1]);n=int(sys.argv[2])\n"
                "out={'gate':[schedule.fingerprint(schedule.schedule(rs,'gate',c)) for c in range(1,n+1)],"
                "'yardstick':[schedule.fingerprint(schedule.schedule(rs,'yardstick',i)) for i in (0,1)],"
                "'rating':[schedule.fingerprint(schedule.schedule(rs,'rating',i)) for i in (0,5,15)],"
                "'final':[schedule.fingerprint(schedule.schedule(rs,'final',i)) for i in (0,1,2)]}\n"
                "print(json.dumps(out))")
        p = subprocess.run([sys.executable, "-c", code, str(self.run_seed), str(n)], cwd=ROOT, capture_output=True,
                           text=True)
        if p.returncode != 0:
            return _res(False, {"error": p.stderr[-2000:]})
        fresh = json.loads(p.stdout)
        here = {"gate": [schedule.fingerprint(schedule.schedule(self.run_seed, "gate", c)) for c in range(1, n + 1)],
                "yardstick": [schedule.fingerprint(schedule.schedule(self.run_seed, "yardstick", i)) for i in (0, 1)],
                "rating": [schedule.fingerprint(schedule.schedule(self.run_seed, "rating", i)) for i in (0, 5, 15)],
                "final": [schedule.fingerprint(schedule.schedule(self.run_seed, "final", i)) for i in (0, 1, 2)]}
        same = {k: sum(a == b for a, b in zip(here[k], fresh[k])) for k in here}
        return _res(all(same[k] == len(here[k]) for k in here), {"identical": same,
                                                                  "of": {k: len(v) for k, v in here.items()}})

    def c_6_15b(self):
        from vespasian.league import schedule
        pairs = {}
        rep = 0
        for c in range(1, T["6.15"]["fresh_checks"] + 1):
            for g in schedule.schedule(self.run_seed, "gate", c):
                if g["half"] == 0:
                    key = frozenset((g["team_seed"]["A"], g["team_seed"]["B"]))
                    if key in pairs and pairs[key] != c:
                        rep += 1
                    pairs[key] = c
        return _res(rep <= T["6.15"]["max_repeated_pairs"], {"checks": T["6.15"]["fresh_checks"],
                                                             "pairs": len(pairs), "repeated": rep})

    def c_6_15c(self):
        from vespasian.league import schedule
        ys = {schedule.fingerprint(schedule.yardstick_schedule(self.run_seed, 0, snapshot=s)) for s in range(5)}
        rs = {schedule.fingerprint(schedule.rating_schedule(self.run_seed, 5, promoted=s)) for s in range(5)}
        return _res(len(ys) == 1 and len(rs) == 1, {"yardstick_sets": len(ys), "rating_sets": len(rs),
                                                    "restart": "6.15a computes them in a fresh process"})

    def c_6_15d(self):
        from vespasian.league import schedule
        s = schedule.schedule(self.run_seed, "final", 0)
        fp = schedule.fingerprint(s)
        again = schedule.fingerprint(schedule.schedule(self.run_seed, "final", 0))
        return _res(fp == again and len(s) == T["6.1"]["games"], {"final_schedule_fingerprint": fp,
                                                                   "games": len(s)})

    def c_6_15f(self):
        from vespasian.league import schedule
        n = 30_000
        bad = sum(1 for i in range(n) for w in schedule.TRAINING_WHAT
                  if schedule.is_schedule_seed(schedule.training_seed(self.run_seed, i, w)))
        sched = schedule.seeds_of(schedule.schedule(self.run_seed, "gate", 1))
        all_set = all(schedule.is_schedule_seed(s) for s in sched)
        r = _res(bad == 0 and all_set, {"training_seeds": n * len(schedule.TRAINING_WHAT), "with_bit_31": bad,
                                        "schedule_seeds_all_bit_31": all_set})
        lp = self.cache.get("loop68")
        if lp is not None:
            got = lp["trainer"].get("schedule_seeds_in_training")
            r["measured"]["loop_schedule_seeds_in_training"] = got
            r["measured"]["loop_training_seeds_checked"] = lp["trainer"].get("training_seeds_checked")
            r["ok"] = r["ok"] and got == 0
        return r

    # ---- reg / exit -----------------------------------------------------------------------------------------
    def c_reg(self):
        from vespasian.verify import fast as fast_suite
        r = fast_suite.run(out_path=self.out / "fast.json") if self.formal else self._fast_dev(fast_suite)
        return _res(r["passed"], {"seconds": r["seconds"], "target_s": T["reg"]["fast_suite_target_s"],
                                  "suites": [{k: s.get(k) for k in ("name", "passed", "seconds", "summary")}
                                             for s in r["suites"]]})

    def _fast_dev(self, fast_suite) -> dict:
        """The fast suite held to 2 processes (node --test-concurrency=2, cargo -j 2 --offline, pytest in one
        process), as Phase 4's development call runs it."""
        from vespasian.calc.hygiene import build_env
        t0 = time.monotonic()
        suites = []
        for name, cmd, argv in fast_suite.SUITES:
            if name == "node":
                argv = [argv[0], "--test", "--test-concurrency=2", *argv[2:]]
            elif name == "cargo":
                argv = [*argv, "-j", "2", "--offline"]
            t = time.monotonic()
            env = None
            if name == "cargo":
                env = build_env(ROOT)
                for k in ("CARGO_HOME", "CARGO_TARGET_DIR"):
                    if os.environ.get(k):
                        env[k] = os.environ[k]
            p = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True, env=env)
            out = (p.stdout or "") + (p.stderr or "")
            (self.out / f"fast-{name}.log").write_text(out)
            suites.append({"name": name, "command": " ".join(map(str, argv)), "returncode": p.returncode,
                           "passed": p.returncode == 0, "seconds": round(time.monotonic() - t, 2),
                           "summary": fast_suite._summary(name, out), "tail": out[-3000:] if p.returncode else ""})
            _log(f"  fast {name}: {'pass' if p.returncode == 0 else 'FAIL'} in {suites[-1]['seconds']} s")
        return {"suites": suites, "passed": all(x["passed"] for x in suites),
                "seconds": round(time.monotonic() - t0, 2)}

    def c_exit(self):
        r, _ = exit_check()
        return _res(r["status"] == "pass", r["measured"])

    def fn_for(self, cid: str):
        return getattr(self, "c_" + cid.replace(".", "_"))


def interrupted_check_replay(d: Path, seed: int) -> tuple:
    """6.15e's scripted part (the scripted trainer and player, no engine): a check interrupted by a crash mid-check
    is replayed from its first game, on its schedule, with the same challenger and no training before the replay;
    every logged game is on its schedule. Phase 6 and Phase 9 (where 6.15e is judged formally) both call it."""
    from vespasian.league import loop, model_api, schedule, scripted
    clock = scripted.Clock()
    tr = scripted.ScriptedTrainer(seed=seed % 2**31, clock=clock)
    pl = scripted.ScriptedPlayer(tr, gate={1: 0.6, 2: 0.4}, crash_at=None)
    d = Path(d)
    shutil.rmtree(d, ignore_errors=True)
    cfg = loop.LoopConfig(run_seed=seed, k_updates=2, pairs=5, eval_pairs=2, rating_pairs=2,
                          model_config=model_api.tiny_config(), round_robin_pairs=1)
    lg = loop.League(d, cfg, tr, player=pl, clock=clock)
    lg.run(checks=1)
    tr.calls.clear()
    pl.crash_at = (len(pl.calls) + 2, 3)
    try:
        lg.run(checks=1)
        crashed = False
    except RuntimeError:
        crashed = True
    tr2 = scripted.ScriptedTrainer(seed=1)
    pl2 = scripted.ScriptedPlayer(tr2, gate={2: 0.4})
    lg2 = loop.League(d, cfg, tr2, player=pl2)
    sha = json.loads((d / "league.json").read_text())["in_progress"]["challenger_sha256"]
    lg2.run(checks=1)
    sched = schedule.schedule(cfg.run_seed, "gate", 2, pairs=cfg.pairs)
    log = [g for g in loop.games_log(d) if g["check"] == 2 and g["kind"] == "gate" and g["attempt"] == 2]
    replay_same = [(g["battle_seed"], g["team_seed"], g["seat_of"]) for g in log] == \
        [(g["battle_seed"], g["team_seed"], g["seat_of"]) for g in sched]
    first = pl2.calls[0]["first_seed"] == sched[0]["battle_seed"] and pl2.calls[0]["kind"] == "gate"
    no_train_first = not any(c[0] == "train" for c in tr2.calls)
    same_challenger = lg2.checks[-1]["challenger_sha256"] == sha and lg2.checks[-1]["attempt"] == 2
    all_logged = loop.games_log(d)
    match = sum(1 for g in all_logged if g["teams_ok"] and g["logged_seed"] == loop._seed_string(g["battle_seed"]))
    m = {"crashed_mid_check": crashed, "replayed_from_first_game": first, "replay_equals_schedule": replay_same,
         "no_training_before_replay": no_train_first, "same_challenger": same_challenger,
         "games_logged": len(all_logged), "on_schedule": match}
    ok = crashed and first and replay_same and no_train_first and same_challenger and match == len(all_logged)
    return ok, m


# ------------------------------------------------------------------------------------- verify.json helpers
def exit_check() -> tuple[dict, int]:
    status = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True)
    lines = status.stdout.splitlines() if status.returncode == 0 else None
    runs_absent = not Path(RUNS_DIR).exists()
    ok = runs_absent and lines == []
    res = {"title": TITLES["exit"], "status": "pass" if ok else "fail",
           "measured": {"runs_phase_6_absent": runs_absent, "git_status_clean": lines == [],
                        "git_status": (lines or [])[:50]}, "at": _now(), "env": snapshot()}
    return res, 0 if ok else 1


def _blank(cid: str) -> dict:
    return _jsonable({"title": TITLES[cid], "status": "not_run", "not_built": NOT_BUILT.get(cid), "measured": None,
                      "threshold": dict(T.get(_tkey(cid), {})), "counts": {}, "seeds": {}, "run_seed": None,
                      "formal": None, "env": None, "started": None, "finished": None, "seconds": None,
                      "integration": INTEGRATION.get(cid)})


def _summary(checks: dict) -> dict:
    by = {s: [c for c, x in checks.items() if x["status"] == s]
          for s in ("pass", "fail", "error", "not_run", "judged in phase-9")}
    return {"pass": len(by["pass"]), "fail": len(by["fail"]), "error": len(by["error"]), "not_run": len(by["not_run"]),
            "failed": by["fail"], "errors": by["error"], "not_run_ids": by["not_run"],
            "judged_in_phase9": by["judged in phase-9"],
            "not_built": [c for c, x in checks.items() if x.get("not_built")],
            "info_only": [c for c, x in checks.items() if x.get("info_only")]}


def _load(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        v = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return v if v.get("phase") == 6 else None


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
                      f"{STANDIN_KIND!r}): a formal Phase 6 call judges Phase 5's model, after the integration step")
    if not Path(MANIFEST).exists():
        raise Refused(f"calc/manifest.json does not exist ({MANIFEST}): Phase 3's formal suite has not passed and "
                      "committed yet")
    if k_fixed() is None:
        raise Refused("K is not fixed by Phase 5's check 5.11 (no K record: set VESPASIAN_K_RECORD or merge Phase 5's "
                      "kfix with its record path); 6.8 and 6.9 need it and it is never guessed")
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
        register_dev_seed(run_seed, f"verify phase-6 --dev ({','.join(ids) if ids else 'all'})",
                          derived={n: seedlib.derive(run_seed, n) for n in JOB_SEEDS})
    out = Path(out_dir) if out_dir else (Path(RUNS_DIR) if formal else Path(DEV_DIR))
    out.mkdir(parents=True, exist_ok=True)
    path = out / "verify.json"
    p6 = Phase6(out, run_seed, formal)
    prev = _load(path)
    v = {"phase": 6, "started": _now(), "finished": None, "formal": formal, "full_call": formal and ids is None,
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
        v["seeds"] = dict(p6.seeds)
        v["jobs"] = _jsonable(p6.jobs)
        v["summary"] = _summary(v["checks"])
        v["summary"]["this_call"] = {"ran": run_ids,
                                     "passed": [c for c in run_ids if v["checks"][c]["status"] == "pass"]}
        _write(v, path)

    _log(f"{'FORMAL' if formal else 'development'} call, run seed {run_seed}, model {model_api.KIND}, "
         f"{len(order)} checks -> {path}")
    save()
    with Heartbeat(p6.progress, "verify phase-6", run_seed, len(order), done_fn=lambda: len(run_ids)):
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
            log = out / "env" / f"{cid}.jsonl"
            log.parent.mkdir(parents=True, exist_ok=True)
            log.unlink(missing_ok=True)
            before = set(p6.seeds)
            env = EnvLogger(log, every_s=ENV_EVERY_S)
            try:
                with env:
                    r = p6.fn_for(cid)()
                rec.update(status="pass" if r["ok"] else "fail", measured=_jsonable(r["measured"]),
                           counts=_jsonable(r["counts"]))
                if r.get("note"):
                    rec["note"] = r["note"]
            except Exception as e:  # recorded as an error; the other checks still run
                rec.update(status="error", error=f"{type(e).__name__}: {e}", traceback=traceback.format_exc()[-4000:])
            if not formal and cid in FORMAL_ONLY:
                rec["info_only"] = True
            rec["seeds"] = {"run_seed": run_seed, **{k: p6.seeds[k] for k in p6.seeds if k not in before}}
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
    code = 0 if run_ids and all(v["checks"][c]["status"] in ("pass", "judged in phase-9") for c in run_ids) else 1
    return v, code
