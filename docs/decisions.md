# Decisions and boundaries

Everything we've agreed on so far, with the reason where it matters. All decisions were made on 2026-12-13 unless noted. Anything not listed here, or listed under **Open**, hasn't been decided yet.

## Game and format

| Decision | Choice | Notes |
|---|---|---|
| Battle type | VGC doubles | Not singles. |
| Regulation | Pokémon Champions, whichever Champions format on Showdown has the most data | **B1, decided 2026-12-13: VGC 2026 Reg M-C** *(Amended 2026-12-14, C15: games run under Reg M-D rules so M-D items are allowed; the pool, usage data and Pokémon stay M-C's.)* (`gen9championsvgc2026regmc`, Bo1). It passed the A3 data test (1,063,949 battles in Nov 2026). The newer Reg M-D had no stats yet; no plan to move to it. |
| Pokémon pool | Top ~100 by usage | **B4, decided 2026-12-13: top 100 species.** A Mega counts as part of its base species (it's an item choice), so the pool is ranked by species, not by Smogon's separate Mega entries. Ranked from the B3 stats. |
| Match format | Single games (Bo1) | Best-of-3 sets are out of scope for now. |
| Team preview | The model decides which 4 to bring and which 2 to lead | |

## Information each side sees

| Decision | Choice | Notes |
|---|---|---|
| Team sheets | **Open team sheets** for the first training run | Both sides see species, items, abilities and moves. The only mechanic is Mega Evolution, shown through the held Mega Stone. Stat spreads (Stat Points **and nature**) stay hidden. **B2, decided 2026-12-13:** Showdown's Champions sheet shows nature, so a filter removes the opponent's nature from the sheet. |
| Closed team sheets | Possibly a later training run, once there's a good open-sheet model | It would continue from the open-sheet model, with a mix of open and closed games so it doesn't forget open-sheet play. |
| Input ready for closed sheets | **Yes, from day one** | Every opponent detail gets a known/unknown marker, plus a revealed-so-far record and a rules flag. During open-sheet training the markers are always "known". Why: adding inputs later works (OpenAI Five's "surgery"), but costs tooling, every stored past version has to be patched too, and a patched model plateaued below one built for the final setup. |

## Teams

| Decision | Choice | Notes |
|---|---|---|
| Team source | Built from Showdown usage stats | **B3, decided 2026-12-13:** rating cutoff **1500**, a **3-month blend (Sep, Oct, Nov 2026)** weighted by battles. Teams sampled from the detailed (chaos) distributions and checked legal by Showdown, with simple rules only where data is thin. |
| Stat spreads | Mostly sampled from usage stats, plus a small share of unusual/random ones | So the model doesn't assume every opponent is standard. |

## Training

| Decision | Choice | Notes |
|---|---|---|
| Method | Reinforcement-learning self-play with PPO | Each move is graded by how much it changed the predicted win chance. Learning is continuous; versions are snapshots. |
| Starting point | **Pure zero**: random weights | No human replays and no copying of a scripted bot first. |
| Reward | **Win/loss only** (+1 win, 0 loss) | No in-game hints such as rewards for knockouts or HP lead. |
| Model inputs | Raw state **plus hand-computed facts** | Facts include damage ranges, likely speed order, type matchups and KO flags. They must match **Showdown's own code** *(B7 amended: computed by our Rust port of it, verified exactly against it)* (items, abilities etc. change them) and **rigorously tested** for correctness. |
| Model size | Medium, **~5–10M parameters** | |
| Output names | Keep the standard names **policy** (what to do) and **value** (win chance) | |

## Evaluation and versioning

| Decision | Choice | Notes |
|---|---|---|
| Gate | A snapshot becomes V(n+1) if it wins **≥55%** against the current best **and** never drops **below 45%** against any older version | About **1,000 games per check** (roughly ±3% margin of error). |
| League | Past versions are kept as training opponents | Stops the model from cycling between strategies (rock-paper-scissors). |
| Yardsticks | A random bot and a max-damage bot | Win rates against them are logged for every snapshot. They aren't part of the gate. |
| Stopping point | When improvement **plateaus**: several consecutive gate checks produce no new version | The exact number of checks isn't set yet. |

## Compute

| Decision | Choice |
|---|---|
| Where | Locally only, on an Apple M1 (4P + 4E cores, 16 GB) |
| How much | The Mac is dedicated to this; use everything, around the clock |

## Using the model

| Decision | Choice |
|---|---|
| Look-ahead at decision time | None: answers come straight from the model |
| In-match tool | Deferred; not a goal of the initial training |
| Test page | Needed: save your own team and play against a random team controlled by the model |

## Tooling

| Decision | Choice |
|---|---|
| Default language | Python |
| Python packages / environments | `uv` (Homebrew Python 3.15; a uv-managed older Python if a library needs it) |
| Node | Only where recommended and approved: approved for the Showdown battle engine |
| Node packages | `pnpm` |
| Battle engine | Pokémon Showdown's simulator, run without a UI |

## Build and run decisions (A1–A15)

Answered on 2026-12-13. The questions and options are in [decisions-needed.md](decisions-needed.md) Section A.

| ID | Decision | Choice |
|---|---|---|
| A1 | When a phase can't pass | Up to 3 fix-and-rerun attempts *(time caps removed 2026-12-14, see 'Phase time limits')*, then **stop** (only the test page, Phase 8, may be skipped). **Before stopping, an independent review checks whether the failing check is valid.** A flaky or environmental failure is re-run. A genuinely buggy test may be fixed, preserving its intent and threshold, and logged in the phase report. Only real failures stop the workflow. Thresholds are never loosened; failing tests are never deleted or narrowed. |
| A2 | Build budget | Continuous, day and night, full proof budgets: Phase 2 ≤ 8 h and Phase 5 ≤ 12 h of training per attempt; 8 h soak test |
| A3 | "Thin" Champions data | Written sufficiency test at Phase 0, the only stop point for data. Sufficient = a single-game doubles Champions format exists, ≥ 200,000 battles in the latest full month, per-Pokémon detail published, and the 100th Pokémon has ≥ 2,000 team appearances. After Phase 0 the data is frozen. |
| A4 | Versions | Pin one Showdown commit and the usage stats at Phase 0, for the whole build and first run. Pinned: Showdown `24c80eefdadc02bbcac1d3a3e69c9f89dad244f7`; stats = Sep–Nov 2026 blend (B3). |
| A5 | Two active Pokémon | **Joint**: one choice over every legal pair of actions per turn. Team preview: one choice among the 90 bring-4/lead-2 combinations. |
| A6 | Learning proofs (build only) | Moderate. Phase 2: ≥ 90% vs random and ≥ 55% vs max-damage. Phase 5: ≥ 95% vs random and ≥ 65% vs max-damage. Both: beats its own quarter-way snapshot ≥ 55%, and win chance calibrated. |
| A7 | Gate opponents | 1,000 games vs the current best; only if that passes, 1,000 vs each of up to 10 older versions (5 newest + 5 spread through history). Played as **team-swapped pairs** (500 team pairs × 2, teams reversed in the second game) so team strength cancels and only piloting is measured; the same applies to yardstick measurements and learning proofs. Draws count half; training pauses during a check. |
| A8 | Gate frequency | About every 2 hours of training, fixed as a number of updates from Phase 0's measurements |
| A9 | Plateau | 12 failed gate checks in a row. Halts cleanly, stays resumable, deletes nothing. |
| A10 | Opponent mix | 80% current self, 20% past versions weighted toward the ones it struggles against (uniform if the weighting fails its tests) |
| A11 | Crash recovery | Safe checkpoint every 10 min; a supervisor restarts crashed processes; stops with an alert after 5 crashes in 10 min. A reboot helper is written but not installed. |
| A12 | Sleep, battery, heat | **Nothing built for it.** The user keeps the Mac awake and charging. Checkpoints only. |
| A13 | Disk | Keep every promoted version, the last 3 rolling checkpoints, all gate/yardstick results and metrics, full logs for 1 in 1,000 training games and 20 games per gate check; delete failed snapshots. **Cap: 50 GB of project disk use**; the run pauses cleanly if it reaches the cap. Estimated 150–650 MB a day, so roughly 2.5–12 months. |
| A14 | Seeds | Every game replayable from its logged seed, teams and actions; fixed seed schedules for gate, yardstick and test games. Training isn't bit-for-bit repeatable. |
| A15 | Test page | Minimal local web page: paste and save a team in Showdown export format, play a full game against the model on a random generated team, buttons for legal actions only, text battle log, model's win chance. Local only. |

## Full-plan review decisions (Section C)

See [decisions-needed.md](decisions-needed.md) Section C for the options behind each answer.

| # | Topic | Decision (2026-12-14) |
|---|---|---|
| C1 | Hidden information in the legal-action list | **Player view only.** The action list is built only from what the player is shown. An `[Unavailable choice]` refusal is new information and the model chooses again. Checks 1.1, 1.2a and 8.3 read "0 invalid choices; unavailable refusals handled and counted". |
| C2 | Turn limit, draws, discount | **150-turn cap; a capped game or tie is a draw worth 0.5 to both; discount fixed at 1** (not tunable), so the value stays a true win chance. Draw/cap rate logged, alert (not stop) above 1%. |
| C3 | Max-damage yardstick bot | **Smarter bot:** each Pokémon picks the move and target with the highest expected damage as % of remaining HP (× accuracy; spread moves count damage to its partner against), prefers certain KOs, avoids two Pokémon overkilling one target, picks its 4 by type matchup, Mega Evolves as soon as possible, never switches by choice, uses only player-visible information. Random bot = uniform over the legal list. Frozen as yardstick v1. |
| C4 | How moves are chosen outside training | **Trimmed dice** for gate checks, learning proofs, yardstick games, final tests and the test page: drop options under 5% of the favourite's probability, rescale, then sample. Frozen league opponents play the same way. Training uses full sampling. Top-choice win rate vs the bots is logged as information only. Test page has a 'top choice only' switch. |
| C5 | How Pokémon, moves, items and abilities are represented | **Properties + descriptions + names.** Pokémon: types, base stats and other Showdown data. Moves: properties (type, power, accuracy, category, priority, target…) plus a description vector. Items and abilities: a description vector. Description vectors are made once in Phase 4 from Showdown's text descriptions by the local Ollama model `qwen3-embedding:0.6b` (id `ac6da0dfba84`, 1,024 numbers each), saved as a table in the project, and squeezed by a small learned layer inside the model. Names (learned IDs) are kept too, hidden in a share of training games so the model can't rely on them. A Mega Stone is also described by the form it gives. Report-only check in Phase 5: 3 of the reduced-pool species never trained; win rates for teams containing them reported. |
| C6 | How the joint policy scores an action | **By what the action is.** Compact input (12 Pokémon + field + a few fact tokens); each legal option scored from its Pokémon + move description + target + that option's facts; a pair's score = the two option scores + a small interaction term; team preview scores the 90 options from the 6 own Pokémon. Every target Showdown accepts stays legal, partner included. |
| C7 | Current board or recent history | **Board + last 2 turns.** Explicit counters (field-effect turns left, Protect streak, first turn on the field, last move used, locks and timers) plus a summary of the last 2 turns: each side's actions, targets, who moved first, damage dealt as % HP. |
| C8 | Win chance per option | **One win chance for the position only** (policy + value, as planned). No per-option win chances in the first run. This narrows goal.md (now noted there). |
| C9 | Side tasks (auxiliary predictions) | **Opponent-action prediction on from the start** (Phase 2 attempt 1, Phase 5 and the final run): the model also predicts the opponent's joint action each turn, graded against what the opponent actually did; small weight; accuracy logged. Reward stays win/loss; still pure self-play; the prediction never picks moves. **No next-turn HP guessing and no other side tasks.** If a learning proof fails with it on, attempts 2–3 use only the plan's tuning knobs; nothing else is added; then the build stops and asks. If opponent prediction appears to harm learning, the build stops and asks. Not shown on the test page. |
| C10 | Which facts are computed | **Field + both benches + preview + both Megas.** Each turn: my 2 actives' moves vs their 2 actives and theirs vs mine; their actives' moves vs each of my benched Pokémon; my actives' moves vs each of their not-currently-active Pokémon from the sheet (with its status: seen, known brought, not yet seen); a 6-vs-6 table once at team preview; while my Mega is unused, my stone holder as its Mega form attacking and being attacked, plus speed; while their Mega is unused, the same for their stone holder's Mega form. Per pair: guaranteed range, usage-weighted probability with in-game narrowing (C11), sure/possible KO, accuracy, type multiplier, faster/slower probability. If too slow, the workflow stops and asks (no automatic fallback). |
| C11 | Facts against the opponent's hidden spread | **Guaranteed range + probability + in-game narrowing.** Each fact gives (1) the guaranteed range over every legal spread and nature, and (2) a probability (e.g. "you outspeed 46%", "KO chance 70%") computed over the spreads people actually run on that Pokémon, weighted by usage (B3 stats), grouped into ~10–20 buckets per Pokémon. Observations during the game (who moved first, damage dealt and taken) rule out spreads that couldn't have produced them, using Showdown's own code and accounting for every speed/damage modifier and damage roll. Frozen check: over thousands of games the true spread is never ruled out (100%); if observations contradict every remaining spread, the odds reset to the usage prior. Usage stats enter the inputs only as this prior about spreads, never as play advice. |
| C12 | Facts that can't be made exact | **Mark 'not computed'.** Every fact carries a 'not computed' marker from the start. An interaction that can't be made exact is switched to 'not computed' and listed; the 100% thresholds apply to computed facts; the build stops only if more than 1% of sampled attacks are affected. The same marker covers possibly disguised (Illusion) targets. |
| C13 | What's in the pool | **Battle-different forms are separate pool entries** (Rotom-Wash vs Rotom-Heat, Arcanine vs Arcanine-Hisui); only Megas and cosmetic/gender forms fold into the base (B4). **Keep every move, item and ability the stats list**, sampled at their true rates; anything the pinned validator rejects is dropped and reported. *Note (C15): the 'true rates' part is superseded; sets come from Showdown's generator and the archetype teams.* |
| C14 | Room for the future in the input | **All Champions data + spare.** The dictionary covers everything in the pinned Showdown's Champions data (all Reg M-D Pokémon, moves, items, abilities) plus ~20% spare slots per category, a regulation marker (always the training format) and a generic mechanic field with Mega as the only live value. Training uses the top-100 pool. |
| C15 | How teams are generated | **Showdown's random-doubles generator (70% of games) + 100 Sonnet-written archetype teams (30%).** All games run under **Reg M-D rules** (same mechanics and Pokémon as M-C; the M-C item bans are lifted); usage data stays the Reg M-C stats (B3). *Random part:* Showdown's Champions random-doubles sets (moves, items, abilities) as written, species filtered to the pool and equally likely, one Mega per team as the generator does it; **spreads replaced** by a realistic spread for that Pokémon from the usage stats (10% plausible unusual, C17). *Archetype part:* written once in Phase 4 by Sonnet agents given the legal Pokémon list, the rules and the usage data; Sonnet chooses the archetypes; only pool Pokémon; every team passes Showdown's validator; saved as a file in the project; each use re-draws spreads (moves and items stay as written). No user review, no hold-out. Replaces the stats-based sampler and its coherence rules. |
| C18 | Planner-written pass marks | **Fix three, confirm the rest.** (1) Checks 3.7 and 4.16 replaced by one absolute floor fixed at Phase 0 sign-off: simulator + facts + encoder produce ≥ 1.5× the decisions per second the learner consumes (from 0.10). (2) Check 6.3 window widened to 45–55%. (3) Check 4.3 rewritten for C15: species inside the pool, spreads drawn from real usage spreads, every team passes the validator, the 70/30 split holds, the 100 archetype teams are intact. 9.8's earlier full-pool check is C19. Every other planner-written mark (1.7, 2.6, 2.7, 3.2, 5.3, 5.7, 6.8, 6.9, 9.2, 9.3, 9.5) is confirmed as written. |
| C19 | Final run pool | **Full 100-Pokémon pool from the first game** (no staging). Plus an earlier full-pool check: a 3-hour full-pool run at the end of Phase 5 that must beat the random bot ≥ 70%. |
| C20 | When the gate interval K is fixed | **At the end of Phase 5**, from the real system's measured sustained (hot) speed: "about 2 hours" (A8) converted once into a fixed number of updates, then frozen for Phases 6, 9 and the final run. |
| C21 | Learning over a multi-week run | **Step down + weekly report.** After 6 failed gate checks in a row, halve the learning rate and the exploration bonus (at most 3 times over the run). The 12-in-a-row plateau rule (A9) is unchanged; a promotion resets the count. No time limit; a weekly progress report in the status output. |
| C22 | Rollback after failed gate checks | **Roll back if clearly worse:** if the learner scores below 45% against the current best at two gate checks in a row, reload the best version (weights and training state) and continue from it; these still count as failed checks for A9. Plus a not-a-number guard per update: skip it, reload the last checkpoint, alert after 3 in a day. The best version's optimiser state (~40 MB) is always kept. |
| C23 | Progress once the bots are beaten | **Add a strength rating:** an Elo-style rating per version from gate games plus 1,000 games against 3 fixed reference versions per promotion; shown in the status, the weekly report and the plateau summary. goal.md's "success during training" reads as the rating still rising. |
| C24 | Off-pool teams on the test page | **Accept any legal team, with a warning** listing anything outside the training pool or rarely/never seen in training. Facts for anything that can't be computed show as 'not computed' (C12). |
| C25 | Preview model before the real run | **Delete everything** at the end of the build, as planned. No preview model is kept; the first trained model to play is from the real run. |
| C26 | Sleep, alerts and backup | **Nothing built (A12 as recorded):** no keep-awake command, stops and alerts are written as files and shown in the status only, no backup. The user keeps the Mac awake and charging. |
| C15a | Follow-ups to C15 (decided 2026-12-14) | **Check 4.5:** '≥ 99% of 100,000 teams distinct' applies to the random-generator part only (distinct by sets); the teammate-affinity half is report-only. **70/30 split drawn per team** (each side independently: ~49% random vs random, 42% mixed, 9% archetype vs archetype). **Workflow readings accepted:** opponent-prediction loss weight 0.1; names hidden in 25% of training games; rating reference versions V0, V5, V15 with 1,000 games each; 'rarely seen' on the test page = under 1 in 10,000 team slots; 'prediction harms learning' trigger = over 50% of the shared-layer gradient. |
| C16 | How often rare Pokémon appear | ~~Mild flattening (usage^0.7)~~ **Superseded by C15:** the random generator picks pool species equally often; the archetype teams set their own mix. |
| C17 | What an "unusual" spread means | **Plausible unusual:** 10% of Pokémon in every generated team get 66 Stat Points spread randomly across HP, Defense, Sp. Def, Speed and the attacking stat its moves use; the nature never lowers that attacking stat. |

## Open

| Item | Status |
|---|---|
| B6 | **Decided 2026-12-13: PyTorch** on the Mac's GPU (MPS), fp16 mixed precision + `torch.compile`, model **~5M parameters** (the low end of the agreed 5–10M). See [framework-recommendation.md](framework-recommendation.md). |
| B1–B4 | **Decided 2026-12-13** (see Game and format, Information, Teams above). Mechanic confirmed: Mega Evolution only, once per side per battle; at most one Mega per turn across both slots. |
| B5 | **Rule decided 2026-12-14:** use the worker count and transport Phase 0 measures as fastest sustained in the combined-load test (0.10), with 2 PPO passes per batch. Applied automatically when Phase 0 finishes. |
| B5 applied (0.10 inconclusive) | **Decided by the user 2026-12-14 ~16:10.** 0.10 could not pass its steadiness check: in every run the fanless M1's GPU (the learner, which is the bottleneck in every setup; learner wait 0%) heats up after 8–14 minutes, its step time rises from ~277 ms to 340–420 ms and end-to-end speed drops 20–25%. Attempt 1 of 3 failed for all four setups and attempt 2's first run failed (24%); the remaining runs were stopped. The four setups were effectively tied (820–833 decisions/s in minutes 0–5 for all four). **Use 8 workers (all cores, matching B8) + TCP, 2 PPO passes per batch.** 8 + TCP led every attempt, TCP ranked faster in 0.7, and the real training workers will add CPU work (the Rust damage facts), so the spare cores will be used. **Frozen speed baseline is the after-slowdown figure:** E₀ = 651.6 decisions/s and L₀ = 651.9 (1,303.9 positions/s ÷ 2), from 8 + TCP's latest valid run (c8-tcp-a2, last 5-minute window, fully after the slowdown), so F = 1.5 × L₀ ≈ 978. The pre-slowdown ~825 is recorded for information only. 0.10 is reported as inconclusive with this reason; this is not a stop. |
| B7 | **Rule decided 2026-12-14:** use the fact code path with 0 unexplained mismatches against Showdown's battle log (0.8); if both, the faster; if neither, stop and ask. |
| B7 amended | **Decided 2026-12-14 after 0.8 measured the costs** (Showdown's own damage function ~1 decision/s; Smogon's calculator 30–170 decisions/s and wrong on 2.6% of attacks; the learner needs ~780 decisions/s, so the C18 floor is ~1,200). **Facts use our own damage calculator written in Rust**, ported from **Showdown's own damage code** (core formula plus every damage-affecting item, ability and move handler); Smogon's calculator is only a guide. Called from the simulator workers; it computes only the facts the model sees (Showdown still runs the battle). Built for speed: modifiers worked out once per matchup (attacker + move + one specific target), with the 10–20 spread guesses × 16 rolls batched; stat-dependent moves (Foul Play, Body Press, Gyro Ball…) per guess. **Accuracy target 100% on everything computed** (exotic cases marked 'not computed', C12, ≤ 1%). **Verification is the top priority of the build; use whatever time it needs:** (1) exact equality of all 16 damage values against Showdown's own damage function, not just 'contains the actual damage'; (2) random differential testing over millions of generated situations weighted towards rare items/abilities/field effects, 0 mismatches; (3) real-game comparison; (4) the scenario suite and coverage check; the same exact-against-Showdown approach for speed order and the C11 probabilities; any Showdown upgrade re-runs all of it. **Caching:** built uncached first and measured; caching added only if speed needs it and only if cached answers are identical to uncached ones over millions of decisions; during training 1 in 1,000 decisions is recomputed uncached and any difference stops the run; if caching can't be made exact it is dropped. Rust is installed laptop-wide by the user (Homebrew); the project uses it and does not remove it. |
| B8 | **Rule decided 2026-12-14:** run in whichever operating point (full load or performance cores only) keeps the higher throughput over the last minutes of its 30-minute run (0.6). |
| Phase time limits | ~~Longer caps apply without asking~~ **Superseded 2026-12-14 ~11:10: no hard time caps on phases.** A phase runs as long as it is making progress and its results are still needed. The workflow reviews progress periodically (every few hours, and after each failed attempt); if continuing clearly makes no sense (the same failure repeating with no new cause, or stuck), it stops and asks the user. A phase ends early only when every check has passed and its report is complete. Fixed measurement lengths that define a check (12-hour learning proofs, 8-hour soak, 30-minute heat runs, attempt counts) stay. |
| Phase 0 time limit | **Decided 2026-12-14 ~11:00:** Phase 0 ran past its 10 h cap (0.5's thermal re-runs). The user lets it run to completion (last test, report, independent check, close); the overrun is not a stop. 0.5 stays inconclusive as the plan prescribes; S₀ comes from 0.6. |
| After Phase 0 | **Decided 2026-12-14:** once Phase 0 finishes and B5/B7/B8 are applied by the rules above, the build continues into Phase 1 and onward without waiting for sign-off, stopping only per the plan's stop rules. |
| In-match tool design | Deferred |

## Made during build

Small decisions and rule results recorded by the build workflow, each with its reason. The user may overrule any of them.

| ID | Date | Decision | Reason |
|---|---|---|---|
| 0.12 Operating point **[B8]** | 2026-12-14 | **Full load: all 8 cores (4 performance + 4 efficiency), 8 simulator workers launched at default priority, no core pinning.** | B8 rule applied to 0.6 (Reg M-D, 30-minute runs, recomputed from the per-minute log): mean of minutes 26-30 was **5,828 decisions/s at full load** vs **4,603 with performance cores only** (4 workers), so full load keeps the higher throughput (+26.6%). |
| 0.13 Workers, transport, PPO passes **[B5]** | 2026-12-14 | **8 simulator workers + TCP loopback, 2 PPO passes per batch. E₀ = 651.6 decisions/s, L₀ = 651.9, F = 1.5 × L₀ ≈ 978** (from run c8-tcp-a2, last 5-minute window). | 0.10 was inconclusive (the GPU slows down after 8-14 minutes in every run; the four setups ran at 820-833 decisions/s in minutes 0-5), so the rule could not pick a winner from a passing run. Applied exactly as the user decided on 2026-12-14 (row "B5 applied (0.10 inconclusive)"). Every candidate's (a), (b) and end-to-end figures are in docs/phase-0-decision-report.md, B5. |
| 0.14 Fact code path **[B7 amended]** | 2026-12-14 | **Facts come from our own Rust damage calculator ported from Showdown's damage code; reference = Showdown's own damage function on a copied battle (0.8 candidate A); Smogon's calculator = guide only (and the Phase 1 max-damage bot).** The reference is clean: 0 unexplained mismatches in 0.8 (11,277 attacks, 11 mismatches, all 11 explained). | Recorded as the user decided (B7 amended). The plan requires the reference to be clean before Phase 3 can compare against it; 0.8 shows it is. A's 11 mismatches are all later hits of multi-hit moves after Weak Armor or Stamina changed a stage, caused by the harness predicting every hit from the start of the action; re-running A with the logged stage changes reproduced all 11. |
| Pool forms (C13 reading) | 2026-12-14 | A forme folds into its base only if Showdown gives it the same base stats and types (cosmetic and gender-only formes, e.g. Meowstic-F, Toxtricity-Low-Key); a Mega folds into the forme it evolves from (Floette-Mega → Floette-Eternal, Meowstic-F-Mega → Meowstic). **Indeedee-F and Basculegion-F, which are gender formes with different base stats, are separate entries.** | C13 option (a) reads "forms with different stats or types are separate pool entries". Folding Indeedee-F into Indeedee and Basculegion-F into Basculegion instead would change two pool members (Snorlax and Inteleon would enter); flagged in the Phase 0 report for the user. |
| Pool ranking and A3 count | 2026-12-14 | Pool ranked by usage % at cutoff 1500, Sep/Oct/Nov 2026 blended by battles (B3); A3's "team appearances" = the summary table's Raw column for 2026-11, summed over an entry's folded members. | B3 fixes the cutoff and blend; the Raw column is the conservative (lower) count 0.2 already used for A3, and it is the same at every cutoff. |
| Frozen decisions per game | 2026-12-14 | **25.67** (random-vs-random, Reg M-D, 0.6 full-load run, 428,632 games). | The largest sample under the training format; 0.10's runs agree (25.55-25.70). Real self-play games will differ; this is the figure Phase 0's projections use. |
