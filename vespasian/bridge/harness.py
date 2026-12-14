"""Bridge harnesses for check 1.5 (the formal counts run in `verify phase-1`).

    echo(round_trips, workers=8, fault=None, seed=0) -> {"round_trips", "lost", "duplicated", "crosswired", ...}
        Real Node workers (engine/src/worker.js in echo mode) over the real TCP bridge, with the do-nothing
        policy answering. Every reply is checked by the worker against the outstanding request with the
        same sequence number: game id, side and index range (see worker.js). Python also checks that each
        worker's requests arrive in strictly increasing sequence (a repeat or out-of-order request counts
        as cross-wired). fault in {"drop", "duplicate", "crosswire"} makes the Node side misbehave once per
        1,000 replies (negative controls, check 1.5c).
    kill_trial(seed=0) -> {"killed_pid", "discarded_games", "replaced", "resumed_within_s", "deadlock",
        "games_after", ...}: real games with the do-nothing policy; SIGKILL one worker mid-game; measures
        the time until the replacement worker's first decision is answered, and checks every worker keeps
        playing afterwards.
"""
from __future__ import annotations

import random
import time

from vespasian.bridge.policy import DoNothingPolicy
from vespasian.bridge.server import BridgeServer
from vespasian.config import run_config

FAULTS = (None, "drop", "duplicate", "crosswire")


def echo(round_trips: int, workers: int = 8, fault: str | None = None, seed: int = 0, *,
         slots: int = 32, lost_after_s: float = 5.0, timeout_s: float | None = None, log_dir=None) -> dict:
    if fault not in FAULTS:
        raise ValueError(f"fault must be one of {FAULTS}, got {fault!r}")
    cfg = run_config(workers=workers, round_trips=round_trips, seed=seed)
    n = cfg["workers"]
    quotas = [round_trips // n + (1 if i < round_trips % n else 0) for i in range(n)]
    if timeout_s is None:
        timeout_s = 120.0 + round_trips / 1000.0
    t0 = time.monotonic()
    with BridgeServer(cfg, mode="echo", policy=DoNothingPolicy(seed), games_per_worker=slots, quotas=quotas,
                      fault=fault, lost_ms=int(lost_after_s * 1000), respawn=False, log_dir=log_dir) as srv:
        srv.wait_ready(60)
        t_go = time.monotonic()
        srv.go()
        finished = srv.run_until(lambda s: all(sl.done for sl in s.slots) or s.c["deaths"] > 0, timeout_s)
        elapsed = time.monotonic() - t_go
        tot = srv.totals()
        per = [sl.done["c"] if sl.done else (sl.last_stats or {}).get("c", {}) for sl in srv.slots]
        received = [sl.decides for sl in srv.slots]
    if not finished or tot["deaths"]:
        raise RuntimeError(f"echo run did not finish (finished={finished}, deaths={tot['deaths']}, "
                           f"timeout {timeout_s} s): {per}")
    s = lambda k: sum(int(c.get(k, 0)) for c in per)  # noqa: E731
    issued = s("issued")
    # Every request must end as a correct reply or a lost one; anything else is counted as lost too.
    unaccounted = issued - s("ok") - s("lost")
    return {
        "round_trips": issued,
        "lost": s("lost") + max(0, unaccounted),
        "duplicated": s("duplicated"),
        "crosswired": s("crosswired") + tot["bad_seq"],
        "bad_index": s("badIndex"),
        "ok": s("ok"),
        "requests_received_by_python": sum(received),
        "replies_sent_by_python": tot["replies"],
        "replies_received_by_workers": s("replies"),
        "faults_planted": s("faultsPlanted"),
        "fault": fault,
        "workers": n,
        "slots_per_worker": slots,
        "frame_errors": tot["frame_errors"],
        "elapsed_s": elapsed,
        "round_trips_per_s": issued / elapsed if elapsed > 0 else None,
        "setup_s": t_go - t0,
    }


def kill_trial(seed: int = 0, *, warm_s: float = 3.0, after_s: float = 3.0, resume_limit_s: float = 30.0,
               teams_per_worker: int = 40, log_dir=None) -> dict:
    """One kill -9 trial. resumed_within_s is measured from the SIGKILL to the replacement worker's
    first answered decision (stricter than "the other workers keep playing", which they also must)."""
    cfg = run_config(seed=seed)
    rng = random.Random(seed)
    with BridgeServer(cfg, mode="play", policy=DoNothingPolicy(seed), teams_per_worker=teams_per_worker,
                      respawn=True, log_dir=log_dir) as srv:
        srv.wait_ready(120)
        srv.go()
        srv.run_for(warm_s)
        victim = rng.randrange(cfg["workers"])
        slot = srv.slots[victim]
        open_before = len(slot.open_games)
        gen_before = slot.gen
        games_before = srv.c["games_finished"]
        t_kill = time.monotonic()
        pid = srv.kill_worker(victim)
        resumed = srv.run_until(lambda s: s.slots[victim].gen > gen_before
                                and s.slots[victim].first_reply_at is not None, resume_limit_s)
        resumed_s = (slot.first_reply_at - t_kill) if resumed else None
        death = next((e for e in srv.events if e["event"] == "worker_died" and e["pid"] == pid), None)
        # No deadlock: after the replacement is up, every worker (the new one included) makes progress.
        before = [s.decides + s.forced for s in srv.slots]
        srv.run_for(after_s)
        after = [s.decides + s.forced for s in srv.slots]
        progressed = [a > b for a, b in zip(after, before)]
        games_after = srv.c["games_finished"] - games_before
        new_games = slot.games_finished
        return {
            "victim": victim,
            "killed_pid": pid,
            "new_pid": slot.pid,
            "open_games_at_kill": open_before,
            "discarded_games": death["discarded_games"] if death else 0,
            "death_detected_after_s": (death["t"] - t_kill) if death else None,
            "replaced": bool(resumed and slot.pid != pid and slot.gen == gen_before + 1),
            "resumed_within_s": resumed_s,
            "deadlock": not (resumed and all(progressed)),
            "workers_progressing": progressed,
            "games_after": games_after,
            "games_by_replacement": new_games,
            "totals": srv.totals(),
        }
