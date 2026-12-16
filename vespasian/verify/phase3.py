"""`verify phase-3` and `verify phase-3-bot`: every Phase 3 check, written to one machine-readable file
(docs/verification/phase-3.md, "Every check"; U13).

    run(only=None, out_dir=None, dev=False, run_seed=None) -> (verify, exit_code)
        FORMAL (dev=False): every check run by `verify` at its formal count (thresholds3.py) on fresh seeds ->
        runs/phase-3/verify.json; DEV (dev=True): development counts and development seeds ->
        runs/phase-3/dev/verify.json (marked "formal": false; never an attempt, never writes the manifest).
        `only`: just those ids, merged into DIR/verify.json. verify.json is rewritten after every check:
        {"phase": 3, "formal", "full_call", "run_seed", "seeds", "build", "binding", "rust", "git", "frozen",
         "processes", "counts", "command", "env", "checks": {id: {"title", "status" (pass | fail | error |
         not_run), "not_built", "measured", "threshold", "counts", "seeds", "run_seed", "build_hash", "formal",
         "env", "started", "finished", "seconds", "artifacts"}}, "jobs", "summary", "history"}
        Refused (Refused, exit 2, nothing run): the addon is missing or stale (its built-in build hash is not the
        source tree's; the planted addon likewise when 3.13b runs); a formal seed already used in development or
        by a fast test (3.0b); a formal check whose 3 attempts are used up (stop and ask).
    write_manifest_cmd(out_dir=None) -> (result, exit_code)
        `--write-manifest`: writes calc/manifest.json only when DIR/verify.json is one full formal call in which
        every check but 3.8 and exit passed on the current build (vespasian/calc/manifest.py refusal(), plus: every
        row from that same call), and the installed Showdown matches the port list. Otherwise refused (exit 2).
    bot(out_dir=None) -> (result, exit_code)
        `verify phase-3-bot`: check 3.8, only when verify.json shows every other formal check passed on the current
        build (refused otherwise, exit 2). Built in U14; until then it fails loudly as not built.
    exit_check() -> (result, exit_code)   `exit`: runs/phase-3/ is gone and `git status` is clean.

How a formal call works (decisions.md "Made during build", rows "Phase 3 verify ..."):
  - Seeds: one run seed (fresh from the OS unless --seed) and, for every job, a seed derived from it by name
    (vespasian/calc/seeds.py derive). The run seed and every derived seed are refused if they are in the
    development register (runs/phase-3/seeds-dev.jsonl) or among the fast tests' fixed seeds (3.0b). A dev call
    uses the run seed itself, and run seed + k for its k-th parallel process; all are registered before use.
  - The build: the addon's built-in hash must equal the source tree's (3.21); every row carries it.
  - Processes: a formal call runs a job's shards on FROZEN["workers"] processes (the full-load operating point);
    a dev call on DEV_PROCESSES (3, while other units build in parallel).
  - Progress: every Node harness writes its own progress lines (time, check, run_seed, done, target, mismatches,
    errors, rate_per_s, build_hash) to runs/phase-3/progress.jsonl every 60 s; a job whose harness has none gets
    heartbeat lines from here, and the call itself writes a line every 60 s (check "verify phase-3"). 3.0c checks
    the lines of every job longer than 300 s.
  - Power and heat: every check runs inside an EnvLogger (pmset -g batt and the thermal state every 30 s). A run on
    battery counts; it is only logged.
  - Attempts: every formal check's result is appended to runs/phase-3/attempts.json; a failed formal result is an
    attempt until the independent reviewer classifies it (classify()); a check with 3 counted attempts refuses to
    run again (stop and ask).
  - Progress reviews: a formal call longer than 4 hours appends a short review to docs/verification/phase-3.md
    every 4 hours (a dev call writes it to DIR/progress-reviews.md).
  - Checks whose code a later unit builds fail loudly as "not built yet" behind their own c_<id> function (never a
    pass); the unit that builds the code fills the function in.
"""
from __future__ import annotations

import concurrent.futures
import json
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

from vespasian.calc import manifest as manifestlib
from vespasian.calc import seeds as seedlib
from vespasian.calc.buildhash import build_hash, planted_hash
from vespasian.calc.progress import FIELDS as PROGRESS_FIELDS
from vespasian.calc.progress import ProgressWriter
from vespasian.calc.progress import read as read_progress
from vespasian.config import FROZEN, OPERATING_POINT, run_config
from vespasian.envlog import EnvLogger, snapshot
from vespasian.verify.thresholds3 import THRESHOLDS

ROOT = Path(__file__).resolve().parents[2]
RUNS_DIR = ROOT / "runs" / "phase-3"
DEV_DIR = RUNS_DIR / "dev"
REGISTER = RUNS_DIR / "seeds-dev.jsonl"
PROGRESS = RUNS_DIR / "progress.jsonl"
ATTEMPTS = RUNS_DIR / "attempts.json"
REPORT = ROOT / "docs" / "verification" / "phase-3.md"
MANIFEST = ROOT / "calc" / "manifest.json"
SOURCES = ROOT / "calc" / "data" / "sources.json"
ADDON = ROOT / "calc" / "target" / "release" / "vespasian_calc.node"
PLANTED_ADDON = ROOT / "calc" / "target" / "release" / "vespasian_calc_planted.node"
RUNNER = "engine/src/harness/calc_verify.js"

ENV_EVERY_S = 30          # power and heat inside every check (standing rule "Power, alerts, backup")
PROGRESS_EVERY_S = THRESHOLDS["3.0c"]["progress_every_s"]   # 60 s: progress lines of long runs (3.0c)
REVIEW_EVERY_S = 4 * 3600  # progress review in the report (standing rule "Periodic review instead of time caps")
DEV_PROCESSES = 3          # parallel units build at the same time (user decision 2026-12-15, second round)
MAX_ATTEMPTS = 3           # [A1]
T = THRESHOLDS

# Every check id, in report order (docs/verification/phase-3.md, "Every check"), with a short title.
CHECKS: tuple[tuple[str, str], ...] = (
    ("3.0a", "Frozen settings asserted by every run (format, Showdown commit, workers, transport, operating point, F)"),
    ("3.0b", "Fresh seeds: no formal seed in the development register or among the fast tests' fixed seeds"),
    ("3.0c", "Long runs are watched: progress lines every 60 s, no gap over 300 s"),
    ("3.0d", "Production path: every formal comparison through the state reader, pack and the napi-rs binding"),
    ("3.0e", "The fact path loads no reference, no Smogon calculator, no Showdown damage code"),
    ("3.1a", "Scenario suite: >= 150 scenarios, every category, 100% exact through the binding"),
    ("3.1b", "Coverage from the handler table: every required entry in a scenario or 'not computed'"),
    ("3.1c", "Every 'not affecting' row has its reason, confirmed by an independent reviewer"),
    ("3.1d", "Every scenario's committed values equal a fresh run of the reference"),
    ("3.2a", ">= 20,000 real-game attacks: 16 + 16 values equal the reference, 0 mismatches"),
    ("3.2b", "The damage dealt in the game's own log is one of the values: 100%"),
    ("3.2c", "The values after Showdown's damage step equal the reference's: 100%"),
    ("3.2d", "Every pool entry is attacker and target in >= 1 compared attack"),
    ("3.3", "Guaranteed ranges without the spread contain the true-spread result: 100% of >= 20,000"),
    ("3.4a", "Effective speed equals Showdown's on >= 20,000 real-game turns"),
    ("3.4b", "Predicted order matches the order moved: 100% of computed cases"),
    ("3.4c", ">= 1,000,000 generated speed situations: 0 mismatches"),
    ("3.4d", "Named speed scenarios pass"),
    ("3.5a", "'Certain KO' => fainted: 100%"),
    ("3.5b", "'No KO possible' => survived: 100%"),
    ("3.5c", "Type effectiveness equals Showdown's for every type against every pool Pokemon and Mega form"),
    ("3.5d", "Accuracy equals Showdown's for every sampled move: 100%"),
    ("3.5e", "Every listed survive-at-1-HP effect has a passing scripted test"),
    ("3.6a", "Battle and random-number state unchanged by a fact computation: 10,000 checks"),
    ("3.6b", "500 games with facts on and off give identical logs"),
    ("3.6c", "0 battle copies and 0 damage-code calls in production play (500 games)"),
    ("3.7", "Uncached facts throughput >= F = 800 decisions/s, 8 workers, 10 minutes, started cool"),
    ("3.8", "Max-damage bot on the verified calculator, frozen as yardstick v1 (verify phase-3-bot)"),
    ("3.9a", "Every C10 fact group present and right on >= 40 scripted positions"),
    ("3.9b", ">= 5,000 what-if facts per group equal the copy-battle result"),
    ("3.10a", "Buckets: 10-20 per row, a partition, weights sum to 1"),
    ("3.10b", ">= 20,000 pairs: probabilities in [0, 1], consistent with ranges, recomputed independently"),
    ("3.11a", ">= 5,000 games: the true spread's bucket is never ruled out"),
    ("3.11b", "Unusual spreads: the guaranteed range contains the truth"),
    ("3.11c", "Contradicted buckets reset to the usage prior"),
    ("3.11d", ">= 30 named narrowing scenarios pass"),
    ("3.11e", "200 pairs differing only in the unobserved give identical odds"),
    ("3.11f", "Narrowing never changes the guaranteed range"),
    ("3.11g", "Average buckets remaining by turn (information only)"),
    ("3.12a", "Every fact carries the 'not computed' marker"),
    ("3.12b", "A 'not computed' fact carries the neutral value only"),
    ("3.12c", "Facts against a possible Illusion are 'not computed'"),
    ("3.12d", "'Not computed' share of 3.2's attacks <= 1% (Illusion-only apart), causes listed"),
    ("3.13a", "The harness fails against a stub calculator"),
    ("3.13b", ">= 20 planted errors, each caught by the suite"),
    ("3.13c", "The reference forces only the roll and the crit and leaves the live battle unchanged: 10,000 checks"),
    ("3.13d", "A comparison counts only with all 32 values; a skipped or errored one fails the run"),
    ("3.14a", ">= 5,000,000 generated situations through the production path: 0 mismatches"),
    ("3.14b", "Every ported handler-table row active in >= 2,000 compared situations"),
    ("3.14c", ">= 30% of situations have three or more modifiers active"),
    ("3.14d", ">= 500,000 situations with every batched spread guess compared"),
    ("3.14e", "Every value the generator varies occurs in >= 1,000 situations"),
    ("3.15a", ">= 100,000 decision points and every scenario state: the input equals the battle field by field"),
    ("3.15b", "A battle rebuilt from the input alone gives the same reference values: 100%"),
    ("3.15c", "Every battle field a ported handler reads is in the input"),
    ("3.15d", "200 pairs differing only in the unshown give identical input"),
    ("3.16a", "Bucket damage and speed equal the reference with that spread: 100%"),
    ("3.16b", "Every probability equals the independent recompute (1e-6)"),
    ("3.16c", "Ruled-out buckets equal those ruled out with the reference's values: 100%"),
    ("3.17a", "1,000 games: 0 extra processes, 0 battle-state messages for facts"),
    ("3.17b", "The scenario suite passes as plain Rust tests with values identical to the binding's"),
    ("3.17c", "Same input, same output across 3 runs and 8 workers (100,000 decisions)"),
    ("3.17d", "A worker that fails to load the calculator stops with a clear message"),
    ("3.17e", "Every check ran through the napi-rs native addon"),
    ("3.18", "Caching only if 3.7 misses F, and only if identical"),
    ("3.19a", "A worker refuses facts on an altered Showdown checksum"),
    ("3.19b", "A worker refuses facts on an altered Showdown commit"),
    ("3.19c", "The manifest is written only by a full passing formal call"),
    ("3.19d", "The port list names every Showdown file a ported row (and the core and speed code) came from"),
    ("3.20a", "cargo build --release --locked with the Homebrew Rust; Cargo.lock committed"),
    ("3.20b", "No toolchain file, no command that installs, upgrades or removes Rust"),
    ("3.20c", "Crates and build output inside the project; ~/.cargo unchanged by a clean build"),
    ("3.20d", "rustc and cargo versions unchanged"),
    ("3.21", "Every formal result carries one build hash, the build the workers load"),
    ("reg", "Whole fast suite passes (target under 5 minutes)"),
    ("exit", "After cleanup: runs/phase-3/ gone and git status clean"),
)
CHECK_IDS = tuple(c for c, _ in CHECKS)
TITLES = dict(CHECKS)
BOT_ONLY = ("3.8",)
VERIFY_IDS = tuple(c for c in CHECK_IDS if c not in BOT_ONLY)
# The fast tests of check 3.8 (engine/test/calc_bot.test.js), named "3.8 ...". The plan switches the bot only after
# 3.1-3.21 have passed (plan 3.8; order of work step 9; U14), so they cannot pass inside the formal call: `reg` runs
# the whole fast suite with exactly these tests left out (Node's --test-skip-pattern) and `verify phase-3-bot` runs
# them (decisions.md, "Made during build", row "Phase 3 verify: the 3.8 tests run in 3.8, not in reg").
BOT_TEST_PATTERN = r"^3\.8 "
# The preflight gate of a formal call (decisions.md, "Made during build", row "Phase 3 verify: preflight gate"):
# every check that uses no seed and is judged in seconds to a few minutes, run with its formal code and marks before
# the long run starts. Not 3.7 or 3.18 (a timed measurement, and the check decided by it), nothing seeded (that
# would use the formal call's seeds), not the summaries of the whole call (3.0b-d, 3.21: 3.0b and 3.21's build hash
# are refused earlier, in run() and preflight()). 3.0a goes after the Node jobs (it reads their frozen values) and
# reg last (it is the slowest, about 5 minutes).
PREFLIGHT_IDS = ("3.20a", "3.20b", "3.20d", "3.0e", "3.1b", "3.1c", "3.15c", "3.19d", "3.10a", "3.13a", "3.13d",
                 "3.17d", "3.19a", "3.19b", "3.19c", "3.5e", "3.1a", "3.1d", "3.17b", "3.17e", "3.4d", "3.5c",
                 "3.11d", "3.20c", "3.0a", "reg")
# Run first (hygiene and the build, before anything is timed or compared) and last (the summaries of the call)
FIRST = ("3.20a", "3.20b", "3.20c", "3.20d", "3.7", "3.18")
LAST = ("3.0a", "3.0b", "3.0c", "3.0d", "3.21", "reg", "exit")

# Checks whose code a later unit builds (parallel mode, U13). Each has its own c_<id> function below that fails
# loudly until that unit fills it in; the unit removes its ids from here.
NOT_BUILT: dict[str, str] = {}  # U12 built 3.7 and 3.18, the last two
# U10's checks (3.0e, 3.5a/b/e, 3.6a-c, 3.9a/b, 3.12a-c, 3.17a/c) are built (the fact groups unit).
# Built by U9 (3.4a-d) and U11 (3.3, 3.10a/b, 3.11a-g, 3.14d, 3.16a-c); joined to this command at their merge
# (decisions.md, "Made during build", row "Phase 3 merge 2: U9's and U11's checks in verify phase-3").

# Formal counts (thresholds3.py) and development counts. A count mark is applied to the asked count in a dev call.
FORMAL = {
    "games_attacks": T["3.2a"]["min_attacks"], "games_per_shard": 50, "games_max_pool_batches": 3,
    "reference_checks": T["3.13c"]["min_checks"],
    "diff_n": T["3.14a"]["min_situations"], "diff_chunk": 50_000,
    "state_points": T["3.15a"]["min_points"],
    "pairs": T["3.15d"]["pairs"], "pairs_plant": 30,
    "planted_diff_n": 300,
    # merge of U9, U11 and U13
    "games_min_turns": T["3.4a"]["min_turns"], "games_min_ranges": T["3.3"]["min_samples"],
    "guesses_n": T["3.14d"]["min_situations_all_guesses"],
    "speed_n": T["3.4c"]["min_situations"], "speed_chunk": 50_000, "speed_guesses_n": T["3.16a"]["min_generated"],
    "narrow_games": T["3.11a"]["min_games"], "narrow_per_shard": 25,
    "view_pairs": T["3.11e"]["pairs"], "view_pairs_plant": 30,
    # U10
    "facts_positions": T["3.9a"]["min_positions"], "whatif_per_group": T["3.9b"]["min_per_group"],
    "state_checks": T["3.6a"]["min_checks"], "purity_games": T["3.6b"]["games"], "process_games": T["3.17a"]["games"],
    "det_decisions": T["3.17c"]["decisions"], "det_common": 200,
    # U12: 3.7's equivalence condition (the Rust fact assembly equals the U10/U11 JavaScript form): about 20,000
    # decision views (each decision from the narrowed view and with the true spreads); not a plan mark, so no
    # count mark applies (decisions.md, "Made during build", row "Phase 3 U12 fact assembly in Rust")
    "rustfacts_games": 400,
}
DEV = {
    "games_attacks": 1, "games_per_shard": 27, "games_max_pool_batches": 0,
    "reference_checks": 300,
    # U13 finish: 15,000 (was 3,000) so the scaled 3.14b mark (2,000 x 15,000 / 5,000,000 = 6) is not decided by
    # chance for the rarest rows (about 20 expected); still a development count, not a mark
    "diff_n": 15000, "diff_chunk": 5000,
    "state_points": 1500,
    "pairs": 40, "pairs_plant": 10,
    "planted_diff_n": 300,
    "games_min_turns": 1, "games_min_ranges": 1,
    "guesses_n": 600,
    "speed_n": 3000, "speed_chunk": 1000, "speed_guesses_n": 600,
    "narrow_games": 30, "narrow_per_shard": 10,
    "view_pairs": 20, "view_pairs_plant": 5,
    "facts_positions": 12, "whatif_per_group": 1,
    "state_checks": 300, "purity_games": 9, "process_games": 9,
    "det_decisions": 600, "det_common": 30,
    "speed_minutes": 2, "speed_warmup_s": 20, "speed_sample_s": 15,
    "rustfacts_games": 6,
}


# 3.9b: the threshold file's group names and the real-game harness's keys
WHATIF_KEYS = {"bench": "bench", "their_nonactive": "theirNonActive", "own_mega": "ownMega", "their_mega": "theirMega",
               "preview": "preview"}


class Refused(RuntimeError):
    """The command refuses to start (exit 2): stale build, seed reuse, attempts used up, a wrong option."""


class UnknownCheck(ValueError):
    pass


class BotOnly(UnknownCheck):
    """3.8, asked of `verify phase-3 --only` (it is run by `verify phase-3-bot`)."""


class JobError(RuntimeError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _log(msg: str) -> None:
    print(f"[verify phase-3 {datetime.now().strftime('%H:%M:%S')}] {msg}", file=sys.stderr, flush=True)


def _jsonable(x):
    return json.loads(json.dumps(x, default=lambda o: list(o) if isinstance(o, (tuple, set, frozenset)) else str(o)))


def git_info() -> dict:
    def g(*a):
        p = subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True)
        return p.stdout.strip() if p.returncode == 0 else None
    status = g("status", "--porcelain")
    return {"head": g("rev-parse", "HEAD"), "branch": g("rev-parse", "--abbrev-ref", "HEAD"),
            "dirty": bool(status), "status_lines": len(status.splitlines()) if status else 0}


def env_summary(records: list[dict], log_path: Path | None = None) -> dict:
    ts = [datetime.fromisoformat(r["at"]).timestamp() for r in records if r.get("at")]
    gaps = [b - a for a, b in zip(ts, ts[1:])]
    thermal: dict[str, int] = {}
    for r in records:
        thermal[str(r.get("thermal_state"))] = thermal.get(str(r.get("thermal_state")), 0) + 1
    trim = lambda r: {k: r.get(k) for k in ("at", "thermal_state", "ac", "low_power_mode", "pmset_batt")}  # noqa: E731
    return {"snapshots": len(records), "max_gap_s": round(max(gaps), 3) if gaps else None,
            "all_on_ac": all(r.get("ac") for r in records) if records else None,
            "on_battery": any(not r.get("ac") for r in records), "thermal_states": thermal,
            "first": trim(records[0]) if records else None, "last": trim(records[-1]) if records else None,
            "log": str(log_path) if log_path else None}


def embedded_hash(addon: Path) -> str | None:
    if not Path(addon).exists():
        return None
    code = "process.stdout.write(require(process.argv[1]).buildHash())"
    p = subprocess.run(["node", "-e", code, str(addon)], capture_output=True, text=True)
    return p.stdout.strip() if p.returncode == 0 else None


def build_state() -> dict:
    src = build_hash(ROOT)
    return {"source_hash": src, "addon": str(ADDON.relative_to(ROOT)), "addon_hash": embedded_hash(ADDON),
            "planted_addon": str(PLANTED_ADDON.relative_to(ROOT)), "planted_hash": embedded_hash(PLANTED_ADDON),
            "planted_expected": planted_hash(src)}


_SEED_PATTERNS = (r"\bseed\s*[:=]\s*(\d+)", r"--seed['\",\s]+(\d+)", r"[sS]eed\s*=\s*(\d+)", r"\bseed',\s*(\d+)",
                  r"Seed\((\d+)\)", r"seeds?\s*:\s*\[([\d,\s]+)\]")


def fast_test_seeds() -> set[int]:
    """Every fixed seed the fast tests (and the harness defaults they rely on) use, read from their source (3.0b):
    tests/**/*.py, engine/test/**/*.js and engine/src/harness/calc_*.js."""
    files = [*ROOT.glob("tests/**/*.py"), *ROOT.glob("engine/test/**/*.js"), *ROOT.glob("engine/src/harness/calc_*.js")]
    out: set[int] = set()
    for f in files:
        text = f.read_text(errors="replace")
        for pat in _SEED_PATTERNS:
            for m in re.finditer(pat, text):
                for x in re.findall(r"\d+", m.group(1)):
                    out.add(int(x))
    return out


# ----------------------------------------------------------------------------------------------- attempts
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
        {"run_seed": rec.get("run_seed"), "build_hash": rec.get("build_hash"), "status": rec.get("status"),
         "started": rec.get("started"), "finished": rec.get("finished"), "classification": None, "reviewer": None})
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


# -------------------------------------------------------------------------------------------- progress
class Heartbeat:
    """Progress lines for a job whose harness writes none (and for the call itself): one at the start, one every
    60 s, a last one at the end (3.0c)."""

    def __init__(self, path, check, run_seed, target, build_hash_, done_fn=lambda: 0, counts_fn=lambda: (0, 0)):
        self.w = ProgressWriter(path, check, run_seed, target, build_hash_, every_s=PROGRESS_EVERY_S)
        self.done_fn, self.counts_fn = done_fn, counts_fn
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._loop, daemon=True)

    def _loop(self):
        while not self._stop.is_set():
            m, e = self.counts_fn()
            self.w.update(self.done_fn(), mismatches=m, errors=e)
            self._stop.wait(5)

    def __enter__(self):
        self._t.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._t.join()
        m, e = self.counts_fn()
        self.w.close(self.done_fn(), mismatches=m, errors=e)
        return False


def watched_window(lines: list[dict], started: float, ended: float, max_gap_s: float) -> tuple[bool, list[str]]:
    """vespasian.calc.progress.watched, on the lines of one job (one check name and seed, inside its time)."""
    reasons = []
    if not lines:
        return False, ["no progress line"]
    for x in lines:
        missing = [k for k in PROGRESS_FIELDS if k not in x]
        if missing:
            reasons.append(f"a line lacks {missing}")
            break
    times = sorted(float(x["time"]) for x in lines)
    if times[0] - started > max_gap_s:
        reasons.append(f"first line {times[0] - started:.0f} s after the start")
    for a, b in zip(times, times[1:]):
        if b - a > max_gap_s:
            reasons.append(f"gap of {b - a:.0f} s between lines")
    if ended - times[-1] > max_gap_s:
        reasons.append(f"last line {ended - times[-1]:.0f} s before the end")
    return not reasons, reasons


# ------------------------------------------------------------------------------------------- merging
def _add(dst: dict, src: dict | None) -> None:
    for k, v in (src or {}).items():
        dst[k] = dst.get(k, 0) + v


def _deep_sum(dst: dict, src: dict | None, cap: int = 30) -> dict:
    """Adds src into dst: numbers summed, dicts merged the same way, lists (examples) joined up to `cap` items;
    booleans and strings are kept from the first part."""
    for k, v in (src or {}).items():
        if isinstance(v, bool) or isinstance(v, str) or v is None:
            dst.setdefault(k, v)
        elif isinstance(v, (int, float)):
            dst[k] = dst.get(k, 0) + v
        elif isinstance(v, dict):
            _deep_sum(dst.setdefault(k, {}), v, cap)
        elif isinstance(v, list):
            cur = dst.setdefault(k, [])
            cur += v[: max(0, cap - len(cur))]
    return dst


def _median(xs: list) -> float | None:
    xs = sorted(x for x in xs if x is not None)
    return xs[len(xs) >> 1] if xs else None


def merge_games(parts: list[dict]) -> dict:
    a = {"compared": 0, "mismatches": 0, "notComputed": 0, "uncounted": 0, "errors": 0, "actualAmong": 0,
         "actual": {"compared": 0, "among": 0, "notObserved": 0, "examples": []}, "notComputedCauses": {},
         "examples": []}
    dealt = {"compared": 0, "mismatches": 0, "uncounted": 0, "examples": []}
    acc = {"compared": 0, "mismatches": 0, "examples": []}
    pool = {"asAttacker": {}, "asTarget": {}}
    ill = {"only": 0, "alsoOther": 0, "otherCauses": {}}
    games = 0
    for p in parts:
        games += p["games"]
        pa = p["attacks"]
        for k in ("compared", "mismatches", "notComputed", "uncounted", "errors", "actualAmong"):
            a[k] += pa[k]
        for k in ("compared", "among", "notObserved"):
            a["actual"][k] += pa["actual"][k]
        a["actual"]["examples"] += pa["actual"]["examples"][: max(0, 20 - len(a["actual"]["examples"]))]
        a["examples"] += pa["examples"][: max(0, 50 - len(a["examples"]))]
        _add(a["notComputedCauses"], pa["notComputedCauses"])
        for k in ("compared", "mismatches", "uncounted"):
            dealt[k] += p["dealt"][k]
        dealt["examples"] += p["dealt"]["examples"][: max(0, 20 - len(dealt["examples"]))]
        for k in ("compared", "mismatches"):
            acc[k] += p["accuracy"][k]
        acc["examples"] += p["accuracy"]["examples"][: max(0, 20 - len(acc["examples"]))]
        _add(pool["asAttacker"], p["pool"]["asAttacker"])
        _add(pool["asTarget"], p["pool"]["asTarget"])
        ill["only"] += p.get("notComputedIllusionOnly", 0)
        other = p.get("notComputedIllusionAlsoOther") or {}
        ill["alsoOther"] += other.get("count", 0)
        _add(ill["otherCauses"], other.get("causes"))
    total = a["compared"] + a["notComputed"]
    return {"games": games, "attacks": a, "dealt": dealt, "accuracy": acc, "pool": pool,
            "poolList": parts[0].get("poolList", []) if parts else [],
            "notComputedShare": a["notComputed"] / total if total else 0.0,
            "notComputedIllusionOnly": ill["only"],
            "notComputedIllusionAlsoOther": {"count": ill["alsoOther"], "causes": ill["otherCauses"]},
            "notComputedCapShare": (a["notComputed"] - ill["only"]) / total if total else 0.0,
            "notBuilt": parts[0].get("notBuilt", []) if parts else [], "shards": len(parts),
            # merge of U9, U11 and U13: 3.4a speed, 3.4b order (U9) and 3.3 ranges (U11), summed over the shards
            # (turns: each shard's games are its own, so the counts add); the median range width is information
            # only, given as the median of the shards' medians
            "speed": _merge_sub(parts, "speed"), "order": _merge_sub(parts, "order"),
            # U10: 3.5a/b KO flags and 3.9b what-if facts, summed over the shards
            "ko": _merge_sub(parts, "ko"), "whatif": _merge_sub(parts, "whatif"),
            "whatifErrors": sum(p.get("whatifErrors", 0) for p in parts),
            "ranges": {**_merge_sub(parts, "ranges", drop=("medianWidth",)),
                       "medianWidth": _median([(p.get("ranges") or {}).get("medianWidth") for p in parts]),
                       "medianWidthOf": "the median of the shards' median widths (information only)"},
            "speedPassed": bool(parts) and all(p.get("speedPassed") for p in parts)}


def _merge_sub(parts: list[dict], key: str, drop: tuple = ()) -> dict:
    out: dict = {}
    for p in parts:
        sub = p.get(key)
        if sub is None:
            raise JobError(f"the real-game run gave no {key!r} summary (not built?)")
        _deep_sum(out, {k: v for k, v in sub.items() if k not in drop})
    return out


def merge_narrow(parts: list[dict]) -> dict:
    """3.10b, 3.11, 3.16 (U11): the narrowing runs' summaries summed. bucketsByTurn (3.11g, information only) is
    the shards' averages per turn weighted by their games."""
    out: dict = {}
    by_turn: dict = {}
    for p in parts:
        _deep_sum(out, {k: v for k, v in p.items() if k not in ("bucketsByTurn", "passed", "calc", "frozen", "teams",
                                                                    "ranges")})
        _deep_sum(out.setdefault("ranges", {}), {k: v for k, v in (p.get("ranges") or {}).items() if k != "medianWidth"})
        for t, avg in (p.get("bucketsByTurn") or {}).items():
            e = by_turn.setdefault(t, [0.0, 0])
            e[0] += avg * p["games"]
            e[1] += p["games"]
    out["bucketsByTurn"] = {t: e[0] / e[1] for t, e in sorted(by_turn.items(), key=lambda x: int(x[0])) if e[1]}
    out["ranges"]["medianWidth"] = _median([(p.get("ranges") or {}).get("medianWidth") for p in parts])
    out["shards"] = len(parts)
    out["shardsPassed"] = sum(1 for p in parts if p.get("passed"))
    return out


def merge_diff(parts: list[dict]) -> dict:
    out = {"compared": 0, "mismatches": 0, "uncounted": 0, "errors": 0, "notComputed": 0, "otherRandom": 0,
           "redraws": 0, "valueErrors": 0, "situations": 0, "threePlus": 0, "notComputedCauses": {}, "perHandler": {},
           "perHandlerComputed": {}, "dimensions": {}, "redrawReasons": {}, "values": {}, "examples": [],
           "paths": sorted({p.get("path") for p in parts}), "chunks": len(parts)}
    for p in parts:
        for k in ("compared", "mismatches", "uncounted", "errors", "notComputed", "otherRandom", "redraws", "valueErrors"):
            out[k] += p.get(k, 0)
        for f in ("notComputedCauses", "perHandler", "perHandlerComputed", "dimensions", "redrawReasons", "values"):
            _add(out[f], p.get(f))
        # as engine/tools/calc_differential.js merges: the share times the chunk's count (exact when every
        # situation of the chunk was built; a situation that could not be built is an error and fails the run)
        out["threePlus"] += round(p["threePlusShare"] * p["n"])
        out["situations"] += p["n"]
        for e in p.get("examples", []):
            if len(out["examples"]) < 50 and e.get("type") != "notComputed":
                out["examples"].append(e)
    out["threePlusShare"] = out["threePlus"] / out["situations"] if out["situations"] else 0.0
    out["portedRows"] = parts[0].get("portedRows", []) if parts else []
    out["speedOnlyRows"] = parts[0].get("speedOnlyRows", []) if parts else []
    return out


def merge_state(parts: list[dict]) -> dict:
    out = {"points": 0, "bySeat": {}, "byKind": {}, "games": 0, "readerChanged": 0, "fieldMismatches": 0,
           "fieldMismatchPoints": 0, "packMismatches": 0, "illusionSideReads": 0, "errors": 0,
           "roundTrip": {}, "examples": [], "shards": len(parts)}
    for p in parts:
        for k in ("points", "games", "readerChanged", "fieldMismatches", "fieldMismatchPoints", "packMismatches",
                  "illusionSideReads", "errors"):
            out[k] += p.get(k, 0)
        _add(out["bySeat"], p.get("bySeat"))
        _add(out["byKind"], p.get("byKind"))
        _add(out["roundTrip"], p.get("roundTrip"))
        out["examples"] += (p.get("examples") or [])[: max(0, 30 - len(out["examples"]))]
    return out


def merge_reference(parts: list[dict]) -> dict:
    keys = ("checks", "liveUnchanged", "otherRandomZero", "forcingCompared", "forcingAgree", "forcingSkipped", "errors",
            "positions", "games")
    out = {k: sum(p.get(k, 0) for p in parts) for k in keys}
    out["otherRandomCases"] = sum(len(p["otherRandomCases"]) if isinstance(p.get("otherRandomCases"), list)
                                  else p.get("otherRandomCases", 0) for p in parts)
    out["examples"] = [e for p in parts for e in (p.get("examples") or [])][:30]
    out["shards"] = len(parts)
    # the reference's forced-order walk over Showdown's tie shuffles (U13 finish)
    out["tieCases"] = sum(p.get("tieCases", 0) for p in parts)
    out["tiesDisagree"] = sum(p.get("tiesDisagree", 0) for p in parts)
    out["tieOrdersMax"] = max([p.get("tieOrdersMax", 1) for p in parts] or [1])
    # every other random draw walked by the reference (user decision, decisions.md row "Phase 3 3.13c: random draws
    # other than the damage roll, critical hit and tie order", Option A)
    for k in ("walkedCases", "passedByProof", "passedNotComputed", "randomComputed"):
        out[k] = sum(p.get(k, 0) for p in parts)
    out["otherOutcomesMax"] = max([p.get("otherOutcomesMax", 1) for p in parts] or [1])
    for k in ("notComputedCauses", "randomEffects"):
        merged: dict = {}
        for p in parts:
            for c, n in (p.get(k) or {}).items():
                merged[c] = merged.get(c, 0) + n
        out[k] = merged
    return out


def reference_note(r: dict) -> str:
    """3.13c's separate line (user decision): checks passed by proof that another random draw does not change the
    answer, and checks passed only as 'not computed' because it does, with their causes."""
    causes = "; ".join(f"{n} x {c[:100]}" for c, n in sorted((r.get("notComputedCauses") or {}).items()))
    effects = ", ".join(f"{e} {n}" for e, n in sorted((r.get("randomEffects") or {}).items()))
    return (f"other random draws: {r.get('walkedCases', 0)} of {r.get('checks', 0)} checks had one (by effect: "
            f"{effects or 'none'}); {r.get('passedByProof', 0)} passed by proof (every outcome gave the same answer); "
            f"{r.get('passedNotComputed', 0)} passed only as 'not computed' (outcomes differ; causes: {causes or 'none'}); "
            f"{r.get('randomComputed', 0)} failed (outcomes differ but the calculator gave a value)")


# ------------------------------------------------------------------------------------------- the checks
def _res(ok: bool, measured, counts=None, artifacts=None, note: str | None = None) -> dict:
    out = {"ok": bool(ok), "measured": measured, "counts": counts or {}, "artifacts": artifacts or {}}
    if note:
        out["note"] = note  # a separate line in the call's output and verify.json (e.g. 3.13c's 'not computed' line)
    return out


class Phase3:
    def __init__(self, out_dir: Path, run_seed: int, formal: bool, build: dict):
        self.out = Path(out_dir)
        self.progress = self.out / "progress.jsonl"   # runs/phase-3/progress.jsonl for a formal call
        self.run_seed = int(run_seed)
        self.formal = formal
        self.n = dict(FORMAL if formal else DEV)
        self.processes = FROZEN["workers"] if formal else DEV_PROCESSES
        self.build = build
        self.bh = build["source_hash"]
        self.cache: dict[str, object] = {}
        self.jobs: list[dict] = []          # every Node job of this call (3.0a, 3.0c, 3.0d)
        self.seeds: dict[str, int] = {}     # every seed this call used, by name (3.0b)
        self.taken = (seedlib.SeedRegister(REGISTER).used_all() | fast_test_seeds()) if formal else set()
        self.seen = {"mismatches": 0, "errors": 0}
        self.lock = threading.Lock()
        self.used: set[str] = set()

    # ---- seeds ----------------------------------------------------------------------------------------
    def seed_for(self, name: str, shard: int = 0) -> int:
        """Formal: derived from the run seed by name, refused if used before (3.0b). Dev: run seed + shard."""
        if not self.formal:
            s = self.run_seed + shard
        else:
            s = seedlib.derive(self.run_seed, name)
            if s in self.taken:
                raise seedlib.SeedReused(f"seed {s} derived for {name!r} was already used in development or by a fast test")
        self.seeds[name] = s
        return s

    def count_mark(self, cid: str, key: str, asked: int) -> int:
        """The count a check needs: the formal mark, or in a dev call the asked count."""
        return T[cid][key] if self.formal else asked

    # ---- running Node jobs ----------------------------------------------------------------------------
    def node_job(self, job: str, args: dict, *, name: str, seed: int | None, progress_check: str | None = None,
                 native: bool = False, target: int = 1) -> dict:
        argv = ["node", RUNNER, "--job", job]
        for k, v in args.items():
            argv += [f"--{k}", str(v)]
        if seed is not None:
            argv += ["--seed", str(seed)]
        check = progress_check or name
        if native:
            argv += ["--progressPath", str(self.progress), "--check", check, "--progressEveryS", str(PROGRESS_EVERY_S)]
        logf = self.out / "logs" / (re.sub(r"[^A-Za-z0-9_.-]+", "_", name) + ".log")
        logf.parent.mkdir(parents=True, exist_ok=True)
        started = time.time()
        done = {"v": 0}
        hb = None if native else Heartbeat(self.progress, check, seed, target, self.bh, done_fn=lambda: done["v"])
        try:
            if hb:
                hb.__enter__()
            p = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True)
            done["v"] = target if p.returncode == 0 else 0
        finally:
            if hb:
                hb.__exit__(None, None, None)
        ended = time.time()
        logf.write_text(f"$ {' '.join(argv)}\n--- exit {p.returncode}\n--- stderr\n{p.stderr}\n--- stdout (tail)\n"
                        f"{(p.stdout or '')[-4000:]}\n")
        rec = {"name": name, "job": job, "seed": seed, "progress_check": check, "native_progress": native,
               "started": started, "ended": ended, "seconds": round(ended - started, 2), "returncode": p.returncode,
               "log": str(logf.relative_to(ROOT)) if logf.is_relative_to(ROOT) else str(logf)}
        lines = [ln for ln in (p.stdout or "").splitlines() if ln.strip().startswith("{")]
        if p.returncode != 0 or not lines:
            rec["error"] = (p.stderr or "")[-2000:]
            with self.lock:
                self.jobs.append(rec)
                self.seen["errors"] += 1
            raise JobError(f"{' '.join(argv)} failed (exit {p.returncode}): {(p.stderr or '')[-1500:]}")
        result = json.loads(lines[-1])
        rec["frozen"] = result.get("frozen")
        rec["calc"] = result.get("calc")
        with self.lock:
            self.jobs.append(rec)
        return result

    def parallel(self, calls: list) -> list[dict]:
        """Runs node_job calls (each a dict of node_job's arguments) on self.processes processes, in order of
        results; a failed call fails the whole job (never dropped)."""
        with concurrent.futures.ThreadPoolExecutor(max_workers=self.processes) as ex:
            futs = [ex.submit(lambda c=c: self.node_job(**c)) for c in calls]
            return [f.result() for f in futs]

    def py_task(self, name: str, fn):
        """Work done here rather than in a Node job (cargo, the build, the fast suite): heartbeat progress lines
        while it runs, and a job record (3.0c)."""
        started = time.time()
        rec = {"name": name, "job": "python", "seed": None, "progress_check": name, "native_progress": False,
               "started": started}
        try:
            with Heartbeat(self.progress, name, None, 1, self.bh):
                return fn()
        finally:
            rec["ended"] = time.time()
            rec["seconds"] = round(rec["ended"] - started, 2)
            with self.lock:
                self.jobs.append(rec)

    def shared(self, key: str, fn):
        """A shared run, made once per call (several checks read the same run)."""
        self.used.add(key)
        if key not in self.cache:
            _log(f"  run {key} ...")
            t = time.monotonic()
            self.cache[key] = fn()
            _log(f"  run {key} done in {time.monotonic() - t:.0f} s")
        return self.cache[key]

    @staticmethod
    def node_tests(files: list[str], pattern: str) -> dict:
        argv = ["node", "--test", "--test-reporter=tap", f"--test-name-pattern={pattern}", *files]
        p = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True)
        passed, failed = [], []
        for m in re.finditer(r"^\s*(not ok|ok) \d+ - (.*?)(?: # (SKIP|TODO).*)?$", p.stdout or "", re.M):
            if m.group(3):
                continue
            (failed if m.group(1) == "not ok" else passed).append(m.group(2))
        passed = [x for x in passed if re.search(pattern, x)]
        return {"command": " ".join(argv), "returncode": p.returncode, "tests": len(passed) + len(failed),
                "pass": len(passed), "fail": len(failed), "passed": passed, "failed": failed,
                "ok": p.returncode == 0 and not failed and bool(passed),
                "tail": (p.stdout or "")[-2500:] if failed or p.returncode else None}

    def pytest(self, name: str, *nodeids: str) -> dict:
        import xml.etree.ElementTree as ET
        xml = self.out / "logs" / (re.sub(r"[^A-Za-z0-9_.-]+", "_", name) + ".junit.xml")
        xml.parent.mkdir(parents=True, exist_ok=True)
        argv = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", f"--junitxml={xml}", *nodeids]
        p = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True)
        tail = ((p.stdout or "") + (p.stderr or ""))[-2500:]
        counts = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
        if xml.exists():
            root = ET.parse(xml).getroot()
            for suite in ([root] if root.tag == "testsuite" else root.findall("testsuite")):
                for k in counts:
                    counts[k] += int(suite.get(k, 0))
        passed = counts["tests"] - counts["failures"] - counts["errors"] - counts["skipped"]
        return {"command": "pytest " + " ".join(nodeids), "returncode": p.returncode, "passed": passed, **counts,
                "ok": p.returncode == 0 and passed > 0 and counts["failures"] == counts["errors"] == 0,
                "tail": tail if p.returncode else None}

    # ---- shared runs ----------------------------------------------------------------------------------
    def scenarios(self) -> dict:
        return self.shared("scenarios", lambda: self.node_job("scenarios", {}, name="3.1:scenarios", seed=None))

    def coverage(self) -> dict:
        return self.shared("coverage", lambda: self.node_job("coverage", {}, name="3.1:coverage", seed=None))

    def typechart(self) -> dict:
        return self.shared("typechart", lambda: self.node_job("typechart", {}, name="3.5c:typechart", seed=None))

    def binding(self) -> dict:
        return self.shared("binding", lambda: self.node_job("binding", {}, name="3.17e:binding", seed=None))

    def games(self) -> dict:
        def fn():
            parts: list[dict] = []
            batch = 0
            extra = 0
            while True:
                calls = []
                for k in range(self.processes):
                    name = f"3.2:games/b{batch}/s{k}"
                    calls.append({"job": "games", "args": {"games": self.n["games_per_shard"]}, "name": name,
                                  "seed": self.seed_for(name, shard=k), "progress_check": f"3.2/b{batch}/s{k}",
                                  "native": True})
                parts += self.parallel(calls)
                m = merge_games(parts)
                with self.lock:
                    self.seen["mismatches"] += sum(p["attacks"]["mismatches"] for p in parts[-len(calls):])
                if not self.formal:
                    break
                pool_done = all(m["pool"]["asAttacker"].get(x) and m["pool"]["asTarget"].get(x) for x in m["poolList"])
                # 3.2a's attacks, and (merge of U9, U11, U13) 3.4a's turns and 3.3's range samples, all at their counts
                # U10: 3.9b's what-if facts, every group at its count
                whatif_done = all((m["whatif"].get(WHATIF_KEYS[g]) or {}).get("compared", 0) >= self.n["whatif_per_group"]
                                  for g in T["3.9b"]["groups"])
                if (m["attacks"]["compared"] >= self.n["games_attacks"] and m["speed"]["turns"] >= self.n["games_min_turns"]
                        and m["ranges"]["samples"] >= self.n["games_min_ranges"] and whatif_done):
                    if pool_done or extra >= self.n["games_max_pool_batches"]:
                        break
                    extra += 1
                batch += 1
                if batch > 2000:
                    raise JobError("the real-game run made 2,000 batches without reaching its counts; it is stuck")
            return m
        return self.shared("games", fn)

    def reference(self) -> dict:
        def fn():
            per = -(-self.n["reference_checks"] // self.processes)
            calls = []
            for k in range(self.processes):
                name = f"3.13c:reference/s{k}"
                calls.append({"job": "reference", "args": {"checks": per, "buildHash": self.bh}, "name": name,
                              "seed": self.seed_for(name, shard=k), "progress_check": f"3.13c/s{k}", "native": True})
            return merge_reference(self.parallel(calls))
        return self.shared("reference", fn)

    def planted(self) -> dict:
        def fn():
            name = "3.13b:planted"
            return self.node_job("planted", {"n": self.n["planted_diff_n"]}, name=name, seed=self.seed_for(name))
        return self.shared("planted", fn)

    def diff(self) -> dict:
        def fn():
            n, chunk = self.n["diff_n"], self.n["diff_chunk"]
            seed = self.seed_for("3.14:diff")
            calls = []
            gn = self.n["guesses_n"]  # 3.14d: the first guesses_n situations compare every batched spread guess
            for start in range(0, n, chunk):
                size = min(chunk, n - start)
                guesses = max(0, min(size, gn - start))
                calls.append({"job": "diff", "args": {"n": size, "start": start, "guesses": guesses},
                              "name": f"3.14:diff/{start}", "seed": seed, "progress_check": f"3.14a/{start}", "native": True})
            parts = self.parallel(calls)
            with self.lock:
                self.seen["mismatches"] += sum(p["mismatches"] for p in parts)
            m = merge_diff(parts)
            m["n"], m["seed"] = n, seed
            g = {"situations": 0, "compared": 0, "mismatches": 0, "notComputed": 0, "noGuess": 0, "staleSpeed": 0,
                 "examples": []}
            for c, p in zip(calls, parts):
                g["situations"] += c["args"]["guesses"]
                _deep_sum(g, {k: v for k, v in (p.get("guesses") or {}).items()}, cap=20)
            m["guesses"] = g
            return m
        return self.shared("diff", fn)

    def speeddiff(self) -> dict:
        """3.4c (U9) and 3.16a's generated bucket Speeds (merge): the differential generator's speed mode."""
        def fn():
            n, chunk = self.n["speed_n"], self.n["speed_chunk"]
            seed = self.seed_for("3.4c:speeddiff")
            gn = self.n["speed_guesses_n"]
            calls = []
            for start in range(0, n, chunk):
                size = min(chunk, n - start)
                calls.append({"job": "speeddiff", "args": {"n": size, "start": start, "guesses": max(0, min(size, gn - start))},
                              "name": f"3.4c:speeddiff/{start}", "seed": seed, "progress_check": f"3.4c/{start}",
                              "native": True})
            parts = self.parallel(calls)
            with self.lock:
                self.seen["mismatches"] += sum(p["mismatches"] for p in parts)
            out: dict = {"seed": seed, "n": n, "chunks": len(parts), "paths": sorted({p.get("path") for p in parts})}
            for p in parts:
                _deep_sum(out, {k: p.get(k) for k in ("compared", "mismatches", "uncounted", "errors", "notComputed",
                                                       "slotsCompared", "slotsNotComputed", "slotsNotComputedCauses",
                                                       "orderCompared", "redraws", "notComputedCauses", "perHandler",
                                                       "perHandlerComputed", "examples", "guessSpeeds")})
                out["situations"] = out.get("situations", 0) + p["n"]
            return out
        return self.shared("speeddiff", fn)

    def speedscenarios(self) -> dict:
        return self.shared("speedscenarios", lambda: self.node_job("speedscenarios", {}, name="3.4d:speedscenarios", seed=None))

    def narrow(self) -> dict:
        """3.10b, 3.11a-c/f/g, 3.16a (real games), 3.16b, 3.16c (U11; narrowing reads U9's speed port)."""
        def fn():
            total, per = self.n["narrow_games"], self.n["narrow_per_shard"]
            dumps = self.out / "dumps"
            dumps.mkdir(parents=True, exist_ok=True)
            calls = []
            shards = -(-total // per)
            for k in range(shards):
                name = f"3.11:narrow/s{k}"
                dump = dumps / f"narrow-s{k}.jsonl"
                calls.append({"job": "narrow", "args": {"games": min(per, total - k * per), "dumpPath": dump}, "name": name,
                              "seed": self.seed_for(name, shard=k), "progress_check": f"3.11/s{k}", "native": True})
            parts = self.parallel(calls)
            m = merge_narrow(parts)
            with self.lock:
                self.seen["mismatches"] += (m["truthRuledOut"] + m["refMismatch"] + m["bucketValues"]["mismatches"] +
                                            m["speedValues"]["mismatches"] + m["probabilities"]["mismatches"] +
                                            m["orderRef"]["mismatches"] + m["orderPriority"]["mismatches"])
            # 3.16b: the independent recompute over every dumped probability
            from vespasian.calc import probcheck

            def records():
                for c in calls:
                    with Path(c["args"]["dumpPath"]).open(encoding="utf-8") as f:
                        for line in f:
                            if line.strip():
                                yield json.loads(line)
            m["probcheck"] = self.py_task("3.16b:probcheck", lambda: probcheck.check_records(records()))
            return m
        return self.shared("narrow", fn)

    def narrownamed(self) -> dict:
        return self.shared("narrownamed", lambda: self.node_job("narrownamed", {}, name="3.11d:narrownamed", seed=None))

    def viewpairs(self) -> dict:
        def fn():
            name = "3.11e:viewpairs"
            return self.node_job("viewpairs", {"pairs": self.n["view_pairs"], "plantPairs": self.n["view_pairs_plant"]},
                                 name=name, seed=self.seed_for(name))
        return self.shared("viewpairs", fn)

    def state(self) -> dict:
        def fn():
            seed = self.seed_for("3.15:state")
            per = -(-self.n["state_points"] // self.processes)
            calls = [{"job": "state", "args": {"points": per, "shard": k, "shards": self.processes},
                      "name": f"3.15:state/s{k}", "seed": seed, "progress_check": f"3.15/s{k}", "native": True}
                     for k in range(self.processes)]
            return merge_state(self.parallel(calls))
        return self.shared("state", fn)

    def pairs(self) -> dict:
        def fn():
            name = "3.15d:pairs"
            return self.node_job("pairs", {"pairs": self.n["pairs"], "plantPairs": self.n["pairs_plant"]}, name=name,
                                 seed=self.seed_for(name))
        return self.shared("pairs", fn)

    # ---- U10 shared runs ------------------------------------------------------------------------------
    def factpath(self) -> dict:
        return self.shared("factpath", lambda: self.node_job("factpath", {}, name="3.0e:factpath", seed=None))

    def facts_positions(self) -> dict:
        def fn():
            name = "3.9a:facts"
            return self.node_job("facts", {"positions": self.n["facts_positions"], "every": 5}, name=name,
                                 seed=self.seed_for(name), progress_check="3.9a", native=True)
        return self.shared("facts", fn)

    def _sharded(self, job: str, key: str, total: int, check: str, extra: dict | None = None) -> list[dict]:
        per = -(-total // self.processes)
        calls = []
        for k in range(self.processes):
            n = min(per, total - k * per)
            if n <= 0:
                break
            name = f"{check}:{job}/s{k}"
            calls.append({"job": job, "args": {key: n, **(extra or {})}, "name": name,
                          "seed": self.seed_for(name, shard=k), "progress_check": f"{check}/s{k}", "native": True})
        return self.parallel(calls)

    def purity(self) -> dict:
        """3.6b, 3.6c: games with facts on and off (calc_purity replayOnOff), summed over the shards."""
        def fn():
            parts = self._sharded("purity", "games", self.n["purity_games"], "3.6b")
            out = {"games": 0, "identical": 0, "decisions": 0, "facts": 0, "factsNotComputed": 0, "differing": [],
                   "copies": {"fromJSON": 0, "toJSON": 0}, "damageCalls": 0, "shards": len(parts)}
            for p in parts:
                for k in ("games", "identical", "decisions", "facts", "factsNotComputed", "damageCalls"):
                    out[k] += p[k]
                for k in ("fromJSON", "toJSON"):
                    out["copies"][k] += p["copies"][k]
                out["differing"] += p["differing"][: max(0, 20 - len(out["differing"]))]
            with self.lock:
                self.seen["mismatches"] += out["games"] - out["identical"]
            return out
        return self.shared("purity", fn)

    def processes_run(self) -> dict:
        """3.17a: games with facts on, processes and messages counted while facts are computed."""
        def fn():
            parts = self._sharded("processes", "games", self.n["process_games"], "3.17a")
            out = {"games": 0, "decisions": 0, "facts": 0, "processes": 0, "messages": 0,
                   "copies": {"fromJSON": 0, "toJSON": 0}, "damageCalls": 0, "childrenAfter": [], "shards": len(parts)}
            for p in parts:
                for k in ("games", "decisions", "facts", "processes", "messages", "damageCalls"):
                    out[k] += p[k]
                for k in ("fromJSON", "toJSON"):
                    out["copies"][k] += p["copies"][k]
                out["childrenAfter"] += p["childrenAfter"]
            return out
        return self.shared("processes", fn)

    def statecheck(self) -> dict:
        def fn():
            parts = self._sharded("statecheck", "checks", self.n["state_checks"], "3.6a")
            out = {"checks": sum(p["checks"] for p in parts), "unchanged": sum(p["unchanged"] for p in parts),
                   "changed": [x for p in parts for x in p["changed"]][:20], "shards": len(parts)}
            with self.lock:
                self.seen["mismatches"] += out["checks"] - out["unchanged"]
            return out
        return self.shared("statecheck", fn)

    def determinism(self) -> dict:
        """3.17c: the shares of decisions on the worker processes, 3 runs, each share on a different process in each
        run (rotated), plus a common set every process computes in every run; digests compared."""
        def fn():
            shares = self.processes
            runs = T["3.17c"]["runs"]
            per = -(-self.n["det_decisions"] // shares)
            seed = self.seed_for("3.17c:determinism")
            out = {"shares": shares, "runs": runs, "per_share": per, "common": self.n["det_common"], "seed": seed,
                   "digests": {}, "workers": {}, "commonDigests": [], "decisions": 0}
            for r in range(runs):
                calls = []
                for k in range(shares):
                    share = (k + r) % shares
                    calls.append({"job": "determinism", "args": {"decisions": per, "share": share,
                                                                 "common": self.n["det_common"]},
                                  "name": f"3.17c:determinism/r{r}/w{k}", "seed": seed,
                                  "progress_check": f"3.17c/r{r}/w{k}", "native": True})
                for k, p in enumerate(self.parallel(calls)):
                    out["digests"].setdefault(str(p["share"]), []).append({"run": r, "worker": k, "pid": p["pid"],
                                                                           "decisions": p["decisions"], "digest": p["digest"]})
                    out["commonDigests"].append({"run": r, "worker": k, "decisions": p["common"]["decisions"],
                                                 "digest": p["common"]["digest"]})
            out["decisions"] = sum(v[0]["decisions"] for v in out["digests"].values())
            return out
        return self.shared("determinism", fn)

    def cargo_scenarios(self) -> dict:
        def fn():
            from vespasian.calc.hygiene import build_env
            argv = ["cargo", "test", "--manifest-path", "calc/Cargo.toml", "--release", "--locked", "-p", "vespasian_calc",
                    "--test", "scenarios"]
            p = self.py_task("3.17b:cargo", lambda: subprocess.run(argv, cwd=ROOT, capture_output=True, text=True,
                                                                     env=build_env(ROOT)))
            out = (p.stdout or "") + (p.stderr or "")
            results = re.findall(r"^test (\S+) \.\.\. (ok|FAILED|ignored)", out, re.M)
            return {"command": " ".join(argv), "returncode": p.returncode, "tests": dict(results),
                    "summary": [ln.strip() for ln in out.splitlines() if ln.strip().startswith("test result:")],
                    "ok": p.returncode == 0 and bool(results) and all(r == "ok" for _, r in results),
                    "tail": out[-3000:] if p.returncode else None}
        return self.shared("cargo_scenarios", fn)

    # ---- not built yet ---------------------------------------------------------------------------------
    def not_built(self, cid: str) -> dict:
        unit = NOT_BUILT.get(cid, "a later unit")
        _log(f"  {cid}: NOT BUILT YET (built in {unit}); this check fails until then")
        r = _res(False, {"not_built": f"not built yet: built in {unit}"})
        r["not_built"] = unit
        return r

    # ---- 3.0 added checks -------------------------------------------------------------------------------
    def c_3_0a(self):
        cfg = run_config()  # the frozen settings every run starts from (vespasian/config.py refuses any change)
        marks = dict(T["3.0a"])
        if not any(j["job"] != "python" for j in self.jobs):
            self.node_job("frozen", {}, name="3.0a:frozen", seed=None)
        want = {"format_id": FROZEN["format_id"], "showdown_commit": FROZEN["showdown_commit"]}
        node = [j for j in self.jobs if j["job"] != "python"]  # every Node job reports the frozen values it ran with
        bad = [{"job": j["name"], "frozen": j.get("frozen")} for j in node if j.get("frozen") != want]
        settings_ok = all(marks[k] == cfg[k] for k in marks) and OPERATING_POINT["workers"] == FROZEN["workers"]
        procs_ok = self.processes == FROZEN["workers"] if self.formal else True
        return _res(settings_ok and not bad and procs_ok,
                    {"settings": {k: cfg[k] for k in marks}, "jobs_checked": len(node), "jobs_wrong": bad,
                     "processes": self.processes, "operating_point": dict(OPERATING_POINT),
                     "note": None if self.formal else f"dev call: {DEV_PROCESSES} processes (parallel units); formal "
                                                      f"calls run on {FROZEN['workers']}"},
                    {"jobs": len(node)})

    def c_3_0b(self):
        reg = seedlib.SeedRegister(REGISTER)
        used = {self.run_seed, *self.seeds.values()}
        if self.formal:
            taken = reg.used_all() | fast_test_seeds()
            overlap = sorted(used & taken)
            ok = len(overlap) <= T["3.0b"]["max_overlap"]
            return _res(ok, {"run_seed": self.run_seed, "seeds": self.seeds, "overlap": overlap,
                             "register_size": len(reg.used_all()), "fast_test_seeds": len(fast_test_seeds())},
                        {"seeds": len(used)})
        registered = reg.used_all()
        missing = sorted(used - registered)
        return _res(not missing, {"mode": "dev: every seed this call used is in the development register",
                                  "run_seed": self.run_seed, "seeds": self.seeds, "not_registered": missing},
                    {"seeds": len(used)})

    def c_3_0c(self):
        lines = read_progress(self.progress)
        long_s = T["3.0c"]["long_run_s"]
        gap = T["3.0c"]["max_gap_s"]
        checked, bad = [], []
        for j in self.jobs:
            if j["seconds"] <= long_s:
                continue
            mine = [x for x in lines if x.get("check") == j["progress_check"] and x.get("run_seed") == j["seed"]
                    and j["started"] - 5 <= float(x.get("time", 0)) <= j["ended"] + 5]
            ok, reasons = watched_window(mine, j["started"], j["ended"], gap)
            checked.append({"job": j["name"], "seconds": j["seconds"], "lines": len(mine), "ok": ok})
            if not ok:
                bad.append({"job": j["name"], "reasons": reasons})
        return _res(not bad, {"long_jobs": checked, "failed": bad, "progress_file": str(self.progress),
                              "note": None if checked else "no job of this call ran longer than 300 s"},
                    {"long_jobs": len(checked)})

    def c_3_0d(self):
        comparing = [j for j in self.jobs if j["job"] in ("scenarios", "games", "typechart", "diff", "state", "speeddiff",
                                                          "speedscenarios", "narrow", "narrownamed", "viewpairs",
                                                          # U10
                                                          "facts", "purity", "processes", "statecheck", "determinism")]
        want = {"binding": "napi-rs", "mode": "verify", "buildHash": self.bh, "path": "production", "planted": False}
        bad = [{"job": j["name"], "calc": j.get("calc")} for j in comparing
               if not j.get("calc") or any(j["calc"].get(k) != v for k, v in want.items())]
        ok = bool(comparing) and len(bad) <= T["3.0d"]["max_other_path"]
        return _res(ok, {"comparison_jobs": len(comparing), "other_path": bad, "expected": want},
                    {"comparison_jobs": len(comparing)})

    def c_3_0e(self):  # U10: a fresh process loading engine/src/calc/index.js loads no reference, Smogon or battle code
        f = self.factpath()
        bad = [p for p in f["loaded"] for m in T["3.0e"]["forbidden_modules"] if m in p]
        own = "engine/src/calc/index.js" in f["loaded"]
        return _res(own and not bad, {"modules_loaded": len(f["loaded"]), "fact_path_loaded": own, "forbidden_loaded": bad,
                                      "forbidden": list(T["3.0e"]["forbidden_modules"]),
                                      "fact_path_modules": [p for p in f["loaded"] if p.startswith("engine/")]},
                    {"processes": 1})

    # ---- 3.1 scenarios and coverage ----------------------------------------------------------------------
    def c_3_1a(self):
        s = self.scenarios()
        cats = T["3.1a"]["categories"]
        missing = [c for c in cats if not s["byCategory"].get(c)]
        ok = (s["count"] >= T["3.1a"]["min_scenarios"] and not missing and sorted(s["categories"]) == sorted(cats)
              and s["megaStab"] and not s["duplicates"] and not s["badLength"] and s["failedCount"] == 0
              and s["failedDealtCount"] == 0 and s["notComputedCount"] == 0 and s["errorsCount"] == 0
              and s["tally"]["passed"] and s["tally"]["compared"] == s["count"])
        return _res(ok, {k: s[k] for k in ("count", "byCategory", "megaStab", "duplicates", "badLength", "failed",
                                           "failedDealt", "notComputed", "errors", "tally", "dealt")}
                    | {"missing_categories": missing}, {"scenarios": s["count"]})

    def c_3_1b(self):
        c = self.coverage()
        return _res(not c["missing"], {"required": c["required"], "missing": c["missing"], "byStatus": c["byStatus"],
                                       "coveredRows": c["coveredRows"]}, {"required": c["required"]})

    def c_3_1c(self):
        c = self.coverage()
        ok = not c["reviewProblems"] and not c["notAffectingNoReason"]
        return _res(ok, {"reviewProblems": c["reviewProblems"], "notAffectingNoReason": c["notAffectingNoReason"],
                         "byStatus": c["byStatus"]}, {"rows": c["rows"]})

    def c_3_1d(self):
        s = self.scenarios()
        return _res(s["driftCount"] == 0 and s["errorsCount"] == 0 and s["count"] > 0,
                    {"scenarios": s["count"], "drift": s["drift"], "errors": s["errors"]}, {"scenarios": s["count"]})

    # ---- 3.2 real games -------------------------------------------------------------------------------
    def c_3_2a(self):
        g = self.games()
        a = g["attacks"]
        need = self.count_mark("3.2a", "min_attacks", self.n["games_attacks"])
        ok = (a["compared"] >= need and a["mismatches"] <= T["3.2a"]["max_mismatches"] and a["uncounted"] == 0
              and a["errors"] == 0 and g["games"] >= 2)
        return _res(ok, {"games": g["games"], "compared": a["compared"], "mismatches": a["mismatches"],
                         "uncounted": a["uncounted"], "errors": a["errors"], "notComputed": a["notComputed"],
                         "examples": a["examples"], "sources": ["random", "maxdamage"], "needed": need},
                    {"games": g["games"], "attacks": a["compared"]})

    def c_3_2b(self):
        a = self.games()["attacks"]
        x = a["actual"]
        ok = x["compared"] > 0 and x["among"] == x["compared"] and a["actualAmong"] == a["compared"]
        return _res(ok, {"observed": x["compared"], "among": x["among"], "notObserved": x["notObserved"],
                         "actualAmong": a["actualAmong"], "compared": a["compared"], "examples": x["examples"]},
                    {"observed": x["compared"]})

    def c_3_2c(self):
        g = self.games()
        d = g["dealt"]
        ok = d["compared"] > 0 and d["mismatches"] == 0 and d["uncounted"] == 0 and d["compared"] == g["attacks"]["compared"]
        return _res(ok, d, {"compared": d["compared"]})

    def c_3_2d(self):
        g = self.games()
        pool = g["poolList"]
        no_att = [x for x in pool if g["pool"]["asAttacker"].get(x, 0) < T["3.2d"]["min_as_attacker"]]
        no_tgt = [x for x in pool if g["pool"]["asTarget"].get(x, 0) < T["3.2d"]["min_as_target"]]
        ok = len(pool) == T["3.2d"]["pool_entries"] and not no_att and not no_tgt
        return _res(ok, {"pool_entries": len(pool), "never_attacker": no_att, "never_target": no_tgt,
                         "asAttacker": g["pool"]["asAttacker"], "asTarget": g["pool"]["asTarget"]},
                    {"games": g["games"]})

    def c_3_3(self):  # U11: guaranteed ranges contain the true-spread result (calc_games ranges)
        g = self.games()
        r = g["ranges"]
        need = self.count_mark("3.3", "min_samples", self.n["games_min_ranges"])
        ok = r["samples"] >= need and r["notContained"] == 0 and g["attacks"]["errors"] == 0
        return _res(ok, {"samples": r["samples"], "not_contained": r["notContained"], "not_computed": r["notComputed"],
                         "not_computed_causes": r.get("notComputedCauses", {}), "median_width": r["medianWidth"],
                         "median_width_of": r["medianWidthOf"], "examples": r.get("examples", []), "needed": need},
                    {"samples": r["samples"]})

    # ---- 3.4 speed (U9) -----------------------------------------------------------------------------------
    def c_3_4a(self):  # U9: effective speed on real-game turns (calc_games speed)
        g = self.games()
        sp = g["speed"]
        need = self.count_mark("3.4a", "min_turns", self.n["games_min_turns"])
        ok = sp["turns"] >= need and sp["compared"] > 0 and sp["mismatches"] == 0 and sp["errors"] == 0
        return _res(ok, {"turns": sp["turns"], "compared": sp["compared"], "mismatches": sp["mismatches"],
                         "not_computed": sp["notComputed"], "not_computed_causes": sp.get("notComputedCauses", {}),
                         "errors": sp["errors"], "examples": sp.get("examples", []), "needed_turns": need},
                    {"turns": sp["turns"], "speeds": sp["compared"]})

    def c_3_4b(self):  # U9: predicted order against the order moved (calc_games order)
        o = self.games()["order"]
        ok = (o["compared"] > 0 and o["mismatches"] == 0 and o["priorityMismatches"] == 0
              and o["live"]["mismatches"] == 0 and o["fractional"]["mismatches"] == 0)
        return _res(ok, o, {"pairs": o["compared"]})

    def c_3_4c(self):  # U9: the differential generator's speed mode, 1,000,000 situations
        d = self.speeddiff()
        need = self.count_mark("3.4c", "min_situations", self.n["speed_n"])
        base = d["mismatches"] - d["guessSpeeds"]["mismatches"]
        ok = (d["situations"] >= need and d["compared"] > 0 and base <= T["3.4c"]["max_mismatches"]
              and d["uncounted"] == 0 and d["errors"] == 0 and d["paths"] == ["production"])
        return _res(ok, {k: d.get(k) for k in ("situations", "compared", "uncounted", "errors", "notComputed",
                                                "notComputedCauses", "slotsCompared", "slotsNotComputed",
                                                "slotsNotComputedCauses", "orderCompared", "redraws", "paths",
                                                "examples", "seed")} | {"mismatches": base, "needed": need},
                    {"situations": d["situations"], "chunks": d["chunks"]})

    def c_3_4d(self):  # U9: the named speed scenarios (calc/scenarios/speed)
        s = self.speedscenarios()
        missing = [t for t in T["3.4d"]["named"] if not s["byTopic"].get(t)]
        ok = s["count"] > 0 and not missing and not s["failed"] and not s["drift"] and not s["errors"]
        return _res(ok, {"count": s["count"], "by_topic": s["byTopic"], "missing_topics": missing, "failed": s["failed"],
                         "drift": s["drift"], "errors": s["errors"]}, {"scenarios": s["count"]})

    # ---- 3.5 ----------------------------------------------------------------------------------------------
    def c_3_5a(self):  # U10: certain KO => fainted, every flag computed for every observed hit (calc_games ko)
        ko = self.games()["ko"]
        ok = ko["checked"] > 0 and ko["certainButSurvived"] == 0
        return _res(ok, {k: ko.get(k) for k in ("hits", "checked", "certain", "certainButSurvived", "notComputed", "byMode")}
                    | {"examples": [x for x in ko.get("examples", []) if x.get("kind") == "certainButSurvived"]},
                    {"hits": ko["hits"], "flags": ko["checked"]})

    def c_3_5b(self):  # U10: no KO possible => survived (calc_games ko)
        ko = self.games()["ko"]
        ok = ko["checked"] > 0 and ko["impossibleButFainted"] == 0
        return _res(ok, {k: ko.get(k) for k in ("hits", "checked", "impossible", "impossibleButFainted", "notComputed", "byMode")}
                    | {"examples": [x for x in ko.get("examples", []) if x.get("kind") == "impossibleButFainted"]},
                    {"hits": ko["hits"], "flags": ko["checked"]})

    def c_3_5c(self):
        t = self.typechart()
        types = len(t["moves"])
        ok = t["pairs"] == t["defenders"] * types and t["pairs"] > 0 and t["mismatches"] <= T["3.5c"]["max_mismatches"]
        return _res(ok, {"pairs": t["pairs"], "defenders": t["defenders"], "types": types,
                         "mismatches": t["mismatches"], "examples": t["examples"]}, {"pairs": t["pairs"]})

    def c_3_5d(self):
        acc = self.games()["accuracy"]
        return _res(acc["compared"] > 0 and acc["mismatches"] == 0, acc, {"compared": acc["compared"]})

    def c_3_5e(self):  # U10: each listed survive-at-1-HP effect's scripted test (calc_facts)
        r = self.node_tests(["engine/test/calc_facts.test.js"], r"3\.5e")
        effects = ("Focus Sash", "Sturdy", "Endure", "Disguise", "Focus Band")
        missing = [e for e in effects if not any(t.startswith(f"3.5e {e}") for t in r["passed"] + r["failed"])]
        return _res(r["ok"] and not missing, r | {"effects": list(effects), "missing_tests": missing}, {"tests": r["tests"]})

    # ---- 3.6, 3.7 (U10, U12) ------------------------------------------------------------------------------
    def c_3_6a(self):  # U10: state unchanged by a fact computation, 10,000 checks
        r = self.statecheck()
        need = self.count_mark("3.6a", "min_checks", self.n["state_checks"])
        ok = r["checks"] >= need and r["unchanged"] == r["checks"]
        return _res(ok, r | {"needed": need}, {"checks": r["checks"]})

    def c_3_6b(self):  # U10: 500 games with facts on and off
        r = self.purity()
        need = self.count_mark("3.6b", "games", self.n["purity_games"])
        ok = r["games"] >= need and r["identical"] == r["games"]
        return _res(ok, {k: r[k] for k in ("games", "identical", "differing", "decisions", "facts", "factsNotComputed")}
                    | {"needed": need}, {"games": r["games"]})

    def c_3_6c(self):  # U10: 0 copies and 0 damage-code calls over those games
        r = self.purity()
        need = self.count_mark("3.6c", "games", self.n["purity_games"])
        copies = r["copies"]["fromJSON"] + r["copies"]["toJSON"]
        ok = (r["games"] >= need and r["decisions"] > 0 and copies <= T["3.6c"]["max_battle_copies"]
              and r["damageCalls"] <= T["3.6c"]["max_damage_calls"])
        return _res(ok, {"games": r["games"], "decisions": r["decisions"], "copies": r["copies"],
                         "damage_calls": r["damageCalls"], "needed": need}, {"games": r["games"]})

    def c_3_7(self):  # U12: the uncached throughput run, 8 workers, 10 minutes, >= F
        """Phase 1's throughput setup (vespasian/bench/throughput.py) with the facts option: 8 workers over TCP
        loopback at full load, every fact computed in the worker and sent in the decide frame, uncached. Only decide
        frames that carry facts count; both the whole-window mean and the last-5-minute mean must reach F. A dev
        call runs the same setup for DEV speed_minutes (the same threshold; never a formal result)."""
        from vespasian.bench import throughput
        t = T["3.7"]
        minutes = t["minutes"] if self.formal else self.n["speed_minutes"]
        warmup = 60 if self.formal else self.n["speed_warmup_s"]
        every = 60 if self.formal else self.n["speed_sample_s"]
        r = throughput.run(minutes * 60, warmup_s=warmup, sample_every_s=every, formal=self.formal,
                           out_dir=self.out / "throughput-3.7", seed=self.run_seed,
                           facts={"mode": "verify", "buildHash": self.bh}, progress_path=self.progress)
        self.cache["3.7"] = r
        # (U12) the measured fact path is the Rust fact assembly: it counts only if it gives the very facts of the
        # U10/U11 JavaScript form (every fact, the frame text, every what-if input; 0 mismatches)
        name = "3.7:rustfacts"
        eq = self.node_job("rustfacts", {"games": self.n["rustfacts_games"]}, name=name, seed=self.seed_for(name),
                           progress_check="3.7", native=True)
        eq_ok = (eq.get("mismatches") == 0 and eq.get("games") == self.n["rustfacts_games"]
                 and eq.get("decisions", 0) > 0 and eq.get("odds", 0) > 0 and eq.get("whatIfs", 0) > 0)
        f = t["min_decisions_per_s"]
        window_ok = r["window_s"] >= minutes * 60 - 1
        clean = r["fact_errors"] == 0 and r["narrowing_errors"] == 0 and r["deaths"] == 0 and r["frame_errors"] == 0
        ok = (r["fact_decisions_per_s"] >= f and r["last_5min_fact_decisions_per_s"] is not None
              and r["last_5min_fact_decisions_per_s"] >= f and r["caching"] is t["caching"]
              and r["settings"]["workers"] == t["workers"] and window_ok and clean and eq_ok)
        keys = ("fact_decisions_per_s", "last_5min_fact_decisions_per_s", "all_decisions_per_s", "f", "passes_f",
                "cost_split_us", "cost_detail_us", "facts_per_decision", "not_computed_share",
                "not_computed_illusion_share", "computations_per_decision", "fact_errors", "narrowing_errors",
                "caching", "settings", "operating_point", "window_s", "games", "deaths", "frame_errors", "ends",
                "refusals")
        equivalence = {k: eq.get(k) for k in ("games", "decisions", "facts", "odds", "whatIfs", "mismatches", "examples",
                                               "seconds")}
        return _res(ok, {k: r.get(k) for k in keys} | {"minutes": minutes, "window_ok": window_ok, "clean": clean,
                                                         "equivalence": equivalence, "equivalence_ok": eq_ok,
                                                         "env_first_last": [r["env"][0], r["env"][-1]] if r["env"] else []},
                    {"fact_decisions": r["fact_decisions_total"], "window_s": r["window_s"]},
                    {"out_dir": r["out_dir"]})

    # ---- 3.9 - 3.12 (U10, U11) ----------------------------------------------------------------------------
    def c_3_9a(self):  # U10: scripted positions (calc_facts positions) and the schema / Mega / preview tests
        f = self.facts_positions()
        t = self.node_tests(["engine/test/calc_facts.test.js"], r"3\.9a")
        need = self.count_mark("3.9a", "min_positions", self.n["facts_positions"])
        ok = f["positions"] >= need and not f["problems"] and f["facts"]["compared"] > 0 and f["passed"] and t["ok"]
        return _res(ok, {k: f[k] for k in ("positions", "preview", "turns", "illusion", "problems", "examples", "facts",
                                           "groupsSeen")} | {"needed": need, "tests": t}, {"positions": f["positions"]})

    def c_3_9b(self):  # U10: sampled what-if facts on real games, every group, against copies with the what-if done
        g = self.games()
        w = g["whatif"]
        need = self.count_mark("3.9b", "min_per_group", self.n["whatif_per_group"])
        groups = {name: w.get(WHATIF_KEYS[name]) or {} for name in T["3.9b"]["groups"]}
        short = [n for n, x in groups.items() if x.get("compared", 0) < need]
        bad = [n for n, x in groups.items() if x.get("mismatches", 0)]
        ok = not short and not bad and g.get("whatifErrors", 0) == 0
        return _res(ok, {"groups": groups, "needed_per_group": need, "short": short, "with_mismatches": bad,
                         "errors": g.get("whatifErrors", 0)},
                    {n: x.get("compared", 0) for n, x in groups.items()})

    def c_3_10a(self):  # U11: the bucket table (vespasian/calc/buckets.py check_table)
        from vespasian.calc import buckets
        table = buckets.load_table()
        stats = buckets.load_stats()
        problems = buckets.check_table(table, stats, buckets.sha256_file(buckets.STATS_PATH))
        rows = len(table.get("rows", {}))
        counts = sorted({len(v) for v in table.get("rows", {}).values()})
        ok = not problems and rows == T["3.10a"]["rows"]
        return _res(ok, {"rows": rows, "bucket_counts": counts, "problems": problems[:50],
                         "stats_table_sha256": table.get("stats_table_sha256")}, {"rows": rows})

    def c_3_10b(self):  # U11: probabilities in [0, 1], consistent with the ranges, recomputed (calc_narrow)
        m = self.narrow()
        pr = m["probabilities"]
        pc = m["probcheck"]
        need = self.count_mark("3.10b", "min_pairs", 1)
        ok = pr["compared"] >= need and pr["mismatches"] == 0 and pc["passed"] and pc["records"] == pr["compared"]
        return _res(ok, {"probabilities": pr, "independent_recompute": pc, "needed": need}, {"probabilities": pr["compared"]})

    def _narrow_base_ok(self, m: dict) -> bool:
        return m["observations"] > 0 and m["errors"] == 0

    def c_3_11a(self):  # U11: the true spread's bucket is never ruled out
        m = self.narrow()
        need = self.count_mark("3.11a", "min_games", self.n["narrow_games"])
        ok = self._narrow_base_ok(m) and m["games"] >= need and m["truthChecked"] > 0 and m["truthRuledOut"] == 0
        return _res(ok, {"games": m["games"], "observations": m["observations"], "hits": m["hits"], "orders": m["orders"],
                         "truth_checked": m["truthChecked"], "truth_ruled_out": m["truthRuledOut"],
                         "order_skipped": m["orderSkipped"], "order_excluded": m["orderExcluded"],
                         "hit_skipped": m["hitSkipped"], "no_row": m["noRow"], "errors": m["errors"],
                         "error_examples": m.get("errorExamples", []), "needed": need,
                         "examples": (m.get("examples") or {}).get("truthRuledOut", [])},
                    {"games": m["games"], "observations": m["observations"]})

    def c_3_11b(self):  # U11: unusual spreads: the guaranteed range contains the truth
        m = self.narrow()
        u = m["unusual"]
        ok = self._narrow_base_ok(m) and u["checked"] > 0 and u["notContained"] == 0
        return _res(ok, {"unusual": u, "unusual_observations": m["unusualObservations"],
                         "examples": (m.get("examples") or {}).get("notContained", [])}, {"checked": u["checked"]})

    def c_3_11c(self):  # U11: contradicted buckets reset to the usage prior
        m = self.narrow()
        r = m["resets"]
        ok = self._narrow_base_ok(m) and r["nonFinite"] == 0 and r["empty"] == 0 and r["notPrior"] == 0
        return _res(ok, {"resets": r}, {"events": r["events"]})

    def c_3_11d(self):  # U11: the named narrowing scenarios (calc/scenarios/narrowing)
        s = self.narrownamed()
        topics = T["3.11d"]["topics"]
        missing = [t for t in topics if not s["byTopic"].get(t)]
        ok = s["count"] >= T["3.11d"]["min_named"] and not missing and s["passedCount"] == s["count"] and not s["failed"]
        return _res(ok, {"count": s["count"], "passed": s["passedCount"], "by_topic": s["byTopic"],
                         "missing_topics": missing, "failed": s["failed"]}, {"scenarios": s["count"]})

    def c_3_11e(self):  # U11: pairs differing only in the unobserved give identical odds
        v = self.viewpairs()
        r, plant = v["pairs"], v["plant"]
        need = self.count_mark("3.11e", "pairs", self.n["view_pairs"])
        ok = r["pairs"] >= need and r["identical"] == r["pairs"] and plant["differing"] > 0
        return _res(ok, {"pairs": {k: r[k] for k in ("pairs", "identical", "differing", "points", "observations", "skipped")},
                         "examples": r.get("examples", []),
                         "planted_leak": {k: plant[k] for k in ("pairs", "identical", "differing")}, "needed": need},
                    {"pairs": r["pairs"]})

    def c_3_11f(self):  # U11: narrowing never changes the guaranteed range
        m = self.narrow()
        ok = self._narrow_base_ok(m) and m["hits"] > 0 and m["rangeChanged"] == 0
        return _res(ok, {"range_changed": m["rangeChanged"], "hits": m["hits"], "ranges": m["ranges"],
                         "examples": (m.get("examples") or {}).get("rangeChanged", [])}, {"hits": m["hits"]})

    def c_3_11g(self):  # U11: average buckets remaining by turn (information only)
        m = self.narrow()
        ok = self._narrow_base_ok(m) and bool(m["bucketsByTurn"])
        return _res(ok, {"info_only": True, "buckets_by_turn": m["bucketsByTurn"]}, {"turns": len(m["bucketsByTurn"])})

    def _marker_check(self, pattern: str, kinds: tuple) -> dict:
        t = self.node_tests(["engine/test/calc_facts.test.js", "engine/test/calc_gen.test.js"], pattern)
        f = self.facts_positions()
        found = {k: f["problems"].get(k, 0) for k in kinds}
        ok = t["ok"] and not any(found.values()) and f["positions"] > 0
        return _res(ok, {"tests": t, "positions": f["positions"], "facts": f["facts"], "illusion_positions": f["illusion"],
                         "position_problems": found}, {"tests": t["tests"], "positions": f["positions"]})

    def c_3_12a(self):  # U10: every fact carries the marker (schema test, scripted, and every fact of the positions)
        return self._marker_check(r"3\.12a", ("marker",))

    def c_3_12b(self):  # U10: a marked fact carries the neutral value only
        return self._marker_check(r"3\.12b", ("neutral", "marker"))

    def c_3_12c(self):  # U10: facts against a possibly disguised (Illusion) Pokémon are 'not computed'
        return self._marker_check(r"3\.12c", ("illusion",))

    def c_3_12d(self):
        g = self.games()
        a = g["attacks"]
        share = g["notComputedCapShare"]
        listed = self.coverage()["notComputedList"]
        info = None
        if "diff" in self.cache:  # 3.14's share per handler (information only), when the differential ran
            d = self.cache["diff"]
            info = {"share": d["notComputed"] / d["situations"] if d["situations"] else 0.0,
                    "causes": d["notComputedCauses"],
                    "per_handler": {h: round(1 - d["perHandlerComputed"].get(h, 0) / n, 6)
                                    for h, n in sorted(d["perHandler"].items()) if n}}
        ok = (a["compared"] + a["notComputed"]) > 0 and share <= T["3.12d"]["max_share"]
        return _res(ok, {"share_toward_cap": share, "share_all": g["notComputedShare"],
                         "illusion_only": g["notComputedIllusionOnly"],
                         "illusion_also_other": g["notComputedIllusionAlsoOther"],
                         "causes": a["notComputedCauses"], "attacks": a["compared"] + a["notComputed"],
                         "not_computed_rows": listed, "differential_information": info},
                    {"attacks": a["compared"] + a["notComputed"]})

    # ---- 3.13 harness -------------------------------------------------------------------------------------
    def c_3_13a(self):
        r = self.node_tests(["engine/test/calc_reference.test.js", "engine/test/calc_differential.test.js"], r"3\.13a")
        return _res(r["ok"], r, {"tests": r["tests"]})

    def c_3_13b(self):
        p = self.planted()
        stale = p["planted"]["buildHash"] != self.build["planted_expected"]
        ok = (p["total"] >= T["3.13b"]["min_plants"] and p["caught"] == p["total"] and p["planted"]["planted"]
              and not stale)
        return _res(ok, {"total": p["total"], "caught": p["caught"], "missed": [x for x in p["plants"] if not x["caught"]],
                         "planted_build": p["planted"], "planted_expected": self.build["planted_expected"],
                         "caught_by": {x["id"]: x["caughtBy"] for x in p["plants"]}}, {"plants": p["total"]})

    def c_3_13c(self):
        r = self.reference()
        need = self.count_mark("3.13c", "min_checks", self.n["reference_checks"])
        ok = (r["checks"] >= need and r["liveUnchanged"] == r["checks"] and r["otherRandomZero"] == r["checks"]
              and r["forcingAgree"] == r["forcingCompared"] and r["errors"] == 0 and r.get("tiesDisagree", 0) == 0
              and r.get("randomComputed", 0) == 0
              and r.get("passedByProof", 0) + r.get("passedNotComputed", 0) == r.get("walkedCases", 0))
        return _res(ok, r, {"checks": r["checks"], "passedByProof": r.get("passedByProof", 0),
                            "passedNotComputed": r.get("passedNotComputed", 0)}, note=reference_note(r))

    def c_3_13d(self):
        r = self.node_tests(["engine/test/calc_reference.test.js"], r"3\.13d")
        return _res(r["ok"], r, {"tests": r["tests"]})

    # ---- 3.14 differential --------------------------------------------------------------------------------
    def _scaled(self, cid: str, key: str) -> int:
        """A per-handler or per-value mark: the formal one, or in a dev call scaled to the asked count."""
        mark = T[cid][key]
        if self.formal:
            return mark
        return max(1, -(-mark * self.n["diff_n"] // T["3.14a"]["min_situations"]))

    def c_3_14a(self):
        d = self.diff()
        need = self.count_mark("3.14a", "min_situations", self.n["diff_n"])
        ok = (d["situations"] >= need and d["compared"] > 0 and d["mismatches"] <= T["3.14a"]["max_mismatches"]
              and d["uncounted"] == 0 and d["errors"] == 0 and d["paths"] == ["production"])
        return _res(ok, {k: d[k] for k in ("situations", "compared", "mismatches", "uncounted", "errors",
                                           "notComputed", "otherRandom", "redraws", "paths", "examples", "seed")},
                    {"situations": d["situations"], "chunks": d["chunks"]})

    def c_3_14b(self):
        # A row whose every event is about speed or order is never run by a damage computation; it is active in the
        # 3.14 generator's speed situations (3.4c's run), so its count is its damage-mode count plus its speed-mode
        # count. Every other row counts its damage-mode situations only (decisions.md, "Made during build", row
        # "Phase 3 verify (U13 finish): 3.14b for the speed-only rows and the row focus").
        d = self.diff()
        speed_only = set(d.get("speedOnlyRows", []))
        sp = self.speeddiff().get("perHandlerComputed", {}) if speed_only & set(d["portedRows"]) else {}
        need = self._scaled("3.14b", "min_per_handler")
        count = {h: d["perHandlerComputed"].get(h, 0) + (sp.get(h, 0) if h in speed_only else 0) for h in d["portedRows"]}
        low = {h: v for h, v in count.items() if v < need}
        return _res(not low and bool(d["portedRows"]),
                    {"needed": need, "ported_rows": len(d["portedRows"]), "below": low, "per_row_counted": count,
                     "speed_only_rows": sorted(speed_only & set(d["portedRows"])),
                     "per_handler_computed": d["perHandlerComputed"], "per_handler_active": d["perHandler"],
                     "speed_mode_per_handler_computed": sp},
                    {"ported_rows": len(d["portedRows"])})

    def c_3_14c(self):
        d = self.diff()
        return _res(d["threePlusShare"] >= T["3.14c"]["min_share_three_plus"],
                    {"three_plus_share": d["threePlusShare"], "three_plus": d["threePlus"], "situations": d["situations"]},
                    {"situations": d["situations"]})

    def c_3_14d(self):  # U11: >= 500,000 situations with every batched spread guess compared
        d = self.diff()
        g = d["guesses"]
        need = self.count_mark("3.14d", "min_situations_all_guesses", self.n["guesses_n"])
        ok = g["situations"] >= need and g["compared"] > 0 and g["mismatches"] == 0 and d["errors"] == 0
        return _res(ok, g | {"needed": need}, {"situations": g["situations"], "guesses": g["compared"]})

    def c_3_14e(self):
        d = self.diff()
        need = self._scaled("3.14e", "min_per_value")
        low = {k: v for k, v in d["values"].items() if v < need}
        return _res(not low and bool(d["values"]) and d["valueErrors"] == 0,
                    {"needed": need, "below": low, "values": d["values"], "value_errors": d["valueErrors"],
                     "features": d["dimensions"]}, {"values": len(d["values"])})

    # ---- 3.15 state reader --------------------------------------------------------------------------------
    def c_3_15a(self):
        s = self.state()
        sc = self.scenarios()
        need = self.count_mark("3.15a", "min_points", self.n["state_points"])
        ok = (s["points"] >= need and s["fieldMismatches"] == 0 and s["packMismatches"] == 0 and s["errors"] == 0
              and s["readerChanged"] == 0 and all(s["bySeat"].get(x) for x in ("p1", "p2"))
              and sc["count"] > 0 and sc["stateMismatchesCount"] == 0 and sc["inputDriftCount"] == 0
              and sc["errorsCount"] == 0)
        return _res(ok, {"points": s["points"], "bySeat": s["bySeat"], "byKind": s["byKind"],
                         "fieldMismatches": s["fieldMismatches"], "packMismatches": s["packMismatches"],
                         "readerChanged": s["readerChanged"], "errors": s["errors"], "examples": s["examples"],
                         "scenario_states": sc["count"], "scenario_state_mismatches": sc["stateMismatches"],
                         "scenario_input_drift": sc["inputDrift"]},
                    {"points": s["points"], "scenario_states": sc["count"]})

    def c_3_15b(self):
        rt = self.state()["roundTrip"]
        ok = (rt.get("pairs", 0) > 0 and rt.get("mismatches", 0) == 0 and rt.get("rereadMismatches", 0) == 0
              and rt.get("unsupported", 0) == 0)
        return _res(ok, rt, {"pairs": rt.get("pairs", 0)})

    def c_3_15c(self):
        c = self.coverage()
        return _res(len(c["fieldsMissing"]) <= T["3.15c"]["max_missing"], {"fieldsMissing": c["fieldsMissing"]},
                    {"rows": c["rows"]})

    def c_3_15d(self):
        p = self.pairs()
        r, plant = p["pairs"], p["plant"]
        need = self.count_mark("3.15d", "pairs", self.n["pairs"])
        ok = r["pairs"] >= need and r["identical"] == r["pairs"] and plant["differing"] > 0
        return _res(ok, {"pairs": r, "planted_peek": {k: plant[k] for k in ("pairs", "identical", "differing")}},
                    {"pairs": r["pairs"]})

    # ---- 3.16 (U11) ---------------------------------------------------------------------------------------
    def c_3_16a(self):  # U11 (and U9's port): bucket damage and Speed equal the reference with that spread
        m = self.narrow()
        d = self.diff()
        sd = self.speeddiff()
        bv, sv = m["bucketValues"], m["speedValues"]
        g, gs = d["guesses"], sd["guessSpeeds"]
        need_pairs = self.count_mark("3.16a", "min_pairs", 1)
        need_gen = self.count_mark("3.16a", "min_generated", min(self.n["guesses_n"], self.n["speed_guesses_n"]))
        ok = (self._narrow_base_ok(m) and bv["compared"] >= need_pairs and bv["mismatches"] == 0
              and sv["compared"] > 0 and sv["mismatches"] == 0
              and g["situations"] >= need_gen and g["compared"] > 0 and g["mismatches"] == 0
              and gs["situations"] >= need_gen and gs["compared"] > 0 and gs["mismatches"] == 0)
        return _res(ok, {"real_games": {"bucket_values": bv, "speed_values": sv,
                                        "examples": {k: (m.get("examples") or {}).get(k, []) for k in ("bucketValues", "speedValues")}},
                         "generated_damage": g, "generated_speed": gs, "needed_pairs": need_pairs,
                         "needed_generated": need_gen},
                    {"bucket_values": bv["compared"], "generated_damage": g["situations"], "generated_speed": gs["situations"]})

    def c_3_16b(self):  # U11: every probability equals the independent recompute (vespasian/calc/probcheck.py)
        m = self.narrow()
        pc, pr = m["probcheck"], m["probabilities"]
        ok = pc["passed"] and pc["records"] == pr["compared"] and pr["mismatches"] == 0
        return _res(ok, {"independent_recompute": pc, "harness_probabilities": pr}, {"records": pc["records"]})

    def c_3_16c(self):  # U11 (orders: U9's port): ruled-out buckets equal those with the reference's values
        m = self.narrow()
        need = self.count_mark("3.16c", "min_games", self.n["narrow_games"])
        o = m["orderRef"]
        ok = (self._narrow_base_ok(m) and m["games"] >= need and m["refCompared"] > 0 and m["refMismatch"] == 0
              and m["refOtherRandomComputed"] == 0 and o["mismatches"] == 0 and m["orderPriority"]["mismatches"] == 0)
        return _res(ok, {"games": m["games"], "hits_compared": m["refCompared"], "hit_mismatches": m["refMismatch"],
                         "hit_not_computed": m["refNotComputed"], "reference_evaluations": m["refEvaluations"],
                         "other_random": m["refOtherRandom"], "other_random_computed": m["refOtherRandomComputed"],
                         "orders": o, "order_priorities": m["orderPriority"], "needed": need,
                         "examples": {k: (m.get("examples") or {}).get(k, []) for k in ("refMismatch", "orderRef", "orderPriority",
                                                                                       "refOtherRandom")}},
                    {"games": m["games"], "hits": m["refCompared"], "orders": o["compared"]})

    # ---- 3.17 binding -------------------------------------------------------------------------------------
    def c_3_17a(self):  # U10: 1,000 games, 0 extra processes, 0 battle-state messages while facts are computed
        r = self.processes_run()
        need = self.count_mark("3.17a", "games", self.n["process_games"])
        ok = (r["games"] >= need and r["decisions"] > 0 and r["processes"] <= T["3.17a"]["max_extra_processes"]
              and not r["childrenAfter"] and r["messages"] <= T["3.17a"]["max_state_messages"])
        return _res(ok, r | {"needed": need}, {"games": r["games"]})

    def c_3_17b(self):
        c = self.cargo_scenarios()
        s = self.scenarios()
        ok = c["ok"] and s["tally"]["passed"] and s["tally"]["compared"] == s["count"]
        return _res(ok, {"cargo": c, "binding": {"scenarios": s["count"], "tally": s["tally"]}}, {"scenarios": s["count"]})

    def c_3_17c(self):  # U10: 100,000 decisions, 3 runs, 8 workers, bit for bit
        d = self.determinism()
        need = self.count_mark("3.17c", "decisions", self.n["det_decisions"])
        split = {}
        for share, recs in d["digests"].items():
            if len({x["digest"] for x in recs}) != 1 or len({x["decisions"] for x in recs}) != 1:
                split[share] = recs
        same_worker = [share for share, recs in d["digests"].items() if len({x["worker"] for x in recs}) != len(recs)]
        common = {x["digest"] for x in d["commonDigests"]}
        workers_ok = d["shares"] == (T["3.17c"]["workers"] if self.formal else self.processes)
        ok = (d["decisions"] >= need and not split and not same_worker and len(common) == 1 and workers_ok
              and all(len(v) == T["3.17c"]["runs"] for v in d["digests"].values()))
        return _res(ok, {"decisions": d["decisions"], "needed": need, "shares": d["shares"], "runs": d["runs"],
                         "per_share": d["per_share"], "shares_differing": split, "share_on_one_worker_twice": same_worker,
                         "common_decisions": d["common"], "common_digests_distinct": len(common),
                         "common_runs": len(d["commonDigests"])},
                    {"decisions": d["decisions"], "runs": d["runs"], "workers": d["shares"]})

    def c_3_17d(self):
        r = self.node_tests(["engine/test/calc_binding.test.js"], r"3\.17d")
        return _res(r["ok"], r, {"tests": r["tests"]})

    def c_3_17e(self):
        b = self.binding()
        comparing = [j for j in self.jobs if j.get("calc")]
        others = [j["name"] for j in comparing if j["calc"].get("binding") != T["3.17e"]["binding"]]
        ok = (b["calc"]["binding"] == T["3.17e"]["binding"] and b["addonExists"] and b["calc"]["addonPath"].endswith(".node")
              and not others)
        return _res(ok, {"binding": b["calc"], "jobs_through_other_binding": others, "jobs_checked": len(comparing)},
                    {"jobs": len(comparing)})

    def c_3_18(self):  # U12: decided by 3.7
        """'caching not needed; not built' (pass) only when 3.7 reached F uncached. When 3.7 missed F uncached a cache
        is needed, and passing would take the identity run (2,000,000 decisions), the 1-in-1,000 audit hook and 20 of
        20 planted cache errors caught; none of that exists until the user decides (U12 stopped and asked), so the
        check fails and says why. A cache is never assumed: the fact path is asserted to load no cache code."""
        r7 = self.cache.get("3.7")
        source = "this call"
        if r7 is None:
            prev = self.out / "verify.json"
            m = None
            if prev.exists():
                m = ((json.loads(prev.read_text()).get("checks") or {}).get("3.7") or {}).get("measured")
            if not m:
                return _res(False, {"status": "3.7 has no result to decide from: run 3.7 first (it runs before 3.18 "
                                              "in a full call)"})
            r7, source = m, "the last 3.7 result in verify.json"
        f = T["3.7"]["min_decisions_per_s"]
        cache_files = sorted(str(x.relative_to(ROOT)) for x in (ROOT / "engine" / "src" / "calc").glob("*cache*"))
        uncached = r7.get("caching") is False and not cache_files
        met = (uncached and r7.get("fact_decisions_per_s") is not None and r7["fact_decisions_per_s"] >= f
               and r7.get("last_5min_fact_decisions_per_s") is not None and r7["last_5min_fact_decisions_per_s"] >= f)
        measured = {"from": source, "uncached": uncached, "cache_code": cache_files,
                    "fact_decisions_per_s": r7.get("fact_decisions_per_s"),
                    "last_5min_fact_decisions_per_s": r7.get("last_5min_fact_decisions_per_s"), "f": f}
        if met:
            return _res(True, measured | {"status": "caching not needed; not built"})
        return _res(False, measured | {"status": "caching needed (3.7 missed F uncached) but not built: U12 stopped "
                                                 "and asked the user (no identity run, audit hook or planted cache errors "
                                                 "exist)"})

    # ---- 3.19 manifest ------------------------------------------------------------------------------------
    def c_3_19a(self):
        r = self.node_tests(["engine/test/calc_binding.test.js", "engine/test/calc_gen.test.js"], r"3\.19a")
        return _res(r["ok"], r, {"tests": r["tests"]})

    def c_3_19b(self):
        r = self.node_tests(["engine/test/calc_binding.test.js"], r"3\.19b")
        return _res(r["ok"], r, {"tests": r["tests"]})

    def c_3_19c(self):
        t = self.pytest("3.19c", "tests/phase3/test_manifest.py")
        # live: the writer refuses this call's own verify result before the call is complete
        live = manifestlib.refusal({"formal": self.formal, "checks": {}}, self.bh)
        return _res(t["ok"] and isinstance(live, str), {"tests": t, "refused_now": live}, {"tests": t["passed"]})

    def c_3_19d(self):
        c = self.coverage()
        sources = json.loads(SOURCES.read_text())
        missing = manifestlib.missing_sources(c["tableRows"], sources)
        core = ["sim/battle-actions.ts", "sim/pokemon.ts", "sim/battle-queue.ts", "sim/battle.ts"]
        core_missing = [f for f in core if f not in (sources.get("files") or {})]
        ok = (len(missing) <= T["3.19d"]["max_missing"] and not core_missing and not c["sourceDiffs"]
              and c["installedCommit"] == sources.get("showdown_commit") == FROZEN["showdown_commit"])
        return _res(ok, {"missing": missing, "core_and_speed_missing": core_missing,
                         "installed_differs": c["sourceDiffs"], "installed_commit": c["installedCommit"],
                         "files": c["sources"]["files"]}, {"files": len(c["sources"]["files"])})

    # ---- 3.20 Rust hygiene ---------------------------------------------------------------------------------
    def c_3_20a(self):
        from vespasian.calc.build import build as cargo_build
        b = self.py_task("3.20a:build", lambda: cargo_build(ROOT))
        tracked = subprocess.run(["git", "ls-files", "--error-unmatch", "calc/Cargo.lock"], cwd=ROOT,
                                 capture_output=True, text=True).returncode == 0
        unchanged = subprocess.run(["git", "diff", "--quiet", "HEAD", "--", "calc/Cargo.lock"], cwd=ROOT).returncode == 0
        ok = (b["build_hash"] == self.bh and b["embedded_hash"] == self.bh and tracked and unchanged
              and b["command"].startswith(T["3.20a"]["command"]))
        return _res(ok, {"build": b, "cargo_lock_committed": tracked, "cargo_lock_unchanged": unchanged},
                    {}, {"addon": b["addon"]})

    def c_3_20b(self):
        from vespasian.calc.hygiene import forbidden_hits
        hits = forbidden_hits(ROOT)
        return _res(not hits, {"hits": hits, "patterns": list(T["3.20b"]["forbidden"])})

    def c_3_20c(self):
        from vespasian.calc.hygiene import build_env, home_cargo_listing
        before = home_cargo_listing()
        target = self.out / "clean-build-target"
        shutil.rmtree(target, ignore_errors=True)
        env = build_env(ROOT)
        env["CARGO_TARGET_DIR"] = str(target)
        t0 = time.monotonic()
        p = self.py_task("3.20c:clean-build", lambda: subprocess.run(["cargo", "build", "--release", "--locked"],
                                                                     cwd=ROOT / "calc", env=env, capture_output=True,
                                                                     text=True))
        seconds = round(time.monotonic() - t0, 1)
        shutil.rmtree(target, ignore_errors=True)
        after = home_cargo_listing()
        registry = ROOT / ".cache" / "cargo" / "registry"
        crates = sorted(x.name for x in (registry / "cache").glob("*/*.crate")) if (registry / "cache").is_dir() else []
        ok = p.returncode == 0 and before == after and bool(crates) and env["CARGO_HOME"] == str(ROOT / ".cache" / "cargo")
        return _res(ok, {"clean_build_ok": p.returncode == 0, "clean_build_seconds": seconds,
                         "home_cargo_before": before, "home_cargo_after": after, "home_cargo_unchanged": before == after,
                         "cargo_home": env["CARGO_HOME"], "crates_in_project": len(crates),
                         "tail": None if p.returncode == 0 else (p.stderr or "")[-2000:]}, {"crates": len(crates)})

    def c_3_20d(self):
        from vespasian.calc.hygiene import rust_versions
        v = rust_versions()
        ok = v["rustc"] == T["3.20d"]["rustc_version"] and v["cargo"] == T["3.20d"]["cargo_version"]
        return _res(ok, v)

    # ---- 3.21, standing rules ---------------------------------------------------------------------------
    def c_3_21(self, verify: dict | None = None):
        rows = (verify or {}).get("checks", {})
        ran = {c: r.get("build_hash") for c, r in rows.items()
               if c not in ("3.21", "exit") + BOT_ONLY and r.get("status") not in (None, "not_run")}
        now = build_state()
        stale = {c: h for c, h in ran.items() if h != now["source_hash"]}
        ok = bool(ran) and not stale and now["addon_hash"] == now["source_hash"] == self.bh
        return _res(ok, {"build_hash": self.bh, "source_hash_now": now["source_hash"], "addon_hash": now["addon_hash"],
                         "rows_checked": len(ran), "stale_rows": stale}, {"rows": len(ran)})

    def c_reg(self):
        """The whole fast suite, except the tests of check 3.8 (BOT_TEST_PATTERN), which `verify phase-3-bot` runs."""
        from vespasian.verify import fast
        left = bot_test_names()
        r = self.py_task("reg:fast", lambda: fast.run(self.out / "fast.json", node_skip=BOT_TEST_PATTERN))
        return _res(r["passed"], {"suites": [{k: s[k] for k in ("name", "command", "passed", "seconds", "summary")}
                                             for s in r["suites"]], "seconds": r["seconds"], "target_s": r["target_s"],
                                  "within_target": r["within_target"],
                                  "left_to_3_8": {"pattern": BOT_TEST_PATTERN, "tests": left,
                                                  "run_by": "verify phase-3-bot (3.8), after the formal pass"},
                                  "failed_tails": {s["name"]: s["tail"] for s in r["suites"] if not s["passed"]}},
                    {"left_to_3_8": len(left)}, {"fast_json": r.get("path")})

    def c_exit(self):
        r, _ = exit_check()
        return _res(r["status"] == "pass", r["measured"])

    def fn_for(self, cid: str):
        return getattr(self, "c_" + cid.replace(".", "_"))


# ------------------------------------------------------------------------------------- verify.json helpers
def exit_check() -> tuple[dict, int]:
    status = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True)
    lines = status.stdout.splitlines() if status.returncode == 0 else None
    runs_absent = not RUNS_DIR.exists()
    ok = runs_absent and lines == []
    res = {"title": TITLES["exit"], "status": "pass" if ok else "fail",
           "measured": {"runs_phase_3_absent": runs_absent, "git_status_clean": lines == [],
                        "git_status": (lines or [])[:50]},
           "threshold": dict(T["exit"]), "at": _now(), "env": snapshot()}
    return res, 0 if ok else 1


def _blank(cid: str) -> dict:
    return _jsonable({"title": TITLES[cid], "status": "not_run", "not_built": NOT_BUILT.get(cid), "measured": None,
                      "threshold": dict(T[cid]), "counts": {}, "seeds": {}, "run_seed": None, "build_hash": None,
                      "formal": None, "env": None, "started": None, "finished": None, "seconds": None,
                      "artifacts": {}, "run_by": "bot" if cid in BOT_ONLY else "verify"})


def _summary(checks: dict) -> dict:
    by = {s: [c for c, x in checks.items() if x["status"] == s] for s in ("pass", "fail", "error", "not_run")}
    not_built = [c for c, x in checks.items() if x.get("status") == "fail" and x.get("not_built")]
    stop = []
    for c, x in checks.items():
        m = x.get("measured") or {}
        if x.get("status") in ("fail", "error") and isinstance(m, dict) and (m.get("mismatches") or 0) > 0:
            stop.append(f"{c}: {m.get('mismatches')} mismatches (an exact check below 0 mismatches)")
    d12 = (checks.get("3.12d") or {}).get("measured") or {}
    if isinstance(d12, dict) and d12.get("share_toward_cap") is not None and d12["share_toward_cap"] > T["3.12d"]["max_share"]:
        stop.append(f"3.12d: 'not computed' share {d12['share_toward_cap']:.4%} is over 1%")
    return {"pass": len(by["pass"]), "fail": len(by["fail"]), "error": len(by["error"]), "not_run": len(by["not_run"]),
            "failed": by["fail"], "errors": by["error"], "not_run_ids": by["not_run"], "not_built": not_built,
            "stop_and_ask": stop,
            "all_pass": all(checks[c]["status"] == "pass" for c in manifestlib.REQUIRED_CHECKS if c in checks)}


def _skeleton(formal, run_seed, counts, build, processes) -> dict:
    return {"phase": 3, "started": _now(), "finished": None, "formal": formal, "full_call": False,
            "run_seed": run_seed, "seeds": {}, "build": build, "build_hash": build["source_hash"],
            "binding": "napi-rs", "git": git_info(), "frozen": dict(FROZEN), "operating_point": dict(OPERATING_POINT),
            "processes": processes, "counts": _jsonable(counts),
            "command": " ".join(["python -m vespasian.verify", *sys.argv[1:]]), "env": {"start": snapshot()},
            "checks": {cid: _blank(cid) for cid in CHECK_IDS}, "jobs": [], "summary": None, "history": []}


def _load(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        v = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return v if v.get("phase") == 3 else None


def _write(v: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(v, indent=1, default=str, ensure_ascii=False))
    tmp.replace(path)


def parse_only(only) -> list[str] | None:
    if only is None:
        return None
    ids = [x.strip() for part in (only if isinstance(only, (list, tuple)) else [only]) for x in part.split(",") if x.strip()]
    for x in ids:
        if x not in CHECK_IDS:
            raise UnknownCheck(x)
    bot = [x for x in ids if x in BOT_ONLY]
    if bot:
        raise BotOnly(", ".join(bot))
    return ids


def _order(todo: list[str]) -> list[str]:
    first = [c for c in FIRST if c in todo]
    last = [c for c in LAST if c in todo]
    return first + [c for c in todo if c not in first and c not in last] + last


def _review_text(v: dict, n: int, hours: float, running: str | None, progress: Path = PROGRESS) -> str:
    s = _summary(v["checks"])
    lines = read_progress(progress)
    latest: dict[str, dict] = {}
    for x in lines[-2000:]:
        latest[x.get("check")] = x
    recent = [x for x in latest.values() if time.time() - float(x.get("time", 0)) < 900]
    env = snapshot()
    power = "on mains power" if env.get("ac") else "on battery (logged only; a run on battery counts)"
    out = [f"\n### Review {n} ({_now()}, {'formal' if v['formal'] else 'development'} call, run seed {v['run_seed']}, "
           f"build {v['build_hash'][:12]}..., {hours:.1f} hours in)\n",
           f"- Passed so far: {s['pass']}; failed: {', '.join(s['failed']) or 'none'}; errors: "
           f"{', '.join(s['errors']) or 'none'}; not run yet: {s['not_run']}.",
           f"- Running now: {running or 'nothing'} ({TITLES.get(running, '')})." if running else "- Running now: nothing.",
           f"- Power and heat: {power}; thermal state {env.get('thermal_state')}."]
    if recent:
        out.append("- Latest progress lines (last 15 minutes):")
        for x in sorted(recent, key=lambda y: str(y.get("check"))):
            out.append(f"  - {x.get('check')}: {x.get('done')} of {x.get('target')} done, {x.get('mismatches')} "
                       f"mismatches, {x.get('errors')} errors")
    else:
        out.append("- No progress line in the last 15 minutes: the run may be stalled; check it now.")
    if s["stop_and_ask"]:
        out.append(f"- Stop-and-ask cases found: {'; '.join(s['stop_and_ask'])}.")
    return "\n".join(out) + "\n"


def append_review(text: str, report: Path = REPORT) -> None:
    """Appends a review under the report's "## Progress reviews" section (at its end)."""
    t = report.read_text() if report.exists() else ""
    head = "## Progress reviews"
    if head not in t:
        t = t.rstrip("\n") + f"\n\n{head}\n"
    a = t.index(head)
    nxt = t.find("\n## ", a + len(head))
    if nxt < 0:
        t = t.rstrip("\n") + "\n" + text
    else:
        t = t[:nxt].rstrip("\n") + "\n" + text + t[nxt:]
    report.write_text(t)


class Reviewer:
    """Every REVIEW_EVERY_S of a call: a progress review (formal: into the report; dev: DIR/progress-reviews.md)."""

    def __init__(self, v: dict, out: Path, formal: bool, state: dict):
        self.v, self.out, self.formal, self.state = v, out, formal, state
        self.t0 = time.time()
        self.n = 0
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._loop, daemon=True)

    def _loop(self):
        while not self._stop.wait(min(60, REVIEW_EVERY_S)):
            if time.time() - self.t0 >= (self.n + 1) * REVIEW_EVERY_S:
                self.n += 1
                text = _review_text(self.v, self.n, (time.time() - self.t0) / 3600, self.state.get("running"),
                                    self.out / "progress.jsonl")
                try:
                    if self.formal:
                        append_review(text)
                    else:
                        with (self.out / "progress-reviews.md").open("a") as f:
                            f.write(text)
                except OSError as e:  # never stop the run for a report write
                    _log(f"progress review not written: {e}")

    def __enter__(self):
        self._t.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._t.join(timeout=5)
        return False


# ------------------------------------------------------------------------------------------------ run
def preflight(todo: list[str], formal: bool) -> dict:
    """Refuses a stale or missing build (3.21), and the planted addon's when 3.13b runs."""
    b = build_state()
    if b["addon_hash"] is None:
        raise Refused(f"the calculator addon {b['addon']} is missing or cannot be loaded: run "
                      "`python -m vespasian.calc.build` first")
    if b["addon_hash"] != b["source_hash"]:
        raise Refused(f"stale build: the addon's built-in build hash {b['addon_hash']} is not the source tree's "
                      f"{b['source_hash']}; run `python -m vespasian.calc.build` and verify again")
    if "3.13b" in todo and b["planted_hash"] != b["planted_expected"]:
        raise Refused(f"stale or missing planted addon {b['planted_addon']} (built-in {b['planted_hash']}, expected "
                      f"{b['planted_expected']}): run `python -m vespasian.calc.build --planted` first")
    return b


def bot_test_names(root: Path = ROOT) -> list[dict]:
    """The fast tests of check 3.8: every `test('<name>', ...)` under engine/test whose name matches BOT_TEST_PATTERN,
    read from the sources (Node leaves tests filtered by --test-skip-pattern out of its report)."""
    out = []
    pat = re.compile(r"""\btest\(\s*(['"`])((?:\\.|(?!\1).)*)\1""")
    for f in sorted((Path(root) / "engine" / "test").rglob("*.js")):
        for m in pat.finditer(f.read_text(errors="replace")):
            name = re.sub(r"\\(.)", r"\1", m.group(2))
            if re.search(BOT_TEST_PATTERN, name):
                out.append({"file": f.relative_to(root).as_posix(), "name": name})
    return out


def run_bot_tests(root: Path = ROOT) -> dict:
    """The tests `reg` leaves to 3.8, run on their own; ok only if every listed test ran and passed."""
    listed = bot_test_names(root)
    files = sorted({x["file"] for x in listed})
    if not files:
        return {"listed": [], "ok": True, "note": "no test is named for 3.8"}
    r = Phase3.node_tests(files, BOT_TEST_PATTERN)
    r["ok"] = r["ok"] and r["pass"] == len(listed) and r["fail"] == 0
    return {"listed": listed, **r}


def showdown_matches_port_list() -> tuple[bool, dict]:
    """The installed Showdown equals the port list calc/data/sources.json (commit and every file checksum): what
    `--write-manifest` requires after the formal call (3.19c)."""
    sources = json.loads(SOURCES.read_text())
    code = ("const {showdownState}=require('./engine/src/calc/manifest');"
            "const s=JSON.parse(require('fs').readFileSync('calc/data/sources.json','utf8'));"
            "process.stdout.write(JSON.stringify(showdownState(Object.keys(s.files))))")
    p = subprocess.run(["node", "-e", code], cwd=ROOT, capture_output=True, text=True)
    installed = json.loads(p.stdout) if p.returncode == 0 and p.stdout.strip() else None
    if not installed:
        return False, {"error": (p.stderr or "")[-1000:] or "no answer"}
    differ = sorted(f for f in set(sources["files"]) | set(installed["files"])
                    if sources["files"].get(f) != installed["files"].get(f))
    ok = installed["showdown_commit"] == sources["showdown_commit"] and not differ
    return ok, {"port_list_commit": sources["showdown_commit"], "installed_commit": installed["showdown_commit"],
                "files": len(sources["files"]), "differing_files": differ[:50]}


class _GatePhase3(Phase3):
    """The preflight gate's checks: formal code, formal marks, but no seed (a seed request is a bug in the gate)."""

    def seed_for(self, name: str, shard: int = 0) -> int:
        raise RuntimeError(f"the preflight gate uses no seed, but asked for {name!r}")


def _why(cid: str, r: dict) -> str:
    """One short reason for a failed gate item."""
    m = r.get("measured") or {}
    if r.get("error"):
        return r["error"][:300]
    if cid == "3.20a" and isinstance(m, dict):
        return (f"calc/Cargo.lock committed: {m.get('cargo_lock_committed')}, unchanged since the last commit: "
                f"{m.get('cargo_lock_unchanged')}, build ok: {bool((m.get('build') or {}).get('build_hash'))}")
    if cid == "3.1c" and isinstance(m, dict):
        probs = list(m.get("reviewProblems") or []) + [f"no reason: {x}" for x in (m.get("notAffectingNoReason") or [])]
        return f"{len(probs)} problem(s), e.g. " + "; ".join(str(x) for x in probs[:3])
    if cid == "reg" and isinstance(m, dict):
        bad = [s["name"] for s in m.get("suites", []) if not s.get("passed")]
        tails = m.get("failed_tails") or {}
        lines = [ln.strip() for t in tails.values() for ln in (t or "").splitlines()
                 if ln.strip().startswith(("✖", "not ok", "FAILED", "E ", "test result: FAILED"))
                 or re.search(r"\bfailed\b", ln)]
        return f"failing suites: {', '.join(bad)}; " + " | ".join(lines[:6])
    return json.dumps(m, default=str)[:300]


def gate(todo: list[str], full: bool, build: dict, out: Path = RUNS_DIR / "preflight") -> dict:
    """The preflight gate of a formal call: the PREFLIGHT_IDS checks in `todo` (and, for a full call, the manifest's
    prerequisite that the installed Showdown matches the port list), run with their formal code and marks before the
    long run. Writes out/preflight.json; records no formal result and no attempt, uses no seed. ok = every item
    passed. Pass marks are the checks' own: the gate only runs them early."""
    out = Path(out)
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True, exist_ok=True)
    p = _GatePhase3(out, 0, True, build)
    items: dict[str, dict] = {}
    t_all = time.monotonic()
    for cid in [c for c in PREFLIGHT_IDS if c in todo]:
        t0 = time.monotonic()
        _log(f"preflight {cid} {TITLES[cid]}")
        try:
            r = p.fn_for(cid)()
            rec = {"status": "pass" if r["ok"] else "fail", "measured": _jsonable(r["measured"])}
        except Exception as e:  # an error in an early check is a refusal too
            rec = {"status": "error", "error": f"{type(e).__name__}: {e}", "traceback": traceback.format_exc()[-3000:]}
        rec["seconds"] = round(time.monotonic() - t0, 2)
        if rec["status"] != "pass":
            rec["why"] = _why(cid, rec)
        _log(f"preflight {cid}: {rec['status'].upper()} ({rec['seconds']} s)" + (f": {rec['why']}" if rec.get("why") else ""))
        items[cid] = rec
    if full:
        t0 = time.monotonic()
        try:
            ok, detail = showdown_matches_port_list()
            rec = {"status": "pass" if ok else "fail", "measured": detail}
        except Exception as e:
            rec = {"status": "error", "error": f"{type(e).__name__}: {e}"}
        rec["seconds"] = round(time.monotonic() - t0, 2)
        if rec["status"] != "pass":
            rec["why"] = rec.get("error") or ("the installed Showdown differs from calc/data/sources.json, so "
                                              f"--write-manifest would refuse: {json.dumps(rec['measured'])[:300]}")
        items["manifest-prerequisite"] = rec
    failed = [k for k, x in items.items() if x["status"] != "pass"]
    res = {"at": _now(), "build_hash": build["source_hash"], "full_call": full, "seconds": round(time.monotonic() - t_all, 2),
           "items": items, "failed": failed, "ok": not failed, "jobs": _jsonable(p.jobs), "env": snapshot()}
    _write(res, out / "preflight.json")
    return res


def run(only=None, out_dir=None, dev: bool = False, run_seed: int | None = None,
        preflight_only: bool = False) -> tuple[dict, int]:
    ids = parse_only(only)
    formal = not dev
    if preflight_only and dev:
        raise Refused("--preflight is the formal call's gate; it takes no --dev")
    out = Path(out_dir) if out_dir else (RUNS_DIR if formal else DEV_DIR)
    out.mkdir(parents=True, exist_ok=True)
    path = out / "verify.json"
    todo = list(VERIFY_IDS) if ids is None else ids
    if ids is None:
        todo.remove("exit")  # run with --exit-check after cleanup
    b = preflight(todo, formal)
    reg = seedlib.SeedRegister(REGISTER)
    processes = FROZEN["workers"] if formal else DEV_PROCESSES
    if formal:
        att = load_attempts()
        done_for = [c for c in todo if attempts_used(att, c) >= MAX_ATTEMPTS]
        if done_for:
            raise Refused(f"attempts used up for {', '.join(done_for)} ({MAX_ATTEMPTS} real failures each) [A1]: stop "
                          "and ask (docs/verification/phase-3-QUESTION.md)")
        if run_seed is None:
            run_seed = seedlib.fresh_run_seed()
        try:
            seedlib.check_fresh(run_seed, reg, fixed=fast_test_seeds())
        except seedlib.SeedReused as e:
            raise Refused(f"3.0b: {e}") from e
        # the preflight gate: refuse to start if a check that is judged in minutes would fail (nothing recorded)
        pf = gate(todo, ids is None, b, out / "preflight")
        if preflight_only:
            return pf, 0 if pf["ok"] else 1
        if not pf["ok"]:
            raise Refused("preflight: the formal call would fail " + "; ".join(
                f"{k} ({pf['items'][k].get('why', '')})" for k in pf["failed"]) +
                f". Nothing was run as a formal result and no attempt was recorded ({out / 'preflight' / 'preflight.json'})")
    else:
        if run_seed is None:
            run_seed = seedlib.fresh_run_seed() % 2**31
        reg.add(run_seed, f"verify phase-3 --dev ({','.join(ids) if ids else 'all'})",
                derived={f"process{k}": run_seed + k for k in range(processes)})
    prev = _load(path)
    v = _skeleton(formal, run_seed, FORMAL if formal else DEV, b, processes)
    v["full_call"] = formal and ids is None
    if prev:
        if ids is not None:
            for cid in CHECK_IDS:
                if cid in prev.get("checks", {}):
                    v["checks"][cid] = prev["checks"][cid]
        elif "3.8" in prev.get("checks", {}):
            v["checks"]["3.8"] = prev["checks"]["3.8"]
        v["history"] = prev.get("history", []) + [{k: prev.get(k) for k in ("started", "finished", "run_seed", "formal",
                                                                             "full_call", "build_hash", "command")}]
    if ids is None:
        v["checks"]["exit"]["note"] = "run with `verify phase-3 --exit-check` after the report is written and runs/phase-3/ deleted"
    p3 = Phase3(out, run_seed, formal, b)
    order = _order(todo)
    run_ids: list[str] = []
    state = {"running": None}

    def save():
        v["seeds"] = dict(p3.seeds)
        v["jobs"] = _jsonable(p3.jobs)
        v["summary"] = _summary(v["checks"])
        v["summary"]["this_call"] = {"ran": run_ids, "passed": [c for c in run_ids if v["checks"][c]["status"] == "pass"]}
        _write(v, path)

    _log(f"{'FORMAL' if formal else 'development'} call, run seed {run_seed}, build {b['source_hash'][:12]}..., "
         f"{processes} processes, {len(order)} checks -> {path}")
    save()
    call_hb = Heartbeat(p3.progress, "verify phase-3", run_seed, len(order), b["source_hash"], done_fn=lambda: len(run_ids),
                        counts_fn=lambda: (p3.seen["mismatches"], p3.seen["errors"]))
    with call_hb, Reviewer(v, out, formal, state):
        for cid in order:
            state["running"] = cid
            rec = _blank(cid)
            rec.update(started=_now(), formal=formal, run_seed=run_seed, build_hash=b["source_hash"])
            _log(f"{cid} {TITLES[cid]}")
            t0 = time.monotonic()
            log = out / "env" / f"{cid}.jsonl"
            log.parent.mkdir(parents=True, exist_ok=True)
            log.unlink(missing_ok=True)
            p3.used = set()
            before = set(p3.seeds)
            env = EnvLogger(log, every_s=ENV_EVERY_S)
            try:
                with env:
                    r = p3.c_3_21(v) if cid == "3.21" else p3.fn_for(cid)()
                rec.update(status="pass" if r["ok"] else "fail", measured=_jsonable(r["measured"]),
                           counts=_jsonable(r["counts"]), artifacts=r["artifacts"], not_built=r.get("not_built"))
                if r.get("note"):
                    rec["note"] = r["note"]
                    _log(f"  {cid}: {r['note']}")
            except Exception as e:  # recorded as an error; the other checks still run
                rec.update(status="error", error=f"{type(e).__name__}: {e}", traceback=traceback.format_exc()[-4000:])
            rec["seeds"] = {"run_seed": run_seed, **{k: p3.seeds[k] for k in p3.seeds if k not in before},
                            "shared_runs": sorted(p3.used)}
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
            _log(f"{cid}: {rec['status'].upper()}{flag} ({rec['seconds']} s)" + (f" [{rec['error']}]" if rec.get("error") else ""))
            save()
        state["running"] = None
    v["finished"] = _now()
    v["env"]["end"] = snapshot()
    save()
    code = 0 if run_ids and all(v["checks"][c]["status"] == "pass" for c in run_ids) else 1
    return v, code


def write_manifest_cmd(out_dir=None) -> tuple[dict, int]:
    """`--write-manifest` (3.19c): only after one full formal call in which every required check passed."""
    out = Path(out_dir) if out_dir else RUNS_DIR
    v = _load(out / "verify.json")
    if v is None:
        raise Refused(f"no verify result at {out / 'verify.json'}: run the formal suite first")
    b = build_state()
    if b["addon_hash"] != b["source_hash"]:
        raise Refused(f"stale build: the addon is {b['addon_hash']}, the source tree {b['source_hash']}")
    reason = manifestlib.refusal(v, b["source_hash"])
    if reason is None and not v.get("full_call"):
        reason = "the verify result is not one full formal call (`verify phase-3` without --only)"
    if reason is None:
        other = [c for c in manifestlib.REQUIRED_CHECKS if v["checks"][c].get("run_seed") != v.get("run_seed")]
        if other:
            reason = f"checks {', '.join(other)} were not run in that same formal call"
    sources = json.loads(SOURCES.read_text())
    if reason is None and not showdown_matches_port_list()[0]:
        reason = "the installed Showdown does not match the port list calc/data/sources.json"
    if reason is not None:
        raise Refused(f"manifest not written: {reason}")
    m = manifestlib.write_manifest(MANIFEST, v, b["source_hash"], sources)
    return {"written": str(MANIFEST.relative_to(ROOT)), "manifest": m}, 0


def bot(out_dir=None) -> tuple[dict, int]:
    """`verify phase-3-bot` (3.8): only after every other formal check passed on the current build."""
    out = Path(out_dir) if out_dir else RUNS_DIR
    path = out / "verify.json"
    v = _load(path)
    if v is None:
        raise Refused(f"no verify result at {path}: 3.8 runs only after the formal suite has passed")
    b = build_state()
    reason = manifestlib.refusal(v, b["source_hash"])
    if b["addon_hash"] != b["source_hash"]:
        reason = reason or f"stale build: the addon is {b['addon_hash']}, the source tree {b['source_hash']}"
    if reason is not None:
        raise Refused(f"3.8 not run: {reason}")
    rec = _blank("3.8")
    # the fast tests `reg` leaves to 3.8 (BOT_TEST_PATTERN) run here; U14 keeps them as part of 3.8's pass mark
    tests = run_bot_tests()
    rec.update(started=_now(), formal=False, run_seed=v.get("run_seed"), build_hash=b["source_hash"], status="fail",
               not_built="U14 (the bot switch to the verified calculator)",
               measured={"not_built": "not built yet: built in U14 (the bot switch to the verified calculator)",
                         "bot_tests": _jsonable(tests)},
               finished=_now())
    _log("3.8: NOT BUILT YET (built in U14); this check fails until then")
    v["checks"]["3.8"] = rec
    _write(v, path)
    return {"3.8": rec}, 1
