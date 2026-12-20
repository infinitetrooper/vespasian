**GO**

# Phase 0 decision report

Phase 0 measured what the Section B decisions (B1–B8 in [decisions.md](decisions.md)) needed, built the frozen pool list, and applied the B5 and B8 rules. Assembled 2026-12-14. Every number here was copied from the Phase 0 result files under `runs/phase-0/`, which were deleted at cleanup (2026-12-14), so this report and [verification/phase-0.md](verification/phase-0.md) are the only record.

**Why GO.** The plan's GO needs four things, and all four hold:

| GO condition | Result |
|---|---|
| A3 data test passes on the pool list built by the C13 rule | **PASS.** The 100th entry (Toxtricity) has **14,521** team appearances in 2026-11 against a floor of 2,000 (B4 below). |
| 0.12 applied (operating point, B8) | **Applied: full load, all 8 cores.** 5,828 vs 4,603 decisions/s in minutes 26-30 (B8 below). |
| 0.13 applied (workers, transport, PPO passes, B5) | **Applied by the user's decision of 2026-12-14: 8 workers + TCP, 2 PPO passes**, E₀ = 651.6, L₀ = 651.9, F = 978. 0.10 itself is inconclusive (B5 below). |
| 0.14 recorded with its reference clean (B7 amended) | **Recorded.** The reference, Showdown's own damage function on a copied battle, has **0 unexplained mismatches** in 0.8 (B7 below). |

The build continues into Phase 1 without waiting for sign-off (decisions.md, "After Phase 0"). Nothing is still open (see "Still open at the end of Phase 0" near the end): 0.1 was first reported as inconclusive because the independent review its retry needed had not been done; that review was done on 2026-12-14 and 0.1 is now PASS. It did not change GO. Cleanup is done: `runs/phase-0/` was deleted on 2026-12-14.

## A few terms used below

- **Decision**: one choice a player makes (a team-preview pick, or the moves for both active Pokémon in a turn). A random-vs-random game has about 25.7 of them, counting both players.
- **Worker**: one separate program (a Node process) that runs Showdown battles. 8 workers means 8 such programs running side by side, one per CPU core.
- **Transport**: how a worker sends a game position to the Python program that runs the model, and gets the chosen action back. **TCP** (loopback) sends it like network traffic that never leaves the Mac; **pipes** connect the two programs' standard input and output directly; a **Unix-domain socket** is a third local option.
- **Learner**: the part that trains the model on the GPU. **PPO passes**: how many times training goes over each batch of new decisions (fixed at 2 by B5).
- **Bottleneck**: the slowest part of the chain, which sets the speed of the whole system.
- **Throttling**: the Mac slowing its own chips down when they get hot. This MacBook Air has no fan. Phase 0 could not read the chips' clock speed (that needs admin rights), so the slowdowns below are called *most likely* throttling: they match what heat does, but it was not measured directly.
- **thermalState**: macOS's own coarse heat signal, readable without admin rights: 0 normal, 1 fair, 2 serious, 3 critical.
- **Back-pressure**: a deliberate brake. The workers may run at most 2 rollouts (see below) ahead of the learner; when that buffer is full they wait. "Workers blocked by back-pressure 63% of the time" means they were idle, waiting for the learner, for 63% of the run.
- **Rollout** and **minibatch**: a rollout is the batch of new decisions the learner trains on in one update (8,192 here); training cuts it into minibatches (512 decisions each) and takes one learning step per minibatch.
- **MPS, fp16, torch.compile**: MPS is Apple's way for PyTorch to use the Mac's GPU; fp16 means doing most arithmetic in 16-bit numbers, which is faster and uses less memory; `torch.compile` turns the model into faster code before training.
- **Chaos files**: Smogon's detailed per-Pokémon statistics files (moves, items, abilities, spreads, teammates), as opposed to the short usage tables.
- **Spearman rank correlation**: how similar two rankings are, from 1 (the same order) down to -1 (reversed); 0.9 or more means the order barely changed.
- **Spread**: how much a number moved between measurement windows, as a share of its average; several trust checks limit it.

## Phase 0 at a glance

| ID | Question | Result | Format measured under |
|---|---|---|---|
| 0.1 | Does the pinned Showdown run a Champions doubles format? | **PASS** (attempt 2, after independent review; see B1): attempt 1 had 31 `[Unavailable choice]` refusals, all caused by facts Showdown hides from the player on purpose; attempt 2 fixed the test player and had 0. The independent review (2026-12-14) classified that change as a harness fix at the same threshold, not a narrowing. 26 Champions formats, 12 doubles; 12,000 of 12,000 games finished, 0 crashes, 0 `[Invalid choice]` in either attempt. No rule or GO condition depends on 0.1 | all 12 Champions doubles formats |
| 0.2 | Is the usage data enough? | **PASS**; A3 **GO** on the C13-built pool | Reg M-C stats |
| 0.3 | Which mechanic, and how does it show up? | **PASS**: Mega Evolution only, once per side per battle | Reg M-D and Reg M-C |
| 0.4 | What do open team sheets reveal? | **Inconclusive** (nature shown); settled by the user's B2 answer of 2026-12-13 | Reg M-D and Reg M-C |
| 0.5 | Raw simulator speed | **Inconclusive** (speed falls 12.7-14.9% in the first 3 minutes at 4+ workers); information only | Reg M-C |
| 0.6 | Sustained speed and heat | **PASS**; B8 rule applied | Reg M-D |
| 0.7 | Bridge (transport) cost | **PASS** | Reg M-D |
| 0.8 | Fact code paths | **PASS**; B7 amended recorded | Reg M-D |
| 0.9 | Framework | Already decided (B6); nothing measured | — |
| 0.10 | Combined load | **Inconclusive** (most likely GPU throttling after 8-14 minutes; setups effectively tied); B5 applied by the user's decision | Reg M-D |
| 0.11 | Projections | Computed below from E₀ and S₀ | Reg M-D |

## B1. Which format

**Decided by the user on 2026-12-13: VGC 2026 Reg M-C (`gen9championsvgc2026regmc`, single games), for the pool, usage data and Pokémon. Amended 2026-12-14 (C15): every game is played under Reg M-D rules (`gen9championsvgc2026regmd`)**, which has the same mechanics and Pokémon as M-C but lifts M-C's 12 item bans. The plan uses `gen9championsvgc2026regmd` as a fixed setting in every phase.

**Data (0.1, 0.2).** Pinned Showdown `24c80eefdadc02bbcac1d3a3e69c9f89dad244f7`. 26 of its 349 formats are Champions formats; 12 are doubles. The single-game VGC candidates are Reg M-D (newest, "Featured"), Reg M-C and Reg M-B ("Past VGC Regulations"). All 12 doubles formats finished 1,000 of 1,000 random games with 0 crashes, 0 hangs and 0 rejected choices (attempt 2; attempt 1 had 31 hidden-information refusals, below and in "Carried into Phase 1").

**0.1 is PASS, after an independent review (2026-12-14).** Attempt 1's random player saw only Showdown's choice request and had 31 refusals (`[Unavailable choice]`, "you can't do that, choose again") in 26 of 12,000 games, and 0 `[Invalid choice]`: Showdown deliberately hides some facts from the request of a side's last active Pokémon (a trap by an ability not yet revealed, such as Shadow Tag, Arena Trap or Magnet Pull, and a move blocked by the opponent's Imprison), so a player that sees only the request sometimes picks a choice it isn't allowed, and Showdown asks it to choose again. Attempt 2 changed the test player (the "harness", the throwaway code that runs the test) so it also reads the true trapped/disabled state from the battle: 0 refusals. The threshold (0) and what counts as "rejected" were not changed. The plan's Failure rule says an independent reviewer (a separate agent that did not write the code or the test) must classify such a change; at first no review had been done, so 0.1 was reported as inconclusive. **The review, done afterwards, classified the change as a harness fix (an invalid test fixed to check what the plan intends, at the same threshold), not a narrowing.** Its reasons: 0.1 checks the engine, and attempt 1's refusals measured what the test player wasn't told, not an engine fault; and a replay of both attempts with the original seeds reproduced them exactly (31 refusals, all hidden traps or hidden Imprison blocks on the last active Pokémon; then 0) and showed that every choice the change affected (203 of them) was one of those deliberate hidings, with not one case of the engine leaving out a fact it should have shown. So attempt 1 is not a real failure, and **0.1 passes on attempt 2**. C1 (decided after 0.1 ran) also treats such refusals as information, never errors, but the verdict does not rely on it: C1 reworded checks 1.1, 1.2a and 8.3, not 0.1, so attempt 1 is not re-scored. Nothing a rule depends on changes. The full review is in verification/phase-0.md, "Independent review of 0.1"; Phase 1's checks 1.1 and 1.2 test the refuse-and-choose-again path directly.

Battles per month in Smogon's stats (Champions formats with doubles data):

| format | 2026-09 | 2026-10 | 2026-11 |
|---|---|---|---|
| `gen9championsvgc2026regmc` (Bo1) | 1,631,943 | 1,649,648 | **1,063,949** |
| `gen9championsvgc2026regmcbo3` | 223,477 | 262,609 | 169,838 |
| `gen9championsvgc2026regmb` (retired) | 326,464 | - | - |
| `gen9championsmegaevolutionbattle` (removed upstream 2026-11-18) | - | 940 | 38,539 |
| `gen9championsrosterranchrumble` | - | - | 430 |
| Reg M-D (any) | no stats yet (added upstream 2026-12-02) | | |

- Reg M-C Bo1 had 6.3× the battles of its Bo3 version in 2026-11 (1,063,949 vs 169,838) and 6.6× over Sep-Nov (4,345,540 vs 655,924), so "the format with the most data" and "single games" agree.
- Reg M-D allows 23 more species (32 more entries: 407 vs 375 legal) and the 12 items M-C bans (Adrenaline Orb, Assault Vest, Choice Band, Choice Specs, Flame Orb, Heatranite, Latiasite, Latiosite, Mirror Herb, Tatsugirinite, Toxic Orb, Weakness Policy). Nothing legal in M-C is illegal in M-D.
- None of M-C's banned items or species appears in the Sep-Nov stats, and all 341 stats entries are legal in the pinned format.

**A3 sufficiency test (the one stop point for data): GO.**

| Condition | Measured | Floor | Result |
|---|---|---|---|
| 1. A single-game doubles Champions format exists in the pinned Showdown | `gen9championsvgc2026regmc`: doubles, bring 6 pick 4, no Bo3 rule, `Flat Rules, VGC Timer, Open Team Sheets`, still laddered | exists | PASS |
| 2. Battles in the latest full month (2026-11) | 1,063,949 | ≥ 200,000 | PASS (5.3×) |
| 3. Per-Pokémon detail published | every top-150 Pokémon at all 4 cutoffs has moves, items, abilities, spreads and teammates (chaos files) | published | PASS |
| 4. 100th entry's team appearances, **on the pool list built by the C13 rule** (B4) | **Toxtricity, 14,521** (2026-11, summary-table Raw column) | ≥ 2,000 | **PASS** (7.3×) |

(The earlier pass of 0.2 ranked Smogon's entries with Megas separate; its #100 had 15,933-27,878 team appearances depending on cutoff. The plan requires the test on the C13-built list, which is the one above.)

**What the plan does:** every game, team check and validator call uses `gen9championsvgc2026regmd` (checks 1.1, 4.1, 9.11); the pool and all usage data stay Reg M-C's.

## B2. Battle mechanic and open team sheets

**Decided by the user on 2026-12-13: open team sheets, with a filter in the bridge that removes the opponent's nature from the sheet** (option (b) below), so a spread (Stat Points **and** nature) stays hidden. The only mechanic is Mega Evolution, shown through the held Mega Stone.

### Mechanic (0.3)

- **Mega Evolution only, at most once per side per battle**; Terastallization, Z-Moves, Dynamax, Ultra Burst and Primal Reversion are all unavailable (the Champions mod turns Tera off; 0 of 35 Z-Crystals and 0 of 2 Primal Orbs are legal).
- In the player's request it appears only as `"canMegaEvo": true`; the player adds ` mega` to that slot's move (`move 2 mega`). Choosing `mega` for both actives in one turn is refused (`You can only mega-evolve once per battle`).
- Legal Mega Stones: 85 of 93 in Reg M-D (84 species; Absol, Charizard, Garchomp, Lucario and Raichu have two each), 81 of 93 in Reg M-C.
- Spreads are **Stat Points**: 0-32 per stat, at most 66 in total, IVs fixed at 31, natures apply, level 50. Stats: HP = base + SP + 75; others = floor((base + SP + 20) × nature).

| Trust check (0.3) | Reg M-D | Reg M-C | Result |
|---|---|---|---|
| The mechanic in the rules is the only one in the logs (1,000 games each, a bot that used any offered mechanic half the time) | 1,524 `-mega`, 0 others; only `canMegaEvo` offered (3,631 times) | 1,537 `-mega`, 0 others (3,587 offers) | PASS |
| One Mega per side per battle | max 1 per side per game | same | pass |
| Stat formula from SP + nature, at battle start / at Mega Evolution | 0 / 12,000 and 0 / 1,524 mismatches | 0 / 12,000 and 0 / 1,537 | pass |
| Games replay from seed + teams + choice strings | 100 / 100 | 100 / 100 | pass |

### Open team sheets (0.4)

**Status: inconclusive, real difference from decisions.md; settled by the user's B2 answer (2026-12-13).** Trust check FAIL on one part (nature shown). All 3 attempts used: attempt 1 ran the capture and comparison; attempts 2 and 3 diagnosed the failure from the stored data and the engine source without re-running, because the cause is fixed code. The check was not changed.

Counts (validated teams, `cmd` + `force`, regmd + regmc, p1 + p2 + spectator streams): **nature present 2,880 / 2,880; Stat Points absent 2,880 / 2,880; IVs absent 2,880 / 2,880; 0 / 2,880 mismatches in shown fields.**

Pinned Showdown `24c80eefdadc02bbcac1d3a3e69c9f89dad244f7`. Formats tested: `gen9championsvgc2026regmd` and `gen9championsvgc2026regmc`, 20 games each with known, validator-processed random teams. Sheets were turned on two ways (`>show-openteamsheets`, and `@@@!Open Team Sheets,Force Open Team Sheets`) and recorded on the p1, p2 and spectator streams: 2,880 set comparisons.

| Field | decisions.md | Showdown's Champions sheet | Matches true team |
|---|---|---|---|
| Species | shown | shown | 2,880 / 2,880 |
| Item (including Mega Stone) | shown | shown | 2,880 / 2,880 (all 168 Mega Stones shown) |
| Ability | shown | shown (the set's ability; the post-Mega ability comes from Dex data) | 2,880 / 2,880 |
| Moves | shown | shown, all 4 in order | 2,880 / 2,880 |
| Mechanic choice | shown | No tera in Champions (tera field empty 2,880 / 2,880). The Mega is implied by the held Mega Stone. | n/a |
| **Nature** | **hidden (part of the spread)** | **shown** | present 2,880 / 2,880, all correct |
| Stat Points | hidden | hidden | absent 2,880 / 2,880 |
| IVs | hidden | hidden (always 31 in Champions anyway) | absent 2,880 / 2,880 |
| Gender, level | not listed | shown (gender is already visible at team preview; level is always 50) | 2,880 / 2,880 |
| Nickname, shiny, happiness, Poké Ball | not listed | hidden | — |

| Trust check part | Measured | Result |
|---|---|---|
| Revealed fields match the true team | 0 mismatches in 2,880 | PASS |
| Stat Points absent | 2,880 / 2,880 absent | PASS |
| IVs absent | 2,880 / 2,880 absent | PASS |
| Nature absent | **present 2,880 / 2,880** | **FAIL** |

Cause: `Battle.showOpenTeamSheets()` in `node_modules/pokemon-showdown/sim/battle.ts`, line 3270, verbatim:

```ts
					nature: this.format.mod.startsWith('champions') ? set.nature : '',
```

In the same object `evs` and `ivs` are set to `null` (lines 3272-3273), so every Champions format always shows nature and never Stat Points or IVs. Not flaky, environmental or a harness bug: it held in 2 formats × 2 enabling routes × 3 streams, and the harness's parser agrees with Showdown's `Teams.unpack` on 960 / 960 sets.

The options put to the user were (a) use Showdown's sheet as-is (opponents' natures known) or (b) a bridge filter that drops nature from the opponent's `|showteam|` entry only. **The user chose (b) on 2026-12-13.** Feasibility of (b), measured on the stored games: the filter was applied to all 160 opponent sheets (960 sets); other packed fields changed 0 / 960; keys other than `nature` that differ after `Teams.unpack` 0 / 960; nature-only pairs byte-identical after filtering 160 / 160; own sheets modified 0 / 160.

**What the plan does:** the nature filter sits in the bridge (Phase 1); check 1.3 requires byte-identical data at team preview across games that differ only in the hidden spread, nature included, and check 4.15 counts the opponent's nature as hidden. Engine notes carried to Phase 1: sheets need `>show-openteamsheets` before team preview or the custom rules `@@@!Open Team Sheets,Force Open Team Sheets`; the battle must get the TeamValidator-processed teams (otherwise `Adjust Level = 50` is not applied and a leftover tera type shows); sheets also go to spectators.

## B3. Usage data: cutoff and months

**Decided by the user on 2026-12-13: rating cutoff 1500, a 3-month blend (Sep, Oct, Nov 2026) weighted by battles.** (C15 later replaced the stats-based team sampler with Showdown's generator plus archetype teams; the stats still set the pool, the spreads and the C11 spread probabilities.)

**Data (0.2).** 280 files (323 MB) for 2026-09/10/11, every checksum recorded (the 2026-11 Reg M-C usage tables: `-0.txt` `0f0ef927…0161d`, `-1500.txt` `2402de83…fa248`, `-1630.txt` `01f123df…56ef2`, `-1760.txt` `0f340949…eed84`). **The full list of all 280 sha256 checksums, with file sizes and download paths, is copied into [verification/phase-0.md](verification/phase-0.md), appendix "Stats file checksums"**, which is kept; Phase 1 re-downloads the files and checks them against that list (check 1.9). (The working copy `runs/phase-0/results/0.2-checksums.txt` was checked against that appendix, 280 of 280 identical, and then deleted at cleanup.)

| Item | 0 | 1500 | 1630 | 1760 |
|---|---|---|---|---|
| #1 (Smogon's own ranking, Megas separate), team appearances, 2026-11 | Sneasler 619,111 | Sneasler 619,111 | Sneasler 619,111 | Sneasler 619,111 |
| #50 | Maushold 53,095 | Blastoise-Mega 51,063 | Tyranitar 44,086 | Drampa 31,245 |
| #100 | Drampa-Mega 19,778 | Lycanroc-Dusk 15,933 | Rotom-Heat 27,878 | Snorlax 23,421 |
| #150 | Baxcalibur 11,481 | Hawlucha-Mega 12,935 | Weavile 19,184 | Gallade-Mega 9,308 |
| Weighted teams of #1 / #50 / #150 (effective sample) | 693,541 / 60,411 / 13,031 | 393,111 / 28,516 / 4,586 | 66,269 / 3,313 / 344 | 2,795 / 110 / 9 |
| Weighted teams of that #100 (effective sample) | 22,160 | 8,475 | 736 | 24 |
| Total weighted teams | 2,284,302 | 1,138,036 | 159,830 | 5,641 |
| Top-100 overlap / Spearman vs cutoff 0 | — | 96 / 0.983 | 90 / 0.942 | 90 / 0.914 |
| Most-used item agrees with cutoff 0 (of 100) | — | 91 | 83 | 79 |
| 3-month blend vs 2026-11 alone, top-100 overlap | 92 | 94 | 96 | 94 |

- Month-to-month Spearman rank correlation of the top 100 (Reg M-C): 0.910-0.977 (Oct→Nov: 0.977 / 0.959 / 0.949 / 0.931 at 0/1500/1630/1760); no flag.
- Spreads: a top-150 Pokémon has a median of 665 distinct spreads (85-9,109); the most common spread holds a median of 21.5% of its teams; 6 spreads cover 50%, 63.5 cover 80%. 96.6% of weighted spreads use all 66 Stat Points. The moveset text files truncate at "Other", so spreads must come from the chaos files.
- Teammates: 302-340 listed per top-150 Pokémon (median 86.5 at ≥ 1%).
- The chaos files' raw counts run about 12% above the summary table's (for example Sneasler 693,541 vs 619,111); A3 uses the lower summary figure, and the chaos files should be used for ratios only.

| Trust check (0.2) | Measured | Result |
|---|---|---|
| Usage % sums to 600% ± 1 point | summary tables 599.99942-600.00012; chaos 599.6376-600.0000; 88 / 88 files | PASS |
| Summary vs detailed file, every top-100 usage figure within 0.1 points | max difference 7.1e-15 points, 44 / 44 file pairs | PASS (weak evidence: one pipeline) |
| Month-to-month rank correlation reported (expect ≥ 0.8) | M-C 0.910-0.977; M-C Bo3 0.898-0.968 | no flag |
| File checksums recorded | 280 / 280 | PASS |

**What the plan does:** Phase 1 re-downloads the pinned 2026-09/10/11 files, checks them against the 280 checksums in the appendix of verification/phase-0.md and rebuilds the pool (check 1.9).

## B4. The pool: which 100 Pokémon

**Decided by the user on 2026-12-13 (B4: top 100 species, a Mega counts as its base species) and 2026-12-14 (C13: forms that battle differently are separate entries; only Megas and cosmetic or gender forms fold into the base; keep every move, item and ability the stats list).**

**How the list was built** (`tools/phase0/c13_species.js` reads Showdown's own form data; `tools/phase0/c13_pool.py` folds and ranks):
- a Mega's usage is added to the forme it Mega-evolves from (Charizard-Mega-X and -Y → Charizard; Floette-Mega → Floette-Eternal);
- a forme with the **same base stats and types** as its base is a cosmetic or gender forme and folds into the base (Meowstic-F, so Meowstic-F-Mega → Meowstic; Smogon already merges purely cosmetic formes such as Vivillon patterns and Alcremie flavours);
- every other forme is its own entry: all 29 non-Mega formes in the stats differ from their base in stats or types (Rotom-Wash, Arcanine-Hisui, Lycanroc-Dusk, Indeedee-F, Basculegion-F, Tauros-Paldea-Aqua …);
- ranked by usage % at cutoff 1500, Sep/Oct/Nov 2026 blended by battles (1,631,943 / 1,649,648 / 1,063,949); team appearances = the 2026-11 summary-table Raw column summed over an entry's members (Species Clause keeps members of one entry off the same team).

**Reading flagged for the user:** Indeedee-F and Basculegion-F are gender formes, but they have different base stats from the male forme, so they are separate entries here, following C13's own wording ("forms with different stats or types are separate pool entries"). If the user reads "gender forms fold" as covering them, the two would fold into Indeedee and Basculegion and **Snorlax (#101) and Inteleon (#102) would enter the pool**; the A3 result is unchanged either way.

Result: 259 entries ranked; the top 100 cover **95.12%** of team slots; **0 Mega entries**; 45 entries have folded members. **A3 floor: #100 = Toxtricity, 14,521 team appearances (≥ 2,000): PASS.** The smallest count in the pool is Sirfetch’d (#94) at 13,784.

### The frozen pool list (Reg M-C stats, cutoff 1500, Sep-Nov 2026 blend)

| rank | entry | blend usage % | team appearances 2026-11 | folded in |
|---|---|---|---|---|
| 1 | Rillaboom | 38.106 | 603,246 | - |
| 2 | Sneasler | 34.593 | 619,111 | - |
| 3 | Incineroar | 29.226 | 552,320 | - |
| 4 | Garchomp | 22.490 | 438,395 | Garchomp-Mega-Z, Garchomp-Mega |
| 5 | Kingambit | 21.610 | 397,254 | - |
| 6 | Indeedee-F | 19.281 | 367,624 | - |
| 7 | Raichu | 17.703 | 350,598 | Raichu-Mega-Y, Raichu-Mega-X |
| 8 | Salamence | 17.462 | 220,134 | Salamence-Mega |
| 9 | Farigiraf | 16.456 | 292,060 | - |
| 10 | Basculegion | 15.894 | 273,900 | - |
| 11 | Archaludon | 15.583 | 270,252 | - |
| 12 | Gholdengo | 15.036 | 229,974 | - |
| 13 | Pelipper | 14.419 | 275,187 | - |
| 14 | Charizard | 14.363 | 295,880 | Charizard-Mega-Y, Charizard-Mega-X |
| 15 | Golisopod | 13.954 | 181,339 | Golisopod-Mega |
| 16 | Whimsicott | 11.252 | 294,758 | - |
| 17 | Milotic | 10.922 | 209,024 | - |
| 18 | Volcarona | 9.439 | 150,404 | - |
| 19 | Floette-Eternal | 9.433 | 170,612 | Floette-Mega |
| 20 | Tyranitar | 9.217 | 191,662 | Tyranitar-Mega |
| 21 | Sinistcha | 9.145 | 256,102 | - |
| 22 | Staraptor | 8.713 | 200,376 | Staraptor-Mega |
| 23 | Sylveon | 8.251 | 143,265 | - |
| 24 | Arcanine-Hisui | 7.713 | 92,779 | - |
| 25 | Gardevoir | 7.609 | 115,772 | Gardevoir-Mega |
| 26 | Indeedee | 6.665 | 88,643 | - |
| 27 | Excadrill | 6.518 | 130,134 | Excadrill-Mega |
| 28 | Politoed | 6.308 | 96,432 | - |
| 29 | Gengar | 5.760 | 133,771 | Gengar-Mega |
| 30 | Torkoal | 5.591 | 121,241 | - |
| 31 | Grimmsnarl | 5.569 | 103,010 | - |
| 32 | Armarouge | 5.555 | 92,422 | - |
| 33 | Metagross | 5.285 | 88,155 | Metagross-Mega |
| 34 | Primarina | 5.189 | 124,864 | - |
| 35 | Froslass | 5.128 | 109,676 | Froslass-Mega |
| 36 | Venusaur | 4.880 | 103,805 | Venusaur-Mega |
| 37 | Glimmora | 4.664 | 98,977 | Glimmora-Mega |
| 38 | Dragonite | 4.392 | 90,789 | Dragonite-Mega |
| 39 | Kommo-o | 4.090 | 67,171 | - |
| 40 | Swampert | 4.080 | 87,567 | Swampert-Mega |
| 41 | Delphox | 3.991 | 85,046 | Delphox-Mega |
| 42 | Annihilape | 3.696 | 74,649 | - |
| 43 | Lucario | 3.594 | 67,697 | Lucario-Mega-Z, Lucario-Mega |
| 44 | Ninetales-Alola | 3.189 | 61,275 | - |
| 45 | Baxcalibur | 3.124 | 57,305 | Baxcalibur-Mega |
| 46 | Camerupt | 3.063 | 81,327 | Camerupt-Mega |
| 47 | Corviknight | 2.811 | 49,935 | - |
| 48 | Basculegion-F | 2.786 | 59,180 | - |
| 49 | Aerodactyl | 2.709 | 63,238 | Aerodactyl-Mega |
| 50 | Blastoise | 2.598 | 57,341 | Blastoise-Mega |
| 51 | Hatterene | 2.539 | 64,522 | - |
| 52 | Blaziken | 2.375 | 62,103 | Blaziken-Mega |
| 53 | Dragapult | 2.326 | 44,471 | - |
| 54 | Pawmot | 2.323 | 30,638 | - |
| 55 | Sableye | 2.306 | 75,100 | Sableye-Mega |
| 56 | Maushold | 2.243 | 53,095 | - |
| 57 | Talonflame | 2.182 | 54,652 | - |
| 58 | Absol | 2.163 | 53,356 | Absol-Mega-Z, Absol-Mega |
| 59 | Ceruledge | 1.938 | 34,725 | - |
| 60 | Hydreigon | 1.863 | 46,717 | - |
| 61 | Espathra | 1.687 | 36,284 | - |
| 62 | Mawile | 1.679 | 39,667 | Mawile-Mega |
| 63 | Vivillon | 1.473 | 35,866 | - |
| 64 | Rotom-Wash | 1.452 | 47,485 | - |
| 65 | Gallade | 1.338 | 32,226 | Gallade-Mega |
| 66 | Toxapex | 1.325 | 45,776 | - |
| 67 | Drampa | 1.292 | 51,023 | Drampa-Mega |
| 68 | Meganium | 1.250 | 34,877 | Meganium-Mega |
| 69 | Scovillain | 1.245 | 34,579 | Scovillain-Mega |
| 70 | Alakazam | 1.215 | 38,673 | Alakazam-Mega |
| 71 | Meowstic | 1.160 | 26,690 | Meowstic-F-Mega, Meowstic-M-Mega |
| 72 | Typhlosion-Hisui | 1.116 | 25,076 | - |
| 73 | Clefable | 1.092 | 38,980 | Clefable-Mega |
| 74 | Tsareena | 1.084 | 28,807 | - |
| 75 | Grapploct | 1.056 | 28,635 | - |
| 76 | Rotom-Heat | 1.039 | 27,878 | - |
| 77 | Pyroar | 0.989 | 24,489 | Pyroar-Mega |
| 78 | Mamoswine | 0.968 | 25,734 | - |
| 79 | Aegislash | 0.890 | 27,769 | - |
| 80 | Zoroark-Hisui | 0.889 | 33,478 | - |
| 81 | Scrafty | 0.889 | 32,889 | Scrafty-Mega |
| 82 | Sceptile | 0.882 | 28,216 | Sceptile-Mega |
| 83 | Lopunny | 0.872 | 19,655 | Lopunny-Mega |
| 84 | Altaria | 0.845 | 23,674 | Altaria-Mega |
| 85 | Kleavor | 0.837 | 20,927 | - |
| 86 | Araquanid | 0.800 | 28,944 | - |
| 87 | Chandelure | 0.799 | 26,582 | Chandelure-Mega |
| 88 | Kangaskhan | 0.779 | 22,556 | Kangaskhan-Mega |
| 89 | Scizor | 0.774 | 25,377 | Scizor-Mega |
| 90 | Gyarados | 0.741 | 23,200 | Gyarados-Mega |
| 91 | Meowscarada | 0.733 | 24,867 | - |
| 92 | Empoleon | 0.729 | 20,401 | - |
| 93 | Hippowdon | 0.728 | 28,008 | - |
| 94 | Sirfetch’d | 0.728 | 13,784 | - |
| 95 | Pincurchin | 0.715 | 19,346 | - |
| 96 | Starmie | 0.674 | 21,257 | Starmie-Mega |
| 97 | Gliscor | 0.663 | 23,527 | - |
| 98 | Malamar | 0.648 | 27,053 | Malamar-Mega |
| 99 | Weavile | 0.639 | 19,184 | - |
| 100 | Toxtricity | 0.623 | 14,521 | - |

Next in line (not in the pool): 101 Snorlax 0.617% (23,421), 102 Inteleon 0.605% (16,611), 103 Lycanroc-Dusk 0.604% (15,933), 104 Greninja 0.574% (22,290), 105 Samurott-Hisui 0.560% (15,534), 106 Hawlucha 0.542%, 107 Palafin 0.536%, 108 Skarmory 0.531%, 109 Mimikyu 0.525%, 110 Tinkaton 0.521%.

Other B4 numbers (0.2, Smogon's own ranking at cutoff 0, 2026-11): cumulative usage of the top 60 / 80 / 100 / 120 entries is 77.8% / 83.3% / 87.2% / 90.0% (84.1 / 88.8 / 91.8 / 93.9% at 1500); there is no natural gap near rank 100 (largest step between ranks 70 and 131 is ×1.052).

**How many moves, items and abilities the pool brings (the size of the fact test suite, as B4's question asked).** Two counts, for two different lists:
- **Smogon's own top 100** (Megas separate, cutoff 0, 2026-11 only; measured in 0.2): 450 moves (348 used by ≥ 1% of some Pokémon's teams), 140 items (102) and 125 abilities (112). This is *not* the frozen pool.
- **The frozen C13 pool** (the 100 entries below, cutoff 1500, all three months): counted while assembling this report from the stored cutoff-1500 chaos files of 2026-09, 2026-10 and 2026-11 (no measurement re-run), over all 151 members of the 100 entries (148 appear in the files; Mawile, Meganium and Pyroar appear only as their Megas). Listed with any weight at all (what C13's "keep every move, item and ability the stats list" keeps): **456 moves, 158 items (not counting "no item") and 150 abilities.** Held by ≥ 1% of a member's weighted teams in at least one month: 389 moves, 122 items, 136 abilities. Phase 1 rebuilds the full lists (check 1.9) and Phase 3's coverage check (3.1) uses them.

**What the plan does:** this list, in this order, is frozen. Phase 1 check 1.9 rebuilds it with two independent scripts and must reproduce it entry for entry. Phase 2's thin slice uses the top 20; Phase 5's reduced pool is the top 25; the final run uses all 100 from the first game (C19).

## B5. Workers, transport and PPO passes

**Rule decided by the user on 2026-12-14:** use the worker count and transport that 0.10 measures as fastest sustained under combined load, with 2 PPO passes per batch. **0.10 could not pass its own steadiness check, so the user decided how to apply it (2026-12-14, decisions.md row "B5 applied (0.10 inconclusive)"): 8 workers (all cores, matching B8) + TCP, 2 PPO passes per batch; E₀ = 651.6 decisions/s, L₀ = 651.9, F = 1.5 × L₀ ≈ 978** (frozen as exactly 978; the rounding rule is under "Rule result (0.13)" below). Why: 8 + TCP led every attempt, TCP ranked faster in 0.7, and the real workers will add CPU work (the Rust damage facts), so the spare cores will be used. The frozen speed baseline is the **after-slowdown** figure, taken from 8 + TCP's latest valid run (c8-tcp-a2, its last 5-minute window, entirely after the GPU slowed down). The pre-slowdown figure (~825) is for information only. This is not a stop.

### 0.5 Raw simulator speed (inconclusive; information only)

1, 2, 4, 6 and 8 workers × two ways of driving Showdown (its stream interface, or direct calls on the battle object) × two matchups, each cell a 10 s warm-up then 3 × 60 s windows, re-run after a 5-minute cool-down until it passed or used 3 attempts (49 attempts in all). Trust check: spread across the 3 windows ≤ 5%. **9 of 20 cells pass; the other 11 (every 4- and 6-worker cell, stream random 8, stream max-damage 8 and direct random 8) fail all 3 attempts.** At 4 or more busy cores the Mac does 12-14% less work per second within 3 minutes (most likely throttling; the clock speed could not be read without admin rights), while attempts repeat within 0.09-1.42%. Format: Reg M-C.

| matchup | mode | 1 | 2 | 4 | 6 | 8 workers |
|---|---|---|---|---|---|---|
| random | stream | 1,691 (2.3%, pass) | 3,288 (4.4%, pass) | 5,232 (16.4%) | 5,989 (15.3%) | 6,411 (15.5%) |
| random | direct | 1,817 (1.5%, pass) | 3,528 (0.7%, pass) | 5,437 (16.2%) | 6,303 (15.6%) | **6,815** (14.9%; first window 7,398) |
| max-damage | stream | 1,784 (1.3%, pass) | 3,554 (0.7%, pass) | 5,505 (15.8%) | 6,294 (15.4%) | 6,709 (13.7%) |
| max-damage | direct | 1,905 (1.3%, pass) | 3,725 (1.2%, pass) | 5,777 (16.2%) | 6,678 (15.2%) | 5,882 (2.8%, pass; started warm) |

Decisions/s, mean of 3 × 60 s (spread in brackets; no "pass" = failed). Direct beat stream in 9 of 9 same-session pairs (+3.8% to +6.8%); more workers were faster up to 8. Other 0.5 figures (information only): 25.7 decisions and 10.0 turns per random game, 16.3 and 5.6 for max-damage vs random; 6.1% / 6.9% of decisions forced (one option); 0 draws; 221-288 MB per worker. 0.6 and 0.10 took their configurations from this ranking (direct, 8 workers; 8 and 6 workers).

### 0.7 Transport cost (PASS)

8 workers × 32 games in flight, one Python process with a do-nothing policy, a 16,544-byte observation frame each way per decision, 1,000,000 messages per transport, Reg M-D.

| transport | end-to-end decisions/s | vs no bridge (6,467, same session) | vs 0.5 (6,815: direct, 8 workers, 3 × 60 s mean; inconclusive, Reg M-C) | transport alone, round trips/s | lost / corrupted |
|---|---|---|---|---|---|
| **TCP loopback** | **5,912** | **-8.6%** | -13.2% | 290,874 / 297,151 | 0 / 0 |
| stdin/stdout pipes | 5,709 | -11.7% | -16.2% | 212,202 / 217,667 | 0 / 0 |
| Unix-domain socket | 5,577 | -13.8% | -18.2% | 112,279 / 107,337 | 0 / 0 |
| no bridge (first / last) | 6,477 / 6,457 | +0.2% / -0.2% | -5.0% / -5.2% | — | — |

The plan asks for decisions/s versus 0.5 "to give overhead"; that column is above. Because 0.5 is inconclusive (its 8-worker figure is a 3-minute burst measured under Reg M-C in another session), the overhead figure the workflow relies on is the same-session comparison with no bridge (-8.6% for TCP); the gap between the two no-bridge runs and 0.5 (-5.0% / -5.2%) is session and heat difference, not bridge cost.

Ranking TCP > pipes > Unix socket held end to end and in both transport-alone runs. The transport itself carries 18-50× the simulator's rate; its cost is CPU taken from the workers (Node CPU per decision 1.217 ms without the bridge, 1.317 ms with TCP). Trust check (1,000,000 messages, 0 lost, 0 corrupted, every transport, plus negative controls that catch a flipped byte, a skipped sequence number and a dropped reply): **PASS.**

### 0.10 Combined load (inconclusive; B5 applied by the user's decision)

Simulator workers, batched inference and training of a synthetic ~5M model (PyTorch on the GPU, fp16, `torch.compile`, 2 PPO passes, rollout 8,192, minibatch 512) all at once for 15 minutes, at the B8 operating point, Reg M-D. Four candidates: 8 and 6 workers (0.5's two fastest) × TCP and pipes (0.7's two fastest). (a) = decisions made per second; (b) = training positions processed per second (both passes counted); **end-to-end = min(a, b ÷ 2) over the last 5-minute window** (minutes 10-15). Trust check per run: memory < 12 GB, swap growth ≤ 1 GB, the three 5-minute windows agree within 10% on both figures.

| run | valid | (a) decisions/s | (b) positions/s | (b) ÷ 2 | **end-to-end** | windows 0-5 / 5-10 / 10-15 (end-to-end) | spread (a) / (b) | memory max | trust check |
|---|---|---|---|---|---|---|---|---|---|
| c8-tcp (first schedule) | no (a background process > 1 core) | 784.7 | 1,568.4 | 784.2 | 784.2 | 826.2 / 820.0 / 784.2 | 5.1% / 5.3% | 5.02 GB | pass |
| c8-pipe (first schedule) | no (battery) | 777.6 | 1,571.8 | 785.9 | 777.6 | 792.5 / 809.8 / 777.6 | 5.4% / 3.0% | 5.05 GB | pass |
| c6-tcp (first schedule) | no (battery) | 620.2 | 1,251.0 | 625.5 | 620.2 | 753.5 / 662.2 / 620.2 | 19.5% / 18.8% | 4.74 GB | FAIL |
| c6-pipe (first schedule) | no (battery) | 701.6 | 1,401.2 | 700.6 | 700.6 | 820.4 / 797.8 / 700.6 | 15.4% / 15.6% | 4.72 GB | FAIL |
| c8-tcp-r2 | yes | 740.8 | 1,488.2 | 744.1 | **740.8** | 829.4 / 821.8 / 740.8 | 11.4% / 10.7% | 5.02 GB | FAIL |
| c8-pipe-r2 | yes | 672.2 | 1,339.7 | 669.9 | 669.9 | 827.5 / 779.1 / 669.9 | 20.5% / 20.9% | 5.10 GB | FAIL |
| c6-tcp-r2 | yes | 650.1 | 1,302.2 | 651.1 | 650.1 | 820.1 / 763.3 / 650.1 | 22.9% / 22.7% | 4.78 GB | FAIL |
| c6-pipe-r2 | yes | 645.4 | 1,286.8 | 643.4 | 643.4 | 832.9 / 750.9 / 643.4 | 26.1% / 25.4% | 4.78 GB | FAIL |
| **c8-tcp-a2** | **yes** | **651.6** | **1,303.9** | **651.9** | **651.6** | 829.4 / 773.0 / 651.6 | 24.3% / 23.6% | 5.04 GB | FAIL |

Swap growth was 0.00 GB in every run. Valid = mains power at every sample, the same 20-minute cooled start with a GPU probe ≤ 277 ms, and no other process above one core.

**What happened.** The first schedule's 6-worker failures were classified flaky/environmental by the independent reviewer (no attempt used; three runs were on battery). Re-run 1 (`-r2`) was valid in all four and failed the window check in all four: **attempt 1 of 3**. Attempt 2's first run (c8-tcp-a2, 15:15-15:31) failed the same way; the next run could not start because the GPU probe stayed above its 277 ms start gate (five probes at 15:52-16:01: 279.9, 282.3, 299.2, 296.5 and 278.4 ms, so 278.4-299.2 ms). **The rest of attempt 2 and all of attempt 3 were stopped by the user's decision.**

**Why it is inconclusive (diagnosis; no check changed).** The learner's GPU training step is flat at about 277-282 ms, then steps up to 340-420 ms; in the valid runs the first minute above ~300 ms is minute 12, 9, 8, 8 and 9 (c8-tcp-a2: 340.8 ms at minute 9, 412.5 ms at minute 15). Throughput follows it down. The learner never waited for data (0%), the workers were blocked by back-pressure 59-63% of the time, and Node used only 1.3-1.5 of 8 cores. So the GPU (learner) sets the pace in every setup, the four setups were within 1.6% of each other in minutes 0-5 (820-833), and the last-window ranking follows when each run's GPU slowed, not the setup. The GPU slowdown is **most likely heat throttling**: that is inferred from the rising GPU step time on a fanless machine, not measured directly. In the five valid runs macOS reported thermalState 1 ("fair") from minute 3.7-6.7 (3.7 in four runs, 6.7 in c8-tcp-r2; 2.6-7.8 across all nine runs, first schedule included) and never 2; `pmset -g therm` recorded no warning.

**Rule result (0.13).** No valid run passes the trust check, so the rule could not be applied as written. Among the valid runs of re-run 1 (the one complete set under identical conditions), 8 + TCP has the largest end-to-end rate (740.8), which agrees with the user's choice. Applied: **8 workers, TCP, 2 PPO passes; E₀ = 651.6 (c8-tcp-a2's (a), unrounded 651.64), L₀ = 1,303.9 ÷ 2 = 651.9 (unrounded 1,303.893 ÷ 2 = 651.947), F = 978.** F is 1.5 × L₀ = 1.5 × 651.947 = 977.92, **rounded up to the next whole decision per second**, so the frozen floor is never below 1.5 × L₀. F = 978 is the one frozen value; checks 3.7 and 4.16 pass only at ≥ 978.

**What the plan does:** from Phase 1 on, every run uses 8 workers, TCP and 2 PPO passes (none of them tunable). Checks 3.7 and 4.16 require simulator + facts + encoder to produce at least **F = 978 decisions/s** [C18]. K (the gate interval) is fixed at the end of Phase 5 from the real system's hot speed [C20].

## B6. Framework and model size

**Decided by the user on 2026-12-13: PyTorch on the Mac's GPU (MPS), ~5M parameters** (transformer d_model 320, 4 layers, 5 heads; 5,061,249 parameters in the benchmark model), fp16 mixed precision + `torch.compile` for training, inference batches of ~256-512, PPO minibatch 512-1024. Phase 0 measured nothing for B6 (0.9; `bench/` was not run or changed). From the framework benchmark (its settings and figures are kept in [architecture.md](architecture.md#model-and-framework-settings-b6), "Model and framework settings"): at 5M, training ~1.9k samples/s (PyTorch) vs ~2.0k (MLX) at batch 2048; inference 7.1-8.2k positions/s at batch 256-1024; the learner was expected to be the bottleneck. 0.10 confirms that (B5 above).

## B7. How facts are computed

**Original rule (2026-12-14):** use the fact code path with 0 unexplained mismatches against Showdown's battle log (0.8); if both, the faster; if neither, stop and ask. Applied to 0.8 it picked Smogon's calculator (B), but both existing paths are far too slow for the facts C10/C11 ask for. **The user then decided B7 amended (2026-12-14): facts come from our own damage calculator written in Rust, ported from Showdown's own damage code, verified exactly against Showdown; Showdown's own damage function on a copied battle is the reference; Smogon's calculator is only a guide.**

**0.8 measurements (Reg M-D, 500 games, 5,170 turns, 11,277 attacks, every attack compared, no sampling).** Actual damage = HP before − HP after from Showdown's own exact-HP log of the same game.

| | A: Showdown's damage function on a copied battle | B: Smogon's calculator (`@smogon/calc` 0.12.0) |
|---|---|---|
| Supports the format | yes, natively | yes ("gen 0" Champions), with gaps the adapter must cover (5 cosmetic forms and base Aegislash missing; no input for type changes, turn order, Transform stats …) |
| Predicted set contains the actual damage | 11,266 (99.90%) | 10,982 (97.38%) |
| Mismatches | 11 | 295 |
| Explained (cause identified, written beside it, verified by recomputing) | 11 | 295 |
| **Unexplained** | **0** | **0** |
| Live battle state / random-number state unchanged after the calls | 11,628 / 11,628 actions, both | same actions |
| Time per calculation (16 rolls, one crit state, one core) | **1,419.8 µs** (+389.3 µs battle copy per decision; lean lower bound 1,057.8 µs) | **35.6 µs** fresh objects; 11.0 µs cached |
| Calculations per turn decision under C10/C11 (112 pairs × 24-44) | 2,688-4,928 | 2,688-4,928 |
| CPU per turn decision for facts | 3.8-7.0 s | 96-176 ms fresh; 30-54 ms cached |
| Facts-only decisions/s on 8 workers | **0.7-1.3** | **29-53** fresh; 93-171 cached |

- **A's 11 mismatches** (prediction-point, a harness choice): later hits of multi-hit moves (Bullet Seed 6, Rock Blast 2, Beat Up 2, Dual Wingbeat 1) after Weak Armor or Stamina changed a Defense stage between hits; re-running A with the logged stage changes reproduced every actual value.
- **B's 295 mismatches** are real wrong answers with known causes: 104 moves the calculator returns 0 for (Endeavor, Super Fang, Counter, Mirror Coat, Metal Burst, Comeuppance, Beat Up, OHKO moves), 46 Aegislash Stance Change, 33 Focus Sash / Sturdy / Endure / Disguise, 33 Transform / Power Split stats, 29 power from battle history, 18 Protean / Libero, 14 Analytic, 8 Meteor Beam / Electro Shot, 7 Payback, 3 others.
- Found in the pilot: reading the battle through Showdown getters (`getTypes` under Roost) can change it; any code that reads the live battle must not run Showdown events.

**0.14 recorded: fact code path = our own Rust calculator [B7 amended]; reference = Showdown's own damage function on a copied battle; Smogon's calculator = guide only (and the Phase 1 max-damage bot). The reference is clean: 0 unexplained mismatches (11 of 11 explained).**

**What the plan does:** Phase 3 ports Showdown's damage code to Rust and verifies all 16 damage values exactly against candidate A (scenario suite, ≥ 5,000,000 random differential situations with 0 mismatches, ≥ 20,000 real attacks, speed and probabilities); facts must reach F = 978 decisions/s uncached (or with a cache proven identical).

## B8. Operating point

**Rule decided by the user on 2026-12-14:** run at whichever operating point (full load, or performance cores only) keeps the higher throughput over the last minutes of its 30-minute run (0.6, mean of minutes 26-30).

**0.6 measurements (Reg M-D; direct mode, random-vs-random; 10 minutes idle, 30 minutes full load, 10 minutes cool-down, 30 minutes performance cores only; AC power every minute; no other heavy process).**

| | full load (all cores) | performance cores only |
|---|---|---|
| Workers | 8 | 4 |
| Mean decisions/s, minutes 1-2 | 7,175 | 5,606 |
| **Mean decisions/s, minutes 26-30** | **5,828** | **4,603** |
| Ratio minutes 26-30 / minutes 1-2 | 0.812 | 0.821 |
| Mean over all 30 minutes | 6,114 | 4,782 |
| Minute 1 / minute 30 | 7,520 / 5,619 | 5,977 / 4,517 |
| Games/s, minutes 26-30 | 227.3 | 179.1 |
| Decisions per CPU-second, minutes 1-2 / 26-30 | 917 / 744 | 1,302 / 1,103 |
| Efficiency-core cluster busy (mean) | 99.3% | 8.1% |
| thermalState | 0 to minute 15, then 1 | 0 to minute 5, then 1 |
| Games finished / decisions per game | 428,632 / 25.67 | 335,200 / 25.68 |

**Rule result (0.12): full load, all cores, 8 workers.** 5,828 > 4,603 (+26.6%); recomputed from the per-minute log by `verify phase-0` (5,828.3 vs 4,602.9). How to reproduce it: 8 worker processes, one per core, started as plain `node` subprocesses at default priority with no `taskpolicy`, no nice and no core pinning; both clusters measured 99-100% busy. (The reduced point ran 4 workers at default priority; macOS has no core-pinning API, so the performance cores were "kept" by running no more busy processes than there are performance cores.)

**S₀ = 5,828 decisions/s** (raw simulator, direct mode, 8 workers, Reg M-D, mean of minutes 26-30). Throughput had not fully settled at minute 30: minutes 29-30 were 3.9% below minutes 26-28, so S₀ may be optimistic for multi-hour runs.

**What the plan does:** every run from Phase 1 on uses all 8 cores (standing rule "Operating point, workers, transport"); thresholds written as "× S₀" use 5,828 (for example Phase 1 check 1.7, ≥ 0.70 × S₀ = 4,080).

## 0.11 Projections (~5M model, 8 workers + TCP, 2 PPO passes)

Inputs: **E₀ = 651.6 decisions/s** (the after-slowdown baseline the user chose), **L₀ = 651.9**, **S₀ = 5,828** (from 0.6; 0.5 is inconclusive), **25.67 decisions per game** (frozen, 0.6), and 0.10's PPO update: one update consumes a rollout of **8,192 new decisions** (2 passes × 16 minibatches of 512).

| Projection | Arithmetic | Result |
|---|---|---|
| Games per second | 651.6 ÷ 25.67 | 25.4 games/s (0.10 measured 25.6 games/s in c8-tcp-a2's last window) |
| **Games per day** | 651.6 × 86,400 = 56.3 million decisions/day; ÷ 25.67 | **≈ 2.19 million games/day** (before gate-check pauses) |
| Seconds per PPO update | 8,192 ÷ 651.9 | 12.57 s |
| **Updates ≈ 2 hours of training (A8; information only)** | 7,200 s × 651.9 ÷ 8,192 | **≈ 573 updates** (check: c8-tcp-a2's last window, 1,303.9 ÷ (2 × 8,192) × 7,200 = 573.0) |
| Decisions in one 1,000-game gate check (500 team-swapped pairs) | 1,000 × 25.67 | 25,670 decisions |
| **Minutes per 1,000-game gate check** | 25,670 ÷ 651.6 = 39.4 s | **≈ 0.66 minutes** at E₀ |
| A full gate (1,000 vs the best, then up to 10 older versions, A7) | 11 × 39.4 s = 433 s (using the unrounded 39.4 s, not 0.66 min) | ≈ 7.2 minutes, about 6% of a 2-hour interval |
| **Which side is the bottleneck** | S₀ ÷ E₀ = 5,828 ÷ 651.6 | **The learner (GPU)**: the raw simulator is 8.9× faster; in 0.10 the learner never waited for data (0%), workers were blocked 63% of the time, and Node used 1.42 of 8 cores |

Notes on these numbers:
- The gate-check figure assumes games run at least at E₀. Training pauses during a check (A7), so the GPU only does inference (7.1-8.2k positions/s in the framework benchmark) and the simulator side, which must reach F = 978 with facts (C18), sets the pace; at exactly F a 1,000-game check takes 25,670 ÷ 978 ≈ 26 s. Either way a gate check is short next to the 2-hour interval.
- Decisions per game come from random play. Trained players will play different-length games (0.5's max-damage-vs-random games had 16.3 decisions), so games per day and gate minutes scale with the real game length.
- The 8,192-decision rollout is 0.10's synthetic setting; if Phase 5 uses another rollout size, "updates per 2 hours" scales with it. **The real K is fixed at the end of Phase 5 from the real system's hot speed [A8, C20].**
- **Speed was still drifting down at minute 15** (c8-tcp-a2's GPU step: 394 ms at minute 14, 412.5 ms at minute 15; in its last window, measured minutes 11-15, figure (a) per minute was 681, 668, 747, 551, 624 and (b) ÷ 2 was 682.5, 665.5, 661.5, 635.5, 614.5, so the per-minute end-to-end rate min(a, b ÷ 2) was 681, 665.5, 661.5, 551, 614.5: 551-681). The framework benchmark (architecture.md, "Model and framework settings") recorded about 40% loss over 2 hours on this Mac (on battery). Later long runs (Phase 5's speed run, Phase 9's soak, the final run) should watch for further decline below E₀.
- Facts were not part of 0.10. The Rust calculator adds CPU work to the workers; while simulator + facts stay above L₀, the learner stays the bottleneck and these projections hold.

## Numbers frozen for later phases

Fixed from the moment Phase 0 finished (2026-12-14). "Measured under" says which rules the number was measured with: Reg M-C for numbers measured before C15 (kept, not repeated), Reg M-D for anything measured after.

| Item | Frozen value | Source | Measured under |
|---|---|---|---|
| Pinned Showdown commit **[A4]** | `24c80eefdadc02bbcac1d3a3e69c9f89dad244f7` (package 0.11.11, git-hosted; committed upstream 2026-12-10T20:33:58Z) | setup | — |
| Usage stats **[A4, B3]** | Reg M-C (`gen9championsvgc2026regmc`) stats, **months 2026-09, 2026-10, 2026-11, blended by battles (1,631,943 / 1,649,648 / 1,063,949); rating cutoff 1500**; sha256 of all 280 downloaded files copied into verification/phase-0.md, appendix "Stats file checksums" (for example 2026-11 `gen9championsvgc2026regmc-1500.txt`: `2402de83cc285dbe403b7126827bae84288757d776e43a876de99239914fa248`) | 0.2 | Reg M-C (stats) |
| Format every game uses **[B1, C15]** | `gen9championsvgc2026regmd` (Bo1, doubles, bring 6 pick 4, level 50, open team sheets, opponent's nature filtered out) | decisions | — |
| Pool list **[B4, C13]** | The 100 entries in B4 above, in that order (Rillaboom … Toxtricity); **100th entry Toxtricity, 14,521 team appearances (2026-11)**; A3 PASS | 0.2 rebuild | Reg M-C (stats) |
| Operating point **[B8]** | **Full load: all 8 cores**, 8 workers at default priority, no pinning | 0.6 / 0.12 | Reg M-D |
| Workers **[B5]** | **8** | 0.10 (**inconclusive**) / 0.13 (user decision of 2026-12-14) | Reg M-D |
| Transport **[B5]** | **TCP loopback** | 0.10 (**inconclusive**) / 0.13 (user decision of 2026-12-14); 0.7 ranking | Reg M-D |
| PPO passes per batch **[B5]** | **2** | B5 | — |
| Fact code path **[B7 amended]** | Our own Rust calculator ported from Showdown's damage code; **reference = Showdown's own damage function on a copied battle** (0.8: 11,277 attacks, 11 mismatches, 0 unexplained, 1,419.8 µs per calculation, ~0.7-1.3 facts-only decisions/s); Smogon's calculator = guide only (0.8: 295 mismatches, 0 unexplained, 2.6% wrong, 35.6 µs, ~29-53 decisions/s) | 0.8 / 0.14 | Reg M-D |
| **S₀**, sustained raw simulator speed | **5,828 decisions/s** (8 workers, direct mode, random-vs-random, minutes 26-30) | 0.6 | Reg M-D |
| **E₀**, sustained combined-load decisions/s (chosen configuration) | **651.6 decisions/s** (c8-tcp-a2, last 5-minute window, after the GPU slowdown; pre-slowdown ~825 for information only) | 0.10 (**inconclusive**: no run passed the window check) / user decision of 2026-12-14 | Reg M-D |
| **L₀**, the learner's use of new decisions (2 PPO passes) | **651.9 decisions/s** (1,303.9 positions/s ÷ 2) | 0.10 (**inconclusive**) / user decision of 2026-12-14 | Reg M-D |
| **F**, speed floor for checks 3.7 and 4.16 **[C18]** | *(Lowered by the user on 2026-12-16 to **800**, measured starting cool; see decisions.md.)* Originally **978 decisions/s, exactly.** Rounding rule: 1.5 × L₀ = 1.5 × 651.947 = 977.92, rounded **up** to the next whole number so the floor is never below 1.5 × L₀. A check passes at ≥ 978 | 0.10 (**inconclusive**) / user decision of 2026-12-14 | Reg M-D |
| Decisions per game | **25.67** (random-vs-random; 428,632 games; 10.03 turns per game) | 0.6 | Reg M-D |
| K, updates per gate interval **[A8, C20]** | **Not frozen here.** Estimate for information: ≈ 573 updates of 8,192 decisions ≈ 2 hours at L₀. Fixed at the end of Phase 5 | 0.11 | Reg M-D |
| 0.5 raw speed | **No frozen value (inconclusive)**: throughput at 4+ workers falls 12.7-14.9% in 3 minutes (most likely throttling); attempts repeat within 1.5%; 9 of 20 cells pass. Information only: direct, 8 workers, 6,815 decisions/s (first window 7,398) | 0.5 | Reg M-C |
| 0.4 open team sheets | **No frozen value (inconclusive)**: Showdown's Champions sheet shows the opponent's nature in 2,880 / 2,880 set comparisons (trust check part "spread fields absent" FAIL); Stat Points and IVs absent 2,880 / 2,880; 0 mismatches in shown fields. Settled by the user's B2 answer (2026-12-13): a bridge filter removes the opponent's nature. No rule depends on 0.4 | 0.4 | Reg M-D and Reg M-C |
| 0.1 rejected choices | **0 rejected in 12,000 games (PASS, attempt 2)**: attempt 1 (player sees only the request) 31 `[Unavailable choice]` refusals in 26 of 12,000 games, 0 `[Invalid choice]`, all from facts Showdown hides on purpose; attempt 2 (player also reads the true trapped/disabled state) 0. The independent review of 2026-12-14 classified the change as a harness fix at the same threshold. No rule depends on 0.1 | 0.1 | all 12 Champions doubles formats |

## Carried into Phase 1

- **Hidden-information refusals (C1, check 1.1).** A player that sees only Showdown's request had 31 refusals in 26 of 12,000 games in 0.1 attempt 1 (39 in 0.3), all `[Unavailable choice]`: Showdown hides some trapping and Imprison-style disabling from the request of the last active Pokémon. C1 (player view only, refusals counted and handled, never errors) covers this.
- **Known invalid-choice cases** (0.5's ~2.1 million throwaway-bot games; each replays from its seed): (1) max-damage bot sent `Helping Hand` with no target (ally fainted), seed `sodium,d2f84815…` game 1581; (2) same bug, `Thunder Wave needs a target`, seed `sodium,55fa9e4e…` game 7625; (3) Showdown's RandomPlayerAI on a mid-turn Emergency Exit `forceSwitch: [true, false]`: `Can't switch: The Pokémon in slot 4 can only switch in once`, labelled **Invalid**, not Unavailable, seed `sodium,8a71f0e9…` game 1115. 0.6 saw 1 more rejected choice in 428,632 games (direct mode, retried, not replayed).
- **Replay from the players' own choice strings, not Showdown's `inputLog`** (A14): in a 0.3 spot check 3 of 9 Reg M-C games diverged when replayed from `inputLog` (locked-move continuations such as Dig are logged without a target); replaying from the choice strings was 100 / 100 identical.
- **Open sheets** need `>show-openteamsheets` before team preview or the custom rules `@@@!Open Team Sheets,Force Open Team Sheets`, and validator-processed teams (B2).
- **One Mega per turn across both slots**: choosing `mega` for both actives in one turn rejects the whole choice; the joint action list must exclude it.
- **Read the battle without running Showdown events** (0.8): getters such as `getTypes`, `getStat`, `getAbility` and `effectiveWeather` can run handlers that change state.

## Contradicts decisions.md or architecture.md

- **Open team sheets show the opponent's nature (0.4, B2). Resolved by B2 (2026-12-13).** decisions.md says a spread (Stat Points and nature) stays hidden; Showdown's Champions sheet shows nature (2,880 / 2,880). The user chose option (b): a bridge filter removes the opponent's nature, so the agreed rule holds.
- **The speed figures in decisions.md and architecture.md are older estimates.** decisions.md (row "B7 amended") and architecture.md ("Fact code path", "Why not Showdown's code directly", "Throughput budget") say the learner needs "~780 decisions/s" and the facts floor is "~1,200". The frozen numbers are **L₀ = 651.9 and F = 978** (user decision of 2026-12-14). architecture.md's "Throughput budget" also expects the simulator alone at ~3,000-5,000 decisions/s (measured S₀ = 5,828) and self-play at ~850, ~500 hot (measured E₀ = 651.6 after the GPU slowdown, ~825 before). The checks use F = 978; the older wording can be brought in line in a docs pass.
- **decisions.md row "B5 applied (0.10 inconclusive)" says end-to-end speed "drops 20-25%".** For the user's information only (that row is the user's decision and is not changed): measured from the first to the last 5-minute window, end-to-end speed fell 11-23% in the five valid runs (c8-tcp-r2 -10.7%, c8-pipe-r2 -19.0%, c6-tcp-r2 -20.7%, c6-pipe-r2 -22.8%, c8-tcp-a2 -21.4%). Nothing depends on the figure; E₀, L₀ and F are taken from the logs.
- **architecture.md's "Bottleneck: expected to be the learner"** is confirmed, not contradicted.
- decisions.md's earlier wording that sheets show "the battle-mechanic choice (e.g. Tera type / Mega)" was already corrected: in Champions the only mechanic on a sheet is the held Mega Stone (0.3).

## Other surprises

- **The GPU slows down under combined load after 8-14 minutes, most likely from heat** (0.10), and speed was still falling at minute 15. Long runs may settle below E₀; Phase 5's 30-minute speed run, Phase 9's 8-hour soak and the final run will show by how much.
- **The power adapter in use cannot carry full combined load.** In four 0.10 runs the battery fell 4-7% per 15-minute run while plugged in: c8-tcp (first schedule) 84% → 80%, c6-pipe-r2 93% → 86% and c8-tcp-a2 85% → 80% (each read "AC attached; not charging" from the start), and c6-tcp-r2 100% → 94% (it started "100%; charged" and read "AC attached; not charging" by the end). (The adapter's wattage was not recorded by any log; only `pmset -g batt`'s "AC attached; not charging" was.) Decisions A12 and C26 assume the Mac stays charged; over an 8-hour soak or a multi-week run, the battery may drain unless the adapter can keep up. Logged by every measurement (`pmset -g batt`); nothing is built for it (A12).
- **The C13 reading for Indeedee-F and Basculegion-F** (B4) decides two pool members; the user may want to confirm it before Phase 1 check 1.9 freezes the code.
- **Reg M-C traffic is falling** (1.65 million battles in October, 1.06 million in November, before Reg M-D existed); Reg M-D is now Showdown's featured format. This does not affect the pinned data (A4).
- **Possible data/engine mismatch not checked:** Showdown's Champions v1.3.0 data update (2026-12-02) came after the stats months; 0.2 checked bans and legality (all 341 stats entries legal) but not whether existing moves, abilities or learnsets changed.
- **`pmset -g therm` reports nothing on Apple Silicon**; the only heat signal macOS gives without admin rights is NSProcessInfo.thermalState (0 → 1, never 2), which moved well before the speed drops.
- **Throughput drops under sustained load at every scale, consistent with heat** (the clock speed could not be read, so this is the most likely cause, not a measured one): 0.5 (-12.7 to -14.9% within 3 minutes at 4+ workers), 0.6 (minutes 26-30 are 0.812 of minutes 1-2 at full load), 0.10 (-11 to -23% from the first to the last 5-minute window).

## Still open at the end of Phase 0

Neither item changes GO, the frozen numbers or any rule result. Both are now done.

1. **0.1's independent review: done (2026-12-14).** The reviewer classified attempt 2's change to the test player as a harness fix at the same threshold, so 0.1 is PASS (B1; full review in verification/phase-0.md, "Independent review of 0.1"). Phase 1's checks 1.1 and 1.2 test the same behaviour under C1.
2. **The cleanup exit check** (standing rule "Cleanup": "`runs/phase-0/` is gone and `git status` is clean") **is done (2026-12-14).** `runs/phase-0/` was deleted after the numbers were checked into this report and verification/phase-0.md, which are now the only record. `git status` showed only one untracked folder, `bench/` (the framework benchmark behind B6, which Phase 0 was told not to run or change); it is dealt with separately from Phase 0 and is not part of this commit. Nothing in `tools/` uses it, and its settings and figures are kept in architecture.md ("Model and framework settings"); once it is deleted, `git status` is clean.

Full checks, attempts and commands: [verification/phase-0.md](verification/phase-0.md).
