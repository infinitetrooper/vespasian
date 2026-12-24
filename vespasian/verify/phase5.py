"""`verify phase-5`: every Phase 5 check, written to one machine-readable file (docs/verification/phase-5.md, "Every
check" and "Verify entry point").

    run(only=None, out_dir=None, dev=False, run_seed=None, soak_dir=None) -> (verify, exit_code)
        every check that is not part of a proof run (VERIFY_IDS). FORMAL (dev=False): the formal counts
        (thresholds5.py), a fresh run seed -> runs/phase-5/verify.json. DEV: development counts, a registered
        development seed -> runs/phase-5/dev/verify.json (marked "formal": false, never an attempt). `only`: just
        those ids, merged into DIR/verify.json.
        Refused (Refused, exit 2, nothing run):
          - a formal call without calc/manifest.json (Phase 3 writes it only after its formal suite passed);
          - a formal seed already used in development (Phase 5's register, Phase 4's, VESPASIAN_DEV_SEED_REGISTER's) or
            by a fast test (5.0b);
          - a formal check whose 3 attempts are used up [A1] (stop and ask);
          - any call running 5.4 (a 10-minute training run) while a runs/QUIET-* file exists or another bench is
            running (require_quiet). A development call with no --only leaves 5.3 and 5.4 out.
        5.3a-c are judged from the soak's hour 2 (user decision 2026-12-21, "yes, judge 5.3 from the soak and move
        5.4"): `soak_dir` (--soak DIR), default runs/phase-9/soak (with --dev runs/phase-9/dev/soak); no run of their
        own, no quiet-machine wait (throughput5.judge_5_3_from_soak).
    attempt(k, config=None, out_dir=None, seed=None, dev=False) -> (result, exit_code)    phase-5-attempt K (5.5-5.9)
    fullpool(k, config=None, out_dir=None, seed=None, dev=False) -> (result, exit_code)   phase-5-fullpool K (5.10, 5.11)
        Refused (AttemptRefused, exit 2, nothing written): K outside 1-3; a configuration key off the Phase 5 menu
        (snapshot_share is fixed at 0.2 [A10]); a model size outside 4.5-5.5M; attempt K-1 missing, passed, a
        development run behind a formal one, or showing the c9 trigger (stop and ask); for the full-pool check:
        5.5 has not passed, or attempt 1 does not use exactly 5.5's passing settings (5.10b), or a later attempt
        changes settings without 5.5 passing again with them.
    check_seeds(run_seed, names)   register_dev_seed(run_seed, purpose)   fixed_test_seeds()   require_quiet()
    exit_check() -> (result, exit_code)   `exit`: runs/phase-5/ is gone and `git status` is clean

Progress: the call writes a progress line (time, check, run_seed, done, target, ...) to DIR/progress.jsonl at least
every 60 s; 5.0c reads them back. Power and heat: every check runs inside an EnvLogger (every 30 s).
"""
from __future__ import annotations

import glob
import json
import math
import os
import random as _random
import secrets
import subprocess
import sys
import threading
import time
import traceback
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from vespasian.calc import seeds as seedlib
from vespasian.calc.progress import ProgressWriter
from vespasian.calc.progress import read as read_progress
from vespasian.config import FROZEN, OPERATING_POINT
from vespasian.envlog import EnvLogger, snapshot
from vespasian.verify.thresholds5 import THRESHOLDS

T = THRESHOLDS
ROOT = Path(__file__).resolve().parents[2]
from vespasian.selfplay import kfix as _kfix  # noqa: E402

RUNS_DIR = ROOT / "runs" / "phase-5"
DEV_DIR = RUNS_DIR / "dev"
DEV_REGISTER = RUNS_DIR / "seeds-dev.jsonl"
PHASE4_REGISTER = ROOT / "runs" / "phase-4" / "seeds-dev.jsonl"
DEV_REGISTERS = (DEV_REGISTER, PHASE4_REGISTER)
ATTEMPTS = RUNS_DIR / "attempts.json"
MANIFEST = ROOT / "calc" / "manifest.json"
QUIET_GLOB = str(ROOT / "runs" / "QUIET-*")
QUESTION = ROOT / "docs" / "verification" / "phase-5-QUESTION.md"
K_RECORD = _kfix.K_PATH          # runs/phase-5/k.json (Phase 6's gates read K from the same path)
ENV_EVERY_S = 30
PROGRESS_EVERY_S = T["5.0c"]["progress_every_s"]
MAX_ATTEMPTS = 3
# 5.5 has no attempt cap (user decision 2026-12-22: "there's no limit on 3 attempts"; each attempt changes the settings,
# so 5.5 runs attempts until one passes). The full-pool check (5.10) and every other check keep MAX_ATTEMPTS.
MAX_ATTEMPTS_5_5 = None
DEV_PROCESSES = max(1, min(2, int(os.environ.get("VESPASIAN_DEV_PROCESSES", "2"))))  # 2 while Phase 3's formal run
#                                                                   is on the machine; the variable may lower it
CHECKS = (
    ("5.0a", "Frozen settings asserted in every run (format, Showdown commit, 8 workers, TCP loopback, full load, "
             "2 PPO passes, calculator caching off)"),
    ("5.0b", "Fresh seeds: none in Phase 5's or Phase 4's development register or among the fast tests' seeds"),
    ("5.0c", "Progress lines at least every 60 s (no gap over 5 min); the learner's 30-minute health stop"),
    ("5.1a", "Parameter count 4.5-5.5M (description table a buffer, not counted)"),
    ("5.1b", "Outputs policy and value plus the opponent prediction; one value in 0-1 per position"),
    ("5.1c", "Compact input: 12 Pokémon tokens + field token + 1-8 fact tokens"),
    ("5.1d", "Option scores: pair = slot-a + slot-b + small interaction (1e-5); preview scores 90 options"),
    ("5.1e", "Description vectors (1,024) squeezed by a learned layer inside the model"),
    ("5.1f", "Masking exact: illegal probability 0, legal sum 1 (1e-6)"),
    ("5.1g", "Slot and move order shuffled: every probability unchanged (1e-4)"),
    ("5.1h", "Forward and backward finite; prediction head separable"),
    ("5.1i", "Legal index rule on real Rust frames: legal choice i is option row i"),
    ("5.2a", "A position's output alone equals its output in a batch of 512"),
    ("5.2b", "No reply to the wrong game: requests through the real bridge, 0 wrong/crossed/duplicated/lost"),
    ("5.3a", "The soak's hour 2 with the learner running: decisions per second of training time >= 214 (>= 30 min)"),
    ("5.3b", "The soak's hour 2: memory < 12 GB at every sample and flat (< 5% over the last 20 minutes)"),
    ("5.3c", "The soak used 8 workers, TCP loopback, full load and 2 PPO passes"),
    ("5.4", "10-minute training run with rules closed: finite losses, an update, unchanged shapes"),
    ("5.5a", "Reduced pool, <= 12 h: final 1,000 games vs random (trimmed) >= 95%"),
    ("5.5b", "The same final model vs max-damage, 1,000 games >= 65%"),
    ("5.5c", "Mix 80/20: 0.2 configured and the measured snapshot share within 2 points"),
    ("5.5d", "Top-choice win rates vs both yardsticks (information only)"),
    ("5.6", "Final vs quarter-way snapshot >= 55% over 1,000 games"),
    ("5.7a", "Calibration gap <= 0.08 (20,000 held-out positions, 10 bins)"),
    ("5.7b", "No NaN or infinite value in the run"),
    ("5.7c", "Policy randomness > 0.1 nats"),
    ("5.7d", "Seat balance 50% +/- 4%"),
    ("5.8a", "Label test on the full model: the stored label is the opponent's actual choice (1,000 decisions)"),
    ("5.8b", "Prediction accuracy at every evaluation beside the most-common baseline (information only)"),
    ("5.9a", "The 3 held-out species appear 0 times in training games"),
    ("5.9b", "Held-out teams, names shown and hidden, 1,000 games per yardstick (information only)"),
    ("5.10a", "Full pool, 1 h from random weights: 1,000 games vs random (trimmed) >= 70%"),
    ("5.10b", "The full-pool settings passed 5.5 too"),
    ("5.11", "K = updates in the final hour of 5.10 x 2, rounded halves up, recorded"),
    ("5.12a", "Exactly one forward pass per multi-option decision; action drawable from that pass"),
    ("5.12b", "Engine steps per game equal the steps of the same choices replayed"),
    ("5.12c", "0 battle copies in play; 0 simulator damage calls by the calculator"),
    ("5.12d", "No search module in our code (planted control found)"),
    ("5.13", "Opponent-prediction arrays from Rust frames equal the answer key"),
    ("5.14", "Learner speed-up identity proof (fast vs reference trainer)"),
    ("c9", "Failed attempt: prediction share of the shared-layer gradient <= 50% (else stop and ask)"),
    ("curves", "Learning curves beside Phase 2's (information only)"),
    ("reg", "The fast suite passes in about 5 minutes"),
    ("exit", "runs/phase-5/ removed and git status clean"),
)
CHECK_IDS = tuple(c for c, _ in CHECKS)
TITLES = dict(CHECKS)
ATTEMPT_IDS = ("5.5a", "5.5b", "5.5c", "5.5d", "5.6", "5.7a", "5.7b", "5.7c", "5.7d", "5.8a", "5.8b", "5.9a", "5.9b",
               "c9", "curves")
FULLPOOL_IDS = ("5.10a", "5.10b", "5.11")
VERIFY_IDS = tuple(c for c in CHECK_IDS if c not in ATTEMPT_IDS and c not in FULLPOOL_IDS)
TIMED = ("5.4",)                          # runs its own training run; waits for a quiet machine (require_quiet)
SOAK_JUDGED = ("5.3a", "5.3b", "5.3c")    # read from the soak's hour 2 (user decision 2026-12-21)
SOAK_DIR = ROOT / "runs" / "phase-9" / "soak"
DEV_SOAK_DIR = ROOT / "runs" / "phase-9" / "dev" / "soak"
LAST = ("5.0a", "5.0b", "5.0c", "reg", "exit")

FORMAL = {"positions": T["5.1g"]["positions"], "legal_decisions": T["5.1i"]["decisions"],
          "batch": T["5.2a"]["batch"], "routing": T["5.2b"]["requests"], "onepass": T["5.12a"]["decisions_per_kind"],
          "steps_games": T["5.12b"]["games"], "opp_decisions": T["5.13"]["decisions"],
          "opp_pairs": T["5.13"]["min_pairs"], "s3_s": T["5.3a"]["duration_s"], "s4_s": T["5.4"]["duration_s"],
          "ppo_updates": T["5.14"]["fp32_updates"], "ppo_positions": T["5.14"]["positions"],
          "ppo_batch": T["5.14"]["fp32_batch"],
          "ppo_half_updates": T["5.14"]["half_updates"], "ppo_half_batch": T["5.14"]["half_batch"],
          "ppo_threads": 2, "workers": FROZEN["workers"]}
DEV = {"positions": 96, "legal_decisions": 600, "batch": 64, "routing": 3_000, "onepass": 60, "steps_games": 4,
       "opp_decisions": 400, "opp_pairs": 60, "s3_s": 180, "s4_s": 120, "ppo_updates": 3, "ppo_positions": 96,
       "ppo_batch": 256, "ppo_half_updates": 2, "ppo_half_batch": 128, "ppo_threads": DEV_PROCESSES,
       "workers": DEV_PROCESSES}
# Fast tests that start 8 (or 4) game workers: left out of a development call's reg (at most 2 processes while the
# machine is shared); the formal reg runs them (decisions.md "Phase 5 tests not run here (2-process limit)").
DEV_DESELECT = ("tests/phase1/test_bridge.py", "tests/phase1/test_throughput.py", "tests/phase2/test_bridge_match.py",
                "tests/phase2/test_runner.py", "tests/phase2/test_positions.py",
                "tests/phase2/test_defect_run1.py::test_a_run_whose_updates_are_all_skipped_stops_itself_and_says_why")
SEED_NAMES = ("model", "positions", "5.1g-shuffle", "5.1i", "5.2b", "5.3", "5.4", "5.12a", "5.12b", "5.12c", "5.13",
              "5.14:False", "5.14:True")   # every name Phase5.seed derives from the run seed

_SEED_PATTERNS = (r"\bseed\w*\s*[:=]\s*(\d+)", r"--seed['\",\s]+(\d+)", r"\bseed\w*',\s*(\d+)", r"Seed\((\d+)\)",
                  r"seeds?\s*:\s*\[([\d,\s]+)\]", r"seed\(\s*(\d+)\s*\)", r"\bSEED\w*\s*=\s*(\d+)")


class Refused(RuntimeError):
    """The command refuses to start (exit 2): no Phase 3 manifest, seed reuse, attempts used up, a busy machine."""


class AttemptRefused(Refused):
    """phase-5-attempt / phase-5-fullpool refuses to start (exit 2, nothing written)."""


class UnknownCheck(ValueError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _log(msg: str) -> None:
    print(f"[verify phase-5 {datetime.now().strftime('%H:%M:%S')}] {msg}", file=sys.stderr, flush=True)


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
    """Every fixed seed the fast tests use, read from their sources (5.0b): tests/**/*.py, engine/test/**/*.js,
    showdown-live/tests/ and engine/src/harness/*.js (Phase 4's patterns, plus SEED_<NAME> = N constants)."""
    import re
    files = [*ROOT.glob("tests/**/*.py"), *ROOT.glob("engine/test/**/*.js"), *ROOT.glob("engine/src/harness/*.js"),
             *ROOT.glob("showdown-live/tests/*.py"), *ROOT.glob("showdown-live/tests/*.js")]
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
    """5.0b: refuses (Refused) a run seed, or a seed derived from it for any of `names`, that is in a development
    register (Phase 5's, Phase 4's, VESPASIAN_DEV_SEED_REGISTER's) or among the fast tests' fixed seeds."""
    taken = taken_seeds()
    if int(run_seed) in taken:
        raise Refused(f"5.0b: run seed {run_seed} was already used in development or by a fast test")
    for name in names:
        s = seedlib.derive(run_seed, name)
        if s in taken:
            raise Refused(f"5.0b: seed {s} derived for {name!r} from run seed {run_seed} was already used")


def register_dev_seed(run_seed: int, purpose: str, derived: dict | None = None) -> None:
    """Appends {run_seed, purpose, time} to Phase 5's register and to VESPASIAN_DEV_SEED_REGISTER when it is set."""
    paths = [Path(DEV_REGISTER)]
    ext = os.environ.get("VESPASIAN_DEV_SEED_REGISTER")
    if ext and Path(ext).resolve() != Path(DEV_REGISTER).resolve():
        paths.append(Path(ext))
    for p in paths:
        seedlib.SeedRegister(p).add(int(run_seed), purpose, derived=derived)


# ------------------------------------------------------------------------------------------------- quiet machine
def busy_benches() -> list[str]:
    """Processes running a speed check (another bench), not counting this process or its parents' shells."""
    p = subprocess.run(["pgrep", "-fl", "throughput|vespasian.bench"], capture_output=True, text=True)
    me = {os.getpid(), os.getppid()}
    out = []
    for line in p.stdout.splitlines():
        parts = line.split(None, 1)
        if not parts or not parts[0].isdigit() or int(parts[0]) in me:
            continue
        rest = parts[1] if len(parts) > 1 else ""
        if rest.startswith(("/bin/zsh -c", "/bin/bash -c", "zsh -c", "bash -c", "pgrep")):
            continue  # another program's shell command line that merely mentions the words
        out.append(line[:200])
    return out


def require_quiet() -> None:
    """Timed checks (5.3, 5.4) run only on a quiet machine: no runs/QUIET-* file and no other bench running."""
    files = sorted(glob.glob(QUIET_GLOB))
    if files:
        raise Refused(f"the machine is not quiet: {', '.join(Path(f).name for f in files)} exists (another timed "
                      f"check is running); 5.3 and 5.4 wait for a quiet machine")
    b = busy_benches()
    if b:
        raise Refused(f"the machine is not quiet: another bench is running ({b[0]}); 5.3 and 5.4 wait")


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
         "finished": rec.get("finished"), "classification": None, "reviewer": None})
    att["updated"] = _now()
    att["used"] = {c: attempts_used(att, c) for c in att["checks"]}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(att, indent=1))
    tmp.replace(path)


# ---------------------------------------------------------------------------------------------- progress
class Heartbeat:
    """The call's own progress lines (5.0c): at least every 60 s while it runs."""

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


def env_summary(records: list[dict]) -> dict:
    thermal = Counter(r.get("thermal_state") for r in records)
    return {"records": len(records), "thermal": dict(thermal), "on_battery": any(not r.get("ac") for r in records)}


# ------------------------------------------------------------------------------------------------- positions
def sample_rows(n: int, seed: int, rules: str = "open", multi_only: bool = True) -> list[dict]:
    """Real positions with their Rust wire blocks: engine/tools/positions4.js sample (Phase 4) through the Rust encoder
    (vespasian.rsenc.client.filter_rows), until n positions (more than one legal option when multi_only)."""
    import base64

    from vespasian.rsenc import client

    out: list[dict] = []
    k = 0
    while len(out) < n:
        games = max(2, math.ceil((n - len(out)) / 60))
        p = subprocess.run(["node", "engine/tools/positions4.js", "sample", "--games", str(games), "--seed",
                            str(seedlib.derive(seed, f"sample:{k}")), "--rules", rules], cwd=ROOT,
                           capture_output=True, text=True, timeout=3600)
        if p.returncode != 0:
            raise RuntimeError(f"positions4.js sample failed: {p.stderr[-2000:]}")
        lines = [json.loads(x) for x in p.stdout.splitlines() if x.strip()]
        for r in client.filter_rows(lines):
            if "rs" not in r:
                raise RuntimeError(f"the Rust encoder refused a sampled position: {r.get('rs_error')}")
            n_opt = len(r["opts"])
            if multi_only and n_opt <= 1:
                continue
            out.append({"obs4": r["obs4"], "opts": r["opts"], "block": base64.b64decode(r["rs"]), "n": n_opt})
        k += 1
    return out[:n]


def decoded(rows: list[dict]) -> list:
    from vespasian.rsenc import wire

    out = []
    for r in rows:
        a = wire.decode(r["block"])
        a.n = r["n"]
        a.kind = "preview" if r["obs4"].get("preview") else "turn"
        out.append(a)
    return out


# --------------------------------------------------------------------------------------------- the checks
class Phase5:
    """One verify call's check functions (c_<id>) and shared state."""

    def __init__(self, out: Path, run_seed: int, formal: bool, soak_dir=None):
        self.out = Path(out)
        self.soak_dir = Path(soak_dir) if soak_dir else (SOAK_DIR if formal else DEV_SOAK_DIR)
        self.run_seed = int(run_seed)
        self.formal = formal
        self.n = dict(FORMAL if formal else DEV)
        self.seeds: dict[str, int] = {}
        self.progress = self.out / "progress.jsonl"
        self.lock = threading.Lock()
        self._cache: dict = {}
        self.started = time.time()

    def seed(self, name: str) -> int:
        s = seedlib.derive(self.run_seed, name)
        self.seeds[name] = s
        return s

    def shared(self, key, fn):
        if key not in self._cache:
            self._cache[key] = fn()
        return self._cache[key]

    def fn_for(self, cid: str):
        return getattr(self, "c_" + cid.replace(".", "_"))

    # ---- model and positions
    def model(self):
        def fn():
            from vespasian.model5.net import make_model5
            return make_model5(seed=self.seed("model")).eval()
        return self.shared("model", fn)

    def rows(self):
        return self.shared("rows", lambda: sample_rows(self.n["positions"], self.seed("positions")))

    def batch(self):
        def fn():
            from vespasian.model5.batch import collate5
            return collate5(decoded(self.rows()))
        return self.shared("batch", fn)

    # ---- 5.0
    def c_5_0a(self):
        from vespasian.selfplay.run5 import assert_frozen5
        s = assert_frozen5()
        want = T["5.0a"]
        got = {"format_id": s.get("format_id"), "showdown_commit": s.get("showdown_commit"),
               "workers": s.get("workers"), "transport": s.get("transport"),
               "operating_point": s.get("operating_point"), "ppo_passes": s.get("ppo_passes"),
               "caching": s.get("caching")}
        diff = {k: (got[k], want[k]) for k in want if got[k] != want[k]}
        return _res(not diff, {"settings": got, "differences": diff})

    def c_5_0b(self):
        if not self.formal:
            return _res(True, {"run_seed": self.run_seed, "formal": False,
                               "note": "development call: its seeds are registered, never formal"})
        taken = taken_seeds()
        used = {self.run_seed, *self.seeds.values()}
        clash = sorted(used & taken)
        return _res(not clash, {"run_seed": self.run_seed, "derived": dict(self.seeds), "clashes": clash,
                                "registers": [str(p) for p in _registers()]})

    def c_5_0c(self):
        from vespasian.selfplay.learner import HEALTH_SKIP_S
        lines = read_progress(self.progress)
        ended = time.time()
        long_call = ended - self.started > T["5.0c"]["long_run_s"]
        ok_lines, why = watched_window(lines, self.started, ended, T["5.0c"]["max_gap_s"])
        ok = (ok_lines or not long_call) and HEALTH_SKIP_S == T["5.0c"]["health_skip_s"]
        return _res(ok, {"progress_lines": len(lines), "call_s": round(ended - self.started, 1),
                         "long_call": long_call, "problems": why, "health_skip_s": HEALTH_SKIP_S})

    # ---- 5.1 (part A's model)
    def c_5_1a(self):
        m = self.model()
        n = int(m.param_count())
        bufs = {k: tuple(v.shape) for k, v in m.named_buffers() if "desc" in k}
        in_params = any("desc_table" in k for k, _ in m.named_parameters())
        th = T["5.1a"]
        return _res(th["min_params"] <= n <= th["max_params"] and not in_params,
                    {"params": n, "desc_buffers": bufs, "desc_table_is_parameter": in_params})

    def c_5_1b(self):
        import torch
        m, b = self.model(), self.batch()
        with torch.no_grad():
            out = m(b, predict=False)
        B, N = b["opt_mask"].shape
        v = out.value
        names = sorted(k for k in dir(out) if not k.startswith("_") and isinstance(getattr(out, k, None),
                                                                                      torch.Tensor))
        per_option_value = [k for k in names if "value" in k and k != "value"]
        ok = (out.policy is out.logits and tuple(out.logits.shape) == (B, N) and tuple(v.shape) == (B,)
              and bool(((v >= 0) & (v <= 1)).all()) and hasattr(out, "pred_logits") and not per_option_value)
        return _res(ok, {"positions": B, "outputs": names, "value_min": float(v.min()), "value_max": float(v.max()),
                         "per_option_value_outputs": per_option_value}, {"positions": B})

    def c_5_1c(self):
        import torch
        m, b = self.model(), self.batch()
        lay = m.token_layout()
        seen = []
        h = m.blocks[0].register_forward_pre_hook(lambda mod, args: seen.append(tuple(args[0].shape)))
        try:
            with torch.no_grad():
                m(b, predict=False)
        finally:
            h.remove()
        th = T["5.1c"]
        ok = (lay["mons"] == th["mon_tokens"] and lay["field"] == th["field_tokens"]
              and th["min_fact_tokens"] <= lay["facts"] <= th["max_fact_tokens"] and bool(seen)
              and seen[0][1] == 13 + lay["facts"])
        return _res(ok, {"layout": lay, "first_block_input": seen[:1]}, {"positions": len(b)})

    def c_5_1d(self):
        import torch
        m, b = self.model(), self.batch()
        with torch.no_grad():
            s1, s2, inter = m.pair_parts(b)
            logits = m(b, predict=False).logits
        mask = b["opt_mask"]
        err = float(((s1 + s2 + inter)[mask] - logits[mask]).abs().max())
        slot_bad = 0
        for i in torch.nonzero(~b["preview"]).flatten().tolist():
            n = int(b["n"][i])
            for col, s in ((0, s1), (1, s2)):
                j = b["joint"][i, :n, col]
                for k in j.unique().tolist():
                    rows = j == k
                    if float(s[i, :n][rows].max() - s[i, :n][rows].min()) != 0.0:
                        slot_bad += 1
        prev = torch.nonzero(b["preview"]).flatten().tolist()
        prev_n = sorted({int(b["n"][i]) for i in prev})
        ok = err <= T["5.1d"]["pair_tolerance"] and slot_bad == 0 and prev_n in ([], [T["5.1d"]["preview_options"]])
        return _res(ok, {"max_pair_error": err, "slot_dependence_violations": slot_bad,
                         "preview_positions": len(prev), "preview_option_counts": prev_n,
                         "interaction_mean_abs": float(inter[mask].abs().mean())}, {"positions": len(b)})

    def c_5_1e(self):
        m = self.model()
        tbl = m.desc_table
        sq = m.desc_squeeze
        is_param = any(p is tbl for p in m.parameters())
        ok = (tbl.shape[1] == T["5.1e"]["desc_dim"] and not is_param and getattr(sq, "in_features", None)
              == T["5.1e"]["desc_dim"])
        return _res(ok, {"desc_table_shape": list(tbl.shape), "desc_table_is_parameter": is_param,
                         "squeeze_in_features": getattr(sq, "in_features", None),
                         "squeeze_out_features": getattr(sq, "out_features", None)})

    def c_5_1f(self):
        import torch

        from vespasian.model.sampling import full_probs
        m, b = self.model(), self.batch()
        with torch.no_grad():
            logits = m(b, predict=False).logits
        mask = b["opt_mask"]
        p = full_probs(logits)
        illegal_max = float(p[~mask].max()) if bool((~mask).any()) else 0.0
        sum_err = float((p.sum(-1) - 1).abs().max())
        ok = illegal_max == T["5.1f"]["illegal_probability"] and sum_err <= T["5.1f"]["sum_tolerance"]
        return _res(ok, {"illegal_max_probability": illegal_max, "max_sum_error": sum_err}, {"positions": len(b)})

    def c_5_1g(self):
        import numpy as np
        import torch

        from vespasian.encoder import Encoder4, shuffle_position
        from vespasian.model.sampling import full_probs
        from vespasian.model5.batch import collate5
        m = self.model()
        enc = Encoder4()
        base = self.seed("5.1g-shuffle")
        a, b = [], []
        for i, r in enumerate(self.rows()):
            p = enc.encode(r["obs4"], r["opts"])
            p.n = r["n"]
            o, opts = shuffle_position(r["obs4"], r["opts"], base + i)
            q = enc.encode(o, opts)
            q.n = len(opts)
            a.append(p)
            b.append(q)
        worst = 0.0
        for k in range(0, len(a), 256):
            with torch.no_grad():
                pa = full_probs(m(collate5(a[k:k + 256]), predict=False).logits)
                pb = full_probs(m(collate5(b[k:k + 256]), predict=False).logits)
            worst = max(worst, float((pa - pb).abs().max()))
        moved = sum(not np.array_equal(x["mon_cat"], y["mon_cat"]) for x, y in zip(a, b))
        ok = worst <= T["5.1g"]["tolerance"] and len(a) >= self.n["positions"] and moved > len(a) // 2
        return _res(ok, {"max_probability_change": worst, "positions": len(a), "moved": moved}, {"positions": len(a)})

    def c_5_1h(self):
        import copy

        import torch
        m0, b = self.model(), self.batch()
        m = copy.deepcopy(m0).train()
        from vespasian.model5.batch import Batch5
        tb = Batch5({k: v.clone() for k, v in b.items()})
        tb["o_sopt_cat"] = b["sopt_cat"].clone()
        for c in (1, 4, 6):
            col = tb["o_sopt_cat"][..., c]
            tb["o_sopt_cat"][..., c] = torch.where(col > 0, (col - 1 + 6) % 12 + 1, col)
        tb["o_sopt_num"] = b["sopt_num"].clone()
        tb["o_sopt_mask"] = b["sopt_mask"].clone()
        tb["o_joint"] = b["joint"].clone()
        tb["o_preview_opt"] = torch.where(b["preview_opt"] > 0, b["preview_opt"] + 6, b["preview_opt"])
        tb["o_n"] = b["n"].clone()
        tb["o_opt_mask"] = b["opt_mask"].clone()
        out = m(tb)
        tgt = torch.zeros(len(tb), dtype=torch.long)
        loss = (torch.nn.functional.cross_entropy(out.logits, tgt) + (out.value - 0.5).pow(2).mean()
                + 0.1 * torch.nn.functional.cross_entropy(out.pred_logits, tgt))
        loss.backward()
        bad = [n for n, p in m.named_parameters() if p.grad is None or not bool(torch.isfinite(p.grad).all())]
        bare = m0.drop_prediction_head()
        with torch.no_grad():
            o1, o2 = m0(tb), bare(tb)
        sep = o2.pred_logits is None and torch.equal(o1.logits, o2.logits) and torch.equal(o1.value, o2.value)
        ok = bool(torch.isfinite(loss)) and not bad and sep
        return _res(ok, {"loss": float(loss), "params_without_finite_grad": bad[:20], "head_separable": sep})

    def c_5_1i(self):
        """Legal choice i is option row i on real Rust frames, every decision (forced ones included): the legal count
        equals the used rows of the right option table (joint rows at a turn, preview rows at team preview), those
        rows come first, the other table is empty, and the rows are the answer key's (Python's Encoder4 on the same
        observation and legal list, which builds row i from legal choice i): option rows and the slot options they
        point to (every column but the two fact links) equal."""
        import numpy as np

        from vespasian.encoder import Encoder4
        from vespasian.model5.batch import legal_rows
        from vespasian.model5.layout import LEGAL_ROWS, SOPT_FACT_COLUMNS
        from vespasian.model5.opp import _shapes
        rows = self.shared("legal_rows", lambda: sample_rows(self.n["legal_decisions"], self.seed("5.1i"),
                                                             multi_only=False))
        arrays = decoded(rows)
        enc = Encoder4()
        fact_cols = _shapes()["fact_cols"]
        keep = [c for c in range(_shapes()["sopt_cat"][-1]) if c not in fact_cols]
        assert len(fact_cols) == len(SOPT_FACT_COLUMNS)
        bad = []
        for r, a in zip(rows, arrays):
            kind, (opt, mask) = legal_rows(a)
            other = LEGAL_ROWS["preview" if kind == "turn" else "turn"][1]
            n = int(r["n"])
            why = []
            if int(np.asarray(a[mask]).sum()) != n or not bool(np.asarray(a[mask])[:n].all()):
                why.append(f"{int(np.asarray(a[mask]).sum())} {kind} rows for {n} legal choices")
            if int(np.asarray(a[other]).sum()) != 0:
                why.append("rows in the other option table")
            if kind != ("preview" if r["obs4"].get("preview") else "turn") or kind != a.kind:
                why.append(f"kind {kind} / frame {a.kind}")
            if not why:
                py = enc.encode(r["obs4"], r["opts"])
                if not np.array_equal(np.asarray(py[opt])[:n], np.asarray(a[opt])[:n]):
                    why.append(f"{opt} rows differ from the answer key")
                sm = np.asarray(a["sopt_mask"], bool)
                if not (np.array_equal(np.asarray(py["sopt_mask"], bool), sm) and np.array_equal(
                        np.asarray(py["sopt_cat"])[..., keep][sm], np.asarray(a["sopt_cat"])[..., keep][sm])):
                    why.append("slot options differ from the answer key")
            if why:
                bad.append({"n": n, "kind": kind, "why": why})
        frac = 1 - len(bad) / len(rows) if rows else 0.0
        return _res(frac >= T["5.1i"]["match_fraction"] and len(rows) >= self.n["legal_decisions"],
                    {"decisions": len(rows), "mismatches": len(bad), "first": bad[:5], "match_fraction": frac,
                     "kinds": dict(Counter(a.kind for a in arrays)),
                     "forced": sum(1 for r in rows if int(r["n"]) == 1)},
                    {"decisions": len(rows)})

    # ---- 5.2
    def c_5_2a(self):
        import torch

        from vespasian.model5.batch import collate5
        m = self.model()
        arrays = decoded(self.rows())
        bs = self.n["batch"]
        res = {}
        for dev in ("cpu", "mps") if torch.backends.mps.is_available() else ("cpu",):
            for half in (False, True) if dev == "mps" else (False,):
                mm = m.to(dev)
                worst = 0.0
                for k in range(0, len(arrays), bs):
                    chunk = arrays[k:k + bs]
                    with torch.no_grad(), torch.autocast(dev, dtype=torch.float16, enabled=half):
                        big = mm(collate5(chunk).to(dev), predict=False)
                        for i in range(0, len(chunk), max(1, len(chunk) // 16)):
                            one = mm(collate5([chunk[i]]).to(dev), predict=False)
                            n = int(one.logits.shape[1])
                            lb = big.logits[i, :n].float()
                            lo = one.logits[0, :n].float()
                            fin = torch.isfinite(lo)
                            worst = max(worst, float((lb[fin] - lo[fin]).abs().max()),
                                        float((big.value[i].float() - one.value[0].float()).abs()))
                tol = T["5.2a"]["tolerance_half"] if half else T["5.2a"]["tolerance_fp32"]
                res[f"{dev}{'-half' if half else ''}"] = {"max_diff": worst, "tolerance": tol, "ok": worst <= tol}
        m.to("cpu")
        return _res(all(x["ok"] for x in res.values()), res, {"positions": len(arrays), "batch": bs})

    def c_5_2b(self):
        from vespasian.model5.routing import run_routing
        prog = ProgressWriter(self.progress, "5.2b", self.run_seed, self.n["routing"], None, every_s=PROGRESS_EVERY_S)
        r = run_routing(self.n["routing"], self.n["workers"], self.seed("5.2b"), self.out / "routing",
                        progress=lambda done, bad: prog.update(done, mismatches=bad))
        prog.close(r.get("requests", 0))
        th = T["5.2b"]
        ok = (r["requests"] >= self.n["routing"] and r["wrong"] <= th["max_wrong"] and r["crosswired"] <=
              th["max_crosswired"] and r["duplicated"] <= th["max_duplicated"] and r["lost"] <= th["max_lost"])
        return _res(ok, r, {"requests": r["requests"]})

    # ---- 5.3: judged from the soak's hour 2 (user decision 2026-12-21, "yes, judge 5.3 from the soak and move 5.4")
    def _s3(self):
        def fn():
            from vespasian.bench.throughput5 import judge_5_3_from_soak
            return judge_5_3_from_soak(self.soak_dir)
        return self.shared("s3", fn)

    def _from_soak(self, cid: str):
        j = self._s3()[cid]
        return _res(bool(j["passed"]), j, note=None if self.formal else "development call: information only")

    def c_5_3a(self):
        return self._from_soak("5.3a")

    def c_5_3b(self):
        return self._from_soak("5.3b")

    def c_5_3c(self):
        return self._from_soak("5.3c")

    # ---- 5.4 (its own 10-minute training run; quiet machine only)

    def c_5_4(self):
        require_quiet()
        from vespasian.bench.throughput5 import run
        r = run(self.n["s4_s"], self.n["workers"], self.seed("5.4"), self.out / "s4", rules="closed",
                dev=not self.formal)
        j = r["judge_5_4"]
        return _res(r["error"] is None and j["passed"], {**j, "updates": r["updates"], "formal": r["formal"],
                                                         "error": r["error"]})

    # ---- 5.12
    def c_5_12a(self):
        r = onepass_run(self.n["onepass"], self.seed("5.12a"), self.n["workers"], self.out / "onepass")
        ok = r["passed"] and all(r["by_kind"].get(k, 0) >= self.n["onepass"] for k in T["5.12a"]["kinds"])
        return _res(ok, r, {"decisions": r["report"]["multi_option"]})

    def _steps(self):
        return self.shared("steps", lambda: steps_run(self.n["steps_games"], self.seed("5.12b"), self.n["workers"],
                                                      self.out / "steps"))

    def c_5_12b(self):
        r = self._steps()
        ok = r["games"] >= self.n["steps_games"] and r["step_differences"] <= T["5.12b"]["max_step_differences"] \
            and r["replays_ok"] == r["games"]
        return _res(ok, {k: r[k] for k in ("games", "step_differences", "replays_ok", "first_differences",
                                           "steps_total")}, {"games": r["games"]})

    def c_5_12c(self):
        r = self._steps()
        pur = purity_run(self.n["steps_games"], self.seed("5.12c"))
        copies = r["live_copies"] + r["replay_copies"]
        dmg = pur["damageCalls"]
        pc = pur["copies"]["fromJSON"] + pur["copies"]["toJSON"]
        ok = (copies <= T["5.12c"]["max_battle_copies"] and pc <= T["5.12c"]["max_battle_copies"]
              and dmg <= T["5.12c"]["max_simulator_damage_calls"] and r["games"] >= self.n["steps_games"])
        return _res(ok, {"games": r["games"], "battle_copies_in_play": r["live_copies"],
                         "battle_copies_in_replay": r["replay_copies"], "calculator_games": pur["games"],
                         "calculator_copies": pur["copies"], "simulator_damage_calls": dmg},
                    {"games": r["games"]})

    def c_5_12d(self):
        import tempfile

        from vespasian.model5.onepass import scan_report
        r = scan_report()
        with tempfile.TemporaryDirectory() as d:
            word = "mini" + "max"   # spelled in pieces so this file itself is not a hit
            (Path(d) / "planted.py").write_text(f"def pick(state):\n    return {word}(state, depth=2)\n")
            planted = scan_report(roots=[Path(d)])
        found = len(planted["hits"]) >= 1
        ok = len(r["hits"]) <= T["5.12d"]["max_search_hits"] and found
        return _res(ok, {"hits": r["hits"][:50], "hit_count": len(r["hits"]), "allowed": r["allowed"],
                         "files": r["files"], "decision_path_files": len(r["decision_path"]), "roots": r["roots"],
                         "planted_control_found": found}, {"files": r["files"]})

    # ---- 5.13, 5.14
    def c_5_13(self):
        r = opp_identity_run(self.n["opp_decisions"], self.seed("5.13"), self.n["workers"], self.out / "opp")
        ok = (r["decisions"] >= self.n["opp_decisions"] and r["pairs"] >= self.n["opp_pairs"]
              and r["differences"] <= T["5.13"]["max_differences"] and r["errors"] == 0)
        return _res(ok, r, {"decisions": r["decisions"], "pairs": r["pairs"]})

    def c_5_14(self):
        """Fast vs reference trainer on the full model and real Rust-frame positions, on the CPU, where numbers repeat,
        exactly equal: at full precision in the real run's settings, with the reference against itself and a planted
        difference (user decision 2026-12-22, decisions.md "5.14 is judged on the CPU"), and with fp16 autocast
        (float16). The Mac's GPU is never used here: its numbers are information only (gpu_command, run by hand)."""
        from vespasian.bench import learner5
        t = T["5.14"]
        strip = lambda r: {k: v for k, v in r.items() if k != "per_update"}   # noqa: E731
        worst = lambda r: max(r["max_stat_diff"], r["max_weight_diff"], r["max_output_diff"])   # noqa: E731
        fp32 = learner5.identity_fp32(model=t["fp32_model"], updates=self.n["ppo_updates"],
                                      batch_size=self.n["ppo_batch"], positions=self.n["ppo_positions"],
                                      n_outputs=self.n["ppo_positions"], seed=self.seed("5.14:False"),
                                      threads=self.n["ppo_threads"])
        _log(f"5.14 full precision: {'pass' if fp32['passed'] else 'FAIL'}, largest difference {worst(fp32):g}")
        half = learner5.identity_half(model=t["half_model"], updates=self.n["ppo_half_updates"],
                                      batch_size=self.n["ppo_half_batch"], positions=self.n["ppo_positions"],
                                      n_outputs=self.n["ppo_positions"], seed=self.seed("5.14:True"),
                                      threads=self.n["ppo_threads"])
        ok_fp32 = bool(fp32["passed"] and fp32["structure_ok"] and fp32["device"] == t["fp32_device"]
                       and not fp32["amp"] and worst(fp32) <= t["fp32_tolerance"]
                       and worst(fp32["control"]) <= t["fp32_control_tolerance"]
                       and fp32["planted"]["caught"] == t["fp32_plant_caught"])
        ok_half = bool(half["structure_ok"] and half["device"] == t["half_device"] and half["amp"]
                       and worst(half) <= t["half_tolerance"])
        return _res(ok_fp32 and ok_half,
                    {"fp32_cpu": strip(fp32), "half_cpu": strip(half), "gpu": t["gpu"],
                     "gpu_command": "python -m vespasian.bench.learner5 identity --model full5 --device mps "
                                    "--seeds A,B --out DIR"},
                    {"updates_fp32": fp32["updates"], "batch_fp32": fp32["batch_size"],
                     "updates_half": half["updates"], "batch_half": half["batch_size"]})

    # ---- reg
    def c_reg(self):
        from vespasian.verify import fast as fast_suite
        if self.formal:
            r = fast_suite.run(out_path=self.out / "fast.json")
        else:
            r = self._fast_dev(fast_suite)
        return _res(r["passed"], {"passed": r["passed"], "seconds": r["seconds"],
                                  "target_s": T["reg"]["fast_suite_target_s"],
                                  "within_target": r["seconds"] <= T["reg"]["fast_suite_target_s"],
                                  "deselected": r.get("deselected", []),
                                  "suites": [{k: x.get(k) for k in ("name", "passed", "seconds", "summary", "tail")}
                                             for x in r["suites"]]})

    def _fast_dev(self, fast_suite) -> dict:
        """The fast suite held to a development call's process count (as phase-4's dev reg): node --test
        --test-concurrency=N, cargo -j N --offline, pytest in one process without the tests that start 8 (or 4) game
        workers (DEV_DESELECT; they run in the formal reg on a free machine)."""
        from vespasian.calc.hygiene import build_env
        n = str(self.n["workers"])
        t0 = time.monotonic()
        suites = []
        for name, _cmd, argv in fast_suite.SUITES:
            if name == "node":
                argv = [argv[0], "--test", f"--test-concurrency={n}", *argv[2:]]
            elif name == "cargo":
                argv = [*argv, "-j", n, "--offline"]
            elif name == "pytest":
                argv = [*argv, "-p", "no:cacheprovider", *[f"--deselect={d}" for d in DEV_DESELECT]]
            env = None
            if name == "cargo":
                env = build_env(ROOT)
                for k in ("CARGO_HOME", "CARGO_TARGET_DIR"):   # a worktree: the caller's cargo folders win when set
                    if os.environ.get(k):
                        env[k] = os.environ[k]
            t = time.monotonic()
            p = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True, env=env)
            out = (p.stdout or "") + (p.stderr or "")
            (self.out / f"fast-{name}.log").write_text(out)
            suites.append({"name": name, "command": " ".join(map(str, argv)), "returncode": p.returncode,
                           "passed": p.returncode == 0, "seconds": round(time.monotonic() - t, 2),
                           "summary": fast_suite._summary(name, out), "tail": out[-3000:] if p.returncode else ""})
            _log(f"  fast {name}: {'pass' if p.returncode == 0 else 'FAIL'} in {suites[-1]['seconds']} s "
                 f"({suites[-1]['summary']})")
        return {"suites": suites, "passed": all(x["passed"] for x in suites), "deselected": list(DEV_DESELECT),
                "seconds": round(time.monotonic() - t0, 2)}

    def c_exit(self):
        r, code = exit_check()
        return _res(code == 0, r["measured"])


# ------------------------------------------------------------------------------------ runs used by the checks
def _bridge(seed: int, workers: int, actor, out: Path, *, games_per_worker: int, count_steps: bool = False,
            echo: bool = False):
    from vespasian.bridge.server import BridgeServer, _Slot
    from vespasian.config import run_config
    from vespasian.selfplay.run5 import _facts_option
    kw = {"count_steps": True} if count_steps else {}
    srv = BridgeServer(run_config(seed=int(seed) % 2**31), mode="match", batch_policy=actor, scheduler=actor,
                       games_per_worker=games_per_worker, log_dir=out / "workers", facts=_facts_option(),
                       encoder={"rules": "open", "purpose": "training", "echo": echo}, **kw)
    if workers != srv.n_workers:
        srv.n_workers = workers
        srv.slots = [_Slot(i) for i in range(workers)]
    return srv


class _Snap:
    """A snapshot store with one frozen snapshot (key 0) for frozen-opponent games."""

    def __init__(self):
        self.picks = 0

    def pick(self) -> int:
        self.picks += 1
        return 0


def eval_rounds(n: int, count, play, t_end: float, max_rounds: int = 50) -> int:
    """5.12a's evaluation part: rounds of team-swapped pairs (learner vs random) until count() reaches n multi-option
    decisions. Each round asks for the games still needed at about 10 such decisions a game (at least 2; the first
    round is the old single round, 2 * ceil(n / 20) games); play(round, games) plays one round to the end. A round
    that adds nothing raises. Returns the number of rounds played."""
    r = 0
    while count() < n and time.monotonic() < t_end:
        if r >= max_rounds:
            raise RuntimeError(f"5.12a: {max_rounds} evaluation rounds and still {count()} of {n} decisions")
        before = count()
        play(r, max(2, 2 * math.ceil((n - before) / 20)))
        r += 1
        if count() == before:
            raise RuntimeError(f"5.12a: an evaluation round added no evaluation decisions ({before} of {n})")
    return r


def onepass_run(n: int, seed: int, workers: int, out: Path) -> dict:
    """5.12a: the actor plays evaluation games (learner vs random, trimmed), frozen-opponent games (learner vs a
    snapshot) and learner games (self-play, training sampling), with every model call counted per decision
    (vespasian.model5.onepass.PassCounter, keyed by (g, s, q)); every played decision is recorded with its mode."""
    import torch

    from vespasian.model5.frames import Frames5
    from vespasian.model5.net import make_model5
    from vespasian.model5.onepass import PassCounter, one_pass_report
    from vespasian.selfplay.actor import Actor, SideRole
    from vespasian.selfplay.run5 import Match5, Train5
    from vespasian.eval.schedule import pair_schedule
    from vespasian.teams5 import TeamStream

    out.mkdir(parents=True, exist_ok=True)
    played: list[dict] = []
    kind_of = {"eval": "evaluation", "top_choice": "evaluation", "snapshot": "frozen_opponent",
               "learner_train": "learner"}

    def tap(prog):
        orig = prog.on_decision

        def on_decision(G, m, role, a, lp, v):
            played.append({"key": (m["g"], m["s"], m["q"]), "n": int(m["n"]), "action": int(a), "mode": role.mode,
                           "kind": kind_of.get(role.tag, role.tag)})
            return orig(G, m, role, a, lp, v)
        prog.on_decision = on_decision
        return prog

    device = "mps" if torch.backends.mps.is_available() else "cpu"
    counter = PassCounter(make_model5(seed=seedlib.derive(seed, "model")).to(device).eval())
    actor = Actor(Frames5(), device, seed)
    actor.set_model("learner", counter)
    actor.set_model("snap:0", counter)
    with TeamStream(seedlib.derive(seed, "teams")) as ts:
        teams = [t["packed"] for t in ts.take(32)]
    by = Counter()
    srv = _bridge(seed, workers, actor, out, games_per_worker=8)
    with srv:
        srv.wait_ready(600)
        srv.go()
        tp = tap(Train5("selfplay", teams, seed, 0.95, ring=None, snapshot_share=0.5, snapshots=_Snap()))
        tp.collect = False
        actor.program = tp

        def multi(kind):
            return sum(1 for p in played if p["kind"] == kind and p["n"] > 1)
        t_end = time.monotonic() + 3600
        while (multi("learner") < n or multi("frozen_opponent") < n) and time.monotonic() < t_end:
            srv.pump(0.01)
        tp.active = False
        while tp.in_flight and time.monotonic() < t_end:
            srv.pump(0.01)

        def play(r, games):
            mp_ = tap(Match5([("random", pair_schedule(games, seedlib.derive(seed, "eval" if r == 0 else f"eval{r}"),
                                                       n_teams=len(teams)),
                               SideRole("learner", "trimmed", "eval"), "random")], teams))
            actor.program = mp_
            while not mp_.done() and time.monotonic() < t_end:
                srv.pump(0.01)
        eval_rounds(n, lambda: multi("evaluation"), play, t_end)
        actor.program = None
    for p in played:
        if p["n"] > 1:
            by[p["kind"]] += 1
    rep = one_pass_report(counter, played)
    return {"by_kind": dict(by), "report": rep, "passed": rep["passed"], "workers": workers}


def steps_run(games: int, seed: int, workers: int, out: Path) -> dict:
    """5.12b/c: games with the full model choosing (learner self-play, training sampling), one game at a time per
    worker (count_steps: the end frame carries the worker's step and copy counts for that game, and its record);
    every record replayed with engine/tools/steps5.js; steps compared game by game."""
    import torch

    from vespasian.model5.frames import Frames5
    from vespasian.model5.net import make_model5
    from vespasian.selfplay.actor import Actor
    from vespasian.selfplay.run5 import Train5
    from vespasian.teams5 import TeamStream

    out.mkdir(parents=True, exist_ok=True)
    device = "mps" if torch.backends.mps.is_available() else "cpu"
    actor = Actor(Frames5(), device, seed)
    actor.set_model("learner", make_model5(seed=seedlib.derive(seed, "model")).to(device).eval())
    with TeamStream(seedlib.derive(seed, "teams")) as ts:
        teams = [t["packed"] for t in ts.take(32)]
    ends: list[dict] = []
    tp = Train5("selfplay", teams, seed, 0.95, ring=None, snapshot_share=0.0)
    tp.collect = False
    orig = tp.on_end

    def on_end(G, msg):
        if msg.get("record") and isinstance(msg.get("steps"), int):
            ends.append(msg)
        return orig(G, msg)
    tp.on_end = on_end
    orig_next = tp.next_game

    def next_game():
        if len(ends) + len(tp.in_flight) >= games:
            return None
        return orig_next()
    tp.next_game = next_game
    srv = _bridge(seed, workers, actor, out, games_per_worker=1, count_steps=True)
    with srv:
        srv.wait_ready(600)
        srv.go()
        actor.program = tp
        t_end = time.monotonic() + 7200
        while len(ends) < games and time.monotonic() < t_end:
            srv.pump(0.01)
        actor.program = None
    stdin = "".join(json.dumps(e["record"]) + "\n" for e in ends)
    p = subprocess.run(["node", "engine/tools/steps5.js"], cwd=ROOT, input=stdin, capture_output=True, text=True,
                       timeout=3600)
    rep = [json.loads(x) for x in p.stdout.splitlines() if x.strip()]
    diffs = []
    ok = 0
    for e, x in zip(ends, rep):
        if x.get("outcomesMatch"):
            ok += 1
        if x.get("steps") != e["steps"]:
            diffs.append({"g": e["g"], "live": e["steps"], "replay": x.get("steps")})
    return {"games": len(ends), "replays": len(rep), "replays_ok": ok, "step_differences": len(diffs) +
            abs(len(ends) - len(rep)), "first_differences": diffs[:10], "steps_total": sum(e["steps"] for e in ends),
            "live_copies": sum(int(e.get("copies", 0)) for e in ends),
            "replay_copies": sum(int(x.get("copies", 0)) for x in rep), "replay_returncode": p.returncode}


def purity_run(games: int, seed: int) -> dict:
    """5.12c's calculator half (as 3.6c): Phase 3's purity harness counts battle copies and calls into the simulator's
    damage code while the production fact path runs, over `games` games."""
    code = ("const p=require('./engine/src/harness/calc_purity');"
            f"process.stdout.write(JSON.stringify(p.replayOnOff({{games:{int(games)},seed:{int(seed)}}})));")
    p = subprocess.run(["node", "-e", code], cwd=ROOT, capture_output=True, text=True, timeout=7200)
    if p.returncode != 0:
        raise RuntimeError(f"calc_purity failed: {p.stderr[-2000:]}")
    r = json.loads(p.stdout)
    return {"games": r["games"], "copies": r["copies"], "damageCalls": r["damageCalls"]}


def opp_identity_run(decisions: int, seed: int, workers: int, out: Path) -> dict:
    """5.13: real match-mode workers with the encoder's echo on; for every round both players decided, the opponent
    arrays made from the Rust frames (opp_arrays of the opponent's decoded block, the heads' tk) are compared with
    the answer key: opp_arrays of Python's Encoder4 encoding of the same echoed observation, tokens matched by the
    observations' own keys (token_keys). Answers are random legal indices (seeded)."""
    import numpy as np

    from vespasian.encoder import Encoder4
    from vespasian.model5.layout import TOKEN_KEYS
    from vespasian.model5.opp import opp_arrays, token_keys
    from vespasian.rsenc import match_identity, wire

    enc = Encoder4()
    rng = _random.Random(seedlib.derive(seed, "answers"))
    teams = match_identity.gen_teams(64, seedlib.derive(seed, "teams"))
    frames = defaultdict(dict)
    st = {"decisions": 0, "pairs": 0, "differences": 0, "errors": 0, "first": [], "k": 0, "open_games": 0}

    class Sched:
        def next_game(self, worker):
            if st["decisions"] >= decisions:
                return None
            st["k"] += 1
            st["open_games"] += 1
            i, j = rng.sample(range(len(teams)), 2)
            return {"g": f"op{st['k']}", "seed": rng.getrandbits(32), "teams": {"p1": teams[i], "p2": teams[j]},
                    "players": {"p1": "py", "p2": "py"}, "botSeeds": {"p1": 0, "p2": 0}, "shuffle": True,
                    "rules": "closed" if st["k"] % 2 == 0 else "open",
                    "purpose": "evaluation" if st["k"] % 4 == 0 else "training"}

        def on_begin(self, m):
            pass

        def on_end(self, m):
            st["open_games"] -= 1

        def __call__(self, msgs):
            out = []
            for m in msgs:
                st["decisions"] += 1
                frames[(m["g"], m["rq"])][m["s"]] = m
                sides = frames[(m["g"], m["rq"])]
                if len(sides) == 2:
                    compare(sides)
                    del frames[(m["g"], m["rq"])]
                out.append(rng.randrange(int(m["n"])))
            return out

    def py_arrays(m):
        obs4 = dict(m["obs4"])
        obs4["facts"] = m.get("facts")
        return enc.encode(obs4, m["opts4"], hide_names=bool(m["hidden"]))

    def compare(sides):
        for me, op in ((sides["p1"], sides["p2"]), (sides["p2"], sides["p1"])):
            try:
                got = opp_arrays(wire.decode(bytes(op["enc"])), op[TOKEN_KEYS], me[TOKEN_KEYS], int(op["n"]))
                want = opp_arrays(py_arrays(op), token_keys(op["obs4"]), token_keys(me["obs4"]), int(op["n"]))
                bad = [k for k in want if not np.array_equal(np.asarray(got[k]), np.asarray(want[k]))]
            except Exception as e:  # noqa: BLE001
                st["errors"] += 1
                if len(st["first"]) < 10:
                    st["first"].append({"g": op["g"], "rq": op["rq"], "error": f"{type(e).__name__}: {e}"})
                continue
            st["pairs"] += 1
            if bad:
                st["differences"] += 1
                if len(st["first"]) < 10:
                    st["first"].append({"g": op["g"], "rq": op["rq"], "tensors": bad})

    sch = Sched()
    out.mkdir(parents=True, exist_ok=True)
    srv = _bridge(seed, workers, sch, out, games_per_worker=8, echo=True)
    with srv:
        srv.wait_ready(600)
        srv.go()
        srv.run_until(lambda _srv: st["decisions"] >= decisions and st["open_games"] == 0, 7200)
    return {k: st[k] for k in ("decisions", "pairs", "differences", "errors", "first")} | {"games": st["k"]}


# ------------------------------------------------------------------------------------- verify.json helpers
def exit_check() -> tuple[dict, int]:
    status = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True)
    lines = status.stdout.splitlines() if status.returncode == 0 else None
    runs_absent = not RUNS_DIR.exists()
    ok = runs_absent and lines == []
    res = {"title": TITLES["exit"], "status": "pass" if ok else "fail",
           "measured": {"runs_phase_5_absent": runs_absent, "git_status_clean": lines == [],
                        "git_status": (lines or [])[:50]},
           "threshold": dict(T["exit"]), "at": _now(), "env": snapshot()}
    return res, 0 if ok else 1


def _blank(cid: str) -> dict:
    return _jsonable({"title": TITLES[cid], "status": "not_run", "measured": None, "threshold": dict(T[cid]),
                      "counts": {}, "seeds": {}, "run_seed": None, "formal": None, "env": None, "started": None,
                      "finished": None, "seconds": None})


def _summary(checks: dict) -> dict:
    by = {s: [c for c, x in checks.items() if x["status"] == s] for s in ("pass", "fail", "error", "not_run")}
    return {"pass": len(by["pass"]), "fail": len(by["fail"]), "error": len(by["error"]), "not_run": len(by["not_run"]),
            "failed": by["fail"], "errors": by["error"], "not_run_ids": by["not_run"]}


def _load(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        v = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return v if v.get("phase") == 5 else None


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
    timed = [c for c in TIMED if c in todo]   # timed checks first, started on a quiet, cool machine
    last = [c for c in LAST if c in todo]
    return timed + [c for c in todo if c not in timed and c not in last] + last


# ---------------------------------------------------------------------------------------------------- run
def run(only=None, out_dir=None, dev: bool = False, run_seed: int | None = None, soak_dir=None) -> tuple[dict, int]:
    ids = parse_only(only)
    formal = not dev
    if ids is None:
        todo = [c for c in VERIFY_IDS if c != "exit"]
        if dev:
            todo = [c for c in todo if c not in TIMED and c not in SOAK_JUDGED]
    else:
        not_here = [c for c in ids if c not in VERIFY_IDS]
        if not_here:
            raise Refused(f"{', '.join(not_here)} are run by `verify phase-5-attempt K` (5.5-5.9, c9, curves) or "
                          f"`verify phase-5-fullpool K` (5.10, 5.11), not by `verify phase-5`")
        todo = list(ids)
    if formal and not Path(MANIFEST).exists():
        raise Refused(f"calc/manifest.json does not exist ({MANIFEST}): Phase 3's formal suite has not passed and "
                      "committed yet. A formal Phase 5 call waits for it")
    if any(c in TIMED for c in todo):
        require_quiet()
    out = Path(out_dir) if out_dir else (RUNS_DIR if formal else DEV_DIR)
    if formal:
        att = load_attempts()
        done_for = [c for c in todo if attempts_used(att, c) >= MAX_ATTEMPTS]
        if done_for:
            raise Refused(f"attempts used up for {', '.join(done_for)} ({MAX_ATTEMPTS} real failures each) [A1]: stop "
                          "and ask (docs/verification/phase-5-QUESTION.md)")
        if run_seed is None:
            run_seed = seedlib.fresh_run_seed()
        check_seeds(run_seed, names=SEED_NAMES)
    else:
        if run_seed is None:
            run_seed = seedlib.fresh_run_seed() % 2**31
        register_dev_seed(run_seed, f"verify phase-5 --dev ({','.join(ids) if ids else 'all'})")
    out.mkdir(parents=True, exist_ok=True)
    path = out / "verify.json"
    p5 = Phase5(out, run_seed, formal, soak_dir=soak_dir)
    prev = _load(path)
    v = {"phase": 5, "started": _now(), "finished": None, "formal": formal, "full_call": formal and ids is None,
         "run_seed": run_seed, "seeds": {}, "git": git_info(), "frozen": dict(FROZEN),
         "operating_point": dict(OPERATING_POINT), "counts": dict(p5.n),
         "command": " ".join(["python -m vespasian.verify", *sys.argv[1:]]), "env": {"start": snapshot()},
         "checks": {cid: _blank(cid) for cid in CHECK_IDS}, "summary": None, "history": []}
    if prev:
        for cid in CHECK_IDS:
            if cid in prev.get("checks", {}) and (ids is not None or cid not in VERIFY_IDS):
                v["checks"][cid] = prev["checks"][cid]
        v["attempts"] = prev.get("attempts", {})
        v["history"] = prev.get("history", []) + [{k: prev.get(k) for k in ("started", "finished", "run_seed", "formal",
                                                                             "full_call", "command")}]
    order = _order(todo)
    ran: list[str] = []

    def save():
        v["seeds"] = dict(p5.seeds)
        v["summary"] = _summary(v["checks"])
        v["summary"]["this_call"] = {"ran": ran, "passed": [c for c in ran if v["checks"][c]["status"] == "pass"]}
        _write(v, path)

    _log(f"{'FORMAL' if formal else 'development'} call, run seed {run_seed}, {len(order)} checks -> {path}")
    save()
    with Heartbeat(p5.progress, "verify phase-5", run_seed, len(order), done_fn=lambda: len(ran)):
        for cid in order:
            rec = _blank(cid)
            rec.update(started=_now(), formal=formal, run_seed=run_seed)
            _log(f"{cid} {TITLES[cid]}")
            t0 = time.monotonic()
            log = out / "env" / f"{cid}.jsonl"
            log.parent.mkdir(parents=True, exist_ok=True)
            log.unlink(missing_ok=True)
            before = set(p5.seeds)
            env = EnvLogger(log, every_s=ENV_EVERY_S)
            try:
                with env:
                    r = p5.fn_for(cid)()
                rec.update(status="pass" if r["ok"] else "fail", measured=_jsonable(r["measured"]),
                           counts=_jsonable(r["counts"]))
                if r.get("note"):
                    rec["note"] = r["note"]
            except Exception as e:  # recorded as an error; the other checks still run
                rec.update(status="error", error=f"{type(e).__name__}: {e}", traceback=traceback.format_exc()[-4000:])
            rec["seeds"] = {"run_seed": run_seed, **{k: p5.seeds[k] for k in p5.seeds if k not in before}}
            rec["env"] = env_summary(env.records)
            rec["finished"] = _now()
            rec["seconds"] = round(time.monotonic() - t0, 2)
            v["checks"][cid] = rec
            ran.append(cid)
            if formal:
                record_attempt(cid, rec)
            _log(f"{cid}: {rec['status'].upper()} ({rec['seconds']} s)" +
                 (f" [{rec['error']}]" if rec.get("error") else ""))
            save()
    v["finished"] = _now()
    v["env"]["end"] = snapshot()
    save()
    code = 0 if ran and all(v["checks"][c]["status"] == "pass" for c in ran) else 1
    return v, code


# ------------------------------------------------------------------------------------- the proof commands
def _load_config(config) -> dict:
    from vespasian.selfplay.run5 import RunConfigError, attempt_config5, check_model_size, arch_of
    d = {}
    if config is not None:
        try:
            d = json.loads(Path(config).read_text())
        except (OSError, ValueError) as e:
            raise AttemptRefused(f"{config}: can't be read ({e})") from None
        if not isinstance(d, dict):
            raise AttemptRefused(f"{config}: must hold a JSON object of menu values")
    try:
        cfg = attempt_config5(d)
        arch = arch_of(cfg)
        if arch is not None:
            check_model_size(arch)
    except RunConfigError as e:
        raise AttemptRefused(f"{config}: {e}") from None
    return cfg


def _k(k, kind: str) -> int:
    """The attempt number: 5.5's ("attempt") any k >= 1 (MAX_ATTEMPTS_5_5 None: no cap); the full pool's 1-3."""
    cap = MAX_ATTEMPTS_5_5 if kind == "attempt" else MAX_ATTEMPTS
    span = "1 or more" if cap is None else f"1-{cap}"
    if isinstance(k, bool):
        raise AttemptRefused(f"the attempt number must be {span}, got {k!r}")
    try:
        k = int(k)
    except (TypeError, ValueError):
        raise AttemptRefused(f"the attempt number must be {span}, got {k!r}") from None
    if k < 1 or (cap is not None and k > cap):
        raise AttemptRefused(f"the attempt number must be {span} (the plan allows at most {cap} attempts here), "
                             f"got {k}")
    return k


def _prev(out: Path, kind: str, k: int, dev: bool) -> dict | None:
    if k == 1:
        return None
    prev_path = out / f"{kind}-{k - 1}" / "result.json"
    if not prev_path.exists():
        raise AttemptRefused(f"{kind} {k - 1} has no result ({prev_path} missing); attempts run in order")
    try:
        prev = json.loads(prev_path.read_text())
    except (OSError, ValueError) as e:
        raise AttemptRefused(f"{kind} {k - 1}'s result can't be read ({e})") from None
    if (prev.get("c9") or {}).get("trigger"):
        raise AttemptRefused(f"{kind} {k - 1} shows the c9 trigger (prediction share of the shared-layer gradient "
                             f"{prev['c9'].get('share_mean')} > {T['c9']['max_mean_share']}): stop and ask "
                             f"(docs/verification/phase-5-QUESTION.md); attempt {k} does not start")
    if prev.get("passed"):
        raise AttemptRefused(f"{kind} {k - 1} passed; no further attempt is run")
    if not dev and not prev.get("formal"):
        raise AttemptRefused(f"{kind} {k - 1} is a development run; a formal attempt {k} needs a formal attempt "
                             f"{k - 1} first")
    return prev


def passing_5_5(out: Path) -> dict | None:
    """The 5.5 attempt that passed (formal), if any: its menu settings."""
    ks = sorted(int(d.name.split("-", 1)[1]) for d in out.glob("attempt-*")
                if d.is_dir() and d.name.split("-", 1)[1].isdigit())   # no cap on 5.5's attempts
    for k in ks:
        p = out / f"attempt-{k}" / "result.json"
        if p.exists():
            try:
                r = json.loads(p.read_text())
            except ValueError:
                continue
            if r.get("passed") and r.get("formal"):
                return r
    return None


def _merge(out: Path, kind: str, k: int, result: dict) -> None:
    path = out / "verify.json"
    v = _load(path) or {"phase": 5, "checks": {cid: _blank(cid) for cid in CHECK_IDS}, "history": []}
    v.setdefault("attempts", {})[f"{kind}-{k}"] = _jsonable({key: result.get(key) for key in (
        "attempt", "kind", "profile", "formal", "seed", "menu", "passed", "c9", "training_s", "ended_by", "updates",
        "error")} | {"result_json": f"{kind}-{k}/result.json", "merged": _now()})
    for cid, c in (result.get("checks") or {}).items():
        if cid in TITLES:
            v["checks"][cid] = _jsonable({"title": TITLES[cid], "status": c.get("status", "error"),
                                          "measured": c.get("measured"), "threshold": c.get("threshold"),
                                          "error": c.get("error"), "attempt": k, "kind": kind,
                                          "formal": bool(result.get("formal")), "seeds": {"seed": result.get("seed")},
                                          "finished": _now()})
    v["summary"] = _summary(v["checks"])
    _write(v, path)


def attempt(k, config=None, out_dir=None, seed: int | None = None, dev: bool = False) -> tuple[dict, int]:
    """phase-5-attempt K: the 5.5 learning proof (with 5.6-5.9, c9 and the curves). Refuses before writing anything."""
    from vespasian.selfplay.run5 import run_attempt5, run_config5
    k = _k(k, "attempt")
    cfg = _load_config(config)
    out = Path(out_dir) if out_dir else (RUNS_DIR if not dev else DEV_DIR)
    _prev(out, "attempt", k, dev)
    if not dev and not Path(MANIFEST).exists():
        raise AttemptRefused("calc/manifest.json does not exist: Phase 3's formal suite has not passed yet; a formal "
                             "attempt waits for it")
    if seed is None:
        seed = secrets.randbits(31)
    if dev:
        register_dev_seed(seed, f"verify phase-5-attempt {k} --dev")
    else:
        check_seeds(seed, names=("holdout", "train-teams", "eval-teams", "holdout-teams"))
    cfg5 = run_config5(cfg, seed, pool="reduced", dev=dev)
    out.mkdir(parents=True, exist_ok=True)
    _log(f"phase-5 attempt {k} ({'dev' if dev else 'formal'}), seed {seed}, menu {cfg} -> {out / f'attempt-{k}'}")
    err = None
    try:
        result = run_attempt5(k, cfg5, out, seed, profile="dev" if dev else "formal")
    except Exception as e:  # noqa: BLE001
        err = e
        rp = out / f"attempt-{k}" / "result.json"
        result = json.loads(rp.read_text()) if rp.exists() else {"attempt": k, "kind": "5.5", "formal": not dev,
                                                                 "seed": seed, "menu": cfg, "checks": {},
                                                                 "passed": False, "c9": None,
                                                                 "error": traceback.format_exc()}
    _merge(out, "attempt", k, result)
    if (result.get("c9") or {}).get("trigger"):
        _log(f"attempt {k}: c9 TRIGGER: stop and ask before attempt {k + 1} (phase-5-QUESTION.md written)")
    if err is not None:
        _log(f"attempt {k} ended with an error: {err}")
    return result, 0 if (err is None and result.get("passed")) else 1


def fullpool(k, config=None, out_dir=None, seed: int | None = None, dev: bool = False) -> tuple[dict, int]:
    """phase-5-fullpool K: 5.10 (and 5.11's K). Attempt 1 uses exactly 5.5's passing settings (5.10b); a changed
    setting later needs 5.5 run again with it (and passing) first."""
    from vespasian.selfplay.kfix import KError, record_k
    from vespasian.selfplay.run5 import run_config5, run_fullpool5
    k = _k(k, "fullpool")
    out = Path(out_dir) if out_dir else (RUNS_DIR if not dev else DEV_DIR)
    _prev(out, "fullpool", k, dev)
    passed = passing_5_5(out)
    if config is None and passed is not None:
        cfg = passed["menu"]
    else:
        cfg = _load_config(config)
    if not dev:
        if not Path(MANIFEST).exists():
            raise AttemptRefused("calc/manifest.json does not exist: a formal full-pool attempt waits for it")
        if passed is None:
            raise AttemptRefused("5.5 has not passed (no formal passing attempt-K/result.json): the full-pool check "
                                 "runs after it")
        if cfg != passed["menu"]:
            raise AttemptRefused(f"5.10b: these settings {cfg} differ from 5.5's passing settings {passed['menu']}; run "
                                 f"5.5 again with them (and pass, with 5.6 and 5.7) before the full-pool check")
    if seed is None:
        seed = secrets.randbits(31)
    if dev:
        register_dev_seed(seed, f"verify phase-5-fullpool {k} --dev")
    else:
        check_seeds(seed, names=("train-teams", "eval-teams"))
    cfg5 = run_config5(cfg, seed, pool="full", dev=dev)
    out.mkdir(parents=True, exist_ok=True)
    _log(f"phase-5 full-pool attempt {k} ({'dev' if dev else 'formal'}), seed {seed}, menu {cfg}")
    err = None
    try:
        result = run_fullpool5(k, cfg5, out, seed, profile="dev" if dev else "formal")
    except Exception as e:  # noqa: BLE001
        err = e
        rp = out / f"fullpool-{k}" / "result.json"
        result = json.loads(rp.read_text()) if rp.exists() else {"attempt": k, "kind": "5.10", "formal": not dev,
                                                                 "seed": seed, "menu": cfg, "checks": {},
                                                                 "passed": False, "c9": None,
                                                                 "error": traceback.format_exc()}
    checks = result.setdefault("checks", {})
    same = passed is not None and cfg == passed["menu"]
    checks["5.10b"] = {"status": "pass" if (same and result.get("passed")) else "fail",
                       "measured": {"settings": cfg, "5.5_passing_settings": passed and passed["menu"],
                                    "5.5_attempt": passed and passed.get("attempt"), "same": same,
                                    "fullpool_passed": bool(result.get("passed"))},
                       "threshold": dict(T["5.10b"])}
    k11 = checks.get("5.11") or {}
    if result.get("passed") and same and not dev and k11.get("status") == "pass":
        try:
            rec = record_k(k11["measured"], K_RECORD)
            k11["measured"]["recorded"] = {"path": str(K_RECORD), "k": rec["k"]}
            s3 = (_load(RUNS_DIR / "verify.json") or {}).get("checks", {}).get("5.3a", {}).get("measured") or {}
            k11["measured"]["5.3_decisions_per_s"] = s3.get("decisions_per_s")
        except KError as e:
            k11["status"], k11["error"] = "error", str(e)
    (out / f"fullpool-{k}").mkdir(parents=True, exist_ok=True)
    (out / f"fullpool-{k}" / "result.json").write_text(json.dumps(result, indent=1, default=str))
    _merge(out, "fullpool", k, result)
    return result, 0 if (err is None and result.get("passed") and checks["5.10b"]["status"] == "pass") else 1


__all__ = ["CHECKS", "CHECK_IDS", "VERIFY_IDS", "ATTEMPT_IDS", "FULLPOOL_IDS", "run", "attempt", "fullpool",
           "exit_check", "parse_only", "check_seeds", "register_dev_seed", "fixed_test_seeds", "require_quiet",
           "Refused", "AttemptRefused", "UnknownCheck"]
