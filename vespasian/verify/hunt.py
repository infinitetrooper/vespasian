"""The bug hunt before the clean formal run (user decision 2026-12-16; decisions.md row "Phase 3 bug hunt before
the clean formal run").

    python -m vespasian.verify phase-3 --hunt     (or: python -m vespasian.verify.hunt run)

A hunt is not a formal run and uses no attempts. It cycles round-robin through every Phase 3 check except 3.7 (the
timed run), 3.8 (the bot, after the formal pass), 3.18 (decided by 3.7 alone) and `exit`, in slices of about 100,000
situations (or the check's natural unit), each slice on its own fresh seed, at FROZEN["workers"] = 8 processes,
forever, until it is stopped (SIGTERM or Ctrl-C stops the running job cleanly, then the hunt). Problems are fixed
alongside and landed by `python -m vespasian.verify.hunt_land <worktree>`; every new job runs the code on disk at
its start (each job is its own fresh process), so it picks up the latest landing.

The hunt ends (decided by whoever watches it, from status.json) when 1,000,000 situations in a row on the latest
build, across every check, show no problem, and every check has run at least one full slice on that build.

Files (runs/phase-3/hunt/, git-ignored):
  pid               the hunt's process id while it runs
  PAUSE             while it exists no new job starts (a landing writes it; also runs/QUIET-3.7 pauses the hunt)
  current.json      the running job: {job_id, kind, index, slice_seed, pid, started, state}
  jobs/<job_id>/    one folder per job: spec.json, job.json (every check's full record, also when stopped), the
                    shared runs' full results (shared/<run>.json), every Node job's full output (jobs/<job>.json),
                    logs/, its own progress.jsonl, job.log (the job process's output)
  jobs.jsonl        one summary line per finished job (build, situations, checks, problems, cumulative counts)
  problems.jsonl    every problem in full (mismatch, error, cap breach, crash, failed check), with its cause
                    signature (check, kind, subject: move/item/ability/field, message pattern) so repeats group
  progress.jsonl    a hunt line every minute (check "hunt": situations so far, problems on the latest build)
  status.json       updated every minute: the current build; per check the situations run and problems on the latest
                    build; situations in a row on the latest build with no problem; every signature with first and
                    last seen, count and builds; the signatures seen on the latest build; the cumulative marks
                    (3.2d, 3.14b with its projection to the clean run's 2,000,000); whether the end condition is met
  discard/<job_id>.json   written by a landing that had to stop a job: that job is discarded
  landings.jsonl    one line per landing (hunt_land)

The build of a job: at its start, from disk (the calculator's build hash, vespasian/calc/buildhash.py) and the
addon's embedded hash; they must agree or the job is discarded at once. Also recorded: the code hash (every file of
calc/, engine/, vespasian/, tests/, tools/, data/ and the package files, outputs excluded), so a landing that only
fixes the answer key, a harness or the verify code also starts a new "latest build". A job whose build or code changed
while it ran is discarded too. "Latest build" = the build and code hash on disk now (key "<build 12>.<code 12>").

Commands:
  run [--seed N]           the hunt (refused if another hunt's pid is alive)
  job SPEC                 one job (started by the hunt; not for hand use)
  smoke [--out DIR]        the landing's 1-minute smoke check (prints JSON; exit 0 when it passed)
  status                   prints status.json, recomputed now
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import itertools
import json
import os
import signal
import subprocess
import sys
import threading
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

from vespasian.calc import seeds as seedlib
from vespasian.config import FROZEN
from vespasian.verify import phase3
from vespasian.verify import problems as problemslib
from vespasian.verify.phase3 import DEV, ROOT, RUNS_DIR, T, fast_test_seeds

HUNT_DIR = RUNS_DIR / "hunt"
HUNT_REGISTER = phase3.HUNT_REGISTER
REGISTER = phase3.REGISTER
QUIET = phase3.QUIET
PROCESSES = FROZEN["workers"]
STREAK_GOAL = 1_000_000
STATUS_EVERY_S = 60
JOB_STOP_GRACE_S = 90       # a job asked to stop: its harnesses end at their next progress update; then it is killed
SUPERVISOR_STOP_GRACE_S = 150
CLEAN_RUN = {"diff": T["3.14a"]["min_situations"], "speed": T["3.4c"]["min_situations"]}
EXCLUDED = ("3.7", "3.8", "3.18", "exit")
SUMMARY = ("3.0a", "3.0b", "3.0c", "3.0d", "3.21")
NO_3_0D = ("reference", "planted", "pairs", "reg")   # kinds with no comparison job (3.0d needs one)
CUMULATIVE = ("3.2d", "3.14b")  # count marks judged over every slice of a build, never on one slice


def _g(d, *path):
    for k in path:
        if not isinstance(d, dict):
            return 0
        d = d.get(k)
    return d if isinstance(d, (int, float)) and not isinstance(d, bool) else 0


def _kind(checks, counts, unit, situations, once=False):
    return {"checks": tuple(checks), "counts": dict(counts), "unit": unit, "situations": situations,
            "once_per_build": once}


# The slices. Counts are dev-style counts (phase3.DEV keys) for one slice; marks are the checks' own (a dev-style
# call judges a count mark against the slice's own count). Each slice takes about 1-15 minutes on 8 processes.
KINDS: dict[str, dict] = {
    "unseeded": _kind(("3.0e", "3.1a", "3.1b", "3.1c", "3.1d", "3.4d", "3.5c", "3.5e", "3.10a", "3.11d", "3.13a",
                       "3.13d", "3.15c", "3.17b", "3.17d", "3.17e", "3.19a", "3.19b", "3.19c", "3.19d", "3.20a",
                       "3.20b", "3.20c", "3.20d"), {}, "scenarios, type pairs, speed and narrowing scenarios",
                      lambda c: (_g(c, "scenarios", "count") + _g(c, "typechart", "pairs")
                                 + _g(c, "speedscenarios", "count") + _g(c, "narrownamed", "count")), once=True),
    "reg": _kind(("reg",), {}, "none (the fast suite)", lambda c: 0, once=True),
    "diff": _kind(("3.14a", "3.14b", "3.14c", "3.14d", "3.14e", "3.16a"),
                  {"diff_n": 100_000, "diff_chunk": 12_500, "guesses_n": 25_000}, "generated damage situations",
                  lambda c: _g(c, "diff", "situations")),
    "facts": _kind(("3.9a", "3.12a", "3.12b", "3.12c"), {"facts_positions": 40}, "scripted positions",
                   lambda c: _g(c, "facts", "positions")),
    "games": _kind(("3.2a", "3.2b", "3.2c", "3.2d", "3.3", "3.4a", "3.4b", "3.5a", "3.5b", "3.5d", "3.9b", "3.12d"),
                   {"games_per_shard": 50, "games_attacks": 1, "games_min_turns": 1, "games_min_ranges": 1,
                    "whatif_per_group": 1, "games_max_pool_batches": 0}, "real-game attacks",
                   lambda c: _g(c, "games", "attacks", "compared") + _g(c, "games", "attacks", "notComputed")),
    "viewpairs": _kind(("3.11e",), {"view_pairs": 200, "view_pairs_plant": 30}, "pairs",
                       lambda c: _g(c, "viewpairs", "pairs", "pairs")),
    "speeddiff": _kind(("3.4c", "3.16a"), {"speed_n": 100_000, "speed_chunk": 12_500, "speed_guesses_n": 20_000},
                       "generated speed situations", lambda c: _g(c, "speeddiff", "situations")),
    "pairs": _kind(("3.15d",), {"pairs": 200, "pairs_plant": 30}, "pairs", lambda c: _g(c, "pairs", "pairs", "pairs")),
    "narrow": _kind(("3.10b", "3.11a", "3.11b", "3.11c", "3.11f", "3.11g", "3.16a", "3.16b", "3.16c"),
                    {"narrow_games": 200, "narrow_per_shard": 25}, "narrowing observations",
                    lambda c: _g(c, "narrow", "observations")),
    "planted": _kind(("3.13b",), {"planted_diff_n": 300}, "planted errors", lambda c: _g(c, "planted", "total")),
    "state": _kind(("3.15a", "3.15b"), {"state_points": 8_000}, "decision points", lambda c: _g(c, "state", "points")),
    "statecheck": _kind(("3.6a",), {"state_checks": 10_000}, "state checks", lambda c: _g(c, "statecheck", "checks")),
    "reference": _kind(("3.13c",), {"reference_checks": 20_000}, "reference checks",
                       lambda c: _g(c, "reference", "checks")),
    "purity": _kind(("3.6b", "3.6c"), {"purity_games": 500}, "games", lambda c: _g(c, "purity", "games")),
    "processes": _kind(("3.17a",), {"process_games": 1000}, "games", lambda c: _g(c, "processes", "games")),
    "determinism": _kind(("3.17c",), {"det_decisions": 50_000, "det_common": 200}, "decisions",
                         lambda c: _g(c, "determinism", "decisions")),
}
ORDER = ("unseeded", "reg", "diff", "facts", "games", "viewpairs", "speeddiff", "pairs", "narrow", "planted", "state",
         "statecheck", "reference", "purity", "processes", "determinism")
HUNT_CHECKS = frozenset(c for k in KINDS.values() for c in k["checks"]) | frozenset(SUMMARY)


def checks_of(kind: str) -> list[str]:
    summary = [c for c in SUMMARY if not (c == "3.0d" and kind in NO_3_0D)]
    return list(KINDS[kind]["checks"]) + summary


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _log(msg: str) -> None:
    print(f"[hunt {datetime.now().strftime('%H:%M:%S')}] {msg}", file=sys.stderr, flush=True)


def _write_json(path: Path, obj) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp{os.getpid()}")
    tmp.write_text(json.dumps(obj, indent=1, default=str, ensure_ascii=False))
    os.replace(tmp, path)


def _append(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with Path(path).open("a") as f:
        f.write(json.dumps(obj, default=str, ensure_ascii=False) + "\n")


def _read_jsonl(path: Path) -> list[dict]:
    if not Path(path).exists():
        return []
    out = []
    for raw in Path(path).read_text().splitlines():
        if raw.strip():
            try:
                out.append(json.loads(raw))
            except ValueError:
                continue
    return out


def _alive(pid) -> bool:
    try:
        os.kill(int(pid), 0)
    except (ProcessLookupError, ValueError, TypeError):
        return False
    except PermissionError:
        return True
    return True


# ------------------------------------------------------------------------------------------------ the build
CODE_DIRS = ("calc", "engine", "vespasian", "tests", "tools", "data")
CODE_FILES = ("package.json", "pnpm-lock.yaml", "pnpm-workspace.yaml", "pyproject.toml", "uv.lock")
SKIP = frozenset({"node_modules", "target", "runs", "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache",
                  ".DS_Store"})


def code_hash(root=ROOT) -> str:
    """sha256 over every code and data file of the verification (paths and contents), outputs excluded."""
    root = Path(root)
    files = [root / f for f in CODE_FILES if (root / f).is_file()]
    for d in CODE_DIRS:
        for dirpath, dirnames, filenames in os.walk(root / d):
            dirnames[:] = sorted(x for x in dirnames if x not in SKIP)
            files += [Path(dirpath) / f for f in filenames if f not in SKIP and not f.endswith((".pyc", ".tmp"))]
    h = hashlib.sha256()
    for p in sorted(files):
        rel = p.relative_to(root).as_posix()
        try:
            data = p.read_bytes()
        except OSError:
            continue
        h.update(f"{rel}\0{hashlib.sha256(data).hexdigest()}\n".encode())
    return h.hexdigest()


def build_identity() -> dict:
    b = phase3.build_state()
    c = code_hash(ROOT)
    return {"build_hash": b["source_hash"], "addon_hash": b["addon_hash"], "planted_hash": b.get("planted_hash"),
            "planted_expected": b.get("planted_expected"), "code_hash": c, "key": f"{b['source_hash'][:12]}.{c[:12]}"}


# ------------------------------------------------------------------------------------------- one job's checks
class HuntPhase3(phase3.Phase3):
    """phase3.Phase3 on one hunt slice: the slice's counts (dev-style: a count mark is the slice's own count), 8
    processes, seeds derived from the slice seed by name and registered in the hunt register before use."""

    def __init__(self, out, slice_seed, build, counts, kind, register, dev_register=REGISTER, stop_file=None):
        super().__init__(out, slice_seed, False, build)
        self.n = dict(DEV)
        self.n.update(counts)
        self.processes = PROCESSES
        self.kind = kind
        self.register = seedlib.SeedRegister(register)
        self.dev_taken = seedlib.SeedRegister(dev_register).used_all() | fast_test_seeds()
        self.stop_file = Path(stop_file) if stop_file else None
        self.progress = Path(out) / "progress.jsonl"

    def seed_for(self, name: str, shard: int = 0) -> int:
        k = 0
        s = seedlib.derive(self.run_seed, name)
        while s in self.dev_taken:
            k += 1
            s = seedlib.derive(self.run_seed, f"{name}#{k}")
        with self.lock:
            self.register.add(self.run_seed, f"hunt {self.kind} slice", derived={name: s})
            self.seeds[name] = s
        return s

    def c_3_0b(self):
        reg = self.register.used_all()
        used = {self.run_seed, *self.seeds.values()}
        missing = sorted(used - reg)
        reused = sorted(used & self.dev_taken)
        return phase3._res(not missing and not reused,
                           {"mode": "hunt: every seed of this slice is in the hunt register and none was used in "
                                    "development or by a fast test", "run_seed": self.run_seed, "seeds": self.seeds,
                            "not_registered": missing, "reused": reused}, {"seeds": len(used)})

    def c_3_14b(self):
        """One slice is far too small for 2,000 per row: the slice's per-row counts are recorded and the hunt judges
        3.14b over every slice of the build (status.json, cumulative)."""
        d = self.diff()
        return phase3._res(True, {"slice_info": True, "ported_rows": d["portedRows"], "speed_only_rows": d["speedOnlyRows"],
                                  "per_handler_computed": d["perHandlerComputed"]}, {"ported_rows": len(d["portedRows"])})

    def c_3_16a(self):
        """3.16a reads three runs; each hunt slice judges its own part (narrow: real games; diff: generated damage
        guesses; speeddiff: generated speed guesses)."""
        if self.kind == "narrow":
            m = self.narrow()
            bv, sv = m["bucketValues"], m["speedValues"]
            ok = (self._narrow_base_ok(m) and bv["compared"] > 0 and bv["mismatches"] == 0 and sv["compared"] > 0
                  and sv["mismatches"] == 0)
            return phase3._res(ok, {"part": "real games", "bucket_values": bv, "speed_values": sv,
                                    "examples": {k: (m.get("examples") or {}).get(k, []) for k in ("bucketValues", "speedValues")}},
                               {"bucket_values": bv["compared"]})
        if self.kind == "diff":
            g = self.diff()["guesses"]
            ok = g["situations"] >= self.n["guesses_n"] and g["compared"] > 0 and g["mismatches"] == 0
            return phase3._res(ok, {"part": "generated damage", "generated_damage": g}, {"situations": g["situations"]})
        gs = self.speeddiff()["guessSpeeds"]
        ok = gs["situations"] >= self.n["speed_guesses_n"] and gs["compared"] > 0 and gs["mismatches"] == 0
        return phase3._res(ok, {"part": "generated speed", "generated_speed": gs}, {"situations": gs["situations"]})


def _cumulative(kind: str, cache: dict) -> dict:
    out = {}
    if kind == "diff" and isinstance(cache.get("diff"), dict):
        d = cache["diff"]
        out["3.14b"] = {"situations": d.get("situations", 0), "ported_rows": d.get("portedRows", []),
                        "speed_only_rows": d.get("speedOnlyRows", []), "per_row": d.get("perHandlerComputed", {})}
    if kind == "speeddiff" and isinstance(cache.get("speeddiff"), dict):
        s = cache["speeddiff"]
        out["3.14b_speed"] = {"situations": s.get("situations", 0), "per_row": s.get("perHandlerComputed", {})}
    if kind == "games" and isinstance(cache.get("games"), dict):
        g = cache["games"]
        out["3.2d"] = {"poolList": g.get("poolList", []), "asAttacker": (g.get("pool") or {}).get("asAttacker", {}),
                       "asTarget": (g.get("pool") or {}).get("asTarget", {})}
    return out


def run_job(spec: dict) -> int:
    """One hunt job (its own process): every check of the slice, its full record saved after each check and when
    stopped (SIGTERM: the stop file ends the harnesses at their next progress update; after JOB_STOP_GRACE_S
    whatever is left is killed). Exit 0 done or stopped, 3 discarded."""
    out = Path(spec["out"])
    out.mkdir(parents=True, exist_ok=True)
    path = out / "job.json"
    stop_file = out / "STOP"
    ident = build_identity()
    job = {"job_id": spec["job_id"], "kind": spec["kind"], "index": spec["index"], "slice_seed": spec["slice_seed"],
           "hunt_run_seed": spec.get("hunt_run_seed"), "started": _now(), "started_t": time.time(), "finished": None,
           "status": "running", "build_hash": ident["build_hash"], "addon_hash": ident["addon_hash"],
           "code_hash": ident["code_hash"], "build_key": ident["key"], "discard_reason": None,
           "counts": spec.get("counts"), "checks": {}, "situations": 0, "cumulative": {},
           "processes": PROCESSES, "pid": os.getpid()}
    why = None
    if ident["addon_hash"] != ident["build_hash"]:
        why = f"the addon's built-in hash {ident['addon_hash']} is not the source tree's {ident['build_hash']}"
    elif spec["kind"] == "planted" and ident.get("planted_hash") != ident.get("planted_expected"):
        why = f"the planted addon {ident.get('planted_hash')} is not the planted build {ident.get('planted_expected')}"
    if why:
        job.update(status="discarded", discard_reason=why, finished=_now())
        _write_json(path, job)
        return 3
    _write_json(path, job)
    build = {"source_hash": ident["build_hash"], "addon_hash": ident["addon_hash"],
             "planted_hash": ident.get("planted_hash"), "planted_expected": ident.get("planted_expected")}
    p = HuntPhase3(out, spec["slice_seed"], build, spec.get("counts") or {}, spec["kind"], spec["register"],
                   spec.get("dev_register", REGISTER), stop_file)
    state = {"stopping": False}
    lock = threading.Lock()

    def snapshot_write(final_status=None):
        with lock:
            job["situations"] = _safe_situations(spec["kind"], p.cache)
            job["cumulative"] = _cumulative(spec["kind"], p.cache)
            job["seeds"] = dict(p.seeds)
            job["jobs"] = phase3._jsonable(p.jobs)
            if final_status:
                job["status"] = final_status
                job["finished"] = _now()
                job["seconds"] = round(time.time() - job["started_t"], 1)
            _write_json(path, job)

    def hard_stop():
        time.sleep(JOB_STOP_GRACE_S)
        with contextlib.suppress(Exception):
            for c in list(p.children):
                c.kill()
            job["stop_note"] = f"killed after {JOB_STOP_GRACE_S} s"
            _save_shared(out, p.cache)
            snapshot_write("stopped")
        os.killpg(os.getpgrp(), signal.SIGKILL)

    def on_term(signum, frame):
        if state["stopping"]:
            return
        state["stopping"] = True
        stop_file.write_text(json.dumps({"reason": f"signal {signum}", "at": _now()}) + "\n")
        threading.Thread(target=hard_stop, daemon=True).start()

    with contextlib.suppress(ValueError):
        signal.signal(signal.SIGTERM, on_term)
        signal.signal(signal.SIGINT, on_term)
    for cid in spec["checks"]:
        rec = {"title": phase3.TITLES.get(cid), "started": _now(), "build_hash": ident["build_hash"],
               "run_seed": spec["slice_seed"], "formal": False}
        if state["stopping"]:
            rec.update(status="not_run", note="the job was stopped before this check")
            job["checks"][cid] = rec
            continue
        t0 = time.monotonic()
        p.used = set()
        try:
            r = p.c_3_21({"checks": job["checks"]}) if cid == "3.21" else p.fn_for(cid)()
            rec.update(status="pass" if r["ok"] else "fail", measured=phase3._jsonable(r["measured"]),
                       counts=phase3._jsonable(r["counts"]), artifacts=r.get("artifacts"))
            if r.get("note"):
                rec["note"] = r["note"]
        except phase3.CheckpointStopped as e:  # the slice was stopped before its shared run had anything to judge
            rec.update(status="stopped", note=f"stopped: {e}")
        except Exception as e:  # recorded; the other checks still run
            rec.update(status="error", error=f"{type(e).__name__}: {e}", traceback=traceback.format_exc()[-4000:])
        rec["seconds"] = round(time.monotonic() - t0, 2)
        rec["shared_runs"] = sorted(p.used)
        cut = sorted(p.used & p.cut_runs)
        if cut:
            rec["cut_short"] = cut
        real = [x for x in problemslib.problems_of(cid, rec) if x["kind"] in ("mismatch", "error", "cap")] \
            if rec["status"] in ("fail", "error") else []
        if cid in CUMULATIVE and rec["status"] in ("pass", "fail") and not real:
            # a count mark judged over the whole build (status.json), never on one slice
            rec["slice_status"], rec["status"] = rec["status"], "slice_info"
        elif cut and rec["status"] in ("pass", "fail") and not real:
            rec["judged_status"], rec["status"] = rec["status"], "stopped"
        job["checks"][cid] = rec
        snapshot_write()
    _save_shared(out, p.cache)
    end = build_identity()
    final = "stopped" if state["stopping"] else "done"
    if end["key"] != ident["key"] or end["addon_hash"] != ident["addon_hash"]:
        job["discard_reason"] = f"the build changed while the job ran ({ident['key']} -> {end['key']})"
        final = "discarded"
    stop_file.unlink(missing_ok=True)
    snapshot_write(final)
    return 3 if final == "discarded" else 0


def _safe_situations(kind: str, cache: dict) -> int:
    try:
        return int(KINDS[kind]["situations"](cache))
    except Exception:
        return 0


def _save_shared(out: Path, cache: dict) -> None:
    for key, val in list(cache.items()):
        with contextlib.suppress(Exception):
            _write_json(out / "shared" / f"{key}.json", phase3._jsonable(val))


# ------------------------------------------------------------------------------------------------ status
def compute_status(out: Path, current: dict, *, current_job: dict | None = None, paused=None, hunt: dict | None = None) -> dict:
    out = Path(out)
    jobs = _read_jsonl(out / "jobs.jsonl")
    probs = _read_jsonl(out / "problems.jsonl")
    key = current.get("key")
    latest = [j for j in jobs if j.get("build_key") == key and not j.get("discarded")]
    latest.sort(key=lambda j: j.get("finished_t") or j.get("finished") or 0)
    per_check: dict[str, dict] = {c: {"situations": 0, "jobs": 0, "problems": 0, "full_slices": 0} for c in sorted(HUNT_CHECKS)}
    for j in latest:
        for c in j.get("checks_ran", []):
            if c in per_check:
                per_check[c]["situations"] += j.get("situations", 0)
                per_check[c]["jobs"] += 1
                if j.get("full"):
                    per_check[c]["full_slices"] += 1
    latest_probs = [x for x in probs if x.get("build_key") == key and not x.get("discarded")]
    for x in latest_probs:
        if x.get("check") in per_check:
            per_check[x["check"]]["problems"] += 1
    streak, window, since = 0, set(), None
    for j in latest:
        if j.get("problems", 0) > 0:
            streak, window, since = 0, set(), j.get("job_id")
            continue
        streak += j.get("situations", 0)
        if j.get("full"):
            window |= set(j.get("checks_ran", []))
    missing = sorted(HUNT_CHECKS - window)
    sigs: dict[str, dict] = {}
    for x in probs:
        sid = x.get("signature_id")
        s = sigs.setdefault(sid, {"check": x.get("check"), "kind": x.get("kind"), "subject": x.get("subject"),
                                  "pattern": x.get("pattern"), "count": 0, "discarded_count": 0, "first_seen": x.get("time"),
                                  "last_seen": x.get("time"), "first_build": x.get("build_key"),
                                  "last_build": x.get("build_key"), "builds": [], "example_job": x.get("job_id")})
        if x.get("discarded"):
            s["discarded_count"] += 1
        else:
            s["count"] += 1
        s["last_seen"], s["last_build"] = x.get("time"), x.get("build_key")
        if x.get("build_key") not in s["builds"]:
            s["builds"].append(x.get("build_key"))
    seen_latest = sorted({x.get("signature_id") for x in latest_probs})
    goal_met = streak >= STREAK_GOAL and not missing
    cumulative = _cumulative_status(latest)
    warnings = []
    below = cumulative["3.14b"]["below_projected"]
    if below:
        warnings.append(f"3.14b: {len(below)} ported rows are projected below 2,000 in the clean run's "
                        f"{CLEAN_RUN['diff']:,} situations (e.g. {', '.join(below[:5])})")
    return {"updated": _now(), "hunt": hunt or {}, "paused": paused, "current_job": current_job,
            "build": current, "streak_goal": STREAK_GOAL,
            "latest_build": {"key": key, "jobs": len(latest), "situations": sum(j.get("situations", 0) for j in latest),
                             "problems": len(latest_probs), "per_check": per_check,
                             "streak": {"situations": streak, "since_job_with_problem": since,
                                        "every_check_full_slice": not missing, "checks_missing": missing,
                                        "goal": STREAK_GOAL},
                             "signatures_seen": seen_latest, "cumulative": cumulative},
            "signatures": sigs, "warnings": warnings, "end_condition_met": goal_met,
            "totals": {"jobs": len(jobs), "discarded": sum(1 for j in jobs if j.get("discarded")),
                       "crashed": sum(1 for j in jobs if j.get("status") == "crashed"),
                       "situations_all_builds": sum(j.get("situations", 0) for j in jobs if not j.get("discarded")),
                       "problems_all_builds": sum(1 for x in probs if not x.get("discarded")),
                       "builds": sorted({j.get("build_key") for j in jobs if j.get("build_key")})}}


def _cumulative_status(latest: list[dict]) -> dict:
    rows: dict[str, int] = {}
    speed_rows: dict[str, int] = {}
    ported, speed_only = set(), set()
    diff_sit = speed_sit = 0
    pool, att, tgt = [], {}, {}
    for j in latest:
        cu = j.get("cumulative") or {}
        if "3.14b" in cu:
            d = cu["3.14b"]
            diff_sit += d.get("situations", 0)
            ported |= set(d.get("ported_rows", []))
            speed_only |= set(d.get("speed_only_rows", []))
            for k, v in (d.get("per_row") or {}).items():
                rows[k] = rows.get(k, 0) + v
        if "3.14b_speed" in cu:
            s = cu["3.14b_speed"]
            speed_sit += s.get("situations", 0)
            for k, v in (s.get("per_row") or {}).items():
                speed_rows[k] = speed_rows.get(k, 0) + v
        if "3.2d" in cu:
            pool = cu["3.2d"].get("poolList") or pool
            for k, v in (cu["3.2d"].get("asAttacker") or {}).items():
                att[k] = att.get(k, 0) + v
            for k, v in (cu["3.2d"].get("asTarget") or {}).items():
                tgt[k] = tgt.get(k, 0) + v
    mark = T["3.14b"]["min_per_handler"]
    table = {}
    for r in sorted(ported):
        n = rows.get(r, 0)
        proj = n * CLEAN_RUN["diff"] / diff_sit if diff_sit else 0.0
        if r in speed_only:
            n += speed_rows.get(r, 0)
            proj += (speed_rows.get(r, 0) * CLEAN_RUN["speed"] / speed_sit) if speed_sit else 0.0
        table[r] = {"counted": n, "projected_clean_run": round(proj)}
    below = sorted((r for r, x in table.items() if x["projected_clean_run"] < mark),
                   key=lambda r: table[r]["projected_clean_run"])
    lowest = dict(sorted(table.items(), key=lambda kv: kv[1]["projected_clean_run"])[:15])
    return {"3.14b": {"mark": mark, "diff_situations": diff_sit, "speed_situations": speed_sit,
                      "clean_run": dict(CLEAN_RUN), "rows": table, "lowest": lowest, "below_projected": below,
                      "note": "information: counts summed over every diff slice of the latest build and projected to "
                              "the clean run's counts; the clean run's own 3.14b judges its real counts"},
            "3.2d": {"pool_entries": len(pool), "never_attacker": sorted(x for x in pool if not att.get(x)),
                     "never_target": sorted(x for x in pool if not tgt.get(x))}}


# ------------------------------------------------------------------------------------------------ the hunt
class _Stop:
    def __init__(self):
        self.flag = False

    def __call__(self, signum, frame):
        self.flag = True


def supervise(out=HUNT_DIR, *, run_seed: int | None = None, order=ORDER, job_argv=None, identity=None,
              max_jobs: int | None = None, poll_s: float = 1.0, pause_poll_s: float = 5.0,
              status_every_s: float = STATUS_EVERY_S, register=HUNT_REGISTER, dev_register=REGISTER,
              install_signals: bool = False, quiet=QUIET) -> dict:
    """The hunt: jobs one after another, round-robin over `order`, until stopped (or max_jobs, for tests)."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    pidf = out / "pid"
    if pidf.exists() and _alive(pidf.read_text().strip() or 0) and int(pidf.read_text().strip()) != os.getpid():
        raise RuntimeError(f"another hunt is running (pid {pidf.read_text().strip()})")
    identity = identity or build_identity
    job_argv = job_argv or (lambda spec: [sys.executable, "-m", "vespasian.verify.hunt", "job", spec])
    reg = seedlib.SeedRegister(register)
    taken = seedlib.SeedRegister(dev_register).used_all() | fast_test_seeds() | reg.used_all()
    if run_seed is None:
        run_seed = seedlib.fresh_run_seed()
        while run_seed in taken:
            run_seed = seedlib.fresh_run_seed()
    elif run_seed in taken:
        raise RuntimeError(f"hunt run seed {run_seed} was already used")
    reg.add(run_seed, "verify phase-3 --hunt (run seed)")
    pidf.write_text(str(os.getpid()))
    stop = _Stop()
    prev = {}
    if install_signals:
        for s in (signal.SIGTERM, signal.SIGINT):
            prev[s] = signal.signal(s, stop)
    hunt_info = {"run_seed": run_seed, "pid": os.getpid(), "started": _now(), "order": list(order)}
    _write_json(out / "hunt.json", hunt_info)
    _log(f"hunt started: run seed {run_seed}, {PROCESSES} processes, order {', '.join(order)} -> {out}")
    counters: dict[str, int] = {}
    last = {"status": 0.0}
    done = 0
    cur_job: dict = {}

    def status(force=False, paused=None):
        if not force and time.time() - last["status"] < status_every_s:
            return
        last["status"] = time.time()
        try:
            st = compute_status(out, identity(), current_job=dict(cur_job) or None, paused=paused, hunt=hunt_info)
            _write_json(out / "status.json", st)
            lb = st["latest_build"]
            _append(out / "progress.jsonl", {"time": time.time(), "check": "hunt", "run_seed": run_seed,
                                             "done": lb["situations"], "target": STREAK_GOAL,
                                             "mismatches": lb["problems"], "errors": st["totals"]["crashed"],
                                             "rate_per_s": 0.0, "build_hash": st["build"].get("build_hash"),
                                             "streak": lb["streak"]["situations"], "build_key": lb["key"],
                                             "current": (cur_job or {}).get("job_id"), "paused": paused})
        except Exception as e:  # never stop the hunt for a status write
            _log(f"status not written: {type(e).__name__}: {e}")

    try:
        for kind in itertools.cycle(order):
            if stop.flag or (max_jobs is not None and done >= max_jobs):
                break
            # PAUSE (a landing) and QUIET-3.7 (a formal 3.7) hold new jobs
            while (out / "PAUSE").exists() or (quiet is not None and Path(quiet).exists()):
                status(paused=_now())
                if stop.flag:
                    break
                time.sleep(pause_poll_s)
            if stop.flag:
                break
            ident = identity()
            if KINDS[kind]["once_per_build"] and _ran_on(out, kind, ident["key"]):
                continue
            index = counters.get(kind, 0)
            counters[kind] = index + 1
            slice_seed = seedlib.derive(run_seed, f"hunt/{kind}/{index}")
            k = 0
            while slice_seed in taken:
                k += 1
                slice_seed = seedlib.derive(run_seed, f"hunt/{kind}/{index}#{k}")
            taken.add(slice_seed)
            job_id = f"{datetime.now().strftime('%Y%m%dT%H%M%S')}-{kind}-{index}"
            jdir = out / "jobs" / job_id
            spec = {"job_id": job_id, "kind": kind, "index": index, "slice_seed": slice_seed, "hunt_run_seed": run_seed,
                    "out": str(jdir), "register": str(register), "dev_register": str(dev_register),
                    "checks": checks_of(kind), "counts": KINDS[kind]["counts"], "expected_build": ident}
            _write_json(jdir / "spec.json", spec)
            # "starting" first, then PAUSE checked once more: a landing that wrote PAUSE sees this job or none
            cur_job.clear()
            cur_job.update({"job_id": job_id, "kind": kind, "index": index, "slice_seed": slice_seed, "pid": None,
                            "state": "starting", "started": _now(), "build_key": ident["key"]})
            _write_json(out / "current.json", cur_job)
            if (out / "PAUSE").exists():
                (out / "current.json").unlink(missing_ok=True)
                counters[kind] = index
                cur_job.clear()
                continue
            reg.add(slice_seed, f"hunt slice {kind} {index} of hunt run {run_seed}")
            log = (jdir / "job.log").open("w")
            t0 = time.time()
            proc = subprocess.Popen(job_argv(str(jdir / "spec.json")), cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
                                    start_new_session=True)
            cur_job.update(pid=proc.pid, pgid=proc.pid, state="running")
            _write_json(out / "current.json", cur_job)
            _log(f"job {job_id} started (seed {slice_seed}, pid {proc.pid})")
            status(force=True)
            sent = None
            while proc.poll() is None:
                if stop.flag and sent is None:
                    sent = time.time()
                    with contextlib.suppress(ProcessLookupError):
                        os.kill(proc.pid, signal.SIGTERM)
                if sent is not None and time.time() - sent > SUPERVISOR_STOP_GRACE_S:
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(proc.pid, signal.SIGKILL)
                status()
                time.sleep(poll_s)
            log.close()
            _reap(out, spec, jdir, proc.returncode, t0, run_seed, stopping=stop.flag)
            (out / "current.json").unlink(missing_ok=True)
            cur_job.clear()
            done += 1
            status(force=True)
    finally:
        cur_job.clear()
        status(force=True)
        (out / "current.json").unlink(missing_ok=True)
        if pidf.exists() and pidf.read_text().strip() == str(os.getpid()):
            pidf.unlink()
        for s, h in prev.items():
            signal.signal(s, h)
        _log(f"hunt stopped after {done} jobs")
    return {"run_seed": run_seed, "jobs": done}


def _ran_on(out: Path, kind: str, key: str) -> bool:
    return any(j.get("kind") == kind and j.get("build_key") == key and j.get("full")
               for j in _read_jsonl(out / "jobs.jsonl"))


def _reap(out: Path, spec: dict, jdir: Path, returncode: int, t0: float, run_seed: int, stopping: bool = False) -> dict:
    """A finished job: its summary to jobs.jsonl and its problems (in full) to problems.jsonl."""
    job = None
    with contextlib.suppress(OSError, ValueError):
        job = json.loads((jdir / "job.json").read_text())
    marker = out / "discard" / f"{spec['job_id']}.json"
    discarded_by = None
    if marker.exists():
        with contextlib.suppress(OSError, ValueError):
            discarded_by = json.loads(marker.read_text())
        discarded_by = discarded_by or {"reason": "discard marker"}
    status = (job or {}).get("status")
    problems = []  # every failed or errored check of the job, each example its own problem (vespasian/verify/problems.py)
    for cid, rec in ((job or {}).get("checks") or {}).items():
        if (rec or {}).get("status") in ("fail", "error"):
            problems += problemslib.problems_of(cid, rec)
    crashed = job is None or status not in ("done", "stopped", "discarded")
    if crashed and stopping and not discarded_by:  # killed while the hunt itself was being stopped: not a bug
        status, crashed = "stopped", False
    if crashed and not discarded_by:
        tail = ""
        with contextlib.suppress(OSError):
            tail = (jdir / "job.log").read_text()[-3000:]
        problems.append(problemslib.crash_problem(spec["kind"], f"the job exited with code {returncode} ({status})",
                                                  {"returncode": returncode, "job_status": status, "log_tail": tail}))
        status = "crashed"
    if discarded_by:
        status = status if status in ("done", "stopped", "discarded") else "stopped"
    discarded = bool(discarded_by) or status == "discarded"
    reason = (discarded_by or {}).get("reason") or (job or {}).get("discard_reason")
    checks = (job or {}).get("checks") or {}
    ran = sorted(c for c, r in checks.items() if (r or {}).get("status") not in (None, "not_run", "stopped"))
    full = (status == "done" and not discarded and set(ran) >= set(spec["checks"]))
    build_key = (job or {}).get("build_key") or (spec.get("expected_build") or {}).get("key")
    summary = {"job_id": spec["job_id"], "kind": spec["kind"], "index": spec["index"], "slice_seed": spec["slice_seed"],
               "hunt_run_seed": run_seed, "build_key": build_key,
               "build_hash": (job or {}).get("build_hash"), "addon_hash": (job or {}).get("addon_hash"),
               "code_hash": (job or {}).get("code_hash"), "started": (job or {}).get("started"), "finished": _now(),
               "finished_t": time.time(), "seconds": round(time.time() - t0, 1), "status": status,
               "returncode": returncode, "discarded": discarded, "discard_reason": reason,
               "situations": (job or {}).get("situations", 0) if not discarded else 0,
               "situations_run": (job or {}).get("situations", 0), "checks": {c: (r or {}).get("status") for c, r in checks.items()},
               "checks_ran": ran, "full": full, "problems": 0 if discarded else len(problems),
               "signatures": sorted({x.get("signature_id") for x in problems}), "cumulative": (job or {}).get("cumulative", {}),
               "dir": str(jdir)}
    if discarded:
        summary["problems_while_discarded"] = len(problems)
    _append(out / "jobs.jsonl", summary)
    for x in problems:
        x = dict(x, time=time.time(), at=_now(), job_id=spec["job_id"], job_kind=spec["kind"], build_key=build_key,
                 build_hash=summary["build_hash"], code_hash=summary["code_hash"], slice_seed=spec["slice_seed"],
                 discarded=discarded, job_dir=str(jdir))
        _append(out / "problems.jsonl", x)
    _log(f"job {spec['job_id']}: {status}{' (discarded: ' + str(reason) + ')' if discarded else ''}, "
         f"{summary['situations']:,} situations, {len(problems)} problems")
    return summary


# ------------------------------------------------------------------------------------------------ smoke
SMOKE_KINDS = {"unseeded": (("3.1a", "3.1d"), {}),
               "diff": (("3.14a",), {"diff_n": 400, "diff_chunk": 50, "guesses_n": 40}),
               "games": (("3.2a", "3.2b", "3.2c", "3.4a"), {"games_per_shard": 1, "games_attacks": 1,
                                                          "games_min_turns": 1, "games_min_ranges": 1,
                                                          "whatif_per_group": 1}),
               "reference": (("3.13c",), {"reference_checks": 400})}


def smoke(out: Path, register=HUNT_REGISTER, dev_register=REGISTER) -> dict:
    """The landing's smoke check (about a minute): the build agrees with the addon (and the planted addon), every
    generated input is up to date (calc_gen check), and a few checks pass at tiny counts on a fresh seed."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()
    ident = build_identity()
    res = {"identity": ident, "checks": {}, "ok": False}
    problems = []
    if ident["addon_hash"] != ident["build_hash"]:
        problems.append("the addon is not the source build")
    if ident.get("planted_hash") != ident.get("planted_expected"):
        problems.append("the planted addon is not the planted build")
    g = subprocess.run(["node", "engine/tools/calc_gen.js", "check"], cwd=ROOT, capture_output=True, text=True)
    res["calc_gen_check"] = {"returncode": g.returncode, "tail": (g.stdout + g.stderr)[-1500:]}
    if g.returncode != 0:
        problems.append("calc_gen check failed: a generated input is out of date")
    reg = seedlib.SeedRegister(register)
    seed = seedlib.fresh_run_seed()
    reg.add(seed, "hunt landing smoke check")
    build = {"source_hash": ident["build_hash"], "addon_hash": ident["addon_hash"],
             "planted_hash": ident.get("planted_hash"), "planted_expected": ident.get("planted_expected")}
    if not problems:
        for kind, (checks, counts) in SMOKE_KINDS.items():
            p = HuntPhase3(out / kind, seedlib.derive(seed, kind), build, counts, kind, register, dev_register)
            for cid in checks:
                try:
                    r = p.fn_for(cid)()
                    res["checks"][cid] = {"status": "pass" if r["ok"] else "fail",
                                          "measured": phase3._jsonable(r["measured"])}
                except Exception as e:
                    res["checks"][cid] = {"status": "error", "error": f"{type(e).__name__}: {e}"}
                if res["checks"][cid]["status"] != "pass":
                    problems.append(f"{cid} {res['checks'][cid]['status']}")
    res["problems"] = problems
    res["ok"] = not problems
    res["seconds"] = round(time.monotonic() - t0, 1)
    _write_json(out / "smoke.json", res)
    return res


# ------------------------------------------------------------------------------------------------ commands
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m vespasian.verify.hunt", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--seed", type=int, default=None)
    j = sub.add_parser("job")
    j.add_argument("spec")
    s = sub.add_parser("smoke")
    s.add_argument("--out", default=str(HUNT_DIR / "smoke"))
    sub.add_parser("status")
    a = ap.parse_args(argv)
    if a.cmd == "job":
        return run_job(json.loads(Path(a.spec).read_text()))
    if a.cmd == "smoke":
        res = smoke(Path(a.out))
        print(json.dumps({k: res[k] for k in ("ok", "problems", "seconds")} | {"checks": {c: x["status"] for c, x in res["checks"].items()}}, indent=1))
        return 0 if res["ok"] else 1
    if a.cmd == "status":
        st = compute_status(HUNT_DIR, build_identity())
        print(json.dumps(st, indent=1, default=str))
        return 0
    return run_hunt(seed=a.seed)


def run_hunt(seed: int | None = None) -> int:
    try:
        supervise(HUNT_DIR, run_seed=seed, install_signals=True)
    except RuntimeError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
