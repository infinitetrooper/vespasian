"""Check 4.16 [C18]: is the whole decision path fast enough for the learner? Simulator + facts + the Phase 4 encoder.

    run(duration_s, workers, seed, out_dir, warmup_s=0, sample_every_s=60, rules="open", progress_path=None,
        facts_mode=None) -> {
        "decisions_per_s"           decisions with facts and encoder (more than one legal option: the decide frames
                                    that crossed the bridge, every one carrying facts and encoded), per second, mean
                                    over the whole measured window (4.16: >= F)
        "last_window_per_s"         the same over the last 5 minutes of the window (the whole window when shorter)
                                    (4.16: >= F)
        "all_decisions_per_s"       every decision, forced (one legal option) ones included
        "encode_us_per_decision"    mean wall-clock microseconds Encoder4.encode took per decision (in this process)
        "facts_us_per_decision"     mean nanoseconds the workers spent on facts per decision (summed over workers), in us
        "workers", "caching" (False: no cache, as Phase 3 recorded), "power" and "thermal" (start, every
        <= 30 s, end), "encoder_schema_version", "passes_f", "formal", ...}

The bench is Phase 3's 3.7 set-up (vespasian/bench/throughput.py: the bridge in play mode, the frozen TCP loopback,
the workers' uncached fact path) with two additions: the workers draw their teams from the Phase 4 generator and send
each decision's observation (engine/src/obs4) and structured options in the decide frame (BridgeServer obs4 option),
and the policy encodes every decide frame with vespasian.encoder.Encoder4 before it answers (a random legal index, as
in 3.7: the learner's network is not part of this check). Only a run on the frozen 8 workers can be formal; a
development run on fewer workers (Phase 3's formal run on the machine) is information only and says so.
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

from vespasian.bench.throughput import _fact_sums, _rate
from vespasian.bridge.policy import DoNothingPolicy
from vespasian.bridge.server import ROOT, BridgeServer, _Slot, settings_of
from vespasian.config import FROZEN, OPERATING_POINT, run_config
from vespasian.envlog import EnvLogger

LAST_WINDOW_S = 300
MANIFEST = ROOT / "calc" / "manifest.json"


class Encode4Policy:
    """Encodes every decide frame with the Phase 4 encoder (facts put back into obs4), then answers like 3.7's policy."""

    def __init__(self, seed: int, dump_dir=None) -> None:
        from vespasian.encoder import Encoder4

        self.encoder = Encoder4()
        self.dump_dir = Path(dump_dir) if dump_dir else None
        self.inner = DoNothingPolicy(seed)
        self.encoded = 0
        self.encode_ns = 0
        self.missing = 0

    def __call__(self, msg: dict) -> int:
        obs4, opts = msg.get("obs4"), msg.get("opts4")
        if obs4 is None or opts is None:
            self.missing += 1
            raise ValueError(f"decide frame without obs4/opts4: game {msg.get('g')} side {msg.get('s')}")
        t = time.perf_counter_ns()
        obs4["facts"] = msg.get("facts")
        try:
            self.encoder.encode(obs4, opts)
        except Exception:
            if self.dump_dir:  # the frame that could not be encoded, for the report (then the run stops)
                (self.dump_dir / "encode-error.json").write_text(json.dumps(msg))
            raise
        self.encode_ns += time.perf_counter_ns() - t
        self.encoded += 1
        return self.inner(msg)


class _Bridge(BridgeServer):
    """The frozen bridge; a development run narrows it to fewer worker slots before anything starts."""

    def __init__(self, cfg: dict, workers: int, **kw) -> None:
        super().__init__(cfg, **kw)
        if workers != self.n_workers:
            self.n_workers = workers
            self.slots = [_Slot(i) for i in range(workers)]


def _env(records: list[dict]) -> tuple[list[dict], list[dict]]:
    power = [{"at": r.get("at"), "tag": r.get("tag"), "ac": r.get("ac"), "low_power_mode": r.get("low_power_mode"),
              "pmset_batt": r.get("pmset_batt")} for r in records]
    thermal = [{"at": r.get("at"), "tag": r.get("tag"), "state": r.get("thermal_state")} for r in records]
    return power, thermal


def run(duration_s: float, workers: int, seed: int, out_dir, warmup_s: float = 0, *, sample_every_s: float = 60,
        rules: str = "open", progress_path=None, facts_mode: str | None = None,
        games_per_worker: int = 32, teams_per_worker: int = 100) -> dict:
    from vespasian.encoder import schema

    cfg = run_config(seed=int(seed))
    st = settings_of(cfg)
    workers = int(workers)
    if not 1 <= workers <= FROZEN["workers"]:
        raise ValueError(f"workers must be 1..{FROZEN['workers']}, got {workers}")
    formal = workers == FROZEN["workers"]
    mode = facts_mode or ("production" if MANIFEST.exists() else "verify")
    facts = {"mode": mode}
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    sample_every_s = min(float(sample_every_s), max(1.0, float(duration_s) / 3))
    prog = None
    if progress_path:
        from vespasian.calc.progress import ProgressWriter
        prog = ProgressWriter(Path(progress_path), "4.16", int(seed), None, None, every_s=0)
    policy = Encode4Policy(int(seed), dump_dir=out)
    samples: list[dict] = []
    t_start = time.time()
    with EnvLogger(out / "env.jsonl", every_s=min(30.0, sample_every_s)) as env, \
            _Bridge(cfg, workers, mode="play", policy=policy, games_per_worker=games_per_worker,
                    teams_per_worker=teams_per_worker, respawn=True, log_dir=out / "workers", facts=facts,
                    obs4={"rules": rules}) as srv:
        srv.wait_ready(600)
        setup_s = time.time() - t_start
        srv.go()
        if warmup_s > 0:
            srv.run_for(warmup_s)
        t0 = time.monotonic()
        sfh = open(out / "samples.jsonl", "w")

        def sample() -> None:
            tot = srv.totals()
            rec = {"t": time.monotonic() - t0, "decisions": tot["decisions"], "bridged": tot["bridged"],
                   "fact_decisions": tot["fact_decisions"], "encoded": policy.encoded, "encode_ns": policy.encode_ns,
                   "games": tot["games_finished"], "deaths": tot["deaths"], "fact_sums": _fact_sums(srv),
                   "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
            samples.append(rec)
            sfh.write(json.dumps(rec) + "\n")
            sfh.flush()
            if prog:
                prog.update(rec["encoded"], mismatches=0,
                            errors=rec["fact_sums"]["factErrors"] + rec["fact_sums"]["narrowingErrors"] + rec["deaths"])

        sample()
        next_s = t0 + sample_every_s
        end = t0 + duration_s
        while True:
            now = time.monotonic()
            if now >= end:
                break
            srv.pump(min(0.05, max(0.0, min(next_s, end) - now)))
            if time.monotonic() >= next_s and next_s < end - 1e-6:
                sample()
                next_s += sample_every_s
        sample()
        sfh.close()
        tot = srv.totals()
        counters = [(sl.last_stats or {}).get("c", {}) for sl in srv.slots]
    first, last = samples[0], samples[-1]
    window = last["t"] - first["t"]
    lw_start = next(s for s in samples if s["t"] >= last["t"] - LAST_WINDOW_S - 1e-6)
    a, b = first["fact_sums"], last["fact_sums"]
    n_facts = b["factDecisions"] - a["factDecisions"]
    n_enc = last["encoded"] - first["encoded"]
    dps = (last["encoded"] - first["encoded"]) / window
    last_w = _rate(lw_start, last, "encoded")
    power, thermal = _env(env.records)
    f = FROZEN["f"]
    result = {
        "decisions_per_s": dps,
        "last_window_per_s": last_w,
        "last_window_s": last["t"] - lw_start["t"],
        "all_decisions_per_s": (last["decisions"] - first["decisions"]) / window,
        "fact_decisions_per_s": (last["fact_decisions"] - first["fact_decisions"]) / window,
        "encode_us_per_decision": (last["encode_ns"] - first["encode_ns"]) / 1000 / n_enc if n_enc else None,
        "facts_us_per_decision": (b["ns"]["total"] - a["ns"]["total"]) / 1000 / n_facts if n_facts else None,
        "fact_cost_split_us": {k: (b["ns"][k] - a["ns"][k]) / 1000 / n_facts if n_facts else None
                               for k in ("stateRead", "modifiers", "rolls", "probabilities", "narrowing", "send")},
        "f": f,
        "passes_f": bool(formal and dps >= f and last_w is not None and last_w >= f),
        "formal": formal,
        "workers": workers,
        "frozen_workers": FROZEN["workers"],
        "caching": False,
        "facts_mode": mode,
        "rules": rules,
        "power": power,
        "thermal": thermal,
        "start_thermal": thermal[0]["state"] if thermal else None,
        "encoder_schema_version": schema.SCHEMA_VERSION,
        "games": last["games"] - first["games"],
        "fact_errors": b["factErrors"],
        "narrowing_errors": b["narrowingErrors"],
        "deaths": tot["deaths"],
        "ends": tot["ends"],
        "missing_obs4": policy.missing,
        "worker_counters": counters,
        "settings": {**st, "workers": workers},
        "operating_point": dict(OPERATING_POINT),
        "duration_s": duration_s,
        "warmup_s": warmup_s,
        "window_s": window,
        "setup_s": setup_s,
        "seed": int(seed),
        "out_dir": str(out),
    }
    if prog:
        prog.close(last["encoded"], mismatches=0, errors=b["factErrors"] + b["narrowingErrors"] + tot["deaths"])
    with open(out / "result.json", "w") as fh:
        json.dump(result, fh, indent=1, default=str)
    return result


def main(argv=None) -> None:
    import argparse

    ap = argparse.ArgumentParser(description="Check 4.16 bench: simulator + facts + Phase 4 encoder")
    ap.add_argument("--duration-s", type=float, default=600)
    ap.add_argument("--workers", type=int, default=FROZEN["workers"])
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--warmup-s", type=float, default=0)
    ap.add_argument("--out-dir", required=True)
    a = ap.parse_args(argv)
    r = run(a.duration_s, a.workers, a.seed, a.out_dir, warmup_s=a.warmup_s)
    keys = ("decisions_per_s", "last_window_per_s", "all_decisions_per_s", "encode_us_per_decision",
            "facts_us_per_decision", "fact_cost_split_us", "workers", "formal", "passes_f", "start_thermal", "deaths",
            "fact_errors", "out_dir")
    print(json.dumps({k: r[k] for k in keys}, indent=1, default=str))


if __name__ == "__main__":
    main()
