"""`verify phase-1`: every Phase 1 check at its formal count, written to one machine-readable file.

    run(only=None, out_dir=runs/phase-1, fast=False, run_seed=None, cooldown_s=None) -> (verify, exit_code)
        Runs the checks (all of them, or the ids in `only`, merged into an existing DIR/verify.json) and
        writes DIR/verify.json after every check, so a long run's progress is always on disk:
        {"phase": 1, "started", "finished", "git", "frozen", "formal", "run_seed", "counts", "checks": {id: {
            "title", "status" (pass | fail | error | not_run), "measured", "threshold", "counts", "seeds",
            "env", "started", "finished", "seconds", "artifacts", "note"?, "error"?}}, "summary"}
        exit_code is 0 only if every check run in this call passed.
    exit_check() -> (result, exit_code): check `exit` (after cleanup): runs/phase-1/ is gone and `git status`
        is clean. Writes nothing.

Formal counts are the plan's (docs/verification/phase-1.md, "Every check"; pass marks in thresholds.py).
`fast=True` runs every check at small counts as a smoke test of this entry point; such a file says
"formal": false and its results are not the formal ones (a count mark is then applied to the asked count).

Seeds: one run seed (fresh from the OS unless given; recorded) and, for each run inside a check, a seed
derived from it by name (sha256), so every formal run uses fresh seeds and is reproducible from verify.json.
Power and heat: every check runs inside an EnvLogger (a `pmset -g batt` and thermal-state snapshot at its
start, every 60 s and at its end; standing rule, check 1.7c); the snapshots are summarised in the check's
"env" and kept in full in DIR/env/<id>.jsonl.

Several checks share one run (e.g. the 10,000 games of 1.1a also give 1.1c and 1.8b); a run is made once
per call and reused. The throughput run (1.7a-c) is made first, after an idle cool-down (Phase 0 measured
S0 after a 10-minute idle too), so no other check's heat is in it.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

from vespasian.config import FROZEN, OPERATING_POINT, FrozenSettingError, run_config
from vespasian.envlog import EnvLogger, snapshot
from vespasian.verify.thresholds import THRESHOLDS

ROOT = Path(__file__).resolve().parents[2]
RUNS_DIR = ROOT / "runs" / "phase-1"
REPORT = ROOT / "docs" / "verification" / "phase-1.md"
COMMITTED_TABLE = ROOT / "data" / "stats-table.json.gz"
HARNESS = "engine/src/harness"

# Every check id, in report order (docs/verification/phase-1.md, "Every check"), with a short title.
CHECKS: tuple[tuple[str, str], ...] = (
    ("1.1a", "10,000 random-vs-random games in 8 workers: all finish, 0 crashes, 0 hangs, 0 invalid choices"),
    ("1.1b", "Installed Showdown commit equals Phase 0's pin"),
    ("1.1c", "Format id read back as gen9championsvgc2026regmd in every game; no other value accepted"),
    ("1.1d", "Items Reg M-C bans and Reg M-D allows, from Showdown's data; fixture team rejected by M-C, "
             "accepted by M-D, 20 of 20 games finish"),
    ("1.2a", "Soundness: >= 50,000 decisions from our list, 0 invalid, every unavailable refusal handled"),
    ("1.2b", "Completeness: at 5,000 points our list equals what Showdown does not call invalid"),
    ("1.2c", "The 12 named scenario tests pass"),
    ("1.2d", "No leak: 200 pairs differing only in hidden state give identical lists"),
    ("1.2e", "Harnesses catch planted faults (invalid option, missing option, extra option, peeking builder)"),
    ("1.2f", "List builder loads no simulator code; same list for a deep-frozen request (500 requests)"),
    ("1.3a", "Opponent's nature absent and own sheet unchanged in 1,000 games"),
    ("1.3b", "200 pairs differing only in the opponent's hidden spread: byte-identical data at preview"),
    ("1.3c", "Open-sheet fields match the true team in 1,000 games"),
    ("1.4a", "200 games replay to an identical log, in process and across a restart, refusals included"),
    ("1.4b", "`replay <game-id>` prints one game's protocol log from its record"),
    ("1.5a", "1,000,000 bridge round trips: 0 lost, duplicated or cross-wired"),
    ("1.5b", "kill -9 a worker: games discarded, worker replaced, play resumes within 10 s, no deadlock (10/10)"),
    ("1.5c", "Bridge counters detect a planted dropped, duplicated and cross-wired reply"),
    ("1.6a", "Random bot uniform at three fixed states (10,000 draws each, chi-square p > 0.01)"),
    ("1.6b", "Max-damage bot: 20 of 20 hand-built positions correct"),
    ("1.6c", "Max-damage bot: one test per rule passes; identical decisions in 200 hidden-information pairs"),
    ("1.6d", "Random vs random: 50% +/- 4% over 1,000 games (team-swapped pairs)"),
    ("1.6e", "Max-damage beats random >= 80% over 1,000 games (team-swapped pairs)"),
    ("1.6f", "1.6d and 1.6e: the two halves of the pairs within 4 points"),
    ("1.6g", "Tie-breaks written in the report before the bot played a counted game"),
    ("1.7a", "Throughput through the bridge, 20 minutes: >= 0.70 x S0 = 4,079.6 decisions/s"),
    ("1.7b", "Memory growth over the last 15 minutes of the 1.7a run < 5%"),
    ("1.7c", "1.7a ran at the frozen settings; power and heat logged at least once a minute"),
    ("1.8a", "Turn cap and engine tie recorded as draws worth 0.5 each (5 scripted cases)"),
    ("1.8b", "Draw and cap rate over the 10,000 games of 1.1a"),
    ("1.8c", "An injected draw rate above 1% writes an alert and stops nothing"),
    ("1.9a", "280 stats files re-downloaded, checksums equal Phase 0's"),
    ("1.9b", "Two independent pool scripts give the same 100 in the same order"),
    ("1.9c", "Pool rule: 100 entries, 0 Mega, 0 cosmetic, battle-different forms separate, 100th >= 2,000"),
    ("1.9d", "Pool list equals Phase 0's frozen list entry for entry"),
    ("table", "Compact stats table reproduces the raw files for every row, with source checksums"),
    ("reg", "Whole fast suite passes (target under 5 minutes)"),
    ("exit", "After cleanup: runs/phase-1/ gone and git status clean"),
)
CHECK_IDS = tuple(c for c, _ in CHECKS)
TITLES = dict(CHECKS)

# Run sizes. FORMAL are the plan's counts; FAST is a smoke test of this entry point only.
FORMAL = {
    "rr_games_pairs": 5_000,          # 1.1a / 1.1c / 1.8b: 10,000 games
    "items_games": 20,                # 1.1d
    "soundness_decisions": 50_000,    # 1.2a
    "completeness_points": 5_000,     # 1.2b
    "leak_pairs": 200,                # 1.2d
    "plant_soundness_decisions": 2_000, "plant_completeness_points": 100, "plant_leak_pairs": 30,  # 1.2e
    "purity_requests": 500,           # 1.2f
    "views_games": 1_000,             # 1.3a / 1.3c
    "views_pairs": 200,               # 1.3b
    "replay_games": 200, "replay_with_refusals": 10,  # 1.4a (200 random games + 10 with a refused choice)
    "record_pairs": 1,                # 1.4b (2 games recorded, one replayed by the CLI)
    "echo_round_trips": 1_000_000,    # 1.5a
    "kill_trials": 10,                # 1.5b
    "fault_round_trips": 5_000,       # 1.5c (a fault is planted once per 1,000 replies)
    "chi_draws": 10_000,              # 1.6a
    "bot_pairs": 200,                 # 1.6c
    "sanity_pairs": 500,              # 1.6d / 1.6e: 1,000 games each
    "throughput_s": 20 * 60, "throughput_warmup_s": 60, "throughput_sample_s": 60, "cooldown_s": 600,  # 1.7
    "fresh_stats_download": True,     # 1.9a
}
FAST = {
    "rr_games_pairs": 50, "items_games": 4, "soundness_decisions": 2_000, "completeness_points": 40,
    "leak_pairs": 12, "plant_soundness_decisions": 1_000, "plant_completeness_points": 20, "plant_leak_pairs": 12,
    "purity_requests": 100, "views_games": 30, "views_pairs": 12, "replay_games": 10, "replay_with_refusals": 1,
    "record_pairs": 1, "echo_round_trips": 20_000, "kill_trials": 1, "fault_round_trips": 5_000,
    "chi_draws": 2_000, "bot_pairs": 12, "sanity_pairs": 50, "throughput_s": 60, "throughput_warmup_s": 10,
    "throughput_sample_s": 10, "cooldown_s": 0, "fresh_stats_download": False,
}

THROUGHPUT_IDS = ("1.7a", "1.7b", "1.7c")


class UnknownCheck(ValueError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _log(msg: str) -> None:
    print(f"[verify {datetime.now().strftime('%H:%M:%S')}] {msg}", file=sys.stderr, flush=True)


def _sha256(path: Path) -> str | None:
    if not Path(path).exists():
        return None
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def git_info() -> dict:
    def g(*a):
        p = subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True)
        return p.stdout.strip() if p.returncode == 0 else None
    status = g("status", "--porcelain")
    return {"head": g("rev-parse", "HEAD"), "branch": g("rev-parse", "--abbrev-ref", "HEAD"),
            "dirty": bool(status), "status_lines": len(status.splitlines()) if status else 0}


def env_summary(records: list[dict], log_path: Path | None = None) -> dict:
    """Compact form of a check's power and heat snapshots (the full ones are in the .jsonl log)."""
    trim = lambda r: {k: r.get(k) for k in ("tag", "at", "thermal_state", "ac", "low_power_mode", "pmset_batt")}  # noqa: E731
    thermal: dict[str, int] = {}
    for r in records:
        thermal[r.get("thermal_state")] = thermal.get(r.get("thermal_state"), 0) + 1
    return {"snapshots": len(records), "all_on_ac": all(r.get("ac") for r in records) if records else None,
            "thermal_states": thermal, "low_power_mode": sorted({str(r.get("low_power_mode")) for r in records}),
            "first": trim(records[0]) if records else None, "last": trim(records[-1]) if records else None,
            "log": str(log_path) if log_path else None}


def max_gap_s(records: list[dict]) -> float | None:
    ts = [datetime.fromisoformat(r["at"]).timestamp() for r in records if r.get("at")]
    return max((b - a for a, b in zip(ts, ts[1:])), default=None)


def tiebreak_section() -> dict:
    """The report's "Max-damage bot: tie-breaks and readings" section (check 1.6g): its written date and hash."""
    text = REPORT.read_text(encoding="utf-8")
    m = re.search(r"^### Max-damage bot: tie-breaks and readings\n(.*?)(?=^#{2,3} )", text, re.M | re.S)
    if not m:
        return {"present": False}
    body = m.group(1)
    d = re.search(r"\*\*Written (\d{4}-\d{2}-\d{2})", body)
    return {"present": True, "written": d.group(1) if d else None, "chars": len(body),
            "sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
            "filled_in": len(body) > 2000 and "Order of one Pokémon's options" in body}


class Phase1:
    def __init__(self, out_dir: Path, run_seed: int, fast: bool, cooldown_s: float | None = None):
        self.out = Path(out_dir)
        self.run_seed = int(run_seed)
        self.fast = fast
        self.n = dict(FAST if fast else FORMAL)
        if cooldown_s is not None:
            self.n["cooldown_s"] = float(cooldown_s)
        self.jobs: dict[str, dict] = {}
        self.job_env: dict[str, dict] = {}
        self.job_seeds: dict[str, int] = {}
        self.used: set[str] = set()  # shared runs the current check used

    # ---- seeds, subprocesses -------------------------------------------------------------------------
    def seed(self, name: str) -> int:
        d = hashlib.sha256(f"{self.run_seed}:{name}".encode()).digest()
        return int.from_bytes(d[:4], "big") & 0x7FFFFFFF

    def node_json(self, script: str, *args) -> dict:
        argv = ["node", f"{HARNESS}/{script}", *[str(a) for a in args]]
        p = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True)
        lines = [ln for ln in (p.stdout or "").splitlines() if ln.strip()]
        if p.returncode != 0 or not lines:
            raise RuntimeError(f"{' '.join(argv)} failed (exit {p.returncode}): {(p.stderr or '')[-3000:]}")
        return json.loads(lines[-1])

    @staticmethod
    def node_tests(file: str, pattern: str | None = None) -> dict:
        argv = ["node", "--test", "--test-reporter=tap"]
        if pattern:
            argv.append(f"--test-name-pattern={pattern}")
        argv.append(file)
        p = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True)
        passed, failed = [], []
        for m in re.finditer(r"^\s*(not ok|ok) \d+ - (.*?)(?: # (SKIP|TODO).*)?$", p.stdout or "", re.M):
            if m.group(3):
                continue
            (failed if m.group(1) == "not ok" else passed).append(m.group(2))
        return {"command": " ".join(argv), "returncode": p.returncode, "tests": len(passed) + len(failed),
                "pass": len(passed), "fail": len(failed), "passed": passed, "failed": failed,
                "tail": (p.stdout or "")[-2000:] if failed or p.returncode else None}

    def job(self, name: str, fn):
        """Run a shared job once per call, inside its own power-and-heat log."""
        self.used.add(name)
        if name not in self.jobs:
            log = self.out / "env" / f"job-{name}.jsonl"
            _log(f"  run {name} ...")
            t = time.monotonic()
            with EnvLogger(log, every_s=60) as env:
                self.jobs[name] = fn()
            self.job_env[name] = env_summary(env.records, log)
            _log(f"  run {name} done in {time.monotonic() - t:.0f} s")
        return self.jobs[name]

    # ---- shared runs ---------------------------------------------------------------------------------
    def games(self, key: str, matchup: str, pairs: int, **extra) -> dict:
        def fn():
            s = self.seed(key)
            self.job_seeds[key] = s
            args = ["--matchup", matchup, "--pairs", pairs, "--seed", s, "--workers", FROZEN["workers"],
                    "--watchdogMs", THRESHOLDS["1.1a"]["watchdog_s"] * 1000]
            for k, v in extra.items():
                args += [f"--{k}", v]
            # check 1.6g: the tie-break section as it stands when the counted games start
            section = tiebreak_section() if key in ("rr1000", "mr1000") else None
            started = _now()
            r = self.node_json("games.js", *args)
            r["tiebreak_section_at_start"] = section
            r["started_at"] = started
            return r
        return self.job(key, fn)

    def rr10000(self):
        return self.games("rr10000", "random-random", self.n["rr_games_pairs"])

    def throughput(self) -> dict:
        def fn():
            from vespasian.bench.throughput import run as tp_run
            s = self.seed("throughput")
            self.job_seeds["throughput"] = s
            cool = float(self.n["cooldown_s"])
            cool_log = self.out / "env" / "cooldown.jsonl"
            with EnvLogger(cool_log, every_s=60) as cenv:
                if cool > 0:
                    _log(f"  idle cool-down {cool:.0f} s before the throughput run")
                    time.sleep(cool)
            r = tp_run(self.n["throughput_s"], warmup_s=self.n["throughput_warmup_s"],
                       sample_every_s=self.n["throughput_sample_s"], formal=not self.fast,
                       out_dir=self.out / "throughput", seed=s)
            r["cooldown"] = {"seconds": cool, "env": env_summary(cenv.records, cool_log)}
            return r
        return self.job("throughput", fn)

    def pool(self) -> dict:
        def fn():
            import vespasian.pool.run as pool_run
            fresh = bool(self.n["fresh_stats_download"])
            # a fast smoke run reuses the files already in runs/phase-1/stats (download() fetches only
            # missing or wrong ones); the formal run downloads afresh into its own folder
            stats_dir = self.out / "stats" if fresh else RUNS_DIR / "stats"
            if fresh and stats_dir.exists():
                shutil.rmtree(stats_dir)  # 1.9a is a fresh re-download (download() skips files already present)
            table_path = self.out / "stats-table.json.gz"
            r = pool_run.run(stats_dir, download=True, table_path=table_path, write_table=True)
            r["_meta"] = {"stats_dir": str(stats_dir), "fresh_download": fresh, "rebuilt_table": str(table_path),
                          "rebuilt_table_sha256": _sha256(table_path), "committed_table": str(COMMITTED_TABLE),
                          "committed_table_sha256": _sha256(COMMITTED_TABLE)}
            return r
        return self.job("pool", fn)

    # ---- checks --------------------------------------------------------------------------------------
    def at_least(self, got: int, cid: str, key: str, asked: int) -> bool:
        need = THRESHOLDS[cid][key] if not self.fast else asked
        return got >= need

    def c_1_1a(self):
        r = self.rr10000()
        t = THRESHOLDS["1.1a"]
        games = r["games"]
        ok = (self.at_least(games, "1.1a", "games", 2 * self.n["rr_games_pairs"]) and r["finished"] == games
              and r["crashes"] == t["crashes"] and r["hangs"] == t["hangs"] and r["invalid"] == t["invalid"]
              and r["workers"] == t["workers"])
        return ok, {"games": games, "finished": r["finished"], "finished_fraction": r["finished"] / games if games else None,
                    "crashes": r["crashes"], "hangs": r["hangs"], "invalid": r["invalid"],
                    "unavailable_refusals_handled": r["unavailable"], "workers": r["workers"],
                    "worker_restarts": r.get("workerRestarts"), "decisions": r["decisions"], "turns": r["turns"],
                    "wins_by_seat": r["winsBySeat"], "seconds": r["seconds"], "examples": r.get("examples", [])[:5]}, \
            {"games": games}, {"games": self.job_seeds["rr10000"]}, {}

    def c_1_1b(self):
        r = self.node_json("pins.js")
        want = THRESHOLDS["1.1b"]["commit"]
        ok = r["installed"] == want and r["configCommit"] == want and FROZEN["showdown_commit"] == want and not r["error"]
        return ok, {"installed": r["installed"], "engine_config": r["configCommit"],
                    "python_config": FROZEN["showdown_commit"], "error": r["error"],
                    "sources": "package.json, pnpm-lock.yaml (importer and resolved tarball), installed folder"}, {}, {}, {}

    def c_1_1c(self):
        r = self.rr10000()
        fmt = THRESHOLDS["1.1c"]["format_id"]
        rejected = []
        for bad in ("gen9championsvgc2026regmc", "gen9championsvgc2026regmdbo3", "gen9championsrandomdoublesbattle"):
            try:
                run_config(format_id=bad)
            except FrozenSettingError:
                rejected.append(bad)
        ok = (self.at_least(r["games"], "1.1c", "games", 2 * self.n["rr_games_pairs"])
              and r["formatChecked"] == r["games"] and r["formatIds"] == {fmt: r["games"]} and len(rejected) == 3)
        return ok, {"games": r["games"], "format_checked": r["formatChecked"], "format_ids": r["formatIds"],
                    "checked_fraction": r["formatChecked"] / r["games"] if r["games"] else None,
                    "python_run_config_rejects": rejected}, {"games": r["games"]}, {"games": self.job_seeds["rr10000"]}, {}

    def c_1_1d(self):
        s = self.seed("items")
        r = self.node_json("items.js", "--games", self.n["items_games"], "--seed", s)
        need = THRESHOLDS["1.1d"]["finished"] if not self.fast else self.n["items_games"]
        ok = (len(r["items"]) >= THRESHOLDS["1.1d"]["min_items"] and r["regmcRejected"] and r["regmdAccepted"]
              and r["games"] >= need and r["finished"] == r["games"] and r["invalid"] == 0)
        note = None if r["items"] else "Showdown's data shows no item Reg M-C bans and Reg M-D allows: STOP AND ASK (plan 1.1)"
        m = {"items": [i["name"] + (" (Mega Stone)" if i["megaStone"] else "") for i in r["items"]],
             "item_count": len(r["items"]), "item_used": r["itemUsed"], "regmc_rejected": r["regmcRejected"],
             "regmc_problems": r["regmcProblems"], "regmd_accepted": r["regmdAccepted"], "games": r["games"],
             "finished": r["finished"], "invalid": r["invalid"], "unavailable": r["unavailable"],
             "results": r["results"], "format_ids": r["formatIds"]}
        if note:
            m["note"] = note
        return ok, m, {"games": r["games"]}, {"items": s}, {}

    def c_1_2a(self):
        s = self.seed("soundness")
        r = self.job("soundness", lambda: self.node_json("soundness.js", "--decisions", self.n["soundness_decisions"], "--seed", s))
        ok = (self.at_least(r["decisions"], "1.2a", "decisions", self.n["soundness_decisions"]) and r["invalid"] == 0
              and r["handled"] == r["unavailable"] and r["notHandled"] == 0 and r["refusalsInRecords"] == r["unavailable"])
        keep = ("decisions", "multiOption", "attempts", "invalid", "unavailable", "handled", "notHandled",
                "refusalsInRecords", "games", "gamesFinished", "byKind", "seconds")
        return ok, {k: r.get(k) for k in keep}, {"decisions": r["decisions"]}, {"soundness": s}, {}

    def c_1_2b(self):
        s = self.seed("completeness")
        r = self.job("completeness", lambda: self.node_json("completeness.js", "--points", self.n["completeness_points"],
                                                            "--seed", s, "--checkEvery", 10))
        ok = (self.at_least(r["points"], "1.2b", "points", self.n["completeness_points"]) and r["mismatches"] == 0
              and r["copyCheckDisagreements"] == THRESHOLDS["1.2b"]["copy_check_disagreements"] and r["copyChecks"] > 0)
        keep = ("points", "candidatesTried", "mismatches", "byKind", "accepted", "unavailableUnshown",
                "unavailableShown", "thrown", "duplicates", "missing", "extra", "outsideGrammar", "copyChecks",
                "copyCheckDisagreements", "games", "seconds")
        m = {k: r.get(k) for k in keep}
        m["match_fraction"] = (r["points"] - r["mismatches"]) / r["points"] if r["points"] else None
        m["anomalies"] = (r.get("anomalies") or [])[:5] if isinstance(r.get("anomalies"), list) else r.get("anomalies")
        m["examples"] = (r.get("examples") or [])[:3]
        return ok, m, {"points": r["points"]}, {"completeness": s}, {}

    # The plan's 12 named scenarios (1.2c), each matched to the passing test(s) that cover it by the start of
    # the test's name. Added at the Phase 1 close review (2026-12-15): 1.2c also requires every named scenario
    # to be among the passing tests, not only a count of at least 12.
    SCENARIOS_1_2C = {
        "preview": "scenario: preview",
        "forced switch": "scenario: forced switch",
        "both slots forced to switch with one Pokémon left": "scenario: both slots forced to switch with one Pokémon left",
        "both can't switch to the same Pokémon": "scenario: both slots cannot switch to the same Pokémon",
        "Mega usable once": "scenario: Mega usable once",
        "trapped by a revealed effect": "scenario: trapped by a revealed effect",
        "trapped by an unrevealed effect": "scenario: trapped by an unrevealed effect",
        "move disabled or locked": "scenario: move disabled or locked",
        "move blocked by an unrevealed effect": "scenario: move blocked by an unrevealed effect",
        "out of PP": "scenario: out of PP",
        "ally targeting": "scenario: ally targeting",
        "one Pokémon remaining": "scenario: both slots forced to switch with one Pokémon left, then one Pokémon remaining",
    }

    def c_1_2c(self):
        r = self.node_tests("engine/test/scenarios.test.js", "^scenario:")
        passed = r["passed"] or []
        covered = {name: [t for t in passed if t.startswith(prefix)] for name, prefix in self.SCENARIOS_1_2C.items()}
        missing = sorted(name for name, tests in covered.items() if not tests)
        ok = (r["returncode"] == 0 and r["fail"] == 0 and r["tests"] >= THRESHOLDS["1.2c"]["scenarios"]
              and len(self.SCENARIOS_1_2C) == THRESHOLDS["1.2c"]["scenarios"] and not missing)
        return ok, {"tests": r["tests"], "pass": r["pass"], "fail": r["fail"], "passed": r["passed"],
                    "failed": r["failed"], "scenarios_named": len(self.SCENARIOS_1_2C),
                    "scenarios_covered": len(self.SCENARIOS_1_2C) - len(missing), "scenarios_missing": missing,
                    "note": f"12 named scenarios in {r['tests']} tests (two C1 scenarios are also "
                    "run through Game and decide(); 'one Pokémon remaining' is the second half of the "
                    "both-forced test)", "command": r["command"], "tail": r["tail"]}, {"tests": r["tests"]}, {}, {}

    def c_1_2d(self):
        s = self.seed("leak")
        r = self.node_json("leak.js", "--pairs", self.n["leak_pairs"], "--seed", s)
        ok = (self.at_least(r["pairs"], "1.2d", "pairs", self.n["leak_pairs"]) and r["identicalLists"] == r["pairs"]
              and r["differingLists"] == 0 and all(r["byKind"][k] > 0 for k in ("spread", "seed", "pending")))
        return ok, {k: r.get(k) for k in ("pairs", "identicalLists", "differingLists", "byKind", "skipped",
                                          "candidates", "seconds")} | {"examples": (r.get("examples") or [])[:3]}, \
            {"pairs": r["pairs"]}, {"leak": s}, {}

    def c_1_2e(self):
        seeds = {k: self.seed(f"plant-{k}") for k in ("invalid", "drop", "extra", "peek")}
        sd = self.node_json("soundness.js", "--decisions", self.n["plant_soundness_decisions"], "--seed", seeds["invalid"],
                            "--plant", "invalid")
        dr = self.node_json("completeness.js", "--points", self.n["plant_completeness_points"], "--seed", seeds["drop"],
                            "--plant", "drop")
        ex = self.node_json("completeness.js", "--points", self.n["plant_completeness_points"], "--seed", seeds["extra"],
                            "--plant", "extra")
        pk = self.node_json("leak.js", "--pairs", self.n["plant_leak_pairs"], "--seed", seeds["peek"], "--plant", "peek")
        caught = {"soundness_invalid": sd["invalid"] > 0, "completeness_drop": dr["mismatches"] > 0,
                  "completeness_extra": ex["mismatches"] > 0, "leak_peek": pk["differingLists"] > 0}
        ok = sum(caught.values()) == THRESHOLDS["1.2e"]["caught"]
        return ok, {"caught": caught, "soundness_invalid": {"decisions": sd["decisions"], "invalid_counted": sd["invalid"]},
                    "completeness_drop": {"points": dr["points"], "points_flagged": dr["mismatches"]},
                    "completeness_extra": {"points": ex["points"], "points_flagged": ex["mismatches"]},
                    "leak_peek": {"pairs": pk["pairs"], "differing_lists": pk["differingLists"]}}, \
            {"planted_faults": 4}, seeds, {}

    def c_1_2f(self):
        s = self.seed("purity")
        r = self.node_json("purity.js", "--requests", self.n["purity_requests"], "--seed", s)
        ok = (self.at_least(r["requests"], "1.2f", "requests", self.n["purity_requests"])
              and r["identical"] == r["requests"] and r["unchanged"] == r["requests"]
              and not r["loadedSimulatorModules"] and r["sourceClean"])
        return ok, {k: r.get(k) for k in ("requests", "identical", "unchanged", "byKind", "loadedModules",
                                          "loadedSimulatorModules", "sourceClean", "games", "seconds")}, \
            {"requests": r["requests"]}, {"purity": s}, {}

    def views_games(self):
        def fn():
            s = self.seed("views")
            self.job_seeds["views"] = s
            return self.node_json("views.js", "--games", self.n["views_games"], "--seed", s)
        return self.job("views", fn)

    def c_1_3a(self):
        r = self.views_games()
        g = r["games"]
        ok = (self.at_least(g, "1.3a", "games", self.n["views_games"]) and r["natureAbsent"] == g
              and r["ownSheetUnchanged"] == g and r["viewMatchesChannel"] == g and r["ownRequestOnly"] == g)
        return ok, {k: r.get(k) for k in ("games", "natureAbsent", "ownSheetUnchanged", "viewMatchesChannel",
                                          "ownRequestOnly", "decisions", "seconds")} | {
            "nature_absent_fraction": r["natureAbsent"] / g if g else None}, {"games": g}, {"views": self.job_seeds["views"]}, {}

    def c_1_3b(self):
        s = self.seed("viewpairs")
        r = self.node_json("views.js", "--pairs", self.n["views_pairs"], "--seed", s)
        ok = self.at_least(r["pairs"], "1.3b", "pairs", self.n["views_pairs"]) and r["identical"] == r["pairs"]
        return ok, {k: r.get(k) for k in ("pairs", "identical", "byKind", "seconds")} | {
            "examples": (r.get("examples") or [])[:3]}, {"pairs": r["pairs"]}, {"viewpairs": s}, {}

    def c_1_3c(self):
        r = self.views_games()
        g = r["games"]
        ok = self.at_least(g, "1.3c", "games", self.n["views_games"]) and r["sheetFieldsMatch"] == g
        return ok, {"games": g, "sheetFieldsMatch": r["sheetFieldsMatch"],
                    "match_fraction": r["sheetFieldsMatch"] / g if g else None}, {"games": g}, {"views": self.job_seeds["views"]}, {}

    def c_1_4a(self):
        s = self.seed("replays")
        d = self.out / "replays"
        d.mkdir(parents=True, exist_ok=True)
        r = self.node_json("replays.js", "--games", self.n["replay_games"], "--seed", s, "--dir", str(d),
                           "--withRefusals", self.n["replay_with_refusals"])
        g = r["games"]
        need = THRESHOLDS["1.4a"]["identical"] if not self.fast else self.n["replay_games"]
        ok = (g >= need and r["identical"] == g and r["identicalAfterRestart"] == g and r["outcomesMatch"] == g
              and r["outcomesMatchAfterRestart"] == g and r["gamesWithRefusals"] >= 1)
        return ok, {k: r.get(k) for k in ("games", "identical", "identicalAfterRestart", "outcomesMatch",
                                          "outcomesMatchAfterRestart", "gamesWithRefusals", "refusals", "seconds")}, \
            {"games": g}, {"replays": s}, {}

    def c_1_4b(self):
        s = self.seed("records")
        rec = self.out / "records-1.4b.jsonl"
        rec.unlink(missing_ok=True)
        g = self.node_json("games.js", "--matchup", "random-random", "--pairs", self.n["record_pairs"], "--seed", s,
                           "--workers", 1, "--records", str(rec))
        records = [json.loads(ln) for ln in rec.read_text().splitlines() if ln.strip()]
        pick = records[s % len(records)]
        gid = pick["gameId"]
        text = subprocess.run(["node", "engine/src/replay.js", str(rec), gid], cwd=ROOT, capture_output=True, text=True)
        js = subprocess.run(["node", "engine/src/replay.js", str(rec), gid, "--json"], cwd=ROOT, capture_output=True, text=True)
        jlog = json.loads(js.stdout)["log"] if js.returncode == 0 else None
        lines = text.stdout.rstrip("\n").split("\n") if text.stdout else []
        has_fields = all(k in pick for k in ("seed", "teams", "choices", "result")) and len(pick["choices"]) > 0
        ends = any(ln.startswith(("|win|", "|tie")) for ln in lines)
        ok = (g["games"] == len(records) and text.returncode == 0 and len(lines) > 10 and jlog == lines and ends
              and has_fields)
        return ok, {"game_id": gid, "records_written": len(records), "cli_exit": text.returncode,
                    "log_lines": len(lines), "first_lines": lines[:3], "last_line": lines[-1] if lines else None,
                    "equals_json_replay": jlog == lines, "record_fields": sorted(pick.keys()),
                    "choices_in_record": len(pick["choices"]),
                    "command": f"node engine/src/replay.js {rec.relative_to(ROOT) if rec.is_relative_to(ROOT) else rec} {gid}"}, \
            {"games": 1}, {"records": s}, {"records": str(rec)}

    def c_1_5a(self):
        from vespasian.bridge.harness import echo
        s = self.seed("echo")
        r = echo(self.n["echo_round_trips"], workers=FROZEN["workers"], seed=s, log_dir=self.out / "bridge" / "echo")
        t = THRESHOLDS["1.5a"]
        ok = (self.at_least(r["round_trips"], "1.5a", "round_trips", self.n["echo_round_trips"])
              and r["lost"] == t["lost"] and r["duplicated"] == t["duplicated"] and r["crosswired"] == t["crosswired"]
              and r["ok"] == r["round_trips"] and r["frame_errors"] == 0 and r["bad_index"] == 0)
        return ok, r, {"round_trips": r["round_trips"]}, {"echo": s}, {}

    def c_1_5b(self):
        from vespasian.bridge.harness import kill_trial
        lim = THRESHOLDS["1.5b"]["resume_within_s"]
        trials, seeds = [], []
        for i in range(self.n["kill_trials"]):
            s = self.seed(f"kill-{i}")
            seeds.append(s)
            r = kill_trial(seed=s, log_dir=self.out / "bridge" / f"kill-{i}")
            passed = (r["replaced"] and r["resumed_within_s"] is not None and r["resumed_within_s"] <= lim
                      and not r["deadlock"] and r["discarded_games"] == r["open_games_at_kill"])
            trials.append({k: r[k] for k in ("victim", "killed_pid", "new_pid", "open_games_at_kill", "discarded_games",
                                             "death_detected_after_s", "replaced", "resumed_within_s", "deadlock",
                                             "workers_progressing", "games_after", "games_by_replacement")} | {"passed": passed})
            _log(f"  kill trial {i + 1}: {'pass' if passed else 'FAIL'} (resumed after {r['resumed_within_s']} s)")
        n_pass = sum(t["passed"] for t in trials)
        need = THRESHOLDS["1.5b"]["passed"] if not self.fast else self.n["kill_trials"]
        ok = n_pass == len(trials) and len(trials) >= need
        res = [t["resumed_within_s"] for t in trials if t["resumed_within_s"] is not None]
        return ok, {"trials": len(trials), "passed": n_pass, "max_resume_s": max(res) if res else None,
                    "trial_results": trials}, {"trials": len(trials)}, {"kill": seeds}, {}

    def c_1_5c(self):
        from vespasian.bridge.harness import echo
        out, seeds = {}, {}
        for fault, counter in (("drop", "lost"), ("duplicate", "duplicated"), ("crosswire", "crosswired")):
            s = self.seed(f"fault-{fault}")
            seeds[fault] = s
            r = echo(self.n["fault_round_trips"], workers=FROZEN["workers"], fault=fault, seed=s,
                     log_dir=self.out / "bridge" / f"fault-{fault}")
            out[fault] = {"round_trips": r["round_trips"], "faults_planted": r["faults_planted"], "counter": counter,
                          "counted": r[counter], "detected": r[counter] > 0,
                          "all_counters": {k: r[k] for k in ("lost", "duplicated", "crosswired")}}
        ok = sum(v["detected"] for v in out.values()) == THRESHOLDS["1.5c"]["detected"]
        return ok, out, {"faults": 3}, seeds, {}

    def c_1_6a(self):
        s = self.seed("randomchi")
        r = self.node_json("randomchi.js", "--draws", self.n["chi_draws"], "--seed", s)
        t = THRESHOLDS["1.6a"]
        ok = (len(r["states"]) == t["states"] and r["draws"] >= (t["draws_per_state"] if not self.fast else self.n["chi_draws"])
              and all(v["p"] > t["p_min"] and v["offList"] == 0 for v in r["states"].values()))
        return ok, r, {"states": len(r["states"]), "draws_per_state": r["draws"]}, {"randomchi": s}, {}

    def c_1_6b(self):
        r = self.node_tests("engine/test/bots_maxdamage.test.js", r"^1\.6b position")
        ok = r["returncode"] == 0 and r["fail"] == 0 and r["pass"] == THRESHOLDS["1.6b"]["correct"]
        return ok, {k: r[k] for k in ("tests", "pass", "fail", "failed", "command", "tail")}, {"positions": r["tests"]}, {}, {}

    def c_1_6c(self):
        tests = self.node_tests("engine/test/bots_maxdamage.test.js", r"^1\.6c")
        s = self.seed("botpairs")
        bp = self.node_json("botpairs.js", "--pairs", self.n["bot_pairs"], "--seed", s,
                            "--spreadsModule", "engine/src/spreads.js")
        t = THRESHOLDS["1.6c"]
        ok = (tests["returncode"] == 0 and tests["fail"] == 0 and tests["pass"] >= t["rule_tests"]
              and self.at_least(bp["pairs"], "1.6c", "hidden_pairs", self.n["bot_pairs"])
              and bp["identical"] == bp["pairs"] and bp["differing"] == 0)
        return ok, {"rule_tests": {k: tests[k] for k in ("tests", "pass", "fail", "passed", "failed", "command", "tail")},
                    "hidden_pairs": {k: bp.get(k) for k in ("pairs", "identical", "differing", "byKind", "skipped",
                                                            "seconds")} | {"spreads": "engine/src/spreads.js",
                                                                           "examples": (bp.get("examples") or [])[:3]}}, \
            {"rule_tests": tests["tests"], "hidden_pairs": bp["pairs"]}, {"botpairs": s}, {}

    def rr1000(self):
        return self.games("rr1000", "random-random", self.n["sanity_pairs"])

    def mr1000(self):
        return self.games("mr1000", "maxdamage-random", self.n["sanity_pairs"], spreadsModule="engine/src/spreads.js")

    @staticmethod
    def _sanity(r: dict) -> dict:
        s = r["summary"]
        return {"games": r["games"], "finished": r["finished"], "crashes": r["crashes"], "hangs": r["hangs"],
                "invalid": r["invalid"], "rate_A": s["rateA"], "first_half": s["firstHalf"],
                "second_half": s["secondHalf"], "half_diff": s["halfDiff"], "pairs": s["pairs"],
                "complete_pairs": s["completePairs"], "draws": r["draws"], "wins": r["wins"],
                "wins_by_seat": r["winsBySeat"], "bot_stats": r.get("botStats"), "seconds": r["seconds"],
                "started": r.get("started_at")}

    def c_1_6d(self):
        r = self.rr1000()
        t = THRESHOLDS["1.6d"]
        m = self._sanity(r)
        ok = (self.at_least(r["games"], "1.6d", "games", 2 * self.n["sanity_pairs"]) and r["finished"] == r["games"]
              and r["crashes"] == 0 and r["hangs"] == 0 and r["invalid"] == 0
              and abs(m["rate_A"] - t["center"]) <= t["tolerance"] + 1e-12)
        return ok, m, {"games": r["games"]}, {"games": self.job_seeds["rr1000"]}, {}

    def c_1_6e(self):
        r = self.mr1000()
        t = THRESHOLDS["1.6e"]
        m = self._sanity(r) | {"spreads": "engine/src/spreads.js"}
        ok = (self.at_least(r["games"], "1.6e", "games", 2 * self.n["sanity_pairs"]) and r["finished"] == r["games"]
              and r["crashes"] == 0 and r["hangs"] == 0 and r["invalid"] == 0 and m["rate_A"] >= t["min_rate"])
        return ok, m, {"games": r["games"]}, {"games": self.job_seeds["mr1000"]}, {}

    def c_1_6f(self):
        d, e = self.rr1000()["summary"], self.mr1000()["summary"]
        tol = THRESHOLDS["1.6f"]["half_tolerance"]
        ok = (d["halfDiff"] is not None and e["halfDiff"] is not None
              and d["halfDiff"] <= tol + 1e-12 and e["halfDiff"] <= tol + 1e-12)
        return ok, {"random_vs_random": {"first_half": d["firstHalf"], "second_half": d["secondHalf"],
                                         "half_diff": d["halfDiff"], "games_per_half": [d["firstHalfGames"], d["secondHalfGames"]]},
                    "maxdamage_vs_random": {"first_half": e["firstHalf"], "second_half": e["secondHalf"],
                                            "half_diff": e["halfDiff"], "games_per_half": [e["firstHalfGames"], e["secondHalfGames"]]},
                    "reading": "first game of every pair = one half, second game = the other (decisions.md, "
                               "'Check 1.6f reading')"}, {"games": d["games"] + e["games"]}, \
            {"rr1000": self.job_seeds["rr1000"], "mr1000": self.job_seeds["mr1000"]}, {}

    def c_1_6g(self):
        now = tiebreak_section()
        starts = {}
        at_start = {}
        for key, cid in (("rr1000", "1.6d"), ("mr1000", "1.6e")):
            if key in self.jobs:
                starts[cid] = self.jobs[key].get("started_at")
                at_start[cid] = self.jobs[key].get("tiebreak_section_at_start")
            else:
                prev = self.previous.get(cid) or {}
                starts[cid] = prev.get("started")
                at_start[cid] = (prev.get("measured") or {}).get("tiebreak_section_at_start")
        written = now.get("written")
        dated_before = bool(written) and all(s and written <= s[:10] for s in starts.values())
        same_text = all(a and a.get("sha256") == now.get("sha256") for a in at_start.values())
        ok = now.get("present") and now.get("filled_in") and dated_before and same_text
        return ok, {"section_present": now.get("present"), "filled_in": now.get("filled_in"), "written": written,
                    "counted_games_started": starts, "dated_before_counted_games": dated_before,
                    "section_unchanged_since_games_started": same_text, "sha256": now.get("sha256")}, {}, {}, {}

    def c_1_7a(self):
        r = self.throughput()
        t = THRESHOLDS["1.7a"]
        need_s = t["minutes"] * 60 if not self.fast else self.n["throughput_s"]
        ok = (r["window_s"] >= need_s - 1.0 and r["decisions_per_s"] >= t["min_rate"]
              and r["last_5min_decisions_per_s"] >= t["min_rate"] and r["deaths"] == 0
              and r["refusals"]["invalid"] == 0)
        m = {k: r.get(k) for k in ("decisions_per_s", "last_5min_decisions_per_s", "min_minute_decisions_per_s",
                                   "bridged_decisions_per_s", "s0_fraction", "games", "forced_share",
                                   "decisions_per_game", "refusals", "deaths", "window_s", "warmup_s", "setup_s",
                                   "frame_errors", "bad_seq")}
        m["per_minute_decisions_per_s"] = [round(p["decisions_per_s"], 1) for p in r["per_minute"]]
        m["reading"] = ("'sustained for 20 minutes': the mean over the whole 20-minute window AND the mean of its "
                        "last 5 minutes (the window S0 itself was measured on) are both >= the mark; the slowest "
                        "minute is reported beside them")
        m["cooldown"] = r.get("cooldown")
        return ok, m, {"minutes": r["window_s"] / 60}, {"throughput": self.job_seeds["throughput"]}, {"out_dir": r["out_dir"]}

    def c_1_7b(self):
        r = self.throughput()
        t = THRESHOLDS["1.7b"]
        smp = r["samples"]
        last = smp[-1]
        win_s = t["window_minutes"] * 60 if not self.fast else min(t["window_minutes"] * 60, last["t"] - smp[0]["t"])
        # the window is at least the last 15 minutes: start at the latest sample taken 15 minutes or more
        # before the last one (throughput.py's own figure may start one sample later, at < 15 minutes)
        cands = [x for x in smp if x["t"] <= last["t"] - win_s + 1e-6]
        start = cands[-1] if cands else smp[0]
        win = [x for x in smp if x["t"] >= start["t"] - 1e-6]
        growth = (last["rss_bytes"] - start["rss_bytes"]) / start["rss_bytes"]
        n = len(win)
        trend = None
        if n >= 3:
            mt = sum(x["t"] for x in win) / n
            mr = sum(x["rss_bytes"] for x in win) / n
            var = sum((x["t"] - mt) ** 2 for x in win)
            slope = sum((x["t"] - mt) * (x["rss_bytes"] - mr) for x in win) / var if var else 0.0
            fit0 = mr + slope * (win[0]["t"] - mt)
            trend = slope * (win[-1]["t"] - win[0]["t"]) / fit0 if fit0 else None
        ok = (last["t"] - start["t"] >= win_s - 1.0 and growth < t["max_growth"]
              and trend is not None and trend < t["max_growth"])
        return ok, {"growth_end_vs_start": growth, "growth_trend": trend, "window_s": last["t"] - start["t"],
                    "rss_start_bytes": start["rss_bytes"], "rss_end_bytes": last["rss_bytes"],
                    "rss_min_max_bytes": [min(x["rss_bytes"] for x in win), max(x["rss_bytes"] for x in win)],
                    "samples_in_window": n, "throughput_py_endpoint_figure": r.get("memory_growth_last_window"),
                    "throughput_py_trend_figure": r.get("memory_growth_trend"),
                    "reading": "both the end-vs-start growth and the straight-line trend over the window must be "
                               "< 5% (the stricter of the two readings U2 reported)"}, \
            {"window_minutes": (last["t"] - start["t"]) / 60}, {"throughput": self.job_seeds["throughput"]}, {}

    def c_1_7c(self):
        r = self.throughput()
        t = THRESHOLDS["1.7c"]
        want = {k: FROZEN[k] for k in r["settings"]}
        settings_ok = (r["settings"] == want and r["settings"].get("workers") == t["workers"]
                       and r["settings"].get("transport") == t["transport"]
                       and r["settings"].get("operating_point") == t["operating_point"]
                       and dict(r["operating_point"]) == dict(OPERATING_POINT))
        env = r["env"]
        gap = max_gap_s(env)
        # the log must cover the run: first snapshot before the measured window, last after it
        ok = settings_ok and gap is not None and gap <= t["env_log_every_s"] + 1.0 and len(env) >= 2
        return ok, {"settings": r["settings"], "operating_point": r["operating_point"], "settings_equal_frozen": settings_ok,
                    "env_snapshots": len(env), "max_gap_between_snapshots_s": gap, "env": env_summary(env)}, {}, {}, {}

    def c_1_8a(self):
        r = self.node_tests("engine/test/turncap.test.js", r"^(1\.8a case|precondition)")
        from vespasian.results import score
        py = {"turncap": score({"winner": None, "reason": "turncap"}), "tie": score({"winner": None, "reason": "tie"}),
              "win": score({"winner": "p1", "reason": "win"})}
        dv = THRESHOLDS["1.8a"]["draw_value"]
        py_ok = py["turncap"] == {"p1": dv, "p2": dv} == py["tie"] and py["win"] == {"p1": 1.0, "p2": 0.0}
        cases = [n for n in r["passed"] if n.startswith("1.8a case")]
        ok = r["returncode"] == 0 and r["fail"] == 0 and len(cases) == THRESHOLDS["1.8a"]["cases"] and py_ok
        return ok, {"cases_passed": len(cases), "tests": r["tests"], "fail": r["fail"], "passed": r["passed"],
                    "failed": r["failed"], "python_scores": py, "turn_cap": FROZEN["turn_cap"], "command": r["command"],
                    "tail": r["tail"]}, {"cases": len(cases)}, {}, {}

    def c_1_8b(self):
        from vespasian.results import DrawMonitor
        r = self.rr10000()
        mon = DrawMonitor(self.out / "alerts" / "1.8b")
        mon.games, mon.ties, mon.capped = r["finished"], r["ties"], r["turncaps"]
        alerted = mon.check()
        ok = (self.at_least(r["games"], "1.8b", "games", 2 * self.n["rr_games_pairs"]) and r["drawRate"] is not None
              and r["capRate"] is not None)
        return ok, {"games": r["games"], "finished": r["finished"], "draws": r["draws"], "ties": r["ties"],
                    "turncaps": r["turncaps"], "draw_rate": r["drawRate"], "cap_rate": r["capRate"],
                    "alert_written": alerted, "turns": r["turns"]}, {"games": r["games"]}, {"games": self.job_seeds["rr10000"]}, {}

    def c_1_8c(self):
        from vespasian.results import DrawMonitor
        d = self.out / "alerts" / "1.8c"
        if d.exists():
            shutil.rmtree(d)
        thr = THRESHOLDS["1.8c"]["alert_rate"]
        hi = DrawMonitor(d / "injected", threshold=thr)
        for i in range(1000):  # 1.5% draws: 10 turn-capped games and 5 engine ties
            hi.add({"winner": None, "reason": "turncap"} if i < 10 else
                   {"winner": None, "reason": "tie"} if i < 15 else {"winner": "p1", "reason": "win"})
        wrote = hi.check()
        files = sorted(p.name for p in (d / "injected").glob("draw-rate-alert-*.json"))
        body = json.loads((d / "injected" / files[0]).read_text()) if files else None
        hi.add({"winner": "p2", "reason": "win"})  # the run goes on after the alert
        went_on = hi.games == 1001
        lo = DrawMonitor(d / "control", threshold=thr)
        for i in range(1000):  # exactly 1%: not above the mark, so no alert
            lo.add({"winner": None, "reason": "turncap"} if i < 10 else {"winner": "p1", "reason": "win"})
        control = lo.check()
        bad = DrawMonitor(Path("/dev/null/cannot-write"), threshold=thr)  # an alert that can't be written
        for i in range(100):
            bad.add({"winner": None, "reason": "tie"})
        bad_ret = bad.check()
        ok = (wrote and len(files) == 1 and body and abs(body["rate"] - 0.015) < 1e-12 and went_on and not control
              and not lo.alerts and bad_ret is False and bad.last_error is not None)
        return ok, {"injected_rate": hi.draws / 1000, "alert_written": wrote, "alert_files": files, "alert_body": body,
                    "run_continued": went_on, "control_rate": 0.01, "control_alert": control,
                    "unwritable_alert_raised": False, "unwritable_alert_error": bad.last_error,
                    "threshold": thr}, {}, {}, {"alerts": str(d)}

    def _pool_check(self, cid: str):
        r = self.pool()
        c = dict(r[cid])
        ok = c.pop("status") == "pass"
        if cid == "1.9a":
            dl = c.get("download") or {}
            c["download"] = {k: v for k, v in dl.items() if not isinstance(v, (list, dict)) or k in ("failed", "errors")} \
                if isinstance(dl, dict) else dl
            c["fresh_download"] = r["_meta"]["fresh_download"]
        if cid == "table":
            same = r["_meta"]["rebuilt_table_sha256"] == r["_meta"]["committed_table_sha256"]
            c["rebuilt_equals_committed"] = same
            c["committed_table_sha256"] = r["_meta"]["committed_table_sha256"]
            c["rebuilt_table_sha256"] = r["_meta"]["rebuilt_table_sha256"]
            ok = ok and same
        return ok, c, {}, {}, {"stats_dir": r["_meta"]["stats_dir"]}

    def c_reg(self):
        from vespasian.verify import fast
        r = fast.run(self.out / "fast.json")
        return r["passed"], {"suites": [{k: s[k] for k in ("name", "command", "passed", "seconds", "summary")}
                                        for s in r["suites"]], "seconds": r["seconds"], "target_s": r["target_s"],
                             "within_target": r["within_target"],
                             "failed_tails": {s["name"]: s["tail"] for s in r["suites"] if not s["passed"]}}, \
            {}, {}, {"fast_json": r.get("path")}

    def c_exit(self):
        r, _ = exit_check()
        return r["status"] == "pass", r["measured"], {}, {}, {}

    def fn_for(self, cid: str):
        if cid in ("1.9a", "1.9b", "1.9c", "1.9d", "table"):
            return lambda: self._pool_check(cid)
        return getattr(self, "c_" + cid.replace(".", "_"))


def exit_check() -> tuple[dict, int]:
    status = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True)
    lines = status.stdout.splitlines() if status.returncode == 0 else None
    runs_absent = not RUNS_DIR.exists()
    ok = runs_absent and lines == []
    res = {"title": TITLES["exit"], "status": "pass" if ok else "fail",
           "measured": {"runs_phase_1_absent": runs_absent, "git_status_clean": lines == [],
                        "git_status": (lines or [])[:50], "kept_stats_table": COMMITTED_TABLE.exists()},
           "threshold": dict(THRESHOLDS["exit"]), "at": _now(), "env": snapshot()}
    return res, 0 if ok else 1


def _blank(cid: str) -> dict:
    return {"title": TITLES[cid], "status": "not_run", "measured": None, "threshold": dict(THRESHOLDS[cid]),
            "counts": {}, "seeds": {}, "env": None, "started": None, "finished": None, "seconds": None,
            "artifacts": {}}


def _summary(checks: dict) -> dict:
    by = {s: [c for c, x in checks.items() if x["status"] == s] for s in ("pass", "fail", "error", "not_run")}
    return {"pass": len(by["pass"]), "fail": len(by["fail"]), "error": len(by["error"]), "not_run": len(by["not_run"]),
            "failed": by["fail"], "errors": by["error"], "not_run_ids": by["not_run"],
            "all_pass": not by["fail"] and not by["error"] and not by["not_run"]}


def parse_only(only) -> list[str] | None:
    if only is None:
        return None
    ids = [x.strip() for part in (only if isinstance(only, (list, tuple)) else [only]) for x in part.split(",") if x.strip()]
    for x in ids:
        if x not in CHECK_IDS:
            raise UnknownCheck(x)
    return ids


def run(only=None, out_dir=None, fast: bool = False, run_seed: int | None = None,
        cooldown_s: float | None = None) -> tuple[dict, int]:
    ids = parse_only(only)
    out = Path(out_dir) if out_dir else RUNS_DIR
    out.mkdir(parents=True, exist_ok=True)
    path = out / "verify.json"
    if run_seed is None:
        run_seed = secrets.randbits(31)
    prev = None
    if ids is not None and path.exists():
        try:
            prev = json.loads(path.read_text())
            if prev.get("phase") != 1:
                prev = None
        except (OSError, ValueError):
            prev = None
    v = {"phase": 1, "started": _now(), "finished": None, "git": git_info(), "frozen": dict(FROZEN),
         "operating_point": dict(OPERATING_POINT), "formal": not fast, "run_seed": run_seed,
         "counts": dict(FAST if fast else FORMAL), "command": " ".join(["python -m vespasian.verify", *sys.argv[1:]]),
         "env": {"start": snapshot()}, "checks": {cid: _blank(cid) for cid in CHECK_IDS}, "summary": None,
         "history": []}
    if prev:
        for cid in CHECK_IDS:
            if cid in prev.get("checks", {}):
                v["checks"][cid] = prev["checks"][cid]
        v["history"] = prev.get("history", []) + [{k: prev.get(k) for k in ("started", "finished", "run_seed", "formal",
                                                                             "command")}]
    p1 = Phase1(out, run_seed, fast, cooldown_s)
    p1.previous = {cid: x for cid, x in v["checks"].items()}
    todo = list(CHECK_IDS) if ids is None else ids
    if ids is None:
        todo.remove("exit")  # run separately with --exit-check after cleanup
        v["checks"]["exit"]["note"] = "run with `verify phase-1 --exit-check` after the report is written and runs/phase-1/ deleted"
    # the throughput run first (after its cool-down), so no other check's heat is in it
    order = [c for c in todo if c in THROUGHPUT_IDS] + [c for c in todo if c not in THROUGHPUT_IDS]
    run_ids = []

    def save():
        v["summary"] = _summary(v["checks"])
        v["summary"]["this_call"] = {"ran": run_ids, "passed": [c for c in run_ids if v["checks"][c]["status"] == "pass"]}
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(v, indent=1, default=str, ensure_ascii=False))
        tmp.replace(path)

    _log(f"phase-1 ({'fast smoke run' if fast else 'formal counts'}), run seed {run_seed}, {len(order)} checks -> {path}")
    for cid in order:
        rec = _blank(cid)
        rec["started"] = _now()
        rec["formal"] = not fast
        _log(f"{cid} {TITLES[cid]}")
        t0 = time.monotonic()
        log = out / "env" / f"{cid}.jsonl"
        log.unlink(missing_ok=True)
        p1.used = set()
        env = EnvLogger(log, every_s=60)
        try:
            with env:
                ok, measured, counts, seeds, artifacts = p1.fn_for(cid)()
            rec.update(status="pass" if ok else "fail", measured=measured, counts=counts,
                       seeds={"run_seed": run_seed, **seeds}, artifacts=artifacts)
        except Exception as e:  # recorded as an error; the other checks still run
            rec.update(status="error", error=f"{type(e).__name__}: {e}", traceback=traceback.format_exc()[-4000:],
                       seeds={"run_seed": run_seed})
        rec["env"] = {"check": env_summary(env.records, log)}
        # the shared runs this check used (made now or earlier in this call), each with its own power-and-heat log
        rec["env"]["runs"] = {j: p1.job_env.get(j) for j in sorted(p1.used)}
        if cid in ("1.6d", "1.6e") and rec["status"] != "error":
            job = "rr1000" if cid == "1.6d" else "mr1000"
            rec["measured"]["tiebreak_section_at_start"] = p1.jobs[job].get("tiebreak_section_at_start")
            rec["started"] = p1.jobs[job].get("started_at") or rec["started"]
        rec["finished"] = _now()
        rec["seconds"] = round(time.monotonic() - t0, 2)
        v["checks"][cid] = rec
        run_ids.append(cid)
        _log(f"{cid}: {rec['status'].upper()} ({rec['seconds']} s)")
        save()
    v["finished"] = _now()
    v["env"]["end"] = snapshot()
    save()
    code = 0 if all(v["checks"][c]["status"] == "pass" for c in run_ids) else 1
    return v, code
