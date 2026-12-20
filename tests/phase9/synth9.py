"""Synthetic soak logs for the Phase 9 analysis tests (the plan's "Tests to write first": a planted leak and a planted
slowdown it must flag, and clean logs it must pass).

soak(**kw) -> {"samples", "kills", "sup_events", "resumes", "league", "run_bytes", "t0", "every_s", "hour_s"}
One sample a minute (the watcher's samples.jsonl rows) over `hours` hours:
  - training at `rate` decisions/s; gate checks (training paused) of `gate_len_s` at `gate_at_h`;
  - the planned Node-worker kill 2 minutes into the first gate check (recovered in-session after 30 s), and the
    planned trainer kill at `trainer_kill_h` (the run is down for `restart_s`, then a new session resumes from a
    checkpoint 5 minutes old);
  - memory: `base_mem` plus `leak_bph` bytes per hour of each session's life, after a 10-minute load ramp from half
    of base_mem (each session); a small fixed wobble;
  - plants: `slow_from_h` with `slow_factor` (the rate drops), `leak_bph`, `swap_growth`, `critical_at_h`, `gap_at_h`
    (5 missing samples), extra unplanned crashes `extra_crash_h`.
"""
from __future__ import annotations

import math

T0 = 1_800_000_000.0


def soak(hours: float = 8, every: float = 60.0, rate: float = 600.0, leak_bph: float = 0.0, base_mem: float = 6e9,
         slow_from_h: float | None = None, slow_factor: float = 1.0, gate_at_h=(2.0, 4.3, 6.6),
         gate_len_s: float = 600.0, trainer_kill_h: float | None = 4.0, restart_s: float = 90.0,
         worker_kill: bool = True, swap_growth: float = 0.0, critical_at_h: float | None = None,
         gap_at_h: float | None = None, extra_crash_h=(), run_rate_bph: float = 20e6, hour_s: float = 3600.0) -> dict:
    n = int(hours * hour_s / every) + 1
    kill_t = None if trainer_kill_h is None else trainer_kill_h * hour_s
    gates = [(g * hour_s, g * hour_s + gate_len_s) for g in gate_at_h]
    samples, kills, sup, resumes, run_bytes = [], [], [], [], []
    decisions = 0.0
    session, sess_start = "s1", 0.0
    updates = 0
    last_hb_t = T0
    sup.append({"event": "start", "wall": T0, "pid": 100, "code": None})
    if worker_kill:
        wk = gates[0][0] + 120.0
        kills.append({"kind": "node_worker", "t": T0 + wk, "elapsed_s": wk, "pid": 555, "session_before": "s1",
                      "session_after": "s1", "recovered_t": T0 + wk + 30.0, "recovery_s": 30.0, "ok": True,
                      "phase_at_kill": "gate"})
    if kill_t is not None:
        kills.append({"kind": "trainer", "t": T0 + kill_t, "elapsed_s": kill_t, "pid": 777, "session_before": "s1",
                      "session_after": "s2", "recovered_t": T0 + kill_t + restart_s + 60.0,
                      "recovery_s": restart_s + 60.0, "ok": True, "phase_at_kill": "train"})
        sup += [{"event": "crash", "wall": T0 + kill_t + 1.0, "pid": 100, "code": -9},
                {"event": "restart", "wall": T0 + kill_t + 1.0, "pid": 100, "code": -9, "delay_s": 5},
                {"event": "start", "wall": T0 + kill_t + 6.0, "pid": 200, "code": None}]
        resumes.append({"session": "s2", "resumed_from_seq": 24, "checkpoint_time": T0 + kill_t - 300.0,
                        "time": T0 + kill_t + 30.0, "updates": None, "field_differences": []})
    for h in extra_crash_h:
        w = T0 + h * hour_s
        sup += [{"event": "crash", "wall": w, "pid": 200, "code": 1},
                {"event": "restart", "wall": w, "pid": 200, "code": 1, "delay_s": 5},
                {"event": "start", "wall": w + 5.0, "pid": 300, "code": None}]
    prev_e = 0.0
    for i in range(n):
        e = i * every
        t = T0 + e
        if gap_at_h is not None and gap_at_h * hour_s <= e < gap_at_h * hour_s + 5 * every:
            prev_e = e
            continue
        down = kill_t is not None and kill_t <= e < kill_t + restart_s
        if kill_t is not None and e >= kill_t + restart_s and session == "s1":
            session, sess_start = "s2", kill_t + restart_s
        in_gate = any(a <= e < b for a, b in gates)
        dt = e - prev_e
        prev_e = e
        r = rate * (slow_factor if slow_from_h is not None and e >= slow_from_h * hour_s else 1.0)
        if not down and not in_gate:
            decisions += r * dt
            updates += 1
        if resumes and resumes[0]["updates"] is None and kill_t is not None and e >= kill_t - 300.0:
            resumes[0]["updates"] = updates
        phase = "gate" if in_gate else ("start" if (session == "s2" and e - sess_start < every) else "train")
        if not down:
            last_hb_t = t
        hb = {"phase": phase, "session": session, "pid": 100 if session == "s1" else 200, "updates": updates,
              "decisions": int(decisions), "eval_done": 0, "time": last_hb_t, "fresh": not down}
        life = e - sess_start
        ramp = min(1.0, life / 600.0)
        mem = 0.0 if down else (base_mem * (0.5 + 0.5 * ramp) + leak_bph * life / hour_s
                                + 20e6 * math.sin(i / 7.0))
        procs = {} if down else {"100" if session == "s1" else "200": {"role": "run", "rss": int(mem * 0.6)},
                                 "101": {"role": "trainer", "rss": int(mem * 0.2)},
                                 "102": {"role": "node_worker", "rss": int(mem * 0.2)}}
        pressure = "critical" if critical_at_h is not None and abs(e - critical_at_h * hour_s) < every else "normal"
        samples.append({"t": t, "elapsed_s": e, "hb": hb, "procs": procs, "memory_bytes": int(sum(
            p["rss"] for p in procs.values())), "swap_used_bytes": int(1e8 + swap_growth * e / (hours * hour_s)),
            "pressure": pressure, "thermal": {"state": "nominal", "speed_limit": 100 if i % 2 else None},
            "ac": True, "run_bytes": int(5e8 + run_rate_bph * e / hour_s)})
        run_bytes.append((e, int(5e8 + run_rate_bph * e / hour_s)))
    league = league_doc(sessions=("s1", "s1", "s2") if kill_t is not None else ("s1", "s1", "s1"))
    return {"samples": samples, "kills": kills, "sup_events": sup, "resumes": resumes, "league": league,
            "run_bytes": run_bytes, "t0": T0, "every_s": every, "hour_s": hour_s, "hours": hours}


def league_doc(promotions: int = 3, checks: int = 3, games: int = 1000, sessions=("s1", "s1", "s2"),
               v3_random: float = 0.9) -> dict:
    yd = {b: {"games": games, "score": games * 0.8, "rate": 0.8, "sampling": "trimmed"} for b in ("random", "maxdamage")}
    recs = [{"version": 0, "rating": 0.0, "yardsticks": {"random": 0.5, "maxdamage": 0.1},
             "yardstick_detail": yd, "games": None, "vs_best": None, "vs_older": [], "optim_on_disk": True,
             "path": "V0.pt"}]
    chks = []
    for c in range(1, checks + 1):
        promoted = c <= promotions
        chks.append({"check": c, "attempt": 1, "session": sessions[(c - 1) % len(sessions)],
                     "vs_best": {"games": games, "rate": 0.7, "score": games * 0.7, "opponent": "V%d" % (c - 1)},
                     "vs_older": [], "promoted": promoted, "yardsticks": {"random": 0.8, "maxdamage": 0.3},
                     "yardstick_detail": yd, "eval_seconds": 700.0, "actions": ["promote"] if promoted else []})
        if promoted:
            v = len(recs)
            recs.append({"version": v, "rating": 100.0 * v, "promoted_at_check": c,
                         "yardsticks": {"random": 0.7 + 0.05 * v if v < 3 else v3_random, "maxdamage": 0.3},
                         "yardstick_detail": yd, "top_choice": {"random": 0.8, "maxdamage": 0.3},
                         "games": {"gate": games, "yardstick": 2 * games, "rating": games, "top_choice": 2 * games},
                         "vs_best": chks[-1]["vs_best"], "vs_older": [], "optim_on_disk": True, "path": f"V{v}.pt"})
    return {"records": recs, "checks": chks, "best": len(recs) - 1, "run_time_s": 8 * 3600.0,
            "eval_games": {"gate": games * checks}, "trainer": {"games": 400_000, "draws": 400, "capped": 100,
                                                                "nan_guard": {"triggers": []}, "updates": 3000}}
