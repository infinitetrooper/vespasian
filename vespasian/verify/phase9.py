"""`verify phase-9`: the 8-hour soak and every check judged on it, written to one machine-readable file
(docs/verification/phase-9-design.md; docs/verification/phase-9.md). Same shape as vespasian/verify/phase7.py.

    run(only=None, out_dir=None, dev=False, run_seed=None, scripted=False, rejudge=False) -> (verify, exit_code)
        FORMAL (dev=False): the soak in the final configuration (config/final-run-config.json, its run seed replaced
        by the soak's), under the supervisor, 8 h, sampled every minute, two planned kills, then 9.8's final
        evaluation; every check below judged on it -> runs/phase-9/verify.json. Refused (Refused, exit 2, nothing run):
          - while model_api.KIND is the stand-in's; without calc/manifest.json; without K fixed by 5.11;
          - while the final configuration is a draft in anything but its run seed (K, the PPO set, the encoder
            build: the soak runs the exact final configuration);
          - a configuration the run command would refuse (launch._settings);
          - a seed already used in development or by a fast test;
          - the soak's 3 attempts used up [A1] (a failed soak is re-run in full after the fix).
        DEV (dev=True): the same driver on the engine with the tiny model (10 minutes, samples every 5 s, an "hour" is
        an eighth of the run; scale marks are information only) -> runs/phase-9/dev/verify.json, never an attempt.
        scripted=True (with dev): the scripted trainer and player, 40 s, no engine (the tests' variant).
        rejudge=True: judge the soak folder already there again (no new soak); used for 9.5 once Phase 7's 7.7d has
        measured its rate on the soak's copy.
    clean_start() -> (result, exit_code)   9.10 after cleanup (ops/cleanstart.py) plus no recorded process alive
    exit_check() -> (result, exit_code)    runs/phase-9/ gone, git status clean, no recorded process alive

Checks: 9.1-9.9, 9.11, 9.12 (9.10 is --clean-start's, after the cleanup), and the moved checks 6.6a, 6.8, 6.13d,
6.15e, 7.2a-d, 7.8a (user decision 2026-12-21, "Combine into the soak"). 7.2a-d also need Phase 7's scripted-trainer
rows (ops/resume.py), run in this call; 6.15e also needs Phase 6's scripted interrupted-check test.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

from vespasian.calc import seeds as seedlib
from vespasian.config import FROZEN
from vespasian.envlog import EnvLogger, snapshot
from vespasian.verify import phase6 as _p6
from vespasian.verify import phase7 as _p7
from vespasian.verify.phase4 import Heartbeat, env_summary
from vespasian.verify.thresholds9 import THRESHOLDS as T

ROOT = Path(__file__).resolve().parents[2]
RUNS_DIR = ROOT / "runs" / "phase-9"
DEV_DIR = RUNS_DIR / "dev"
DEV_REGISTER = RUNS_DIR / "seeds-dev.jsonl"
DEV_REGISTERS = (DEV_REGISTER, *(ROOT / "runs" / f"phase-{n}" / "seeds-dev.jsonl" for n in (3, 4, 5, 6, 7, 8)))
ATTEMPTS = RUNS_DIR / "attempts.json"
PIDS = RUNS_DIR / "pids.jsonl"
MANIFEST = ROOT / "calc" / "manifest.json"
FINAL_CONFIG = ROOT / T["9.10"]["config"]
PHASE7_VERIFY = ROOT / "runs" / "phase-7" / "verify.json"
STANDIN_KIND = "thin-standin"
SOAK = "soak"                       # the soak's folder in DIR (its run folder is DIR/soak/run)
SAVED = "saved-before-gate"         # DIR/soak/saved-before-gate: the copy Phase 7's formal 7.3d and 7.8 runs start from
ENV_EVERY_S = 30
MAX_ATTEMPTS = T["soak"]["attempts"]

CHECKS = (
    ("9.1", "Stays up"),
    ("9.2", "Throughput holds"),
    ("9.3", "No memory leak"),
    ("9.4", "Heat"),
    ("9.5", "Disk"),
    ("9.6", "Recovery under real load"),
    ("9.7", "Gate and league live"),
    ("9.8", "It's learning on the full pool"),
    ("9.9", "Projection for the final run"),
    ("9.11", "Runs as the rules chose"),
    ("9.12", "Cached facts stayed identical"),
    ("6.6a", "Yardsticks logged (on the soak)"),
    ("6.8", "The league loop runs (on the soak)"),
    ("6.13d", "Ratings in the real loop (on the soak)"),
    ("6.15e", "Real games follow the schedule (on the soak)"),
    ("7.2a", "Resume restores every field (the soak's trainer kill)"),
    ("7.2b", "Work lost at most one checkpoint interval (the soak's trainer kill)"),
    ("7.2c", "No duplicated or skipped version numbers (the soak)"),
    ("7.2d", "Metrics continue without a gap in step numbers (the soak)"),
    ("7.8a", "Monitoring series complete (on the soak)"),
)
CHECK_IDS = tuple(c for c, _ in CHECKS)
TITLES = dict(CHECKS)
TITLES["9.10"] = "Clean start for the real run"
TITLES["exit"] = "runs/phase-9/ gone, git status clean, no recorded process alive"
SOAK_CHECKS = frozenset(CHECK_IDS)          # every check reads the soak (7.2a-d and 6.15e also a scripted part)
# In a development call every soak mark is at the wrong scale (an "hour" of 75 s, a tiny model, a few checks): every
# result is information only; the call shows the driver and the analysis run end to end.
FORMAL_ONLY = SOAK_CHECKS

# extend_until_version / extend_max_checks / extend_max_s: the soak's extension for 6.8 (thresholds9 "extension");
# the formal soak's time limit on it is another 8 h (a stalled run), the development call's half its soak
FORMAL = {"soak_s": T["soak"]["hours"] * 3600, "every_s": T["soak"]["sample_every_s"],
          "trainer_kill_at_s": T["9.6"]["trainer_kill_at_s"], "final_pairs": T["9.8"]["pairs"],
          "kinds": T["9.6"]["kills"], "min_promotions": 3, "extend_until_version": T["extension"]["until_version"],
          "extend_max_checks": T["extension"]["max_checks"], "extend_max_s": T["soak"]["hours"] * 3600}
DEV = {"soak_s": 600, "every_s": 5, "trainer_kill_at_s": 300, "final_pairs": 5, "k": 2, "checkpoint_every_s": 60,
       "kinds": T["9.6"]["kills"], "min_promotions": 3, "extend_until_version": T["extension"]["until_version"],
       "extend_max_checks": T["extension"]["max_checks"], "extend_max_s": 300}
SCRIPTED = {"soak_s": 40, "every_s": 1, "trainer_kill_at_s": 12, "final_pairs": 0, "k": 4,
            "kinds": ("trainer",), "min_promotions": 3, "extend_until_version": None}
JOB_SEEDS = ("9:soak", "9:kills", "7.2", "6.15e")


class Refused(RuntimeError):
    """The command refuses to start (exit 2)."""


class UnknownCheck(ValueError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _log(msg: str) -> None:
    print(f"[verify phase-9 {datetime.now().strftime('%H:%M:%S')}] {msg}", file=sys.stderr, flush=True)


_jsonable = _p6._jsonable
git_info = _p6.git_info


def k_fixed() -> int | None:
    return _p7.k_fixed()


def _res(ok: bool, measured, counts=None, note: str | None = None) -> dict:
    out = {"ok": bool(ok), "measured": measured, "counts": counts or {}}
    if note:
        out["note"] = note
    return out


# ------------------------------------------------------------------------------------------------- seeds, pids
def _registers() -> list[Path]:
    regs = [Path(p) for p in DEV_REGISTERS]
    ext = os.environ.get("VESPASIAN_DEV_SEED_REGISTER")
    if ext and Path(ext).resolve() not in {p.resolve() for p in regs}:
        regs.append(Path(ext))
    return regs


def taken_seeds() -> set[int]:
    out = set(_p6.fixed_test_seeds())
    for p in _registers():
        out |= seedlib.SeedRegister(p).used_all()
    return out


def check_seeds(run_seed: int, names=()) -> None:
    taken = taken_seeds()
    if int(run_seed) in taken:
        raise Refused(f"run seed {run_seed} was already used in development or by a fast test")
    for name in names:
        s = seedlib.derive(run_seed, name)
        if s in taken:
            raise Refused(f"seed {s} derived for {name!r} from run seed {run_seed} was already used")


def register_dev_seed(run_seed: int, purpose: str, derived: dict | None = None) -> None:
    paths = [Path(DEV_REGISTER)]
    ext = os.environ.get("VESPASIAN_DEV_SEED_REGISTER")
    if ext and Path(ext).resolve() != Path(DEV_REGISTER).resolve():
        paths.append(Path(ext))
    for p in paths:
        seedlib.SeedRegister(p).add(int(run_seed), purpose, derived=derived)


def record_pid(pid: int, what: str) -> None:
    path = Path(PIDS)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as fh:
        fh.write(json.dumps({"pid": int(pid), "what": str(what), "started": _p7._start_time(pid),
                             "time": time.time()}) + "\n")


def started_pids_alive() -> list[int]:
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
        now = _p7._start_time(pid)
        if pid not in alive and now is not None and (d.get("started") is None or now == d["started"]):
            alive.append(pid)
    return alive


def load_attempts() -> dict:
    return _p6.load_attempts(Path(ATTEMPTS))


def record_attempt(cid: str, rec: dict) -> None:
    _p6.record_attempt(cid, rec, Path(ATTEMPTS))


# ------------------------------------------------------------------------------------------------- inputs
def final_wrapper(path=None) -> dict:
    p = Path(path or FINAL_CONFIG)
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError) as e:
        raise Refused(f"the final run configuration {p} is unreadable ({e})") from None


def phase7_rate(path=None) -> float | None:
    """Phase 7's measured disk growth (7.7d, bytes per training hour) from a formal phase-7 verify.json; None until
    it has one (9.5 then waits: `verify phase-9 --rejudge --only 9.5` after it)."""
    p = Path(path or PHASE7_VERIFY)
    try:
        v = json.loads(p.read_text())
        rec = v["checks"]["7.7d"]
        if not v.get("formal") or rec.get("status") not in ("pass", "fail"):
            return None
        return float(rec["measured"]["growth"]["bytes_per_hour"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def soak_config(run_seed: int, *, formal: bool, scripted: bool, wrapper: dict | None = None) -> tuple:
    """(the soak's run configuration, the final configuration it is compared with in 9.11)."""
    from vespasian.ops import checks7, run

    if formal:
        w = wrapper if wrapper is not None else final_wrapper()
        cfg = json.loads(json.dumps(w["config"]))
        cfg["run_seed"] = int(run_seed)
        return cfg, w["config"]
    if scripted:
        n = SCRIPTED
        cfg = run.dev_config(run_seed % 2**31, k_updates=n["k"], trainer="scripted", player="scripted",
                             max_checks=100_000, gate_script={str(c): 0.6 for c in range(1, 2000, 3)},
                             scripted={"update_sleep_s": 0.4}, sample_every_s=1)
        return cfg, cfg
    cfg = checks7.engine_config(run_seed % 2**31, formal=False, k_updates=DEV["k"],
                                checkpoint_every_s=DEV["checkpoint_every_s"])
    cfg["dev_run"] = dict(cfg["dev_run"], sample_every_s=DEV["every_s"])
    return cfg, cfg


def refusals(todo: list[str], run_seed: int | None, *, rejudge: bool) -> int:
    from vespasian.league import model_api
    from vespasian.ops import launch, runcfg

    if model_api.KIND == STANDIN_KIND:
        raise Refused("the model behind vespasian/league/model_api.py is still the stand-in: the soak trains Phase 5's "
                      "model")
    if not Path(MANIFEST).exists():
        raise Refused(f"calc/manifest.json does not exist ({MANIFEST}): Phase 3's formal suite has not passed")
    if k_fixed() is None:
        raise Refused("K is not fixed by Phase 5's check 5.11; the soak runs the gate at the real K")
    w = final_wrapper()
    rest = sorted(set(w.get("unconfirmed") or {}) - {"run_seed"})
    if rest:
        raise Refused(f"the final run configuration is still a draft in {rest} ({FINAL_CONFIG}): the soak runs the "
                      "exact final configuration; fix them first (only the run seed is drawn after the soak, at 9.10)")
    if w["config"].get("k_updates") != k_fixed():
        raise Refused(f"the final configuration's K ({w['config'].get('k_updates')}) is not 5.11's ({k_fixed()})")
    if rejudge:
        return int(run_seed) if run_seed is not None else 0
    att = load_attempts()
    if _p6.attempts_used(att, "soak") >= MAX_ATTEMPTS:
        raise Refused(f"the soak's {MAX_ATTEMPTS} attempts are used up [A1]: stop and ask")
    if run_seed is None:
        run_seed = seedlib.fresh_run_seed()
    check_seeds(run_seed, names=JOB_SEEDS)
    cfg, _ = soak_config(seedlib.derive(run_seed, "9:soak"), formal=True, scripted=False, wrapper=w)
    try:
        runcfg.validate(cfg)
    except runcfg.ConfigError as e:
        raise Refused(f"the soak's configuration: {e}") from None
    try:
        launch._settings(cfg, ROOT)
    except launch.Refused as e:
        raise Refused(str(e)) from None
    return int(run_seed)


# ---------------------------------------------------------------------------------------------- the checks
class SharedFailed(RuntimeError):
    """A shared result (the soak, its analysis) failed in an earlier check of this call; it is not run again."""


class Phase9:
    def __init__(self, out_dir: Path, run_seed: int, formal: bool, scripted: bool = False, rejudge: bool = False):
        self.out = Path(out_dir)
        self.progress = self.out / "progress.jsonl"
        self.run_seed = int(run_seed)
        self.formal = formal
        self.scripted = scripted
        self.rejudge = rejudge
        self.n = dict(FORMAL if formal else (SCRIPTED if scripted else DEV))
        self.cache: dict = {}
        self.failed: dict = {}            # key -> (check id, first exception) of a shared result that raised
        self.current: str | None = None   # the check being run
        self.jobs: list[dict] = []
        self.seeds: dict[str, int] = {}
        self.taken = taken_seeds() if formal and not rejudge else set()
        self.soak_ran = False

    def seed_for(self, name: str) -> int:
        s = seedlib.derive(self.run_seed, name)
        if self.formal and s in self.taken:
            raise seedlib.SeedReused(f"seed {s} derived for {name!r} was already used in development or by a test")
        self.seeds[name] = s
        return s

    def shared(self, key: str, fn):
        """A result computed once per call. Its first failure is kept too: every later check that needs it reports
        that error (SharedFailed, naming the check it failed in) and nothing is run again (hunt round 3: a soak that
        raised in 9.1 was started again by 9.2; a formal call would have run another 8 h per check)."""
        if key in self.failed:
            first, e = self.failed[key]
            raise SharedFailed(f"the {key} failed earlier (in {first}) and is not run again: "
                               f"{type(e).__name__}: {e}") from e
        if key not in self.cache:
            try:
                self.cache[key] = fn()
            except Exception as e:
                orig = e.__cause__ if isinstance(e, SharedFailed) and e.__cause__ is not None else e
                self.failed[key] = (self.current or "?", orig)
                raise
        return self.cache[key]

    def job(self, name: str, fn, target: int = 1):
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

    # ---- the soak and its analysis ------------------------------------------------------------------------
    def soak_dir(self) -> Path:
        return self.out / SOAK

    def configs(self) -> tuple:
        return self.shared("configs", lambda: soak_config(self.seed_for("9:soak"), formal=self.formal,
                                                          scripted=self.scripted))

    def soak(self) -> dict:
        return self.shared("soak", self._soak)

    def _soak(self) -> dict:
        from vespasian.ops import soakrun

        d = self.soak_dir()
        if self.rejudge:
            s = d / "summary.json"
            if not s.exists():
                raise RuntimeError(f"--rejudge: no soak at {d} to judge again")
            return json.loads(s.read_text())
        shutil.rmtree(d, ignore_errors=True)      # every attempt is a whole new soak (a copy is never reused)
        cfg, _ = self.configs()
        n = self.n
        self.soak_ran = True
        return self.job("soak", lambda progress: soakrun.run_soak(
            d, cfg, soak_s=n["soak_s"], every_s=n["every_s"], trainer_kill_at_s=n["trainer_kill_at_s"],
            seed=self.seed_for("9:kills"), save_dir=None if self.scripted else d / SAVED, kinds=n["kinds"],
            final_pairs=n["final_pairs"], final=not self.scripted, record_pid=record_pid, progress=progress,
            extend_until_version=n.get("extend_until_version"), extend_max_checks=n.get("extend_max_checks", 2),
            extend_max_s=n.get("extend_max_s")),
            target=int(n["soak_s"] // n["every_s"]))

    def analysis(self) -> dict:
        return self.shared("analysis", self._analysis)

    def _analysis(self) -> dict:
        from vespasian.ops import audit, runcfg, soak

        summary = self.soak()
        cfg, final_cfg = self.configs()
        if self.rejudge:
            cfg = json.loads((self.soak_dir() / "run" / "run-config.json").read_text())
            final_cfg = final_wrapper()["config"] if self.formal else cfg
        try:
            live = runcfg.live_builds(ROOT)["calculator_build_hash"]
        except Exception:  # noqa: BLE001  9.11 then reads "live calculator build differs"
            live = None
        audit_state = {"cache_code_files": audit.cache_code_files(ROOT),
                       "loaded_cache_modules": audit.loaded_cache_modules()}
        hours = T["soak"]["hours"]
        r = soak.analyze(self.soak_dir(), final_cfg=final_cfg, e0=FROZEN["e0"], hours=hours,
                         hour_s=float(summary.get("soak_s") or self.n["soak_s"]) / hours,
                         phase7_bytes_per_hour=phase7_rate() if self.formal else None, live_calc_hash=live,
                         final_games=2 * self.n["final_pairs"], audit_state=audit_state,
                         min_promotions=self.n["min_promotions"], kinds=self.n["kinds"])
        r["_summary"] = summary
        return r

    def from_soak(self, cid: str) -> dict:
        a = self.analysis()[cid]
        return _res(a["ok"], {"soak": _jsonable(a), "soak_folder": str(self.soak_dir())},
                    note=None if self.formal else "development scale: information only")

    # ---- 9.x -------------------------------------------------------------------------------------------------
    def c_9_1(self):
        return self.from_soak("9.1")

    def c_9_2(self):
        return self.from_soak("9.2")

    def c_9_3(self):
        return self.from_soak("9.3")

    def c_9_4(self):
        return self.from_soak("9.4")

    def c_9_5(self):
        return self.from_soak("9.5")

    def c_9_6(self):
        return self.from_soak("9.6")

    def c_9_7(self):
        return self.from_soak("9.7")

    def c_9_8(self):
        return self.from_soak("9.8")

    def c_9_9(self):
        return self.from_soak("9.9")

    def c_9_11(self):
        return self.from_soak("9.11")

    def c_9_12(self):
        return self.from_soak("9.12")

    # ---- the moved checks ------------------------------------------------------------------------------------
    def c_6_8(self):
        return self.from_soak("6.8")

    def _league(self) -> dict:
        try:
            return json.loads((self.soak_dir() / "run" / "league.json").read_text())
        except (OSError, ValueError):
            return {}

    def c_6_6a(self):
        self.analysis()
        d = self._league()
        cfg = json.loads((self.soak_dir() / "run" / "run-config.json").read_text())
        want = 2 * int(cfg["gate"]["eval_pairs"])
        bad = []
        for c in d.get("checks", []):
            for bot in ("random", "maxdamage"):
                y = (c.get("yardstick_detail") or {}).get(bot)
                if not y or y.get("games") != want or y.get("sampling") != "trimmed":
                    bad.append({"check": c.get("check"), "bot": bot, "got": y})
        for r in d.get("records", []):
            for bot in ("random", "maxdamage"):
                y = (r.get("yardstick_detail") or {}).get(bot)
                if not y or y.get("games") != want:
                    bad.append({"version": r["version"], "bot": bot, "got": y})
                if r["version"] > 0 and bot not in (r.get("top_choice") or {}):
                    bad.append({"version": r["version"], "top_choice_missing": bot})
        ok = bool(d.get("checks")) and not bad and (want == _p6.T["6.6"]["games"] or not self.formal)
        return _res(ok, {"checks": len(d.get("checks", [])), "versions": len(d.get("records", [])),
                         "games_each": want, "bad": bad[:20]})

    def c_6_13d(self):
        j = self.analysis()["6.8"]
        ratings = j.get("ratings") or {}
        unrated = [v for v, r in ratings.items() if not isinstance(r, (int, float))]
        v0, v3 = ratings.get(0, ratings.get("0")), ratings.get(3, ratings.get("3"))
        above = v3 is not None and v0 is not None and v3 > v0
        return _res(bool(ratings) and not unrated and above, {"ratings": ratings, "unrated": unrated,
                                                              "v3_above_v0": above if v3 is not None else "no V3"})

    def c_6_15e(self):
        ok, scripted = self.job("6.15e:scripted", lambda progress: _p6.interrupted_check_replay(
            self.out / "scripted" / "6.15e", self.seed_for("6.15e")))
        j = self.analysis()["6.8"]
        soak_part = {"games_logged": j.get("games_logged"), "schedule_match": j.get("schedule_match")}
        ok = ok and bool(j.get("games_logged")) and j.get("schedule_match") == _p6.T["6.8"]["seeds_match_schedule"]
        return _res(ok, {"scripted": scripted, "soak": soak_part})

    def scripted_7_2(self) -> dict:
        def go():
            from vespasian.ops import resume
            d = self.out / "scripted" / "7.2"
            shutil.rmtree(d, ignore_errors=True)
            d.mkdir(parents=True, exist_ok=True)
            rows = self.job("7.2:scripted", lambda progress: resume.run_checks(
                self.seed_for("7.2"), d, dev=not self.formal, updates=_p7.T["7.2"]["updates"], record_pid=record_pid,
                progress=progress), target=_p7.T["7.2"]["updates"])
            return {r["id"]: r for r in rows}
        return self.shared("7.2:scripted", go)

    def _seven_two(self, cid: str) -> dict:
        s = self.scripted_7_2()[cid]
        a = self.analysis()[cid]
        return _res(bool(s["pass"]) and a["ok"], {"scripted": {"pass": s["pass"], **_jsonable(s["measured"])},
                                                  "soak": _jsonable(a)})

    def c_7_2a(self):
        return self._seven_two("7.2a")

    def c_7_2b(self):
        return self._seven_two("7.2b")

    def c_7_2c(self):
        return self._seven_two("7.2c")

    def c_7_2d(self):
        return self._seven_two("7.2d")

    def c_7_8a(self):
        return self.from_soak("7.8a")

    def fn_for(self, cid: str):
        return getattr(self, "c_" + cid.replace(".", "_"))


# ------------------------------------------------------------------------------------- verify.json helpers
def _blank(cid: str) -> dict:
    return _jsonable({"title": TITLES[cid], "status": "not_run", "measured": None, "counts": {}, "seeds": {},
                      "run_seed": None, "formal": None, "env": None, "started": None, "finished": None,
                      "seconds": None})


def _summary(checks: dict) -> dict:
    by = {s: [c for c, x in checks.items() if x["status"] == s] for s in ("pass", "fail", "error", "not_run")}
    return {"pass": len(by["pass"]), "fail": len(by["fail"]), "error": len(by["error"]), "not_run": len(by["not_run"]),
            "failed": by["fail"], "errors": by["error"], "not_run_ids": by["not_run"],
            "info_only": [c for c, x in checks.items() if x.get("info_only")]}


def _load(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        v = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return v if v.get("phase") == 9 else None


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


def run(only=None, out_dir=None, dev: bool = False, run_seed: int | None = None, scripted: bool = False,
        rejudge: bool = False) -> tuple[dict, int]:
    from vespasian.league import model_api
    ids = parse_only(only)
    formal = not dev
    if scripted and formal:
        raise Refused("the scripted soak is a development variant (--dev --scripted)")
    todo = list(CHECK_IDS) if ids is None else ids
    out = Path(out_dir) if out_dir else (Path(RUNS_DIR) if formal else Path(DEV_DIR))
    prev = _load(out / "verify.json")
    if rejudge:
        if prev is None:
            raise Refused(f"--rejudge: no verify.json in {out} to take the soak's run seed from")
        run_seed = int(prev["run_seed"])
    if formal:
        run_seed = refusals(todo, run_seed, rejudge=rejudge)
    elif not rejudge:
        if run_seed is None:
            run_seed = seedlib.fresh_run_seed() % 2**31
        register_dev_seed(run_seed, f"verify phase-9 --dev{' --scripted' if scripted else ''} "
                                    f"({','.join(ids) if ids else 'all'})",
                          derived={n: seedlib.derive(run_seed, n) for n in JOB_SEEDS})
    out.mkdir(parents=True, exist_ok=True)
    path = out / "verify.json"
    p9 = Phase9(out, run_seed, formal, scripted=scripted, rejudge=rejudge)
    v = {"phase": 9, "started": _now(), "finished": None, "formal": formal, "full_call": formal and ids is None,
         "scripted": scripted, "rejudge": rejudge, "run_seed": run_seed, "seeds": {}, "git": git_info(),
         "frozen": dict(FROZEN), "model_kind": model_api.KIND, "counts": _jsonable(p9.n), "k": k_fixed(),
         "command": " ".join(["python -m vespasian.verify", *sys.argv[1:]]), "env": {"start": snapshot()},
         "checks": {cid: _blank(cid) for cid in CHECK_IDS}, "jobs": [], "summary": None, "history": []}
    if prev:
        if ids is not None or rejudge:
            for cid in CHECK_IDS:
                if cid in prev.get("checks", {}):
                    v["checks"][cid] = prev["checks"][cid]
        v["history"] = prev.get("history", []) + [{k: prev.get(k) for k in ("started", "finished", "run_seed", "formal",
                                                                             "full_call", "command", "rejudge")}]
    run_ids: list[str] = []

    def save():
        v["seeds"] = dict(p9.seeds)
        v["jobs"] = _jsonable(p9.jobs)
        v["summary"] = _summary(v["checks"])
        v["summary"]["this_call"] = {"ran": run_ids,
                                     "passed": [c for c in run_ids if v["checks"][c]["status"] == "pass"]}
        if "analysis" in p9.cache:
            v["soak"] = _jsonable(p9.cache["analysis"].get("_summary"))
        _write(v, path)

    _log(f"{'FORMAL' if formal else 'development'}{' scripted' if scripted else ''}"
         f"{' rejudge' if rejudge else ''} call, run seed {run_seed}, {len(todo)} checks -> {path}")
    save()
    with Heartbeat(p9.progress, "verify phase-9", run_seed, len(todo), done_fn=lambda: len(run_ids)):
        for cid in todo:
            rec = _blank(cid)
            rec.update(started=_now(), formal=formal, run_seed=run_seed)
            _log(f"{cid} {TITLES[cid]}")
            t0 = time.monotonic()
            log = out / "env" / f"{cid}.jsonl"
            log.parent.mkdir(parents=True, exist_ok=True)
            log.unlink(missing_ok=True)
            before = set(p9.seeds)
            env = EnvLogger(log, every_s=ENV_EVERY_S)
            p9.current = cid
            try:
                with env:
                    r = p9.fn_for(cid)()
                rec.update(status="pass" if r["ok"] else "fail", measured=_jsonable(r["measured"]),
                           counts=_jsonable(r["counts"]))
                if r.get("note"):
                    rec["note"] = r["note"]
            except Exception as e:  # recorded as an error; the other checks still run
                rec.update(status="error", error=f"{type(e).__name__}: {e}", traceback=traceback.format_exc()[-4000:])
            if not formal and cid in FORMAL_ONLY:
                rec["info_only"] = True
            rec["seeds"] = {"run_seed": run_seed, **{k: p9.seeds[k] for k in p9.seeds if k not in before}}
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
    if formal and p9.soak_ran:
        soak_ids = [c for c in run_ids if c in SOAK_CHECKS]
        bad = any(v["checks"][c]["status"] != "pass" for c in soak_ids)
        record_attempt("soak", {"run_seed": run_seed, "status": "fail" if bad else "pass", "started": v["started"],
                                "finished": _now()})
    v["finished"] = _now()
    v["env"]["end"] = snapshot()
    save()
    judged = [c for c in run_ids if not v["checks"][c].get("info_only")]
    code = 0 if run_ids and all(v["checks"][c]["status"] == "pass" for c in judged) and \
        not any(v["checks"][c]["status"] == "error" for c in run_ids) else 1
    return v, code


# ---------------------------------------------------------------------------------------------- after cleanup
def clean_start(check=None) -> tuple[dict, int]:
    """9.10 (ops/cleanstart.py: runs/ empty, no model files, kept tables match, the final configuration and its
    hash committed, the launch dry run passes) plus no process Phase 9 recorded still alive. Nothing is written
    (runs/ must stay empty)."""
    from vespasian.ops import cleanstart

    r = (check or cleanstart.check)()
    alive = started_pids_alive()
    ok = bool(r["ok"]) and not alive
    res = {"title": TITLES["9.10"], "status": "pass" if ok else "fail",
           "measured": _jsonable({**r, "recorded_processes_alive": alive}), "at": _now(), "env": snapshot()}
    return res, 0 if ok else 1


def exit_check() -> tuple[dict, int]:
    status = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True)
    lines = status.stdout.splitlines() if status.returncode == 0 else None
    runs_absent = not Path(RUNS_DIR).exists()
    alive = started_pids_alive()
    ok = runs_absent and lines == [] and not alive
    res = {"title": TITLES["exit"], "status": "pass" if ok else "fail",
           "measured": {"runs_phase_9_absent": runs_absent, "git_clean": lines == [], "git_status": (lines or [])[:50],
                        "recorded_processes_alive": alive}, "at": _now(), "env": snapshot()}
    return res, 0 if ok else 1
