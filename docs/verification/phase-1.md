# Phase 1 verification report: engine, bridge, action space, yardstick bots

**Status: done — 38 of 38 checks pass.** Units U1-U6 are built and the whole fast suite passes. The formal run (`verify phase-1`, 2026-12-14 14:42-15:51 UTC, run seed 944867619) passed 37 of 38 checks; the 38th, `exit`, can only run after the commit and cleanup, and passed then (see the `exit` row and "Progress reviews"). At the close review two checks were tightened and re-run at their formal counts (1.2c and 1.8a, both pass; see "Close review, 2026-12-15"). **Flag: the throughput checks 1.7a-c were taken mostly on battery** (the Mac lost mains about 2-2.5 minutes into the 20-minute counted window). The user accepted that run as it is on 2026-12-15 (decisions.md, row "1.7 battery run accepted"), so it was not re-run (see "1.7: power history"). Every measured value below was copied from `runs/phase-1/verify.json` and the run's own logs before `runs/phase-1/` was deleted.

## What this phase is for (in plain English)

Everything later stands on one thing: that we can drive Pokémon Showdown's battle engine correctly and fast, many games at once. "Correctly" means three things. Each player is offered exactly the moves the rules allow (no more, no fewer), using only what that player has been shown. Each player sees only what it is allowed to see (in particular, never the opponent's nature or Stat Points). And every game can be replayed exactly. "Fast" means the games, passed back and forth to a Python program, keep at least 70% of the raw speed Phase 0 measured.

This phase also builds the two yardstick bots (a random bot and a "max-damage" bot) and re-checks, with new code, that the 100-Pokémon pool list frozen in Phase 0 is reproduced exactly from the same usage files.

**Settings fixed by Phase 0 (not tunables):** pinned Showdown `24c80eefdadc02bbcac1d3a3e69c9f89dad244f7`; every game in format `gen9championsvgc2026regmd` (Reg M-D rules, open team sheets, opponent's nature removed); **S₀ = 5,828 decisions/s**; 8 workers; TCP loopback; full load (all 8 cores, default priority, no pinning); 2 PPO passes (not used in this phase); E₀ = 651.6, L₀ = 651.9, F = 978 (not used in this phase).

**Teams for this phase:** Showdown's own Champions random-doubles generator, unchanged, with teams passed through the Reg M-D validator. They only exercise the engine; the real team generator is Phase 4.

## Goals (copied from implementation-plan.md, Phase 1)

| Goal | What it means |
|---|---|
| 1.1 | The pinned engine runs the format (Reg M-D rules, open team sheets, nature filter) in several workers. |
| 1.2 | The legal-action list is exactly right and built **only from what the player is shown [C1]** (one **joint** choice over legal pairs of slot actions **[A5]**; team preview is one of 90 combinations). Pair rules: both slots can't switch to the same Pokémon; Mega Evolution at most once per turn across both slots and once per battle; a slot with no choice contributes its single forced option. Every target Showdown accepts is on the list, the partner included **[C6]**. |
| 1.3 | Each side receives only what it's allowed to see. |
| 1.4 | Games are replayable. |
| 1.5 | The bridge (Node workers ↔ Python) is correct and survives failures. |
| 1.6 | The yardstick bots exist and behave as specified **[C3]**. |
| 1.7 | Throughput through the bridge is high enough. |
| 1.8 | Games end as decided **[C2]**: 150-turn cap, a capped game or tie is a draw worth 0.5 to each side. |
| 1.9 | The pool is built by the decided rule **[B4, C13]** and equals Phase 0's frozen list. |

## Every check

`id` is the name used in `runs/phase-1/verify.json`. "Plan" rows are copied from the plan (wording kept; a long row is split into parts, nothing dropped). "Added" rows are checks this phase adds; per the standing rules a phase may add checks but never remove or loosen one. Measured values and results are filled in from `verify.json`.

| id | Source | Check (pass/fail) | Formal count | Measured | Result |
|---|---|---|---|---|---|
| 1.1a | Plan | 10,000 random-vs-random games: 100% finish (a win, or a draw at the 150-turn cap), 0 crashes, 0 hangs (per-game watchdog), **0 invalid choices; unavailable refusals handled and counted [C1]**. Played in 8 worker processes. | 10,000 games | 10,000 of 10,000 finished; 0 crashes, 0 hangs, 0 invalid; 26 unavailable refusals handled and counted; 8 workers, 0 restarts | pass |
| 1.1b | Plan | The Showdown commit hash matches Phase 0's (`24c80eef…`), read from both `package.json` and `pnpm-lock.yaml`. | — | `24c80eef…` in `package.json`, `pnpm-lock.yaml` (importer and tarball), the installed folder and both run configs | pass |
| 1.1c | Plan | **Reg M-D is really what runs [C15]:** the format id read back from the battle object in every worker equals `gen9championsvgc2026regmd`, asserted in 100% of the 10,000 games of 1.1a; the run configuration accepts no other value. | 10,000 games | `gen9championsvgc2026regmd` read back in 10,000 of 10,000 games; the run config rejects Reg M-C, the Bo3 variant and random doubles | pass |
| 1.1d | Plan | The items Reg M-C bans and Reg M-D allows are found by comparing the two formats' rules in Showdown's own format data (not typed by hand; the whole list goes in this report). A fixture team holding one is rejected by the Reg M-C validator, accepted by the run's validator, and plays 20 of 20 games to a finish in the run's engine. **If Showdown's data shows no such item, the workflow stops and asks** (C15's amendment would have nothing to act on). | 20 games | 12 items found from Showdown's data: Adrenaline Orb, Assault Vest, Choice Band, Choice Specs, Flame Orb, Heatranite, Latiasite, Latiosite, Mirror Herb, Tatsugirinite, Toxic Orb, Weakness Policy (the same list as Phase 0's decision report). Fixture with Adrenaline Orb rejected by Reg M-C ("banned"), accepted by Reg M-D, 20 of 20 games finished, 0 invalid | pass |
| 1.2a | Plan | Soundness: ≥ 50,000 decisions chosen uniformly from our list: **0 invalid choices; unavailable refusals handled and counted**. "Handled": the refused option is removed, the player chooses again from the updated list, the game continues, and the refusal is in the replay log. | ≥ 50,000 decisions | 50,005 decisions (47,103 with more than one option); 0 invalid; 4 unavailable refusals, 4 handled, 4 in the records | pass |
| 1.2b | Plan | Completeness: at 5,000 sampled decision points, try every syntactically possible choice on a copy of the battle; the set Showdown does not call invalid (accepted, or refused as unavailable for a reason the player hasn't been shown) equals our list in 100% of cases. *Clarification (logged in decisions.md):* Showdown also labels some options the request itself already marks disabled as "unavailable" (seen while writing the tests: a move the request lists as `disabled` is refused as `[Unavailable choice]`); such an option was shown to the player, so it is not "a reason the player hasn't been shown" and is not expected on the list. | 5,000 points | 5,000 points, 10,344,229 choices tried; 0 mismatches (0 missing, 0 extra); 67 refused for an unshown reason, all on our list; match 100% | pass |
| 1.2c | Plan | Named scenario tests all pass: preview; forced switch; both slots forced to switch with one Pokémon left; both can't switch to the same Pokémon; Mega usable once; trapped by a revealed effect (switch not offered); **trapped by an unrevealed effect (switch offered, refused, chosen again)**; move disabled or locked; **move blocked by an unrevealed effect (offered, refused, chosen again)**; out of PP; ally targeting; one Pokémon remaining. | 12 scenarios | 13 of 13 tests pass (all 12 named scenarios). *Added at the close review:* the check now also requires each named scenario to be among the passing tests (it used to count only that at least 12 passed). Re-run at formal count 2026-12-14 19:33 UTC (run seed 2140705283, on mains): 13 of 13 pass, 12 of 12 named scenarios covered | pass |
| 1.2d | Plan | No leak through the list: 200 pairs of positions that differ only in something the player hasn't been shown give identical lists. *Pairs used:* decision points where the player's received data is byte-identical but the hidden state differs (the opponent's Stat Points or nature; the battle's random seed; the opponent's pending choice). | 200 pairs | 200 of 200 pairs give identical lists (67 Stat Points/nature, 67 seed, 66 pending choice) | pass |
| 1.2e | Added | The harnesses can see a failure: the soundness harness catches a planted invalid option; the completeness harness catches a planted missing option and a planted extra option; the leak harness catches a planted list builder that reads hidden state. | 1 planted fault each | all 4 planted faults caught (51 invalid counted; 100 of 100 drop points flagged; 94 of 100 extra points flagged; 29 of 30 leak pairs differ) | pass |
| 1.2f | Added | The list builder reads only the player's request: its module loads no simulator code, and given a deep-frozen copy of a request it returns the same list as for the original. | 500 requests | 500 of 500 requests give the same list on a frozen copy; 0 simulator modules loaded | pass |
| 1.3a | Plan | Observation raw data is built only from that player's own view. The opponent's nature is absent from the player's data in 100% of 1,000 games, and the player's own sheet is unchanged **[B2]**. | 1,000 games | nature absent in 1,000 of 1,000 games; own sheet unchanged in 1,000 of 1,000 | pass |
| 1.3b | Plan | 200 pairs of games identical except for the opponent's hidden spread (Stat Points and/or nature) give byte-identical data at team preview. | 200 pairs | 200 of 200 pairs byte-identical at preview (67 nature, 67 Stat Points, 66 both) | pass |
| 1.3c | Plan | Open-sheet fields (species, item, ability, moves) match the true team in 100% of 1,000 games. | 1,000 games | 1,000 of 1,000 games match (100%) | pass |
| 1.4a | Plan | Same seed, teams and choices (refused ones included) give an identical battle log, 200 of 200 games, including across a process restart. The replay re-sends every logged choice, refused ones included, and each must get the same outcome again. | 200 games | 210 of 210 identical, also 210 of 210 after a process restart; 19 refused choices in 12 games, every outcome repeated | pass |
| 1.4b | Added (agreed default) | `replay <game-id>` prints one sampled game's protocol log from its record (seed, validated teams, each player's choice strings, refused ones included). | 1 game | `replay random-random.0.1` printed the 325-line log, ending `|win|P1`; equals the JSON replay | pass |
| 1.5a | Plan | 1,000,000 round trips with 0 lost, duplicated or cross-wired messages (each reply checked against its game ID). | 1,000,000 | 1,000,000 round trips: 0 lost, 0 duplicated, 0 cross-wired (8 s, about 120,700 per second) | pass |
| 1.5b | Plan | Killing a worker mid-game (`kill -9`): its games are discarded, the worker is replaced, play continues within 10 s, no deadlock (10 of 10 trials). | 10 trials | 10 of 10 trials pass; slowest resume 2.5 s (limit 10 s) | pass |
| 1.5c | Added | The bridge's own counters can see a failure: a planted dropped reply, a planted duplicate reply and a planted cross-wired reply are each detected. | 1 of each | planted drop, duplicate and cross-wire each detected (8 of 8 counted each) | pass |
| 1.6a | Plan | Random bot: action frequencies uniform over the legal list (chi-square p > 0.01 on 10,000 decisions at fixed states). *Reading (logged):* three fixed states (a team preview, a turn with both slots free, a forced switch), 10,000 draws at each, every p > 0.01. | 3 × 10,000 | team preview, 90 options: chi-square 92.2, 89 degrees of freedom, p = 0.387; both slots free, 62 options: chi-square 45.1, df 61, p = 0.936; forced switch, 2 options: chi-square 0.49, df 1, p = 0.484. 10,000 draws at each state, 0 picks off the list | pass |
| 1.6b | Plan | Max-damage bot: 20 hand-built positions with a known best-damage answer, 20 of 20 correct. (`engine/test/fixtures/maxdamage_positions.js`; each answer checked with Smogon's calculator when written, winning by ≥ 15% whether or not the score is capped at 100% of remaining HP.) | 20 positions | 20 of 20 correct | pass |
| 1.6c | Plan | One named test per rule in the spec, all pass: certain KO preferred over a bigger non-KO hit; no double overkill; spread move counts damage to its own partner against; accuracy applied; Mega Evolves on the first turn it can; never switches by choice; picks its 4 by type matchup; decides identically in 200 pairs of positions that differ only in hidden information. *Added to the same row:* a refused choice is replaced by its next-best option; with no damaging option it picks at random and still doesn't switch; leads are random. | 8 + 3 tests; 200 pairs | 11 of 11 rule tests pass; 200 of 200 hidden-information pairs decide identically | pass |
| 1.6d | Plan | Sanity: random vs random = 50% ± 4% over 1,000 games (team-swapped pairs). | 1,000 games | random A won 51.3% (513 of 1,000; band 46-54%); 0 crashes, 0 draws | pass |
| 1.6e | Plan | Sanity: max-damage beats random ≥ 80% over 1,000 games (team-swapped pairs). | 1,000 games | max-damage won 99.0% (990 of 1,000; mark 80%) | pass |
| 1.6f | Plan | Both results (1.6d, 1.6e) unchanged within ± 4% between the two halves of the team-swapped pairs. *Reading (logged; the stricter of the two possible readings):* the first game of every pair is one half and the second game the other; the two halves' win rates differ by at most 4 percentage points. | the games of 1.6d, 1.6e | random vs random: halves 52.4% and 50.2% (2.2 points apart); max-damage vs random: 98.6% and 99.4% (0.8 points apart); limit 4 points | pass |
| 1.6g | Added | The bot's exact tie-breaks and readings are written into this report (section "Max-damage bot: tie-breaks and readings") before the bot plays a counted game: the section is filled in and dated before the start time of 1.6d/1.6e in `verify.json`. | — | section filled in and dated 2026-12-14 before 1.6d started (15:32:40 UTC); unchanged since (same checksum) | pass |
| 1.7a | Plan | With a do-nothing Python policy, at the B8 operating point with the B5 worker count and transport, sustained for 20 minutes: **≥ 0.70 × S₀ = 4,079.6 decisions/s**. Decisions are counted as S₀ counted them (both players, forced ones included). | 20 minutes | **on mains only for the first 2-2.5 minutes of the window; the rest on battery (accepted by the user, not re-run).** 4,549.5 decisions/s over 20 min (0.78 × S₀), last 5 min 4,356.4, slowest minute 4,111.7 (minute 20); mark 4,079.6. See "1.7: power history" | **pass, on battery** (accepted by the user 2026-12-15) |
| 1.7b | Plan | Memory growth over the last 15 minutes of the 1.7a run < 5%. | 15 minutes | memory −5.7% end vs start, straight-line trend +0.05% over the last 15 min (limit 5%); same battery run as 1.7a | **pass, on battery** (accepted by the user 2026-12-15) |
| 1.7c | Added | The 1.7a run's settings are asserted equal to the values recorded in 0.12 and 0.13 (8 workers, TCP loopback, full load: 8 workers at default priority, no pinning) before it starts, and `pmset -g batt` and the thermal state are logged at least once a minute during it. | — | settings equal 0.12/0.13 (8 workers, TCP loopback, full load, default priority, no pinning); 44 power/heat snapshots, largest gap 30 s (this is the run's own 30-second log: 27 "fair", 17 "nominal"; the check's 1-minute log, which also covers the 10-minute cool-down, has 33 readings, 14 "fair"). Same battery run | **pass, on battery** (accepted by the user 2026-12-15) |
| 1.8a | Plan | A scripted endless game stops at turn 150 and is recorded as a draw worth 0.5 to each side; an engine tie is recorded the same way (5 scripted cases, 5 of 5). | 5 cases | 5 of 5 cases (cap at turn 150 and engine tie each scored 0.5 to each side). *Tightened at the close review:* case 4 (engine tie on turn 150) must now be recorded as a tie, as decisions.md says (before, `tie` or `turncap` was accepted). Re-run at formal count 2026-12-14 19:33 UTC (on mains): 5 of 5 | pass |
| 1.8b | Plan | The draw and cap rate over the 10,000 games of 1.1a is in this report. | 10,000 games | over the 10,000 games of 1.1a: 0 draws, 0 ties, 0 capped games (rate 0%); mean 10.5 turns, longest 69 | pass |
| 1.8c | Plan | With an injected rate above 1%, an alert is written and nothing stops. | — | injected rate 1.5%: alert file written, run continued; control at 1.0% wrote no alert | pass |
| 1.9a | Plan | The pinned stats are re-downloaded and their checksums equal Phase 0's (all 280, appendix of verification/phase-0.md). | 280 files | 280 files freshly downloaded (323,338,296 bytes); 280 of 280 checksums equal Phase 0's | pass |
| 1.9b | Plan | The pool list is rebuilt by two independently written scripts (neither is Phase 0's script); both give the same 100 in the same order. | — | both scripts: the same 100 in the same order | pass |
| 1.9c | Plan | Rule: a Mega's usage is folded into its base species, cosmetic and gender forms are folded into their base, and forms that battle differently are ranked as separate entries. Pass: exactly 100 entries; 0 Mega entries; 0 cosmetic or gender-form entries; every battle-different form in the list is its own entry (checked for every entry against Showdown's own form data); the 100th entry has ≥ 2,000 team appearances **[A3]**. | — | both scripts: 100 entries, 0 Megas, 0 cosmetic forms, separate forms correct; 100th entry Toxtricity with 14,521 team appearances (floor 2,000) | pass |
| 1.9d | Plan | The list equals the frozen pool list in Phase 0's report, entry for entry and in the same order. (A mismatch can only be a bug; it is never a reason to rebuild or re-rank the pool.) | — | equal to Phase 0's frozen list entry for entry, in order | pass |
| table | Plan (cleanup exception) | The compact stats table (kept after cleanup) reproduces the raw files' lists for all 100 entries (and each Mega entry the stats list, beside its base): every spread, move, item, ability and teammate with its blended usage weight, and it records the source files' checksums. Checked before the raw files are deleted. | 100 entries | 151 rows (100 pool + 51 Mega) checked, 0 mismatches; rebuilt table equals `data/stats-table.json.gz` (sha256 `510b17c3…`) | pass |
| reg | Plan (standing rule) | All earlier phases' fast tests pass, and the whole fast suite passes (target: under 5 minutes; the time is reported). | — | whole fast suite passes in 54.8 s in the formal run (target 300 s). Later runs: 2026-12-14 about 15:53 UTC, 55.0 s; 19:25-19:26 UTC, 58.0 s (48 Python tests, 121 Node tests, Phase 0's script; started on battery, ended on mains); **close runs: 19:33:57-19:34:56 UTC, 58.2 s, pass; again after the last report edits, 19:36:22-19:37:17 UTC, 55.6 s, pass** (49 Python tests, 121 Node tests, Phase 0's script; on mains throughout) | pass |
| exit | Plan | After cleanup: `runs/phase-1/` is gone and `git status` is clean (only the named exception, the stats table, is kept). Run with `verify phase-1 --exit-check` after the report is written. | — | run 2026-12-14 19:37:34 UTC, after the commit "Phase 1: report checked, ready to close" (`88e133b`) and the deletion of `runs/phase-1/`: `runs/phase-1/` absent, `git status` clean (nothing listed), the stats table `data/stats-table.json.gz` kept; on mains, heat "nominal" | pass |

### The two yardstick bots (spec copied from the plan) [C3]

**Max-damage bot, yardstick v1.** It uses only what a player is shown. Three details below are not in C3 and are the workflow's own choices, listed for the user under "Workflow readings of a decision": the spread it assumes for an opponent (that Pokémon's most common spread in the pinned stats), random leads and forced replacements, and the exact tie-breaks.
- Each of its two active Pokémon scores every move-and-target option by expected damage as a percentage of the target's remaining HP, times accuracy. A spread move adds the damage to both opponents and subtracts the damage to its own partner.
- A certain knockout (lowest damage roll ≥ remaining HP, 100% accurate) beats any option that isn't one.
- The two Pokémon don't both overkill one target: the Pokémon with the better option chooses first; if that is a certain knockout, the other ignores that target unless it has no other damaging option.
- At preview it brings the 4 with the best type matchup against the opponent's six (its best move multiplier against each of them minus their best against it, summed). Leads and forced replacements are random.
- It Mega Evolves as soon as it can. It never switches by choice. With no damaging option it picks at random. A refused choice **[C1]** is replaced by its next-best option.
- Exact tie-breaks are written into the phase report before the bot plays a counted game.
- The random bot picks uniformly from the legal list.

In Phase 1 the max-damage bot uses **Smogon's calculator** in minimal form **[B7 amended]**; at the end of Phase 3 it is switched to the verified Rust calculator and frozen as v1 (check 3.8).

### Max-damage bot: tie-breaks and readings

**Written 2026-12-14 by build unit U3, before the bot played any counted game (check 1.6g).** These are the workflow's own readings of C3 (plan, "Workflow readings of a decision": the assumed spread, random leads and replacements, and the exact tie-breaks). Code: `engine/src/bots/maxdamage.js` (the bot), `engine/src/tracker.js` (what the bot reads from its player view). Calculator: Smogon's `@smogon/calc` 0.12.0, generation 0 (Champions), called through `calc.calculate`, doubles field **[B7 amended]**.

**What the bot reads.** Only its own request and its own player view. Its own Pokémon: species, level, HP, status, item, ability and stats from the request; nature from its own open sheet in the view; its own Stat Points worked back from the stats the request shows (Champions: HP = base + SP + 75, other stats = ⌊nature × (base + SP + 20)⌋; the smallest matching value; on 600 own Pokémon of 100 generated teams this gave back the true Stat Points every time). The opponent: the open sheet (species, item, ability, moves), the HP percentage, boosts, status, item and ability changes, form changes and Mega Evolution as the view shows them. The field: weather, terrain, Gravity, Magic Room, Wonder Room, and each side's Reflect, Light Screen and Aurora Veil as shown.

**The score of one option (one Pokémon's move and target).**
1. For each Pokémon the move would hit: expected damage = the mean of the calculator's 16 damage rolls (for a multi-hit move, the sum over the hits), divided by that Pokémon's remaining HP, **capped at 100%**. Damage beyond what knocks a Pokémon out does not count.
2. Score = (the sum over the opponents it hits, minus the same for its own partner if the move hits the partner) × the move's accuracy. Accuracy is the move's own listed accuracy (a move that never misses counts as 100%); accuracy and evasion boosts and accuracy-changing items and abilities are not applied.
3. A single-target move scores its one target. A spread move scores every live opponent (and subtracts the partner for a move that hits all adjacent Pokémon); the calculator's spread reduction is applied only when it hits more than one Pokémon. A move with no chosen target (a move the user is locked into, or a random-target move) scores the average over the live opponents. A target slot that is empty scores 0.
4. Status moves score 0. Moves whose damage can't be read from the board (Counter, Mirror Coat, Metal Burst and other moves that pick their own target) score 0. Fake Out and First Impression score 0 once the user has made a move action since it last came in (as Showdown counts it: a `move` or `cant` line for it).
5. **Opponent HP.** Showdown shows the opponent's HP as a whole percentage rounded **down** in Champions. Remaining HP for the score = shown percentage × the assumed maximum HP. For a certain knockout the bot uses the **most** HP the opponent can have while still showing that percentage. Its own partner's HP is exact (from the request).
6. **Opponent spread.** The bot assumes the spread `spreads(species)` returns, asked with the species as currently shown (a Mega Evolved opponent is asked by its Mega name); if that gives nothing, it asks with the base species; if that gives nothing, it assumes the fixed default (Serious nature, 0 Stat Points everywhere) and counts a fallback. **In production** the provider (built in U5) reads the compact stats table: the spread with the highest blended usage weight in that species' row (a Mega's own row when the table has one, else its base species' row); equal weights go to the spread string that sorts first alphabetically; a species not in the table gets the fixed default. Unit tests pass the fixture's own spread instead.
7. **Certain knockout.** An option is a certain knockout on an opponent when the move's accuracy is 100%, its lowest damage roll is at least the most HP that opponent can have (point 5), and the opponent is not shown at full HP with an unused Focus Sash or the ability Sturdy. For an average-over-opponents move (point 3) it is a certain knockout only if it is one on every live opponent.

**Order of one Pokémon's options.** A certain knockout first; then the higher score; then the higher uncapped score (the same sum without the 100% cap); remaining ties: among options scoring above zero, the one listed first in the legal list (move slot 1-4 in order, then targets in the list's order: opponent 1, opponent 2, partner; a Mega variant after the plain one). Options scoring zero or less are ordered by a fresh random shuffle at each decision (see "Random draws"), with negative options (ones that would only hurt its own side) always after the zero ones. So a Pokémon with no damaging option picks uniformly at random among its options that score zero (status moves, moves into an immune target).

**Who chooses first, and no double overkill.** The Pokémon whose best option is stronger (certain knockout, then score, then uncapped score; the random shuffle is not used here) chooses first; **if both are equally strong, the left Pokémon (slot a) chooses first.** If the first Pokémon's option is a certain knockout on a target, the other Pokémon's options aimed at that same target alone are valued as zero-score options (ignored) as long as it has another option that scores above zero and is not aimed at that target. Its spread moves are not affected.

**The joint choice and its ranking (`ranked`).** Every legal joint option without a switch is ranked by: (1) if any of them Mega Evolves, those that do come first; (2) the first Pokémon's option, in the order above; (3) the other Pokémon's option, in the order above, after the overkill rule; (4) the choice text (never needed in practice). The top one is played. The score shown beside each entry is 100 × the sum of both Pokémon's scores. Joint options with a switch are never ranked (it never switches by choice); a turn where every option contains a switch would be played at random (counted; not seen in sample games).

**Mega Evolution.** It Mega Evolves on the first turn it can (rule 1 of the ranking). A Mega option is scored with the Mega form: its species, types, base stats and first listed ability, with the same nature, Stat Points, item, HP, status and boosts. The plain options of the same Pokémon are scored with its current form. If both Pokémon could Mega Evolve on the same turn, the one that Mega Evolves is whichever the ranking puts first (in practice the first Pokémon's best Mega option). An opponent holding a Mega Stone that hasn't evolved is scored in the form shown. The weather or terrain a Mega's own ability would set (e.g. Drought) is not anticipated; the field is as currently shown.

**Refused choice [C1].** If Showdown refuses the bot's choice as unavailable, the bot plays the next entry of the same decision's ranking that is still on the (updated) legal list; it does not score again. At team preview or a forced replacement it draws again at random from what is left.

**Team preview.** For each of its six: the sum over the opponent's six of (its best type multiplier against that opponent − that opponent's best type multiplier against it). A Pokémon's best multiplier is the highest Showdown type-chart multiplier (an immunity is 0) of any of its damaging moves' own types against the other's types; 0 if it has no damaging move. Types are those of the form on the sheet (a Mega Stone holder's base form); abilities that change a move's type (e.g. Pixilate) or grant immunities are not applied. It brings the 4 highest; equal sums go to the lower team position. Leads: one of the 6 lead pairs of those 4, uniformly at random.

**Random draws.** One random-number generator per bot (`engine/src/rng.js`, sfc32, separate from the battle's own), seeded with the bot's seed. It is used, in this order within a decision, for: at preview, the lead pair; at a forced replacement, a uniform pick from the legal list; at every turn, one shuffle per Pokémon of its options (used only to order options scoring zero or less). In formal runs each bot's seed is drawn from the run seed in `verify.json`.

**Not modelled** (the bot is a simple yardstick, and C3 asks for none of these): Helping Hand, Protect and other moves of the turn; speed order; Illusion and Transform; critical hits; accuracy changes; switch-in abilities that haven't happened yet.

## Code layout

Product code, not `tools/phase0/` (Phase 0's throwaway scripts stay untouched). Node is used only on the engine side; everything else is Python. Each layout choice is logged in decisions.md under "Made during build".

```
engine/                      Node (pnpm), engine side only. CommonJS, 'use strict'.
  src/config.js              frozen engine constants: FORMAT_ID, FORMAT_SPEC (custom-rule route for open sheets),
                             REGMC_FORMAT_ID, SHOWDOWN_COMMIT, TURN_CAP = 150; assertFormatId()
  src/format.js              regmdOnlyItems() from Showdown's rule tables; installedShowdownCommit()
  src/teams.js               Phase 1 team source (Showdown's Champions random-doubles generator + Reg M-D validator)
  src/game.js                one battle, driven by direct calls on Showdown's Battle object (Phase 0's faster mode):
                             requests, choices, C1 refusal handling, 150-turn cap, results, replay record
  src/view.js                a player's own view from Showdown's log (its |split| channel), opponent-nature filter [B2]
  src/actions.js             legal joint-action list from the player's request only [A5, C1, C6]; 90 preview options
  src/tracker.js             player-visible state parsed from the player's view (for the max-damage bot)
  src/bots/random.js         random bot
  src/bots/maxdamage.js      max-damage bot (Smogon's calculator in Phase 1)
  src/decide.js              one decision with C1 retries: ask a decider, send, on [Unavailable choice] re-ask without it
  src/pairs.js               team-swapped pair schedules
  src/stats.js               chi-square goodness-of-fit with its p-value (no new packages)
  src/rng.js                 small seeded random-number generator for bots and harnesses (sfc32; not the battle's)
  src/protocol.js            bridge frames (Node side)
  src/worker.js              simulator worker: many games in flight, TCP client of the Python bridge
  src/replay.js              replay(record); CLI: node engine/src/replay.js <records.jsonl> <game-id>
  src/harness/*.js           formal-count runners, each a CLI printing one JSON summary:
                             games.js (1.1a/c, 1.6d-f, 1.8b), soundness.js (1.2a), completeness.js (1.2b),
                             leak.js (1.2d), views.js (1.3a-c), replays.js (1.4a), randomchi.js (1.6a),
                             botpairs.js (1.6c hidden-information pairs), items.js (1.1d), purity.js (1.2f),
                             pins.js (1.1b); cli.js (shared CLI handling)
  src/spreads.js             the max-damage bot's production spread provider (most common spread in the stats table)
  tools/species_forms.js     dumps Showdown's form data for species names (used by both pool scripts and 1.9c)
  test/*.test.js             Node fast tests (Node's built-in test runner: node --test engine/test/)
  test/helpers/, fixtures/   test-only helpers that build Showdown battles directly; bot positions

vespasian/                   Python package (uv, project .venv)
  config.py                  frozen settings (format, commit, S0, E0, L0, F, workers, transport, operating point,
                             2 PPO passes, turn cap, draw value) and run_config(), which rejects any other value
  envlog.py                  power and heat snapshot for every timing measurement (pmset -g batt, pmset -g therm,
                             NSProcessInfo thermalState)
  results.py                 game scores (win 1, loss 0, draw 0.5) and the draw/cap-rate alert (>1%, file only)
  bridge/protocol.py         bridge frames (Python side)
  bridge/server.py           TCP server, worker launcher and supervisor (replace a killed worker, discard its games)
  bridge/policy.py           do-nothing policy for Phase 1 (uniform random legal index, no model)
  bridge/harness.py          echo(), kill_trial() for 1.5
  bench/throughput.py        the 1.7 run
  pool/stats.py              stats download and checksum check against Phase 0's appendix
  pool/frozen.py             Phase 0's frozen pool list, read from docs/phase-0-decision-report.md
  pool/forms.py              calls engine/tools/species_forms.js
  pool/rule_a.py             pool script A (ranks from the usage tables)
  pool/rule_b.py             pool script B (ranks from the detailed "chaos" files; written separately from A)
  pool/check.py              the 1.9c rule check (counts Mega, cosmetic and form entries; A3 floor)
  pool/table.py              the compact stats table kept after cleanup, and its check
  pool/run.py                1.9a-d and the table check on the real data, in order (for verify phase-1)
  verify/__main__.py         entry point: `verify phase-1`, `verify fast`
  verify/phase1.py           every Phase 1 check at its formal count; writes runs/phase-1/verify.json
  verify/fast.py             the fast suite (pytest, node --test engine/test, Phase 0's check script)
  verify/thresholds.py       every Phase 1 pass mark in one place (copied from the plan; a test pins them)

tests/phase1/                Python fast tests (pytest)
data/stats-table.json.gz     the named cleanup exception (written by pool/table.py; committed)
runs/phase-1/                all generated data (git-ignored; deleted at the end of the phase)
```

**How the two sides talk (bridge).** Python is the TCP server on 127.0.0.1; each of the 8 Node workers connects once. A frame is a 12-byte header (magic, body length, CRC32 of the body) and a JSON body. Node sends `{"t":"decide", "w", "g" (game id), "s" (side), "q" (sequence number), "f" (decisions answered locally since the worker's previous frame), "kind", "view" (new lines since the last decision), "request", "actions" (the legal list's choice strings)}`; Python answers `{"t":"act", "w", "g", "s", "q", "a" (action index)}`. A reply whose game id, side and sequence number don't match an outstanding request is counted as cross-wired; a second reply to the same request as duplicated; a request with no reply within the timeout as lost. A decision with only one legal option is answered inside the worker without crossing the bridge (agreed default) and is still counted as a decision. Workers also send `hello`, `ready`, `begin` / `end` (one per game, so Python knows which games a dead worker takes with it), `stats` (each second) and, in echo mode, `done`; Python sends `go` and `stop`. The full message list is at the top of `engine/src/worker.js`; the readings of "lost", "duplicated" and "cross-wired" are in decisions.md (row "Bridge messages and reply checks (U2)").

**Commands.**

```bash
export UV_CACHE_DIR=$PWD/.cache/uv UV_PYTHON_INSTALL_DIR=$PWD/.cache/uv-python
uv run python -m vespasian.verify fast              # the fast suite: pytest + node --test + Phase 0's verify script
uv run python -m vespasian.verify phase-1           # every check at its formal count -> runs/phase-1/verify.json
uv run python -m vespasian.verify phase-1 --only 1.2a,1.2b   # some checks (merged into verify.json)
uv run python -m vespasian.verify phase-1 --list    # the check ids
uv run python -m vespasian.verify phase-1 --exit-check      # after cleanup: runs/phase-1/ gone, git status clean
uv run python -m vespasian.verify phase-1 --fast    # every check at small counts: a smoke test of the entry point only
```

Options: `--out DIR` (default `runs/phase-1/`), `--seed N` (the run seed; default fresh, always recorded), `--cooldown-s S` (idle seconds before the throughput run; default 600 in the formal run). The exit code is 0 only if every check run in that call passed; an unknown check id prints `unknown check id: <id>` and exits with 2.

`verify.json` holds, per check id: title, status (`pass`, `fail`, `error` or `not_run`), the measured values, the pass mark, the counts, start and end times, the seeds, and the power and heat snapshots taken during it. A summary says how many passed. The report's "Measured" and "Result" columns are copied from it.

**Fast suite vs formal runs.** The fast suite (target: under 5 minutes) runs every test at small counts with fixed seeds; it is what later phases re-run as Phase 1's regression tests. Formal runs use the counts in the table above, on fresh seeds drawn from a run seed recorded in `verify.json`.

## Tests written before the code (loop step 3)

Each test was run before any product code existed and failed because the product module does not exist yet (the test helpers that build battles straight from Showdown were run and work; every scenario's starting state was checked against Showdown itself).

| Test file | Checks |
|---|---|
| `engine/test/format.test.js` | 1.1b, 1.1c, 1.1d |
| `engine/test/teams.test.js` | 1.1 (team source) |
| `engine/test/game.test.js` | 1.1a, 1.1c (small count), C1 refusal handling |
| `engine/test/actions.test.js` | 1.2 (preview 90, pair rules, choice syntax), 1.2f |
| `engine/test/scenarios.test.js` | 1.2c (all 12 scenarios) |
| `engine/test/harness.test.js` | 1.2a, 1.2b, 1.2d at small counts; 1.2e |
| `engine/test/view.test.js` | 1.3a, 1.3b, 1.3c at small counts |
| `engine/test/replay.test.js` | 1.4a, 1.4b |
| `engine/test/protocol.test.js` | 1.5 (Node framing) |
| `engine/test/bots_random.test.js` | 1.6a; chi-square p-value against table values |
| `engine/test/bots_maxdamage.test.js` | 1.6b, 1.6c |
| `engine/test/maxdamage_fixture.test.js` | the 20 positions still have their answers under Smogon's calculator (fixture self-check; passes without product code) |
| `engine/test/pairs.test.js` | team-swapped pairs and the games harness (1.1a, 1.1c, 1.6d-f, 1.8b at small counts) |
| `engine/test/turncap.test.js` | 1.8a |
| `tests/phase1/test_config.py` | frozen settings; 1.1c and 1.7c configuration rejection |
| `tests/phase1/test_thresholds.py` | every pass mark equals the plan's (every value in thresholds.py since the close review) |
| `tests/phase1/test_results.py` | 1.8a scoring, 1.8c alert |
| `tests/phase1/test_envlog.py` | power and heat logging |
| `tests/phase1/test_protocol.py` | 1.5 framing, Python ↔ Node |
| `tests/phase1/test_bridge.py` | 1.5a (small count), 1.5b (one trial), 1.5c |
| `tests/phase1/test_throughput.py` | 1.7 (short smoke run; the threshold is applied only in the formal run) |
| `tests/phase1/test_pool.py` | 1.9a-d on synthetic files (`tests/phase1/synthetic_stats.py`), frozen-list and checksum-list readers, Showdown form data |
| `tests/phase1/test_stats_table.py` | the cleanup table and its check |
| `tests/phase1/test_verify_cli.py` | `verify` entry point, check ids equal this report's |

### Test fixes made while writing the code (U1, 2026-12-14) — for the independent reviewer

Four tests written in loop step 3 had mistakes in their own Showdown-side setup (not in what they check). They could not have passed with any product code, because each failed before or outside the product call. Each was fixed so it checks exactly what the plan intends; **no assertion, count or pass mark was removed or loosened**. Listed here so the independent reviewer can confirm they are class (2) "invalid test" fixes and not narrowing.

| Test | Before | After | Why |
|---|---|---|---|
| `scenarios.test.js`, helper `assertAllAccepted` (used by the forced-switch, both-forced/one-left, Choice-lock, out-of-PP and preview scenarios) | Sent each listed option to the battle itself, then undid it. | Sends each listed option to its own copy of the battle (Showdown's `toJSON`/`fromJSON`); the original battle is untouched. Same options, same assertion (each must be accepted). | In a forced switch the opponent only waits, so the first accepted option completed the turn at once and could not be undone; every later option was then tried against the next turn's request and refused ("must make a move"). The plan's own wording for 1.2b is "try every choice on a copy of the battle". |
| `bots_random.test.js`, `fixedStates()` | Opponent's choice while setting up the forced switch: `move 2, move 2`. | `move 1, move 1` (both Protect). | Showdown refused the setup choice itself ("Psychic needs a target"), so the test threw before reaching the bot. The opponent's move plays no part in the state being built; the forced-switch precondition assert is unchanged. |
| `turncap.test.js`, `tieAt()` (cases 3 and 4) | Patched `battle.nextTurn`. | Patches `battle.endTurn`. | The pinned Showdown has no `nextTurn()`; `endTurn()` is the method that ends a turn and starts the next. Same patch point: Showdown's own `tie()` replaces the step to the next turn. Results expected (draw 0.5/0.5, turns 5 and 150, onEnd once) unchanged. |
| `view.test.js`, "never contains the other side's private lines" | Own exact HP expected as `185/185`. | Own exact HP read from Showdown (`215/215` here); added preconditions that it differs from the percentage and that the opponent's exact HP is the 185 the test checks is absent. | 185 is the opponent's Garchomp (2 HP Stat Points); the player's own Garchomp has 32 HP Stat Points. The view was right; the expected number was not. |

**Independent review (2026-12-15, at the close review, by a checker that did not write the code or the tests).** All four are valid class (2) "invalid test" fixes; nothing was narrowed.
1. `assertAllAccepted` now tries each option on its own `toJSON`/`fromJSON` copy of the battle, with the same "each must be accepted" assertion.
2. `bots_random.test.js`: the opponent's setup choice became `move 1, move 1` (Protect for Farigiraf and Milotic); the old `move 2` was Psychic or Scald with no target. The forced-switch precondition assert is unchanged.
3. `turncap.test.js` patches `endTurn()`: the pinned Showdown's `dist/sim/battle.js` has no `nextTurn`, and `endTurn` is at line 1356.
4. `view.test.js` reads the own exact HP from Showdown (Garchomp 108 + 32 + 75 = 215) and adds preconditions that the opponent's HP is 185 and the own HP is not 100, so the "no exact opponent HP" assertion stays meaningful.

One nit from the same review: turn-cap case 4 accepted the reason `tie` or `turncap`, looser than decisions.md's wording ("recorded once, as a tie"). An assertion that it is `tie` was added (nothing removed) and 1.8a re-run: pass.

### Build unit U2 (bridge, worker and throughput), 2026-12-14: what was built and a first look at speed

**Built.** `engine/src/protocol.js` and `vespasian/bridge/protocol.py` (one frame format: 12-byte header, then JSON); `engine/src/worker.js` (the simulator worker: 32 games in flight, a TCP client of Python, answers one-option decisions itself, echo mode with the planted faults); `vespasian/config.py` (frozen settings; `run_config()` refuses any other value); `vespasian/envlog.py` (power and heat snapshots); `vespasian/bridge/server.py` (TCP server, worker launcher and supervisor), `policy.py` (do-nothing policy), `harness.py` (`echo()`, `kill_trial()`); `vespasian/bench/throughput.py` (the 1.7 run). Small additions to U1's code: `Game.requestAndLegal()` (one copy of the request for both the list and the message) and a fix in `actions.js` (below).

**A bug in the legal-action list, found and fixed.** In the first throughput runs, 6 of 57,871 games stopped with an empty legal list. All three logged cases were the same: a Pokémon used Revival Blessing in the same turn its partner fainted on the field. The list only offered fainted Pokémon on the bench, but Showdown also lets it revive the partner (checked on a copy of each battle: Showdown accepts exactly that one option). The list now offers every fainted Pokémon of the team. A test with the logged request was added to `engine/test/actions.test.js`; no test was changed or loosened. Check 1.2b (completeness) is the formal check for this kind of bug.

**Small sample runs (informal; the formal counts run in `verify phase-1`).** Every timing run logged `pmset -g batt` and the thermal state every 30 s: on AC power throughout ("AC attached; not charging", battery 80%), Low Power Mode off, thermal state "nominal" or "fair".

| Run | What | Result |
|---|---|---|
| echo, 20,000 round trips | 8 workers × 32 slots | 0 lost, 0 duplicated, 0 cross-wired (about 120,000 round trips/s) |
| echo, 5,000 round trips per planted fault | drop / duplicate / cross-wire, once per 1,000 replies | each fault caught: 8 lost / 8 duplicated / 8 cross-wired (the cross-wired reply's own request also shows as lost) |
| kill trial (seed 3) | `kill -9` one worker mid-game | 32 games discarded, death seen after 0.02 s, replacement answering after 1.9 s, all 8 workers progressing, no deadlock |
| throughput, 5 min after a 10-minute cool-down (seed 11) | 8 workers, TCP, full load, 60 s warm-up | **4,526 decisions/s (0.78 × S₀)**; by minute: 5,029, 4,607, 4,341, 4,436, 4,217; bridged 4,264/s; 5.8% of decisions answered locally; 26.9 decisions per game; 233 unavailable refusals handled, 0 invalid; 0 crashed games |
| throughput, 8 min (seed 12, started warm) | same | **4,691 decisions/s (0.80 × S₀)**; by minute 5,221, 4,928, 4,611, 4,652, 4,521, 4,573, 4,492, 4,529; 615 unavailable refusals, 0 invalid, 0 crashed games; memory flat (3.3-3.6 GB in all, trend +0.8% over 8 min) |

**Against the 1.7a pass mark (0.70 × S₀ = 4,079.6 decisions/s).** Reachable, but with a small margin: the rate falls for the first 3-5 minutes as the Mac warms and then holds at about 4,200-4,550, which is 3-12% above the mark. The two runs differ by about 5% from heat alone. Where the time goes (a one-process profile): about 82% inside Showdown's own battle code, about 5% building the legal list, about 4% building the message; Python uses about a third of one core. One worker plays about 1,600-1,700 decisions/s on its own; eight together about 3 times that, much as in Phase 0 (0.5: 1,817 for one, 6,815 for eight). Nothing was changed to reach the mark: the settings are the frozen ones.

**For the formal run (U6), two things to know.**
1. *How "sustained for 20 minutes" is applied.* `decisions_per_s` is the mean over the whole 20-minute window; the slowest minute and the last 5 minutes are reported beside it. From these samples the mean should pass; the slowest minute is close to the mark.
2. *Memory (1.7b).* The memory of all 9 processes goes up and down by up to about 7% between samples as the workers' garbage collector runs (3.3-3.6 GB in the 8-minute run, with no upward trend: each worker's heap rises and falls with no drift, and a one-process 4-minute run stayed at 52 MB of heap after forced collections). `memory_growth_last_window` compares the last sample with the one 15 minutes earlier, so it can exceed 5% from that up-and-down alone, with nothing leaking. `memory_growth_trend` (a straight line fitted to every sample of the same 15 minutes) is reported beside it. Which one the pass mark is applied to is for U6 and the independent reviewer to state before the formal run; the pass mark itself (< 5%) is not changed.

### Build unit U3 (max-damage bot), 2026-12-14: what was built and small sample runs

**Built.** `engine/src/tracker.js` (what a player has been shown, read from its own view: open sheets, HP percentages, boosts, status, item and ability changes, form changes, Mega Evolution, weather, terrain, screens, and each Pokémon's move actions since it came in); `engine/src/bots/maxdamage.js` (the bot, on Smogon's calculator 0.12.0, generation 0 = Champions); `engine/src/harness/botpairs.js` (the hidden-information pairs of 1.6c, also a CLI). The rules, tie-breaks and readings are in the section "Max-damage bot: tie-breaks and readings" above, written before any counted game (1.6g). Nothing in U1's or U2's code was changed.

**Tests.** `engine/test/bots_maxdamage.test.js`: 31 of 31 pass (the 20 positions of 1.6b; one test per rule of 1.6c; the 20-pair hidden-information test and its planted control). `engine/test/maxdamage_fixture.test.js`: 20 of 20 pass. No test was changed.

**Small sample runs (informal; the formal counts run in `verify phase-1`).**

| Run | Result |
|---|---|
| 200 games, max-damage vs random, team-swapped pairs (seed 777) | max-damage scored 99.5% (100% and 99% in the two halves), 0 draws; 1.05 ms per max-damage decision; 13,030 damage calculations, 0 calculator errors, 0 refusal fallbacks; 38 calls used a base species for a form the calculator lacks (cosmetic Vivillon, Florges and Furfrou forms; Aegislash as Aegislash-Shield) |
| hidden-information pairs, 200 pairs (seed 4242) | 200 of 200 identical (67 spread, 67 seed, 66 pending); 7 candidates skipped because p1's data was not byte-identical; 6.3 s |
| planted peek, 30 pairs (seed 4243) | 20 of 30 identical: all 10 spread pairs differ (the scores change; the top choice changed in none of them), the 20 seed and pending pairs are identical, as expected since the true spreads are the same there |
| own Stat Points worked back from the request (100 generated teams) | 600 of 600 equal to the true set |

**For later units.**
- The bot calls `spreads(species)` for each opponent; with no provider every opponent gets the fixed default (Serious, 0 Stat Points), counted in `bot.stats.spreadFallbacks`. U5 wires the stats-table provider exactly as described in the tie-breaks section (point 6), and the formal 1.6c run (`botpairs.run({..., spreads})`) and the 1.6e games should use it.
- `bot.stats` counts decisions, calculations, calculator errors, spread, species and nature fallbacks, refusal fallbacks and random turns; the games harness (U4) can add them to its summary.
- The Node suite now has 116 tests: 105 pass; the 11 that fail are U4's (`harness/` soundness, completeness, leak, views, replays, games; `pairs.js`), each only because the module doesn't exist yet. Python: 26 pass, 20 fail for U5/U6 modules not yet written. Phase 0's check script passes.

### Build unit U4 (correctness harnesses, team-swapped pairs, game runs), 2026-12-14: what was built and small sample runs

**Built.** In `engine/src/harness/`: `soundness.js` (1.2a), `completeness.js` (1.2b), `leak.js` (1.2d), `views.js` (1.3a-c), `replays.js` (1.4a), `games.js` (1.1a, 1.1c, 1.6d-f, 1.8b) and `cli.js` (shared command-line handling); `engine/src/pairs.js` (the pair schedule and `summarize()` with the half difference for 1.6f). Each harness has `run(...)` and a command line that prints one JSON summary, and each takes the planted faults its tests name (1.2e): soundness `invalid`, completeness `drop` and `extra`, leak `peek`, views `nofilter`; the games harness also has `hang`, `crash` and `exit` to test its own watchdog. How each harness counts is logged in decisions.md under "Made during build" (rows marked U4). One small export was added to U3's `harness/botpairs.js` (its pair builder, reused by the leak harness); nothing else in it changed.

**A bug in the legal-action list, found and fixed.** The first completeness sample (1,500 points) found one point where our list was short: Pawmot used Revival Blessing when no Pokémon was left alive on its bench, and Showdown also accepts `pass, pass` there (the revival is skipped). Showdown counts a Revival Blessing slot as one that needs filling, and with nothing alive to send in it hands out a pass. `engine/src/actions.js` now counts forced switches exactly as Showdown does (switch-ins = the smaller of the slots to fill and the live Pokémon on the bench; the rest are passes; a revive uses up a switch-in if one is left; a second switch-in when none is left is never offered, because Showdown throws an error on it). Two tests were added to `engine/test/actions.test.js`; no test was changed or loosened. The same 1,500 points, run again after the fix: 0 mismatches.

**Tests.** `engine/test/harness.test.js` 6 of 6, `pairs.test.js` 3 of 3, the harness tests in `view.test.js` and `replay.test.js` pass. The whole Node suite: 118 of 118 in about 19 s. Python: the 26 earlier tests pass; the 20 that fail are U5's and U6's modules not yet written (unchanged). Phase 0's check script passes.

**Small sample runs (informal; the formal counts and fresh seeds are U6's).** Power for all of them: on AC ("AC attached; not charging", battery 80%), no thermal or performance warning recorded (`pmset -g therm`), checked before and after the timed runs.

| Harness | Run | Result |
|---|---|---|
| soundness (1.2a) | 20,022 decisions, 762 games (seed 5107) | 0 invalid; 3 unavailable refusals, 3 handled, 3 in the replay records; 88 s |
| soundness, planted `invalid` (1.2e) | 2,017 decisions | 87 invalid choices counted (caught) |
| completeness (1.2b) | 1,500 points, 3,086,073 strings tried (seed 9001), after the fix | 0 mismatches (123 preview, 1,167 turn, 210 forced-switch points); 54 options refused for an unshown reason and correctly on the list; 150 points re-checked with one fresh copy per string: 0 disagreements; 159 s |
| completeness, planted `drop` / `extra` (1.2e) | 300 points each | 300 of 300 / 274 of 300 points flagged (an `extra` needs an invalid string, and at team preview every one of the 360 strings is accepted) |
| leak (1.2d) | 200 pairs (67 spread, 67 seed, 66 pending) | 200 of 200 identical lists; 6 candidates skipped (player data not byte-identical) |
| leak, planted `peek` (1.2e) | 30 pairs | 30 of 30 lists differ (caught) |
| views (1.3a, 1.3c) | 300 games | nature absent, own sheet unchanged, sheet fields equal the true team (compared exactly), view equal to Showdown's channel cut, own requests only: 300 of 300 each |
| views pairs (1.3b) | 200 pairs (67 nature, 67 Stat Points, 66 both) | 200 of 200 byte-identical at team preview |
| views pairs, planted `nofilter` | 30 pairs | 10 of 30 identical: all 20 pairs whose natures differ are caught; the 10 Stat-Points-only pairs stay identical, as they should |
| replays (1.4a) | 200 games + 5 games with a refused choice (7 refusals) | 205 of 205 identical in-process and after a restart (one new Node process replaying all records); every outcome matched |
| games, random vs random (1.1a, 1.1c, 1.8b) | 10,000 games, 8 worker processes (seed 990001) | 10,000 finished, 0 crashes, 0 hangs, 0 invalid, 34 unavailable handled; format id read back as gen9championsvgc2026regmd in 10,000 of 10,000; 0 draws (draw rate 0%, cap rate 0%); mean 10.5 turns, longest 80; p1 won 4,991 and p2 5,009 (no seat advantage); 128 s |
| games, random vs random (1.6d, 1.6f) | 21 runs of 1,000 games (500 pairs) on different seeds | A's rate 45.8%-54.2%; **2 of 21 runs fell outside 50% ± 4%** (45.8%, 54.2%); half difference 0.4-8.0 points, **5 of 21 runs above 4 points** |
| games, max-damage vs random (1.6e, 1.6f) | 11 runs of 1,000 games | max-damage won 98.3%-99.3%; half difference at most 1.6 points; 0 calculator errors |
| games self-test | planted `hang` (3 s watchdog), `crash`, `exit` | each caught: 1 hang / 1 crash / 1 crash with the worker replaced; the other games finished |

**For U6 and the independent reviewer: random vs random can fail 1.6d and 1.6f by chance.** The sample runs above agree with the flag already in decisions.md (row "Check 1.6f reading"): with nothing wrong, about 1 random-vs-random run in 4 has halves more than 4 points apart, and about 1 in 10 lands outside 50% ± 4%. The halves are "A with the pair's first team" against "A with its second team", so team strength pushes them in opposite directions and widens the gap. The pass marks are unchanged. If a formal run fails one of these, the plan's failure rule applies (an independent reviewer classifies it; a chance failure may be re-run).

**For U6: options to use in the formal runs.** `completeness.run` re-checks every 10th point with fresh copies by default (`copyCheckDisagreements` must be 0). `replays.run({withRefusals})` adds games that contain refused choices (the 200 random games alone may have none). `games.run({records})` writes every record for 1.4b, and `games.run({spreadsModule})` gives the max-damage bot U5's spread provider. The games harness reports `formatChecked`, `drawRate` and `capRate` directly.

### Build unit U5 (pool rebuild, compact stats table, results and draw alert), 2026-12-14

**What was built.**
- `engine/tools/species_forms.js`: reads Showdown's own form data for a list of names (same record shape as Phase 0's script). `vespasian/pool/forms.py` calls it.
- `vespasian/pool/stats.py`: reads Phase 0's 280 checksums from the appendix of verification/phase-0.md, downloads the files, and compares every checksum.
- `vespasian/pool/frozen.py`: reads Phase 0's frozen pool list (the B4 table of the decision report).
- `vespasian/pool/rule_a.py` and `rule_b.py`: the two pool scripts, written separately. A ranks from the usage summary tables; B ranks from the detailed "chaos" files. Neither imports the other or Phase 0's script (a test checks this).
- `vespasian/pool/check.py`: the C13 rule check (1.9c). `vespasian/pool/table.py`: the compact stats table and its check. `vespasian/pool/run.py`: runs 1.9a-d and the table check on the real data in order, for `verify phase-1`.
- `vespasian/results.py`: game scores (win 1, loss 0, tie or turn cap 0.5 each) and the draw-rate alert, which writes a file and never stops anything (1.8c).
- `engine/src/spreads.js`: the max-damage bot's spread provider, reading the stats table (the rule in point 6 of the tie-breaks above).

**Tests.** test_pool (7), test_stats_table (2) and test_results (5) pass. Added (no test changed): `tests/phase1/test_stats_table_data.py` (2 tests that keep guarding the committed table after the raw files are gone) and `engine/test/spreads.test.js` (3 tests).

**A run on the real data (not the formal run; U6 repeats it in `verify phase-1`).** The Mac was on mains power (battery 80%).

| Check | Result |
|---|---|
| 1.9a | All 280 files downloaded again (323,338,296 bytes); **280 of 280 checksums equal Phase 0's**, 0 mismatched, 0 missing |
| 1.9b | Both scripts give the same 100 entries in the same order with the same team appearances. Their usage figures differ by at most 0.005 points, because the chaos files leave out names under about 0.01% usage |
| 1.9c | Both lists: 100 entries, 0 Mega entries, 0 cosmetic or gender-form entries, every entry and every folded name checked against Showdown's form data with no problem; the 100th entry, Toxtricity, has 14,521 team appearances (floor 2,000) |
| 1.9d | Both lists equal Phase 0's frozen list entry for entry, in order, with the same team appearances and the same folded names; usage differs from the report's rounded figures by at most 0.0005 points |
| table | 151 rows (100 pool entries + 51 Megas beside their bases), all 151 recomputed from the raw files with 0 mismatches; 6 source checksums recorded; 633,124 spreads, 9,421 moves, 5,156 items, 330 abilities, 50,811 teammate values; 10.5 MB |

**One thing found in the data.** The chaos files' own "Raw count" is not the summary table's Raw column: it is about 11-12% higher (Rillaboom in 2026-11: 671,913 against 603,246). decisions.md fixes the team-appearance count as the Raw column, so script B reads that one column from the summary table and takes everything else from the chaos files. Logged in decisions.md.

**The spread provider in a sample.** 200 games of max-damage against random with the provider: the bot won 199. Its fallbacks to the default spread fell from 1,709 (no provider) to 993. The rest are opponents outside the pool, since Phase 1's teams come from Showdown's random generator.

**Left for U6.** The 280 downloaded files are still in `runs/phase-1/stats/` (git-ignored), so the formal 1.9a run can check them. If U6 wants a fresh download in the formal run, it should delete that folder first; `download()` skips files that are already present and correct. `data/stats-table.json.gz` is written and is the file to commit. The formal 1.6c and 1.6e runs should use the provider: `botpairs.run({..., spreads: require('engine/src/spreads').spreads})` and `games.run({spreadsModule: 'engine/src/spreads.js'})`.

### Build unit U6 (the `verify` entry point), 2026-12-14: what was built and a smoke run

**Built.**
- `vespasian/verify/thresholds.py`: every Phase 1 pass mark in one place. `tests/phase1/test_thresholds.py` pins each one to the plan's value, so changing a mark fails the fast suite. *(Correction at the close review: when this was written the test left out about twenty values, such as 1.8b's 10,000 games and 1.5c's 3 faults; none had been changed. Since 2026-12-15 it pins every value, and a second test fails if a mark is added without being pinned.)*
- `vespasian/verify/phase1.py` and `__main__.py`: `python -m vespasian.verify phase-1` runs every check at its formal count and writes `runs/phase-1/verify.json` (options in "Commands" above). For each check the file holds: its status (pass, fail, error or not run), the measured values, the pass mark, the counts, the seeds, power and heat snapshots, start and end times, and where any files went.
- `vespasian/verify/fast.py`: `verify fast` runs the fast suite (pytest, `node --test engine/test`, Phase 0's check script), writes `runs/phase-1/fast.json` and reports the time against the 5-minute target.
- New harness entry points for checks that until now had only fast tests: `engine/src/harness/items.js` (1.1d), `randomchi.js` (1.6a), `purity.js` (1.2f) and `pins.js` (1.1b). `harness/botpairs.js` got a `--spreadsModule` option, so the formal 1.6c pairs use the production spread provider.
- How each check is run, and the readings chosen for 1.7a and 1.7b, are logged in decisions.md under "Made during build" (rows marked U6).

**Readings to note before the formal run** (the pass marks themselves are unchanged):
- **1.7a.** "Sustained for 20 minutes" passes only if two figures are both at least 4,079.6 decisions/s: the mean over the whole 20 minutes, and the mean of its last 5 minutes. The last-5-minute mean is the same kind of figure S₀ was. The slowest minute is reported beside them.
- **1.7b.** Memory growth passes only if two figures are both under 5%: the end-versus-start growth over at least the last 15 minutes, and a straight-line trend fitted to every sample in that window.
  - This is the stricter of the two figures U2 reported.
  - The 60-second smoke run below showed why it matters: memory was still climbing after a 10-second warm-up, giving +11.9% end-versus-start against +4.1% for the trend. In the formal run the 15-minute window starts 5 minutes into the measured window (6 minutes after the warm-up began).
- **Before 1.7.** The throughput run is made first, after a 10-minute idle, the same way Phase 0 measured S₀.

**Smoke run (`verify phase-1 --fast`, small counts; not the formal run).** Every check ran end to end and wrote its result. The Mac was on mains power (battery 80%) and its thermal state stayed "nominal".
- **35 checks passed.**
- **`exit` was not run.** It only runs after cleanup.
- **Two checks failed. Neither failure is a fault in the code:**
  - **1.6f:** at 50 games per half, random vs random had halves of 52% and 40%. With so few games that happens by chance, and a re-run with another seed passed.
  - **1.7b:** the 60-second run's end-versus-start memory figure (above).

The fast suite passes: 48 Python tests (about 36 s), 121 Node tests (about 21 s) and Phase 0's check script, **56 s in all** (target 300 s). The smoke data was deleted. The 280 stats files are still in `runs/phase-1/stats/`; the formal 1.9a run deletes them and downloads them again.

**Expected length of the formal run:** about 1.5 to 2 hours. The 10-minute idle and the 21-minute throughput run come first. The longest of the rest are completeness (about 9 minutes, judging from U4's sample), soundness (about 4 minutes), 1,000 view games, the stats download and the ten kill trials.

## Build units

The work is split into six units, built one at a time in this order (each lists the checks and test files it must make pass):

| Unit | What it builds | Checks | Tests it must make pass |
|---|---|---|---|
| U1 Engine core and legal actions | `engine/src/` config, format, teams, actions, game, decide, view, bots/random, stats, replay | 1.1b, 1.1c, 1.1d, 1.2c, 1.2f, 1.4b, 1.6a, 1.8a (and 1.3a-c, 1.4a at unit level) | format, teams, actions, scenarios, game, view*, replay*, turncap, bots_random (`*` except the harness test) |
| U2 Bridge, worker and throughput | `engine/src/protocol.js`, `worker.js`; `vespasian/` config, envlog, bridge/*, bench/throughput | 1.5a, 1.5b, 1.5c, 1.7a, 1.7b, 1.7c (small runs) | protocol.test.js; test_config, test_envlog, test_protocol, test_bridge, test_throughput |
| U3 Max-damage bot | `engine/src/tracker.js`, `bots/maxdamage.js` (Smogon's calculator), `harness/botpairs.js`; the tie-breaks section of this report | 1.6b, 1.6c, 1.6g | bots_maxdamage, maxdamage_fixture |
| U4 Correctness harnesses and game runs | `engine/src/harness/` soundness, completeness, leak, views, replays, games; `pairs.js` | 1.1a, 1.2a, 1.2b, 1.2d, 1.2e, 1.3a-c, 1.4a, 1.6d-f, 1.8b (small runs) | harness, pairs, and the harness tests in view and replay |
| U5 Pool, stats table, results | `engine/tools/species_forms.js`; `vespasian/pool/*`, `vespasian/results.py`; the bot's spread provider from the stats table | 1.9a-d, table, 1.8c | test_pool, test_stats_table, test_results |
| U6 Verify entry point, formal runs, report, cleanup | `vespasian/verify/*` (thresholds, phase1, fast); runs every check at its formal count; fills this report; deletes `runs/phase-1/` | every check at its formal count; reg, exit | test_thresholds, test_verify_cli; the whole fast suite |

## Small decisions made

Logged in decisions.md under "Made during build" (rows starting "Phase 1").

**Clear-cut calls made by the workflow at the close review (flagged, per the plan's rule "Clear-cut calls are the workflow's"; each logged in decisions.md):**
- Every pass mark is now pinned by `tests/phase1/test_thresholds.py` (row "Phase 1 close: every pass mark pinned"). No value changed.
- Check 1.2c also requires each named scenario to be among the passing tests (row "Phase 1 close: 1.2c checks each named scenario"). Re-run: pass.
- Turn-cap case 4 must record an engine tie on turn 150 as a tie (row "Phase 1 close: turn-cap case 4 recorded as a tie"). Re-run of 1.8a: pass.
All three only add checks; none removes or loosens one.

## Time taken and attempts used

| What | When (UTC) | How long |
|---|---|---|
| Phase 1 start (after the commit `e2eabcc` that closed Phase 0's review) | 2026-12-14 11:23 | |
| Building units U1-U6, with their tests and sample runs | 11:23 - 14:42 | about 3 h 20 min |
| Formal run of every check (`verify phase-1`, run seed 944867619) | 14:42:49 - 15:51:30 | 1 h 9 min (of which the 10-minute idle and the 21-minute throughput run) |
| Report filled in; stopped to ask about the 1.7 battery run | 15:51 - 15:56 | |
| Waiting for the user's answer | 15:56 - 19:26 | about 3 h 30 min |
| Close: parked work brought onto `main`, close review fixes, re-runs of 1.2c and 1.8a, fast suite, commit, cleanup, exit check | 19:26 - 19:38 | about 12 min |
| **Whole phase** | 11:23 - 19:38 | **about 8 h 15 min**, of which about 3 h 30 min waiting for the user |

**Attempts used: 0 of 3 on every check.** No check had a real failure in a formal run. The only failures seen were in the small-count smoke run (`verify phase-1 --fast`): 1.6f by chance at 50 games a half and 1.7b from a 60-second run's memory swing (both explained in "Build unit U6"); a smoke run is not a formal run and uses no attempt. `exit` was "not run" in the formal run on purpose (it can only run after cleanup); the independent reviewer classed that as flaky, no attempt used. The close-review re-runs of 1.2c and 1.8a were after tightening the checks, not after failures, and both passed first time.

## Downloads

`pytest` was added to the project's own `.venv` as a development dependency (uv, pre-approved). U5 downloaded the 280 pinned stats files again from `smogon.com/stats` (pre-approved; 323 MB) into `runs/phase-1/stats/`; all 280 checksums equal Phase 0's. They are deleted with `runs/phase-1/` at cleanup. Kept: `data/stats-table.json.gz` (the named exception, 10.5 MB).

**Python itself was not downloaded.** The project's `.venv` is built on Homebrew's Python 3.15.3 (`/opt/homebrew/opt/python@3.15`), which was already on the Mac before the workflow started; the workflow did not install it, and nothing was installed into `.cache/uv-python` (that folder does not exist). uv's package cache is in `.cache/uv`, the pnpm store in `.pnpm-store`; both are git-ignored, as are `.venv` and `node_modules`.

## 1.7: power history

The plan asks that every timing number say whether it was taken on mains or on battery, and Phase 0 treated runs on battery as not valid for timing (phase-0.md, row 0.10: re-run, no attempt used). The logs of the formal 1.7 run (the check's log, one `pmset -g batt` and thermal reading a minute, and the run's own log, one every 30 seconds) show:

| Time (UTC, 2026-12-14) | What happened |
|---|---|
| 14:42:49 - 14:52:49 | 10-minute cool-down before the run: on mains ("AC attached; not charging", 80%), heat "nominal". |
| 14:52:49 - 14:53:52 | 1-minute warm-up, still on mains. |
| 14:53:53 | The 20-minute counted window starts. |
| between 14:55:50 and 14:56:20 | **Mains lost**, 2-2.5 minutes into the counted window. The run's own 30-second log reads "AC Power" at 14:55:49.9 and "Battery Power" at 14:56:19.9. From here the Mac ran on battery ("discharging"). |
| 15:01:49 | Heat went from "nominal" to "fair" and stayed there. (Two logs: the check's 1-minute log, which also covers the cool-down, has 14 of 33 readings "fair"; the run's own 30-second log, which covers only the warm-up and the run, has 27 of 44 "fair" and 17 "nominal".) |
| 15:13:53 | Run ended on battery at 71%. |

Speed per minute held between about 4,430 and 4,730 decisions/s for minutes 2-18, then dropped to 4,292.6 (minute 19) and 4,111.7 (minute 20), against a pass mark of 4,079.6. The run passed, and running on battery and warmer can only have slowed it, so 0.78 × S₀ is if anything an underestimate. Under Phase 0's rule (runs on battery don't count for timing), this run would have to be repeated on mains. The user was asked and chose to **accept the battery run as it is, flagged as taken on battery** (2026-12-15; decisions.md, row "1.7 battery run accepted"). It was not re-run, and no threshold or code was changed.

The Mac was still on battery at 15:55 UTC ("discharging", 60%) when the run stopped to ask.

## Progress reviews

(Written every 4 hours of the phase and after each failed attempt.)

**2026-12-14, 15:55 UTC — after the formal run (fix round 1).**
- *Passed:* 37 of 38 checks in the formal run (all except `exit`). The whole fast suite passes again (48 Python tests, 121 Node tests, Phase 0's check script; 55.0 s, target 300 s).
- *Failed:* nothing failed. `exit` was "not run" on purpose: it checks that `runs/phase-1/` is gone and `git status` is clean, which can only be true after this report and the code are committed and `runs/phase-1/` is deleted. The independent reviewer marked it "flaky" (no attempt used) and confirmed the check itself is right; it was not changed.
- *Changed:* no code, test or threshold. This report now has every measured value, the 1.7 power history, and a note that Python came from Homebrew and was not downloaded.
- *Open items:* (1) re-run 1.7a-c on mains (blocked: the Mac is on battery); (2) then commit, delete `runs/phase-1/` and run `verify phase-1 --exit-check`. This round's task said to commit nothing, so (2) was not done and `runs/phase-1/` was kept (the plan's order is: commit, then delete, then check).
- *Did the last open item move?* Partly: the report is now filled in. The 1.7 mains re-run did not move because there was no mains power.

**2026-12-15 — close** (2026-12-14 19:26 UTC onwards; 2026-12-15 local time).
- *Decision:* the user accepted the 1.7a-c battery run as it is, flagged as on battery (option (b) of the stop-and-ask). No re-run.
- *Brought in:* the parked work (branch `wip/phase-1`) was brought onto `main`; the stop-and-ask file `phase-1-QUESTION.md` was folded into this report and deleted.
- *Close review.* An independent checker read this report against `verify.json` and the plan and found ten problems. All were fixed:
  1. The report said `runs/phase-1/` was deleted and `exit` had passed before either had happened. Reworded; `exit` was then actually run after the commit and the deletion (below).
  2. Wrong check count: there are 38 checks, not 37. The formal run passed 37 of 38 (`exit` not run).
  3. The 1.1d item list was only in `verify.json`. Now in row 1.1d.
  4. The 1.6a chi-square values were only in `verify.json`. Now in row 1.6a.
  5. The U1 test fixes had no recorded review. The checker's review (all four valid, nothing narrowed) is now under "Test fixes made while writing the code". Its nit on turn-cap case 4 was fixed by adding a stricter assertion; 1.8a re-run at formal count: pass.
  6. The pin test did not pin every pass mark, though the report said so. It now pins every value in `thresholds.py`, and a new test fails if one is left out. No value changed (all already equalled the plan).
  7. Time taken and attempts used were missing. Now in "Time taken and attempts used".
  8. The 1.7 power history said mains was lost "about 3 minutes" in. The run's own 30-second log puts it at 2-2.5 minutes. Corrected, and the two heat logs are told apart.
  9. The `reg` row left out the 58.0 s fast-suite run of 19:25 UTC. Added, with the close run.
  10. 1.2c's note said "14 tests" (13 ran), and the check counted tests without checking each named scenario was there. Both fixed; 1.2c re-run at formal count: pass, 12 of 12 scenarios covered.
- *Re-runs at formal counts:* 1.2c and 1.8a, 2026-12-14 19:33 UTC (run seed 2140705283, on mains, heat "nominal"): both pass. After them, `verify.json` read 37 passed and `exit` not run. 1.7 was not re-run (the user's decision).
- *Fast suite:* the whole fast suite passes in 58.2 s (19:33:57-19:34:56 UTC; 49 Python tests, 121 Node tests, Phase 0's check script; on mains), and again in 55.6 s (19:36:22-19:37:17 UTC) after the last edits to this report. Target 300 s.
- *Processes:* no process started by Phase 1 was still running at the close (checked: no Showdown worker or `vespasian` process).
- *Committed:* "Phase 1: report checked, ready to close" on `main`. Nothing was pushed.
- *Cleanup and exit check:* `runs/phase-1/` (game logs, benchmark output, `verify.json`, `fast.json` and the 280 raw stats files) was deleted after that commit. `verify phase-1 --exit-check` then **passed** at 19:37:34 UTC: `runs/phase-1/` gone, `git status` clean, stats table kept (on mains, heat "nominal"). With it, **38 of 38 checks pass.** The exit result was then written into this report and committed as "Phase 1: exit check passed".
- *Kept:* `data/stats-table.json.gz` (the compact stats table, checked against the raw files before they were deleted), the pinned Showdown install (`node_modules`), `.venv` and the project caches.
