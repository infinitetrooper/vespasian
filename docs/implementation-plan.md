# Implementation plan

The plan an unattended multi-agent workflow executes to take Vespasian from an empty repository to a **verified, ready-to-launch final training run**. It supersedes the "Build phases" table in [architecture.md](architecture.md). Fixed decisions are in [decisions.md](decisions.md); open ones are in [decisions-needed.md](decisions-needed.md) and referred to here by ID (A1…A15, B1…B8). Values in square brackets, like **[A6: b]**, are the recommended defaults and apply unless the user chose otherwise.

## Rules for every phase

### The loop
1. Write the phase's goals (copy them from this plan into `docs/verification/phase-N.md`).
2. For each goal, write its verification: concrete checks with numbers or expected outputs. This plan gives them; the phase may add checks, never remove or loosen them.
3. Write the tests. They must fail before the code exists.
4. Write the code.
5. Run the verification. Fix and re-run until it passes.
6. Only then: clean up, write the report, commit, move on.

### Standing rules

| Rule | Detail |
|---|---|
| Thresholds are frozen | Never change a threshold, delete a failing test or narrow a test to pass **[A1]**. Thresholds written as "× Phase 0 value" become numbers when the user signs off Phase 0. |
| Failure | Max 3 fix-and-rerun attempts per failing check and a wall-clock cap per phase. **Before stopping, an independent reviewer (a separate agent that didn't write the code or the test) classifies the failing check** as: (1) **flaky/environmental** (a timing blip, a transient process or network glitch): re-run, which doesn't use an attempt, at most twice; (2) **invalid test** (the test itself is wrong, e.g. a bad expected value or a harness bug): fix the test so it checks what this plan intends, at the same threshold, and record the before/after and the reasoning in the phase report; (3) **real failure**: counts as an attempt. Only real failures that exhaust attempts stop the workflow. Then: work to local branch `wip/phase-N`, clean up, write `docs/verification/phase-N-FAILED.md`, **stop** (Phase 8 alone may be skipped) **[A1]**. |
| Cleanup | All generated data lives under a git-ignored `runs/phase-N/`. It's deleted when the phase ends, pass or fail. Each phase's exit check includes "`runs/phase-N/` is gone and `git status` is clean". What stays: code, tests, the report. Named exceptions are listed in the phase. |
| Report | `docs/verification/phase-N.md`: goals, each check with its measured value and pass/fail, commands to reproduce, time taken, attempts used, small decisions made. Numbers are copied into the report before the data is deleted. |
| Commit | One or more commits to `main` once the phase passes: code, tests, report. Never push. |
| Small decisions | Made by the workflow and appended to `docs/decisions.md` under "Made during build" with a one-line reason. |
| User decisions are never changed by the workflow | If anything the user decided (in decisions.md, Sections A–C) turns out too slow, harms training, or can't be built as decided, the workflow **stops and asks the user**. It does not fall back, swap, drop or weaken that decision on its own, even where a fallback was suggested in a recommendation. It writes `docs/verification/phase-N-QUESTION.md` with the measurements, the options and a recommendation, commits it, and stops. (Added 2026-12-14 at the user's request.) |
| Regression | Every phase's exit also requires all earlier phases' fast tests to pass (target: whole fast suite under 5 minutes). |
| One entry point | Each phase provides `verify phase-N` (one command) that runs its checks and writes a machine-readable pass/fail file the report is built from. |
| Tooling | Python with `uv`; Node with `pnpm`, only for the Showdown engine side. |
| Downloads | **Pre-approved by the user (2026-12-13)**: the `pokemon-showdown` repository and Smogon's damage calculator via pnpm; PyTorch and/or MLX and other needed Python packages via uv; usage-stat files from `smogon.com/stats`. Condition: **everything stays inside this project folder.** Python goes into the project's own uv virtual environment (`.venv`), with uv's cache and any uv-installed Python kept in the project (`UV_CACHE_DIR=.cache/uv`, `UV_PYTHON_INSTALL_DIR=.cache/uv-python`). Node packages go into the project's `node_modules`, with the pnpm store in the project (`store-dir=.pnpm-store` in the project's `.npmrc`). Nothing is installed globally. Anything downloaded that turns out not to be needed is deleted when the phase ends; the phase report lists what was downloaded and what was kept. |
| Power | The user keeps the Mac awake and charging; **nothing is built to manage sleep, battery or heat [A12]**. Every measurement logs the power source (`pmset -g batt`) and thermal state, so a number taken on battery can be spotted in the report. |
| Training purity | The learner trains by self-play only. The random and max-damage bots are yardsticks; their games never enter training data. |
| Seeds | Every game is replayable from its logged seed, teams and actions **[A14: b]**. |
| Paired games | Every evaluation between two players (gate checks, yardstick measurements, learning proofs, same-vs-same checks) is played as **team-swapped pairs**: draw a team pair (X, Y), play A-with-X vs B-with-Y, then A-with-Y vs B-with-X, so team strength cancels and only piloting (including team preview) is measured. N games = N/2 distinct team pairs, each played exactly twice with teams swapped, with P1/P2 sides alternated as well. Team pairs come from the same generator and seed schedule as training [A14]. Decided by the user 2026-12-13. |

### End point
The workflow ends when Phase 9 passes and `docs/verification/launch-readiness.md` is complete. **It does not launch the final run.**

### Phase order and budget

Ordered by risk: what could sink the project is tested first.

| # | Phase | Main risk retired | Wall-clock cap |
|---|---|---|---|
| 0 | Data for decisions | Unknowns the user must decide on | 8 h, then **stop for user** |
| 1 | Engine, bridge, action space, yardstick bots | Can't drive Showdown correctly and fast in bulk | 10 h |
| 2 | Learning proof on a thin slice | **Self-play PPO from zero doesn't learn on this machine** | 30 h (3 attempts × 8 h training + build) |
| 3 | Fact calculator | Wrong facts silently teach the model wrong things | 14 h |
| 4 | Team generator and full encoder (closed-sheet ready) | Nonsense teams; silent input bugs; inputs that can't take closed sheets later | 14 h |
| 5 | Full model and PPO in the real setup; second learning proof | The real-size system is too slow or doesn't learn | 44 h (3 attempts × 12 h training + build) |
| 6 | League, gate, yardsticks, plateau | Versioning statistics wrong; old versions stop loading | 14 h |
| 7 | Around-the-clock robustness | A crash, corrupted checkpoint or full disk kills a multi-week run | 10 h |
| 8 | Test page | Low; nothing depends on it | 10 h (skippable) |
| 9 | Soak test and launch readiness | Slow leaks, heat, drift that only show after hours | 14 h (8 h soak) |

Typical total if most things pass first time: 4–6 days of continuous running **[A2: a]**.

---

## Phase 0: data for decisions

**Purpose:** collect what the user needs for Section B of decisions-needed.md. Its only deliverable is a decision report. It builds throwaway measurement scripts, not product code.

**Depends on:** Section A answered. Mains power.

### Investigations

| ID | Question | What to do | How the result is shown to be trustworthy |
|---|---|---|---|
| 0.1 | Does the pinned Showdown run a Champions doubles format here? | Install `pokemon-showdown` at the current commit with pnpm; record the commit hash; list every format whose name contains "champions" with game type, team size, bring/pick counts and rules; play 1,000 random-vs-random games in each doubles candidate. | 1,000 of 1,000 games finish with a winner or draw, 0 crashes, 0 rejected choices. Format list is read from Showdown's own format data, not from the web. |
| 0.2 | Is the usage data enough? (B1, B3, B4) | Download Smogon stats for the last 3 full months for each Champions doubles format: usage tables at all four rating cutoffs, and the detailed per-Pokémon files. Tabulate battles per month; legal Pokémon count; appearances at ranks 1/50/100/150; number of distinct moves, items, abilities, spreads and teammates listed for each top-150 Pokémon; cumulative usage of top 60/80/100/120. Apply the **A3 sufficiency test**. | Usage percentages sum to 600% ± 1% (six per team). Summary table and detailed file agree on every top-100 usage figure within 0.1 points. Month-to-month rank correlation of the top 100 is reported (expect ≥ 0.8; lower is flagged, not failed). File checksums recorded. |
| 0.3 | Which mechanic, and how does it show up? (B2) | Read the format's rules; inspect the choice request a player receives; count mechanic events in the 1,000 games from 0.1; note how stat spreads are represented in Champions. | Rule reading and event counts agree (the mechanic named in the rules is the only one seen in logs). |
| 0.4 | What do open team sheets reveal? (B2) | Enable Showdown's open-team-sheet rule on the format; capture exactly what each player receives about the opponent; compare field by field with decisions.md. | Test on 20 games with known teams: every revealed field matches the true team; spread fields are absent. |
| 0.5 | Real simulator speed (B5) | Random-vs-random and max-damage-vs-random, for 1, 2, 4, 6 and 8 workers, in two driving modes (Showdown's stream interface; direct calls on the battle object). Each cell: 10 s warm-up, then 3 runs of 60 s. Record decisions/s, games/s, decisions and turns per game, share of forced (single-option) decisions, draw and turn-limit rate, memory per worker. | Spread across the 3 runs ≤ 5% of the mean, else re-run after a 5-minute cool-down. Mains power confirmed in the log. No other heavy process running (checked and logged). |
| 0.6 | Sustained speed and heat (B8) | Best configuration from 0.5 for 30 minutes at full load, cool down 10 minutes, then 30 minutes at one reduced load (performance cores only). Log throughput per minute and `pmset -g therm` each minute. | Report the ratio of minutes 26–30 to minutes 1–2 for both. The **sustained** figure is the one every later threshold uses. |
| 0.7 | Bridge cost (B5) | Round-trip a realistic observation-sized message (and action back) between Node workers and one Python process for 2–3 candidate transports, with a do-nothing Python policy. | 1,000,000 messages, 0 lost or corrupted. Report decisions/s versus 0.5 to give overhead. |
| 0.8 | Best fact code path (B7) | For each candidate (simulator's own damage function on a copied battle; Smogon's standalone calculator): does it support the format; sample ≥ 2,000 attacks from real simulated games and compare the predicted set of possible damage values with the damage actually dealt; list every mismatch with its cause; time per calculation; check the live battle's state and random-number state are unchanged after the call. Estimate calculations needed per decision and the resulting cost. | "Actual damage" comes from Showdown's battle log of the same game, so the comparison is against Showdown's own result. Mismatch list is complete (every one of them, not a sample). |
| 0.9 | Framework (B6) | **Already decided: PyTorch, ~5M parameters** ([framework-recommendation.md](framework-recommendation.md)). Nothing to measure; the report just restates it. Do not run or modify `bench/`. | — |
| 0.10 | Combined load (B5) | Run simulator workers, batched inference and training steps **at the same time** for 15 minutes with a synthetic PyTorch model at ~5M (the chosen size; settings as in framework-recommendation.md). Record decisions generated per second and training positions consumed per second. | Total memory stays under 12 GB; no swap growth over 1 GB. Three 5-minute windows agree within 10%. |
| 0.11 | Projections (A7, A8, B5) | From the above compute, per model size: games per day, the number of updates that equals about 2 h of training **[A8]**, minutes per 1,000-game gate check, and whether the learner or the simulator is the bottleneck. | Arithmetic shown in the report so it can be checked by hand. |

### Output: `docs/phase-0-decision-report.md`
- First line: **GO** or **STOP** from the A3 test.
- One section per B1–B8: the data (tables), the options, a recommendation, and what the plan does if the user accepts it.
- A "numbers frozen for later phases" table: pinned Showdown commit; stats month and cutoff; pool list; sustained raw simulator decisions/s (**S₀**); sustained combined-load decisions/s for the chosen size (**E₀**); decisions per game; K in updates.
- Anything surprising that contradicts decisions.md or architecture.md, listed separately.

### Exit criteria
- Every investigation's trust check passed or is reported as inconclusive with the reason.
- Report written and committed with the measurement scripts (`tools/phase0/`).
- **The workflow stops.** It resumes only when the user has answered Section B (recorded in `docs/decisions.md`).

### Cleanup
Downloaded stats files, game logs, timing logs, synthetic checkpoints, any virtual environments created outside the project's own. Kept: scripts, report.

### If it can't finish
An investigation that fails its trust check after 3 attempts is reported as "inconclusive" with what was tried. Phase 0 always ends by stopping for the user, so nothing is skipped silently.

---

## Phase 1: engine, bridge, action space, yardstick bots

**Risk retired:** that Showdown can't be driven in bulk correctly (legal actions exactly right, each side seeing only what it should) and fast enough. Everything else stands on this, so it's first.

**Depends on:** Phase 0 sign-off (B1, B2, B5, B7; A4, A5, A14).

| Goal | Verification (pass/fail) |
|---|---|
| 1.1 Pinned engine runs the chosen format with open team sheets in several workers | 10,000 random-vs-random games: 100% finish, 0 crashes, 0 hangs (per-game watchdog), 0 rejected choices. Commit hash matches Phase 0's. |
| 1.2 Legal-action list is exactly right (**joint** choice over legal pairs of slot actions **[A5]**, team preview as one of 90 combinations). Pair rules enforced: both slots can't switch to the same Pokémon; the mechanic at most once per turn; a slot with no choice (fainted, recharging, locked) contributes its single forced option | (a) Soundness: ≥ 50,000 decisions chosen uniformly from our list, 0 rejected by Showdown. (b) Completeness: at 5,000 sampled decision points, try every syntactically possible choice on a copy of the battle; the accepted set equals our list in 100% of cases. (c) Named scenario tests all pass: preview; forced switch; both slots forced to switch with one Pokémon left; both can't switch to the same Pokémon; mechanic usable once; trapped; move disabled or locked; out of PP; ally targeting; one Pokémon remaining. |
| 1.3 Each side receives only what it's allowed to see | Observation raw data is built only from that player's own view. Test: 200 pairs of games identical except for the opponent's hidden spread give byte-identical data at team preview. Open-sheet fields match the true team in 100% of 1,000 games. |
| 1.4 Games are replayable | Same seed, teams and actions give an identical battle log, 200 of 200 games, including across a process restart. |
| 1.5 Bridge is correct and survives failures | 1,000,000 round trips with 0 lost, duplicated or cross-wired messages (each reply checked against its game ID). Killing a worker mid-game (`kill -9`): its games are discarded, the worker is replaced, play continues within 10 s, no deadlock (10 of 10 trials). |
| 1.6 Yardstick bots exist and behave as specified | Random bot: action frequencies uniform over the legal list (chi-square p > 0.01 on 10,000 decisions at fixed states). Max-damage bot: 20 hand-built positions with a known best-damage answer, 20 of 20 correct. Sanity: random vs random = 50% ± 4% over 1,000 games; max-damage beats random ≥ 80% over 1,000 games; both results unchanged within ± 4% between the two halves of the team-swapped pairs. |
| 1.7 Throughput through the bridge | With a do-nothing Python policy, sustained for 20 minutes: ≥ 0.70 × S₀. Memory growth over the last 15 minutes < 5%. |

**Tests to write first:** scenario tests for 1.2c; the soundness and completeness harnesses (1.2a, b); the hidden-information pair test (1.3); replay test (1.4); bridge echo and kill tests (1.5); bot unit tests (1.6); a throughput benchmark with a threshold (1.7).

**Proof-of-concept runs:** none beyond the game batches above (about 1 h of compute).

**Exit criteria:** all rows pass; report written; commit.

**Cleanup:** all game logs and benchmark output under `runs/phase-1/`.

**If it can't pass:** blocking. Stop per A1. If only 1.7 fails, the report must say whether the shortfall is the simulator, the bridge or heat.

**Note:** the max-damage bot uses the fact code path chosen in B7 in minimal form. It's re-verified and then **frozen as yardstick v1** at the end of Phase 3; any later change bumps its version.

---

## Phase 2: learning proof on a thin slice

**Risk retired:** the project's central bet, that PPO self-play from random weights with only a win/loss reward learns anything on this Mac. This is the earliest point it can be tested: it needs only Phase 1 plus the thinnest possible encoder and model. If this fails, nothing after it matters.

**Depends on:** Phase 1; B6 (framework); A5, A6.

**Deliberately thin:** 8 fixed legal teams built from the most-used sets of the top ~20 Pokémon; raw-state inputs only (no facts yet); a small transformer (about 1–2M parameters); the **real** PPO trainer code, which later phases keep.

| Goal | Verification (pass/fail) |
|---|---|
| 2.1 The model can fit data at all | Trained on 512 fixed examples it reaches ≥ 99% action accuracy and value error (mean squared) ≤ 0.01. |
| 2.2 PPO maths is right | Advantage calculation matches hand-computed values on 5 small cases (to 1e-6). Illegal actions and illegal pairs get probability exactly 0; probabilities over the legal pairs sum to 1 (to 1e-6). Report the largest and median number of legal pairs per decision seen in Phase 1's games. On a toy game with a known best strategy, run through the same trainer, it reaches ≥ 95% of the best possible score within its step budget. |
| 2.3 The pipeline learns in the real engine (diagnostic) | A throwaway run trained **against the random bot** reaches ≥ 80% against it within 60 minutes. This only proves plumbing; its weights are discarded and never used, so the pure-zero self-play decision is untouched. |
| 2.4 **Self-play learns** | One self-play run, ≤ 8 h, evaluated every 30 minutes (400 games per yardstick) and at the end (1,000 games per yardstick as 500 team-swapped pairs). Pass **[A6: b]**: ≥ 90% vs random **and** ≥ 55% vs max-damage. The run may end early once both hold at two evaluations in a row, then confirm on 1,000 games. |
| 2.5 It's improving against itself, not just against bots | Final snapshot beats the snapshot from a quarter of the way through ≥ 55% over 1,000 games. |
| 2.6 Win chance means something | On ≥ 20,000 held-out self-play positions, predicted win chance in 10 bins versus actual result: average gap ≤ 0.08. |
| 2.7 Healthy training | No NaN or infinite values; policy randomness on non-forced decisions stays above 0.1 nats; self-play win rate between seats is 50% ± 4%. |

**Tests to write first:** 2.1 and 2.2 as unit tests; evaluation harness that plays team-swapped pairs (with a test that every team pair appears exactly twice, teams reversed) and a binomial confidence interval; calibration calculation tested on synthetic data with a known answer; the toy game.

**Proof-of-concept runs:** 2.3 (≤ 1 h) and 2.4 (≤ 8 h per attempt, up to 3 attempts).

**Attempt menu** (the only things that may change between attempts, each logged): learning rate; entropy bonus; batch size; passes per batch; advantage smoothing; share of games against frozen earlier snapshots (0–30%); model width. Thresholds, the evaluation method and "self-play only" may not change.

**Exit criteria:** 2.1–2.7 pass; learning curves (win rate vs each yardstick over time) are in the report as a table.

**Cleanup:** all checkpoints, replay buffers, game logs and metrics under `runs/phase-2/`.

**If it can't pass:** blocking, and the most important stop in the plan. The failure report must include the curves for every attempt, which of 2.1–2.3 passed (so the user can tell "broken plumbing" from "self-play too slow"), and the measured decisions per second.

---

## Phase 3: fact calculator

**Risk retired:** a wrong fact (damage range, speed order, KO flag) silently teaches the model something false, and nobody would notice from win rates. Placed right after the learning proof because it's the next-largest source of silent error and because the full encoder (Phase 4) needs it.

**Depends on:** Phase 1; B7 (code path), B4 (pool); pinned Showdown **[A4]**.

**Ground truth is always Showdown's own result:** expected values come from running the pinned simulator (with the random damage roll forced to its lowest and highest), never from numbers typed by hand.

| Goal | Verification (pass/fail) |
|---|---|
| 3.1 Damage ranges are exact when all stats are known | **Scenario suite:** ≥ 150 scenarios, 100% pass, covering at least: held items that change damage; abilities that change damage or immunity; weather; terrain; screens; spread-move reduction; critical hits; same-type bonus including the format's mechanic; burn; stat boosts and drops; ally support effects; multi-hit and fixed-damage moves; type immunities. **Coverage check (automated):** every item, ability and move in the pool that has a damage- or speed-affecting handler in Showdown's data appears in at least one scenario; the check fails listing any that don't. |
| 3.2 Holds on real games, not just hand-picked cases | ≥ 20,000 attacks sampled from random and max-damage games across the whole pool: actual damage lies inside the predicted range in **100%**; the predicted set of possible values equals the simulator's in ≥ 99.9%. Every exception is individually explained in the report; unexplained exceptions fail the goal. |
| 3.3 Ranges for the opponent's hidden spreads are safe | Over ≥ 20,000 samples the range computed without knowing the spread contains the true-spread result in 100%. Median range width reported (information only). |
| 3.4 Speed order | Over ≥ 20,000 turns from real games, predicted order of the Pokémon on the field (true stats known) matches the order they actually moved, within the same priority level and excluding exact ties and random-order effects, in ≥ 99.9%. Named scenarios pass: Tailwind, Trick Room, paralysis, speed items, weather-speed abilities, priority moves. |
| 3.5 Type matchups and KO flags agree with the ranges | "Certain KO" flag set ⇒ the target fainted, in 100% of sampled hits (excluding misses, protection and listed survive-at-1-HP effects, which are themselves tested). "No KO possible" ⇒ target survived, 100%. Type-effectiveness matches Showdown for every attacking type against every pool Pokémon (exhaustive). |
| 3.6 Computing facts never disturbs the game | Battle state and random-number state are identical before and after a fact computation (10,000 checks). 500 games replayed with facts on and off give identical logs. |
| 3.7 Cost is acceptable | Decisions per second with facts on, sustained 10 minutes, ≥ the figure the user accepted under B5/B7 (default: ≥ 0.50 × the Phase 1 figure). |
| 3.8 Max-damage bot rebuilt on the verified calculator and frozen | Phase 1's bot tests still pass; chosen move matches the calculator's highest expected damage in 100% of 5,000 decisions; tagged yardstick v1. |

**Tests to write first:** the scenario suite and coverage check (3.1); the differential harness against simulator logs (3.2–3.5); the purity test (3.6); the cost benchmark (3.7).

**Proof-of-concept runs:** sampled game batches, about 1–2 h of compute.

**Exit criteria:** all rows pass; the report lists scenario count by category, coverage (must be 100%) and every explained exception.

**Cleanup:** sampled games and comparison dumps under `runs/phase-3/`.

**If it can't pass:** blocking. decisions.md requires facts to be rigorously tested; a calculator that's "nearly right" is not accepted. The failure report lists the failing scenarios by cause so the user can decide whether to drop a category of fact or change code path.

---

## Phase 4: team generator and full observation encoder (closed-sheet ready)

**Risk retired:** (a) generated teams are illegal, repetitive or senseless, so self-play learns a fake metagame; (b) encoder bugs, which are silent; (c) an input layout that can't accept closed team sheets later, which decisions.md says must be right from day one.

**Depends on:** Phases 1 and 3; B1, B3, B4; A4.

### Team generator

| Goal | Verification (pass/fail) |
|---|---|
| 4.1 Every team is legal | 100,000 generated teams: 100% accepted by Showdown's own team validator for the format. |
| 4.2 Only pool Pokémon | 0 Pokémon outside the frozen pool list in those 100,000 teams. |
| 4.3 Teams resemble the usage data | Species frequency versus usage stats: rank correlation ≥ 0.90. For each species with ≥ 1,000 samples, the distributions of item, ability and each move differ from the stats by ≤ 0.15 (total variation distance). |
| 4.4 Unusual spreads at the configured share | Share of non-standard spreads = configured value ± 1 point [default 10%]; all still legal. |
| 4.5 Variety and coherence | ≥ 99% of the 100,000 teams are distinct. Average teammate affinity (from the stats' teammate data) of generated teams is higher than that of teams assembled at random from the same sets (p < 0.01). |
| 4.6 Repeatable | Same seed gives the same team, 1,000 of 1,000. |

### Encoder

| Goal | Verification (pass/fail) |
|---|---|
| 4.7 Fixed, versioned layout | A schema file declares every field of the 12 Pokémon tokens, the field token and the facts, with type, range and version. Tensor shapes identical across 100,000 encoded decisions. |
| 4.8 Values are right | ≥ 50 scripted battle positions with hand-written expected values for every field group (HP, status, boosts, item, ability, moves, mechanic state, active/bench/fainted, weather, terrain, Trick Room, Tailwind, screens, turn count, facts): 100% match. |
| 4.9 Nothing malformed | 2,000 random games: 0 NaN or infinite values; every number within its declared range; 0 unknown-vocabulary IDs for anything in the pool. |
| 4.10 Both seats see the same thing | Encoding a position from player 1's side and the mirrored position from player 2's side gives identical tensors (1,000 positions). |
| 4.11 **Markers exist on every opponent detail** | Automated schema check: every opponent-detail field has a paired known/unknown marker; the test fails naming any field without one. |
| 4.12 **Open sheets: always "known"** | Over ≥ 100,000 encoded open-sheet decisions, 100% of markers read "known" and the rules flag reads "open". |
| 4.13 **Revealed-so-far record works** | Scripted checks: a move becomes "revealed" the turn it's used; an item when it activates or is consumed; an ability when it triggers; nothing is revealed early (≥ 15 scenarios, 100%). |
| 4.14 **Closed mode works and doesn't leak** | With the rules flag set to "closed": unrevealed details are marked unknown and carry the unknown value. Leak test: 500 pairs of positions that differ only in an unrevealed opponent item, move or ability encode identically. Shapes equal open mode's. |
| 4.15 Hidden spreads never appear | In both modes, encodings are identical across 500 pairs differing only in the opponent's spread, and opponent stats appear only as ranges. |
| 4.16 Fast enough | Engine + facts + encoder, sustained 10 minutes: ≥ 0.80 × the Phase 3 figure. |

**Tests to write first:** validator batch test, distribution tests and seed test for the generator; schema introspection test (4.11); scripted-position tests (4.8, 4.13); property tests (4.9, 4.10, 4.12); leak tests (4.14, 4.15); benchmark (4.16).

**Proof-of-concept data:** 100,000 teams and about 2,000 games, under 1 h.

**Exit criteria:** all rows pass; schema file committed with a version number.

**Cleanup:** raw downloaded stats, generated teams, encoded samples under `runs/phase-4/`. **Named exception (kept):** one compact table derived from the pinned stats month for the pool (sets, spreads, teammates) with its source checksums. It's an input the generator needs at run time, not generated output.

**If it can't pass:** blocking. If only 4.3 or 4.5 fails because detail is sparse for low-ranked Pokémon, the workflow may switch to the rule-based constructor that decisions.md already allows and retry (counts as an attempt). It doesn't stop to ask about data again **[A3: a]**.

---

## Phase 5: full model and PPO in the real setup; second learning proof

**Risk retired:** that the real-size system (5–10M parameters, full inputs with facts, generated teams, central batched inference) is too slow or doesn't learn, even though the thin slice did. This is the check that **a small self-play run actually learns in our real setup**.

**Depends on:** Phases 2, 3, 4; B5 (size), B6 (framework); A5, A6.

| Goal | Verification (pass/fail) |
|---|---|
| 5.1 Model as specified | Parameter count within the size chosen in B5 (inside 5–10M unless the user decided otherwise). Policy and value outputs present under those names. Forward and backward pass unit tests; joint policy over legal action pairs **[A5]** with masking exact (illegal pairs probability 0); preview head outputs 90 options. |
| 5.2 Batched inference is correct | Output for a position is the same alone or inside a batch of 512 (difference ≤ 1e-4, or ≤ 1e-2 at half precision). No reply ever goes to the wrong game (1,000,000 requests, each checked by ID). |
| 5.3 End-to-end speed with the learner running | Sustained 30 minutes: decisions per second ≥ 0.70 × E₀. Memory < 12 GB and flat (growth < 5% over the last 20 minutes). |
| 5.4 Accepts closed-sheet inputs | A 10-minute training run with the rules flag "closed" and unrevealed details marked unknown runs with finite losses and unchanged shapes. (Proves readiness only; says nothing about closed-sheet strength.) |
| 5.5 **Self-play learns in the real setup** | Reduced pool (top ~25 Pokémon, teams from the real generator), full encoder with facts, full-size model, self-play with frozen earlier snapshots. ≤ 12 h. Final evaluation 1,000 games per yardstick as 500 team-swapped pairs. Pass **[A6: b]**: ≥ 95% vs random **and** ≥ 65% vs max-damage (yardstick v1). |
| 5.6 Improving against itself | Final snapshot beats the quarter-way snapshot ≥ 55% over 1,000 games. |
| 5.7 Calibration and health | Same as 2.6 and 2.7 (calibration gap ≤ 0.08; no NaN; policy randomness > 0.1 nats; seat balance 50% ± 4%). |

**Tests to write first:** model unit tests (5.1); batch-equivalence and routing tests (5.2); throughput benchmark with threshold (5.3); closed-mode smoke test (5.4); evaluation harness reused from Phase 2.

**Proof-of-concept runs:** 5.3 (30 min), 5.4 (10 min), 5.5 (≤ 12 h per attempt, up to 3 attempts, same attempt menu as Phase 2 plus model depth within the chosen size).

**Exit criteria:** all rows pass; learning curves in the report; the hyperparameters that passed are written to the run configuration used from here on.

**Cleanup:** everything under `runs/phase-5/` (checkpoints, buffers, logs).

**If it can't pass:** blocking. The failure report compares against Phase 2's curves at equal numbers of games, so the user can see whether the full setup learns more slowly per game (an input or model problem) or only per hour (a throughput problem).

---

## Phase 6: league, gate, yardsticks, plateau

**Risk retired:** versions promoted or rejected for the wrong reasons; old versions that can't be loaded and played months later; the stop rule firing wrongly. Lower risk than learning itself because it's mostly bookkeeping and statistics, but errors here corrupt every result of the long run.

**Depends on:** Phase 5; A7, A8, A9, A10, A13.

| Goal | Verification (pass/fail) |
|---|---|
| 6.1 Gate rule is implemented exactly | Unit tests at the boundaries over 1,000 games: 549.5 wins vs best fails, 550 passes; 449.5 vs an older version fails, 450 passes; draws count as half; every check is 500 team-swapped pairs (test: each team pair appears exactly twice with teams reversed and P1/P2 alternated); older-version selection follows **[A7: b]** for league sizes 1, 2, 11 and 40. |
| 6.2 **Gate statistics behave as intended** | Simulation with coin-flip players of known strength, 100,000 trials each: at a true 50% the challenger is promoted in ≤ 0.2% of checks; at 55%, in 45–55%; at 60%, in ≥ 99.9%. Margin of error at 1,000 games confirmed as ± 3.1% (95%). |
| 6.3 Same-versus-same on the real engine | One checkpoint against itself, 5 checks of 1,000 games: every result within 46–54%; never promoted. |
| 6.4 **League compatibility** | Each stored version carries: schema version, model configuration, Showdown commit, yardstick version, training step. A saved version loaded in a fresh process reproduces its outputs on 100 fixed positions (difference ≤ 1e-5). Loading a version with a mismatched schema fails with a clear message rather than playing wrongly. A tiny "golden" version file is committed as a test fixture and must load and play a full game in every later phase. |
| 6.5 Opponent mix is as configured | Over 10,000 sampled games the shares match **[A10: c, 80% self / 20% past]** within ± 2 points; with weighting on, harder opponents are drawn more often (monotone in measured win rate). Only the learner's side of games against frozen opponents enters training data (asserted). Frozen opponents' weights are byte-identical before and after 100 updates. |
| 6.6 Yardsticks are logged and kept out of training | Every snapshot gets two logged results (random, max-damage v1). 0 yardstick games in training data (asserted in code and tested). |
| 6.7 Plateau rule | Fed scripted gate outcomes: stops after exactly **[A9: 12]** consecutive failures; resets on promotion; the count survives a restart; on stop the run halts cleanly and remains resumable. |
| 6.8 **The whole loop works end to end** | A ≤ 3 h run on the reduced pool from random weights with a shortened K (a check about every 15 minutes): ≥ 3 promotions (V1, V2, V3); each has a complete record (games, win rates vs best and vs older versions, yardstick results); version numbers have no gaps or duplicates; win rate vs random is higher at V3 than at V0. |
| 6.9 Gate cost | Measured time per check at league sizes 1, 11 and 40 (extra versions made by copying). At the K from **[A8]**, checks take ≤ 10% of total time. |

**Tests to write first:** boundary tests (6.1); the simulation (6.2); save/load/mismatch tests and the golden fixture (6.4); sampler tests (6.5); plateau state-machine tests (6.7).

**Proof-of-concept runs:** 6.3 (about 10 min), 6.8 (≤ 3 h).

**Exit criteria:** all rows pass.

**Cleanup:** everything under `runs/phase-6/`. **Named exception (kept):** the tiny golden version fixture in the test folder (well under 1 MB).

**If it can't pass:** blocking. If only the weighted opponent choice in 6.5 fails, fall back to uniform choice **[A10: b]** and log it; that isn't a phase failure.

---

## Phase 7: around-the-clock robustness

**Risk retired:** a multi-week run dying from a crash, a corrupted checkpoint or a full disk. (Sleep, battery and heat are handled by the user, not built **[A12]**.) Lower than the earlier risks because the techniques are well known, but it has to be proven before the soak test, which depends on it.

**Depends on:** Phase 6; A11, A13, A14.

| Goal | Verification (pass/fail) |
|---|---|
| 7.1 Checkpoints can't be corrupted | `kill -9` at random moments during checkpoint writing, 20 trials: every restart loads a valid checkpoint (checksum verified). The last 3 rolling checkpoints are kept. |
| 7.2 **Resume restores everything** | Run 50 updates, kill, resume: model, optimiser state, update count, league, gate history, plateau count, opponent-choice statistics, yardstick history and run configuration hash all restored (compared field by field). Work lost ≤ one checkpoint interval **[A11: 10 min]**. No duplicated or skipped version numbers. Metrics continue without a gap in step numbers. |
| 7.3 Any process can die | `kill -9` of each in turn (a Node worker, the inference process, the trainer, and the gate runner mid-check): automatic recovery within 60 s, 5 of 5 trials each. An interrupted gate check restarts from zero; no game is counted twice. |
| 7.4 Supervisor behaves | Restarts with back-off; after 5 crashes in 10 minutes it stops and writes an alert file (tested with a deliberately crashing child). |
| 7.6 Throughput alert | A throughput drop below 50% of the rolling norm for 15 minutes raises a logged alert, visible in `status` (monitoring only; nothing is paused or changed). |
| 7.7 Disk policy | Simulated 50 snapshots with 10 promotions: exactly the files in **[A13]** remain. Injected "project disk use ≥ 50 GB" (the cap): clean pause, resumable. Measured disk growth per training hour is in the report, with a projection of how long the 50 GB cap lasts. |
| 7.8 Monitoring | After a 15-minute run every series has data: gate results, yardstick win rates, losses, decisions per second, games per day, memory, thermal reading. A one-screen `status` command prints the current version, last gate result, plateau count, throughput and any alert. |
| 7.9 One frozen run configuration | A single configuration file drives the run; its hash is stamped into every checkpoint; resuming with a different hash is refused unless explicitly overridden. |
| 7.10 Reboot helper provided, not installed | A launchd agent file and a one-line install command exist and pass a syntax check (`plutil -lint`). Nothing is installed **[A11]**. |

**Tests to write first:** kill-during-write test; resume field-comparison test; kill matrix; supervisor back-off test; injected disk-cap guard; throughput-alert test; retention test; monitoring smoke test.

**Proof-of-concept runs:** short runs of minutes each; about 2 h in total.

**Exit criteria:** all rows pass.

**Cleanup:** everything under `runs/phase-7/`; confirm no stray worker processes remain (`pgrep` returns nothing).

**If it can't pass:** blocking; the soak test is meaningless without it.

---

## Phase 8: test page

**Risk retired:** little; it's ordinary application work and nothing else depends on it. It sits here so it can't delay the risky phases. It's still required by decisions.md, so it's built before the plan ends.

**Depends on:** Phases 4, 5 and 6 (team validation, inference, loading a version). Scope per **[A15: b]**.

| Goal | Verification (pass/fail) |
|---|---|
| 8.1 Save your own team | Pasting a team in Showdown's export format: a legal team is saved and survives a server restart; an illegal one is rejected with the validator's message (10 legal and 10 illegal fixtures, 20 of 20 correct). |
| 8.2 Play a full game against the model | Automated browser test: 20 complete games (preview, both slots, targets, switches, mechanic, forced switches) played by a scripted clicker to a result, 0 errors. The model's side gets a fresh random team from the generator each game. Open sheets shown to the human. |
| 8.3 Only legal actions are offered | In those games, 0 choices rejected by the engine. |
| 8.4 The page uses the training path | For 200 positions, the inputs the page sends to the model are identical to what the training encoder produces for the same position. |
| 8.5 Win chance is shown | The model's predicted win chance appears each turn and equals the value output for that position (checked in the browser test). |
| 8.6 Any league version can be chosen | Works with V0 (random weights) and with the golden fixture from Phase 6. |
| 8.7 Responsive | Model reply within 1 s at the 95th percentile. |

**Tests to write first:** the browser end-to-end test, team fixtures, the input-equality test.

**Proof-of-concept runs:** none.

**Exit criteria:** all rows pass. The page is local only (bound to `localhost`).

**Cleanup:** saved test teams, browser test artefacts, any downloaded browser binaries outside the project.

**If it can't pass:** **skippable [A1: c]**. Write `phase-8-FAILED.md`, park the work on `wip/phase-8`, continue to Phase 9, and list it as an open item in the launch-readiness report.

---

## Phase 9: soak test and launch readiness

**Risk retired:** problems that only appear after hours: memory leaks, heat-driven slowdown on a fanless Mac, disk growth, drift, rare crashes. Last because it needs the finished system and its exact final configuration.

**Depends on:** Phases 1–7 passed (Phase 8 passed or formally skipped).

**The soak:** the **exact production configuration** (full top-~100 pool, full-size model, league, gate at the real K, supervisor, guards) from random weights for **8 h continuous [A2]**, on mains. Sampled every minute: throughput, memory per process, swap, `pmset -g therm`, disk.

| Goal | Verification (pass/fail) |
|---|---|
| 9.1 Stays up | 0 unrecovered failures. Unplanned supervisor restarts ≤ 2, each explained in the report. |
| 9.2 Throughput holds | Mean decisions/s in the final hour ≥ 85% of hour 2's; no single hour below 75% of hour 2's. Hour 2's mean ≥ 0.70 × E₀. |
| 9.3 No memory leak | Total memory growth over the last 6 h < 50 MB per hour (fitted slope); peak < 12 GB; swap growth < 1 GB; memory pressure never "critical". |
| 9.4 Heat | Thermal reading logged every minute; minimum reported speed limit recorded. Pass/fail is by 9.2 (throttling is expected on this machine; collapse is not). |
| 9.5 Disk | Growth matches Phase 7's measured rate within ± 25%; 30-day projection stays under 25 GB (half the 50 GB cap **[A13]**). |
| 9.6 Recovery under real load | One planned `kill -9` of the trainer at about hour 4 and one of a Node worker during a gate check: both recover automatically; work lost ≤ 10 minutes; counters consistent afterwards. |
| 9.7 Gate and league live | ≥ 3 gate checks completed with full records; at least V1 promoted over V0; yardstick results logged for every snapshot. |
| 9.8 It's learning on the full pool | Win rate vs random at the end of the soak ≥ 70% (1,000 games). A weak bar on purpose: the soak proves stability, Phase 5 proved learning. |
| 9.9 Projection for the final run | Report states measured games per day, gate checks per day, time per check, and disk per day. |
| 9.10 Clean start for the real run | After cleanup: no checkpoints, league or logs from any phase remain; the final run's configuration file and its hash are committed; a dry-run of the launch command validates the configuration and exits without training. |

**Tests to write first:** the soak monitor and its pass/fail analysis (tested on synthetic logs containing a planted leak and a planted slowdown, both of which it must flag).

**Proof-of-concept runs:** the 8 h soak. A failed soak is re-run in full after the fix (up to 3 attempts).

**Exit criteria:** all rows pass; `docs/verification/phase-9.md` and `docs/verification/launch-readiness.md` committed.

**Cleanup:** everything under `runs/`; confirm no leftover processes. The final run starts from fresh random weights, not from the soak.

**If it can't pass:** blocking. Report which of 9.1–9.8 failed with the minute-by-minute data summarised in a table.

---

## Launch-readiness checklist

Written to `docs/verification/launch-readiness.md` with a link to the evidence for each line. Every box must be ticked (or, for the test page only, marked "skipped, see report").

**Decisions**
- [ ] Section A and Section B answers are recorded in `docs/decisions.md`
- [ ] "Made during build" section lists every small decision
- [ ] Showdown commit and usage-stats month are pinned and recorded **[A4]**

**Correctness**
- [ ] Legal-action list sound and complete (Phase 1)
- [ ] Each side sees only its own allowed information (Phases 1, 4)
- [ ] Fact suite 100% pass, 100% pool coverage, every exception explained (Phase 3)
- [ ] All generated teams legal and usage-like (Phase 4)
- [ ] Closed-sheet readiness: markers on every opponent detail, always "known" under open sheets, rules flag present, closed mode leak-free, model accepts closed inputs (Phases 4, 5)
- [ ] Yardstick bots frozen at v1 and never used in training (Phases 3, 6)

**Learning**
- [ ] Thin-slice learning proof passed (Phase 2)
- [ ] Real-setup learning proof passed (Phase 5)
- [ ] Win chance calibrated (Phases 2, 5)

**Versioning**
- [ ] Gate rule exact at the boundaries; statistics as intended; same-vs-same never promotes (Phase 6)
- [ ] Stored versions reload identically; mismatches refused; golden fixture loads (Phase 6)
- [ ] Opponent mix as configured; plateau rule correct and resumable (Phase 6)

**Operations**
- [ ] Checkpoint and resume proven under kills (Phase 7)
- [ ] Disk cap guard (50 GB) and retention working (Phase 7)
- [ ] Monitoring and `status` command working (Phase 7)
- [ ] 8-hour soak passed: throughput, memory, disk, recovery (Phase 9)

**Ready to launch**
- [ ] All fast tests pass on `main`; `git status` clean; nothing pushed
- [ ] `runs/` is empty; no leftover processes
- [ ] Final run configuration committed with its hash; launch command dry-run passes
- [ ] Projected games per day, checks per day and disk per day stated
- [ ] Test page passed, or skipped with a report
- [ ] Mac on mains, lid open, automatic update restarts off (user)
- [ ] The exact launch command and the stop/resume/status commands are written at the top of the report

**The workflow stops here. Launching the final run is the user's step.**
