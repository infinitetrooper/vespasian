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

## Section C: decisions found in the full-plan review (2026-12-13)

A review of every phase (0 to 9 and the final run) looking for decisions that would otherwise be made silently by the workflow, or would stop it. They are ordered by the first phase they block. Each has a recommendation; writing "accept" is enough. Nothing here is recorded in [decisions.md](decisions.md) yet.

Three groups belong together and are best answered together: **C5, C6, C7, C13, C14** (what the model's input and output look like); **C10, C11, C12** (the facts); **C15, C16, C17** (the team generator).

### Phase 1: engine, action list, yardstick bots

### C1. May the list of legal actions use information the player hasn't been shown?
- **Why it matters:** Phase 0 found that Showdown deliberately hides some things from a player's menu. If your Pokémon is trapped, or a move is blocked, by something not yet revealed, the menu still offers the option; Showdown refuses it only when you pick it, tells you, and asks again (31 times in 12,000 random games). Phase 0 only reached "0 rejected choices" by reading the hidden truth from inside the engine. If the model's buttons are built that way, the buttons themselves tell it something a real player wouldn't know yet. With open sheets the leak is tiny. With closed sheets, and in a real match where no hidden truth exists, it's a real problem. Phase 0's notes say "that is the user's call". Checks 1.1, 1.2a and 8.3 demand 0 rejections, and the workflow isn't allowed to reword a check itself.
- **Options**

| Option | Trade-off |
|---|---|
| a. Always build the list from the hidden truth (what Phase 0 did) | Simplest; checks pass as written. Small leak now, a real leak in a closed-sheet run, and it can't be reproduced in a real match. |
| b. Build the list only from what the player is shown. When Showdown refuses a choice as "unavailable", treat that as new information and choose again, exactly as a human does. Checks reworded to "0 invalid choices; unavailable-choice refusals handled and counted" | No leak, one code path, already right for closed sheets and the later tool. Adds a small "choose again" step, and you must approve rewording three checks. |
| c. Hidden truth for the open-sheet run; build and test (b) now and switch it on with the closed-sheet flag | No check rewording now. Two code paths to test; the model never practises the "refused, choose again" situation until the closed run. |
| d. Treat any "maybe trapped / maybe blocked" option as forbidden | No leak, no refusals, but the model is barred from options that are often legal. A permanent small handicap. |

- **Recommendation: b.** It's the honest version of check 1.3 ("each side receives only what it's allowed to see"), it matches "closed-sheet ready from day one", and it's less code than (c).
- **Cost to change later:** medium. No change to the network's shape, but the action-list code, three frozen checks and the replay format change, and a model trained with the leak has a slightly different habit around trapping.

### C2. What ends a game that never finishes, what a draw is worth, and whether slow wins count less
- **Why it matters:** the reward is recorded as "+1 win, 0 loss". Nothing says what a draw is worth in training, where the turn limit sits, or whether a win on turn 30 is worth less than a win on turn 8 (the "discount" setting, which the small-decisions list lets the workflow tune). Together these define what the win-chance number means. Showdown's only stop is a 1,000-turn cap; the simulator has no clock, so the real VGC timer and its tiebreak don't exist in training. Phase 0's longest random game was 81 turns, but two trained defensive teams can loop far longer, and a losing side would rather stall to a draw than lose. Any discount below 1 means the value is no longer a true win chance, which the calibration checks (2.6, 5.7) and the test page both assume.
- **Options**

| Option | Trade-off |
|---|---|
| a. Cap at 150 turns; a capped game or engine tie is a draw worth 0.5 to both sides; no discount | Simple, no hand-written judgement, matches the gate rule (draws count half). The number shown is "expected score", which equals win chance when draws are rare. A losing side gets a small incentive to stall to the cap. |
| b. Cap at 150 turns, then apply the official VGC tiebreak (more Pokémon left, then more total HP) to name a winner; no discount | Closest to timed play, no draws. But it's a hand-written scoring rule, and the model will learn to play for it in long games. |
| c. As (a), plus a small discount (about 0.997 per decision) | Mild preference for faster wins and slightly steadier learning. The number is no longer a win chance; calibration checks would need redefining. |
| d. Keep Showdown's 1,000-turn cap | Nothing to build. One stalled game can take 60 times as long as a normal one and holds up batches and gate checks. |

- **Recommendation: a.** Long games are rare (mean 16.5 turns), so the cap seldom fires. Discount is fixed at 1 and removed from the things the workflow may tune. The draw and cap rate is logged, with an alert (not a stop) above 1% of games.
- **Cost to change later:** high. It changes what the value output means, so stored versions were trained on a different game and stop being comparable; in practice a fresh run.

### C3. Exactly what the max-damage yardstick bot does
- **Why it matters:** two of your pass/fail bars are win rates against this bot (55% in Phase 2, 65% in Phase 5), and it's frozen as "yardstick v1" for the whole run. The plan only says it picks the highest damage. In doubles that leaves a lot open: does each of its two Pokémon choose separately; does it prefer a knockout over a bigger hit; does a spread move count damage on its own partner; does it Mega Evolve; how does it pick its 4, its leads and its replacements; does it secretly know your hidden stats. A weak version makes the proofs easy; a clever one could stop the build on a healthy learner. Right now the difficulty of the two most important stops is chosen by whoever writes the bot.
- **Options**

| Option | Trade-off |
|---|---|
| a. Simple and fair: each active Pokémon separately picks the move and enemy target with the highest average damage as a share of the target's remaining HP (times accuracy; spread moves add both enemies and subtract damage to its partner). Mega Evolves as soon as it can. Never switches by choice. Random bring, leads and replacements. Sees only what a player sees (assumes the typical spread for hidden stats) | Clear, cheap, the usual meaning of "max damage". Fairly weak: no Protect, no focus fire, no speed control. |
| b. As (a), but prefers certain knockouts, avoids both Pokémon overkilling one target, and picks its 4 by type matchup | A harder, more meaningful bar. More rules to specify and test, and a higher chance Phase 2 stops. |
| c. As (a), but it knows the opponent's true hidden stats | Slightly stronger and simpler to code, but the yardstick cheats, which muddies the numbers. |
| d. (a) carries pass/fail; (b) is also built in Phase 3 and logged with no threshold | Keeps the proofs at the agreed difficulty and gives a harder reference for the long run. One more bot to build and freeze. |

- **Recommendation: a**, written into the plan as the spec before Phase 1. The A6 thresholds were agreed with a plain bot in mind. (Long-run progress is better tracked by C23 than by a third bot.) Also record: the random bot picks uniformly from the legal list, and Phase 2's numbers are reported against the Phase 1 version of the bot without a re-run after Phase 3 re-verifies it.
- **Cost to change later:** medium. Any change bumps the yardstick version; both learning proofs and every logged yardstick curve stop being comparable.

### Phase 2: first learning proof, and the model's shape

### C4. When the model is being measured or played against, does it roll dice or always play its top choice?
- **Why it matters:** the model outputs probabilities. In training it picks at random in proportion to them. The plan never says what happens in gate checks, yardstick games, the learning proofs or on the test page. Always taking the top choice usually scores a few points higher against simple bots but is predictable; in doubles, mixing Protect and attacks is part of playing well. So this decides whether the 90/55, 95/65 and 55% bars pass, and how the model feels to play against.
- **Options**

| Option | Trade-off |
|---|---|
| a. Roll dice everywhere, as in training; the test page gets a "top choice only" switch | Measures exactly what's being trained; unpredictable. Occasionally plays a low-probability blunder, so bot win rates read a little lower. |
| b. Top choice in every evaluation and on the test page | Higher, cleaner numbers against bots. But the gate then promotes on behaviour training never optimised, and the model is predictable. |
| c. Roll dice for all pass/fail measurements; also log the top-choice win rate against the yardsticks as information; test page rolls dice with a "top choice only" switch | Pass/fail stays faithful and you still see the best-foot-forward number. About 2,000 extra yardstick games per check (minutes). |
| d. "Trimmed" dice everywhere outside training: drop options below 5% of the top option's probability, then roll | Removes silly moves while keeping real mixing. One more fixed constant, and what's measured differs slightly from what's trained. |

- **Recommendation: c.** All thresholds (A6, the gate, 9.8) are judged with dice. Frozen league opponents also roll dice.
- **Cost to change later:** low in code, but every win rate and promotion before the change stops being comparable with those after, and changing it after a failed proof would amount to loosening a threshold.

### C5. How the model is told what a Pokémon, a move, an item and an ability are
- **Why it matters:** this is the question already put to you for Pokémon (a learned ID, a description by properties, or both with the ID sometimes hidden). The same choice exists for moves, items and abilities, and it matters more there: the pool has about 450 moves, 140 items and 125 abilities against 100 species, so each is seen less often. A move given only as an ID starts as a blank the model must work out from wins and losses; a move given by its properties (type, power, accuracy, physical or special, priority, who it hits, spread, contact, and so on) is understood at once, and an unfamiliar move with familiar properties works straight away. Items and abilities are different: in Showdown their effects are code, not data, so there are no ready-made properties; any description would be hand-written tags.
- **Options**

| Option | Trade-off |
|---|---|
| a. IDs only for everything | Simplest. Rare moves and items are learned slowly; nothing carries over to anything new. |
| b. Pokémon and moves: properties **plus** ID, with the ID hidden in a share of training games. Items and abilities: ID only | Move and species properties come exact and free from Showdown's data. Item and ability effects mostly reach the model through the facts (damage, speed) anyway. An unseen item or ability stays meaningless. |
| c. As (b), plus hand-written effect tags for items and abilities (boosts damage, restores HP, changes speed, sets weather…) | Best carry-over to new things. About 260 hand-assigned entries that must themselves be tested; roughly a day more in Phase 4. |
| d. Properties only, no IDs | Best for brand-new things, but moves with unique effects (Fake Out, Trick Room, Follow Me) become indistinguishable from plain moves. |

- **Recommendation: b** (a Mega Stone is additionally described by the form it gives). If your answer to the Pokémon question was "must cope with brand-new Pokémon", pick (c) for consistency. Either way, add a report-only check in Phase 5: hold 3 of the 25 reduced-pool species out of training, then report win rates for teams containing them, so you see real evidence that the properties work before it becomes a hard requirement.
- **Cost to change later:** high. It's the input layout: a new schema, retraining, and every stored version unloadable.

### C6. How the model scores an action: by button position or by what the action is
- **Why it matters:** the action-side twin of C5. You decided the model makes one joint choice over every legal pair of actions (A5), but not how a pair gets its score. If options are "move slot 2 on target 1", the model must relearn every move per slot and per Pokémon. If each option is scored from what it is (this Pokémon, this move, this target, the facts for exactly that move and target), then what it learns about Earthquake transfers everywhere. Separately, Showdown lets almost any single-target move be aimed at your own partner. That is occasionally right (healing, triggering an ability) and mostly a blunder that slows early learning. The speed you accepted (about 850 decisions a second) assumed about 16 input tokens; a layout with one token per move would be roughly 4 times slower.
- **Options**

| Option | Trade-off |
|---|---|
| a. Fixed grid by position, illegal entries masked | Simplest; what the benchmark assumed. Knowledge is tied to slot positions; facts about a move-and-target have no natural home. |
| b. Same compact input (12 Pokémon + field + a few fact tokens). Each legal option is scored from its Pokémon, the move's description, its target and that option's facts; a pair's score is the two options' scores plus a small interaction term. Preview scores the 90 options from the 6 own-Pokémon tokens. Every target Showdown accepts stays legal | Same speed as (a). What's learned about a move transfers across slots and Pokémon, and facts attach to the action they describe. More code and more masking tests. |
| c. As (b), with a separate input token for every move (60+ tokens) | Cleanest picture of moves; about a quarter of the games per day. |
| d. As (b), but partner-targeting offered only for a hand-written list of "useful on partner" moves | Fewer blunder options, but a hand-written strategy list, which you ruled out, and it will miss cases. |

- **Recommendation: b.** It keeps the measured speed and fits whichever answer you give to C5.
- **Cost to change later:** high. The output layout is part of every stored version and of Phase 2's trainer, which later phases keep.

### C7. Does the model see only the current board, or also what just happened?
- **Why it matters:** the planned input is a snapshot of the current turn. Much of doubles depends on recent history: Protect rarely works twice running, Fake Out only works on a Pokémon's first turn out, a Choice-item user is locked into its last move, and "it outsped me last turn" is the only way to learn about an opponent's hidden spread and nature. The plan's field list has a turn count and nothing else about the past.
- **Options**

| Option | Trade-off |
|---|---|
| a. Snapshot only, plus explicit counters: turns left on weather, Trick Room, Tailwind and screens; Protect streak; first turn on the field; last move used by each Pokémon; move locks and their timers | Small, fast, simple. Covers what the rules need. Can't infer the opponent's spread or habits from earlier turns. |
| b. As (a), plus a short summary of the last 2 turns as extra fields (each Pokémon's action and target, who moved first, damage dealt as % of HP) | Lets the model pick up speed and bulk evidence and immediate patterns. A few more input fields and encoder tests; a small slowdown. |
| c. Real memory (a recurrent model or a long window of past turns) | Can follow the whole game. Several times slower on this Mac, PPO gets much more complex, and the Phase 5 proof becomes riskier. |

- **Recommendation: b.** The counters in (a) are needed regardless. The 2-turn summary is the cheap part of history a snapshot can't express, and it's the part that becomes essential in the closed-sheet run.
- **Cost to change later:** high. An input-layout change: new schema, stored versions invalidated, retraining. Moving to real memory later is the biggest change possible short of starting over.

### C8. Should the model give a win chance for each option, or only one for the position?
- **Why it matters:** goal.md says it "should show a win chance with its recommendations, so you can see how much each option matters". The planned model can't. It has two outputs: policy (how often it would pick each option) and value (one win chance for the whole position). A 60% pick rate isn't a 60% win chance, and with look-ahead ruled out, nothing produces "Protect wins 58%, attacking wins 44%". The gap would first show when the in-match tool is built.
- **Options**

| Option | Trade-off |
|---|---|
| a. Policy and one value only (the plan as written) | Nothing to build. The page and later tool can show preferred actions and one win chance, never how much worse the second-best option is. Narrows goal.md. |
| b. Add a third output now: an estimated win chance for each legal action pair, learned from the same games but walled off so it can't influence the rest of the model's learning. Never used to choose moves | Per-option win chances from the first version on, at near-zero risk to training and 1–2% more compute. Estimates are good for options the model actually tries and rough for ones it never plays. One more calibration check in Phases 2 and 5. |
| c. As (b), but allowed to shape the shared model | Might help learning, might destabilise it; no longer plain PPO, and the proofs are more at risk. |
| d. Leave it; later compute it by simulating each option a turn ahead | No change now. Reverses "no look-ahead", is slow, and in a real match would have to guess the opponent's hidden spreads. |

- **Recommendation: b.** The test page shows the model's top 3 options with these numbers **after** each turn resolves (so it doesn't leak its move and doesn't become advice for your side, which A15 put out of scope).
- **Cost to change later:** medium. A walled-off output can be trained onto a finished model, but training data is discarded, so it needs days of fresh games, and older stored versions won't have it.

### C9. If self-play doesn't learn fast enough in Phase 2 or 5: what may the workflow try before stopping?
- **Why it matters:** the plan calls Phase 2 "the most important stop in the plan": three 8-hour attempts, then it halts and waits for you. Between attempts it may only turn tuning knobs. The usual next remedy when win/loss-only learning is slow is to have the model also **predict** things it will find out anyway (the opponent's action this turn, each Pokémon's HP next turn). These aren't rewards and don't tell it what's good, but they are extra training signal, and you might or might not see them as compatible with "pure zero, no hints". Deciding now turns a likely stop into an automatic continuation.
- **Options**

| Option | Trade-off |
|---|---|
| a. Nothing beyond the current menu | Purest. Highest chance you're called back at the most uncertain point of the build. |
| b. Prediction side-tasks allowed as a fallback on the 2nd and 3rd attempts of Phase 2 or 5. If used, they're recorded and kept for the final run | First try stays pure; the workflow gets one stronger lever before stopping. Reward stays win/loss only, training stays self-play only. The final method depends on how the proofs went. |
| c. Side-tasks on from the start | Probably the fastest learning. Departs from plain PPO from day one. |
| d. As (b), plus a last-resort temporary reward for knockouts that fades to zero | Most likely to get learning started. Directly reverses your recorded "no in-game hints". |

- **Recommendation: b.** Anything in (d) should still stop for you.
- **Cost to change later:** nothing to decide later, but not deciding costs a stopped build. Adding a side-task after the league exists changes the model's shape.

### Phase 3: the facts

### C10. Which facts are computed, and for which Pokémon
- **Why it matters:** decisions.md says the model gets "damage ranges, likely speed order, type matchups and KO flags" but not for whom. The number of damage calculations per decision swings tenfold: only the 4 Pokémon on the field is about 32; adding the bench (needed to judge a switch) is about 130; all 6 against all 6 at team preview is about 290. Because Mega Evolution changes stats, type and ability on the turn it's used, there's also the question of "what if I Mega this turn" numbers. More facts means better switching, preview and Mega decisions, but fewer games per day and a bigger test suite. Phase 0's cost estimate for B7 means nothing until this is fixed.
- **Options**

| Option | Trade-off |
|---|---|
| a. Field only, current forms; at preview only a type-matchup table | Cheapest. The model learns switching, who to bring and when to Mega with no help. |
| b. Field each turn, plus what the opponent's active Pokémon do to each of my benched Pokémon; a 6-against-6 best-move table computed once at preview; for my own unused Mega, a second set of numbers "if it Mega Evolves this turn". The opponent's possible Mega is shown as its Mega form's types, stats and ability, without extra damage numbers | Helps the three decisions a no-look-ahead model most needs help with. Roughly 2–3 times the calculations of (a); bench numbers can be cached. More Phase 3 scenarios. |
| c. Everything: all 6 against all 6 both ways every turn, Mega variants for both sides | Most complete. Several hundred calculations per decision; likely the bottleneck on this machine. |

- **Recommendation: b**, falling back to (a) plus own-Mega numbers only if B7's measured cost can't keep the simulator side ahead of the learner (see C18). Fix the per-pair list now: lowest and highest damage as a share of the target's remaining HP, certain-KO and possible-KO flags, accuracy, type multiplier, and faster / slower / unsure.
- **Cost to change later:** high. The fact layout is part of the versioned input; adding or removing facts invalidates stored versions.

### C11. How facts deal with the opponent's hidden spread and nature
- **Why it matters:** you decided the opponent's Stat Points and nature are hidden, so facts about the opponent must be ranges. Check 3.3 demands the range contain the truth 100% of the time, which forces "every legal spread". That range is very wide (0 to 32 points and a ±10% nature on both the attacking and defending stat), so "certain KO" will rarely fire and "who is faster" will often read "unsure". Using the usage stats for what people actually run is far more informative, but it's human-derived knowledge in the inputs and is sometimes wrong.
- **Options**

| Option | Trade-off |
|---|---|
| a. Guaranteed bounds only | Never wrong, no human data in the inputs. Often too wide to help. |
| b. Typical value only (the species' most common spread in the pinned stats) | Sharp. Wrong for unusual spreads, fails check 3.3, bakes ladder habits in. |
| c. Both, as clearly separate fields: guaranteed bounds plus a typical value | The model gets a safe bound and a best guess and learns how far to trust each. Twice the numbers. The typical value is tested only for lying inside the bounds. |
| d. As (c), plus narrowing during the game from what's observed (it outsped me, so its speed is at least X) | Much sharper as the game goes on, like a good human. A second inference engine with many subtle ways to be wrong. |

- **Recommendation: c**, with no in-game narrowing built (C7's turn summary lets the model learn some of that itself). Check 3.3 stays as written for the bounds.
- **Cost to change later:** high. It changes the input layout and what the model has learned to rely on.

### C12. What happens when one move, item or ability can't be made exactly right in the fact calculator
- **Why it matters:** Phase 3 demands 100% on everything; on failure it stops "so the user can decide whether to drop a category of fact". The pool implies roughly 700 moves, items and abilities on a brand-new ruleset. One awkward interaction that resists three fix attempts would halt the whole unattended build.
- **Options**

| Option | Trade-off |
|---|---|
| a. As planned: any unexplained mismatch stops the build | Strictest. A real chance of a stop over one obscure interaction. |
| b. Every fact carries a "not computed" marker. An interaction that can't be made exact is switched to "not computed" and listed in the report. Stop only if such cases exceed 1% of sampled attacks | The model is never told something false, and the build doesn't stop for edge cases. No help for the model in those cases. The marker must be in the layout from the start. |
| c. Remove the offending move, item or ability from the pool | Facts stay complete, but the agreed scope quietly narrows and the team generator is distorted. |

- **Recommendation: b.** The rule becomes: a fact is either exact or marked "not computed"; the 100% thresholds apply to every fact marked as computed. The same marker covers a target that may be a disguised Pokémon (Illusion).
- **Cost to change later:** low if the marker is there from the start; a layout change if added later.

### Phases 3–4: pool, dictionary and team generator

### C13. What exactly is in the pool: forms, and the long tail of rare moves and items
- **Why it matters:** B4 says "top 100 species, Megas folded into the base". Two things are open. (1) The usage data lists regional and alternate forms (Rotom-Wash, Arcanine-Hisui, Ninetales-Alola) as separate entries; whether each takes one of the 100 slots changes the frozen pool list. (2) The stats list about 450 moves for the pool, but only about 350 are used on at least 1% of some Pokémon's teams; the rest is a long thin tail. Whether the tail is kept decides what the model has experience with, how big the fact test suite is (3.1 must cover everything in the pool), and what you can bring on your own team (C24).
- **Options**

| Option | Trade-off |
|---|---|
| a. Forms with different stats or types are separate pool entries (only Megas and cosmetic or gender forms fold into the base). Keep everything the stats list for the 100, sampled at its true (tiny) rate | Matches the stats exactly; you can bring unusual sets. Largest fact suite (about 450 / 140 / 125); rare entries are barely trained. |
| b. Forms separate. Keep only options used on at least 1% of that Pokémon's teams, weights rescaled | Cleaner teams, a suite about a quarter smaller. Your own team must stay inside mainstream options or be refused. |
| c. Forms separate. Dictionary and fact suite cover everything listed; the generator samples at true rates but gives about 5% of sets one rare option so every entry is actually seen | You can bring odd sets and the model has met them. Largest suite, and some training spent on rare things. |

- **Recommendation: a.** It needs no extra rule, matches check 4.3 as written, and with moves described by properties (C5) rare moves aren't blanks. Anything the pinned validator rejects is dropped and reported.
- **Cost to change later:** medium to high. The pool list is frozen at Phase 0 and fixes the dictionary, the fact suite and the generator table.

### C14. How big the model's dictionary is, and whether it leaves room for the future
- **Why it matters:** separate from how a thing is described (C5) is how many distinct things the input has slots for. Phase 0 found Reg M-D is already live with 23 more species and 12 more items, and Reg M-C traffic is falling. You chose to train on M-C with no plan to move. But the day you want new usage data, a new regulation, or the in-match tool on whatever is live then, a model with no free slots needs the "surgery" you already chose to avoid for closed sheets, and every stored version needs patching.
- **Options**

| Option | Trade-off |
|---|---|
| a. Exactly what the top-100 pool uses | Smallest; everything is testable. Any new Pokémon, move or item later means changing the network's shape. |
| b. Everything in the pinned Showdown's Champions data, plus about 20% blank spare slots per category, plus a regulation marker (always "M-C" for now) and a generic mechanic field with Mega as the only live value. Training still uses only the top 100 | A later M-D or new-regulation run can continue from this model with no shape change. A few hundred thousand unused parameters; the reserved parts are untrained and untestable until used. |
| c. As (b), plus inputs for Tera and best-of-3 | Maximum future-proofing, but guesses at formats that aren't in the data, and a lot of dead input. |

- **Recommendation: b.** Same reasoning you accepted for closed sheets, at almost no cost.
- **Cost to change later:** high. A shape change, a schema bump, and every stored version patched or retired.

### C15. How teams are built from the stats: independent draws, or with coherence rules
- **Why it matters:** the stats give, per Pokémon, separate percentages for each move, item, ability, spread and teammate, not complete sets. Drawing each independently produces things real players never run: a Choice item with Protect, a physical spread with special moves, four status moves, five Mega Stone holders on one team (only one can ever Mega Evolve). The model then trains, and you then play, against a fake metagame, which is exactly the risk Phase 4 names. The plan's checks only test the separate percentages and teammate affinity, which independent draws pass. The rules are currently left to the workflow.
- **Options**

| Option | Trade-off |
|---|---|
| a. Independent draws, teammates from the teammate table, Showdown legality only | No hand-written knowledge. A noticeable share of incoherent sets and teams. |
| b. As (a), plus a short fixed list of set rules: no Protect or status moves with a Choice item; at least 2 damaging moves unless the stats' top set has fewer; the spread is drawn after the moves and must suit them (no physical spread on special moves); a species holds its Mega Stone at the rate the stats show; at most 2 Mega Stone holders per team. Violations are redrawn and the redraw rate reported | Removes the obvious nonsense with rules any VGC player would accept. Slightly shifts the raw percentages. The rules are knowledge about team building, not about how to play. |
| c. As (b), plus team-level rules (speed control present, Fake Out or redirection support, weather setter with weather users) | Most ladder-like. More judgement calls; risks hard-coding one view of the metagame. |

- **Recommendation: b**, with the rule list copied into decisions.md and one new check: fewer than 1% of 100,000 generated sets break any rule. Team-level structure is left to the teammate table.
- **Cost to change later:** no layout change, but a model trained on incoherent teams has learned a metagame that doesn't exist; fixing it means long further training and gate history that isn't comparable.

### C16. How often rare Pokémon appear in training teams
- **Why it matters:** usage is very top-heavy. The 100th Pokémon has about 0.7% usage, so at true rates the model becomes very good at the common metagame and comparatively weak with and against the bottom half of the pool, which matters if your own team has less common picks. Check 4.3 only asks for the same rank order, so the workflow would choose silently.
- **Options**

| Option | Trade-off |
|---|---|
| a. True usage rates | Most realistic; strongest where real opponents are. Rare Pokémon get little training. |
| b. Mild flattening (sampling weight = usage to the power 0.7, same rank order) | Rare Pokémon get roughly 2–3 times more exposure while common ones stay common. The trained metagame is slightly off the ladder's. |
| c. Uniform over the 100 | Even coverage; unrealistic teams, common matchups under-trained. |

- **Recommendation: b**, used for training, gate, yardstick and test-page teams alike so numbers stay comparable.
- **Cost to change later:** no layout change, but it changes the training mix and the meaning of every gate and yardstick number; in practice a new run or a long continuation.

### C17. What an "unusual" spread is
- **Why it matters:** decisions.md says "a small share of unusual/random" spreads; the plan defaults the share to 10% and leaves the meaning to the workflow. Fully random spreads (66 points anywhere, any nature) include plain bad sets, such as maximum Attack on a special attacker, which teach the model that opponents may be crippled. "Plausible but off-meta" spreads (bulky instead of fast, for example) teach it not to assume the standard set, which was your stated purpose. The stats already carry a long tail (a typical Pokémon has hundreds of listed spreads).
- **Options**

| Option | Trade-off |
|---|---|
| a. 10% of Pokémon get a fully random legal spread and nature | Simplest, widest coverage. Many are bad sets, which slightly weakens opponents. |
| b. 10% of Pokémon get a plausible unusual spread: all 66 points spread at random across HP, the defences, Speed and the attacking stat its moves use, with a nature that doesn't lower that attacking stat | Teaches "don't assume the standard spread" without nonsense. One small hand-written rule defines "plausible". |
| c. No extra unusual spreads; rely on the stats' own tail | Purest reflection of the ladder; contradicts the recorded decision. |

- **Recommendation: b**, applied per Pokémon in every team the generator makes.
- **Cost to change later:** cheap in code, but it changes the training and evaluation mix, so numbers before and after aren't comparable.

### Stop conditions the planner wrote and you haven't seen

### C18. Pass marks in Phases 3–9 that can stop the build
- **Why it matters:** you approved the learning bars (A6), the gate and the plateau. The plan contains other pass/fail numbers written by the planner, and under the frozen-threshold rule each can stop the workflow and none can be changed once the build runs. Most are sound and should stay hard stops (legal actions, information hiding, fact exactness, replay, resume). Four deserve a decision:
  1. **Speed (3.7, 4.16).** The marks are chained fractions of the raw simulator's speed (0.70, then 0.50 of that, then 0.80 of that: about 0.28 overall). But the learner, not the simulator, is the bottleneck. A build could pass every fraction and still starve the learner, or fail one by a hair while having plenty.
  2. **Same-versus-same (6.3).** One checkpoint against itself, 5 checks, each must land in 46–54%. A perfectly correct system lands outside that by plain chance about once in 18 runs.
  3. **Teams versus stats (4.3).** Generated teams must match the usage percentages within 0.15, while the item clause and any coherence rules (C15) deliberately pull away from them.
  4. **Full-pool learning (9.8).** After the 8-hour soak the model must beat the random bot 70% on all 100 Pokémon. This is the first time anything trains on the full pool, and a miss stops the build at its very last step after up to 24 hours of re-runs.
- **Options**

| Option | Trade-off |
|---|---|
| a. Keep all as written | No plan changes. Accepts a built-in false alarm in 6.3 and speed marks that don't measure what matters. |
| b. Adjust four: replace 3.7 and 4.16 with one absolute floor fixed at Phase 0 sign-off (simulator + facts + encoder must sustain at least 1.5 times what the learner consumes, from investigation 0.10); widen 6.3 to 45–55%; judge 4.3 against the stats **after** legality and coherence rules are applied; keep 9.8 as a hard stop but add an earlier 3-hour full-pool run at the end of Phase 5 that must beat random 70% | Removes the false alarms and makes the speed marks measure the real requirement. Finds a full-pool learning problem about a week earlier. Adds about 3 hours. |
| c. As (b), and also turn the health marks (policy randomness in 2.7 and 5.7, 3 promotions in 6.8) into warnings | Fewer ways to stop, but less protection against a collapsed policy or a gate that never promotes. |
| d. Go through all 60 or so numbers with you one by one | Full control; an hour or two of your time. |

- **Recommendation: b.** The other planner-written marks (1.7, 2.6, 2.7, 3.2, 5.3, 5.7, 6.8, 6.9, 9.2, 9.3, 9.5) are confirmed as written by accepting this.
- **Cost to change later:** none before the build starts; impossible during it without you stepping in, which is the stop you're trying to avoid.

### Phases 5–7 and the final run

### C19. Final run: all 100 Pokémon from the first game, or start small and widen?
- **Why it matters:** the only real proof that the full-size system learns (Phase 5) uses the top 25 Pokémon. Starting narrow and widening is a known way to speed up early learning, but early versions would never have seen most Pokémon, which makes "never below 45% against any older version" meaningless for them.
- **Options**

| Option | Trade-off |
|---|---|
| a. Full pool from random weights (plan as written) | One consistent game for the whole run; every version can fairly play every other. Early learning may be slower than Phase 5 suggested. |
| b. Staged: top 25, then 50, then 100 | Faster first results. Needs a widening rule and extra verification, and the league mixes versions trained on different games. |

- **Recommendation: a**, with the earlier full-pool check from C18.
- **Cost to change later:** switching after launch means restarting the run.

### C20. Fix the gate interval from the real system's speed, not Phase 0's estimate
- **Why it matters:** A8 says "a check about every 2 hours" is converted once into a number of training updates from Phase 0's measurements. Phase 0 measures a stand-in model before the real encoder, facts and action head exist, and the framework benchmark already shows speed swinging between about 850 and 500 decisions a second with heat. If the real system is half as fast, checks come every 4 hours and "plateau after 12 checks" quietly becomes two days instead of one. That's the stop condition of the whole run.
- **Options**

| Option | Trade-off |
|---|---|
| a. Keep Phase 0's conversion (A8 as recorded) | Decided once, early. The real interval could be off by a factor of 2 either way. |
| b. Convert once at the end of Phase 5, from the real system's measured sustained speed (check 5.3), then freeze. Phases 6 and 9 use that number | The interval really is about 2 hours of the hot, real system. Still a fixed number of updates, so still reproducible. |

- **Recommendation: b.** Same intent as A8 with a number that can be trusted.
- **Cost to change later:** changing it mid-run changes what "plateau after 12" means and breaks the frozen run configuration.

### C21. Learning rate and exploration over a run that lasts weeks, and how long the run may go
- **Why it matters:** the settings that pass Phase 5 (a 12-hour run on 25 Pokémon) are written into the run configuration and frozen. Step size and exploration that suit the first 12 hours are usually too coarse for week three: the model jitters instead of refining, gate checks keep failing, and the plateau rule ends the run with strength still on the table. Ordinary schedules need the run's length in advance, which nobody knows. Separately, a learner that scrapes one promotion every 10 hours never plateaus, so the Mac could run for months (until the 50 GB cap) with no point at which you're asked whether it's still worth it.
- **Options**

| Option | Trade-off |
|---|---|
| a. Fixed settings for the whole run; plateau and the disk cap are the only stops (as written) | Simplest. Likely to plateau earlier and lower than it could; no upper bound on duration. |
| b. Step down on stall: after 6 failed checks in a row, halve the learning rate and the exploration bonus (at most 3 times in the run). The 12-in-a-row plateau count is unchanged and still ends the run. No time limit, but a weekly progress report is written (rating gained, promotions, games, disk) and shown in `status` | Squeezes out late gains unattended while keeping A9 exactly as agreed, and gives you a regular decision point. A small state machine to test in Phases 6 and 7. |
| c. As (b), but each step-down resets the plateau count | Maximum patience (up to about 4 days without a promotion). Changes what A9 means by plateau. |
| d. As (b), plus a hard stop after 6 weeks, resumable | Bounded commitment of the Mac. May cut off a run that's still climbing. |

- **Recommendation: b.**
- **Cost to change later:** medium. Without it the first run can end at a false plateau, and continuing means you stepping in by hand.

### C22. After a failed gate check: keep going regardless, or roll back when the learner has got worse?
- **Why it matters:** the plan's rule is "fail the gate, keep training the same weights". That's fine while the learner is merely not yet 55% better. But self-play can also drift into a worse place and start losing to the current best. It then trains on for 12 checks (about a day), the plateau rule fires, and the run ends on a learner worse than the best version. A numerical blow-up that doesn't crash would burn a day the same way.
- **Options**

| Option | Trade-off |
|---|---|
| a. Never roll back (as written) | Simplest. A drifted learner wastes up to a day and ends the run early. |
| b. Roll back to the best version when the learner scores below 45% against it at two checks in a row. Rollbacks count as failed checks. Plus a guard on every update: on a not-a-number value, skip the update and reload the last 10-minute checkpoint; alert after 3 in a day | Recovers from drift and blow-ups automatically; A9 unchanged. The best version's optimiser state must be kept (about 40 MB), and there's one more rule to test in Phase 6. |
| c. Restart from the best version after every failed check | Never drifts, but throws away 2 hours of learning each time a check narrowly misses, which late in the run is most checks. |

- **Recommendation: b.**
- **Cost to change later:** low in code, but only if the best version's optimiser state has been kept from the start, which A13's retention list doesn't currently say.

### C23. How you'll know it's still improving once both yardstick bots are beaten nearly every game
- **Why it matters:** goal.md defines success during training as win rates against the two bots that "keep rising". Phase 5 already requires 95% and 65% after 12 hours on a small pool, so within days of the real run both sit near their ceiling. After that the only signal is "a new version was promoted", which doesn't say how much stronger V30 is than V10 or whether another week is worth it. This is the number you'll judge the project by.
- **Options**

| Option | Trade-off |
|---|---|
| a. Two yardsticks and gate results only (as written) | Nothing to build. The progress chart goes flat early and stays flat. |
| b. Add a rating (Elo-style, one number per version) computed from gate games, plus each new version playing 1,000 games against 3 fixed anchor versions. Shown in `status`, the weekly report and the plateau summary | A number that keeps rising while the model does, and exposes strategy cycling. Internal only: it says V20 beats V5, not how it compares with people. A few thousand extra games per promotion (minutes). |
| c. As (b), plus a stronger scripted bot logged without a threshold (C3 option d) | An outside reference that lasts longer than the two simple bots. More hand-written strategy to build and freeze, and it will saturate too. |

- **Recommendation: b**, and goal.md's wording is updated so "success during training" means the rating keeps rising. Playing real opponents on Showdown's ladder stays out of scope ("everything runs locally").
- **Cost to change later:** low. Every promoted version is kept, so ratings can be computed afterwards, but only if the tool is built.

### Phase 8: test page

### C24. What the test page does when your saved team has something the model never trained on
- **Why it matters:** the page exists so you can save your own team. Check 8.1 only tests that the team is legal in Reg M-C, where 293 species are legal; the model trains on 100. So you could paste a legal team with a Pokémon, move or item the model has never met. The plan doesn't say whether the page refuses it, or lets the model play blind (and look worse than it is).
- **Options**

| Option | Trade-off |
|---|---|
| a. Accept only teams made entirely of things in the training pool; otherwise refuse, listing what's outside | What you play is always a fair test. You may not be able to use your real team. |
| b. Refuse off-pool **species**, naming them; accept any legal moves, items and abilities on pool species, with a warning that lists anything the model rarely or never saw | Fits "top 100" as agreed without refusing your team over one odd move. Facts are only verified for pool entries, so off-pool options may show "not computed" (C12). |
| c. Accept any legal team, with a clear "not trained on this" warning | Most freedom. Only meaningful with property-based inputs (C5); play with off-pool Pokémon is unverified and may be poor. |

- **Recommendation: b.**
- **Cost to change later:** the page rule is cheap to change; what the page **can** do is fixed by C5, C13 and C14.

### Phase 9 and running unattended

### C25. Keep one trained model from the build so you can play it before committing weeks
- **Why it matters:** every checkpoint from every phase is deleted (your verification-data rule), and the final run starts from random weights. So when the build finishes, the test page has only a random model to load. You'd be asked to launch a multi-week run without ever having played a game against anything this system trained. The 8-hour soak produces a full-pool model that beats the random bot; ten minutes against it tells you more about "does it play sensibly" than any table.
- **Options**

| Option | Trade-off |
|---|---|
| a. Delete everything (as written) | Clean, consistent with the cleanup rule. Your first impression comes days into the real run. |
| b. Keep the soak's last promoted version as a clearly labelled "preview" model (about 20–40 MB), outside the final run's league, selectable on the test page | You can play it before launch. One named exception to the cleanup rule; it never enters training. |

- **Recommendation: b.**
- **Cost to change later:** can't be recovered once Phase 9's cleanup has run, short of repeating the soak.

### C26. Sleep, alerts and backup while nobody is watching
- **Why it matters:** three silent ways to lose days. (1) **Sleep.** A12 is recorded as "nothing built for it; the user keeps the Mac awake". Read literally that also removes `caffeinate`, the one-word macOS command the original recommendation used. A MacBook Air on default settings idle-sleeps; if it does, everything freezes with no crash and no alert, and no check notices. This applies to the 4–6 day build, not only the final run. (2) **Alerts.** When the build fails or the run stops (plateau, crash loop, disk cap), the plan writes a file you have to remember to look for. (3) **Backup.** The league is the whole product of weeks of compute and exists only in a git-ignored folder on this laptop.
- **Options**

| Option | Trade-off |
|---|---|
| a. As recorded: nothing for sleep; alert files and the `status` command only; no backup | Nothing extra. A missed sleep setting stalls silently; a dead run is noticed when you next check; a lost disk loses everything. |
| b. Build and run commands start under `caffeinate` (no system setting changed, no admin rights); `status` reports any gap in the timeline longer than 5 minutes; a local macOS notification on any stop or alert. Backup is left to you (for example Time Machine with the rolling-checkpoint folder excluded) | Removes the silent stall and makes stops visible at the Mac. Nothing leaves the machine. Arguably "building something" for sleep, hence asking. |
| c. As (b), plus on every promotion a copy of the new version and results log goes to a second folder you name (an external or synced drive) | Protects the league. Writes outside the project folder, so it needs your say-so and a path. |
| d. As (b) or (c), plus a push to your phone on stop | You hear within minutes anywhere. Needs an outside service and a token from you, and sends run status off the Mac. |

- **Recommendation: b**, or **c** if you have a second location to name.
- **Cost to change later:** trivial to add; the cost is the days, or the league, lost before then.

### Small decisions the workflow will take

Each is logged in decisions.md under "Made during build". Say so if you want any of them raised to a proper decision.

**Engine and games**
- Replays are logged as seed, validated teams and each player's own choice strings (Showdown's own input log fails to replay some doubles games). The protocol log is kept in sampled game logs, and a `replay <game-id>` command prints one.
- Open sheets are switched on by the custom-rule route; battles always get the validator-processed teams; the nature filter (B2) sits in the bridge.
- No timer anywhere. The model can't forfeit. You can quit a test-page game; it isn't recorded as a result.
- A decision with only one legal option is answered without calling the model and is left out of policy training and the randomness check.
- A crashed, hung or cut-off game is discarded whole, replaced, and logged; alert above 0.1% of games.
- Team slot order and move order are shuffled each game, and bench and move slots carry no position, so the model can't learn habits tied to list position.
- When the model plays itself, both seats' experience is used; against frozen versions, only the learner's seat.
- Phase 2's 8 fixed teams: the most common sets of top-20 Pokémon, each team with a Mega Stone holder; evaluation cycles through all team pairings evenly, still team-swapped.

**Facts and encoder**
- Damage ranges exclude critical hits (with a flag where a crit is guaranteed); multi-hit moves give lowest and highest totals; facts describe the current board only, with no "what if my partner does X" cases; KO flags account for known survive-at-1-HP effects.
- A Mega Stone holder's token carries its Mega form's types, stats and ability before it Mega Evolves, plus a "Mega still available" flag for each side.
- Each opponent Pokémon has "seen on the field" and "known to be brought" states; your own unbrought two are marked "not brought". A disguised Pokémon (Illusion) is encoded as the player sees it.
- Own HP is exact; opponent HP is the percentage Showdown shows. The model is never told which league version it's facing.
- Usage-stat options the pinned validator rejects (the stats predate a Showdown data update) are dropped and rescaled; the report lists how much weight was lost per Pokémon.

**Training**
- The value output is a number between 0 and 1. Standard PPO starting settings (learning rate 3e-4, clip 0.2, 2 passes per batch pending B5, exploration bonus 0.01, advantage smoothing 0.95), tuned only within the attempt menu.
- Model size check 5.1 reads "about 5M (4.5–5.5M)" per B6; B5 now covers only worker count and PPO passes.
- Phase 5's reduced pool is exactly the top 25 species of the frozen pool.
- Past opponents are weighted by (1 − the learner's win rate against them) squared, with a floor so none is forgotten; at most 4 past versions loaded at once.
- Gate checks use fresh team pairs each time; yardstick and anchor games use one fixed set for the whole run. Evaluation teams never appear in training.
- The same health measures as 2.7 are logged during the final run and raise alerts only.

**Versions, disk and operations**
- A stored version holds full-precision weights and the 6.4 details, plus software stamps. Optimiser state is kept for the current best and the rolling checkpoints.
- The 50 GB cap counts the whole project folder. The run also pauses cleanly if the Mac's free disk falls under 10 GB.
- Package lock files are hashed into the run configuration. An explicit override starts a new numbered segment in the run history; continuing after a plateau resets the failed-check count and logs it.
- The plateau summary states why it stopped, days and games, the version list, rating and yardstick tables, the last 12 gate results with the rule each failed, speed, disk, a round-robin among the newest 8 versions, the commands to play, resume or continue, and the possible next steps (resume with smaller steps, a 10M model, a closed-sheet run) with the evidence for each.
- "The model" means the latest promoted version; the test page preselects it and any version can be picked.
- The final run lives in git-ignored `runs/final/` and starts from fresh random weights with a fixed seed.
- The launch checklist gains user lines: idle sleep prevented, no macOS updates during the run, optionally exclude `runs/` from Spotlight.

**Test page**
- Shows "Model thinks it wins X%" each turn, including at preview. It can run while training continues (its model runs on the CPU), and the 1-second reply check is also measured under training load.
- Your games are saved for review in their own folder and never enter training.
- Out for the first run: choosing the model's team, advice for your side, explanations of its choices, sprites.

**Documents**
- Before Phase 1, architecture.md is brought in line with decisions.md (joint actions, PyTorch at about 5M, Mega only, phases 0–9); the superseded text for A12 and A13 above is marked "not adopted"; goal.md's "Tera, Mega" wording and the missing check number 7.5 are tidied. No behaviour changes.
