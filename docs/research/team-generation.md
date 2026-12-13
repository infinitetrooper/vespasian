# Team generation: how to make teams that look human-built and stay diverse

Research for decision **C15**. Written 2026-12-14. Nothing here changes a recorded decision: the pool (B4, C13), the usage^0.7 weighting (C16) and the 10% unusual spreads (C17) are taken as fixed.

## The short answer

- **Recommended: a stats-anchored conditional sampler** (Option 2 below). Build the team one Pokémon at a time using the teammate table, build each set in a fixed order so later choices fit earlier ones, forbid only options that are *dead or contradictory*, then re-tune the weights so the output still matches the usage percentages.
- **Not recommended for the first run: the evolutionary idea**, in any form. It selects teams by how a still-learning model pilots them, which pulls the training metagame away from the human one. It is worth logging the data that would let you try it later.
- One finding changes the current C15 wording: the proposed rule "at most 2 Mega Stone holders per team" is not supported by the data. See "What the data showed".

## What the stats can and can't tell us

Smogon publishes, per Pokémon, separate percentages for moves, items, abilities, spreads (nature and Stat Points together) and teammates. It doesn't publish whole sets or whole teams. So we know Sneasler runs Protect 74% of the time and White Herb 43% of the time, but not how often it runs both.

Three things in the data help more than expected:

- **Megas are separate entries.** "Charizard-Mega-Y" has its own moves, spreads and teammates, apart from plain "Charizard", and holds its stone 100% of the time. So "what does this Pokémon run when it's the Mega" is real data, not a guess.
- **Nature and Stat Points come as one unit.** A spread like `Adamant:2/32/0/0/0/32` already tells us the set is physical.
- **The teammate table is per form and complete** (300+ teammates per Pokémon), so cores are visible as pairs.

## What the data showed (2026-11, cutoff 1500)

I ran a few light checks on the local stats file. They are single-month figures, not the B3 blend.

| Finding | Number | Why it matters |
|---|---|---|
| Mega Stone holders per team | **1.74 on average**; a team with one Mega holder has 0.78 others on average | Real teams usually carry two Mega options and pick one per game. A cap of 2 would cut real teams; the teammate table should decide, with a loose cap (see Option 2). |
| Choice item together with Protect, Detect or Fake Out, if drawn independently | about **2.5% of Pokémon**, so roughly 1 team in 7 has one; for Garchomp alone, 23% of its sets | Independent draws produce visible nonsense often enough to matter. |
| Sneasler holds Psychic Seed 22% of the time; Indeedee (either form) is its teammate about 26% of the time | These match because the seed only works with Psychic Terrain | Drawn independently, about three in four Psychic Seed Sneaslers would have no terrain: a dead item. Some coherence is between teammates, not inside one set. |

## (a) What real teams have that random ones lack

1. **Coherent sets.** Moves, item, ability and spread agree: no Choice item with Protect, no physical spread on a special attacker, no four status moves.
2. **Enablers with their users.** A terrain seed has a terrain setter. Weather abusers (Swift Swim, Solar Power, Solar Beam) come with the weather. Trick Room teams are slow.
3. **Cores.** Pairs and trios that cover each other, such as Pelipper with Archaludon (68% of Pelipper's teams).
4. **A plan for speed.** Tailwind, Trick Room, Icy Wind, or simply fast Pokémon.
5. **Support roles.** Fake Out, redirection, Intimidate, Wide Guard.
6. **A sensible Mega plan.** One or two stone holders, not five.
7. **No duplicate items.** Teams built for the cartridge rules avoid repeats.

Items 1, 2, 6 and 7 can be enforced from the stats plus game mechanics. Items 3 to 5 are tendencies, not rules. Real ladder teams at 1500+ break them regularly, so forcing them would make teams *less* like the ladder.

## (b) Approaches found

### 1. Showdown's random-battle generator (hand-curated roles)

- **How it works.** Each Pokémon has one to three hand-written "roles", each with its own small move list (in the local `doubles-sets.json`: Offensive Protect, Choice Item user, Doubles Support and five others). Steps run in a fixed order: species, role, moves, ability, item, spread. After each move is added, incompatible moves are removed. The item comes from a long ordered rule list. Team-level limits: at most 2 of a type, at most 3 weak to one type, one Mega, no clashing weather setters.
- **Evidence.** Local code (`node_modules/pokemon-showdown/data/random-battles/champions/teams.ts`) and the Smogon explainer, which says later steps never revisit earlier ones.
- **Pros.** Coherent, fast, seeded, proven over years. **Cons.** It isn't the ladder: levels are scaled, items come from rules and not usage, and the species mix is near-uniform. It ignores our stats entirely.
- **Fit.** Not usable as the generator. Useful as a **source of vetted rules** (its move-incompatibility and weather-clash lists) and for the fixed build order.

### 2. Showdown's Champions rental sets (Roster Ranch Rumble)

- **How it works.** One "flagship" move plus random others; the spread is then derived from the moves (physical first move gives max Attack), the nature raises a maxed stat, and the item comes from rules.
- **Takeaway.** Even Showdown's simplest generator picks **moves first, then a spread that suits them, then the item**. Same order as recommended below.

### 3. Sampling from usage stats (what other RL projects do)

- **Metamon** (UT Austin, human-level singles): its early generated team set drew movesets from all-time usage stats. Later sets start from real replays and fill the hidden parts from usage stats, and the newest look up similar teams in their replay data. The project moved *away* from pure stats sampling as it matured, which is a mild warning. The replay route is ruled out here.
- **VGC-Bench** (doubles RL benchmark): ships a scraper for real tournament teams and treats team building as an open problem. Its key result: an agent trained on 64 teams loses about 70% to one trained on a single team when playing that team, but wins about 67% on unseen teams. Diversity costs peak strength and buys generalisation, which is the trade Vespasian has already chosen.
- **"A new kind of usage stats"** (Smogon forum, by the author of the Technical Machine bot): builds teams by chaining conditional statistics, each pick conditioned on earlier picks. He says the public aggregate stats are too thin for his version and uses raw battle logs. This confirms both the method and the limit we face.
- **Fit.** This is the base of every option below. On its own (independent draws) it is C15 option a.

### 4. Statistical methods for sampling from separate percentages

- **Sequential conditional sampling.** Pick one thing, then pick the next using what's already chosen. For teams: weight each candidate by its usage and by how much more often than chance it appears beside the Pokémon already picked. Simple and fast.
- **Gibbs sampling.** Start with any team, then repeatedly swap one member for a new one drawn given the other five. After a few passes the result no longer depends on pick order. Used in transport research to build synthetic populations from partial tables (Farooq and Bierlaire).
- **Pairwise maximum-entropy model.** The most "neutral" model that matches every single rate and every pair rate and assumes nothing else. In other fields, pairwise models have captured most group structure (Schneidman et al., 2006). A Gibbs sampler draws from it.
- **Iterative proportional fitting ("raking").** After rules remove some combinations, the percentages drift. Raking nudges the weights until the output matches the targets again. Standard in survey statistics.
- **Fixed-size sampling with given inclusion rates.** Drawing 4 moves one after another by weight does **not** reproduce the listed move percentages (common moves come out too rare). Survey statistics has exact methods for this (conditional Poisson, Sampford, systematic sampling).
- **Rules with rejection.** Draw, test against rules, redraw on failure. Simple, but it shifts percentages unless followed by raking.
- **Limit of all of these.** They remove contradictions and reproduce pairs. They can't recover which moves truly go with which item, because that information isn't published.

### 5. Search and evolution (card games, Pokémon research)

- **Hearthstone.** Decks have been evolved by win rate against fixed opponents, and with MAP-Elites, which keeps the best deck in each "style" cell and so keeps variety (Fontaine et al., 2019). Play strategy was held fixed. A follow-up trained a model to predict deck results because playing the games was too expensive.
- **Pokémon.** A 2024 framework built teams from pick rates and RL-measured win rates to predict the metagame after balance changes. Its agents were below average ladder strength, and the metagame it found overlapped the real one but **did not match its ranking** (correlation weak and not significant). A Smogon study trained a team-building model on games played by a simple AI and found Tauros, widely held to be the best Gen 1 Pokémon, ranked 7th. The IEEE CoG VGC AI Competition has a team-building track, but on a simplified Pokémon-like game with random rosters.
- **Fit.** Assessed in (c).

## (c) The evolutionary idea, assessed

**The idea:** generate 5,000 teams, keep the top 10% by win rate, regenerate, repeat.

**What's good about it**
- It adds the one thing usage stats lack: a measure of whether a team *works*.
- It is a proven technique in card games.
- Quality-diversity versions (MAP-Elites) answer the collapse worry directly: keep the best team per niche (say, per Mega and per speed plan) instead of the best overall.

**The problems**
1. **Chicken-and-egg is real, and the evidence supports it.** Win rate measures the team *as piloted by the current model*. A weak pilot wins with simple, forgiving teams and loses with teams that need skill (Trick Room, setup, positioning). Those teams get culled, the model never learns them, and the bias feeds itself. Both Pokémon studies above show a weak pilot's metagame drifting from the human one.
2. **It aims at the wrong target.** The goal is to play well against teams humans bring. The 1500+ ladder stats are already the survivors of over a million battles a month of human selection. Selecting again by model win rate moves away from that.
3. **Cost.** Telling a 50% team from a 55% team takes about 400 games per team. 5,000 teams is about 2 million games per generation, spent on scoring and not on fresh teams. It also conflicts with "fresh teams almost every game".
4. **Quality-diversity fixes collapse but not 1 or 2.** It also needs hand-chosen niches, which is the same hand-written judgement C15 option c was faulted for.
5. **A moving target.** The model keeps changing, so a team's score goes stale.

**A fairer, smaller version worth keeping in mind**
- **Log, don't select.** Record win rates per Pokémon, set feature and pairing during training (team-swapped where possible). This costs nothing and shows whether some generated teams are junk.
- **If selection is ever added, trim only the bottom** (say the worst few percent of set patterns, judged late in training by a strong model) and keep most teams fresh from the generator.
- **Curriculum by surprise, not by win rate.** Research on training curricula (Prioritized Level Replay, MAESTRO) replays the situations where the model's predictions were most wrong. That targets weaknesses without redefining the metagame. This is a possible later experiment, not a first-run feature.

**Verdict:** the concerns you raised are correct. Don't use it to build the training teams in the first run.

## (d) How to check "a real player would build this" without real teams

| Check | What it compares | Type |
|---|---|---|
| 1. Rates reproduced | Per Pokémon: move, item, ability and spread rates of 100,000 generated teams vs the stats, **after** rules (as C18 option b proposes) | Hard number |
| 2. Pairs reproduced | Teammate rates in generated teams vs the teammate table | Hard number |
| 3. Mega count | Average stone holders per team vs the stats' implied 1.74 | Hard number |
| 4. Rule violations | Share of sets and teams with a dead or contradictory option | Hard number |
| 5. **Held-out: team styles** | Smogon's `metagame` file gives team-style shares the generator never reads (2026-11: no weather 44%, sun 22%, rain 18%, sand 11%, Trick Room 4.6%). Tag generated teams with the same definitions and compare | Hard number, independent of the inputs |
| 6. Role coverage | Share of teams with speed control, Fake Out, redirection, Intimidate. No ground truth, so report only | Report |
| 7. Blind look by you | You rate about 40 shuffled teams, half from independent draws and half from the chosen method, without knowing which. The chosen method should win clearly. You can add a few of your own teams as a reference | Human |
| 8. Checks and counters | Once a model is trained, see whether who-beats-whom in self-play agrees with the stats' checks/counters table | Late, report only. It tests the model as much as the teams |

Checks 1 to 3 must be run with the generator set to **true usage weights**, because the stats describe true usage. Training then switches to the decided usage^0.7 (C16). Check 5 is the strongest: it is the only team-level fact about real teams we have that the generator doesn't use. Its tag definitions come from Smogon's public stats script and were written for singles, so only the weather and Trick Room tags are trustworthy for doubles.

## (e) Options for C15

### Option 1. Independent draws plus a short set-rule list (the current recommendation, C15 b)
- **Builds:** independent draws, teammates from the table, five set rules, redraw on violation.
- **Checks:** 1, 2, 4.
- **Good:** smallest. **Weak:** doesn't handle dead items between teammates (terrain seeds), drifts from the stats' rates with no correction, and its "at most 2 Megas" rule conflicts with the data.

### Option 2. Stats-anchored conditional sampler (recommended)
- **Team:** pick the first Pokémon by weight (usage^0.7). Pick each next one by weight × how much it over-appears beside those already chosen. A few Gibbs swap passes remove pick-order bias. Megas are picked as their own entries, so the teammate table sets the Mega count; a loose cap (3) only guards against freaks.
- **Set, in fixed order:** form (Mega or not, from the stats) → 4 moves with an exact inclusion-rate method → item → ability → spread. Each step may only pick options that aren't dead or contradictory given earlier steps.
- **Rules are mechanical only:** Choice item with Protect, Detect or Fake Out; spread's attacking side opposite to the moves; fewer than 2 attacks unless the stats' common sets do that; item duplicates; terrain seed without that terrain on the team; weather-only abilities and moves with no setter; conflicting weather setters. The list is written into decisions.md. No rule says what a *good* team is.
- **Calibration:** after the rules, rake the weights so move, item, ability and spread rates match the stats again. This keeps C13's "true rates" promise.
- **C17 unchanged:** 10% of Pokémon get the plausible unusual spread afterwards.
- **Checks:** 1 to 7, with 5 as the headline. Also: speed (teams per second), same seed gives the same team, 100% pass Showdown's validator.
- **Good:** removes nonsense, keeps cores, stays on the stats, no opinions about the metagame. **Weak:** more to build and test than Option 1; still can't know true move-item pairings.

### Option 3. Option 2 plus team-level requirements (C15 c)
- **Adds:** every team must have speed control, a support move, and so on.
- **Checks:** as Option 2, but check 5 and 6 will move away from the stats by design.
- **Good:** teams look tidy. **Weak:** hard-codes one view of the metagame, and removes the scrappy teams that really exist at 1500+. Under Option 2, these features already appear at their true rates.

### Option 4. Option 2 plus selection by results (evolution or MAP-Elites)
- **Adds:** win-rate tracking per team pattern, niches, a keep-and-regenerate loop.
- **Checks:** as Option 2, plus diversity over time and drift from the stats.
- **Good:** could find strong teams. **Weak:** everything in (c). Best treated as a later experiment using the logs from Option 2.

### Recommendation
**Option 2**, with per-pattern win rates logged (from Option 4) but not used. Before deciding, two things need your call:
1. Whether to drop or loosen the "at most 2 Mega Stone holders" rule, given the 1.74 average.
2. Whether the mechanical rule list above is the right boundary, or whether you want any team-level rule from Option 3.

## What I couldn't confirm
- The exact share of real teams with 1, 2 or 3 Mega holders. Only the average is derivable from the stats.
- How VGC-Bench chose its experiment teams (the paper describes the scraper but not the selection).
- Details of Reis et al.'s adversarial team-building paper (IEEE Transactions on Games, 2024) beyond its summary.
- Fitness-evaluation details of the Hearthstone MAP-Elites paper; I read the abstract and summaries, not the full text.
- The data checks above use one month (2026-11); the B3 blend may differ slightly.

## Sources
- Local: `node_modules/pokemon-showdown/data/random-battles/champions/teams.ts`, `doubles-sets.json`, `rrr-sets.json`; `runs/phase-0/usage/2026-11/chaos/gen9championsvgc2026regmc-1500.json` and `metagame/…-1500.txt`; `runs/phase-0/results/0.2.md`
- Smogon, Gen 9 Random Battle roles and code explanation: https://www.smogon.com/forums/threads/gen-9-random-battle-roles-information-and-code-explanation.3712694/
- Smogon, "A new kind of usage stats": https://www.smogon.com/forums/threads/a-new-kind-of-usage-stats.3694691
- Smogon, "Algorithmic Pokémon Teambuilding": https://www.smogon.com/forums/threads/algorithmic-pok%C3%A9mon-teambuilding.3769764/
- VGC-Bench: https://arxiv.org/abs/2506.10326
- Metamon: https://github.com/UT-Austin-RPL/metamon and team sets https://huggingface.co/datasets/jakegrigsby/metamon-teams ; paper https://arxiv.org/abs/2504.04395
- A Framework for Predicting the Impact of Game Balance Changes through Meta Discovery: https://arxiv.org/abs/2409.07340
- VGC AI Competition: https://cog2025.inesc-id.pt/vgc/ ; original paper https://ludii.games/citations/COG2021-2.pdf
- The PokéAgent Challenge: https://arxiv.org/abs/2603.15563
- Mapping Hearthstone Deck Spaces through MAP-Elites with Sliding Boundaries: https://arxiv.org/abs/1904.10656
- Deep Surrogate Assisted MAP-Elites: https://arxiv.org/abs/2112.03534
- The Many AI Challenges of Hearthstone: https://arxiv.org/abs/1907.06562
- AI solutions for drafting in Magic: the Gathering: https://arxiv.org/abs/2009.00655
- MAESTRO (and Prioritized Level Replay): https://arxiv.org/abs/2303.03376
- Farooq, Bierlaire et al., simulation-based population synthesis: https://transp-or.epfl.ch/documents/technicalReports/FaroBierHurtFloe_PopSyn2013.pdf
- Schneidman et al., weak pairwise correlations: https://www.nature.com/articles/nature04701
- Fixed-size unequal-probability sampling (conditional Poisson, Sampford): https://arxiv.org/abs/1612.04965 and https://rdrr.io/pkg/sampling/man/UPmaxentropy.html
- Recipe recommendation using ingredient networks: https://arxiv.org/abs/1111.3919
- pkmn/smogon (processed Smogon stats and sets): https://github.com/pkmn/smogon
