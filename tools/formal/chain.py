"""The formal chain: every formal check still owed, back to back, overnight included (user decision 2026-12-21, "do all
of these, 1 - 5 and make this as fast as possible"; docs/decisions.md "Path to launch: cuts to the formal schedule").

    uv run --offline python tools/formal/chain.py [--from STEP] [--provisional-k N] [--phase8-league-from-soak]
                                                  [--skip-phase3-reruns] [--standalone-5-10] [--confirm-step STEP]
                                                  [--dry-run]

Run it from the checkout whose code is under test (after wip/formal-chain is merged into wip/phase-8: the p8
worktree). Every verify command writes under THIS checkout's runs/ (verify's ROOT is the checkout its code is in); the
chain's own log, provisional K record and the hour-1 checkpoint copy go to the main checkout's
runs/formal-2026-12-21/ (--log-dir). One line per step start and end, with PASS / FAIL / ERROR / STOP / SKIP:
    tail -F runs/formal-2026-12-21/chain.log | grep -E 'PASS|FAIL|ERROR|STOP'

Order (each step starts the moment the one before it passes; "||" runs beside):
  5.5 (phase-5-attempt 1, <= 12 h, ends early on passing)  ||  lane B, one after another: the Phase 3 checks the leak
      fix touched (decisions row "Phase 8 check 8.4c ... fixed later, before training", 2026-12-18), phase-5 without
      5.3/5.4, phase-4 without 4.16, phase-6 without 6.9 (needs K only to start: the provisional record)
  (5.4, the 10-minute closed-sheet run, is not chained: run by hand beside 5.5, `verify phase-5 --only 5.4`; user
   decision 2026-12-21 "move 5.4". finalize refuses until runs/phase-5/verify.json shows it passed.)
  5.10-standalone (only with --standalone-5-10): phase-5-fullpool 1, 1 hour, K recorded by verify
  prepare-config  the final configuration with K = the provisional K, the PPO set that passed 5.5, the live builds;
                  only the run seed left unconfirmed (verify phase-9's refusal rule)
  soak            verify phase-9 (8 h + extension); 5.10/5.11 folded into its first training hour (cut 5): at
                  training_s >= 3600 the first-hour K is measured (kfix.k_from_log, clock_start 0, window_end 3600) and
                  the first rolling checkpoint written after that is copied; a K different from the provisional one
                  stops the soak and the chain
  5.3-from-soak   verify phase-5 --only 5.3a,5.3b,5.3c --soak runs/phase-9/soak: 5.3 judged from the soak's hour 2
                  (decisions/s of training time >= 214, memory, the run's settings; user decision 2026-12-21, "judge
                  5.3 from the soak"); a failure stops the chain, a 5.3a just under 214 goes back to the user
  5.10-score      1,000 games (500 pairs) vs random, trimmed, of the hour-1 copy (after the soak: no load on it)
  record-K        kfix.record_k into runs/phase-5/k.json (the soak's first-hour log)
  phase-7, 9.5-rejudge, phase-8 (only with --phase8-league-from-soak: see the report)
  timing block, alone, each from a cool start: 3.7 (+3.18), 4.16, 6.9, 8.7a, 8.7b
  finalize        launch --finalize --k K --ppo-confirmed (fresh run seed, live builds, hash), launch --dry-run
Resuming past the lane (--from 5.10-standalone or later) never runs the lane again: the chain refuses to start while
a lane command is still running, or while a lane step's last END in chain.log is not a PASS of the code being resumed.
Every END line names the commit the step started on (code_commit=); a PASS from a commit whose files under vespasian/,
engine/, calc/, encoder/ or config/ differ from the checkout's now is refused (tests and docs may differ, and so may what
the chain itself writes into config/final-run-config.json): run that step again. Such a step, or one the log can't vouch
for (no PASS, a line without a commit, code that was uncommitted or changed while it ran), is accepted only when the user
confirmed it by name: --confirm-step lane-B:phase-4 (once per step; it replaces --lane-confirmed; user decision
2026-12-22). Every exception used is written to chain.log with its reason and every file that differs.
The Phase 3 re-run step is exempt: it is replaced by the separate Illusion check (branch wip/illusion-check), which
the user confirms before the resume.
Then STOP. Manual (never chained): archiving runs/ and emptying it, 9.10 (verify phase-9 --clean-start), the exit
checks, committing the final configuration, the reports, the independent review, the launch.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import math
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

CHECKOUT = Path(__file__).resolve().parents[2]
PY = sys.executable
if str(CHECKOUT) not in sys.path:
    sys.path.insert(0, str(CHECKOUT))


def _main_checkout() -> Path:
    try:
        common = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=CHECKOUT,
                                capture_output=True, text=True, timeout=20).stdout.strip()
        return Path(common).parent if common else CHECKOUT
    except (OSError, subprocess.SubprocessError):
        return CHECKOUT


MAIN = _main_checkout()
TRIAL_B2 = MAIN / "runs" / "phase-5" / "final-trials-2026-12-21" / "b2-fixed-shapes" / "metrics.jsonl"
STEADY_WINDOW = (120.0, 900.0)       # b2's own steady-state window (its summary.json "window_s")
HOUR_S = 3600.0

# ---- check ids (verify has --only and no exclude flag) -------------------------------------------------------------
P3_LEAK_RERUN = ["3.10b", "3.11a", "3.11b", "3.11c", "3.11d", "3.11e", "3.11f", "3.11g", "3.12a", "3.12b", "3.12c",
                 "3.12d", "3.15a", "3.15b", "3.15c", "3.15d", "3.16a", "3.16b", "3.16c"]
TIMED = {"3": {"3.7", "3.18"}, "4": {"4.16"}, "6": {"6.9"}, "8": {"8.7a", "8.7b"}}
# Left out of the lane's phase-5 call: 5.3a-c are judged from the soak's hour 2 (step 5.3-from-soak) and 5.4 is run by
# hand beside 5.5 (user decision 2026-12-21, "yes, judge 5.3 from the soak and move 5.4"). The same set as before the
# decision, so the lane's command line is unchanged.
NOT_IN_LANE = {"5": {"5.3a", "5.3b", "5.3c", "5.4"}}
JUDGED_IN_9 = {"6.6a", "6.8", "6.13d", "6.15e"}
LANE = ["lane-B:phase-3-reruns", "lane-B:phase-5", "lane-B:phase-4", "lane-B:phase-6"]
LANE_REPLACED = {"lane-B:phase-3-reruns": "replaced by the separate Illusion check (branch wip/illusion-check), "
                                          "confirmed by the user"}


def step_ids() -> list:
    return ["provisional-K", "5.5", *LANE,
            "5.10-standalone", "prepare-config", "soak", "5.3-from-soak", "5.10-score", "record-K", "phase-7",
            "9.5-rejudge", "phase-8", "timing:3.7", "timing:4.16", "timing:6.9", "timing:8.7a", "timing:8.7b",
            "finalize"]


def judge_5_3_args(checkout: Path) -> list:
    """5.3a-c judged from the soak's hour 2 (user decision 2026-12-21): verify phase-5 on the soak folder."""
    return ["phase-5", "--only", "5.3a,5.3b,5.3c", "--soak", str(Path(checkout) / "runs" / "phase-9" / "soak")]


def check_passed(v: dict | None, cid: str) -> bool:
    return bool(v) and ((v.get("checks") or {}).get(cid) or {}).get("status") == "pass"


def message_5_3(v: dict | None) -> str:
    """Why the 5.3-from-soak step stopped the chain, from runs/phase-5/verify.json."""
    if not v:
        return "5.3 judged from the soak's hour 2: runs/phase-5/verify.json missing or unreadable"
    ch = v.get("checks") or {}
    parts = []
    for cid in ("5.3a", "5.3b", "5.3c"):
        x = ch.get(cid) or {}
        m = x.get("measured") or {}
        st = x.get("status", "missing")
        bit = f"{cid} {st}"
        if cid == "5.3a" and m.get("decisions_per_s") is not None:
            bit += (f" ({m['decisions_per_s']:.1f} decisions/s of training time, mark 214; wall clock "
                    f"{(m.get('wall_decisions_per_s') or 0.0):.1f})")
        if st != "pass":
            bit += f": {'; '.join(m.get('why') or []) or x.get('error') or ''}"
        parts.append(bit)
    msg = "5.3 judged from the soak's hour 2 did not pass: " + ", ".join(parts)
    if (ch.get("5.3a") or {}).get("status") != "pass":
        msg += ". 5.3a under 214/s goes back to the user (a narrow miss is theirs to decide)"
    return msg


def last_ends(log_text: str) -> dict:
    """The last END word (PASS / FAIL / ERROR / SKIP / ...) of each step in chain.log."""
    out = {}
    for line in log_text.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[1] == "STEP" and parts[3] == "END":
            out[parts[2]] = parts[4]
    return out


CODE_DIRS = ("vespasian", "engine", "calc", "encoder", "config")
FINAL_CONFIG = "config/final-run-config.json"
FINAL_HASH = "config/final-run-config.hash.json"


def _git(root, *args) -> str | None:
    try:
        r = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def _is_test(path: str) -> bool:
    return bool({"test", "tests"} & set(path.split("/")[:-1]))


def _without_the_chains_own(name: str, text: str | None):
    """The final configuration (or its hash file) without what prepare-config and finalize write into it: K, the build
    hashes (other builds are other files under calc/ or encoder/), the run seed, the final and unconfirmed marks."""
    try:
        d = json.loads(text or "")
        if name == FINAL_HASH:
            return {k: v for k, v in d.items() if k not in ("config_hash", "final")}
        cfg = {k: v for k, v in d["config"].items()
               if k not in ("k_updates", "run_seed", "calculator_build_hash", "encoder_build_hash")}
        src = {k: v for k, v in (d.get("sources") or {}).items() if k != "k_updates"}
        return {**{k: v for k, v in d.items() if k not in ("final", "unconfirmed")}, "config": cfg, "sources": src}
    except (ValueError, KeyError, TypeError, AttributeError):
        return text


def code_changes(commit: str, root=None) -> list:
    """The files under CODE_DIRS that differ between `commit` and the checkout as it is now, uncommitted and untracked
    ones included; tests, and what the chain itself writes into the final configuration, left out. Never empty when git
    cannot compare."""
    root = Path(root or CHECKOUT)
    diff = _git(root, "diff", "--name-only", "--no-renames", str(commit), "--", *CODE_DIRS)
    new = _git(root, "ls-files", "--others", "--exclude-standard", "--", *CODE_DIRS)
    if diff is None or new is None:
        return [f"(git cannot compare with commit {commit})"]
    out = []
    for f in sorted(set(diff.splitlines()) | set(new.splitlines())):
        if _is_test(f) or (root / f).is_symlink():           # a symlinked build folder (calc/target) is no source
            continue
        if f in (FINAL_CONFIG, FINAL_HASH) and (root / f).exists() and \
                _without_the_chains_own(f, _git(root, "show", f"{commit}:{f}")) == \
                _without_the_chains_own(f, (root / f).read_text()):
            continue
        out.append(f)
    return out


def _short(files: list, n: int = 5) -> str:
    return ",".join(files[:n]) + (f",+{len(files) - n}_more" if len(files) > n else "")


def end_records(log_text: str) -> dict:
    """{step: {"word", "commit", "why_not"}} of each step's last END line; why_not: why the commit does not name the code
    that ran (uncommitted changes, or the checkout changed while it ran), else None."""
    out = {}
    for line in log_text.splitlines():
        parts = line.split()
        if len(parts) < 5 or parts[1] != "STEP" or parts[3] != "END":
            continue
        kv = {k: v for k, _, v in (x.partition("=") for x in parts) if k.startswith("code_")}
        commit = kv.get("code_commit")
        why = None
        if "code_dirty" in kv:
            why = f"it ran with uncommitted changes ({kv['code_dirty']})"
        elif "code_commit_at_end" in kv:
            why = f"the code changed while it ran (then at {kv['code_commit_at_end']})"
        out[parts[2]] = {"word": parts[4], "commit": commit if commit != "unknown" else None, "why_not": why}
    return out


def lane_doubts(log_text: str, changes=code_changes) -> dict:
    """{step: why} of each lane step whose last END in chain.log does not vouch for the checkout's code: no PASS, a PASS
    of other code (every differing file named), or one that does not name the code it tested. The Phase 3 re-run step is
    exempt (LANE_REPLACED)."""
    out = {}
    ends = end_records(log_text)
    for sid in LANE:
        if sid in LANE_REPLACED:
            continue
        e = ends.get(sid) or {"word": "none", "commit": None, "why_not": None}
        if e["word"] != "PASS":
            out[sid] = f"last END in chain.log is {e['word']}, not PASS"
        elif e["commit"] is None:
            out[sid] = "its PASS in chain.log names no commit, so which code it tested is unknown"
        elif e["why_not"]:
            out[sid] = f"its PASS names commit {e['commit'][:12]}, but {e['why_not']}"
        else:
            diff = changes(e["commit"])
            if diff:
                out[sid] = f"its PASS tested commit {e['commit'][:12]}; the code differs now ({','.join(diff)})"
    return out


def lane_problems(log_text: str, running: list, confirmed=(), changes=code_changes) -> list:
    """Why a resume past the lane must not start: a lane command still running (always), or a lane step in doubt
    (lane_doubts) that the user did not confirm by name."""
    return [f"still running: {r}" for r in running] + \
           [f"{sid}: {why} (run it again, or, only when the user confirmed it: --confirm-step {sid})"
            for sid, why in lane_doubts(log_text, changes).items() if sid not in confirmed]


def lane_running(ps_text: str, steps: list) -> list:
    """Lines of `ps` output running one of the lane's exact verify commands (not, e.g., a by-hand 5.4)."""
    out = []
    for sid, args in steps:
        needle = "vespasian.verify " + " ".join(args)
        out += [f"{sid}: {ln.strip()}" for ln in ps_text.splitlines()
                if ln.rstrip().endswith(needle) or needle + " " in ln]
    return out


def except_ids(all_ids, drop) -> list:
    drop = set(drop)
    return [c for c in all_ids if c not in drop]


def _round_half_up(x: float) -> int:
    return int(math.floor(x + 0.5))


def provisional_k(metrics_path, window=STEADY_WINDOW) -> dict:
    """Cut 5's provisional K from a system trial: the steady-state updates per hour of training time, rounded to whole
    updates (halves up), x 2 -- even, like every K 5.11 can measure."""
    p = Path(metrics_path)
    rows = [json.loads(x) for x in p.read_text().splitlines() if x.strip()]
    ts = [float(r["training_s"]) for r in rows if "update" in r and isinstance(r.get("training_s"), (int, float))]
    w = [t for t in ts if window[0] < t <= window[1]]
    if len(w) < 2:
        raise ValueError(f"{p}: fewer than 2 updates in the steady window {window}")
    rate = (len(w) - 1) * HOUR_S / (w[-1] - w[0])
    n = _round_half_up(rate)
    return {"k": 2 * n, "updates_per_hour": rate, "updates_in_window": len(w), "window": list(window),
            "first_t": w[0], "last_t": w[-1], "log": str(p), "log_sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
            "provisional": True,
            "arithmetic": f"{len(w)} updates with training_s in ({window[0]:.0f}, {window[1]:.0f}]: ({len(w)} - 1) x 3600 / "
                          f"({w[-1]:.3f} - {w[0]:.3f}) = {rate:.3f} updates per training hour; rounded (halves up) "
                          f"{n}; K = {n} x 2 = {2 * n}"}


def k_decision(provisional: int, measured: int) -> str:
    return "match" if int(provisional) == int(measured) else "differs"


# ---- logging and running ---------------------------------------------------------------------------------------------
class Chain:
    def __init__(self, a):
        self.a = a
        self.log_dir = Path(a.log_dir)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.log_path = self.log_dir / "chain.log"
        self.lock = threading.Lock()
        self.env = dict(os.environ, PYTHONPATH=str(CHECKOUT), PYTHONUNBUFFERED="1")
        self.state_path = self.log_dir / "chain-state.json"
        self.state = json.loads(self.state_path.read_text()) if self.state_path.exists() else {}
        self.last_heavy_end = time.time()
        self._code: dict = {}                 # step -> (commit, uncommitted files) when it started

    def _code_now(self) -> tuple:
        head = (_git(CHECKOUT, "rev-parse", "HEAD") or "").strip()
        return (head, code_changes(head, CHECKOUT)) if head else ("unknown", [])

    def _code_tag(self, msg: str) -> str:
        """For a "STEP x END" line: the commit the step started on, and why it may not name the code that ran."""
        w = msg.split()
        if len(w) < 3 or w[0] != "STEP" or w[2] not in ("START", "END"):
            return ""
        if w[2] == "START":
            self._code[w[1]] = self._code_now()
            return ""
        commit, dirty = self._code.pop(w[1], None) or self._code_now()
        tag = f" code_commit={commit}"
        if commit == "unknown":
            return tag
        if dirty:
            return tag + f" code_dirty={_short(dirty).replace(' ', '_')}"
        if code_changes(commit, CHECKOUT):
            head = (_git(CHECKOUT, "rev-parse", "HEAD") or "unknown").strip()
            return tag + f" code_commit_at_end={head}"
        return tag

    def log(self, msg: str) -> None:
        msg += self._code_tag(msg)
        line = f"{_dt.datetime.now().isoformat(timespec='seconds')} {msg}"
        with self.lock:
            with open(self.log_path, "a") as fh:
                fh.write(line + "\n")
        print(line, flush=True)

    def save(self, **kw) -> None:
        self.state.update(kw)
        self.state_path.write_text(json.dumps(self.state, indent=1, default=str))

    def verify(self, step: str, args: list, *, env=None, popen_hook=None) -> int:
        cmd = [PY, "-m", "vespasian.verify", *args]
        out = self.log_dir / "steps" / f"{step.replace(':', '_')}.log"
        out.parent.mkdir(parents=True, exist_ok=True)
        self.log(f"STEP {step} START cmd={' '.join(cmd[1:])} output={out}")
        if self.a.dry_run:
            self.log(f"STEP {step} END SKIP dry-run")
            return 0
        t0 = time.time()
        with open(out, "a") as fh:
            p = subprocess.Popen(cmd, cwd=CHECKOUT, env=env or self.env, stdout=fh, stderr=subprocess.STDOUT)
            if popen_hook:
                popen_hook(p)
            rc = p.wait()
        self.last_heavy_end = time.time()
        word = {0: "PASS", 2: "ERROR"}.get(rc, "FAIL")
        self.log(f"STEP {step} END {word} rc={rc} hours={(time.time() - t0) / 3600:.2f}"
                 + ("" if rc == 0 else f" (2 = refused before running; see {out})"))
        return rc

    def stop(self, why: str) -> None:
        self.log(f"CHAIN STOP {why}")
        self.save(stopped=why, stopped_at=time.time())
        sys.exit(1)

    # ---- cool start for the timing block ------------------------------------------------------------------------
    def cool_start(self, step: str) -> None:
        """Alone and cool: at least --settle-s since the last heavy step ended and macOS's thermal state 'nominal'
        (3.7 keeps its own stricter rule inside verify: battery not charging too)."""
        if self.a.dry_run:
            return
        from vespasian.verify import phase3
        self.log(f"STEP {step} COOL-WAIT settle {self.a.settle_s:.0f} s then thermal 'nominal'")
        while time.time() - self.last_heavy_end < self.a.settle_s:
            time.sleep(15)
        while True:
            try:
                st = phase3.cool_conditions(phase3._cool_reading()).get("thermal_state")
            except Exception as e:  # noqa: BLE001
                st = f"unreadable ({e})"
            if st == "nominal":
                break
            time.sleep(60)
        self.log(f"STEP {step} COOL-WAIT done")


# ---- the soak with 5.10/5.11 folded into its first hour ---------------------------------------------------------------
def _descendants(pid: int) -> list:
    out, todo = [], [pid]
    while todo:
        p = todo.pop()
        r = subprocess.run(["pgrep", "-P", str(p)], capture_output=True, text=True)
        kids = [int(x) for x in r.stdout.split()]
        out += kids
        todo += kids
    return out


def _cmdline(pid: int) -> str:
    return subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()


def stop_soak(c: Chain, proc) -> None:
    """Stops only what this chain started: the supervisor under our verify process first (it stops its run's process
    group), then the verify process."""
    sups = [p for p in _descendants(proc.pid) if "vespasian.ops.supervisor" in _cmdline(p)]
    for p in sups:
        c.log(f"STEP soak stopping the supervisor pid {p} (SIGTERM)")
        os.kill(p, signal.SIGTERM)
    t0 = time.time()
    while any(_alive(p) for p in sups) and time.time() - t0 < 240:
        time.sleep(2)
    if proc.poll() is None:
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(timeout=120)
        except subprocess.TimeoutExpired:
            for p in _descendants(proc.pid):
                if _alive(p):
                    os.kill(p, signal.SIGKILL)
            proc.kill()


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def watch_first_hour(c: Chain, proc, k_prov: int, result: dict) -> None:
    """Thread: the soak's first training hour. Writes result["k"] (5.11) and result["hour1_copy"]; on a K that
    differs it stops the soak (after the hour-1 copy is taken, so 5.10a can still be scored)."""
    from vespasian.selfplay import kfix
    run = CHECKOUT / "runs" / "phase-9" / "soak" / "run"
    metrics, rolling = run / "trainer" / "metrics.jsonl", run / "rolling"
    crossed_at = None
    while proc.poll() is None:
        time.sleep(20)
        try:
            rows = [json.loads(x) for x in metrics.read_text().splitlines() if x.strip()] if metrics.exists() else []
        except (OSError, ValueError):
            continue
        rows = [r for r in rows if "update" in r and isinstance(r.get("training_s"), (int, float))]
        if crossed_at is None and rows and rows[-1]["training_s"] >= HOUR_S:
            crossed_at = time.time()
            snap = c.log_dir / "soak-hour1-metrics.jsonl"
            snap.write_text("".join(json.dumps(r) + "\n" for r in rows))
            try:
                kr = kfix.k_from_log(snap, time_key="training_s", clock_start=0.0, window_end=HOUR_S)
            except kfix.KError as e:
                result["k_error"] = str(e)
                c.log(f"STEP 5.11 END ERROR {e}")
                continue
            result["k"] = kr
            dec = k_decision(k_prov, kr["k"])
            c.log(f"STEP 5.11 END {'PASS' if dec == 'match' else 'FAIL'} measured K {kr['k']} vs provisional "
                  f"{k_prov} ({kr['arithmetic']})")
            result["k_decision"] = dec
        if crossed_at is not None and "hour1_copy" not in result:
            newest = max((f.stat().st_mtime for f in rolling.glob("*") if f.is_file()), default=0.0)
            if newest > crossed_at + 5:
                time.sleep(10)                                 # let the checkpoint's second file land
                dst = c.log_dir / "hour1-rolling"
                shutil.rmtree(dst, ignore_errors=True)
                subprocess.run(["cp", "-c", "-R", str(rolling), str(dst)], check=False)
                last = rows[-1] if rows else {}
                result["hour1_copy"] = {"dir": str(dst), "copied_at": time.time(), "update": last.get("update"),
                                        "training_s_at_copy": last.get("training_s")}
                c.log(f"STEP 5.10-copy END PASS the first rolling checkpoint after training hour 1 copied to {dst} "
                      f"(training_s at copy {last.get('training_s')})")
                if result.get("k_decision") == "differs":
                    result["stopped_for_k"] = True
                    c.log("STEP soak STOP measured K differs from the provisional K: stopping the soak (user rule, "
                          "cut 5: the soak after hour 1 is redone with the measured K)")
                    stop_soak(c, proc)
                    return
        if result.get("k_error") and crossed_at is not None and time.time() - crossed_at > 1800:
            return


def score_hour1(c: Chain, copy_dir: Path) -> dict:
    """5.10a folded: the hour-1 weights vs the random bot, 500 team-swapped pairs, trimmed sampling, the soak run
    seed's "final" schedule index 1 (index 0 is 9.8's)."""
    from vespasian.league import gate, loop, play, schedule
    from vespasian.ops import run
    from vespasian.ops.ckpt import RollingStore
    from vespasian.verify.thresholds5 import THRESHOLDS as T5

    rd = CHECKOUT / "runs" / "phase-9" / "soak" / "run"
    cfg = json.loads((rd / "run-config.json").read_text())
    meta, payload = RollingStore(copy_dir).latest()
    tr = payload["trainer"]
    model = loop._model_from(tr["weights"], run.model_config_of(cfg))
    pairs = int(T5["5.10a"]["pairs"])
    sched = schedule.schedule(int(cfg["run_seed"]), "final", 1, pairs=pairs)
    out = play.play_games(model, "random", sched, sampling_a="trimmed", pool=run.pool_of(cfg), **run.evaluation_options(cfg),
                          max_in_flight=int(run.max_in_flight_of(cfg)), log_dir=c.log_dir / "5.10-eval")
    s = gate.score(out["scores"])
    n = len(out["scores"])
    rate = s / n if n else None
    ok = n == int(T5["5.10a"]["games"]) and rate is not None and rate >= float(T5["5.10a"]["min_win_rate"])
    return {"status": "pass" if ok else "fail", "games": n, "score": s, "rate": rate, "opponent": "random",
            "sampling": "trimmed", "schedule": ["final", 1], "checkpoint_seq": meta.get("seq"),
            "step": int(tr.get("step") or 0), "threshold": dict(T5["5.10a"])}


# ---- the final configuration --------------------------------------------------------------------------------------------
K_FROM_5_11 = "K {k}, measured by check 5.11 over 5.10's training hour (runs/phase-5/k.json)"


def prepare_config(c: Chain, k: int, k_source: str | None = None) -> None:
    """The soak runs the exact final configuration: K (provisional), the PPO set that passed 5.5 (whichever attempt
    passed; every PPO key of its menu checked against the configuration, the adaptive learning rate's included), the
    live builds; only the run seed stays unconfirmed."""
    from vespasian.ops import runcfg
    from vespasian.verify.phase5 import passing_5_5
    p = CHECKOUT / "config" / "final-run-config.json"
    w = json.loads(p.read_text())
    res = passing_5_5(CHECKOUT / "runs" / "phase-5")
    if res is None:
        c.stop("prepare-config: no formal 5.5 attempt has passed; the final configuration can't be checked")
    menu = res.get("menu") or {}
    ppo = w["config"]["ppo"]
    absent = {"lr_schedule": "fixed", "target_kl": None, "lr_min": None, "lr_max": None}   # older configurations
    keys = ("lr", "entropy_coef", "batch_size", "gae_lambda", "lr_schedule", "target_kl", "lr_min", "lr_max")
    diff = {k_: (menu.get(k_, absent.get(k_)), ppo.get(k_, absent.get(k_))) for k_ in keys
            if menu.get(k_, absent.get(k_)) != ppo.get(k_, absent.get(k_))}
    if diff:
        c.stop(f"prepare-config: 5.5's passing menu differs from the configuration's PPO set {diff}: a user step")
    w["config"]["k_updates"] = int(k)
    w["config"].update(runcfg.live_builds(CHECKOUT))
    w["unconfirmed"] = {kk: v for kk, v in (w.get("unconfirmed") or {}).items() if kk == "run_seed"}
    w.setdefault("sources", {})["k_updates"] = k_source or (f"provisional K {k} from today's trial b2 (cut 5, user decision "
                                               "2026-12-21); confirmed or refused by the soak's first training hour")
    p.write_text(json.dumps(w, indent=1) + "\n")
    c.log(f"STEP prepare-config END PASS k_updates {k}, builds stamped, unconfirmed now {sorted(w['unconfirmed'])} "
          f"(config/final-run-config.json changed, not committed)")


# ---- the chain ------------------------------------------------------------------------------------------------------------
def _list(phase: str) -> list:
    r = subprocess.run([PY, "-m", "vespasian.verify", f"phase-{phase}", "--list"], cwd=CHECKOUT,
                       env=dict(os.environ, PYTHONPATH=str(CHECKOUT)), capture_output=True, text=True, timeout=600)
    return [x.strip() for x in r.stdout.split() if x.strip()]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--from", dest="start", default=step_ids()[0], choices=step_ids())
    ap.add_argument("--provisional-k", type=int, default=None, help="default: computed from trial b2 (the rule above)")
    ap.add_argument("--phase8-league-from-soak", action="store_true",
                    help="run Phase 8 with runs/final linked to the soak's run folder (a user decision; off = skipped)")
    ap.add_argument("--skip-phase3-reruns", action="store_true")
    ap.add_argument("--standalone-5-10", action="store_true",
                    help="cut 4 without cut 5: a separate 1-hour `phase-5-fullpool 1` after 5.5 and lane B, its K "
                         "recorded by the command, then the soak at that K (no provisional K, no fold)")
    ap.add_argument("--confirm-step", action="append", default=[], choices=[x for x in LANE if x not in LANE_REPLACED],
                    help="resuming past the lane: the user confirmed this step by name although chain.log can't vouch for "
                         "the code being resumed (no PASS, no commit on its line, or a PASS of other code); once per step. "
                         "A lane command still running is refused all the same")
    ap.add_argument("--settle-s", type=float, default=900.0, help="idle seconds before each timing step")
    ap.add_argument("--log-dir", default=str(MAIN / "runs" / "formal-2026-12-21"))
    ap.add_argument("--dry-run", action="store_true", help="log the commands only; runs nothing")
    a = ap.parse_args(argv)
    c = Chain(a)
    order = step_ids()
    todo = set(order[order.index(a.start):])
    c.log(f"CHAIN START checkout={CHECKOUT} from={a.start} dry_run={a.dry_run}")

    # provisional K (cut 5) -> a K record the soak and Phase 6 read through VESPASIAN_K_RECORD
    pk = provisional_k(TRIAL_B2)
    k_prov = int(a.provisional_k if a.provisional_k is not None else pk["k"])
    prov_path = c.log_dir / "k-provisional.json"
    if "provisional-K" in todo:
        rec = {**pk, "k": k_prov, "rule": "provisional K (cut 5, user decision 2026-12-21): 2 x the steady-state "
                                            "updates per training hour of trial b2 (minibatch 512), whole updates"}
        prov_path.write_text(json.dumps(rec, indent=1))
        c.log(f"STEP provisional-K END PASS K {k_prov} ({pk['arithmetic']}) -> {prov_path}")
    env_k = dict(c.env, VESPASIAN_K_RECORD=str(prov_path))

    ids = {n: _list(n) for n in ("4", "5", "6", "8")}

    # ---- 5.5 || lane B ----
    lane_b_failed: list = []

    def lane_steps() -> list:
        steps = []
        if not a.skip_phase3_reruns:
            steps.append(("lane-B:phase-3-reruns", ["phase-3", "--only", ",".join(P3_LEAK_RERUN)], c.env))
        from vespasian.verify import phase5
        p5 = [x for x in ids["5"] if x in set(phase5.VERIFY_IDS)]       # not the proof's or the full-pool check's ids
        steps += [("lane-B:phase-5", ["phase-5", "--only", ",".join(except_ids(p5, NOT_IN_LANE["5"] | {"exit"}))], c.env),
                  ("lane-B:phase-4", ["phase-4", "--only", ",".join(except_ids(ids["4"], TIMED["4"] | {"exit"}))], c.env),
                  ("lane-B:phase-6", ["phase-6", "--only", ",".join(except_ids(ids["6"], TIMED["6"] | JUDGED_IN_9 | {"exit"}))], env_k)]
        return steps

    # ---- a resume past the lane never runs it again (user decision 2026-12-21) ----
    if all(sid not in todo for sid in LANE):
        ps = subprocess.run(["ps", "-Aww", "-o", "pid=,command="], capture_output=True, text=True).stdout
        all_lane = [(sid, args) for sid, args, _ in lane_steps()]
        all_lane += [("lane-B:phase-3-reruns", ["phase-3", "--only", ",".join(P3_LEAK_RERUN)])] \
            if a.skip_phase3_reruns else []
        log_text = c.log_path.read_text() if c.log_path.exists() else ""
        probs = lane_problems(log_text, lane_running(ps, all_lane), confirmed=a.confirm_step)
        for sid, why in lane_doubts(log_text).items():
            if sid in a.confirm_step:
                c.log(f"EXCEPTION confirmed by the user, {sid}: {why}")
        for sid in LANE:
            c.log(f"STEP {sid} SKIP resume past the lane: not run again"
                  + (f" ({LANE_REPLACED[sid]})" if sid in LANE_REPLACED else ""))
        if probs:
            if a.dry_run:
                c.log(f"CHAIN WOULD REFUSE (dry run): {probs}")
            else:
                c.log(f"CHAIN REFUSED resume past the lane: {probs} (let running lane steps finish; a lane step that "
                      "did not pass needs a fix and a decision; --confirm-step only for a step the user confirmed)")
                return 2

    def lane_b():
        for sid, args, env in lane_steps():
            if sid in todo and c.verify(sid, args, env=env) != 0:
                lane_b_failed.append(sid)

    tb = threading.Thread(target=lane_b, daemon=True)
    tb.start()
    if "5.5" in todo and c.verify("5.5", ["phase-5-attempt", "1"]) != 0:
        c.log("STEP 5.5 FAIL: the chain will STOP once lane B's running steps end (more problems surface first)")
        tb.join()
        c.stop("5.5 attempt 1 did not pass: attempt 2 needs a menu change (a user decision)"
               + (f"; lane B also failed: {lane_b_failed}" if lane_b_failed else ""))
    tb.join()
    if lane_b_failed:
        c.stop(f"lane B failed: {lane_b_failed} (a fix changes the code the soak would run)")

    # ---- standalone 5.10 (only with --standalone-5-10): the 1-hour run alone, K recorded by verify itself ----
    fold = not a.standalone_5_10
    k_soak, env_soak = k_prov, env_k
    if not fold:
        from vespasian.selfplay import kfix
        if "5.10-standalone" in todo and c.verify("5.10-standalone", ["phase-5-fullpool", "1"]) != 0:
            c.stop("5.10 (1-hour full-pool run) or 5.11 did not pass")
        if not a.dry_run:
            k_soak = int(json.loads(kfix.K_PATH.read_text())["k"])
            c.log(f"STEP 5.11 END PASS K {k_soak} recorded by phase-5-fullpool in {kfix.K_PATH}")
        env_soak = c.env

    # ---- the soak, 5.10 and 5.11 in its first hour ----
    if "prepare-config" in todo:
        if a.dry_run:
            c.log("STEP prepare-config END SKIP dry-run")
        else:
            prepare_config(c, k_soak, None if fold else K_FROM_5_11.format(k=k_soak))
    soak = {}

    def step_5_3():
        """5.3a-c judged from the soak's hour 2 (user decision 2026-12-21, "yes, judge 5.3 from the soak")."""
        if "5.3-from-soak" not in todo:
            return
        if c.verify("5.3-from-soak", judge_5_3_args(CHECKOUT)) != 0 and not a.dry_run:
            try:
                v = json.loads((CHECKOUT / "runs" / "phase-5" / "verify.json").read_text())
            except (OSError, ValueError):
                v = None
            c.stop(message_5_3(v))

    if "soak" in todo and not fold:
        if c.verify("soak", ["phase-9"], env=env_soak) != 0:
            c.stop("the soak (verify phase-9) did not pass")
    if not fold:
        step_5_3()
    if "soak" in todo and fold:
        th = []

        def hook(p):
            t = threading.Thread(target=watch_first_hour, args=(c, p, k_prov, soak), daemon=True)
            t.start()
            th.append(t)
        rc = c.verify("soak", ["phase-9"], env=env_k, popen_hook=None if a.dry_run else hook)
        for t in th:
            t.join(timeout=600)
        c.save(soak=soak)
        copy = soak.get("hour1_copy")
        if not a.dry_run:
            if copy:
                c.log("STEP 5.10-score START 1,000 games vs random of the hour-1 copy")
                try:
                    r10 = score_hour1(c, Path(copy["dir"]))
                    r10["hour1_copy"] = copy
                    (c.log_dir / "5.10-folded.json").write_text(json.dumps(r10, indent=1, default=str))
                    c.log(f"STEP 5.10-score END {r10['status'].upper()} {r10['rate']} vs random over {r10['games']} games")
                    if r10["status"] != "pass":
                        c.stop("5.10a failed on the soak's hour-1 weights"
                               + (f"; measured K {soak['k']['k']} also differs from the provisional {k_prov}"
                                  if soak.get("stopped_for_k") else ""))
                except Exception as e:  # noqa: BLE001
                    c.log(f"STEP 5.10-score END ERROR {type(e).__name__}: {e}")
                    c.stop("5.10a could not be scored")
            else:
                c.log("STEP 5.10-score END ERROR no hour-1 checkpoint copy")
            if soak.get("stopped_for_k"):
                c.stop(f"measured K {soak['k']['k']} differs from the provisional {k_prov}: the soak after hour 1 is "
                       "redone with the measured K (user rule, cut 5)")
            if rc != 0:
                c.stop("the soak (verify phase-9) did not pass")
            if soak.get("k_decision") != "match":
                c.stop(f"5.11 not measured in the soak's first hour: {soak.get('k_error')}")
    if fold:
        step_5_3()
    if "record-K" in todo and fold and not a.dry_run:
        from vespasian.selfplay import kfix
        kr = soak.get("k") or (c.state.get("soak") or {}).get("k")
        rec = kfix.record_k(kr, kfix.K_PATH)
        c.log(f"STEP record-K END PASS K {rec['k']} -> {kfix.K_PATH}")

    # ---- after the soak: K is real now (runs/phase-5/k.json) ----
    if "phase-7" in todo and c.verify("phase-7", ["phase-7"]) != 0:
        c.stop("phase-7 did not pass")
    if "9.5-rejudge" in todo and c.verify("9.5-rejudge", ["phase-9", "--rejudge", "--only", "9.5"]) != 0:
        c.stop("9.5 (rejudged with 7.7d's rate) did not pass")
    p8 = a.phase8_league_from_soak
    final = CHECKOUT / "runs" / "final"
    if "phase-8" in todo:
        if not p8:
            c.log("STEP phase-8 END SKIP runs/final holds no league; needs a user decision (--phase8-league-from-soak)")
        else:
            if final.exists() or final.is_symlink():
                c.stop("runs/final exists already; refusing to touch it")
            if not a.dry_run:
                final.symlink_to(CHECKOUT / "runs" / "phase-9" / "soak" / "run")
            try:
                rc = c.verify("phase-8", ["phase-8", "--only", ",".join(except_ids(ids["8"], TIMED["8"] | {"exit"}))])
            finally:
                if final.is_symlink():
                    final.unlink()
            if rc != 0:
                c.stop("phase-8 did not pass")

    # ---- timing block: alone, last, each from a cool start ----
    # 5.3 is judged from the soak (5.3-from-soak) and 5.4 is run by hand (user decision 2026-12-21)
    timing = [("timing:3.7", ["phase-3", "--only", "3.7,3.18"], c.env), ("timing:4.16", ["phase-4", "--only", "4.16"], c.env),
              ("timing:6.9", ["phase-6", "--only", "6.9"], c.env)]
    if p8:
        timing += [("timing:8.7a", ["phase-8", "--only", "8.7a"], c.env), ("timing:8.7b", ["phase-8", "--only", "8.7b"], c.env)]
    failed = []
    for sid, args, env in timing:
        if sid not in todo:
            continue
        c.cool_start(sid)
        linked = False
        if sid.startswith("timing:8.7") and not (final.exists() or final.is_symlink()) and not a.dry_run:
            final.symlink_to(CHECKOUT / "runs" / "phase-9" / "soak" / "run")
            linked = True
        try:
            if c.verify(sid, args, env=env) != 0:
                failed.append(sid)
        finally:
            if linked and final.is_symlink():
                final.unlink()
    if failed:
        c.stop(f"timing checks failed: {failed}")

    # ---- the final configuration's hash and the dry run ----
    if "finalize" in todo and not a.dry_run:
        from vespasian.selfplay import kfix
        try:
            v5 = json.loads((CHECKOUT / "runs" / "phase-5" / "verify.json").read_text())
        except (OSError, ValueError):
            v5 = None
        if not check_passed(v5, "5.4"):
            c.stop("finalize: 5.4 has not passed in runs/phase-5/verify.json. It is run by hand (user decision "
                   "2026-12-21, moved out of the timing block): `verify phase-5 --only 5.4`, then --from finalize")
        k = int(json.loads(kfix.K_PATH.read_text())["k"])
        for sid, cmd in (("finalize", ["-m", "vespasian.ops.launch", "--finalize", "--k", str(k), "--ppo-confirmed"]),
                         ("launch-dry-run", ["-m", "vespasian.ops.launch", "--dry-run"])):
            c.log(f"STEP {sid} START {' '.join(cmd[1:])}")
            r = subprocess.run([PY, *cmd], cwd=CHECKOUT, env=c.env, capture_output=True, text=True)
            c.log(f"STEP {sid} END {'PASS' if r.returncode == 0 else 'FAIL'} rc={r.returncode} {r.stdout.strip()[-300:]} "
                  f"{r.stderr.strip()[-300:]}")
            if r.returncode != 0:
                c.stop(f"{sid} failed")
    c.log("CHAIN STOP done: every chained step passed. Manual from here: archive runs/ (the evidence) outside the "
          "checkout, empty runs/, verify phase-9 --clean-start (9.10), the exit checks, commit the final configuration, "
          "the reports, the independent review, the launch.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
