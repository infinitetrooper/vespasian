"""`verify phase-2` and the proof command `verify phase-2-attempt K`: every Phase 2 check, written to one
machine-readable file, runs/phase-2/verify.json (docs/verification/phase-2.md, "Every check").

    run(only=None, out_dir=runs/phase-2, fast=False, run_seed=None) -> (verify, exit_code)
        Runs the checks that are not part of a training attempt ("Run by: verify"), at their formal counts,
        or just the ids in `only` (merged into an existing DIR/verify.json). verify.json is rewritten after
        every check, so a long run's progress is always on disk:
        {"phase": 2, "started", "finished", "git", "frozen", "operating_point", "formal", "run_seed", "counts",
         "command", "env", "checks": {id: {"title", "status" (pass | fail | error | not_run), "measured",
         "threshold", "counts", "seeds", "env", "started", "finished", "seconds", "artifacts", ...}},
         "attempts": {K: {...}}, "summary", "history"}
        exit_code is 0 only if every check run in this call passed.
    attempt(k, config=None, out_dir=runs/phase-2, seed=None, profile="formal") -> (result, exit_code)
        One 2.4 attempt (selfplay.run.run_attempt) -> DIR/attempt-K/, its checks merged into DIR/verify.json
        under "attempts"[K] and as the top-level rows (the latest attempt). Refused, exit 2, writing nothing:
        K outside 1-3; a config with a key off the menu or a bad value; attempt K-1 missing or already passed;
        attempt K-1's result showing the c9 trigger (stop and ask: phase-2-QUESTION.md).
    exit_check() -> (result, exit_code): check `exit` (after cleanup): runs/phase-2/ is gone and `git status`
        is clean. Writes nothing.

Who runs what. A check is run by `verify` (here), by `attempt` (the proof command), or by both:
  VERIFY_ONLY   the unit-level and formal-count checks of 2.0-2.3, 2.8, 2.9a/b/e, reg, exit
  ATTEMPT_ONLY  2.4a-c, 2.5, 2.6, 2.7a-c, 2.9c, c9, curves
  BOTH          2.0c (frozen settings and power/heat logging of every engine run), 2.3b (2.3's weights are
                discarded; every attempt starts from fresh weights), 2.8c (who samples how), 2.9d (gradient
                share: unit test here, logging in every attempt). Their top-level row keeps each part:
                "parts": {"verify": {...}, "attempt": {...}}; the row's status is the worst of the parts
                present, and "parts_missing" names a part not yet run (summary "all_pass" needs none missing).

Formal counts are the plan's (thresholds2.py). `fast=True` runs every verify check at small counts as a smoke
test of this entry point; such a file says "formal": false (a count mark is then applied to the asked count).

Seeds: one run seed (fresh from the OS unless given; recorded) and, for each run inside a check, a seed
derived from it by name (sha256), so every formal run uses fresh seeds and is reproducible from verify.json.
Power and heat: every check runs inside an EnvLogger that snapshots `pmset -g batt` and the thermal state at
its start, every 30 s and at its end (so never more than a minute apart: 2.0c); a run on battery is flagged in
the check's "env", not discarded. Engine runs (the match-mode bridge: 2.1, 2.2c-e, 2.9a/b/e, 2.3) assert the
frozen settings before they start (selfplay.run.assert_frozen) and keep their own power-and-heat log.

Shared runs: one job per call (e.g. the 1,000 positions used by 2.2c, 2.2d, 2.2e and 2.9b). The 60-minute 2.3
diagnostic runs first, so no other check's heat is in it; 2.0c, which summarises the engine runs of the call,
runs after them; reg (the whole fast suite) runs last.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import secrets
import subprocess
import sys
import time
import traceback
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

from vespasian.config import FROZEN, OPERATING_POINT, run_config
from vespasian.envlog import EnvLogger, snapshot
from vespasian.verify.thresholds2 import THRESHOLDS

ROOT = Path(__file__).resolve().parents[2]
RUNS_DIR = ROOT / "runs" / "phase-2"
QUESTION = ROOT / "docs" / "verification" / "phase-2-QUESTION.md"
HARNESS = "engine/src/harness"
ENV_EVERY_S = 30   # power-and-heat snapshots inside every check (2.0c: at least once a minute)

# Every check id, in report order (docs/verification/phase-2.md, "Every check"), with a short title.
CHECKS: tuple[tuple[str, str], ...] = (
    ("2.0a", "The 8 fixed teams: top 20 pool entries, one Mega holder each, most common sets, Reg M-D valid, "
             "deterministic"),
    ("2.0b", "The attempt-1 model has 1.0M-2.0M parameters"),
    ("2.0c", "Every engine run asserts the frozen settings and logs power and heat at least once a minute"),
    ("2.0d", "Evaluation harness self-test: team-swapped schedule, Wilson interval, calibration"),
    ("2.0e", "The attempt configuration accepts only the menu knobs; attempt 1 equals the plan's starting values"),
    ("2.0f", "Observation builder reads only request and view: 200 hidden-information pairs identical"),
    ("2.1a", "512 fixed examples: action accuracy >= 99%"),
    ("2.1b", "512 fixed examples: value error (mean squared) <= 0.01"),
    ("2.1c", "512 fixed examples: opponent-prediction accuracy >= 99%"),
    ("2.2a", "Advantages match 5 hand-computed cases (1e-6), discount 1, draw 0.5; no discount setting"),
    ("2.2b", "Each batch gets exactly 2 passes; no setting changes it"),
    ("2.2c", "Illegal options get probability exactly 0; legal ones sum to 1 (1e-6), 1,000 positions"),
    ("2.2d", "A pair's score = the two option scores + the interaction term, 1,000 positions"),
    ("2.2e", "Shuffling move and team slot order leaves every probability unchanged (1e-5), 1,000 positions"),
    ("2.2f", "Largest and median legal pairs per decision over 1,000 Phase 1 games (report)"),
    ("2.2g", "Toy game through the same trainer: >= 95% of the best score within 300 updates"),
    ("2.3a", "Throwaway run against the random bot: >= 80% against it within 60 minutes"),
    ("2.3b", "2.3's weights discarded; every attempt starts from fresh random weights"),
    ("2.4a", "Self-play, <= 8 h: final 1,000 games per yardstick, >= 90% vs random and >= 55% vs max-damage"),
    ("2.4b", "Evaluated every 30 minutes (400 games per yardstick, trimmed); early end rule"),
    ("2.4c", "Top-choice win rate against each bot (information only)"),
    ("2.5", "Final snapshot beats the quarter-way snapshot >= 55% over 1,000 games"),
    ("2.6", "Calibration on >= 20,000 held-out self-play positions: average gap <= 0.08"),
    ("2.7a", "No NaN or infinite values"),
    ("2.7b", "Policy randomness on non-forced decisions stays above 0.1 nats"),
    ("2.7c", "Self-play win rate between seats 50% +/- 4%"),
    ("2.8a", "20 fixed distributions: options under 5% of the favourite get exactly 0, the rest sum to 1"),
    ("2.8b", "Sampled frequencies match: chi-square p > 0.01 on 10,000 draws each"),
    ("2.8c", "Learner samples the full distribution in training; every evaluation game is trimmed"),
    ("2.9a", "Training label = the opponent's actual joint action in 100% of 1,000 logged decisions"),
    ("2.9b", "Same action with the prediction output present or removed (1,000 positions, same seed)"),
    ("2.9c", "Prediction accuracy logged at every evaluation"),
    ("2.9d", "Gradient share of the prediction loss: known-answer test; logged every 100 updates"),
    ("2.9e", "Reward and training games unchanged by the prediction"),
    ("c9", "Stop rule: prediction loss's share of the shared-layer gradient (mean over the attempt) > 50%"),
    ("curves", "Learning curves table for every attempt"),
    ("reg", "Whole fast suite passes (target under 5 minutes)"),
    ("exit", "After cleanup: runs/phase-2/ gone and git status clean"),
)
CHECK_IDS = tuple(c for c, _ in CHECKS)
TITLES = dict(CHECKS)
BOTH = ("2.0c", "2.3b", "2.8c", "2.9d")
ATTEMPT_ONLY = ("2.4a", "2.4b", "2.4c", "2.5", "2.6", "2.7a", "2.7b", "2.7c", "2.9c", "c9", "curves")
VERIFY_IDS = tuple(c for c in CHECK_IDS if c not in ATTEMPT_ONLY)
ATTEMPT_IDS = tuple(c for c in CHECK_IDS if c in ATTEMPT_ONLY or c in BOTH)
# engine runs through the match-mode bridge (2.0c covers them)
ENGINE_JOBS = ("diag", "fit", "positions", "labels", "labels_off")

T = THRESHOLDS
FORMAL = {
    "fit_examples": T["2.1a"]["examples"], "fit_max_steps": T["2.1a"]["max_steps"], "fit_width": None,
    "positions": T["2.2c"]["positions"],          # 2.2c, 2.2d, 2.2e, 2.9b (one set of 1,000)
    "obs_pairs": T["2.0f"]["pairs"], "obs_plant_pairs": 30,
    "list_games": T["2.2f"]["games"],
    "toy_updates": T["2.2g"]["budget_updates"], "toy_decisions": T["2.2g"]["decisions_per_update"],
    "toy_eval_episodes": T["2.2g"]["eval_episodes"],
    "chi_draws": T["2.8b"]["draws"],
    "label_decisions": T["2.9a"]["decisions"],
    "labels_off_games": 50,
    "schedule_games": (T["2.4b"]["eval_games"], T["2.4a"]["final_games"]),
    "diag_profile": "formal",
}
FAST = {
    "fit_examples": 64, "fit_max_steps": 2000, "fit_width": 32,
    "positions": 100, "obs_pairs": 12, "obs_plant_pairs": 12, "list_games": 20,
    "toy_updates": T["2.2g"]["budget_updates"], "toy_decisions": T["2.2g"]["decisions_per_update"],
    "toy_eval_episodes": T["2.2g"]["eval_episodes"],
    "chi_draws": 2_000, "label_decisions": 120, "labels_off_games": 6,
    "schedule_games": (T["2.4b"]["eval_games"], T["2.4a"]["final_games"]),
    "diag_profile": "smoke",
}


class UnknownCheck(ValueError):
    pass


class NotAVerifyCheck(UnknownCheck):
    """A check id that the proof command runs, asked of `verify phase-2 --only`."""


class AttemptRefused(ValueError):
    """The proof command refuses to start (exit 2, nothing written)."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _log(msg: str) -> None:
    print(f"[verify {datetime.now().strftime('%H:%M:%S')}] {msg}", file=sys.stderr, flush=True)


def _sha(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def git_info() -> dict:
    def g(*a):
        p = subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True)
        return p.stdout.strip() if p.returncode == 0 else None
    status = g("status", "--porcelain")
    return {"head": g("rev-parse", "HEAD"), "branch": g("rev-parse", "--abbrev-ref", "HEAD"),
            "dirty": bool(status), "status_lines": len(status.splitlines()) if status else 0}


def env_summary(records: list[dict], log_path: Path | None = None) -> dict:
    """A check's power and heat snapshots in short (the full ones are in the .jsonl log). on_battery flags a
    run made on battery (flagged in the report, not discarded)."""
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


def _jsonable(x):
    return json.loads(json.dumps(x, default=lambda o: list(o) if isinstance(o, (tuple, set)) else str(o)))


# ------------------------------------------------------------------------------------------- the checks
class Phase2:
    def __init__(self, out_dir: Path, run_seed: int, fast: bool):
        self.out = Path(out_dir)
        self.run_seed = int(run_seed)
        self.fast = fast
        self.n = dict(FAST if fast else FORMAL)
        self.jobs: dict[str, object] = {}
        self.job_env: dict[str, dict] = {}
        self.job_seeds: dict[str, int] = {}
        self.job_frozen: dict[str, dict] = {}
        self.used: set[str] = set()
        self._encoder = None

    # ---- seeds, subprocesses ---------------------------------------------------------------------------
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
    def node_tests(file: str) -> dict:
        import re
        argv = ["node", "--test", "--test-reporter=tap", file]
        p = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True)
        passed, failed = [], []
        for m in re.finditer(r"^\s*(not ok|ok) \d+ - (.*?)(?: # (SKIP|TODO).*)?$", p.stdout or "", re.M):
            if m.group(3):
                continue
            (failed if m.group(1) == "not ok" else passed).append(m.group(2))
        return {"command": " ".join(argv), "returncode": p.returncode, "tests": len(passed) + len(failed),
                "pass": len(passed), "fail": len(failed), "failed": failed,
                "ok": p.returncode == 0 and not failed and bool(passed),
                "tail": (p.stdout or "")[-2000:] if failed or p.returncode else None}

    def pytest(self, name: str, *nodeids: str) -> dict:
        """Runs the given pytest node ids in a fresh interpreter; counts from its JUnit XML."""
        xml = self.out / "pytest" / f"{name}.xml"
        xml.parent.mkdir(parents=True, exist_ok=True)
        xml.unlink(missing_ok=True)
        argv = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={xml}", *nodeids]
        t = time.monotonic()
        p = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True)
        res = {"command": "pytest " + " ".join(nodeids), "returncode": p.returncode, "tests": 0, "pass": 0,
               "fail": 0, "error": 0, "skipped": 0, "failed": [], "seconds": round(time.monotonic() - t, 2)}
        if xml.exists():
            for tc in ET.parse(xml).getroot().iter("testcase"):
                res["tests"] += 1
                tag = next((c.tag for c in tc if c.tag in ("failure", "error", "skipped")), None)
                if tag is None:
                    res["pass"] += 1
                else:
                    res[{"failure": "fail", "error": "error", "skipped": "skipped"}[tag]] += 1
                    if tag != "skipped":
                        res["failed"].append(f"{tc.get('classname')}::{tc.get('name')}")
        res["ok"] = (p.returncode == 0 and res["tests"] > 0 and res["pass"] == res["tests"])
        if not res["ok"]:
            res["tail"] = ((p.stdout or "") + (p.stderr or ""))[-3000:]
        return res

    def job(self, name: str, fn, engine: bool = False):
        """A shared run, made once per call inside its own power-and-heat log. An engine run asserts the
        frozen settings first (2.0c)."""
        self.used.add(name)
        if name not in self.jobs:
            from vespasian.selfplay.run import assert_frozen
            log = self.out / "env" / f"job-{name}.jsonl"
            log.unlink(missing_ok=True)
            _log(f"  run {name} ...")
            t = time.monotonic()
            if engine:
                self.job_frozen[name] = assert_frozen(run_config(seed=self.job_seed(name)))
            with EnvLogger(log, every_s=ENV_EVERY_S) as env:
                self.jobs[name] = fn()
            self.job_env[name] = env_summary(env.records, log)
            _log(f"  run {name} done in {time.monotonic() - t:.0f} s")
        return self.jobs[name]

    def job_seed(self, name: str) -> int:
        if name not in self.job_seeds:
            self.job_seeds[name] = self.seed(name)
        return self.job_seeds[name]

    @property
    def encoder(self):
        if self._encoder is None:
            from vespasian.model.encoder import Encoder
            self._encoder = Encoder()
        return self._encoder

    def at_least(self, got: int, cid: str, key: str, asked: int) -> bool:
        need = T[cid][key] if not self.fast else asked
        return got >= need

    # ---- shared runs -------------------------------------------------------------------------------------
    def diag(self) -> dict:
        def fn():
            from vespasian.selfplay.run import run_diagnostic
            return run_diagnostic(self.out, self.job_seed("diag"), profile=self.n["diag_profile"])
        return self.job("diag", fn, engine=True)

    def fit(self) -> dict:
        def fn():
            import torch

            from vespasian.model.fit import fit_check
            from vespasian.selfplay.attempt import ATTEMPT_1
            from vespasian.selfplay.trajectory import fit_examples
            s = self.job_seed("fit")
            t0 = time.monotonic()
            batch, targets, rows = fit_examples(self.n["fit_examples"], seed=s, encoder=self.encoder)
            collect_s = time.monotonic() - t0
            width = self.n["fit_width"] or ATTEMPT_1.width
            device = "mps" if torch.backends.mps.is_available() else "cpu"
            t1 = time.monotonic()
            r = fit_check(batch, targets, width=width, max_steps=self.n["fit_max_steps"], seed=s, device=device)
            keys = {self.encoder.encode(x["obs"], x["opts"], None).key() for x in rows}
            return {**r, "examples": len(rows), "distinct": len(keys), "labelled": int((targets["opp_label"] >= 0).sum()),
                    "width": width, "device": device, "max_steps": self.n["fit_max_steps"],
                    "collect_s": round(collect_s, 1), "fit_s": round(time.monotonic() - t1, 1),
                    "value_targets": sorted({float(v) for v in targets["value"].tolist()}),
                    "duplicates_dropped": self.encoder.counts.get("duplicates", 0)}
        return self.job("fit", fn, engine=True)

    def positions(self) -> dict:
        """1,000 real non-forced positions (random-vs-random games on the 8 fixed teams) and a fresh attempt-1
        model (seeded random weights): the shared input of 2.2c, 2.2d, 2.2e and 2.9b."""
        def fn():
            import torch

            from vespasian.model.net import ThinNet
            from vespasian.selfplay.attempt import ATTEMPT_1
            from vespasian.selfplay.trajectory import collect_positions
            s = self.job_seed("positions")
            rows = collect_positions(self.n["positions"], seed=s)
            torch.manual_seed(s)
            model = ThinNet(width=ATTEMPT_1.width).eval()
            return {"rows": rows, "model": model, "seed": s, "width": ATTEMPT_1.width,
                    "kinds": {k: sum(1 for r in rows if r["kind"] == k) for k in sorted({r["kind"] for r in rows})},
                    "with_opp": sum(1 for r in rows if r["opp"] is not None)}
        return self.job("positions", fn, engine=True)

    def _chunks(self, rows, size=100):
        for i in range(0, len(rows), size):
            yield rows[i:i + size]

    def encoded(self, rows):
        enc = self.encoder
        return enc.collate([enc.encode(r["obs"], r["opts"], r["opp"]) for r in rows])

    # ---- 2.0 -----------------------------------------------------------------------------------------------
    def c_2_0a(self):
        import gzip

        from vespasian.thin.teams import TABLE, build_fixed_teams, is_mega_stone, validate_packed
        tests = self.pytest("2.0a", "tests/phase2/test_teams.py")
        a = build_fixed_teams()
        b = build_fixed_teams()
        same = json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)
        table = json.loads(gzip.open(TABLE).read())
        top = table["pool"][:T["2.0a"]["top_species"]]
        species = [[s["species"] for s in t["sets"]] for t in a]
        holders = [[s["species"] for s in t["sets"] if is_mega_stone(s["item"])] for t in a]
        problems = validate_packed([t["packed"] for t in a])
        used = {sp for team in species for sp in team}
        th = T["2.0a"]
        ok = (tests["ok"] and same and len(a) == th["teams"] and all(len(x) == th["team_size"] == len(set(x)) for x in species)
              and used == set(top) and all(len(h) == th["mega_holders_per_team"] for h in holders)
              and sum(1 for p in problems if not p) == th["validator_accepted"])
        return ok, {"teams": len(a), "team_sizes": [len(x) for x in species], "species": species,
                    "all_top_20_used": used == set(top), "outside_top_20": sorted(used - set(top)),
                    "mega_holders": [t["mega_holder"] for t in a], "holders_per_team": [len(h) for h in holders],
                    "validator_accepted": sum(1 for p in problems if not p), "validator_problems": problems,
                    "changes": {i + 1: t["changes"] for i, t in enumerate(a) if t["changes"]},
                    "deterministic": same, "packed_sha256": _sha(json.dumps([t["packed"] for t in a])),
                    "tests": tests}, {"teams": len(a)}, {}, {}

    def c_2_0b(self):
        from vespasian.model.net import ThinNet
        from vespasian.selfplay.attempt import ATTEMPT_1
        n = ThinNet(width=ATTEMPT_1.width).param_count()
        th = T["2.0b"]
        return th["min_params"] <= n <= th["max_params"], {"params": n, "width": ATTEMPT_1.width}, {"models": 1}, {}, {}

    def c_2_0c(self):
        """Verify part: the engine runs made in this call (2.1, 2.2c-e/2.9b positions, 2.9a, 2.9e, 2.3) asserted
        the frozen settings and logged power and heat at least once a minute. If none was made in this call, the
        2.9e run is made so the check has an engine run to look at."""
        if not any(j in self.jobs for j in ENGINE_JOBS):
            self.labels_off()
        th = T["2.0c"]
        runs = {}
        ok = True
        for j in ENGINE_JOBS:
            if j not in self.jobs:
                continue
            env = self.job_env[j]
            fz = self.job_frozen.get(j)
            good = (fz is not None and env["max_gap_s"] is not None and env["max_gap_s"] <= th["env_log_every_s"]
                    and env["snapshots"] >= 2)
            if j == "diag":   # the diagnostic also checks its own run's log (30 s) from inside
                inner = self.jobs[j]["checks"]["2.0c"]
                good = good and inner["status"] == "pass"
                runs[j] = {"ok": good, "frozen": fz, "env": env, "inner_2_0c": inner}
            else:
                runs[j] = {"ok": good, "frozen": fz, "env": env}
            ok = ok and good
        on_batt = [j for j, r in runs.items() if r["env"].get("on_battery")]
        return ok and bool(runs), {"engine_runs": runs, "runs_checked": len(runs), "on_battery": on_batt,
                                   "flag_on_battery": bool(on_batt), "frozen": dict(FROZEN),
                                   "operating_point": dict(OPERATING_POINT)}, {"engine_runs": len(runs)}, {}, {}

    def c_2_0d(self):
        from collections import Counter

        from vespasian.eval.calibration import calibration
        from vespasian.eval.schedule import pair_schedule
        from vespasian.eval.stats import summarize, wilson
        tests = self.pytest("2.0d", "tests/phase2/test_eval.py")
        th = T["2.0d"]
        sched = {}
        ok = tests["ok"]
        for n in self.n["schedule_games"]:
            s = self.seed(f"schedule{n}")
            games = pair_schedule(n, s)
            by = {}
            for g in games:
                by.setdefault(g["pair"], []).append(g)
            twice = all(len(v) == th["games_per_pair"] for v in by.values())
            reversed_ok = all(v[0]["team_of"]["A"] == v[1]["team_of"]["B"] and v[0]["team_of"]["B"] == v[1]["team_of"]["A"]
                              and v[0]["seat_of"] == v[1]["seat_of"] for v in by.values() if len(v) == 2)
            counts = Counter(by[p][0]["teams"] for p in by)
            spread = max(counts.values()) - min(counts.values())
            seats = [by[p][0]["seat_of"]["A"] for p in sorted(by)]
            alt = all(a != b for a, b in zip(seats, seats[1:]))
            seeds_distinct = len({g["battle_seed"] for g in games}) == len(games)
            good = (len(games) == n and twice and reversed_ok and len(counts) == th["pairings"]
                    and spread <= th["pairing_spread_max"] and alt and seeds_distinct)
            ok = ok and good
            sched[n] = {"ok": good, "seed": s, "pairs": len(by), "pairings_used": len(counts),
                        "pairing_spread": spread, "every_pair_twice_reversed": twice and reversed_ok,
                        "seats_alternate": alt, "battle_seeds_distinct": seeds_distinct}
        # known answers, recomputed here as well as in the tests
        w = wilson(50, 100)
        s = summarize([1, 0, 0.5, 0.5])
        cal = calibration([0.05, 0.15, 0.95], [0, 0, 1], bins=10)
        known = {"wilson_50_of_100": list(w), "summary_draws_half_rate": s["rate"], "calibration_gap": cal["avg_gap"]}
        ok = ok and abs(w[0] - 0.4038315303659956) < 1e-12 and s["rate"] == 0.5
        return ok, {"schedules": sched, "known": known, "tests": tests}, \
            {"schedules": list(self.n["schedule_games"])}, {f"schedule{n}": sched[n]["seed"] for n in sched}, {}

    def c_2_0e(self):
        from vespasian.selfplay.attempt import ATTEMPT_1, MENU, AttemptConfigError, attempt_config_from_dict
        tests = self.pytest("2.0e", "tests/phase2/test_attempt.py")
        th = T["2.0e"]
        refused = {}
        for bad in ({"gamma": 0.99}, {"discount": 1.0}, {"ppo_passes": 3}, {"pred_weight": 0.0}, {"workers": 4},
                    {"snapshot_share": 0.31}, {"snapshot_share": -0.01}):
            try:
                attempt_config_from_dict(bad)
                refused[json.dumps(bad)] = False
            except AttemptConfigError:
                refused[json.dumps(bad)] = True
        a1 = ATTEMPT_1.to_dict()
        start_ok = all(a1[k] == th[k] for k in ("lr", "entropy_coef", "gae_lambda", "snapshot_share", "batch_size"))
        ok = tests["ok"] and tuple(MENU) == tuple(th["menu"]) and all(refused.values()) and start_ok \
            and th["snapshot_share_min"] <= a1["snapshot_share"] <= th["snapshot_share_max"]
        return ok, {"menu": list(MENU), "attempt_1": a1, "attempt_1_equals_plan": start_ok, "refused": refused,
                    "tests": tests}, {"unit_tests": tests["tests"]}, {}, {}

    def c_2_0f(self):
        s, sp = self.seed("obspairs"), self.seed("obspairs-plant")
        n, npl = self.n["obs_pairs"], self.n["obs_plant_pairs"]
        r = self.node_json("obspairs.js", "--pairs", n, "--seed", s)
        plant = self.node_json("obspairs.js", "--pairs", npl, "--seed", sp, "--plant", "peek")
        purity = self.node_tests("engine/test/obs.test.js")
        th = T["2.0f"]
        frac = r["identical"] / r["pairs"] if r["pairs"] else 0.0
        ok = (self.at_least(r["pairs"], "2.0f", "pairs", n) and frac >= th["identical_fraction"]
              and plant["differing"] > 0 and purity["ok"])
        return ok, {"pairs": r["pairs"], "identical": r["identical"], "identical_fraction": frac,
                    "by_kind": r["byKind"], "identical_by_kind": r["identicalByKind"], "skipped": r["skipped"],
                    "examples": r["examples"], "planted_peek": {k: plant[k] for k in ("pairs", "identical", "differing")},
                    "obs_tests": purity, "seconds": r["seconds"]}, {"pairs": r["pairs"], "plant_pairs": plant["pairs"]}, \
            {"pairs": s, "plant": sp}, {}

    # ---- 2.1 -----------------------------------------------------------------------------------------------
    def _fit_common(self, r):
        return {"examples": r["examples"], "distinct": r["distinct"], "labelled": r["labelled"], "steps": r["steps"],
                "reached": r["reached"], "width": r["width"], "device": r["device"], "max_steps": r["max_steps"],
                "collect_s": r["collect_s"], "fit_s": r["fit_s"]}

    def _fit_ok(self, r, cid):
        n = self.n["fit_examples"]
        return (self.at_least(r["examples"], cid, "examples", n) and r["distinct"] == r["examples"]
                and r["steps"] <= T["2.1a"]["max_steps"])

    def c_2_1a(self):
        r = self.fit()
        ok = self._fit_ok(r, "2.1a") and r["action_acc"] >= T["2.1a"]["min_action_acc"]
        return ok, {"action_acc": r["action_acc"], **self._fit_common(r)}, {"examples": r["examples"]}, \
            {"fit": self.job_seeds["fit"]}, {}

    def c_2_1b(self):
        r = self.fit()
        ok = self._fit_ok(r, "2.1b") and r["value_mse"] <= T["2.1b"]["max_value_mse"]
        return ok, {"value_mse": r["value_mse"], "value_targets": r["value_targets"], **self._fit_common(r)}, \
            {"examples": r["examples"]}, {"fit": self.job_seeds["fit"]}, {}

    def c_2_1c(self):
        r = self.fit()
        ok = self._fit_ok(r, "2.1c") and r["labelled"] == r["examples"] and r["pred_acc"] >= T["2.1c"]["min_pred_acc"]
        return ok, {"pred_acc": r["pred_acc"], **self._fit_common(r)}, {"examples": r["examples"]}, \
            {"fit": self.job_seeds["fit"]}, {}

    # ---- 2.2 -----------------------------------------------------------------------------------------------
    def c_2_2a(self):
        import dataclasses as dc

        from vespasian.train import ppo
        tests = self.pytest("2.2a", "tests/phase2/test_ppo.py::test_advantages_match_hand_computed_values",
                            "tests/phase2/test_ppo.py::test_there_is_no_discount_setting_anywhere")
        fields = [f.name for f in dc.fields(ppo.PPOConfig)]
        no_discount = not any(k in f.lower() for f in fields for k in ("discount", "gamma"))
        # 5 parametrised hand-computed cases + the no-discount test
        ok = tests["ok"] and no_discount and tests["tests"] >= T["2.2a"]["cases"] + 1
        return ok, {"ppo_config_fields": fields, "no_discount_setting": no_discount, "draw_value": FROZEN["draw_value"],
                    "hand_cases": tests["tests"] - 1, "tests": tests}, \
            {"cases": tests["tests"] - 1}, {}, {}

    def c_2_2b(self):
        import dataclasses as dc

        from vespasian.selfplay.attempt import MENU
        from vespasian.train import ppo
        tests = self.pytest("2.2b", "tests/phase2/test_ppo.py::test_each_batch_gets_exactly_two_passes",
                            "tests/phase2/test_ppo.py::test_no_setting_changes_the_number_of_passes",
                            "tests/phase2/test_ppo.py::test_config_holds_only_the_trainer_knobs",
                            "tests/phase2/test_ppo.py::test_measuring_the_gradient_share_does_not_change_the_passes")
        fields = [f.name for f in dc.fields(ppo.PPOConfig)]
        no_setting = not any("pass" in f.lower() or "epoch" in f.lower() for f in list(fields) + list(MENU))
        ok = tests["ok"] and ppo.PPO_PASSES == T["2.2b"]["passes"] == FROZEN["ppo_passes"] and no_setting
        return ok, {"ppo_passes": ppo.PPO_PASSES, "no_setting_changes_it": no_setting, "ppo_config_fields": fields,
                    "menu": list(MENU), "tests": tests}, {"unit_tests": tests["tests"]}, {}, {}

    def c_2_2c(self):
        import torch

        from vespasian.model.sampling import full_probs
        P = self.positions()
        model, rows = P["model"], P["rows"]
        illegal_nonzero = pred_illegal_nonzero = 0
        max_sum_err = max_pred_sum_err = 0.0
        value_ok = True
        n = n_pred = 0
        with torch.no_grad():
            for chunk in self._chunks(rows):
                b = self.encoded(chunk)
                out = model(b)
                p = full_probs(out.logits)
                illegal_nonzero += int((p[~b.opt_mask] != 0).sum())
                max_sum_err = max(max_sum_err, float((p.sum(-1) - 1).abs().max()))
                has = b.oopt_mask.any(-1)
                if bool(has.any()):
                    q = full_probs(out.pred_logits)[has]
                    pred_illegal_nonzero += int((q[~b.oopt_mask[has]] != 0).sum())
                    max_pred_sum_err = max(max_pred_sum_err, float((q.sum(-1) - 1).abs().max()))
                    n_pred += int(has.sum())
                value_ok = value_ok and bool(((out.value >= 0) & (out.value <= 1)).all())
                n += len(chunk)
        th = T["2.2c"]
        ok = (self.at_least(n, "2.2c", "positions", self.n["positions"]) and illegal_nonzero == 0
              and max_sum_err <= th["sum_tol"] and pred_illegal_nonzero == 0 and max_pred_sum_err <= th["sum_tol"]
              and value_ok)
        return ok, {"positions": n, "illegal_with_nonzero_probability": illegal_nonzero, "max_sum_error": max_sum_err,
                    "prediction_positions": n_pred, "prediction_illegal_nonzero": pred_illegal_nonzero,
                    "prediction_max_sum_error": max_pred_sum_err, "value_in_0_1": value_ok, "kinds": P["kinds"],
                    "width": P["width"], "weights": "fresh random (seeded)"}, {"positions": n}, \
            {"positions": P["seed"]}, {}

    def c_2_2d(self):
        import torch
        P = self.positions()
        model, rows = P["model"], P["rows"]
        max_err = 0.0
        inter_max = 0.0
        slot_violations = 0
        n = turn_n = 0
        with torch.no_grad():
            for chunk in self._chunks(rows):
                b = self.encoded(chunk)
                out = model(b)
                s1, s2, inter = model.pair_parts(b)
                legal = b.opt_mask
                if bool(legal.any()):
                    max_err = max(max_err, float((out.logits[legal] - (s1 + s2 + inter)[legal]).abs().max()))
                turn = ~b.preview
                tl = legal & turn[:, None]
                if bool(tl.any()):
                    inter_max = max(inter_max, float(inter[tl].abs().max()))
                opt = b.opt
                for i in torch.nonzero(turn).flatten().tolist():
                    seen1, seen2 = {}, {}
                    for j in torch.nonzero(legal[i]).flatten().tolist():
                        k1, k2 = tuple(opt[i, j, 0].tolist()), tuple(opt[i, j, 1].tolist())
                        v1, v2 = float(s1[i, j]), float(s2[i, j])
                        if k1 in seen1 and abs(v1 - seen1[k1]) > T["2.2d"]["tol"]:
                            slot_violations += 1
                        if k2 in seen2 and abs(v2 - seen2[k2]) > T["2.2d"]["tol"]:
                            slot_violations += 1
                        seen1.setdefault(k1, v1)
                        seen2.setdefault(k2, v2)
                    turn_n += 1
                n += len(chunk)
        ok = (self.at_least(n, "2.2d", "positions", self.n["positions"]) and max_err <= T["2.2d"]["tol"]
              and inter_max > 0 and slot_violations == 0)
        return ok, {"positions": n, "turn_positions": turn_n, "max_abs_error": max_err,
                    "interaction_present": inter_max > 0, "max_abs_interaction": inter_max,
                    "slot_score_depends_on_other_slot": slot_violations}, {"positions": n}, {"positions": P["seed"]}, {}

    def c_2_2e(self):
        import torch

        from vespasian.model.encoder import shuffle_position
        from vespasian.model.sampling import full_probs
        P = self.positions()
        model, rows = P["model"], P["rows"]
        enc = self.encoder
        s = self.seed("shuffle")
        max_p = max_q = max_v = 0.0
        moved = 0
        n = 0
        with torch.no_grad():
            for ci, chunk in enumerate(self._chunks(rows)):
                a = self.encoded(chunk)
                sh = [shuffle_position(r["obs"], r["opts"], r["opp"], seed=s + ci * 1000 + i) for i, r in enumerate(chunk)]
                b = enc.collate([enc.encode(o, x, y) for o, x, y in sh])
                moved += int((a.tok_cat != b.tok_cat).flatten(1).any(-1).sum())
                oa, ob = model(a), model(b)
                max_p = max(max_p, float((full_probs(oa.logits) - full_probs(ob.logits)).abs().max()))
                max_q = max(max_q, float((full_probs(oa.pred_logits) - full_probs(ob.pred_logits)).abs().max()))
                max_v = max(max_v, float((oa.value - ob.value).abs().max()))
                n += len(chunk)
        tol = T["2.2e"]["tol"]
        ok = (self.at_least(n, "2.2e", "positions", self.n["positions"]) and max_p <= tol and max_q <= tol
              and max_v <= tol and moved > 0)
        return ok, {"positions": n, "positions_whose_input_order_changed": moved, "max_prob_change": max_p,
                    "max_prediction_prob_change": max_q, "max_value_change": max_v}, {"positions": n}, \
            {"positions": P["seed"], "shuffle": s}, {}

    def c_2_2f(self):
        s = self.seed("listsizes")
        n = self.n["list_games"]
        r = self.node_json("listsizes.js", "--games", n, "--seed", s)
        ok = self.at_least(r["games"], "2.2f", "games", n) and r["max"] is not None and r["median"] is not None
        return ok, {k: r.get(k) for k in ("games", "decisions", "multiDecisions", "max", "median", "maxMulti",
                                          "medianMulti", "byKind", "seconds")} | {"report_only": True}, \
            {"games": r["games"]}, {"listsizes": s}, {}

    def c_2_2g(self):
        from vespasian.train.toy import train_toy
        s = self.seed("toy")
        r = train_toy(seed=s, updates=self.n["toy_updates"], decisions_per_update=self.n["toy_decisions"],
                      eval_episodes=self.n["toy_eval_episodes"])
        th = T["2.2g"]
        ok = (r["ratio"] >= th["min_ratio"] and r["updates"] <= th["budget_updates"]
              and r["decisions_per_update"] == th["decisions_per_update"] and r["eval_episodes"] >= th["eval_episodes"]
              and r["nonfinite"] == 0)
        return ok, {k: r[k] for k in ("score", "best", "ratio", "updates", "random_score", "decisions_per_update",
                                      "eval_episodes", "nonfinite", "curve")} | {"seconds": round(r["seconds"], 1)}, \
            {"updates": r["updates"], "eval_episodes": r["eval_episodes"]}, {"toy": s}, {}

    # ---- 2.3 -----------------------------------------------------------------------------------------------
    def c_2_3a(self):
        r = self.diag()
        c = r["checks"]["2.3a"]
        return c["status"] == "pass", {**c["measured"], "profile": r["profile"], "updates": r["updates"],
                                       "device": r["device"], "config": r["config"]}, \
            {"minutes": round(r["training_s"] / 60, 2)}, {"diag": r["seed"]}, {"diag_json": str(self.out / "diag.json")}

    def c_2_3b(self):
        r = self.diag()
        c = r["checks"]["2.3b"]
        return c["status"] == "pass", {**c["measured"], "profile": r["profile"]}, {}, {"diag": r["seed"]}, {}

    # ---- 2.8 -----------------------------------------------------------------------------------------------
    def c_2_8a(self):
        import torch

        from vespasian.model.sampling import TRIM_RATIO, fixed_distributions, trimmed
        th = T["2.8a"]
        rows = []
        ok = TRIM_RATIO == th["trim_ratio"]
        dists = fixed_distributions()
        for i, p in enumerate(dists):
            t = trimmed(p)
            fav = float(p.max())
            drop = p * (1.0 / th["trim_ratio"]) < fav
            zero_ok = bool((t[drop] == 0).all())
            kept = ~drop
            sum_err = abs(float(t.sum()) - 1.0)
            # the kept options keep their proportions (rescaled, not reshaped)
            prop_err = float((t[kept] - p[kept] / p[kept].sum()).abs().max())
            good = zero_ok and bool((t[kept] > 0).all()) and sum_err <= th["sum_tol"] and prop_err <= th["sum_tol"]
            ok = ok and good
            rows.append({"i": i, "options": len(p), "dropped": int(drop.sum()), "kept": int(kept.sum()),
                         "sum_error": sum_err, "proportion_error": prop_err, "ok": good})
        ok = ok and len(dists) == th["distributions"]
        return ok, {"distributions": len(dists), "all_dropped_exactly_zero": all(r["ok"] for r in rows),
                    "max_sum_error": max(r["sum_error"] for r in rows), "rows": rows,
                    "dtype": str(dists[0].dtype)}, {"distributions": len(dists)}, {}, {}

    def c_2_8b(self):
        import torch

        from vespasian.eval.stats import chisquare_p
        from vespasian.model.sampling import choose, fixed_distributions, trimmed
        th = T["2.8b"]
        n = self.n["chi_draws"]
        s = self.seed("chi")
        g = torch.Generator().manual_seed(s)
        rows = []
        for i, p in enumerate(fixed_distributions()):
            t = trimmed(p)
            draws = choose(p.expand(n, -1), "trimmed", g)
            counts = torch.bincount(draws, minlength=len(p))
            dropped_drawn = int(counts[t == 0].sum())
            keep = t > 0
            pv = chisquare_p(counts[keep].tolist(), (t[keep] * n).tolist())
            rows.append({"i": i, "p": pv, "dropped_drawn": dropped_drawn, "ok": pv > th["p_min"] and dropped_drawn == 0})
        ok = (len(rows) == th["distributions"] and all(r["ok"] for r in rows)
              and self.at_least(n, "2.8b", "draws", n))
        return ok, {"distributions": len(rows), "draws_each": n, "min_p": min(r["p"] for r in rows),
                    "failing": [r["i"] for r in rows if not r["ok"]], "rows": rows}, \
            {"distributions": len(rows), "draws_each": n}, {"chi": s}, {}

    def c_2_8c(self):
        from vespasian.model.sampling import mode_for
        tests = self.pytest("2.8c", "tests/phase2/test_sampling.py::test_who_samples_how",
                            "tests/phase2/test_sampling.py::test_train_mode_uses_the_full_distribution_and_top_takes_the_favourite")
        table = {f"{pl}/{pu}": mode_for(pl, pu) for pl in ("learner", "snapshot") for pu in ("train", "eval")}
        want = {"learner/train": T["2.8c"]["learner_training_mode"], "learner/eval": T["2.8c"]["evaluation_mode"],
                "snapshot/train": "trimmed", "snapshot/eval": T["2.8c"]["evaluation_mode"]}
        measured = {"mode_for": table, "expected": want, "tests": tests}
        ok = tests["ok"] and table == want
        if "diag" in self.jobs:   # the 2.3 run of this call: the sampling modes it actually used
            used = self.jobs["diag"].get("sampling", {})
            measured["diag_sampling"] = used
            ok = ok and set(used.get("eval", [])) <= {"trimmed"} and set(used.get("learner_train", [])) <= {"train"}
        return ok, measured, {"unit_tests": tests["tests"]}, {}, {}

    # ---- 2.9 -----------------------------------------------------------------------------------------------
    def labels(self) -> dict:
        def fn():
            from vespasian.selfplay.trajectory import label_check
            return label_check(self.n["label_decisions"], seed=self.job_seed("labels"))
        return self.job("labels", fn, engine=True)

    def labels_off(self) -> dict:
        def fn():
            from vespasian.selfplay.trajectory import labels_off_check
            return labels_off_check(self.n["labels_off_games"], seed=self.job_seed("labels_off"))
        return self.job("labels_off", fn, engine=True)

    def c_2_9a(self):
        r = self.labels()
        th = T["2.9a"]
        ok = (self.at_least(r["labelled"], "2.9a", "decisions", self.n["label_decisions"])
              and r["match_fraction"] >= th["match_fraction"] and r["unlabelled_ok_fraction"] == 1.0
              and r["action_ok_fraction"] == 1.0 and r["steps_complete"] and not r["problems"])
        return ok, _jsonable(r), {"labelled_decisions": r["labelled"], "games": r["games"]}, \
            {"labels": self.job_seeds["labels"]}, {}

    def c_2_9b(self):
        import torch

        from vespasian.model.sampling import choose, full_probs
        P = self.positions()
        model, rows = P["model"], P["rows"]
        bare = model.drop_prediction_head().eval()
        s = self.seed("2.9b")
        same = n = 0
        diffs = []
        with torch.no_grad():
            for ci, chunk in enumerate(self._chunks(rows)):
                b = self.encoded(chunk)
                a, c = model(b, predict=True), bare(b)
                pa, pc = full_probs(a.logits), full_probs(c.logits)
                acts = {}
                for mode in ("train", "trimmed", "top"):
                    x = choose(pa, mode, torch.Generator().manual_seed(s + ci))
                    y = choose(pc, mode, torch.Generator().manual_seed(s + ci))
                    acts[mode] = x == y
                row_same = (a.logits == c.logits).all(-1) & (a.value == c.value)
                for m in acts.values():
                    row_same = row_same & m
                same += int(row_same.sum())
                n += len(chunk)
                if not bool(row_same.all()) and len(diffs) < 10:
                    diffs.append({"chunk": ci, "rows": torch.nonzero(~row_same).flatten().tolist()[:10]})
                if c.pred_logits is not None:
                    raise AssertionError("the model without its prediction head still gave prediction logits")
        frac = same / n if n else 0.0
        ok = self.at_least(n, "2.9b", "positions", self.n["positions"]) and frac >= T["2.9b"]["identical_fraction"]
        return ok, {"positions": n, "identical": same, "identical_fraction": frac,
                    "with_opponent_options": P["with_opp"], "modes": ["train", "trimmed", "top"], "differences": diffs}, \
            {"positions": n}, {"positions": P["seed"], "sampling": s}, {}

    def c_2_9d(self):
        from vespasian.selfplay.learner import GRAD_SHARE_EVERY
        tests = self.pytest("2.9d", "tests/phase2/test_gradshare.py",
                            "tests/phase2/test_ppo.py::test_measuring_the_gradient_share_does_not_change_the_passes")
        ok = tests["ok"] and GRAD_SHARE_EVERY == T["2.9d"]["every_updates"]
        return ok, {"every_updates": GRAD_SHARE_EVERY, "known_answer_tests": tests}, {"unit_tests": tests["tests"]}, {}, {}

    def c_2_9e(self):
        tests = self.pytest("2.9e", "tests/phase2/test_trajectory.py::test_reward_and_training_data_are_unchanged_by_the_prediction",
                            "tests/phase2/test_trajectory.py::test_rewards_win_loss_draw")
        r = self.labels_off()
        ok = tests["ok"] and r["all_ok"] and r["games"] >= self.n["labels_off_games"] and T["2.9e"]["unchanged"]
        return ok, {"real_games": _jsonable(r), "tests": tests}, {"games": r["games"], "unit_tests": tests["tests"]}, \
            {"labels_off": self.job_seeds["labels_off"]}, {}

    # ---- standing rules ------------------------------------------------------------------------------------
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
        return getattr(self, "c_" + cid.replace(".", "_"))


# ------------------------------------------------------------------------------------- verify.json helpers
def exit_check() -> tuple[dict, int]:
    status = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True)
    lines = status.stdout.splitlines() if status.returncode == 0 else None
    runs_absent = not RUNS_DIR.exists()
    ok = runs_absent and lines == []
    res = {"title": TITLES["exit"], "status": "pass" if ok else "fail",
           "measured": {"runs_phase_2_absent": runs_absent, "git_status_clean": lines == [],
                        "git_status": (lines or [])[:50]},
           "threshold": dict(T["exit"]), "at": _now(), "env": snapshot()}
    return res, 0 if ok else 1


def _blank(cid: str) -> dict:
    rec = {"title": TITLES[cid], "status": "not_run", "measured": None, "threshold": dict(T[cid]),
           "counts": {}, "seeds": {}, "env": None, "started": None, "finished": None, "seconds": None,
           "artifacts": {}, "run_by": "both" if cid in BOTH else ("attempt" if cid in ATTEMPT_ONLY else "verify")}
    if cid in BOTH:
        rec["parts"] = {}
    return _jsonable(rec)


_RANK = {"error": 3, "fail": 2, "pass": 1, "not_run": 0}


def _combine(rec: dict) -> dict:
    """A check run by both commands: status = the worst of the parts present; missing parts are named."""
    parts = rec.get("parts") or {}
    present = {k: p["status"] for k, p in parts.items() if p.get("status") not in (None, "not_run")}
    rec["parts_missing"] = [k for k in ("verify", "attempt") if k not in present]
    rec["status"] = max(present.values(), key=lambda s: _RANK[s]) if present else "not_run"
    return rec


def _summary(checks: dict) -> dict:
    by = {s: [c for c, x in checks.items() if x["status"] == s] for s in ("pass", "fail", "error", "not_run")}
    partial = [c for c, x in checks.items() if x.get("parts_missing") and x["status"] != "not_run"]
    return {"pass": len(by["pass"]), "fail": len(by["fail"]), "error": len(by["error"]), "not_run": len(by["not_run"]),
            "failed": by["fail"], "errors": by["error"], "not_run_ids": by["not_run"], "parts_missing": partial,
            "all_pass": not by["fail"] and not by["error"] and not by["not_run"] and not partial}


def _skeleton(formal, run_seed, fast_counts) -> dict:
    return {"phase": 2, "started": _now(), "finished": None, "git": git_info(), "frozen": dict(FROZEN),
            "operating_point": dict(OPERATING_POINT), "formal": formal, "run_seed": run_seed,
            "counts": _jsonable(fast_counts), "command": " ".join(["python -m vespasian.verify", *sys.argv[1:]]),
            "env": {"start": snapshot()}, "checks": {cid: _blank(cid) for cid in CHECK_IDS}, "attempts": {},
            "summary": None, "history": []}


def _load(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        v = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return v if v.get("phase") == 2 else None


def _write(v: dict, path: Path) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(v, indent=1, default=str, ensure_ascii=False))
    tmp.replace(path)


def _save(v: dict, path: Path) -> None:
    v["summary"] = _summary(v["checks"])
    _write(v, path)


def parse_only(only) -> list[str] | None:
    if only is None:
        return None
    ids = [x.strip() for part in (only if isinstance(only, (list, tuple)) else [only]) for x in part.split(",") if x.strip()]
    for x in ids:
        if x not in CHECK_IDS:
            raise UnknownCheck(x)
    return ids


def run(only=None, out_dir=None, fast: bool = False, run_seed: int | None = None) -> tuple[dict, int]:
    ids = parse_only(only)
    if ids is not None:
        off = [c for c in ids if c in ATTEMPT_ONLY]
        if off:
            raise NotAVerifyCheck(", ".join(off))
    out = Path(out_dir) if out_dir else RUNS_DIR
    out.mkdir(parents=True, exist_ok=True)
    path = out / "verify.json"
    if run_seed is None:
        run_seed = secrets.randbits(31)
    prev = _load(path)
    v = _skeleton(not fast, run_seed, FAST if fast else FORMAL)
    if prev:
        if ids is not None:
            for cid in CHECK_IDS:
                if cid in prev.get("checks", {}):
                    v["checks"][cid] = prev["checks"][cid]
        else:   # a full verify run keeps only the attempts' rows and parts
            for cid in ATTEMPT_ONLY:
                if cid in prev.get("checks", {}):
                    v["checks"][cid] = prev["checks"][cid]
            for cid in BOTH:
                att = (prev.get("checks", {}).get(cid) or {}).get("parts", {}).get("attempt")
                if att:
                    v["checks"][cid]["parts"]["attempt"] = att
                    _combine(v["checks"][cid])
        v["attempts"] = prev.get("attempts", {})
        v["history"] = prev.get("history", []) + [{k: prev.get(k) for k in ("started", "finished", "run_seed", "formal",
                                                                             "command")}]
    p2 = Phase2(out, run_seed, fast)
    todo = list(VERIFY_IDS) if ids is None else ids
    if ids is None:
        todo.remove("exit")  # run separately with --exit-check after cleanup
        v["checks"]["exit"]["note"] = "run with `verify phase-2 --exit-check` after the report is written and runs/phase-2/ deleted"
    # 2.3 first (no other check's heat in it); 2.0c after the engine runs it summarises; reg last
    first = [c for c in ("2.3a", "2.3b") if c in todo]
    last = [c for c in ("2.0c", "reg", "exit") if c in todo]
    order = first + [c for c in todo if c not in first and c not in last] + last
    run_ids: list[str] = []

    def save():
        v["summary"] = _summary(v["checks"])
        v["summary"]["this_call"] = {"ran": run_ids, "passed": [c for c in run_ids if v["checks"][c]["status"] == "pass"]}
        _write(v, path)

    _log(f"phase-2 ({'fast smoke run' if fast else 'formal counts'}), run seed {run_seed}, {len(order)} checks -> {path}")
    for cid in order:
        rec = _blank(cid)
        rec["started"] = _now()
        rec["formal"] = not fast
        _log(f"{cid} {TITLES[cid]}")
        t0 = time.monotonic()
        log = out / "env" / f"{cid}.jsonl"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.unlink(missing_ok=True)
        p2.used = set()
        env = EnvLogger(log, every_s=ENV_EVERY_S)
        try:
            with env:
                ok, measured, counts, seeds, artifacts = p2.fn_for(cid)()
            rec.update(status="pass" if ok else "fail", measured=_jsonable(measured), counts=_jsonable(counts),
                       seeds={"run_seed": run_seed, **seeds}, artifacts=artifacts)
        except Exception as e:  # recorded as an error; the other checks still run
            rec.update(status="error", error=f"{type(e).__name__}: {e}", traceback=traceback.format_exc()[-4000:],
                       seeds={"run_seed": run_seed})
        rec["env"] = {"check": env_summary(env.records, log),
                      "runs": {j: p2.job_env.get(j) for j in sorted(p2.used)}}
        rec["finished"] = _now()
        rec["seconds"] = round(time.monotonic() - t0, 2)
        if cid in BOTH:
            part = {k: rec[k] for k in ("status", "measured", "counts", "seeds", "env", "started", "finished",
                                        "seconds", "formal") if k in rec}
            if "error" in rec:
                part["error"] = rec["error"]
            parts = dict((v["checks"][cid].get("parts") or {}))
            parts["verify"] = part
            rec["parts"] = parts
            _combine(rec)
        v["checks"][cid] = rec
        run_ids.append(cid)
        _log(f"{cid}: {rec['status'].upper()} ({rec['seconds']} s)"
             + (f" [{rec['error']}]" if rec.get("error") else ""))
        save()
    v["finished"] = _now()
    v["env"]["end"] = snapshot()
    save()
    code = 0 if run_ids and all(v["checks"][c].get("parts", {}).get("verify", v["checks"][c])["status"] == "pass"
                                for c in run_ids) else 1
    return v, code


# ----------------------------------------------------------------------------------------- the proof command
def prepare_attempt(k, config=None, out_dir=None, profile: str = "formal"):
    """Everything the proof command checks before it starts; raises AttemptRefused (exit 2) with the reason.
    -> (k, AttemptConfig, out_dir)."""
    from vespasian.selfplay.attempt import ATTEMPT_1, AttemptConfigError, load_attempt_config
    try:
        k = int(k)
    except (TypeError, ValueError):
        raise AttemptRefused(f"the attempt number must be 1-3, got {k!r}") from None
    if not 1 <= k <= 3:
        raise AttemptRefused(f"the attempt number must be 1-3 (the plan allows at most 3 attempts), got {k}")
    if config is not None:
        try:
            cfg = load_attempt_config(config)
        except (AttemptConfigError, OSError) as e:
            raise AttemptRefused(f"{config}: {e}. Only the attempt menu may change between attempts "
                                 f"(menu: lr, entropy_coef, batch_size, gae_lambda, snapshot_share, width).") from None
    else:
        cfg = ATTEMPT_1
    out = Path(out_dir) if out_dir else RUNS_DIR
    if k > 1:
        prev_path = out / f"attempt-{k - 1}" / "result.json"
        if not prev_path.exists():
            raise AttemptRefused(f"attempt {k - 1} has no result ({prev_path} missing); attempts run in order")
        try:
            prev = json.loads(prev_path.read_text())
        except (OSError, ValueError) as e:
            raise AttemptRefused(f"attempt {k - 1}'s result can't be read ({e})") from None
        c9 = prev.get("c9") or {}
        if c9.get("trigger"):
            share = c9.get("share_mean")
            raise AttemptRefused(
                f"attempt {k - 1} shows the c9 trigger: the opponent-prediction loss supplied "
                f"{share if share is None else f'{100 * share:.1f}%'} of the gradient reaching the shared layers "
                f"(mark {100 * T['c9']['trigger_share']:.0f}%). The plan says stop and ask: write "
                f"docs/verification/phase-2-QUESTION.md with the measurements, options and a recommendation, and "
                f"do not start attempt {k}.")
        if prev.get("passed"):
            raise AttemptRefused(f"attempt {k - 1} passed; no further attempt is run")
        if profile == "formal" and not prev.get("formal"):
            raise AttemptRefused(f"attempt {k - 1}'s result is a {prev.get('profile')!r} run, not a formal one; "
                                 f"a formal attempt {k} needs a formal attempt {k - 1} first")
    return k, cfg, out


def _attempt_row(cid: str, c: dict, result: dict, k: int) -> dict:
    rec = {"title": TITLES[cid], "status": c.get("status", "error"), "measured": c.get("measured"),
           "threshold": c.get("threshold", dict(T[cid])), "counts": {}, "seeds": {"attempt_seed": result.get("seed")},
           "env": result.get("env"), "started": result.get("started"), "finished": result.get("finished"),
           "seconds": (result["finished"] - result["started"]) if result.get("finished") and result.get("started") else None,
           "artifacts": {"attempt_dir": f"attempt-{k}"}, "attempt": k, "formal": bool(result.get("formal")),
           "profile": result.get("profile")}
    if c.get("error"):
        rec["error"] = c["error"]
    for key in ("started", "finished"):
        if isinstance(rec[key], (int, float)):
            rec[key] = datetime.fromtimestamp(rec[key], timezone.utc).isoformat(timespec="seconds")
    return _jsonable(rec)


def merge_attempt(out: Path, k: int, result: dict) -> dict:
    """Merges one attempt's result into out/verify.json: "attempts"[K] and the top-level rows (latest)."""
    path = out / "verify.json"
    v = _load(path) or _skeleton(None, None, {})
    v.setdefault("attempts", {})
    v["attempts"][str(k)] = _jsonable({
        key: result.get(key) for key in ("attempt", "profile", "formal", "seed", "config", "passed", "c9", "training_s",
                                         "ended_by", "health_stop", "updates", "speed", "env", "device", "amp",
                                         "compile", "error",
                                         "start_weights_sha256", "fresh_init_sha256", "sampling")
    } | {"checks": result.get("checks", {}), "merged": _now(), "result_json": f"attempt-{k}/result.json"})
    for cid, c in (result.get("checks") or {}).items():
        if cid not in TITLES:
            continue
        row = _attempt_row(cid, c, result, k)
        if cid in BOTH:
            rec = v["checks"].get(cid) or _blank(cid)
            parts = dict(rec.get("parts") or {})
            parts["attempt"] = row
            rec["parts"] = parts
            rec["latest_attempt"] = k
            v["checks"][cid] = _combine(rec)
        else:
            v["checks"][cid] = row
    out.mkdir(parents=True, exist_ok=True)
    _save(v, path)
    return v


def attempt(k, config=None, out_dir=None, seed: int | None = None, profile: str = "formal") -> tuple[dict, int]:
    """The proof command. Raises AttemptRefused before writing anything if it may not start."""
    from vespasian.selfplay.run import PROFILES, run_attempt
    if profile not in PROFILES:
        raise AttemptRefused(f"profile must be one of {sorted(PROFILES)}, got {profile!r}")
    k, cfg, out = prepare_attempt(k, config, out_dir, profile)
    if profile == "smoke":   # the smoke profile is a test of the command, with the smoke run's tiny model
        cfg = dataclasses.replace(cfg, width=32, batch_size=512)
    if seed is None:
        seed = secrets.randbits(31)
    out.mkdir(parents=True, exist_ok=True)
    _log(f"phase-2 attempt {k} ({profile}), seed {seed}, config {cfg.to_dict()} -> {out / f'attempt-{k}'}")
    err = None
    try:
        result = run_attempt(k, cfg, out, seed, profile=profile)
    except Exception as e:  # run_attempt writes result.json before raising
        err = e
        rp = out / f"attempt-{k}" / "result.json"
        result = json.loads(rp.read_text()) if rp.exists() else {"attempt": k, "profile": profile,
                                                                 "formal": profile == "formal", "seed": seed,
                                                                 "config": cfg.to_dict(), "checks": {},
                                                                 "passed": False, "c9": None,
                                                                 "error": traceback.format_exc()}
    merge_attempt(out, k, result)
    for cid in ATTEMPT_IDS:
        c = (result.get("checks") or {}).get(cid)
        if c:
            _log(f"{cid:6} {c['status']}")
    c9 = result.get("c9") or {}
    if c9.get("trigger"):
        _log(f"attempt {k}: c9 TRIGGER (prediction share {c9.get('share_mean')}): stop and ask before attempt "
             f"{k + 1}; write docs/verification/phase-2-QUESTION.md")
    if err is not None:
        _log(f"attempt {k} ended with an error: {err}")
    return result, 0 if (err is None and result.get("passed")) else 1


__all__ = ["CHECKS", "CHECK_IDS", "VERIFY_IDS", "ATTEMPT_IDS", "BOTH", "ATTEMPT_ONLY", "run", "attempt",
           "prepare_attempt", "merge_attempt", "exit_check", "parse_only", "UnknownCheck", "NotAVerifyCheck", "AttemptRefused"]
