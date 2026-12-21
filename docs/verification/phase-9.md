# Phase 9 verification report: soak test and launch readiness

**Status: built, not run.** The code and its tests are in place (branch `wip/phase-9`); the 8-hour soak runs in the
combined formal run's long-run block (user decision 2026-12-21, "Combine into the soak"). Every result section below
is empty until then. Design: [phase-9-design.md](phase-9-design.md).

## What this phase is for (in plain English)

The final run trains for weeks on a fanless laptop. Some problems only show after hours: memory that creeps up, a
machine that slows as it heats, a disk that fills, a rare crash. Phase 9 runs the exact final setup for 8 hours,
measures all of that every minute, kills the trainer and a game worker on purpose to see the run heal itself, and
checks the run is still learning at the end. Since 2026-12-21 the same soak also judges the league run (6.8), kill
and resume (7.2) and monitoring (7.8a), which were three separate multi-hour runs before. Then the project is cleaned,
the final configuration is fixed with its hash, and the launch command is checked with a dry run.

## Goals (from implementation-plan.md, Phase 9)

| Check | Pass mark | Judged from |
|---|---|---|
| 9.1 Stays up | 0 unrecovered failures; unplanned restarts ≤ 2, each explained; every not-a-number trigger explained | supervisor.jsonl, kills.jsonl, soak/explanations.json |
| 9.2 Throughput holds | final hour ≥ 85% of hour 2; no hour < 75% of hour 2; hour 2 ≥ 214 decisions/s, the 5.3a bar (user decision 2026-12-21; was 0.70 × E₀ = 456.12). The same hour also judges 5.3a–c (user decision 2026-12-21, docs/decisions.md "5.3 judged from the soak's hour 2") | samples.jsonl: training-time decisions/s |
| 9.3 No memory leak | slope over the last 6 h < 50 MB/h; peak < 12 GB; swap growth < 1 GB; never "critical" | samples.jsonl: per-process RSS, swap, pressure |
| 9.4 Heat | thermal reading every minute; minimum speed limit recorded; pass by 9.2 | samples.jsonl: thermal |
| 9.5 Disk | growth within ±25% of 7.7d; 30-day projection < 25 GB | samples.jsonl: run folder size; Phase 7's 7.7d (`--rejudge --only 9.5`) |
| 9.6 Recovery under real load | both planned kills recover; work lost ≤ 10 min; counters consistent | kills.jsonl, resumes.jsonl, league.json, games.jsonl, metrics |
| 9.7 Gate and league live | ≥ 3 gate checks with full records; V1 promoted with a rating; yardsticks for every snapshot | league.json |
| 9.8 Learning on the full pool | ≥ 70% vs random, 1,000 games, trimmed | final-eval.json |
| 9.9 Projection | games/day, checks/day, time per check, rating and top-choice games per promotion, draw+cap rate, disk/day | league.json, 9.5 |
| 9.10 Clean start | runs/ empty, no models, kept tables match, final configuration + hash committed, launch dry run passes | `verify phase-9 --clean-start` after cleanup |
| 9.11 Runs as the rules chose | configuration field by field = the final file (seed aside); start record; per-worker readback | run-config.json, start-record.json, worker-readback.json (**not built**, see below) |
| 9.12 Cached facts identical | caching off: the configuration says so and no cache code was loaded | run-config.json, audit |
| 6.6a, 6.8, 6.13d, 6.15e | Phase 6's marks on the soak's league (≥ 3 promotions, V3 above V0, 100% on schedule); 6.15e also the scripted interrupted-check test | league.json, games.jsonl |
| 7.2a–d | Phase 7's marks on the soak's trainer kill (≥ 1 gate check after the resume) and the scripted-trainer rows | resumes.jsonl, league.json, metrics |
| 7.8a | every series present, no gap but the planned restart's, start record equal | metrics/, start-record.json |

## How to run it

```
python -m vespasian.verify phase-9                         # the formal soak (8 h, alone on the machine)
python -m vespasian.verify phase-9 --rejudge --only 9.5    # after Phase 7's formal call has measured 7.7d
python -m vespasian.ops.cleanstart --cleanup               # lists runs/'s contents; add --confirm to remove them
python -m vespasian.ops.launch --finalize --k K --ppo-confirmed   # draws the run seed, stamps builds, hashes
python -m vespasian.verify phase-9 --clean-start           # 9.10
python -m vespasian.verify phase-9 --dev --scripted        # 40-s scripted variant (information only)
```

Formal order (design note): Phases 3–8 non-K checks → 5.5 → 5.10/5.11 → 6.9 alone → **the soak** → Phase 7 formal
(7.3d and the 15-minute run start from the soak's saved copy) and the rest of Phase 6 → `--rejudge --only 9.5` →
cleanup → finalize → `--clean-start` → launch readiness.

## Before the soak can start

- K fixed by 5.11 and written into `config/final-run-config.json`; the PPO set that passed 5.5 and 5.10 written in;
  the encoder build re-stamped after the last hunt fix. The formal call refuses while anything but the run seed is
  unconfirmed.
- On mains; the machine otherwise idle (the soak is alone on the machine, like every timing run).

## Not built (named)

- Nothing named. (9.11's per-worker readback, listed here before, is built: `engine/src/readback.js`, merged by the
  driver into `runs/phase-9/soak/worker-readback.json`. The soak's extension for 6.8 is built: decisions.md "The soak
  runs on until V3 for 6.8".)

## Tests written before the code

`tests/phase9/`: thresholds pinned to the plan (`test_thresholds9.py`); the analysis on synthetic logs — a planted
leak (100 MB/h) and a planted slowdown (60% from hour 6) flagged, clean logs passing, plus planted swap growth,
critical pressure, a thermal gap, unplanned crashes, a missing or slow kill recovery, broken counters, a missing
final evaluation (`test_soak_analysis.py`, `synth9.py`); the driver's parsers, kill timing and recovery rules and a
40-s scripted soak end to end under the supervisor (`test_soakrun.py`); the heartbeat's decision counter, resume
records and the supervisor's run arguments (`test_run_hooks9.py`); 9.10 and the launch command on a planted project
(`test_cleanstart.py`); the moved checks in Phases 6 and 7 (`test_moved_checks.py`); the verify command
(`test_verify_cli9.py`).

## Development results (2026-12-21; information, not formal)

`verify phase-9 --dev --scripted` (the scripted trainer and player, one process, 40 s, an "hour" = 5 s; 57 s in all):
the supervisor started the run with the witness limit; the watcher sampled 41 times, killed the run's trainer at 12 s,
saw the new session resume after 9.9 s from the checkpoint written 0.03 s before the kill (0 field differences),
and stopped the supervisor at 40 s. 9.1, 9.9, 9.12, 6.13d, 6.15e and 7.2a–d passed. The rest failed as expected at
this size or in this variant: no Node worker to kill (9.6), no final evaluation and no calculator build in a scripted
run (9.8, 9.11), 9.11's readback not built, no 7.7d rate yet (9.5), sub-second "hours" (9.2–9.4, 7.8a), development
gate counts without top-choice games (6.6a, 9.7), V3 not above V0 with a scripted player (6.8). It found one bug in
9.6, fixed with a test: a resumed run's "start" heartbeats (0 updates, before its restore) were read as updates going
back.

The engine development profile (`--dev` without `--scripted`) was not run: the bridge is frozen at 8 Node workers
and the machine was running the combined bug hunt.

## Soak attempts

| Attempt | Run seed | Started | Ended | Result | What failed | Fix |
|---|---|---|---|---|---|---|
| 1 | | | | | | |

## Results (filled from runs/phase-9/verify.json)

| Check | Status | Measured |
|---|---|---|
| 9.1 | | |
| 9.2 | | |
| 9.3 | | |
| 9.4 | | |
| 9.5 | | |
| 9.6 | | |
| 9.7 | | |
| 9.8 | | |
| 9.9 | | |
| 9.10 | | |
| 9.11 | | |
| 9.12 | | |
| 6.6a, 6.8, 6.13d, 6.15e | | |
| 7.2a–d, 7.8a | | |

### Hour by hour (9.2, 9.3, 9.4)

| Hour | Training decisions/s | Wall decisions/s | Memory (GB) | Swap (GB) | Thermal | Speed limit |
|---|---|---|---|---|---|---|
| 1–8 | | | | | | |

### Restarts and explanations (9.1)

| Time | Planned? | Why |
|---|---|---|

### Projection for the final run (9.9)

| Item | Value |
|---|---|
| Games per day | |
| Gate checks per day | |
| Time per check | |
| Rating games per promotion | |
| Top-choice games per promotion | |
| Draw and cap rate | |
| Disk per day | |

## Exit criteria and cleanup

All rows pass; this report and [launch-readiness.md](launch-readiness.md) committed. Cleanup: everything under
`runs/`; no leftover processes. The final run starts from fresh random weights, not from the soak [C25].
