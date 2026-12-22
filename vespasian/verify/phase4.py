"""`verify phase-4`: every Phase 4 check, written to one machine-readable file (docs/verification/phase-4.md,
"Every check" and "Verify entry point and pass marks").

    run(only=None, out_dir=None, dev=False, run_seed=None) -> (verify, exit_code)
        FORMAL (dev=False): every check at its formal count (thresholds4.py) on fresh seeds -> runs/phase-4/verify.json.
        DEV (dev=True): development counts and seeds -> runs/phase-4/dev/verify.json (marked "formal": false; never an
        attempt). `only`: just those ids, merged into DIR/verify.json.
        Refused (Refused, exit 2, nothing run):
          - a formal call, or any call that runs 4.16, when calc/manifest.json does not exist (Phase 3 writes it only
            after its whole formal suite passed, 3.19c; the production fact path needs it anyway). A development call
            with no --only leaves 4.16 out (it runs only after Phase 3 commits, started cool);
          - a formal seed already used in development (this phase's register, Phase 3's, or the one named by
            VESPASIAN_DEV_SEED_REGISTER) or by a fast test (4.0b);
          - a formal check whose 3 attempts are used up (stop and ask) [A1].
    check_seeds(run_seed, names)          raises Refused if the run seed or a seed derived from it for any name is taken
    register_dev_seed(run_seed, purpose, derived=None)
                                          appends {run_seed, purpose, time[, derived]} to DEV_REGISTER and, when the
                                          environment variable VESPASIAN_DEV_SEED_REGISTER names another file, to it too
    fixed_test_seeds() -> set[int]        every fixed seed the fast tests use (read from their sources)
    exit_check() -> (result, exit_code)   `exit`: runs/phase-4/ is gone and `git status` is clean

How a call works (decisions.md "Made during build", block "Phase 4 (built alongside Phase 3's formal run)"):
  - Seeds: one run seed (fresh from the OS unless --seed); every job's seed is derived from it by name
    (vespasian/calc/seeds.py derive). A development call registers its run seed and every derived seed before use.
  - Processes: a formal call runs a job's shards on FROZEN["workers"] processes (the full-load operating point); a
    development call on DEV_PROCESSES (2 while Phase 3's formal run is on the machine; VESPASIAN_DEV_PROCESSES may
    lower it).
  - Progress: the Node harnesses write progress lines (time, check, run_seed, done, target, mismatches, errors,
    rate_per_s, build_hash) to DIR/progress.jsonl every 60 s; the call itself writes one every 60 s. 4.0c checks the
    lines of every job longer than 300 s.
  - Power and heat: every check runs inside an EnvLogger (pmset -g batt and the thermal state every 30 s).
  - Attempts: every formal check's result is appended to runs/phase-4/attempts.json; a failed formal result is an
    attempt until the independent reviewer classifies it [A1].
  - Progress reviews: a call longer than 4 hours appends a review every 4 hours (formal: to the report; dev: to
    DIR/progress-reviews.md).
  - Checks another Phase 4 track or step builds fail loudly as "not built yet" (NOT_BUILT; never a pass) until that
    step fills in their c_<id> function.
"""
from __future__ import annotations

import concurrent.futures
import gzip
import hashlib
import json
import math
import os
import random as _random
import re
import subprocess
import sys
import threading
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

from vespasian.calc import seeds as seedlib
from vespasian.calc.buildhash import build_hash
from vespasian.calc.progress import ProgressWriter
from vespasian.calc.progress import read as read_progress
from vespasian.config import FROZEN, OPERATING_POINT, run_config
from vespasian.envlog import EnvLogger, snapshot
from vespasian.verify.phase4_checks import JOB_SEEDS4, Phase4Checks
from vespasian.verify.thresholds4 import THRESHOLDS

T = THRESHOLDS
ROOT = Path(__file__).resolve().parents[2]
RUNS_DIR = ROOT / "runs" / "phase-4"
DEV_DIR = RUNS_DIR / "dev"
DEV_REGISTER = RUNS_DIR / "seeds-dev.jsonl"
PHASE3_REGISTER = ROOT / "runs" / "phase-3" / "seeds-dev.jsonl"
DEV_REGISTERS = (DEV_REGISTER, PHASE3_REGISTER)
ATTEMPTS = RUNS_DIR / "attempts.json"
REPORT = ROOT / "docs" / "verification" / "phase-4.md"
MANIFEST = ROOT / "calc" / "manifest.json"
ARCHETYPE_FILE = ROOT / "data" / "archetype-teams.json"
STATS_TABLE = ROOT / "data" / "stats-table.json.gz"
RUNNER = "engine/src/harness/teamgen.js"

ENV_EVERY_S = 30
PROGRESS_EVERY_S = T["4.0c"]["progress_every_s"]
REVIEW_EVERY_S = 4 * 3600
MAX_ATTEMPTS = 3
DEV_PROCESSES = 2

CHECKS = (
    ("4.0a", "Frozen settings asserted by every run"),
    ("4.0b", "Fresh seeds, none used in development or by a fast test"),
    ("4.0c", "Long runs are watched (progress lines every 60 s, no gap over 300 s)"),
    ("4.1a", "100,000 generated teams accepted by Showdown's Reg M-D validator"),
    ("4.1b", "The generator's validator is the engine's format; the 1.1 M-D fixture is accepted"),
    ("4.2", "0 Pokémon outside the frozen pool list"),
    ("4.3a", "Every species is inside the pool"),
    ("4.3b", "Every non-unusual spread is a listed spread of its row"),
    ("4.3c", "Every team passes the validator"),
    ("4.3d", "Random part 70% +- 1 point, archetype part 30% +- 1 point"),
    ("4.3e", "The archetype file is intact and used exactly as written"),
    ("4.3f", "Species equally likely in the random part (0.5x-2x of the equal share)"),
    ("4.3g", "Mega rule of Showdown's unmodified generator obeyed; never more than one"),
    ("4.3h", "Every pool species can appear in at least one part"),
    ("4.4a", "Unusual spreads at 10% +- 1 point in each part"),
    ("4.4b", "Every unusual spread has the decided shape and is legal"),
    ("4.5", ">= 99% of random-part teams distinct by their sets"),
    ("4.6", "Same seed gives the same team, 1,000 of 1,000"),
    ("4.17", "The archetype teams exist as decided"),
    ("4.18", "Facts cover what the archetype teams carry"),
    ("4.19", "Reduced-pool mode"),
    ("4.20", "Narrowing holds on the real generator"),
    ("4.21", "The dictionary covers all Champions data, with spare room"),
    ("4.22", "Properties come straight from Showdown"),
    ("4.23a", "Description vectors: model and id"),
    ("4.23b", "Description vectors: one 1,024-number vector per entry, finite, non-zero"),
    ("4.23c", "Description vectors: Choice Band nearer Choice Specs than Leftovers"),
    ("4.23d", "Description vectors: saved with checksum, loads byte-identical"),
    ("4.23e", "Nothing calls Ollama"),
    ("4.24a", "Training games hide names in 25% +- 1 point"),
    ("4.24b", "Masked games hide every name ID; properties and vectors stay"),
    ("4.24c", "Evaluation games never hide names"),
    ("4.7a", "The schema file declares every field"),
    ("4.7b", "Tensor shapes identical across 100,000 decisions"),
    ("4.8", "Values are right (>= 50 scripted positions)"),
    ("4.9", "Nothing malformed (2,000 random games)"),
    ("4.10", "Both seats see the same thing (1,000 mirrored positions)"),
    ("4.11a", "Every opponent-detail field has a known/unknown marker"),
    ("4.11b", "No opponent field for nature or Stat Points"),
    ("4.12", "Open sheets: every marker reads known"),
    ("4.13", "Revealed-so-far record works (>= 15 scenarios)"),
    ("4.14a", "Closed mode: unrevealed details marked unknown"),
    ("4.14b", "Closed mode: 500 leak pairs encode identically"),
    ("4.14c", "Closed-mode shapes equal open mode's"),
    ("4.15a", "Hidden spreads: 500 pairs with identical observations encode identically"),
    ("4.15b", "Hidden spreads: different observations differ only in observed fields"),
    ("4.16", "Fast enough for the learner (>= F = 800 decisions/s, 10 minutes, started cool)"),
    ("4.25a", "Counters and the last 2 turns (>= 30 scripted positions)"),
    ("4.25b", "History: 200 pairs differing only in unobserved information encode identically"),
    ("4.26a", "Team and move order shuffled each game (all orders occur)"),
    ("4.26b", "Bench and move slots carry no position field"),
    ("4.27", "Training-exposure table for the test page"),
    ("4.28a", "Rust encoder equals the Python encoder: >= 100,000 decisions from fresh seeds, 0 differing bytes"),
    ("4.28b", "Rust encoder: every scripted position and the leak tests through the Rust path"),
    ("4.28c", "Rust encoder: the arrays Python receives over the bridge equal Encoder4's"),
    ("4.28d", "Rust encoder in match mode (self-play path), shuffle on: >= 20,000 decisions equal Encoder4's"),
    ("reg", "Every earlier phase's fast tests pass"),
    ("exit", "runs/phase-4/ gone, git status clean"),
)
CHECK_IDS = tuple(c for c, _ in CHECKS)
TITLES = dict(CHECKS)
FIRST = ("4.16",)  # the speed check runs first, started cool, while nothing else of this call has run
LAST = ("4.0a", "4.0b", "4.0c", "reg", "exit")

# Checks not built yet: each fails loudly as "not built yet" until its c_<id> function exists. Every check is built
# (the encoder, history, dictionary, vector, name, shuffle, coverage, narrowing, exposure and speed checks are in
# vespasian/verify/phase4_checks.py, written in the merge step).
NOT_BUILT: dict[str, str] = {}

# Formal counts (thresholds4.py) and development counts. A count mark applies to the asked count in a dev call.
FORMAL = {"teams": T["4.1a"]["teams"], "unmodified": T["4.3g"]["unmodified_teams"], "repeat": T["4.6"]["seeds"],
          "reduced": T["4.19"]["teams"], "shard": 2_500}
# 4.3d in a development call: the band is at least this many standard errors (two-sided 0.1%)
DEV_4_3D_Z = 3.29
DEV = {"teams": 5_000, "unmodified": 1_000, "repeat": 50, "reduced": 500, "shard": 2_500}
# Every job seed a call derives from its run seed (registered up front by a development call).
JOB_SEEDS = ("teams", "unmodified", "repeat", "reduced:top25", *JOB_SEEDS4)
REDUCED_LISTS = {"top25": "the top 25 of the frozen pool (5.5's reduced pool and 6.8's list)"}

_SEED_PATTERNS = (r"\bseed\w*\s*[:=]\s*(\d+)", r"--seed['\",\s]+(\d+)", r"\bseed\w*',\s*(\d+)", r"Seed\((\d+)\)",
                  r"seeds?\s*:\s*\[([\d,\s]+)\]", r"seed\(\s*(\d+)\s*\)")


class Refused(RuntimeError):
    """The command refuses to start (exit 2): no Phase 3 manifest, seed reuse, attempts used up."""


class UnknownCheck(ValueError):
    pass


class JobError(RuntimeError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _log(msg: str) -> None:
    print(f"[verify phase-4 {datetime.now().strftime('%H:%M:%S')}] {msg}", file=sys.stderr, flush=True)


def _jsonable(x):
    return json.loads(json.dumps(x, default=lambda o: list(o) if isinstance(o, (tuple, set, frozenset)) else str(o)))


def _res(ok: bool, measured, counts=None, note: str | None = None) -> dict:
    out = {"ok": bool(ok), "measured": measured, "counts": counts or {}}
    if note:
        out["note"] = note
    return out


def git_info() -> dict:
    def g(*a):
        p = subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True)
        return p.stdout.strip() if p.returncode == 0 else None
    status = g("status", "--porcelain")
    return {"head": g("rev-parse", "HEAD"), "branch": g("rev-parse", "--abbrev-ref", "HEAD"),
            "dirty": bool(status), "status_lines": len(status.splitlines()) if status else 0}


# ------------------------------------------------------------------------------------------------- seeds
def fixed_test_seeds() -> set[int]:
    """Every fixed seed the fast tests (and the harness defaults they rely on) use, read from their sources (4.0b):
    tests/**/*.py, engine/test/**/*.js and engine/src/harness/*.js. Matched without regard to case."""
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
    """4.0b: refuses (Refused) a run seed, or a seed derived from it for any of `names`, that is in a development
    register (this phase's, Phase 3's, VESPASIAN_DEV_SEED_REGISTER's) or among the fast tests' fixed seeds."""
    taken = taken_seeds()
    if int(run_seed) in taken:
        raise Refused(f"4.0b: run seed {run_seed} was already used in development or by a fast test")
    for name in names:
        s = seedlib.derive(run_seed, name)
        if s in taken:
            raise Refused(f"4.0b: seed {s} derived for {name!r} from run seed {run_seed} was already used")


def register_dev_seed(run_seed: int, purpose: str, derived: dict | None = None) -> None:
    """Registers a development seed in this phase's register and in VESPASIAN_DEV_SEED_REGISTER when it is set."""
    paths = [Path(DEV_REGISTER)]
    ext = os.environ.get("VESPASIAN_DEV_SEED_REGISTER")
    if ext and Path(ext).resolve() != Path(DEV_REGISTER).resolve():
        paths.append(Path(ext))
    for p in paths:
        seedlib.SeedRegister(p).add(int(run_seed), purpose, derived=derived)


# ---------------------------------------------------------------------------------------------- attempts
def load_attempts(path: Path = ATTEMPTS) -> dict:
    if path.exists():
        try:
            return json.loads(path.read_text())
        except ValueError:
            pass
    return {"checks": {}, "note": "formal results per check; a fail or error is an attempt until the independent "
                                  "reviewer classifies it flaky or invalid_test [A1]"}


def attempts_used(att: dict, cid: str) -> int:
    return sum(1 for a in att.get("checks", {}).get(cid, [])
               if a.get("status") in ("fail", "error") and a.get("classification") in (None, "real"))


def record_attempt(cid: str, rec: dict, path: Path = ATTEMPTS) -> None:
    att = load_attempts(path)
    att.setdefault("checks", {}).setdefault(cid, []).append(
        {"run_seed": rec.get("run_seed"), "status": rec.get("status"), "started": rec.get("started"),
         "finished": rec.get("finished"), "build_hash": rec.get("build_hash"), "classification": None, "reviewer": None})
    att["updated"] = _now()
    att["used"] = {c: attempts_used(att, c) for c in att["checks"]}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(att, indent=1))
    tmp.replace(path)


def classify(cid: str, run_seed: int, classification: str, reviewer: str, path: Path = ATTEMPTS) -> dict:
    """The independent reviewer's class for a failed formal result: 'flaky', 'invalid_test' or 'real' [A1]."""
    if classification not in ("flaky", "invalid_test", "real"):
        raise ValueError(f"classification must be flaky, invalid_test or real, not {classification!r}")
    att = load_attempts(path)
    hit = [a for a in att.get("checks", {}).get(cid, []) if a.get("run_seed") == run_seed]
    if not hit:
        raise KeyError(f"no formal result of {cid} with run seed {run_seed}")
    for a in hit:
        a["classification"], a["reviewer"] = classification, reviewer
    att["used"] = {c: attempts_used(att, c) for c in att["checks"]}
    path.write_text(json.dumps(att, indent=1))
    return att


# ---------------------------------------------------------------------------------------------- progress
class Heartbeat:
    """Progress lines for a job whose harness writes none, and for the call itself (4.0c)."""

    def __init__(self, path, check, run_seed, target, done_fn=lambda: 0):
        self.w = ProgressWriter(path, check, run_seed, target, None, every_s=PROGRESS_EVERY_S)
        self.done_fn = done_fn
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._loop, daemon=True)

    def _loop(self):
        while not self._stop.is_set():
            self.w.update(self.done_fn())
            self._stop.wait(5)

    def __enter__(self):
        self._t.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._t.join()
        self.w.close(self.done_fn())
        return False


def watched_window(lines: list[dict], started: float, ended: float, max_gap_s: float) -> tuple[bool, list[str]]:
    reasons = []
    if not lines:
        return False, ["no progress line"]
    times = sorted(float(x["time"]) for x in lines)
    if times[0] - started > max_gap_s:
        reasons.append(f"first line {times[0] - started:.0f} s after the start")
    for a, b in zip(times, times[1:]):
        if b - a > max_gap_s:
            reasons.append(f"gap of {b - a:.0f} s between lines")
    if ended - times[-1] > max_gap_s:
        reasons.append(f"last line {ended - times[-1]:.0f} s before the end")
    return not reasons, reasons


def env_summary(records: list[dict], log_path: Path | None = None) -> dict:
    thermal: dict[str, int] = {}
    for r in records:
        thermal[str(r.get("thermal_state"))] = thermal.get(str(r.get("thermal_state")), 0) + 1
    trim = lambda r: {k: r.get(k) for k in ("at", "thermal_state", "ac", "low_power_mode")}  # noqa: E731
    return {"snapshots": len(records), "all_on_ac": all(r.get("ac") for r in records) if records else None,
            "on_battery": any(not r.get("ac") for r in records), "thermal_states": thermal,
            "first": trim(records[0]) if records else None, "last": trim(records[-1]) if records else None,
            "log": str(log_path) if log_path else None}


# ------------------------------------------------------------------------------------------- merging
def _add_counts(dst: dict, src: dict) -> None:
    for k, v in (src or {}).items():
        dst[str(k)] = dst.get(str(k), 0) + v


def merge_batches(parts: list[dict]) -> dict:
    """Adds the batch shards' counts (engine/src/harness/teamgen.js batch); examples joined up to 10."""
    a: dict = {"teams": 0, "bySource": {}, "pairings": {}, "valid": 0, "invalid": 0, "invalidExamples": [],
               "regmcRejected": 0, "notSix": 0, "outsidePool": 0, "outsideList": 0, "outsideExamples": [],
               "rowMismatch": 0, "rowExamples": [], "poolMismatch": 0,
               "usage": {"mons": 0, "listed": 0, "notListed": 0, "examples": []},
               "unusual": {"mons": 0, "ok": 0, "bad": 0, "examples": []},
               "monsByPart": {}, "unusualByPart": {}, "archetype": {"used": 0, "exact": 0, "changed": 0,
                                                                    "examples": [], "indices": {}},
               "holders": {"random": {}, "archetype": {}}, "holdersOverOne": 0,
               "speciesByPart": {"random": {}, "archetype": {}}, "randomKeys": [], "randomSpecies": [],
               "spreadRows": {}, "exposure": {"species": {}, "moves": {}, "items": {}, "abilities": {}},
               "draws": {"teams": 0, "spreadRedraws": 0, "teamRedraws": 0, "reasons": {}},
               "itemClause": {"randomMons": 0, "replaced": 0, "archetypeReplaced": 0, "fallbacks": 0, "bad": 0,
                              "examples": [], "from": {}, "to": {}}}
    for p in parts:
        for k in ("teams", "valid", "invalid", "regmcRejected", "notSix", "outsidePool", "outsideList", "rowMismatch",
                  "poolMismatch", "holdersOverOne"):
            a[k] += p[k]
        for k in ("bySource", "pairings", "monsByPart", "unusualByPart"):
            _add_counts(a[k], p[k])
        for k in ("invalidExamples", "outsideExamples", "rowExamples"):
            a[k] += p[k][: max(0, 10 - len(a[k]))]
        for grp, keys in (("usage", ("mons", "listed", "notListed")), ("unusual", ("mons", "ok", "bad")),
                          ("archetype", ("used", "exact", "changed"))):
            for k in keys:
                a[grp][k] += p[grp][k]
            a[grp]["examples"] += p[grp]["examples"][: max(0, 10 - len(a[grp]["examples"]))]
        _add_counts(a["archetype"]["indices"], p["archetype"]["indices"])
        for part in ("random", "archetype"):
            _add_counts(a["holders"][part], p["holders"][part])
            _add_counts(a["speciesByPart"][part], p["speciesByPart"][part])
        a["randomKeys"] += p["randomKeys"]
        a["randomSpecies"] += p.get("randomSpecies", [])
        for row, s in p["spreadRows"].items():
            d = a["spreadRows"].setdefault(row, {"draws": 0, "topText": s["topText"], "topObserved": 0,
                                                 "topWeightShare": s["topWeightShare"]})
            d["draws"] += s["draws"]
            d["topObserved"] += s["topObserved"]
        for kind in a["exposure"]:
            _add_counts(a["exposure"][kind], p["exposure"][kind])
        for k in ("teams", "spreadRedraws", "teamRedraws"):
            a["draws"][k] += p["draws"][k]
        _add_counts(a["draws"]["reasons"], p["draws"]["reasons"])
        ic = p["itemClause"]
        for k in ("randomMons", "replaced", "archetypeReplaced", "fallbacks", "bad"):
            a["itemClause"][k] += ic[k]
        a["itemClause"]["examples"] += ic["examples"][: max(0, 10 - len(a["itemClause"]["examples"]))]
        _add_counts(a["itemClause"]["from"], ic["from"])
        _add_counts(a["itemClause"]["to"], ic["to"])
    for k in ("archetypesUsable", "usesArchetypes", "pool", "listSize", "fileTeams", "frozen"):
        a[k] = parts[0].get(k) if parts else None
    return a


def _shards(total: int, size: int) -> list[tuple[int, int]]:
    """[start, count) shards; every start is even so the game pairing (teams 2k, 2k+1) never straddles two shards."""
    size = max(2, size - size % 2)
    return [(s, min(size, total - s)) for s in range(0, total, size)]


# ---------------------------------------------------------------------------------------------- Phase 4
class Phase4(Phase4Checks):
    def __init__(self, out_dir: Path, run_seed: int, formal: bool):
        self.out = Path(out_dir)
        self.progress = self.out / "progress.jsonl"
        self.run_seed = int(run_seed)
        self.formal = formal
        self.n = dict(FORMAL if formal else DEV)
        self.processes = FROZEN["workers"] if formal else max(1, min(DEV_PROCESSES, int(
            os.environ.get("VESPASIAN_DEV_PROCESSES", DEV_PROCESSES))))
        self.cache: dict[str, object] = {}
        self.jobs: list[dict] = []
        self.seeds: dict[str, int] = {}
        self.taken = taken_seeds() if formal else set()
        self.lock = threading.Lock()

    # ---- seeds ------------------------------------------------------------------------------------------
    def seed_for(self, name: str) -> int:
        s = seedlib.derive(self.run_seed, name)
        if self.formal and s in self.taken:
            raise seedlib.SeedReused(f"seed {s} derived for {name!r} was already used in development or by a fast test")
        self.seeds[name] = s
        return s

    def count(self, cid: str, key: str, asked: int) -> int:
        """The count a check needs: the formal mark, or in a dev call the asked count."""
        return T[cid][key] if self.formal else asked

    # ---- Node jobs -------------------------------------------------------------------------------------
    def node_job(self, job: str, args: dict, *, name: str, check: str, target: int = 1) -> dict:
        argv = ["node", RUNNER, "--job", job]
        for k, v in args.items():
            argv += [f"--{k}", str(v)]
        argv += ["--progressPath", str(self.progress), "--check", check, "--runSeed", str(self.run_seed),
                 "--progressEveryS", str(PROGRESS_EVERY_S)]
        logf = self.out / "logs" / (re.sub(r"[^A-Za-z0-9_.-]+", "_", name) + ".log")
        logf.parent.mkdir(parents=True, exist_ok=True)
        started = time.time()
        p = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True)
        ended = time.time()
        logf.write_text(f"$ {' '.join(argv)}\n--- exit {p.returncode}\n--- stderr\n{p.stderr}\n--- stdout (tail)\n"
                        f"{(p.stdout or '')[-2000:]}\n")
        rec = {"name": name, "job": job, "seed": args.get("seed"), "progress_check": check, "started": started,
               "ended": ended, "seconds": round(ended - started, 2), "returncode": p.returncode,
               "log": str(logf.relative_to(ROOT)) if logf.is_relative_to(ROOT) else str(logf)}
        lines = [ln for ln in (p.stdout or "").splitlines() if ln.strip().startswith("{")]
        if p.returncode != 0 or not lines:
            rec["error"] = (p.stderr or "")[-2000:]
            with self.lock:
                self.jobs.append(rec)
            raise JobError(f"{' '.join(argv)} failed (exit {p.returncode}): {(p.stderr or '')[-1500:]}")
        result = json.loads(lines[-1])
        rec["frozen"] = result.get("frozen")
        with self.lock:
            self.jobs.append(rec)
        return result

    def parallel(self, calls: list[dict]) -> list[dict]:
        with concurrent.futures.ThreadPoolExecutor(max_workers=self.processes) as ex:
            futs = [ex.submit(lambda c=c: self.node_job(**c)) for c in calls]
            return [f.result() for f in futs]

    def shared(self, key: str, fn):
        if key not in self.cache:
            _log(f"  run {key} ...")
            t = time.monotonic()
            self.cache[key] = fn()
            _log(f"  run {key} done in {time.monotonic() - t:.0f} s")
        return self.cache[key]

    # ---- shared runs ------------------------------------------------------------------------------------
    def batch(self, name: str, total: int, pool: str | None, check: str) -> dict:
        seed = self.seed_for(name)
        calls = [dict(job="batch", args={"seed": seed, "start": a, "count": n, **({"pool": pool} if pool else {})},
                      name=f"{name}[{a}]", check=f"{check}[{a}]", target=n) for a, n in _shards(total, self.n["shard"])]
        return merge_batches(self.parallel(calls))

    def teams(self) -> dict:
        return self.shared("teams", lambda: self.batch("teams", self.n["teams"], None, "teams"))

    def format(self) -> dict:
        return self.shared("format", lambda: self.node_job("format", {}, name="format", check="format"))

    def unmodified(self) -> dict:
        def go():
            seed = self.seed_for("unmodified")
            total = self.n["unmodified"]
            calls = [dict(job="unmodified", args={"seed": seed, "start": a, "count": n}, name=f"unmodified[{a}]",
                          check=f"unmodified[{a}]", target=n) for a, n in _shards(total, self.n["shard"])]
            hist: dict = {}
            for r in self.parallel(calls):
                _add_counts(hist, r["holders"])
            return {"teams": total, "holders": hist}
        return self.shared("unmodified", go)

    def reduced(self, key: str) -> dict:
        return self.shared(f"reduced:{key}", lambda: self.batch(f"reduced:{key}", self.n["reduced"], key,
                                                                 f"reduced:{key}"))

    # ---- checks ----------------------------------------------------------------------------------------
    def c_4_0a(self):
        cfg = run_config()  # vespasian/config.py refuses any change to a frozen setting
        marks = dict(T["4.0a"])
        if not self.jobs:
            self.node_job("frozen", {}, name="4.0a:frozen", check="frozen")
        want = {"format_id": FROZEN["format_id"], "showdown_commit": FROZEN["showdown_commit"]}
        bad = [{"job": j["name"], "frozen": j.get("frozen")} for j in self.jobs if j.get("frozen") != want]
        settings_ok = all(marks[k] == cfg[k] for k in marks) and OPERATING_POINT["workers"] == FROZEN["workers"]
        procs_ok = self.processes == FROZEN["workers"] if self.formal else True
        return _res(settings_ok and not bad and procs_ok,
                    {"settings": {k: cfg[k] for k in marks}, "jobs_checked": len(self.jobs), "jobs_wrong": bad,
                     "processes": self.processes,
                     "note": None if self.formal else f"dev call: {self.processes} processes (Phase 3's formal run "
                                                      f"is on the machine); formal calls run on {FROZEN['workers']}"},
                    {"jobs": len(self.jobs)})

    def c_4_0b(self):
        used = {self.run_seed, *self.seeds.values()}
        if self.formal:
            overlap = sorted(used & taken_seeds())
            return _res(len(overlap) <= T["4.0b"]["max_overlap"],
                        {"run_seed": self.run_seed, "seeds": self.seeds, "overlap": overlap,
                         "registers": [str(p) for p in _registers()]}, {"seeds": len(used)})
        registered = set()
        for p in _registers():
            registered |= seedlib.SeedRegister(p).used_all()
        missing = sorted(used - registered)
        return _res(not missing, {"mode": "dev: every seed this call used is in the development registers",
                                  "run_seed": self.run_seed, "seeds": self.seeds, "not_registered": missing,
                                  "registers": [str(p) for p in _registers()]}, {"seeds": len(used)})

    def c_4_0c(self):
        lines = read_progress(self.progress)
        long_s, gap = T["4.0c"]["long_run_s"], T["4.0c"]["max_gap_s"]
        checked, bad = [], []
        for j in self.jobs:
            if j["seconds"] <= long_s:
                continue
            # Phase 3's narrowing harness (4.20, through gen_narrow.js) writes its shard seed as the run seed
            rs = j.get("progress_run_seed", self.run_seed)
            mine = [x for x in lines if x.get("check") == j["progress_check"] and x.get("run_seed") == rs
                    and j["started"] - 5 <= float(x.get("time", 0)) <= j["ended"] + 5]
            ok, reasons = watched_window(mine, j["started"], j["ended"], gap)
            checked.append({"job": j["name"], "seconds": j["seconds"], "lines": len(mine), "ok": ok})
            if not ok:
                bad.append({"job": j["name"], "reasons": reasons})
        return _res(not bad, {"long_jobs": checked, "failed": bad, "progress_file": str(self.progress),
                              "note": None if checked else "no job of this call ran longer than 300 s"},
                    {"long_jobs": len(checked)})

    def c_4_1a(self):
        r = self.teams()
        need = self.count("4.1a", "teams", self.n["teams"])
        frac = r["valid"] / r["teams"] if r["teams"] else 0.0
        return _res(r["teams"] >= need and frac >= T["4.1a"]["valid_fraction"] and r["notSix"] == 0,
                    {"teams": r["teams"], "valid": r["valid"], "invalid": r["invalid"], "valid_fraction": frac,
                     "examples": r["invalidExamples"], "regmc_would_reject": r["regmcRejected"],
                     "redraws": r["draws"]}, {"teams": r["teams"]})

    def c_4_1b(self):
        f = self.format()
        from_config = FROZEN["format_id"]
        same = f["generatorFormatId"] == f["validatorFormatId"] == f["engineFormatId"] == from_config
        ok = same == T["4.1b"]["same_format_id"] and f["fixtureAcceptedMD"] == T["4.1b"]["fixture_accepted"]
        return _res(ok, {"generator_format_id": f["generatorFormatId"], "validator_format_id": f["validatorFormatId"],
                         "engine_format_id": f["engineFormatId"], "frozen_format_id": from_config,
                         "fixture_item": f["fixtureItem"], "fixture_accepted_md": f["fixtureAcceptedMD"],
                         "fixture_problems_md": f["fixtureProblemsMD"],
                         "fixture_rejected_mc": f["fixtureRejectedMC"]})

    def _outside(self, cid):
        r = self.teams()
        need = self.count(cid, "teams", self.n["teams"])
        ok = r["teams"] >= need and r["outsidePool"] <= T[cid]["max_outside_pool"] and r["poolMismatch"] == 0
        return _res(ok, {"teams": r["teams"], "outside_pool": r["outsidePool"], "examples": r["outsideExamples"],
                         "generator_pool_label_mismatch": r["poolMismatch"]}, {"teams": r["teams"]})

    def c_4_2(self):
        return self._outside("4.2")

    def c_4_3a(self):
        return self._outside("4.3a")

    def c_4_3b(self):
        r = self.teams()
        u = r["usage"]
        frac = u["listed"] / u["mons"] if u["mons"] else 0.0
        return _res(u["mons"] > 0 and frac >= T["4.3b"]["listed_fraction"] and r["rowMismatch"] == 0,
                    {"usage_spreads": u["mons"], "listed": u["listed"], "not_listed": u["notListed"],
                     "listed_fraction": frac, "examples": u["examples"], "row_mismatch": r["rowMismatch"],
                     "row_examples": r["rowExamples"]}, {"mons": u["mons"]})

    def c_4_3c(self):
        r = self.teams()
        frac = r["valid"] / r["teams"] if r["teams"] else 0.0
        return _res(frac >= T["4.3c"]["valid_fraction"], {"teams": r["teams"], "valid": r["valid"],
                                                          "valid_fraction": frac}, {"teams": r["teams"]})

    def c_4_3d(self):
        r = self.teams()
        n = r["teams"]
        rs = r["bySource"].get("random", 0) / n
        ars = r["bySource"].get("archetype", 0) / n
        se = math.sqrt(0.7 * 0.3 / n)
        # the formal mark at the formal count; a development call (5,000 teams: one standard error is 0.65 points)
        # judges against at least 3.29 standard errors, so a correct split fails about 1 call in 1,000 by chance
        tol = T["4.3d"]["tolerance"] if self.formal else max(T["4.3d"]["tolerance"], DEV_4_3D_Z * se)
        ok = abs(rs - T["4.3d"]["random_share"]) <= tol + 1e-12 and abs(ars - T["4.3d"]["archetype_share"]) <= tol + 1e-12
        return _res(ok, {"teams": n, "random_share": rs, "archetype_share": ars, "standard_error": se,
                         "tolerance_used": tol, "pairings": r["pairings"]}, {"teams": n},
                    note=None if self.formal else f"dev count {n}: one standard error is {se:.2%}; development band "
                                                  f"+- {tol:.2%} (3.29 standard errors), the formal mark is +- 1 point")

    def c_4_3e(self):
        r = self.teams()
        raw = ARCHETYPE_FILE.read_bytes()
        line = (ARCHETYPE_FILE.with_name(ARCHETYPE_FILE.name + ".sha256")).read_text().split()[0]
        p = subprocess.run(["git", "show", f"HEAD:data/{ARCHETYPE_FILE.name}.sha256"], cwd=ROOT, capture_output=True,
                           text=True)
        committed = p.stdout.split()[0] if p.returncode == 0 and p.stdout.strip() else None
        actual = hashlib.sha256(raw).hexdigest()
        n_file = len(json.loads(raw)["teams"])
        a = r["archetype"]
        frac = a["exact"] / a["used"] if a["used"] else 0.0
        ok = (actual == line == committed and n_file == T["4.3e"]["teams_in_file"] and r["fileTeams"] == n_file
              and a["used"] > 0 and frac >= T["4.3e"]["exact_fraction"])
        return _res(ok, {"sha256": actual, "sha256_file": line, "sha256_committed": committed, "teams_in_file": n_file,
                         "archetype_teams_used": a["used"], "exact": a["exact"], "changed": a["changed"],
                         "exact_fraction": frac, "examples": a["examples"],
                         "distinct_archetypes_used": len(a["indices"])}, {"used": a["used"]})

    def c_4_3f(self):
        r = self.teams()
        f = self.format()
        eligible = list(f["pickList"])  # pool species with a random-doubles set
        counts = r["speciesByPart"]["random"]
        slots = sum(counts.get(s, 0) for s in eligible)
        equal = slots / len(eligible) if eligible else 0.0
        ratios = {s: (counts.get(s, 0) / equal if equal else 0.0) for s in eligible}
        lo, hi = min(ratios.values()), max(ratios.values())
        chi2 = sum((counts.get(s, 0) - equal) ** 2 / equal for s in eligible) if equal else None
        outside = sorted(((s, round(x, 3)) for s, x in ratios.items()
                          if x < T["4.3f"]["min_ratio"] or x > T["4.3f"]["max_ratio"]), key=lambda z: z[1])
        rows = r["spreadRows"]
        spread_info = sorted(({"row": k, "draws": v["draws"], "top": v["topText"],
                               "top_observed_share": v["topObserved"] / v["draws"] if v["draws"] else None,
                               "top_weight_share": v["topWeightShare"]} for k, v in rows.items()),
                             key=lambda z: -z["draws"])[:30]
        # Reg M-D's item clause (user decision 2026-12-16, "option C with the guard"): every replaced item must pass
        # the harness's own checks and archetype teams are never changed. Information: the replaced share, the
        # fallbacks (teams dropped because a repeated item had no usable replacement) and random-part draws per team.
        ic = r["itemClause"]
        random_teams = r["bySource"].get("random", 0)
        item_clause = {"rule": "option C with the guard (user decision 2026-12-16)",
                       "random_part_pokemon": ic["randomMons"], "replaced": ic["replaced"],
                       "replaced_share": ic["replaced"] / ic["randomMons"] if ic["randomMons"] else None,
                       "fallback_team_redraws": ic["fallbacks"],
                       "fallbacks_per_random_team": ic["fallbacks"] / random_teams if random_teams else None,
                       "bad_replacements": ic["bad"], "bad_examples": ic["examples"],
                       "archetype_replaced": ic["archetypeReplaced"],
                       "replaced_from_top10": sorted(ic["from"].items(), key=lambda z: -z[1])[:10],
                       "replaced_to_top10": sorted(ic["to"].items(), key=lambda z: -z[1])[:10]}
        ok = (bool(eligible) and lo >= T["4.3f"]["min_ratio"] and hi <= T["4.3f"]["max_ratio"]
              and ic["bad"] == 0 and ic["archetypeReplaced"] == 0)
        return _res(ok, {"eligible_species": len(eligible), "random_slots": slots, "equal_share": equal,
                         "item_clause": item_clause,
                         "min_ratio": lo, "max_ratio": hi, "outside_band": outside,
                         "lowest": sorted(ratios.items(), key=lambda z: z[1])[:10],
                         "highest": sorted(ratios.items(), key=lambda z: -z[1])[:10],
                         "chi_square": chi2, "chi_square_df": len(eligible) - 1,
                         "per_species": {"random": counts, "archetype": r["speciesByPart"]["archetype"]},
                         "spread_rows_top30": spread_info,
                         "team_redraws": r["draws"]}, {"random_slots": slots})

    def c_4_3g(self):
        u = self.unmodified()
        r = self.teams()
        hist = {int(k): v for k, v in u["holders"].items()}
        if set(hist) == {1}:
            rule, allowed = "exactly one Mega Stone holder per team", {1}
        elif max(hist) <= 1:
            rule, allowed = "at most one Mega Stone holder per team", {0, 1}
        else:
            rule, allowed = f"at most {max(hist)} Mega Stone holders per team", set(range(max(hist) + 1))
        rand = {int(k): v for k, v in r["holders"]["random"].items()}
        n_rand = sum(rand.values())
        obey = sum(v for k, v in rand.items() if k in allowed and k <= T["4.3g"]["max_holders"])
        frac = obey / n_rand if n_rand else 0.0
        need = self.count("4.3g", "unmodified_teams", self.n["unmodified"])
        ok = u["teams"] >= need and frac >= T["4.3g"]["obey_fraction"] and r["holdersOverOne"] == 0
        return _res(ok, {"unmodified_teams": u["teams"], "unmodified_holders": hist, "rule": rule,
                         "random_part_teams": n_rand, "random_part_holders": rand, "obey": obey, "obey_fraction": frac,
                         "random_teams_over_one": r["holdersOverOne"],
                         "archetype_part_holders": r["holders"]["archetype"]}, {"teams": n_rand})

    def c_4_3h(self):
        f = self.format()
        pool = json.loads(gzip.decompress(STATS_TABLE.read_bytes()))["pool"]
        reach = set(f["pickList"]) | set(f["archetypeEntries"])
        missing = [p for p in pool if p not in reach]
        note = ("STOP AND ASK: pool species that can appear in neither part: " + ", ".join(missing)) if missing else None
        return _res(len(missing) <= T["4.3h"]["max_unreachable"],
                    {"pool": len(pool), "with_random_doubles_set": len(f["pickList"]),
                     "in_an_archetype_team": len(set(f["archetypeEntries"])), "unreachable": missing}, note=note)

    def c_4_4a(self):
        r = self.teams()
        out, ok = {}, True
        for part in T["4.4a"]["parts"]:
            n = r["monsByPart"].get(part, 0)
            u = r["unusualByPart"].get(part, 0)
            share = u / n if n else 0.0
            good = n > 0 and abs(share - T["4.4a"]["share"]) <= T["4.4a"]["tolerance"] + 1e-12
            ok = ok and good
            out[part] = {"pokemon": n, "unusual": u, "share": share, "pass": good,
                         "standard_error": math.sqrt(0.09 / n) if n else None}
        return _res(ok, out, {p: out[p]["pokemon"] for p in out},
                    note=None if self.formal else "dev counts: the +- 1 point band is meant for the formal count")

    def c_4_4b(self):
        r = self.teams()
        u = r["unusual"]
        frac = u["ok"] / u["mons"] if u["mons"] else 0.0
        legal = r["valid"] == r["teams"]
        return _res(u["mons"] > 0 and frac >= T["4.4b"]["shape_fraction"] and legal,
                    {"unusual_spreads": u["mons"], "right_shape": u["ok"], "wrong_shape": u["bad"], "fraction": frac,
                     "examples": u["examples"], "all_teams_legal": legal}, {"unusual": u["mons"]})

    def c_4_5(self):
        r = self.teams()
        keys = r["randomKeys"]
        distinct = len(set(keys))
        frac = distinct / len(keys) if keys else 0.0
        need_teams = self.count("4.5", "teams", self.n["teams"])
        return _res(r["teams"] >= need_teams and frac >= T["4.5"]["min_distinct_fraction"],
                    {"random_part_teams": len(keys), "distinct": distinct, "distinct_fraction": frac,
                     "teammate_affinity": self.affinity(r)}, {"random_teams": len(keys)})

    def affinity(self, r: dict) -> dict:
        """Information only (4.5, C15a): average teammate affinity of the random part's teams against the same Pokémon
        regrouped at random into teams. Affinity of a pair (A, B) = B's teammate weight in A's stats row divided by
        that row's total teammate weight; a team's affinity is the mean over its 30 ordered pairs."""
        teams = r.get("randomSpecies") or []
        if not teams:
            return {"note": "no random-part species lists"}
        entries = json.loads(gzip.decompress(STATS_TABLE.read_bytes()))["entries"]
        norm = {}
        for row, e in entries.items():
            tm = e.get("teammates") or {}
            tot = sum(w for w in tm.values() if w > 0)
            norm[row] = {k: w / tot for k, w in tm.items()} if tot else {}

        def aff(team):
            xs = [norm.get(a, {}).get(b, 0.0) for a in team for b in team if a != b]
            return sum(xs) / len(xs) if xs else 0.0
        real = sum(aff(t) for t in teams) / len(teams)
        rng = _random.Random(self.run_seed)
        flat = [s for t in teams for s in t]
        rng.shuffle(flat)
        shuffled = [flat[i:i + 6] for i in range(0, len(flat) - 5, 6)]
        base = sum(aff(t) for t in shuffled) / len(shuffled)
        return {"generated": real, "regrouped_at_random": base, "ratio": real / base if base else None,
                "teams": len(teams), "note": "information only"}

    def c_4_6(self):
        seed = self.seed_for("repeat")
        n = self.count("4.6", "seeds", self.n["repeat"])
        a, b = self.parallel([dict(job="repeat", args={"seed": seed, "count": n}, name=f"repeat:{k}", check=f"repeat:{k}",
                                   target=n) for k in ("a", "b")])
        same_both = sum(1 for x, y in zip(a["hashes"], b["hashes"]) if x == y)
        same = min(a["same"], b["same"], same_both)
        return _res(same >= T["4.6"]["min_same"] if self.formal else same == n,
                    {"seeds": n, "same_in_process_a": a["same"], "same_in_process_b": b["same"],
                     "same_across_processes": same_both, "different": a["different"] + b["different"]}, {"seeds": n})

    def c_4_19(self):
        out, ok = {}, True
        top25 = json.loads(gzip.decompress(STATS_TABLE.read_bytes()))["pool"][:25]
        for key in REDUCED_LISTS:
            r = self.reduced(key)
            need = self.count("4.19", "teams", self.n["reduced"])
            uses = r["archetypesUsable"] >= T["4.19"]["min_archetype_teams"]
            good = (r["teams"] >= need and r["outsideList"] <= T["4.19"]["max_outside_list"]
                    and r["usesArchetypes"] == uses and (uses or r["bySource"].get("archetype", 0) == 0)
                    and r["valid"] == r["teams"])
            ok = ok and good
            out[key] = {"list": REDUCED_LISTS[key], "teams": r["teams"], "outside_list": r["outsideList"],
                        "archetype_teams_that_fit": r["archetypesUsable"], "uses_archetype_part": r["usesArchetypes"],
                        "by_source": r["bySource"], "valid": r["valid"], "pass": good}
        fit = out["top25"]["archetype_teams_that_fit"]
        out["top25_minus_3"] = {
            "list": "5.5's 22 trained species (top 25 minus the 3 held out for 5.9, picked by a fixed seed in Phase 5)",
            "archetype_teams_that_fit_at_most": fit,
            "uses_archetype_part": False if fit < T["4.19"]["min_archetype_teams"] else "decided when the 3 are picked",
            "why": "a team that fits the 22 also fits the top 25, so at most as many fit"}
        note = None
        if not out["top25"]["uses_archetype_part"]:
            note = (f"only {fit} archetype teams fit the top 25 (fewer than {T['4.19']['min_archetype_teams']}): the "
                    "reduced-pool runs (5.5, 6.8) use the random part for every team; the archetype part's first use "
                    "in training is the full-pool check 5.10")
        out["top25_species"] = top25
        return _res(ok, out, {k: out[k]["teams"] for k in REDUCED_LISTS}, note=note)

    def c_reg(self):
        from vespasian.verify import fast as fast_suite
        if self.formal:
            r = fast_suite.run(out_path=self.out / "fast.json")
        else:
            r = self._fast_dev(fast_suite)
        return _res(r["passed"], {"seconds": r["seconds"], "target_s": T["reg"]["fast_suite_target_s"],
                                  "within_target": r["seconds"] <= T["reg"]["fast_suite_target_s"],
                                  "suites": [{k: s.get(k) for k in ("name", "passed", "seconds", "summary")}
                                             for s in r["suites"]]})

    def _fast_dev(self, fast_suite) -> dict:
        """The fast suite as `verify fast` runs it, held to this call's process count (a dev call shares the machine
        with Phase 3's formal run): node --test --test-concurrency=N, cargo -j N --offline, pytest in one process."""
        from vespasian.calc.hygiene import build_env
        n = str(self.processes)
        t0 = time.monotonic()
        suites = []
        for name, cmd, argv in fast_suite.SUITES:
            if name == "node":
                argv = [argv[0], "--test", f"--test-concurrency={n}", *argv[2:]]
            elif name == "cargo":
                argv = [*argv, "-j", n, "--offline"]
            t = time.monotonic()
            env = None
            if name == "cargo":
                env = build_env(ROOT)
                # a worktree has no .cache/cargo of its own: the caller's CARGO_HOME / CARGO_TARGET_DIR win when set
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

    def not_built(self, cid: str):
        r = _res(False, {"not_built": f"built by {NOT_BUILT[cid]}"})
        r["not_built"] = NOT_BUILT[cid]
        return r

    def fn_for(self, cid: str):
        if cid in NOT_BUILT:
            return lambda: self.not_built(cid)
        return getattr(self, "c_" + cid.replace(".", "_"))


# ------------------------------------------------------------------------------------- verify.json helpers
def exit_check() -> tuple[dict, int]:
    status = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True)
    lines = status.stdout.splitlines() if status.returncode == 0 else None
    runs_absent = not RUNS_DIR.exists()
    ok = runs_absent and lines == []
    res = {"title": TITLES["exit"], "status": "pass" if ok else "fail",
           "measured": {"runs_phase_4_absent": runs_absent, "git_status_clean": lines == [],
                        "git_status": (lines or [])[:50]},
           "threshold": dict(T["exit"]), "at": _now(), "env": snapshot()}
    return res, 0 if ok else 1


def _blank(cid: str) -> dict:
    return _jsonable({"title": TITLES[cid], "status": "not_run", "not_built": NOT_BUILT.get(cid), "measured": None,
                      "threshold": dict(T[cid]), "counts": {}, "seeds": {}, "run_seed": None, "formal": None,
                      "env": None, "started": None, "finished": None, "seconds": None})


def _summary(checks: dict) -> dict:
    by = {s: [c for c, x in checks.items() if x["status"] == s] for s in ("pass", "fail", "error", "not_run")}
    not_built = [c for c, x in checks.items() if x.get("status") == "fail" and x.get("not_built")]
    stop = [f"{c}: {x['note']}" for c, x in checks.items() if str(x.get("note") or "").startswith("STOP AND ASK")]
    return {"pass": len(by["pass"]), "fail": len(by["fail"]), "error": len(by["error"]), "not_run": len(by["not_run"]),
            "failed": by["fail"], "errors": by["error"], "not_run_ids": by["not_run"], "not_built": not_built,
            "stop_and_ask": stop}


def _load(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        v = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return v if v.get("phase") == 4 else None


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


class Reviewer:
    """Every REVIEW_EVERY_S of a call: a short progress review (formal: into the report; dev: DIR/progress-reviews.md)."""

    def __init__(self, v: dict, out: Path, formal: bool, state: dict):
        self.v, self.out, self.formal, self.state = v, out, formal, state
        self.t0 = time.time()
        self.n = 0
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._loop, daemon=True)

    def _text(self) -> str:
        s = _summary(self.v["checks"])
        env = snapshot()
        running = self.state.get("running")
        return (f"\n### Review {self.n} ({_now()}, {'formal' if self.formal else 'development'} call, run seed "
                f"{self.v['run_seed']}, {(time.time() - self.t0) / 3600:.1f} hours in)\n\n"
                f"- Passed so far: {s['pass']}; failed: {', '.join(s['failed']) or 'none'}; errors: "
                f"{', '.join(s['errors']) or 'none'}; not run yet: {s['not_run']}.\n"
                f"- Running now: {running or 'nothing'}.\n"
                f"- Power: {'mains' if env.get('ac') else 'battery (logged only)'}; thermal state "
                f"{env.get('thermal_state')}.\n")

    def _loop(self):
        while not self._stop.wait(60):
            if time.time() - self.t0 >= (self.n + 1) * REVIEW_EVERY_S:
                self.n += 1
                try:
                    if self.formal:
                        t = REPORT.read_text()
                        if "## Progress reviews" not in t:
                            t = t.rstrip("\n") + "\n\n## Progress reviews\n"
                        REPORT.write_text(t.rstrip("\n") + "\n" + self._text())
                    else:
                        with (self.out / "progress-reviews.md").open("a") as f:
                            f.write(self._text())
                except OSError as e:
                    _log(f"progress review not written: {e}")

    def __enter__(self):
        self._t.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._t.join(timeout=5)
        return False


# ---------------------------------------------------------------------------------------------------- run
def run(only=None, out_dir=None, dev: bool = False, run_seed: int | None = None) -> tuple[dict, int]:
    ids = parse_only(only)
    formal = not dev
    todo = list(CHECK_IDS) if ids is None else ids
    if ids is None:
        todo.remove("exit")  # run with --exit-check after cleanup
        if dev:
            todo.remove("4.16")  # runs only after Phase 3 commits, started cool (and refused without the manifest)
    if (formal or "4.16" in todo) and not Path(MANIFEST).exists():
        raise Refused(f"calc/manifest.json does not exist ({MANIFEST}): Phase 3's formal suite has not passed and "
                      "committed yet. A formal Phase 4 call and any call running 4.16 wait for it")
    out = Path(out_dir) if out_dir else (RUNS_DIR if formal else DEV_DIR)
    out.mkdir(parents=True, exist_ok=True)
    path = out / "verify.json"
    if formal:
        att = load_attempts()
        done_for = [c for c in todo if attempts_used(att, c) >= MAX_ATTEMPTS]
        if done_for:
            raise Refused(f"attempts used up for {', '.join(done_for)} ({MAX_ATTEMPTS} real failures each) [A1]: stop "
                          "and ask (docs/verification/phase-4-QUESTION.md)")
        if run_seed is None:
            run_seed = seedlib.fresh_run_seed()
        check_seeds(run_seed, names=JOB_SEEDS)
    else:
        if run_seed is None:
            run_seed = seedlib.fresh_run_seed() % 2**31
        register_dev_seed(run_seed, f"verify phase-4 --dev ({','.join(ids) if ids else 'all'})",
                          derived={n: seedlib.derive(run_seed, n) for n in JOB_SEEDS})
    p4 = Phase4(out, run_seed, formal)
    prev = _load(path)
    v = {"phase": 4, "started": _now(), "finished": None, "formal": formal, "full_call": formal and ids is None,
         "run_seed": run_seed, "build_hash": build_hash(ROOT), "seeds": {}, "git": git_info(), "frozen": dict(FROZEN),
         "operating_point": dict(OPERATING_POINT), "processes": p4.processes,
         "counts": dict(FORMAL if formal else DEV),
         "command": " ".join(["python -m vespasian.verify", *sys.argv[1:]]), "env": {"start": snapshot()},
         "checks": {cid: _blank(cid) for cid in CHECK_IDS}, "jobs": [], "summary": None, "history": []}
    if prev:
        if ids is not None:
            for cid in CHECK_IDS:
                if cid in prev.get("checks", {}):
                    v["checks"][cid] = prev["checks"][cid]
        v["history"] = prev.get("history", []) + [{k: prev.get(k) for k in ("started", "finished", "run_seed", "formal",
                                                                             "full_call", "command", "build_hash")}]
    order = _order(todo)
    run_ids: list[str] = []
    state = {"running": None}

    def save():
        v["seeds"] = dict(p4.seeds)
        v["jobs"] = _jsonable(p4.jobs)
        v["summary"] = _summary(v["checks"])
        v["summary"]["this_call"] = {"ran": run_ids,
                                     "passed": [c for c in run_ids if v["checks"][c]["status"] == "pass"]}
        _write(v, path)

    _log(f"{'FORMAL' if formal else 'development'} call, run seed {run_seed}, {p4.processes} processes, "
         f"{len(order)} checks -> {path}")
    save()
    with Heartbeat(p4.progress, "verify phase-4", run_seed, len(order), done_fn=lambda: len(run_ids)), \
            Reviewer(v, out, formal, state):
        for cid in order:
            state["running"] = cid
            rec = _blank(cid)
            # the calculator's source hash as the call started (its add-on refuses to load on another source tree)
            rec.update(started=_now(), formal=formal, run_seed=run_seed, build_hash=v["build_hash"])
            _log(f"{cid} {TITLES[cid]}")
            t0 = time.monotonic()
            log = out / "env" / f"{cid}.jsonl"
            log.parent.mkdir(parents=True, exist_ok=True)
            log.unlink(missing_ok=True)
            before = set(p4.seeds)
            env = EnvLogger(log, every_s=ENV_EVERY_S)
            try:
                with env:
                    r = p4.fn_for(cid)()
                rec.update(status="pass" if r["ok"] else "fail", measured=_jsonable(r["measured"]),
                           counts=_jsonable(r["counts"]), not_built=r.get("not_built"))
                if r.get("note"):
                    rec["note"] = r["note"]
                    _log(f"  {cid}: {r['note']}")
            except Exception as e:  # recorded as an error; the other checks still run
                rec.update(status="error", error=f"{type(e).__name__}: {e}", traceback=traceback.format_exc()[-4000:])
            rec["seeds"] = {"run_seed": run_seed, **{k: p4.seeds[k] for k in p4.seeds if k not in before}}
            rec["env"] = {"check": env_summary(env.records, log)}
            rec["finished"] = _now()
            rec["seconds"] = round(time.monotonic() - t0, 2)
            if rec.get("not_built"):
                rec["formal"] = False
            v["checks"][cid] = rec
            run_ids.append(cid)
            if formal and not rec.get("not_built"):
                record_attempt(cid, rec)
            flag = " [NOT BUILT YET]" if rec.get("not_built") else ""
            _log(f"{cid}: {rec['status'].upper()}{flag} ({rec['seconds']} s)" +
                 (f" [{rec['error']}]" if rec.get("error") else ""))
            save()
        state["running"] = None
    v["finished"] = _now()
    v["env"]["end"] = snapshot()
    save()
    code = 0 if run_ids and all(v["checks"][c]["status"] == "pass" for c in run_ids) else 1
    return v, code
