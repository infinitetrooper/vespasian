"""The kill matrix (check 7.3): kill -9 each process role in turn and measure the recovery; and the check that an
interrupted gate check restarts from zero with no game counted twice.

One trial (run_trial):
  1. the caller's start() launches the supervisor (the harness's own child) on a run folder;
  2. wait until the run is working (gate_runner: a heartbeat in phase "gate" with at least one game done; other
     roles: a heartbeat in phase "train" whose update count advanced between two beats);
  3. pick the target from roles.json (a Node worker: one picked with random.Random(seed)); it must be a live
     descendant of the supervisor this harness started, or the trial is refused without sending anything;
  4. SIGKILL it through procs.kill_descendant (the only kill in this module) and start the clock;
  5. recovered: for a Node worker, roles.json lists a new worker and progress (updates + gate games done) moved
     past its value at the kill; for the other roles, a heartbeat from a new session (the supervisor restarted the
     run) whose progress moved past that session's first heartbeat seen;
  6. optionally wait for settle(run_dir); then stop the supervisor (SIGTERM to the harness's own child: it stops its
     run's process group) and list every pid named in roles.json during the trial that is still alive.

judge() applies the pass mark (5 trials per role, every one recovered within 60 s, no leftover process) and
gate_integrity() reads league.json and games.jsonl: per committed check, the gate games of its (check, session,
attempt) are game indices 0..n-1 exactly once per opponent; other attempts are never counted; eval_games["gate"]
equals the committed total.
"""
from __future__ import annotations

import json
import os
import random
import signal
import subprocess
import time
from collections import Counter
from pathlib import Path

from vespasian.league import names
from vespasian.ops import procs
from vespasian.verify.thresholds7 import THRESHOLDS

ROLES = tuple(THRESHOLDS["7.3"]["roles"])
PER_ROLE = THRESHOLDS["7.3"]["trials"]
MAX_RECOVERY_S = THRESHOLDS["7.3"]["max_recovery_s"]
POLL_S = 0.05
STOP_GRACE_S = 90.0
LEFTOVER_WAIT_S = 10.0


def _read(path):
    try:
        return json.loads(Path(path).read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return None


def _progress(hb) -> int:
    return int(hb.get("updates", 0) or 0) + int(hb.get("eval_done", 0) or 0)


def _roles(run_dir) -> dict:
    d = _read(Path(run_dir) / "roles.json") or {}
    return {r: [int(p) for p in d.get(r, [])] for r in ROLES}


class _Trial:
    def __init__(self, role, run_dir, sup, seed, deadline):
        self.role, self.run_dir, self.sup, self.deadline = role, Path(run_dir), sup, deadline
        self.rng = random.Random(seed)
        self.seen: set = set()

    def note_roles(self) -> dict:
        r = _roles(self.run_dir)
        for pids in r.values():
            self.seen.update(pids)
        return r

    def hb(self):
        return _read(self.run_dir / "heartbeat.json")

    def expired(self) -> bool:
        return time.monotonic() > self.deadline

    def sup_dead(self) -> bool:
        return self.sup.poll() is not None


def run_trial(role, run_dir, start, *, seed, timeout_s=300, settle=None) -> dict:
    if role not in ROLES:
        raise ValueError(f"unknown role {role!r} (one of {ROLES})")
    run_dir = Path(run_dir)
    res = {"role": role, "killed_pid": None, "recovery_s": None, "ok": False, "session_before": None,
           "session_after": None, "leftover_pids": [], "error": None}
    sup = start()
    tr = _Trial(role, run_dir, sup, seed, time.monotonic() + float(timeout_s))
    try:
        # 1. the run is working
        first = None
        while True:
            if tr.expired() or tr.sup_dead():
                res["error"] = "the run never started working" + (" (supervisor exited)" if tr.sup_dead() else "")
                return res
            roles = tr.note_roles()
            hb = tr.hb()
            if hb and roles.get(role):
                if role == "gate_runner":
                    if hb.get("phase") == "gate" and int(hb.get("eval_done", 0) or 0) >= 1:
                        break
                elif hb.get("phase") == "train":
                    if first is None or first.get("session") != hb.get("session"):
                        first = hb
                    elif int(hb.get("updates", 0)) > int(first.get("updates", 0)):
                        break
            time.sleep(POLL_S)
        # 2. the target
        roles = tr.note_roles()
        cands = sorted(roles[role])
        target = tr.rng.choice(cands) if role == "node_worker" else cands[0]
        res["killed_pid"] = target
        if not procs.is_descendant(target, sup.pid):
            res["error"] = f"pid {target} ({role}) is not a live descendant of the supervisor {sup.pid}; refused"
            return res
        hb = tr.hb() or {}
        res["session_before"] = hb.get("session")
        before_workers = set(roles["node_worker"])
        progress_at_kill = _progress(hb)
        # 3. the kill
        try:
            procs.kill_descendant(target, sup.pid, signal.SIGKILL)
        except procs.NotOurs as e:
            res["error"] = str(e)
            return res
        t_kill = time.monotonic()
        # 4. recovery
        new_first = None
        recovered = False
        while not tr.expired():
            roles = tr.note_roles()
            hb = tr.hb()
            if hb:
                if role == "node_worker":
                    new = set(roles["node_worker"]) - before_workers - {target}
                    if (new and hb.get("session") == res["session_before"]
                            and _progress(hb) > progress_at_kill):
                        recovered = True
                elif hb.get("session") != res["session_before"] and hb.get("phase") in ("train", "gate"):
                    if new_first is None or new_first.get("session") != hb.get("session"):
                        new_first = hb
                    elif _progress(hb) > _progress(new_first):
                        recovered = True
                if recovered:
                    res["recovery_s"] = time.monotonic() - t_kill
                    res["session_after"] = hb.get("session")
                    break
            if tr.sup_dead():
                break
            time.sleep(POLL_S)
        if not recovered:
            res["error"] = ("the supervisor exited before the run recovered" if tr.sup_dead()
                            else f"no recovery within {timeout_s} s")
            return res
        # 5. settle
        if settle is not None:
            while not settle(run_dir):
                tr.note_roles()
                if tr.expired() or tr.sup_dead():
                    res["error"] = "settle condition not reached" + (" (supervisor exited)" if tr.sup_dead() else "")
                    return res
                time.sleep(POLL_S)
        res["ok"] = True
        return res
    finally:
        _stop_supervisor(tr)
        res["leftover_pids"] = _leftovers(tr)
        if res["leftover_pids"]:
            res["ok"] = False
            res["error"] = (res["error"] or "") + f" leftover processes {res['leftover_pids']}"


def _stop_supervisor(tr: _Trial) -> None:
    """SIGTERM to the supervisor (the harness's own child), which stops its run's process group. If it does not exit
    in time, the run's own group (a descendant of the supervisor, checked) and then the supervisor are killed."""
    sup = tr.sup
    tr.note_roles()
    if sup.poll() is None:
        try:
            sup.send_signal(signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            sup.wait(timeout=STOP_GRACE_S)
        except subprocess.TimeoutExpired:
            hb = tr.hb() or {}
            run_pid = hb.get("pid")
            if run_pid and procs.is_descendant(run_pid, sup.pid):
                try:
                    os.killpg(int(run_pid), signal.SIGKILL)     # the run's own group (started by our supervisor)
                except (ProcessLookupError, PermissionError):
                    pass
            sup.kill()
            sup.wait()
    else:
        sup.wait()


def _leftovers(tr: _Trial) -> list:
    deadline = time.monotonic() + LEFTOVER_WAIT_S
    left = sorted(p for p in tr.seen if procs.alive(p))
    while left and time.monotonic() < deadline:
        time.sleep(0.1)
        left = sorted(p for p in left if procs.alive(p))
    return left


def judge(trials, per_role=PER_ROLE, max_recovery_s=MAX_RECOVERY_S) -> dict:
    roles = {}
    missing = []
    for role in ROLES:
        mine = [t for t in trials if t.get("role") == role]
        rec = [t.get("recovery_s") for t in mine]
        good = [t for t in mine if t.get("ok") and t.get("recovery_s") is not None
                and float(t["recovery_s"]) <= max_recovery_s]
        if len(mine) < per_role:
            missing.append(role)
        roles[role] = {"trials": len(mine), "ok": len(mine) >= per_role and len(good) == len(mine),
                       "max_recovery_s": max((r for r in rec if r is not None), default=None)}
    return {"ok": not missing and all(r["ok"] for r in roles.values()), "roles": roles, "missing": missing}


def gate_integrity(run_dir) -> dict:
    run_dir = Path(run_dir)
    league = _read(run_dir / "league.json") or {}
    lines = []
    gp = run_dir / "games.jsonl"
    if gp.exists():
        for raw in gp.read_text().splitlines():
            raw = raw.strip()
            if raw:
                x = json.loads(raw)
                if x.get("purpose") == "gate":
                    lines.append(x)
    called = names.of_run(run_dir)
    by_key: dict = {}
    for x in lines:
        by_key.setdefault((x.get("check"), x.get("session"), x.get("attempt")), []).append(x)
    double = 0
    mismatched = []
    total = 0
    checks = league.get("checks", [])
    for c in checks:
        key = (c.get("check"), c.get("session"), c.get("attempt"))
        mine = by_key.get(key, [])
        opponents = []
        if c.get("vs_best"):
            opponents.append(c["vs_best"])
        opponents += list(c.get("vs_older") or [])
        bad = False
        labels = set()
        for o in opponents:
            n = int(o["games"])
            total += n
            lab = called.name(names.number(o["opponent"]))
            labels.add(lab)
            counts = Counter(int(x["game"]) for x in mine if str(x.get("b")) == lab)
            double += sum(k - 1 for k in counts.values() if k > 1)
            if set(counts) != set(range(n)):
                bad = True
        if any(str(x.get("b")) not in labels for x in mine):
            bad = True                                      # a game against an opponent the record does not name
        if bad:
            mismatched.append(c.get("check"))
    eval_ok = int((league.get("eval_games") or {}).get("gate", 0)) == total
    return {"ok": double == 0 and not mismatched and eval_ok, "checks": len(checks), "double_counted": double,
            "mismatched": mismatched, "eval_games_ok": eval_ok}
