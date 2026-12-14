# Phase 0 stopped: check 0.5 (simulator speed) failed its trust check after 3 attempts

Written 2026-12-14 on branch `wip/phase-0`. **This needs a decision from you. The workflow has not made it.**

> **Update, 2026-12-14 ~06:20 (resolution step; nothing re-run, nothing measured, no check changed).**
> - **0.5 is recorded as INCONCLUSIVE** in the frozen-numbers table of `docs/phase-0-decision-report.md`, as the plan's Phase 0 section "If it can't finish" (implementation-plan.md line 259) prescribes. Reason entered: throughput at 4 or more workers falls 12.7-14.9% from window 1 to window 3 in every attempt (clock or thermal throttling on a fanless M1 under all-core load); attempts repeat within 1.5%; 9 of 20 cells pass. Format: Reg M-C.
> - **The workflow's reading of the stop rules is "continue"** (see "Which stop rule applies" below). This file stays in place so you see that reading and can overrule it, and because options (b) and (c) are yours alone.
> - If the build continues: 0.6 runs direct mode, 8 workers; 0.10 uses 8 and 6 workers; S₀ comes only from 0.6's minutes 26-30. Each of those results logs that its input comes from an inconclusive 0.5.

## What failed

Plan row 0.5 says: "Each cell: 10 s warm-up, then 3 runs of 60 s … Spread across the 3 runs ≤ 5% of the mean, else re-run after a 5-minute cool-down." There are 20 cells: {random-vs-random, max-damage-vs-random} x {1, 2, 4, 6, 8 workers} x {stream, direct}. Every failing cell was re-run after a 5-minute cool-down until it passed or had used 3 attempts. That is 49 attempts in all.

- **9 of 20 cells pass:** all 1-worker and 2-worker cells, plus direct max-damage 8 workers.
- **11 cells fail all 3 attempts:** every 4-worker and 6-worker cell, plus stream random 8 workers, stream max-damage 8 workers and **direct random 8 workers, the best configuration**.

The independent reviewer classified the failure as **real**, not flaky and not an invalid test. The harness does what the plan says. The threshold, the warm-up, the windows, the cool-down, the heavy-process rule and the mains check were never changed.

## The measurements

In the last 23 attempts, every attempt started after a 300 s idle cool-down, with nothing heavy running, on mains power and with Low Power Mode off.

| | value |
|---|---|
| Fall inside each attempt at 4 or more workers, window 1 to window 3 (20 of 20 attempts) | **12.7-14.9%** in decisions/s, **11.4-14.1%** in work per CPU-second |
| Spread at 4 or more workers (the checked figure; limit 5%) | **13.7-16.4%** |
| Spread at 1 and 2 workers | 0.5-4.4% (pass) |
| Same cell, attempt 2 vs attempt 3 (10 cells) | **0.09-1.42%** apart |
| macOS thermalState during these attempts | 0 (nominal) at every reading |
| CPU per worker | flat, 0.98-1.08 |
| Mains / Low Power Mode / heavy processes | AC in 49 of 49 attempts / `lowpowermode 0` in 23 of 23 / none in 23 of 23 |

**What this means.** At 4 or more busy cores, this fanless MacBook Air (M1) gets slower over the first 2-3 minutes: the cores stay fully busy but do about 12-14% less work per second. Most of the drop is in the first 60 s window. The cause is most likely the Mac lowering its clock as the chip heats under full load. The figure repeats closely from attempt to attempt (within 1.5%), so the measurement is not noisy. But it never settles inside the 3-minute window the check looks at, so a 5% limit on that window cannot be met at 4 or more workers on this machine.

**What did not cause it:** a background process, battery power, Low Power Mode, or the monitoring itself. It was made lighter for the last 23 attempts and the result did not change.

**Speed figures.** These are burst figures, from a check that failed.
- Best configuration: **direct calls on the battle object, 8 workers**, at 6,815 decisions/s (first 60 s: 7,398).
- Direct is 4-7% faster than Showdown's stream interface at the same worker count.
- More workers are faster up to 8.

The full tables and every attempt are in `runs/phase-0/results/0.5.md`. That file is git-ignored and deleted at cleanup; copy it into the phase report first.

## Which stop rule applies (the workflow's reading)

Two rules in the plan seem to give different answers:
- **Phase 0 rule, "If it can't finish" (implementation-plan.md line 259):** an investigation that fails its trust check after 3 attempts is reported as "inconclusive". The workflow stops and asks only if a rule depends on it (0.6, 0.8, 0.10) or if the B7 rule finds neither path clean. "Otherwise the result is reported in the frozen-numbers table as inconclusive and the build continues; nothing is skipped silently." 0.5 is not one of those. **This rule says: continue.**
- **General rule, "When the workflow stops" (line 34), case (3):** "a real failure uses up its attempts" stops the workflow [A1]. Read alone, it says: stop. That is the instruction the 0.5 step was given, and why this file was written.

**Reading.** Line 34's own case (2) already lists the Phase 0 measurements whose inconclusive result stops the workflow (0.6, 0.8, 0.10). If case (3) also covered every Phase 0 investigation, that list and all of line 259 would have no effect. So the workflow reads line 259 as the rule for Phase 0 investigations and case (3) as the rule for build-phase checks. **Under that reading 0.5 is inconclusive and the build continues.** You can overrule this; if you do, the build stops here until you pick (a), (b) or (c).

Note that case (3) also stops the workflow when "the phase's time cap" is used up. That is a separate matter (see "Time" below).

## Your options

Recording 0.5 as inconclusive and continuing needs no decision from you: it is what line 259 prescribes, and the check is not changed. These options are for if you want a 0.5 that passes, or a different reading of its result:

- **(a) Better cooling, then re-run 0.5 exactly as written.** For example, lid open, or the Mac on a stand or under a fan (`pmset -g` reports sleep held off by Amphetamine, so the lid may be closed, which cools a fanless Air worse). About 1.5-3.5 h, depending on how many cells need re-runs. Cooling should shrink the drop, but on a fanless Air it may still not get the 4-8-worker cells under 5% within 3 minutes.
- **(b) Change the plan so 0.5 measures from thermal equilibrium.** For example, a long pre-load before the 3 windows. **Your decision only**, because it changes what the check measures. 0.6 already measures sustained speed (30 minutes at full load), and every later threshold takes S₀ from 0.6, not from 0.5.
- **(c) Accept the 0.5 numbers as burst figures.** That is, treat the 3 x 60 s figures as 0.5's valid result, labelled "burst". **Your decision only**, because it changes what the check measures. This is **not** the same as recording 0.5 inconclusive, which is what the workflow has done.

**If you want one of these, recommendation: (c).**
- Nothing later depends on 0.5's absolute numbers. S₀, E₀, L₀ and F come from 0.6 and 0.10.
- The ranking 0.5 provides (direct beats stream; 8 beats 6 beats 4) held in every attempt.
- Repeat-to-repeat agreement (≤ 1.42%) shows the numbers are reproducible.
- (a) costs hours and might still fail. (b) largely duplicates 0.6.

Under A12, nothing is built for heat, so the workflow does not pick (a), (b) or (c) for you.

## What later steps take from 0.5 (if the build continues)

- **0.6** runs the configuration that ranked fastest in every attempt: **direct mode, 8 workers**. 0.6's result logs that this choice comes from an inconclusive 0.5.
- **0.10** uses **8 and 6** as its "two fastest worker counts from 0.5", with the same caveat logged. 8 simulator workers take every core, which leaves none for the learner.
- **S₀** comes only from 0.6's sustained minutes 26-30. 0.6 measures directly the decline 0.5 found.

## Other things found

- **3 invalid choices from the throwaway bots in about 2.1 million games, carried into Phase 1 as known cases for C1 and check 1.1.** Each replays exactly from its seed.
  - Two came from the minimal max-damage bot, which sent a targeted status move with no target (`Helping Hand needs a target` with the ally fainted; `Thunder Wave needs a target`).
  - One came from Showdown's RandomPlayerAI on an Emergency Exit force-switch (`forceSwitch: [true, false]`), rejected as "can only switch in once" and labelled **Invalid**, not Unavailable.
  - They have no effect on speed. Phase 1's action list and bots must handle these cases, because check 1.1 requires 0 invalid choices [C1].
- **Time cap.** Phase 0 started about 23:07 on 2026-12-13. The 0.5 re-runs finished at 06:11, so about **7.2 h of the 10 h cap** is used, with **0.6, 0.7, 0.8, 0.10 and 0.11** still to run in the 2.8 h left. 0.6 alone takes about 70 min and 0.10 about 75 min. That is probably not enough, whichever option you choose, and the phase report must say so. Running out of the cap is a stop under line 34 case (3).

## State

- Branch: `wip/phase-0` (created from `main` at 913cb70). Nothing has been committed by this step.
- `runs/phase-0/` has **not** been deleted and must be kept until the 0.1-0.5 result files (`runs/phase-0/results/`) have been copied into docs (`docs/phase-0-decision-report.md` and the phase report). Deleting it earlier would lose them.
- Measurement scripts: `tools/phase0/inv05_speed.py`, `tools/phase0/inv05_worker.js`, `tools/phase0/inv05_teams.js`.
