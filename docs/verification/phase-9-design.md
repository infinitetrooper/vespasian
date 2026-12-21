# Phase 9 design: one soak run judges 9.1–9.12, 6.8 (with 6.6a, 6.13d, 6.15e), 7.2 and 7.8a

Written before the Phase 9 code (branch `wip/phase-9`, built alongside the combined Phases 4–8 bug hunt). It records how
the user's decision of 2026-12-21, **"Combine into the soak"**, is built: 6.8 (the 3-hour league run, with its riders
6.6a, 6.13d and 6.15e), 7.2 (kill and resume) and 7.8a (monitoring) are judged from the Phase 9 8-hour soak in the
exact final configuration instead of three separate multi-hour training runs. Each call settled here is logged in
`docs/decisions.md` ("Made during build", block "Phase 9"). Questions that could go either way are listed at the end.

## The soak run

- **What runs.** `python -m vespasian.verify phase-9` (formal) writes `runs/phase-9/soak/run/run-config.json`: the
  committed final run configuration (`config/final-run-config.json`) with only `run_seed` replaced by the soak's own
  seed (derived from the call's run seed). It starts the run **under the supervisor** (`python -m
  vespasian.ops.supervisor RUN_DIR`), exactly as the final run starts, from random weights, for **8 hours of wall
  clock** [A2]. Two verify-only limits are passed to the run as command-line flags (never in the configuration or its
  hash, as 7.2's and 7.3d's runs already do): `--witness` (a witness of the 7.2 fields beside every rolling
  checkpoint; the run compares it field by field when it resumes) and `--save-before-gate DIR` (the copy 7.3d and
  Phase 7's 15-minute run start from).
- **The watcher** (the verify process, `vespasian/ops/soakrun.py`) samples every 60 s into `soak/samples.jsonl`: the
  heartbeat (phase, session, updates, decisions, games done in a check), resident memory of every process the run
  names (run, learner, each Node worker), swap used, the memory-pressure level, `pmset -g therm` (speed limit when
  reported) and the thermal state, power source, and the run folder's size (the project size comes from the run's own
  10-minute disk samples). It makes the two planned kills of 9.6, stops the run at 8 h (SIGTERM to the supervisor,
  which stops the run's process group), then plays 9.8's final evaluation.
- **9.6's two kills** (only ever at processes the watcher's own supervisor started, through
  `procs.kill_descendant`):
  1. **A Node worker during a gate check**: in the soak's first gate check (about hour 2), once the saved copy exists
     and the check has played at least one game; the worker is drawn with the soak's seed.
  2. **The trainer at about hour 4**: the first moment at or after 4 h of soak time with the run training (heartbeat
     phase `train`). The learner's death ends the run as a crash; the supervisor restarts it and it resumes from the
     newest rolling checkpoint.
- **Final evaluation (9.8).** After the stop, the newest rolling checkpoint's learner weights play 1,000 games against
  the random bot (500 team-swapped pairs, trimmed sampling) on the "final" schedule (index 0) of the soak's run seed.
- **Development profile** (`phase-9 --dev`, for the hunt): the same driver on Phase 6's development run configuration
  (tiny model on the CPU in lockstep, top-25 pool, K = 2, one game in flight), a soak of a few minutes with both kills
  at the same fractions of its length, samples every 5 s and "hours" of 1/8 of its length. Marks that only make sense
  at full scale are information only in a development call (as in Phases 6 and 7). A scripted variant (scripted
  trainer and player, no Node workers) exists for the fast tests.

## How each check is judged from the soak

All pass marks are the plan's; nothing is loosened. Where the bigger run changes what a mark is measured on, it is
said here.

| Check | Judged from | Pass mark | Notes |
|---|---|---|---|
| 9.1 Stays up | supervisor.jsonl, the kill log, alerts, the trainer's not-a-number guard files | 0 unrecovered failures; unplanned restarts ≤ 2, each explained; every not-a-number trigger explained | A restart within 120 s after a planned kill is planned, not counted. An explanation is a line in `soak/explanations.json` written when the report is drafted; an unexplained restart or trigger leaves 9.1 failing. |
| 9.2 Throughput holds | heartbeat samples (decisions counter, phase) | final hour ≥ 85% of hour 2; no hour < 75% of hour 2; hour 2 ≥ 214 (= 5.3a, user decision 2026-12-21; was 0.70 × E₀) | Each hour's rate is decisions per second **of training time**: minutes in a gate check (training pauses by design [A8]) and the restart after a planned kill are left out, as 7.6's throughput norm already does and as E₀ was measured. The wall-clock rate is reported beside it. |
| 9.3 No memory leak | per-process memory samples, swap, pressure level | slope over the last 6 h < 50 MB/h; peak < 12 GB; swap growth < 1 GB; pressure never critical | Total = the run's processes summed. The slope is one least-squares slope with a separate level per run session (the planned trainer kill restarts the run at hour 4), each session's first 15 minutes left out (loading); the plain single-line slope is reported beside it. |
| 9.4 Heat | thermal samples | logged every minute (no gap over 2 min outside a planned restart); minimum speed limit recorded; pass/fail by 9.2 | `pmset -g therm` reports no speed limit on this Mac (Phase 0); the thermal state is the reading then. |
| 9.5 Disk | the run folder's size samples; Phase 7's 7.7d rate | growth within ± 25% of Phase 7's rate; 30-day projection < 25 GB | The run folder's growth, not the project's: the saved copy 7.3d needs is written into the project during the soak and is not run growth. Phase 7's 7.7d now comes from its 15-minute run on the soak's copy, so 9.5 is judged after that run (`phase-9 --rejudge`). |
| 9.6 Recovery under real load | the kill log, heartbeats, roles, the resume record, league.json, games.jsonl | both recover automatically; work lost ≤ 10 min; counters consistent | Work lost for the trainer kill = kill time − the resumed checkpoint's time. A Node worker replaced inside the session loses no checkpointed work. Consistent = updates resume at the checkpoint's count, no version gap or duplicate, no gate game counted twice (7.3's `gate_integrity`), loss steps without a gap. |
| 9.7 Gate and league live | league.json | ≥ 3 checks with full records; V1 promoted with a rating; yardsticks for every snapshot | |
| 9.8 Learning on the full pool | the final evaluation | ≥ 70% vs random (1,000 games, trimmed) | |
| 9.9 Projection | the soak's counters | games/day, checks/day, time per check, rating + top-choice games per promotion, draw and cap rate, disk/day stated | |
| 9.10 Clean start | `python -m vespasian.ops.cleanstart` after cleanup | as the plan | Run after cleanup; prints JSON, writes nothing (like the other phases' exit checks). |
| 9.11 Runs as the rules chose | the configuration, the start record, each worker's readback (`soak/worker-readback.json`: format id from running battles, calculator build, manifest check, non-Rust damage calls, Smogon's calculator) | field by field | |
| 9.12 Cached facts | the configuration and the cache audit | caching off: said, no cache code loaded | |
| **6.8** | league.json of the soak (`loop.judge_6_8`) | ≥ 3 promotions (V1–V3), complete records, versions without gaps or duplicates, V3 above V0 against random; plus 6.11's optimiser state after every promotion | **Measured on the whole 8-h soak at the real K on the full pool** (user decision), instead of ≤ 3 h at a 15-minute K on the top 25. See question 1. |
| **6.6a** | the soak's checks and records | every snapshot's two yardsticks, 1,000 games each, trimmed; top-choice games for every promoted version | |
| **6.13d** | the soak's ratings | every promoted version rated; V3 above V0 | Needs V3, as 6.8. |
| **6.15e** | the soak's games.jsonl, plus Phase 6's scripted interrupted-check test | 100% of logged gate, yardstick and rating games on their schedule; an interrupted check replays its schedule from the start | The scripted part (cheap, no engine) moves with the check so 6.15e is judged in one place. If the Node-worker kill makes the run replay a check, that replay is checked too. |
| **7.2a–d** | Phase 7's scripted-trainer rows (run in the phase-9 call) + the soak's trainer kill and resume | field by field equal; work lost ≤ 600 s; no version gap or duplicate; loss steps without a gap; at least one gate check committed after the resume | **7.2's kill is 9.6's trainer kill** (see below). |
| **7.8a** | the soak folder (`monitor.judge_7_8`) | every series has data and no gap; the start record equals the configuration | A time-series gap that a planned restart explains (it starts no earlier than 2 samples before a planned kill and ends within 2 samples after that kill's recovery) is not a monitoring gap. |

### 7.2: one kill serves 7.2 and 9.6

7.2 needs a kill, a resume and one gate cycle after it. 9.6's trainer kill at about hour 4 fits: it comes far beyond
7.2's 50 updates, the run resumes from a rolling checkpoint written by the same process that 7.2 describes, and with
K ≈ 2 h the soak's next gate check (about hour 6) is the "one gate cycle after the resume". So no second kill is
added: a separate 7.2 kill would only add a restart to the soak's memory and throughput windows. The difference from
Phase 7's own run (a kill of the whole process group, then a resume in the verify process) is only the process
killed; what 7.2 judges (the restored fields, work lost, versions, metrics) is read the same way. If the soak commits
no gate check after the resume, 7.2a fails.

### 7.3d and the 15-minute run: the copy comes from the soak

The soak passes `--save-before-gate runs/phase-9/soak/saved-before-gate`. Its first gate check (about hour 2)
writes the copy, as 7.2's run did before. After the soak, Phase 7's formal call takes that copy
(`phase7.saved_before_gate()` reads it, checks its identity, and fails loudly if it is missing; it never starts the
multi-hour 7.2 run formally): 7.3d's 5 gate-runner trials and Phase 7's 15-minute run start from copies of it.
Development calls of Phase 7 keep their own short 7.2 run as the source.

**Does 7.8 still need its own run?** 7.8a no: it is judged on the soak. The 15-minute run stays for 7.7d (the disk
growth rate that 9.5 compares the soak against: measured on the soak itself the comparison would be empty), 7.8b and
7.8c, which come with it at no extra cost. Its own 7.8a numbers are not judged (Phase 7 marks 7.8a "judged in
phase-9").

### 6.8: the soak's league

6.8's run is replaced by the soak's league: the same loop, the same records, judged by `loop.judge_6_8` with its
pass marks. The ≤ 3 h length, the reduced pool and the 15-minute K described how to get 3 promotions quickly in a
separate run; the soak runs the real K and the full pool, so the promotions come at about hours 2, 4 and 6.

### The extension for 6.8

At 8 h the watcher does not stop the run. It copies `league.json` to `soak/league-8h.json` and the newest valid
rolling checkpoint to `soak/at-8h/rolling`, then keeps sampling until V3 is in the league or 2 more gate checks have
finished (or another 8 h passed: a stalled run), and stops the supervisor. `summary.json` records `ended_at_8h` and
`extension` {checks_at_8h, checks_added, ended_because: v3 | cap | time | run_exited_N, extension_s}. The analysis cuts
everything 9.x reads at the mark (`soak.first_window`); 9.8 evaluates the 8-hour checkpoint copy; 6.8 reads the whole
league and names the cap when it fails there. No kill happens in the extension.

### Kills and timing interplay

- The Node-worker kill is in gate check 1 (training is paused: no effect on 9.2's training-time rates; the copy is
  already written).
- The trainer kill is at about hour 4 during training: its restart is the only planned gap in the time series
  (7.8a, 9.4), it splits memory into two sessions (9.3), and it is 7.2's resume. It is not counted by 9.1.
- 9.3's window (hours 2–8) contains the restart; 9.2's hour 2 (the baseline) contains neither kill.

## Formal order (amends the plan's "the soak waits for Phases 4–7")

The soak no longer waits for Phases 4–7 to pass in full: it runs in the combined formal run's long-run block.

1. Phase 3–8 formal checks that need neither K nor the soak (in the combined formal run).
2. 5.5 (learning proof) → 5.10 (full-pool check; 5.11 records K).
3. 6.9 (gate cost, timed, started cool and alone; needs K).
4. **The soak** (`verify phase-9`, alone on the machine): 9.1–9.4, 9.6–9.9, 9.11, 9.12, 6.8, 6.6a, 6.13d, 6.15e,
   7.2a–d, 7.8a.
5. Phase 7's formal call (7.3 from the soak's copy, the 15-minute run for 7.7d/7.8b/7.8c, the rest) and Phase 6's
   remaining formal checks (6.3, ...). Phases 6 and 7 report 6.6a, 6.8, 6.13d, 6.15e, 7.2a–d and 7.8a as
   "judged in phase-9".
6. `verify phase-9 --rejudge --only 9.5` (after 7.7d exists; reads the kept soak folder, never runs it again).
7. Cleanup, then `verify phase-9 --clean-start` (9.10) and the launch-readiness report.

If the soak finds a problem, the soak's rule applies (up to 3 attempts, the soak re-run in full after the fix) and the
checks it judges re-run with it.

## Questions for the user (built with the default shown; not blocking)

1. **6.8 needs 3 promotions inside the 8-h soak.** At the real K (about 2 h of training per check) the soak reaches
   about 3 gate checks, so 6.8 and 6.13d pass only if all three promote. Early in training that is likely, but not
   certain; a miss fails 6.8 and costs a full 8-h soak attempt. **Decided 2026-12-21 (orchestrator, overnight on the
   user's instruction; decisions.md "The soak runs on until V3 for 6.8")**: the same run continues past 8 h until V3,
   at most 2 further gate checks; 9.x, 7.2 and 7.8a are judged on the first 8 h only; 6.8 and riders on the whole run.
   See "The extension for 6.8".
