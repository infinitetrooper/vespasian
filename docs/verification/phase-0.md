# Phase 0 verification report: data for decisions

**Result: measurements, rules and reports complete; the decision report reads GO** ([../phase-0-decision-report.md](../phase-0-decision-report.md)). **Nothing is still open.** 0.1 was reported as inconclusive at first because the independent review its retry needed had not been done; that review was done afterwards (2026-12-14, section "Independent review of 0.1" below) and classified the change as a harness fix, so **0.1 is PASS** (attempt 2). **Cleanup is done** (2026-12-14): `runs/phase-0/` has been deleted, and `git status` shows only an untracked `bench/` folder, which Phase 0 was told not to touch and which is dealt with separately from Phase 0. Phase 0 ran from about 23:07 on 2026-12-13 (when `runs/phase-0/` was created) to about 16:10 on 2026-12-14, on branch `main`, on an Apple M1 MacBook Air (4 performance + 4 efficiency cores, 16 GB, fanless, macOS 27.2.1), Node v26.15.0, Python 3.15.3, torch 2.15.0, pinned Showdown `24c80eefdadc02bbcac1d3a3e69c9f89dad244f7`.

Phase 0 builds throwaway measurement scripts (`tools/phase0/`), not product code. All generated data is under the git-ignored `runs/phase-0/`; the numbers below and in the decision report were copied from it before it was deleted at cleanup (2026-12-14). These two reports are now the only record.

**Terms.** The decision report's section "A few terms used below" explains every technical word used here. The ones this report leans on most:
- **Worker**: one separate program (a Node process) that runs Showdown battles; 8 workers = 8 such programs side by side, one per CPU core.
- **Transport**: how a worker passes a game position to the Python program running the model and gets the answer back: **TCP** loopback (like network traffic that never leaves the Mac), **pipes** (the two programs' standard input and output joined directly) or a **Unix-domain socket** (a third local option).
- **Learner**: the part that trains the model on the GPU. **Bottleneck**: the slowest part of the chain, which sets the speed of the whole.
- **Throttling**: the Mac slowing its chips when they get hot. The clock speed could not be read without admin rights, so slowdowns here are called *most likely* throttling.
- **thermalState**: macOS's own coarse heat signal: 0 normal, 1 fair, 2 serious, 3 critical.
- **Back-pressure**: the workers may run at most 2 rollouts (training batches of 8,192 decisions) ahead of the learner; when that buffer is full they wait.
- **Spread**: (largest − smallest) ÷ mean of the measurement windows; several trust checks limit it.
- **Independent reviewer**: a separate agent that did not write the code or the test; the plan's Failure rule makes it classify every failing check before a retry counts.

## Goals (from implementation-plan.md, Phase 0)

1. Measure what the Section B decisions (B1–B8 in decisions.md) need: Showdown's Champions formats (0.1), usage data and the A3 test (0.2), the mechanic (0.3), open team sheets (0.4), simulator speed (0.5), sustained speed and heat (0.6), bridge cost (0.7), fact code paths (0.8), combined load (0.10) and projections (0.11). 0.9 (framework) was already decided (B6).
2. Build the pool list by the C13 rule and apply the A3 data test to it.
3. Apply the B8 rule (0.12) and the B5 rule (0.13), and record B7 amended with its reference checked clean (0.14).
4. Write the decision report with the frozen numbers.

## Every trust check

| ID | Trust check (plan) | Measured | Result |
|---|---|---|---|
| 0.1 | 1,000 of 1,000 games finish with a winner or draw, 0 crashes, 0 rejected choices; format list read from Showdown's own data | 12 Champions doubles formats × 1,000 games: 12,000 / 12,000 finished, 0 crashes, 0 hangs in both attempts; format list from `Dex.formats.all()` + `getRuleTable()`, no web; detector self-test caught a deliberate invalid choice. **Attempt 1: 31 `[Unavailable choice]` refusals in 26 of 12,000 games, 0 `[Invalid choice]`. Attempt 2: 0 rejected**, after the test player was changed to also read the true trapped/disabled state | **PASS (attempt 2), after independent review.** At first reported inconclusive because the change to the test player had not been classified. The independent reviewer (2026-12-14) classified it as an **invalid test fixed at the same threshold** (Failure rule, class 2), not a narrowing: attempt 1's 31 refusals were all Showdown deliberately hiding a fact from the player, not the engine failing; attempt 2 keeps "0 rejected" and counts every refusal of either kind. A replay with the original seeds reproduced both attempts exactly and showed every choice the change affected came from such a hidden fact. Details: "Independent review of 0.1" below. No rule or GO condition depends on 0.1; C1 makes Phase 1 count and handle these refusals (checks 1.1, 1.2a) |
| 0.2 | Usage % sums to 600% ± 1%; summary and detailed files agree on every top-100 figure within 0.1 points; month-to-month rank correlation reported (expect ≥ 0.8); checksums recorded | sums 599.99942-600.00012 (tables) and 599.6376-600.0000 (chaos), 88 / 88; max difference 7.1e-15 points, 44 / 44; Reg M-C Spearman 0.910-0.977 (no flag); 280 / 280 checksums | **PASS** |
| 0.2 / A3 | A3 on the C13-built pool: format exists; ≥ 200,000 battles in the latest month; detail published; 100th entry ≥ 2,000 team appearances | `gen9championsvgc2026regmc` exists; 1,063,949 battles (2026-11); detail for all top 150 at all cutoffs; **#100 Toxtricity 14,521** | **GO** |
| 0.3 | Rule reading and event counts agree (the mechanic in the rules is the only one in the logs) | Reg M-D: Mega only in rules; 1,524 `-mega`, 0 others, only `canMegaEvo` offered (3,631). Reg M-C: 1,537 `-mega`, 0 others (3,587). Plus: 1 Mega per side, stat formula 0 / 12,000 and 0 / 1,524 mismatches, 100 / 100 replays | **PASS** |
| 0.4 | 20 games with known teams: every revealed field matches the true team; spread fields absent | 0 mismatches in 2,880 set comparisons; Stat Points and IVs absent 2,880 / 2,880; **nature present 2,880 / 2,880** | **Inconclusive** after 3 attempts: real difference from decisions.md (Showdown's `battle.ts` line 3270 always shows nature in Champions). Settled by the user's B2 answer (2026-12-13): a bridge filter removes the opponent's nature |
| 0.5 | Spread across the 3 runs ≤ 5% of the mean (else re-run after a 5-minute cool-down); mains power; no other heavy process | 9 of 20 cells pass; 11 fail all 3 attempts with spreads 13.69-16.40% (every 4- and 6-worker cell, stream random 8, stream max-damage 8, direct random 8); window 1 → 3 decline 12.7-14.9%; attempts repeat within 0.09-1.42%; AC 49 / 49; no heavy process | **Inconclusive** (most likely throttling of a fanless M1 at 4+ busy cores; details below) |
| 0.6 | Report the ratio of minutes 26-30 to minutes 1-2 and each run's minutes 26-30 mean | full load 0.812 and 5,828; performance cores only 0.821 and 4,603 decisions/s; logged every minute (throughput, `pmset -g therm`, power); AC 60 / 60 minutes; no heavy process | **PASS** |
| 0.7 | 1,000,000 messages, 0 lost or corrupted; decisions/s vs 0.5 reported | TCP, pipes, Unix socket: 1,000,000 each end to end, 0 lost, 0 corrupted; transport-alone runs also 0 / 0; negative controls catch a flipped byte, a skipped sequence and a dropped reply. **Decisions/s vs 0.5** (6,815, direct, 8 workers, inconclusive, Reg M-C): TCP 5,912 (-13.2%), pipes 5,709 (-16.2%), Unix socket 5,577 (-18.2%); no-bridge baselines 6,477 / 6,457 (-5.0% / -5.2%). Same-session overhead vs no bridge (6,467): -8.6%, -11.7%, -13.8% | **PASS** |
| 0.8 | Actual damage from Showdown's log of the same game; complete mismatch list; ≥ 2,000 attacks; live and random-number state unchanged | 11,277 attacks, all compared; A 11 mismatches (11 explained), B 295 (295 explained); every one listed with its cause; state and PRNG unchanged 11,628 / 11,628 | **PASS** |
| 0.9 | — | Already decided (B6, PyTorch ~5M); `bench/` not run or changed | n/a |
| 0.10 | Every run: memory < 12 GB; swap growth ≤ 1 GB; three 5-minute windows agree within 10% on both figures | memory 4.72-5.10 GB and swap growth 0.00 GB in every run; window spreads in the five valid runs 11.4/10.7% (c8-tcp-r2), 20.5/20.9%, 22.9/22.7%, 26.1/25.4%, **24.3/23.6% (c8-tcp-a2)** | **Inconclusive** (fanless M1 GPU throttling after 8-14 minutes; setups effectively tied; "throttling" is inferred from the GPU step time rising from ~277 ms to 340-420 ms, not measured directly: thermalState never passed 1 and `pmset -g therm` recorded no warning). B5 applied by the user's decision of 2026-12-14 |
| 0.11 | Arithmetic shown so it can be checked by hand | in the decision report, "0.11 Projections" | **PASS** |
| 0.12 | Report shows both minutes 26-30 means and the chosen point; recomputed from the per-minute log, the choice equals the larger | `verify phase-0`: full 5,828.3, performance cores 4,602.9 → full load | **PASS** |
| 0.13 | Every candidate's (a), (b) and end-to-end in the report; recomputed, the chosen pair has the largest end-to-end rate | All 9 runs' figures recomputed from the logs by `verify phase-0` and shown in the report. No valid run passes 0.10's trust check, so the rule's "largest end-to-end" could not be applied to a passing run; **applied as the user decided: 8 workers + TCP, 2 PPO passes, E₀ 651.6 / L₀ 651.9 from c8-tcp-a2; F = 978** (1.5 × L₀ = 977.92, rounded up to the next whole number, so the floor is never below 1.5 × L₀; 978 is the one frozen value) (the recorded values equal the log values). 8 + TCP also has the largest end-to-end rate among re-run 1's valid runs (740.8) | **Applied by the user's decision** (0.10 inconclusive) |
| 0.14 | 0.8's figures for both paths shown; reference (candidate A) has 0 unexplained mismatches | A: 11,277 attacks, 11 mismatches, 11 explained, **0 unexplained**, 1,419.8 µs per calculation; B: 295 / 295 / 0, 35.6 µs | **PASS** (reference clean) |
| Report | Starts with GO or STOP; no "waiting for the user" or "stops here for the user" wording; frozen table complete; "Made during build" recorded | `verify phase-0` checks only three things: the first line is `**GO**`, neither stale phrase appears, and decisions.md contains the heading `## Made during build`. **It does not check the rows under that heading or the frozen table.** Those were checked by hand: decisions.md "Made during build" has the 0.12, 0.13 and 0.14 rows plus every Phase 0 small decision and workflow reading; the frozen table has every item the plan's Output section lists, each with its format | **PASS** (script part); hand check done |

`verify phase-0` (`tools/phase0/verify_phase0.py`) result on 2026-12-14: **pass**. What each part means:
- **0.12 PASS**: both minutes 26-30 means recomputed from 0.6's per-minute log (5,828.3 and 4,602.9) and the recorded choice (full load) is the larger.
- **0.13 PASS** means only that **the recorded E₀ / L₀ / F, workers and transport equal c8-tcp-a2's logged values** (651.6 / 651.9 / 978, 8, TCP) and that run is valid. It is **not** the plan's 0.13 recomputation ("the chosen pair has the largest end-to-end rate" from a run that passed 0.10's trust check): no run passed, so that recomputation cannot pass, and 0.13 stands as **applied by the user's decision** (table row above). The script also lists every candidate's figures and reports that no valid run passed the trust check.
- **0.14 PASS**: candidate A's row in 0.8 shows 0 unexplained mismatches and mismatches = explained (11 = 11).
- **A3 PASS**: the C13-built pool's 100th entry has ≥ 2,000 team appearances (14,521).
- **report PASS**: the three text checks described in the "Report" row above, nothing more.

## Attempts used

| ID | Attempts | What happened |
|---|---|---|
| 0.1 | 2 of 3 | Attempt 0 (first code, discarded) and attempt 1: a player seeing only Showdown's request had 31 `[Unavailable choice]` refusals in 26 of 12,000 games (21 hidden trapping, 10 hidden disabling such as Imprison). Attempt 2: the random player also reads the true trapped/disabled state from the battle object: 0 refusals. Threshold and definition of "rejected" unchanged. The workflow believed the change was a harness fix (a test bug), but the independent reviewer's classification had not been obtained, so 0.1 was first reported as inconclusive. **The independent review (2026-12-14) classified it as an invalid test (class 2), fixed at the same threshold**: attempt 1 is not a real failure and does not use up an attempt; **0.1 is PASS on attempt 2**. The third attempt was not used. C1 later made "player view only, refusals handled and counted" the rule for Phase 1 |
| 0.2 | 1 (plus the C13 rebuild) | Passed first time; the pool list was rebuilt by the C13 rule at the end of Phase 0 (no new download) |
| 0.3 | 1 | Passed |
| 0.4 | 3 of 3 | Attempt 1 captured and compared; attempts 2 and 3 diagnosed from stored data and the engine source (no re-run: the cause is a code constant) |
| 0.5 | 3 of 3 on each of 11 failing cells; 49 attempts in all | See "0.5 in detail" |
| 0.6 | 1 (after a 2-minute smoke test whose outputs were deleted) | Passed |
| 0.7 | 1 (harness revised once mid-schedule) | Attempt 1's worker allocated a fresh write buffer per batch (UDS 5,125 decisions/s); changed to pooled buffers and re-ran UDS, pipes, TCP and the closing baseline. Trust check passed in both versions |
| 0.8 | 1 (after a 50-game pilot used only to find harness gaps) | Passed |
| 0.10 | First schedule (no attempt used: flaky/environmental, 3 of 4 runs on battery); re-run 1 = attempt 1 (4 valid runs, all FAIL); attempt 2: 1 of 4 runs completed (c8-tcp-a2, FAIL), then stopped by the user's decision | See the decision report, B5 |

## 0.5 in detail (folded in from the former `phase-0-FAILED.md`)

**What failed.** Plan row 0.5: "Each cell: 10 s warm-up, then 3 runs of 60 s … Spread across the 3 runs ≤ 5% of the mean, else re-run after a 5-minute cool-down." 20 cells: {random-vs-random, max-damage-vs-random} × {1, 2, 4, 6, 8 workers} × {stream, direct}. Every failing cell was re-run after a 5-minute cool-down until it passed or had used 3 attempts: 49 attempts in all (26 in the first session, 23 in the re-run session of 03:00-06:11 on 2026-12-14).
- **9 of 20 cells pass:** all 1-worker and 2-worker cells, plus direct max-damage 8 workers.
- **11 cells fail all 3 attempts:** every 4-worker and 6-worker cell, plus stream random 8, stream max-damage 8 and direct random 8 workers, the best configuration.
- The independent reviewer classified the failure as **real**, not flaky and not an invalid test. The threshold, warm-up, windows, cool-down, heavy-process rule and mains check were never changed.

**Measurements** (the last 23 attempts each started after a 300 s idle, with nothing heavy running, on mains, Low Power Mode off):

| | value |
|---|---|
| Fall inside each attempt at 4+ workers, window 1 to window 3 (20 of 20 attempts) | 12.7-14.9% in decisions/s; 11.4-14.1% in work per CPU-second |
| Spread at 4+ workers (the checked figure; limit 5%) | 13.7-16.4% |
| Spread at 1 and 2 workers | 0.5-4.4% (pass) |
| Same cell, attempt 2 vs attempt 3 (10 cells) | 0.09-1.42% apart |
| macOS thermalState during these attempts | 0 (nominal) at every reading |
| CPU per worker | flat, 0.98-1.08 |
| Mains / Low Power Mode / heavy processes | AC in 49 of 49 / `lowpowermode 0` in 23 of 23 / none in 23 of 23 |

**What this means.** At 4 or more busy cores this fanless Mac gets slower over the first 2-3 minutes: the cores stay fully busy but do 12-14% less work per second, most of it in the first 60 s window. The likely cause is the Mac lowering its clock as the chip heats (throttling); the clock itself could not be read without admin rights. The figure repeats within 1.5% between attempts, so the measurement is not noisy; it never settles inside the 3-minute window the check looks at. Not the cause: a background process, battery power, Low Power Mode, or the monitoring (made lighter for the last 23 attempts with no change). The re-runs ran 11-26% faster than the first session's warm-started attempt 1 of the same cells, so the 5-minute cool-down matters for the absolute level but not for the decline.

**Stop-rule reading at the time.** The Phase 0 rule "If it can't finish" reports an investigation that fails its trust check after 3 attempts as inconclusive and, as worded then, stopped only for one a rule depends on: **"0.6, 0.8, 0.10"** (the deleted FAILED file quoted that list). The wording has since changed: it now names 0.6 and 0.10, plus 0.14's reference not being clean. 0.5 is in neither list, so the workflow read it as "inconclusive, the build continues", and wrote `phase-0-FAILED.md` so the user could see that reading and three options that would change what the check measures: (a) better cooling and a re-run as written; (b) change the plan so 0.5 measures from thermal equilibrium; (c) accept the 0.5 numbers as burst figures (recommended if any).

**Outcome.** The user let Phase 0 run to completion on 2026-12-14 (decisions.md, "Phase 0 time limit"): **0.5 stays inconclusive as the plan prescribes and S₀ comes from 0.6.** None of (a), (b) or (c) was chosen; 0.5's numbers are information only. 0.6 ran direct mode, 8 workers, and its result file logged that this input came from an inconclusive 0.5. 0.10 used 8 and 6 workers (0.5's two fastest worker counts); 0.10's own logs and result files did not note that 0.5 was inconclusive (the note is made here and in the decision report).

**Speed figures (burst, from a check that failed, Reg M-C).** Best configuration: direct calls on the battle object, 8 workers, 6,815 decisions/s random-vs-random (first 60 s 7,398). Direct is 4-7% faster than the stream interface at the same worker count; more workers are faster up to 8. The full per-cell table is in the decision report (B5).

**Other things found in 0.5:** 3 invalid choices from the throwaway bots in about 2.1 million games (two max-damage-bot target bugs, one RandomPlayerAI Emergency Exit force-switch labelled Invalid); listed in the decision report under "Carried into Phase 1".

## Small decisions made (each with its reason)

Setup
- pnpm settings in `pnpm-workspace.yaml` as well as `.npmrc`: pnpm 12 ignores pnpm-specific settings in `.npmrc`.
- Only esbuild may run install scripts (`allowBuilds`): the simulator needs no sqlite build.
- Showdown's `dist/` built by a root `postinstall`: the git-hosted package ships no prebuilt `dist/`.
- `@smogon/calc` from npm pinned to exactly 0.12.0; Python from Homebrew 3.15.3 (torch 2.15.0 installs and MPS works); `numpy` added for the measurement scripts.

0.1-0.4
- 0.1: `move: 0.8` (switches about 20% of the time) and `mega: 0.5` for the random player, a uniformly random team preview, and the `trueLegal` player in attempt 2 (believed a harness fix at an unchanged threshold; confirmed as one by the independent review of 2026-12-14, so 0.1 is PASS).
- 0.2: months 2026-09/10/11 (the last 3 full months); "600% ± 1%" read as ± 1 percentage point (stricter); A3 condition 4 required at all four cutoffs in the first pass (strictest reading); team appearances = the summary table's Raw column (about 12% below chaos; conservative).
- 0.3: a mechanic-agnostic bot that uses any offered mechanic half the time, so any mechanic the engine offered would show in the logs.
- 0.4: random validated teams (more fields exercised); both formats and both enabling routes; an independent Python parser cross-checked against `Teams.unpack`; no capture re-run in attempts 2 and 3; the filter demo reported separately and only for the opponent's sheet.

0.5-0.8
- 0.5: lighter monitoring in the re-run session (one `ps` sample instead of `top -l 2`; thermalState read in-process) so the monitoring could not cause the decline.
- 0.6: 10 s warm-up (as 0.5); random-vs-random (0.5's best configuration); 4 workers for the reduced load (one per performance core; macOS has no core-pinning API; the leak to efficiency cores was measured at 4-7% of worker CPU); 10-minute idle before the full-load run; per-core load from `host_processor_info`.
- 0.7: 16,544-byte frames (16 × 256 float32 + mask + header, the benchmarked input shape); candidates TCP, pipes, Unix socket (no download needed); 32 games in flight per worker; every decision bridged, forced ones included (conservative); 300 s cool-down and a no-bridge baseline first and last; Python sets 4 MB socket buffers on its end.
- 0.8: varied natures and Stat Points (so stat errors show); prediction point = start of the move action; predicted set for the crit state the log shows; `[from]` and self-inflicted damage are not attacks; the state/PRNG check covers non-Status moves; species fallbacks for the calculator; A timed both as verified and as a lean lower bound.

0.10
- All four candidates re-run under one rule set (mains at every sample, 1,200 s idle plus a GPU-alone probe ≤ 277.0 ms, no other process above one core), because the candidates differ less than the heat drift. 261 ms (the reviewer's first figure) was not reachable by the probe; 277.0 ms = the idle plateau 275.6 ms + 0.5%.
- `--suffix=-r2` form (argparse reads `-r2` as a flag otherwise).
- Earlier settings unchanged: back-pressure ring of 2 rollouts, rollout 8,192, minibatch 512, fp16 eager inference, batches 256-512, about 256 games in flight, synthetic advantages, grad clip 0.5, 30 s warm-up, memory from the summed `footprint`.
- After attempt 2's first run: c8-tcp-a2's figures recomputed from its logs with `inv10_combined.py report` (no re-run).

End of Phase 0

Every small decision in this section, and every workflow reading Phase 0 used, is also recorded in decisions.md under "Made during build" (2026-12-14).

- 0.12, 0.13, 0.14 recorded as rule results; 0.13 as the user decided.
- **Pool forms:** a forme folds into its base only if it has the same base stats and types; a Mega folds into the forme it evolves from. Indeedee-F and Basculegion-F (gender formes with different stats) are separate entries, following C13's wording; folding them instead would bring in Snorlax and Inteleon. Flagged for the user.
- Pool ranked at cutoff 1500, Sep-Nov blended by battles (B3); A3 counted on 2026-11 Raw, summed over folded members.
- Frozen decisions per game = 25.67 (0.6, Reg M-D, 428,632 games).
- 0.11's "update" = one PPO update on 0.10's 8,192-decision rollout.
- F frozen as exactly 978: 1.5 × L₀ = 977.92 rounded up to the next whole number, so the floor is never below 1.5 × L₀ (one value for checks 3.7 and 4.16).
- 0.1 first reported as inconclusive because the independent review of attempt 2's harness change had not been done; the review was done on 2026-12-14 (harness fix, so 0.1 is PASS).
- The pool's move, item and ability counts (456 / 158 / 150 listed; 389 / 122 / 136 at ≥ 1%) were counted while assembling the report from the stored cutoff-1500 chaos files of all three months, over the 151 members of the 100 pool entries; no measurement was re-run.
- `verify phase-0` written as `tools/phase0/verify_phase0.py`; its data checks read `runs/phase-0/` and report "skipped (data deleted)" after cleanup.

## Downloads

- `pokemon-showdown` at the pinned commit and `@smogon/calc` 0.12.0, via pnpm into the project (`node_modules`, `.pnpm-store`, `.cache/pnpm`). Kept: Phase 1 needs both (the calculator only as a guide and for the Phase 1 max-damage bot; removed at the end of Phase 3).
- torch 2.15.0 and numpy via uv into `.venv` (cache `.cache/uv`). Kept.
- **Kept after cleanup, because Phase 1 needs it** (all inside the project and git-ignored): `node_modules/` (377 MB: the pinned Showdown install, built, and `@smogon/calc` 0.12.0), `.pnpm-store/` (133 MB) and `.cache/pnpm/` (16 MB) (pnpm's project-local package store and cache), `.venv/` (652 MB: the project Python environment with PyTorch), `.cache/uv/` (653 MB: uv's project-local download cache). The files that say what to install, `package.json`, `pnpm-lock.yaml`, `pnpm-workspace.yaml`, `.npmrc`, `pyproject.toml` and `uv.lock`, are committed, so all of it can be rebuilt with `pnpm install` and `uv sync`.
- **Deleted at cleanup:** everything else downloaded or generated in Phase 0, all of it under `runs/phase-0/` (see "Still open", item 2).
- Smogon usage stats: 280 files, 323 MB, in `runs/phase-0/usage/`. **Deleted** with `runs/phase-0/` at cleanup; Phase 1 downloads them again and checks them against the checksums in the appendix below.
- **Deviation (needs the user's attention, from setup):** the very first `pnpm add`, before the project store setting took effect, wrote about 200 MB of package files into pnpm's global store (`~/Library/pnpm/store/v11`) and 195 metadata files into `~/Library/Caches/pnpm/v12/`. The metadata files and the project's registration were removed; the shared `files/` and `index.db` were left alone because another project uses that store. The user can reclaim the space with `pnpm store prune --store-dir ~/Library/pnpm/store/v11`. pnpm also updates `~/.local/state/pnpm/pnpm-state.json` on every run (cannot be set per project in pnpm 12). Re-installs after the fix wrote nothing global.

## Commands to reproduce

From the project root, on mains power, nothing else running:

```sh
cd /Users/akhilvarma/Developer/vespasian
export UV_CACHE_DIR=$PWD/.cache/uv UV_PYTHON_INSTALL_DIR=$PWD/.cache/uv-python
# setup
pnpm install
uv venv --python /opt/homebrew/bin/python3.15 .venv && uv sync
node tools/phase0/smoke_showdown.js runs/phase-0/results
.venv/bin/python tools/phase0/record_env.py runs/phase-0/env.json
# 0.1 formats and 1,000 games per doubles format (attempt 2 = final)
.venv/bin/python tools/phase0/inv01_run.py --games 1000 --player trueLegal --out runs/phase-0/inv01/attempt2-trueLegal
# 0.1 independent review (2026-12-14): replays attempt 1 (requestOnly) and attempt 2 (trueLegal) with the same seeds,
# logging the battle's true state at every refusal and every change the trueLegal player made (writes runs/phase-1/review-0.1/)
.venv/bin/python -I tools/phase0/inv01_review.py
# 0.2 usage data, legal pool, tables; then the C13 pool list and A3
.venv/bin/python -I tools/phase0/fetch_usage_stats.py 2026-09 2026-10 2026-11
node tools/phase0/legal_pool.js runs/phase-0/results/0.2-legal-pool.json
.venv/bin/python -I tools/phase0/analyze_usage.py
.venv/bin/python -c "import re,json,glob;n=set();[n.add(m[2]) for f in glob.glob('runs/phase-0/usage/2026-*/usage/gen9championsvgc2026regmc-*.txt') for l in open(f) for m in [re.match(r'\|\s*(\d+)\s*\|\s*(.+?)\s*\|\s*([\d.]+)%',l)] if m];json.dump(sorted(n),open('runs/phase-0/names.json','w'))"
node tools/phase0/c13_species.js runs/phase-0/names.json runs/phase-0/species.json
.venv/bin/python -I tools/phase0/c13_pool.py runs/phase-0/species.json
# 0.3 mechanic
node tools/phase0/mechanic_games.js runs/phase-0/mechanic 1000 gen9championsvgc2026regmd gen9championsvgc2026regmc
node tools/phase0/mechanic_rules.js runs/phase-0/results runs/phase-0/mechanic gen9championsvgc2026regmd gen9championsvgc2026regmc
node tools/phase0/mechanic_probe.js runs/phase-0/results/0.3-probe.json
# 0.4 open team sheets (and the filter-feasibility supplement)
node tools/phase0/ots_capture.js runs/phase-0/logs/ots/ots-games.jsonl 20 gen9championsvgc2026regmd,gen9championsvgc2026regmc cmd,force,none,cmdraw
.venv/bin/python -I tools/phase0/ots_compare.py runs/phase-0/logs/ots/ots-games.jsonl runs/phase-0/results/0.4-ots-compare.json
.venv/bin/python -I tools/phase0/ots_filter_feasibility.py runs/phase-0/logs/ots/ots-games.jsonl runs/phase-0/results/0.4-filter-feasibility.json
# 0.5 speed grid (Reg M-C team pool; resumable; re-runs failing cells after 5-minute cool-downs), then tables
node tools/phase0/inv05_teams.js gen9championsvgc2026regmc 500 sodium,05050505050505050505050505050505 runs/phase-0/inv05/teams-gen9championsvgc2026regmc.json
.venv/bin/python -I tools/phase0/inv05_speed.py run
.venv/bin/python -I tools/phase0/inv05_speed.py report
# 0.6 sustained speed and heat
node tools/phase0/inv05_teams.js gen9championsvgc2026regmd 500 sodium,05050505050505050505050505050505 runs/phase-0/inv06/teams-gen9championsvgc2026regmd.json
.venv/bin/python -I tools/phase0/inv06_sustained.py probe
.venv/bin/python -I tools/phase0/inv06_sustained.py run --pre-idle 600 --cooldown 600 --minutes 30
.venv/bin/python -I tools/phase0/inv06_sustained.py report
# 0.7 bridge
.venv/bin/python tools/phase0/inv07_bridge.py selftest
.venv/bin/python tools/phase0/inv07_bridge.py run --cooldown 300
.venv/bin/python tools/phase0/inv07_bridge.py run --only synthrev
.venv/bin/python tools/phase0/inv07_bridge.py report
# 0.8 fact code paths
node tools/phase0/inv05_teams.js gen9championsvgc2026regmd 400 'sodium,08080808080808080808080808080808' runs/phase-0/inv08/teams-regmd.json
node tools/phase0/inv08_teams.js runs/phase-0/inv08/teams-regmd.json 'sodium,08080808080808080808080808080809' runs/phase-0/inv08/teams-regmd-varied.json
node tools/phase0/inv08_facts.js '{"formatid":"gen9championsvgc2026regmd","teamsFile":"runs/phase-0/inv08/teams-regmd-varied.json","nGames":500,"seed":"sodium,08080808000000000000000000000001","outFile":"runs/phase-0/inv08/main.jsonl","timingStatesFile":"runs/phase-0/inv08/timing-states.json","maxTimingStates":400}' > runs/phase-0/inv08/main-summary.json
node tools/phase0/inv08_classify.js runs/phase-0/inv08/main.jsonl runs/phase-0/inv08/classified.json
node tools/phase0/inv08_timing.js runs/phase-0/inv08/timing-states.json 3 runs/phase-0/inv08/timing.json
.venv/bin/python -I tools/phase0/inv08_report.py runs/phase-0/inv08/classified.json summary
# 0.10 combined load (needs 0.6's team file)
.venv/bin/python tools/phase0/inv10_combined.py schedule --cooldown 1200 --gate-ms 277 --gate-poll 120 --gate-max 3600 --suffix=-r2
.venv/bin/python tools/phase0/inv10_combined.py schedule --cooldown 1200 --gate-ms 277 --gate-poll 120 --gate-max 3600 --suffix=-a2
.venv/bin/python tools/phase0/inv10_combined.py report
# verify phase-0 (0.12, 0.13, 0.14, A3 and the report)
.venv/bin/python -I tools/phase0/verify_phase0.py
```

Seeds are fixed in every script (master seeds `sodium,…` as listed in each command or derived from the format id / run tag), so the games are reproducible; the speed figures depend on the machine's temperature and will differ run to run.

## Independent review of 0.1 (2026-12-14)

The plan's Failure rule says a separate agent that did not write the code or the test must classify a failing check before a retry can count. This review was done by such an agent, after Phase 0 had finished. It read the 0.1 harness (`tools/phase0/inv01_champions_doubles.js`, `inv01_run.py`; both were first committed in the Phase 0 completion commit, so git has no earlier version to compare, but the file still holds both player modes side by side), the plan's 0.1 row, the Failure rule, decision C1, and Showdown's own code for how a choice request is built and how a choice is refused (`sim/pokemon.ts` `getMoveRequestData` / `getMoves`, `sim/side.ts` `emitChoiceError`, pinned commit `24c80ee`).

**Verdict: (a) harness fix. The test was invalid as first written and was fixed to check what the plan intends, at the same threshold. 0.1 is PASS (attempt 2). Attempt 1 is not a real failure and does not count as an attempt.**

**What the check is for.** 0.1 asks "Does the pinned Showdown run a Champions doubles format here?" Its trust check, "0 rejected choices", is there to catch the engine refusing a move it should allow, or a broken format. It is a check on the engine, not on the test player.

**Why attempt 1 failed.** Showdown deliberately hides two facts from the *last* Pokémon a side moves in a turn (its right-hand slot, or the only one left): that it is trapped by an ability the player hasn't seen yet (Shadow Tag, Arena Trap or Magnet Pull), and that one of its moves is blocked by the opponent's Imprison. This stops a player from learning hidden things for free. If the player then picks that switch or that move, Showdown answers `[Unavailable choice]` ("you can't do that; here is the corrected list, choose again"), and the game goes on. That is Showdown working as designed. Attempt 1's test player saw only the request, so now and then it ran into one of these hidden facts. The refusals were caused by what the test player wasn't told, not by anything wrong in the engine. So the test as first written could fail on a healthy engine. That makes it an invalid test (the Failure rule's class 2, "a harness bug").

**Before and after (as the Failure rule asks).**

| | Attempt 1 (before) | Attempt 2 (after) |
|---|---|---|
| Test player | Showdown's random player; sees only the choice request | the same, plus: before choosing, it marks a switch or move as unavailable when the battle itself says so (a hidden trap, a hidden Imprison block) |
| Threshold | 0 rejected choices | 0 rejected choices (unchanged) |
| What counts as "rejected" | every `[Unavailable choice]` and every `[Invalid choice]` | the same (the counting code is untouched; the self-test still catches a deliberate bad choice) |
| Games, formats, seeds, watchdog | 12 doubles formats × 1,000, seed from the format id, 60 s | the same |
| Result | 31 `[Unavailable choice]` in 26 of 12,000 games, 0 `[Invalid choice]` | 0 rejected of either kind; 12,000 / 12,000 finished, 0 crashes, 0 hangs |

**Why it is not a narrowing.** A narrowing would make the test easier to pass by testing less, or by no longer seeing failures it should see. Here:
- The threshold and the counting are unchanged. Any `[Invalid choice]`, and any `[Unavailable choice]` that still happened, would still fail the check.
- The change could only hide a refusal if the test player was told something the request didn't show. The worry would be a bug where the engine wrongly leaves a *non-hidden* fact out of the request, which the change would then hide. **The reviewer checked this by replaying both attempts with the original seeds**, logging the battle's true state each time (`tools/phase0/inv01_review.py`; the logging only writes, it changes no choice):
  - Attempt 1 replayed exactly: **31 refusals in 26 of 12,000 games, all `[Unavailable choice]`, 0 `[Invalid choice]`**. All 21 trapping refusals were a hidden trap (Showdown's value `'hidden'`) on the side's last Pokémon; all 10 move refusals were a move hidden-blocked by Imprison on the side's last Pokémon. None had any other cause.
  - Attempt 2 replayed exactly: **0 rejected**. The test player changed the request 1,250 times. **Only 203 of these could change a choice**: 141 hidden traps (value `'hidden'`, side's last Pokémon, a switch otherwise possible) and 62 moves hidden-blocked by Imprison (value `'hidden'`, side's last Pokémon). Each is exactly the hiding Showdown does on purpose. The other 1,047 were in turns where no Pokémon was left to switch in, so the switch wasn't on offer anyway and nothing changed. **There was not one case of the engine leaving out a fact it should have shown**, so the change hid no engine fault.
- What attempt 2 no longer exercises is Showdown's "refuse, correct the list, choose again" path. That path is not what 0.1 checks (it is part of how the engine hides information on purpose), and Phase 1 tests it directly: check 1.2(c) has named scenarios for "trapped by an unrevealed effect (switch offered, refused, chosen again)" and "move blocked by an unrevealed effect", and checks 1.1 and 1.2a count these refusals.
- The attempt 2 player reads the true battle state, which the real player may not do (C1, "player view only"). C1 governs the action list Vespasian's player is given (Phase 1 on), not this throwaway Phase 0 test player, which isn't part of the product.

**C1 and attempt 1.** C1 (decided during Phase 0, after 0.1 had run) says an `[Unavailable choice]` refusal is new information: counted, never an error. Judged by C1, attempt 1 showed no engine error either: all 31 refusals were `[Unavailable choice]` and 0 were `[Invalid choice]`. **The verdict does not rest on that**, though. When C1 reworded "0 rejected choices" to "0 invalid choices; unavailable refusals handled and counted", it named checks 1.1, 1.2a and 8.3 only, not 0.1 (implementation-plan.md, "Checks reworded because of a decision"). Re-scoring attempt 1 as a PASS by reading 0.1 the C1 way would change 0.1's wording, which no decision did. So attempt 1 stays on record as FAIL under 0.1's wording, classified as an invalid test (not a real failure), and 0.1's PASS comes from attempt 2 under the wording as written.

**Effect.** 0.1 moves from inconclusive to PASS. GO, the frozen numbers and every rule result are unchanged (none depended on 0.1). The review replay used 24,000 random games (about 4 minutes on mains power: `pmset -g batt` read "AC Power, 80%, AC attached" at the start and after each mode; `pmset -g therm` recorded no thermal or performance warning). It is not a timing measurement. Its data was written to `runs/phase-1/review-0.1/` and deleted once these numbers were copied here.

## Still open

1. **0.1's independent review: done (2026-12-14).** Classified as a harness fix; 0.1 is PASS (section "Independent review of 0.1" above).
2. **Cleanup and the exit check (done 2026-12-14).** The standing rule "Cleanup" makes "`runs/phase-0/` is gone and `git status` is clean" part of every phase's exit check.
   - **`runs/phase-0/` is gone.** Before deleting it, the reports were checked against it: all 280 stats checksums in the appendix below match `0.2-checksums.txt` exactly, all 100 pool entries of `0.2-c13-pool.json` appear in the decision report, and `verify phase-0` passed every data check (0.12, 0.13, 0.14, A3) and the report check. Then the whole folder (about 1.2 GB) was deleted: the 280 stats files (`usage/`, 309 MB on disk), game logs (`inv01`, `inv01-attempt1-requestOnly-firstcode`, `mechanic`, `logs`), speed and timing logs (`inv05`, `inv06`, `inv07`, `inv08`, `inv10`, including 0.10's `run.log`, `schedule-*.stdout` and the `c8-tcp-a2` run folder), synthetic checkpoints and the `results/` working files. Python's generated `tools/phase0/__pycache__/` was deleted too. After cleanup, `verify phase-0` reports its data checks as "skipped (data deleted)" and its report check as PASS (re-run 2026-12-14). The empty `runs/` folder stays; it is git-ignored and every later phase writes into it.
   - **Measurement processes:** none were running at cleanup (checked for node and python processes from `tools/phase0` or `runs/phase-0`).
   - **`git status`** shows only `?? bench/`: an untracked folder (the framework benchmark behind B6; its settings and figures are kept in architecture.md, "Model and framework settings"). The plan says not to run or modify `bench/`, and Phase 0 did not touch it; it is dealt with separately from Phase 0 and is not committed here. Once it is gone, `git status` is clean.

## Appendix: Stats file checksums

All 280 Smogon stats files downloaded in 0.2 (2026-09, 2026-10, 2026-11; every Champions format with stats; usage tables at all four rating cutoffs plus the chaos, moveset, leads and metagame files). Copied from `runs/phase-0/results/0.2-checksums.txt` before cleanup. Phase 1 (check 1.9) downloads the pinned files again and checks each against this list. Columns: sha256, size in bytes, and the path under `https://www.smogon.com/stats/` it was downloaded from. The files Phase 1 uses are the `gen9championsvgc2026regmc` ones (usage tables and chaos files at cutoff 1500, all three months); the rest are listed so the whole download can be checked.

```
4baf841df3c19410c675e443ff3ac1f4badf29e7d3061257a25c353491dd5a48      24608  2026-09/gen9championsbssregmb-0.txt
406f3282a98f1978119a126655b38bc20b398f40ade5f4255044bea3b8b77cf7      24608  2026-09/gen9championsbssregmb-1500.txt
864501c374fec5fcd3f1872816cef6fc64b6678c804e04ad95385216f3832240      24608  2026-09/gen9championsbssregmb-1630.txt
37905b6d9eb8d7e0252d3766f555cc9ae611aea02d26f0bf880afb9499208f01      24608  2026-09/gen9championsbssregmb-1760.txt
871217d6b1903b84e84a26ec609906dcf35f1dd773a2bb25a2f1263a25e526b8      27648  2026-09/gen9championsbssregmc-0.txt
cf434760c4b7f2245bf6f0654158ca75788ea60641128780e7247e754294fcea      27648  2026-09/gen9championsbssregmc-1500.txt
8e6ec1fc7f42ca69d8e7879275a5c7296d964fc0a1de98a15f5f3f1bbb976315      27648  2026-09/gen9championsbssregmc-1630.txt
69b81c23735911b25c519deebe69e4dd2ac504909c4b41aa309a15d2ca0f62cf      27648  2026-09/gen9championsbssregmc-1760.txt
4c8b148b63677b36fdbeb19e4f49dfdc5d4b79a87c566498a5ff87b5f68281e7      27089  2026-09/gen9championsou-0.txt
f2b4948cd2261ceccb95565be6f14e8253ae8283b78ffc1035e32ea1f9d4b90d      27089  2026-09/gen9championsou-1500.txt
929dfe6adc7830aed993287a376c5c42313d18b4f67a413e60128233b1c3438a      27089  2026-09/gen9championsou-1630.txt
4126e96fbfe6bab958cc6b85f0747e37d5968843453f1ec15c6c40c4385a8421      27089  2026-09/gen9championsou-1760.txt
7aed4734dcc13cebc79be413e952a7451655ed7cb9a8d61fd265e6b24e124378      19565  2026-09/gen9championsuu-0.txt
a70e172d18e3443447b052e1e7096a08743631979cdb990dd1ef478ac7eb1262      19565  2026-09/gen9championsuu-1500.txt
175a006822b3fe9fc16b057b14a264a13e60e3fe18a3b181403d4c968f7c12ba      19565  2026-09/gen9championsuu-1630.txt
e41a526a06783f236385c2651a8941656490729c4374e2eea397517461faa644      19565  2026-09/gen9championsuu-1760.txt
fa36d2a2a03f3168a14b87855587cf7da71bc3730b09258f4f4ca78e19925a8f      25169  2026-09/gen9championsvgc2026regmb-0.txt
e07e72c2b674a5e2863c5d8fe710443cd116f730861995021feaeabbe57f248a      25169  2026-09/gen9championsvgc2026regmb-1500.txt
409b10cb136925e18422c29aaefc222643b89e2f98e334ad79f9c70363ff5c6b      25169  2026-09/gen9championsvgc2026regmb-1630.txt
2b4154a92f19c301ea285132c08c87baa36c1f9b4e2edb3918833be5fd2928e4      25169  2026-09/gen9championsvgc2026regmb-1760.txt
45d8614cf6db224b4f7f307065c8ed789266de9d137394671d3fbcaa831b656e      24928  2026-09/gen9championsvgc2026regmbbo3-0.txt
f2825b0ac3c35c975b507063e21ad5cffea473d9d22673bea1b0df0e201ab9c2      24928  2026-09/gen9championsvgc2026regmbbo3-1500.txt
2f645fa046bfd2a0689c1eefb332920e3cc230963fa8dc268d90ee7f04aa7c47      24928  2026-09/gen9championsvgc2026regmbbo3-1630.txt
f75f0fe3fcc13b51e458a53ad180c1c41b77b44f9d166f8199e7396b1cc3ab8e      24928  2026-09/gen9championsvgc2026regmbbo3-1760.txt
bff8dc607642ed2c0cc3e617e6cac85e0ce04df5f57ad397baf23681d5db3eec      27652  2026-09/gen9championsvgc2026regmc-0.txt
37451eb50f420712e2b14ac63a0464e545c9f359dd3b70047cea3c4280a0b7a2      27652  2026-09/gen9championsvgc2026regmc-1500.txt
8a99f0b30b91b2989093ddab5a125c7df61dc28cc366cd4133646f56c2f73d85      27652  2026-09/gen9championsvgc2026regmc-1630.txt
3bf319b93f9b46fc6efaed7a7f324fc1a8c53fdbac299c3fea0943dbc30704fa      27652  2026-09/gen9championsvgc2026regmc-1760.txt
56a00f5c417166bd35fc7ba2b2c86f344e99aa4466787f0089d64f40f507db98      27649  2026-09/gen9championsvgc2026regmcbo3-0.txt
e3ad0c0d67d838723dee0124a00f4243a1e7e953c5304e78f5d69c8c561e415d      27649  2026-09/gen9championsvgc2026regmcbo3-1500.txt
7ee6fb906217eb5f9c35e87b63143ff54bf80c7bebe1c191e40caf6893cc8fc2      27649  2026-09/gen9championsvgc2026regmcbo3-1630.txt
4f0d83ddc905dce80c420c9f71b5c87875fb770e2b6bf4850ed5b45121dddc78      27649  2026-09/gen9championsvgc2026regmcbo3-1760.txt
387851094df163fd4f0665ec07338efa7d8595501ebd00bfddce983d04692c44     907586  2026-09/chaos/gen9championsbssregmb-0.json
c45eb4c3d47f25d9c527cef6ec82e1856299f15e7314c5d9eecc701f2b12c251     671697  2026-09/moveset/gen9championsbssregmb-0.txt
6cbfd02a135635b1945a7e9fc82d06ab9d4412e824b53e60cd09c376e86e4117      17163  2026-09/leads/gen9championsbssregmb-0.txt
264999b9477857cf9471b45cabcfa9d54d8e95686bb2136a7bff7d2ebdc5474a       1525  2026-09/metagame/gen9championsbssregmb-0.txt
56951c82d3eb100055adc086526fefd8269c6e252f49c9cb9d43f978f2b7f434    1575224  2026-09/chaos/gen9championsbssregmb-1500.json
78f5becf4080fb207c16ba64dd857808f83fee19a2dc7dd3876d9a7dbd555419     636551  2026-09/moveset/gen9championsbssregmb-1500.txt
0ef3fa8907ab26fd1ee6c22a44e8b9c6e1a30b46354d47a05feaa135cb04dc44      17163  2026-09/leads/gen9championsbssregmb-1500.txt
97228b9a522dde555749876d8d8315720546a9b9d08ae508fa5c2cebe1499fbc       1516  2026-09/metagame/gen9championsbssregmb-1500.txt
c3bcd5e941cc48ef3939a3cb7376cb81037ea7ecd4a519564525546fdd5e0251    1278509  2026-09/chaos/gen9championsbssregmb-1630.json
349172367597fb7f84970b19a557ccb5df8b9d16b1df2d8ffa3c9db3515578e4     466071  2026-09/moveset/gen9championsbssregmb-1630.txt
2f717e4dbaa8b0e6eba6dee6773bc648873365beacc9b5eb7ca2decca711b15c      17163  2026-09/leads/gen9championsbssregmb-1630.txt
ff83c125087f50a16c5efe0978da85eb5d91571ec351f686d2e3a44236570b9a       1489  2026-09/metagame/gen9championsbssregmb-1630.txt
6243c3513e785f6742726d6fd9eec7e91ba50e52cd41fc23632cd325cede5489    1192971  2026-09/chaos/gen9championsbssregmb-1760.json
ae9564415488d3a8700c0cca810e090e447166ce5365a4db4746804d404daf6f     374831  2026-09/moveset/gen9championsbssregmb-1760.txt
0d62be682e2965cf1111a430e4e4e7f85f8571b42bbdc9865b5ad9fb0f86e30c      17163  2026-09/leads/gen9championsbssregmb-1760.txt
9e72e843fbfbef6fa5d7f109444feab88f486cfbf6a31a77953c4121633e7310       1527  2026-09/metagame/gen9championsbssregmb-1760.txt
f3ecf718bb430e595f4c568f5927455c4784d95b25918ca796d08ac19e8bcc7f    5117822  2026-09/chaos/gen9championsvgc2026regmb-0.json
805d795e1a12abbe018f63f646bbe18fc82d6a6d961c029f1521cccf066bc19f     822093  2026-09/moveset/gen9championsvgc2026regmb-0.txt
5fd3683b480a57a0951e4245b6168880ab3b1efb0dd14c488af7b5c099109c32      19055  2026-09/leads/gen9championsvgc2026regmb-0.txt
d8a03349f5af6bae3295898e5cf43b49dd01d43d5406f2222e893f83f0e3cd97       1558  2026-09/metagame/gen9championsvgc2026regmb-0.txt
02844568f7b61d4ef2882549ce3f2b721fba1527702ddb3fb7258a49ecda8a11    7508720  2026-09/chaos/gen9championsvgc2026regmb-1500.json
1d2d412e7ded5992a805b073067b7448d5f476bead97bec043e5156c2354a3f0     720299  2026-09/moveset/gen9championsvgc2026regmb-1500.txt
ff1c8b6be8fbd2126b2e191302bda1a8e808bdf94576bb6a3e5a2d210062d966      19055  2026-09/leads/gen9championsvgc2026regmb-1500.txt
044689c97dacad1dd7e56e5db1039c07cdf2cf0d33020bf4e9a8a28dfe1afbe4       1546  2026-09/metagame/gen9championsvgc2026regmb-1500.txt
31d38d3a59808df85e48599a76714c7a111f48151936b5d6e159b27086e9c87a    6728052  2026-09/chaos/gen9championsvgc2026regmb-1630.json
6ac5c9a6dc80e11c88e44d3df20f8d88363b117c3cdbe35329b67a9bd2b7418d     589444  2026-09/moveset/gen9championsvgc2026regmb-1630.txt
3206b131e3bb42918af1121c593d9f51e6781712ca7bdacadd3f162c7103bb61      19055  2026-09/leads/gen9championsvgc2026regmb-1630.txt
bcb9ce246eaba8fd52592d4ce8659cff17b30ccc922520b6758d1a84c7e20dc6       1538  2026-09/metagame/gen9championsvgc2026regmb-1630.txt
0e7e185fbaadcbef1c5649d330a7a628152b404b4c9ec0e91e71c9fd6f958b5b    6232210  2026-09/chaos/gen9championsvgc2026regmb-1760.json
0c772808148d638418e98c2a6e239a67893cf1af4dc98de28044c7e116aff0b0     532512  2026-09/moveset/gen9championsvgc2026regmb-1760.txt
24b4cb26c9f74d9ee08002493a851fd4dae259b587a1b53a309bf78dbdb8d9dd      19055  2026-09/leads/gen9championsvgc2026regmb-1760.txt
30b0c760844db2f648d52bcb99f63dda3d27c3c6dba1e200ebb3a3236e4ade7f       1520  2026-09/metagame/gen9championsvgc2026regmb-1760.txt
97117d72b976759e77b1e61c91da0492ce71b892175eed27fb83762f139b1696    1811549  2026-09/chaos/gen9championsvgc2026regmbbo3-0.json
57ec969d5bca2ee8578dc36af3bd67c8594c1e566ab7d632421313902622ee32     711160  2026-09/moveset/gen9championsvgc2026regmbbo3-0.txt
4c083deb0fab9c8360c2b59dc8bb37ccd80d29e00fe48b67c4d0b1865c473aca      18505  2026-09/leads/gen9championsvgc2026regmbbo3-0.txt
0fa72cb69bde5bcdd8ad14cff74d7faaf7cdb787e640a7841a99b2f4553c02c1       1481  2026-09/metagame/gen9championsvgc2026regmbbo3-0.txt
a408cebd7775823d0b9248289ab4f0dea04369f838d63ec24a132fe2d861c116    3022434  2026-09/chaos/gen9championsvgc2026regmbbo3-1500.json
5ff4f2ac1b280043a9189d6969b0efaa2b4d710c7bdc069ff4de3cf7ecb803c4     625294  2026-09/moveset/gen9championsvgc2026regmbbo3-1500.txt
18d9786044056bf48bc8120f3b82a9db55254a53d4ef54eb3877b577875c83de      18505  2026-09/leads/gen9championsvgc2026regmbbo3-1500.txt
33409e690d8e87dd23c19d05d1f46b9f043c98493b5c34c691e13ed7e8995075       1466  2026-09/metagame/gen9championsvgc2026regmbbo3-1500.txt
57a7497c49cf152a8d06b1b25e15cb767e564f4e1ea105b5fd5a95ce230a84f6    2521479  2026-09/chaos/gen9championsvgc2026regmbbo3-1630.json
d0cd49dd876e1fbc3830f6e5cc0c7ff0518f9b80a5089b3dd489d68ea5d450a5     433612  2026-09/moveset/gen9championsvgc2026regmbbo3-1630.txt
7ece5174484b199132ce25e0197f73a9449ffa2d081bb2bec47d866ef59bc1b2      18505  2026-09/leads/gen9championsvgc2026regmbbo3-1630.txt
097f195ed06221a24bf0ccdb82d21f1f3f9b799cf18ae79a2d7b39a1dd4efa5a       1451  2026-09/metagame/gen9championsvgc2026regmbbo3-1630.txt
3e1eefb5951e6cfcf3d3fe5ed049cc9ea6a594ef1487c459bad509855c21693e    2253385  2026-09/chaos/gen9championsvgc2026regmbbo3-1760.json
77075c11a078327b08f01bb2690402de8ce9a93e9f630c5a5b877f78fa7da982     331487  2026-09/moveset/gen9championsvgc2026regmbbo3-1760.txt
7664e9ffa5874dae853e6d5dcba8cd316e502b0b91348d6fb8923dc3a408032f      18505  2026-09/leads/gen9championsvgc2026regmbbo3-1760.txt
4973026bd0f136d5443d8553bf6b9dc4f427798f850aac1900c40165345be8ef       1436  2026-09/metagame/gen9championsvgc2026regmbbo3-1760.txt
0486ba6cc0d4b220ea959aa981260ab6feab4f4a8b8297886580968cf10cd5f3   12624784  2026-09/chaos/gen9championsvgc2026regmc-0.json
41312ac13ad3e27d5239422cd62900a5e33214fac692ed1752aacc49e5fd2027     953789  2026-09/moveset/gen9championsvgc2026regmc-0.txt
d29f7326d3b9f87bc3fde1e6880ef6d05017536c8c7c5c5ea77a4f2421f217fe      20947  2026-09/leads/gen9championsvgc2026regmc-0.txt
d83106c674b8a2848fc0c44ee9717a415bec5ca18f78189549dfe1d5626c0963       1561  2026-09/metagame/gen9championsvgc2026regmc-0.txt
cce52663ff63878ebb0fb696ef2b1e6218ff563438c79323fb0a8d12736d8cec   18706568  2026-09/chaos/gen9championsvgc2026regmc-1500.json
88df776eda2bd08a242d2ec108a6d6c51725cea7247530be6a95e735c86983c1     825719  2026-09/moveset/gen9championsvgc2026regmc-1500.txt
26f4f6b38a8ef4b6841aaf75e981671ac3653d1bac4ba9e7acb4fb73feb02fa6      20947  2026-09/leads/gen9championsvgc2026regmc-1500.txt
9ed20c09e0d9f42e4ff89daa5d3459d6fe2ea777c71464e8bba9d52cdf430705       1553  2026-09/metagame/gen9championsvgc2026regmc-1500.txt
9c1daf8f3258b124db4b06f94fcee49e6e2308c0db9f2520896139c45791e73b   16728978  2026-09/chaos/gen9championsvgc2026regmc-1630.json
b652c466862d13cd8076e4f41e491bd761ca48393db8c974955cb4dd384627f2     699900  2026-09/moveset/gen9championsvgc2026regmc-1630.txt
0bb4227251d6b1b02941242a8afa1dd22e30b7174079a4d486cd541011ae9350      20947  2026-09/leads/gen9championsvgc2026regmc-1630.txt
2c325444981e5ac685ef6e25e5565257be191e722b25cca55c664fa068d811c1       1538  2026-09/metagame/gen9championsvgc2026regmc-1630.txt
923a9744a1210a9957313ee505e0735e5f0437746bd4e6e030f8b6f9113ed000   16170037  2026-09/chaos/gen9championsvgc2026regmc-1760.json
07da5c81457abed14abac8ae6c8cf097f3500b2aa3844b733ad4b71c8ba84ad8     636142  2026-09/moveset/gen9championsvgc2026regmc-1760.txt
9e5353f586d066f44522300f5bcb51d3503b4bb36a137b52f961b80f6c2eacfe      20947  2026-09/leads/gen9championsvgc2026regmc-1760.txt
26ffe49d61fd9df0b423be1f34d89d303198bf66b797362beb8c6a98ef241b60       1540  2026-09/metagame/gen9championsvgc2026regmc-1760.txt
6483d6ca2c1769ea89a8726ce5f3810cbe484cad98a2ac9abc31c26e5def36c5    4387956  2026-09/chaos/gen9championsvgc2026regmcbo3-0.json
70e9d02ceda9d8f451f799708784b32aa6b5bbd6e94bccd2b1c092a8d2fd323d     768204  2026-09/moveset/gen9championsvgc2026regmcbo3-0.txt
8266b6109427761d5cd825cd1b36d341b3d5a436ebab664c8cac6aaf2ca8f934      20517  2026-09/leads/gen9championsvgc2026regmcbo3-0.txt
84bf83311e4ba510ca4a04705749e43aa512f3d37dcd9d7747bec892f9fb57a6       1511  2026-09/metagame/gen9championsvgc2026regmcbo3-0.txt
58b6c584452f1f48abb92d407e14851d157f719248cb6bfd752bab0d542be0ad    6896331  2026-09/chaos/gen9championsvgc2026regmcbo3-1500.json
04d60c0895de3e62e30e87bee52453dff7c89886af94c396a836e4d2f702a846     608749  2026-09/moveset/gen9championsvgc2026regmcbo3-1500.txt
909e33ade422ea9162969694541f639a1f92ec3f7c6c52748647c275951064bf      20517  2026-09/leads/gen9championsvgc2026regmcbo3-1500.txt
f8b0384034c5d83cdfbe74e407c32a0eb44c3e4b0fcc4c41ea2faeb4ffe1f7f5       1501  2026-09/metagame/gen9championsvgc2026regmcbo3-1500.txt
aacadb753fecca51bd175c49dff9ec96dec020c18aaa3904d956a5323cd51a84    5852668  2026-09/chaos/gen9championsvgc2026regmcbo3-1630.json
a9b6a1dafe655ac3be81c9bf30b4a401d454736aadea635c11b0f7692c24a3fc     440523  2026-09/moveset/gen9championsvgc2026regmcbo3-1630.txt
637cf07ed717203153a23ac4fa4f4eeb684574238f88216515dba5f34d04c536      20517  2026-09/leads/gen9championsvgc2026regmcbo3-1630.txt
772477ca6970223ee43559d8a0901376a7da264987d627f59364dc82c0ddacb7       1493  2026-09/metagame/gen9championsvgc2026regmcbo3-1630.txt
f944e2de85ee262f20caa75b6a7b500dc8cfe6347264c142c16c1b0829813ee7    5581458  2026-09/chaos/gen9championsvgc2026regmcbo3-1760.json
abe80efb48951057c4c51fadc3890e7a25b108b35d0e2efee9f2e9a1003fbd1e     377411  2026-09/moveset/gen9championsvgc2026regmcbo3-1760.txt
e47115d34ba718974177607c6fb365d41dc0e2567640fd53ada4a6523ec25eb6      20517  2026-09/leads/gen9championsvgc2026regmcbo3-1760.txt
b68baf53ab610a7582e75e747f508fa6a4385025c0bbe50b37441e533e2ef939       1495  2026-09/metagame/gen9championsvgc2026regmcbo3-1760.txt
20e1b88b31c352ff33ea8a1c1bef44529960b544c2de433bc0b78c230d08f8de      27568  2026-10/gen9championsbssregmc-0.txt
0c89eaa82f7dbca7136973f307b2c166edeb985ba803df9a13f47554030ecb4c      27568  2026-10/gen9championsbssregmc-1500.txt
c43dcf74a49c68198ef7a4847ed3cad73276992b6d991d7d9b548e66678822b2      27568  2026-10/gen9championsbssregmc-1630.txt
e246ddbb1f941ed50fb343ae02f4506142d5c354faccca0374c950a38fedca4e      27568  2026-10/gen9championsbssregmc-1760.txt
f93888e1ad47456d6a68300ac0a7fbf7528e36b21cb6039c9dff5c316b9cef57      11803  2026-10/gen9championsmegaevolutionbattle-0.txt
33cbc2e0e4a0a177d099309a4190203a7475bdda1431ca6001d755c4b138bb09      11803  2026-10/gen9championsmegaevolutionbattle-1500.txt
bd02336f44b12b0bf9ee399f7ae689cd12454e3c1c0f2adf554d3bdd0b79179e      11803  2026-10/gen9championsmegaevolutionbattle-1630.txt
707f8184fc01b15931bb0d2fe38b7e61b4166418711107a011d5be04ede7e685      11803  2026-10/gen9championsmegaevolutionbattle-1760.txt
fa80f3e4dc4b275d204390d51bc695585fee1ce0294b00e196d5c2b5fda30c0f      26689  2026-10/gen9championsou-0.txt
490e8faa3726b5dd237d4845ea790791643a1957c7512137b1de5fc51fe4174f      26689  2026-10/gen9championsou-1500.txt
f0306799f975ba4d6a7958921d2df009a800728286f2d5e20f0eabecf9871a28      26689  2026-10/gen9championsou-1630.txt
64c4c9d115612ff5a62ebb3dfbb5cc2920a1e99392ab7ca56739ffa6cfca7509      26689  2026-10/gen9championsou-1760.txt
f3d82856a1ba9752817d75b5c0e517ed639efc45a6263568e4a03ab8b690cc1c      20605  2026-10/gen9championsuu-0.txt
7f115ef40ed5c2f0939d41186bf667a8b2493178a5d522fd0597e644ded7c782      20605  2026-10/gen9championsuu-1500.txt
6e2ba52fe89391a4effd5d8a05b1a35bba60fa1712c4cae8bc5335e9062d8238      20605  2026-10/gen9championsuu-1630.txt
c325075c75c067fe2bab640ca212ee937f80f1f2fe12b0face423ec405005c98      20605  2026-10/gen9championsuu-1760.txt
d3819477fde52f06a22f0afbcbbf3548263466c1d1a7feafcaec4171bd8e499b      27651  2026-10/gen9championsvgc2026regmc-0.txt
0486a9f5d4ea4cea81074138607a97cf28c6e9f127c2fd85ceec767978e70829      27651  2026-10/gen9championsvgc2026regmc-1500.txt
a7a3e79e77ff9162514c28503a141a1c5c2cf65f41e7423f620d6369cac03b7b      27651  2026-10/gen9championsvgc2026regmc-1630.txt
d0fa2c8b4801c165948ec3d14846a231a5f2167b43f98bb1233c61664703d20e      27651  2026-10/gen9championsvgc2026regmc-1760.txt
50498efb54ec75259c3544870363e55820df151b54e3f62bea65e873aaeb01e9      27649  2026-10/gen9championsvgc2026regmcbo3-0.txt
8dd831f206b20a172373bba38eb21478cc3fcfc18b7a49bb764dc02dd3175640      27649  2026-10/gen9championsvgc2026regmcbo3-1500.txt
5424c07af27203f8bdace7206870866d39584ca8734a91973d2f5bf2f1b2b8ff      27649  2026-10/gen9championsvgc2026regmcbo3-1630.txt
9feb318eb0e50d2337d7851d86bd65a05b09fd22d95330897c3695568590601c      27649  2026-10/gen9championsvgc2026regmcbo3-1760.txt
6f6a12e014204adb15d9b407f5df3d6677009f3139464c10352f1c0e132eb4a5     180973  2026-10/chaos/gen9championsmegaevolutionbattle-0.json
a689c2bf6b790df2b6d439d64f6abea104e343a2ac57b8c7f9e2e47fbb10ba39     270642  2026-10/moveset/gen9championsmegaevolutionbattle-0.txt
8e5e7d3292d0f1c515a8e2fbdbc16077e5c12245d9e675c406fb80922470572f       7155  2026-10/leads/gen9championsmegaevolutionbattle-0.txt
a49ba30fe9b1936a9c8fdea4142664452130ac08523e03e01834186a999af062        928  2026-10/metagame/gen9championsmegaevolutionbattle-0.txt
59d1c625fe61c45936c077c65e469e8f6a12c1a5b5b2156a29031e821929558c     319786  2026-10/chaos/gen9championsmegaevolutionbattle-1500.json
6eafe2be0c81895e1b9568ce09acc8074e29844a730608f60b3c4eba3fc5764a     266901  2026-10/moveset/gen9championsmegaevolutionbattle-1500.txt
e6fd71d2d50ee27cbe38ede6ac149f35c7c1ee4fa2087c45dd251504053f326c       7155  2026-10/leads/gen9championsmegaevolutionbattle-1500.txt
fa64828403489e5e71da1e9e78d245631005208d757347f285725a2e8728a74a        935  2026-10/metagame/gen9championsmegaevolutionbattle-1500.txt
6ad64267f282855846c14ee7385e0ab4149673c20ea7d42d46edc418712c0905     231450  2026-10/chaos/gen9championsmegaevolutionbattle-1630.json
67af082290a8c1a1f6d26669ada07965e2f85942ca69dd77305d64e060450ba5     188856  2026-10/moveset/gen9championsmegaevolutionbattle-1630.txt
1ddda76e917bf80a7d12c207de27ed32cfd6d8df4c2451c54d276902b42fd8db       7155  2026-10/leads/gen9championsmegaevolutionbattle-1630.txt
1e471849f5d3318a77efe6cc3a1092c9a973d5a66f2de3ee572cf940b29a79a0        929  2026-10/metagame/gen9championsmegaevolutionbattle-1630.txt
f90111779634dbc351f2a7f66fa9fe83aa7526e205b19fdcb9c9dff6ee6e8639     228229  2026-10/chaos/gen9championsmegaevolutionbattle-1760.json
e275733dd1c7d6766a957fda2de54e9e8016a8ac626826584f1933b4e7d90f48     170237  2026-10/moveset/gen9championsmegaevolutionbattle-1760.txt
b5c3efa8eb2ba61cc7839c4237cf9027bf941ab3046b6bc06667346530ab2305       7155  2026-10/leads/gen9championsmegaevolutionbattle-1760.txt
07c25ceacf8fcf2bb8da838ef380a57aa7d8c30af44f68b6a6372848046691c7        875  2026-10/metagame/gen9championsmegaevolutionbattle-1760.txt
238590d8b34afb940a39d59d4d40b8d607481bb30e1628f7263336d8658121f9   12356944  2026-10/chaos/gen9championsvgc2026regmc-0.json
391aec1d2e3ab3b759256cc25f400d828cda59f6628ca119397f27962297d188     957341  2026-10/moveset/gen9championsvgc2026regmc-0.txt
5c4cb4f0bc7ccc2b9e7f2f141e3842d0ea2a708ed27777b939c0a2134153171f      20947  2026-10/leads/gen9championsvgc2026regmc-0.txt
c34e3884bb5f4edffd6aa13bc24ceab1fc30aa9ade28345e9d19edea46d4ff22       1570  2026-10/metagame/gen9championsvgc2026regmc-0.txt
97dea097f98a9eb1333c2f7b0b2f1ceccd1fa075e60a86a4856014b9f6f7a1b1   17971429  2026-10/chaos/gen9championsvgc2026regmc-1500.json
956e76a7293ed0e38eb17a9638c200fce29b89ce3ea4d1f47d41553e354aae66     828099  2026-10/moveset/gen9championsvgc2026regmc-1500.txt
f9198cdcdfbf6cd9f918ddddec7c4a09488c785366e5e78ce260836ff01f1160      20947  2026-10/leads/gen9championsvgc2026regmc-1500.txt
722decae42214d3662bf3a8ace5c95530b188f938aa94bbc26e1b714d8b97bbe       1560  2026-10/metagame/gen9championsvgc2026regmc-1500.txt
32190778a0fd46470b659a593930e55ac2c50d6dd9522ee7c14ea3f4bd3e1621   16012095  2026-10/chaos/gen9championsvgc2026regmc-1630.json
97deaa4b4cb0cb697f657290ece81cfd7622ab11c9ced5ff9720ec3439a1f4cc     661249  2026-10/moveset/gen9championsvgc2026regmc-1630.txt
7a338359e30348c260d412a219de86eab482c28f3d43414cdcb10b2b6eda36d6      20947  2026-10/leads/gen9championsvgc2026regmc-1630.txt
2facc9bf49e08e3f7431df2c616f9099e7197863675ed6ea1a26a107768ec710       1550  2026-10/metagame/gen9championsvgc2026regmc-1630.txt
6c693b54b5bc52056af8e32e355c715e954491f9d9f5daa901b81de3d4408a5d   15012593  2026-10/chaos/gen9championsvgc2026regmc-1760.json
1818fbb984e881b19449323a836e717b28fcbc03fd97b09a939606b821c3a212     612836  2026-10/moveset/gen9championsvgc2026regmc-1760.txt
e08d2342a24631064cf66409520b2c61142c0bd471b30630cd7b96a6830aec6a      20947  2026-10/leads/gen9championsvgc2026regmc-1760.txt
b5dfb2d18fd8381cd9356508b66eff76d5c04d69980a8896e8b4fdba0b24c3eb       1566  2026-10/metagame/gen9championsvgc2026regmc-1760.txt
98220d7967677f688c8783a6c0729b014f22efa71f90b33fcbff76c2446a728c    4257276  2026-10/chaos/gen9championsvgc2026regmcbo3-0.json
9c76852db7bd112785bcdfbabaafb564bad404c0c846c5c98f7d433cdab218bf     746175  2026-10/moveset/gen9championsvgc2026regmcbo3-0.txt
8e1ed4c35c6a4d75de8819cced2f67799778c8f0a4ac33ff78add5e02f746880      20580  2026-10/leads/gen9championsvgc2026regmcbo3-0.txt
39579b3172e3f5944c279819c9de0d55e86a238972be6973aee8f01db5760264       1490  2026-10/metagame/gen9championsvgc2026regmcbo3-0.txt
788d03ec5446ffbd94ecb3b43a4392756d09975deea6d334b8a8eb05485d2e51    6633527  2026-10/chaos/gen9championsvgc2026regmcbo3-1500.json
fa4ede76fd11bfb140df295d54d6a66063feff3182ce6eaa46ea52396123f386     579325  2026-10/moveset/gen9championsvgc2026regmcbo3-1500.txt
e2e31d32c16805f9067424eb2bbe5698f53c7960ae06189d4fe30726c6819692      20580  2026-10/leads/gen9championsvgc2026regmcbo3-1500.txt
48c06f26d4746e7401b2c5758b2040844f7845fbba9f2286365d457cdb1881e0       1483  2026-10/metagame/gen9championsvgc2026regmcbo3-1500.txt
aee504df31926f71fa87b11e4da774038646c0a7468633057755ca2ba64d2192    5712210  2026-10/chaos/gen9championsvgc2026regmcbo3-1630.json
a4100bdbe508c70a48eb38af29a6e039bf14b01af086dad48ad67073e8f4d874     413747  2026-10/moveset/gen9championsvgc2026regmcbo3-1630.txt
973f8c3973616abd15d353cf59f68839d44f6a35d140f7bf49a00fcf1d151b8c      20580  2026-10/leads/gen9championsvgc2026regmcbo3-1630.txt
fc0110083b1ec0c940cbc2415a979a3215dcf9cd63b05935ff3994c7c5b38da6       1479  2026-10/metagame/gen9championsvgc2026regmcbo3-1630.txt
8a8b678d980a3c71851d1e1b1392253f547ea70686cfb9580cc1a6ce23e8392c    5120194  2026-10/chaos/gen9championsvgc2026regmcbo3-1760.json
fabadbbc5a31ea7953df438e10aec6947695591cc36779c5d094e28869492f9d     309514  2026-10/moveset/gen9championsvgc2026regmcbo3-1760.txt
9dbf59f805b8e5a865c780bddc934cad97eaa396b2b102400ddb9c47ed1c1bca      20580  2026-10/leads/gen9championsvgc2026regmcbo3-1760.txt
09e817da942527a18dc3ce1c2b513b2964796f656e981e1a02c5e25f0d042838       1484  2026-10/metagame/gen9championsvgc2026regmcbo3-1760.txt
105bf60a59a02bcbdd5801ed450c351b1f8faf212c0870c200b961011ff2b4ea      27486  2026-11/gen9championsbssregmc-0.txt
a350c194ec59f07c66534108c88b9ba04b8eb38020cb2dd56ef86a3dbfcdaf77      27486  2026-11/gen9championsbssregmc-1500.txt
cc450a1eeb43974b3ead9122ad81d6f28087d7eb0fac2214c1eb3262258632a4      27486  2026-11/gen9championsbssregmc-1630.txt
3fbfc64ad76328188733dbdef210d8f9e7be95f6237f93e1e02527db6b22bd65      27486  2026-11/gen9championsbssregmc-1760.txt
bacaa1d8a1f09bf574130956256814d678ea57f088d1416e3a499be2f87d82af      13245  2026-11/gen9championsmegaevolutionbattle-0.txt
64d8ed044d5c477e51ec60c5964acb3e5cf1b4662c8a5b85f2f76f63c69483a7      13245  2026-11/gen9championsmegaevolutionbattle-1500.txt
a6a56030b4c45b2a55a0bc6dd9ca24758dc12f595756bbb580c0bae141044887      13245  2026-11/gen9championsmegaevolutionbattle-1630.txt
7da1183ed43f0b227f06ea411d7a5286a3cce81ad402e2288eff8fa3ba060a19      13245  2026-11/gen9championsmegaevolutionbattle-1760.txt
510243dce36894c69f91c748e454bd1e553a1cd156dc13543ce83aaa17b56b73      66290  2026-11/gen9championsnationaldex-0.txt
f83b9c3be21392d72125af608ca6f0d408ffd1806567d3c0b87bb2ee1b3a8a93      66290  2026-11/gen9championsnationaldex-1500.txt
31ce12a1d55251593432358646580b2567e87f2578df0a59a1a720a067bafc51      66290  2026-11/gen9championsnationaldex-1630.txt
cc5ce6362740d123beffd8410b8bdc4459f93974c186fe77d3b51e54ce7d2c1f      66290  2026-11/gen9championsnationaldex-1760.txt
f26fa5158616dfd57cff8a358a00f2996ff5321208672a5fe2225ba1e988773e      26528  2026-11/gen9championsou-0.txt
50ecbb76b03cf6d2b37d37c9076333b4916d7a3f50bad430e703533c91a80a7a      26528  2026-11/gen9championsou-1500.txt
741c321d1e5a5dd5bc122823b81b95d70da3fc19aea84a9c5dcd0de07ff0d048      26528  2026-11/gen9championsou-1630.txt
52c042eb28e6f3ef211891a348b0269aa1ab351737c651aa6b7d093c0bc49ce3      26528  2026-11/gen9championsou-1760.txt
221fc1ff89f19111bdfa1cb7cb1c2c34970e56add05237df69705f9901450d7a      27246  2026-11/gen9championsrosterranchrumble-0.txt
5d58d7597feb79d1b71af9d7d6af086cd335194f93c3cce9826b8a3cc2616313      27246  2026-11/gen9championsrosterranchrumble-1500.txt
7e0a4f1b4266b73196276ebd3566f2b243271c3f3da14c6338a511f7ab7ddcb7      27246  2026-11/gen9championsrosterranchrumble-1630.txt
f3886278cea7b7212dac58bfa9f78d6a16328d7c3a2597e03ef09cc8adb55ae5      27246  2026-11/gen9championsrosterranchrumble-1760.txt
c85816eac54a6f403590b1ac44e211c457980362119c104169cbb7531854b35d      18283  2026-11/gen9championsuu-0.txt
6fe551b912dd8432d4d20780dc3d79c1cd354af365cc3d0ae84bb97f7ac5b428      18283  2026-11/gen9championsuu-1500.txt
d11e3d745d3dfde01e4c9a177b3a86064326389dfb5e49a292ba19adc32031ac      18283  2026-11/gen9championsuu-1630.txt
0710cc2c5bcfb921140fbe1b7376685a0a9d82abe34d2efa517b91d5c1066b35      18283  2026-11/gen9championsuu-1760.txt
0f0ef927691b3b65ffe093013685817fc9756cd9ab44c595debff0c06ad0161d      27650  2026-11/gen9championsvgc2026regmc-0.txt
2402de83cc285dbe403b7126827bae84288757d776e43a876de99239914fa248      27650  2026-11/gen9championsvgc2026regmc-1500.txt
01f123dfab4d344a849a9745b7ba7b7c77be8160533d9090e7277c5296856ef2      27650  2026-11/gen9championsvgc2026regmc-1630.txt
0f340949e31a68cafb7a6e081bb60f83c5aa4e09a6f93db277c0e3139e3eed84      27650  2026-11/gen9championsvgc2026regmc-1760.txt
fe81d9a75822dbee943bf6bdb27cb20d63d5bb67c1233aae5546e99afd98e97d      27649  2026-11/gen9championsvgc2026regmcbo3-0.txt
b1144fbacea4011145c64572aef2ee00d5adc1d9478c33cdbaba9d368f623cf8      27649  2026-11/gen9championsvgc2026regmcbo3-1500.txt
c9f0247143db00e451c25028242bc611078306a030d29d8b2ecbb92b06eddbfb      27649  2026-11/gen9championsvgc2026regmcbo3-1630.txt
e4192a9755d6181c029b50797c48a4040c1e20f9bcbe17b6fb5bffc051184ed3      27649  2026-11/gen9championsvgc2026regmcbo3-1760.txt
c5e18ac652d84caf8bcdb0330b30794d83b3e59fb81cd0c59879f99b82f3aa7b    1108991  2026-11/chaos/gen9championsmegaevolutionbattle-0.json
31cd57f16b20449b85f9e7e3765c89a406f3284f9d61dc70d650dc25b6fcd46f     377542  2026-11/moveset/gen9championsmegaevolutionbattle-0.txt
ccf7554654d9dde51f2f187e703b8f4335f4d57d53b4cdfc807baa8abcb11cf1       9901  2026-11/leads/gen9championsmegaevolutionbattle-0.txt
5a5fc3f89eaefbd5bf8328da641e49fc7ccd372e573bf08ad7cb48c758c86cb7       1229  2026-11/metagame/gen9championsmegaevolutionbattle-0.txt
4abaf5a0f319304b14d864b71121c31365c4f64183df9388cde205c4d117b9ce    1689189  2026-11/chaos/gen9championsmegaevolutionbattle-1500.json
4368701ed0e381ea79ad13312104def474acc8e86beb609e19fccbc7200a3ba8     365120  2026-11/moveset/gen9championsmegaevolutionbattle-1500.txt
13c1b6d1020a70306aae17d34c8ad63b39f3a7a479f35c94796778eb83cefd7f       9901  2026-11/leads/gen9championsmegaevolutionbattle-1500.txt
d06c60aa166a5331fa23d58c7aa76dbf4c33fbc429a0ee37c24ad15a83ae8379       1226  2026-11/metagame/gen9championsmegaevolutionbattle-1500.txt
a38f593276eb35e12f41f1b7a392de66c43aee4843e20a939343534084483711    1410398  2026-11/chaos/gen9championsmegaevolutionbattle-1630.json
d63402f0dd6e6bea0c3a9a0092389d6ff32010a02d3233eb11ddd919ea826061     312395  2026-11/moveset/gen9championsmegaevolutionbattle-1630.txt
d4d27c0d6be6d79b7b8df571e177f9dbc597eb61fa6380031742fbe4bf93dbf9       9901  2026-11/leads/gen9championsmegaevolutionbattle-1630.txt
d26524afe61743969a8272e1ca11d46f4fcd27e1f0a376c10d1d3d7001c5880d       1225  2026-11/metagame/gen9championsmegaevolutionbattle-1630.txt
b130c4258d6709a51189da5c11418ec6eb2e5248ce520a9916273e0fb1f14c4c    1417107  2026-11/chaos/gen9championsmegaevolutionbattle-1760.json
ee041a6193ebd6fbfbc518324f5f31529b232f37635872058982f537468789ac     291927  2026-11/moveset/gen9championsmegaevolutionbattle-1760.txt
4637ab0f48d4f030321cc88a847664f3645f38d5f97c029a7c932590fb08bce6       9901  2026-11/leads/gen9championsmegaevolutionbattle-1760.txt
c5b0cb53513f47a75f26c5aefc224ae2fe2f45a799346452127057b26a6882f5       1212  2026-11/metagame/gen9championsmegaevolutionbattle-1760.txt
855f37916a04fe41a6b8c70866704dd338878ed5fa7bfeaf153f460bf8627cda    1357053  2026-11/chaos/gen9championsrosterranchrumble-0.json
ea02c14babd7e9c3f5ab1541f6941099024f1748466ce842cdd2525cd3401144     971413  2026-11/moveset/gen9championsrosterranchrumble-0.txt
65b465194b80eaad6d120c215b602b307c1e6f69bb41a24957045b8dc9eb6e21      16978  2026-11/leads/gen9championsrosterranchrumble-0.txt
528aee69f9226183f0ae1c8069ea7f45f3b1fcb97a56087ef2ed49b2632fa52d        702  2026-11/metagame/gen9championsrosterranchrumble-0.txt
7f061e4948469d890edad0daae76d40360e58e73d0c1debcda91d541fbdeac55    2635378  2026-11/chaos/gen9championsrosterranchrumble-1500.json
181c990a47bdea03bd3993ec5ec5ce1cc4ec76c8eee487c1291074ced649f36d     968446  2026-11/moveset/gen9championsrosterranchrumble-1500.txt
f96becae48029bf4a1c26a6febe31e9a2123730b9e143969732a984666e5197f      16978  2026-11/leads/gen9championsrosterranchrumble-1500.txt
7098caa696aa865c518fb51013579e581bf93e8c1a83536dccfdde24b289eeb6        698  2026-11/metagame/gen9championsrosterranchrumble-1500.txt
d2ce9a1d08d1c3bd430a54d4dadee3e5c5815bba8d6506ffd60cd6464b158b99    1998932  2026-11/chaos/gen9championsrosterranchrumble-1630.json
bebeb31b576656e9b19695a065dd96d93c085163ca6cf66d86be836abf58dad3     869374  2026-11/moveset/gen9championsrosterranchrumble-1630.txt
f04e5211235de485e679dc93b14146ff0682f998760734a8a852bd153d59606d      16978  2026-11/leads/gen9championsrosterranchrumble-1630.txt
91ffc2c374558a88a010826d472205d68162e2ddfca9e1a6ca5941b8db080068        709  2026-11/metagame/gen9championsrosterranchrumble-1630.txt
70bb1935ff6c7d1c1fad79942dbafdc85b74cddffac827037b0cfd005ecfbc9f    2039212  2026-11/chaos/gen9championsrosterranchrumble-1760.json
d0d2566145dfee5b9cda876054284bfb20c81f6977f57c5a413eec5b5a4c2f5c     801735  2026-11/moveset/gen9championsrosterranchrumble-1760.txt
64bd3baba23cbc38faf69535310d228002c3449cb5ea0d33b8a230c28377a478      16978  2026-11/leads/gen9championsrosterranchrumble-1760.txt
c6818634c91ab05b87ed32eef06df21a597c90887328b11063726184cadc5726        708  2026-11/metagame/gen9championsrosterranchrumble-1760.txt
75bb575a3c16ac0117b6bb661f6c135d154e4fbf6fac75fda9e5391ac9c52b7a   10072352  2026-11/chaos/gen9championsvgc2026regmc-0.json
b09a84525c9d8c629978aa29c82f8a4c68699dc5c0ce1e1d5abc816302fe32b2     948929  2026-11/moveset/gen9championsvgc2026regmc-0.txt
c24ac1f8c9cbfb3fae0217cbea4893399b5289bb6f764249448721a4849d7844      20947  2026-11/leads/gen9championsvgc2026regmc-0.txt
2c0e50cb85c4098d620ac17fde334f7dbc07866229fb1c31af23b5a797a0aa8c       1583  2026-11/metagame/gen9championsvgc2026regmc-0.txt
308210888292483055ffc78d3e94627b2b2c21d64cd0c3ddc8f081c594d87439   14468398  2026-11/chaos/gen9championsvgc2026regmc-1500.json
ff9e3558b69120cb16fdc43306bb1de4494e9ee50aca02a3d5ac19437a566e95     820683  2026-11/moveset/gen9championsvgc2026regmc-1500.txt
406261836cf19c0c8648724fc90c7a3e69d73040f33a123995dcbf26b6bfd4b2      20947  2026-11/leads/gen9championsvgc2026regmc-1500.txt
bd4a28ab107ecf516e78cd646e52e1fddf257bfa7e180db42b13c77ad327780b       1570  2026-11/metagame/gen9championsvgc2026regmc-1500.txt
bd6ff4af7d60fa9b964d9ae8e1dea16f5d9cb99aa320ea8f78351cbc2f20a383   12869335  2026-11/chaos/gen9championsvgc2026regmc-1630.json
309ebd844e0fe7c25011ad2ab4ff1ac8bef1b8a97d61811aa78dfab5de7fca5b     659111  2026-11/moveset/gen9championsvgc2026regmc-1630.txt
22998f94fe2768c393ca015c065e4af58181014aa25820c3ceb089ae93788507      20947  2026-11/leads/gen9championsvgc2026regmc-1630.txt
688a73048da3337423b97bfc994474eb7b7fd7a22904138a9574951d49aa36ea       1553  2026-11/metagame/gen9championsvgc2026regmc-1630.txt
da1eda331a7d2638a6840114d70aea470d3e94380d5259f9df749ce7dd915783   12001798  2026-11/chaos/gen9championsvgc2026regmc-1760.json
12ff3057f8cae078ee611029532f273390c057065f75eefb7b2ab8e705abd884     611374  2026-11/moveset/gen9championsvgc2026regmc-1760.txt
6eb61fbdf9fef154019667334dc09ae1ceb48e2c62257d61bbe9ee02d2d2df96      20947  2026-11/leads/gen9championsvgc2026regmc-1760.txt
d4c3697cd6161098d981eb9e9c76855b12884115d5ee3c8cdb814cebef74a97e       1553  2026-11/metagame/gen9championsvgc2026regmc-1760.txt
17712b6e032fdd6c76421c4c47785eb2a4cedeee972a3640b57b02f213546534    3459743  2026-11/chaos/gen9championsvgc2026regmcbo3-0.json
b4b9733fa0a6893e87a9c44e004c24cafeff42c74140307f0c91c716ad95698c     753734  2026-11/moveset/gen9championsvgc2026regmcbo3-0.txt
f8c71147c35d7d663b8c1ee009a1b9437917fd42d960cba7972af6d51c622e27      20519  2026-11/leads/gen9championsvgc2026regmcbo3-0.txt
5b270bbe6d102b8e7572e08d4f94da6a7635458bdab730a28e833ac8d94452d1       1498  2026-11/metagame/gen9championsvgc2026regmcbo3-0.txt
dd1a6091b7caa76517c2c1d09f9c0cede403557d6c63294430696fa9fea425d0    5471033  2026-11/chaos/gen9championsvgc2026regmcbo3-1500.json
d4dfac2d67f4ef71be848aff9436f299cf66f2da52da2c342f821e33ff68386e     589349  2026-11/moveset/gen9championsvgc2026regmcbo3-1500.txt
fade3d8096eafe9fe9694589528ad04c2166ad191339ca65ea62b23a03a8c08e      20519  2026-11/leads/gen9championsvgc2026regmcbo3-1500.txt
359cb5604569c4670730bcd54a64305102e49bd4615c7857853474f1a1f2a4b3       1486  2026-11/metagame/gen9championsvgc2026regmcbo3-1500.txt
74f5e23c32cddeed394505187a743880c0393c8e320cc7bcd04d3c3f05d1b9f4    4579206  2026-11/chaos/gen9championsvgc2026regmcbo3-1630.json
8f608bd5ae173391d6685a8d0818d676650469e37929f66a605863323e23c161     398254  2026-11/moveset/gen9championsvgc2026regmcbo3-1630.txt
96cf6a7a28feb3ba2c721f35fab13811e37d5ca60577c08222c6ce8f152390b0      20519  2026-11/leads/gen9championsvgc2026regmcbo3-1630.txt
95ed8eb4210936c1595ae77995ab95327b56c74391adac5c17cbca8a56495bda       1481  2026-11/metagame/gen9championsvgc2026regmcbo3-1630.txt
5635b1c7ca75f000a122ef5d957c661f1bb71afd0d020796a2e68011ecac2f89    4099374  2026-11/chaos/gen9championsvgc2026regmcbo3-1760.json
cad80e77af73350da3a8534bdecacdfa4a6525ab3ae3cc6b43872dff04dc0302     314115  2026-11/moveset/gen9championsvgc2026regmcbo3-1760.txt
ee8afc5b05a25f35ca497d11f3edd36d08c4ab377b571cefaf7ebcc0dab3132a      20519  2026-11/leads/gen9championsvgc2026regmcbo3-1760.txt
d044f2f3fccd5a151e4670af5d9da608de87cbffbf10afb93b42845d1e3d871a       1476  2026-11/metagame/gen9championsvgc2026regmcbo3-1760.txt
```
