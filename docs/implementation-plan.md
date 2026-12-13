# Implementation plan

The plan an unattended multi-agent workflow executes to take Vespasian from an empty repository to a **verified, ready-to-launch final training run**. [architecture.md](architecture.md) describes the system this plan builds. Every decision is in [decisions.md](decisions.md); the options behind each are in [decisions-needed.md](decisions-needed.md). Decisions are referred to here by ID in square brackets, like **[A6]** or **[C11]**. Sections A and C, B1–B4 and B6 are decided by a direct answer, and **B5, B7 and B8 by rules** the user fixed on 2026-12-14. One question is still waiting for the user (check 4.5, see "Waiting for the user" just below). The workflow applies those three rules itself when Phase 0 finishes (see "Rules applied when Phase 0 finishes") and **continues into Phase 1 without waiting for sign-off [After Phase 0]**. Where the plan says "per B5", "per B7" or "per B8" it means the result of applying that rule.

Last brought in line with decisions.md on 2026-12-14 (all of A1–A15, B1–B8, C1–C26, and the two Open-table rules "Phase time limits" and "After Phase 0").

## Waiting for the user

One thing in this plan can't be settled from decisions.md. It doesn't block Phases 0–3, but an unattended run will most likely stop in Phase 4 unless it is answered first.

| Item | What is needed |
|---|---|
| **Check 4.5 (variety and coherence)** | It was written for the stats-based sampler that **[C15]** replaced, and **[C18]** neither confirmed nor rewrote it. With 30% of teams drawn from 100 fixed archetype teams its "≥ 99% distinct" half can't pass unless spreads count as a difference, and its teammate-affinity half will probably fail on Showdown's random generator. The workflow may not loosen it. The three options are in the flagged note in Phase 4. |

Separately, every value the workflow had to pick because a decision's wording left it open is listed under "Workflow readings of a decision" below. Those don't stop the build; the user may overrule any of them.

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
| Thresholds are frozen | Never change a threshold, delete a failing test or narrow a test to pass **[A1]**. Thresholds written as "× Phase 0 value" become numbers the moment Phase 0 finishes and its rules are applied; no sign-off is waited for **[After Phase 0]**. |
| Failure | Max 3 fix-and-rerun attempts per failing check and a wall-clock cap per phase. **Before stopping, an independent reviewer (a separate agent that didn't write the code or the test) classifies the failing check** as: (1) **flaky/environmental** (a timing blip, a transient process or network glitch): re-run, which doesn't use an attempt, at most twice; (2) **invalid test** (the test itself is wrong, e.g. a bad expected value or a harness bug): fix the test so it checks what this plan intends, at the same threshold, and record the before/after and the reasoning in the phase report; (3) **real failure**: counts as an attempt. Only real failures that exhaust attempts stop the workflow. Then: work to local branch `wip/phase-N`, clean up, write `docs/verification/phase-N-FAILED.md`, **stop** (Phase 8 alone may be skipped) **[A1]**. |
| User decisions are never changed by the workflow | If anything the user decided (in decisions.md, Sections A–C) turns out too slow, harms training, or can't be built as decided, the workflow **stops and asks the user**. It does not fall back, swap, drop or weaken that decision on its own, even where a fallback was suggested in a recommendation. It writes `docs/verification/phase-N-QUESTION.md` with the measurements, the options and a recommendation, commits it, and stops. (Added 2026-12-14 at the user's request.) |
| When the workflow stops | Only in these cases: (1) the A3 data test reads STOP (Phase 0; it is applied to the pool list built by the C13 rule, so there is no later stop for data **[A3]**); (2) the B7 rule finds neither fact code path clean, or a measurement a rule needs (0.6, 0.8, 0.10) is inconclusive, so the rule can't be applied (Phase 0); (3) a real failure uses up its attempts or the phase's time cap **[A1]**; (4) a user decision can't be built as decided, is too slow or harms training (the rule above; this covers every "stops and asks" written in a phase, such as the speed floor **[C10, C18]**, the 1% 'not computed' limit **[C12]**, the narrowing check **[C11]**, the opponent-prediction trigger **[C9]**, a missing embedding model **[C5]** and the flagged check 4.5); (5) Phase 9 has passed. **It does not stop after Phase 0 for sign-off [After Phase 0].** |
| Cleanup | All generated data lives under a git-ignored `runs/phase-N/`. It's deleted when the phase ends, pass or fail. Each phase's exit check includes "`runs/phase-N/` is gone and `git status` is clean". What stays: code, tests, the report. Named exceptions are listed in the phase. No trained model from the build is kept, not even as a preview **[C25]**. |
| Report | `docs/verification/phase-N.md`: goals, each check with its measured value and pass/fail, commands to reproduce, time taken, attempts used, small decisions made. Numbers are copied into the report before the data is deleted. |
| Commit | One or more commits to `main` once the phase passes: code, tests, report. Never push. |
| Small decisions | Made by the workflow and appended to `docs/decisions.md` under "Made during build" with a one-line reason. The defaults already agreed are listed under "Defaults the workflow applies" below. |
| Regression | Every phase's exit also requires all earlier phases' fast tests to pass (target: whole fast suite under 5 minutes). |
| One entry point | Each phase provides `verify phase-N` (one command) that runs its checks and writes a machine-readable pass/fail file the report is built from. |
| Tooling | Python with `uv`; Node with `pnpm`, only for the Showdown engine side. PyTorch on the Mac's GPU (MPS), fp16 mixed precision and `torch.compile` **[B6]**. |
| Downloads | **Pre-approved by the user (2026-12-13)**: the `pokemon-showdown` repository and (only if the B7 rule picks it, check 0.14) Smogon's damage calculator via pnpm; PyTorch and other needed Python packages via uv; usage-stat files from `smogon.com/stats`. Condition: **everything stays inside this project folder.** Python goes into the project's own uv virtual environment (`.venv`), with uv's cache and any uv-installed Python kept in the project (`UV_CACHE_DIR=.cache/uv`, `UV_PYTHON_INSTALL_DIR=.cache/uv-python`). Node packages go into the project's `node_modules`, with the pnpm store in the project (`store-dir=.pnpm-store` in the project's `.npmrc`). Nothing is installed globally. Anything downloaded that turns out not to be needed is deleted when the phase ends; the phase report lists what was downloaded and what was kept. The Ollama embedding model used once in Phase 4 **[C5]** is the copy already on this Mac; the workflow doesn't download or replace it. |
| Format and rules | Every game in every phase is a single game (Bo1) of Champions VGC doubles under **Reg M-D rules** (same mechanics as Reg M-C, with the M-C item bans lifted) **[B1, C15]**. In the pinned Showdown that is the format `gen9championsvgc2026regmd`; the format id is a fixed setting, asserted wherever games are played or teams validated (checks 1.1, 4.1, 9.11). The Pokémon pool and all usage data stay Reg M-C's (rating cutoff 1500, Sep–Nov 2026 blend) **[B3, B4]**. Open team sheets are on, and a filter in the bridge removes the opponent's nature from the sheet, so a spread (Stat Points **and** nature) stays hidden **[B2]**. The only battle mechanic is Mega Evolution. Showdown commit and stats are pinned **[A4]**. |
| Operating point, workers, transport | From Phase 1 on, every run uses the operating point chosen by the B8 rule (all cores, or performance cores only), and the worker count and transport chosen by the B5 rule, exactly as recorded when Phase 0 finished (checks 0.12, 0.13). PPO always makes **2 passes per batch [B5]**. None of these is a tunable. |
| How a game ends | 150-turn cap. A capped game or an engine tie is a **draw worth 0.5 to both sides**, in training and in every count of results. The discount is **fixed at 1** and is not a tunable, so the value output stays a true win chance. The draw and cap rate is logged; above 1% of games it raises an alert, not a stop **[C2]**. |
| How moves are chosen | **Training:** the learner samples from its full probabilities. **Everywhere else** (gate checks, learning proofs, yardstick games, rating games, final tests, the test page, and frozen league opponents inside training games): **trimmed sampling**: drop every option whose probability is under 5% of the favourite's, rescale, then sample. The top-choice win rate against the two bots is also logged, as information only **[C4]**. |
| Legal actions | The action list is built only from what the player is shown. If Showdown answers a choice with `[Unavailable choice]`, that is new information: the list is updated and the player chooses again. Such refusals are counted, never treated as errors **[C1]**. |
| Power, alerts, backup | The user keeps the Mac awake and charging. **Nothing is built for sleep, battery, heat, notifications or backup**: no keep-awake command; stops and alerts are written as files and shown in `status` only **[A12, C26]**. Every measurement logs the power source (`pmset -g batt`) and thermal state, so a number taken on battery can be spotted in the report. |
| Training purity | The learner trains by self-play only (against itself and frozen past versions). Reward is win/loss only (draw 0.5). The random and max-damage bots are yardsticks; their games never enter training data. The only side task is predicting the opponent's action **[C9]**; it never picks moves. |
| Seeds | Every game is replayable from its logged seed, teams and each player's choices **[A14]**. Gate, yardstick, rating and final-test games draw their seeds and team pairs from fixed schedules derived from the run seed (verified in check 6.15); test-page games log their seed. Training isn't bit-for-bit repeatable. |
| No look-ahead | Wherever the model plays (training, gate, yardstick, rating and final-test games, the test page), its action comes **straight from one forward pass of the model**. No search is built and no battle is ever stepped forward to choose an action (decisions.md, "Look-ahead at decision time: none"; verified in check 5.12). The fact calculator's own damage calculations are inputs, not look-ahead. |
| Paired games | Every evaluation between two players (gate checks, yardstick measurements, learning proofs, rating games, same-vs-same checks) is played as **team-swapped pairs**: draw a team pair (X, Y), play A-with-X vs B-with-Y, then A-with-Y vs B-with-X, so team strength cancels and only piloting (including team preview) is measured. N games = N/2 distinct team pairs, each played exactly twice with teams swapped, with P1/P2 sides alternated as well. Draws count half. Team pairs come from the same generator as training **[A7, A14]**. |

### Defaults the workflow applies

This section has three parts. First, the **agreed defaults** from decisions-needed.md ("Small decisions the workflow will take"), kept where they still fit the decisions. Second, the **workflow readings**: values and interpretations the workflow chose itself because a decision's wording left them open. These were not agreed by the user and are listed for the user in the launch-readiness report. Third, the defaults that were **dropped**. Everything is logged under "Made during build" when first used.

#### Agreed defaults

**Engine and games**
- Replays are logged as seed, validated teams and each player's own choice strings, including refused choices **[C1]**. The protocol log is kept in sampled game logs, and a `replay <game-id>` command prints one.
- Open sheets are switched on by the custom-rule route; battles always get the validator-processed teams; the nature filter sits in the bridge **[B2]**.
- No timer anywhere. The model can't forfeit. A test-page game the user quits isn't recorded as a result.
- A decision with only one legal option is answered without calling the model and is left out of policy training and the randomness checks.
- A crashed, hung or cut-off game is discarded whole, replaced and logged; alert above 0.1% of games.
- Team slot order and move order are shuffled each game, and bench and move slots carry no position.
- When the model plays itself, both seats' experience is used; against frozen versions, only the learner's seat.
- Phase 2's 8 fixed teams: the most common item, ability, moves and spread of top-20 pool Pokémon, each team with a Mega Stone holder; evaluation cycles through all team pairings evenly, still team-swapped.

**Facts and encoder**
- Damage ranges exclude critical hits (with a flag where a crit is guaranteed); multi-hit moves give lowest and highest totals; KO flags account for known survive-at-1-HP effects. There are no "what if my partner does X" facts; the only what-if facts are the bench and Mega ones in **[C10]**.
- A Mega Stone holder's token carries its Mega form's types, stats and ability before it Mega Evolves, plus a "Mega still available" flag for each side.
- Each opponent Pokémon has a status: seen on the field, known to be brought, not yet seen. Your own two left behind are marked "not brought". A possibly disguised Pokémon (Illusion) is encoded as the player sees it, and facts against it read 'not computed' **[C12]**.
- Own HP is exact; opponent HP is the percentage Showdown shows. The model is never told which league version it's facing.

**Training**
- The value output is one number between 0 and 1 **[C8]**. Starting PPO settings: learning rate 3e-4, clip 0.2, exploration bonus 0.01, advantage smoothing 0.95; tuned only within the attempt menu. PPO passes per batch is **2, fixed by [B5]**, and is not on the menu. Discount is not a setting **[C2]**. The share of training games against past versions is **20% [A10]**; see the attempt menu in Phase 2 for the one place it may vary.
- The model is "about 5M parameters (4.5–5.5M)" **[B6]**; B5 covers only worker count, transport and PPO passes.
- Phase 5's reduced pool is exactly the top 25 species of the frozen pool.
- Past opponents are weighted by (1 − the learner's win rate against them) squared, with a floor so none is forgotten; at most 4 past versions loaded at once.
- Gate checks use fresh team pairs each time; yardstick and rating games use one fixed set of team pairs for the whole run (verified in check 6.15 **[A14]**).
- The same health measures as 2.7 are logged during the final run and raise alerts only.

**Versions, disk and operations**
- A stored version holds full-precision weights and the 6.4 details, plus software stamps. Optimiser state is kept for the current best **[C22]** and the rolling checkpoints.
- The 50 GB cap counts the whole project folder. The run also pauses cleanly if the Mac's free disk falls under 10 GB.
- Package lock files are hashed into the run configuration. An explicit override starts a new numbered segment in the run history; continuing after a plateau resets the failed-check count and logs it.
- The plateau summary states why it stopped, days and games, the version list, rating and yardstick tables, the last 12 gate results with the rule each failed, speed, disk, a round-robin among the newest 8 versions, the commands to play, resume or continue, and the possible next steps (resume with smaller steps, a 10M model, a closed-sheet run) with the evidence for each.
- "The model" means the latest promoted version; the test page preselects it and any version can be picked.
- The final run lives in git-ignored `runs/final/` and starts from fresh random weights with a fixed seed.

**Test page**
- Shows "Model thinks it wins X%" each turn, including at preview. It can run while training continues (its model runs on the CPU), and the 1-second reply check is also measured under training load.
- The user's games are saved for review in their own folder and never enter training.
- Out for the first run: choosing the model's team, advice for the user's side, explanations of its choices, sprites, per-option win chances **[C8]**, the opponent-action prediction **[C9]**, and the model's odds for each of its options (see the readings table).

#### Workflow readings of a decision (not agreed by the user; logged; the user may overrule any of them)

Places where a decision's wording leaves a choice or a number open and the workflow has taken one. **None of these was agreed by the user.** Each is logged under "Made during build" the first time it is used and is listed in the launch-readiness report. None lowers a pass mark.

| Reading | Decision | What the workflow does, and why |
|---|---|---|
| The 70/30 split is drawn **per team** | **[C15]** says "70% of games" | Each team is drawn independently: 70% random part, 30% archetype part. So about 49% of games are random against random, 42% mixed and 9% archetype against archetype. A game has two teams and the decision doesn't say how a "random game" pairs them; drawing per team keeps both sources at their decided share of everything the model sees. |
| Reduced-pool runs may have no archetype part | **[C15]**, for the build-only reduced-pool runs 5.5 and 6.8 | Archetype teams are used in a reduced-pool run only if they consist entirely of the reduced list. If fewer than 10 fit, every team in that run comes from the random part (4.19). The full pool always uses the full 70/30 mix; the archetype part's first use in training is then the full-pool check 5.10, and it is exercised again in the soak. |
| 1,000 rating games against **each** reference version | **[C23]** says "1,000 games against 3 fixed reference versions" | Up to 3,000 rating games per promotion (1,000 against each of V0, V5 and V15 that exists). Their time is measured in 6.9. |
| One joint rating, refreshed at every promotion | **[C23]** | The rating is fitted over all stored gate and reference results together, and every version's number is refreshed at each promotion, so all versions sit on one scale even though early versions met fewer references. No earlier version plays extra games when V5 or V15 becomes a reference. Each stored rating records which references existed when it was computed. |
| Phase 2's proof is measured against the Phase 1 build of the max-damage bot | **[A6, C3]** | The bot is verified and frozen as yardstick v1 only at the end of Phase 3, after the calculator is verified. Phase 2's ≥ 55% is measured against the Phase 1 build and is not re-run. Phase 5's proof, and everything after it, is measured against the frozen v1. |
| When opponent prediction "appears to harm learning" | **[C9]** | Judged once after each failed learning-proof attempt, from logged numbers only: if the prediction loss supplied more than 50% of the gradient reaching the shared layers, averaged over the attempt, the workflow stops and asks before the next attempt. See Phase 2, "If it can't pass". |
| "Equally likely" species has a measurable band | **[C15]** | Check 4.3(f): in the random part no pool species appears less than half or more than twice as often as an equal share. Showdown's generator has its own team-building rules (one Mega per team, no duplicate species), so exact equality isn't expected. |
| The B8 rule is applied before the B5 measurement | **[B5, B8]** | If 0.10 has not yet run, the operating point is chosen first (0.12) and the combined-load test 0.10 is then run at that operating point, so the worker count B5 picks is one that the chosen operating point can actually run. |
| Final PPO settings must have passed both proofs | **[A6, C19]** | If a retry of the full-pool check 5.10 changes a setting, the learning proof 5.5 is run again with it. Only settings that passed both go into the final run configuration. |
| The A3 test is applied to the pool list built by the C13 rule, inside Phase 0 | **[A3, B4, C13]** | Phase 0 began before C13 was decided. Before Phase 0 finishes, the pool list is built by the C13 rule (0.2) and the A3 floor (the 100th entry has ≥ 2,000 team appearances) is tested on that list. So Phase 0 stays the only stop point for data. Check 1.9 only re-verifies that the code reproduces the frozen list. |
| Opponent-prediction loss weight is **0.1** | **[C9]** says "small weight" | Fixed before Phase 2's first attempt and never changed by the workflow. Policy and value losses have weight 1. |
| Names are hidden in **25%** of training games | **[C5]** says "a share of training games" | Fixed before Phase 4; checked in 4.24. |
| The three reference versions are **V0, V5 and V15** | **[C23]** says "3 fixed reference versions" | Each is fixed the moment it is promoted; until one exists the rating uses those that do. Spread out so the scale has an anchor at the start and two further up. |
| Top-choice win rates are measured at each learning proof's final evaluation and at each promotion | **[C4]** says "logged as information only" | The decision doesn't say how often. |
| "Rarely seen in training" means **under 1 in 10,000 team slots** | **[C24]** | Used by the exposure table (4.27) and the test-page warning (8.1). "Never seen" means 0 appearances. |
| A reduced-pool run uses the archetype part only if **at least 10** archetype teams fit | **[C15]** | See the row "Reduced-pool runs may have no archetype part"; the number 10 is the workflow's. |
| The max-damage bot assumes the opponent's **most common spread**; its leads and forced replacements are **random** | **[C3]** | C3 says the bot "uses only player-visible information" and "picks its 4 by type matchup" but doesn't say what it assumes about a hidden spread, how it chooses its 2 leads or its replacement after a faint. The exact tie-breaks are also the workflow's and are written into the Phase 1 report. |
| B5's "fastest sustained" compares the **end-to-end rate** | **[B5]** | 0.10 records two figures per candidate. The one compared is the smaller of (decisions generated per second) and (training positions consumed per second ÷ 2 passes), over the last 5-minute window: the rate at which new decisions are both made and learned from. An exact tie goes to fewer workers. If 0.10 already ran in single-configuration form, the rule uses what it measured (that one configuration) and 0.10 is not re-run. See 0.10 and 0.13. |
| The real-setup proofs use the 80/20 opponent mix; only the thin slice may vary it | **[A10]** | In Phase 2 the share of games against frozen earlier snapshots starts at 20% and may be moved within 0–30% between attempts (a build-only knob from the first version of the plan; the thin slice has no league). In Phase 5 (5.5, 5.10), Phase 6, the soak and the final run it is fixed at 20% and is not on the menu, so the proofs that feed the final configuration pass on the mix the final run uses. |
| The opponent's nature and Stat Points have no input field | **[B2]**, "Input ready for closed sheets" | decisions.md says the known/unknown markers always read "known" in open-sheet training. A spread is hidden under open and closed sheets alike, so it isn't an "opponent detail" with a marker: it has no field at all, and shows up only through the fact ranges and odds **[C11]**. Checks 4.11 and 4.12 assert both. |
| Hidden-spread leak test compares positions where the player has been shown the same things | **[C11]** | Check 4.15 was "identical across 500 pairs differing only in the opponent's spread". With in-game narrowing the inputs may now depend on what the player has observed, so the pairs are ones in which everything shown to the player is identical; at least 100 are taken after turn 5. |
| The model's odds for each option are not on the test page | goal.md's note on **[C8]**; **[A15]** | goal.md says the first run shows "one win chance for the position plus the model's odds for each option". Those odds are the policy's probabilities, which belong to the deferred recommendation tool, where the options are the user's own. On the test page the model is the opponent; A15 lists only its win chance, and showing its odds before the user has chosen would give away its move. The page shows the one win chance (8.5). The odds are in each saved game's log. |
| Phase 0 measurements taken under Reg M-C before C15 are kept | **[B1, C15]** | Phase 0 began under Reg M-C, before C15 moved every game to Reg M-D rules. The two formats have identical mechanics and Pokémon; only M-C's item bans differ. So speed and other numbers Phase 0 had already measured under Reg M-C (for example 0.5, and 0.6, 0.8 or 0.10 if they had finished) are kept as measured and are **not** re-run under Reg M-D; the frozen-numbers table states the format each was measured under. The items Reg M-D adds are covered by Phase 3's fact coverage check (3.1), which lists them explicitly. Any Phase 0 investigation not yet run when C15 was recorded is run under `gen9championsvgc2026regmd`. From Phase 1 on, every game uses Reg M-D (checks 1.1, 4.1, 9.11). |

**Defaults dropped because a later decision overrides them**

| Default | Dropped because |
|---|---|
| Discount as a PPO setting the workflow may tune | **[C2]** fixes it at 1. |
| Turn limit chosen by the workflow | **[C2]** fixes 150 turns. |
| Team-generator "sensible team" rules chosen by the workflow; usage-stat options rejected by the validator dropped and the rest rescaled | **[C15]** replaces the stats-based sampler: sets come from Showdown's random-doubles generator and the archetype teams. Only spreads still come from the stats. |
| Usage^0.7 weighting of species | **[C16]** is superseded by **[C15]**: the random part picks pool species equally often. |
| "Evaluation teams never appear in training" | **[C15]**: the 100 archetype teams have no hold-out, so they appear in both (with spreads re-drawn each time). Evaluation still uses its own fixed seed schedules. |
| "Facts describe the current board only" | **[C10]** adds bench, preview and both-Mega what-if facts. |
| The share of unusual spreads as a workflow choice | **[C17]** fixes 10% and what "unusual" means. |
| Any automatic fallback (fewer facts if too slow; a rule-based team constructor; side tasks added after a failed proof; uniform species) | The standing rule "User decisions are never changed by the workflow", and **[C9]**, **[C10]**. The one fallback that stays is inside **[A10]** itself (uniform choice of past opponents if the weighting fails its tests). |
| "2 passes per batch (pending B5)" as a starting value the attempt menu may change | **[B5]** fixes 2 PPO passes per batch. "Passes per batch" is removed from the attempt menu. |
| Phase 0 ends by stopping for the user's sign-off | **[After Phase 0]**: the B5, B7 and B8 rules are applied automatically and the build continues. |

### Checks reworded because of a decision

Recorded so that no change to an earlier check is silent. Each follows from the decision named; none was changed to make a check easier to pass.

| Check | What changed | Decision |
|---|---|---|
| 1.1, 1.2a, 8.3 | "0 rejected choices" became "0 invalid choices; unavailable refusals handled and counted" | **[C1]** (named there) |
| 1.2b | The complete set is now "everything Showdown does not call invalid: accepted, or refused as unavailable for a reason the player hasn't been shown" | **[C1]** (follows from it; not named there) |
| 1.1 | A draw at the 150-turn cap counts as a finished game | **[C2]** |
| 3.1 coverage | An item, ability or move may be on the 'not computed' list instead of in a scenario, bounded by the ≤ 1% rule in 3.12 | **[C12]** |
| 3.7, 4.16 | Fractions of an earlier phase's speed replaced by one absolute floor F = 1.5 × L₀ | **[C18]** |
| 4.3 | Usage-resemblance marks replaced by the pool, spread, validator, 70/30 and archetype-file checks | **[C15, C18]** |
| 4.11, 4.12 | **Pass marks unchanged** (every opponent detail has a marker; 100% of markers read "known" under open sheets). Added: the opponent's nature and Stat Points have no input field at all | **[B2]** (a workflow reading, listed above) |
| 4.15 | The 500 pairs differ only in the opponent's spread **and** everything the player has been shown is identical; at least 100 pairs are taken after turn 5. Opponent stats appear only as guaranteed ranges and usage-weighted odds | **[C11]** (follows from it; not named there; listed above as a workflow reading) |
| 5.1 | Parameter count reads "about 5M (4.5–5.5M)" | **[B6]** |
| 5.5 | Trains on 22 species: the top 25 minus the 3 held out for 5.9. Opponent mix fixed at 80/20. Pass marks unchanged | **[C5, A10]** |
| 6.3 | Window widened from 46–54% to 45–55% | **[C18]** |
| 0.6, 0.8, 0.10 | A measurement already taken under Reg M-C (or, for 0.10, in single-configuration form) is kept and not re-run; only investigations not yet run use Reg M-D. Trust checks unchanged | **[C15, B5]** (workflow readings, listed above) |
| 3.1 coverage | Added: every item Reg M-D allows and Reg M-C bans (the list from 1.1) must be in a scenario or on the 'not computed' list. Pass mark unchanged | **[C15]** |
| 6.6, 6.15 | Added: one forward pass per action in yardstick play (6.6); restart reproducibility for 3 sampled indices of yardstick, rating and final-test schedules (6.15). Nothing removed | **[A14]**, decisions.md (no look-ahead) |
| 4.5 | **Not changed.** It conflicts with **[C15]**; see the flagged note in Phase 4 | needs a user decision |

### End point
The workflow ends when Phase 9 passes and `docs/verification/launch-readiness.md` is complete. **It does not launch the final run.**

### Phase order and budget

Ordered by risk: what could sink the project is tested first.

| # | Phase | Main risk retired | Wall-clock cap |
|---|---|---|---|
| 0 | Data for the Section B rules | Unknowns that had to be measured before building | 10 h; then the B5/B7/B8 rules are applied and the build continues |
| 1 | Engine, bridge, action space, yardstick bots | Can't drive Showdown correctly and fast in bulk | 12 h |
| 2 | Learning proof on a thin slice | **Self-play PPO from zero doesn't learn on this machine** | 32 h (3 attempts × 8 h training + build) |
| 3 | Fact calculator | Wrong facts silently teach the model wrong things | 24 h |
| 4 | Team generator, dictionary and full encoder (closed-sheet ready) | Nonsense teams; silent input bugs; inputs that can't take closed sheets or new data later | 20 h |
| 5 | Full model and PPO in the real setup; second learning proof; full-pool check | The real-size system is too slow or doesn't learn | 50 h (3 attempts × 12 h training + full-pool check + build) |
| 6 | League, gate, yardsticks, rating, plateau, step-down, rollback | Versioning statistics wrong; old versions stop loading; a drifting learner wastes the run | 18 h |
| 7 | Around-the-clock robustness | A crash, corrupted checkpoint or full disk kills a multi-week run | 12 h |
| 8 | Test page | Low; nothing depends on it | 10 h (skippable) |
| 9 | Soak test and launch readiness | Slow leaks, heat, drift that only show after hours | 14 h (8 h soak) |

Typical total if most things pass first time: about 5–7 days of continuous running **[A2]**.

**Longer caps are in force [Phase time limits].** The Section C decisions added work to Phases 0–7, so their caps are longer than in the first version of this plan. The user decided on 2026-12-14 that these longer caps apply without asking. When each phase starts, the workflow logs its cap under "Made during build": the earlier cap, the cap in force and what was added.

| Phase | Earlier cap | Cap in force | What was added |
|---|---|---|---|
| 0 | 8 h | 10 h | Investigations not yet run taken under Reg M-D rules [C15]; 0.10 run for four candidates if it has not already run [B5]; the pool list built by the C13 rule [C13] |
| 1 | 10 h | 12 h | Player-view action list with refusals [C1]; the smarter max-damage bot [C3]; turn cap and draws [C2]; the pool list re-verified by the C13 rule; the Reg M-D check |
| 2 | 30 h | 32 h | Action scoring by content [C6] and opponent prediction [C9] in the thin slice |
| 3 | 14 h | 24 h | Bench, preview and both-Mega facts [C10]; usage-weighted probabilities and in-game narrowing with its 100% check [C11]; the 'not computed' marker [C12] |
| 4 | 14 h | 20 h | Full Champions dictionary [C14]; description vectors [C5]; the new generator and 100 archetype teams [C15]; counters and 2-turn history [C7] |
| 5 | 44 h | 50 h | Hold-out report [C5]; the 3-hour full-pool check, up to 3 attempts [C19]; fixing K [C20] |
| 6 | 14 h | 18 h | Step-down [C21], rollback and not-a-number guard [C22], rating [C23] |
| 7 | 10 h | 12 h | More state to restore; weekly report; alert-file checks [C21–C23, C26] |

Phases 8 and 9 keep their caps (10 h, 14 h).

> **Proposed for user approval: Phase 0's cap, 8 h → 10 h.** This one was added in the latest revision of the plan, after the others. Under the "Phase time limits" decision it applies without asking and is logged; it is called out here so the user sees it.


---

## Phase 0: data for decisions

**Purpose:** measure what Section B of decisions-needed.md needed. B1–B4 and B6 were answered from its early results; B5, B7 and B8 are settled by rules that are applied to its measurements when it finishes. Its deliverable is a report with the frozen numbers and the three rule results. It builds throwaway measurement scripts, not product code.

**Depends on:** Section A answered. Mains power. (Sections A and C, B1–B4 and B6, and the rules for B5, B7 and B8 were all decided while Phase 0 was running. Nothing in Phase 0 is left for the user to answer after the report.)

### Investigations

| ID | Question | What to do | How the result is shown to be trustworthy |
|---|---|---|---|
| 0.1 | Does the pinned Showdown run a Champions doubles format here? | Install `pokemon-showdown` at the current commit with pnpm; record the commit hash; list every format whose name contains "champions" with game type, team size, bring/pick counts and rules; play 1,000 random-vs-random games in each doubles candidate. | 1,000 of 1,000 games finish with a winner or draw, 0 crashes, 0 rejected choices. Format list is read from Showdown's own format data, not from the web. |
| 0.2 | Is the usage data enough? (B1, B3, B4) | Download Smogon stats for the last 3 full months for each Champions doubles format: usage tables at all four rating cutoffs, and the detailed per-Pokémon files. Tabulate battles per month; legal Pokémon count; appearances at ranks 1/50/100/150; number of distinct moves, items, abilities, spreads and teammates listed for each top-150 Pokémon; cumulative usage of top 60/80/100/120. **Build the pool list by the C13 rule** (a Mega's usage folded into its base species; cosmetic and gender forms folded into their base; forms that battle differently ranked as separate entries **[B4, C13]**) and freeze it. Apply the **A3 sufficiency test** to that list: its 100th entry must have ≥ 2,000 team appearances. If an earlier pass of 0.2 ranked the pool another way, the list is rebuilt this way and the A3 test applied again before Phase 0 finishes. | Usage percentages sum to 600% ± 1% (six per team). Summary table and detailed file agree on every top-100 usage figure within 0.1 points. Month-to-month rank correlation of the top 100 is reported (expect ≥ 0.8; lower is flagged, not failed). File checksums recorded. |
| 0.3 | Which mechanic, and how does it show up? (B2) | Read the format's rules; inspect the choice request a player receives; count mechanic events in the 1,000 games from 0.1; note how stat spreads are represented in Champions. | Rule reading and event counts agree (the mechanic named in the rules is the only one seen in logs). |
| 0.4 | What do open team sheets reveal? (B2) | Enable Showdown's open-team-sheet rule on the format; capture exactly what each player receives about the opponent; compare field by field with decisions.md. | Test on 20 games with known teams: every revealed field matches the true team; spread fields are absent. |
| 0.5 | Real simulator speed (B5) | Random-vs-random and max-damage-vs-random, for 1, 2, 4, 6 and 8 workers, in two driving modes (Showdown's stream interface; direct calls on the battle object). Each cell: 10 s warm-up, then 3 runs of 60 s. Record decisions/s, games/s, decisions and turns per game, share of forced (single-option) decisions, draw and turn-limit rate, memory per worker. | Spread across the 3 runs ≤ 5% of the mean, else re-run after a 5-minute cool-down. Mains power confirmed in the log. No other heavy process running (checked and logged). |
| 0.6 | Sustained speed and heat (B8) | Best configuration from 0.5 for 30 minutes at full load (all cores), cool down 10 minutes, then 30 minutes at one reduced load (performance cores only). Log throughput per minute and `pmset -g therm` each minute. Record exactly how each operating point was run (worker count, and how the efficiency cores were kept out of the reduced run), so later phases can reproduce the chosen one. If not yet run, its games are played under the Reg M-D format (`gen9championsvgc2026regmd`); a run already made under Reg M-C before C15 is kept and is not repeated (see "Phase 0 measurements taken under Reg M-C before C15 are kept"). | Report the ratio of minutes 26–30 to minutes 1–2 for both, and each run's mean throughput over minutes 26–30, which is what the B8 rule compares (0.12). The **sustained** figure at the chosen operating point is the one every later threshold uses. |
| 0.7 | Bridge cost (B5) | Round-trip a realistic observation-sized message (and action back) between Node workers and one Python process for 2–3 candidate transports, with a do-nothing Python policy. | 1,000,000 messages, 0 lost or corrupted. Report decisions/s versus 0.5 to give overhead. |
| 0.8 | Best fact code path (B7) | For each candidate (simulator's own damage function on a copied battle; Smogon's standalone calculator): does it support the format; sample ≥ 2,000 attacks from real simulated games and compare the predicted set of possible damage values with the damage actually dealt; list every mismatch with its cause; time per calculation; check the live battle's state and random-number state are unchanged after the call. Estimate calculations needed per decision and the resulting cost. If not yet run, the sampled games are played under the Reg M-D format; a comparison already made under Reg M-C before C15 is kept and is not repeated. Either way, the items legal only in Reg M-D are covered by Phase 3's coverage check (3.1). | "Actual damage" comes from Showdown's battle log of the same game, so the comparison is against Showdown's own result. Mismatch list is complete (every one of them, not a sample). |
| 0.9 | Framework (B6) | **Already decided: PyTorch, ~5M parameters** ([framework-recommendation.md](framework-recommendation.md)). Nothing to measure; the report just restates it. Do not run or modify `bench/`. | — |
| 0.10 | Combined load (B5) | If not yet run: run after 0.12 has picked the operating point, and at that operating point. Simulator workers, batched inference and training steps run **at the same time** with a synthetic PyTorch model at ~5M (the chosen size; settings as in framework-recommendation.md) and **2 PPO passes per batch [B5]**. One 15-minute run for each candidate: the two fastest worker counts from 0.5 that the operating point can run × the two fastest transports from 0.7 (four runs, with a 5-minute cool-down between them). Games not yet played are played under the Reg M-D format. Record for each: (a) decisions generated per second and (b) training positions consumed per second. **The figure compared between candidates is the end-to-end rate: the smaller of (a) decisions generated per second and (b) training positions consumed per second ÷ 2 PPO passes**, over the last 5-minute window; an exact tie goes to the candidate with fewer workers (then to the transport ranked faster in 0.7). It is the rate at which new decisions are both made and learned from (a workflow reading of "fastest sustained" **[B5]**, logged and listed for the user). From the winning run (0.13), **E₀** is its figure (a) and **L₀** is its figure (b) ÷ 2: the new decisions per second the learner uses up. If 0.10 has already been run in a single-configuration form (or under Reg M-C, or before 0.12), it is **not** run again: the B5 rule uses what it measured, that configuration is the one candidate, and its end-to-end rate, E₀ and L₀ are computed from its logs in the same way; the report states how and under which format and operating point it was run. | In every run: total memory stays under 12 GB; no swap growth over 1 GB; three 5-minute windows agree within 10% on both figures. Both figures and the end-to-end rate of every candidate are in the report. |
| 0.11 | Projections (A7, A8, B5) | From the above compute, for the ~5M model: games per day, an **estimate** of the number of updates that equals about 2 h of training (information only: the real K is fixed at the end of Phase 5 **[A8, C20]**), minutes per 1,000-game gate check, and whether the learner or the simulator is the bottleneck. | Arithmetic shown in the report so it can be checked by hand. |

### Rules applied when Phase 0 finishes [B5, B7, B8, After Phase 0]

The user fixed these three rules on 2026-12-14. The workflow applies them itself, writes each result into the report and into `docs/decisions.md` under "Made during build", and then continues into Phase 1. It does not wait for sign-off. If 0.10 has not yet run, 0.12 is applied first, so the worker count is measured at the operating point that will be used.

| ID | Rule | Verification (pass/fail) |
|---|---|---|
| 0.12 Operating point **[B8]** | Run at whichever operating point (full load, or performance cores only) kept the **higher throughput over the last minutes of its 30-minute run** in 0.6 (mean of minutes 26–30). | The report shows both figures and the chosen operating point. `verify phase-0` recomputes both means from the per-minute log and the choice equals the larger. The chosen operating point, and how to reproduce it, is recorded as a setting used by every later phase and the final run. |
| 0.13 Workers, transport, PPO passes **[B5]** | Use the worker count and transport measured **fastest sustained in the combined-load test 0.10**, with **2 PPO passes per batch**. | The report shows, for every candidate, figures (a) and (b) and the end-to-end rate (the smaller of (a) and (b) ÷ 2, last 5-minute window); recomputed from the logs, the chosen pair has the largest end-to-end rate. An exact tie goes to the candidate with fewer workers, then to the transport ranked faster in 0.7. If 0.10 ran in single-configuration form, that configuration is the only candidate and is chosen (no re-run). PPO passes recorded as 2. L₀, E₀ and F are taken from the winning run. |
| 0.14 Fact code path **[B7]** | Use the code path with **0 unexplained mismatches** against Showdown's battle log in 0.8. If both have 0, the faster (time per calculation in 0.8). **If neither, stop and ask.** | The report shows, for each path: attacks compared, mismatches, how many are explained and how many unexplained, and time per calculation. A mismatch is "explained" only when its cause is identified and written beside it; anything else is unexplained. The chosen path matches the rule. If neither path has 0 unexplained mismatches, the workflow writes `phase-0-QUESTION.md` and stops. |

If 0.6, 0.8 or 0.10 ends inconclusive, its rule can't be applied: the workflow writes `phase-0-QUESTION.md` with what was measured and stops.

### Output: `docs/phase-0-decision-report.md`
- First line: **GO** or **STOP**. GO needs the A3 test to pass (on the C13-built pool list) and all three rules (0.12–0.14) to have been applied. Nothing else decides it.
- **The partial draft is brought up to date when the report is assembled.** The draft was written before B2 was answered: its first-line comment says the report "must read STOP (waiting for the user)" until B2 is answered, and its 0.4 section and its "Contradicts decisions.md" entry say Phase 0 stops there for the user. B2 was answered on 2026-12-13 (a filter in the bridge removes the opponent's nature; option (b) in the draft). When assembling, the workflow removes that comment, replaces "Phase 0 stops here for the user" with the recorded decision, and marks the "Contradicts" entry as resolved by B2. The 0.4 measurements and the trust-check result (nature shown, 2,880 of 2,880) stay exactly as measured. Any stale "STOP (waiting for the user)" header and any "Phase 0 stops here for the user" wording are replaced, because B2 is answered and the "After Phase 0" decision says the build continues; the first line then reads GO or STOP from the A3 test and the rules (0.12–0.14) only. `verify phase-0` fails if the assembled report still contains "waiting for the user" or "stops here for the user".
- One section per B1–B8: the data (tables) and what was decided. B1–B4 and B6 record the data behind the user's answer. B5, B7 and B8 each show the rule, the measurements it was applied to and the result.
- A "numbers frozen for later phases" table: pinned Showdown commit; stats month and cutoff; the format id every game uses (`gen9championsvgc2026regmd` **[C15]**); the pool list built by the C13 rule (0.2), with the team appearances of its 100th entry; the operating point **[B8]**; worker count, transport and 2 PPO passes **[B5]**; the fact code path **[B7]**; sustained raw simulator decisions/s at that operating point (**S₀**); sustained combined-load decisions/s for the chosen configuration (**E₀**); the learner's consumption **L₀**, computed with 2 PPO passes, and the speed floor **F = 1.5 × L₀** used by checks 3.7 and 4.16 **[C18]**; decisions per game. Beside each measured number the table states the format it was measured under (Reg M-C for numbers measured before C15, which are kept; Reg M-D for anything measured after). These become fixed when Phase 0 finishes. (K is not frozen here; see check 5.11 **[C20]**.)
- Anything surprising that contradicts decisions.md or architecture.md, listed separately.

### Exit criteria
- Every investigation's trust check passed or is reported as inconclusive with the reason.
- Report written and committed with the measurement scripts (`tools/phase0/`).
- The A3 test reads GO, with its 100th-entry floor tested on the pool list built by the C13 rule. (STOP ends the build here: the one stop point for data **[A3]**. The data and the pool list are frozen from here on.)
- The assembled report no longer carries the draft's "waiting for the user" wording (see Output).
- Rules 0.12–0.14 applied, each with its recomputation passing, and recorded under "Made during build". The frozen-numbers table is complete, and its numbers are fixed from this moment.
- **The workflow continues into Phase 1 without waiting for sign-off [After Phase 0].** It stops here only for the cases in the standing rule "When the workflow stops".

### Cleanup
Downloaded stats files, game logs, timing logs, synthetic checkpoints, any virtual environments created outside the project's own. Kept: scripts, report. (Phase 1 downloads the pinned stats again and checks them against the checksums recorded here.)

### If it can't finish
An investigation that fails its trust check after 3 attempts is reported as "inconclusive" with what was tried. If it is one a rule depends on (0.6, 0.8, 0.10), or the B7 rule finds neither path clean, the workflow stops and asks. Otherwise the result is reported in the frozen-numbers table as inconclusive and the build continues; nothing is skipped silently.

---

## Phase 1: engine, bridge, action space, yardstick bots

**Risk retired:** that Showdown can't be driven in bulk correctly (legal actions exactly right, each side seeing only what it should) and fast enough. Everything else stands on this, so it's first.

**Depends on:** Phase 0 finished with GO and its rules applied (0.12 operating point **[B8]**, 0.13 workers and transport **[B5]**, 0.14 fact code path **[B7]**); B1, B2, A4, A5, A14, C1–C3, C13.

**Teams for this phase:** Showdown's own Champions random-doubles generator, unchanged, with teams passed through the validator. They only exercise the engine; the real generator is Phase 4.

| Goal | Verification (pass/fail) |
|---|---|
| 1.1 Pinned engine runs the format (Reg M-D rules, open team sheets, nature filter) in several workers | 10,000 random-vs-random games: 100% finish (a win, or a draw at the 150-turn cap), 0 crashes, 0 hangs (per-game watchdog), **0 invalid choices; unavailable refusals handled and counted [C1]**. Commit hash matches Phase 0's. **Reg M-D is really what runs [C15]:** the format id read back from the battle object in every worker equals `gen9championsvgc2026regmd` (asserted in 100% of the 10,000 games, and the run configuration accepts no other value). An item that Reg M-C bans and Reg M-D allows is found by comparing the two formats' rules in Showdown's own format data (not typed by hand; the whole list of such items is in the report); a fixture team holding one is rejected by the Reg M-C validator, accepted by the run's validator, and plays 20 of 20 games to a finish in the run's engine. If Showdown's data shows no such item, the workflow stops and asks, because the two rule sets would then be the same and C15's amendment would have nothing to act on. |
| 1.2 Legal-action list is exactly right and built **only from what the player is shown [C1]** (**joint** choice over legal pairs of slot actions **[A5]**, team preview as one of 90 combinations). Pair rules enforced: both slots can't switch to the same Pokémon; Mega Evolution at most once per turn across both slots and once per battle; a slot with no choice (fainted, recharging, locked) contributes its single forced option. Every target Showdown accepts is on the list, the partner included **[C6]** | (a) Soundness: ≥ 50,000 decisions chosen uniformly from our list: **0 invalid choices; unavailable refusals handled and counted**. "Handled" means: the refused option is removed, the player chooses again from the updated list, the game continues, and the refusal is in the replay log. (b) Completeness: at 5,000 sampled decision points, try every syntactically possible choice on a copy of the battle; the set Showdown does not call invalid (accepted, or refused as unavailable for a reason the player hasn't been shown) equals our list in 100% of cases. (c) Named scenario tests all pass: preview; forced switch; both slots forced to switch with one Pokémon left; both can't switch to the same Pokémon; Mega usable once; trapped by a revealed effect (switch not offered); **trapped by an unrevealed effect (switch offered, refused, chosen again)**; move disabled or locked; **move blocked by an unrevealed effect (offered, refused, chosen again)**; out of PP; ally targeting; one Pokémon remaining. (d) No leak through the list: 200 pairs of positions that differ only in something the player hasn't been shown give identical lists. |
| 1.3 Each side receives only what it's allowed to see | Observation raw data is built only from that player's own view. The opponent's nature is absent from the player's data in 100% of 1,000 games, and the player's own sheet is unchanged **[B2]**. 200 pairs of games identical except for the opponent's hidden spread (Stat Points and/or nature) give byte-identical data at team preview. Open-sheet fields (species, item, ability, moves) match the true team in 100% of 1,000 games. |
| 1.4 Games are replayable | Same seed, teams and choices (refused ones included) give an identical battle log, 200 of 200 games, including across a process restart. |
| 1.5 Bridge is correct and survives failures | 1,000,000 round trips with 0 lost, duplicated or cross-wired messages (each reply checked against its game ID). Killing a worker mid-game (`kill -9`): its games are discarded, the worker is replaced, play continues within 10 s, no deadlock (10 of 10 trials). |
| 1.6 Yardstick bots exist and behave as specified **[C3]** (spec below) | Random bot: action frequencies uniform over the legal list (chi-square p > 0.01 on 10,000 decisions at fixed states). Max-damage bot: 20 hand-built positions with a known best-damage answer, 20 of 20 correct; plus one named test per rule in the spec, all pass (certain KO preferred over a bigger non-KO hit; no double overkill; spread move counts damage to its own partner against; accuracy applied; Mega Evolves on the first turn it can; never switches by choice; picks its 4 by type matchup; decides identically in 200 pairs of positions that differ only in hidden information). Sanity: random vs random = 50% ± 4% over 1,000 games; max-damage beats random ≥ 80% over 1,000 games; both results unchanged within ± 4% between the two halves of the team-swapped pairs. |
| 1.7 Throughput through the bridge | With a do-nothing Python policy, at the B8 operating point with the B5 worker count and transport (asserted equal to the values recorded in 0.12 and 0.13), sustained for 20 minutes: ≥ 0.70 × S₀. Memory growth over the last 15 minutes < 5%. |
| 1.8 Games end as decided **[C2]** | A scripted endless game stops at turn 150 and is recorded as a draw worth 0.5 to each side; an engine tie is recorded the same way (5 scripted cases, 5 of 5). The draw and cap rate over the 10,000 games of 1.1 is in the report. With an injected rate above 1%, an alert is written and nothing stops. |
| 1.9 The pool is built by the decided rule **[B4, C13]** | The pool list is rebuilt from the re-downloaded pinned stats (checksums equal Phase 0's) by two independently written scripts (neither is Phase 0's script). Rule: a Mega's usage is folded into its base species, cosmetic and gender forms are folded into their base, and forms that battle differently (Rotom-Wash, Rotom-Heat, Arcanine-Hisui and the like) are ranked as separate entries. Pass: exactly 100 entries; 0 Mega entries; 0 cosmetic or gender-form entries; every battle-different form in the list is its own entry (checked for every entry against Showdown's own form data); both scripts give the same 100 in the same order; the 100th entry has ≥ 2,000 team appearances **[A3]**; **the list equals the frozen pool list in Phase 0's report, entry for entry and in the same order.** This is a check on the code, not a second data test: the data is frozen and its checksums are equal, and the A3 floor was already tested on this same list in Phase 0, so a mismatch or a shortfall here can only be a bug. It is handled like any other failing check **[A1]**; it is never a reason to rebuild or re-rank the pool. |

**Max-damage bot, yardstick v1 [C3].** It uses only what a player is shown. Three details below are not in C3 and are the workflow's own choices, listed for the user under "Workflow readings of a decision": the spread it assumes for an opponent (that Pokémon's most common spread in the pinned stats), random leads and forced replacements, and the exact tie-breaks.
- Each of its two active Pokémon scores every move-and-target option by expected damage as a percentage of the target's remaining HP, times accuracy. A spread move adds the damage to both opponents and subtracts the damage to its own partner.
- A certain knockout (lowest damage roll ≥ remaining HP, 100% accurate) beats any option that isn't one.
- The two Pokémon don't both overkill one target: the Pokémon with the better option chooses first; if that is a certain knockout, the other ignores that target unless it has no other damaging option.
- At preview it brings the 4 with the best type matchup against the opponent's six (its best move multiplier against each of them minus their best against it, summed). Leads and forced replacements are random.
- It Mega Evolves as soon as it can. It never switches by choice. With no damaging option it picks at random. A refused choice **[C1]** is replaced by its next-best option.
- Exact tie-breaks are written into the phase report before the bot plays a counted game.
- The random bot picks uniformly from the legal list.

**Tests to write first:** scenario tests for 1.2c; the soundness, completeness and leak harnesses (1.2a, b, d); the hidden-information pair test and nature-filter test (1.3); replay test (1.4); bridge echo and kill tests (1.5); bot unit tests (1.6); a throughput benchmark with a threshold (1.7); turn-cap and draw tests (1.8); the pool-rule test (1.9).

**Proof-of-concept runs:** none beyond the game batches above (about 1 h of compute).

**Exit criteria:** all rows pass; report written; commit.

**Cleanup:** all game logs and benchmark output under `runs/phase-1/`, and the raw downloaded stats files. **Named exception (kept):** one compact table derived from the pinned stats, with source checksums. For each pool entry (and each Mega entry the stats list, kept beside its base) it holds **everything the stats list**: every spread, move, item, ability and teammate, each with its blended usage weight. Later phases need it after the raw files are gone: the bot's assumed spread, Phase 2's fixed teams, the coverage check 3.1 **[C13]**, the fact probabilities **[C11]**, the generator's spreads **[C15]** and the teammate figures in 4.5. A test confirms the table reproduces the raw files' lists for all 100 entries before the raw files are deleted.

**If it can't pass:** blocking. Stop per A1. If only 1.7 fails, the report must say whether the shortfall is the simulator, the bridge or heat.

**Note:** the max-damage bot uses the fact code path chosen by the B7 rule (0.14) in minimal form. It's re-verified and then **frozen as yardstick v1** at the end of Phase 3; any later change bumps its version. Phase 2's results are measured against the Phase 1 build of the bot and are not re-run after Phase 3. This is a workflow reading of how the **[A6]** Phase 2 mark is measured, logged and listed for the user (see "Workflow readings of a decision"); Phase 3's check 3.8 reports how often the Phase 1 build and the frozen v1 choose differently, so the user can see how much the two differ.

---

## Phase 2: learning proof on a thin slice

**Risk retired:** the project's central bet, that PPO self-play from random weights with only a win/loss reward learns anything on this Mac. This is the earliest point it can be tested: it needs only Phase 1 plus the thinnest possible encoder and model. If this fails, nothing after it matters.

**Depends on:** Phase 1; B5 (2 PPO passes; workers and transport per 0.13), B6 (PyTorch); A5, A6; C2, C4, C6, C8, C9.

**Deliberately thin:** 8 fixed legal teams built from the most common sets of the top 20 pool Pokémon; raw-state inputs only (no facts, no description vectors, no 2-turn history yet; the rule counters such as Protect streak are included); a small transformer (about 1–2M parameters); the **real** PPO trainer code, which later phases keep. The parts of the model's shape that later phases keep are already in their final form:
- **Joint policy scored by what the action is [A5, C6]:** each legal option gets a score from its Pokémon, its move's properties and its target; a pair's score is the two option scores plus a small interaction term; preview scores the 90 options from the 6 own Pokémon.
- **One value output**, a win chance between 0 and 1 for the position **[C8]**. Draws train toward 0.5; no discount **[C2]**.
- **Opponent-action prediction is on from attempt 1 [C9]:** the model also predicts the opponent's joint action each turn and is graded against what the opponent actually did. Small fixed weight. It never picks moves.

| Goal | Verification (pass/fail) |
|---|---|
| 2.1 The model can fit data at all | Trained on 512 fixed examples it reaches ≥ 99% action accuracy and value error (mean squared) ≤ 0.01. The opponent-prediction output reaches ≥ 99% on the same examples. |
| 2.2 PPO maths is right | Advantage calculation matches hand-computed values on 5 small cases (to 1e-6), with discount 1 and a draw scored 0.5; the run configuration has no discount setting (asserted) **[C2]**. Each batch is used for exactly 2 passes, and the configuration has no setting that changes it (asserted and tested) **[B5]**. Illegal actions and illegal pairs get probability exactly 0; probabilities over the legal pairs sum to 1 (to 1e-6). A pair's score equals the two option scores plus the interaction term (unit test); shuffling move order and team slot order leaves every action's probability unchanged (≤ 1e-5, 1,000 positions) **[C6]**. Report the largest and median number of legal pairs per decision seen in Phase 1's games. On a toy game with a known best strategy, run through the same trainer, it reaches ≥ 95% of the best possible score within its step budget. |
| 2.3 The pipeline learns in the real engine (diagnostic) | A throwaway run trained **against the random bot** reaches ≥ 80% against it within 60 minutes. This only proves plumbing; its weights are discarded and never used, so the pure-zero self-play decision is untouched. |
| 2.4 **Self-play learns** | One self-play run, ≤ 8 h, evaluated every 30 minutes (400 games per yardstick) and at the end (1,000 games per yardstick as 500 team-swapped pairs), all with trimmed sampling **[C4]**. Pass **[A6]**: ≥ 90% vs random **and** ≥ 55% vs max-damage. The run may end early once both hold at two evaluations in a row, then confirm on 1,000 games. The top-choice win rate against each bot is also reported (information only). |
| 2.5 It's improving against itself, not just against bots | Final snapshot beats the snapshot from a quarter of the way through ≥ 55% over 1,000 games. |
| 2.6 Win chance means something | On ≥ 20,000 held-out self-play positions, predicted win chance in 10 bins versus actual result: average gap ≤ 0.08. |
| 2.7 Healthy training | No NaN or infinite values; policy randomness on non-forced decisions stays above 0.1 nats; self-play win rate between seats is 50% ± 4%. |
| 2.8 Trimmed sampling is exact **[C4]** | On 20 fixed distributions: every option under 5% of the favourite's probability gets exactly 0, the rest are rescaled to sum to 1 (to 1e-6), and sampled frequencies match (chi-square p > 0.01 on 10,000 draws each). The learner's own moves in training games are sampled from the full distribution (asserted in code and tested); every evaluation game uses trimmed sampling (asserted). |
| 2.9 Opponent prediction is wired correctly **[C9]** | The training label equals the opponent's actual joint action in 100% of 1,000 logged decisions. The action played is the same with the prediction output present or removed (1,000 positions, same seed). Prediction accuracy is logged at every evaluation and is in the report. Every 100 updates the run also logs how much of the gradient reaching the shared layers comes from the prediction loss, as a share of the total (unit test on a toy model with a known answer); this is the number the stop rule below reads. Reward and training games are unchanged by it (asserted). |

**Tests to write first:** 2.1, 2.2, 2.8 and the label test of 2.9 as unit tests; evaluation harness that plays team-swapped pairs (with a test that every team pair appears exactly twice, teams reversed) and a binomial confidence interval; calibration calculation tested on synthetic data with a known answer; the toy game.

**Proof-of-concept runs:** 2.3 (≤ 1 h) and 2.4 (≤ 8 h per attempt, up to 3 attempts).

**Attempt menu** (the only things that may change between attempts, each logged): learning rate; entropy bonus; batch size; advantage smoothing; share of games against frozen earlier snapshots (first attempt **20% [A10]**; 0–30% afterwards); model width. The snapshot share is a knob for this thin slice only, which has no league: from Phase 5 on it is fixed at 20% and the final run uses 80/20 whatever value passed here **[A10]**. **Not on the menu:** thresholds, the evaluation method, "self-play only", the reward, the discount (fixed at 1 **[C2]**), PPO passes per batch (fixed at 2 **[B5]**), worker count, transport and operating point **[B5, B8]**, and side tasks. Opponent prediction stays on with its fixed weight in every attempt; nothing else is added (no next-turn HP guessing, no other side task) **[C9]**.

**Exit criteria:** 2.1–2.9 pass; learning curves (win rate vs each yardstick over time, and prediction accuracy) are in the report as a table.

**Cleanup:** all checkpoints, replay buffers, game logs and metrics under `runs/phase-2/`.

**If it can't pass:** blocking, and the most important stop in the plan. After 3 failed attempts the build **stops and asks**; it does not try anything outside the menu **[C9]**. The failure report must include the curves for every attempt, which of 2.1–2.3 passed (so the user can tell "broken plumbing" from "self-play too slow"), the measured decisions per second, and the opponent-prediction loss, accuracy and gradient-share curves.

**When opponent prediction counts as "appearing to harm learning" [C9]** (a workflow reading, logged). It is judged once after each failed attempt at 2.4, from the numbers logged during that attempt, and at no other time. Trigger: the prediction loss supplied **more than 50%** of the gradient reaching the shared layers, averaged over the attempt (it pulled on the shared layers harder than the policy and value losses together). If triggered, the workflow writes `phase-2-QUESTION.md` and stops before starting the next attempt. If not, it goes on to the next attempt. It never switches the prediction off or changes its weight by itself.

---

## Phase 3: fact calculator

**Risk retired:** a wrong fact (damage range, speed order, KO flag, a wrongly ruled-out spread) silently teaches the model something false, and nobody would notice from win rates. Placed right after the learning proof because it's the next-largest source of silent error and because the full encoder (Phase 4) needs it.

**Depends on:** Phase 1; B7 (the code path chosen by rule in 0.14), B4 and C13 (the pool from 1.9); C10, C11, C12; pinned Showdown **[A4]**.

**Ground truth is always Showdown's own result:** expected values come from running the pinned simulator (with the random damage roll forced to its lowest and highest), never from numbers typed by hand. For a what-if fact (a benched Pokémon as the target, a Mega form before it has Mega Evolved) the ground truth is the simulator run on a copy of the battle in which that switch or Mega Evolution has actually been carried out.

**What is computed [C10].** Every turn, from the player's view only:
- my 2 active Pokémon's moves against their 2 actives, and theirs against mine;
- their actives' moves against each of my benched Pokémon;
- my actives' moves against each of their not-currently-active Pokémon from the sheet, each with its status (seen, known brought, not yet seen);
- once, at team preview, a 6-against-6 table;
- while my Mega is unused: my stone holder as its Mega form, attacking and being attacked, plus its speed;
- while their Mega is unused: the same for their stone holder's Mega form.

**Per pair [C10, C11]:** the guaranteed damage range over every legal spread and nature; a usage-weighted probability (for example "KO chance 70%", "you outspeed 46%") over the spreads people actually run on that Pokémon, grouped into about 10–20 buckets per Pokémon from the pinned stats; certain-KO and possible-KO flags; accuracy; type multiplier; faster/slower probability. During the game, observations (who moved first, damage dealt and taken) rule out buckets that couldn't have produced them. Usage stats enter the inputs only as this prior about spreads, never as play advice.

**Every fact carries a 'not computed' marker [C12].** A fact is either exact or marked 'not computed'. The 100% thresholds below apply to every fact marked as computed.

**Teams for this phase:** a provisional form of the generator's random part (Showdown's random-doubles sets for pool species, spreads from the stats table, 10% unusual). Phase 4 verifies the real generator and repeats the narrowing check on it (4.20).

| Goal | Verification (pass/fail) |
|---|---|
| 3.1 Damage ranges are exact when all stats are known | **Scenario suite:** ≥ 150 scenarios, 100% pass, covering at least: held items that change damage; abilities that change damage or immunity; weather; terrain; screens; spread-move reduction; critical hits; same-type bonus including after Mega Evolution; burn; stat boosts and drops; ally support effects; multi-hit and fixed-damage moves; type immunities. **Coverage check (automated):** every item, ability and move the pool can carry (everything the stats list for the 100 pool Pokémon **[C13]**, read from the full lists in Phase 1's kept table, plus everything in Showdown's random-doubles sets for them, plus every item Reg M-D allows and Reg M-C bans, from the list found in 1.1 **[C15]**) that has a damage- or speed-affecting handler in Showdown's data appears in at least one scenario, or is on the 'not computed' list of 3.12; the check fails listing any that don't. |
| 3.2 Holds on real games, not just hand-picked cases | ≥ 20,000 attacks sampled from random and max-damage games across the whole pool: actual damage lies inside the predicted range in **100%**; the predicted set of possible values equals the simulator's in ≥ 99.9%. Every exception is individually explained in the report; unexplained exceptions fail the goal. |
| 3.3 Guaranteed ranges for the opponent's hidden spread are safe | Over ≥ 20,000 samples the range computed without knowing the spread or nature contains the true-spread result in 100%. Median range width reported (information only). |
| 3.4 Speed order | Over ≥ 20,000 turns from real games, predicted order of the Pokémon on the field (true stats known) matches the order they actually moved, within the same priority level and excluding exact ties and random-order effects, in ≥ 99.9%. Named scenarios pass: Tailwind, Trick Room, paralysis, speed items, weather-speed abilities, priority moves, Mega Evolution changing speed. |
| 3.5 Type matchups and KO flags agree with the ranges | "Certain KO" flag set ⇒ the target fainted, in 100% of sampled hits (excluding misses, protection and listed survive-at-1-HP effects, which are themselves tested). "No KO possible" ⇒ target survived, 100%. Type-effectiveness matches Showdown for every attacking type against every pool Pokémon and every pool Mega form (exhaustive). Accuracy matches Showdown's for every sampled move (100%). |
| 3.6 Computing facts never disturbs the game | Battle state and random-number state are identical before and after a fact computation (10,000 checks). 500 games replayed with facts on and off give identical logs. |
| 3.7 Fast enough for the learner **[C18]** | Simulator + facts, with the whole C10/C11 scope switched on, at the B8 operating point with the B5 worker count, sustained 10 minutes: ≥ **F** decisions per second (F = 1.5 × the learner's consumption L₀ at 2 PPO passes, fixed when Phase 0 finishes). The same floor is applied again with the encoder in 4.16. If it can't be met, the workflow stops and asks; it does not cut the facts back **[C10]**. |
| 3.8 Max-damage bot rebuilt on the verified calculator and frozen | Phase 1's bot tests still pass; chosen option matches the C3 spec computed from the verified calculator in 100% of 5,000 decisions; tagged yardstick v1. Reported, information only: over the same 5,000 decisions, how often the Phase 1 build of the bot (the one Phase 2 was measured against) chose differently from v1. |
| 3.9 Every fact group in C10 is present and right | A schema lists each group above. ≥ 40 scripted positions, 100%: each group present with the simulator's values; a benched or not-yet-active target carries its status; the preview table is computed once and matches; Mega what-if facts appear only while that side's Mega is unused and its holder is alive, and equal the simulator's result after a real Mega Evolution on a copy. On real games, ≥ 5,000 sampled what-if facts per group (bench, their non-active, own Mega, their Mega, preview) match the copy-battle result in 100% of computed facts. |
| 3.10 Usage-weighted probabilities **[C11]** | Every pool Pokémon (and Mega form with its own stats entry) has at most 20 buckets, and at least 10 unless the stats list fewer distinct spreads; every listed spread belongs to exactly one bucket; bucket weights equal the summed blended usage of their members and sum to 1 (to 1e-6). Over ≥ 20,000 sampled pairs: every probability is between 0 and 1; it is 1 where the guaranteed range says certain and 0 where it says impossible (100%); it equals the weight of the remaining buckets for which the statement holds (recomputed independently, to 1e-6). The gap between the bucketed probability and the same probability over every listed spread is reported (information only). |
| 3.11 **In-game narrowing never rules out the truth [C11]** (frozen) | Over ≥ 5,000 full games, every observation, both seats: whenever a Pokémon's true spread is one of its listed spreads, the bucket holding it is **never** ruled out: **100%**. For the 10% with an unusual spread **[C17]** (outside every bucket), the guaranteed range still contains the truth in 100%. Whenever observations contradict every remaining bucket, the odds **reset to the usage prior**: 100% of such events, never an empty or non-finite set. ≥ 30 named scenarios pass, each computed with Showdown's own code: Tailwind, Trick Room, paralysis, speed items, speed abilities, stat changes, priority, exact speed ties (nothing ruled out), move-order effects, every damage roll, critical hits, spread reduction, screens, weather, terrain, items and abilities that change damage, multi-hit moves. Narrowing uses only the player's view: 200 pairs of games that differ only in something the player hasn't observed give identical odds. Narrowing never changes the guaranteed range. Average buckets remaining by turn is reported (information only). |
| 3.12 'Not computed' works as decided **[C12]** | Schema check: every fact has the marker; the test fails naming any without. A fact marked 'not computed' carries the neutral value and nothing else (scripted, 100%). Facts against a possibly disguised (Illusion) target are marked 'not computed' (scripted). The report lists every interaction switched to 'not computed' with its cause. Over the ≥ 20,000 attacks of 3.2, the share with any fact marked 'not computed' is **≤ 1%**; above 1% the build stops. |

**Tests to write first:** the scenario suite and coverage check (3.1); the differential harness against simulator logs (3.2–3.5, 3.9); the purity test (3.6); the speed benchmark (3.7); bucket and probability tests (3.10); the narrowing scenarios and the never-rule-out harness (3.11); the marker schema test (3.12).

**Proof-of-concept runs:** sampled game batches and the 5,000 narrowing games, about 2–4 h of compute.

**Exit criteria:** all rows pass; the report lists scenario count by category, coverage (must be 100%), every explained exception and the 'not computed' list with its share.

**Cleanup:** sampled games and comparison dumps under `runs/phase-3/`. **Named exception (kept):** the bucket table (which listed spread belongs to which bucket, with weights), added to Phase 1's compact stats table.

**If it can't pass:** blocking. decisions.md requires facts to be rigorously tested; a calculator that's "nearly right" is not accepted. A single interaction that can't be made exact after its attempts is switched to 'not computed' and listed **[C12]**; that is the only relief. If more than 1% of sampled attacks would be affected, or 3.11 can't reach 100%, or the floor in 3.7 can't be met, the build stops with the failing cases listed by cause. The workflow does not drop a fact group, narrow the C10 scope, switch narrowing off or change to the other fact code path by itself.

---

## Phase 4: team generator, dictionary and full observation encoder (closed-sheet ready)

**Risk retired:** (a) generated teams are illegal, repetitive or senseless, so self-play learns a fake metagame; (b) encoder bugs, which are silent; (c) an input layout that can't accept closed team sheets, a new regulation or new data later, which decisions.md says must be right from day one.

**Depends on:** Phases 1 and 3; B1–B4; A4; C5, C7, C13–C15, C17.

### Team generator [C15]

Each team is drawn from one of two sources. **The 70/30 split is drawn per team:** every team, for either seat, is drawn independently, 70% from the random part and 30% from the archetype part. **[C15]** words the split per game; this per-team reading is a workflow choice, logged and listed for the user (see "Workflow readings of a decision"). It gives about 49% of games random against random, 42% mixed and 9% archetype against archetype.
- **Random part (70%):** Showdown's Champions random-doubles generator. Its sets (moves, items, abilities) are used as written. Species are filtered to the pool and equally likely; one Mega per team, as the generator does it. Each Pokémon's **spread is replaced** by one drawn from that Pokémon's real usage spreads in the pinned stats, by usage weight (a stone holder uses its Mega entry's spreads where the stats have one).
- **Archetype part (30%):** 100 teams written once in this phase by Sonnet agents given the pool list, the Reg M-D rules and the usage data. Sonnet chooses the archetypes. Only pool Pokémon. Every team passes Showdown's validator. Saved as one file in the project. Each time a team is used its spreads are re-drawn (same rule as above); its moves, items and abilities stay as written. No user review, no hold-out.
- **Unusual spreads [C17]:** in every generated team, from either source, 10% of Pokémon instead get a plausible unusual spread: all 66 Stat Points spread at random across HP, Defense, Sp. Def, Speed and the attacking stat its moves use, with a nature that never lowers that attacking stat.
- Anything the pinned validator rejects is dropped and reported **[C13]**.

| Goal | Verification (pass/fail) |
|---|---|
| 4.1 Every team is legal | 100,000 generated teams: 100% accepted by Showdown's own team validator under Reg M-D rules. The validator is built for the format id `gen9championsvgc2026regmd`, the same id the engine runs (asserted equal to the id checked in 1.1); the fixture team from 1.1 that holds an item banned only in Reg M-C is accepted by it. Reported, information only: how many of the 100,000 teams the Reg M-C validator would have rejected. |
| 4.2 Only pool Pokémon | 0 Pokémon outside the frozen pool list in those 100,000 teams. |
| 4.3 Teams are built as decided **[C15, C18]** | Over the same 100,000 teams: (a) every species is inside the pool (0 outside); (b) every spread that isn't an unusual one is a spread listed for that Pokémon in the pinned stats (100%); (c) every team passes the validator (100%); (d) the split holds: random part 70% ± 1 point, archetype part 30% ± 1 point; (e) the archetype file is intact: its checksum matches the committed one, it holds exactly 100 teams, and every archetype team used has exactly the moves, items and abilities written in the file, with only spreads differing (100%); (f) **species equally likely** in the random part: counting only pool species that have a random-doubles set, no species' share of the random part's team slots is below half or above twice the equal share (a chi-square figure against the equal share is reported beside it, information only); (g) **one Mega per team as the generator does it**: the number of Mega Stone holders per team is first measured on 10,000 teams from Showdown's unmodified generator and written down as a rule (for example "exactly one" or "at most one"), and 100% of random-part teams obey that same rule, with never more than one. Reported, information only: how often each pool species appears in each part, the spread distribution against the usage weights, and how many games fall in each pairing (random against random, mixed, archetype against archetype). If any pool species can appear in neither part (no random-doubles set and in no archetype team), the workflow stops and asks. |
| 4.4 Unusual spreads at the decided share **[C17]** | Share of Pokémon with an unusual spread = 10% ± 1 point, in the random part and in the archetype part separately. Every unusual spread has exactly 66 Stat Points, none in the attacking stat its moves don't use, and a nature that doesn't lower the attacking stat it uses (100%); all still legal. |
| 4.5 Variety and coherence | ≥ 99% of the 100,000 teams are distinct. Average teammate affinity (from the teammate figures in Phase 1's kept table) of generated teams is higher than that of teams assembled at random from the same sets (p < 0.01). **See the flagged conflict below.** |
| 4.6 Repeatable | Same seed gives the same team, 1,000 of 1,000. |
| 4.17 The archetype teams exist as decided **[C15]** | The file holds exactly 100 distinct teams, each with an archetype label chosen by Sonnet; 0 species outside the pool; 100 of 100 pass the validator under Reg M-D rules; committed with its checksum. A team that fails the validator is sent back to be rewritten until 100 valid teams exist; the count of rewrites is in the report. |
| 4.18 Facts cover what the archetype teams carry | Every move, item and ability in the archetype file that has a damage- or speed-affecting handler is covered by a Phase 3 scenario or is on the 'not computed' list. Any that aren't get scenarios added and Phase 3's suite and coverage check re-run at 100% before this phase passes; the ≤ 1% rule of 3.12 still holds. |
| 4.19 Reduced-pool mode | With the pool cut to a given species list (used by 5.5 and 6.8): 0 species outside that list in 10,000 teams; the archetype part uses only archetype teams made entirely of listed species. If fewer than 10 archetype teams fit, the reduced-pool run uses the random part for every team. This is a workflow choice for these build-only runs, logged and listed for the user (see "Workflow readings of a decision"); it is not used on the full pool, where the 70/30 mix always applies. The report states how many archetype teams fit each reduced list and, if the random part was used alone, that the archetype part's first use in training is the full-pool check 5.10. |
| 4.20 Narrowing holds on the real generator **[C11]** | Check 3.11's never-rule-out test repeated on ≥ 2,000 games with teams from the finished generator (both parts): 100%. |

> **Flagged conflict: check 4.5 against [C15] (needs a user decision; not resolved by the workflow; also listed under "Waiting for the user" at the top of this plan).** Check 4.5 was written for the stats-based sampler, which **[C15]** replaced "and its coherence rules". **[C18]** neither confirmed nor rewrote it, so it stands exactly as first written, and the workflow may not loosen it. Both halves are in trouble:
>
> - **Distinctness.** The archetype part is 100 fixed teams used for 30% of teams, with only spreads re-drawn. If two teams with the same six sets but different spreads count as the same team, at most about 70% of the 100,000 can be distinct and the check cannot pass. It can pass only if spreads count towards "distinct", and the original check doesn't say whether they do. An earlier draft of this plan added "(spreads included)"; that has been taken out again because no decision allows it.
> - **Teammate affinity.** Showdown's random generator doesn't use the teammate table, so this half will probably fail.
>
> **Proposed for user approval** (one of): (a) count spreads towards "distinct" and make the affinity half report-only; (b) apply distinctness to the random part only (≥ 99% of random-part teams distinct by their sets) and make the affinity half report-only; (c) drop 4.5.
>
> **Until the user decides:** the workflow builds the rest of Phase 4, runs every other check, and measures 4.5 both ways (sets only, and sets plus spreads) with the affinity figure. If 4.5 as written does not pass, it writes `phase-4-QUESTION.md` with those numbers and stops. An unattended run will most likely stop here.

### Dictionary and descriptions [C5, C14]

| Goal | Verification (pass/fail) |
|---|---|
| 4.21 The dictionary covers all Champions data, with spare room **[C14]** | Every Pokémon (battle-different forms separately **[C13]**), move, item and ability in the pinned Showdown's Champions data (all of Reg M-D) has an ID: 0 missing (exhaustive). Each category has at least 20% spare slots. A regulation marker exists and always reads the training format. A generic mechanic field exists with Mega as its only live value. Training teams still use only the 100-Pokémon pool. |
| 4.22 Properties come straight from Showdown **[C5]** | Exhaustive comparison for every dictionary entry: Pokémon types and base stats; move type, power, accuracy, category, priority, target and the other encoded properties: 100% equal to Showdown's data. A Mega Stone's entry also carries the form it gives (types, stats, ability): 100%. |
| 4.23 Description vectors are built once and saved **[C5]** | Before building: `ollama list` shows `qwen3-embedding:0.6b` with id `ac6da0dfba84`; if it's missing or the id differs, the workflow stops and asks. Every dictionary move, item and ability has one vector of exactly 1,024 numbers, made from Showdown's own text description; a Mega Stone's text also names the form it gives. 0 non-finite values; 0 all-zero vectors. **Choice Band and Choice Specs are closer to each other than Choice Band and Leftovers** (cosine similarity). The table is saved in the project with a checksum, the model name and id, and the exact text embedded for each entry; loading it twice gives byte-identical data. Nothing calls Ollama after this check: training, evaluation and the test page read only the saved table (asserted and tested with Ollama stopped). |
| 4.24 Names can be hidden **[C5]** | Names are learned IDs kept alongside properties and vectors. In the configured share of training games (25% ± 1 point over 10,000 games; the 25% is the workflow's number, see "Workflow readings of a decision") every name ID in the input is replaced by the "name hidden" value for the whole game, while properties and description vectors stay (100% of masked games). Evaluation games never hide names (asserted). |

### Encoder

| Goal | Verification (pass/fail) |
|---|---|
| 4.7 Fixed, versioned layout | A schema file declares every field of the 12 Pokémon tokens, the field token, the fact tokens, the history fields and each action option's inputs, with type, range and version. Tensor shapes identical across 100,000 encoded decisions. |
| 4.8 Values are right | ≥ 50 scripted battle positions with hand-written expected values for every field group (HP, status, boosts, item, ability, moves, Mega state and "Mega still available", active/bench/fainted, brought/not brought/seen status, weather, terrain, Trick Room, Tailwind, screens, turn count, facts): 100% match. |
| 4.9 Nothing malformed | 2,000 random games: 0 NaN or infinite values; every number within its declared range; 0 unknown IDs for anything in the dictionary. |
| 4.10 Both seats see the same thing | Encoding a position from player 1's side and the mirrored position from player 2's side gives identical tensors (1,000 positions). |
| 4.11 **Markers exist on every opponent detail** | Automated schema check: every opponent-detail field has a paired known/unknown marker; the test fails naming any field without one. **The opponent's nature and Stat Points have no input field at all [B2]:** the schema check finds 0 opponent fields for nature or Stat Points, in open and in closed mode (a spread is hidden under both, so it is not a detail that can become "known"; it reaches the model only through the fact ranges and odds **[C11]**). |
| 4.12 **Open sheets: always "known"** | Over ≥ 100,000 encoded open-sheet decisions, 100% of markers read "known" and the rules flag reads "open". |
| 4.13 **Revealed-so-far record works** | Scripted checks: a move becomes "revealed" the turn it's used; an item when it activates or is consumed; an ability when it triggers; nothing is revealed early (≥ 15 scenarios, 100%). |
| 4.14 **Closed mode works and doesn't leak** | With the rules flag set to "closed": unrevealed details are marked unknown and carry the unknown value. Leak test: 500 pairs of positions that differ only in an unrevealed opponent item, move or ability encode identically. Shapes equal open mode's. |
| 4.15 Hidden spreads never appear | In both modes, encodings are identical across 500 pairs of positions differing only in the opponent's spread (Stat Points and/or nature, the nature counted as hidden **[B2]**) in which everything the player has been shown is identical: at least 100 pairs at team preview, at least 100 on turn 1 and at least 100 after turn 5 (later pairs are found by searching simulated games for two spreads that produced the same observations). Opponent stats appear only as guaranteed ranges and usage-weighted odds **[C11]**; the schema has no other field that could carry a spread (see 4.11). Where two spreads did produce different observations, the encodings may differ only in fields the schema lists as observed values or narrowed odds (500 such pairs, 100%). |
| 4.16 Fast enough for the learner **[C18]** | Simulator + facts + encoder, sustained 10 minutes: ≥ **F** decisions per second (the same floor as 3.7). If it can't be met, the workflow stops and asks. |
| 4.25 Counters and the last 2 turns **[C7]** | ≥ 30 scripted positions, 100%: turns left on weather, terrain, Trick Room, Tailwind and screens; Protect streak; first turn on the field; last move used by each Pokémon; move locks and their timers; and for each of the last 2 turns, each side's actions and targets, who moved first, and damage dealt as % of HP. Built from the player's view only: 200 pairs differing only in unobserved information encode identically. |
| 4.26 No position habits | Team slot order and move order are shuffled each game (test: all orders occur over 10,000 games); bench and move slots carry no position field (schema check). |
| 4.27 Training-exposure table for the test page **[C24]** | From the 100,000 teams: how often each dictionary entry (species, move, item, ability) appears. Saved as a small table in the project. Entries that never appear, and entries below 1 in 10,000 team slots ("rarely seen"; the workflow's number, see "Workflow readings of a decision"), are flagged in it. |

**Tests to write first:** validator batch test, split test, spread-membership test, archetype-file tests and seed test for the generator; dictionary and property comparisons; the Choice Band test; schema introspection tests (4.11, 4.26); scripted-position tests (4.8, 4.13, 4.25); property tests (4.9, 4.10, 4.12); leak tests (4.14, 4.15); benchmark (4.16).

**Proof-of-concept data:** 100,000 teams and about 4,000 games, 1–2 h. Writing the archetype teams and building the description vectors are one-off jobs.

**Exit criteria:** all rows pass; schema file committed with a version number.

**Cleanup:** generated teams and encoded samples under `runs/phase-4/`. **Named exceptions (kept, all inputs the run needs, none of them generated results):** the archetype team file; the description-vector table; the dictionary; the training-exposure table; each with its checksum.

**If it can't pass:** blocking. There is no fallback generator: if the generator can't be built as C15 describes, the workflow stops and asks.

---

## Phase 5: full model and PPO in the real setup; second learning proof

**Risk retired:** that the real-size system (about 5M parameters, full inputs with facts, generated teams, central batched inference) is too slow or doesn't learn, even though the thin slice did. This is the check that **a small self-play run actually learns in our real setup**, followed by a first check on the full pool.

**Depends on:** Phases 2, 3, 4; B5 (the worker count and transport from 0.13; 2 PPO passes), B8 (the operating point from 0.12), B6; A5, A6; C5, C6, C8, C9, C19, C20.

| Goal | Verification (pass/fail) |
|---|---|
| 5.1 Model as specified | Parameter count about 5M (4.5–5.5M) **[B6]**. Outputs: policy and value under those names, plus the opponent-action prediction **[C9]**. One value for the position, between 0 and 1; no per-option win chance **[C8]**. Compact input: 12 Pokémon tokens + field + a few fact tokens. Each legal option is scored from its Pokémon, its move's properties and description vector, its target and that option's facts; a pair's score is the two option scores plus a small interaction term; preview scores the 90 options from the 6 own Pokémon **[A5, C6]**. Description vectors are squeezed by a small learned layer inside the model **[C5]**. Masking exact (illegal pairs probability 0). Shuffling move order and slot order leaves every action's probability unchanged (≤ 1e-4). Forward and backward pass unit tests. |
| 5.2 Batched inference is correct | Output for a position is the same alone or inside a batch of 512 (difference ≤ 1e-4, or ≤ 1e-2 at half precision). No reply ever goes to the wrong game (1,000,000 requests, each checked by ID). |
| 5.3 End-to-end speed with the learner running | Run at the B8 operating point with the B5 worker count and transport and 2 PPO passes (all asserted equal to the values recorded in 0.12 and 0.13). Sustained 30 minutes: decisions per second ≥ 0.70 × E₀. Memory < 12 GB and flat (growth < 5% over the last 20 minutes). |
| 5.4 Accepts closed-sheet inputs | A 10-minute training run with the rules flag "closed" and unrevealed details marked unknown runs with finite losses and unchanged shapes. (Proves readiness only; says nothing about closed-sheet strength.) |
| 5.5 **Self-play learns in the real setup** | Reduced pool (top 25 species; 3 of them held out of training for 5.9, so 22 are trained), teams from the real generator in reduced-pool mode (4.19), full encoder with facts, full-size model, self-play with frozen earlier snapshots at the decided mix (80% current self, 20% earlier snapshots **[A10]**; asserted in the run configuration and measured within ± 2 points over the run's games), opponent prediction on. ≤ 12 h. Final evaluation 1,000 games per yardstick as 500 team-swapped pairs, trimmed sampling. Pass **[A6]**: ≥ 95% vs random **and** ≥ 65% vs max-damage (yardstick v1). Top-choice win rates reported (information only). |
| 5.6 Improving against itself | Final snapshot beats the quarter-way snapshot ≥ 55% over 1,000 games. |
| 5.7 Calibration and health | Same as 2.6 and 2.7 (calibration gap ≤ 0.08; no NaN; policy randomness > 0.1 nats; seat balance 50% ± 4%). |
| 5.8 Opponent prediction logged **[C9]** | Label test of 2.9 passes on the full model. Accuracy is logged at every evaluation and reported next to the accuracy of always guessing the opponent's most common action. No threshold. |
| 5.9 Hold-out report (report only) **[C5]** | 3 of the 25 reduced-pool species (picked by a fixed seed, recorded) never appear in 5.5's training games: 0 appearances (asserted). After 5.5, 1,000 team-swapped games per yardstick with teams that each contain at least one held-out species, once with names shown and once with names hidden. Win rates are reported beside 5.5's. **No pass mark.** |
| 5.10 **Full-pool check [C19]** | A separate 3-hour run from random weights on the **full 100-Pokémon pool** with the full 70/30 generator. Its first attempt uses exactly the settings that passed 5.5. Then 1,000 team-swapped games against the random bot, trimmed sampling: **≥ 70%**. If a later attempt changes a setting through the attempt menu, **5.5 is run again with the changed settings and must pass at its own marks** (and 5.6, 5.7 with it) before the phase can pass. The settings written to the final run configuration are the one set that passed **both** 5.5 and 5.10. If the phase's time cap doesn't leave room for the re-run, the workflow stops and asks. |
| 5.12 **No look-ahead** (decisions.md) | In 1,000 decisions each of evaluation play, frozen-opponent play and learner play: exactly one model forward pass per decision that has more than one legal option (counted by an instrumented wrapper), and the action played is drawn from that pass's policy output alone. While an action is being chosen, no battle is copied or stepped forward for it: the engine's step count for the game is the same with the model choosing as with the same choices replayed from the log (200 games). The fact calculator's calls are counted separately and are the only other use of the simulator's code. The code has no search module (automated search, 0 hits). The same wrapper is reused in 6.1 and 8.4. |
| 5.11 **K is fixed here [C20]** | Updates per hour measured over the final hour of 5.10's run (the real system, hot); 5.3's figure is reported beside it. K = that number × 2 ("about 2 hours" **[A8]**), rounded, written into the run configuration and **frozen** for Phases 6, 9 and the final run. The report shows the arithmetic. |

**Tests to write first:** model unit tests (5.1); the one-forward-pass counter (5.12); batch-equivalence and routing tests (5.2); throughput benchmark with threshold (5.3); closed-mode smoke test (5.4); the hold-out assertion (5.9); evaluation harness reused from Phase 2.

**Proof-of-concept runs:** 5.3 (30 min), 5.4 (10 min), 5.5 (≤ 12 h per attempt, up to 3 attempts, same attempt menu and same exclusions as Phase 2, plus model depth within the 4.5–5.5M size, and **without** the snapshot share, which is fixed at 20% here **[A10]**), 5.10 (3 h per attempt, up to 3 attempts, same menu; a changed setting means 5.5 is run again, see 5.10).

**Exit criteria:** all rows pass; learning curves in the report; the one set of hyperparameters that passed both 5.5 and 5.10, and K, are written to the run configuration used from here on.

**Cleanup:** everything under `runs/phase-5/` (checkpoints, buffers, logs).

**If it can't pass:** blocking. After 3 failed attempts at 5.5 or 5.10 the build stops and asks; nothing outside the menu is tried, and opponent prediction is never switched off by the workflow **[C9]**. After each failed attempt at 5.5 or 5.10 the same opponent-prediction trigger as in Phase 2 is applied (prediction loss above 50% of the gradient reaching the shared layers, averaged over the attempt): if triggered, the workflow writes `phase-5-QUESTION.md` and stops before the next attempt. The failure report compares against Phase 2's curves at equal numbers of games, so the user can see whether the full setup learns more slowly per game (an input or model problem) or only per hour (a throughput problem).

---

## Phase 6: league, gate, yardsticks, rating, plateau, step-down, rollback

**Risk retired:** versions promoted or rejected for the wrong reasons; old versions that can't be loaded and played months later; the stop rule firing wrongly; a learner that has drifted worse burning a day and ending the run. Lower risk than learning itself because it's mostly bookkeeping and statistics, but errors here corrupt every result of the long run.

**Depends on:** Phase 5; A7–A10, A13; C4, C20–C23.

| Goal | Verification (pass/fail) |
|---|---|
| 6.1 Gate rule is implemented exactly | Unit tests at the boundaries over 1,000 games: 549.5 wins vs best fails, 550 passes; 449.5 vs an older version fails, 450 passes; draws (ties and 150-turn caps) count as half; every check is 500 team-swapped pairs (test: each team pair appears exactly twice with teams reversed and P1/P2 alternated); the older versions are played only if the check vs the best passes, and their selection follows **[A7]** (5 newest + 5 spread through history, at most 10) for league sizes 1, 2, 11 and 40. Both sides use trimmed sampling **[C4]**, each action from one forward pass with no look-ahead (5.12's counter, asserted over one full check). Training pauses during a check. |
| 6.2 **Gate statistics behave as intended** | Simulation with coin-flip players of known strength, 100,000 trials each: at a true 50% the challenger is promoted in ≤ 0.2% of checks; at 55%, in 45–55%; at 60%, in ≥ 99.9%. Margin of error at 1,000 games confirmed as ± 3.1% (95%). |
| 6.3 Same-versus-same on the real engine | One checkpoint against itself, 5 checks of 1,000 games: every result within **45–55% [C18]**; never promoted. |
| 6.4 **League compatibility** | Each stored version carries: schema version, dictionary and description-table checksums, model configuration, Showdown commit, yardstick version, training step. A saved version loaded in a fresh process reproduces its outputs on 100 fixed positions (difference ≤ 1e-5). Loading a version with a mismatched schema fails with a clear message rather than playing wrongly. A tiny "golden" version file is committed as a test fixture and must load and play a full game in every later phase. |
| 6.5 Opponent mix is as configured | Over 10,000 sampled games the shares match **[A10: 80% self / 20% past]** within ± 2 points; with weighting on, harder opponents are drawn more often (monotone in measured win rate). Only the learner's side of games against frozen opponents enters training data (asserted). Frozen opponents' weights are byte-identical before and after 100 updates. Frozen opponents play with trimmed sampling and the learner with full sampling (asserted and tested) **[C4]**. |
| 6.6 Yardsticks are logged and kept out of training | Every snapshot gets two logged results (random, max-damage v1), trimmed sampling. Each promoted version also gets its top-choice win rate against both bots, logged as information only **[C4]**. 0 yardstick games in training data (asserted in code and tested). Each of the model's actions in yardstick play comes from one forward pass with no search (5.12's counter, asserted over one full yardstick measurement: 100% of sampled decisions). |
| 6.7 Plateau rule | Fed scripted gate outcomes: stops after exactly **12** consecutive failures **[A9]**; resets on promotion; rollbacks and step-downs don't reset it; the count survives a restart; on stop the run halts cleanly, deletes nothing, remains resumable and writes the plateau summary. The summary is checked for its required contents: the reason it stopped, the version list with **each version's rating [C23]**, the yardstick table, and the last 12 gate results with the rule each failed (test fails naming any that is missing). |
| 6.8 **The whole loop works end to end** | A ≤ 3 h run on the reduced pool (top 25) from random weights with a shortened K (a check about every 15 minutes): ≥ 3 promotions (V1, V2, V3); each has a complete record (games, win rates vs best and vs older versions, yardstick results, rating); version numbers have no gaps or duplicates; win rate vs random is higher at V3 than at V0. |
| 6.9 Gate cost | Measured time per check at league sizes 1, 11 and 40 (extra versions made by copying). At the K fixed in 5.11 **[A8, C20]**, checks take ≤ 10% of total time. The time for rating games and top-choice games per promotion is measured and reported separately. |
| 6.10 Step-down on stall **[C21]** | Fed scripted gate outcomes: at exactly the 6th failed check in a row the learning rate and the exploration bonus are both halved (values checked); nothing more happens at failures 7–11; the run still stops at 12; a promotion resets the failed-check count; a later streak of 6 steps down again; after 3 step-downs in the run there is never a 4th. The step-down count and current values survive a restart and are stamped in every checkpoint. |
| 6.11 Rollback when clearly worse **[C22]** | Fed scripted results: below 45% against the current best at two checks in a row ⇒ the best version's weights and optimiser state are reloaded and training continues from them (weights byte-identical to the stored best); one such result, or two that aren't consecutive, ⇒ no rollback; exactly 45.0% is not "below". Both checks still count as failed for the plateau rule, and the rollback doesn't reset any count or the step-down level. The best version's optimiser state is on disk at all times (checked after every promotion in 6.8). |
| 6.12 Not-a-number guard **[C22]** | With a not-a-number value injected into one update: that update is skipped, the last checkpoint is reloaded and training continues (5 of 5 trials); no bad value is ever written to a checkpoint or a stored version. The third trigger within 24 hours writes an alert. |
| 6.13 Strength rating **[C23]** | Every promoted version gets an Elo-style rating from its gate games plus 1,000 team-swapped games against each fixed reference version. Unit tests: fed exact results between synthetic players, a 60% score gives a 70-point gap (± 1) and the order of 10 players of known strength is recovered; ratings are identical when recomputed from the stored results. Rating games never enter training data (asserted). In 6.8 every promoted version has a rating and V3's is above V0's. The reference versions never change once fixed (tested across a restart). The rating is one joint fit over all stored gate and reference results, refreshed for every version at each promotion, so versions rated before V5 or V15 existed sit on the same scale as later ones; no earlier version plays extra games when a reference appears. Tested with scripted results: after a new reference is fixed, every version's refreshed rating equals an independent recomputation from the stored results, and each stored rating lists the references that existed when it was computed. "1,000 games against each reference" is the workflow's reading of **[C23]**, logged. |
| 6.14 Weekly report **[C21]** | With a simulated clock, a report is produced every 7 days of run time with: the current rating and rating gained **[C23]**, promotions, games played, disk used, step-downs and rollbacks so far. There is no time limit on the run. |
| 6.15 Fixed seed schedules **[A14]** | The seeds and team pairs of every gate, yardstick, rating and final-test game come from a schedule computed from the run seed, the kind of game and an index (the check number for gate games), never from the clock or from training state. Tests: (a) for 100 check numbers, the gate schedule computed before and after a process restart is identical (seeds and team pairs, 100 of 100); likewise for 3 sampled indices of each other kind (yardstick, rating, final test): the same index reproduces the identical seed and team-pair list after a restart (100% of the 3 per kind); (b) different check numbers give different team pairs (gate checks use fresh pairs each time: 0 repeated pairs across 50 checks); (c) yardstick games and rating games each use **one fixed set** of seeds and team pairs for the whole run: identical for 5 different snapshots and across a restart; (d) the final 1,000-game evaluations of the learning proofs use a fixed schedule recorded in the report; (e) in 6.8, every gate, yardstick and rating game's logged seed and teams equal the schedule's (100%), and an interrupted check that restarts replays the same schedule from its start; (f) no schedule seed is ever used by a training game (asserted). Test-page games log their seed and are replayable (1.4). |

**Tests to write first:** the seed-schedule tests (6.15); boundary tests (6.1); the simulation (6.2); save/load/mismatch tests and the golden fixture (6.4); sampler tests (6.5); the state-machine tests for plateau, step-down and rollback (6.7, 6.10, 6.11); the injected not-a-number test (6.12); rating maths tests (6.13).

**Proof-of-concept runs:** 6.3 (about 10 min), 6.8 (≤ 3 h).

**Exit criteria:** all rows pass.

**Cleanup:** everything under `runs/phase-6/`. **Named exception (kept):** the tiny golden version fixture in the test folder (well under 1 MB).

**If it can't pass:** blocking. If only the weighted opponent choice in 6.5 fails, fall back to uniform choice of past versions, as **[A10]** itself allows, and log it; that isn't a phase failure.

---

## Phase 7: around-the-clock robustness

**Risk retired:** a multi-week run dying from a crash, a corrupted checkpoint or a full disk. Sleep, battery, heat, notifications and backup are the user's side and nothing is built for them **[A12, C26]**. Lower than the earlier risks because the techniques are well known, but it has to be proven before the soak test, which depends on it.

**Depends on:** Phase 6; A11, A13, A14; C21, C22, C26.

| Goal | Verification (pass/fail) |
|---|---|
| 7.1 Checkpoints can't be corrupted | `kill -9` at random moments during checkpoint writing, 20 trials: every restart loads a valid checkpoint (checksum verified). The last 3 rolling checkpoints are kept. |
| 7.2 **Resume restores everything** | Run 50 updates, kill, resume: model, optimiser state, update count, league, gate history, plateau count, step-down count with the current learning rate and exploration bonus, the count of consecutive below-45% checks, the not-a-number guard's count, ratings and reference versions, the weekly-report schedule, opponent-choice statistics, yardstick history and run configuration hash all restored (compared field by field). Work lost ≤ one checkpoint interval **[A11: 10 min]**. No duplicated or skipped version numbers. Metrics continue without a gap in step numbers. |
| 7.3 Any process can die | `kill -9` of each in turn (a Node worker, the inference process, the trainer, and the gate runner mid-check): automatic recovery within 60 s, 5 of 5 trials each. An interrupted gate check restarts from zero; no game is counted twice. |
| 7.4 Supervisor behaves | Restarts with back-off; after 5 crashes in 10 minutes it stops and writes an alert file (tested with a deliberately crashing child). |
| 7.5 Stops and alerts are files and `status` only **[C26]** | Each stop or alert (crash loop, disk cap, low free disk, plateau, throughput drop, draw rate above 1%, discarded games above 0.1%, third not-a-number in a day) writes an alert file and appears in `status` (one injected case each, all pass). Nothing else is built: the code contains no keep-awake command, no notification call and no backup or copy outside the project folder (automated search of the code, 0 hits). |
| 7.6 Throughput alert | A throughput drop below 50% of the rolling norm for 15 minutes raises a logged alert, visible in `status` (monitoring only; nothing is paused or changed). |
| 7.7 Disk policy | Simulated 50 snapshots with 10 promotions: exactly the files in **[A13]** remain (every promoted version, the last 3 rolling checkpoints, all gate, yardstick and rating results and metrics, full logs for 1 in 1,000 training games and 20 games per gate check; failed snapshots deleted), plus the current best version's optimiser state **[C22]**. Injected "project disk use ≥ 50 GB" (the cap) and "free disk < 10 GB": clean pause, resumable. Measured disk growth per training hour is in the report, with a projection of how long the 50 GB cap lasts. |
| 7.8 Monitoring | After a 15-minute run every series has data: gate results, yardstick win rates, rating, losses, opponent-prediction accuracy, decisions per second, games per day, draw and cap rate, memory, thermal reading. The run's operating point, worker count and transport are logged at start and equal the configured ones **[B5, B8]**. A one-screen `status` command prints the current version and its rating, last gate result, plateau count, step-down level, rollbacks, throughput, the latest weekly report and any alert. |
| 7.9 One frozen run configuration | A single configuration file drives the run; its hash (lock files included) is stamped into every checkpoint; resuming with a different hash is refused unless explicitly overridden, which starts a new numbered segment in the run history. |
| 7.10 Reboot helper provided, not installed | A launchd agent file and a one-line install command exist and pass a syntax check (`plutil -lint`). Nothing is installed **[A11]**. |

**Tests to write first:** kill-during-write test; resume field-comparison test; kill matrix; supervisor back-off test; alert-file tests and the code search (7.5); injected disk-cap guard; throughput-alert test; retention test; monitoring smoke test.

**Proof-of-concept runs:** short runs of minutes each; about 2 h in total.

**Exit criteria:** all rows pass.

**Cleanup:** everything under `runs/phase-7/`; confirm no stray worker processes remain (`pgrep` returns nothing).

**If it can't pass:** blocking; the soak test is meaningless without it.

---

## Phase 8: test page

**Risk retired:** little; it's ordinary application work and nothing else depends on it. It sits here so it can't delay the risky phases. It's still required by decisions.md, so it's built before the plan ends.

**Depends on:** Phases 4, 5 and 6 (team validation, inference, loading a version). Scope per **[A15]**, **[C4]**, **[C8]**, **[C24]**: a minimal local web page.

| Goal | Verification (pass/fail) |
|---|---|
| 8.1 Save your own team; any legal team is accepted **[C24]** | Pasting a team in Showdown's export format: a team that is legal under the game's rules (Reg M-D) is saved and survives a server restart; an illegal one is rejected with the validator's message (10 legal and 10 illegal fixtures, 20 of 20 correct). 5 more legal fixtures contain things outside the training pool or rarely or never seen in training (an off-pool species, a never-seen move, item and ability): all 5 are accepted, each with a warning that lists exactly those entries, read from the training-exposure table (4.27). An all-pool, commonly seen team shows no warning. |
| 8.2 Play a full game against the model | Automated browser test: 20 complete games (preview, both slots, targets, switches, Mega Evolution, forced switches) played by a scripted clicker to a result, 0 errors. 5 further games with the off-pool fixture teams also finish with 0 errors, and any fact that can't be computed is shown as 'not computed' **[C12, C24]**. The model's side gets a fresh random team from the generator each game. Open sheets shown to the human, without the model's natures. |
| 8.3 Only legal actions are offered | In those games: **0 invalid choices; unavailable refusals handled and counted [C1]** (a refused button is explained and removed, and the user picks again). |
| 8.4 The page uses the training path | For 200 positions, the inputs the page sends to the model are identical to what the training encoder produces for the same position. The model's action on the page comes from one forward pass with no look-ahead (5.12's counter, asserted over the 20 browser-test games). |
| 8.5 Win chance is shown | "Model thinks it wins X%" appears each turn, including at preview, and equals the value output for that position (checked in the browser test). One number for the position; no per-option win chances and no opponent-action prediction are shown **[C8, C9]**. The model's odds for each of its own options are not shown on the page either (asserted in the browser test: nothing on the page reveals the model's choice before the user has chosen); they are written to the saved game's log. goal.md's note on C8 mentions those odds; leaving them off the test page is a workflow reading, listed for the user. |
| 8.6 Any league version can be chosen | Works with V0 (random weights) and with the golden fixture from Phase 6. The latest promoted version is preselected. |
| 8.7 Responsive | Model reply within 1 s at the 95th percentile, measured with the Mac otherwise idle and again while training is running. |
| 8.8 The model plays as it's measured **[C4]** | By default the model's moves use trimmed sampling (same function as 2.8, asserted). A "top choice only" switch exists; with it on, the played action is the highest-probability option in 100% of 200 decisions. |
| 8.9 The user's games stay out of training | Finished games are saved in their own folder; 0 of them in training data (asserted). A game the user quits is not recorded as a result. |
| 8.10 Text battle log **[A15]** | In the 20 browser-test games the page shows a text battle log. After every turn it contains, in order and as readable text, every event of that turn that the human's side is allowed to see (compared with the game's own log for the human's seat: 0 events missing, 0 out of order). Nothing from the model's private view appears in it, including the model's natures (0 occurrences). |
| 8.11 Local only **[A15]** | The server listens on the loopback address only (read from the listening socket and asserted). A connection to the Mac's own network address on the same port is refused (tested). During the browser test the page makes 0 requests to any address other than `localhost`. |

**Tests to write first:** the browser end-to-end test, team fixtures (legal, illegal, off-pool), the input-equality test, the sampling-switch test, the battle-log comparison, the loopback-only test.

**Proof-of-concept runs:** none.

**Exit criteria:** all rows pass, including the text battle log (8.10) and local-only (8.11).

**Cleanup:** saved test teams, browser test artefacts, any downloaded browser binaries outside the project.

**If it can't pass:** **skippable [A1]**. Write `phase-8-FAILED.md`, park the work on `wip/phase-8`, continue to Phase 9, and list it as an open item in the launch-readiness report.

---

## Phase 9: soak test and launch readiness

**Risk retired:** problems that only appear after hours: memory leaks, heat-driven slowdown on a fanless Mac, disk growth, drift, rare crashes. Last because it needs the finished system and its exact final configuration.

**Depends on:** Phases 1–7 passed (Phase 8 passed or formally skipped).

**The soak:** the **exact production configuration** (see "Final run configuration" below: full 100-Pokémon pool from the first game **[C19]**, the 70/30 generator, the ~5M model, the operating point, worker count, transport and 2 PPO passes chosen by the B5 and B8 rules, the fact code path chosen by the B7 rule, league, gate at the K fixed in 5.11, step-down, rollback, rating, supervisor, guards) from random weights for **8 h continuous [A2]**, on mains. Sampled every minute: throughput, memory per process, swap, `pmset -g therm`, disk.

| Goal | Verification (pass/fail) |
|---|---|
| 9.1 Stays up | 0 unrecovered failures. Unplanned supervisor restarts ≤ 2, each explained in the report. Any not-a-number guard trigger is explained in the report. |
| 9.2 Throughput holds | Mean decisions/s in the final hour ≥ 85% of hour 2's; no single hour below 75% of hour 2's. Hour 2's mean ≥ 0.70 × E₀. |
| 9.3 No memory leak | Total memory growth over the last 6 h < 50 MB per hour (fitted slope); peak < 12 GB; swap growth < 1 GB; memory pressure never "critical". |
| 9.4 Heat | Thermal reading logged every minute; minimum reported speed limit recorded. Pass/fail is by 9.2 (throttling is expected on this machine; collapse is not). |
| 9.5 Disk | Growth matches Phase 7's measured rate within ± 25%; 30-day projection stays under 25 GB (half the 50 GB cap **[A13]**). |
| 9.6 Recovery under real load | One planned `kill -9` of the trainer at about hour 4 and one of a Node worker during a gate check: both recover automatically; work lost ≤ 10 minutes; counters consistent afterwards. |
| 9.7 Gate and league live | ≥ 3 gate checks completed with full records; at least V1 promoted over V0, with a rating; yardstick results logged for every snapshot. |
| 9.8 It's learning on the full pool | Win rate vs random at the end of the soak ≥ 70% (1,000 games, trimmed sampling). A weak bar on purpose: the soak proves stability, Phase 5 proved learning, and 5.10 already checked the full pool. |
| 9.9 Projection for the final run | Report states measured games per day, gate checks per day, time per check, rating and top-choice games per promotion, the draw and cap rate, and disk per day. |
| 9.10 Clean start for the real run | After cleanup: no checkpoints, league, models or logs from any phase remain, and no preview model is kept **[C25]**; the kept input tables (stats and buckets, archetype teams, description vectors, dictionary, exposure table) match their checksums; the final run's configuration file and its hash are committed; a dry-run of the launch command validates the configuration and exits without training. |
| 9.11 Runs as the rules chose **[B5, B7, B8, C15]** | The soak and the committed final run configuration use the format id `gen9championsvgc2026regmd` (read back from the running battles in every worker, as in 1.1), the opponent mix 80/20 **[A10]**, the operating point recorded in 0.12, the worker count, transport and 2 PPO passes recorded in 0.13, and the fact code path recorded in 0.14: configuration values equal the recorded ones (compared field by field), and the values read from the running soak (worker processes, how the cores are used, passes per batch, which fact code path answered) equal the configuration. |

**Tests to write first:** the soak monitor and its pass/fail analysis (tested on synthetic logs containing a planted leak and a planted slowdown, both of which it must flag).

**Proof-of-concept runs:** the 8 h soak. A failed soak is re-run in full after the fix (up to 3 attempts).

**Exit criteria:** all rows pass; `docs/verification/phase-9.md` and `docs/verification/launch-readiness.md` committed.

**Cleanup:** everything under `runs/`; confirm no leftover processes. The final run starts from fresh random weights, not from the soak. The first trained model the user plays is from the real run **[C25]**.

**If it can't pass:** blocking. Report which of 9.1–9.11 failed with the minute-by-minute data summarised in a table.

---

## Final run configuration

One file, committed with its hash in Phase 9. Every line is a decision or a number fixed during the build; none may be changed by the workflow.

| Setting | Value | Source |
|---|---|---|
| Format | Champions VGC doubles, Bo1, Reg M-D rules (format id `gen9championsvgc2026regmd`), open team sheets with the opponent's nature removed; Mega Evolution only | B1, B2, C15 |
| Pinned inputs | Showdown `24c80eefdadc02bbcac1d3a3e69c9f89dad244f7`; Reg M-C stats, cutoff 1500, Sep–Nov 2026 blend | A4, B3 |
| Pool | The full 100 pool entries (built by the C13 rule, check 1.9) from the first game; no staging | B4, C13, C19 |
| Operating point | All cores, or performance cores only: whichever the B8 rule chose in 0.12, run exactly as recorded there | B8 |
| Workers and transport | The worker count and transport the B5 rule chose in 0.13 | B5 |
| Fact code path | The path the B7 rule chose in 0.14 | B7 |
| Teams | Each team drawn independently: 70% Showdown random-doubles (pool species equally likely, usage spreads) + 30% from the 100 archetype teams (spreads re-drawn); 10% of Pokémon with a plausible unusual spread | C15, C17 |
| Model | ~5M-parameter transformer, PyTorch on MPS, fp16 + `torch.compile`; joint policy scored by content; one value; opponent-action prediction (weight 0.1, a workflow reading of "small weight") | B6, A5, C6, C8, C9 |
| Inputs | Schema version from Phase 4: properties + description vectors + names (hidden in 25% of training games, a workflow reading of "a share"); full Champions dictionary with ~20% spare; counters and last 2 turns; facts per C10–C12; closed-sheet markers | C5, C7, C10–C12, C14 |
| Start | Random weights, fixed seed, `runs/final/` | decisions.md, A14 |
| Reward and game end | Win 1, loss 0, draw 0.5; 150-turn cap; discount 1 | C2 |
| Move choice | Learner: full sampling in training. Everything else: trimmed at 5% of the favourite. Always straight from one forward pass; no look-ahead | C4, decisions.md |
| Seeds | One run seed; fixed seed and team-pair schedules for gate, yardstick and rating games; every game replayable | A14 |
| PPO settings | 2 passes per batch (fixed). Every setting on Phase 5's attempt menu: the one set of values that passed both 5.5 and 5.10. The opponent mix is not one of these | B5, A6, C19, Phase 5 |
| Opponent mix | 80% current self, 20% past versions weighted toward the hard ones. Fixed; the same mix 5.5 and 5.10 were passed on. Phase 2's snapshot-share knob has no effect here | A10 |
| Gate | Every K updates (K from 5.11, about 2 hours). 1,000 games vs the best as 500 team-swapped pairs, ≥ 55%; then 1,000 vs each of up to 10 older versions, never below 45%; draws half; training paused | A7, A8, C20 |
| Yardsticks | Random bot and max-damage bot v1 for every snapshot; top-choice win rates per promotion (information) | C3, C4 |
| Rating | Elo-style, one joint fit refreshed at every promotion, from gate games plus 1,000 games against each of 3 fixed reference versions per promotion (V0, V5 and V15, a workflow reading: C23 doesn't name them) | C23 |
| Step-down | After 6 failed checks in a row, halve learning rate and exploration bonus; at most 3 times | C21 |
| Rollback | Below 45% vs the best at two checks in a row: reload the best version's weights and optimiser state. Not-a-number guard on every update | C22 |
| Stop | 12 failed checks in a row: clean halt, resumable, nothing deleted, plateau summary. No time limit; weekly report | A9, C21 |
| Recovery | Checkpoint every 10 minutes; supervisor; stop with an alert after 5 crashes in 10 minutes | A11 |
| Disk | A13 retention plus the best version's optimiser state; pause at 50 GB of project use or under 10 GB free | A13, C22 |
| Sleep, alerts, backup | Nothing built; alert files and `status` only | A12, C26 |

---

## Launch-readiness checklist

Written to `docs/verification/launch-readiness.md` with a link to the evidence for each line. Every box must be ticked (or, for the test page only, marked "skipped, see report").

**Decisions**
- [ ] Section A, B and C answers are recorded in `docs/decisions.md`
- [ ] The B5, B7 and B8 rules were applied when Phase 0 finished, and the chosen operating point, worker count, transport, 2 PPO passes and fact code path are recorded and are the ones in the final run configuration (Phases 0, 9)
- [ ] Every longer phase cap used was logged **[Phase time limits]**
- [ ] Every "workflow reading of a decision" that was used is listed here for the user with its value (among them: prediction weight 0.1, names hidden 25%, reference versions V0/V5/V15, "rarely seen" under 1 in 10,000, the max-damage bot's assumed spread and random leads, the B5 end-to-end rate, no spread fields in the input, no per-option odds on the test page)
- [ ] Check 4.5 was answered by the user before Phase 4 passed, and the answer is recorded in `docs/decisions.md`
- [ ] Phase 0's report reads GO and no longer carries the draft's "waiting for the user" wording; its frozen-numbers table states the format each number was measured under (Phase 0)
- [ ] "Made during build" section lists every small decision
- [ ] Showdown commit and usage stats are pinned and recorded **[A4]**
- [ ] No user decision was changed by the workflow; every `QUESTION` file was answered by the user

**Correctness**
- [ ] Legal-action list sound and complete, built from the player's view; refusals handled and counted (Phase 1) **[C1]**
- [ ] Each side sees only its own allowed information; opponent natures hidden (Phases 1, 4) **[B2]**
- [ ] Games end as decided: 150-turn cap, draws 0.5, no discount (Phases 1, 2) **[C2]**
- [ ] Every game ran under the Reg M-D format id, in the engine, the validator and the soak (Phases 1, 4, 9) **[C15]**
- [ ] No look-ahead: one forward pass per decision in gate play, yardstick play and on the test page (Phases 5, 6, 8)
- [ ] Fact suite 100% pass on computed facts, 100% pool coverage, every exception explained, 'not computed' share ≤ 1% (Phase 3) **[C12]**
- [ ] All C10 fact groups present and right; narrowing never ruled out the truth (Phases 3, 4) **[C10, C11]**
- [ ] Pool list built by the C13 rule and A3-tested in Phase 0; re-verified identical in Phase 1: 100 entries, no Mega or cosmetic entries, battle-different forms separate (Phases 0, 1) **[A3, B4, C13]**
- [ ] All generated teams legal, pool-only, built 70/30 as decided, random-part species within the equal-share band, Mega count as the generator's; archetype file intact (Phase 4) **[C15]**
- [ ] Dictionary covers all Champions data with spare slots; description-vector table saved and checked (Phase 4) **[C5, C14]**
- [ ] Closed-sheet readiness: markers on every opponent detail, always "known" under open sheets, no input field for the opponent's nature or Stat Points, rules flag present, closed mode leak-free, model accepts closed inputs (Phases 4, 5)
- [ ] Yardstick bots frozen at v1 and never used in training (Phases 3, 6) **[C3]**
- [ ] Trimmed sampling everywhere outside training; full sampling for the learner in training (Phases 2, 6, 8) **[C4]**

**Learning**
- [ ] Thin-slice learning proof passed (Phase 2)
- [ ] Real-setup learning proof passed on the 80/20 opponent mix the final run uses (Phase 5) **[A10]**
- [ ] Full-pool 3-hour check passed, ≥ 70% vs random, with the same settings that passed the real-setup proof (Phase 5) **[C19]**
- [ ] Win chance calibrated (Phases 2, 5)
- [ ] Opponent prediction was on in every proof; hold-out report written (Phases 2, 5) **[C5, C9]**

**Versioning**
- [ ] Gate rule exact at the boundaries; statistics as intended; same-vs-same never promotes (Phase 6)
- [ ] Stored versions reload identically; mismatches refused; golden fixture loads (Phase 6)
- [ ] Opponent mix as configured; plateau rule correct and resumable (Phase 6)
- [ ] Gate, yardstick and rating games follow fixed seed schedules that survive a restart (Phase 6) **[A14]**
- [ ] K fixed from the real system's hot speed and frozen (Phase 5) **[C20]**
- [ ] Step-down, rollback and not-a-number guard tested; best version's optimiser state kept (Phases 6, 7) **[C21, C22]**
- [ ] Rating computed for every promoted version; reference versions fixed; rating shown in `status`, the weekly report and the plateau summary (Phases 6, 7) **[C23]**

**Operations**
- [ ] Checkpoint and resume proven under kills (Phase 7)
- [ ] Disk cap guard (50 GB) and retention working (Phase 7)
- [ ] Monitoring, `status` and the weekly report working; stops and alerts appear as files and in `status` (Phase 7)
- [ ] 8-hour soak passed: throughput, memory, disk, recovery (Phase 9)

**Ready to launch**
- [ ] All fast tests pass on `main`; `git status` clean; nothing pushed
- [ ] `runs/` is empty; no leftover processes; no model from the build kept **[C25]**
- [ ] Final run configuration committed with its hash and matching the table above; launch command dry-run passes
- [ ] Projected games per day, checks per day and disk per day stated
- [ ] Test page passed (including the text battle log and local-only checks), or skipped with a report
- [ ] Mac on mains, lid open, idle sleep prevented, automatic update restarts off; optionally `runs/` excluded from Spotlight (user; nothing is built for these **[C26]**)
- [ ] The user knows there is no backup and no notification: stops are visible only in `status` and the alert files **[C26]**
- [ ] The exact launch command and the stop/resume/status commands are written at the top of the report

**The workflow stops here. Launching the final run is the user's step.**
