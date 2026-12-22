"""The jobs `verify phase-7` runs for the checks that need a whole run (vespasian/verify/phase7.py calls them).

Each job returns rows {"id", "pass", "measured", "threshold"} like the parts' run_checks. Two kinds:
  - runs of the run command with the scripted trainer and player (no engine; seconds each): 7.4 (a deliberately
    crashing child under the real supervisor), 7.5a (the nine injected cases), 7.6 (the throughput rule on fed
    rates), 7.7a (50 snapshots with 10 promotions on the real loop, then prune), 7.7b and 7.7c (disk pauses);
  - runs of the run command on the real engine with the trainer the run builds (Phase 5's training system since
    integration step 2; the learner in its own process): 7.2 on that trainer (a real kill -9, then resume), the kill matrix 7.3 under the real
    supervisor, and the monitoring run 7.8a (with 7.7d's growth, 7.8b's screen and 7.8c's start record on it).
Every process a job starts is passed to record_pid (verify keeps them in runs/phase-7/pids.jsonl); every pid a run
records in its own pids.jsonl is passed on too. Kills go only to a process the job started (its pid or its own
process group) or, in the kill matrix, through procs.kill_descendant.
"""
from __future__ import annotations

import json
import math
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

from vespasian.verify.thresholds7 import THRESHOLDS as T

ROOT = Path(__file__).resolve().parents[2]
PY = sys.executable


def _row(cid, ok, measured, threshold=None) -> dict:
    return {"id": cid, "pass": bool(ok), "measured": measured, "threshold": threshold}


def _noop(*a, **k):
    return None


def _files(rd: Path) -> set:
    return {p.relative_to(rd).as_posix() for p in rd.rglob("*") if p.is_file()}


def _write_cfg(rd: Path, cfg: dict) -> None:
    from vespasian.ops import runcfg

    rd.mkdir(parents=True, exist_ok=True)
    runcfg.write(rd / "run-config.json", cfg)


def _scripted(rd: Path, run_seed: int, k: int, **dev_run) -> dict:
    from vespasian.ops import run

    gp = dev_run.pop("gate_pairs", 2)
    cfg = run.dev_config(run_seed, k_updates=k, gate_pairs=gp, trainer="scripted", player="scripted", **dev_run)
    _write_cfg(rd, cfg)
    return cfg


def _inject(rd: Path, name: str, obj) -> None:
    (rd / "inject").mkdir(parents=True, exist_ok=True)
    (rd / "inject" / f"{name}.json").write_text(json.dumps(obj))


def _alerts(rd: Path) -> list:
    from vespasian.ops import alerts

    return alerts.read_alerts(rd / "alerts")


def _go(rd: Path) -> int:
    """The run command in this process (what `python -m vespasian.ops.run RUN_DIR` does, without the signal
    handler); a refusal gives 3 as on the command line."""
    import contextlib
    import io

    from vespasian.ops import run

    with contextlib.redirect_stderr(io.StringIO()):
        return run.main([str(rd)])


def _record_run_pids(rd: Path, record_pid) -> int:
    p = Path(rd) / "pids.jsonl"
    n = 0
    if record_pid is None or not p.exists():
        return 0
    for line in p.read_text().splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if int(d["pid"]) != os.getpid():
            record_pid(int(d["pid"]), f"run {rd.name}: {d.get('role')}")
            n += 1
    return n


# ---------------------------------------------------------------------------------------------- 7.4
def j_7_4(out_dir, *, real_waits: bool = False, record_pid=None) -> list:
    """7.4a/7.4b with a deliberately crashing child (it starts a grandchild that sleeps, then exits 1) under the real
    Supervisor: the waits, the stop after the 5th crash in 600 s (exit 5, one crash_loop alert), every grandchild
    gone; and children exiting 0 and 3 are not restarted. Development calls record the waits instead of sleeping
    them (5 + 10 + 20 + 40 s); a formal call sleeps them for real."""
    from vespasian.ops import alerts, procs, supervisor

    out = Path(out_dir)
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    grand = out / "grandchildren.txt"
    code = ("import os, subprocess, sys, time\n"
            "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(600)'])\n"
            f"open({str(grand)!r}, 'a').write(f'{{p.pid}}\\n')\n"
            "time.sleep(0.2)\nsys.exit(1)\n")
    waits = []

    def launch(argv, env=None):
        p = subprocess.Popen(argv, env=env, start_new_session=True)
        if record_pid:
            record_pid(p.pid, "7.4 crashing child")
        return p

    sup = supervisor.Supervisor([PY, "-c", code], out / "crash", launch=launch,
                                alert=lambda kind, msg, **d: alerts.write_alert(out / "crash" / "alerts", kind, msg,
                                                                                **d),
                                sleep=None if real_waits else waits.append)
    t0 = time.monotonic()
    rc = sup.run()
    took = time.monotonic() - t0
    gpids = [int(x) for x in grand.read_text().split()] if grand.exists() else []
    for g in gpids:
        if record_pid:
            record_pid(g, "7.4 grandchild")
    deadline = time.monotonic() + 10
    alive = [g for g in gpids if procs.alive(g)]
    while alive and time.monotonic() < deadline:
        time.sleep(0.1)
        alive = [g for g in alive if procs.alive(g)]
    restarts = [e["delay_s"] for e in sup.events if e["event"] == "restart"]
    crash_alerts = [a for a in _alerts(out / "crash") if a["kind"] == "crash_loop"]
    want = list(T["7.4"]["backoff_s"][:T["7.4"]["max_crashes"] - 1])
    # exit 0 and exit 3 are never restarted
    no_restart = {}
    for c in (0, 3):
        s = supervisor.Supervisor([PY, "-c", f"import sys; sys.exit({c})"], out / f"exit{c}", launch=launch,
                                  alert=_noop, sleep=waits.append)
        rc_c = s.run()
        no_restart[c] = rc_c == c and [e["event"] for e in s.events] == ["start", "exit"]
    a_ok = restarts == want and (real_waits or waits[:len(want)] == want) and all(no_restart.values()) and not alive
    b_ok = rc == supervisor.EXIT_CRASH_LOOP and len(crash_alerts) == 1 and len(gpids) == T["7.4"]["max_crashes"] \
        and not alive
    m = {"restart_waits_s": restarts, "expected": want, "waited_for_real": real_waits, "seconds": round(took, 2),
         "exit_code": rc, "crash_loop_alerts": len(crash_alerts), "starts": len(gpids),
         "grandchildren_alive_after": alive, "exit_0_and_3_not_restarted": no_restart}
    return [_row("7.4a", a_ok, m, dict(T["7.4"])), _row("7.4b", b_ok, m, dict(T["7.4"]))]


# ---------------------------------------------------------------------------------------------- 7.5a
def j_7_5a(out_dir, run_seed: int, record_pid=None) -> dict:
    """Every stop and alert, one injected case each, through the run command (scripted trainer and player) and
    the supervisor: each writes one alert file, `status` shows it, the stop kinds exit 3 (crash loop: the
    supervisor's exit 5, its stop) and nothing is deleted."""
    from vespasian.ops import status, supervisor

    out = Path(out_dir)
    shutil.rmtree(out, ignore_errors=True)
    cases = {}

    def judge(kind, rd, code, want_code, want_stop):
        mine = [a for a in _alerts(rd) if a["kind"] == kind]
        text = status.render(status.status(rd))
        cases[kind] = {"exit": code, "want_exit": want_code, "alerts": len(mine),
                       "stop_flag": [a["stop"] for a in mine], "in_status": kind in text,
                       "ok": code == want_code and len(mine) == 1 and mine[0]["stop"] is want_stop and kind in text}

    # the four that do not stop the run, in one run
    rd = out / "alerts-only"
    _scripted(rd, run_seed, 50, max_checks=5, gate_script={str(c): 0.6 for c in range(1, 6)},
              scripted={"nan_at_updates": [9, 23, 41], "discard_every": 100, "slow_after_update": 200,
                        "slow_factor": 0.25})
    code = _go(rd)
    for kind in ("throughput_drop", "draw_rate", "discarded_games", "nan_guard"):
        judge(kind, rd, code, 0, False)
    # the run's own stops
    for kind in ("disk_cap", "low_disk", "plateau", "cache_difference"):
        rd = out / kind
        _scripted(rd, run_seed, 2, max_checks=16,
                  gate_script={str(c): 0.5 for c in range(1, 20)} if kind == "plateau" else {})
        if kind == "disk_cap":
            _inject(rd, "disk", {"project_bytes": T["7.7"]["cap_bytes"], "after_updates": 4})
        elif kind == "low_disk":
            _inject(rd, "disk", {"free_bytes": T["7.7"]["min_free_bytes"] - 1, "after_updates": 4})
        elif kind == "cache_difference":
            _inject(rd, "alerts", [{"kind": "cache_difference", "message": "planted: a cached fact differs from its "
                                                                           "uncached recompute", "after_updates": 5}])
        code = _go(rd)
        judge(kind, rd, code, 3, True)
        league = json.loads((rd / "league.json").read_text())
        stopped_at = len(league["checks"])
        before = _files(rd)
        cases[kind]["paused_or_stopped"] = (league["state"]["stopped"] is not None if kind == "plateau"
                                            else any(e["event"] == "pause" and e["reason"] == kind
                                                     for e in league["events"]))
        again = _go(rd)
        cases[kind]["restart_exit"] = again
        after = json.loads((rd / "league.json").read_text())
        if kind == "cache_difference":
            # resumable: started again by hand it resumes from the checkpoint and plays on (the supervisor never
            # restarts an exit-3 run: 7.4a); nothing it had was deleted by the stop itself
            cases[kind]["resumed_and_went_on"] = len(after["checks"]) > stopped_at
            cases[kind]["versions_kept"] = {f for f in before if f.startswith(("versions/", "alerts/", "metrics/"))} \
                <= _files(rd)
            ok_more = cases[kind]["resumed_and_went_on"] and cases[kind]["versions_kept"]
        else:
            # refused while the cause holds (disk) or halted (plateau): exit 3, no new alert, nothing changed
            cases[kind]["nothing_deleted"] = before <= _files(rd)
            ok_more = again == 3 and cases[kind]["nothing_deleted"] and len(after["checks"]) == stopped_at and \
                len([a for a in _alerts(rd) if a["kind"] == kind]) == 1
        cases[kind]["ok"] = cases[kind]["ok"] and cases[kind]["paused_or_stopped"] and ok_more
    # a resume that is refused (here: another configuration without an override): exit 3, one alert, nothing changed
    rd = out / "resume_refused"
    _scripted(rd, run_seed, 2, max_checks=2)
    first = _go(rd)
    cfg = json.loads((rd / "run-config.json").read_text())
    cfg["ppo"]["entropy_coef"] *= 2
    _write_cfg(rd, cfg)
    before, league = _files(rd), (rd / "league.json").read_bytes()
    judge("resume_refused", rd, _go(rd), 3, True)
    cases["resume_refused"]["ok"] = cases["resume_refused"]["ok"] and first == 0 and before <= _files(rd) \
        and (rd / "league.json").read_bytes() == league
    # the crash loop: a run that crashes at once under the real supervisor (its waits recorded, not slept)
    rd = out / "crash_loop"
    _scripted(rd, run_seed, 2, max_checks=1)
    _inject(rd, "crash", {})
    waits = []
    sup = supervisor.build(rd, sleep=waits.append)
    code = sup.run()
    for e in sup.events:
        if e["event"] == "start" and record_pid:
            record_pid(int(e["pid"]), "7.5a crash-loop run")
    judge("crash_loop", rd, code, supervisor.EXIT_CRASH_LOOP, True)
    ok = set(cases) == set(T["7.5"]["kinds"]) and all(c["ok"] for c in cases.values())
    return _row("7.5a", ok, {"cases": cases, "kinds": len(cases)}, {"kinds": list(T["7.5"]["kinds"]),
                                                                    "stops": list(T["7.5"]["stops"])})


# ---------------------------------------------------------------------------------------------- 7.6
def j_7_6(out_dir) -> dict:
    """The throughput rule on fed per-second rates (a 2 h norm at 800/s): a drop to 40% for 16 minutes alerts once;
    exactly 50%, a 14-minute drop, a drop before the norm exists and paused minutes do not; the alert is a file that
    `status` shows; ThroughputAlert only calls alert (it holds nothing that could pause or change the run)."""
    from vespasian.ops import alerts, status, throughput

    out = Path(out_dir)
    shutil.rmtree(out, ignore_errors=True)

    def feed(ta, t, n, minutes, rate, training=True, step=10.0):
        for _ in range(int(minutes * 60 / step)):
            t += step
            n += rate * step if training else 0
            ta.sample(t, n, training=training)
        return t, n

    def case(plan, write_to=None):
        got = []

        def alert(kind, msg, **d):
            got.append(kind)
            if write_to is not None:
                alerts.write_alert(write_to, kind, msg, **d)
        ta = throughput.ThroughputAlert(alert)
        t = n = 0.0
        for minutes, rate, training in plan:
            t, n = feed(ta, t, n, minutes, rate, training)
        return got
    res = {"drop_40pct_16min": case([(120, 800, True), (16, 320, True), (30, 320, True)], out / "alerts"),
           "exactly_half_20min": case([(120, 800, True), (20, 400, True)]),
           "drop_14min": case([(120, 800, True), (14, 320, True), (10, 800, True)]),
           "before_norm": case([(60, 800, True), (30, 100, True)]),
           "paused_minutes": case([(120, 800, True), (30, 0, False), (20, 800, True)])}
    want = {"drop_40pct_16min": ["throughput_drop"], "exactly_half_20min": [], "drop_14min": [], "before_norm": [],
            "paused_minutes": []}
    shown = "throughput_drop" in status.render({"run_dir": str(out), "alerts": alerts.read_alerts(out / "alerts")})
    ok = res == want and shown
    return _row("7.6", ok, {"alerts": res, "expected": want, "shown_by_status": shown}, dict(T["7.6"]))


# ---------------------------------------------------------------------------------------------- 7.7a
def full_log_seed(start: int, taken=frozenset()) -> int:
    """The first run seed from `start` (not in `taken`) under which the 1-in-1,000 draw keeps at least one of 7.7a's
    training games, so the retention check has a training full log to keep. The caller registers it before use."""
    from vespasian.ops import disk

    games = T["7.7"]["snapshots"] * 2 * 3
    seed = int(start)
    while seed in taken or not any(disk.keep_full_log(seed, g) for g in range(games)):
        seed += 1
    return seed


def j_7_7a(out_dir, run_seed: int) -> dict:
    """The real loop (scripted trainer and player): 50 snapshots (checks), 10 promotions; files A13 does not keep
    are planted; prune; the folder equals the list A13 keeps, computed here from the run's records (and
    disk.expected_files agrees)."""
    from vespasian.ops import disk

    out = Path(out_dir)
    shutil.rmtree(out, ignore_errors=True)
    n_checks, promote = T["7.7"]["snapshots"], T["7.7"]["promotions"]
    every = n_checks // (promote + 1)            # promotions spread out, never 12 failures in a row
    prom = tuple(every * (i + 1) for i in range(promote))
    games = n_checks * 2 * 3
    seed = int(run_seed)
    if not any(disk.keep_full_log(seed, g) for g in range(games)):
        raise ValueError(f"run seed {seed} draws no training full log in {games} games: choose it with "
                         "full_log_seed() (and register it) first")
    rd = out / "run"
    _scripted(rd, seed, 2, max_checks=n_checks, gate_script={str(c): 0.6 for c in prom}, gate_pairs=11)
    code = _go(rd)
    league = json.loads((rd / "league.json").read_text())
    best = league["best"]
    unselected = next(g for g in range(games) if not disk.keep_full_log(seed, g))
    planted = ["checks/check-0003.pt", f"versions/V{best - 1}.pt.optim.pt", "gamelogs/gate/check-0001/game-0020.log",
               f"gamelogs/train/game-{unselected:09d}.log", "workers/empty.log"]
    for p in planted:
        (rd / p).parent.mkdir(parents=True, exist_ok=True)
        (rd / p).write_bytes(b"" if p.endswith("empty.log") else b"x")
    pr = disk.prune(rd)
    have = _files(rd)
    nv = len(league["records"])
    keep = {f"versions/V{v}.pt" for v in range(nv)} | {f"versions/V{best}.pt.optim.pt"}
    gate_logs = {f"gamelogs/gate/check-{c:04d}/game-{i:04d}.log" for c in range(1, n_checks + 1)
                 for i in range(T["7.7"]["gate_full_logs"])}
    train_logs = {f"gamelogs/train/game-{g:09d}.log" for g in range(games) if disk.keep_full_log(seed, g)}
    rolling = {f for f in have if f.startswith("rolling/")}
    results = {f for f in have if f.startswith(("metrics/", "reports/", "alerts/"))}
    top = {"league.json", "games.jsonl", "ratings.json", "run-config.json", "run-history.json", "heartbeat.json",
           "roles.json", "start-record.json", "pids.jsonl", "disk-samples.jsonl", "run.log"}
    expect = keep | gate_logs | train_logs | rolling | results | {f for f in top if (rd / f).exists()}
    extra, missing = sorted(have - expect), sorted(expect - have)
    rolling_pt = len([f for f in rolling if f.endswith(".pt")])
    ok = (code == 0 and len(league["checks"]) == n_checks and nv == promote + 1 and sorted(pr["deleted"]) ==
          sorted(planted) and not extra and not missing and rolling_pt == T["7.7"]["keep_rolling"]
          and disk.expected_files(rd) == expect and bool(train_logs))
    return _row("7.7a", ok, {"exit": code, "checks": len(league["checks"]), "versions": nv, "best": best,
                             "deleted": pr["deleted"], "kept_files": len(have), "extra": extra[:20],
                             "missing": missing[:20], "rolling_checkpoints": rolling_pt,
                             "gate_full_logs": len(gate_logs), "train_full_logs": len(train_logs),
                             "run_seed": seed}, dict(T["7.7"]))


# ---------------------------------------------------------------------------------------------- 7.7b, 7.7c
def j_7_7bc(out_dir, run_seed: int) -> list:
    """An injected measurement at or over the cap (7.7b) or under the free-disk floor (7.7c): a checkpoint, one
    alert, exit 3, nothing deleted; a restart while over the limit is refused; with the limit cleared the run
    resumes with every 7.2 field equal to the checkpoint's (7.2a's comparison) and finishes."""
    from vespasian.ops import resume, run

    out = Path(out_dir)
    shutil.rmtree(out, ignore_errors=True)
    rows = []
    for cid, kind, inj in (("7.7b", "disk_cap", {"project_bytes": T["7.7"]["cap_bytes"]}),
                           ("7.7c", "low_disk", {"free_bytes": T["7.7"]["min_free_bytes"] - 1})):
        rd = out / kind
        _scripted(rd, run_seed, 3, max_checks=8, witness=True, gate_script={"2": 0.6, "5": 0.6})
        _inject(rd, "disk", dict(inj, after_updates=10))
        code = _go(rd)
        mine = [a for a in _alerts(rd) if a["kind"] == kind]
        before = _files(rd)
        league = json.loads((rd / "league.json").read_text())
        paused = any(e["event"] == "pause" and e["reason"] == kind for e in league["events"])
        refused = _go(rd)
        new = _files(rd) - before                 # nothing but the refused resume's own alert (added 2026-12-22)
        same_files = before <= _files(rd) and len(new) == 1 and min(new).startswith("alerts/alert-resume_refused-")
        (rd / "inject" / "disk.json").unlink()
        r = run.Run(rd)
        seq = r.league.resumed_from["seq"]
        witness = json.loads((rd / "rolling" / f"witness-{seq:08d}.json").read_text())
        diffs = resume.compare(witness, resume.fields_of(r.league))
        code2 = r.go()
        after = json.loads((rd / "league.json").read_text())
        vs = [x["version"] for x in after["records"]]
        kept = {f for f in before if f.startswith(("versions/", "alerts/", "metrics/"))} <= _files(rd)
        ok = (code == 3 and len(mine) == 1 and mine[0]["stop"] and paused and refused == 3 and same_files
              and not diffs and code2 == 0 and len(after["checks"]) == 8 and vs == list(range(len(vs))) and kept)
        rows.append(_row(cid, ok, {"exit": code, "alerts": len(mine), "paused_at_check": league["state"]["checks"],
                                   "restart_while_over": refused, "files_unchanged_by_refused_restart": same_files,
                                   "resumed_from_seq": seq, "field_differences": diffs, "exit_after_clear": code2,
                                   "checks_after": len(after["checks"]), "versions": vs, "nothing_deleted": kept},
                         {"cap_bytes": T["7.7"]["cap_bytes"], "min_free_bytes": T["7.7"]["min_free_bytes"]}))
    return rows


# ---------------------------------------------------------------------------------------------- real-engine runs
def engine_config(run_seed: int, *, formal: bool, k_updates: int, checkpoint_every_s: float | None = None) -> dict:
    """A run configuration on the real engine with the trainer the run command builds (Phase 5's training system,
    league/trainer5.py, since integration step 2), stamped with the live calculator and encoder builds.
      formal: the real configuration (runcfg.template, "dev": false): the standard model, the full team pool, the
              plan's 500 pairs per gate check, yardstick and rating measurement, Phase 5's formal trainer profile
              (this Mac's GPU, no lockstep); K from 5.11;
      development: the tiny model on the CPU with the learner in lockstep (run.DEV_TRAINER), team pool top25, 1 game
              in flight, a PPO batch of 128, 2 pairs per gate check and 1 per yardstick and rating measurement, disk
              measured on the run folder ("dev": true, a dev_run block).
    How long a run goes, and the witness files 7.2 compares, are verify's command-line limits (--max-checks,
    --max-seconds, --witness), never part of the configuration."""
    from vespasian.ops import run, runcfg

    every = T["7.2"]["checkpoint_every_s"] if checkpoint_every_s is None else checkpoint_every_s
    builds = runcfg.live_builds(ROOT)
    if formal:
        return runcfg.template(run_seed=int(run_seed), k_updates=int(k_updates), checkpoint_every_s=every, **builds)
    cfg = run.dev_config(run_seed, k_updates=k_updates, gate_pairs=2, eval_pairs=1, rating_pairs=1,
                         round_robin_pairs=0, checkpoint_every_s=every, pool="top25", model="tiny", top_choice=False,
                         max_in_flight=1, batch=128, disk_root="run_dir")
    cfg.update(builds)
    return cfg


def rate_missing(d: dict, updates: int) -> list:
    """7.8b: once updates have happened, `status` must show a real learning rate and KL, not just the label."""
    if not updates:
        return []
    lr = d.get("learning_rate") or {}

    def finite(x):
        return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)
    return [f"learning_rate.{k}: {lr.get(k)!r} after {updates} updates" for k in ("lr", "kl") if not finite(lr.get(k))]


def _run_cmd(rd: Path, *, max_checks=None, max_seconds=None, witness=False, save_before_gate=None) -> list:
    argv = [PY, "-m", "vespasian.ops.run", str(rd)]
    if save_before_gate is not None:
        argv += ["--save-before-gate", str(save_before_gate)]
    if max_checks is not None:
        argv += ["--max-checks", str(int(max_checks))]
    if max_seconds is not None:
        argv += ["--max-seconds", str(float(max_seconds))]
    if witness:
        argv.append("--witness")
    return argv


def _wait_heartbeat(rd: Path, pred, proc, timeout_s: float):
    from vespasian.ops import procs

    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        hb = procs.read_heartbeat(rd / "heartbeat.json") or {}
        if pred(hb):
            return hb
        if proc is not None and proc.poll() is not None:
            raise RuntimeError(f"the run exited ({proc.returncode}) before the condition was met")
        time.sleep(0.2)
    raise TimeoutError(f"no heartbeat met the condition within {timeout_s} s")


def stop_checks_7_2(updates: int, k: int) -> int:
    """The checks 7.2's engine run ends after: the checks it reaches by the kill (updates // K) and one more gate cycle
    after the resume, so the gate fires and acts once during training after the kill (user decision 2026-12-20,
    "One cycle": before, + 2)."""
    return int(updates) // int(k) + 1


def j_7_2_engine(out_dir, run_seed: int, *, formal: bool, updates: int, every_s: float, k: int, record_pid=None,
                 progress=None, save_before_gate=None) -> dict:
    """7.2 on the trainer the run builds (Phase 5's): the run command as a child process, killed with
    SIGKILL (its own process group) at or after `updates` updates, then resumed in this process: every 7.2 field
    equal to the witness of the checkpoint resumed from; work lost (wall time from that checkpoint's write to the
    kill, an upper bound of the run time lost) against the interval; then one further gate cycle (stop_checks_7_2), versions without gaps
    and the update-keyed metrics without a gap.
    save_before_gate (a folder): the run, in whichever of its two sessions reaches it, copies its folder there right
    after the first gate check's begin checkpoint (ops/saved.py); the result's "saved_copy" is that copy's identity
    (7.3d's trials and 7.8a start from it). It changes nothing the run does."""
    from vespasian.ops import monitor, resume, run, saved

    out = Path(out_dir)
    shutil.rmtree(out, ignore_errors=True)
    rd = out / "run"
    cfg = engine_config(run_seed, formal=formal, k_updates=k, checkpoint_every_s=every_s)
    _write_cfg(rd, cfg)
    stop_at = stop_checks_7_2(updates, k)               # one further gate cycle after the resume
    p = subprocess.Popen(_run_cmd(rd, max_checks=stop_at, witness=True, save_before_gate=save_before_gate), cwd=ROOT,
                         start_new_session=True, stdout=subprocess.DEVNULL,
                         stderr=open(out / "child.stderr.log", "w"))
    if record_pid:
        record_pid(p.pid, "7.2 run (killed)")
    try:
        hb = _wait_heartbeat(rd, lambda h: h.get("pid") == p.pid and int(h.get("updates") or 0) >= updates, p,
                             3600 if formal else 900)
        kill_t = time.time()
        os.killpg(p.pid, signal.SIGKILL)               # the run this job started, and its own Node workers
    finally:
        if p.poll() is None:
            os.killpg(p.pid, signal.SIGKILL)
        p.wait()
    _record_run_pids(rd, record_pid)
    if progress:
        progress(f"7.2 engine: killed at {hb.get('updates')} updates; resuming")
    r = run.Run(rd, limits={"max_checks": stop_at, "witness": True, "save_before_gate": save_before_gate})
    meta = r.league.resumed_from
    witness = json.loads((rd / "rolling" / f"witness-{meta['seq']:08d}.json").read_text())
    diffs = resume.compare(witness, resume.fields_of(r.league))
    shuffle = resume.shuffle_report(r.league)
    lost_s = kill_t - float(meta["time"])
    resumed_updates = int((r.league.trainer_state or {}).get("updates", 0))
    rate = resume.rate_report(cfg["ppo"]["lr"], (r.league.trainer_state or {}).get("lr"))
    code = r.go()
    _record_run_pids(rd, record_pid)
    league = json.loads((rd / "league.json").read_text())
    vs = [x["version"] for x in league["records"]]
    files = sorted(int(f.stem[1:]) for f in (rd / "versions").glob("V*.pt") if not f.name.endswith(".optim.pt"))
    steps = [x["step"] for x in monitor.read_series(rd, "losses")]
    return {"killed_at_updates": hb.get("updates"), "resumed_from_seq": meta["seq"],
            "resumed_at_updates": resumed_updates, "learning_rate": rate, "shuffle_generator": shuffle,
            "field_differences": diffs, "fields": len(T["7.2"]["fields"]),
            "work_lost_wall_s": round(lost_s, 2), "interval_s": every_s, "exit_after_resume": code,
            "versions": vs, "version_files": files, "version_gaps_or_duplicates": vs != list(range(len(vs)))
            or files != vs, "loss_steps": [steps[0], steps[-1]] if steps else None,
            "loss_step_gaps": monitor.gaps(monitor.read_series(rd, "losses"), kind="step"),
            "trainer": r.kind,
            "saved_copy": (dict(saved.identity(save_before_gate), path=str(save_before_gate))
                           if save_before_gate is not None and Path(save_before_gate).exists() else None)}


def j_7_3(out_dir, run_seed: int, *, formal: bool, trials: int, k: int, record_pid=None, progress=None,
          saved=None) -> list:
    """The kill matrix on the real run under the real supervisor: `trials` trials per role (python -m
    vespasian.ops.supervisor RUN_DIR, this job's own child). The node worker, inference and trainer trials each start
    a fresh run folder. Each gate-runner trial (7.3d) starts from its own copy of `saved`, a run folder saved just
    before its first gate check (ops/saved.py copy_to; user decision 2026-12-20): the gate check starts at once,
    instead of after K updates of training. Each trial draws its own trial seed; its result names the saved copy
    (path and sha256) it started from. 7.3d adds the gate integrity of the gate-runner trials' folders and the
    replay of the interrupted check with the next attempt number."""
    import random

    from vespasian.ops import killmatrix
    from vespasian.ops import saved as saved_mod

    out = Path(out_dir)
    shutil.rmtree(out, ignore_errors=True)
    rng = random.Random(run_seed)
    trials_out = []
    integrity = []
    for role in killmatrix.ROLES:
        for i in range(trials):
            rd = out / f"{role}-{i}"
            started_from = None
            if role == "gate_runner" and saved is not None:
                started_from = saved_mod.copy_to(saved, rd)
            else:
                _write_cfg(rd, engine_config(rng.randrange(2**31), formal=formal, k_updates=k))

            def start(rd=rd):
                p = subprocess.Popen([PY, "-m", "vespasian.ops.supervisor", str(rd)], cwd=ROOT,
                                     stdout=subprocess.DEVNULL, stderr=open(rd / "supervisor.stderr.log", "w"))
                if record_pid:
                    record_pid(p.pid, f"7.3 supervisor {role} {i}")
                return p

            def settle(run_dir):
                # the interrupted check has been played again and committed
                try:
                    lg = json.loads((Path(run_dir) / "league.json").read_text())
                except (OSError, ValueError):
                    return False
                return any(int(c.get("attempt", 1)) >= 2 for c in lg.get("checks", []))
            trial_seed = rng.randrange(2**31)
            t = killmatrix.run_trial(role, rd, start, seed=trial_seed, timeout_s=1800 if formal else 900,
                                     settle=settle if role == "gate_runner" else None)
            t = dict(t, trial_seed=trial_seed, started_from=started_from)
            _record_run_pids(rd, record_pid)
            trials_out.append(t)
            if role == "gate_runner":
                gi = killmatrix.gate_integrity(rd)
                lg = json.loads((rd / "league.json").read_text())
                replayed = [c for c in lg.get("checks", []) if int(c.get("attempt", 1)) >= 2]
                games = [json.loads(x) for x in (rd / "games.jsonl").read_text().splitlines() if x.strip()] \
                    if (rd / "games.jsonl").exists() else []
                interrupted = [g for g in games if g.get("purpose") == "gate" and replayed
                               and g["check"] == replayed[0]["check"] and g["session"] == t.get("session_before")]
                first_game = sorted({g["game"] for g in games if replayed and g.get("purpose") == "gate"
                                     and g["check"] == replayed[0]["check"] and g["session"] == replayed[0]["session"]
                                     and g["attempt"] == replayed[0]["attempt"]})[:1]
                integrity.append({"trial": i, **gi, "replayed_checks": [(c["check"], c["attempt"]) for c in replayed],
                                  "interrupted_attempt_lines": len(interrupted), "replay_starts_at_game": first_game})
            if progress:
                progress(f"7.3 {role} trial {i + 1}/{trials}: recovery {t.get('recovery_s')} s, ok {t.get('ok')}"
                         + (f" ({t.get('error')})" if t.get("error") else ""))
    j = killmatrix.judge(trials_out, per_role=trials)
    rows = []
    for cid, role in (("7.3a", "node_worker"), ("7.3b", "inference"), ("7.3c", "trainer"), ("7.3d", "gate_runner")):
        mine = [{k: t.get(k) for k in ("ok", "recovery_s", "killed_pid", "session_before", "session_after",
                                       "leftover_pids", "error", "trial_seed", "started_from")}
                for t in trials_out if t["role"] == role]
        ok = j["roles"][role]["ok"]
        m = {"trials": mine, "max_recovery_s": j["roles"][role]["max_recovery_s"], "per_role": trials}
        if role == "gate_runner":
            ok = ok and len(integrity) == trials and all(g["ok"] and g["replayed_checks"]
                                                         and g["replay_starts_at_game"] == [0] for g in integrity)
            m["gate_integrity"] = integrity
        rows.append(_row(cid, ok, m, dict(T["7.3"])))
    return rows


def j_7_8(out_dir, run_seed: int, *, formal: bool, run_s: float, k: int, record_pid=None, progress=None,
          saved=None) -> list:
    """The monitoring run: the run command on the real engine for run_s seconds (the plan's 15 minutes formally;
    about 5 in development), then 7.8a (every series has data, no gaps; judge_7_8), 7.8b (the one-screen status on
    that folder), 7.8c (the start record from the live bridge equals the configuration) and 7.7d (the disk growth
    from the run's samples, information).
    saved: a run folder saved just before its first gate check (ops/saved.py; user decision 2026-12-20). The run
    starts from a copy of it, so its first gate check starts at once (a fresh run trains K updates first, which the
    15 minutes never reach); run_s is then counted from the copy's run time (the limit is run time), the time series
    are judged from the run's start (judge_7_8 since_t), and 7.8a's result names the copy (path and sha256)."""
    from vespasian.ops import disk, monitor, runcfg, status
    from vespasian.ops import saved as saved_mod

    out = Path(out_dir)
    shutil.rmtree(out, ignore_errors=True)
    rd = out / "run"
    started_from, since_t, max_seconds = None, None, run_s
    if saved is not None:
        out.mkdir(parents=True, exist_ok=True)
        started_from = saved_mod.copy_to(saved, rd)
        cfg = runcfg.load(rd / "run-config.json")
        max_seconds = float(started_from["saved"]["run_time_s"]) + run_s
        since_t = time.time()
    else:
        cfg = engine_config(run_seed, formal=formal, k_updates=k)
        _write_cfg(rd, cfg)
    t0 = time.monotonic()
    p = subprocess.Popen(_run_cmd(rd, max_seconds=max_seconds), cwd=ROOT, start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=open(out / "run.stderr.log", "w"))
    if record_pid:
        record_pid(p.pid, "7.8a run")
    try:
        while p.poll() is None:
            if time.monotonic() - t0 > run_s + (3600 if formal else 900):
                os.killpg(p.pid, signal.SIGKILL)
                raise TimeoutError("the monitoring run did not end")
            time.sleep(1)
    finally:
        if p.poll() is None:
            os.killpg(p.pid, signal.SIGKILL)
        p.wait()
    took = time.monotonic() - t0
    _record_run_pids(rd, record_pid)
    j = monitor.judge_7_8(rd, min(run_s, took), sample_every_s=T["7.8"]["sample_every_s"], since_t=since_t)
    long_enough = took >= run_s * (1.0 if formal else 0.8)
    rows = [_row("7.8a", j["ok"] and p.returncode == 0 and long_enough,
                 {"exit": p.returncode, "seconds": round(took, 1), "run_s": run_s, "started_from": started_from, **j},
                 dict(T["7.8"]))]
    d = status.status(rd)
    text = status.render(d)
    lines = text.splitlines()
    labels = {"version": "Best version", "rating": "rating:", "last_gate": "Last gate", "plateau_count": "Plateau",
              "learning_rate": "Learning rate", "rollbacks": "rollbacks", "throughput": "Throughput",
              "weekly_report": "Weekly report", "alerts": "Alerts"}
    updates = max([int((d.get("heartbeat") or {}).get("updates") or 0),
                   *[int(x["step"]) for x in monitor.read_series(rd, "losses")]])
    missing = [i for i in T["7.8"]["status_items"] if labels[i] not in text] + rate_missing(d, updates)
    cli = subprocess.run([PY, "-m", "vespasian.ops.status", str(rd)], cwd=ROOT, capture_output=True, text=True,
                         timeout=120)
    ok_b = (not missing and len(lines) <= T["7.8"]["status_max_lines"] and
            max(len(x) for x in lines) <= T["7.8"]["status_max_width"] and "caching: off" in text
            and cli.returncode == 0 and cli.stdout.strip() != "")
    rows.append(_row("7.8b", ok_b, {"lines": len(lines), "widest": max(len(x) for x in lines), "missing": missing,
                                    "screen": lines, "command_exit": cli.returncode}, dict(T["7.8"])))
    try:
        rec = json.loads((rd / "start-record.json").read_text())
    except (OSError, ValueError):
        rec = None
    ok_c = bool(rec) and rec["equal"] and "live bridge" in str(rec["actual"].get("source", ""))
    rows.append(_row("7.8c", ok_c, {"start_record": rec}, {"keys": list(T["7.0a"]["frozen_keys"])}))
    samples = []
    p_ds = rd / "disk-samples.jsonl"
    if p_ds.exists():
        for line in p_ds.read_text().splitlines():
            d2 = json.loads(line)
            if d2.get("run_time_s") is not None:
                samples.append((float(d2["run_time_s"]), int(d2["project_bytes"])))
    try:
        g = disk.growth(samples)
    except ValueError as e:
        g = {"error": str(e), "samples": len(samples)}
    from_copy = None if started_from is None else \
        sum(1 for t, _ in samples if t <= float(started_from["saved"]["run_time_s"]))
    rows.append(_row("7.7d", "bytes_per_hour" in g, {"growth": g, "measured_on": "the run folder" if cfg["dev"] else "the project folder",
                                                     "samples": samples, "samples_from_saved_copy": from_copy},
                     {"measure_every_s": T["7.7"]["measure_every_s"]}))
    return rows
