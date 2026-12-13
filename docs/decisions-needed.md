# Decisions needed

Big decisions that would otherwise stop the unattended build. Companion to [implementation-plan.md](implementation-plan.md). Nothing here changes [decisions.md](decisions.md); where an existing decision looks risky or ambiguous it's raised as a question.

> **Section A answered on 2026-12-13.** The answers are recorded in [decisions.md](decisions.md#build-and-run-decisions-a1a15). Where they differ from the recommendations below: **A1** adds an independent validity review before stopping; **A5** is **joint** (not sequential); **A12**: nothing is built for sleep, battery or heat (the user handles it); **A13** caps project disk use at **50 GB**. Section B waits for Phase 0.

**How to use this file**

1. Answer **Section A** now. Each item has a recommendation; writing "accept" is enough.
2. The workflow runs **Phase 0** and writes `docs/phase-0-decision-report.md`, then stops.
3. Answer **Section B** from that report. The workflow then runs Phases 1–9 without stopping for you.

The plan refers to these by ID (A1, B3…) and quotes the recommended value in square brackets, so it can run as written if you accept everything.

## Before the workflow starts (actions, not decisions)

Things I noticed on this machine that only you can do:

| Action | Why |
|---|---|
| **Plug the Mac in and keep it plugged in.** | The framework benchmark's `env.json` says it ran on **battery power** (41% at the time of writing). Battery numbers can be lower than mains numbers, and around-the-clock training is impossible on battery. Consider re-running the benchmark on mains before trusting it. |
| Know that the Mac is a **MacBook Air (fanless)**. | It has no fan, so it slows itself down when hot. Burst speed and all-day speed will differ. Phase 0 measures the all-day number, and every budget in the plan uses that one. A hard, ventilated surface (or a cooling stand) is worth real throughput. |
| Keep the **lid open**. | With the lid closed and no external display macOS sleeps regardless of `caffeinate`. Overriding that needs `sudo pmset disablesleep`, which the workflow won't run. |
| Turn off automatic macOS update restarts for the duration. | A forced restart ends the run until someone logs in. |
| Pre-approve the workflow's downloads: the `pokemon-showdown` repository and `@smogon/calc` via pnpm, PyTorch and/or MLX via uv, and usage-stat files from `smogon.com/stats`. | Otherwise the first permission prompt stalls the night. |

## Section A: decide now

### A1. What happens when a phase can't pass its verification overnight
- **Why it matters:** every phase, every night. Without a rule the workflow either loops forever or quietly lowers the bar.
- **Options**

| Option | Trade-off |
|---|---|
| a. Up to 3 fix-and-rerun attempts, then **stop the whole workflow** and write a failure report | Safest. A stuck phase costs the rest of that night. |
| b. Up to 3 attempts, then **skip** to the next phase | Keeps moving, but later phases build on something unproven. Wrong for almost every phase here, since they depend on each other. |
| c. Stop for blocking phases, skip only for phases nothing depends on | Best use of the night. Only the test page (Phase 8) qualifies. |

- **Recommendation: c**, with three fixed rules:
  1. An "attempt" is diagnose → fix → re-run that phase's full verification. Max **3 attempts** per failing check, and a **wall-clock cap per phase** (in the plan).
  2. The workflow may **never change a pass/fail threshold, delete a failing test or narrow a test's scope** to get through. If it believes a threshold is wrong it stops and says so.
  3. On stop: unfinished work goes to a local branch `wip/phase-N` (nothing half-done on `main`), generated data is cleaned up, and `docs/verification/phase-N-FAILED.md` explains what failed, what was tried and what it would try next.

### A2. How long the build may run, and how much compute it may spend proving things
- **Why it matters:** "overnight" won't cover this. My estimate is **4–6 days of round-the-clock running** after you answer Section B, mostly proof-of-learning runs and the soak test.
- **Options**

| Option | Trade-off |
|---|---|
| a. Run continuously, day and night, until done or stopped | Fastest. The Mac is unusable for anything else meanwhile. |
| b. Nights only (e.g. 22:00–08:00), pausing by day | Roughly 2.5× longer on the calendar. Long proof runs must pause and resume cleanly, which only exists after Phase 7. |
| c. Continuous, with smaller proof runs (half the budgets in the plan) | Saves about 1.5 days. Weaker evidence that learning works before the long run. |

- **Recommendation: a**, with these compute caps (they appear in the plan): Phase 2 learning proof ≤ 8 h of training per attempt, Phase 5 learning proof ≤ 12 h per attempt, Phase 9 soak **8 h**.

### A3. "Stop and ask if Champions data is thin" versus "never stall"
- **Why it matters:** the two rules collide unless "thin" is defined and the stop happens at one known point.
- **What I already saw (light check, not Phase 0's job):** Smogon's November 2026 stats list `gen9championsvgc2026regmc` with about **1.06 million battles** (single games) and a best-of-3 variant with about 170,000. So a Champions doubles format with real data appears to exist. Phase 0 still has to confirm it properly.
- **Options**

| Option | Trade-off |
|---|---|
| a. Phase 0 is the only "stop and ask" point. It applies a written sufficiency test and reports pass/fail. After that the format and data are frozen | No surprise stops later. Needs a definition of "thin" now. |
| b. As (a), and the team-generator phase may also stop if the detail turns out too poor for some Pokémon | Stricter, but can stall mid-build. |
| c. No numeric test; Phase 0 just shows the numbers and you judge | Fine too, since Phase 0 stops anyway. |

- **Recommendation: a.** "Sufficient" means all of: a doubles, single-game Champions format exists in the pinned Showdown; **≥ 200,000 battles** in the latest full month; moves, items, abilities, spreads and teammates are published per Pokémon; and the **100th-ranked Pokémon has ≥ 2,000 team appearances**. If any part fails, Phase 0's report says **STOP** at the top and the workflow doesn't continue even if you approve everything else. After Phase 0, sparse detail for individual Pokémon is handled by the generator (already agreed in decisions.md), not by stopping.
- **Note:** the agreed scope says "the format with the most data" and "single games". Those agree today (the single-game ladder is about 6× bigger). If Phase 0 finds they disagree, it reports it under B1.

### A4. Pin the Showdown version and the usage-stats month, or follow updates
- **Why it matters:** Phases 0–9 and the whole final run. Showdown changes weekly; Champions is new, so mechanics fixes are likely. A mid-run change makes old league versions play a slightly different game and invalidates the fact tests.
- **Options**

| Option | Trade-off |
|---|---|
| a. Pin one exact Showdown commit and one stats month at Phase 0; never change during build or the first run | Stable and reproducible. Misses bug fixes and metagame shifts. |
| b. Pin during the build, re-pin once just before the final run (re-running all fact and engine tests) | Freshest start. Costs about half a day of re-verification and may surface new failures at the worst moment. |
| c. Follow updates continuously | Not recommended: league versions stop being comparable. |

- **Recommendation: a.** Upgrades happen between training runs, never during one, and always re-run the Phase 1 and Phase 3 suites. Each checkpoint records the Showdown commit it was trained on.

### A5. One joint choice for both active Pokémon, or two linked choices
- **Why it matters:** fixes the policy head, the action mask and how PPO computes probabilities. Needed from Phase 1 (action space) and Phase 2 (first training). Changing it later means retraining.
- **Options**

| Option | Trade-off |
|---|---|
| a. **Joint:** one choice over every legal pair of actions | Exact coordination. Several hundred combinations per turn, a big output layer, more parameters spent on rarely used pairs. |
| b. **Sequential:** choose slot A, then choose slot B knowing A's choice | Small heads, still a true joint probability (the two are multiplied), handles "both can't switch to the same Pokémon" and "one mechanic use per turn" naturally. Slightly more code; two head evaluations per turn. VGC-Bench takes this route. |
| c. **Independent:** two separate choices, conflicts fixed afterwards | Simplest and fastest, but the model can't coordinate (focus fire, Protect plus attack), which is the heart of doubles. |

- **Recommendation: b.** For team preview: one choice among the 90 possible "bring 4, lead 2" combinations.

### A6. What counts as "proof that it learns"
- **Why it matters:** Phases 2 and 5 pass or fail on this. Too strict and the build stops on a healthy system; too loose and a weak learner reaches the long run.
- **Options** (win rates over 1,000 games each, model trained by self-play only, never against the yardsticks)

| Option | Phase 2 (tiny setup, ≤ 8 h) | Phase 5 (real setup, reduced pool, ≤ 12 h) |
|---|---|---|
| a. Lenient | ≥ 85% vs random | ≥ 90% vs random, ≥ 50% vs max-damage |
| b. Moderate | ≥ 90% vs random, ≥ 55% vs max-damage | ≥ 95% vs random, ≥ 65% vs max-damage |
| c. Strict | ≥ 95% vs random, ≥ 70% vs max-damage | ≥ 98% vs random, ≥ 80% vs max-damage |

- **Recommendation: b**, plus two bot-independent checks in both phases: the newest snapshot beats its own quarter-way snapshot **≥ 55%**, and the predicted win chance is calibrated (when it says 70%, it wins about 70%). Honest caveat: nobody knows yet how fast pure-zero, win/loss-only PPO climbs past a max-damage bot on this machine. That's exactly what these phases exist to find out. If (b) fails after 3 attempts the workflow stops and shows you the learning curves.

### A7. Gate details the agreed rule leaves open
- **Why it matters:** Phase 6. "About 1,000 games per check" doesn't say whether that's per opponent, and "never below 45% against any older version" grows with every promotion.
- **Options**

| Option | Trade-off |
|---|---|
| a. 1,000 games vs the current best; then 1,000 vs **every** older version | Exactly the agreed rule. Cost grows with the league (40 versions = 41,000 games per check). With many comparisons, a good snapshot is occasionally rejected by bad luck. |
| b. 1,000 vs the current best first; only if that passes, 1,000 vs each of **up to 10** older versions (the 5 newest plus 5 spread evenly through history) | Bounded cost. Most checks end after the first 1,000 games. Very old versions aren't all re-checked each time. |
| c. 1,000 games total, split across all opponents | Cheap, but the margin per opponent becomes too wide to mean anything. |

- **Recommendation: b.** Also: every pairing plays both seats equally, a draw or turn-limit game counts as half a win, and training **pauses** during a check so the numbers are clean. Phase 0 measures how long 1,000 games take; I expect about a minute or two.

### A8. Snapshot frequency K (how often the gate runs)
- **Why it matters:** Phase 6 and the final run. Too often wastes time on checks nobody passes; too rarely delays the league and the plateau signal.
- **Options:** a gate check roughly every **1 h**, **2 h** or **4 h** of training.
- **Recommendation: about every 2 hours**, expressed as a fixed number of training updates that Phase 0's throughput converts once (so the schedule is reproducible and doesn't drift when the Mac is hot). Gate checks should cost under 10% of total time; Phase 6 verifies that.

### A9. Plateau count, and what "stop" means
- **Why it matters:** ends the first run. Also determines whether "plateau" destroys anything.
- **Options**

| Option | Trade-off |
|---|---|
| a. 5 failed checks in a row (about 10 h at A8's pace) | Stops early. Late in training, progress is slow and five misses in a row is normal. |
| b. **12 in a row** (about a day) | A full day with no version that beats the best by 55%. Reasonable patience. |
| c. 24 in a row (about two days) | Very patient; may burn days on nothing. |

- **Recommendation: b.** On plateau the run **halts cleanly and stays resumable** (nothing deleted) and writes a summary, so you can look and choose to continue. The counter resets on every promotion and survives restarts.

### A10. Opponent mix in self-play
- **Why it matters:** Phase 6 and the final run. decisions.md says "tune during training", but an unattended run can't tune by feel, so it needs a fixed rule.
- **Options**

| Option | Trade-off |
|---|---|
| a. 100% current self | Fastest learning early; known to cycle between strategies. |
| b. **80% current self, 20% past versions** chosen uniformly | OpenAI Five's recipe. Simple, robust. |
| c. 80 / 20, with past versions weighted toward the ones the learner struggles against | Better at fixing specific weaknesses; needs running win-rate estimates; slightly more to verify. |
| d. 50 / 50 | Very stable, but half the games teach less. |

- **Recommendation: c**, falling back to (b) if its tests can't pass in Phase 6. Only the learner's side of games against frozen opponents is used for training. Fixed for the whole first run.

### A11. Crash and power-loss recovery
- **Why it matters:** Phase 7 and the final run, which will last weeks. A crash at 3 a.m. with no recovery loses days.
- **Options**

| Option | Trade-off |
|---|---|
| a. Checkpoint every 10 minutes (written safely so a crash mid-write can't corrupt it); a supervisor process restarts anything that dies | Loses at most 10 minutes. Survives process crashes. Doesn't survive a reboot. |
| b. As (a), plus a login item (launchd agent) that restarts training after a reboot | Survives reboots and power cuts. Needs auto-login enabled and a persistent system setting, which is your call. |
| c. Manual restart only | Simplest; a crash costs however long until you notice. |

- **Recommendation: a**, and the workflow **writes but doesn't install** the launchd agent for (b), with a one-line install command. It's a laptop with a battery, so brief power cuts don't kill it anyway. If the supervisor sees 5 crashes in 10 minutes it stops and leaves an alert file rather than thrashing.

### A12. Sleep, heat and battery
- **Why it matters:** Phases 0, 7, 9 and the final run. A fanless laptop at full load for weeks.
- **Options**

| Option | Trade-off |
|---|---|
| a. Run flat out; let macOS slow the chip when hot | Maximum average throughput, whatever that turns out to be. Throughput varies with room temperature. Chassis stays hot. |
| b. Cap the load at the level the Mac can sustain without slowing (found in Phase 0) | Steadier and cooler, possibly a little slower on average. |
| c. Flat out at night, capped by day | Only useful if you'll be near it. |

- **Recommendation:** choose between (a) and (b) from Phase 0's 30-minute sustained measurement (**B8**). Decide now: sleep is prevented with `caffeinate` held by the supervisor (no `sudo`, no system settings changed); display sleep stays allowed; and the run **pauses cleanly if it's on battery below 30%** and resumes on mains.

### A13. What's kept on disk during the long run
- **Why it matters:** Phase 7 and the final run. Unbounded logs fill 157 GB in days; deleting too much makes results impossible to audit.
- **Options**

| Option | Trade-off |
|---|---|
| a. Keep everything | Full audit trail; disk fills. |
| b. **Keep every promoted version forever; last 3 rolling checkpoints; delete failed snapshots after their check; keep gate and yardstick results and metrics forever; keep full logs of only 1 in 1,000 training games and 20 games per gate check** | About 40 MB per version plus small logs. Years of headroom. |
| c. Keep only the newest 20 versions | Saves little, and breaks the "never below 45% against any older version" rule. |

- **Recommendation: b**, with a hard guard: the run pauses if free disk falls below **20 GB**.

### A14. Seeds and determinism
- **Why it matters:** Phases 1–7. Decides how bugs get reproduced and how much engineering goes into repeatability.
- **Options**

| Option | Trade-off |
|---|---|
| a. Fully repeatable training (same seed gives the same weights) | Very hard with a GPU and many processes; costs throughput. |
| b. **Every game repeatable, training not:** each game logs its engine seed, both teams and all actions, so any single game replays exactly; gate and yardstick games use a seed schedule derived from the run seed; tests use fixed seeds | Bugs in a specific game are reproducible. Two training runs won't produce identical weights. |
| c. No seeding discipline | Cheapest; unreproducible failures. |

- **Recommendation: b.**

### A15. What the test page must be, within this plan
- **Why it matters:** Phase 8. The range runs from an afternoon to a week of work.
- **Options**

| Option | Trade-off |
|---|---|
| a. Command-line only | Trivial; unpleasant for doubles. |
| b. **Minimal local web page:** paste a team in Showdown's export format, save it, play a full game against the model on a random generated team; buttons for the legal actions only, a text battle log, the model's predicted win chance; no sprites or animation | Self-contained, fully testable unattended. Plain to look at. |
| c. Run a local Showdown server and play through the real Showdown client, with the model as a bot | Full animations and team builder for free. Depends on Showdown's hosted client page and its login behaviour, which can't be verified unattended. |

- **Recommendation: b now**; (c) is a good later upgrade. Out of scope either way: advice for your own side (that's the deferred in-match tool), best-of-3, accounts.
- **Related question for you:** should Phase 8 be allowed to fail without blocking launch readiness (A1c)? Recommended yes, since the training run doesn't depend on it.

### Small decisions the workflow will make itself and log

Appended to `docs/decisions.md` under "Made during build", each with a one-line reason: repository layout; bridge wire format; Node worker count and battles per worker; where the encoder runs (Node or Python); PPO hyperparameters (learning rate, batch size, passes per batch, discount, entropy bonus, clipping) within the attempt menu in the plan; transformer width and depth within the chosen size; float precision; turn limit for endless games; the share of unusual spreads [default 10%]; team-generator "sensible team" rules; monitoring tool; test framework; lint and format tools; log format.

## Section B: decide after Phase 0 data

For each, Phase 0's report gives the data, the options and a recommendation.

### B1. Which Champions format, and is the data enough (go or stop)
- **Phase 0 gathers:** every Champions format in the pinned Showdown with its game type and rules; battles per month for the last 3 full months for each doubles one; how many Pokémon are legal; depth of the per-Pokémon data (moves, items, abilities, spreads, teammates) and how many team appearances ranks 1, 50, 100 and 150 have; whether a newer regulation has appeared; the A3 sufficiency test result.
- **Options expected:** go with the single-game doubles format that has the most data; go with a different Champions format (if a newer regulation has overtaken it); **stop** (data thin by A3's test).

### B2. Battle mechanic and open-team-sheet fidelity
- **Phase 0 gathers:** which mechanic(s) the format allows, read from the rules and confirmed by counting mechanic events in 1,000 simulated games; how it appears in a player's choices; what Showdown's open-team-sheet rule actually reveals to each side, field by field, compared with decisions.md (species, items, abilities, moves, mechanic choice shown; spreads hidden); how Champions represents stat spreads.
- **Options expected:** confirm the action space as found; and, only if Showdown's sheet shows more or less than agreed, choose between using Showdown's version as-is or adding a filter to match the agreed list.

### B3. Usage-stats baseline and team-generator approach
- **Phase 0 gathers:** for each rating cutoff (0, 1500, 1630, 1760): effective sample size per Pokémon; how different the top-100 list and common sets are between cutoffs and between months; whether spreads are listed finely enough to sample from; whether teammate data is good enough to build coherent teams.
- **Options expected:** cutoff (all players, mid, or high-rated); one month or a 3-month blend; teams sampled straight from the stats versus a constructor that adds rules (already allowed by decisions.md if detail is poor).

### B4. Exactly which Pokémon are "the top ~100"
- **Phase 0 gathers:** the ranked list at the chosen cutoff; cumulative usage covered by the top 60, 80, 100 and 120; how forms and the mechanic's alternate forms are counted; how many distinct items, abilities and moves the pool implies (this sets the size of the fact test suite).
- **Options expected:** top 100 as listed; a slightly smaller or larger cut at a natural gap in usage; how to count forms.

### B5. Throughput: model size, worker count, games per day
- **Phase 0 gathers:** simulator decisions per second for 1–8 workers (burst and 30-minute sustained); decisions and turns per game; bridge overhead; the cost of computing facts per decision; model inference and **training** speed at ~5M and ~10M parameters while the simulator is running at the same time; memory per worker; a projection of games per day and hours per gate check for each model size.
- **Options expected:** ~5M or ~10M parameters; worker count; how many passes PPO makes over each batch (reuse versus fresh data).
- **Early warning from the partly finished benchmark (battery power, so treat as provisional):** at ~5M parameters the best inference figure so far is about 8,600 positions per second, but the best **training** figure is only about 1,000–2,000 per second. If that holds, **the learner, not the simulator, is the bottleneck**, and the 1–3 million games per day in architecture.md is optimistic. Phase 0 will give the real number; a model smaller than 5M may be one of the options it puts to you, which would touch the agreed "~5–10M" decision.

### B6. PyTorch or MLX
- **Phase 0 gathers:** `bench/framework/RESULTS.md` if the benchmark has finished (it hadn't when this was written: 70 of 186 configurations done, no results file); otherwise its own narrower measurement at the two candidate sizes; plus the combined-load test from B5, which the benchmark doesn't cover; plus a note on any library gap that affects the plan (for example saving and loading, or mixed precision).
- **Options expected:** PyTorch for everything; MLX for everything; MLX for inference and PyTorch for training is **not** offered (two copies of every model, weights converted on every update).

### B7. Which Showdown code path computes facts
- **Phase 0 gathers:** for each candidate (the simulator's own damage function on a copied battle, and Smogon's standalone damage calculator): whether it supports the Champions format at all; exact-match rate against damage actually dealt in ≥ 2,000 sampled attacks from real simulated games; the mismatches listed by cause; time per calculation; whether calling it disturbs the live battle.
- **Options expected:** simulator-internal; standalone calculator; simulator-internal for damage with our own thin layer for speed order.

### B8. Sustained operating point (flat out or capped)
- **Phase 0 gathers:** throughput minute by minute over 30 minutes at full load and at one reduced load, on mains power; the ratio of late to early throughput; macOS's reported speed limit over time.
- **Options expected:** A12a (flat out) or A12b (capped at the measured sustainable level); optionally, whether external cooling is worth it.
