<!-- GO / STOP: pending. The first line is set when the full report is assembled. It must read STOP (waiting for the user) at least until the user answers B2 (0.4 open team sheets, inconclusive: real difference from decisions.md), whatever 0.2's A3 sufficiency test shows. -->

# Phase 0 decision report

> **Partial draft.** So far only the open-team-sheet part of B2 (investigation 0.4), its entry under "Contradicts decisions.md", and the 0.5 row of the "numbers frozen for later phases" table (with what later steps take from 0.5) are filled in. The other B sections, the 0.3 mechanic data for B2, and the rest of the frozen-numbers table are added when the report is assembled. Full detail: `runs/phase-0/results/0.4.md` and `runs/phase-0/results/0.5.md` (copied in here before `runs/phase-0/` is deleted; `runs/phase-0/` must be kept until the 0.1-0.5 result files are copied into docs).

## B2. Battle mechanic and open-team-sheet fidelity

### Mechanic (from 0.3)
_To be filled in from investigation 0.3._

### Open team sheets (from 0.4)

**Status: inconclusive: real difference from decisions.md.** Trust check FAIL on one part (nature shown). All 3 attempts used: attempt 1 ran the capture and comparison; attempts 2 and 3 diagnosed the failure from the stored data and the engine source without re-running, because the cause is fixed code and a re-run gives the same result. The check was not changed.

**Phase 0 stops here for the user: decision B2 (a) or (b) below is needed before Phase 1 checks 1.3 and 4.15 can be written.**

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

Trust check ("every revealed field matches the true team; spread fields are absent"):

| Part | Measured | Result |
|---|---|---|
| Revealed fields match the true team | 0 mismatches in 2,880 | PASS |
| Stat Points absent | 2,880 / 2,880 absent | PASS |
| IVs absent | 2,880 / 2,880 absent | PASS |
| Nature absent | **present 2,880 / 2,880** | **FAIL** |

Cause: `Battle.showOpenTeamSheets()` in `node_modules/pokemon-showdown/sim/battle.ts`, line 3270, verbatim:

```ts
					nature: this.format.mod.startsWith('champions') ? set.nature : '',
```

In the same object, `evs` and `ivs` are set to `null` (lines 3272-3273). So every Champions format always shows nature and never shows Stat Points or IVs. This is not flaky, environmental, or a harness bug: it held in 2 formats x 2 enabling routes x 3 streams, the harness's own parser agrees with Showdown's `Teams.unpack` on 960 / 960 sets, and the control run (rule alone) shows 0 `showteam` lines. The check was not loosened: a Champions spread is Stat Points + nature, and Smogon's usage stats also define a spread as `Nature:EVs`.

**Options**

- **(a) Use Showdown's sheet as-is, so opponents' natures are known.** Nothing to build, and it matches Showdown's own Champions open-sheet play. It contradicts decisions.md ("Stat spreads stay hidden"), and nature is a strong hint about a set (for example speed ties). *If accepted:* decisions.md is updated **first** to say nature is shown. Only after that may Phase 1 check 1.3 and Phase 4 check 4.15 treat nature as revealed.
- **(b) Add a filter in the bridge that drops nature from the opponent's `|showteam|` entry only.** The encoder's existing known/unknown marker then reads "unknown" for the opponent's nature. The player's own set is untouched. This matches decisions.md as written. *If accepted:* check 1.3 (open-sheet fields match the true team; byte-identical data at team preview across games that differ only in the hidden spread) and check 4.15 count nature as hidden. Pairs that differ only in the opponent's nature must then encode identically.
- **Recommendation: (b).** It keeps the agreed rule, it is cheap, and it was shown to be feasible (below). It also keeps the open-sheet model closer to the closed-sheet setup decisions.md plans to continue into. Pick (a) only to match Showdown's Champions open-sheet ladder exactly.
- A check is never relaxed without the recorded decision.

Feasibility of (b) (supplementary; it does not change the FAIL above). The filter was applied to all 160 opponent sheets (960 sets) from the stored games: clear the nature field, repack. Other packed fields changed: 0 / 960. Keys other than `nature` that differ after Showdown's own `Teams.unpack`: 0 of 960. Nature-only pairs (every nature changed) byte-identical to the original after filtering: 160 / 160 (all 160 differed before). Own sheets modified: 0 of 160.

**Engine notes carried to Phase 1 (unchanged)**
- Sheets need either `>show-openteamsheets` sent before team preview, or the custom rules `@@@!Open Team Sheets,Force Open Team Sheets`.
- The battle must be given the TeamValidator-processed teams. Otherwise `Adjust Level = 50` is not applied and a leftover tera type appears on the sheet.
- Sheets also go to spectators.

## Numbers frozen for later phases

_Draft: only the 0.5 entry is filled in. The other rows (pinned commit, stats month and cutoff, format id, pool list, operating point, workers/transport/PPO passes, fact code path, S₀, E₀, L₀, F, decisions per game) are added when the report is assembled._

| Item | Value | Status | Measured under |
|---|---|---|---|
| 0.5 Real simulator speed (B5) | No frozen value. Best-ranked configuration, information only: direct calls on the battle object, 8 workers (6,815 decisions/s random-vs-random, 3 x 60 s mean; window 1 7,398) | **INCONCLUSIVE** (plan, Phase 0 "If it can't finish"): throughput at 4 or more workers falls 12.7-14.9% from window 1 to window 3 in every attempt (clock or thermal throttling on a fanless M1 under all-core load); attempts repeat within 1.5%; 9 of 20 cells pass | Reg M-C (`gen9championsvgc2026regmc`) |

What later steps take from the inconclusive 0.5 (each logs this caveat in its own result):
- **0.6** runs the configuration that ranked fastest in every 0.5 attempt: **direct mode, 8 workers**.
- **0.10** uses **8 and 6** as its "two fastest worker counts from 0.5".
- **S₀** comes only from 0.6's sustained minutes 26-30, never from 0.5. 0.6 measures directly the decline 0.5 found.
- **Decisions per game** is a frozen-table row. 0.5 measured 25.7 (random-vs-random) and 16.3 (max-damage-vs-random), but as information only, from a failed trust check. Where the frozen figure comes from is settled when the table is assembled.

Stop-rule reading for 0.5: the Phase 0 rule (implementation-plan.md line 259) does not list 0.5 among the investigations whose inconclusive result stops the workflow, so the build continues. The general A1 rule (line 34, case 3) read alone would stop it. `docs/verification/phase-0-FAILED.md` sets out the workflow's reading and the user's options: (a) better cooling and a re-run; (b) a plan change so 0.5 measures from equilibrium; (c) accept 0.5 as burst figures. (b) and (c) change what the check measures, so they are user decisions.

## Carried into Phase 1

- **Known invalid-choice cases for C1 and check 1.1** (found in 0.5's ~2.1 million throwaway-bot games; each replays exactly from its seed):
  1. A max-damage bot sent a targeted status move with no target: `Helping Hand needs a target` (ally fainted), seed `sodium,d2f84815…` game 1581.
  2. The same bug: `Thunder Wave needs a target`, seed `sodium,55fa9e4e…` game 7625.
  3. Showdown's RandomPlayerAI on a mid-turn Emergency Exit `forceSwitch: [true, false]`: `Can't switch: The Pokémon in slot 4 can only switch in once`. Showdown labels it **Invalid**, not Unavailable, so it counts against check 1.1's "0 invalid choices" unless the action list excludes it.

## Phase 0 time cap

About **7.2 h of Phase 0's 10 h cap** were used when the 0.5 re-runs ended (06:11 on 2026-12-14; Phase 0 started about 23:07 on 2026-12-13). **0.6, 0.7, 0.8, 0.10 and 0.11** are still to run in the 2.8 h left; 0.6 alone takes about 70 min and 0.10 about 75 min (4 x 15 min plus 3 x 5 min cool-downs). That is probably not enough. Using up the cap is a stop under the plan's line 34, case (3).

## Contradicts decisions.md or architecture.md

- **Open team sheets show the opponent's nature (0.4, B2).** decisions.md says open sheets show species, items, abilities, moves and the mechanic, and that "Stat spreads stay hidden". In every Champions format, Showdown's sheet also shows nature (2,880 / 2,880), which is half of a Champions spread. Stat Points and IVs are hidden as agreed. The user chooses B2 (a) or (b) above; Phase 0 stops for the user until then. Recommendation: (b), a bridge filter on the opponent's sheet.
