# Phase 7 verification report: around-the-clock robustness

Branch `wip/phase-7`, worktree `.cache/worktrees/p7` (made from `wip/phase-6` at 0c175cf). This document is the plan for Phase 7 (loop steps 1-4) and, later, its report.

## How this phase is being built (read this first)

- **It is built ahead, alongside Phase 3's formal run.** The user decided on 2026-12-18 ("yes, start both tracks") that later phases are built while Phase 3's clean formal verify run uses the main checkout and all 8 cores (until about 19 December). Track 2 builds Phase 6, then this phase. Code and unit tests are written now; the formal checks and the proof runs come later, one after another.
- **What that means for this phase:**
  - all Phase 7 work happens in its own git worktree (`.cache/worktrees/p7`, branch `wip/phase-7`) and never touches the main checkout or Phase 3's worktree `.cache/worktrees/p3-fix-dwb`;
  - every test or run uses **at most 2 processes**, and **at most 1 for anything that runs over a minute**;
  - before any command with more than a few seconds of CPU or GPU work, the build checks that no `runs/QUIET-*` file exists in the main checkout and that no Phase 3 speed-check program is running, and waits (polling every 60 s) until both are clear twice in a row;
  - **no formal Phase 7 check runs now**, and neither do the proof-of-concept runs (the plan's "short runs of minutes each; about 2 h in total", including 7.8's 15-minute monitoring run). Development runs use small counts (each at most about 10 minutes) on registered development seeds. Timings measured now (recovery seconds, checkpoint write times) are information only: the machine is loaded.
- **Kills are only ever aimed at processes this phase started.** Every kill in 7.1 and 7.3 goes to a process the test started itself, by its own pid or its own process group, after checking that the target descends from the test's own child (`procs.kill_descendant` refuses anything else). The plan's cleanup line "`pgrep` returns nothing" is replaced by a scoped check: every pid Phase 7 starts is recorded in `runs/phase-7/pids.jsonl`, and the exit check confirms none of those is still alive. No global `pgrep` is used, because Phase 3's formal run and other agents' processes must never be touched or counted (named exception below).
- **Phase 5's trainer is in since integration step 2** (2026-12-18). Phase 7 was first built on Phase 6's league loop with a **stand-in** trainer (Phase 2's actor, PPO trainer and 8 Node workers in one Python process), through the loop's Trainer protocol. `wip/phase-6` (which by then carried Phase 5 and Phase 6's own swap to Phase 5's model and trainer) was merged in and the stand-in was removed: the run command now trains with Phase 5's training system (`vespasian/league/trainer5.py`): the actor (which answers every training decision) and the league's evaluation games in the run's main process, the learner in its own process. So 7.3's "inference" and "gate runner" are the run's main process and "trainer" is the learner's process. See "Integration step 2" below.
- **The launchd helper (7.10) is written and checked with `plutil -lint` only.** It is never installed or loaded, and nothing in this phase runs `launchctl`.
- **Caching is off.** Phase 3 decided (check 3.18, "caching not needed; not built") that fact caching is not needed: U12 moved fact assembly into Rust and 3.7 reached F uncached. So 7.11's audit of cached facts has nothing to audit. The run configuration says `"caching": "off"`, a configuration asking for `"on"` is refused, no cache code exists or is loaded (asserted), and `status` says so. 7.11's caching-on rows are reported "not applicable" (named exception below).
- **Development seeds** are registered by appending `{"run_seed": N, "purpose": "...", "time": <unix>}` to the main checkout's `runs/phase-7/seeds-dev.jsonl` (created if missing; append only), as well as this worktree's own `runs/phase-7/seeds-dev.jsonl`, so the formal run never reuses them. Development data stays under this worktree's `runs/phase-7/` (git-ignored). Simulated files (7.1's checkpoints, 7.7's 50 snapshots and the disk-cap cases) are written only under this worktree's `runs/phase-7/` or a test's temporary folder.
- **Model per step** (user decision 2026-12-15): 7.5 (alert files and the code search), 7.8 (monitoring and `status`) and 7.10 (the launchd file) are Sonnet work; 7.1, 7.2, 7.3 and 7.11 are Opus work; 7.4, 7.6, 7.7 and 7.9 stay Opus (the plan's default when the user has not said otherwise).
- **Numbers.** The plan's numbers are kept exactly: 20 kill-during-write trials, 3 rolling checkpoints, 50 updates before the kill, a 10-minute checkpoint interval, 60 s recovery in 5 of 5 trials per process, 5 crashes in 10 minutes, 50% of the norm for 15 minutes, 50 snapshots with 10 promotions, the 50 GB cap and the 10 GB free-disk floor, full logs for 1 in 1,000 training games and 20 games per gate check, a 15-minute monitoring run, draw rate above 1%, discarded games above 0.1%, the 3rd not-a-number in a day, 1 in 1,000 ± 10% audited decisions over 1,000,000. They are all in `vespasian/verify/thresholds7.py`, pinned by `tests/phase7/test_thresholds7.py`. Frozen settings (format, Showdown commit, 8 workers, TCP loopback, full load, 2 PPO passes, the 150-turn cap, draw = 0.5) are read from `vespasian/config.py`.

## What this phase is for (in plain English)

The final training run lasts weeks. This phase makes sure it survives the things that go wrong over weeks, and proves it:

1. **Saving progress safely** (7.1, 7.2, 7.9): every 10 minutes the run saves everything it needs to carry on (the model, the optimiser, the league, every counter and schedule) into a "rolling checkpoint". A checkpoint is written to a temporary file and only then renamed into place, with a checksum beside it, so a crash in the middle of writing can never leave a broken file that gets loaded. The last 3 are kept. After a crash, the run picks up from the newest good one with every field exactly as it was, losing at most 10 minutes of training. One configuration file drives the run, and its fingerprint (a hash) is stamped into every checkpoint so the run cannot silently resume under different settings.
2. **Surviving crashes** (7.3, 7.4): any process can be killed at any moment (a game worker, the model, the trainer, the gate check) and the run recovers by itself within a minute. A small "supervisor" program starts the run and restarts it after a crash, waiting a little longer each time, and gives up with an alert file after 5 crashes in 10 minutes (something is then badly wrong and restarting would not help).
3. **Telling the user what happened** (7.5, 7.6, 7.8): nothing pops up and nothing keeps the Mac awake (the user decided that is their side). Every stop and every warning is a small file in the run's `alerts/` folder and a line in the `status` command, which prints one screen with the current version, its rating, the last gate result, the plateau count, the learning rate with its KL and last change, rollbacks, throughput, the latest weekly report and any alerts. A drop in speed to below half of normal for 15 minutes is one such alert.
4. **Not filling the disk** (7.7): only the files the user agreed to keep are kept (every promoted version, the last 3 rolling checkpoints, all results and metrics, a sample of full game logs). If the project folder reaches 50 GB, or the disk has less than 10 GB free, the run saves a checkpoint, writes an alert and stops cleanly, ready to resume.
5. **Restarting after a reboot** (7.10): a ready-made launchd file that would start the supervisor when the user logs in. It is provided with a one-line install command, but not installed: the user decides.

## Goals (copied from implementation-plan.md, Phase 7)

**Risk retired:** a multi-week run dying from a crash, a corrupted checkpoint or a full disk. Sleep, battery, heat, notifications and backup are the user's side and nothing is built for them **[A12, C26]**.

**Depends on:** Phase 6; A11, A13, A14; C21, C22, C26; B7 amended.

| Goal | Verification (pass/fail), as the plan writes it |
|---|---|
| 7.1 Checkpoints can't be corrupted | `kill -9` at random moments during checkpoint writing, 20 trials: every restart loads a valid checkpoint (checksum verified). The last 3 rolling checkpoints are kept. |
| 7.2 **Resume restores everything** | Run 50 updates, kill, resume: model, optimiser state, update count, league, gate history, plateau count, the current (adapted) learning rate and the exploration bonus, the count of consecutive below-45% checks, the not-a-number guard's count, ratings and reference versions, the weekly-report schedule, opponent-choice statistics, yardstick history and run configuration hash all restored (compared field by field). Work lost ≤ one checkpoint interval **[A11: 10 min]**. No duplicated or skipped version numbers. Metrics continue without a gap in step numbers. (Verify: after the resume the run plays one more gate cycle, so the gate fires and acts once after the kill; user decision 2026-12-20.) |
| 7.3 Any process can die | `kill -9` of each in turn (a Node worker, the inference process, the trainer, and the gate runner mid-check): automatic recovery within 60 s, 5 of 5 trials each. An interrupted gate check restarts from zero; no game is counted twice. (Verify: each gate-runner trial starts from a copy of a run folder saved just before its first gate check; user decision 2026-12-20.) |
| 7.4 Supervisor behaves | Restarts with back-off; after 5 crashes in 10 minutes it stops and writes an alert file (tested with a deliberately crashing child). |
| 7.5 Stops and alerts are files and `status` only **[C26]** | Each stop or alert (crash loop, disk cap, low free disk, plateau, throughput drop, draw rate above 1%, discarded games above 0.1%, third not-a-number in a day, a cached fact that differs from its uncached recompute **[B7 amended]**) writes an alert file and appears in `status` (one injected case each, all pass). Nothing else is built: the code contains no keep-awake command, no notification call and no backup or copy outside the project folder (automated search of the code, 0 hits). |
| 7.6 Throughput alert | A throughput drop below 50% of the rolling norm for 15 minutes raises a logged alert, visible in `status` (monitoring only; nothing is paused or changed). |
| 7.7 Disk policy | Simulated 50 snapshots with 10 promotions: exactly the files in **[A13]** remain (every promoted version, the last 3 rolling checkpoints, all gate, yardstick and rating results and metrics, full logs for 1 in 1,000 training games and 20 games per gate check; failed snapshots deleted), plus the current best version's optimiser state **[C22]**. Injected "project disk use ≥ 50 GB" (the cap) and "free disk < 10 GB": clean pause, resumable. Measured disk growth per training hour is in the report, with a projection of how long the 50 GB cap lasts. |
| 7.8 Monitoring | After a 15-minute run every series has data: gate results, yardstick win rates, rating, losses, opponent-prediction accuracy, decisions per second, games per day, draw and cap rate, memory, thermal reading. The run's operating point, worker count and transport are logged at start and equal the configured ones **[B5, B8]**. A one-screen `status` command prints the current version and its rating, last gate result, plateau count, learning rate with its KL and last change, rollbacks, throughput, the latest weekly report and any alert. (Verify: the 15-minute run starts from a copy of a run folder saved just before its first gate check; user decision 2026-12-20.) |
| 7.9 One frozen run configuration | A single configuration file drives the run; its hash (lock files included) is stamped into every checkpoint; resuming with a different hash is refused unless explicitly overridden, which starts a new numbered segment in the run history. |
| 7.10 Reboot helper provided, not installed | A launchd agent file and a one-line install command exist and pass a syntax check (`plutil -lint`). Nothing is installed **[A11]**. |
| 7.11 Cached facts are audited during training **[B7 amended]** | Applies when caching is on (3.18). During training, **1 in 1,000 decisions** has every fact recomputed uncached inside the worker and compared bit for bit with what the model was given. The decisions are chosen by a seeded draw that doesn't depend on the game. Measured rate over 1,000,000 decisions: 1 in 1,000 ± 10%. **Any difference stops the run**: a clean halt, resumable, nothing deleted, an alert file and a `status` line, with the full input of the differing decision saved so it can be reproduced. Tested with a planted wrong cache entry: the run stops at the first audited decision that reads it, 5 of 5, and the saved input reproduces the difference. The supervisor does not restart a run stopped this way (tested). The audit count and the count of differences (must be 0) are in `status`, the weekly report and every checkpoint. If caching is off, the run configuration says "caching off", no cache code is loaded (asserted), and `status` says so. |

**Tests to write first (plan):** kill-during-write test; resume field-comparison test; kill matrix; supervisor back-off test; alert-file tests and the code search (7.5); injected disk-cap guard; throughput-alert test; retention test; monitoring smoke test; the planted-cache-error stop test (7.11).

**Proof-of-concept runs (plan):** short runs of minutes each; about 2 h in total.

**Exit criteria (plan):** all rows pass. **Cleanup (plan):** everything under `runs/phase-7/`; confirm no stray worker processes remain (`pgrep` returns nothing). **If it can't pass:** blocking; the soak test is meaningless without it.

## Every check

How each goal is verified. "Fast" = a test in `tests/phase7/` that runs in the fast suite (seconds, fixed test seeds). "Verify" = run by `python -m vespasian.verify phase-7` (formal: full counts, fresh seeds; `--dev`: small counts, registered development seeds). "When": **now** = built and run (fast tests and development counts) in this build; **on 5** = runs on Phase 5's real trainer, with its learner in its own process (since integration step 2; before it, these checks ran on a stand-in trainer, now removed); **formal** = the formal run, after Phase 3 has committed, this branch and Phase 5's are merged into `main`, and nothing timing-sensitive is running; **n/a** = not applicable while caching is off. Nothing is removed or loosened from the plan; added checks are marked "added".

| ID | What | Pass mark | Run by | When |
|---|---|---|---|---|
| 7.0a | (added) Frozen settings asserted by every run | the run configuration's `frozen` block equals `vespasian/config.py` (format, Showdown commit, 8 workers, TCP loopback, full load, 2 PPO passes, 150-turn cap, draw = 0.5); a configuration that differs is refused | fast + verify | now (dev), formal |
| 7.0b | (added) Fresh seeds | the formal run seed and every seed derived from it are in no development register (Phases 3, 4, 6, 7 and the one named by `VESPASIAN_DEV_SEED_REGISTER`) and are not a fast test's fixed seed: 0 overlaps | verify | formal |
| 7.0c | (added) Long runs are watched | a progress line at least every 60 s; no gap over 300 s in any job longer than 300 s (7.1a, 7.2a, 7.3, 7.8a) | verify | formal |
| 7.1a | `kill -9` at a random moment of a checkpoint write, 20 trials | every restart (a fresh process) loads a checkpoint whose sha256 equals its sidecar's; it is the one being written or the one before it; 20 of 20 | fast (5 trials) + verify (20) | now (dev, 20), formal |
| 7.1b | The last 3 rolling checkpoints are kept | after any number of writes (and after a failed write) exactly the 3 newest valid checkpoints remain; a sequence number is never reused; stray temporary files are removed | fast + verify | now (dev), formal |
| 7.2a | Resume restores every field | 50 updates, `kill -9`, resume: every field in thresholds7 "7.2" (model, optimiser, update count, league, gate history, plateau count, the adapted learning rate and the exploration bonus, below-45% streak, not-a-number guard, ratings and references, weekly-report schedule, opponent statistics, yardstick history, configuration hash) equals its value in the checkpoint resumed from, compared field by field: 0 differences. On the engine the resumed run then plays one more gate cycle (it ends after updates // K + 1 checks: the gate fires and acts once after the kill; user decision 2026-12-20, "One cycle") | fast (scripted trainer, real kill of a child) + verify | now (scripted; dev on 5), formal (on 5) |
| 7.2b | Work lost ≤ one checkpoint interval | training run time between the newest checkpoint and the kill ≤ 600 s; during training no two checkpoints are more than 600 s of run time apart (a gate check interrupted by a kill is replayed from its start by design, A14/6.15, and is not "work lost") | fast + verify | now (dev on 5), formal (on 5) |
| 7.2c | No duplicated or skipped version numbers | across kills and resumes the stored versions are V0..Vn exactly once each | fast + verify | now (dev on 5), formal (on 5) |
| 7.2d | Metrics continue without a gap in step numbers | for every update-keyed metric (losses, opponent-prediction accuracy), the steps after the resume continue from the checkpoint's step: no gap; a step logged by both sessions is counted once (the resumed session's line) | fast + verify | now (dev on 5), formal (on 5) |
| 7.3a | `kill -9` of a Node worker, 5 trials | the run keeps going (the bridge discards the worker's games and starts a new worker; a discarded gate game is replayed from its schedule entry) and progress advances within 60 s; 5 of 5 | verify (real run under the supervisor) | now (dev, 1 trial), formal |
| 7.3b | `kill -9` of the inference process, 5 trials | the supervisor restarts the run from the newest valid checkpoint and progress advances within 60 s; 5 of 5 | verify | now (dev, 1 trial, on 5), formal (on 5) |
| 7.3c | `kill -9` of the trainer, 5 trials | as 7.3b (the trainer is the learner's own process: its death ends the run as a crash) | verify | now (dev, 1 trial, on 5), formal (on 5) |
| 7.3d | `kill -9` of the gate runner mid-check, 5 trials | recovery within 60 s; the interrupted check is replayed from its first game with the next attempt number; in `games.jsonl` the committed attempt's games appear exactly once each (0 counted twice); `eval_games` equals the committed totals. Each trial starts from its own copy of the run folder 7.2's engine run saved just before its first gate check (the gate check starts at once instead of after K updates, about 2 h formally, against the trial's 1,800 s); each trial draws its own trial seed and its result names the saved copy (path, sha256) it started from (user decision 2026-12-20, "Start from a saved copy") | fast (harness on a fake run) + verify | now (dev, 1 trial), formal |
| 7.4a | Restarts with back-off | a crash (any exit other than 0 and 3, or a signal) is followed by a restart after 5, 10, 20, 40, then 60 s (capped); exit 0 and exit 3 (stopped on purpose) are never restarted; the supervisor's own process group cleanup leaves no child of the run alive | fast | now, formal |
| 7.4b | 5 crashes in 10 minutes stop it | with a deliberately crashing child: after the 5th crash inside 600 s the supervisor stops (exit 5), writes exactly one `crash_loop` alert file, and every process the child started is gone | fast + verify | now, formal |
| 7.5a | Every stop and alert is a file and a `status` line | one injected case each of crash loop, disk cap, low free disk, plateau, throughput drop, draw rate above 1%, discarded games above 0.1%, 3rd not-a-number in 24 h, cached-fact difference, a refused resume (added 2026-12-22): each writes one alert file in `alerts/` (stops: and the run exits 3, resumable, nothing deleted) and appears in `status`; 10 of 10 | fast + verify | now (dev), formal |
| 7.5b | No keep-awake, notification or backup code | an automated search of the product code finds 0 keep-awake commands, 0 notification calls and 0 backups or copies outside the project folder | fast + verify | now, formal |
| 7.6 | Throughput alert | decisions per second below 50% of the norm (median per-minute rate over the previous 2 h of training time) for every minute of 15 minutes of training time writes one `throughput_drop` alert, shown by `status`; exactly 50%, a 14-minute drop and paused minutes do not alert; nothing is paused or changed | fast + verify | now, formal |
| 7.7a | Retention after 50 snapshots with 10 promotions | exactly the files A13 keeps remain (every promoted version, the 3 newest rolling checkpoints, all gate, yardstick and rating results and metrics, full logs of the training games the seeded 1-in-1,000 draw picks and of the first 20 games against the best per gate check), plus the best version's optimiser state [C22]; failed snapshots and other optimiser states deleted | fast (simulated folder) + verify (the real loop with the scripted trainer) | now, formal |
| 7.7b | Disk cap (project use ≥ 50 GB) | injected measurement: a checkpoint is written, a `disk_cap` alert, exit 3, nothing deleted; the supervisor does not restart it; a restart while still over the cap is refused; with the cap cleared it resumes with every field restored (7.2a's comparison) | fast + verify | now, formal |
| 7.7c | Free disk < 10 GB | as 7.7b with `low_disk` | fast + verify | now, formal |
| 7.7d | Disk growth per training hour and the projection | measured from the project's disk use sampled every 10 minutes of a development run and of the soak; bytes per training hour and the days the 50 GB cap lasts at that rate are in this report and the weekly report | verify (report) | now (dev: information), formal (soak) |
| 7.8a | Every series has data after a 15-minute run | gate results, yardstick win rates, rating, losses, opponent-prediction accuracy, decisions per second, games per day, draw and cap rate, memory and thermal reading each have rows; no update/check/version gap; no time gap over 2 samples. The run starts from a copy of the run folder 7.2's engine run saved just before its first gate check (a fresh run trains K updates, about 2 h formally, before its first check, which 15 minutes never reach); its 15 minutes are run time counted from the copy's; time-sampled series are judged from the run's start (the copy's rows end before it), update-, check- and version-keyed series on the folder's rows, which the run continues; the result names the copy (path, sha256) (user decision 2026-12-20, "Start from a saved copy") | verify (proof run, 15 min) | now (dev, about 5 min), formal |
| 7.8b | One-screen `status` | `python -m vespasian.ops.status <run>` prints the version and its rating, last gate result, plateau count, learning rate with its KL and last change, rollbacks, throughput, the latest weekly report and any alert, plus "caching: off", in at most 40 lines of at most 100 characters | fast + verify | now, formal |
| 7.8c | Settings logged at start equal the configured ones | `start-record.json` holds the run's real operating point, worker count and transport (read from the live bridge, not from the configuration) and they equal the configuration [B5, B8] | fast + verify | now (dev), formal |
| 7.9a | One configuration file; its hash in every checkpoint | the run is driven by `run-config.json` only; its hash covers the file and the lock files (`uv.lock`, `pnpm-lock.yaml`, `calc/Cargo.lock`, `encoder/Cargo.lock`): changing any one changes the hash; every rolling checkpoint carries it | fast + verify | now, formal |
| 7.9b | A different hash is refused unless overridden | resuming under a different hash raises an error naming both hashes; with an explicit override (a reason) it continues and `run-history.json` gains segment n+1 with the new hash and the reason | fast + verify | now, formal |
| 7.10 | Reboot helper provided, not installed | `tools/launchd/com.vespasian.supervisor.plist` exists, passes `plutil -lint`, starts the supervisor at login for `runs/final` in the main checkout; a one-line install command is printed; no product code runs `launchctl`; the agent is not in `~/Library/LaunchAgents` | fast + verify | now, formal |
| 7.11a | Caching off: said, refused, not loaded | the run configuration says `"caching": "off"`; a configuration with `"on"` is refused (naming 3.18); no product file is cache code and no cache module is loaded (asserted at run start and by verify); `status` says "caching: off" | fast + verify | now, formal |
| 7.11b | 1 in 1,000 audited decisions, ± 10% over 1,000,000 | applies only when caching is on | verify | n/a (caching off) |
| 7.11c | A planted cache difference stops the run (5 of 5), saved input reproduces it, not restarted, counts in `status`, report and checkpoints | applies only when caching is on (the "not restarted" part is 7.4a's exit-3 rule, tested for every stop) | verify | n/a (caching off) |
| reg | Every earlier phase's fast tests pass | whole fast suite passes (target under 5 minutes) | verify | now (dev), formal |
| exit | Clean exit | `runs/phase-7/` gone, `git status` clean, and none of the processes Phase 7 recorded in `runs/phase-7/pids.jsonl` alive | verify --exit-check | at the end |

## Readings (small decisions; logged in decisions.md under "Made during build", block "Phase 7 (built ahead, alongside Phase 3's formal run)")

1. **Process roles.** The plan's four roles are a Node worker, the inference process, the trainer and the gate runner. With the stand-in trainer (until integration step 2), the inference, the trainer and the gate runner were one Python process (the run's main process); the 8 Node workers are its children. The run writes `roles.json` with the pids of each role. Since integration step 2, Phase 5's trainer registers its learner process as "trainer"; "inference" and "gate_runner" stay the run's main process (Phase 5's actor does the model's inference there).
2. **What a kill does.** A Node worker's death is handled inside the run by the bridge (its games are discarded and a new worker starts; inside a gate check a discarded game is replayed from the same schedule entry, Phase 6's rule). Any other kill ends the run's main process; the supervisor restarts it from the newest valid checkpoint. A check that was in progress is replayed from its first game with the next attempt number (Phase 6). A trainer process that dies under a living main process makes the trainer's next call raise, which ends the run the same way.
3. **Supervisor.** The run is started in its own process group; after every exit the supervisor kills what is left of that group (only that group). Back-off 5, 10, 20, 40, then 60 s (indexed by the crashes inside the last 10 minutes); crash history is kept per supervisor session. Exit 0 = finished, exit 3 = stopped on purpose (plateau, disk, a stop alert): never restarted. After 5 crashes inside 600 s: one `crash_loop` alert and the supervisor exits 5.
4. **Checkpoint validity.** A rolling checkpoint is `rolling/ckpt-<seq>.pt` plus a sidecar `ckpt-<seq>.json` holding its sha256 and size, both written by temporary file, flush, fsync and rename (and a folder fsync). It is valid only when the sidecar exists and the data file's size and sha256 equal it. Restart loads the newest valid one; sequence numbers are never reused; after each write the 3 newest valid are kept and the rest deleted.
5. **Checkpoint cadence and "work lost".** A rolling checkpoint is written at the run's start, at each check's start, at each attempt's start, at each check's commit, on a clean pause, and during training whenever the training run time since the last checkpoint plus the last chunk's duration would pass 10 minutes; so training never goes more than 10 minutes of run time without one. "Work lost" counts training only: a gate check interrupted by a kill is replayed from its start by design (A14, 6.15).
6. **Sessions in the logs.** Each start of the run is a session (`<unix time>-<pid>`); every `games.jsonl` line and check record carries it beside the attempt number. Only the committed attempt's games count; an interrupted attempt's lines stay in the log as a record.
7. **Disk cap.** 50 GB is decimal (50 x 10^9 bytes) and counts the whole project folder (`du -sk` of the main checkout, A13's agreed default), measured every 10 minutes; free disk is the volume's free space. Reaching the cap or going under 10 GB free: write a checkpoint, write an alert file, exit 3 (resumable, nothing deleted). A restart while still over the limit is refused with a message.
8. **Full-log sampling.** A training game keeps its full log when a seeded draw (sha256 of the run seed and the game number) falls in 1 of 1,000; it never looks at the game. A gate check keeps the full logs of the first 20 games of its schedule against the best.
9. **Empty process logs** (a worker's empty stderr log) are deleted; non-empty ones are kept (they are evidence).
10. **Throughput norm.** Decisions per second per minute of training time; the norm is the median over the 2 h of training time before the window; minutes paused for gate checks or stopped are left out of both. The alert fires when every minute of 15 minutes of training time is strictly below half the norm; once per drop, re-armed after a minute back at or above half.
11. **Discarded games.** The share is discarded / (finished + discarded) games; strictly above 0.1% writes one alert per episode.
12. **Alert files.** `alerts/alert-<kind>-<UTC time>-<pid>-<n>.json` with `{"format": "vespasian-alert/1", "kind", "stop", "time", "utc", "message", "data"}`, written atomically; Phase 6's `nan-guard-*.json` and `draw-rate-alert-*.json` are read as alerts too. Kinds that stop the run: crash loop, disk cap, low disk, plateau, cached-fact difference.
13. **Code-search scope.** Product code only: `vespasian/`, `engine/src/`, `engine/tools/`, `calc/*/src/`, `encoder/`, `tools/` (not tests, docs, installed packages or run folders; not the search's own pattern file). Patterns name commands and APIs (caffeinate, `pmset ... disablesleep`, IOPMAssertion, `display notification`, terminal-notifier, tmutil, rsync, `/Volumes/`, ...). Reading power settings (`pmset -g`) and `osascript` used to read the thermal state are not hits.
14. **Caching off.** 7.11's caching-on rows are "not applicable". A configuration with `"caching": "on"` is refused, naming 3.18; if Phase 3's formal outcome ever needs a cache, the build stops and asks the user. Workers load no cache code: there is none anywhere, and the calculator's build hash is Phase 3's.
15. **The run configuration** (`run-config.json`) holds the frozen block, the run seed, K, the worker pool, the model and PPO settings, the opponent mix, the gate, the checkpoint interval, the disk limits, `caching` and the calculator and encoder build hashes. Its hash is sha256 over its canonical JSON plus the sha256 of each lock file. Development configurations may shorten the checkpoint interval or the disk limits only when marked `"dev": true`.
16. **The launchd agent** (`com.vespasian.supervisor`) runs the main checkout's `.venv/bin/python -m vespasian.ops.supervisor <main>/runs/final` at login (`RunAtLoad` true, `KeepAlive` false: the supervisor itself restarts, so its 5-crashes stop holds). The one-line install command is printed for the user; it is never run.
17. **The exit check's process test** is scoped to every pid Phase 7 started (recorded in `runs/phase-7/pids.jsonl`), never a global `pgrep`.
18. **Metric step keys.** Losses and opponent-prediction accuracy are keyed by update number; gate results and yardstick win rates by check number; rating by version; the rest by time (sampled every 60 s).
19. **`status` size.** One screen = at most 40 lines of at most 100 characters; at most 10 alerts listed, then "... and N more".
20. **Trainer protocol additions** (Phase 7 needs them from the trainer): `state()` gains `decisions`, `draws`, `capped`, `discarded`, `losses`, `lr` and `entropy_coef` (the counters the monitor and the alerts read), and `pids()` returns the trainer's processes by role. The stand-in got them in the after step; Phase 5's trainer provides them since integration step 2 (with `live_settings()` and the 1-in-1,000 full logs).
21. **A clean pause** (disk, a stop alert) raises `PauseRun` inside the loop: a rolling checkpoint is written, then the run exits 3. Nothing is deleted.

## Code layout (design)

New product code is in `vespasian/ops/` (Python). Phase 6's `vespasian/league/loop.py` gains Phase 7's checkpoint store, cadence, hooks and sessions (with no store it behaves exactly as in Phase 6, so Phase 6's tests stay as they are). Nothing in `engine/`, `calc/` or `encoder/` changes. Interfaces are written at the top of each test file; summary:

| Module | Check | Interface (summary) |
|---|---|---|
| `ckpt.py` | 7.1 | `FORMAT`, `NoValidCheckpoint`, `sha256_file`, `RollingStore(dir, keep=3)` with `write(payload)` (needs `config_hash`), `valid()`, `verify(seq)`, `latest()`; `python -m vespasian.ops.ckpt write-loop DIR --mb MB --seed S` / `latest DIR` |
| `resume.py` | 7.2 | `FIELDS`, `fields_of(league)`, `compare(before, after)`, `tensor_sha256(obj)` |
| `runcfg.py` | 7.9, 7.0a | `FORMAT`, `LOCK_FILES`, `REQUIRED`, `ConfigError`, `ConfigMismatch`, `template(**over)`, `validate`, `load`, `write`, `lock_hashes(root)`, `config_hash(cfg, root)`, `History(run_dir)` with `start`, `check(hash, override)`, `segments`, `current()` |
| `league/loop.py` (additions) | 7.2, 7.9 | `League(..., store, checkpoint_every_s=600, chunk_updates, hooks, config_hash, config_override, witness, session)`, `.resumed_from`, `.session`, `LoopHooks` (`before_chunk`, `after_chunk`, `on_checkpoint`, `on_check`, `on_event`), `PauseRun` |
| `procs.py` | 7.3 | `EXIT_OK`, `EXIT_STOP`, `ROLES`, `Heartbeat(path, session)`, `read_heartbeat`, `Roles(path)`, `alive`, `ancestors`, `is_descendant`, `NotOurs`, `kill_descendant` |
| `supervisor.py` | 7.4 | `BACKOFF_S`, `WINDOW_S`, `MAX_CRASHES`, `EXIT_CRASH_LOOP`, `Supervisor(argv, run_dir, *, alert, ...)` with `run()`, `stop()`, `events`; `python -m vespasian.ops.supervisor RUN_DIR` (after step) |
| `killmatrix.py` | 7.3 | `ROLES`, `run_trial(role, run_dir, start, *, seed, timeout_s, settle)`, `judge(trials)`, `gate_integrity(run_dir)` |
| `disk.py` | 7.7 | `CAP_BYTES`, `MIN_FREE_BYTES`, `MEASURE_EVERY_S`, `project_bytes`, `free_bytes`, `DiskGuard(...).check(force)`, `keep_full_log(run_seed, game_no)`, `GATE_FULL_LOGS`, `gate_full_log(i)`, `expected_files(run_dir)`, `prune(run_dir)`, `growth(samples)` |
| `throughput.py` | 7.6 | `ThroughputAlert(alert, ...)` with `sample(t, decisions_total, training)`, `state()` |
| `audit.py` | 7.11 | `CachingOff`, `CachingNotBuilt`, `caching_state(cfg)`, `cache_code_files(root)`, `loaded_cache_modules()`, `assert_no_cache(cfg, root)`, `load_cache()` (always refuses), `status_line(cfg)` |
| `alerts.py` | 7.5 | `FORMAT`, `KINDS`, `STOPS`, `write_alert(dir, kind, message, **data)`, `read_alerts(dir)`, `DiscardMonitor(dir).check(finished, discarded)` |
| `codesearch.py` | 7.5b | `CATEGORIES`, `SCOPE`, `REVIEWED` (lines reviewed as not running a named program, by path and exact text), `search(root)`; `python -m vespasian.ops.codesearch [ROOT]` |
| `status.py` | 7.5, 7.8b | `ITEMS`, `status(run_dir)`, `render(d)`; `python -m vespasian.ops.status RUN_DIR [--json]` |
| `monitor.py` | 7.8 | `SERIES`, `STEP_KEY`, `Metrics(run_dir, session).log(series, step, value)`, `read_series`, `gaps`, `Sampler(...)`.tick(), `start_record(run_dir, cfg, actual)`, `judge_7_8(run_dir, run_s, since_t=None)` |
| `saved.py` (added 2026-12-20) | 7.3d, 7.8a | `save(run_dir, dest, *, league, sidecar)` (the run's verify limit `--save-before-gate DIR`: a copy of the folder right after the first gate check's begin checkpoint, identity in `saved-copy.json`), `identity(saved_dir)`, `folder_sha256(d)`, `copy_to(saved_dir, dest)` (a run folder started from the copy, its paths moved under `dest`; `started-from.json`) |
| `launchd.py` + `tools/launchd/com.vespasian.supervisor.plist` | 7.10 | `LABEL`, `PLIST`, `main_root()`, `plist_dict(root, run_dir)`, `write`, `lint`, `install_command`; `python -m vespasian.ops.launchd [--check]` |
| `run.py` (after step) | all | the run command: `python -m vespasian.ops.run RUN_DIR` reads `run-config.json`, checks caching off and the disk, builds the stand-in (later Phase 5's) trainer and the league with the rolling store, and wires the heartbeat, roles, metrics, sampler, throughput alert, disk guard, discard and draw monitors and alert files into the loop's hooks; exits 0, 3 or crashes |

### Contracts between the parts

No part imports another part's module. The places they meet are files, fixed here:

- `rolling/ckpt-<seq:08d>.pt` + `.json` sidecar `{"format": "vespasian-rolling/1", "seq", "sha256", "bytes", "time", "run_time_s", "config_hash"}`;
- `league.json` (Phase 6's document; check records and `games.jsonl` lines gain `"session"`); `run-config.json` (`"caching": "off"`); `run-history.json` `{"segments": [{"n", "config_hash", "started", "reason", "previous_hash"}]}`;
- `heartbeat.json` `{"pid", "session", "time", "phase", "updates", "eval_done"}`; `roles.json` `{"node_worker": [...], "inference": [...], "trainer": [...], "gate_runner": [...], "time"}`; `supervisor.jsonl`;
- `alerts/alert-*.json` (reading 12); `metrics/<series>.jsonl` lines `{"series", "step", "session", "t", "value"}`; `start-record.json`;
- the run's exit codes: 0 finished, 3 stopped on purpose (never restarted), anything else a crash;
- alert writing is passed into Part B's code as a callable `alert(kind, message, **data)`; the after step binds it to `alerts.write_alert(run_dir / "alerts", ...)`.

### Verify entry point (after the parts)

`python -m vespasian.verify phase-7 [--list | --dev | --only ids | --out DIR | --seed N | --exit-check]`, built like `phase-6`: one run seed (fresh from the operating system unless `--seed`), every job's seed derived from it by name; `--dev` registers its run seed and derived seeds first (this worktree's `runs/phase-7/seeds-dev.jsonl` and the main checkout's, through `VESPASIAN_DEV_SEED_REGISTER`) and writes `runs/phase-7/dev/verify.json` marked `"formal": false`; progress lines every 60 s; power and heat logged around every check; every formal result recorded as an attempt (3 per check [A1]); every process it starts recorded in `runs/phase-7/pids.jsonl`. A formal call is refused (exit 2, nothing run) while the trainer is the stand-in, without `calc/manifest.json`, without K (5.11), on a reused seed, or when a check's attempts are used up. Development counts: 7.1a at its full 20 trials (cheap); 7.2 with 10 updates and a 60-s interval on the stand-in (and 50 with the scripted trainer); 7.3 one trial per role; 7.8a about 5 minutes. Since 2026-12-20 (user decision) 7.2's engine run saves a copy of its folder just before its first gate check (`runs/.../jobs/7.2-engine/saved-before-gate`), and 7.3d's trials and 7.8a start from copies of it, in both profiles; 7.2's engine run ends one gate cycle after the resume. 7.11b and 7.11c report "not applicable" with the reason.

## Tests written before the code (loop step 3)

| Test file | Checks | Part |
|---|---|---|
| `tests/phase7/test_thresholds7.py` | every pass mark pinned (passes now: the marks are data, written with the plan) | (plan) |
| `tests/phase7/helpers7.py` | (helper, not a test) scripted trainer with every 7.2 field, `child_run` for the real kill -9 test | (plan) |
| `tests/phase7/test_ckpt.py` | 7.1a (5 real kill -9 trials of a writer child, fresh-process load), 7.1b (keep 3, damaged newest skipped, numbers never reused, stray temp files) | A |
| `tests/phase7/test_resume.py` | 7.2a (field by field after 50 updates, in-process and with a real kill -9 of a child), 7.2b, 7.2c, 7.2d, 7.3d's replay in the loop, 7.9a's stamp in every checkpoint, 7.9b in the loop, the pause path, Phase 6 behaviour without a store | A |
| `tests/phase7/test_runcfg.py` | 7.0a, 7.9a (hash covers every field and every lock file, same in a fresh process), 7.9b (History) | A |
| `tests/phase7/test_procs.py` | heartbeat, roles, the descendant guard used before every kill | B |
| `tests/phase7/test_supervisor.py` | 7.4a, 7.4b (fake clock; and a real crashing child whose grandchildren must be gone) | B |
| `tests/phase7/fakerun7.py` | (helper) a pure-Python fake run for the kill-matrix harness | B |
| `tests/phase7/test_killmatrix.py` | 7.3 harness on the fake run under the real supervisor (each role), 7.3d gate integrity, `judge` | B |
| `tests/phase7/test_disk.py` | 7.7a (simulated folder), 7.7b/c guard boundaries and 10-minute cadence, 1-in-1,000 and 20-per-check sampling, 7.7d growth | B |
| `tests/phase7/test_throughput.py` | 7.6 | B |
| `tests/phase7/test_audit.py` | 7.11a | B |
| `tests/phase7/test_alerts.py` | 7.5a's files (every kind, stop flags, Phase 6 files, nothing printed, discarded-games alert) | C |
| `tests/phase7/test_codesearch.py` | 7.5b (the project has 0 hits; planted cases found; prose and `pmset -g` not hits) | C |
| `tests/phase7/test_status.py` | 7.5a's `status` side, 7.8b (on a folder made by Phase 6's real loop) | C |
| `tests/phase7/test_monitor.py` | 7.8a's logging, gaps and judgement, 7.8c's start record | C |
| `tests/phase7/test_launchd.py` | 7.10 (contents, `plutil -lint`, main checkout, no `launchctl` call, not installed) | C |
| `tests/phase7/test_verify_cli7.py` | the verify entry point (`--list` equals this table, formal refusals, `--dev`, n/a rows, scoped pid check) | after |

The run command's tests (`tests/phase7/test_run7.py`: 7.7a with the real loop and 50 snapshots / 10 promotions, 7.7b/c pause and resume end to end, 7.5a end to end with `status`, 7.2d's metric files, caching off at start) are written first by the after step, before `run.py`.

### How they fail now

Run on 2026-12-18 in the worktree (pytest, one process, after checking that Phase 3's speed check was not running and no `runs/QUIET-*` file existed): **109 failed, 11 errors, 8 passed** (`pytest tests/phase7`, 128 tests). Every failure and error is the missing module it tests: `ImportError: cannot import name '<module>' from 'vespasian.ops'` (runcfg, ckpt, codesearch, disk, killmatrix, supervisor, alerts, audit, monitor, throughput, procs, launchd, resume, status) or `from 'vespasian.verify'` (phase7), and `verify` rejecting `phase-7` as an unknown command; the 11 errors are fixtures that build a run folder or a sandbox through those modules (`test_status.py`, `test_verify_cli7.py`). `vespasian/ops/` holds only its docstring. The 8 passes are the 4 threshold pins (data written with the plan) and 4 guards that already hold and must keep holding: no product code runs `launchctl`, the agent is not installed, the loop without a store is still Phase 6's, and this report lists every goal. No development seed was used (only fixed test seeds), so nothing was added to a development seed register.

## Build parts (loop step 4)

The rest of the build is split into three parts that own separate files and can run at the same time in their own worktrees, then "after" work that needs them together. `vespasian/ops/__init__.py`, `vespasian/verify/thresholds7.py`, `tests/phase7/__init__.py`, `tests/phase7/helpers7.py`, `tests/phase7/test_thresholds7.py` and `tests/phase7/test_verify_cli7.py` are committed with this plan and are edited by no part.

| Part | Owns | Model |
|---|---|---|
| **A: checkpoints, resume, run configuration** | `vespasian/ops/ckpt.py`, `resume.py`, `runcfg.py`; Phase 7's additions to `vespasian/league/loop.py`; `tests/phase7/test_ckpt.py`, `test_resume.py`, `test_runcfg.py` | Opus |
| **B: supervisor, kills, disk, throughput, audit** | `vespasian/ops/procs.py`, `supervisor.py`, `killmatrix.py`, `disk.py`, `throughput.py`, `audit.py`; `tests/phase7/fakerun7.py`, `test_procs.py`, `test_supervisor.py`, `test_killmatrix.py`, `test_disk.py`, `test_throughput.py`, `test_audit.py` | Opus |
| **C: alerts, code search, status, monitoring, launchd** | `vespasian/ops/alerts.py`, `codesearch.py`, `status.py`, `monitor.py`, `launchd.py`; `tools/launchd/com.vespasian.supervisor.plist`; `tests/phase7/test_alerts.py`, `test_codesearch.py`, `test_status.py`, `test_monitor.py`, `test_launchd.py` | Sonnet |

**After the parts (in this order):** (1) merge A, B and C into `wip/phase-7`; run the whole fast suite (at most 2 processes); (2) `vespasian/ops/run.py` and the supervisor's command line, with `tests/phase7/test_run7.py` written first; (3) `vespasian/verify/phase7.py` and the `phase-7` handler in `vespasian/verify/__main__.py` (tests already written: `test_verify_cli7.py`); (4) the stand-in adapter's additions (trainer state counters, `pids()`), then development runs at small counts with registered seeds (7.1a 20 trials, 7.2 on the stand-in, one 7.3 trial per role, 7.8a about 5 minutes); (5) the whole fast suite again and `verify phase-7 --dev`; report the results here; (6) **later, after Phase 5 is merged:** the integration step (Phase 5's trainer behind the protocol, its learner registered as "trainer", 7.2 and the 7.3 inference/trainer trials re-run); (7) **later, after Phase 3 commits and both branches are in `main`:** the formal run, 7.8a's 15-minute proof run, and the other short proof runs (about 2 h in total), one after another.

## Setup and the starting state (loop step 1, 2026-12-18)

- Node packages: `pnpm install --offline` with the project store (`.pnpm-store` in the main checkout): 177 packages, all reused.
- Python: `uv sync --offline` (UV_CACHE_DIR in the project): torch 2.15.0, pytest 9.2.0 into this worktree's `.venv`.
- Rust (Homebrew cargo, `CARGO_HOME=.cache/cargo`, `CARGO_TARGET_DIR=.cache/cargo-target-p7`, `--offline`, `-j 2`): the calculator built unchanged (`cargo build --release --locked`, then the add-on copied to `calc/target/release/vespasian_calc.node`); its embedded build hash equals the source tree's (`2bbb0621e1411597...`). The encoder add-on built with `python -m vespasian.rsenc.build -j 2` (build hash `c25a979d819da97d...`). The calculator's source was not touched.
- **The existing fast suite, before any Phase 7 code** (each suite alone, at most 2 processes; the machine was loaded by Phase 3's formal run, so the times are information only):
  - pytest (one process): **695 passed, 0 failed** (19 minutes on the loaded machine);
  - `node --test --test-concurrency=2 engine/test`: 380 tests, **373 passed, 6 failed, 1 skipped** (13 minutes). The 6 failures are Phase 3's own unfinished work in this branch, the same 6 the Phase 4 and Phase 6 reports list: 3.8 x3 (the max-damage bot is not yet tagged yardstick v1 and still on Smogon's calculator; Phase 3 does this after its formal pass), 3.1c (the independent review file of the handler table is not in this branch), 3.13b x2 (the planted-errors add-on is not built in this worktree). None is Phase 7's;
  - `cargo test --release --locked --offline -j 2` on `calc/`: all 18 tests pass;
  - `python -I tools/phase0/verify_phase0.py`: pass.

## After the parts: what was built (2026-12-18)

The three parts were merged into `wip/phase-7` (part A 985bf96, part B 1445c83, part C 8263716; the only conflict was `docs/decisions.md`, where both blocks are kept). Then, in order:

- **The run command** (`vespasian/ops/run.py`, `python -m vespasian.ops.run RUN_DIR`), with `tests/phase7/test_run7.py` written first (15 tests; before the code all 15 failed with `ImportError: cannot import name 'run'`). It reads `run-config.json`, checks caching is off and no cache code is loaded, refuses `k_updates` null, refuses to start while the disk guard reports a reason, builds the trainer (the stand-in now) and the League with the rolling store and the configuration hash, and wires the heartbeat, `roles.json`, metrics, the sampler, the throughput alert, the disk guard (pause with a checkpoint, alert, exit 3), the discarded-games and draw-rate alerts, Phase 6's not-a-number guard and the plateau stop (alert, exit 3). It writes `start-record.json` from the trainer's live bridge, records every process it sees in `pids.jsonl`, writes the replay records of the first 20 gate games per check against the best, and samples the disk.
- **The supervisor's command line** (`python -m vespasian.ops.supervisor RUN_DIR`; `supervisor.build()` starts the run from the project folder in its own process group and writes alerts with `alerts.write_alert(RUN_DIR/alerts)`).
- **`verify phase-7`** (`vespasian/verify/phase7.py` in the shape of `phase6.py`, the jobs in `vespasian/ops/checks7.py`, and the `phase-7` handler in `vespasian/verify/__main__.py`). `--list` gives exactly this report's table. Every check is built (`NOT_BUILT` is empty); 7.11b and 7.11c report "not applicable" (caching off).
- **The stand-in trainer's additions** (`vespasian/league/standin.py`): `state()` now carries `decisions`, `draws`, `capped`, `discarded` and `losses` (with `lr` and `entropy_coef` as before); `pids()` by role; `live_settings()` from its live bridge; the full log (replay record) of the training games the 1-in-1,000 draw picks. `play.play_games` returns a game's replay record when the game asked for one; `status` prints the caching line from `audit.STATUS`.

Decisions made on the way are in `docs/decisions.md`, "Made during build", blocks "Phase 7 part C" and "Phase 7 after the parts".

## Development results (2026-12-18; information, not formal)

Every development call used a fresh run seed, registered (with every derived seed) in this worktree's `runs/phase-7/seeds-dev.jsonl` and the main checkout's `runs/phase-7/seeds-dev.jsonl` before use. Each waited for the quiet check (no `runs/QUIET-*`, no Phase 3 speed check, twice in a row) and ran as one verify process; the engine runs use the frozen bridge (8 Node workers, TCP loopback) with one game in flight, the tiny model and a PPO batch of 128. Times are information only (Phase 3's formal run was loading the machine).

Separate calls first (to find faults), then **one full `python -m vespasian.verify phase-7 --dev`** on run seed **1451518440**:

| Check | Development result (full call) |
|---|---|
| 7.0a | pass: the frozen block equals `config.FROZEN`; differing configurations refused key by key |
| 7.0b | pass (dev form: every seed used is registered; information only) |
| 7.0c | pass (information only; no job over 300 s in a development call: the longest, 7.8's run, took 299 s) |
| 7.1a | pass: 20 of 20 real `kill -9` during a checkpoint write; every restart in a fresh process loaded a checkpoint whose sha256 equals its sidecar's (the one being written or the one before) |
| 7.1b | pass: exactly the 3 newest valid kept |
| 7.2a | pass: scripted trainer killed with SIGKILL after 61 updates, resumed from checkpoint 25 with 0 differences in all 17 fields (on a state with promotions, rollbacks, a step-down, not-a-number triggers and opponent statistics); **stand-in on the engine**: the run command killed with SIGKILL at 10 updates (60-s interval), resumed from checkpoint 13 (8 updates) with 0 differences, then finished its checks (exit 0) |
| 7.2b | pass: scripted work lost 185 s and 74 s (10-minute interval; longest gap between training checkpoints 592 s); stand-in: 2.9 s of wall time between the checkpoint and the kill (60-s interval) |
| 7.2c | pass: versions V0..Vn exactly once (records and files), scripted and stand-in |
| 7.2d | pass: loss and opponent-prediction-accuracy steps continue without a gap across the kill (stand-in: steps 1..14 after the resume) |
| 7.3a | pass (1 trial, information only): a Node worker killed, the bridge replaced it, progress in the same session after 0.6 s |
| 7.3b | pass (1 trial, information only): the run's main process killed as "inference"; the supervisor restarted it from the newest checkpoint; progress after 14.4 s |
| 7.3c | pass (1 trial, information only): the same process killed as "trainer"; progress after 14.4 s |
| 7.3d | pass (1 trial, information only): killed mid-check; recovery 12.8 s; check 1 replayed as attempt 2 from its first game; 0 games counted twice, opponents as recorded, `eval_games` equal to the committed totals; the interrupted attempt's 4 lines kept as a record |
| 7.4a | pass: restarts after 5, 10, 20, 40 s (recorded, not slept, in development); exit 0 and exit 3 never restarted; no child of the run left |
| 7.4b | pass: the 5th crash in 600 s stopped the supervisor (exit 5), one `crash_loop` alert, all 5 grandchildren gone |
| 7.5a | pass: 9 of 9 injected cases through the run command (and the supervisor for the crash loop): one alert file each, shown by `status`; the five stops exit 3; disk stops refuse a restart while the cause holds and plateau stays halted, with nothing deleted; a cache-difference stop resumes when started again by hand |
| 7.5b | pass: 0 hits for keep-awake, notification or backup code |
| 7.6 | pass: a 40% drop for 16 minutes alerts once; exactly 50%, a 14-minute drop, a drop before the norm and paused minutes do not; shown by `status` |
| 7.7a | pass: the real loop with the scripted trainer and player, 50 checks, 10 promotions (V0..V10, best V10); the 5 planted files A13 does not keep were deleted and nothing else; the folder equals the list computed from the records (1,040 files: 11 versions plus the best's optimiser state, 3 rolling checkpoints, 1,000 gate full logs, 1 training full log, results, metrics) |
| 7.7b | pass: injected 50 GB at update 10: checkpoint, one `disk_cap` alert, exit 3; a restart while over refused with nothing changed; cleared, the run resumed from checkpoint 17 with 0 field differences and finished 8 checks with versions V0..V2 |
| 7.7c | pass: the same with free disk 1 byte under 10 GB (`low_disk`) |
| 7.7d | information: 189 MB per hour of run time on the 5-minute stand-in run (tiny model, run folder only, 2 samples), so 11 days to 50 GB at that rate; not a projection of the real run (formal: the soak) |
| 7.8a | pass (information only, 295 s instead of 15 minutes): every series has rows (gate results 19, yardstick win rates 20, rating 6, losses 38, opponent-prediction accuracy 38, decisions per second, games per day, draw and cap rate, memory and thermal 5 each), no gaps, the time series cover the run |
| 7.8b | pass: 10 lines, at most 91 characters, every item, "caching: off"; the command line prints it |
| 7.8c | pass: the start record from the stand-in's live bridge equals the configuration (8 workers, TCP loopback, full load, 2 PPO passes, the format, the Showdown commit, the turn cap and draw value) |
| 7.9a | pass |
| 7.9b | pass |
| 7.10 | pass: the plist passes `plutil -lint`, points at the main checkout's `runs/final`, one install line printed (not run), no product code runs `launchctl`, nothing installed |
| 7.11a | pass: `"caching": "off"`; `"on"` refused (exit 3, naming 3.18); no cache code or module; `status` says "caching: off" |
| 7.11b, 7.11c | not applicable (caching off, Phase 3 3.18) |
| reg | fail, only by the 6 known Phase 3 Node failures (see below); every Python test passes |

**Faults the development runs found and fixed** (each with its test): verify's 7.5a expected a hand restart after a cache-difference stop to be refused (only disk stops are refused while the cause holds; 7.11 says the run is resumable, and the supervisor never restarts an exit-3 run): fixed in verify and `test_run7.py` now covers the hand restart; a verify job's folder kept an earlier call's files (7.0a errored on an existing run history): each job now starts from an empty folder; 7.7a searched for a run seed that draws a training full log after the seeds were registered, so the seed it ran under could be unregistered: it is now chosen first, recorded as `7.7a:run` (7.0b checks it) and registered.

**Whole fast suite**, at the merge and again in the full call (`reg`, at most 2 processes): 
- at the merge (before `run.py` and verify existed): pytest 826 passed; the only failures were `tests/phase7/test_verify_cli7.py` (6 failed, 8 errors: `vespasian.verify.phase7` not built yet, as expected); Node 380 tests, 373 passed, 6 failed, 1 skipped; cargo all pass; Phase 0 pass;
- after the build, `pytest tests/phase7 tests/phase6` in one process: all pass (`test_run7.py` 15, `test_verify_cli7.py` 15);
- in the full development call (`reg`): pytest **855 passed** (490 s); Node 380 tests, **373 passed, 6 failed, 1 skipped**; cargo pass; Phase 0 pass. The 6 Node failures are Phase 3's own unfinished work in this branch, the same 6 listed under "Setup" (3.8 x3, 3.1c, 3.13b x2); none is Phase 7's, and they go away when Phase 3's committed work is merged. So `reg` reports fail and the call exits 1 for that reason only.

## Self-review of the after-step code (silent-bug areas)

What was checked, and what was changed:

- **Process safety.** Every process verify starts is recorded with its start time (`record_pid`), and `started_pids_alive` counts a pid only if the same process (same start time) is alive, so a reused pid is never taken for ours. Kills go only to a job's own child or its own process group (`os.killpg` on a run started with `start_new_session`), or through `procs.kill_descendant` in the kill matrix. The run lists Node workers only among its own children. No global `pgrep`. One stop of my own full call (to fix the seed fault below) was done by the verify process's pid and its run's process group, after checking the run's parent was that verify process.
- **Seeds.** Every seed a development call uses is registered before use, including the 7.7a seed that has to be searched (fixed: it was registered after use).
- **Refusals that must not be silent.** A real configuration with a `dev_run` block, `k_updates` null, a non-standard model, caching on, or a disk over a limit is refused with exit 3 and a message naming the reason; development injections are read only in a development configuration. Checked by tests.
- **Hooks.** A hook's error is not swallowed: it ends the run as a crash, so the supervisor restarts it and the fault is visible (the docstring said the opposite and was corrected). Only the background ticker (sampler, heartbeat refresh, worker scan) records its errors and goes on.
- **Alert counting.** The discarded-games share counts finished plus discarded games (training and evaluation), so a discarded game is not also counted as finished (checked against the stand-in's counters: `games` counts finished games only); draws are engine ties plus turn-capped games, from the result's reason (`tie`, `turncap`).
- **Monitoring across a kill.** The sampler is built after the League restores its counters (it was built before and failed on first use); its rates start from baselines read then, so a restored total is not counted as new work. Check-, version- and V0-keyed series are back-filled at start from the committed records, so a check committed just before a kill leaves no gap.
- **Start record.** Written from the trainer's live bridge (`live_settings()`), never from the configuration; a trainer that cannot give it leaves 7.8c failing.
- **Full logs.** Checked in a real stand-in run that the gate logs hold the worker's replay record (game id, format, seed, turn cap, teams, choices, result).
- **Exit check.** Only the recorded processes are looked at.

## Merge of Phase 6's later commits, and a second development call (2026-12-18)

`wip/phase-6` gained three commits after this branch was made from it (ea26cb2: weekly reports count from V0 at the start of the run, and 6.0c reads only its own call's progress lines; 42c4716: 6.8's three hours exact; 0a78334: report wording). They were merged into `wip/phase-7` (merge commit 3668de7). Two files conflicted:

- `docs/decisions.md`: both blocks kept; Phase 6's three new rows sit at the end of the Phase 6 block and the Phase 7 block stays last in "Made during build".
- `vespasian/league/loop.py`: at the end of a fresh start, Phase 6 added `_tick_reports()` (take the weekly reports' starting point at V0) and Phase 7 had changed `_commit()` to `_commit("start")` (the first rolling checkpoint). Both are kept, in that order, so the first rolling checkpoint already holds the starting point. **The call on resume (clear-cut):** a resumed run never re-takes the starting point; it comes from the checkpoint. The code already works that way (a resume loads the league document from the checkpoint and never runs the fresh-start code), and a new test pins it: `test_a_resumed_run_keeps_the_weekly_reports_starting_point_from_its_checkpoint` (tests/phase7/test_resume.py) kills a run after promotions at checks 1 and 2, resumes it, checks the starting point equals the start checkpoint's (rating 0, no promotions, only V0's yardstick games), then runs past a week and checks week 1 counts both promotions and all the rating gained. Written first; with only Phase 7's side of the conflict it failed ("the start checkpoint must already hold the starting point").

**Found while merging: 7.0c had Phase 6's old 6.0c fault.** 7.0c ("long runs are watched") was copied from 6.0c before Phase 6 fixed it, so it read every progress line in `progress.jsonl` for a job name, including earlier calls' lines; a second development call into the same folder could fail on a gap between yesterday's lines and today's. Now it reads only this call's lines (its run seed, inside the job's start and end times), like 6.0c and 4.0c. Test `test_watched_check_reads_only_this_calls_progress_lines` (tests/phase7/test_verify_cli7.py) written first and seen to fail ("gap of 49760 s between lines"); a real gap in the call's own lines still fails. Commit 6ecd837.

**Checks after the merge:** `git log wip/phase-7..wip/phase-6` prints nothing; `pytest tests/phase7 tests/phase6` in one process passes (3 min 15 s); `verify phase-7 --list` and `verify phase-6 --list` print their full tables.

**Second full development call:** `python -m vespasian.verify phase-7 --dev`, run seed **535022600** (registered with every derived seed in this worktree's and the main checkout's `runs/phase-7/seeds-dev.jsonl`), after the quiet check (it waited about 20 minutes for another agent's speed run to end), one verify process. Result: **pass 29, fail 1 (`reg`), not applicable 2 (7.11b, 7.11c)**. Numbers (information only, machine loaded):

| Check | Result |
|---|---|
| 7.1a, 7.1b | pass (20 real `kill -9` during checkpoint writes; 76 s) |
| 7.2a | pass: scripted run killed after 58 updates, resumed from checkpoint 25, 0 differences in 17 fields; stand-in on the engine killed at 10 updates, resumed from checkpoint 13 (8 updates), 0 differences |
| 7.2b | pass: scripted work lost 74 s (longest training gap 592 s, 10-minute interval); stand-in 3.0 s wall time between checkpoint and kill (60-s interval) |
| 7.2c, 7.2d | pass |
| 7.3a-d | pass (1 trial each, information only) |
| 7.4a, 7.4b, 7.5a, 7.5b, 7.6 | pass |
| 7.7a | pass: 50 checks, V0..V10, best V10, the 5 planted files deleted and nothing else, 1,041 files kept (1,000 gate full logs, 2 training full logs, 3 rolling checkpoints) |
| 7.7b, 7.7c | pass; 7.7d information only |
| 7.8a | pass (information only: a 292-s run instead of 15 minutes; every series has rows, no gaps) |
| 7.8b, 7.8c, 7.9a, 7.9b, 7.10, 7.11a, 7.0a | pass |
| 7.0b, 7.0c | pass (information only) |
| 7.11b, 7.11c | not applicable (caching off, Phase 3 3.18) |
| reg | fail: pytest **860 passed** (564 s); Node 380 tests, **373 passed, 6 failed, 1 skipped** (the same 6 Phase 3 failures as before: 3.8 x3, 3.1c, 3.13b x2); Phase 0 pass; cargo failed only because this call was started without the project's `CARGO_HOME` / `CARGO_TARGET_DIR` (the offline crate cache was not found: "no matching package named `serde_json`"). Run again by hand with them set (`cargo test --manifest-path calc/Cargo.toml --release --locked -j 2 --offline`): all 18 tests pass. |

**Self-review of the merge (silent-bug areas):**
- Weekly reports across a resume: the starting point is taken once, at a fresh start, and saved in every checkpoint; a resume restores it and never re-takes it (test above). A fresh start killed before its first checkpoint starts again from nothing, so taking the starting point again there is right.
- `WeeklyReports.tick` only sets the starting point when it is empty, so even a stray extra call could not move it; the test checks the value itself, not just that it is set.
- 7.0c's window: only this call's lines, so neither an old call's gap nor an old call's lines can make it pass or fail; a real gap still fails (tested).
- Thresholds: searched the Phase 7 verify and ops code for any multiplied or loosened limit like the 5% Phase 6 removed from 6.8; none found.
- 7.2's witness comparison includes the report schedule, so a resume that changed the reports' state would also show as a field difference in 7.2a.

## Integration step 2: Phase 5's trainer in place of the stand-in (2026-12-18)

`wip/phase-6` (which by then carried Phase 5, merged in by Phase 6's integration step 1, and Phase 6's own swap to Phase 5's model and trainer) was merged into this branch (merge commit 5a5c536; the conflicts and how they were settled are in decisions.md, "Phase 7 integration step 2: wip/phase-6 merged in"). Then the stand-in trainer was swapped for the real one, tests first (`tests/phase7/test_integration7.py`, 8 tests; before the code all 8 failed: the stand-in still existed, the run still built it, the template still had the stand-in's settings, Trainer5 had none of Phase 7's additions):

- **The run trains with Phase 5's training system.** `python -m vespasian.ops.run` builds `Trainer5` (`vespasian/league/trainer5.py`): Phase 5's actor answers every training decision in the run's main process, and the learner (FastPPOTrainer, 2 passes) trains in its own process. Every argument comes from `run-config.json` (`run.trainer_options`).
- **Process roles (7.3).** `roles.json` now names the learner's own process "trainer" and the run's main process "inference" and "gate_runner" (Phase 5 does the model's inference inside the actor, in the main process, so there is no separate inference process to kill). Killing the learner ends the run as a crash ("the learner process died"), and the supervisor restarts it from the newest checkpoint; killing the main process ends the run and the supervisor's clean-up of the run's process group ends the learner. Both are tested.
- **What Phase 7 reads from the trainer (reading 20)** is now given by Trainer5: decisions, draws, turn-capped and discarded games, the last update's losses (with the honest first-pass opponent-prediction accuracy), the process roles, the live settings for 7.8c's start record (read from the live bridge and the live learner), and the full logs of the 1-in-1,000 training games.
- **One configuration really drives the run (7.9).** The configuration template now holds the real run's settings: Phase 5's starting PPO values (batch 8,192 decisions, not the stand-in's 256), Phase 5's model (with room for a width or depth from Phase 5's attempt menu), and a trainer block with Phase 5's formal profile (this Mac's GPU, half precision, compilation, actor and learner overlapping). The run refuses any setting the trainer would not really use (a clip, discount or prediction weight other than the code's; another trainer; another model kind), and a real run also refuses another profile, a model outside 4.5-5.5M, and calculator or encoder build hashes that are missing or are not the builds the workers load. So the hash stamped into every checkpoint describes the system that really ran.
- **7.2 asks the learner itself** for its learning rate and exploration bonus (and the learning rates of its optimiser groups), instead of trusting a copy in the main process.
- **Found and fixed: a leak on every crash.** Trainer5's ring between actor and learner is a named block of shared memory (about 490 MB at the real batch). A `kill -9`, or the supervisor's clean-up of a crashed run, leaves it behind until the Mac restarts, so a weeks-long run that recovers from crashes would lose half a gigabyte of memory per crash. The ring's name is now written in `trainer/ring.json`, and the next session on the same run folder removes the one left there before making its own. Tested with a planted block.
- **7.0b** now also avoids Phase 5's development seed register.
- **Removed:** `vespasian/league/standin.py`. The checks that waited for the integration ("after 5") now run on Phase 5's trainer ("on 5" in "Every check").

**Tests:** `pytest tests/phase7 tests/phase6/test_trainer5.py tests/phase6/test_integration6.py` in one process: all pass (183 tests).

### Development call on Phase 5's trainer (integration step 2)

`python -m vespasian.verify phase-7 --dev`, run seed **815246401** (registered with every derived seed in this worktree's and the main checkout's `runs/phase-7/seeds-dev.jsonl`), after the quiet check, one verify process, every engine run on Phase 5's trainer (tiny model on the CPU, learner in lockstep, 1 game in flight, the frozen 8 workers over TCP loopback). Result: **pass 28, fail 2 (7.8c, `reg`), not applicable 2 (7.11b, 7.11c)**. Numbers are information only (the machine is loaded by Phase 3's formal run).

| Check | Result |
|---|---|
| 7.2a | pass: the run on Phase 5's trainer killed with `kill -9` at 10 updates, resumed from rolling checkpoint 13 (8 updates), **0 differences in all 17 fields**, the model and optimiser read back from the learner process and its learning rate asked from the learner itself; the scripted form: killed after 54 updates, 0 differences |
| 7.2b | pass: 8.0 s of wall time between the newest checkpoint and the kill (60-s development interval) |
| 7.2c, 7.2d | pass: versions V0..V5 once each, records and files; loss steps 1..14 with no gap across the kill |
| 7.3a | pass (1 trial, information only): a Node worker killed; replaced, progress after 3.9 s |
| 7.3b | pass (1 trial, information only): the run's main process (the actor) killed; the supervisor restarted the run from the newest checkpoint; progress after 32.8 s |
| 7.3c | pass (1 trial, information only): **the learner's own process** killed; the run ended as a crash and the supervisor restarted it; progress after 33.5 s |
| 7.3d | pass (1 trial, information only): killed mid-check; recovery 28.8 s, the check replayed from its first game, no game counted twice |
| 7.8c | **fail, then fixed:** the start record was right (every frozen setting equal, from the live bridge and the live learner), but the record's "source" text said "live training bridge" and the verify job looks for the words "live bridge". The text now says "the live bridge of its training games and its live learner", and the integration tests check for those words. Re-run as `--dev --only 7.8a,7.8b,7.8c,7.7d` (run seed **1458123785**, registered): **all 4 pass**. |
| 7.8a | pass (information only: a 287-s run instead of 15 minutes; every series has rows, including losses and opponent-prediction accuracy from the learner, no gaps) |
| 7.7d | information: 283 MB per hour of run time on the 5-minute tiny-model run (run folder only, 2 samples); not a projection of the real run |
| 7.1a-b, 7.4a-b, 7.5a-b, 7.6, 7.7a-c, 7.8b, 7.9a-b, 7.10, 7.11a, 7.0a-c | pass |
| reg | fail, only by the 6 known Phase 3 Node failures: pytest **974 passed** (21 min); Node 388 tests, **381 passed, 6 failed, 1 skipped** (3.8 x3, 3.1c, 3.13b x2: Phase 3's own unfinished work, listed by name in a separate run); Phase 0 pass; cargo pass (this time started with the project's `CARGO_HOME`, `CARGO_TARGET_DIR` and cargo's offline switch). |

### The other phases' development calls on this branch (integration step 2)

Each after the quiet check, one call at a time, at most 2 processes, seeds registered in that phase's register (how each was started: decisions.md, "how the other phases' development calls were run on this branch"). Judged as in the phase builds: a failure counts only if it is not one of the phase's own known, reported failures.

| Call | Run seed | Result | Judged |
|---|---|---|---|
| `phase-6 --dev` (all but `reg`) | 1273869290 | **pass 42 of 42** (10.6 min) | pass |
| `phase-5 --dev` (all but the timed 5.3 and 5.4 and `reg`) | 298118353 | **pass 20 of 20** (9 min) | pass |
| `phase-5-attempt 1 --dev` | 549810809 | 5.5c, 5.5d, 5.6-5.9, c9, curves pass; **5.5a and 5.5b fail** (4.4 min) | as at Phase 5 and Phase 6: a development run is far too short to beat the yardstick; the formal attempt is not run here |
| `phase-5-fullpool 1 --dev` | 1731674484 | 5.10a, 5.11, c9, curves pass; **5.10b fails** (3.5 min) | as at Phase 5 and Phase 6, same reason |
| `phase-4 --dev` (all but the timed 4.16 and `reg`) | 565697384 | **pass 55 of 55** (27 min) | pass |
| `phase-3 --dev` (all but the timed 3.7, 3.8 and `reg`) | 214193830 | **pass 66, fail 6** (95 min; the machine was shared with Phase 3's formal run) | only Phase 3's own known failures: 3.1c (no handler review record yet), 3.2d (4 pool Pokemon never attack in the development sample), 3.17c (the same share on one worker twice), 3.18 (3.7, the timed check, was not run), 3.20c (no crates in the worktree's own cargo folder, because cargo was pointed at the shared one), 3.0b (the shard seed 214193832 of 3.11 was used but not registered by the call: the same Phase 3 gap Phase 6 found; registered afterwards). 3.2a, 3.4a and 3.9b, which failed at Phase 6's integration, passed this time. |
| Fast suite (phase-7's `reg`) | | pytest 974 passed; Node 381 of 388 passed, 6 failed, 1 skipped; Phase 0 pass; cargo pass | only the 6 known Phase 3 Node failures (3.8 x3, 3.1c, 3.13b x2) |

Before `phase-3 --dev` could start it refused because this worktree had no planted-errors addon (3.13b); it was built first (`vespasian.calc.build --planted`, 72 s, shared offline cargo folder, 2 jobs). After the 7.8c wording fix the integration tests, Phase 7's report tests and Phase 6's Trainer5 tests were run again: all 29 pass.

### Self-review (integration step 2)

- **Is the stand-in really gone?** `vespasian/league/standin.py` is deleted; `run.TRAINERS` is ("phase5", "scripted"); a configuration naming "standin" is refused with a message naming "phase5"; tests check all three.
- **Does 7.2 restore every field of the real system?** Yes on the development call: 0 differences in all 17 fields after a `kill -9` of the run on Phase 5's trainer, including the model and optimiser read back from the learner process and the learning rate asked from the learner itself.
- **Does 7.3 kill the real processes, and only its own?** The learner's own process is the "trainer" role; it is found as a descendant of the run the check started (never by a global search), killed, and the run ends as a crash and is restarted. The test and the check end only processes they started.
- **Does 7.9 stamp the real configuration?** The template is the real one, the run refuses settings the trainer would not use, and a real run refuses missing or stale build hashes, so the hash in every checkpoint describes what really ran. Before this step, a real configuration would have trained with the stand-in's batch of 256 and left the build hashes empty.
- **What could still be wrong:** the development calls run Phase 5's trainer with a tiny model on the CPU in lockstep (to stay under 10 minutes and 2 processes); the real profile (GPU, half precision, compilation, overlap) is checked by configuration, not run here. Its speed and the 15-minute 7.8a run belong to the formal call. The ring clean-up removes only a ring this run folder's own record names.

## Stand-ins used until integration step 2 (all removed)

| What | Stand-in before integration step 2 | Real version (in use since the step) |
|---|---|---|
| Trainer behind the protocol | `vespasian/league/standin.py` (Phase 2's actor, PPOTrainer and bridge in one process) | Phase 5's trainer, with `state()` counters (`decisions`, `draws`, `capped`, `discarded`, `losses`, `lr`, `entropy_coef`, `nan_guard`, `mix`), `pids()` (its learner as "trainer", its inference process as "inference") and `live_settings()` |
| Model | Phase 2's ThinNet behind `model_api` (KIND `thin-standin`) | Phase 5's FullNet (KIND `full5`), from Phase 6's integration; the formal refusal while KIND is the stand-in's is kept as a guard |
| 7.2a-d on the real trainer | the scripted trainer (50 updates) and the stand-in (10 updates, 60-s interval) | the run command on Phase 5's trainer (development: 10 updates, 60-s interval; formal: 50 updates, 10-minute interval) |
| 7.3b, 7.3c | inference, trainer and gate runner are one process, so each kill kills the run | "trainer" is the learner's own process; "inference" and "gate_runner" the run's main process |
| K | 2 in development | still 2 in development; formally from Phase 5's check 5.11 (`runs/phase-5/k.json`; a formal call is refused without it) |

## What remains for the formal and proof runs

1. **Integration:** done (integration step 2, below).
2. **Formal run** (after Phase 3 commits and Phases 5, 6 and 7 are in `main`, one after another, alone on the machine): `python -m vespasian.verify phase-7` on fresh seeds with K from 5.11: 7.1a 20 trials, 7.2 at 50 updates with the 10-minute interval, 7.3 at 5 trials per role, 7.4 with the real back-off waits, 7.8a as the 15-minute proof run on the real configuration (standard model, full pool, 500 pairs), 7.7d from the soak.
3. **Exit:** `verify phase-7 --exit-check` after `runs/phase-7/` is removed here and in the main checkout (the development seed registers go with it after the formal run).

## Later: the adaptive learning rate in the run (user decision 2026-12-22)

- **Configuration:** `ppo` carries `lr_schedule`, `target_kl`, `lr_min` and `lr_max`; `run.trainer_options` passes them to the trainer. A real configuration whose schedule is not "adaptive", or whose settings the trainer refuses, is refused at start (`run.check_lr_settings`).
- **7.2:** the field "stepdowns" is gone (16 fields). "lr" is now the rate the trainer reports, the rate in its saved optimiser state and the rates the live learner holds, compared with the witness written at the checkpoint; the scripted form also requires that the restored rate is not the starting one. Independently of the witness files, every resume and rollback compares the live rate with the saved one and refuses a difference. 7.2a (scripted, engine and soak) also reports whether the restored rate differed from the starting one ("not exercised" when it did not; no pass mark). A saved rate outside a changed configuration's bounds is refused.
- **7.8:** the losses series also carries `approx_kl`, `clip_frac`, `lr`, `lr_next` and `lr_change` for every update; `status` shows the learning rate, the last change ("floor" when it is pinned there), the KL and its target, in place of the step-down level. The rate shown is the one the next update will use; the KL is the last update's. 7.8b fails when either is missing or not finite after updates have happened.
- **7.5:** a tenth alert kind, `resume_refused` (a stop): a run folder that already holds a run and is refused at start writes it, so an exit 3 with no restart shows in `status`.

## Formal results (as of 2026-12-22)

**Formal call 1, 2026-12-22 05:31–05:34 UTC, run seed 952970408121023989, commit 253b389 (clean), calculator build 0b970865, full model, K = 196 (5.11).** Source: `runs/phase-7/verify.json` in the p8 worktree. Every row below is from that call; there is one attempt.

**17 checks pass.** 7.2a–d and 7.8a are judged on the Phase 9 soak (docs/decisions.md, "One soak judges 6.8, 7.2 and 7.8a", "7.2's kill is 9.6's trainer kill") and have not run. **7.3a, 7.3b and 7.3c ended in an error** because the call started before the soak's saved copy exists (`runs/phase-9/soak/saved-before-gate`): nothing was tested. Each is recorded as one attempt until an independent reviewer classifies it (docs/decisions.md, "Phase 6 passed; 7.3a-c wait for the soak too"). **7.3d, 7.7d, 7.8b, 7.8c, `reg` and `exit` are not run**; they follow the soak. 7.11b and 7.11c are not applicable while caching is off (named exception below).

This call ran on the code before the calculator fix of 2026-12-22. By user decision (2026-12-22, "accept Phase 6 and early Phase 7 by name") its passes count after the calculator changes; their fast tests run again on the final code.

> **Phases 6 and 7 will be run again on the final code.** Results of that run go in the table at the end of this section. Until then it is empty; the first-call results above and below stand as they are.

| ID | Measured (formal call 1) | Result (attempt 1, 2026-12-22, seed 952970408121023989) |
|---|---|---|
| 7.0a | run configuration's frozen block equals `config.py`; each changed value refused | pass |
| 7.0b | run seed and 6 derived seeds in no development register; 0 overlaps | pass |
| 7.0c | jobs timed; progress lines kept | pass |
| 7.1a | 20 trials, 20 valid after the kill (100%) | pass |
| 7.1b | newest 3 valid checkpoints kept; numbers never reused; no problems | pass |
| 7.2a | judged on the soak (not run) | judged on the soak |
| 7.2b | judged on the soak (not run) | judged on the soak |
| 7.2c | judged on the soak (not run) | judged on the soak |
| 7.2d | judged on the soak (not run) | judged on the soak |
| 7.3a | **error**: no saved copy from the soak yet (`runs/phase-9/soak/saved-before-gate`); nothing was tested | error |
| 7.3b | **error**: as 7.3a; nothing was tested | error |
| 7.3c | **error**: as 7.3a; nothing was tested | error |
| 7.3d | not run (also starts from the soak's saved copy) | not run |
| 7.4a | waits 5, 10, 20, 40 s really waited; exit 0 and 3 not restarted; 5 starts | pass |
| 7.4b | exit 5 after the 5th crash; 1 `crash_loop` alert; no child process left | pass |
| 7.5a | every injected case gives its alert, exit code and `status` line | pass |
| 7.5b | 0 hits for keep-awake, notification or backup code | pass |
| 7.6 | alert only for a 40% drop held 16 minutes; none for exactly half, 14 minutes, before the norm or paused minutes | pass |
| 7.7a | retention after 50 checks and 11 versions as the plan keeps; 1,041 files kept | pass |
| 7.7b | `disk_cap` alert, exit 3, nothing deleted; refused restart left files unchanged | pass |
| 7.7c | as 7.7b for `low_disk` | pass |
| 7.7d | not run | not run |
| 7.8a | judged on the soak (not run) | judged on the soak |
| 7.8b | not run | not run |
| 7.8c | not run | not run |
| 7.9a | 57 settings, none outside the hash; same hash in a fresh process | pass |
| 7.9b | a different hash refused naming both; override continues as segment n+1 | pass |
| 7.10 | launchd plist present and `plutil -lint` OK; contents as specified | pass |
| 7.11a | caching off said; "on" refused (CachingNotBuilt); 0 cache files or modules loaded | pass |
| 7.11b | not applicable (caching is off) | n/a |
| 7.11c | not applicable (caching is off) | n/a |
| reg | not run | not run |
| exit | not run | not run |

### Re-run on the final code (2026-12-22)

Commit 3b4b8bd, calculator build 731bab52. Not in this round: 7.3a-d, 7.7d, 7.8b, 7.8c (they start from the soak's saved copy), `reg` and `exit`. No row relies on the by-name acceptance any more.

| ID | Measured (short; full values in verify.json) | Result | Finished (UTC) | Run seed |
|---|---|---|---|---|
| 7.0a | {"job": "7.9-config", "template_frozen_equals_config": true, "refused_when_changed": {"format_id": true, "showdown_commit": true, "s0": true, "e0": true, "l0... | pass | 2026-12-22 08:30 | 7244399162728696600 |
| 7.0b | {"run_seed": 7244399162728696600, "seeds": {"7.1": 4294397911, "7.5": 2114442054, "7.7a": 3644373728, "7.7a:run": 3644373739, "7.7bc": 2117160468, "7.9": 125... | pass | 2026-12-22 08:30 | 7244399162728696600 |
| 7.0c | {"jobs": [{"name": "7.1", "started": 1797927963.951498, "ended": 1797928036.50485, "seconds": 72.55}, {"name": "7.4", "started": 1797928036.703223, "ended": ... | pass | 2026-12-22 08:30 | 7244399162728696600 |
| 7.1a | {"job": "7.1", "trials": 20, "valid_after_kill": 20, "share": 1.0, "rows": [{"begun": 4, "latest": {"seq": 3, "sha256": "8f773d21a7d09a03d000e3893dc65bf0af14... | pass | 2026-12-22 08:27 | 7244399162728696600 |
| 7.1b | {"job": "7.1", "ok": true, "problems": [], "valid": [11, 7, 6], "numbers": [1, 2, 3, 4, 5, 6, 7, 10, 11], "threshold": {"keep": 3}} | pass | 2026-12-22 08:27 | 7244399162728696600 |
| 7.2a | {"pointer": "judged on the Phase 9 8-hour soak in the final configuration: `python -m vespasian.verify phase-9`, runs/phase-9/verify.json and docs/verificati... | judged in phase-9 | 2026-12-22 08:27 | 7244399162728696600 |
| 7.2b | {"pointer": "judged on the Phase 9 8-hour soak in the final configuration: `python -m vespasian.verify phase-9`, runs/phase-9/verify.json and docs/verificati... | judged in phase-9 | 2026-12-22 08:27 | 7244399162728696600 |
| 7.2c | {"pointer": "judged on the Phase 9 8-hour soak in the final configuration: `python -m vespasian.verify phase-9`, runs/phase-9/verify.json and docs/verificati... | judged in phase-9 | 2026-12-22 08:27 | 7244399162728696600 |
| 7.2d | {"pointer": "judged on the Phase 9 8-hour soak in the final configuration: `python -m vespasian.verify phase-9`, runs/phase-9/verify.json and docs/verificati... | judged in phase-9 | 2026-12-22 08:27 | 7244399162728696600 |
| 7.3a | | not in this round | | |
| 7.3b | | not in this round | | |
| 7.3c | | not in this round | | |
| 7.3d | | not in this round | | |
| 7.4a | {"job": "7.4", "restart_waits_s": [5, 10, 20, 40], "expected": [5, 10, 20, 40], "waited_for_real": true, "seconds": 76.46, "exit_code": 5, "crash_loop_alerts... | pass | 2026-12-22 08:28 | 7244399162728696600 |
| 7.4b | {"job": "7.4", "restart_waits_s": [5, 10, 20, 40], "expected": [5, 10, 20, 40], "waited_for_real": true, "seconds": 76.46, "exit_code": 5, "crash_loop_alerts... | pass | 2026-12-22 08:28 | 7244399162728696600 |
| 7.5a | {"job": "7.5a", "cases": {"throughput_drop": {"exit": 0, "want_exit": 0, "alerts": 1, "stop_flag": [false], "in_status": true, "ok": true}, "draw_rate": {"ex... | pass | 2026-12-22 08:29 | 7244399162728696600 |
| 7.5b | {"hits": [], "scope": ["vespasian", "engine/src", "engine/tools", "calc/*/src", "encoder", "tools"], "categories": ["keep_awake", "notification", "backup"]} | pass | 2026-12-22 08:29 | 7244399162728696600 |
| 7.6 | {"job": "7.6", "alerts": {"drop_40pct_16min": ["throughput_drop"], "exactly_half_20min": [], "drop_14min": [], "before_norm": [], "paused_minutes": []}, "exp... | pass | 2026-12-22 08:29 | 7244399162728696600 |
| 7.7a | {"job": "7.7a", "exit": 0, "checks": 50, "versions": 11, "best": 10, "deleted": ["checks/check-0003.pt", "gamelogs/gate/check-0001/game-0020.log", "gamelogs/... | pass | 2026-12-22 08:29 | 7244399162728696600 |
| 7.7b | {"job": "7.7bc", "exit": 3, "alerts": 1, "paused_at_check": 5, "restart_while_over": 3, "files_unchanged_by_refused_restart": true, "resumed_from_seq": 17, "... | pass | 2026-12-22 08:29 | 7244399162728696600 |
| 7.7c | {"job": "7.7bc", "exit": 3, "alerts": 1, "paused_at_check": 5, "restart_while_over": 3, "files_unchanged_by_refused_restart": true, "resumed_from_seq": 17, "... | pass | 2026-12-22 08:29 | 7244399162728696600 |
| 7.7d | | not in this round | | |
| 7.8a | {"pointer": "judged on the Phase 9 8-hour soak in the final configuration: `python -m vespasian.verify phase-9`, runs/phase-9/verify.json and docs/verificati... | judged in phase-9 | 2026-12-22 08:26 | 7244399162728696600 |
| 7.8b | | not in this round | | |
| 7.8c | | not in this round | | |
| 7.9a | {"config": {"pass": true, "settings": 57, "settings_not_in_hash": [], "locks_not_in_hash": [], "same_in_fresh_process": true, "project_hash": "3d436fd6546b87... | pass | 2026-12-22 08:30 | 7244399162728696600 |
| 7.9b | {"config": {"pass": true, "refused_naming_both": true, "segments": [{"config_hash": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "n": ... | pass | 2026-12-22 08:30 | 7244399162728696600 |
| 7.10 | {"plist": "/Users/akhilvarma/Developer/vespasian/.cache/worktrees/p8/tools/launchd/com.vespasian.supervisor.plist", "lint": "/Users/akhilvarma/Developer/vesp... | pass | 2026-12-22 08:30 | 7244399162728696600 |
| 7.11a | {"caching": "off", "audit": {"caching": "off", "audit": "off", "audited": 0, "differences": 0, "cache_code_files": [], "loaded_cache_modules": []}, "caching_... | pass | 2026-12-22 08:30 | 7244399162728696600 |
| 7.11b | {"reason": "caching is off (Phase 3, check 3.18: not needed), so there are no cached facts to audit"} | not applicable | 2026-12-22 08:30 | 7244399162728696600 |
| 7.11c | {"reason": "caching is off (Phase 3, check 3.18: not needed), so there is no cache difference to plant"} | not applicable | 2026-12-22 08:30 | 7244399162728696600 |
| reg | | not in this round | | |
| exit | | not in this round | | |

### After the soak, on the code the real run uses (2026-12-23)

Commit 68ccc7c, calculator build 731bab52; the whole of Phase 7. 7.3b and 7.3c failed the 60-second mark and were accepted by the user (docs/decisions.md). The run behind 7.7d, 7.8b and 7.8c was stopped by hand (SIGTERM) after 31 minutes: `--max-seconds` is only checked between gate checks, so it would have run into the check's own time limit; it had more than its 15 minutes. 7.7d's rate (1,730 MB/h) joins the soak copy's samples to a project folder about 4 GB larger with this round's test files, so it is not a training growth rate. `reg`: 1,519 Python and 571 Node tests passed, 1 skipped in each; cargo passed.

| ID | Measured (short; full values in verify.json) | Result | Finished (UTC) | Run seed |
|---|---|---|---|---|
| 7.0a | {"job": "7.9-config", "template_frozen_equals_config": true, "refused_when_changed": {"format_id": true, "showdown_commit": true, "s0": true, "e0": true, "l0... | pass | 2026-12-22 19:58 | 152042587073974921 |
| 7.0b | {"run_seed": 152042587073974921, "seeds": {"7.1": 809848906, "7.3": 60570014, "7.5": 543771754, "7.7a": 1125071459, "7.7a:run": 1125071462, "7.7bc": 12379621... | pass | 2026-12-22 19:58 | 152042587073974921 |
| 7.0c | {"jobs": [{"name": "7.1", "started": 1797961848.974158, "ended": 1797961881.3296561, "seconds": 32.36}, {"name": "7.3", "started": 1797961881.676747, "ended"... | pass | 2026-12-22 19:58 | 152042587073974921 |
| 7.1a | {"job": "7.1", "trials": 20, "valid_after_kill": 20, "share": 1.0, "rows": [{"begun": 4, "latest": {"seq": 3, "sha256": "2326c85a59399fbe40074c1a7f4246a3c30c... | pass | 2026-12-22 17:51 | 152042587073974921 |
| 7.1b | {"job": "7.1", "ok": true, "problems": [], "valid": [11, 7, 6], "numbers": [1, 2, 3, 4, 5, 6, 7, 10, 11], "threshold": {"keep": 3}} | pass | 2026-12-22 17:51 | 152042587073974921 |
| 7.2a | {"pointer": "judged on the Phase 9 8-hour soak in the final configuration: `python -m vespasian.verify phase-9`, runs/phase-9/verify.json and docs/verificati... | judged in phase-9 | 2026-12-22 17:51 | 152042587073974921 |
| 7.2b | {"pointer": "judged on the Phase 9 8-hour soak in the final configuration: `python -m vespasian.verify phase-9`, runs/phase-9/verify.json and docs/verificati... | judged in phase-9 | 2026-12-22 17:51 | 152042587073974921 |
| 7.2c | {"pointer": "judged on the Phase 9 8-hour soak in the final configuration: `python -m vespasian.verify phase-9`, runs/phase-9/verify.json and docs/verificati... | judged in phase-9 | 2026-12-22 17:51 | 152042587073974921 |
| 7.2d | {"pointer": "judged on the Phase 9 8-hour soak in the final configuration: `python -m vespasian.verify phase-9`, runs/phase-9/verify.json and docs/verificati... | judged in phase-9 | 2026-12-22 17:51 | 152042587073974921 |
| 7.3a | {"job": "7.3", "trials": [{"ok": true, "recovery_s": 31.175561292096972, "killed_pid": 77996, "session_before": "1797961883.318091-77271", "session_after": "... | pass | 2026-12-22 19:24 | 152042587073974921 |
| 7.3b | {"job": "7.3", "trials": [{"ok": true, "recovery_s": 72.02220579097047, "killed_pid": 83196, "session_before": "1797963217.711105-83196", "session_after": "1... | fail, accepted by the user | 2026-12-22 19:24 | 152042587073974921 |
| 7.3c | {"job": "7.3", "trials": [{"ok": true, "recovery_s": 74.84247566619888, "killed_pid": 89332, "session_before": "1797964682.317178-89323", "session_after": "1... | fail, accepted by the user | 2026-12-22 19:24 | 152042587073974921 |
| 7.3d | {"job": "7.3", "trials": [{"ok": true, "recovery_s": 21.087431750260293, "killed_pid": 95675, "session_before": "1797966191.217169-95675", "session_after": "... | pass | 2026-12-22 19:24 | 152042587073974921 |
| 7.4a | {"job": "7.4", "restart_waits_s": [5, 10, 20, 40], "expected": [5, 10, 20, 40], "waited_for_real": true, "seconds": 76.38, "exit_code": 5, "crash_loop_alerts... | pass | 2026-12-22 19:26 | 152042587073974921 |
| 7.4b | {"job": "7.4", "restart_waits_s": [5, 10, 20, 40], "expected": [5, 10, 20, 40], "waited_for_real": true, "seconds": 76.38, "exit_code": 5, "crash_loop_alerts... | pass | 2026-12-22 19:26 | 152042587073974921 |
| 7.5a | {"job": "7.5a", "cases": {"throughput_drop": {"exit": 0, "want_exit": 0, "alerts": 1, "stop_flag": [false], "in_status": true, "ok": true}, "draw_rate": {"ex... | pass | 2026-12-22 19:26 | 152042587073974921 |
| 7.5b | {"hits": [], "scope": ["vespasian", "engine/src", "engine/tools", "calc/*/src", "encoder", "tools"], "categories": ["keep_awake", "notification", "backup"]} | pass | 2026-12-22 19:26 | 152042587073974921 |
| 7.6 | {"job": "7.6", "alerts": {"drop_40pct_16min": ["throughput_drop"], "exactly_half_20min": [], "drop_14min": [], "before_norm": [], "paused_minutes": []}, "exp... | pass | 2026-12-22 19:26 | 152042587073974921 |
| 7.7a | {"job": "7.7a", "exit": 0, "checks": 50, "versions": 11, "best": 10, "deleted": ["checks/check-0003.pt", "gamelogs/gate/check-0001/game-0020.log", "gamelogs/... | pass | 2026-12-22 19:26 | 152042587073974921 |
| 7.7b | {"job": "7.7bc", "exit": 3, "alerts": 1, "paused_at_check": 5, "restart_while_over": 3, "files_unchanged_by_refused_restart": true, "resumed_from_seq": 17, "... | pass | 2026-12-22 19:26 | 152042587073974921 |
| 7.7c | {"job": "7.7bc", "exit": 3, "alerts": 1, "paused_at_check": 5, "restart_while_over": 3, "files_unchanged_by_refused_restart": true, "resumed_from_seq": 17, "... | pass | 2026-12-22 19:26 | 152042587073974921 |
| 7.7d | {"job": "7.8", "growth": {"bytes_per_hour": 1729999918.1374357, "days_to_cap": 0.9833142230230966, "start_bytes": 4398325760.0, "end_bytes": 9172795392.0, "t... | pass | 2026-12-22 19:58 | 152042587073974921 |
| 7.8a | {"pointer": "judged on the Phase 9 8-hour soak in the final configuration: `python -m vespasian.verify phase-9`, runs/phase-9/verify.json and docs/verificati... | judged in phase-9 | 2026-12-22 17:50 | 152042587073974921 |
| 7.8b | {"job": "7.8", "lines": 12, "widest": 100, "missing": [], "screen": ["Run /Users/akhilvarma/Developer/vespasian/.cache/worktrees/p8/runs/phase-7/jobs/7.8/run... | pass | 2026-12-22 19:58 | 152042587073974921 |
| 7.8c | {"job": "7.8", "start_record": {"frozen": {"draw_value": 0.5, "e0": 651.6, "f": 800, "format_id": "gen9championsvgc2026regmd", "l0": 651.9, "operating_point"... | pass | 2026-12-22 19:58 | 152042587073974921 |
| 7.9a | {"config": {"pass": true, "settings": 57, "settings_not_in_hash": [], "locks_not_in_hash": [], "same_in_fresh_process": true, "project_hash": "807c1a555a395b... | pass | 2026-12-22 19:58 | 152042587073974921 |
| 7.9b | {"config": {"pass": true, "refused_naming_both": true, "segments": [{"config_hash": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "n": ... | pass | 2026-12-22 19:58 | 152042587073974921 |
| 7.10 | {"plist": "/Users/akhilvarma/Developer/vespasian/.cache/worktrees/p8/tools/launchd/com.vespasian.supervisor.plist", "lint": "/Users/akhilvarma/Developer/vesp... | pass | 2026-12-22 19:58 | 152042587073974921 |
| 7.11a | {"caching": "off", "audit": {"caching": "off", "audit": "off", "audited": 0, "differences": 0, "cache_code_files": [], "loaded_cache_modules": []}, "caching_... | pass | 2026-12-22 19:58 | 152042587073974921 |
| 7.11b | {"reason": "caching is off (Phase 3, check 3.18: not needed), so there are no cached facts to audit"} | not applicable | 2026-12-22 19:58 | 152042587073974921 |
| 7.11c | {"reason": "caching is off (Phase 3, check 3.18: not needed), so there is no cache difference to plant"} | not applicable | 2026-12-22 19:58 | 152042587073974921 |
| reg | {"seconds": 1180.16, "target_s": 300, "suites": [{"name": "pytest", "passed": true, "seconds": 1026.53, "summary": "1519 passed, 1 skipped, 1 warning in 1025... | pass | 2026-12-22 20:17 | 152042587073974921 |

## Exit criteria, cleanup and named exceptions

- **Exit:** every row of "Every check" passes in the formal run (7.8a as its 15-minute proof run), except the rows marked n/a below, the whole fast suite passes, and `verify phase-7 --exit-check` finds `runs/phase-7/` gone, `git status` clean and none of Phase 7's recorded processes alive.
- **Cleanup:** everything under `runs/phase-7/` (development and formal data, simulated checkpoints and snapshots, logs), in this worktree and in the main checkout, once the report holds its numbers. The development seed register is part of `runs/phase-7/` and goes with it after the formal run. `tools/launchd/com.vespasian.supervisor.plist` is product (the user installs it if they want), not verification data.
- **Named exception: the process check is scoped.** The plan's "`pgrep` returns nothing" becomes "none of the processes Phase 7 started is alive" (pids in `runs/phase-7/pids.jsonl`), because other work (Phase 3's formal run, other agents) runs on the same Mac and must not be counted or touched.
- **Named exception: 7.11 while caching is off.** 7.11b (the 1-in-1,000 audit rate) and 7.11c (the planted-difference stop) are not applicable: Phase 3 decided caching is not needed (3.18) and no cache exists. 7.11a (caching off said, refused if on, no cache code loaded, shown in `status`) is checked instead. If a cache is ever built, both rows apply in full and are built then.
- **Built ahead:** this phase's code and fast tests are built now, beside Phase 3's formal run and under a 2-process limit; its formal checks and proof runs run later, after Phase 3 has committed and Phases 5, 6 and 7 are merged into `main`, one after another.
- **If it can't pass:** as the plan says, blocking: the soak test is meaningless without it.
