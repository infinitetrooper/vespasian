# Phase 5 verification: full model and PPO in the real setup; second learning proof

Branch `wip/phase-5` (made from `wip/phase-4` at 61c5b91), worktree `.cache/worktrees/p5`.

## How this phase is being built (read this first)

This phase is **built ahead**, alongside Phase 3's clean formal run, which is using the machine. While that run is on:

- Every test and run here uses **at most 2 processes** (pytest without parallel workers, `node --test --test-concurrency=2`, `cargo -j 2`, at most 2 game workers), and at most 1 for anything over a minute. Before anything that runs more than a few seconds, the build waits while a `runs/QUIET-*` file exists or a throughput benchmark is running.
- **No formal check, no timed pass/fail check and no proof-of-concept run is run now.** 5.3 (30 minutes of speed), 5.4 (10 minutes, closed sheets), 5.5 (the learning proof, up to 12 hours per attempt), 5.10 (the full-pool check, 3 hours per attempt) and the formal `verify phase-5` run later, after Phase 3 commits its formal pass (which writes `calc/manifest.json`) and Phase 4's formal run. Until then the build gets each of them ready and proves it with a tiny development version of a few minutes (`--dev`).
- Timings measured now are **information only**: the machine is shared, so they say nothing about pass or fail.
- Who runs what (user decision, "Sonnet/Opus split"): the model and PPO (5.1, 5.2), check 5.12 and the picking of settings are built and judged on Opus; 5.3 and 5.4 (and the development runs) are run on Sonnet.

## What this phase is for (in plain English)

Phase 2 showed that a small model can learn to beat simple bots on a tiny setup. This phase does the same with the real thing: the full-size model (about 5 million numbers), the full inputs (every fact the calculator gives, descriptions of moves, abilities and items), generated teams, and the real game workers sending their positions as compact arrays from the Rust encoder. It checks that this real system is fast enough (5.3), works with hidden team sheets (5.4), learns (5.5 to 5.9), also learns on the full 100-Pokémon pool (5.10), and never looks ahead in a game (5.12). It also fixes K, how many learner updates pass between Phase 6's gates (5.11).

## Goals (copied from implementation-plan.md, Phase 5)

**Risk retired:** that the real-size system (about 5M parameters, full inputs with facts, generated teams, central batched inference) is too slow or doesn't learn, even though the thin slice did.

**Depends on:** Phases 2, 3, 4; B5 (the worker count and transport from 0.13; 2 PPO passes), B8 (the operating point from 0.12), B6, B7 amended (the verified Rust calculator; if caching is on, the 1-in-1,000 uncached audit of 3.18 runs in every training run from here on and a difference stops that run); A5, A6; C5, C6, C8, C9, C19, C20.

| Goal | Verification (pass/fail) |
|---|---|
| 5.1 Model as specified | Parameter count about 5M (4.5–5.5M) [B6]. Outputs: policy and value under those names, plus the opponent-action prediction [C9]. One value for the position, between 0 and 1; no per-option win chance [C8]. Compact input: 12 Pokémon tokens + field + a few fact tokens. Each legal option is scored from its Pokémon, its move's properties and description vector, its target and that option's facts; a pair's score is the two option scores plus a small interaction term; preview scores the 90 options from the 6 own Pokémon [A5, C6]. Description vectors are squeezed by a small learned layer inside the model [C5]. Masking exact (illegal pairs probability 0). Shuffling move order and slot order leaves every action's probability unchanged (≤ 1e-4). Forward and backward pass unit tests. |
| 5.2 Batched inference is correct | Output for a position is the same alone or inside a batch of 512 (difference ≤ 1e-4, or ≤ 1e-2 at half precision). No reply ever goes to the wrong game (1,000,000 requests, each checked by ID). |
| 5.3 End-to-end speed with the learner running | Run at the B8 operating point with the B5 worker count and transport and 2 PPO passes (all asserted equal to the values recorded in 0.12 and 0.13). Sustained 30 minutes: decisions per second ≥ 0.70 × E₀. Memory < 12 GB and flat (growth < 5% over the last 20 minutes). **User decision 2026-12-21: judged from the soak's hour 2** (no separate 30-minute run; docs/decisions.md "5.3 judged from the soak's hour 2"). |
| 5.4 Accepts closed-sheet inputs | A 10-minute training run with the rules flag "closed" and unrevealed details marked unknown runs with finite losses and unchanged shapes. (Proves readiness only; says nothing about closed-sheet strength.) **User decision 2026-12-21: not in the timing block** (not a speed check); run by hand beside 5.5 (docs/decisions.md "5.4 moved out of the timing block"). |
| 5.5 Self-play learns in the real setup | Reduced pool (top 25 species; 3 of them held out of training for 5.9, so 22 are trained), teams from the real generator in reduced-pool mode (4.19), full encoder with facts, full-size model, self-play with frozen earlier snapshots at the decided mix (80% current self, 20% earlier snapshots [A10]; asserted in the run configuration and measured within ± 2 points over the run's games), opponent prediction on. ≤ 12 h. Final evaluation 1,000 games per yardstick as 500 team-swapped pairs, trimmed sampling. Pass [A6]: ≥ 95% vs random and ≥ 65% vs max-damage (yardstick v1). Top-choice win rates reported (information only). |
| 5.6 Improving against itself | Final snapshot beats the quarter-way snapshot ≥ 55% over 1,000 games. |
| 5.7 Calibration and health | Same as 2.6 and 2.7 (calibration gap ≤ 0.08; no NaN; policy randomness > 0.1 nats; seat balance 50% ± 4%). |
| 5.8 Opponent prediction logged [C9] | Label test of 2.9 passes on the full model. Accuracy is logged at every evaluation and reported next to the accuracy of always guessing the opponent's most common action. No threshold. |
| 5.9 Hold-out report (report only) [C5] | 3 of the 25 reduced-pool species (picked by a fixed seed, recorded) never appear in 5.5's training games: 0 appearances (asserted). After 5.5, 1,000 team-swapped games per yardstick with teams that each contain at least one held-out species, once with names shown and once with names hidden. Win rates are reported beside 5.5's. No pass mark. |
| 5.10 Full-pool check [C19] | A separate 1-hour run (was 3 hours; user decision 2026-12-21, cut 4; under cut 5 it is folded into the soak's first training hour, see docs/decisions.md "Path to launch") from random weights on the full 100-Pokémon pool with the full 70/30 generator. Its first attempt uses exactly the settings that passed 5.5. Then 1,000 team-swapped games against the random bot, trimmed sampling: ≥ 70%. If a later attempt changes a setting through the attempt menu, 5.5 is run again with the changed settings and must pass at its own marks (and 5.6, 5.7 with it) before the phase can pass. The settings written to the final run configuration are the one set that passed both 5.5 and 5.10. The re-run is never skipped for time. |
| 5.11 K is fixed here [C20] | Updates per hour measured over the final hour of 5.10's run (the real system, hot); 5.3's figure is reported beside it. K = that number × 2 ("about 2 hours" [A8]), rounded, written into the run configuration and frozen for Phases 6, 9 and the final run. The report shows the arithmetic. |
| 5.12 No look-ahead | In 1,000 decisions each of evaluation play, frozen-opponent play and learner play: exactly one model forward pass per decision that has more than one legal option (counted by an instrumented wrapper), and the action played is drawn from that pass's policy output alone. While an action is being chosen, no battle is copied or stepped forward for it: the engine's step count for the game is the same with the model choosing as with the same choices replayed from the log (200 games). The fact calculator is our own Rust code [B7 amended]: it makes no use of the simulator's code and copies no battle (its calls are counted separately; 0 battle copies over the same games, as in 3.6). The code has no search module (automated search, 0 hits). The same wrapper is reused in 6.1 and 8.4. |

**Proof-of-concept runs (plan):** 5.3 (30 min; since 2026-12-21 read from the soak's hour 2, no run of its own), 5.4 (10 min, by hand beside 5.5), 5.5 (≤ 12 h per attempt; up to 3 attempts in the plan, no cap since 2026-12-22 by user decision, see docs/decisions.md "Adaptive learning rate"; same attempt menu and same exclusions as Phase 2, plus model depth within the 4.5–5.5M size, and without the snapshot share, which is fixed at 20% here [A10]), 5.10 (1 h per attempt since 2026-12-21, was 3 h; up to 3 attempts, same menu; a changed setting means 5.5 is run again).

**Exit criteria (plan):** all rows pass; learning curves in the report; the one set of hyperparameters that passed both 5.5 and 5.10, and K, are written to the run configuration used from here on.

**If it can't pass (plan):** blocking. After 3 failed attempts at 5.10 the build stops and asks (5.5: no cap since 2026-12-22, user decision; the menu also holds the adaptive learning rate since then); nothing outside the menu is tried, and opponent prediction is never switched off by the workflow [C9]. After each failed attempt at 5.5 or 5.10 the opponent-prediction trigger of Phase 2 is applied (prediction loss above 50% of the gradient reaching the shared layers, averaged over the attempt): if triggered, the workflow writes `phase-5-QUESTION.md` and stops before the next attempt. The failure report compares against Phase 2's curves at equal numbers of games.

**Cleanup (plan):** everything under `runs/phase-5/` (checkpoints, buffers, logs). The development seed register `runs/phase-5/seeds-dev.jsonl` in the main checkout is kept until the formal run has checked against it, then removed with the rest.

## Every check

Each plan check is split into parts that `verify` runs and records separately (one row per part in `runs/phase-5/verify.json`, or in the attempt's own folder for 5.5–5.11). The wording of every part is the plan's; rows marked **Added** are this phase's additions (the plan allows adding checks, never removing or loosening them). "Run by": **verify** = `python -m vespasian.verify phase-5` at the formal count on fresh seeds; **attempt** = `python -m vespasian.verify phase-5-attempt K`; **fullpool** = `python -m vespasian.verify phase-5-fullpool K`; **fast** = a small-count test in the fast suite (fast tests never replace the formal run). Every row records the run seed and the seeds derived from it, the counts, the pass mark, the power and heat readings, and the start and end times. Marks are pinned in `vespasian/verify/thresholds5.py` and by `tests/phase5/test_thresholds5.py`.

| ID | Source | What is checked (pass mark) | Formal count | Run by | Tests (fast) | Measured | Result |
|---|---|---|---|---|---|---|---|
| 5.0a | Added | Frozen settings: every run asserts format `gen9championsvgc2026regmd`, Showdown commit `24c80ee…`, 8 workers, TCP loopback, the full-load operating point, 2 PPO passes, calculator caching off (so 3.18's audit is not needed; if caching were on, the audit would run in every training run and a difference would stop it). A run asking for anything else is refused. | every run | verify, attempt, fullpool | test_thresholds5 | all frozen settings equal `config.py`, 0 differences | pass (call 1, 2026-12-21, seed 3823488774218127136) |
| 5.0b | Added | Fresh seeds: every formal run's seeds come from a fresh run seed recorded in its report; none is in Phase 5's or Phase 4's development-seed register or among the fast tests' fixed seeds. | every formal run | verify, attempt, fullpool | test_verify_cli5 | no seed in Phase 4's or 5's development registers; 0 clashes | pass (call 1, 2026-12-21, seed 3823488774218127136) |
| 5.0c | Added | Progress: a run longer than 5 minutes prints a progress line at least every 60 seconds (never a gap over 5 minutes); a learner whose updates are all skipped for 30 minutes stops itself and says why (Phase 2's health stop). | every long run | verify, attempt, fullpool | test_thresholds5 | 313 progress lines over 11,201 s; 0 problems | pass (call 1, 2026-12-21, seed 3823488774218127136) |
| 5.1a | 5.1 | Parameter count 4.5–5.5M [B6] (the description table is a fixed buffer, not counted). | the model | verify | test_model5 | 5,014,791 parameters | pass (call 1, 2026-12-21, seed 3823488774218127136) |
| 5.1b | 5.1 | Outputs policy and value under those names plus the opponent-action prediction [C9]; one value per position in 0–1; no per-option win chance [C8]. | 1,000 positions | verify | test_model5 | outputs found; values 0.502–0.540; 0 per-option value outputs (1,000 positions) | pass (call 1, 2026-12-21, seed 3823488774218127136) |
| 5.1c | 5.1 | Compact input: 12 Pokémon tokens + the field token + 1–8 fact tokens (measured at the first transformer block's input). | 1,000 positions | verify | test_model5 | 12 Pokémon + 1 field + 7 fact tokens (1,000 positions) | pass (call 1, 2026-12-21, seed 3823488774218127136) |
| 5.1d | 5.1 | Each option scored from its Pokémon, move (properties and description vector), target and its facts; a pair's score = slot-a score + slot-b score + small interaction (to 1e-5); preview scores the 90 options from the 6 own Pokémon. | 1,000 positions | verify | test_model5 | largest pair error 0.0; 0 slot-dependence violations; preview 90 options | pass (call 1, 2026-12-21, seed 3823488774218127136) |
| 5.1e | 5.1 | Description vectors (1,024 numbers, Qwen3-Embedding 8B, data/desc-vectors.npy) squeezed by a small learned layer inside the model [C5]. | the model | verify | test_model5 | description table 933 × 1,024 (buffer); squeeze 1,024 → 64 | pass (call 1, 2026-12-21, seed 3823488774218127136) |
| 5.1f | 5.1 | Masking exact: every illegal option has probability exactly 0; legal probabilities sum to 1 (1e-6). | 1,000 positions | verify | test_model5 | illegal probability 0.0; largest sum error 3.3e-16 | pass (call 1, 2026-12-21, seed 3823488774218127136) |
| 5.1g | 5.1 | Shuffling team-slot and move order leaves every action's probability unchanged (≤ 1e-4). | 1,000 positions | verify | test_model5 | largest probability change 1.2e-7 (1,000 of 1,000 moved) | pass (call 1, 2026-12-21, seed 3823488774218127136) |
| 5.1h | 5.1 | Forward and backward pass: finite losses, finite gradients on every parameter, prediction head separable (dropping it leaves policy and value exactly unchanged). | the model | verify | test_model5 | loss 4.03; every parameter has a finite gradient; head separable | pass (call 1, 2026-12-21, seed 3823488774218127136) |
| 5.1i | Added | Legal index rule on real Rust frames: legal choice i is option row i (joint rows at a turn, preview rows at team preview); the frame's legal count equals the option-row count. | 20,000 decisions | verify | test_batch5, test_frames5_bridge | 20,000 decisions, 0 mismatches | pass (call 1, 2026-12-21, seed 3823488774218127136) |
| 5.2a | 5.2 | A position's output alone equals its output inside a batch of 512 (≤ 1e-4 at full precision; ≤ 1e-2 at half precision on the Mac's GPU). | 1,000 positions | verify | test_batch5 | alone vs inside 512: 1.4e-6 (CPU), 1.3e-6 (GPU), 8.1e-4 (GPU, fp16) | pass (call 1, 2026-12-21, seed 3823488774218127136) |
| 5.2b | 5.2 | No reply ever goes to the wrong game: 1,000,000 requests through the real bridge, each checked by ID (a probe model whose answer depends only on the position): 0 wrong, 0 crossed, 0 duplicated, 0 lost. | 1,000,000 requests | verify | test_routing5 | 1,003,251 requests: 0 wrong, 0 crossed, 0 duplicated, 0 lost | pass (call 1, 2026-12-21, seed 3823488774218127136) |
| 5.3a | 5.3 | **The soak's hour 2** (user decision 2026-12-21, docs/decisions.md "5.3 judged from the soak's hour 2"): decisions per second **of training time** (9.2's reading: gate checks and planned restarts left out) ≥ 214 (user decision 2026-12-21: the measured sustained rate; was 0.70 × E₀ = 456.12), over ≥ 30 minutes of training time in that hour; the wall-clock rate reported beside it. The soak runs the exact final system alone. | the soak's hour 2 | verify `--only 5.3a,5.3b,5.3c --soak runs/phase-9/soak` (chain step 5.3-from-soak) | test_throughput5_soak | not run: judged on the soak's hour 2 (user decision 2026-12-21); the soak has not run | not run |
| 5.3b | 5.3 | The soak's hour 2: memory (the run's processes summed, GB of 1024³) < 12 GB at every sample and flat (growth < 5% over the last 20 minutes, over the samples 9.3 reads: fresh heartbeat, each session's first 15 minutes left out). | the soak's hour 2 | as 5.3a | test_throughput5_soak | not run: judged on the soak's hour 2; the soak has not run | not run |
| 5.3c | 5.3 | The soak used 8 workers, TCP loopback, the full-load operating point and 2 PPO passes: its run configuration (`run-config.json` "frozen") and its live start record (`start-record.json` "actual") both equal 0.12/0.13's records (`FROZEN`). | the soak | as 5.3a | test_throughput5_soak | not run: judged on the soak; the soak has not run | not run |
| 5.4 | 5.4 | A 10-minute training run with rules "closed" (unrevealed details marked unknown): finite losses, at least one update, array shapes unchanged. Readiness only, not a speed check: run by hand beside 5.5, not in the timing block (user decision 2026-12-21, docs/decisions.md "5.4 moved out of the timing block"). | 10 min | verify `--only 5.4` (by hand) | test_throughput5, test_model5 | 17 updates, 64 batches checked, finite, shapes unchanged | pass (call 2, 2026-12-21, seed 305719764522841096) |
| 5.5a | 5.5 | Reduced pool, ≤ 12 h training; final evaluation vs random, 1,000 games as 500 team-swapped pairs, trimmed sampling: ≥ 95% [A6]. | ≤ 12 h + 1,000 games | attempt | test_verify_cli5 | 99.4% vs random (994 of 1,000); 3.51 training hours, 221 updates, ended by the confirmation | **pass** (attempt 3, 2026-12-21/22, seed 104132471) |
| 5.5b | 5.5 | The same final model vs max-damage (yardstick v1), 1,000 games, 500 pairs: ≥ 65% [A6]. | 1,000 games | attempt | | 65.6% vs max-damage (656 of 1,000; 95% interval 62.6–68.5%) | **pass** (attempt 3, 2026-12-21/22, seed 104132471) |
| 5.5c | 5.5 | Mix 80% current self / 20% earlier snapshots [A10]: 0.2 asserted in the run configuration and the measured snapshot-game share within ± 2 points. | the run's games | attempt | test_mix5 | snapshot share 0.19999 (23,498 of 117,491 games); configured 0.2 | pass (attempt 3, 2026-12-22, seed 104132471) |
| 5.5d | 5.5 | Top-choice win rates vs both yardsticks reported (information only). | 1,000 games each | attempt | | top choice: 99.3% vs random, 70.3% vs max-damage (information only) | pass (info; attempt 3, 2026-12-22, seed 104132471) |
| 5.6 | 5.6 | Final snapshot vs the quarter-way snapshot: ≥ 55% over 1,000 games. | 1,000 games | attempt | | 75.7% vs the quarter-way snapshot (757 of 1,000) | pass (attempt 3, 2026-12-22, seed 104132471) |
| 5.7a | 5.7 | Calibration gap ≤ 0.08 (as 2.6: 20,000 positions of held-out self-play, 10 bins). | 20,000 positions | attempt | | gap 0.0177 over 24,853 positions of 1,403 games | pass (attempt 3, 2026-12-22, seed 104132471) |
| 5.7b | 5.7 | No NaN or infinite value anywhere in the run (as 2.7a). | the run | attempt | test_ppo5 | 0 non-finite minibatches, 0 skipped updates, 0 non-finite actor outputs (221 updates) | pass (attempt 3, 2026-12-22, seed 104132471) |
| 5.7c | 5.7 | Policy randomness > 0.1 nats (as 2.7b). | the run | attempt | | smallest policy entropy 1.07 nats | pass (attempt 3, 2026-12-22, seed 104132471) |
| 5.7d | 5.7 | Seat balance: p1's score in learner-vs-learner games 50% ± 4% (as 2.7c). | the run's games | attempt | | p1 won 49.87% of 93,993 games | pass (attempt 3, 2026-12-22, seed 104132471) |
| 5.8a | 5.8 | Label test of 2.9 on the full model: the stored label is the opponent's actual choice in 100% of 1,000 decisions. | 1,000 decisions | attempt | test_opp5, test_learner5 | 6,028 decisions, labels 100% (5,412 labelled, 616 unlabelled, all correct) | pass (attempt 3, 2026-12-22, seed 104132471) |
| 5.8b | 5.8 | Prediction accuracy logged at every evaluation beside the most-common-action baseline (information only). | every evaluation | attempt | | accuracy 0.11 → 0.49 over 7 periodic evaluations vs most-common baseline 0.06–0.08; the confirming evaluation had no update before it, so none is logged (fixed rule). Information only | pass (attempt 3, re-scored 2026-12-22 with the fixed rule, user approved; original: fail, kept) |
| 5.9a | 5.9 | The 3 held-out species (fixed seed, recorded) appear 0 times in 5.5's training games (asserted over every team of every training game). | the run's games | attempt | test_holdout5 | held out Charizard, Pelipper, Archaludon: 0 appearances in 117,491 games (234,982 teams) | pass (attempt 3, 2026-12-22, seed 104132471) |
| 5.9b | 5.9 | After 5.5: 1,000 team-swapped games per yardstick with teams that each hold a held-out species, names shown and names hidden; win rates reported beside 5.5's (no pass mark). | 4 × 1,000 games | attempt | test_holdout5 | held-out teams, names shown: 99.6% vs random, 64.4% vs max-damage; hidden: 99.5%, 62.7% (information only) | pass (info; attempt 3, 2026-12-22, seed 104132471) |
| 5.10a | 5.10 | Separate 1-hour run (was 3 h; user decision 2026-12-21) from random weights on the full 100-Pokémon pool, full 70/30 generator; 1,000 team-swapped games vs random, trimmed: ≥ 70%. | 1 h + 1,000 games | fullpool | test_verify_cli5 | 99.4% vs random (994 of 1,000); 0.993 training hours, 98 updates, full pool | **pass** (attempt 1, 2026-12-22, seed 684668543) |
| 5.10b | 5.10 | Its first attempt used exactly 5.5's passing settings; a changed setting means 5.5 (with 5.6, 5.7) is run again and passes; the final settings passed both. | the attempt records | fullpool | test_verify_cli5 | settings equal 5.5's passing settings (attempt 3) | pass (attempt 1, 2026-12-22, seed 684668543) |
| 5.11 | 5.11 | K = updates in the final hour of 5.10's run × 2, rounded (halves up), computed by code from the run's log, written to the run configuration and frozen; 5.3's figure shown beside it. | 5.10's log | fullpool | test_k5 | 98 updates in the planned hour × 2 = **K = 196**, counted from the saved log by the corrected counter (the log ends 31.4 s short of the hour; every recent update took ≥ 36.9 s, so none more could have fitted) | pass (attempt 1, re-scored 2026-12-22; original refused the log, kept) |
| 5.12a | 5.12 | Exactly one forward pass per decision with more than one legal option, and the action is one the sampler can give from that pass (1,000 decisions each of evaluation play, frozen-opponent play and learner play). | 3 × 1,000 decisions | verify | test_onepass5 | 6,215 decisions (3,760 learner, 1,223 frozen-opponent, 1,232 evaluation), exactly 1 forward pass each | pass (call 1, 2026-12-21, seed 3823488774218127136) |
| 5.12b | 5.12 | Engine step count per game with the model choosing equals the step count of the same choices replayed from the record (200 games). | 200 games | verify | test_onepass5, test_frames5_bridge | 200 games, 0 step differences | pass (call 1, 2026-12-21, seed 3823488774218127136) |
| 5.12c | 5.12 | 0 battle copies during play over the same games, counted in the worker (the calculator is our Rust code and is counted separately: 0 simulator damage calls, as 3.6). | 200 games | verify | test_frames5_bridge, test_onepass5 | 0 battle copies; 0 simulator damage calls (200 games) | pass (call 1, 2026-12-21, seed 3823488774218127136) |
| 5.12d | 5.12 | No search module: automated scan of our code, 0 hits (with a planted negative control that must be found). | the code | verify | test_onepass5 | 0 search hits in 336 files; planted control found | pass (call 1, 2026-12-21, seed 3823488774218127136) |
| 5.13 | Added | Opponent-prediction arrays from Rust frames equal the answer key (Python's Encoder4 on the same observations, tokens matched by the observations' keys): 0 differences. | 20,000 decisions (≥ 5,000 paired rounds) | verify | test_opp5, test_frames5_bridge | 20,808 decisions, 18,890 pairs, 0 differences | pass (call 1, 2026-12-21, seed 3823488774218127136) |
| 5.14 | Added | Learner speed-up identity proof: the fast trainer and the reference trainer, same weights and same batches of real positions, give the same losses and weights and the same model outputs on 1,000 positions. Judged on the CPU, where numbers repeat; every statistic, weight and output exactly equal (difference 0). **Full precision** (user decision 2026-12-22; it was "on the Mac's GPU, 20 updates, ≤ 1e-4"): the real run's fp32 settings, full model, batch 1,024, 10 updates of 2 passes, with two controls in the same check: the reference against itself is exactly 0, and a planted difference (learning rate off by one part in a million) is caught. **Half precision** (fp16 autocast, float16): full model, batch 1,024, 5 updates. The Mac's GPU: information only, run by hand, never part of the verdict. | 10 updates (fp32); 5 updates (fp16) | verify | test_ppo5 | on the CPU (user decision 2026-12-22): fp32 10 updates, fast vs reference exactly equal (0); reference vs itself 0; planted difference caught; fp16 5 updates exactly 0. (The first call's GPU judgement failed: largest difference 0.31; recorded, not the verdict) | **pass** (CPU call, 2026-12-21, seed 2974579340696028261) |
| c9 | Plan (if it can't pass) | After a failed 5.5 or 5.10 attempt: the prediction share of the gradient at the shared layers, averaged over the attempt, is ≤ 50%; above it the workflow writes phase-5-QUESTION.md and stops. | each failed attempt | attempt, fullpool | | prediction share of the gradient 0.114 (attempt 3) and 0.165 (5.10): trigger not reached; no failed attempt to judge | pass (attempts 3 and 1, 2026-12-22) |
| curves | Exit | Learning curves (win rate vs games and vs hours, both yardsticks) in the report, beside Phase 2's at equal numbers of games (information only). | every attempt | attempt, fullpool | | curves written for attempt 3 (10 rows) and 5.10 (2 rows), information only | pass (info; 2026-12-22) |
| reg | Standing rule | The fast suite (all phases) passes and runs in about 5 minutes or less. | the suite | verify | | **fail**: pytest 2 failed, 1,287 passed (both in Phase 9's scripted-soak tests); node 480 of 481 pass, 1 skipped; cargo and phase-0 pass; 2,269 s against the 300 s target | **fail** (call 1, 2026-12-21, seed 3823488774218127136); not re-run |
| exit | Plan (cleanup) | `runs/phase-5/` removed and git status clean at the end. | once | verify --exit-check | test_verify_cli5 | not run | not run |

## Formal results so far (as of 2026-12-22)

The "Measured" and "Result" columns above are filled from `runs/phase-5/verify.json`, `attempts.json`, `attempt-3/result.json`, `fullpool-1/result.json` and `k.json` (the p8 worktree), and for 5.14 from the CPU call's own record (`.cache/worktrees/p8-514/runs/phase-5/verify.json`). Dates are UTC. Nothing is written as a pass that those files do not show.

- **5.5 passed on attempt 3** (adaptive learning rate; seed 104132471): **99.4% vs random and 65.6% vs max-damage over 1,000 games each** (bars 95% and 65%), 3.51 training hours, 221 updates. Attempt 1 (fixed rate 0.0003) was stopped by the user after 3.0 hours and never judged; attempt 2 (0.0001) crashed after 1.99 hours with an MPS watchdog error and counts as an attempt (docs/decisions.md, 2026-12-21 and 2026-12-22). Attempt 3's own call marked **5.8b** failed (a confirming evaluation that follows an evaluation with no update has no prediction accuracy to log). 5.8b is information only; the rule was fixed (commit bd6d6f8) and **5.8b was re-scored from the saved evaluations with the fixed rule, with the user's approval (2026-12-22)**. The original result is kept (`runs/formal-2026-12-21/attempt-3-result-original.json`); no other check of the attempt was re-scored.
- **5.10 passed**: 99.4% vs random over 1,000 games (mark 70%), full pool, 5.5's passing settings. **5.11's K = 196** was counted by the corrected counter from the saved log: 98 updates in the planned hour × 2. The first 5.11 result refused the log (it ended 31.4 s short of the hour, because the trainer stops when another update would end past it); the counter now counts to the planned end when the time left is shorter than every one of the last 30 updates took. Only 5.11 was re-scored; the original is kept (`runs/formal-2026-12-21/fullpool-1-result-original.json`).
- **5.14 is judged on the CPU, by user decision (2026-12-22)**: exactly equal at full precision (10 updates) and at half precision (5 updates), the reference against itself exactly equal, the planted difference caught; the GPU number is information only. The CPU pass is in the record of a separate call on branch `fix/check-5-14-cpu`; p8's own `verify.json` still holds the first call's GPU failure (largest difference 0.31 after 20 updates). Both are stated in the table; the verdict is the CPU call's.
- **5.3a–c are judged on the soak's hour 2** (user decision 2026-12-21) and **have not run**: the soak has not run.
- **`reg` failed in the formal call** (2 of 1,289 Python tests, both in Phase 9's scripted-soak tests; run on the code of 2026-12-21, before later fixes) and has not been re-run; **`exit` has not run.** Phase 5 therefore has no overall pass yet.
- 5.0–5.2, 5.12–5.14 and 5.4 ran on the code of 2026-12-21, before the calculator fix of 2026-12-22. Whether any of them needs a re-run is not decided here.

## Readings (small decisions; logged in decisions.md under "Made during build", block "Phase 5 (built ahead, alongside Phase 3's formal run)")

1. **Legal index rule.** The model's legal choice i is option row i: row i of `joint` at a turn, row i of `preview_opt` at team preview. Phase 4's Node side builds the option rows one-to-one in the legal list's order (`engine/src/obs4/index.js`), so no mapping table is needed; 5.1i checks it on real frames.
2. **Opponent-prediction arrays from Rust frames [C9].** The learner's two sides in a training game each get a Rust frame per round. The prediction target is the opponent's options at the same round, seen through the learner's own tokens. The worker adds a 12-entry `tk` list to each decide head (each token's Pokémon key); Python moves every token reference in the opponent's option rows to the learner's token with the same Pokémon (own and opponent swap), sets fact links to 0 (the opponent's facts are not in the learner's input), and keeps every other column. A key the learner cannot see stops the run (never a guess). No label when the opponent was forced or sent no frame. Answer key: Python's Encoder4 on the echoed observations (5.13).
3. **Ring records.** A training record keeps each step's wire block exactly as the worker sent it, plus the opponent arrays (only their used rows) and the numbers. The learner decodes the block with the same decoder the actor used, so it trains on the very arrays the model acted on. A record says its layout version; another version is refused.
4. **Teams.** Training and evaluation teams come from a long-lived `node engine/tools/teams5.js` process (the Phase 4 generator's own stream, with the reduced-pool list or the full pool). Python reads each team's species, so 5.9a's hold-out can be asserted on every game.
5. **Top 25 = ranks 1–25 of the frozen pool list** (Phase 0's report table). The 3 held-out species are `random.Random("holdout:<seed>").sample` of them; the seed is recorded in the run configuration.
6. **Model shape (Opus, part A).** 12 Pokémon tokens and 1 field token carry the history arrays; facts are pooled into up to 8 fact tokens by fact group; the description table is a fixed buffer squeezed by a learned layer; the option scorer reads each option's actor token, move (id, description vector and its properties matched from the actor's move list), target, target code, switch-in, linked fact rows and Mega flag; value reads the position only. Width chosen so the count is about 5.0M at 4 layers (depth and width are on the attempt menu within 4.5–5.5M).
7. **Calculator caching is off.** Phase 3 built the calculator uncached (caching is added only if the uncached speed misses F, check 3.18). 5.0a asserts it off in every Phase 5 run, so 3.18's 1-in-1,000 audit is not needed. If Phase 3's formal pass ever adds caching, the audit is wired into every training run as the plan says (B7 amended), and a difference stops the run.
8. **5.12's "drawn from that pass alone"** is checked as: the played action is one `sampling.choose` can give from that pass's logits in the recorded mode (the favourite for top-choice, inside the trimmed support for trimmed, inside the full support for training).
9. **K's rounding:** halves up (the plan says "rounded"; Python's own `round` would round 2.5 to 2).
10. **5.3's memory** is the sum over every process of the run (Python main, learner, 8 workers), sampled every minute. Since 2026-12-21 it is read from the soak's samples (`memory_bytes`: the run's processes summed, the samples 9.3 reads), in GB of 1024³.

## Learner speed-up (standing rule "Speed up long runs before running them")

The 5.5 attempts can take up to 12 hours each, and the learner is the part this phase adds. Before any long run, the learner is made faster **without changing the maths** (part B, `vespasian/train/ppo5.py`, `FastPPOTrainer`; decisions.md rows "Phase 5 B: learner speed-up, what was built" and "Phase 5 B: prefetching the next batch not adopted"):

- The rollout's per-sample numbers travel to the Mac's GPU as two stacked tensors, once per update; every minibatch order of both passes is drawn from the same random generator in the reference's order and copied to the GPU at once (the reference copies 32 small index tensors one by one).
- The not-a-number guard keeps its copy of the weights and of Adam's state in buffers made once and filled with grouped copies (the reference clones every tensor and deep-copies the optimizer state every update); the "are all weights finite" test is one kernel instead of one per weight tensor.
- Gradient clipping computes the same per-weight norms, the same total and the same factor with grouped kernels.
- On the Mac's GPU only, Adam runs with grouped (foreach) kernels instead of PyTorch's default there (a loop over the weights). This gives bit-for-bit the loop's numbers (test in `tests/phase5/test_ppo5.py`). PyTorch's *fused* Adam was used at first and then dropped: its rounding differs in the last bits, and on the full model it took fast vs reference to 9.2e-5 in the outputs at full precision (three times the GPU's own drift, close to the 1e-4 mark). On the CPU the reference Adam is kept.
- Losses and statistics stay on the GPU and are read once per update (as the reference already did).
- The learner keeps the ring's raw records (wire blocks, about a fifth of the decoded size) and decodes them only when a batch is built.

**Measured so far (part B, development runs on the shared machine, thin model width 64, batch 2,048 or 4,096, Mac GPU; information only):**

| Comparison | Updates | Largest statistic difference | Largest weight difference | Largest output difference | Mark |
|---|---|---|---|---|---|
| fast vs reference, full precision (seed 52104) | 10 | 1.7e-7 | 1.3e-6 | 7.5e-6 | 1e-4: passes |
| reference vs itself, full precision (seed 52104) | 10 | 8.2e-8 | 1.4e-6 | 8.8e-6 | |
| fast vs reference, fp16 autocast (seed 52104) | 20 | 7.3e-4 | 6.1e-3 | 2.5e-2 | 1e-2: fails |
| reference vs itself, fp16 autocast (seed 52104) | 20 | 6.9e-4 | 5.0e-3 | 2.0e-2 | 1e-2: fails |
| fast vs reference, fp16 autocast (seed 52105) | 20 | 9.8e-4 | 7.0e-3 | 1.4e-2 | 1e-2: fails |
| reference vs itself, fp16 autocast (seed 52105) | 20 | 9.8e-4 | 8.8e-3 | 3.1e-2 | 1e-2: fails |
| fast with fused Adam vs reference, fp16 (seed 7) | 10 | 4.9e-4 | 5.0e-3 | 3.7e-3 | |
| fast with plain Adam vs reference, fp16 (seed 7) | 10 | 4.9e-4 | 3.8e-3 | 9.6e-3 | |
| reference vs itself, fp16 (seed 7) | 10 | 2.4e-4 | 4.0e-3 | 4.4e-3 | |

The Mac's GPU does not give the same numbers twice: PyTorch's embedding backward there has no deterministic version (`torch.use_deterministic_algorithms(True)` refuses it), so two runs of the *same* reference trainer on the same data drift apart. At full precision the drift is about 1e-6, far inside 1e-4, and the fast trainer's differences are the same size: the maths is the same. With fp16 autocast the drift grows to 2e-2 to 3e-2 in the outputs after 20 updates, so 5.14's half-precision mark (1e-2) is failed by the reference trainer against itself; the fast trainer's differences are the same size as that drift (fused Adam included: it is no further from the reference than the plain Adam is). This was returned as a question twice; the orchestrator decided it (clear-cut calls, 5.14 is a check added during the build), and the final rule is **flagged to the user here**:

- **Full precision on the Mac's GPU**: fast vs reference, 20 updates, ≤ 1e-4. **Replaced 2026-12-22 by the CPU proof** (user decision; next section). A test still shows that the fast trainer's Adam and gradient clip give exactly the reference's numbers on the GPU.
- **Half precision is proven on the CPU** (the orchestrator's second decision, 2026-12-18, option (a)): fp16 autocast with the float16 format (the same number format as on the GPU), the full model, fast vs reference on the same weights and batches, at a reduced count (batch 1,024, 5 updates; the CPU is too slow for 8,192 × 20: on the loaded machine one update of the full model took about 110 s per trainer at batch 1,024, on 1 or 2 threads alike). Every statistic, weight and output must be **exactly** equal (difference 0). Any real difference in the arithmetic shows up at once.
- **Half precision on the Mac's GPU** (fast vs reference, beside reference vs reference) is measured and reported as information only, with no pass mark. The old 1e-2 figure is printed as information too.
- Why: the Mac GPU's fp16 backward is not repeatable. On the full model the reference trainer against itself, on the same data, drifted 2.5e-1 to 7.8e-1 in its outputs (table below), so any fixed or noise-based GPU fp16 mark is a coin flip whatever the trainer does. On the CPU the same comparison gives 0 differences.
- The earlier rule (first decision of 2026-12-18: on 2 seeds, fast vs reference ≤ 2 × the largest reference-vs-reference difference) is **removed**: the full model failed it in 2 of 2 dev runs on `grad_norm` although its maths is proven identical.
- Code: `vespasian.bench.learner5.identity_half` (CPU, exact), `gpu_info` (GPU, information only), `tolerance_for` (the marks). Commands: `python -m vespasian.bench.learner5 identity --model full5 --device cpu --amp --threads 2` (exact) and `... --device mps --amp --seeds A,B` (information). Speed (information only, loaded machine, thin model, fp16, measured with fused Adam): reference 1,126 samples/s, fast 1,243 samples/s (update 3.64 s against 3.30 s). Full model, reference trainer, batch 8,192, fp16 on the Mac's GPU: one update took 36.5 s (220 samples/s; decode and collate 0.74 s of it), on the loaded machine.

**5.14 at full precision, judged on the CPU (user decision 2026-12-22; docs/decisions.md "5.14 is judged on the CPU")**

The formal run of 2026-12-21 failed the old GPU mark. The GPU's small run-to-run differences grow as training goes on, so the reference trainer does not match itself there either (full model, batch 8,192, seed 4242585637, fp32, Mac GPU; **information only**):

| Comparison | Updates | Statistics | Weights | Outputs |
|---|---|---|---|---|
| fast vs reference (formal run) | 20 | 0.307 | 0.0353 | 34.4 |
| fast vs reference | 8 | 0.233 | 0.0157 | 16.2 |
| reference vs itself | 8 | 0.208 | 0.0390 | 18.6 |
| fast vs reference, fixed shapes off | 8 | 0.221 | 0.0338 | 15.9 |

- **What runs** (`learner5.identity_fp32`): fp32, eager, the real run's trainer settings (`config/final-run-config.json`: adaptive learning rate from 3e-4, KL target 0.015, range 1e-5 to 1e-3), both passes, minibatches of 512, fixed shapes switched on for the CPU (`net.PAD_ON_CPU`), and the grouped Adam that the fast trainer picks on the GPU. Four trainings on the same data, one after the other: reference, reference again, fast, planted.
- **Pass**: fast vs reference exactly 0; reference vs itself exactly 0; the planted difference caught in the weights and the outputs; no update skipped; the weights did move.
- **Size**: one update at batch 1,024 is 4 optimizer steps (2 minibatches × 2 passes) and takes about 10 s per trainer on 2 threads while a training run shares the machine. 10 updates × 4 trainings is therefore about 7 minutes. Two minibatches per pass is the smallest batch that tests the cutting into minibatches; 10 updates give the adaptive rate time to move and give a difference 40 optimizer steps to grow. The fp16 part is unchanged and is the slow one (about 4 minutes per update and trainer on the same shared machine; 10.7 minutes in all on 4 threads in the formal run of 2026-12-21).
- **Memory**: `MallocLargeCache=0` in the environment lowers one trainer's peak from about 1.9 GB to about 1.5 GB (no number changes). The whole formal check still peaked at 2.0 GB.
- **Formal result, 2026-12-22 (commit a61caeb, run seed 2974579340696028261): pass**, 38 minutes at low priority on 2 threads beside a training run (full precision 9 minutes, half precision 29). Full precision (seed 1431366144, 40 optimizer steps): fast vs reference 0 / 0 / 0 (statistics, weights, outputs); reference vs itself 0 / 0 / 0; planted difference caught (3.0e-7 / 2.6e-6 / 7.5e-5); no update skipped. Half precision (seed 4056630342): 0 / 0 / 0. Log: `runs/formal-2026-12-21/steps/5.14-rerun.log`.
- **GPU drift, by hand, never judged**: `python -m vespasian.bench.learner5 identity --model full5 --device mps --seeds A,B --out DIR` writes fast vs reference beside reference vs itself.

**What the CPU proof cannot cover (the known limit of the decision).** This code runs only on the Mac's GPU:

| Code | What differs on the GPU | What still covers it |
|---|---|---|
| Every Metal kernel (forward, backward, the grouped norm, multiply, copy and Adam kernels) | PyTorch's CPU kernels run in 5.14, not the Metal ones | Adam and clipping: `test_on_the_gpu_adam_and_clipping_are_bit_for_bit_the_reference`. The model's outputs and gradients: the GPU tests of `test_net5_speed` and `test_fixed_shapes5`, within tolerances, not exactly |
| `ppo5.FastPPOTrainer.__init__`, the `device.type == "mps"` branch | picks grouped Adam | the branch is not taken; 5.14 sets the same grouped Adam on the CPU |
| `ppo5.FastPPOTrainer._update`, the `.to(dev)` copies (batch, the two stacked tensors, minibatch orders, move rows, index lists) | real copies to the GPU; on the CPU they do nothing | not covered by an exact check |
| `ppo5.FastPPOTrainer._snapshot` / `_restore` | Adam's step counters stay on the CPU while its other state is on the GPU, so two groups are copied; on the CPU there is one | not covered by an exact check |
| `devmem.release_cache` (`torch.mps.empty_cache`) | does nothing on the CPU; shared by both trainers | `test_mps_cache5` |
| `gradshare.prediction_share` | sums in fp32 on the GPU, fp64 on the CPU; a measurement only, shared by both trainers | not covered; it trains nothing |
| `net.packs` / `net.merges_moves` below 128 rows | small GPU batches are not packed or merged | not reached by training (minibatches of 512); `test_fixed_shapes5` and `test_batch5` for the actor |

**Full model (FullNet, 5.0M weights), development runs on a scratch merge of parts A and B, real Rust-frame positions, batch 1,024, 10 updates, Mac GPU (information only; the formal size is batch 8,192 and 20 updates):**

| Comparison | Seed | Statistics | Weights | Outputs | Verdict |
|---|---|---|---|---|---|
| fast (fused Adam) vs reference, full precision | 52111 | 4.5e-6 | 4.7e-6 | 9.2e-5 | 1e-4: passes, but 3× the drift |
| reference vs itself, full precision | 52111 | 1.2e-7 | 3.0e-6 | 3.0e-5 | |
| fast (grouped Adam) vs reference, full precision | 52111 | 1.3e-7 | 3.2e-6 | 3.2e-5 | 1e-4: passes, same size as the drift |
| reference vs itself, full precision | 52111 | 3.0e-7 | 7.1e-6 | 1.8e-5 | |
| fast (fused Adam) vs reference, fp16 | 52109 / 52110 | 6.1e-2 / 9.9e-3 | 4.8e-3 / 6.4e-3 | 2.3e-1 / 5.0e-1 | earlier noise rule: fails (statistics, seed 52109: 6.1e-2 > 6.0e-2) |
| reference vs itself, fp16 | 52109 / 52110 | 3.0e-2 / 7.8e-3 | 4.9e-3 / 5.7e-3 | 3.5e-1 / 2.5e-1 | |
| fast (grouped Adam) vs reference, fp16 | 52109 / 52110 | 1.2e-1 / 1.2e-2 | 4.4e-3 / 5.2e-3 | 7.2e-1 / 1.1e-1 | earlier noise rule: fails (statistics, seed 52109: 1.2e-1 > 6.6e-2) |
| reference vs itself, fp16 | 52109 / 52110 | 3.3e-2 / 2.4e-2 | 4.6e-3 / 4.9e-3 | 3.5e-1 / 7.8e-1 | |
| fast vs reference, fp16 autocast **on the CPU** (repeatable) | 52112 | 0 | 0 | 0 | bit for bit (thin model too) |
| **5.14 half precision under the final rule**: fast vs reference, fp16 autocast (float16) on the CPU, full model, batch 1,024, 5 updates, outputs on 1,000 positions, 2 threads | 52113 | 0 | 0 | 0 | exact: **passes** (17.9 min on the loaded machine; 1 thread would have taken about 18.5 min) |

The thin model under the earlier noise rule (seeds 52106, 52107, batch 8,192, 20 updates, Mac GPU, fp16) passes: fast vs reference 6.1e-4 / 4.9e-4 (statistics), 1.5e-2 / 2.2e-2 (weights), 1.6e-2 / 4.7e-3 (outputs), against bounds 1.2e-3, 4.2e-2 and 3.3e-2.

What this shows (plain English): at half precision the fast trainer does **exactly** the reference's arithmetic. On the CPU, which gives the same numbers every time, the two differ by exactly 0 on the full model. Every difference on the Mac's GPU is the GPU's own run-to-run drift. On the full model that drift is large and very uneven: the same reference run twice on the same data differed by 3.5e-1 in its outputs once and 7.8e-1 another time, and the largest statistic difference (always the gradient size, `grad_norm`, before clipping) ranged from 7.8e-3 to 3.3e-2. Two of two full-model dev runs failed the (now removed) noise rule, each on `grad_norm` for one seed, although the trainer's maths is proven identical. This was returned to the orchestrator as a question, which led to the rule above: exact equality at half precision on the CPU, GPU half-precision numbers as information only.

**Considered and not adopted:** building the next batch on a helper thread while the current one trains. It would take the next batch out of the ring early, so the actor (held back while a whole batch waits in the ring) could play one more batch ahead: training data would be up to one weight version older. That changes learning, so it is in the options table below instead.

Phase 2's `PPOTrainer` stays the answer key. One identity proof covers the combined change (check 5.14; fast form in `tests/phase5/test_ppo5.py`; the full-model proof is `python -m vespasian.bench.learner5 identity --model full5 ...` after the merge). A ready benchmark, `python -m vespasian.bench.learner5 compare --model full5 --device mps --amp --duration 600`, measures samples per second for both trainers (decode and collate time included for the full model, reported apart as `prep_s`); it is run on the quiet machine later (timings now are information only).

**Not done (they would change how the model learns; for the user to decide, with the benchmark's numbers):**

| Option | What it changes | Expected gain (to be measured by the benchmark) |
|---|---|---|
| Minibatch 1,024 instead of 512 | fewer, larger optimizer steps | about 1.3–1.6× learner samples per second (fewer steps; the GPU is better used at larger batches) |
| One PPO pass instead of 2 | frozen B5 value | about 2× learner speed; not allowed (frozen) |
| Smaller model (about 4.5M, the menu's low end) | model size | about 10% |
| bfloat16 or lower precision beyond fp16 autocast | precision | uncertain on the Mac's GPU |
| Larger batches per update (more samples per update) | batch size (on the attempt menu) | fewer updates per hour, so K changes |
| Prefetch the next batch on a helper thread | data age: the actor may run one more batch ahead (training data up to one weight version older) | hides the decode and collate time (`prep_s` of the benchmark) behind the GPU's update time |

## Code layout (design)

### Data contract (written now): `vespasian/model5/layout.py`
The Phase 4 array names, the legal-row rule, the opponent array names and shapes, the token-key field `tk`, the padding buckets and the ring record version. Every other module imports its names from here.

### Part A, the model (Opus)
- `vespasian/model5/batch.py`: `Batch5` (dict of tensors; `.index`, `.to`, `len`), `collate5(positions, ns=None, opp=None, pad=True)`, `legal_rows(arrays)`.
- `vespasian/model5/net.py`: `FullNet`, `make_model5(seed, arch=None)`, `DEFAULT_ARCH`; outputs `policy`/`logits`, `value`, `pred_logits`; `pair_parts`, `token_layout`, `blocks`, `desc_table` (buffer), `desc_squeeze`, `shared_parameters`, `drop_prediction_head`, `param_count`.

### Part B, the Rust-frame path and the learner speed-up (Opus)
- `engine/src/worker.js`: decide heads carry `tk`; with `countSteps`, end frames carry `steps`, `copies` and `record` (5.12b/c).
- `vespasian/bridge/server.py`: `count_steps=` option passed to the workers.
- `vespasian/model5/opp.py`: `token_keys`, `opp_arrays`, `no_label`, `OppMapError`.
- `vespasian/model5/pack.py`: `pack5`, `unpack5`, `bytes_per_decision`, `PackError`.
- `vespasian/model5/frames.py`: `Frames5` (the arrays encoder for the actor: `position`, `opp_part`, `collate`, `pack`, `server_option`).
- `vespasian/selfplay/actor.py`: opponent arrays from the two sides' Rust frames; `TrainProgram` writes pack5 records; a team-source hook so programs can take teams from a stream.
- `vespasian/selfplay/learner.py`: `make_model(kind=...)`, `make_rollout5`, `learner_main` with `spec["model"]` and `spec["trainer"]`.
- `vespasian/train/ppo5.py`: `FastPPOTrainer`.
- `vespasian/bench/learner5.py`: `run(...)`, `identity(...)`, command line.

### Part C, runs, evaluation, 5.12 and the verify entry (Opus)
- `engine/tools/teams5.js` and `vespasian/teams5.py`: the team stream, `top25`, `pick_holdout`, `assert_no_holdout`.
- `engine/tools/steps5.js`: replays game records and counts engine steps and battle copies.
- `vespasian/model5/onepass.py`: `PassCounter`, `one_pass_report`, `scan_for_search`.
- `vespasian/model5/routing.py`: `ProbeModel`, `probe_action`, `RoutingAudit`, `run_routing`.
- `vespasian/selfplay/run5.py`: run configuration (`run_config5`, `SNAPSHOT_SHARE`), `mix_report`, the 5.5 attempt (reduced pool, hold-out, snapshots, evaluations, 5.6–5.9, c9, curves) and the 5.10 full-pool attempt.
- `vespasian/selfplay/kfix.py`: `k_from_log`, `round_half_up`, `record_k`.
- `vespasian/bench/throughput5.py`: `judge_5_3`, `judge_5_4`, `run`.
- `vespasian/verify/phase5.py`, `vespasian/verify/thresholds5.py`, `vespasian/verify/__main__.py` (the three commands).

### Verify entry point
- `python -m vespasian.verify phase-5 [--dev] [--only ids] [--list] [--out DIR] [--seed N] [--exit-check]`: every check that is not part of an attempt (5.0–5.4, 5.12–5.14, reg, exit). Formal mode needs `calc/manifest.json`, fresh seeds and (for 5.4) a quiet machine. `--soak DIR`: the soak folder 5.3a–c are judged from (default `runs/phase-9/soak`; user decision 2026-12-21).
- `python -m vespasian.verify phase-5-attempt K [--config FILE] [--dev] [--seed N] [--out DIR]`: 5.5–5.9, c9, curves.
- `python -m vespasian.verify phase-5-fullpool K [--dev] [--seed N] [--out DIR]`: 5.10, 5.11.
- `--dev` uses development counts, writes under the worktree's `runs/phase-5/dev/`, and appends each run seed as `{"run_seed", "purpose", "time"}` to `runs/phase-5/seeds-dev.jsonl` and to the main checkout's register given by `VESPASIAN_DEV_SEED_REGISTER`.

## Tests written before the code (loop step 3)

| Test file | Checks | Part | How it fails now |
|---|---|---|---|
| tests/phase5/test_batch5.py | 5.1i, 5.2a | A | `vespasian.model5.batch` missing |
| tests/phase5/test_model5.py | 5.1a–h, 5.4 shapes | A | `vespasian.model5.net` missing |
| tests/phase5/test_opp5.py | 5.13, 5.8a | B | `vespasian.model5.opp` missing |
| tests/phase5/test_pack5.py | ring records | B | `vespasian.model5.pack` missing |
| tests/phase5/test_frames5_bridge.py | 5.1i, 5.13, 5.12b/c (worker half), ring records end to end | B (last test after the merge) | no `tk` in decide heads; `count_steps` unknown; `vespasian.model5.frames` missing |
| tests/phase5/test_ppo5.py | 5.14, 5.7b | B | `vespasian.train.ppo5` missing |
| tests/phase5/test_learner5.py | learner on Rust frames | B (after the merge) | `make_model(kind=)` and `make_rollout5` missing |
| tests/phase5/test_holdout5.py, engine/test/teams5.test.js | 5.9a, 5.5 pool, 5.10 pool | C | `vespasian.teams5` and `engine/tools/teams5.js` missing |
| tests/phase5/test_mix5.py | 5.5c | C | `vespasian.selfplay.run5` missing |
| tests/phase5/test_k5.py | 5.11 | C | `vespasian.selfplay.kfix` missing |
| tests/phase5/test_onepass5.py | 5.12a–d | C (last test after the merge) | `vespasian.model5.onepass` missing |
| tests/phase5/test_routing5.py | 5.2b | C | `vespasian.model5.routing` missing |
| tests/phase5/test_throughput5.py | 5.3, 5.4 judging | C | `vespasian.bench.throughput5` missing |
| tests/phase5/test_throughput5_soak.py | 5.3 judged from the soak's hour 2 (user decision 2026-12-21) | after | `throughput5.judge_5_3_soak` missing |
| tests/phase5/test_thresholds5.py | all marks | C | `vespasian.verify.thresholds5` missing |
| tests/phase5/test_verify_cli5.py | 5.0b, entry points, exit | C | `phase-5` command and `vespasian.verify.phase5` missing |

The tests that need real positions use Phase 4's tools at fixed seeds (`tests/phase5/conftest.py`): positions sampled by `engine/tools/positions4.js`, Rust frames made by `engine/tools/encoder_rs.js filter`. Bridge tests use 1 or 2 workers.

## Build parts (loop step 4)

Three parts own separate files (listed above). After them, in order: merge the parts; run the full fast suite; the after-merge tests (`test_frames5_bridge`'s ring test, `test_learner5`, `test_onepass5`'s replay test); the identity proof of the learner speed-up on the full model (5.14, development count); tiny development versions of 5.3, 5.4, 5.5 and 5.10 (a few minutes each, Sonnet for 5.3/5.4); `verify phase-5 --dev`. The formal runs wait for Phase 3's commit and Phase 4's formal run.

## Run before the code (loop step 3 results)

Setup on 2026-12-18 (built ahead; shared machine, load from Phase 3's formal run):
- `pnpm install --offline` (177 packages reused from the project store), `uv sync --offline` (torch 2.15.0; the Mac's GPU available).
- Calculator add-on built with `cargo -j 2 --offline --locked` into `.cache/cargo-target-p5` (1 min 35 s); its embedded build hash matches the source (2bbb0621e1411597); calculator source untouched. Encoder add-on built the same way (33 s), hash checked.
- Python fast suite (phases 1-4, one process): all 525 tests run pass (18 min 27 s under the shared load). Left out under the 2-process limit (they start 8 or 4 game workers): `tests/phase1/test_bridge.py`, `tests/phase1/test_throughput.py`, `tests/phase2/test_bridge_match.py`, `tests/phase2/test_runner.py`, `tests/phase2/test_positions.py`, `tests/phase2/test_defect_run1.py::test_a_run_whose_updates_are_all_skipped_stops_itself_and_says_why`; they run in the merge step's full suite on a free machine. In a first try (stopping at the first red), `tests/phase1/test_bridge.py::test_kill_one_worker_recovers` was red once (recovery 11.9 s against a 10 s mark) under the shared load; not this phase's.
- Node fast suite (`--test-concurrency=2`, 19 min 29 s): 380 tests, 373 pass, 1 skipped, 6 red, all Phase 3's unfinished checks as Phase 4's report lists: 3.1c (independent review), 3.13b ×2 (planted errors), 3.8 ×3 (the max-damage bot, switched after Phase 3's formal pass). None is this phase's.
- Phase 0's check script passes; the calculator's Rust tests (`cargo test --release --locked -j 2`) pass.
- The Phase 5 tests fail now, each for the reason in the table: 72 of the 74 Python tests fail (missing modules, the missing `phase-5` command, `count_steps` unknown to the bridge); the 2 that pass are guards on things that already exist (the report's check table lists every pinned id; Phase 2's TrainProgram already spreads snapshot games exactly). The 3 Node tests of `engine/test/teams5.test.js` fail (`engine/tools/teams5.js` missing). The real-position fixture (positions from `positions4.js`, Rust frames from `encoder_rs.js filter`) works.

## Part A results: the full model and Batch5 (development, built ahead)

Branch `wip/phase-5-model` (worktree `.cache/worktrees/p5-model`, from `wip/phase-5` at fa89d18). Files: `vespasian/model5/batch.py` (Batch5, collate5, legal_rows), `vespasian/model5/net.py` (FullNet, make_model5, DEFAULT_ARCH, check_arch), `vespasian/model5/checks_a.py` (5.1a–5.1i and 5.2a on sampled real positions, for `verify phase-5`), `tests/phase5/test_model5_part_a.py` (part A's own tests). Design rows: decisions.md, Phase 5 block, rows marked "(part A)".

**The model in one paragraph.** 12 Pokémon tokens + 1 field token + 7 fact tokens (20 in all) go through a 4-layer transformer of width 224 (7 heads of 32): **5,014,343 parameters**. The history of the last two turns is folded into the Pokémon and field tokens. Fact rows are embedded narrow (64 numbers) and averaged by fact group into the 7 fact tokens. Each slot option is scored from its Pokémon, its move (id, description vector, and the move's properties found in the Pokémon's own move list), its target, target code, switch-in, its linked fact rows and its Mega flag; a pair's score is the two option scores plus a small interaction (about 0.006 on average at the start). Team preview scores the 90 options from the 6 own tokens. The value is one win chance from the position only. The opponent-prediction head has the same shape with its own weights.

**Tests (test-first).** Before the code, all 19 tests of `test_batch5.py` and `test_model5.py` failed (module missing). Now all 19 pass, plus the 6 of `test_model5_part_a.py` (move matching with names shown and hidden, the 4.5–5.5M size rule of the attempt menu, the description table left out of the state dict, opponent arrays in a batch, prediction scores the same alone or in a batch).

**Development run** (registered dev seed 590101, with its derived seeds; 4 games, 84 decisions, 82 with more than one option; `python -m vespasian.model5.checks_a --games 4 --seed 590101 --register`): every check passes.

| Check | Measured (development count) |
|---|---|
| 5.1a | 5,014,343 parameters |
| 5.1b | policy / value / prediction outputs, value in 0–1, no prediction in an acting batch (82 positions) |
| 5.1c | 12 + 1 + 7 tokens; the first block receives [20, 224] |
| 5.1d | s1 + s2 + inter equals the logits exactly (difference 0); 0 slot-dependence and 0 preview violations; every move option matched exactly one move; 39 single-option input changes each moved only that option's score and never the value |
| 5.1e | table [933, 1024] (row 0 zero) as a buffer; squeeze Linear(1024, 64), learned |
| 5.1f | illegal probability exactly 0; largest |sum − 1| = 2.2e-16 |
| 5.1g | largest probability change after shuffling 8.2e-08 (all 82 inputs moved) |
| 5.1h | finite losses and gradients; dropping the prediction head leaves policy and value exactly unchanged |
| 5.1i | 84 decisions, 0 mismatches |
| 5.2a | alone vs inside 512: 1.5e-06 (fp32, CPU), 9.4e-04 (fp16 autocast, the Mac's GPU) |

**Speed (information only: the machine and its GPU were shared with Phase 3's formal run and other agents' benchmarks).** At 512 positions, fp16 autocast on the Mac's GPU, eager: one training step with the prediction head about 1.25–1.35 s (about 400 samples per second; trunk about 0.7 s of it, policy heads about 0.27 s, prediction heads about 0.35 s); inference about 0.31–0.34 s (about 1,500–1,600 positions per second). Phase 2's ThinNet (width 128, 3 layers, 13 tokens) took 0.19 s per training step in the same conditions. `torch.compile` works (after merging the embedding lookups, see decisions.md) but on this PyTorch (2.15) its training step was slower (about 2.4 s) and its inference slightly faster (about 0.28 s); which mode the learner uses is part B's call, proved by 5.14. If the quiet-machine benchmark shows the learner cannot keep up, model-side options are: narrower option scorers and prediction head (they are about 45% of a training step), and packing fact rows without padding (same numbers; a smaller gain, since turn-only batches were only about 5% faster).

## Merge of parts A, B and C, and development results (built ahead, 2026-12-18)

All three parts are merged into `wip/phase-5` (part branches `wip/phase-5-model`, `wip/phase-5-rustpath`, `wip/phase-5-runs`; their worktrees were removed, the branches kept). The only conflict was the decisions.md block (both sides' rows kept). Nothing was pushed and `main` was not touched. Nothing formal, timed or proof-of-concept was run. Every run below used at most 2 game workers or test processes, waited until no `runs/QUIET-*` file and no benchmark process existed, and used registered development seeds (52120–52122, 52130–52133 in `runs/phase-5/seeds-dev.jsonl`, the main checkout's register included).

### What the merge had to join (each logged in decisions.md, block "Phase 5", rows "Phase 5 merge: …")

- **Check 5.14 in `verify`** now follows the decision recorded on part B's branch: full precision on the Mac's GPU within 1e-4 (formal: full model, batch 8,192, 20 updates, outputs on 1,000 positions), and fp16 autocast on the CPU exactly equal (formal: batch 1,024, 5 updates). The GPU's half-precision numbers are information only. `thresholds5.py` pins the new marks. (Full precision moved to the CPU on 2026-12-22: "5.14 at full precision, judged on the CPU".)
- **The attempt menu's "depth" is the model's number of layers.** Part C named it `depth` (the plan's word), part A `layers`; before the fix, any depth on the menu crashed the attempt command. A model shape that cannot be built is now refused cleanly (exit 2), like a size outside 4.5–5.5M.
- **Training teams go through part B's team-source hook.** Each training game takes the next two teams of the `teams5.js` stream, and the hold-out is checked on every team as it is issued.
- **One engine-step counter.** The replay side of 5.12b/c (`engine/tools/steps5.js`) now counts with the worker's own counter (`engine/src/stepcount.js`), so the live game and its replay are counted by the same code.
- **The one-pass counter (5.12a)** reads the decision keys the actor puts on every batch (`batch["_keys"]`); no change was needed.

### Bugs found and fixed in the merge (wrong results no single part's tests could see)

| Where | What was wrong | Fix and proof |
|---|---|---|
| `verify phase-5`'s 5.1i (part C) | It compared the legal count with the number of *names* of the option table (always 2), so it failed 543 of 600 dev decisions on correct frames. A count alone would also have missed two options swapped in order. | It now counts the used rows and compares the option rows (and the slot options they point to) with the answer key, Python's encoder on the same observation and legal list. Dev: 600 decisions (554 turns, 46 team previews, 37 forced), 0 mismatches. A test plants a wrong count and two swapped legal choices; both fail it (`tests/phase5/test_merge5.py`). |
| Attempt menu (parts A + C) | `depth` never reached the model (crash, exit 1 instead of a clean refusal). | `run5.arch_of` maps depth to layers; test in `test_merge5.py`; `test_verify_cli5`'s width refusal now passes. |
| 5.11 on a development log (part C) | A development full-pool run (minutes long) could not exercise K's arithmetic at all (the log is shorter than the hour K is measured over). | A development run computes the arithmetic over its last 60 s and says so; `record_k` refuses any result not measured over the full hour. Dev: 12 updates in the last 60 s of training time × 2 = 24, checked by hand against the log. |

### Tests

- Phase 5's own tests: 95 Python tests (`tests/phase5`, including `test_merge5.py`, 6 new tests) and 8 Node tests (`teams5`, `steps5`, `stepcount`): all pass. The after-merge tests all pass: the ring test of `test_frames5_bridge`, all of `test_learner5`, and `test_onepass5`'s replay test.
- The whole fast suite (the development `reg` of `verify phase-5 --dev`, 2 processes): Python 619 passed, 15 deselected (the tests that start 8 or 4 game workers; they run in the formal `reg` on a free machine), 6 min; Node 388 tests, 381 pass, 1 skipped, 6 fail, 3 min 19 s; Phase 0's script passes; the calculator's Rust tests pass. The 6 Node failures are exactly Phase 3's unfinished checks (3.1c, 3.13b × 2, 3.8 × 3), expected until Phase 3 finishes. Everything Phase 5 owns is green.

### `verify phase-5 --dev` (run seed 52130; development counts, 2 workers)

| Check | Development result |
|---|---|
| 5.0a, 5.0b, 5.0c | pass (frozen settings and caching off asserted; dev seeds registered; progress lines) |
| 5.1a | pass: 5,014,343 parameters; the description table [933, 1024] is a buffer |
| 5.1b, 5.1c | pass: 12 + 1 + 7 tokens; the first block receives [96, 20, 224] |
| 5.1d | pass: slot a + slot b + interaction equals the scores exactly; 8 team previews, all with 90 options |
| 5.1e, 5.1f | pass: illegal probability exactly 0; largest sum error 2.2e-16 |
| 5.1g | pass: largest probability change after shuffling 9.4e-8 (96 of 96 inputs moved) |
| 5.1h | pass |
| 5.1i | pass: 600 decisions, 0 mismatches against the answer key |
| 5.2a | pass: alone vs inside 512: 1.4e-6 (CPU), 1.7e-6 (GPU), 8.8e-4 (GPU, fp16) |
| 5.2b | pass: 3,768 requests through the real bridge, 0 wrong, crossed, duplicated or lost |
| 5.12a | pass: 483 decisions (315 learner, 99 frozen-opponent, 69 evaluation), exactly 1 forward pass each, every action drawable from its pass |
| 5.12b, 5.12c | pass: 4 games, 0 step differences against the replay; 0 battle copies; 0 simulator damage calls |
| 5.12d | pass: 0 search hits; the planted control is found |
| 5.13 | pass: 586 decisions, 524 paired rounds, 0 differences from the answer key |
| 5.14 | pass at dev size: GPU fp32 (batch 256, 3 updates) largest difference 1.4e-5; CPU fp16 (batch 128, 2 updates, 2 threads, 54 s) exactly 0 |
| reg | fails only on Phase 3's 6 expected Node reds (above) |
| 5.3a–c, 5.4 | not run here: Sonnet work by the user's split. Command for the Sonnet step: `python -m vespasian.verify phase-5 --dev --only 5.3a,5.3b,5.3c,5.4` |

Not run in a development call: `exit` (it is the last step of the formal phase).

### `verify phase-5-attempt 1 --dev` (seed 52131; 2.5 minutes of training, 2 workers, batch 512)

Ran end to end in 3 min. 27 updates, 13,824 decisions trained, no error. 5.5a/5.5b fail as expected after 2.5 minutes (they need hours): vs random 14 of 16 (87.5%), vs max-damage 1 of 16. Every other row passes at its tiny count: the snapshot mix 141 of 707 games = 19.9% (target 20% ± 2); the 3 held-out species (Sinistcha, Volcarona, Milotic, seed recorded) appeared 0 times in 1,414 training teams while all 22 trained species appeared; 5.8a's label test 296 of 296 labels right (replayed with Showdown); calibration gap 0.042; no non-finite number; entropy ≥ 2.8 nats; p1's score 46.8% (566 games); 5.9b's names-hidden games really had names hidden (every frame); prediction accuracy 5% → 12.5% beside the most-common-action baseline 4–6%; c9 share 0.32; the curves file written; progress lines every minute.

### `verify phase-5-fullpool 1 --dev` (seed 52133; 2.5 minutes, full pool)

Ran end to end in 3 min: 28 updates; vs random 15 of 16; c9 share 0.14; 5.11's arithmetic on the dev log: 12 updates in the last 60 s × 2 = 24 (checked by hand; a development K is never recorded). 5.10b fails as it must in a development call: no 5.5 attempt has passed, so "the same settings passed both" cannot hold.

### Learner speed-up (5.14) on the merged code, and the learner-speed risk

Identity on the merged code, full model, real Rust-frame positions (information beyond 5.14's dev call): GPU full precision, batch 1,024, 10 updates (seed 52120): fast vs reference 1.8e-7 (statistics), 2.9e-6 (weights), 1.5e-5 (outputs), within 1e-4. Part B's CPU half-precision proof (batch 1,024, 5 updates, seed 52113) was exactly 0.

Speed on the loaded machine (information only; full model, fast trainer, batch 8,192, fp16 autocast on the Mac's GPU, seed 52121):

| Setting | Seconds per update | Samples per second |
|---|---|---|
| As decided, eager (compile off) | 29.6 | 270 |
| With `torch.compile` (the formal profile's setting, B6) | 64.0 | 127 |
| Minibatch 1,024 instead of 512 (changes learning; not adopted) | 35.9 | 224 |
| Part B's reference trainer at the same size (earlier, same kind of load) | 36.5 | 220 |

**The risk, in plain English.** The learner trains on every decision the games make, and the games wait when the learner falls behind. So the whole system can only make about as many decisions per second as the learner can train on. 5.3a needs at least 456 decisions per second with the learner running (0.70 × E₀). Phase 0's learner figure L0 = 651.9 was measured with a stand-in model; the real full model trained here at about 270 positions per second (eager) on a busy machine, and part A measured about 400 per second at a smaller batch. If the quiet machine does not at least double this, 5.3a will fail. The quiet-machine benchmark decides; nothing about learning was changed.

**`torch.compile` was slower, not faster, here** (2.2× slower per update; no recompilation was logged, so it is the compiled code itself on the Mac's GPU). Compile is the user's decision (B6) and stays on in the formal profile. It is flagged for the user: if the quiet-machine benchmark confirms it, turning compile off would be the single largest learner speed-up found, and it does not change the maths. This is a question for the user, not a change.

**Ready benchmark for the quiet machine** (one process, nothing else running):

```
python -m vespasian.bench.learner5 compare --model full5 --device mps --amp --duration 600 --out runs/phase-5/bench
python -m vespasian.bench.learner5 run --trainer fast --model full5 --device mps --amp --compile --duration 600 --out runs/phase-5/bench
python -m vespasian.bench.learner5 run --trainer fast --model full5 --device mps --amp --what-if-minibatch 1024 --duration 600 --out runs/phase-5/bench
python -m vespasian.bench.learner5 identity --model full5 --device mps --updates 20
python -m vespasian.bench.learner5 identity --model full5 --device cpu --amp
```

**Options that would change learning (listed for the user; none was applied):** minibatch 1,024 (estimated 1.3–1.6× from earlier runs, but measured slower here on the busy machine, so unproven); a smaller model at the menu's low end (about 4.5M, about 10%); lower precision beyond fp16 autocast (uncertain on the Mac's GPU); larger batches per update (changes K); building the next batch on a helper thread (training data up to one weight version older; hides the 0.6–0.8 s of decode and collate per update); one PPO pass instead of 2 (frozen, not allowed). Turning `torch.compile` off does not change learning but is a user decision (above).

### What remains for the formal runs (not now)

Only after Phase 3 commits its formal pass (`calc/manifest.json`) and Phase 4's formal run, on a quiet machine:
1. `python -m vespasian.verify phase-5` (formal; includes the full `reg` with the 8-worker tests, 5.14 at formal size, and 5.3/5.4 on Sonnet).
2. `python -m vespasian.verify phase-5-attempt K` (up to 3), then `python -m vespasian.verify phase-5-fullpool K` (up to 3; a changed setting means 5.5 is run again).
3. Write K and the settings that passed both into the run configuration; finish with `--exit-check` after removing `runs/phase-5/`.
Before step 2, the user should see the quiet-machine learner benchmark and answer the `torch.compile` question.

## Changes made by Phase 6's integration step (2026-12-18, on `wip/phase-6`)

Phase 6's integration step (Phase 5 merged into `wip/phase-6`, the league switched to Phase 5's model and trainer) changed two Phase 5 files. Both changes only add things; a Phase 5 run that does not use them behaves exactly as before, and every Phase 5 test still passes unchanged. Details: `docs/verification/phase-6.md`, "Integration with Phase 5"; decisions in `docs/decisions.md`, Phase 6 block.

- **`vespasian/selfplay/learner.py`** (the learner process):
  - an **update limit** (`until`, default none): the learner holds, as if paused, after that many updates; and **counters** of all updates and of skipped ones (a skipped update is one FastPPOTrainer threw away because a value was not a number). The league uses these to train exactly K updates per check and to count skips for its not-a-number guard (6.12).
  - a **command channel** that works only while the learner is held: save the weights and optimiser state to a file (refused if any value is not a finite number), load them (the samples already carried over are dropped, and the weights are published as a new version, so version numbers keep going up), and set or read the learning rate and entropy bonus.
  - `any_size`: lets the full model be built smaller than 4.5M parameters. The league's development runs and tests use the smallest model. The size rule stays on by default.
  - `nan_updates`: a hook that puts a NaN into one return at chosen update numbers. It is used only by Phase 6's 6.12 tests ("a NaN injected into one update"), and is empty in every training run.
- **`vespasian/selfplay/kfix.py`**: `K_PATH = runs/phase-5/k.json`. `verify phase-5` now writes K there through this name (`phase5.K_RECORD = kfix.K_PATH`; same file as before). Phase 6 reads K from the same path. Still open for Phase 5's exit: before `runs/phase-5/` is removed, K must be written into the committed run configuration (step 3 above).
