# Phase 0 verification report: data for decisions

**Result: complete; decision report reads GO** ([../phase-0-decision-report.md](../phase-0-decision-report.md)). Phase 0 ran from about 23:07 on 2026-12-13 (when `runs/phase-0/` was created) to about 16:10 on 2026-12-14, on branch `main`, on an Apple M1 MacBook Air (4 performance + 4 efficiency cores, 16 GB, fanless, macOS 27.2.1), Node v26.15.0, Python 3.15.3, torch 2.15.0, pinned Showdown `24c80eefdadc02bbcac1d3a3e69c9f89dad244f7`.

Phase 0 builds throwaway measurement scripts (`tools/phase0/`), not product code. All generated data is under the git-ignored `runs/phase-0/`; the numbers below and in the decision report are copied from it before it is deleted.

## Goals (from implementation-plan.md, Phase 0)

1. Measure what Section B of decisions-needed.md needs: Showdown's Champions formats (0.1), usage data and the A3 test (0.2), the mechanic (0.3), open team sheets (0.4), simulator speed (0.5), sustained speed and heat (0.6), bridge cost (0.7), fact code paths (0.8), combined load (0.10) and projections (0.11). 0.9 (framework) was already decided (B6).
2. Build the pool list by the C13 rule and apply the A3 data test to it.
3. Apply the B8 rule (0.12) and the B5 rule (0.13), and record B7 amended with its reference checked clean (0.14).
4. Write the decision report with the frozen numbers.

## Every trust check

| ID | Trust check (plan) | Measured | Result |
|---|---|---|---|
| 0.1 | 1,000 of 1,000 games finish with a winner or draw, 0 crashes, 0 rejected choices; format list read from Showdown's own data | 12 Champions doubles formats × 1,000 games: 12,000 / 12,000 finished, 0 crashes, 0 hangs, **0 rejected** (attempt 2); format list from `Dex.formats.all()` + `getRuleTable()`, no web; detector self-test caught a deliberate invalid choice | **PASS** (attempt 2) |
| 0.2 | Usage % sums to 600% ± 1%; summary and detailed files agree on every top-100 figure within 0.1 points; month-to-month rank correlation reported (expect ≥ 0.8); checksums recorded | sums 599.99942-600.00012 (tables) and 599.6376-600.0000 (chaos), 88 / 88; max difference 7.1e-15 points, 44 / 44; Reg M-C Spearman 0.910-0.977 (no flag); 280 / 280 checksums | **PASS** |
| 0.2 / A3 | A3 on the C13-built pool: format exists; ≥ 200,000 battles in the latest month; detail published; 100th entry ≥ 2,000 team appearances | `gen9championsvgc2026regmc` exists; 1,063,949 battles (2026-11); detail for all top 150 at all cutoffs; **#100 Toxtricity 14,521** | **GO** |
| 0.3 | Rule reading and event counts agree (the mechanic in the rules is the only one in the logs) | Reg M-D: Mega only in rules; 1,524 `-mega`, 0 others, only `canMegaEvo` offered (3,631). Reg M-C: 1,537 `-mega`, 0 others (3,587). Plus: 1 Mega per side, stat formula 0 / 12,000 and 0 / 1,524 mismatches, 100 / 100 replays | **PASS** |
| 0.4 | 20 games with known teams: every revealed field matches the true team; spread fields absent | 0 mismatches in 2,880 set comparisons; Stat Points and IVs absent 2,880 / 2,880; **nature present 2,880 / 2,880** | **Inconclusive** after 3 attempts: real difference from decisions.md (Showdown's `battle.ts` line 3270 always shows nature in Champions). Settled by the user's B2 answer (2026-12-13): a bridge filter removes the opponent's nature |
| 0.5 | Spread across the 3 runs ≤ 5% of the mean (else re-run after a 5-minute cool-down); mains power; no other heavy process | 9 of 20 cells pass; 11 fail all 3 attempts with spreads 13.69-16.40% (every 4- and 6-worker cell, stream random 8, stream max-damage 8, direct random 8); window 1 → 3 decline 12.7-14.9%; attempts repeat within 0.09-1.42%; AC 49 / 49; no heavy process | **Inconclusive** (throttling of a fanless M1 at 4+ busy cores; details below) |
| 0.6 | Report the ratio of minutes 26-30 to minutes 1-2 and each run's minutes 26-30 mean | full load 0.812 and 5,828; performance cores only 0.821 and 4,603 decisions/s; logged every minute (throughput, `pmset -g therm`, power); AC 60 / 60 minutes; no heavy process | **PASS** |
| 0.7 | 1,000,000 messages, 0 lost or corrupted; decisions/s vs 0.5 reported | TCP, pipes, Unix socket: 1,000,000 each end to end, 0 lost, 0 corrupted; transport-alone runs also 0 / 0; negative controls catch a flipped byte, a skipped sequence and a dropped reply | **PASS** |
| 0.8 | Actual damage from Showdown's log of the same game; complete mismatch list; ≥ 2,000 attacks; live and random-number state unchanged | 11,277 attacks, all compared; A 11 mismatches (11 explained), B 295 (295 explained); every one listed with its cause; state and PRNG unchanged 11,628 / 11,628 | **PASS** |
| 0.9 | — | Already decided (B6, PyTorch ~5M); `bench/` not run or changed | n/a |
| 0.10 | Every run: memory < 12 GB; swap growth ≤ 1 GB; three 5-minute windows agree within 10% on both figures | memory 4.72-5.10 GB and swap growth 0.00 GB in every run; window spreads in the five valid runs 11.4/10.7% (c8-tcp-r2), 20.5/20.9%, 22.9/22.7%, 26.1/25.4%, **24.3/23.6% (c8-tcp-a2)** | **Inconclusive** (fanless M1 GPU throttling after 8-14 minutes; setups effectively tied). B5 applied by the user's decision of 2026-12-14 |
| 0.11 | Arithmetic shown so it can be checked by hand | in the decision report, "0.11 Projections" | **PASS** |
| 0.12 | Report shows both minutes 26-30 means and the chosen point; recomputed from the per-minute log, the choice equals the larger | `verify phase-0`: full 5,828.3, performance cores 4,602.9 → full load | **PASS** |
| 0.13 | Every candidate's (a), (b) and end-to-end in the report; recomputed, the chosen pair has the largest end-to-end rate | All 9 runs' figures recomputed from the logs by `verify phase-0` and shown in the report. No valid run passes 0.10's trust check, so the rule's "largest end-to-end" could not be applied to a passing run; **applied as the user decided: 8 workers + TCP, 2 PPO passes, E₀ 651.6 / L₀ 651.9 / F 977.9 from c8-tcp-a2** (the recorded values equal the log values). 8 + TCP also has the largest end-to-end rate among re-run 1's valid runs (740.8) | **Applied by the user's decision** (0.10 inconclusive) |
| 0.14 | 0.8's figures for both paths shown; reference (candidate A) has 0 unexplained mismatches | A: 11,277 attacks, 11 mismatches, 11 explained, **0 unexplained**, 1,419.8 µs per calculation; B: 295 / 295 / 0, 35.6 µs | **PASS** (reference clean) |
| Report | Starts with GO or STOP; no "waiting for the user" or "stops here for the user" wording; frozen table complete; "Made during build" recorded | `verify phase-0`: first line `**GO**`, no stale wording, decisions.md has "Made during build" with 0.12, 0.13, 0.14 | **PASS** |

`verify phase-0` (`tools/phase0/verify_phase0.py`) result on 2026-12-14: **pass** (0.12 PASS, 0.13 PASS, 0.14 PASS, A3 PASS, report PASS).

## Attempts used

| ID | Attempts | What happened |
|---|---|---|
| 0.1 | 2 of 3 | Attempt 0 (first code, discarded) and attempt 1: a player seeing only Showdown's request had 31 `[Unavailable choice]` refusals in 26 of 12,000 games (21 hidden trapping, 10 hidden disabling such as Imprison). Attempt 2: the random player also reads the true trapped/disabled state from the battle object: 0 refusals. Threshold and definition of "rejected" unchanged; classified as a harness fix (a test bug), flagged for the independent reviewer. C1 later made the "player view only, refusals handled and counted" reading the decision |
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

**Stop-rule reading at the time.** The Phase 0 rule "If it can't finish" reports an investigation that fails its trust check after 3 attempts as inconclusive and stops only for one a rule depends on (0.6, 0.10, or 0.14's reference). 0.5 is not one of them, so the workflow read it as "inconclusive, the build continues", and wrote `phase-0-FAILED.md` so the user could see that reading and three options that would change what the check measures: (a) better cooling and a re-run as written; (b) change the plan so 0.5 measures from thermal equilibrium; (c) accept the 0.5 numbers as burst figures (recommended if any).

**Outcome.** The user let Phase 0 run to completion on 2026-12-14 (decisions.md, "Phase 0 time limit"): **0.5 stays inconclusive as the plan prescribes and S₀ comes from 0.6.** None of (a), (b) or (c) was chosen; 0.5's numbers are information only. 0.6 ran direct mode, 8 workers; 0.10 used 8 and 6 workers; both logged that the choice came from an inconclusive 0.5.

**Speed figures (burst, from a check that failed, Reg M-C).** Best configuration: direct calls on the battle object, 8 workers, 6,815 decisions/s random-vs-random (first 60 s 7,398). Direct is 4-7% faster than the stream interface at the same worker count; more workers are faster up to 8. The full per-cell table is in the decision report (B5).

**Other things found in 0.5:** 3 invalid choices from the throwaway bots in about 2.1 million games (two max-damage-bot target bugs, one RandomPlayerAI Emergency Exit force-switch labelled Invalid); listed in the decision report under "Carried into Phase 1".

## Small decisions made (each with its reason)

Setup
- pnpm settings in `pnpm-workspace.yaml` as well as `.npmrc`: pnpm 12 ignores pnpm-specific settings in `.npmrc`.
- Only esbuild may run install scripts (`allowBuilds`): the simulator needs no sqlite build.
- Showdown's `dist/` built by a root `postinstall`: the git-hosted package ships no prebuilt `dist/`.
- `@smogon/calc` from npm pinned to exactly 0.12.0; Python from Homebrew 3.15.3 (torch 2.15.0 installs and MPS works); `numpy` added for the measurement scripts.

0.1-0.4
- 0.1: `move: 0.8` (switches about 20% of the time) and `mega: 0.5` for the random player, a uniformly random team preview, and the `trueLegal` player in attempt 2 (a harness fix at an unchanged threshold).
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

End of Phase 0 (also recorded in decisions.md, "Made during build")
- 0.12, 0.13, 0.14 recorded as rule results; 0.13 as the user decided.
- **Pool forms:** a forme folds into its base only if it has the same base stats and types; a Mega folds into the forme it evolves from. Indeedee-F and Basculegion-F (gender formes with different stats) are separate entries, following C13's wording; folding them instead would bring in Snorlax and Inteleon. Flagged for the user.
- Pool ranked at cutoff 1500, Sep-Nov blended by battles (B3); A3 counted on 2026-11 Raw, summed over folded members.
- Frozen decisions per game = 25.67 (0.6, Reg M-D, 428,632 games).
- 0.11's "update" = one PPO update on 0.10's 8,192-decision rollout.
- `verify phase-0` written as `tools/phase0/verify_phase0.py`; its data checks read `runs/phase-0/` and report "skipped (data deleted)" after cleanup.

## Downloads

- `pokemon-showdown` at the pinned commit and `@smogon/calc` 0.12.0, via pnpm into the project (`node_modules`, `.pnpm-store`, `.cache/pnpm`). Kept: Phase 1 needs both (the calculator only as a guide and for the Phase 1 max-damage bot; removed at the end of Phase 3).
- torch 2.15.0 and numpy via uv into `.venv` (cache `.cache/uv`). Kept.
- Smogon usage stats: 280 files, 323 MB, in `runs/phase-0/usage/`. Deleted with `runs/phase-0/`; Phase 1 downloads them again and checks the recorded checksums.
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

## Cleanup

Still to do when Phase 0 is closed: delete `runs/phase-0/` (stats files, game logs, timing logs, synthetic checkpoints; everything needed is copied into this file and the decision report). Kept: `tools/phase0/` and the reports. After that, `verify phase-0` can only run its report check; the data checks report "skipped (data deleted)".
