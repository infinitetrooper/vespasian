# Phase 4 verification report: team generator, dictionary and full observation encoder (closed-sheet ready)

Branch `wip/phase-4`, worktree `.cache/worktrees/p4`. This document is the plan for Phase 4 (loop steps 1-3) and, later, its report.

## How this phase is being built (read this first)

- **It is built alongside Phase 3's formal run.** The user decided on 2026-12-16 ("Yes, start Phase 4") that Phase 4's build starts while Phase 3's formal checks run in the main checkout. Phase 3's formal run uses all 8 cores for about a day, so:
  - all Phase 4 work happens in its own git worktree (`.cache/worktrees/p4`, branch `wip/phase-4`) and never touches the main checkout;
  - every test or run uses **at most 2 processes** (`node --test --test-concurrency=2`, pytest without parallel workers, `cargo -j 2`);
  - before any command that uses more than a few seconds of CPU, the build checks that Phase 3's speed check (3.7) is not running (`pgrep -fl "throughput|vespasian.bench"`), and waits if it is, because 3.7 must have the machine to itself;
  - **no formal Phase 4 check runs now, and neither does the 4.16 speed check.** Development runs use small counts on development seeds only. Every formal check, at its full count on fresh seeds, and 4.16 run **after Phase 3 has committed**, when this branch has been merged into `main`.
- **Speed floor.** 4.16 uses the same floor as 3.7: **F = 800** decisions per second, measured starting cool (the user's decision of 2026-12-16, "Speed floor F lowered to 800, measured cool", which replaced 978). `vespasian/config.py` holds it; every Phase 4 check reads it from there. (The workflow's task text for this build still said 978; the user's later decision wins.)
- **Development seeds** are registered by appending `{"run_seed": N, "purpose": "...", "time": <unix>}` to the main checkout's `runs/phase-4/seeds-dev.jsonl`, so the formal run, which will run from the main checkout, never reuses them.
- **Model per step** (user decision 2026-12-15): Opus builds everything where a bug would be silent (the generator's rules 4.3 and 4.4, the encoder and its tests 4.8, 4.11, 4.14, 4.15, 4.25, and 4.18 if the calculator changes); Sonnet does the mechanical work (the exposure table 4.27, seed and split tests) and runs formal checks without fixing anything.

## What this phase is for (in plain English)

Phase 4 builds the three things that turn a battle into numbers the model can learn from, and proves each is right:

1. **The team generator.** Every training game needs two teams. 70% of teams come from Showdown's own random-doubles team builder (limited to our 100-Pokémon pool, with the stat spreads swapped for ones real players use), and 30% from 100 hand-made "archetype" teams that Sonnet wrote. One in ten Pokémon gets an unusual spread so the model never assumes every opponent is standard. If the teams were illegal or nonsensical, the model would learn a fake game.
2. **The dictionary and description vectors.** Every Pokémon, move, item and ability has a permanent ID number with spare room for the future, its properties copied straight from Showdown, and a 1,024-number "description vector" made once from Showdown's text. (Already built early; its formal checks run here.)
3. **The observation encoder.** Each decision is turned into a fixed-shape set of numbers: 12 Pokémon "tokens", a field token, the fact calculator's facts, the last 2 turns of history, and the inputs for each option the player can choose. It is built so that closed team sheets can be switched on later without changing the shape: every detail about the opponent has a "known / unknown" marker, and a revealed-so-far record says what the opponent has shown. Encoder bugs are silent (the model just learns worse), so this phase tests the encoder very hard: hand-written expected values, leak tests (two positions that differ only in something the player can't see must encode identically), and a speed check.

## Goals (copied from implementation-plan.md, Phase 4)

**Risk retired:** (a) generated teams are illegal, repetitive or senseless, so self-play learns a fake metagame; (b) encoder bugs, which are silent; (c) an input layout that can't accept closed team sheets, a new regulation or new data later, which decisions.md says must be right from day one.

**Depends on:** Phases 1 and 3; B1–B4; A4; C5, C7, C13–C15, C17.

### Team generator [C15] (plan text)

Each team is drawn from one of two sources. **The 70/30 split is drawn per team:** every team, for either seat, is drawn independently, 70% from the random part and 30% from the archetype part. **[C15]** words the split per game; this per-team reading is a workflow choice, logged and listed for the user (accepted by the user in C15a). It gives about 49% of games random against random, 42% mixed and 9% archetype against archetype.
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
| 4.5 Variety and coherence **[C15a]** | ≥ 99% of 100,000 **random-part** teams are distinct by their sets (archetype teams are excluded from this count). Average teammate affinity versus teams assembled at random from the same sets is **reported only**, not pass/fail. |
| 4.6 Repeatable | Same seed gives the same team, 1,000 of 1,000. |
| 4.17 The archetype teams exist as decided **[C15]** | The file holds exactly 100 distinct teams, each with an archetype label chosen by Sonnet; 0 species outside the pool; 100 of 100 pass the validator under Reg M-D rules; committed with its checksum. A team that fails the validator is sent back to be rewritten until 100 valid teams exist; the count of rewrites is in the report. |
| 4.18 Facts cover what the archetype teams carry | Every move, item and ability in the archetype file that has a damage- or speed-affecting handler is covered by a Phase 3 scenario or is on the 'not computed' list. Any that aren't get scenarios added. If only scenarios were added (the handler was already ported), Phase 3's scenario suite and coverage check are re-run at 100%. If the calculator's code had to change, **the whole Phase 3 suite is run again at its full formal counts** (standing rule; 3.21) before this phase passes **[B7 amended]**. The ≤ 1% rule of 3.12 still holds. |
| 4.19 Reduced-pool mode | With the pool cut to a given species list (used by 5.5 and 6.8): 0 species outside that list in 10,000 teams; the archetype part uses only archetype teams made entirely of listed species. If fewer than 10 archetype teams fit, the reduced-pool run uses the random part for every team. This is a workflow choice for these build-only runs, logged and listed for the user (see "Workflow readings of a decision"); it is not used on the full pool, where the 70/30 mix always applies. The report states how many archetype teams fit each reduced list and, if the random part was used alone, that the archetype part's first use in training is the full-pool check 5.10. |
| 4.20 Narrowing holds on the real generator **[C11]** | Check 3.11's never-rule-out test repeated on ≥ 2,000 games with teams from the finished generator (both parts): 100%. Run without Phase 3's reference cross-check (`refCheck` off: 3.11 proved it formally and this pass mark does not read it), on at most 4 processes (user decision 2026-12-20). |

### Dictionary and descriptions [C5, C14] (plan text)

| Goal | Verification (pass/fail) |
|---|---|
| 4.21 The dictionary covers all Champions data, with spare room **[C14]** | Every Pokémon (battle-different forms separately **[C13]**), move, item and ability in the pinned Showdown's Champions data (all of Reg M-D) has an ID: 0 missing (exhaustive). Each category has at least 20% spare slots. A regulation marker exists and always reads the training format. A generic mechanic field exists with Mega as its only live value. Training teams still use only the 100-Pokémon pool. |
| 4.22 Properties come straight from Showdown **[C5]** | Exhaustive comparison for every dictionary entry: Pokémon types and base stats; move type, power, accuracy, category, priority, target and the other encoded properties: 100% equal to Showdown's data. A Mega Stone's entry also carries the form it gives (types, stats, ability): 100%. |
| 4.23 Description vectors are built once and saved **[C5]** | Before building: `ollama list` shows `qwen3-embedding:0.6b` with id `ac6da0dfba84`; if it's missing or the id differs, the workflow stops and asks. Every dictionary move, item and ability has one vector of exactly 1,024 numbers, made from Showdown's own text description; a Mega Stone's text also names the form it gives. 0 non-finite values; 0 all-zero vectors. **Choice Band and Choice Specs are closer to each other than Choice Band and Leftovers** (cosine similarity). The table is saved in the project with a checksum, the model name and id, and the exact text embedded for each entry; loading it twice gives byte-identical data. Nothing calls Ollama after this check: training, evaluation and the test page read only the saved table (asserted and tested with Ollama stopped). |
| 4.24 Names can be hidden **[C5]** | Names are learned IDs kept alongside properties and vectors. In the configured share of training games (25% ± 1 point over 10,000 games; the 25% is the workflow's number, accepted by the user in C15a) every name ID in the input is replaced by the "name hidden" value for the whole game, while properties and description vectors stay (100% of masked games). Evaluation games never hide names (asserted). |

### Encoder (plan text)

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
| 4.16 Fast enough for the learner **[C18; F = 800, started cool, user decision 2026-12-16]** | Simulator + facts + encoder, sustained 10 minutes: ≥ **F** decisions per second (the same floor as 3.7), with the fact calculator in the state Phase 3 recorded (caching off, or the cache proven identical in 3.18). If the floor is missed here with caching off, caching may be added only through 3.18's identity check, run in full **[B7 amended]**. If it still can't be met, the workflow stops and asks; it never cuts facts or weakens a check. |
| 4.25 Counters and the last 2 turns **[C7]** | ≥ 30 scripted positions, 100%: turns left on weather, terrain, Trick Room, Tailwind and screens; Protect streak; first turn on the field; last move used by each Pokémon; move locks and their timers; and for each of the last 2 turns, each side's actions and targets, who moved first, and damage dealt as % of HP. Built from the player's view only: 200 pairs differing only in unobserved information encode identically. |
| 4.26 No position habits | Team slot order and move order are shuffled each game (test: all orders occur over 10,000 games); bench and move slots carry no position field (schema check). |
| 4.27 Training-exposure table for the test page **[C24]** | From the 100,000 teams: how often each dictionary entry (species, move, item, ability) appears. Saved as a small table in the project. Entries that never appear, and entries below 1 in 10,000 team slots ("rarely seen"; the workflow's number, accepted by the user in C15a), are flagged in it. |

**Tests to write first (plan):** validator batch test, split test, spread-membership test, archetype-file tests and seed test for the generator; dictionary and property comparisons; the Choice Band test; schema introspection tests (4.11, 4.26); scripted-position tests (4.8, 4.13, 4.25); property tests (4.9, 4.10, 4.12); leak tests (4.14, 4.15); benchmark (4.16).

**Proof-of-concept data:** 100,000 teams and about 4,000 games, 1–2 h. Writing the archetype teams and building the description vectors are one-off jobs.

**Exit criteria:** all rows pass; schema file committed with a version number. Plus, as for every phase: every earlier phase's fast tests pass (the whole fast suite, target under 5 minutes), `runs/phase-4/` is gone and `git status` is clean.

**Cleanup:** generated teams and encoded samples under `runs/phase-4/`. **Named exceptions (kept, all inputs the run needs, none of them generated results):** the archetype team file; the description-vector table; the dictionary; the training-exposure table; each with its checksum. (Also kept: the encoder schema file, which is code, not data.)

**If it can't pass:** blocking. There is no fallback generator: if the generator can't be built as C15 describes, the workflow stops and asks. The plan's named stop-and-ask cases for this phase: a pool species that can appear in neither generator part (4.3); the generator can't be built as C15 describes; 4.16's floor can't be met.

## What was already built early (branch `wip/phase-4-early`, merged into this branch)

While Phase 3 was still building, Phase 4's one-off jobs were built early in a separate worktree (user decision "Parallel work" (3), 2026-12-15). Details are in [phase-4-early.md](phase-4-early.md). In short:

| Row | What exists | Tests (already passing in development) |
|---|---|---|
| 4.17 | `data/archetype-teams.json` (+ `.sha256`): 100 teams, each with an archetype label chosen by Sonnet, all pool species, all passing the Reg M-D validator, placeholder spreads (Hardy, 0 Stat Points). Rewrite count 28 (all validator rejections in the writers' own checks; the gate rejected 0). Loader and checks: `engine/src/archetypes.js`; tools `engine/tools/archetype_brief.js`, `archetype_gate.js`. | `engine/test/archetypes.test.js` (16 tests) |
| 4.21 | `data/dictionary.json` (+ `.sha256`): species 400 live of 512 slots, moves 525/704, items 178/256, abilities 229/320, types 19/64, regulation and mechanic 1/8 each. Reserved IDs 0 none, 1 unknown, 2 name hidden. Builder `engine/tools/dict_build.js`; loader `vespasian/dictionary/`. | `engine/test/dictionary.test.js`, `tests/phase4/test_dictionary.py` |
| 4.22 | Every listed property of every entry copied from Showdown's Dex; Mega Stones carry the forms they give. | `engine/test/dictionary.test.js` |
| 4.23 | `data/desc-vectors.npy`, `.json`, `.sha256`: 932 vectors of 1,024 float32 numbers, each of length 1, from `qwen3-embedding:8b` (id `64b933495768`), built once (rebuilt 2026-12-16; it was `qwen3-embedding:0.6b`, see "Description vectors rebuilt with Qwen3-Embedding 8B" below); loader `vespasian/dictionary/vectors.py` has no network code. | `tests/phase4/test_desc_vectors.py` |

**Their formal checks still run in Phase 4's formal run** (on the merged code, from the main checkout, after Phase 3 commits), like every other row. Nothing Phase 4 builds now changes these files; the encoder only reads them.

## Every check

Each plan check is split into the parts `verify phase-4` runs and records separately (one row per part in `runs/phase-4/verify.json`). The wording of every part is the plan's; parts marked **Added** are this phase's additions (the plan allows adding checks, never removing or loosening them). "Run by": **verify** = `python -m vespasian.verify phase-4` at the formal count on fresh seeds; **fast** = also a small-count test in the fast suite (fast tests never replace the formal run; where a pass mark is a share with a ± band, the fast test checks the structure at 100% and the share only against a wide sanity band, and the real band is applied by the formal run at its full count). Every verify row records the run seed and the seeds derived from it, the counts, the pass mark, the power and heat readings (`pmset -g batt`, thermal state), and the start and end times.

| ID | Source | What is checked (pass mark) | Formal count | Run by | Tests (fast) | Measured | Result |
|---|---|---|---|---|---|---|---|
| 4.0a | Added | Frozen settings: every engine and timing run asserts format `gen9championsvgc2026regmd`, Showdown commit `24c80ee…`, 8 workers, TCP loopback, full-load operating point, F = 800 (a run asking for anything else is refused). | every run | verify | test_thresholds4 | | |
| 4.0b | Added | Fresh seeds: every formal run's seeds are derived from a fresh run seed recorded in verify.json; none is in the development-seed register (`runs/phase-4/seeds-dev.jsonl`), Phase 3's register, or among the fast tests' fixed seeds. | every formal run | verify | test_verify_cli4 | | |
| 4.0c | Added | Long runs are watched: every run longer than 5 minutes appended a progress line to `runs/phase-4/progress.jsonl` every 60 s, with no gap over 300 s. | every long run | verify | test_verify_cli4 | | |
| 4.1a | Plan 4.1 | 100,000 generated teams (the formal team set, both parts, 70/30 per team): 100% accepted by Showdown's validator built for `gen9championsvgc2026regmd`. Information: how many the Reg M-C validator would reject. | 100,000 teams | verify, fast | teamgen | | |
| 4.1b | Plan 4.1 | The generator's validator is built for the same format id the engine runs (equal to `engine/src/config.js` FORMAT_ID, the id 1.1 checks); the 1.1 fixture team holding an item banned only in Reg M-C is accepted by it. | 1 | verify, fast | teamgen | | |
| 4.2 | Plan 4.2 | 0 Pokémon outside the frozen pool list in the 100,000 teams. | 100,000 teams | verify, fast | teamgen | | |
| 4.3a | Plan 4.3a | Every species is inside the pool (0 outside). | 100,000 teams | verify, fast | teamgen | | |
| 4.3b | Plan 4.3b | Every spread that isn't an unusual one is a spread listed for that Pokémon in the pinned stats: its pool entry's row, or its Mega row when it holds a Mega Stone and the stats have that row (100%). | 100,000 teams | verify, fast | teamgen | | |
| 4.3c | Plan 4.3c | Every team passes the validator (100%; the same run as 4.1a, recorded separately). | 100,000 teams | verify | teamgen | | |
| 4.3d | Plan 4.3d | Random part 70% ± 1 point, archetype part 30% ± 1 point. Information: games in each pairing (random-random, mixed, archetype-archetype) when the teams are paired into games. | 100,000 teams | verify (fast: sanity band) | teamgen | | |
| 4.3e | Plan 4.3e | The archetype file is intact: checksum equals the committed one, exactly 100 teams, and every archetype team used has exactly the species, moves, items and abilities written in the file, with only spreads differing (100%). | every archetype team used | verify, fast | teamgen, archetypes | | |
| 4.3f | Plan 4.3f | Species equally likely in the random part: counting pool species that have a random-doubles set (all 100 at the pin), no species' share of the random part's team slots is below half or above twice the equal share. Information: chi-square against the equal share; per-species counts in each part; spread distribution against usage weights. **Added (reading 19, the user's item-clause decision):** 0 bad item replacements (each re-checked by the harness: a usage item of that Pokémon's row, not a Mega Stone, not held twice, an earlier teammate holds the item it replaced, no Choice item or Assault Vest with a status move, the guard) and 0 changed archetype teams. Information: share of random-part Pokémon whose item was replaced; item-clause fallbacks (teams drawn again). | 100,000 teams | verify | teamgen (pick weights; item clause) | Development only (5,000 teams, run seed 1827241735, 1 process): 0.63x to 1.27x of the equal share (lowest Mawile, Pyroar, Torkoal; highest Scizor, Maushold, Mamoswine); 4,905 of 20,838 random-part Pokémon (23.5%) had their item replaced; 0 bad replacements; 0 archetype teams changed; 164 item-clause fallbacks over 3,473 random-part teams (4.7%: Meganium 66, Pyroar 54, Mawile 44, whose usage rows hold no item but their Mega Stone). Under the old rule (drop and redraw) it was 0.48x to 2.40x. | |
| 4.3g | Plan 4.3g | Mega rule: the number of Mega Stone holders per team measured on 10,000 teams from Showdown's unmodified generator and written down as a rule; 100% of random-part teams obey it, and never more than one. | 10,000 + 100,000 teams | verify, fast | teamgen | | |
| 4.3h | Plan 4.3 (stop rule) | Every pool species can appear in at least one part (has a random-doubles set, or is in at least one archetype team). If not, the workflow stops and asks. At the pin all 100 have a set. | all 100 | verify, fast | teamgen | | |
| 4.4a | Plan 4.4 | Share of Pokémon with an unusual spread = 10% ± 1 point, in the random part and in the archetype part separately. | 100,000 teams | verify (fast: sanity band) | teamgen | | |
| 4.4b | Plan 4.4 | Every unusual spread has exactly 66 Stat Points, none in the attacking stat its moves don't use (nor in the other non-listed stat), a nature that doesn't lower the attacking stat it uses (100%), and is legal. | every unusual spread | verify, fast | teamgen | | |
| 4.5 | Plan 4.5 [C15a] | ≥ 99% of 100,000 random-part teams distinct by their sets (archetype teams excluded). Information only: average teammate affinity against teams assembled at random from the same sets. | 100,000 teams | verify, fast | teamgen | | |
| 4.6 | Plan 4.6 | Same seed gives the same team, 1,000 of 1,000 (team, source, archetype index and every spread). | 1,000 seeds | verify, fast | teamgen | | |
| 4.17 | Plan 4.17 | The archetype file: exactly 100 distinct teams, each with a Sonnet-chosen label, 0 species outside the pool, 100/100 pass the validator, committed with its checksum; rewrite count reported (28). | whole file | verify, fast | archetypes | | |
| 4.18 | Plan 4.18 | Every move, item and ability in the archetype file with a damage- or speed-affecting handler is in a Phase 3 scenario or on the 'not computed' list. If scenarios are added: Phase 3's scenario suite and coverage re-run at 100%; if the calculator's code changes: the whole Phase 3 suite at full formal counts. The ≤ 1% rule of 3.12 still holds. | whole file | verify, fast | teamgen_coverage | | |
| 4.19 | Plan 4.19 | Reduced-pool mode: 0 species outside the list in 10,000 teams; only archetype teams made entirely of listed species are used; fewer than 10 fit ⇒ every team from the random part. Reported: how many archetype teams fit each reduced list (top 25; top 25 minus the 3 held out for 5.9; the 6.8 list). | 10,000 teams per list | verify, fast | teamgen | | |
| 4.20 | Plan 4.20 | Check 3.11's never-rule-out test on ≥ 2,000 games with teams from the finished generator (both parts): 100%. Reference cross-check off; at most 4 processes. | 2,000 games | verify | gen_narrow | | |
| 4.21 | Plan 4.21 | Dictionary: 0 missing (exhaustive), ≥ 20% spare per category, regulation marker reads the training format, mechanic field with Mega only, pool entries resolve. | exhaustive | verify, fast | dictionary (Node, Python) | | |
| 4.22 | Plan 4.22 | Every listed property of every entry equals Showdown's data; Mega Stones carry the forms they give (100%). | exhaustive | verify, fast | dictionary | | |
| 4.23a | Plan 4.23 | The model and id the table was built with are `qwen3-embedding:8b` / `64b933495768` (recorded in the table; the build refused otherwise). User decision 2026-12-16; the plan text above still names the 0.6B model. | 1 | verify, fast | test_desc_vectors | | |
| 4.23b | Plan 4.23 | One vector of exactly 1,024 numbers per dictionary move, item and ability, from Showdown's text (Mega Stones name the forms they give); 0 non-finite; 0 all-zero. | all 932 | verify, fast | test_desc_vectors | | |
| 4.23c | Plan 4.23 | cos(Choice Band, Choice Specs) > cos(Choice Band, Leftovers). | 1 | verify, fast | test_desc_vectors | | |
| 4.23d | Plan 4.23 | Saved with a checksum, model name and id and the exact text per entry; loading twice gives byte-identical data. | 1 | verify, fast | test_desc_vectors | | |
| 4.23e | Plan 4.23 | Nothing calls Ollama: the loader and the encoder load and encode in a process where every network connection is refused and `OLLAMA_HOST` points at a dead port; the package has no network code and never imports the builder. | 1 process | verify, fast | test_desc_vectors, test_names | | |
| 4.24a | Plan 4.24 | Training games hide names in 25% ± 1 point of 10,000 games. | 10,000 games | verify (fast: sanity band) | test_names | | |
| 4.24b | Plan 4.24 | In 100% of masked games every name ID in every input of the game reads "name hidden" (2) while properties and description-vector rows are unchanged. | every masked game's decisions | verify, fast | test_names | | |
| 4.24c | Plan 4.24 | Evaluation games never hide names (asserted in code; a request to hide names in an evaluation game is refused). | 10,000 games | verify, fast | test_names | | |
| 4.7a | Plan 4.7 | The schema file (`vespasian/encoder/schema.json`, with `schema_version`) declares every field of the 12 Pokémon tokens, the field token, the fact tokens, the history fields and each action option's inputs, each with type, range and version; every array the encoder outputs is fully described by it (no undeclared column) and the committed file equals the one the code generates. | whole schema | verify, fast | test_schema | | |
| 4.7b | Plan 4.7 | Tensor shapes identical across 100,000 encoded decisions (preview and turns alike). | 100,000 decisions | verify, fast | test_properties | | |
| 4.8 | Plan 4.8 | ≥ 50 scripted positions with hand-written expected values covering every field group the plan lists: 100% match. | all scripted | verify, fast | test_values | | |
| 4.9 | Plan 4.9 | 2,000 random games, every decision of both seats: 0 NaN or infinite; every number in its declared range; 0 unknown IDs for anything in the dictionary. | 2,000 games | verify, fast | test_properties | | |
| 4.10 | Plan 4.10 | A position encoded from player 1's side equals the mirrored position encoded from player 2's side: identical arrays (1,000 positions). | 1,000 positions | verify, fast | test_properties | | |
| 4.11a | Plan 4.11 | Every opponent-detail field has a paired known/unknown marker; the test names any field without one. | whole schema | verify, fast | test_schema | | |
| 4.11b | Plan 4.11 [B2] | 0 opponent fields for nature or Stat Points (or any other spread-carrying field such as opponent exact stats, IVs, max HP), in open and in closed mode. | whole schema | verify, fast | test_schema | | |
| 4.12 | Plan 4.12 | Over ≥ 100,000 encoded open-sheet decisions: 100% of markers read "known"; the rules flag reads "open". | 100,000 decisions | verify, fast | test_properties | | |
| 4.13 | Plan 4.13 | ≥ 15 scripted scenarios, 100%: a move is revealed the turn it's used; an item when it activates or is consumed; an ability when it triggers; nothing early. | all scripted | verify, fast | test_revealed | | |
| 4.14a | Plan 4.14 | Closed mode: every unrevealed detail is marked unknown and carries the unknown value (scripted and over sampled decisions, 100%). | 2,000 decisions | verify, fast | test_leaks | | |
| 4.14b | Plan 4.14 | 500 pairs of positions differing only in an unrevealed opponent item, move or ability encode identically in closed mode. | 500 pairs | verify, fast | test_leaks | | |
| 4.14c | Plan 4.14 | Closed-mode shapes equal open mode's (every array). | every sampled decision | verify, fast | test_leaks | | |
| 4.15a | Plan 4.15 [C11] | Both modes: 500 pairs differing only in the opponent's spread, everything shown identical, encode identically: ≥ 100 at team preview, ≥ 100 on turn 1, ≥ 100 after turn 5. | 500 pairs | verify, fast | test_leaks | | |
| 4.15b | Plan 4.15 [C11] | 500 pairs whose spreads produced different observations: encodings differ only in fields the schema lists as observed values or narrowed odds (100%). | 500 pairs | verify, fast | test_leaks | | |
| 4.16 | Plan 4.16 [C18] | Simulator + facts + encoder, 10 minutes sustained, ≥ F = 800 decisions per second (10-minute mean and last-5-minute mean), started cool (battery not charging, thermal state 'nominal' at start, other work paused), caching off as Phase 3 recorded. If missed: caching only through 3.18 in full; still missed ⇒ stop and ask. | 10 minutes | verify (after Phase 3 commits) | test_bench4 (smoke, no mark) | | |
| 4.25a | Plan 4.25 [C7] | ≥ 30 scripted positions, 100%: turns left on weather, terrain, Trick Room, Tailwind and screens; Protect streak; first turn on the field; last move used; move locks and their timers; for each of the last 2 turns each side's actions and targets, who moved first, damage dealt as % of HP. | all scripted | verify, fast | test_history | | |
| 4.25b | Plan 4.25 | 200 pairs differing only in unobserved information encode identically (history and counters included). | 200 pairs | verify, fast | test_history | | |
| 4.26a | Plan 4.26 | Team slot order and move order are shuffled each game: over 10,000 games all 720 team orders and, for every set, all 24 move orders occur. | 10,000 games | verify, fast | shuffle | | |
| 4.26b | Plan 4.26 | Bench and move slots carry no position field (schema check); shuffling team and move order permutes the encoded tokens and changes nothing else. | whole schema | verify, fast | test_schema | | |
| 4.27 | Plan 4.27 [C24] | Exposure table from the 100,000 formal teams: count per dictionary species, move, item and ability; never-seen and rarely-seen (< 1 in 10,000 team slots) flagged; saved with a checksum. | 100,000 teams | verify, fast | exposure | | |
| 4.28a | Added (user decision "Phase 4 encoder in Rust, inside the game workers") | The Rust encoder equals the Python encoder on real games: >= 100,000 decisions with more than one legal option, from fresh seeds, both seats, every tensor and mask compared byte for byte as Python receives them (wire block decoded by `vespasian.rsenc.wire`) against `Encoder4`: **0 differing bytes, 0 differing positions, 0 positions refused by one encoder only**. Coverage: open and closed sheets each >= 40,000; names hidden (the per-game draw) >= 15,000; team preview >= 1,000; teams and moves in the worker's per-game shuffle; >= 5,000 positions also compared after 4.26b's reordering. | 100,000 decisions (8 shards) | verify | test_rsenc (sampled games) | | |
| 4.28b | Added | Every scripted position (4.8: >= 50, 4.13: >= 15, 4.25a: >= 30) through the Rust path is byte-identical to `Encoder4`, per encoder group (mon, move, field, fact, option, preview, history), and its hand-written expectations hold on the Rust arrays (100%); 4.14b, 4.15a, 4.25b pairs and 4.24b masking repeated through Rust; refusals agree; the crate's own tests (JSON with Python's semantics, Python's float repr, the name-hiding draw on 22,000 seeds, the table checks) pass. | all scripted; small pair counts | verify, fast | test_rsenc, cargo (encoder/core/tests) | | |
| 4.28c | Added | Over the real bridge (worker in encoder mode, facts on), the arrays Python receives equal `Encoder4`'s for every decide frame (open and closed sheets, training and evaluation; evaluation never hides names); without echo no observation, option list, view, request or facts cross the bridge; a worker reporting another schema is refused; a block of another magic, version, schema id or length is refused; 'VESB' frames round-trip with their CRC in Node and Python. | 3 x 60 frames | verify, fast | test_rsenc_bridge, encoder4.test.js | | |
| 4.28d | Added (review of the Rust encoder) | The arrays Python receives from real match-mode workers (the self-play, training and evaluation path), every game with the per-game shuffle on, equal `Encoder4`'s on the same (shuffled) observation: >= 20,000 decisions, **0 differing bytes, 0 header mismatches (names-hidden flag, dropped-Illusion count), 0 one-sided refusals**, hidden flag = `hides_names(game seed, purpose)`, `n` = the option count, no Phase 2 field in any frame, 0 encode / fact errors, 0 crashed games; every team-preview observation in `gameShuffle`'s order and >= 90% of them different from the unshuffled order. Coverage: open and closed >= 8,000 each, evaluation >= 3,000, names hidden >= 2,000, preview >= 200. Fast tests: `test_rsenc_match.py` (identity, a shuffle-off negative control, no-echo frames, the self-play actor on Rust frames, frames and encoders never mix). | 20,000 decisions (formal 8 workers; dev 1) | verify | test_rsenc_match | | |
| reg | Standing rule | Every earlier phase's fast tests pass (`verify fast`); time against the 5-minute target reported. | whole suite | verify | – | | |
| exit | Standing rule | After cleanup: `runs/phase-4/` gone, `git status` clean. | – | `verify phase-4 --exit-check` | – | | |

## Readings (small decisions; logged in decisions.md under "Made during build", block "Phase 4 (built alongside Phase 3's formal run)")

These are the clear-cut calls made while planning. Each is logged in decisions.md with its reason.

1. **Species are equally likely per pool entry.** Showdown's generator picks a *base* species first, weighted by how many sets it has (Meowstic has 4 keys, so twice the weight), then a form. Rotom-Heat and Rotom-Wash, Indeedee and Indeedee-F, Basculegion and Basculegion-F are separate pool entries that share a base species, so each would get half a share; Meowstic would get double. C15 says "equally likely", and 4.3(f) tests a 0.5×-2× band, so the generator's species pick is replaced by one equal pick per pool entry (each entry's own set keys, Megas included). Everything else in Showdown's `randomTeam` stays as written: one form per base species, the Mega rule, the type and weakness limits, the compatibility rules.
2. **A Mega Stone holder's spread comes from the Mega row of the form it would become** (for a stone that gives two forms, the one this species becomes), when the stats table has that row; otherwise from its pool entry's row.
3. **Archetype draw:** an archetype team is picked uniformly from the 100 (in reduced-pool mode, from those that fit). C17's 10% unusual spreads apply to both parts ("in every generated team, from either source").
4. **The attacking stat for C17** is Phase 3's rule (the one most of its damaging moves use; Body Press and Foul Play not counted; a tie or no damaging move is a seeded coin flip). For an archetype team the moves are the file's.
5. **Seeds:** one team is a pure function of one 32-bit team seed (`teamFromSeed`), which draws the part (70/30), the archetype index, Showdown's generator seed and the spread stream. A generator stream derives team seed i from its own seed and i. So "same seed, same team" (4.6) holds for streams and for single teams, and later schedules (gate, yardstick, rating) can name teams by seed.
6. **Validator rejections** follow Phase 3's provisional generator: a spread the validator rejects is redrawn for that Pokémon (counted); a team still rejected is redrawn whole (counted, with the validator's reason). Nothing is silently changed; the counts go in the report [C13].
7. **Where encoding happens:** Node builds the player's observation (only what the player is shown: the request, the player's own view lines, the open sheet, the facts the worker computes), and Python turns it into numbers. This follows the user's tooling rule (Node only where Showdown needs it) and Phase 2's layout. Phase 2's thin encoder (`vespasian/model/encoder.py`, `engine/src/obs.js`) is left unchanged; the new encoder is a new package.
8. **Closed mode, facts:** under closed sheets the opponent's unrevealed item, ability and moves are not shown, but the fact calculator reads open sheets. So in closed mode a fact is kept only if nothing it depends on is unrevealed: any fact involving an opponent Pokémon (as attacker or target) whose item or ability is unrevealed, any fact for an unrevealed opponent move, and any fact while an opponent Pokémon on the field has an unrevealed ability or item (ally effects), carries the neutral value with its marker set to unknown. This is the only leak-free choice that needs no new calculator mode; closed mode is only proven "ready" in this build (5.4), never trained. **Flagged for the user:** closed-sheet facts are therefore very sparse; a real closed-sheet run would want a calculator mode that ranges over unrevealed items and abilities.
9. **Fixed shapes:** fact rows are a fixed list of 288 slots (the largest group, the team-preview table: 6 × 6 Pokémon × 4 moves × 2 directions; a turn has at most 112) with a mask; action options are padded to a fixed maximum (from the measured worst case of the legal-action code, Phase 1's `listsizes.js`) with a mask.
10. **Name hiding:** a "name" is every learned ID of a species, move, item or ability (types are properties, not names). A masked game writes the dictionary's reserved ID 2 ("name hidden") in every such column for the whole game. Whether a training game hides names is a pure function of its game seed (share 0.25); evaluation games never hide names, and asking for it raises.
11. **"Tested with Ollama stopped" (4.23e)** is tested by refusing every network connection in the test process and pointing `OLLAMA_HOST` at a dead port, rather than stopping the user's Ollama app. To our code this is the same as Ollama being stopped, and it is stricter (no connection to anything can succeed).
12. **Development seeds from this worktree** are appended to the main checkout's register (`runs/phase-4/seeds-dev.jsonl`), through the environment variable `VESPASIAN_DEV_SEED_REGISTER`, so the formal run (from the main checkout) refuses them.
13. **4.10 mirrored positions:** a mirrored game is the same game with the two teams swapped and every choice mirrored, on the same seed. Positions are compared only while the two games' public logs are mirror images of each other (Showdown's random draws can break the symmetry, for example on a speed tie; such a game is cut at that point and replaced). 1,000 compared positions are needed.
14. **Opponent details with markers (4.11):** every field whose value comes from the opponent's team sheet: species (always "known": team preview shows species under closed sheets too), item, ability, each move's ID and properties and description row, the Mega form a held stone gives, and anything computed from them (for example a weather or screen timer that depends on the opponent's item). Observed state (HP shown, status, boosts, field position, fainted) is not a sheet detail and has no marker; the opponent's spread has no field at all.
15. **Fast tests and ± bands:** fast tests run at small counts on fixed seeds. They check every 100% rule in full and the shares (70/30, 10%, 25%) only against a sanity band of about 5 standard errors; the formal run applies the plan's ± 1 point at its full count. No pass mark is changed; the fast test is an extra early warning.
16. **4.26a "all orders occur"** is tested on the per-game shuffle the engine uses (moved from `worker.js` into `engine/src/shuffle.js`, same code): over 10,000 game seeds every one of the 720 team orders occurs, and every one of the 24 move orders of a 4-move set occurs.
17. **4.15b "observed values or narrowed odds":** the schema marks such fields `observed: true` (shown HP, the history's damage figures, who moved first, the fact odds after narrowing). 4.15b fails naming any other field that differs.
18. **4.20 on the real generator** reuses Phase 3's narrowing harness with the team source swapped, through a new wrapper (`engine/src/harness/gen_narrow.js`), so Phase 3's harness file is not edited while Phase 3's formal run uses it. Since 2026-12-20 (user decision, decisions.md) it runs with Phase 3's reference cross-check off (`gen_narrow.js` default, `--refCheck false` from the call): that cross-check was about 94% of 4.20's time, 3.11 proved it formally, and 4.20's verdict (truth never ruled out, unusual spreads inside the guaranteed range, no errors) never reads it. On seed 4201 (2 games) every field the verdict reads is the same with it on and off (`gen_narrow.test.js`). Its shards run on at most 4 processes (`NARROW_PROCESSES`); each shard's seed is derived from its shard number, so the process count cannot change a result.
19. **Reg M-D's item clause in the random part (user decision 2026-12-16, "Yes, option C with the guard").** Showdown's random-doubles builder ignores the item clause. The team is kept; the second (and any later) holder of a repeated item gets another item, drawn by usage weight from that Pokémon's own items in the pinned stats table, never one already on the team, never a Mega Stone, never one the validator refuses or the set makes pointless (the guard: no Choice item or Assault Vest with a status move or Protect, and the same logic for other items, listed in decisions.md). If no item survives, the team is dropped and drawn again (an "item-clause fallback", counted). Moves, abilities and species are unchanged; archetype teams are never changed. The question and the measurements that led to it: `docs/verification/phase-4-QUESTION.md` (answered).
20. **The Rust encoder (user decision 2026-12-16).** Its design calls (what it receives, its own crate, the wire frame, the schema checks, name hiding and shuffling) and the added check 4.28a-c are logged in decisions.md (rows "Phase 4 Rust encoder: ..." and "Phase 4 check 4.28") and described in the section "Rust encoder" at the end of this report.

## Code layout (design)

Everything new is in new files, except where noted. Phase 1-3 files are not edited, apart from the two small changes named below (`worker.js` and `__main__.py`), both owned by one track each.

### Team generator (Node): `engine/src/teamgen/`

| File | What it does |
|---|---|
| `engine/src/teamgen/index.js` | `TeamGenerator({seed, pool = null, randomShare = 0.7})`: `next()` returns `{team, source: 'random' \| 'archetype', archetype: index \| null, seed, mons: [{species, pool, row, spread: 'usage' \| 'unusual', spreadText, attack}]}`; `stats` (teams, by part, Pokémon, unusual by part, spread redraws, team redraws with reasons); `archetypesUsable` (count that fit), `usesArchetypes`. `teamFromSeed(seed, opts)` is the pure single-team form; `next()` = `teamFromSeed(derive(seed, i))`. Constants `RANDOM_SHARE = 0.7`, `UNUSUAL_SHARE = 0.1`, `UNUSUAL_POINTS = 66`. `pool` given = reduced-pool mode (4.19). |
| `engine/src/teamgen/random.js` | The random part: Showdown's `gen9championsrandomdoublesbattle` generator with its set list cut to pool species and **its species pick replaced by one equal pick per pool entry** (reading 1); `speciesPickPool()` exposes the pick list for tests; `unmodified(seed)` gives Showdown's generator as it is (for 4.3g's rule measurement). |
| `engine/src/teamgen/archetype.js` | The archetype part: loads `data/archetype-teams.json` through `engine/src/archetypes.js` (checksum checked), picks a team uniformly (reading 3), keeps species, item, ability and moves exactly. `fits(poolList)` lists the teams made entirely of listed species. |
| `engine/src/teamgen/spreads.js` | Spread drawing: `rowFor(set)` (Mega row or pool entry, reading 2), `drawUsage(row, rng)` by blended weight, `unusual(set, rng)` [C17], `attackingStat(moves, rng)`, `isListedSpread(row, nature, evs)`, `checkUnusual(set, attack)` (66 points, allowed stats, nature). |
| `engine/src/teamgen/items.js` | Reg M-D's item clause in the random part (reading 19, user decision "option C with the guard"): `applyItemClause(sets, rng)` gives the later holder of a repeated item another of its usage items, `pointless(item, set)` is the guard, `candidates(set)` the usage items it draws from. |
| `engine/src/harness/teamgen.js` | The formal team runs: 100,000 teams (4.1-4.6, 4.3h and the counts 4.27 needs), the 10,000 unmodified teams (4.3g), reduced lists (4.19); sharded over processes; progress lines; JSON results. |
| `engine/src/harness/gen_narrow.js` | 4.20: Phase 3's narrowing harness with teams from `TeamGenerator` (reading 18). Built in the "after" step. |
| `engine/tools/exposure_build.js` | 4.27: writes `data/exposure-table.json` (+ `.sha256`) from the formal team counts. Built in the "after" step. |

### Observation (Node): `engine/src/obs4/`

| File | What it does |
|---|---|
| `engine/src/obs4/index.js` | `new Observer4(side, {rules: 'open' \| 'closed'})`; `update(viewLines)`; `observe(request, {facts})` → `obs4` (plain JSON): `{v, side, turn, preview, rules, own: [6], opp: [6], field, megaUsed, megaAvailable, revealed, history, counters, facts}`. Built only from what the player is shown. In closed mode an unrevealed opponent detail is not in `obs4` at all (it reads `null`, and `revealed` says so). Never anything about the opponent's spread. |
| `engine/src/obs4/revealed.js` | The revealed-so-far record per opponent Pokémon: species, item, ability, each move; updated from the player's view lines (a move when used, an item when it activates or is consumed, an ability when it triggers or is announced). |
| `engine/src/obs4/history.js` | `History`: `update(viewLines)`; `snapshot()` → the last 2 turns (each side's actions and targets per field slot, Mega, who moved first, damage dealt as % of HP) and the counters (Protect streak, first turn on the field, last move used, move locks and their timers, turns left on weather, terrain, Trick Room, Tailwind and screens). **A stub with this interface is committed with the plan** so both encoder tracks can build at once. |
| `engine/src/shuffle.js` | The per-game team-order and move-order shuffle, moved out of `worker.js` unchanged (reading 16); `worker.js` imports it. |
| `engine/tools/positions4.js` | Plays a scripted scenario (`tests/phase4/positions/**/*.json`) or samples random games and writes `{obs4, opts, facts, meta}` lines for the Python tests and harnesses; the pair searches of 4.14, 4.15 and 4.25b. |

### Encoder (Python): `vespasian/encoder/`

| File | What it does |
|---|---|
| `vespasian/encoder/__init__.py` | `Encoder4(dictionary=None, schema=None)`; `encode(obs4, opts, *, hide_names=False)` → `Position4` (a dict of numpy arrays, names and shapes from the schema); `explain(pos)` → `{name: value}` with names like `own:Garchomp.hp_frac`, `opp:Incineroar.item`, `field.weather`, `field.trick_room_turns_left`, `hist[0].opp.a.move`, `fact[own:Garchomp>opp:Incineroar:earthquake].range_lo`, `rules`; `shapes()`. `shuffle_position(obs4, opts, seed)` (for 4.26b's behaviour test). Raises `EncodeError` rather than encode anything it can't encode faithfully. **A docstring-only stub is committed with the plan** (so the history track's modules import); track E1 writes it. |
| `vespasian/encoder/schema.py` | The schema: every field with `name`, `group` (mon, move, field, fact, history, option, preview), `tensor`, `column`, `kind` (cat, num, flag), `vocab` or `range`, `side` (own, opp, both, none), `opp_detail`, `marker`, `name_id`, `observed`, `version`; `SCHEMA_VERSION`; `python -m vespasian.encoder.schema --write` writes `schema.json`. It takes the history fields from `schema_history.py`. |
| `vespasian/encoder/schema.json` | The committed schema file (exit criterion). |
| `vespasian/encoder/schema_history.py` | The history and counter fields (`FIELDS`) and their tensors (`TENSORS`). **Stub committed with the plan** (both empty), filled by the history track. |
| `vespasian/encoder/board.py` | Pokémon tokens, moves, the field token, Mega state, statuses (active / bench / fainted / brought / not brought / seen / not seen), description-vector rows (indices into `data/desc-vectors.npy`; the model gathers the vectors). |
| `vespasian/encoder/facts.py` | Fact rows from Phase 3's fact API (the decide frame's `facts`, `engine/src/calc/wire.js` form): identity (attacker, target, move as token references, group, target status, what-if), values (guaranteed range, crit range, KO flags, KO odds, accuracy, type multiplier, faster/slower odds, multi-hit), the 'not computed' marker [C12], the closed-mode rule (reading 8); 288 slots with a mask; per-option links to their fact rows. |
| `vespasian/encoder/options.py` | Each legal option's inputs (actor token, move, target, Mega, switch-in; team preview's bring-4/lead-2), padded with a mask. |
| `vespasian/encoder/markers.py` | Known/unknown markers and the rules flag; closed-mode masking of what the observation left out. |
| `vespasian/encoder/history.py` | `encode_history(snapshot, token_of)`: encodes `obs4.history` and `obs4.counters` into the tensors `schema_history.TENSORS` declares (`token_of` maps `own:<key>` / `opp:<key>` to this decision's token index, so references survive the per-game shuffle). **Stub committed with the plan**, filled by the history track. |
| `vespasian/encoder/names.py` | `NAME_HIDDEN_SHARE = 0.25`; `hides_names(game_seed, purpose)` (`'training'` → a seeded draw; `'evaluation'` → always False); `check_purpose(purpose, hide_names)` raises for names hidden in an evaluation game; `mask_names(pos, schema)` sets every name-ID column that holds a real ID to the reserved 2. **Stub committed with the plan** (raises), filled by the history track. |

### Verify entry point and pass marks

| File | What it does |
|---|---|
| `vespasian/verify/thresholds4.py` | Every Phase 4 pass mark (the plan's), pinned by `tests/phase4/test_thresholds4.py`. |
| `vespasian/verify/phase4.py` | `CHECK_IDS` (the table above, in order), `run(only, out_dir, dev, run_seed)`, `exit_check()`. Formal mode: fresh 63-bit run seed, every job's seed derived by name (`vespasian/calc/seeds.py`), refused if any is in Phase 4's or Phase 3's development register or among the fast tests' fixed seeds; progress lines every 60 s in `runs/phase-4/progress.jsonl`; power and heat snapshots every 30 s; at most 3 formal attempts per check, counted in `runs/phase-4/attempts.json`; writes `runs/phase-4/verify.json`. Dev mode (`--dev`): small counts, writes `runs/phase-4/dev/verify.json`, registers its seeds (also in `VESPASIAN_DEV_SEED_REGISTER` when set), never a formal result. A formal call, and any call that runs 4.16, is refused (exit 2) unless `calc/manifest.json` exists: Phase 3 writes it only after its whole formal suite has passed (3.19c), and the production fact path needs it anyway. |
| `vespasian/verify/__main__.py` | Gains the `phase-4` sub-command (`--list`, `--dev`, `--only`, `--out`, `--seed`, `--exit-check`). The only edit to an existing verify file. |
| `vespasian/bench/throughput4.py` | 4.16: `run(duration_s, workers, seed, out_dir, warmup_s)`: simulator + facts (the worker's uncached fact path) + the Phase 4 encoder on every decision with more than one legal option; reports decisions per second (whole window and last 5 minutes), the encode and fact cost per decision, power and heat. Built in the "after" step. |
| `engine/src/exposure.js` | 4.27: `load()` reads `data/exposure-table.json` and checks its checksum. Built in the "after" step. |

Formal counts the entry point uses: 100,000 teams (4.1-4.6, 4.27), 10,000 unmodified generator teams (4.3g), 10,000 teams per reduced list (4.19), 2,000 narrowing games (4.20), 2,000 random games (4.9, 4.14a), 100,000 encoded decisions (4.7b, 4.12), 1,000 mirrored positions (4.10), 500 pairs each (4.14b, 4.15a, 4.15b), 200 pairs (4.25b), 10,000 games (4.24, 4.26a), 10 minutes (4.16). Processes: 8 in the formal run (the frozen worker count and operating point), 2 in development while Phase 3's formal run is on the machine. 4.20 runs at most 4 at once in both (reading 18).

## Tests written before the code (loop step 3)

Each test below was written before any Phase 4 product code existed, and was run on 2026-12-16 under the 2-process limit (results under "Run before the code"). Each fails because the module, file or tool it tests does not exist yet. Fast tests run at small counts with fixed seeds; the formal counts are applied by `verify phase-4`. The early tests (archetypes, dictionary, description vectors) already pass and are unchanged.

| Test file | Checks | Track |
|---|---|---|
| `engine/test/teamgen.test.js` | 4.1a-b, 4.2, 4.3a-b, 4.3d (sanity band), 4.3e, 4.3f (equal pick list), 4.3g, 4.3h, 4.4a (sanity band), 4.4b, 4.5, 4.6, 4.19, Mega-row spreads; the item clause (reading 19: the guard, the replacement, the fallback, generated teams; four tests added after the user's decision, written first and shown failing before `items.js` existed) | G |
| `tests/phase4/test_thresholds4.py` | every Phase 4 pass mark equals the plan's; every mark pinned; 4.0a frozen settings | G |
| `tests/phase4/test_verify_cli4.py` | `verify phase-4 --list` equals this report's ids; unknown id exit 2; `--dev` registers its seeds (and in `VESPASIAN_DEV_SEED_REGISTER`); formal seeds refused if registered (4.0b); a formal call and 4.16 refused without `calc/manifest.json` | G |
| `engine/test/shuffle.test.js` | 4.26a: all 720 team orders and all 24 move orders over 10,000 game seeds; shuffle is a permutation; worker uses it | E2 |
| `engine/test/obs4.test.js` | the observer's contract: player view only (no battle object), rules flag, closed mode omits unrevealed details, revealed record basics, nothing about the opponent's spread | E1 |
| `engine/test/obs4_history.test.js` | `History` from real view lines: last 2 turns, who moved first, damage as % HP, counters and timers | E2 |
| `tests/phase4/test_schema.py` | 4.7a, 4.11a, 4.11b, 4.26b, name-ID columns declared (4.24) | E1 |
| `tests/phase4/test_values.py` | 4.8: ≥ 50 scripted positions under `tests/phase4/positions/values/`, every listed field group covered, 100% | E1 |
| `tests/phase4/test_revealed.py` | 4.13: ≥ 15 scripted scenarios under `tests/phase4/positions/revealed/`, 100% | E1 |
| `tests/phase4/test_properties.py` | 4.7b, 4.9, 4.10, 4.12 at small counts | E1 |
| `tests/phase4/test_leaks.py` | 4.14a-c, 4.15a-b at small counts | E1 |
| `tests/phase4/test_history.py` | 4.25a: ≥ 30 scripted positions under `tests/phase4/positions/history/`; 4.25b pairs (small) | E2 |
| `tests/phase4/test_names.py` | 4.24a-c, 4.23e for the encoder (the whole-encoder test passes once the tracks are merged) | E2 |
| `tests/phase4/scripted.py` | test helper (not a test): reads scenario files, runs `positions4.js`, compares `explain()` with the expected values | E1 |
| `tests/phase4/test_bench4.py` | 4.16 smoke: the bench reports decisions per second with facts and encoder, the cost split, power and heat; no mark in the fast test | after |
| `engine/test/exposure.test.js` | 4.27: table file, checksum, every dictionary entry counted, flags | after |

The scripted-position files are JSON (full format in `tests/phase4/scripted.py`): `{name, groups: [...] | kinds: [...] (4.13) | topics: [...] (4.25), teams: {p1, p2} (Showdown export text), seed, choices: [[side, choice], ...], view: 'p1' | 'p2', at: {turn | 'preview'}, rules: 'open' | 'closed', expect: {explain-name: value}}`. Expected values are written by hand from the scenario (fixed-damage moves, status moves and turn counts are used where a random roll would otherwise decide a value). The tests require the counts (≥ 50, ≥ 15, ≥ 30) and every field group the plan names; one example file per folder is committed with the plan, and the tracks write the rest before their code.

## Build tracks (loop step 4)

The rest of the build is split into three tracks that own separate files and run at the same time in their own worktrees (user decision "Parallel work"), then an "after" step that needs them together. The whole test suite runs on the combined result before any formal check.

| Track | Owns | Model |
|---|---|---|
| **G: team generator and the verify entry point** | `engine/src/teamgen/**`, `engine/src/harness/teamgen.js`, `engine/test/teamgen.test.js`, `vespasian/verify/phase4.py`, `vespasian/verify/thresholds4.py`, `vespasian/verify/__main__.py`, `tests/phase4/test_thresholds4.py`, `tests/phase4/test_verify_cli4.py` | Opus (4.3/4.4 are silent-bug rules) |
| **E1: encoder board, facts, options, markers, closed mode, leak tests** | `engine/src/obs4/index.js`, `engine/src/obs4/revealed.js`, `engine/tools/positions4.js`, `engine/test/obs4.test.js`, `vespasian/encoder/__init__.py`, `schema.py`, `schema.json`, `board.py`, `facts.py`, `options.py`, `markers.py`, `tests/phase4/test_schema.py`, `test_values.py`, `test_revealed.py`, `test_properties.py`, `test_leaks.py`, `tests/phase4/scripted.py`, `tests/phase4/positions/values/**`, `tests/phase4/positions/revealed/**` | Opus |
| **E2: history and counters, name hiding, slot shuffling, worker wiring** | `engine/src/obs4/history.js`, `engine/src/shuffle.js`, `engine/src/worker.js`, `engine/test/obs4_history.test.js`, `engine/test/shuffle.test.js`, `vespasian/encoder/history.py`, `schema_history.py`, `names.py`, `tests/phase4/test_history.py`, `test_names.py`, `tests/phase4/positions/history/**` | Opus |

**After the tracks (in this order):** (1) merge G, E1, E2 into `wip/phase-4`; regenerate `schema.json` with the history fields and run the whole fast suite; (2) the 4.25 scripted positions and 4.25b pairs through the full pipeline; (3) 4.18 archetype coverage; (4) 4.20 narrowing on the real generator (`gen_narrow.js`); (5) 4.27 exposure table (`exposure_build.js`, `exposure.test.js`, Sonnet); (6) the encoder in the bridge's decision path and the 4.16 bench (`test_bench4.py`), development figure only; (7) every check through `verify phase-4 --dev`; (8) wait for Phase 3 to commit, merge into `main`, then the formal run from the main checkout, 4.16 included, starting cool.

## Run before the code (loop step 3 results)

Run on 2026-12-16 in the worktree, after checking that Phase 3's 3.7 bench was not running, with at most 2 processes (`pytest` with no parallel workers; `node --test --test-concurrency=2`). No development seed was used (only the fixed test seeds written in the tests), so nothing was added to the development seed register.

**Python** (`uv run pytest tests/phase4`): 24 failed, 34 errors, 22 passed.

- The 22 that pass are the 21 early-work tests (dictionary and description vectors, unchanged) and one new static check that passes on the committed stubs: `test_names.py::test_encoder_package_has_no_network_code` (the stub files import nothing; it stays a guard once the code exists).
- Every new test fails or errors for the expected reason: `vespasian.verify.thresholds4` and `vespasian.verify.phase4` do not exist (`test_thresholds4.py`, `test_verify_cli4.py`; `verify phase-4` exits 2 as an unknown sub-command); `Encoder4`, `schema` and `shuffle_position` are not in the stub `vespasian/encoder/__init__.py` (every encoder, leak, property, scripted-position and schema test); `names.py` and `history.py` are stubs (`NotImplementedError`, no history tensors); the scenario folders hold 1 file each against the required 50, 15 and 30; `vespasian.bench.throughput4` does not exist.

**Node** (`node --test --test-concurrency=2` on the 5 new files): 30 tests, 29 fail, 1 passes.

- Fails: `Cannot find module '../src/teamgen'` (12) and `'../src/teamgen/random'` (3); `'../src/obs4'` (6); `'../src/shuffle'` (2) and the worker still holds its own `shuffleTeam` (1); `'../src/exposure'` (1); the 4 history tests fail on the stub (no remembered turns, no counters, no field timers).
- Passes: `obs4.test.js` "the observer reads no battle object" (it scans `engine/src/obs4/`, which holds only the history stub; it stays a guard once the code exists).

The existing suites are untouched by these files (the new tests only add files; the only existing file any track edits is `engine/src/worker.js` (E2) and `vespasian/verify/__main__.py` (G)).

## Merge and finish (after the tracks), 2026-12-16

The three tracks (G, E1, E2) were merged into `wip/phase-4`, and the "after" work was done in order. Everything ran in the worktree with at most 2 processes, after checking that Phase 3's speed check (3.7) was not running. Every development seed is in the main checkout's `runs/phase-4/seeds-dev.jsonl`. No formal Phase 4 check ran, and neither did the formal 4.16 speed check: both wait until Phase 3 has committed (`calc/manifest.json` does not exist yet, and `verify phase-4` refuses a formal call without it).

### What was built in this step

- **Merge.** `schema.json` was regenerated with the history fields (`python -m vespasian.encoder.schema --write`).
- **History positions through the full pipeline (4.25a, 4.25b).** E2's 47 scripted history positions failed once they went through the real pipeline, because their teams broke Reg M-D's rules. Examples: Incineroar with Knock Off, and two Light Clays on one team. Each team was made legal with the smallest change that keeps the situation being tested. Every expected value is still the number Showdown itself produced. Two Illusion scenarios were added, so there are now 50. Running these positions also found two real History bugs, which are now fixed:
  - the player's own Zoroark's turns were booked to the Pokémon it was disguised as;
  - a choice lock did not end when the holder transformed.
  The details are in decisions.md ("Phase 4 merge: history scenarios made legal" and "Phase 4 History: Illusion and Transform").
- **4.18: archetype coverage.** `engine/src/harness/teamgen_coverage.js` checks the 100 archetype teams against Phase 3's own coverage rule. It counts 349 moves, items and abilities. 138 of them have a row in the calculator's handler table: 131 are ported and covered by Phase 3 scenarios, and 7 do not affect damage or speed. 0 are missing. **No scenario was added and the calculator was not changed**, so no Phase 3 suite needs re-running.
- **4.20: narrowing on the real generator.** `engine/src/harness/gen_narrow.js` runs Phase 3's narrowing harness as it is, but with the Phase 4 generator as the team source. The fast test plays 2 games with the reference cross-check off (4.20's setting, about 2 s per game), and the same 2 games with it on to show the verdict fields do not change (about 30 s per game).
- **4.27: exposure table.** These files are new:
  - `engine/src/exposure.js` builds, writes and loads the table, and refuses to load it if its checksum does not match;
  - `engine/tools/exposure_build.js` builds the table;
  - `engine/test/exposure.test.js` has 4 tests.
  The committed table `data/exposure-table.json` (+ `.sha256`) is built from 100,000 **development** teams (dev seed 2112342293). Never seen: 297 of 400 species (192 of them can appear on a team sheet; the others are battle-only forms), 307 of 525 moves, 44 of 178 items, 139 of 229 abilities. 10 items are rarely seen. **The formal call rewrites the table from its own 100,000 formal teams, and that version is committed with the formal report.**
- **4.26a: the shuffle over 10,000 games.** `engine/tools/shuffle_check.js` checks it: all 720 team orders and all 24 move orders of every Pokémon occur, and the same seed always gives the same order.
- **The encoder in the decision path (4.16 set-up).**
  - Play-mode workers can now attach Observer4's observation to every decision they send to Python (`BridgeServer(..., obs4={rules})`). They draw their teams from the Phase 4 generator.
  - `vespasian/bench/throughput4.py` is Phase 3's 3.7 bench plus the encoder on every decision. `tests/phase4/test_bench4.py` passes.
- **Three bugs the bench found, all fixed, each with its own test.**
  1. An opponent's Zoroark disguised as a teammate standing next to it. Observer4 lost one of the two Pokémon on the field, which left facts naming an empty slot. Observer4 now keeps both, using only what the player can see.
  2. Facts that the calculator marks "not computed because of Illusion" may name a slot the view cannot fill. The encoder now leaves those facts out and counts them. A computed fact that names nobody is still an error. A check over 100 random games with a Zoroark (2,413 decisions) found every computed fact's slots filled.
  3. Showdown offers "recharge" as a move after Hyper Beam. The encoder now writes it as "no move" instead of stopping.
- **Every check is wired into `verify phase-4`.** `--list` shows all checks 4.0a-4.27, and none is "not built yet". The new checks are in `vespasian/verify/phase4_checks.py`. They work in two ways:
  - checks defined over a committed file run the fast tests that define them, by name;
  - counted checks stream positions from `positions4.js` on seeds derived from the call's run seed.
  In a development call, `reg` (the whole fast suite) is held to 2 processes.

### Development figure for 4.16 (information only, not the formal check)

Dev seed 1073353744, 1 worker, 180 s after a 30 s warm-up, starting from a cool ("nominal") machine:

- **160.4 decisions per second with facts and the encoder.** The last window gave the same figure.
- The encoder took **1,558 µs per decision**, in the bridge's single Python process.
- The worker's facts took 3,844 µs per decision.
- 0 errors, 0 worker deaths.

**Risk for the formal 4.16 (F = 800).** At 800 decisions per second, encoding alone needs about 1.25 CPU cores. The bridge has one Python thread, so it could encode at most about 640 decisions per second even if it did nothing else. As built, the formal 4.16 will very likely miss F. Options before the formal run:

- (a) encode in several Python processes;
- (b) speed up the encoder; profiling shows the time goes to per-field Python loops (board, facts, options);
- (c) move encoding into the Node workers. This changes the logged design choice "Node observes, Python encodes", so it needs the user's agreement.

**The user chose (c) on 2026-12-16** ("Move the encoder to Rust inside the workers definitely"): see "Rust encoder" at the end of this report. The recommendation written before that was: (b), then (a) if it is still short. Then run the formal 4.16. If F is still missed after that, the plan's rule applies (caching only through 3.18, then stop and ask). Nothing about F, the workers or the operating point was changed.

### Development calls of `verify phase-4 --dev`

**First call** (run seed 1023739327): 50 checks passed. Two failed:

- **4.0a.** The new jobs (positions4.js, gen_narrow.js, the bench) did not record the frozen format id and Showdown commit. They now record them.
- **reg.** Cargo was pointed at the worktree's own (empty) cargo folder; the development `reg` now uses the cargo folders it is given. Node also had **6 failing tests, all Phase 3's own unfinished work**: 3.8 ×3, because Phase 3's maxdamage bot is not tagged yet; 3.1c, because `calc/data/handler-review.json` has not been written yet; 3.13b ×2, because the planted-errors build has not been made. Those files are the same as in the Phase 3 snapshot this branch started from, so Phase 4 cannot and must not fix them. They pass once Phase 3 commits its work. Python: 491 passed. phase0: passed.

Development counts and results from that call (formal counts are in the table above):

| Check | What ran | Result |
|---|---|---|
| 4.1a-4.6, 4.3g-h, 4.19 | 5,000 development teams (5,000 valid) | pass |
| 4.7b, 4.9, 4.12 | 16 games, 395 decisions; 1 shape set | pass: 0 out of range, 0 unknown IDs, 0 marker errors; 2.1 ms per encode |
| 4.14a, 4.14c | 106 closed decisions; 3,099 unknown details checked | pass: 0 carrying a value |
| 4.14b | 8 pairs each of item, move, ability | pass: 0 differing |
| 4.15a, 4.15b | 4+4+4 pairs per mode; 8 observed-spread pairs | pass: 0 differing (outside the observed fields, for 4.15b) |
| 4.10 | 30 mirrored positions | pass |
| 4.20 | 2 games, 112 narrowing observations | pass: truth never ruled out; 0 errors |
| 4.24a, 4.24c, 4.26a | the formal 10,000 games | pass: share 0.2521; evaluation never hides; 720/24 orders |
| 4.24b, 4.26b | 201 masked, 101 shuffled positions | pass: 0 bad |
| 4.25a, 4.25b | 50 scenarios (109 tests); 12 pairs | pass |
| 4.8, 4.13 | 57 and 19 tests | pass |
| 4.27 | table from the 5,000 development teams (written in the call's folder) | pass |

**Second call** (run seed 771707731, after the two fixes): 49 checks passed, 3 failed, 0 not built. 4.16 is left out of a development call.

- **4.0a passed.** Every job now records the frozen format id and Showdown commit.
- **reg** failed only on the same 6 Phase 3 Node tests listed above. Everything else passed: Python 491, Node 365 of 372 (1 skipped on purpose), phase0, and cargo (now passing).
- **4.26b** found 1 shuffled position out of 101 whose explanation "differed". The cause was **a counting race in the new check code, not the encoder.** With 2 threads, one thread could read the decision count after another thread had raised it but before the shuffled count was raised. It then shuffled a position without first taking the unshuffled explanation to compare against, and compared against nothing. The extra position (101 instead of the cap of 100) gives this away. The counters are now claimed together under one lock. Re-runs: the same seed 771707731 gives 100 shuffled positions with 0 differing (4.24b: 200 masked, 0 bad), and a fresh seed 2011157081 also gives 0 differing (4.7b, 4.9, 4.12, 4.14a, 4.24b, 4.26b all pass).
- **4.3d** measured a random-part share of 71.08% on the 5,000 development teams, against 70% ± 1 point. At 5,000 teams one standard error is 0.65 points, so this is a 1.7-standard-error chance miss (roughly 1 call in 10 at this count). The same team stream gives **70.08% over its first 100,000 teams and 69.97% over 1,000,000**, so the generator's split is right. The first call passed 4.3d. Neither the pass mark nor the development count was changed. The formal call uses 100,000 teams, where one standard error is 0.14 points.

### Description vectors rebuilt with Qwen3-Embedding 8B (2026-12-16)

The user decided to rebuild the description-vector table with a larger embedding model (decisions.md, "Description vectors: Qwen3-Embedding 8B at 1,024 numbers"). They also asked that Ollama run only when needed, to save RAM.

- **Model:** `qwen3-embedding:8b`, Ollama id `64b933495768` (4.7 GB, Q4_K_M, 7.6B parameters), on Ollama 0.40.22. It replaces `qwen3-embedding:0.6b` (`ac6da0dfba84`). `tools/phase4/build_desc_vectors.py` refuses to embed anything unless `ollama list` shows exactly this name and id.
- **How it gets 1,024 numbers:** the model's own output has 4,096 numbers. The build sends `"dimensions": 1024` to `/api/embed`. A probe on two texts showed that Ollama keeps the first 1,024 numbers and rescales them to length 1. That equals doing the same thing by hand to within 1e-8. Qwen3-Embedding is trained so that its first numbers work on their own ("Matryoshka" training). The build now also refuses any vector whose length is not 1 (within 1e-5).
- **Same file layout:** 932 rows of 1,024 float32 numbers, each of length 1. The row order, the text embedded for each row and the JSON keys are unchanged; only `model`, `model_id` and the checksums differ. So the encoder's `desc_vectors` row numbers (Python and Rust) are unchanged.
- **Memory:** every request sends `keep_alive: 0`, so Ollama unloads the model after each batch. `ollama ps` showed nothing loaded after the build. While loaded, the model took about 5.7 GB (`ollama ps`); the Ollama processes peaked at about 5.6 GB resident.
- **Time:** 1,304.5 s (about 22 min) for 30 batches of 32. The 0.6B model took about 1.7 s per batch; this one takes about 40 s per batch, with a reload before each batch because of `keep_alive: 0`.
- **Tests:** `tests/phase4/test_desc_vectors.py` now pins the 8B name and id. It also adds three new tests, so nothing is weaker than before:
  - the stored vectors have length 1;
  - the request asks for `dimensions: 1024` and `keep_alive: 0`;
  - an `ollama list` that shows only the 0.6B model is refused.
- **Still to update:** the 4.23a row of the pass-mark table, in both `vespasian/verify/thresholds4.py` and `tests/phase4/test_thresholds4.py`, still records `qwen3-embedding:0.6b` / `ac6da0dfba84`. Those two files were outside this change's scope, and the Rust-encoder build was editing them at the time. The check itself already holds the 8B model, because 4.23a runs `test_metadata_model_and_id_exact`, which pins the new name and id. Both rows should change together to `qwen3-embedding:8b` / `64b933495768`.
- **Sanity check (information only):** cosine similarity of a related pair vs an unrelated one, old table → new table. Related beats unrelated in 12 of 12 triples for both tables. The average gap is +0.246 for the old table and +0.237 for the new one.

| Related pair vs unrelated | 0.6B | 8B |
|---|---|---|
| Choice Band ~ Choice Specs vs Leftovers | 0.878 vs 0.563 | 0.893 vs 0.571 |
| Choice Band ~ Choice Scarf vs Sitrus Berry | 0.844 vs 0.525 | 0.858 vs 0.469 |
| Protect ~ Detect vs Body Slam (Protect and Detect have the same text) | 1.000 vs 0.646 | 1.000 vs 0.653 |
| Protect ~ Wide Guard vs Facade | 0.919 vs 0.598 | 0.934 vs 0.580 |
| Protect ~ Spiky Shield vs Flamethrower | 0.980 vs 0.655 | 0.965 vs 0.589 |
| Surf ~ Muddy Water vs Trick Room | 0.641 vs 0.492 | 0.607 vs 0.500 |
| Tailwind ~ Trick Room vs Earthquake | 0.729 vs 0.619 | 0.737 vs 0.672 |
| Drizzle ~ Drought vs Intimidate | 0.826 vs 0.613 | 0.868 vs 0.715 |
| Swift Swim ~ Chlorophyll vs Clear Body | 0.868 vs 0.577 | 0.877 vs 0.593 |
| Intimidate ~ Moxie vs Levitate | 0.666 vs 0.580 | 0.741 vs 0.716 |

(Tackle is not in the Champions dictionary, so Body Slam stands in as the plain attack.)

### What remains for the formal run

1. Wait for Phase 3 to commit (including `calc/manifest.json`). Then merge `wip/phase-4` into `main`; main's uncommitted Phase 3 changes to `engine/src/worker.js` and `vespasian/bridge/server.py` may conflict.
2. Settle the 4.16 encoder speed (options above), on a development figure first. **Settled by the user on 2026-12-16: option (c), the encoder in Rust inside the workers** (section "Rust encoder" below; check 4.28).
3. `python -m vespasian.verify phase-4` from the main checkout on a fresh seed with 8 processes. This runs every check at its formal count, rewrites `data/exposure-table.json` from the 100,000 formal teams (commit it with the report), and runs 4.16 last, starting cool, on the quiet machine.

## Rust encoder (user decision 2026-12-16): design and the tests written first

**The decision.** The user decided on 2026-12-16 ("Move the encoder to Rust inside the workers definitely, that's decided"; main checkout's decisions.md row "Phase 4 encoder in Rust, inside the game workers"): the encoder moves to Rust and runs inside each of the 8 Node game workers, next to the fact calculator; Python receives finished arrays. Why: the merge step measured the Python encoder at about 1,558 µs per decision in the bridge's single Python process, a ceiling of about 640 decisions per second, below F = 800. **The Python encoder (`vespasian/encoder`) stays exactly as it is, as the answer key**: for every position the Rust encoder must give byte-identical arrays (every tensor and mask, open and closed sheets, name hiding included). The Python-side checks (4.7b-4.27) keep running on `Encoder4`; the new check 4.28 ties the Rust encoder to it.

### What the Rust side receives

- **The observer stays in JavaScript.** `engine/src/obs4` (Observer4) is the information boundary: it builds the player's observation only from what the player is shown (its request, its own view lines, the open sheet with the nature filtered out), and 4.10, 4.14, 4.15 and 4.25b verify exactly that. Reading Showdown's battle state directly in Rust would duplicate the observer and step around the boundary those checks prove, for no gain: the observer is not where the time goes. So nothing about the observation changes.
- **Per decision the worker passes three JSON texts and one flag**: obs4 (`JSON.stringify(observer.observe(request, {facts: null}))`), the options (`options4(legal)`), the facts exactly as the calculator wrote them (`FactSession.decide(game, side).text`, unchanged), and `hideNames` (the game's draw). These are the same bytes Python parses today (the decide frame's obs4, opts4 and facts), so both encoders start from identical numbers.
- **Python's JSON semantics, in Rust.** The crate reads JSON with its own small reader that behaves like Python's `json.loads`: a number with a fraction or exponent is a float, otherwise an int (the encoder branches on this, e.g. `isinstance(acc, (int, float))`, `multihit` int or list); object key order is kept; a repeated key keeps its first place and its last value; `\u` escapes and surrogate pairs. Reason it is not serde_json: serde_json's order-keeping map needs a crate that is not in the offline cache, and its default parser is not guaranteed correctly rounded; Rust's own `str::parse::<f64>` is.
- **Python's arithmetic, in Rust.** Every number is computed in f64 in Python's order of operations and stored as f32 at the end, like numpy's assignment (round to nearest even). Python's `min`/`max` (first argument wins ties; no NaN special case), truthiness of `x or y`, `int()` truncation, true division of ints and `bool` stores are copied as written. The fact rows' canonical order sorts by `json.dumps(row values, sort_keys=True)`; the crate writes that text exactly (Python's float repr such as `1e-07`, ints as digits, `ensure_ascii` escapes, `", "` and `": "` separators) and sorts stably, as Python does.
- **Refusals.** Wherever `Encoder4` raises (EncodeError, or any other exception on a malformed observation), the Rust encoder returns an error. 4.28 counts a position refused by one encoder only as a difference. In the worker an encode error discards the game as a crash (counted as `encodeErrors`, the inputs written to the worker's log for replay), like a fact error: a decision never goes out unencoded.
- Expected cost: `JSON.stringify` of obs4 and the options about 30-60 µs, parse and encode about 50-150 µs, on a worker that spends about 3,800 µs per decision on facts (about 5% more worker time).

### The static tables, read once per process

`Tables::load(root)` runs when the worker starts, before it connects (like the calculator), and the handle is kept for the process. It reads:

- `vespasian/encoder/schema.json`: the tensors, columns and local vocabularies;
- `data/dictionary.json`, checked against `data/dictionary.json.sha256`: IDs, aliases and the move properties the move columns use;
- `data/desc-vectors.json`, checked against `data/desc-vectors.sha256` and linked to the dictionary's sha256 as `vespasian/dictionary/vectors.py` checks it. Only each row's (category, key) is needed, to map an entry to its row number; the vectors themselves are never read in the worker.

It refuses to load (and the worker exits with a clear message, never playing) if: `schema_version` is not the crate's `SCHEMA_VERSION`; the schema's `dictionary_sha256` is not the dictionary's; any checksum fails; the layout differs from what the crate writes (every (tensor, field) the crate fills must exist at the column schema.json gives, no schema field may be one the crate does not fill, and shapes, dtypes and local vocabularies must match); or any categorical vocabulary has 65,536 values or more (the wire block carries categories as u16).

The add-on embeds a **build hash** (sha256 over `encoder/`'s Cargo files, build script and sources, computed the same way as the calculator's); `engine/src/encoder4` recomputes it from the tree and refuses a stale add-on. Nothing under `calc/` is read or hashed: Phase 3's calculator build hash cannot change because of the encoder (tested).

### How the arrays reach Python: a compact binary frame; the bridge stops encoding

- **Frame.** A new frame kind with magic `VESB` (0x56455342) and the same 12-byte header as today (magic, body length, CRC-32 of the body). Body: u32 BE head length, a small JSON head `{t: 'decide', w, g, s, q, f, kind, n (option count), hidden}`, then the wire block. Every other frame stays JSON. Python's `FrameDecoder` gives the head as a dict with `m["enc"]` = the block.
- **Wire block** (little-endian):

| Offset | Content |
|---|---|
| 0 | `V4EN` |
| 4 | u16 wire version (1) |
| 6 | u16 schema version |
| 8 | first 8 bytes of sha256(schema.json) |
| 16 | u8 flags (bit 0: names hidden) |
| 17, 18 | u8 rows used of field slot a's and slot b's options |
| 19 | u8 team-preview rows used |
| 20 | u16 fact rows used |
| 22 | u16 joint options used |
| 24 | u16 facts left out (Illusion, as `Encoder4` counts them) |
| 26 | 12 x u8: moves per token |
| 38 | u16 0 |
| 40 | every tensor in sorted-name order, masks left out: categorical (int64) tensors as u16, number (float32) tensors as f32; padded tensors (fact_cat/num, joint, preview_opt, and sopt_cat/num per field slot) only their used rows; the rest whole |

  Masks are not sent: in `Encoder4` every mask is a prefix of its rows (facts, joint options, preview options, each field slot's options, each token's moves) and every row past it is zero, so `vespasian.rsenc.wire.decode` rebuilds the masks from the counts and zero-fills the rest. It returns a dict of numpy arrays with exactly `Encoder4`'s names, dtypes (int64, float32, bool) and shapes, and refuses a block of another magic, wire version, schema version or schema id, or whose length does not match its counts. A typical turn is about 15-25 KB, against about 80 KB of JSON (obs4 plus facts) today.
- **The bridge stops encoding.** In encoder mode (`BridgeServer(..., encoder={"rules", "purpose", "echo"})`, worker config `encoder`; play mode and, since 2026-12-16, match mode: section "Rust encoder in match mode" below), decide frames carry only the head and the block: no obs4, options, view, request or facts cross the bridge, and Python only decodes (about 20 `np.frombuffer` calls per decision). `echo: true` (tests and 4.28 only) adds the game seed, obs4, opts4 and facts to the head so the answer key can be run on the same position. `vespasian/bench/throughput4.py` will then time decoding instead of encoding, and 4.16 measures simulator + facts + Rust encoder + decoding.

### Name hiding and slot shuffling stay identical (same draws, same seeds)

- **Name hiding.** The per-game draw `hides_names(game_seed, purpose)` is ported bit for bit: splitmix64's finaliser of `seed XOR "NAMEHIDE"` (the seed as 64-bit two's complement, as Python's mask gives), the top 53 bits compared with 0.25 x 2^53; `'evaluation'` never hides and a request to hide names in an evaluation game is refused. The worker draws once per game from the game seed it already has, with the purpose from its config, and the mask (every non-zero `name_id` column set to 2, history included) is applied after encoding, as `mask_names` does. Tested on 22,551 seed/purpose lines written by the Python code (negative and full 64-bit seeds included), on 4.24a's own seeds, and in every 4.28a game.
- **Slot shuffling.** The encoder draws nothing. The production shuffle (`engine/src/shuffle.js` `gameShuffle`: team order and every set's move order from the game seed) is a match-mode feature: a game spec with `shuffle: true` (every self-play, training and evaluation program sends it) has its teams shuffled in the worker before the battle starts, so the encoder reads the shuffled observation; 4.28d proves this on real match-mode workers. Play mode (the throughput bench) does not shuffle, with or without the encoder (its games come from a per-worker pool of generator teams). The 4.28a harness shuffles every game itself with the same `gameShuffle`. (Corrected 2026-12-16: an earlier version said the shuffle ran before encoding in encoder mode, when encoder mode was play mode only.) 4.26b's reordering of a position (`shuffle_position`, Python's own seeded draw) is a test transform: in 4.28a the Python peer applies it and sends the reordered position back, and both encoders encode that text.

### The schema version, checked on both sides

1. The Rust encoder checks the schema at load (above).
2. The worker's `hello` frame carries `encoder: {schemaSha256, schemaVersion, wireVersion, dictionarySha256, buildHash}`. The bridge compares it with `vespasian.rsenc.wire.expected()` (sha256 of its own `schema.json`, `schema.SCHEMA_VERSION`, the wire version; and `schema.load() == schema.build()`), and refuses a worker that differs (`EncoderMismatch` from `wait_ready`; no respawn loop).
3. Every block carries the wire version, schema version and schema id; the decoder refuses any other.

So a schema change needs the Python schema and encoder, `schema.json` and the Rust encoder to change together; until all three agree nothing runs.

### Files

| File | What | Kind |
|---|---|---|
| `encoder/Cargo.toml`, `encoder/Cargo.lock` | The encoder's own workspace (core, node), separate from `calc/`. Offline crates: napi 3, napi-derive 3, napi-build 2, sha2 (the same versions as the calculator's lock). | product |
| `encoder/core/src/{lib,pyjson,py,layout,tables,enc,names,wire}.rs` | The encoder: `pyjson` (JSON with Python's semantics), `py` (Python's arithmetic, truthiness and lookups on parsed JSON), `layout` (every tensor and column), `tables` (schema, dictionary, description rows, checked at load), `enc` (tokens, mons and moves, field, facts, options, history, name mask, in the Python order), `names` (the hiding draw), `wire` (the block). **Built.** | product |
| `encoder/node/{build.rs,src/lib.rs}` | The napi-rs binding (`Encoder`, `encode`, `info`, `hidesNames`, `buildHash`); the build hash. | product |
| `engine/src/encoder4/` | Loader: build-hash check, one handle per process, `encode`, `encodeText`, `encodeTimed` / `encodeTake` (the worker's cost counters), `hidesNames`, `info`. **Built.** | product |
| `vespasian/rsenc/wire.py` | The decoder and `expected()`. **Built.** | product |
| `vespasian/rsenc/build.py` | `python -m vespasian.rsenc.build`: `cargo build --release --locked --offline` with the Homebrew cargo, CARGO_HOME=.cache/cargo, places `encoder/target/release/vespasian_encoder.node` and checks its embedded build hash. **Built.** | product |
| `engine/src/worker.js`, `engine/src/protocol.js`, `vespasian/bridge/{server,protocol}.py`, `vespasian/bench/throughput4.py` | Encoder mode, `VESB` frames, the hello check, the decode policy. **Built.** | product |
| `engine/tools/encoder_identity.js` + `vespasian/rsenc/peer.py` | 4.28a's identity harness and its Python half. | test machinery |
| `engine/tools/encoder_rs.js` + `vespasian/rsenc/client.py` | Positions through the Rust path for the Python tests; byte comparison naming tensor, index and field. | test machinery |
| `tests/phase4/rsenc_fixtures.py` -> `encoder/fixtures/{pyjson,floats,hides}.tsv` | The crate's fixtures, written by the Python answer key (JSON texts written by Node). | test machinery |
| `engine/tools/positions4.js` | Exports `scenarioPosition(file)` (the scenario command's output is unchanged, checked byte for byte). | test machinery |

Build settings: Homebrew Rust only, `CARGO_HOME=/Users/akhilvarma/Developer/vespasian/.cache/cargo`, offline; in this worktree `CARGO_TARGET_DIR=/Users/akhilvarma/Developer/vespasian/.cache/cargo-target-p4enc` (verify's cargo run uses `encoder/target`, or `VESPASIAN_ENCODER_TARGET_DIR`; never `calc/target`); `cargo -j 2` while Phase 3's bug hunt has the machine. **Risk checked first:** a fresh lock file for the new workspace resolved offline (`cargo generate-lockfile --offline`: 41 packages, all in the project's cargo cache), the skeleton built in 12 s with `-j 2`, and the add-on loaded in Node (`buildHash`, `Encoder`, `hidesNames`).

### Tests written first, and how they fail now

| Test | What it checks | Now |
|---|---|---|
| `encoder/core/tests/pyjson.rs` | Parse and `json.dumps(sort_keys=True)` equal Python's on 1,872 lines (Node-written JSON, real fact rows included); Python's float repr on 8,070 doubles; ints vs floats; key order; malformed JSON refused | 4 of 5 fail ("not built"); the malformed-JSON test passes vacuously (the stub refuses everything) |
| `encoder/core/tests/names.rs` | The name-hiding draw equals Python's on 22,551 lines; evaluation refuses hiding | 2 of 2 fail |
| `encoder/core/tests/tables.rs` | The committed tables load with the right checksums; another schema version, a field the crate does not write, a tampered dictionary or tampered description rows are refused (and not just because the encoder is unbuilt) | 5 of 5 fail |
| `engine/test/encoder4.test.js` | Loader, schema identity, stale add-on refused, the encoder is outside `calc/`'s build hash, block header and counts, `encode` = `encodeText`, refusals, the hiding draw, `VESB` frames with CRC | fail: `engine/src/encoder4` does not exist (the `calc/` test passes) |
| `tests/phase4/test_rsenc.py` | (b) Every scripted position (56 values, 17 revealed, 50 history) through Rust, byte-identical, also per encoder group; the 4.8 / 4.13 / 4.25a expectations on the Rust arrays; sampled open and closed games; masked games; the hiding draw; 4.14b, 4.15a and 4.25b pairs; refusals agree; table refusals | fail: the Rust encoder is not built |
| `tests/phase4/test_rsenc_bridge.py` | (c) Over the real bridge the arrays Python receives equal `Encoder4`'s (open, closed, evaluation); without echo only the arrays cross; another schema refused; Python `VESB` frames; foreign blocks refused | fail: no encoder mode in the bridge, no `encode_with_block`, decoder not built |
| `engine/tools/encoder_identity.js --positions N --seed S` | (a) The identity harness of 4.28a | exits 2: "the Rust encoder is not available" |
| `verify phase-4 --only 4.28a,4.28b,4.28c --dev` | The three new checks | fail |

### Build order from here

1. `pyjson` and `names` until their fixture tests pass; then `tables`.
2. The groups in the Python order (board: tokens, mons and moves; field; facts with the closed-sheet rule and the sort key; options; history; the name mask), each run through `test_rsenc.py`'s per-group test as it lands.
3. `wire` (both sides), `engine/src/encoder4`, `vespasian/rsenc/build.py`.
4. Worker encoder mode, `VESB` frames, the hello check (`test_rsenc_bridge.py`, `encoder4.test.js`).
5. The identity harness at development counts (dev seeds registered), then `throughput4` with decoding and a 4.16 development figure.
6. The formal 4.28a (100,000 decisions, 8 shards) runs with the rest of the formal call after Phase 3 commits.

## Rust encoder: built (2026-12-16)

Everything in "Build order from here" steps 1-5 is done in the worktree (at most 2 processes; Phase 3's 3.7 speed run was not running). The Python encoder is unchanged and stays the answer key.

**What was built.** The crate `encoder/core` (a line-by-line port of `vespasian/encoder`: JSON with Python's semantics, Python's arithmetic and lookups, the layout, the tables, tokens, mons and moves, field, facts with the closed-sheet rule and the canonical sort key, options, history, the name mask, the wire block), the add-on `encoder/node`, the loader `engine/src/encoder4`, the decoder `vespasian/rsenc/wire.py`, the build command `vespasian/rsenc/build.py`, `VESB` frames in both protocol files, the worker's encoder mode, the bridge's `encoder=` option with the hello check (`EncoderMismatch`), and `throughput4` with decoding. Small build decisions are in decisions.md ("Made during build", the rows starting "Phase 4 Rust encoder:" and "Phase 4 throughput4 with the Rust encoder").

**Tests.** Every test written first now passes, unchanged: the crate's own tests (pyjson 5, names 2, tables 5), `encoder4.test.js` (8), `test_rsenc.py` (29), `test_rsenc_bridge.py` (7), and `test_bench4.py`.

**4.28a identity at the full count (development seeds, information only).** Two shards of 50,000 decisions on the registered development seeds 533572030 and 136781393, rules alternating open and closed by game, names hidden by the per-game draw, teams and moves in the worker's per-game shuffle, every 10th decision also compared after 4.26b's reordering:

| | Shard 533572030 | Shard 136781393 | Total |
|---|---|---|---|
| Decisions with more than one option | 50,000 | 50,000 | 100,000 |
| Also compared: forced decisions / reordered variants | 3,214 / 5,321 | 3,139 / 5,313 | 6,353 / 10,634 |
| Open / closed | 25,046 / 24,954 | 25,113 / 24,887 | 50,159 / 49,841 |
| Names hidden / team preview | 13,366 / 4,062 | 11,865 / 4,042 | 25,231 / 8,104 |
| Games | 2,031 | 2,021 | 4,052 |
| **Differing positions / differing bytes / one-sided refusals** | **0 / 0 / 0** | **0 / 0 / 0** | **0 / 0 / 0** |

Every coverage minimum of 4.28a is met. A first 3,000-decision check (seed 9101) also gave 0 differences.

**`verify phase-4 --dev --only 4.28a,4.28b,4.28c,reg`** (run seed 347326862): 4.28a, 4.28b and 4.28c pass. `reg` fails only on the same 6 Phase 3 Node tests as in the earlier development calls (3.8 x3, 3.1c, 3.13b x2: Phase 3's unfinished work, not in this branch). Everything else passed: Python 529, Node 373 of 380 (1 skipped on purpose), phase0, cargo.

**Encoder cost (information only; the machine was under heavy load from Phase 3's runs, load average 10-48, so every figure is inflated).**

- In the worker (`throughput4`, 2 workers, 180 s, development seed 808427676, rules open): the Rust encoder took **1,143 µs per decision** (the add-on's own counters), and decoding in the bridge took **103 µs**. There were 0 encode errors and 0 worker deaths, and the run gave 121.8 decisions per second with facts and arrays. The same run's facts cost 9,239 µs per decision, against 3,844 µs on the quiet machine in the earlier development figure, so the load inflated costs about 2.4 times. The quiet-machine Rust figure is probably near 500 µs.
- In the identity harness (same position, same process): Rust 1,540 / 1,740 µs and Python 4,114 / 4,636 µs per decision (shards 1 / 2). Both figures include parsing the facts text.
- The Python side of the bridge no longer encodes. It now spends about 100 µs per decision decoding, against 1,558 µs encoding before (quiet machine). That was the bottleneck the 4.16 risk note named.
- Not counted in the figure above: the worker's `JSON.stringify` of obs4 and options before each call.
- Possible further speed-up, not done (not needed for correctness, and no quiet machine to measure on): pass the observation without the JSON round trip. Profiling shows most of the remaining time is in JSON parsing and the facts sort key.

**Not done here.** The formal 4.28a (100,000 decisions, 8 shards, fresh seeds) runs with the rest of the formal call after Phase 3 commits. The formal 4.16 runs started cool on the quiet machine.

## Rust encoder in match mode (2026-12-16, after an independent review)

**What the review found.** The Rust encoder worked only in play mode: `BridgeServer` refused the `encoder` option in any other mode, and play mode builds its games from a per-worker pool without the per-game shuffle. Self-play, training and evaluation games run in match mode (`vespasian/selfplay/actor.py`'s programs and `trajectory.py` send `shuffle: true`), so that path could not get arrays from Rust, and the design text above claimed a shuffle-before-encoding that only match mode has. Three smaller findings: the 4.28a harness observed, computed facts for and encoded forced decisions, which the worker never does (and `Observer4.observe` keeps state, so positions could drift from the worker's); 4.28a never compared the block header's names-hidden flag and dropped-Illusion count; 4.28b repeated 4.15a through Rust for only 2 of 6 sheet x timing cases and did not repeat 4.15b or 4.14a's unknown values.

**What changed** (decisions.md rows "Phase 4 Rust encoder in match mode (the self-play path)", "Phase 4 Rust encoder: what is left to Phase 5", "Phase 4 check 4.28d and the identity harness fixes"):

- `engine/src/worker.js`: match mode accepts `encoder`. The spec's teams are shuffled first (unchanged), each `py` side gets an `Observer4` (rules from the spec, else the option), the worker runs a fact session for these games when the config has facts, and each decision with more than one option is encoded in Rust as in play mode. Decide frames: VESB `{t, w, g, s, q, f, kind, rq, n, hidden}` + block (echo adds `gs`, `obs4`, `opts4`, `facts`). Hiding is drawn from the spec's seed and the game's purpose (spec `purpose`, else the option's). Trace entries of Python-answered choices carry `a`.
- `vespasian/bridge/server.py`: the option is accepted in match mode; fact decisions are counted there too.
- `vespasian/rsenc/frames.py` (`Arrays4`): the actor's encoder for Rust frames (decode, collate with `opt_mask`, `server_option()`). `vespasian/selfplay/actor.py` reads either kind of frame through the matching encoder and refuses a mix; `trajectory.py` checks answers and reads labels from the trace's `a` when a frame has no legal list. Phase 2's thin-slice self-play is unchanged (it never used the Phase 4 encoder). Left to Phase 5: the legal-index-to-row mapping in the model, the opponent-prediction arrays from Rust frames, and packing Rust-frame positions for the learner (`TrainProgram` refuses until then).
- 4.28a harness (`engine/tools/encoder_identity.js`): forced decisions are handled as the worker handles them (choice sent at once; nothing observed, computed, encoded or compared). `vespasian/rsenc/peer.py` compares the header too (`client.compare_block`); 4.28a requires 0 header mismatches.
- 4.28b (`tests/phase4/test_rsenc.py`): 4.15a through Rust in all six sheet x timing cases, 4.15b, and 4.14a's unknown values on the Rust arrays.
- New check 4.28d (`vespasian/rsenc/match_identity.py`, `tests/phase4/test_rsenc_match.py`), marks in `thresholds4.py`, pinned in `test_thresholds4.py`.


**Results (development; machine loaded by Phase 3's bug hunt; at most 2 processes).** `verify phase-4 --dev --only 4.28a,4.28b,4.28c,4.28d` (run seed 154704853, registered; commit 8969b15; `VESPASIAN_DEV_PROCESSES=1`): all four pass.

- **4.28d** (1 match-mode worker, facts in verify mode, 384 s): 20,000 decisions from 891 games (883 finished, 0 crashed; 178 Python-vs-random-bot games), open 9,846 / closed 10,154, training 14,952 / evaluation 5,048, names hidden 3,575, team preview 1,603. **0 differing positions, 0 differing bytes, 0 header mismatches** (49 fact rows dropped for Illusion, each count equal on both sides), 0 one-sided refusals, 0 hidden-draw mismatches, 0 `n` mismatches, 0 frames with a Phase 2 field, 0 encode / fact errors, 0 worker deaths. All 1,603 team-preview observations were in `gameShuffle`'s order, and all 1,603 differed from the unshuffled order. Fast tests (`test_rsenc_match.py`, 5) pass, the shuffle-off negative control included.
- **4.28a** (development count 2,000, one shard, with the forced-decision and header fixes): 2,001 decisions, 132 forced (not compared, as in the worker), 200 reordered, open 971 / closed 1,030, hidden 661, preview 172: 0 differing positions, bytes or header fields, 0 refusals.
- **4.28b**: pass (pytest, with 4.15a in all six cases, 4.15b and 4.14a on the Rust arrays; cargo 12 passed). **4.28c**: pass.
- Other runs: `tests/phase4` all pass; `tests/phase2` all pass with the bridge narrowed to one worker (a local-only pytest plugin, because of the 2-process limit) except `test_runner.py::test_smoke_attempt_writes_every_attempt_check`, which fails the same way on the commit before this change under the same narrowing (one worker gives the smoke attempt too few decisions for a learner update); `engine/test/encoder4.test.js` and `worker_match.test.js` pass; the encoder crate's tests pass. `reg` was not run here: it starts the frozen 8-worker bridge, above the 2-process limit.
- Smokes (information only): `throughput4` play mode, 1 worker, 60 s: 32.9 decisions/s with facts and arrays, Rust encode 2,008 µs and decode 143 µs per decision, 0 encode errors, 0 deaths. Match-mode self-play (`TrainProgram` selfplay, `Actor(Arrays4())`, a stand-in model, 1 worker): 10 games, 286 decisions, 231 trajectory steps, 204 labelled from the trace's `a`, 0 encode errors, 0 discarded.

## Formal results on the final code (2026-12-22)

Commit 496868d, calculator build 731bab52. 4.27 passed earlier the same day and was left out on purpose: that code is unchanged and it would rewrite the kept exposure table. 4.16 is timed and runs after the soak; `reg` is the whole fast suite, run alone afterwards. 4.15b failed once in this round on a checker gap (Encore's length depends on the visible turn order; commit 2c1a6e6) and passes with the fixed checker. Earlier today 4.20 failed on the old calculator build (Electro Shot in rain) and 4.15b on the Illusion history bug; both causes are fixed.

| ID | Measured (short; full values in verify.json) | Result | Finished (UTC) | Run seed |
|---|---|---|---|---|
| 4.0a | {"settings": {"format_id": "gen9championsvgc2026regmd", "showdown_commit": "24c80eefdadc02bbcac1d3a3e69c9f89dad244f7", "workers": 8, "transport": "tcp-loopba... | pass | 2026-12-22 08:50 | 7723871570392947162 |
| 4.0b | {"run_seed": 7723871570392947162, "seeds": {"pairs:spread-observed": 1492636405}, "overlap": [], "registers": ["/Users/akhilvarma/Developer/vespasian/.cache/... | pass | 2026-12-22 08:50 | 7723871570392947162 |
| 4.0c | {"long_jobs": [], "failed": [], "progress_file": "/Users/akhilvarma/Developer/vespasian/.cache/worktrees/p8/runs/phase-4/progress.jsonl", "note": "no job of ... | pass | 2026-12-22 08:50 | 7723871570392947162 |
| 4.1a | {"teams": 100000, "valid": 100000, "invalid": 0, "valid_fraction": 1.0, "examples": [], "regmc_would_reject": 3344, "redraws": {"teams": 102938, "spreadRedra... | pass | 2026-12-22 08:10 | 5169347436444715930 |
| 4.1b | {"generator_format_id": "gen9championsvgc2026regmd", "validator_format_id": "gen9championsvgc2026regmd", "engine_format_id": "gen9championsvgc2026regmd", "fr... | pass | 2026-12-22 08:10 | 5169347436444715930 |
| 4.2 | {"teams": 100000, "outside_pool": 0, "examples": [], "generator_pool_label_mismatch": 0} | pass | 2026-12-22 08:10 | 5169347436444715930 |
| 4.3a | {"teams": 100000, "outside_pool": 0, "examples": [], "generator_pool_label_mismatch": 0} | pass | 2026-12-22 08:10 | 5169347436444715930 |
| 4.3b | {"usage_spreads": 540123, "listed": 540123, "not_listed": 0, "listed_fraction": 1.0, "examples": [], "row_mismatch": 0, "row_examples": []} | pass | 2026-12-22 08:10 | 5169347436444715930 |
| 4.3c | {"teams": 100000, "valid": 100000, "valid_fraction": 1.0} | pass | 2026-12-22 08:10 | 5169347436444715930 |
| 4.3d | {"teams": 100000, "random_share": 0.70104, "archetype_share": 0.29896, "standard_error": 0.0014491376746189437, "tolerance_used": 0.01, "pairings": {"rr": 24... | pass | 2026-12-22 08:10 | 5169347436444715930 |
| 4.3e | {"sha256": "fb02017f0fdfae5413dee62f56fc2b307b79beb9cbc06562852579d4c15d1ddd", "sha256_file": "fb02017f0fdfae5413dee62f56fc2b307b79beb9cbc06562852579d4c15d1d... | pass | 2026-12-22 08:10 | 5169347436444715930 |
| 4.3f | {"eligible_species": 100, "random_slots": 420624, "equal_share": 4206.24, "item_clause": {"rule": "option C with the guard (user decision 2026-12-16)", "rand... | pass | 2026-12-22 08:10 | 5169347436444715930 |
| 4.3g | {"unmodified_teams": 10000, "unmodified_holders": {"0": 817, "1": 9183}, "rule": "at most one Mega Stone holder per team", "random_part_teams": 70104, "rando... | pass | 2026-12-22 08:10 | 5169347436444715930 |
| 4.3h | {"pool": 100, "with_random_doubles_set": 100, "in_an_archetype_team": 100, "unreachable": []} | pass | 2026-12-22 08:10 | 5169347436444715930 |
| 4.4a | {"random": {"pokemon": 420624, "unusual": 42112, "share": 0.10011792004260336, "pass": true, "standard_error": 0.00046256655655158024}, "archetype": {"pokemo... | pass | 2026-12-22 08:10 | 5169347436444715930 |
| 4.4b | {"unusual_spreads": 59877, "right_shape": 59877, "wrong_shape": 0, "fraction": 1.0, "examples": [], "all_teams_legal": true} | pass | 2026-12-22 08:10 | 5169347436444715930 |
| 4.5 | {"random_part_teams": 70104, "distinct": 70102, "distinct_fraction": 0.9999714709574347, "teammate_affinity": {"generated": 0.006918113082994208, "regrouped_... | pass | 2026-12-22 08:10 | 5169347436444715930 |
| 4.6 | {"seeds": 1000, "same_in_process_a": 1000, "same_in_process_b": 1000, "same_across_processes": 1000, "different": []} | pass | 2026-12-22 08:10 | 5169347436444715930 |
| 4.17 | {"ok": true, "node": {"tests": 16, "pass": 15, "fail": 0, "failed": [], "returncode": 0, "seconds": 4.1, "files": ["engine/test/archetypes.test.js"], "patter... | pass | 2026-12-22 08:10 | 5169347436444715930 |
| 4.18 | {"entries": 349, "withRow": 143, "ported": 133, "covered": 133, "notComputed": 0, "notAffecting": 10, "missing": [], "byKind": {"ability": {"entries": 96, "w... | pass | 2026-12-22 08:10 | 5169347436444715930 |
| 4.19 | {"top25": {"list": "the top 25 of the frozen pool (5.5's reduced pool and 6.8's list)", "teams": 10000, "outside_list": 0, "archetype_teams_that_fit": 7, "us... | pass | 2026-12-22 08:11 | 5169347436444715930 |
| 4.20 | {"games": 2000, "observations": 98831, "truthRuledOut": 0, "errors": 0, "unusualNotContained": 0, "unusualChecked": 5676, "phase3_passed_all_shards": true, "... | pass | 2026-12-22 08:27 | 5169347436444715930 |
| 4.21 | {"ok": true, "pytest": {"tests": 9, "failures": 0, "errors": 0, "skipped": 0, "failed": [], "returncode": 0, "seconds": 0.8, "args": ["tests/phase4/test_dict... | pass | 2026-12-22 08:27 | 5169347436444715930 |
| 4.22 | {"ok": true, "node": {"tests": 5, "pass": 5, "fail": 0, "failed": [], "returncode": 0, "seconds": 0.4, "files": ["engine/test/dictionary.test.js"], "pattern"... | pass | 2026-12-22 08:27 | 5169347436444715930 |
| 4.23a | {"ok": true, "pytest": {"tests": 1, "failures": 0, "errors": 0, "skipped": 0, "failed": [], "returncode": 0, "seconds": 0.3, "args": ["tests/phase4/test_desc... | pass | 2026-12-22 08:27 | 5169347436444715930 |
| 4.23b | {"ok": true, "pytest": {"tests": 3, "failures": 0, "errors": 0, "skipped": 0, "failed": [], "returncode": 0, "seconds": 0.3, "args": ["tests/phase4/test_desc... | pass | 2026-12-22 08:27 | 5169347436444715930 |
| 4.23c | {"ok": true, "pytest": {"tests": 1, "failures": 0, "errors": 0, "skipped": 0, "failed": [], "returncode": 0, "seconds": 0.3, "args": ["tests/phase4/test_desc... | pass | 2026-12-22 08:27 | 5169347436444715930 |
| 4.23d | {"ok": true, "pytest": {"tests": 3, "failures": 0, "errors": 0, "skipped": 0, "failed": [], "returncode": 0, "seconds": 0.5, "args": ["tests/phase4/test_desc... | pass | 2026-12-22 08:27 | 5169347436444715930 |
| 4.23e | {"ok": true, "pytest": {"tests": 5, "failures": 0, "errors": 0, "skipped": 0, "failed": [], "returncode": 0, "seconds": 0.7, "args": ["tests/phase4/test_desc... | pass | 2026-12-22 08:27 | 5169347436444715930 |
| 4.24a | {"games": 10000, "share": 0.2438, "pure": true, "constant": 0.25} | pass | 2026-12-22 08:27 | 5169347436444715930 |
| 4.24b | {"decisions_masked": 2000, "bad": 0, "tests": {"ok": true, "pytest": {"tests": 2, "failures": 0, "errors": 0, "skipped": 0, "failed": [], "returncode": 0, "s... | pass | 2026-12-22 08:36 | 5169347436444715930 |
| 4.24c | {"games": 10000, "evaluation_hidden": 0, "request_refused": true} | pass | 2026-12-22 08:36 | 5169347436444715930 |
| 4.7a | {"ok": true, "pytest": {"tests": 6, "failures": 0, "errors": 0, "skipped": 0, "failed": [], "returncode": 0, "seconds": 0.3, "args": ["tests/phase4/test_sche... | pass | 2026-12-22 08:36 | 5169347436444715930 |
| 4.7b | {"decisions": 104100, "previews": 8000, "turns": 96100, "shape_sets": 1, "bad_shape": 0, "encode_ms_mean": 1.717924197199043} | pass | 2026-12-22 08:36 | 5169347436444715930 |
| 4.8 | {"ok": true, "pytest": {"tests": 57, "failures": 0, "errors": 0, "skipped": 0, "failed": [], "returncode": 0, "seconds": 31.0, "args": ["tests/phase4/test_va... | pass | 2026-12-22 08:36 | 5169347436444715930 |
| 4.9 | {"games_asked": 4000, "decisions": 104100, "nonfinite": 0, "out_of_range": 0, "bad_category": 0, "unknown_ids": 0, "examples": [], "facts_dropped_illusion": 0} | pass | 2026-12-22 08:36 | 5169347436444715930 |
| 4.10 | {"pairs": 1000, "differing": 0, "differing_outside_observed": 0, "with_any_difference": 0, "examples": [], "asked": 1000} | pass | 2026-12-22 08:36 | 5169347436444715930 |
| 4.11a | {"ok": true, "pytest": {"tests": 2, "failures": 0, "errors": 0, "skipped": 0, "failed": [], "returncode": 0, "seconds": 0.2, "args": ["tests/phase4/test_sche... | pass | 2026-12-22 08:36 | 5169347436444715930 |
| 4.11b | {"ok": true, "pytest": {"tests": 1, "failures": 0, "errors": 0, "skipped": 0, "failed": [], "returncode": 0, "seconds": 0.2, "args": ["tests/phase4/test_sche... | pass | 2026-12-22 08:36 | 5169347436444715930 |
| 4.12 | {"decisions": 104100, "marker_unknown": 0, "rules_wrong": 0} | pass | 2026-12-22 08:36 | 5169347436444715930 |
| 4.13 | {"ok": true, "pytest": {"tests": 19, "failures": 0, "errors": 0, "skipped": 0, "failed": [], "returncode": 0, "seconds": 9.1, "args": ["tests/phase4/test_rev... | pass | 2026-12-22 08:37 | 5169347436444715930 |
| 4.14a | {"decisions": 2200, "unknown_checked": 63612, "unknown_carrying": 0, "rules_wrong": 0} | pass | 2026-12-22 08:37 | 5169347436444715930 |
| 4.14b | {"item": {"pairs": 500, "differing": 0, "differing_outside_observed": 0, "with_any_difference": 0, "examples": [], "asked": 500}, "move": {"pairs": 500, "dif... | pass | 2026-12-22 08:38 | 5169347436444715930 |
| 4.14c | {"closed_decisions": 2200, "closed_bad_shape": 0, "open_bad_shape": 0, "shape_sets": [1, 1]} | pass | 2026-12-22 08:38 | 5169347436444715930 |
| 4.15a | {"by_mode_and_moment": {"open:preview": {"pairs": 100, "differing": 0, "differing_outside_observed": 0, "with_any_difference": 0, "examples": [], "asked": 10... | pass | 2026-12-22 08:39 | 5169347436444715930 |
| 4.15b | {"pairs": 500, "differing": 0, "differing_outside_observed": 0, "with_any_difference": 467, "examples": [], "asked": 500} | pass | 2026-12-22 08:50 | 7723871570392947162 |
| 4.16 | | not in this round | | |
| 4.25a | {"scenarios": 50, "ok": true, "pytest": {"tests": 109, "failures": 0, "errors": 0, "skipped": 0, "failed": [], "returncode": 0, "seconds": 73.1, "args": ["te... | pass | 2026-12-22 08:41 | 5169347436444715930 |
| 4.25b | {"pairs": 200, "differing": 0, "differing_outside_observed": 0, "with_any_difference": 0, "examples": [], "asked": 200} | pass | 2026-12-22 08:41 | 5169347436444715930 |
| 4.26a | {"games": 10000, "team": ["Hatterene", "Gengar", "Drampa", "Salamence", "Staraptor", "Scizor"], "teamOrders": 720, "moveOrders": [24, 24, 24, 24, 24, 24], "p... | pass | 2026-12-22 08:41 | 5169347436444715930 |
| 4.26b | {"schema_test": {"ok": true, "pytest": {"tests": 1, "failures": 0, "errors": 0, "skipped": 0, "failed": [], "returncode": 0, "seconds": 0.5, "args": ["tests/... | pass | 2026-12-22 08:41 | 5169347436444715930 |
| 4.27 | | not in this round | | |
| 4.28a | {"positions": 100004, "forced": 6422, "variants": 10000, "games": 4096, "open": 50337, "closed": 49667, "hidden": 24920, "preview": 8192, "differing_position... | pass | 2026-12-22 08:47 | 5169347436444715930 |
| 4.28b | {"ok": true, "pytest": {"tests": 35, "failures": 0, "errors": 0, "skipped": 0, "failed": [], "returncode": 0, "seconds": 30.3, "args": ["tests/phase4/test_rs... | pass | 2026-12-22 08:48 | 5169347436444715930 |
| 4.28c | {"ok": true, "pytest": {"tests": 7, "failures": 0, "errors": 0, "skipped": 0, "failed": [], "returncode": 0, "seconds": 8.8, "args": ["tests/phase4/test_rsen... | pass | 2026-12-22 08:48 | 5169347436444715930 |
| 4.28d | {"decisions": 20000, "games_started": 921, "games_finished": 863, "games_crashed": 0, "py_vs_bot_games": 184, "open": 9784, "closed": 10216, "training": 1484... | pass | 2026-12-22 08:49 | 5169347436444715930 |
| reg | | not in this round | | |
| exit | | not in this round | | |
