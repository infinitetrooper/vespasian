# Phase 3 verification report: our own fact calculator in Rust, built and verified [B7 amended]

**Status (2026-12-20): passed. All 75 formal checks pass on build 0b970865ed1f... (see "Formal result" below), checked by the independent checker; 3.8 (the bot switch to the verified calculator, yardstick v1) passed last; calc/manifest.json is written. The "Measured" and "Result" columns of "Every check" are filled from `runs/phase-3/formal-combined/verify.json`.** Written 2026-12-15 (started about 12:25 IST, on mains power). This file is the Phase 3 report: the goals and every check are copied from the plan (docs/implementation-plan.md, Phase 3) with their wording kept; checks this phase adds are marked "Added".

**Leak fix re-check (2026-12-21): passed.** The 2026-12-20/21 leak fix changed the state reader only while an opponent holds an Illusion user; by the user's decision (option C, "just limit to illusion tests only, limited focused test") it was re-checked on 60 narrowing games and 400 state points where every game holds an Illusion user (Zoroark-Hisui), reference cross-check on, with Phase 3's own marks (3.10b, 3.11a-c/f/g, 3.16a real-game part, 3.16b, 3.16c, 3.15a, 3.15b) and the scripted Illusion unit tests: all pass, 0 mismatches, 0 errors. Report: [phase-3-illusion-check-2026-12-21.md](phase-3-illusion-check-2026-12-21.md).

## What this phase is for (in plain English)

The model will be shown "facts" every turn: how much damage each move can do to each target, whether it can knock the target out, who moves first, and how likely each of these is given what the opponent might have invested in its stats. If a fact is wrong, the model learns something false, and nobody would notice from win rates alone. Phase 0 showed that the two existing ways of getting these facts don't work for us: Showdown's own damage code is exact but about 1,000 times too slow, and Smogon's standalone calculator is fast-ish but wrong on 2.6% of attacks.

So this phase writes **our own calculator in Rust** (a fast compiled language), translated line by line from Showdown's own damage code at the pinned commit, and then proves, at very large scale, that it gives **exactly** the same numbers as Showdown: all 16 possible damage rolls, with and without a critical hit, number for number. "Close" doesn't count. A case we can't make exact is marked "not computed" instead of being guessed, and at most 1% of attacks may be marked that way.

The proof has several independent parts: a suite of at least 150 hand-picked situations, at least 2,000,000 randomly generated situations (user decision 2026-12-16; was 5,000,000) weighted towards rare items and abilities, at least 20,000 attacks from real simulated games, exact speed and move-order checks, checks of the probability and "narrowing" logic (ruling out stat spreads the opponent can't have), and checks that the program reading the battle into the calculator copies every value exactly. Every comparison is against Showdown itself (its own damage function run on a copy of the battle), never against numbers typed by hand and never against Smogon's calculator.

It also has to be fast enough: with all facts switched on, the simulator must still produce at least **F = 800** decisions per second (978 until the user lowered it on 2026-12-16; measured starting cool), so the learner is never starved. Only if it isn't fast enough may a cache be added, and only if the cache is proven to give identical answers.

Last, once everything has passed, the max-damage yardstick bot is switched from Smogon's calculator to the verified Rust calculator and frozen as "yardstick v1".

**Words used in this report.**
- **The reference**: Showdown's own damage function run on a copy of the battle, with only the damage roll and the critical hit forced (Phase 0's "candidate A"). It is the answer key for every check. It is test-only.
- **The calculator**: our Rust code. **The binding**: the glue that lets the Node simulator workers call the Rust code directly, inside the same process.
- **The state reader**: the code that copies what the player can see of the battle into the calculator's compact input.
- **Handler**: a piece of Showdown's data code that changes damage or speed (an item like Choice Band, an ability like Huge Power, a move's special rule, a field effect like Rain).
- **Spread**: a Pokémon's Stat Points and nature. The opponent's spread is hidden; the calculator works with all legal spreads (the guaranteed range) and with the spreads people actually use, grouped into 10-20 **buckets** (the probabilities).
- **Development run** vs **formal run**: development runs are part of writing the code and don't count as attempts; a formal run is the real test at full count on fresh random seeds, and a mismatch there is a failed attempt (at most 3 per check).
- **Build hash**: a fingerprint of the calculator's source code and its locked dependency list. Every formal result carries it, and all must be equal (3.21).

## Goals (copied from implementation-plan.md, Phase 3)

**Risk retired:** a wrong fact (damage range, speed order, KO flag, a wrongly ruled-out spread) silently teaches the model something false, and nobody would notice from win rates. Since **[B7 amended]** the facts come from **our own calculator, written in Rust and ported from Showdown's own damage code**, so there is a second risk: the port differs from Showdown somewhere. This phase builds the calculator and proves, exactly and at scale, that it doesn't. Placed right after the learning proof because it's the next-largest source of silent error and because the full encoder (Phase 4) needs it.

**Depends on:** Phase 1; **B7 amended** (recorded in 0.14); B4 and C13 (the pool from 1.9); C10, C11, C12, C18; pinned Showdown **[A4]**; Rust (`rustc`, `cargo`) on the PATH, installed laptop-wide by the user through Homebrew.

> **Verification is the top priority of the whole build [B7 amended]: it uses all the time it needs.** There is no time cap on this phase **[No phase time caps]**. No count below is sampled down, shortened or skipped because the reference is slow. Every check is frozen at **100% / 0 mismatches on computed facts**. The only relief is the 'not computed' marker **[C12]**, bounded at ≤ 1% of sampled attacks (3.12).

### Why our own calculator

Phase 0 (0.8) measured the two existing code paths. Showdown's own damage function on a copied battle gives about 1 decision per second. Smogon's standalone calculator gives 30–170 decisions per second and was wrong on 2.6% of attacks. The learner uses about 780 decisions per second, so the **[C18]** floor F is about 1,200. Neither path can be used for the facts the model sees. The user decided **[B7 amended]**: write our own, fast and exact.

### What is built

1. **The calculator, a Rust library, ported from the pinned Showdown commit [A4].** The source is Showdown's own damage code, not Smogon's:
   - the core damage formula in the simulator's battle actions (`sim/battle-actions.ts`: base damage, the damage roll, spread reduction, weather, critical hits, same-type bonus, type effectiveness, burn, the final modifier chain), with Showdown's integer arithmetic reproduced exactly (its truncation steps and its 4096-based modifier chaining);
   - **every damage-affecting handler** in Showdown's items, abilities, moves and conditions data (weather, terrain, status, screens and other side and field conditions, ally effects), and any override of these that the Champions format makes in the pinned commit;
   - the speed and move-order code (effective speed with every speed modifier, Tailwind, Trick Room, priority) for the speed facts.
   - **Smogon's calculator is only a guide** for reading and structure. It is never a source of expected values and is never called for a fact the model sees.
2. **A handler table generated from Showdown's own data**, not typed by hand: every item, ability, move and condition in the pinned Champions data (all of Reg M-D) that has a handler on a damage- or speed-affecting event, each with one status: *ported* (with the Showdown file and handler it was ported from), *not computed* (with the cause, **[C12]**), or *not damage- or speed-affecting* (with the reason). The coverage check (3.1) and the differential generator (3.14) both read this table.
3. **The state reader.** Inside each Node simulator worker it reads the battle object (the player's view, as Phase 1 defines it) into the calculator's compact input. Verified exact in 3.15.
4. **The in-process binding.** The calculator is called from inside the Node simulator workers, as a napi-rs native addon or as WebAssembly, so battle state is never shipped to another process. Which of the two is the workflow's choice, recorded as a workflow reading (3.17).
5. **Probabilities and narrowing [C11]** on top of the calculator: buckets, usage-weighted odds, in-game narrowing.
6. **The reference (test only): candidate A from 0.8**, Showdown's own damage function run on a copied battle. It is the oracle for every check in this phase. It is far too slow for training and is never used to produce a fact the model sees.

Showdown still runs every battle. The calculator computes only the facts the model sees.

### Built for speed, without giving up exactness

- **Modifiers are worked out once per matchup** (attacker + move + one specific target).
- **The 10–20 spread guesses × 16 damage rolls are computed as one batch** per matchup.
- **Stat-dependent moves** (Foul Play, Body Press, Gyro Ball and the like, read from the handler table) are worked out **per guess**, never once per matchup.
- **Built uncached first** and measured against F (3.7). **Caching is added only if the uncached speed misses F, and only if cached answers are proven identical to uncached ones** (3.18). If caching can't be made exact it is dropped, and the workflow stops and asks.
- **If the exact calculator still misses F, the workflow stops and asks.** It never cuts facts, narrows the C10 scope, weakens a check, or falls back to Smogon's calculator or any approximate path.

### Rust on this Mac

- Rust was installed laptop-wide by the user (Homebrew; `rustc` and `cargo` on the PATH). The project **uses that installation and never removes, upgrades or replaces it**. No other toolchain is installed (no rustup, no toolchain file that would fetch a different version).
- The project **pins nothing it can't build with the installed version**: every crate version in the committed `Cargo.lock` builds with it (`cargo build --release --locked`), and the installed version is recorded in the phase report.
- **Crates are downloaded into the project**, not the home folder: `CARGO_HOME=.cache/cargo` (set by the project's build command), or vendored under `.cache/` if that is more practical; build output goes to a git-ignored folder in the project. They follow the usual cleanup rules: what turns out not to be needed is deleted when the phase ends, and the report lists what was downloaded and kept.

### Ground truth is always Showdown's own result

Expected values come from running the pinned simulator, never from numbers typed by hand and never from Smogon's calculator. For a what-if fact (a benched Pokémon as the target, a Mega form before it has Mega Evolved) the ground truth is the simulator run on a copy of the battle in which that switch or Mega Evolution has actually been carried out.

**What "exact" means in this phase (the comparison every check below uses).** For one attacker, move, target and battle state with the true spreads known: the reference runs Showdown's own damage function on a copy of the battle once for each of the **16 damage rolls**, with the roll forced, without a critical hit and again with one forced. That gives two ordered lists of 16 numbers. The calculator's two lists must **equal them number for number**. "The predicted set contains the damage that was dealt" is not enough and is not what is tested. Multi-hit moves are compared hit by hit; fixed-damage moves, immunities and zero-damage results are compared as values too, along with the type multiplier and accuracy.

### What is computed [C10]

Every turn, from the player's view only:
- my 2 active Pokémon's moves against their 2 actives, and theirs against mine;
- their actives' moves against each of my benched Pokémon;
- my actives' moves against each of their not-currently-active Pokémon from the sheet, each with its status (seen, known brought, not yet seen);
- once, at team preview, a 6-against-6 table;
- while my Mega is unused: my stone holder as its Mega form, attacking and being attacked, plus its speed;
- while their Mega is unused: the same for their stone holder's Mega form.

**Per pair [C10, C11]:** the guaranteed damage range over every legal spread and nature; a usage-weighted probability (for example "KO chance 70%", "you outspeed 46%") over the spreads people actually run on that Pokémon, grouped into about 10–20 buckets per Pokémon from the pinned stats; certain-KO and possible-KO flags; accuracy; type multiplier; faster/slower probability. During the game, observations (who moved first, damage dealt and taken) rule out buckets that couldn't have produced them. Usage stats enter the inputs only as this prior about spreads, never as play advice.

**Every fact carries a 'not computed' marker [C12].** A fact is either exact or marked 'not computed'. The 100% thresholds below apply to every fact marked as computed.

**Teams for this phase:** a provisional form of the generator's random part (Showdown's random-doubles sets for pool species, spreads from the stats table, 10% unusual). Phase 4 verifies the real generator and repeats the narrowing check on it (4.20).

### How attempts and time work in this phase (workflow readings, logged)

- **Development runs don't count as attempts.** While the calculator is being written, the harnesses below run all the time on development seeds. A mismatch found then is ordinary work: its cause is found, the port is fixed, and the case is added to the scenario suite for good.
- **A formal run** of a check is made on the finished calculator, at the full count, on **fresh seeds never used in development**. A formal run that finds a mismatch is a failed attempt under **[A1]** (at most 3 per check, after the independent reviewer's classification). The fix is made, the case joins the suite, and **every formal run starts again in full** on new seeds, because every check depends on the same code.
- **One verified build (3.21).** Phase 3 passes only when every check has passed on the same calculator build.
- **No time cap.** The phase is reviewed every 4 hours like every other phase (see "Periodic review instead of time caps"). A long differential run that is still producing compared situations is progress.

### Checks

| Goal | Verification (pass/fail) |
|---|---|
| 3.1 Damage values are exact when all stats are known: scenario suite and coverage | **Scenario suite:** ≥ 150 scenarios, 100% pass by the exact comparison above (all 16 values, and the 16 critical-hit values, equal to Showdown's own damage function), covering at least: held items that change damage; abilities that change damage or immunity; weather; terrain; screens; spread-move reduction; critical hits; same-type bonus including after Mega Evolution; burn; stat boosts and drops; ally support effects; multi-hit and fixed-damage moves; stat-dependent moves; type immunities. Every mismatch found at any time by 3.2 or 3.14 is added as a named scenario and stays. **Coverage check (automated, read from the handler table):** every item, ability and move the pool can carry (everything the stats list for the 100 pool Pokémon **[C13]**, read from the full lists in Phase 1's kept table, plus everything in Showdown's random-doubles sets for them, plus every item Reg M-D allows and Reg M-C bans, from the list found in 1.1 **[C15]**), **and every other item, ability and move that is legal in Reg M-D**, that has a damage- or speed-affecting handler in Showdown's data appears in at least one scenario, or is on the 'not computed' list of 3.12; the check fails listing any that don't. Every row of the handler table marked "not damage- or speed-affecting" carries its reason, and an independent reviewer agent confirms each one against Showdown's source. |
| 3.2 Holds on real games, exactly **[B7 amended]** | ≥ 20,000 attacks (the plan's earlier count; B7 amended needs at least 10,000) sampled from random and max-damage games across the whole pool, in simulated games where the true spreads are known. For every computed attack: the calculator's 16 damage values and 16 critical-hit values **equal Showdown's own damage function's, number for number: 100%, 0 mismatches**; and the damage actually dealt in the game's own battle log is one of those values: 100% (this also checks the reference against the real battle). There are no "explained exceptions" among computed facts: a case that can't be made exact is switched to 'not computed' and counted under 3.12. |
| 3.3 Guaranteed ranges for the opponent's hidden spread are safe | Over ≥ 20,000 samples the range computed without knowing the spread or nature contains the true-spread result in 100%. Median range width reported (information only). |
| 3.4 Speed and move order are exact | Over ≥ 20,000 turns from real games (true stats known): each Pokémon's effective speed from the calculator **equals the value Showdown's own code gives on a copy of the battle: 100%**; the predicted order of the Pokémon on the field matches the order they actually moved, within the same priority level and excluding exact ties and random-order effects, in **100% of computed cases** (raised from ≥ 99.9%). Plus ≥ 1,000,000 generated speed situations weighted towards rare speed effects (the 3.14 generator), effective speed and order equal to Showdown's: 0 mismatches. Named scenarios pass: Tailwind, Trick Room, paralysis, speed items, weather-speed abilities, priority moves, Mega Evolution changing speed. |
| 3.5 Type matchups and KO flags agree with the ranges | "Certain KO" flag set ⇒ the target fainted, in 100% of sampled hits (excluding misses, protection and listed survive-at-1-HP effects, which are themselves tested). "No KO possible" ⇒ target survived, 100%. Type-effectiveness matches Showdown for every attacking type against every pool Pokémon and every pool Mega form (exhaustive). Accuracy matches Showdown's for every sampled move (100%). |
| 3.6 Computing facts never disturbs the game | Battle state and random-number state are identical before and after a fact computation (10,000 checks). 500 games replayed with facts on and off give identical logs. The calculator only reads: in production play it makes 0 copies of a battle and 0 calls into the simulator's damage code (counted over those 500 games). |
| 3.7 Fast enough for the learner **[C18; F = 800, started cool, user decision 2026-12-16]**, measured **uncached first** | **Run once, at the end of the formal call, only after every other check of the call has passed, on the same build (user decision 2026-12-16).** Simulator + facts, with the whole C10/C11 scope switched on, through the production binding (3.17), with **no caching of any kind**, at the B8 operating point with the B5 worker count, sustained 10 minutes: ≥ **F** decisions per second (F = 1.5 × the learner's consumption L₀ at 2 PPO passes, fixed when Phase 0 finishes; about 1,200). The report shows the cost per decision split into state reading, modifiers, the batched rolls, probabilities and narrowing. The same floor is applied again with the encoder in 4.16. **If the uncached figure is ≥ F, no cache is built** and the run configuration records "caching off". If it is below F, caching is built under 3.18 and this check is measured again with it. **If the exact calculator still misses F, the workflow stops and asks**; it does not cut the facts back or weaken any check **[C10, B7 amended]**. |
| 3.8 Max-damage bot switched to the verified calculator, then frozen | At the end of this phase, after 3.1–3.21 have passed, the bot is switched from Smogon's calculator (its Phase 1 build) to the verified Rust calculator. Phase 1's bot tests still pass; chosen option matches the C3 spec computed from the verified calculator in 100% of 5,000 decisions; tagged yardstick v1. The frozen bot makes 0 calls to Smogon's calculator (asserted). Reported, information only: over the same 5,000 decisions, how often the Phase 1 build of the bot (the one Phase 2 was measured against) chose differently from v1. |
| 3.9 Every fact group in C10 is present and right | A schema lists each group above. ≥ 40 scripted positions, 100%: each group present with the simulator's values; a benched or not-yet-active target carries its status; the preview table is computed once and matches; Mega what-if facts appear only while that side's Mega is unused and its holder is alive, and equal the simulator's result after a real Mega Evolution on a copy. On real games, ≥ 5,000 sampled what-if facts per group (bench, their non-active, own Mega, their Mega, preview) equal the copy-battle result by the exact comparison (all 16 values) in 100% of computed facts. |
| 3.10 Usage-weighted probabilities **[C11]** | Every pool Pokémon (and Mega form with its own stats entry) has at most 20 buckets, and at least 10 unless the stats list fewer distinct spreads; every listed spread belongs to exactly one bucket; bucket weights equal the summed blended usage of their members and sum to 1 (to 1e-6). Over ≥ 20,000 sampled pairs: every probability is between 0 and 1; it is 1 where the guaranteed range says certain and 0 where it says impossible (100%); it equals the weight of the remaining buckets for which the statement holds (recomputed independently, to 1e-6). The gap between the bucketed probability and the same probability over every listed spread is reported (information only). |
| 3.11 **In-game narrowing never rules out the truth [C11]** (frozen) | Over ≥ 5,000 full games, every observation, both seats: whenever a Pokémon's true spread is one of its listed spreads, the bucket holding it is **never** ruled out: **100%**. For the 10% with an unusual spread **[C17]** (outside every bucket), the guaranteed range still contains the truth in 100%. Whenever observations contradict every remaining bucket, the odds **reset to the usage prior**: 100% of such events, never an empty or non-finite set. ≥ 30 named scenarios pass, each computed with Showdown's own code: Tailwind, Trick Room, paralysis, speed items, speed abilities, stat changes, priority, exact speed ties (nothing ruled out), move-order effects, every damage roll, critical hits, spread reduction, screens, weather, terrain, items and abilities that change damage, multi-hit moves. Narrowing uses only the player's view: 200 pairs of games that differ only in something the player hasn't observed give identical odds. Narrowing never changes the guaranteed range. Average buckets remaining by turn is reported (information only). |
| 3.12 'Not computed' works as decided **[C12]** | Schema check: every fact has the marker; the test fails naming any without. A fact marked 'not computed' carries the neutral value and nothing else (scripted, 100%). Facts against a possibly disguised (Illusion) target are marked 'not computed' (scripted). The report lists every interaction switched to 'not computed' with its cause. Over the ≥ 20,000 attacks of 3.2, the share with any fact marked 'not computed' is **≤ 1%**; above 1% the build stops. The share is also reported for the differential run (3.14), per handler, as information. |
| 3.13 The exact-comparison harness can be trusted | The harness that compares the calculator with Showdown's own damage function is itself tested before the calculator exists. (a) Against a stub calculator it fails (tests fail first). (b) Planted errors: ≥ 20 deliberately wrong variants of the calculator (a rounding step moved, two modifiers swapped, one item left out, one roll off by 1, a critical hit ignored, spread reduction skipped, and the like) are each caught by the suite: 20 of 20. (c) The reference forces only the damage roll and the critical hit and nothing else, and leaves the live battle and its random-number state unchanged (10,000 checks). (d) A comparison is counted only when both sides produced all 32 values; a skipped or errored comparison fails the run, it is never dropped from the count. |
| 3.14 **Random differential testing: 0 mismatches [B7 amended]** | A generator builds battle situations directly, each set up in a real Showdown battle through the engine's own functions so the reference can run on it. It varies: attacker and defender (every pool Pokémon and Mega form, plus other Reg M-D species), their spreads and natures (usage spreads, unusual ones, extremes), move, item (held, used up, removed), ability (active, suppressed, changed), HP, status, stat boosts from −6 to +6, weather, terrain, screens, Tailwind, Trick Room, Mega state, single or spread targeting with one or two targets standing, and ally effects (partner abilities and support moves). **Weighted towards rare effects:** every *ported* row of the handler table is active in at least 2,000 situations, and at least 30% of situations have three or more modifiers active at once; the report gives the count per handler. **Formal run: at least 2,000,000 situations (user decision 2026-12-16; was 5,000,000) on a fresh seed, each compared by the exact comparison (16 values + 16 critical-hit values) through the production path (state reader, binding, batch): 0 mismatches on computed facts.** In at least 500,000 of them every one of the 10–20 batched spread guesses is compared with the reference run with that spread set, so the once-per-matchup shortcut and the per-guess handling of stat-dependent moves are proven exact. **It runs as long as it needs**; the count is never reduced. Expected: several hours to about a day of compute on this Mac (an estimate, not a limit). |
| 3.15 Reading battle state into the calculator is exact | State round-trip test against Showdown's battle object, at ≥ 100,000 decision points sampled from real games (both seats) and at every scenario state. (a) Field by field: every value the calculator receives (species and form, types including changed ones, level, own stats, HP, status, boosts, item and whether it's used up or removed, ability and whether it's suppressed or changed, the volatile conditions the handlers read, side conditions, weather, terrain, field effects with turns left, Mega state, who is standing where) equals the battle object's: 100%. (b) Round trip: a fresh Showdown battle rebuilt from the calculator's input alone (true spreads supplied) gives the same reference damage values as the original battle for every pair: 100%. (c) Completeness (automated): every battle field read by any ported handler is in the calculator's input; the test fails naming any that isn't. (d) Player's view only: 200 pairs of positions that differ only in something the player hasn't been shown give identical input. |
| 3.16 Probabilities and narrowing are exact against Showdown **[C11, B7 amended]** | The same exact-against-Showdown approach as for damage. Over ≥ 20,000 sampled pairs from real games and ≥ 200,000 generated situations (the 3.14 generator): each bucket's damage values and speed come out equal to the reference run with that bucket's spread set (100%); every probability equals the one recomputed from the reference's values by an independently written script (to 1e-6, 100%); and for every observation in the 5,000 games of 3.11, the buckets the calculator rules out are exactly the buckets ruled out when the reference's values are used instead (100%). 3.10 and 3.11 stay as frozen. |
| 3.17 Called inside the simulator workers | The calculator runs inside each Node simulator worker (napi-rs native addon or WebAssembly; see the readings table for how the choice is made). Asserted over 1,000 games: 0 extra processes, and 0 battle-state messages to another process for facts. Every check in this phase runs through the binding production uses; the scenario suite also passes as plain Rust tests, with identical values. Same input gives the same output across 3 runs and across all workers (bit for bit, 100,000 decisions). A worker that fails to load the calculator stops with a clear message; it never plays on without facts. |
| 3.18 Caching, **only if 3.7 misses F uncached**, and only if identical | If 3.7 passes uncached this check records "caching not needed; not built" and passes. Otherwise a cache is added and must be proven identical: over **at least 2,000,000 decisions in real games** (whole games, so the cache fills, ages and evicts as it would in training; Mega Evolution, form, item and ability changes included), every fact of every decision is computed both ways and compared: **100% identical, bit for bit**. Every key the cache uses is shown to contain everything the cached value depends on (automated, from the handler table's field lists). The uncached-audit hook used in training is built here: 1 in 1,000 decisions, chosen by a seeded draw that doesn't depend on the game, has every fact recomputed uncached and compared; a planted wrong cache entry is caught at the next audited decision that reads it (20 of 20). Then 3.7 is measured again with the cache on. **If caching can't be made exact it is dropped, and (since the uncached speed missed F) the workflow stops and asks.** |
| 3.19 Tied to the pinned Showdown; an upgrade re-runs everything | The calculator carries a manifest: the pinned Showdown commit and checksums of every Showdown source file it was ported from. At start-up each worker compares the manifest with the installed Showdown and **refuses to compute facts** on any difference (tested with an altered checksum and an altered commit: refused, clear message). The manifest can only be rewritten by the command that runs this phase's full suite at the full formal counts and passes. See the standing rule "A Showdown upgrade re-runs fact verification". |
| 3.20 Rust is used as agreed | `cargo build --release --locked` succeeds with the `rustc` and `cargo` found on the PATH (Homebrew); the version is in the report; `Cargo.lock` is committed. The project has no toolchain file or setting that would fetch another Rust version, and no command that installs, upgrades or removes Rust (automated search: 0 hits for `rustup`, `brew install rust`, `brew upgrade rust`, `brew uninstall rust` and the like in the project's scripts). Crates and build output are inside the project: after a clean build, the listing of `~/.cargo` is unchanged from before it, and `.cache/cargo` (or the vendored folder) holds the crates. `rustc --version` gives the same answer before and after the phase. |
| 3.21 One verified build | Every formal result in the report (3.1–3.20) carries the calculator's build hash (its source checksum plus `Cargo.lock`). All are equal, and equal to the build the workers load. Any later change to the calculator's code changes the hash and makes every formal result stale until the full suite has passed again. |

**Tests to write first:** the reference harness and its planted-error test (3.13); the scenario suite and coverage check (3.1); the differential generator with its per-handler counts (3.14); the state round-trip test (3.15); the differential harness against real games (3.2–3.5, 3.9); the purity test (3.6); the speed benchmark (3.7); bucket and probability tests (3.10, 3.16); the narrowing scenarios and the never-rule-out harness (3.11); the marker schema test (3.12); the binding, manifest, Rust-hygiene and build-hash tests (3.17, 3.19–3.21).

**Order of work (riskiest first):** (1) the reference harness, proven able to fail (3.13); (2) the state reader and its round trip (3.15), since every later comparison depends on it; (3) the core formula with no items or abilities, exact on the differential generator restricted to plain attacks; (4) handlers, category by category, each driven to 0 mismatches on development seeds before the next; (5) speed; (6) probabilities and narrowing; (7) the uncached speed measurement (3.7), and caching only if needed (3.18); (8) the formal runs on fresh seeds; (9) the bot (3.8).

**Proof-of-concept runs:** the formal differential run (≥ 2,000,000 situations, user decision 2026-12-16; was 5,000,000; hours), the real-game batches, the 5,000 narrowing games, and, only if caching is built, the 2,000,000-decision identity run. None is fixed in hours; each runs until its count is complete.

**Bug hunt, then one clean formal run (user decision 2026-12-16).** Before the formal call, `verify phase-3 --hunt` runs every check except 3.7, 3.8 and 3.18 again and again in slices of about 100,000 situations (or the check's own unit), each on a fresh registered seed, on 8 processes, until it is stopped. Every problem is saved in full with a cause signature; fixes are made in worktrees and landed into the running hunt with `python -m vespasian.verify.hunt_land <worktree>` (pause, wait for the running job, apply, rebuild to a staging path, swap in one rename, 1-minute smoke check, resume; everything is restored if the build or smoke check fails). The hunt is not a formal run and uses no attempts. It ends when 1,000,000 situations in a row on the latest build, across every check, show no problem and every check has run at least one full slice on that build. Then one clean formal call runs with these rules: a failure stops the call at the next 100,000-situation checkpoint (so a few more problems are gathered first); a capped quantity (3.12d's share) stops it only when above 1.5 times its cap, at a checkpoint; 3.7 runs once, at the end, only after every other check has passed, on the same build, after a cool start; every job's full output and every example are kept under the run folder, also when the call is stopped (SIGTERM).

**Exit criteria:** all rows pass on one build (3.21); the report lists scenario count by category, the handler table with its three statuses, coverage (must be 100%), the per-handler counts of the differential run, the 'not computed' list with its share, the binding chosen, whether caching is on, the uncached and (if any) cached speed against F, and the Rust version.

**Cleanup:** sampled games, generated situations and comparison dumps under `runs/phase-3/`; any crate downloaded and not needed. Smogon's calculator is removed from the project's dependencies once the bot has switched (3.8). **Named exceptions (kept):** the bucket table (which listed spread belongs to which bucket, with weights), added to Phase 1's compact stats table; the handler table and the manifest (inputs the calculator needs, each with its checksum). The crates in `.cache/cargo` and the build output stay while later phases need them to build and run the calculator; both are git-ignored and can be rebuilt with one command. Rust itself is never removed.

**If it can't pass:** blocking. decisions.md requires facts to be rigorously tested; a calculator that's "nearly right" is not accepted. A single interaction that can't be made exact after its attempts is switched to 'not computed' and listed **[C12]**; that is the only relief. The workflow **stops and asks**, with the failing cases listed by cause, if: more than 1% of sampled attacks would be 'not computed'; any exact check can't reach 0 mismatches; 3.11 can't reach 100%; the exact calculator misses F (uncached, and cached if caching could be made exact); or caching is needed and can't be made exact. The workflow does not drop a fact group, narrow the C10 scope, switch narrowing off, reduce a count, turn an exact check into a "contains" check, or use Smogon's calculator or Showdown's slow path for the model's facts by itself.

## Every check

Each plan check is split into the parts `verify phase-3` runs and records separately (one row per part in `runs/phase-3/verify.json`). The wording of every part is the plan's (copied above); parts marked **Added** are this phase's additions (the plan allows adding checks, never removing or loosening them). "Run by": **verify** = `verify phase-3` at the formal count on fresh seeds; **bot** = `verify phase-3-bot`, the separate command run only after every other check has passed (3.8 says the switch happens after 3.1-3.21 pass); **fast** = also a small-count test in the fast suite (fast tests never replace the formal run). Every verify row records the calculator's build hash (3.21), the run seed and the seeds derived from it, the counts, the pass mark, the power and heat readings, and the start and end times.

| ID | Source | What is checked (pass mark) | Formal count | Run by | Tests (fast) | Measured | Result |
|---|---|---|---|---|---|---|---|
| 3.0a | Added | Frozen settings: every engine and timing run asserts format `gen9championsvgc2026regmd`, Showdown commit `24c80ee…`, 8 workers, TCP loopback, full-load operating point, F = 800 (978 until 2026-12-16; a run asking for anything else is refused). | every run | verify | test_thresholds | 115 jobs checked, 0 wrong (format, commit, 8 workers, TCP loopback, full load, F = 800) | Pass (formal-r6) |
| 3.0b | Added | Fresh seeds: every formal run's seeds are derived from a fresh run seed recorded in verify.json, and none of them is in the development-seed register (`runs/phase-3/seeds-dev.jsonl`) or among the fast tests' fixed seeds. | every formal run | verify | test_seeds | 24 seeds from run seed 7124179905875002433, 0 in the development register or the fast tests' fixed seeds | Pass (formal-r6) |
| 3.0c | Added | Long runs are watched: every harness run longer than 5 minutes appended a progress line to `runs/phase-3/progress.jsonl` (time, check, done, target, mismatches, errors) with no gap over 300 s (lines are written every 60 s). | every long run | verify | test_progress | 69 long jobs; 25 had sleep time left out (16,815 s asleep in all); 2 awake gaps of 304 s and 349 s (mark 300 s), accepted by the user | Pass (formal-r6, re-scored leaving out sleep time, user decision 2026-12-19; the 2 awake gaps accepted by the user 2026-12-20) |
| 3.0d | Added | Production path: every formal comparison went through the state reader, the packed input, the napi-rs binding and the batch call; a comparison made any other way fails the run. | every formal comparison | verify | calc_differential | 101 comparison jobs, 0 through any other path | Pass (formal-r6) |
| 3.0e | Added | Reference and Smogon kept out of the fact path: a fresh Node process that loads the fact path (`engine/src/calc/index.js`) has neither the reference (`engine/src/reference/`), `@smogon/calc` nor Showdown's `sim/battle-actions` in its module cache. | 1 process | verify | calc_purity | fresh process loaded the fact path (46 modules); reference, @smogon/calc and sim/battle-actions absent | Pass (formal-r6) |
| 3.1a | Plan 3.1 | Scenario suite: ≥ 150 scenarios, 100% pass by the exact comparison (16 values and 16 critical-hit values equal the reference), covering every category the plan names (held items that change damage; abilities that change damage or immunity; weather; terrain; screens; spread-move reduction; critical hits; same-type bonus including after Mega Evolution; burn; stat boosts and drops; ally support effects; multi-hit and fixed-damage moves; stat-dependent moves; type immunities). Every mismatch found by 3.2 or 3.14 at any time is a named scenario and stays. Run through the binding. | all scenarios | verify, fast | calc_scenarios | 859 scenarios (mark 150), 0 mismatches, 0 errors | Pass (formal-r6) |
| 3.1b | Plan 3.1 | Coverage (automated, from the handler table): every item, ability and move the pool can carry (the stats table's full lists for the 100 entries, Showdown's random-doubles sets for them, the 12 items Reg M-D allows and Reg M-C bans) and every other item, ability and move legal in Reg M-D that has a damage- or speed-affecting handler is in ≥ 1 scenario or on the 'not computed' list; fails listing any that aren't. | whole table | verify, fast | calc_coverage | 1,982 required rows, all covered (354 ported, 16 not affecting, 8 not computed) | Pass (formal-r6) |
| 3.1c | Plan 3.1 | Every "not damage- or speed-affecting" row carries its reason, and an independent reviewer agent has confirmed each one against Showdown's source (a review record for the current handler-table checksum, every row confirmed). | whole table | verify | calc_coverage | 378 rows, every reason confirmed | Pass (formal-r6) |
| 3.1d | Added | No drift and nothing typed by hand: every scenario's committed expected values equal a fresh run of the reference on that scenario. | all scenarios | verify, fast | calc_scenarios | 859 scenarios equal a fresh reference run | Pass (formal-r6) |
| 3.2a | Plan 3.2 | ≥ 20,000 attacks sampled from random and max-damage games across the whole pool, true spreads known: for every computed attack the calculator's 16 values and 16 critical-hit values equal the reference's, number for number: 100%, 0 mismatches. | 20,000 attacks | verify, fast | calc_games | 145,084 attacks (mark 20,000) in 2,800 games, 0 mismatches, 3,927 not computed | Pass (carried from formal-r4, replay 0 differences) |
| 3.2b | Plan 3.2 | The damage actually dealt (Showdown's exact-HP battle log of the same game) is one of those values: 100%. | same attacks | verify, fast | calc_games | 43,943 of 43,943 observed hits fall among the calculator's values | Pass (carried from formal-r4, replay 0 differences) |
| 3.2c | Added | The values after Showdown's Damage event and HP cap (Focus Sash, Sturdy, remaining HP) also equal the reference's: 100%. | same attacks | verify, fast | calc_games | 145,084 compared, 0 mismatches | Pass (carried from formal-r4, replay 0 differences) |
| 3.2d | Added | "Across the whole pool": every one of the 100 pool entries is the attacker in ≥ 1 compared attack and the target in ≥ 1. | same attacks | verify | calc_games | all 100 pool entries seen as attacker and as target (mark 1 each) | Pass (carried from formal-r4, replay 0 differences) |
| 3.3 | Plan 3.3 | ≥ 20,000 samples: the range computed without knowing the spread or nature contains the true-spread result: 100%. Median width reported (information only). | 20,000 | verify, fast | calc_games | 198,182 samples (mark 20,000), 0 not contained, 5,896 not computed | Pass (carried from formal-r4, replay 0 differences) |
| 3.4a | Plan 3.4 | ≥ 20,000 turns from real games (true stats known): each Pokémon's effective speed equals Showdown's own value on a copy of the battle: 100%. | 20,000 turns | verify, fast | calc_games | 20,013 turns (mark 20,000), 409,759 speeds compared, 0 mismatches | Pass (carried from formal-r4, replay 0 differences) |
| 3.4b | Plan 3.4 | Predicted order of the Pokémon on the field matches the order they actually moved, within the same priority level, excluding exact ties and random-order effects: 100% of computed cases. | same turns | verify, fast | calc_games | 58,296 move-order pairs, 0 mismatches; 17,720 priority pairs, 0 mismatches | Pass (carried from formal-r4, replay 0 differences) |
| 3.4c | Plan 3.4 | ≥ 1,000,000 generated speed situations weighted towards rare speed effects (the 3.14 generator): effective speed and order equal Showdown's: 0 mismatches. | 1,000,000 | verify, fast | calc_differential | 1,000,000 situations, 999,993 compared, 0 mismatches, 7 not computed | Pass (carried from formal-r4, replay 0 differences) |
| 3.4d | Plan 3.4 | Named scenarios pass: Tailwind, Trick Room, paralysis, speed items, weather-speed abilities, priority moves, Mega Evolution changing speed. | 7 named | verify, fast | calc_speed | 62 named scenarios, all pass | Pass (carried from formal-r4, replay 0 differences) |
| 3.5a | Plan 3.5 | "Certain KO" flag set ⇒ the target fainted: 100% of sampled hits (misses, protection and listed survive-at-1-HP effects excluded; those are tested in 3.5e). | all sampled hits of 3.2 | verify, fast | calc_games | 124,432 flags checked, 30,581 certain, 0 certain but survived | Pass (carried from formal-r4, replay 0 differences) |
| 3.5b | Plan 3.5 | "No KO possible" ⇒ the target survived: 100%. | same | verify, fast | calc_games | 124,432 flags checked, 47,863 impossible, 0 impossible but fainted | Pass (carried from formal-r4, replay 0 differences) |
| 3.5c | Plan 3.5 | Type effectiveness equals Showdown's for every attacking type against every pool Pokémon and every pool Mega form (exhaustive). | all pairs | verify, fast | calc_games | 2,700 type pairs (150 defenders x 18 types), 0 mismatches | Pass (carried from formal-r4, replay 0 differences) |
| 3.5d | Plan 3.5 | Accuracy equals Showdown's for every sampled move: 100%. | sampled moves of 3.2 | verify, fast | calc_games | 48,023 compared, 0 mismatches | Pass (carried from formal-r4, replay 0 differences) |
| 3.5e | Plan 3.5 | The listed survive-at-1-HP effects (Focus Sash, Sturdy and every other row the handler table marks "survive") each have a scripted test that passes. | every listed effect | verify, fast | calc_facts | 6 of 6 tests pass | Pass (carried from formal-r4, replay 0 differences) |
| 3.6a | Plan 3.6 | Battle state and random-number state identical before and after a fact computation. | 10,000 checks | verify, fast | calc_purity | 10,000 checks (mark 10,000), all unchanged | Pass (carried from formal-r4, replay 0 differences) |
| 3.6b | Plan 3.6 | 500 games replayed with facts on and off give identical logs. | 500 games | verify, fast | calc_purity | 500 games, 500 identical, 10,216 decisions | Pass (carried from formal-r4, replay 0 differences) |
| 3.6c | Plan 3.6 | In production play the calculator makes 0 battle copies and 0 calls into the simulator's damage code (counted over those 500 games). | 500 games | verify, fast | calc_purity | 500 games, 10,216 decisions, 0 battle copies, 0 damage calls | Pass (carried from formal-r4, replay 0 differences) |
| 3.7 | Plan 3.7 | Simulator + facts, whole C10/C11 scope, through the production binding, **no caching of any kind**, 8 workers at full load, sustained 10 minutes: ≥ **F = 800** decisions per second (978 until 2026-12-16; reading: both the whole-window mean and the last-5-minute mean, counting only decisions that carry facts). **Starts cool:** a formal call waits (no time limit, a reading every 60 s) until the battery is not charging and the thermal state is 'nominal', then starts at once, records those start conditions beside the result, and keeps `runs/QUIET-3.7` in place while it waits and runs. Cost per decision split into state reading, modifiers, batched rolls, probabilities and narrowing (reported). If ≥ F: no cache is built, "caching off" recorded. If below: 3.18. If the exact calculator still misses F: stop and ask. | 10 minutes (plus any wait to start cool) | verify, fast (smoke, no mark) | calc_bench, calc_speedwork, test_verify_phase3 (the start gate) | 876 fact decisions/s over 10 minutes (mark 800); last 5 minutes 845/s; 594,227 decisions, 8 workers, no caching | Pass (formal-r6) |
| 3.8 | Plan 3.8 | After 3.1-3.21 have passed: the max-damage bot is switched to the verified Rust calculator; Phase 1's bot tests still pass; its chosen option matches the C3 spec computed from the verified calculator in 100% of 5,000 decisions; tagged yardstick v1; 0 calls to Smogon's calculator (asserted). Reported: how often the Phase 1 build chose differently over the same 5,000 decisions. | 5,000 decisions | bot | calc_bot | 5,000 of 5,000 decisions agree with the C3 rule; 0 Smogon calls; tagged v1; production calculator; 21 s. Information only: the Phase 1 build chose differently in 219 of 5,000 | Pass (formal, run seed 7124179905875002433) |
| 3.9a | Plan 3.9 | Schema lists each C10 group. ≥ 40 scripted positions, 100%: each group present with the simulator's values; a benched or not-yet-active target carries its status; the preview table is computed once and matches; Mega what-if facts appear only while that side's Mega is unused and its holder is alive, and equal the simulator's result after a real Mega Evolution on a copy. | 40 positions | verify, fast | calc_facts | 40 positions (mark 40), 0 problems | Pass (carried from formal-r4, replay 0 differences) |
| 3.9b | Plan 3.9 | Real games: ≥ 5,000 sampled what-if facts per group (bench, their non-active, own Mega, their Mega, preview) equal the copy-battle result by the exact comparison: 100% of computed facts. | 5,000 per group | verify, fast | calc_games | 5 groups, 60,126 to 67,537 each (mark 5,000), 0 errors | Pass (carried from formal-r4, replay 0 differences) |
| 3.10a | Plan 3.10 | Every pool Pokémon (and Mega form with its own stats row) has ≤ 20 buckets and ≥ 10 unless the stats list fewer distinct spreads; every listed spread is in exactly one bucket; bucket weights equal the summed blended usage of their members and sum to 1 (1e-6). | 151 rows | verify, fast | test_buckets | 151 rows, bucket counts and weights within bounds | Pass (carried from formal-r4, replay 0 differences) |
| 3.10b | Plan 3.10 | ≥ 20,000 sampled pairs: every probability in [0, 1]; 1 where the guaranteed range says certain and 0 where it says impossible (100%); equals the weight of the remaining buckets for which the statement holds, recomputed independently (1e-6). Gap to the probability over every listed spread reported (information only). | 20,000 pairs | verify, fast | test_probcheck, calc_narrowing | 538,694 probabilities (mark 20,000), 0 mismatches; independent recompute 0 mismatches | Pass (carried from formal-r4, replay 0 differences) |
| 3.11a | Plan 3.11 | ≥ 5,000 full games, every observation, both seats: whenever the true spread is a listed spread, its bucket is never ruled out: 100%. | 5,000 games | verify, fast | calc_narrowing | 5,000 games (mark 5,000), 220,876 truth checks, 0 ruled out | Pass (carried from formal-r4, replay 0 differences) |
| 3.11b | Plan 3.11 | For the 10% with an unusual spread [C17] (outside every bucket), the guaranteed range contains the truth: 100%. | same games | verify, fast | calc_narrowing | 13,624 unusual-spread checks, 0 not contained | Pass (carried from formal-r4, replay 0 differences) |
| 3.11c | Plan 3.11 | When observations contradict every remaining bucket, the odds reset to the usage prior: 100% of such events, never an empty or non-finite set. | same games | verify, fast | calc_narrowing | 0 reset events, 0 bad resets | Pass (carried from formal-r4, replay 0 differences) |
| 3.11d | Plan 3.11 | ≥ 30 named scenarios pass, each computed with Showdown's own code: Tailwind, Trick Room, paralysis, speed items, speed abilities, stat changes, priority, exact speed ties (nothing ruled out), move-order effects, every damage roll, critical hits, spread reduction, screens, weather, terrain, items and abilities that change damage, multi-hit moves. | ≥ 30 | verify, fast | calc_narrowing | 43 named scenarios (mark 30), all pass | Pass (carried from formal-r4, replay 0 differences) |
| 3.11e | Plan 3.11 | 200 pairs of games that differ only in something the player hasn't observed give identical odds. | 200 pairs | verify, fast | calc_narrowing | 200 pairs (mark 200), 200 identical; planted leak caught 30 of 30 | Pass (carried from formal-r4, replay 0 differences) |
| 3.11f | Plan 3.11 | Narrowing never changes the guaranteed range (every observation of 3.11a). | same games | verify, fast | calc_narrowing | 138,666 hits, 0 ranges changed | Pass (carried from formal-r4, replay 0 differences) |
| 3.11g | Plan 3.11 | Average buckets remaining by turn (information only). | same games | verify | — | information only: 57 turns of bucket averages recorded (15.3 at turn 2) | Pass (carried from formal-r4, replay 0 differences) |
| 3.12a | Plan 3.12 | Schema: every fact has the 'not computed' marker; fails naming any without. | every fact type | verify, fast | calc_facts | 40 positions, 3 of 3 tests pass, 0 problems | Pass (carried from formal-r4, replay 0 differences) |
| 3.12b | Plan 3.12 | A fact marked 'not computed' carries the neutral value and nothing else (scripted, 100%). | scripted | verify, fast | calc_facts | 40 positions, 1 of 1 test passes, 0 problems | Pass (carried from formal-r4, replay 0 differences) |
| 3.12c | Plan 3.12 | Facts against a possibly disguised (Illusion) target are 'not computed' (scripted). | scripted | verify, fast | calc_facts | 40 positions, 1 of 1 test passes, 0 problems | Pass (carried from formal-r4, replay 0 differences) |
| 3.12d | Plan 3.12 | Over the ≥ 20,000 attacks of 3.2, the share with any fact 'not computed' is **≤ 1%** (above 1% the build stops and asks). Every interaction switched to 'not computed' is listed with its cause; the share per handler in 3.14 is reported (information only). | 3.2's attacks | verify | calc_games | not-computed share 0.056% toward the cap (mark 1%); 2.6% of all attacks | Pass (carried from formal-r4, replay 0 differences) |
| 3.13a | Plan 3.13 | Against a stub calculator the harness fails (tests fail first). | — | verify, fast | calc_reference | 3 of 3 tests pass (the harness fails against a stub) | Pass (formal-r6) |
| 3.13b | Plan 3.13 | ≥ 20 deliberately wrong variants of the calculator (planted errors) are each caught by the suite: 20 of 20. | ≥ 20 variants | verify, fast | calc_planted | 108 planted bugs (mark 20), 108 caught | Pass (formal-r6) |
| 3.13c | Plan 3.13 | The reference forces only the damage roll and the critical hit, and leaves the live battle and its random-number state unchanged. | 10,000 checks | verify, fast | calc_reference | 10,000 checks (mark 10,000), all unchanged, 0 other random draws | Pass (formal-r6) |
| 3.13d | Plan 3.13 | A comparison counts only when both sides produced all 32 values; a skipped or errored comparison fails the run (planted skip and planted error each fail it). | — | verify, fast | calc_reference | 3 of 3 tests pass | Pass (formal-r6) |
| 3.14a | Plan 3.14 | ≥ 2,000,000 generated situations on a fresh seed, each set up in a real Showdown battle, compared exactly (16 + 16) through the production path: 0 mismatches on computed facts (user decision 2026-12-16; was 5,000,000). | 2,000,000 | verify, fast | calc_differential | 2,000,000 situations, 1,890,917 compared, 0 mismatches, 0 errors | Pass (formal-r6) |
| 3.14b | Plan 3.14 | Every *ported* row of the handler table is active in ≥ 2,000 situations (count per handler reported). "Active" = its handler actually ran in the reference's computation. | same run | verify, fast | calc_differential | 354 handler rows, each counted at least 3,055 times (mark 2,000) | Pass (formal-r6) |
| 3.14c | Plan 3.14 | ≥ 30% of situations have three or more modifiers active at once. | same run | verify, fast | calc_differential | 67.05% of situations (1,341,068 of 2,000,000) had three or more modifiers (mark 30%) | Pass (formal-r6) |
| 3.14d | Plan 3.14 | In ≥ 500,000 situations every one of the 10-20 batched spread guesses is compared with the reference run with that spread set (proves the once-per-matchup shortcut and per-guess stat-dependent moves exact). | 500,000 | verify, fast | calc_differential | 500,000 situations, 7,206,953 guesses compared, 0 mismatches | Pass (formal-r6) |
| 3.14e | Added | Every dimension the plan says the generator varies occurs: each of the plan's listed values (every boost stage −6 to +6 for each stat, each weather, terrain, screen, Tailwind, Trick Room, Mega state, one or two targets standing, item held / used up / removed, ability active / suppressed / changed, each major status, HP bands, usage / unusual / extreme spreads, other Reg M-D species) in ≥ 1,000 situations. | same run | verify | calc_differential | 137 values, each in at least 33,021 situations (mark 1,000) | Pass (formal-r6) |
| 3.15a | Plan 3.15 | ≥ 100,000 decision points from real games (both seats) and every scenario state: every value the calculator receives equals the battle object's, field by field: 100%. | 100,000 | verify, fast | calc_state | 100,000 points (mark 100,000), 0 mismatches, 0 errors | Pass (formal-r6) |
| 3.15b | Plan 3.15 | Round trip: a fresh Showdown battle rebuilt from the calculator's input alone (true spreads supplied) gives the same reference damage values as the original for every pair: 100%. | same points | verify, fast | calc_state | 87,206 positions, 2,007,554 pairs, 0 mismatches | Pass (formal-r6) |
| 3.15c | Plan 3.15 | Completeness (automated): every battle field read by any ported handler is in the calculator's input; fails naming any that isn't. | whole table | verify, fast | calc_state, calc_coverage | 0 fields missing across 378 rows | Pass (formal-r6) |
| 3.15d | Plan 3.15 | Player's view only: 200 pairs of positions that differ only in something the player hasn't been shown give identical input. | 200 pairs | verify, fast | calc_state | 200 pairs, 200 identical; planted peek caught 15 of 30 pairs | Pass (formal-r6) |
| 3.16a | Plan 3.16 | ≥ 20,000 sampled pairs from real games and ≥ 200,000 generated situations: each bucket's damage values and speed equal the reference run with that bucket's spread set: 100%. | 20,000 + 200,000 | verify, fast | calc_narrowing | 500,000 generated damage situations (7,206,953 guesses) and 200,000 speed situations (18,332,288 values), 0 mismatches; 2,675,179 bucket values | Pass (judged on saved data) |
| 3.16b | Plan 3.16 | Every probability equals the one recomputed from the reference's values by an independently written script (1e-6): 100%. | same | verify, fast | test_probcheck | 538,694 records, independent recompute 0 mismatches | Pass (judged on saved data) |
| 3.16c | Plan 3.16 | For every observation in 3.11's 5,000 games, the buckets the calculator rules out are exactly those ruled out using the reference's values: 100%. | 5,000 games | verify, fast | calc_narrowing | 5,000 games, 138,666 hits, 106,984 orders, 0 mismatches | Pass (judged on saved data) |
| 3.17a | Plan 3.17 | Over 1,000 games: 0 extra processes, and 0 battle-state messages to another process for facts. | 1,000 games | verify, fast | calc_binding | 1,000 games, 20,349 decisions, 0 extra processes, 0 state messages, 0 copies | Pass (formal-r6) |
| 3.17b | Plan 3.17 | The scenario suite also passes as plain Rust tests, with values identical to the binding's. | all scenarios | verify, fast | calc/core/tests/scenarios.rs, calc_scenarios | 859 scenarios pass as Rust tests | Pass (formal-r6) |
| 3.17c | Plan 3.17 | Same input gives the same output across 3 runs and across all 8 workers, bit for bit. | 100,000 decisions | verify, fast | calc_binding | 100,000 decisions, 3 runs, 8 shares, none differ | Pass (formal-r6) |
| 3.17d | Plan 3.17 | A worker that fails to load the calculator stops with a clear message; it never plays on without facts. | — | verify, fast | calc_binding | 2 of 2 tests pass | Pass (formal-r6) |
| 3.17e | Added | The binding every check ran through is the napi-rs native addon (the reading below), recorded in verify.json and the run configuration. | — | verify | calc_binding | 102 jobs, all used the napi-rs binding, production path | Pass (formal-r6) |
| 3.18 | Plan 3.18 | Only if 3.7 misses F uncached; otherwise "caching not needed; not built" and pass. If built: ≥ 2,000,000 decisions in real games, every fact both ways, 100% identical bit for bit; every cache key contains everything the value depends on (automated, from the handler table's field lists); the 1-in-1,000 seeded audit hook catches a planted wrong entry 20 of 20; 3.7 measured again with the cache on. Can't be made exact: dropped, stop and ask. | 2,000,000 (if built) | verify | test_verify_phase3 (the decision rule; the cache tests are written only if a cache is built) | not needed: 3.7 passed uncached at 876/s; caching not built | Pass (formal-r6) |
| 3.19a | Plan 3.19 | At start-up a worker compares the manifest with the installed Showdown and refuses to compute facts on an altered checksum (clear message). | — | verify, fast | calc_binding | 3 of 3 tests pass | Pass (formal-r6) |
| 3.19b | Plan 3.19 | Same with an altered commit: refused, clear message. | — | verify, fast | calc_binding | 1 of 1 test passes | Pass (formal-r6) |
| 3.19c | Plan 3.19 | The manifest can only be rewritten by the command that runs this phase's full suite at the full formal counts and passes (the writer refuses otherwise). | — | verify, fast | test_manifest | 9 of 9 tests pass | Pass (formal-r6) |
| 3.19d | Added | The manifest lists every Showdown source file a *ported* handler-table row (and the core formula and speed code) was ported from. | whole table | verify, fast | test_manifest, calc_coverage | 30 Showdown files listed, 0 missing | Pass (formal-r6) |
| 3.20a | Plan 3.20 | `cargo build --release --locked` succeeds with the `rustc` and `cargo` on the PATH (Homebrew); version in the report; `Cargo.lock` committed. | — | verify, fast | test_hygiene | cargo build --release --locked succeeds with rustc and cargo 1.100.1 | Pass (formal-r6) |
| 3.20b | Plan 3.20 | No toolchain file or setting that would fetch another Rust; 0 hits for `rustup`, `brew install rust`, `brew upgrade rust`, `brew uninstall rust` and the like in the project's scripts. | whole project | verify, fast | test_hygiene | 0 hits for the forbidden commands and files | Pass (formal-r6) |
| 3.20c | Plan 3.20 | Crates and build output inside the project: after a clean build the listing of `~/.cargo` is unchanged (it does not exist now and must still not exist), and `.cache/cargo` holds the crates. | 1 clean build | verify | test_hygiene | clean build in 30.9 s, 43 crates in the project, home cargo unchanged | Pass (formal-r6) |
| 3.20d | Plan 3.20 | `rustc --version` is the same before and after the phase. Before: `rustc 1.100.1 (20ddd0171 2026-11-25) (Homebrew)`, `cargo 1.100.1 (3acc79c0c 2026-11-05) (Homebrew)` (recorded 2026-12-15). | — | verify | test_hygiene | rustc and cargo 1.100.1 (Homebrew), as recorded | Pass (formal-r6) |
| 3.21 | Plan 3.21 | Every formal result carries the build hash (source checksum plus `Cargo.lock`); all are equal, and equal to the build the workers load. A change to the calculator's code changes the hash and makes every formal result stale. | every row | verify, fast | test_buildhash, calc_binding | 38 rows checked, 0 stale; build hash 0b970865ed1f... on every formal-r6 row. The 32 carried rows were measured on formal-r4's build 7582855b7a9f... (their `carried.formal_r4_build_hash`) and hold for 0b97... by the identity replay | Pass (formal-r6; carried rows by the replay) |
| reg | Plan (standing rule) | All earlier phases' fast tests pass, and the whole fast suite (now with Phase 3's tests and `cargo test`) passes; target under 5 minutes, time reported. The tests named `3.8 ...` (the bot switch, built after the formal pass) are left out here and run by 3.8 instead (decisions.md row "Phase 3 verify: the 3.8 tests run in 3.8, not in reg"). | — | verify | the whole fast suite | fast suite 317.3 s in formal-r6 (target 300 s); 268.6 s in formal-r7-reg | Pass (formal-r6, confirmed by formal-r7-reg) |
| exit | Plan (standing rule) | After cleanup: `runs/phase-3/` is gone and `git status` is clean. | — | `--exit-check` | test_verify_cli | | |

**What "exact" means (copied from the plan, used by every comparison above).** For one attacker, move, target and battle state with the true spreads known: the reference runs Showdown's own damage function on a copy of the battle once for each of the **16 damage rolls**, with the roll forced, without a critical hit and again with one forced. That gives two ordered lists of 16 numbers. The calculator's two lists must **equal them number for number**. "The predicted set contains the damage that was dealt" is not enough and is not what is tested. Multi-hit moves are compared hit by hit; fixed-damage moves, immunities and zero-damage results are compared as values too, along with the type multiplier and accuracy.

How the harness applies it (readings, logged): list position *i* (0-15) is the roll whose damage multiplier is 85 + *i* percent (Showdown draws `random(16)` = 15 − *i*), so both lists run from the lowest roll to the highest. The reference reports, per roll, the value Showdown's `getDamage` returns (the formula the calculator ports) and, as an added comparison (3.2c), the value after Showdown's Damage event and the HP cap. An immunity is the value "immune", a move that deals no damage is "no damage"; both must match as values. A comparison is counted only when both sides gave all 32 values (3.13d); a 'not computed' fact is not compared but counted under 3.12.

## How attempts, time and runs work in this phase (copied from the plan, then how the build applies it)

Copied: development runs don't count as attempts; a formal run is made on the finished calculator at full count on fresh seeds; a formal mismatch is a failed attempt under [A1] (at most 3 per check, after the independent reviewer's classification); after any fix every formal run starts again in full on new seeds; Phase 3 passes only when every check passed on one build (3.21); no time cap, reviewed every 4 hours.

How the build applies it (readings, logged under "Made during build"):
- **Two modes of one command.** `verify phase-3 --dev` runs every check at development counts on development seeds and writes `runs/phase-3/dev/verify.json` (marked `"formal": false`); every seed it uses is appended to `runs/phase-3/seeds-dev.jsonl`. `verify phase-3` (formal) draws a fresh run seed from the operating system, derives every check's seeds from it by name, and refuses to start if any derived seed is in the development register or the fast tests' fixed seeds (3.0b).
- **Formal attempts are counted per check** in `runs/phase-3/attempts.json` (check id, run seed, build hash, result, reviewer class). After a real failure is fixed, the build hash changes, so every earlier formal result is stale (3.21) and the whole formal suite runs again on a new run seed.
- **A formal run refuses to start on a stale build:** the addon's built-in build hash must equal the hash computed from the source tree.
- **Long runs are watched.** Every harness that can run longer than 5 minutes appends a JSON line to `runs/phase-3/progress.jsonl` every 60 s: `{time, check, run_seed, done, target, mismatches, errors, rate_per_s, build_hash}`. The orchestrator polls every 10-20 minutes and checks that `done` is rising and `mismatches` and `errors` are 0; a stalled or failing run is stopped, fixed and restarted. A run longer than 4 hours gets a short progress review appended to this report every 4 hours.
- **Power and heat** (`pmset -g batt` and the thermal state) are logged every 30 s inside every check (Phase 1's `envlog.py`). A run on battery counts; the power source is only logged (decisions.md, "Phase 2 passes on battery counted, flagged").
- **The exact-calculator stop rules** (plan, "If it can't pass") are written as stop-and-ask cases, not attempts: more than 1% of sampled attacks 'not computed'; an exact check that can't reach 0 mismatches; 3.11 below 100%; the exact calculator missing F uncached and cached; caching needed but not exact. Each writes `docs/verification/phase-3-QUESTION.md` with the failing cases by cause, measurements, options and a recommendation.

## Readings (small decisions; logged in decisions.md under "Made during build")

Each is a clear-cut call by the workflow, flagged here as the standing rule asks; the user may overrule any.

1. **Binding: the napi-rs native addon [3.17 reading].** The plan's reading says napi-rs first, WebAssembly only if the addon can't be built with the installed Rust and the project's Node, or fails 3.17. A probe on 2026-12-15 built a napi-rs addon (crates `napi` 3, `napi-derive` 3.8.0, `napi-build` 2, downloaded by cargo into `.cache/cargo`, about 23 MB) with Homebrew `rustc 1.100.1`, loaded it in Node 26.15.0 and called it with a typed array; `~/.cargo` was not created. No Node package is added: cargo builds a library that is copied to a `.node` file, so `@napi-rs/cli` is not needed (it is not a pre-approved download). If the addon fails 3.17 later, WebAssembly is used and every check re-runs through it.
2. **Rust layout.** One cargo workspace in `calc/` with two crates: `calc/core` (pure Rust, no Node: the calculator itself, testable with `cargo test`) and `calc/node` (the napi-rs binding only). `Cargo.lock` is committed; `CARGO_HOME=.cache/cargo`, `CARGO_TARGET_DIR=calc/target` (already git-ignored by the `target/` pattern). One build command, `python -m vespasian.calc.build`, sets both and runs `cargo build --release --locked`, then copies the addon to `calc/target/release/vespasian_calc.node`.
3. **Reference moved into product test code.** Candidate A from `tools/phase0/inv08_facts.js` (`SimCandidate`) is copied, not moved, into `engine/src/reference/` (Phase 0's scripts stay untouched, as Phase 1 and 2 kept them). It is test-only: 3.0e fails if the fact path loads it. Its forcing is the same as 0.8's (the copy's `randomizer` replaced; `willCrit` set), with one addition: it counts every other use of the copy's random-number generator and reports it (`otherRandom`), so 3.13c can check "nothing else is forced". A move whose damage depends on another random draw (e.g. Fickle Beam) is decided in the moves unit (exact two-outcome fact, or 'not computed' with its cause).
4. **The state reader is called through `Game`.** Phase 1's rule is that only `engine/src/game.js` touches the battle object in product code. So `Game.factInput(side, opts)` calls the reader (`engine/src/calc/state.js`) with its own battle. The reader reads raw fields only, never Showdown getters that run events (Phase 0 found `getTypes` under Roost can change the battle). The opponent's stats and spread are absent from the input unless the test-only option `trueSpreads` is given (used by the exact checks "with true spreads known", 3.2, 3.4, 3.15b).
5. **Handler table.** Rows are generated by `engine/tools/calc_gen.js` from the pinned Showdown data: every item, ability, move and condition in the Champions data (all of Reg M-D) with a handler on a damage- or speed-affecting event (the event list is in the generator and in this report once U3 lands). A rough count today: about 55 items, 113 abilities, 104 moves and 10 conditions. Each row's status comes from one of two places: the Rust code's own registry of ported handlers (status *ported*, with the Showdown file and handler it was ported from) or the reviewed file `calc/data/handler-status.json` (*not computed* with its cause, or *not damage- or speed-affecting* with its reason). A row with no status fails 3.1b. The table is committed (`calc/data/handler-table.json`; a named cleanup exception) and regenerating it must give the same rows (fast test).
6. **Scenario files.** Each scenario is a JSON file in `calc/scenarios/<category>/` holding its setup (teams and the state changes, made through Showdown's own functions), the calculator input read from it, and the expected values produced by the reference (`engine/tools/calc_scenarios.js`), never typed by hand. 3.1d re-runs the reference and requires the committed values to be equal. The same files feed the Rust tests (3.17b), so the Node and Rust paths are compared on identical inputs.
7. **Bucket table beside the stats table.** The plan keeps the bucket table "added to Phase 1's compact stats table". It is written as its own file `data/bucket-table.json.gz` that records the stats table's sha256, so Phase 1's check that the stats table is byte-identical to its rebuild still holds.
8. **Buckets: what a bucket's "statement" is computed on, and when a bucket is ruled out.** A bucket's probability statements (certain KO, possible KO, faster, slower) are computed on its representative spread (its most-used member; equal weights to the spread text that sorts first), so a probability is "the weight of the remaining buckets for which the statement holds" divided by the weight of the remaining buckets (3.10). A bucket is ruled out only when **every** member spread is contradicted by the observation, never on the representative alone; otherwise a true spread that is a member but not the representative could be ruled out, which 3.11 forbids. 3.16a compares every member spread's values with the reference (de-duplicated by the stats a spread produces, which is exact because Showdown reads a spread only through the stats it gives; the unit that builds this proves it with a test that two spreads with equal stats give equal reference values).
9. **What 3.7 counts.** The throughput is counted the strict way: only decisions that carry facts (those that go to the model, i.e. more than one legal option) count, while the simulator still plays every forced decision too. The run is Phase 1's throughput setup (8 workers, TCP bridge, do-nothing Python policy) with every fact computed in the worker and sent in the decide frame, so the measured figure includes making, packing and sending the facts. The all-decisions rate is reported beside it. The pass mark applies to both the whole 10-minute mean and the last 5 minutes (as Phase 1's 1.7a reading).
10. **Manifest.** Two files. `calc/data/sources.json` is the port list (the Showdown files the code was ported from, with sha256), regenerated by the generator; Phase 3 harnesses check the installed Showdown against it ("verify" mode). `calc/manifest.json` (pinned commit, the same file checksums, and the verified build hash) is written only by `verify phase-3 --write-manifest`, which refuses unless every check of that same formal call passed at formal counts on the current build (3.19c). Production workers load the calculator only in "production" mode, which requires `calc/manifest.json` to match the installed Showdown and the addon's build hash; otherwise the worker exits with a clear message and plays nothing (3.17d, 3.19a-b).
11. **Planted errors (3.13b).** The plant points are compiled in only with the cargo feature `planted`, into a separate addon file; the production addon has no plants and its build hash differs. Each plant is a numbered wrong variant (a rounding step moved, two modifiers swapped, an item left out, a roll off by one, a critical hit ignored, spread reduction skipped, and so on); each unit adds plants for what it ports, at least 20 in all.
12. **3.8 is its own command.** `verify phase-3-bot` runs 3.8 only when `verify.json` shows every other formal check passed on the current build. The calculator call the bot needs (16 rolls against an assumed spread) is part of the binding before the formal runs, so switching the bot changes no calculator code and the build hash stays the same.
13. **Teams for the real-game harnesses.** `engine/src/calc/teams3.js` is the plan's provisional generator: Showdown's Champions random-doubles sets for pool species only, spreads drawn from the stats table's spread weights, and 10% of Pokémon with an unusual spread as C17 defines it (66 Stat Points spread randomly over HP, Defense, Sp. Def, Speed and the attacking stat its moves use; the nature never lowers that stat). Every team passes the Reg M-D validator.
14. **Fast suite.** `cargo test --release --locked` (the Rust scenario and arithmetic tests) joins the fast suite as a fourth suite. Phase 3's Node and Python fast tests use small counts with fixed seeds so the whole suite stays under 5 minutes (it was 159 s at Phase 2's close).
15. **3.13c and Showdown's tie shuffles (decided 2026-12-16 after U13 raised it; flagged for the user).** When two effects that change the same number are tied in Showdown's order (most often Reflect and Light Screen up at once), Showdown picks their order with a random draw. Check 3.13c allows no random draw except the damage roll and the critical hit, so at development counts it failed on 35 of 300 checks (12%) at seed 1304 (0 of 300 at seed 1301), although the order never changed a value. The reference now tries **every** order Showdown could pick, each on its own fresh copy of the battle, and the check requires all of them to give exactly the same values. Any other random draw (for example Fickle Beam's chance, or Showdown picking a new target when the target is hidden inside Dondozo by Commander) still fails the check, and so does any case where two orders give different values. This keeps every part of the check and adds one more, so it is stricter, not looser; leaving the draws out of the count was rejected because it would loosen a check. Logged in decisions.md, row "Phase 3 3.13c: Showdown's tie shuffles in the reference". Still to build: the forced-order walk in engine/src/reference/damage.js and its tests; the Commander re-target remains a separate open item that fails 3.13c until it is handled.

## Code layout

Builds on the Phase 1 and 2 layout (Node only on the engine side, Python for everything else, Rust only for the calculator). Phase 1 and 2 code is extended, never loosened.

```
calc/                                   Rust (Homebrew cargo; CARGO_HOME=.cache/cargo, CARGO_TARGET_DIR=calc/target)
  Cargo.toml, Cargo.lock                workspace (core, node); Cargo.lock committed (3.20a)
  core/                                 crate vespasian_calc: pure Rust, no Node
    src/lib.rs                          public API: damage(input, request) -> 16 + 16 values, kind, type
                                          multiplier, accuracy, per-hit lists; speeds(input); facts(input, opts)
    src/input.rs                        the compact input: packed layout shared with the state reader
                                          (calc/data/layout.json), unpacking, field list (3.15c)
    src/arith.rs                        Showdown's integer arithmetic: trunc, modify, chainModify (4096-based),
                                          clampIntRange, the roll (randomizer)
    src/dex.rs, src/typechart.rs        generated from the pinned Showdown data (calc/data/dex.json)
                                          (U4: dex.rs holds the type chart and move data; no typechart.rs)
    src/rows.rs                         the handler-table rows compiled in (calc/data/handler-rows.json) and
                                          the rule: a present row not ported or reviewed -> 'not computed' (U4)
    src/stats.rs                        Champions stat formula (Stat Points, nature), boosts
    src/damage.rs                       the core formula (getDamage, modifyDamage of sim/battle-actions.ts)
    src/handlers/{conditions,items,abilities,moves}.rs   ported handlers, one registry entry each
                                          (id, event, Showdown file and handler, fields read)
    src/speed.rs                        effective speed and move order (priority, Tailwind, Trick Room, ...)
    src/facts.rs                        (U12) the whole fact assembly of one decision: the C10 groups, KO flags,
                                          odds, speed facts, 'not computed' markers, the frame's JSON text
    src/whatif.rs                       (U12) the what-ifs (a switch-in or Mega Evolution placed on the input)
    src/buckets.rs, src/prob.rs, src/narrow.rs   C11: guaranteed range, bucket odds, narrowing, reset to prior
    src/planted.rs                      plant points, compiled only with feature `planted` (3.13b)
    tests/arith.rs, tests/scenarios.rs  plain Rust tests (3.17b), reading calc/scenarios/ and calc/fixtures/
  node/                                 crate vespasian_calc_node: napi-rs binding only (cdylib -> .node);
                                          build.rs embeds the build hash
  data/dex.json, layout.json            generated inputs (with checksums in the build hash)
  data/handler-rows.json                every row's kind, id and events, compiled in (U4; in the build hash)
  data/handler-table.json               the handler table (named cleanup exception)
  data/handler-status.json              reviewed statuses: not computed (cause) / not affecting (reason)
  data/handler-review.json              the independent reviewer's confirmation record (3.1c)
  data/sources.json                     port list: Showdown files ported from, with sha256
  manifest.json                         written only by a passing formal run (3.19; named cleanup exception)
  scenarios/<category>/*.json           the scenario suite (expected values from the reference)
  fixtures/arith.json                   Showdown's own arithmetic results for the arith tests (generated)

engine/                                 Node (engine side)
  src/reference/damage.js               TEST ONLY. Candidate A from 0.8: damage on a copy, roll and crit forced,
                                          otherRandom counted, live battle untouched (3.13c)
  src/reference/speed.js                TEST ONLY. Effective speed and action order on a copy (3.4)
  src/reference/whatif.js               TEST ONLY. A copy on which a switch or Mega Evolution has been carried out
  src/reference/rebuild.js              TEST ONLY. A fresh battle rebuilt from the calculator's input (3.15b)
  src/reference/factsjs.js              TEST ONLY. (U12) the U10/U11 JavaScript fact assembly, the form the Rust
                                          assembly is compared with (calc_rustfacts)
  src/calc/index.js                     the fact path: openCalculator(), computeFacts(), factsText() (one call into
                                          the calculator per decision; no reference, no Smogon)
  src/calc/factdata.js                  (U12) the Dex data and bucket weights the assembly reads, loaded once
  src/calc/binding.js                   loads the addon; modes 'production' | 'verify'; CalcLoadError
  src/calc/manifest.js                  manifest and port-list checks against the installed Showdown
  src/calc/buildhash.js                 build hash from the source tree (same as vespasian/calc/buildhash.py)
  src/calc/state.js                     the state reader (raw fields only; player's view; trueSpreads test option)
  src/calc/pack.js                      packs the input into the shared layout (and unpacks, for tests)
  src/calc/facts.js                     C10 groups from calculator output; FACT_GROUPS, NEUTRAL
  src/calc/session.js                   (U12) a worker's facts: every fact at every multi-option decision, cost split
  src/calc/ingame.js                    (U12) narrowing of both players while the game is played (production)
  src/calc/wire.js                      (U12) the facts' form in the decide frame (lossless)
  src/calc/compare.js                   the exact comparison and the tally (3.13d)
  src/calc/progress.js                  progress.jsonl writer (every 60 s)
  src/calc/teams3.js                    the provisional teams of this phase
  src/calc/gen/differential.js          the situation generator (3.14, 3.4c, 3.16), weighted by the handler table
  src/calc/gen/situation.js             builds a battle from a setup (teams + Showdown state steps); shared by
                                          the scenarios and the generator (U4)
  src/calc/scenarios.js                 loads and rebuilds the scenario suite
  src/game.js                           + factInput(side, opts)
  src/worker.js                         + config `facts`: load the calculator at start-up (stop on failure),
                                          compute and send facts with each decide frame
  src/harness/calc_*.js                 formal-count runners, each a CLI printing one JSON summary:
                                          calc_scenarios (3.1a, 3.1d, 3.17b), calc_diff (3.14, 3.4c, 3.16a),
                                          calc_games (3.2-3.5, 3.9b, 3.12d, 3.3), calc_state (3.15),
                                          calc_purity (3.6, 3.0e), calc_narrow (3.11, 3.16), calc_planted (3.13b),
                                          calc_binding (3.17), calc_facts (3.9a, 3.12a-c), calc_speed (3.4d),
                                          calc_rustfacts (3.7's equivalence condition, U12)
  src/bots/maxdamage.js                 switched to the Rust calculator in the last unit (3.8), VERSION 'v1'
  src/bots/maxdamage_spec.js            an independent check of the C3 rules from calculator output (3.8)
  tools/calc_gen.js                     generates dex.json, layout.json, handler-table rows, sources.json, arith fixtures
  tools/calc_scenarios.js               (re)computes scenario expected values with the reference
  tools/calc_differential.js            the differential run split over worker processes (U4)
  test/calc_*.test.js                   Node fast tests (below)
  test/helpers/calc_stub.js             the stub calculator for 3.13a (test helper)

vespasian/                              Python
  calc/build.py                         cargo build with the project's CARGO_HOME and target dir; records rustc
  calc/buildhash.py                     build hash (3.21)
  calc/hygiene.py                       3.20 scans and ~/.cargo listing
  calc/manifest.py                      the manifest writer and its refusals (3.19c)
  calc/buckets.py                       bucket table (3.10a) -> data/bucket-table.json.gz
  calc/probcheck.py                     the independent probability recompute (3.10b, 3.16b)
  calc/progress.py, calc/seeds.py       progress.jsonl reader/writer; seed register (3.0b, 3.0c)
  bench/throughput.py                   + facts option for 3.7
  verify/thresholds3.py                 every Phase 3 pass mark (pinned by tests/phase3/test_thresholds.py)
  verify/phase3.py                      `verify phase-3` (formal), `--dev`, `--only`, `--list`, `--write-manifest`,
                                          `--exit-check`; `verify phase-3-bot`
  verify/fast.py                        + the cargo suite

data/bucket-table.json.gz               named cleanup exception (built from data/stats-table.json.gz)
tests/phase3/                           Python fast tests
runs/phase-3/                           all generated data (git-ignored; deleted at the end of the phase):
  verify.json, dev/, progress.jsonl, attempts.json, seeds-dev.jsonl, env/, comparison dumps, games
```

**How one fact is computed in production.** A worker plays its games with Showdown as before. At a decision that goes to the model, `game.factInput(side)` reads the player's view of the battle (raw fields, no events) into a plain object, `pack.js` packs it into one typed array, and one call into the addon computes every C10 fact group for that decision: per pair the 16 rolls and 16 critical-hit rolls for each bucket's representative spread (batched), the guaranteed range over every legal spread, the bucket odds after narrowing, KO flags, accuracy, type multiplier and speed order, each fact either exact or marked 'not computed'. The result goes into the decide frame. Nothing is copied, no Showdown damage code runs and nothing leaves the worker except the decide frame (3.6, 3.17).

**How one comparison is made in a harness.** The harness sets up a real Showdown battle (a generated situation, a scenario or a real game paused at the start of a move action), reads it with the same state reader (with `trueSpreads` for exact checks), calls the addon through the same binding, runs the reference on a copy of the battle, and compares the two exactly. The live battle is checked unchanged.

**Commands.**

```bash
cd /Users/akhilvarma/Developer/vespasian
export UV_CACHE_DIR=$PWD/.cache/uv UV_PYTHON_INSTALL_DIR=$PWD/.cache/uv-python CARGO_HOME=$PWD/.cache/cargo
uv run python -m vespasian.calc.build                      # cargo build --release --locked -> calc/target/release/vespasian_calc.node
uv run python -m vespasian.verify phase-3 --dev            # every check at development counts, development seeds
uv run python -m vespasian.verify phase-3 --dev --only 3.14a   # one check in development mode
uv run python -m vespasian.verify phase-3 --preflight      # the formal call's preflight gate alone (no formal result, no attempt)
uv run python -m vespasian.verify phase-3                  # FORMAL: preflight gate, then every check at its formal count, fresh seeds -> runs/phase-3/verify.json
uv run python -m vespasian.verify phase-3 --only 3.2a,3.2b # some formal checks (merged into verify.json)
uv run python -m vespasian.verify phase-3 --list           # the check ids
uv run python -m vespasian.verify phase-3 --write-manifest # only after a passing formal call on the current build
uv run python -m vespasian.verify phase-3-bot              # 3.8, only after every other formal check passed
uv run python -m vespasian.verify fast                     # the whole fast suite (now with cargo test)
uv run python -m vespasian.verify phase-3 --exit-check     # after cleanup: runs/phase-3/ gone, git status clean
```

## Tests written before the code (loop step 3)

Each test below was written before any Phase 3 product code existed and was run on 2026-12-15; each fails because the module, file, tool or crate it tests does not exist yet (results under "Run before the code" below). Fast tests run at small counts with fixed seeds; the formal counts are applied by `verify phase-3`. Until the units land, the whole fast suite fails on these new tests, as intended. Phase 1 and 2 tests are unchanged.

| Test file | Checks |
|---|---|
| `tests/phase3/test_thresholds.py` | every Phase 3 pass mark equals the plan's; every mark pinned; frozen settings (3.0a) |
| `tests/phase3/test_seeds.py` | 3.0b: seed register, fresh formal seeds refused if used in development |
| `tests/phase3/test_progress.py` | 3.0c: progress lines' fields and the 300 s gap rule |
| `tests/phase3/test_buildhash.py` | 3.21: build hash covers sources and Cargo.lock, ignores build output, equals the Node implementation |
| `tests/phase3/test_hygiene.py` | 3.20a-d: forbidden commands, toolchain files, cargo environment inside the project, ~/.cargo listing |
| `tests/phase3/test_manifest.py` | 3.19c, 3.19d: the manifest writer refuses unless the whole formal suite passed on one build |
| `tests/phase3/test_calc_build.py` | Added in U3: the build command is the agreed one (3.20a), refuses without the generated inputs, the built addon is the source tree's build (3.21), the port list covers the real table (3.19d) |
| `tests/phase3/test_buckets.py` | 3.10a: bucket counts, partition, weights, representative; the committed bucket table against the stats table |
| `tests/phase3/test_probcheck.py` | 3.10b, 3.16b: the independent probability recompute on known answers; reset to prior |
| `tests/phase3/test_verify_cli.py` | `verify phase-3` entry point: ids equal this report's, `--dev`, unknown id, `phase-3-bot`, the cargo suite in `verify fast` |
| `engine/test/calc_reference.test.js` | 3.13a, 3.13c, 3.13d: reference values equal a second, independent forcing of Showdown's random draw; immunity; live battle unchanged; harness fails against the stub; skipped and errored comparisons fail the tally |
| `engine/test/calc_state.test.js` | 3.15a, 3.15b, 3.15d, 3.6a (reader): field-by-field equality, round trip, view pairs, pack/unpack |
| `engine/test/calc_binding.test.js` | 3.17c, 3.17d, 3.17e, 3.19a, 3.19b, 3.21: load errors, manifest refusals, worker stops without facts, determinism, build hash |
| `engine/test/calc_scenarios.test.js` | 3.1a, 3.1d, 3.17b (Node side): ≥ 150 scenarios, categories, committed values equal the reference, calculator equals them |
| `engine/test/calc_coverage.test.js` | 3.1b, 3.1c, 3.15c, 3.19d: handler table regenerates identically, every row has a valid status, coverage, review record, fields read are in the input, sources listed |
| `engine/test/calc_gen.test.js` | Added in U3: generated files up to date; the Rust side decodes the reader's real inputs exactly; request packing; 3.12a marker and schema check; handler-row rules; 3.1c review format; 3.1b coverage rule; production loads (3.19a, 3.21); planted addon refusals |
| `engine/test/calc_differential.test.js` | 3.14a-d, 3.4c, 3.0d (small): generator determinism, real battles, per-handler counts, three-or-more share, guesses compared, production path, stub fails, progress lines |
| `engine/test/calc_games.test.js` | 3.2a-c, 3.3, 3.4a-b, 3.5a-d, 3.9b (small): real-game harness, exhaustive type chart |
| `engine/test/calc_purity.test.js` | 3.6a-c, 3.0e: state and random numbers unchanged, logs identical with facts on and off, 0 copies, 0 damage calls, fact path loads no reference |
| `engine/test/calc_facts.test.js` | 3.9a, 3.12a-c, 3.5e: groups, statuses, preview once, Mega what-ifs, marker, neutral value, Illusion, survive effects |
| `engine/test/calc_speed.test.js` | 3.4d: the 7 named speed scenarios |
| `engine/test/calc_narrowing.test.js` | 3.11a-f, 3.16a, 3.16c (small): named scenarios, truth never ruled out, reset, view pairs, range unchanged |
| `engine/test/calc_planted.test.js` | 3.13b: ≥ 20 plants, each caught; production addon has none |
| `engine/test/calc_bench.test.js` | 3.7 (smoke): facts throughput run reports the figure and the cost split (no mark in the fast test) |
| `engine/test/calc_rustfacts.test.js` | (U12) the Rust fact assembly equals the JavaScript form: every fact, the frame text, what-ifs, pairFact, koFlags, the number writer, and the KO-flag fix for hidden targets |
| `engine/test/calc_bot.test.js` | 3.8: bot v1 on the Rust calculator, no Smogon module loaded, spec agreement (passes only after the last unit) |
| `calc/core/tests/arith.rs`, `calc/core/tests/scenarios.rs` | 3.17b: Showdown's arithmetic and the scenario suite as plain Rust tests |
| `calc/core/tests/input.rs` | Added in U3: the generated input decoder and the request decoder refuse malformed input; the marker on every answer; no plants in the production build |

## Build units (loop step 4)

The work is split into 14 units, in the plan's order of work (riskiest first). A unit is done when its tests pass, the whole fast suite is green apart from tests that belong to later units, and its checks pass at development counts on development seeds through `verify phase-3 --dev --only <ids>`. Handler units (U5-U8) are each driven to **0 mismatches** on development seeds before the next starts. No unit lowers a count or a mark; a case that can't be made exact is moved to 'not computed' with its cause, only after its attempts, and counted against the 1% bound (3.12d).

| Unit | What is built | Checks | Tests |
|---|---|---|---|
| U1 | The reference (Phase 0's candidate A, copied into `engine/src/reference/`, counting other random draws), the exact comparison and tally, the comparison harness; pass marks (`thresholds3.py`), seeds and the development-seed register, progress lines. **Proven able to fail against the stubs** (3.13a) before any calculator code exists. | 3.13a, 3.13c, 3.13d, 3.0b, 3.0c (machinery) | calc_reference, test_thresholds, test_seeds, test_progress |
| U2 | Provisional teams (`teams3.js`), the state reader through `Game.factInput`, pack/unpack, the test-only rebuild, the round trip and the view pairs. | 3.15a, 3.15b, 3.15d, 3.6a (reader), 3.15c (framework) | calc_state |
| U3 | The Rust workspace and the napi-rs binding (load modes, errors, worker refusal), the build hash (Python and Node), Rust hygiene, the generator (dex, input layout, handler table, port list, arithmetic fixture), manifest machinery, `cargo test` in the fast suite. | 3.17d, 3.17e, 3.19a-d, 3.20a-d, 3.21, 3.1c (record format), 3.12a (skeleton) | calc_binding, calc_coverage (table parts), test_buildhash, test_hygiene, test_manifest, `calc/core/tests/arith.rs` |
| U4 | The core formula on plain attacks (no item, ability, move rule or field effect), the differential generator in plain mode, the scenario files and their Rust tests, the real-game harness skeleton, the first planted errors. | 3.1a / 3.1d (core categories: stab, boosts, critical_hits, type_immunities, spread_reduction), 3.14a (plain, dev), 3.17b, 3.2a (plain attacks) | calc_scenarios, calc_differential (plain), `calc/core/tests/scenarios.rs` |
| U5 | Handlers, conditions: weather, terrain, screens, burn and other statuses, side and field effects, ally support moves (Helping Hand and the like), Mega state. | 3.1a / 3.1d (weather, terrain, screens, burn, ally_support), 3.14a/b (these rows, dev) | calc_scenarios, calc_differential |
| U6 | Handlers, items (every item row of the table). | 3.1a / 3.1d (damage_items), 3.14a/b (dev) | calc_scenarios, calc_differential |
| U7 | Handlers, abilities (every ability row of the table). | 3.1a / 3.1d (damage_abilities), 3.14a/b (dev) | calc_scenarios, calc_differential |
| U8 | Handlers, moves: base-power and damage callbacks, fixed-damage and one-hit-KO moves, stat-dependent moves per spread guess, multi-hit moves hit by hit, history-dependent moves, the Fickle Beam decision, Champions overrides; then the table is closed out (coverage 100%, review, 'not computed' list and share, full pool on development seeds at 0 mismatches, ≥ 20 plants caught). | 3.1a-d (all), 3.2a-d (dev), 3.5c, 3.5d, 3.12d (dev), 3.13b, 3.14a-e (dev) | calc_scenarios, calc_coverage, calc_differential, calc_games, calc_planted |
| U9 | Speed and order: effective Speed, action order, Trick Room, Tailwind, paralysis, priority, speed ties, Mega speed. | 3.4a-d | calc_speed, calc_differential (speed mode), calc_games |
| U10 | Fact groups [C10], what-ifs, KO flags, the 'not computed' marker and neutral value [C12], the production fact path and its purity. | 3.9a, 3.9b, 3.12a-c, 3.5a, 3.5b, 3.5e, 3.6a-c, 3.0e, 3.17a, 3.17c | calc_facts, calc_purity, calc_games, calc_binding |
| U11 | Buckets and the bucket table, guaranteed ranges, probabilities, narrowing, the independent recompute (`probcheck.py`). | 3.3, 3.10a, 3.10b, 3.11a-g, 3.16a-c | test_buckets, test_probcheck, calc_narrowing, calc_games |
| U12 | The uncached speed measurement (3.7) through Phase 1's throughput setup with facts on, and the cost split. Caching is built only if the uncached figure misses F (then 3.18 applies); if the calculator misses F uncached and cached, or a cache can't be made exact, the workflow stops and asks (plan's stop rules). | 3.7, 3.18 (only if needed) | calc_bench |
| U13 | The `verify phase-3` entry point (`--dev`, `--only`, `--list`, `--write-manifest`, `--exit-check`, attempts bookkeeping, progress reviews), then the formal runs on fresh seeds and the manifest. | every check at its formal count except 3.8; 3.0a-e, 3.21, reg | test_verify_cli, every test above |
| U14 | **After the formal pass:** the bot switch (3.8) through `verify phase-3-bot`: the max-damage bot on the Rust calculator, frozen as yardstick v1; its independent spec check; the Phase-1-build disagreement report; Smogon's calculator removed from the dependencies; cleanup and the exit check. | 3.8, exit | calc_bot |

## Run before the code (loop step 3 results, 2026-12-15, on mains power)

- **Python** (`uv run pytest tests/phase3`): 40 tests, **40 fail**: 31 because `vespasian.calc` does not exist, 4 because `vespasian.verify.thresholds3` does not exist, and 5 by assertion (`calc/Cargo.lock` not committed; `verify phase-3` and `phase-3-bot` unknown, exit code 2; the fast suites are `pytest`, `node`, `phase0`, without `cargo`).
- **Node** (`node --test engine/test/calc_*.test.js`): 58 tests, **58 fail**: every one because the module it tests does not exist (`engine/src/reference/damage`, `engine/src/calc/*`, `engine/src/harness/calc_*`, `engine/tools/calc_gen`), except the two 3.8 tests that run today's bot: `VERSION` is undefined (expected `'v1'`), and loading the bot loads `@smogon/calc`.
- **Rust** (`cargo test --locked --manifest-path calc/Cargo.toml`): **fails**: `calc/Cargo.toml` does not exist yet. The test files `calc/core/tests/arith.rs` and `calc/core/tests/scenarios.rs` are written.
- **3.13's harness and the stubs.** The stub calculators (`engine/test/helpers/calc_stub.js`: all zeros, 15 values instead of 16, throws) and the tests that require the harness to report failure against each are written (`calc_reference` 3.13a, `calc_differential` 3.13a). They fail today because the harness does not exist; U1 is done only when the harness exists and those tests pass, which means the harness reported failure against every stub. The independent forcing the reference is checked against (3.13c) already works on Showdown directly: Garchomp's Dragon Claw into Farigiraf gives the 16 rolls 93, 93, 94, 96, 96, 97, 99, 100, 100, 102, 103, 105, 105, 106, 108, 109 and the 16 critical rolls 138 … 163; Rotom-Wash's Thunderbolt into its Ground-type partner gives Showdown's `false` (immune); the live battle is byte-identical afterwards.
- **Earlier phases unchanged.** No tracked file was changed. Phase 1 and 2 Python tests: all pass (138 s). Node tests other than the new ones: 134 of 134 pass (20 s).
- **Fast-suite budget.** The fast suite was 159 s at Phase 2's close against the 300 s target. Phase 3's fast tests use small counts (a few hundred generated situations, 3-4 games per harness, a 3 s throughput smoke test); each unit records the suite's time, and a unit that would push it past 300 s moves its larger counts into `verify phase-3 --dev` instead of lowering any formal count.

## Build progress

### U1: the reference, the exact comparison and the pass marks, proven able to fail (2026-12-15, on mains power)

**What was built (plain English).** The "answer key" every later check uses: `engine/src/reference/damage.js` runs Showdown's own damage code on a throw-away copy of the battle, once for each of the 16 damage rolls with and without a critical hit, and reports the 32 numbers, plus the damage after Showdown's own "damage taken" step (Focus Sash, Sturdy, remaining HP), the type multiplier, the accuracy and which item, ability, move and field effects took part. Each of the 32 numbers is worked out on its own fresh copy, so nothing one roll changes can leak into another. It forces only the roll and the critical hit, and counts any other random draw Showdown makes so none can go unnoticed. `speed.js` (Showdown's own speed values), `whatif.js` (a copy with a switch or a Mega Evolution actually carried out) and `rebuild.js` (building blocks for rebuilding a battle from the calculator's input; it refuses anything it cannot set) sit beside it; all four are test-only. `engine/src/calc/compare.js` compares an answer with the answer key number for number and keeps the tally: a run passes only if at least one comparison was made and there were no mismatches, no incomplete answers and no errors. `engine/src/harness/calc_compare.js` runs cases through both and also checks the live battle is untouched. `engine/src/harness/calc_reference.js` is the 3.13c run (10,000 checks at its formal count). On the Python side: every Phase 3 pass mark (`vespasian/verify/thresholds3.py`), fresh-seed bookkeeping (`vespasian/calc/seeds.py`) and progress lines for long runs (`vespasian/calc/progress.py`, with `engine/src/calc/progress.js` writing the same lines from Node).

**Proven able to fail (3.13a).** Against each stub calculator the harness reports failure, each for its own reason: all zeros → every comparison a mismatch; 15 values instead of 16 → every comparison uncounted; a calculator that throws → every comparison an error. Added checks show it is not a harness that always fails: an "oracle" that answers with Showdown's own values passes; a fact marked 'not computed' is counted, not compared; a calculator that changes the live battle fails the run.

**Tests.** `engine/test/calc_reference.test.js` 10 of 10 (the 6 written before the code plus 4 added: the oracle and per-stub counts, a meddling calculator, the 3.13c harness at 40 checks with progress lines, and a Fickle Beam case showing an extra random draw is counted). `tests/phase3/test_thresholds.py`, `test_seeds.py`, `test_progress.py`: 10 of 10 (one added: the Node writer's lines pass the Python reader and gap rule). Earlier phases unchanged: Phase 1 and 2 Python tests pass (135 s), Node tests other than Phase 3's 134 of 134, Phase 0's script passes. The other Phase 3 tests still fail because their units are not built yet, as planned.

**Development runs (not attempts; development seeds 101 and 102, recorded in `runs/phase-3/seeds-dev.jsonl`).** 3.13c harness: 400 checks (seed 101): all pass. 3,000 checks over 518 positions in 44 games (seed 102, 82 s): live battle byte-identical 3,000 of 3,000; the reference equals the independent forcing of Showdown's draw in 2,997 of 2,997 compared; 3 checks had another random draw, all Fickle Beam (its 30% chance of double power, inside the damage calculation). Fickle Beam is already assigned to the moves unit (U8: an exact two-outcome fact, or 'not computed' with its cause); 3.13c's mark (0 other draws) is unchanged and its formal run comes after U8.

### U2: provisional teams, the state reader, pack / unpack, the rebuild and the round trip (2026-12-15, on mains power)

**What was built (plain English).**
- `engine/src/calc/teams3.js`: the provisional teams for this phase's real-game runs. Showdown's Champions random-doubles sets for the 100 pool species only; each Pokémon's spread is drawn from the stats table's spreads for its species in proportion to their use, except that 1 in 10 (drawn per Pokémon) gets an unusual spread as C17 defines it. Every set and every team is checked with the Reg M-D validator, and anything it rejects is drawn again (counted). Same seed, same teams.
- `engine/src/calc/state.js` (called only through `Game.factInput` in `engine/src/game.js`): reads a battle into the calculator's input from one player's point of view. It reads Showdown's stored fields directly and never calls a Showdown function that could change the battle. Both sides' open team sheets are listed in sheet order. An opponent's Pokémon shows only what the player has been shown: sheet values until it has been on the field, the HP percentage Showdown displays, and no exact HP, stats or spread. The one exception is the test-only option `trueSpreads`. Under Illusion the opponent's slot shows the disguise, as the player sees it [C12]. `INPUT_FIELDS` lists every field path, and `FIELD_SOURCES` gives the Showdown field each one comes from.
- `engine/src/calc/pack.js`: packs the input into one array of whole numbers (strings become numbers through a dictionary built from Showdown's own data), and unpacks it exactly.
- `engine/src/reference/rebuild.js` (test only): builds a brand-new Showdown battle from the input alone. It gets every form right first (Mega Evolution through Showdown's own code), then writes each stored value straight into the battle. It refuses anything it cannot set exactly rather than guess.
- `engine/src/harness/calc_state.js`: the 3.15 harness. At every decision point with more than one choice, in real games (random bots and max-damage bots in turn, both seats), it checks four things. First, reading changes nothing (3.6a for the reader). Second, the input equals the battle field by field, both the player's view and with true spreads, worked out by separate code from the battle's fields and the log the player saw (3.15a). Third, pack then unpack gives the same input. Fourth, wherever both sides have two Pokémon on the field (3.15b), the battle rebuilt from the input must read back to the same input and give the same reference answer for every damaging move of every Pokémon on the field against every other one, partner included: kind, 16 rolls, 16 critical rolls, the damage after Showdown's damage step, type multiplier and accuracy. Every failure is also written, as it happens, to a log file (`--examplesPath`). Its `viewPairs` mode is 3.15d: pairs of positions that differ only in something the player has not been shown must give identical input. It uses Phase 1's pair builder (hidden spread, hidden random seed, pending choice) plus an added kind: the same two leads but a different two Pokémon held back. A planted reader that peeks at the true spreads must make every hidden-spread pair differ.
- `engine/src/harness/calc_coverage.js`: the 3.15c framework. Once the handler table exists (U3), it lists every field a ported handler reads that the input does not provide.

**Causes found by the development runs, each fixed and kept as a named test in `calc_state.test.js`.**
1. Rebuild order: one side's raw state was written before the other side's Mega Evolution ran its new ability (Scrafty-Mega's Intimidate lowered Attack a second time, and a White Herb was used up). Fix: every form on both sides first, then raw state.
2. Protean: Protean works once each time a Pokémon comes in, and Showdown remembers that in the ability's own state. The input did not carry it, so a rebuilt Meowscarada changed type again and its Flower Trick hit harder. Fix: the input now carries Protean / Libero used. After a search of every pool move's power code and every ability and item state flag, it also carries the rest of that kind of state: Supreme Overlord's fallen count, times hit (Rage Fist), last turn's move result (Stomping Tantrum, Temper Flare, the Metronome item), this turn's switched-in, hurt, stats-raised and stats-lowered flags, and the Metronome item's move and count.
3. Throat Chop: Showdown stops a sound move under Throat Chop by replacing the move with `false`, and the reference (U1) crashed on it. Fix: the reference reports a new kind, `cannot` (no values, accuracy false), which the exact comparison accepts and the calculator must match. The U1 tests still pass, 10 of 10.
4. Payback in the middle of a turn: when a player picks a replacement after U-turn or Flip Turn, the turn is not over, and Showdown's list of actions still to run holds the moves of the Pokémon that have not acted. Payback's power depends on that list. Fix: the input now says, for each Pokémon, whether it still has a move to make this turn, and who has hit it (Avalanche, Comeuppance and Metal Burst read that); both were found by searching every pool move, ability and item's damage code for this kind of read. For the opponent, "still to move" is left unknown in the one part of a turn where the player cannot know it (switches are under way and a queued opponent switch is hidden), and the exact damage of hits on the opponent's Pokémon is left out (the player sees only percentages).

**Tests.** `engine/test/calc_state.test.js` 20 of 20: the 6 written before the code, plus 14 added. The added tests show each harness can fail (a changed, leaked or missing field; a wrong boost in the rebuild; a missing spread is refused), cover Mega Evolution, Illusion, team preview and a small real-game run, show the view pairs and the planted peek, test the 3.15c framework, the provisional teams (seeded, validator-checked, unusual spreads as C17 says) and the turn state, and keep the four named cases above. `calc_reference.test.js` 10 of 10. Earlier phases unchanged: Node tests other than Phase 3's 134 of 134, Phase 1 and 2 Python tests pass, Phase 0's script passes. Other Phase 3 tests still fail only because their units are not built yet (3.15c's full check needs U3's handler table).

**Development runs (not attempts; development seeds recorded in `runs/phase-3/seeds-dev.jsonl`).**
- 3.15a / 3.15b / 3.6a (reader), seed 201, 300 points, one process: 0 problems after one fix to the rebuild (the Pokémon brought behind the leads are now chosen from the input's own information).
- Seed 202, 16,000 points split over 8 processes (2,000 each). The first runs found causes 1, 2, 3 and 4 above, each fixed and turned into a named test before the run was repeated. The final run, on mains power with no thermal warnings, took 61 minutes (14:22 to 15:24 IST): **16,000 decision points** in 934 games (team preview 1,867, turn 12,025, switch 2,108; seat p1 8,009, p2 7,991). The battle was unchanged by reading at every point. Every input equalled the battle field by field (player's view and true spreads): 0 mismatches. Pack / unpack was exact at every point: 0 mismatches. The round trip covered **14,016 positions and 323,886 move-and-target pairs**, with 0 different reference values, 0 rebuilt battles that read back differently and 0 refusals. 117 positions with a Pokémon under Illusion on the field were left out by design, and counted. 0 errors. **Development mismatches: 0.**
- 3.15d, seed 203: 200 pairs (50 each: hidden spread, hidden random seed, pending choice, held-back Pokémon), 200 of 200 identical. Planted peek, seed 204: 40 pairs; every hidden-spread pair and every held-back pair differed (10 of 10 each), so the check can fail.

**Speed.** About 0.5 to 0.7 decision points per second per process, almost all of it the reference's 32 fresh battle copies per pair. 3.15's formal 100,000 points take about 14 hours in one process, or about 2 to 2.5 hours split over 8 processes (`--shard k --shards 8`), which U13 will use.

**Known limits, flagged for later units.** The Illusion user's own sheet entry is read by the normal rule; facts touching a side with a possible Illusion are U10's to mark 'not computed' (C12), and if that marks more than 1% of facts, U10 must report it. The provisional teams are not equal by species (Showdown's generator applies its own type limits; Floette-Eternal's generator set is always rejected by the validator, as it is event-only); Phase 4 builds the real generator.

### U3: the Rust workspace, the napi-rs binding, the build hash, Rust hygiene, the generator and the manifest machinery (2026-12-15, on battery power, 76%; logged only: this unit takes no timing measurement)

**What was built (plain English).**
- **The Rust workspace** `calc/`: `calc/core` (the calculator itself, plain Rust, crate `vespasian_calc`) and `calc/node` (the thin napi-rs layer that lets Node call it, crate `vespasian_calc_node`, napi 3 / napi-derive 3 / napi-build 2). `calc/Cargo.lock` lists the exact versions (49 packages). The one build command is `python -m vespasian.calc.build`: it runs `cargo build --release --locked` with the Homebrew cargo, keeps downloaded crates in `.cache/cargo` and build output in `calc/target`, copies the result to `calc/target/release/vespasian_calc.node`, and refuses to place it unless the build hash inside it equals the source tree's. `--planted` builds the separate planted-errors addon for 3.13b (`vespasian_calc_planted.node`); the production addon never has plants.
- **What the calculator can do so far.** It reads the packed battle input exactly as the state reader wrote it (the reading code is generated from the reader's own schema, so the two sides cannot drift), checks every request, and has Showdown's integer arithmetic ported (`calc/core/src/arith.rs`: truncation, the 4096-based modifiers and their chaining, the damage roll, clamping). It does not compute damage yet: every damage answer is marked 'not computed' with the cause "damage formula not ported yet" until U4 ports the formula. That is the 'not computed' marker working as C12 says, not a fallback.
- **The binding** `engine/src/calc/binding.js`: `load({mode})` with two modes. `production` (the workers) needs `calc/manifest.json`, which only a passing formal run can write, to match the installed Showdown and the addon; `verify` (this phase's harnesses) needs the installed Showdown to match the port list `calc/data/sources.json` and the addon to be the current source build. Every refusal is a `CalcLoadError` with a code (`ADDON`, `MANIFEST`, `BUILD`) and a message naming what differs. The handle reports `binding === 'napi-rs'` and its build hash.
- **Workers refuse to play without facts.** A worker started with a `facts` setting loads the calculator first; if it cannot, it prints "the fact calculator could not be loaded ... (it never plays without facts)" with the cause and exits with code 4 before connecting or playing anything.
- **The build hash** (`vespasian/calc/buildhash.py`, `engine/src/calc/buildhash.js`, and the addon's build script): one fingerprint of the calculator's source files, `Cargo.lock` and the generated inputs compiled in. All three compute the same value.
- **Rust hygiene** (`vespasian/calc/hygiene.py`): scans the project's scripts and config for any command that would install, upgrade or remove Rust, or a toolchain file (0 found); gives the cargo settings that keep everything in the project; lists `~/.cargo` without creating it; reads the Rust versions from the PATH.
- **The generator** `engine/tools/calc_gen.js`: from the pinned Showdown it writes `calc/data/dex.json` (the Champions data the calculator is built from), `calc/data/layout.json` (the input layout and string dictionary), `calc/fixtures/arith.json` (Showdown's own arithmetic results), and, after a build, `calc/data/handler-table.json` (every item, ability, move and condition that can change damage, accuracy, type or speed, with its status) and `calc/data/sources.json` (the Showdown files the calculator is ported from, 30 so far, with checksums). `calc_gen.js check` regenerates all of it and fails naming any committed file that differs.
- **The handler table, first version**: 366 rows (17 conditions, 58 items, 116 abilities, 175 moves). A row exists when an entry has a handler on one of 27 damage-, accuracy- or speed-related events, a data field the damage formula reads (Foul Play, Body Press, multi-hit, fixed damage, Cloud Nine), or is tested by name inside Showdown's own damage, type, immunity or speed functions (Levitate, Air Balloon, burn, Guts, Trick Room and the like). Every row is still unassigned (`status: null`): the handler units U5-U8 give each one its status.
- **Coverage and review machinery** (`engine/src/harness/calc_coverage.js`): `coverage()` builds the required list from the four sources the plan names (764 entries from the stats table, 274 from the random sets, the 12 Reg M-D-only items, 932 legal in Reg M-D) and lists what is not yet covered; `reviewProblems()` / `reviewRequest()` check the independent reviewer's record for 3.1c.
- **The manifest** (`engine/src/calc/manifest.js`, `vespasian/calc/manifest.py`): the checks against the installed Showdown, and the writer that refuses unless every check passed formally on one build (3.19c). `calc/manifest.json` does not exist yet: only `verify phase-3 --write-manifest` after the formal runs may write it.
- **The fact schema skeleton** (`engine/src/calc/facts.js`, 3.12a): the six groups, the neutral values and a check that names any fact without the 'not computed' marker.
- **`cargo test` is the fourth fast suite** (`vespasian/verify/fast.py`).

**Checks this unit covers, as of now.**
- 3.17d: a missing addon is refused (`ADDON`, names the path); a worker that cannot load the calculator exits non-zero with a clear message and plays nothing. Pass.
- 3.17e: the handle is the napi-rs addon. Pass.
- 3.19a / 3.19b: an altered file checksum and an altered commit are each refused with a reason naming them; a production load with a mismatched manifest is refused (`MANIFEST`), with another build is refused (`BUILD`), with a matching manifest loads. Pass.
- 3.19c: the manifest writer refuses a development run, a development row, a failed row, a missing row, a row from another build and a stale build hash, and writes nothing. Pass.
- 3.19d: the port list names every file a ported row comes from (none ported yet) and the core formula's files. Pass.
- 3.20a: `cargo build --release --locked` succeeds with `/opt/homebrew/bin/cargo`; Rust version `rustc 1.100.1 (20ddd0171 2026-11-25) (Homebrew)`, `cargo 1.100.1 (3acc79c0c 2026-11-05) (Homebrew)`. `Cargo.lock` exists; the test that it is committed passes once the phase commits (the build units commit nothing).
- 3.20b: 0 forbidden hits; a planted `rustup`, `brew upgrade rust` and `rust-toolchain.toml` are each found. Pass.
- 3.20c: `~/.cargo` did not exist before the builds and still does not; the crates are in `.cache/cargo` (28 MB). Pass.
- 3.20d: versions recorded above; the same answer is required at the end of the phase.
- 3.21: Python, Node and the addon compute the same build hash (`83cd58d1...` for this tree); it changes with code and `Cargo.lock` and not with build output or scenarios. Pass.
- 3.1c: the review record's format and its check are built and tested on synthetic records; the record itself is written by the independent reviewer once the table is closed out (U8).
- 3.12a: every calculator answer carries the marker; the schema check names facts without it. Pass (skeleton; U10 builds the fact groups).

**Tests.** `engine/test/calc_binding.test.js` 6 of 6. `engine/test/calc_coverage.test.js`: the table parts pass (regenerates identically, 3.15c fields read are all in the input, 3.19d sources); the status, coverage and review tests fail as planned until U5-U8 assign statuses, add scenarios and get the review. Added `engine/test/calc_gen.test.js` 11 of 11 (every generated file up to date; the Rust side decodes the reader's real inputs exactly, 12 of 12, plus a string outside the dictionary; request packing and refusals; the marker; the schema check; the row rules; the review format; the coverage rule on a synthetic table; production loads with a matching and a mismatched manifest; the planted addon refused where it does not belong). `tests/phase3/test_buildhash.py` 4 of 4, `test_manifest.py` 9 of 9, `test_hygiene.py` 5 of 6 (the sixth needs the commit), added `test_calc_build.py` 4 of 4. Rust: `calc/core/tests/arith.rs` 8 of 8 (the 5 written before the code plus 3 added for decimals and clamping), added `calc/core/tests/input.rs` 5 of 5; `scenarios.rs` fails as planned until U4 writes scenarios. Earlier phases unchanged: Phase 1 and 2 Python tests pass, Node tests outside the later units' 186 of 186 pass (Phase 1-2 and U1-U3), Phase 0's script passes.

**Development mismatches: 0.** This unit computes no damage values, so it has no differential or real-game run of its own; its exactness checks are the arithmetic against Showdown (1,975 cases, 0 different) and the input decoding against the state reader (0 different).

### U4: the core formula on plain attacks, the differential generator, the scenario machinery, the real-game skeleton and the first planted errors (2026-12-15, on battery power, 73% falling to 47%, no thermal warning; logged only: this unit takes no timing measurement)

**What was built (plain English).**
- **The core damage formula in Rust** (`calc/core/src/damage.rs`), ported line by line from Showdown's `getDamage` and the Champions `modifyDamage`: type immunity (Ground against Flying through `isGrounded`, every other type through the type chart; status moves ignore type immunity unless their data says otherwise, as Showdown's move data does), base power, the critical hit ignoring bad Attack and good Defense stages, stats with stages (Showdown's boost table and rounding), the base damage with each of its truncations, the +2, the spread reduction when a move hits more than one target, the critical-hit 1.5x, the damage roll, the same-type bonus (an added type counts), type effectiveness, the minimum of 1 and the final 16-bit truncation; and accuracy with accuracy and evasion stages. The type chart and the move data it needs are generated from the pinned Showdown (`calc/core/build.rs` from `calc/data/dex.json`).
- **What it refuses to compute yet.** The calculator knows every handler-table row (the new generated file `calc/data/handler-rows.json`, compiled in and part of the build hash). Whenever a row that is not ported yet is present (the move; any active Pokémon's ability, item, status, volatiles or form; weather, terrain, rooms, side conditions), the answer is 'not computed' with the cause `kind:id: handler not ported yet`. So no answer ever silently skips an effect: until U5-U8 port the rows, the calculator computes exactly the plain attacks and marks everything else. Also marked: a fact whose attacker or target is on the opponent's side while that side may hold an Illusion user [C12], and a fact without known stats (the opponent's hidden spread; U11 computes those over the spread guesses).
- **One way to build a test battle** (`engine/src/calc/gen/situation.js`): two teams of four through the engine's own `Game`, then Showdown's own functions for each change (Mega Evolution, stages, HP, status, fainting, ability, item, an item used up, added or changed types, volatiles, weather, terrain, rooms, side conditions). A change that does not take effect exactly, or names something that does not exist, is refused, never ignored.
- **The scenario suite** (`engine/src/calc/scenarios.js`, `engine/tools/calc_scenarios.js`, files in `calc/scenarios/<category>/`): 178 scenarios in the five core categories: boosts 78 (every Attack, Defense, Sp. Atk, Sp. Def, accuracy and evasion stage from -6 to +6, combinations, clamping, a move that never misses), critical hits 17, same-type bonus 39 (one per type, none, added and changed types, and 16 Mega Evolution cases: 8 Megas before and after evolving), type immunities and effectiveness 23, spread reduction 21 (two foes, one fainted, three targets for Earthquake, an immune ally still counting, 13 spread moves). Every expected value comes from the reference; nothing is typed by hand. Each file also carries the packed input, so the Rust test reads the same cases.
- **The differential generator** (`engine/src/calc/gen/differential.js`, `engine/tools/calc_differential.js` to split a run over 8 processes): each situation is a real Showdown battle built from its seed and number alone. It varies the species (the 100 pool Pokémon and their Megas, and the other Reg M-D species), spreads (usage, unusual, extreme), the move, items, abilities, HP, status, stages, weather, terrain, rooms, screens and other side conditions, volatiles, Mega state, targets (spread moves, a fainted Pokémon, the partner as target), types and whose view is read. Items, abilities and moves are drawn from the handler table row by row, so rare effects come up as often as common ones. Plain mode allows no row anywhere on the field. It reports, per row, in how many situations it was active, the share with three or more active rows, every dimension's count, and how many draws had to be drawn again and why.
- **The real-game harness skeleton** (`engine/src/harness/calc_games.js`): plays the provisional teams between bots and, at the start of every move action, compares the calculator with the reference for the attacker's move against every other Pokémon on the field (3.2a), checking that reading the battle changes nothing. The other parts (actual damage, ranges, speed, KO flags, accuracy against the game, what-ifs, the type-chart check) belong to later units and are listed as not built; the run cannot pass until they exist. A development-only option (`plain: true`) takes items away and gives abilities without rows, so the core formula meets real game states now.
- **Planted errors** (`calc/core/src/planted.rs`, `engine/src/harness/calc_planted.js`, `calc.plants()` / `calc.setPlant()` in the binding): 24 deliberately wrong versions of the formula, compiled only into the separate planted addon. Two first ideas were found to change nothing at level 50 and were replaced by real errors.

**Causes found, each fixed and kept.**
1. Status moves and type immunity: Scary Face into Sinistcha (a Ghost type) was "immune" in the port, but Showdown gives a status move no type immunity unless its data says so (Thunder Wave does). Found by the plain differential trial (development seed 2, situation 18); fixed by porting Showdown's `ignoreImmunity` default; kept as the scenario `status_move_ignores_type_immunity_scary_face_into_ghost`.
2. Battle Armor and Shell Armor stop critical hits with a constant (`onCriticalHit: false`), not a function, so neither the handler table nor the reference saw them. Found while writing the critical-hit scenarios. Fixed in both: the table now makes a row for a constant handler (366 to 369 rows), and the reference records it when Showdown uses it. Kept as a test in the added `calc_core.test.js`.
3. The reference names an embedded condition by its effect type (`condition:reflect`), the handler table by its owner (`move:reflect`), so Reflect, Light Screen, the terrains, Helping Hand and the like could never have counted as covered (3.1b) or active (3.14b). Found by the per-row counts of the first non-plain run (seed 402). Fixed by one mapping (`rowKeyOf`) used by the coverage check, the generator and the scenario tool; kept as a test.
4. The Illusion rule first marked every fact while the opponent might hold an Illusion user, including a hit on one's own partner. Narrowed to facts whose attacker or target is on that side, as C12 says; kept as a test.
5. The setup accepted an item name that does not exist (Showdown stores any string). Now refused; kept as a test.

**Checks this unit covers, as of now (development counts, development seeds; not attempts).**
- 3.1a (core categories): all 178 scenarios equal the reference exactly through the binding. The test that every plan category has a scenario fails until U5-U8 add the other ten categories, as planned.
- 3.1d: every scenario file equals a fresh run of the reference (`calc_scenarios.js check`). Pass.
- 3.17b: `calc/core/tests/scenarios.rs` reads the same 178 packed scenarios and equals them in plain Rust. Pass (the speed-scenario test in the same file waits for U9). Check added when U4 was finished: the Rust test first compared only the kind and the 32 values; it now also compares the type multiplier and the accuracy with the reference's values, mapped exactly as the binding maps them, as the plan's meaning of "exact" requires. All 178 still pass.
- 3.14a (plain), seeds 401, 403 and 405 (8 processes each): **400,000 generated situations, 387,181 compared exactly, 0 mismatches, 0 incomplete, 0 errors**; the other 12,819 were marked 'not computed' because the opponent's team held an Illusion user (C12). 401 (200,000) and 403 (100,000) ran on an earlier build of this unit; 405 (100,000; 96,842 compared) ran on the final build and generator. About 30 situations per second per process. Confirmation run when U4 was finished, seed 406 (registered), 100,000 situations on the final build (hash 93b4d3d6...), 8 processes, about 8 minutes, on battery power (44% falling to 38%, no thermal warning): **96,749 compared exactly, 0 mismatches, 0 incomplete, 0 errors, 0 other random draws**; the other 3,251 were 'not computed' for the Illusion rule alone (C12). Progress lines in `runs/phase-3/progress.jsonl`, summary in `runs/phase-3/dev/u4-diff-406-plain.json`.
- 3.14 (all rows, information), seed 404, 40,000 situations on the final build: every situation is 'not computed' (no row is ported yet), 0 errors, 0 incomplete; 330 of 369 rows were active at least once (median 228 situations); 66% of situations had three or more active rows (3.14c needs 30%). The 39 rows never active are listed for the handler units: speed-only abilities and items (Gale Wings, Prankster, Quick Draw, Quick Feet, Slush Rush, Stall, Swift Swim, Quick Claw), conditions that need a special state (Arceus and Silvally forms, Commander, the strong weathers, Dynamax, partial trapping, Rollout's storage) and moves whose effect is a state the generator does not set yet (Protect-like volatiles, the two-turn moves' semi-invulnerable states, Ally Switch, Trick, Switcheroo and others). 3.14b (each ported row active in at least 2,000) is the handler units' to meet as they port.
- 3.2a (plain development option), seeds 411-418: 200 games, **3,225 attacks compared exactly, 0 mismatches, 0 errors**; 9,344 not computed (rows the plain option leaves in: moves such as Protect and Knock Off, weather and terrain from moves, Mega abilities, burns). With the real provisional teams every attack is still 'not computed', so 3.2a proper starts counting once U5-U8 port the rows.
- 3.13b: 24 plants, every one caught by the scenarios (`calc_planted.test.js` 3 of 3).

**Tests.** `calc_scenarios.test.js` 2 of 3 (the category test needs U5-U8). `calc_differential.test.js` 5 of 8: reproducible situations, plain mode activates no row, 3.14c weighted (42% at seed 12), 3.13a fails against the stub, progress lines; still failing as planned: 3.14a's small non-plain run (it needs ported rows to compare anything), 3.14d (U11), 3.4c (U9). `calc_planted.test.js` 3 of 3. Added `calc_core.test.js` 4 of 4 (setup refusals; constant handlers and owner rows; the Illusion rule; plain real games). `calc_games.test.js` fails as planned (later units). Rust: `arith.rs` 8 of 8, `input.rs` 5 of 5, `scenarios.rs` 1 of 2 (speed: U9). Earlier units' tests unchanged and passing (`calc_reference` 10 of 10, `calc_state`, `calc_binding` 6 of 6, `calc_gen` 11 of 11, the table parts of `calc_coverage`). Whole fast suite: 182 s (target 300 s; 176 s when re-run as U4 was finished, every failure again belonging to a later unit or the phase commit); Phase 1 and 2 tests all pass, Phase 0's script passes; every failing test belongs to a later unit (U5-U14) or needs the phase commit (`Cargo.lock`).

**Development mismatches still open: 0.**

**Information for later units.** In non-plain generation about 1 draw in 10 is drawn again because a step did not take effect (an item that cannot be used up, Smack Down on a grounded target, a Mega that cannot evolve, and 54 times a Showdown function failing inside a step); in plain mode about 1 in 4, mostly because an ability with no row set the weather or a terrain on switching in. The reasons are counted in every run's summary (`redrawReasons`).

### U5: the condition handlers: weather, terrain, screens, statuses, side and field effects, ally support, Mega state (2026-12-15, on mains power, battery 72% charging to 100%, no thermal warning; logged only: this unit takes no timing measurement)

**What was built (plain English).** The calculator now knows the effects that come from the battlefield rather than from a Pokémon's item, ability or move. Each one is translated from the pinned Showdown code and named in the calculator's list of ported handlers with the Showdown file and function it came from.
- **Weather:** rain and sun (Water and Fire moves 1.5x or 0.5x), the strong weathers (Primordial Sea, Desolate Land, Delta Stream), Sandstorm (Rock types' Sp. Def 1.5x) and Snowscape (Ice types' Defense 1.5x), all switched off by Cloud Nine.
- **Terrain:** Electric, Grassy, Psychic (moves of that type 5325/4096 for a grounded attacker) and Misty (Dragon moves halved into a grounded target); Grassy Terrain halves Earthquake and Bulldoze into a grounded target.
- **Screens and guards:** Reflect, Light Screen and Aurora Veil (2732/4096 in doubles, not on a critical hit); Quick Guard and Wide Guard (see the cause found below).
- **Field effects:** Gravity (grounds everyone, accuracy 6840/4096, stops moves Gravity forbids), Magic Room (items do nothing), Wonder Room (Defense and Sp. Def swapped).
- **Statuses:** burn (physical moves halved, not Facade, not with Guts) and freeze (a move that thaws the user). Paralysis changes only speed and goes with the speed unit (U9), as do Tailwind and Trick Room; none of the three changes a damage value, which three scenarios check against Showdown.
- **Ally support:** Helping Hand (1.5x power, 2.25x when used twice), Charge, a Gem's boost, Focus Energy and Dragon Cheer (they change only the chance of a critical hit, so the values are unchanged), and Commanding (a Pokémon inside Dondozo is left out of a spread move's targets).
- **Mega state** needs no handler of its own: the input carries the current form, types and ability, and Mega attackers and targets (about 11% and 8% of situations) are in every development run.
- **Showdown's handler order** (`calc/core/src/events.rs`): when several effects change one number, they run in Showdown's order. Where Showdown picks the order at random, or by a speed the calculator is not given, the calculator works the number out in every possible order; if they all agree the answer is exact, otherwise it is marked 'not computed' [C12].
- **Reviewed, not ported:** Arceus's and Silvally's types, Dynamax and Rollout's storage cannot occur in Reg M-D ('not computed' with that cause if they ever did); partial trapping changes no damage value (the independent reviewer confirms this when the table is closed out, U8).
- **Rows left to the moves unit (U8):** the volatiles that are part of a move's own mechanics (the Protect family, Substitute, Dig / Fly / Dive / Bounce, Minimize, Glaive Rush, Roost, Throat Chop, Electrify, Lock-On, Endure, Gastro Acid). Each such row also holds the move's own handlers, and a row is ported whole. Until then any situation with one of them is 'not computed', never guessed.

**Cause found by the development runs, fixed and kept.**
1. **Quick Guard and Wide Guard against Unseen Fist and Piercing Drill.** The first 100,000-situation run (development seed 502) found 3 mismatches, each with Quick Guard against a priority contact move (First Impression, Aqua Jet). In Showdown, Quick Guard and Wide Guard ask whether the attacker can get through. An attacker with Unseen Fist or Piercing Drill gets through with a contact move, and Champions then cuts that damage to a quarter. The handler table did not know these two abilities at all: the question is asked through a Showdown event ("HitProtect") that was missing from the table's list of events.
   - **Fix:** the event was added to the list, along with the two Showdown helper functions involved. The table grew from 369 to 371 rows.
   - **The port:** both abilities and the quarter-damage step are ported (`conditions::bypass_protect`, `abilities::hit_protect_lets_through`). They are ported here rather than in the abilities unit because Quick Guard and Wide Guard cannot be exact without them.
   - **Kept:** the 3 found situations are named scenarios (`screens_found_502_*`), plus 7 written scenarios: let through, no contact, no priority, single target for Wide Guard, with Reflect, Piercing Drill. There is also a new plant (45).
   - **Generator:** 3% of situations now set up exactly this case. Without it, the two abilities would be active far less than 3.14b's 2,000 times in the formal run.
   - **For U8:** the Protect family's volatiles ask the same question, so the moves unit ports the same check for them.
2. **Failure examples could be crowded out.** The same run reported 3 mismatches with no example: 'not computed' examples had filled the list of 20. The tally now keeps failure examples in a list of their own (`engine/src/calc/compare.js`). This adds information only; no count changed.

**Checks this unit covers, as of now (development counts, development seeds; not attempts).**
- **3.1a / 3.1d / 3.17b:** 266 scenarios. 88 of them are in this unit's categories: weather 23, terrain 21 (with Gravity, Magic Room, Wonder Room and Trick Room), screens 21, burn and statuses 9, ally support 14. Every one equals Showdown's own damage function exactly through the binding and in plain Rust, and every committed value equals a fresh run of the reference.
   - Every ported row of this unit is covered by at least one scenario (3.1b).
   - The category test still waits for the item, ability, multi-hit, fixed-damage and stat-dependent categories (U6-U8).
- **3.13b:** 45 plants, every one caught (21 of them for this unit: burn, weather, screens, terrain, Helping Hand, Gravity, Wonder Room, Delta Stream, Gem, Charge, the guard bypass).
- **3.14a (development draw of rows already handled, `--ported`):**
  - Seed 504, 100,000 situations after the fix: 97,224 compared exactly, 0 mismatches, 0 incomplete, 0 errors.
  - **Seed 505, confirmation run on the final build (hash 9f4bc50b...) and generator** (100,000 situations, 8 processes, 18:37 to 18:53 IST, mains power, no thermal warning): **97,142 compared exactly, 0 mismatches, 0 incomplete, 0 errors**. The other 2,858 were 'not computed' only because the opponent's team held an Illusion user (C12).
  - How many times each ported row was active in that run (its Showdown handler ran):

| Row | Active | Row | Active | Row | Active |
|---|---|---|---|---|---|
| Psychic Terrain | 13,193 | Primordial Sea | 6,515 | Sandstorm | 3,133 |
| Electric Terrain | 11,929 | Desolate Land | 6,484 | Frozen (thaw) | 2,489 |
| Grassy Terrain | 11,781 | Delta Stream | 6,448 | Dragon Cheer | 1,695 |
| Aurora Veil | 11,700 | Snowscape | 4,913 | Gem | 1,659 |
| Reflect | 11,597 | Burn | 4,863 | Helping Hand | 1,662 |
| Light Screen | 11,516 | Gravity | 3,806 | Charge | 1,649 |
| Misty Terrain | 10,069 | Wonder Room | 3,781 | Focus Energy | 1,624 |
| Quick Guard | 9,062 | Commanding | 3,628 | Piercing Drill | 1,337 |
| Sunny Day | 8,053 | Magic Room | 3,613 | Unseen Fist | 1,310 |
| Rain Dance | 7,952 | | | | |
  - The same run had Mega attackers 11,350 times and Mega targets 7,519 times; three or more active rows at once in 25.7% of situations.
- **3.14 (full draw, information), seed 503, 40,000 situations:** every situation is still 'not computed', because nearly every one holds an item, ability or move row that U6-U8 have not ported yet. There were 0 errors, so no value was ever given past a row that is not handled.
   - Rate in this draw: every ported row of this unit was active at least 194 times per 40,000 situations. That is about 24,000 per 5,000,000, so 3.14b's 2,000 is within reach in the formal run. Three or more active rows: 67%.
- **3.2a (real games, plain development option), seeds 511-518:** 200 games, **7,668 attacks compared exactly, 0 mismatches, 0 errors**. U4 managed 3,225, because weather, terrain, screens, Tailwind and Trick Room set by real moves now compute. 4,314 were still 'not computed', mostly Protect (1,714) and other move rows (U8).

**Tests.**
- `calc_scenarios.test.js` 2 of 3. The category test needs the U6-U8 categories.
- `calc_planted.test.js` 3 of 3. `calc_core.test.js` 4 of 4. `calc_gen.test.js` 11 of 11.
- `calc_differential.test.js` 5 of 8. Still failing, as planned:
  - 3.14a's small full-draw run compares nothing until items, abilities and moves are ported (U6-U8).
  - 3.14d belongs to U11 and 3.4c to U9.
- `calc_coverage.test.js`: the table parts pass. Status, coverage and review wait for U6-U8.
- Rust: `scenarios.rs` damage test passes on all 266 scenarios (the speed test waits for U9). `conditions.rs` 2 of 2, `arith.rs` 8 of 8, `input.rs` 5 of 5.
- The whole fast suite: see below.

**Development mismatches still open: 0.**

**Information for later units.**
- **For U13 (3.13c, the formal run):** Showdown's own copy draws random numbers in two harmless cases now that conditions are ported. The 3.13c harness requires 0 such draws, so the formal run could fail on them. Either needs a decision before that run.
  - Case 1: two effects that change one number are tied, for example a screen on each side, or Reflect and Light Screen together. Showdown shuffles them at random (`speedSort`). The calculator checks every order and gets the same value; the reference's value does not depend on the draw.
  - Case 2: the chosen target is a Pokémon inside Dondozo (Commanding). Showdown picks another target at random (`getRandomTarget`).
  - Size: these were 4.8% of the ported-draw situations. In real games, two screens up at once makes them likely.
  - The reference forces neither draw. Telling such draws apart from a forced one, or keeping them out of 3.13c's count, would loosen a check the workflow added, so it is not done here.
- **For U7 / U8, the order of TryHit handlers:** a protection's TryHit can only let a move through (Unseen Fist) if no earlier TryHit handler returned a falsy value. The guards (priority 4) currently run before Psychic Terrain's TryHit. A unit that ports an earlier TryHit handler that blocks, such as an absorbing ability, must keep this order in mind.
- **Speed of the development runs:** about 25 to 30 situations per second per process, or 13 to 14 while another heavy job shared the machine.

### U6: the item handlers: held items, berries and items used up (2026-12-15, on mains power, battery charged 100%, no thermal warning recorded; logged only: this unit takes no timing measurement)

**What was built (plain English).** The calculator now knows what a held item does to a damage number. Each item is translated from the pinned Showdown code (`data/items.ts`; the Champions version only changes which items are legal) and named, with its Showdown function, in the calculator's list of ported handlers (`calc/core/src/handlers/items.rs`).
- **Power items:** the 18 type items (Charcoal, Mystic Water and the rest: 4915/4096 for a move of their type), Muscle Band and Wise Glasses (4505/4096 for physical or special moves).
- **Stat items:** Choice Band and Choice Specs (1.5x Attack or Sp. Atk), Light Ball (2x for Pikachu), Assault Vest (1.5x Sp. Def).
- **Final damage items:** Life Orb (5324/4096), Expert Belt (4915/4096 on a super-effective hit), the Metronome item (more damage for each repeated use; see below).
- **Berries:** the 17 resist berries halve a super-effective hit of their type, and Chilan Berry any Normal hit. The berry is eaten during the hit, exactly as Showdown does it: not through a substitute, not under Magic Room or Klutz, and not when a standing foe has **Unnerve**.
- **Used-up item:** the Normal Gem is used up by a Normal move, which then gets the Gem's 5325/4096.
- **Accuracy items:** Bright Powder (the target's, 3686/4096), Wide Lens (4505/4096), Zoom Lens (4915/4096 when the target has already moved this turn).
- **Grounding:** Air Balloon (immune to Ground moves) and Iron Ball (grounded; a Flying holder takes Ground moves neutrally).
- **No change to the numbers, checked against Showdown:** Choice Scarf (speed only), King's Rock (a flinch chance), Scope Lens and Leek (the chance of a critical hit, not its size), Focus Sash (it only changes the damage actually dealt; the helper is ready for U8, which computes the dealt values).
- **Speed:** Choice Scarf's 1.5x and Iron Ball's 0.5x speed are ported as a ready function for the speed unit (U9).
- **Reviewed, not ported:** Focus Band is 'not computed' (it survives on a 10% random draw [C12]). Oran Berry and Sitrus Berry change no damage number (reviewed not affecting; the independent reviewer confirms this at close-out). Quick Claw changes only the move order, by a random draw, so it goes with the speed unit (U9), as paralysis did.
- **The 12 items only Reg M-D allows:** three have a row (Assault Vest, Choice Band, Choice Specs), all ported. The other nine (four Mega Stones, Flame Orb, Toxic Orb, Adrenaline Orb, Mirror Herb, Weakness Policy) have no handler on an event a damage number depends on, so they have no row. The coverage check lists no item as missing except Quick Claw (speed).

**A gap found in the handler table, fixed (before any run).** Showdown eats a resist berry inside the damage step itself, and uses a Gem just before it. Both raise further events ("UseItem", "TryEatItem", "EatItem", "AfterUseItem") that other effects answer: Unnerve stops the berry, Cheek Pouch and Cud Chew react to it, Symbiosis hands the partner's item over. These events were missing from the table's list, so those effects were invisible.
- **Fix:** the four events were added, with the two Showdown functions that raise them. The table grew from 371 to 377 rows: Unnerve, Cheek Pouch, Cud Chew, Symbiosis, Oran Berry and Sitrus Berry are new rows, and Berserk, Ripen and Unburden gained events.
- **The port:** Unnerve, Cheek Pouch, Cud Chew and Symbiosis are ported here (in the items file, so the abilities unit's file is untouched), because the berries cannot be exact without them.

**Cases that are 'not computed' by design, each with its cause (tested in `engine/test/calc_items.test.js`).**
- **The Metronome item after a repeated move.** The move's own first step updates the count before the hit. Showdown's damage function on a copy (the reference) skips that step and reads the old count, so no value is right for both. The answer is computed only when that step would leave the count unchanged (for example the first use). For U8 / U13: the reference does not run any move's first ("TryMove") step.
- **Zoom Lens when it is hidden whether the target still moves** (the opponent's choices before the turn plays out).
- **A Normal Gem used next to a Symbiosis partner that holds an item:** the handover mid-move depends on things the input does not hold [C12].

**Checks this unit covers, as of now (development counts, development seeds 601-619; not attempts).**
- **3.1a / 3.1d / 3.17b:** 116 new scenarios in the `damage_items` category, every ported item and the four abilities in at least one. Every one equals Showdown's own damage function exactly through the binding and in plain Rust, and every committed value equals a fresh run of the reference. The category test still waits for the ability, multi-hit, fixed-damage and stat-dependent categories (U7, U8).
- **3.13b:** 10 new plants (601-610), every one caught by a scenario.
- **3.14a (development draw of rows already handled, `--ported`):** seed 601, 3,000 situations: 2,908 compared exactly, 0 mismatches. **Seed 602, 200,000 situations:** **194,232 compared exactly, 0 mismatches, 0 incomplete, 0 errors** (2 processes, 19:39 to 20:31 IST, mains power, no thermal warning recorded, other units' runs sharing the machine). Of the other 5,768, 5,761 were 'not computed' only because the opponent’s team held an Illusion user (C12) and 7 were the Gem-and-Symbiosis case above. Item cases set up by the generator: 7,780; three or more active rows at once in 33.2% of situations.
  - **Seed 603, confirmation run on the final build (hash 8d908e8a...) and generator** (60,000 situations, 3 processes, 20:35 to 20:55 IST, mains power, no thermal warning recorded, load average about 40 from the parallel units): **58,348 compared exactly, 0 mismatches, 0 incomplete, 0 errors**; 1,650 'not computed' for Illusion (C12), 2 for the Gem-and-Symbiosis case.
  - How often each item row was computed and active in the seed 602 run (its Showdown handler ran): every ported row of this unit at least 267 times, or about 6,700 per 5,000,000 in this draw (3.14b needs 2,000 in the formal run, which uses the full draw).

| Row | Active | Row | Active | Row | Active | Row | Active |
|---|---|---|---|---|---|---|---|
| Iron Ball | 1,830 | Bright Powder | 769 | Scope Lens | 671 | Black Belt | 629 |
| Normal Gem | 1,809 | Kebia Berry | 768 | Silk Scarf | 671 | Fairy Feather | 629 |
| Light Ball | 1,655 | Charti Berry | 767 | Life Orb | 665 | Black Glasses | 628 |
| Air Balloon | 1,453 | Passho Berry | 765 | Choice Scarf | 664 | Twisted Spoon | 626 |
| Kasib Berry | 859 | Yache Berry | 765 | Wide Lens | 664 | Poison Barb | 621 |
| Wacan Berry | 838 | Roseli Berry | 761 | Soft Sand | 663 | Metal Coat | 607 |
| Unnerve | 832 | Shuca Berry | 757 | Wise Glasses | 654 | Muscle Band | 604 |
| Chilan Berry | 830 | Occa Berry | 748 | Focus Sash | 650 | Miracle Seed | 600 |
| Payapa Berry | 811 | Zoom Lens | 728 | Magnet | 649 | Choice Specs | 598 |
| Coba Berry | 808 | Choice Band | 727 | Hard Stone | 647 | Mystic Water | 597 |
| Chople Berry | 797 | Metronome | 718 | Expert Belt | 643 | Leek | 592 |
| Babiri Berry | 794 | Haban Berry | 711 | Dragon Fang | 640 | Cud Chew | 412 |
| Colbur Berry | 792 | King's Rock | 708 | Never-Melt Ice | 638 | Symbiosis | 366 |
| Rindo Berry | 785 | Spell Tag | 674 | Sharp Beak | 635 | Cheek Pouch | 345 |
| Tanga Berry | 778 | Silver Powder | 672 | Charcoal | 632 | Assault Vest | 267 |

- **3.2a (real games, new development option that keeps the items and abilities already handled), seeds 611-619:** 225 games, **5,120 attacks compared exactly, 0 mismatches, 0 errors**. The others were 'not computed', mostly Protect and other move and ability rows (U7, U8).

**Generator.** 4% of situations are now set up as an item case that would otherwise be rare (a berry hit by a super-effective move of its type, sometimes with Unnerve, Cheek Pouch, Cud Chew or Symbiosis around it; a Normal Gem with a Normal move; Iron Ball on a Flying Pokémon hit by a Ground move; Light Ball on Pikachu). Without this, the four abilities would be active far fewer than 3.14b's 2,000 times in the formal run.

**Tests.**
- `calc_scenarios.test.js` 2 of 3 (the category test needs the U7 / U8 categories). `calc_items.test.js` (new) 5 of 5. `calc_planted.test.js` 3 of 3. `calc_core.test.js` 4 of 4. `calc_gen.test.js` 11 of 11. `calc_state` 20 of 20, `calc_binding` 6 of 6, `calc_reference` 10 of 10.
- `calc_differential.test.js` 5 of 8, as before: the small full-draw run compares nothing until abilities and moves are ported; 3.14d is U11's and 3.4c U9's.
- `calc_coverage.test.js` 3 of 6, as before: status and coverage wait for U7 / U8 (the only item left is Quick Claw, for U9); the review file comes at close-out.
- Rust: `scenarios.rs` damage test passes on all damage scenarios (the speed test waits for U9).
- The tests of later units (purity, facts, bot, narrowing, games' type chart, buckets, probability checks, the phase-3 command) fail as before, only because their code is not built yet.
- **The whole fast suite** (run with at most 3 processes, the parallel-mode limit): Python 204 passed, 11 failed (all later Phase 3 units' tests: buckets, probability checks, the phase-3 command); Node 204 of 230, the 26 failing all listed above as waiting for later units; Phase 0's check script passes; `cargo test --release --locked` passes except the speed scenarios (U9). Every earlier phase's test passes.

**Development mismatches still open: 0.**

**Information for later units and the merge.**
- **For U7 (abilities):** the rows Berserk, Ripen and Unburden gained events (Berserk: TryEatItem; Ripen: EatItem and TryEatItem; Unburden: AfterUseItem). Their registry entries must list them, or the generator check fails. Ripen's doubled berry effect depends on this unit's berry eating (`items::berry_eaten`). Unnerve, Cheek Pouch, Cud Chew and Symbiosis are already ported here: do not port them twice.
- **For U8 (moves and the dealt values, 3.2c):** Focus Sash is ready as `items::damage_step`, with Focus Band's cause. Cheek Pouch's heal and Symbiosis's handover after a berry change the HP or item the dealt values see. A multi-hit move eats a berry on its first hit only.
- **For U9 (speed):** `items::spe_modifier` (Choice Scarf 1.5x, Iron Ball 0.5x) and Quick Claw.
- **Plant numbers:** this unit used 601-610 so the parallel units never share a number.
- **Speed of the development runs:** about 60 situations per second per process alone, falling to about 13 while the parallel units' runs shared the machine (load average 18 on 8 cores).

### U7: the ability handlers (2026-12-15, built in parallel with U6 and U8 in its own worktree, on mains power, battery 95%, no thermal warning; logged only: this unit takes no timing measurement)

**What was built (plain English).** The calculator now knows what Pokémon abilities do to an attack. Each ability is translated from the pinned Showdown code (`data/abilities.ts`, plus the Champions changes in `data/mods/champions/abilities.ts`) into `calc/core/src/handlers/abilities.rs`, and named in the calculator's list of ported handlers with the Showdown function it came from. 104 of the 121 ability rows of the handler table are ported:
- **Move power:** Technician, the "-ate" abilities (Pixilate, Aerilate, Refrigerate, Dragonize), Iron Fist, Reckless, Sheer Force, Tough Claws, Strong Jaw, Mega Launcher, Sharpness, Toxic Boost, Punk Rock, Rivalry, Analytic, Sand Force, Supreme Overlord, Steely Spirit, Fairy Aura, Dry Skin.
- **Attack and defence:** Blaze, Overgrow, Torrent, Swarm, Dragon's Maw, Fire Mane, Transistor, Stakeout, Flash Fire, Guts, Huge Power, Pure Power, Hustle, Plus, Minus, Solar Power, Slow Start, Water Bubble, Heatproof, Purifying Salt, Thick Fat, Fur Coat, Grass Pelt, Marvel Scale.
- **Final damage:** Sniper, Friend Guard, Aura Guard, Filter, Solid Rock, Fluffy, Multiscale, Ripen, Adaptability, Mega Sol (its own sun for its own moves, even in rain or with Cloud Nine), Cloud Nine.
- **Accuracy and critical hits:** Compound Eyes, Sand Veil, Snow Cloak, Tangled Feet, No Guard, Unaware, Keen Eye, Illuminate, Battle Armor, Shell Armor, Disguise, Merciless, Super Luck.
- **How the move is set up before it hits:** Mold Breaker (switches the target's breakable abilities off), Infiltrator (passes screens), Long Reach (no contact), Scrappy (Normal and Fighting moves hit Ghosts), Stalwart, Stance Change (Aegislash attacks with its Blade forme's stats), Protean and Libero (the attacker takes the move's type first), Parental Bond (a second hit at a quarter), Liquid Voice, Skill Link, Stench, Battle Bond.
- **Abilities that absorb or block a move:** Volt Absorb, Water Absorb, Earth Eater, Lightning Rod, Storm Drain, Sap Sipper, Motor Drive, Magic Bounce, Bulletproof, Soundproof, Good as Gold, Overcoat, Oblivious, Telepathy, Sturdy. Showdown's damage function on a copy (the reference) gives the move's values even when such an ability would stop the move, because whether a move is stopped is not a damage value (3.5a). The calculator does the same, keeping what the ability changes on the way (a heal, a stat raise, Flash Fire's "always hits").
- **Abilities read through Showdown's own code:** Levitate and Eelevate (not grounded), Klutz (its item does nothing), Heavy Metal and Light Metal (weight, used once the weight-based moves are ported by U8).
- **One rule for switched-off abilities** (`abilities::active`): every ability handler checks it, as Showdown's event loop does (Mold Breaker and its kind; Gastro Acid; Ability Shield protects).
- **Not ported here:** 11 rows that change only speed or move order (Chlorophyll, Swift Swim, Sand Rush, Slush Rush, Surge Surfer, Quick Feet, Unburden, Gale Wings, Prankster, Quick Draw, Stall) go to the speed unit (U9), as paralysis and Tailwind did in U5; they never block a damage answer. 6 rows were reviewed and marked as not changing damage, with their reasons (Berserk, Gluttony, Magic Guard, Poison Heal, Rock Head, Damp); the independent reviewer confirms them when the table is closed out (U8).
- **New inputs:** two values that exist only in Showdown's ability state and change damage are now read from the battle and carried to the calculator: Slow Start's turn counter and Ripen's "berry eaten" flag. The calculator also now carries every species' base stats, types and weight, the natures, and seven facts about each move (has a secondary effect, recoil, and so on), generated from the pinned data.

**What the development runs found.** No mismatch: every ability value the calculator gave equalled Showdown's, so no found case needed a fix. Two cases cannot be made exact and are marked 'not computed' with their cause [C12]:
1. Magic Bounce reflecting one of 10 moves whose reflection changes something the attacker's accuracy then reads (for example Topsy-Turvy flips its accuracy stage). It occurred 12 times in 210,600 situations (0.006%).
2. Blaze, Overgrow, Torrent and Swarm on an opponent's Pokémon whose shown health is exactly 33%: the shown percentage cannot tell whether its HP is at most a third. (The development runs know every Pokémon's exact HP, so they never meet this case; it can only happen in the bot's own view of the opponent.)

**Checks this unit covers, as of now (development counts, development seeds 700-706; not attempts).**
- **3.1a / 3.1d:** 151 new scenarios in the category `damage_abilities` (417 in all). Every one equals Showdown's own damage function exactly through the binding and in plain Rust, and every committed value equals a fresh run of the reference. Every ported ability row has a scenario except Heavy Metal and Light Metal, which only change the power of the weight-based moves (U8 adds their scenarios). The category test still waits for the item category (U6).
- **3.13b:** 21 new planted errors (301-321), every one caught by a named scenario.
- **3.14a (development draw of rows already handled, `--ported`):** 
  - Seed 700, 600 situations (first look): 590 compared exactly, 0 mismatches, 0 errors; 10 'not computed' (Illusion, C12).
  - Seed 701, 30,000 situations: 29,499 compared exactly, 0 mismatches, 0 incomplete, 0 errors; 501 'not computed' (500 Illusion, 1 Magic Bounce reflecting a move that changes the attacker, both C12).
  - **Seed 702, 150,000 situations** (3 processes, about 24 situations per second each, falling to 17 while the items and moves units' runs shared the machine; mains power, no thermal warning): **147,797 compared exactly, 0 mismatches, 0 incomplete, 0 errors**. 2,203 'not computed': 2,194 Illusion and 9 Magic Bounce (C12, causes listed above).
  - How many times each ported ability row was active in that run: the fewest were Plus 202, Minus 208, Solar Power 273, Guts 281, Slow Start 323, Marvel Scale 324, Grass Pelt 330, Fur Coat 344; the middle row about 595; the most No Guard 3,273. Heavy Metal and Light Metal: 0 (they only matter to the weight-based moves, U8). Three or more active rows at once: 41.6% of situations; Mega attackers 17,444 times, Mega targets 11,298.
  - Not reached by this draw: an ability switched off by Gastro Acid (Gastro Acid is a move row, U8); Ability Shield (an item, U6). The shared rule that handles both is checked by plant 303 and the Mold Breaker scenarios.
  - **Seed 706, confirmation run on the final build (hash ed1c1ee6...)**, 30,000 situations: **29,552 compared exactly, 0 mismatches, 0 incomplete, 0 errors**; 448 'not computed' (446 Illusion, 2 Magic Bounce, C12). The final build differs from seed 702's only by a tidier line of code and a comment.
- **3.2a (real games, items and abilities as dealt):** seeds 703-705, 300 games with every item and ability as dealt (not the plain option): **865 attacks compared exactly, 0 mismatches, 0 errors**. 15,013 were 'not computed', all because an item or move row is not ported yet in this unit's copy (Life Orb, Choice Scarf, Focus Sash, Protect and so on, U6 and U8), except 143 for Illusion (C12). No ability cause appeared.

**Tests.** 
- `calc_scenarios.test.js` 2 of 3: the category test now finds `damage_abilities` and still waits for `damage_items` (U6) and the other later categories.
- `calc_differential.test.js` 6 of 8: the small 3.14a / 3.0d run now passes (it failed before this unit, because ability rows blocked it). Still failing, as planned: 3.14d (U11) and 3.4c (U9).
- `calc_planted.test.js` 3 of 3 (66 plants). `calc_core.test.js` 4 of 4. `calc_gen.test.js` 11 of 11. `calc_coverage.test.js` 3 of 6 (status, coverage and review wait for U6 and U8, as before). `calc_games.test.js` 0 of 2 (3.2b and 3.5c belong to U8 and a later unit, as before).
- Whole Node suite: 198 of 225 pass; every failure also failed before this unit started, and one test that failed before now passes.
- Rust: `scenarios.rs` damage test passes on all 417 scenarios (the speed test waits for U9); `arith.rs` 8 of 8, `conditions.rs` 2 of 2, `input.rs` 5 of 5.
- Python: every earlier phase's test passes; the 11 failures are Phase 3 tests for later units (spread buckets, probability statements, the `verify phase-3` command). Phase 0's check script passes.

**Development mismatches still open: 0.**

**Information for later units.**
- **U6 (items):** Ripen doubles a resist berry's effect; the scenario waits for the berry rows. Klutz and Magic Room make items do nothing through the same `battle::ignoring_item`.
- **U8 (moves):** the order of TryHit handlers is now Quick Guard / Wide Guard / Psychic Terrain (priority 4), then Magic Bounce and Sap Sipper (1), then the other abilities (0); the Protect family (priority 3) must go between them. A move's own type change runs before the abilities' (the -ates, Liquid Voice). `abilities::modify_weight` is ready for the weight-based moves; `abilities::damage_event` (Disguise, Sturdy) for 3.2c's dealt values. Stance Change into King's Shield needs the King's Shield row. Pledge moves force the same-type bonus before Adaptability. Toxic used by a Poison type after Protean.
- **U9 (speed):** `abilities::slow_start_active` gives Slow Start's state for its speed half; Motor Drive's Speed raise happens before the damage.
- **Mirror Herb and Opportunist** copy stat raises only after the move, so they never change the values.

### U8: the move handlers (parallel unit; 2026-12-15, on mains power, battery 83% on AC, no thermal warning; logged only: this unit takes no timing measurement)

Built in parallel with U6 (items) and U7 (abilities) on branch `wip/phase-3-u8`, from the snapshot after U5. In parallel mode this unit ports the move rows only; closing out the handler table (coverage 100%, the review record, the 'not computed' list and share, the full pool at 0 mismatches) is the merge step's job.

**What was built (plain English).** The calculator now knows what moves themselves do to a damage value. Each rule is translated from the pinned Showdown code and listed with the Showdown function it came from (`calc/core/src/handlers/moves.rs`, 144 rows; U5 had already ported 16 move rows with their field effects).
- **Power that depends on the battle:** Acrobatics (no item), Assurance, Avalanche, Beat Up (each ally in turn), Crush Grip and Hard Press (the target's HP), Eruption, Water Spout and Dragon Energy (the user's HP), Flail and Reversal, Grass Knot, Low Kick, Heat Crash and Heavy Slam (weights), Hex and Infernal Parade, Last Respects, Payback, Stored Power and Power Trip, Rage Fist, Rising Voltage, Round, Spit Up, Stomping Tantrum and Temper Flare, Triple Axel (20 x the hit), Water Shuriken, Barb Barrage, Venoshock, Facade, Grav Apple, Knock Off, Lash Out, Solar Beam and Solar Blade, Expanding Force, Misty Explosion.
- **Fixed damage:** Seismic Toss and Night Shade (the user's level), Super Fang, Endeavor, Final Gambit, Counter, Mirror Coat, Metal Burst, Comeuppance, and the four one-hit-KO moves (the target's max HP; accuracy 30, Sheer Cold 20 from a non-Ice user, plus the level difference; a lower level never hits).
- **Multi-hit moves hit by hit:** each hit is asked for on its own (`hit`), so a value can change between hits (Triple Axel's power, Beat Up's ally).
- **Stat overrides:** Body Press (the user's Defense), Foul Play (the target's Attack), Psyshock (the target's Defense), Darkest Lariat and Sacred Sword (ignore the target's defense stages and evasion).
- **The move's own type, category and accuracy:** Weather Ball, Terrain Pulse, Aura Wheel, Raging Bull, Shell Side Arm (physical or special by Showdown's estimate), Struggle (typeless), Flying Press, Freeze-Dry, Thunder, Hurricane, Blizzard, Toxic from a Poison type.
- **What happens just before the hit:** Fling's power from the item, the Protect family (King's Shield lowers a contact attacker's Attack, Spiky Shield hurts it, Baneful Bunker poisons it; a protection does not stop the value being reported), Brick Break, Psychic Fangs and Raging Bull breaking screens, Pollen Puff into an ally, Uproar waking sleepers, Substitute (Final Gambit into one makes the user faint first).
- **Move states on the field:** Dig, Dive, Fly, Bounce, Minimize, Glaive Rush, Roost (loses Flying), Electrify, Throat Chop, Lock-On, Endure, Ingrain, Smack Down, Magnet Rise, Gastro Acid.
- **New: the values after Showdown's damage step** ("dealt"). Besides the 16 values and 16 critical-hit values, the calculator now gives what the target would actually lose: at least 1, Endure (and later Focus Sash, Sturdy) applied, and capped at the HP left. Check 3.2c compares these.
- **Fickle Beam** is 'not computed': its 30% double power is another random draw inside the damage function (decisions.md).
- **Left for the speed unit (U9):** Gyro Ball, Electro Ball, Grassy Glide, Tailwind, Trick Room.

**Causes found by the development runs, fixed and kept.**
1. **Beat Up asked for more hits than it has.** The first seed-801 run (30,000 situations) had 2 errors: the generator asked for Beat Up's 4th hit when only 3 Pokémon could join, which cannot happen in a real battle. The generator now draws Beat Up's hit from 1 to the number that can join. Not a calculator mismatch (the calculator already answered 'not computed' for it); the rerun had 0 errors.
2. **Shell Side Arm's category reached the screens.** Found while porting: Showdown's screens read the move's category after Shell Side Arm changes it, not the dex's. Reflect, Light Screen and Aurora Veil now read the changed category (scenario `shell_side_arm_physical_reflect`).
3. **Fling and Klutz.** Fling asks "is the item ignored?" with a special rule for Klutz; fixed before the confirmation run.

**Checks this unit covers, as of now (development counts, development seeds 800-804; not attempts).**
- **3.1a / 3.1d / 3.17b:** 533 scenarios (267 new): multi_hit 22, fixed_damage 25, stat_dependent 184, weather 16, terrain 12, screens 8. Every one equals Showdown's own damage function exactly through the binding and in plain Rust (`scenarios.rs`), now including the values after the damage step, and every committed value equals a fresh run of the reference.
   - Every ported move row is in at least one scenario (3.1b). The only move rows the coverage test still lists are the 5 speed rows (U9).
   - The category test waits for damage_items and damage_abilities (U6, U7).
- **3.5c:** every one of the 18 attacking types against every pool Pokémon and every legal Mega form of one: 150 defenders, **2,700 pairs, 0 mismatches**.
- **3.13b:** 72 plants (27 new, numbered 801-828), every one caught. The planted suite now also compares the values after the damage step.
- **3.14a (development draw of rows already handled, `--ported`, 3 processes):**
  - Seed 800, 20,000 situations: 19,315 compared exactly, **0 mismatches**, 0 incomplete, 0 errors.
  - Seed 801, 30,000 situations (after the Beat Up fix): 28,946 compared exactly, **0 mismatches**, 0 incomplete, 0 errors.
  - **Seed 804, confirmation run on the final build (hash 32adcf7f...), 20,000 situations, 2 processes:** 19,273 compared exactly, **0 mismatches**, 0 incomplete, 0 errors; 727 'not computed' (mostly Illusion, C12).
  - 'Not computed' causes in seed 801: Illusion 847 (C12), Lock-On 114, Beat Up from the bench 41, a protection's effect with a reacting ability or item 37, Substitute with recoil or drain 9, Round 2, Shell Side Arm tie 2, Beat Up into a Substitute 2.
  - 153 of the 160 ported move rows were active in computed situations. The 8 never drawn are status moves aimed at the user (Ally Switch, Clangorous Soul, Destiny Bond, Detect, Growth, Healing Wish, Revival Blessing, Shed Tail): the generator draws status moves only with a foe target. They are covered by scenarios.
- **3.2a / 3.2b / 3.2c / 3.5d (real games, plain development option: items removed, plain abilities), seed 803, 60 games, final build:**
  - 3.2a: **3,927 attacks compared exactly, 0 mismatches, 0 errors, none 'not computed'** (U5's runs had 4,314 'not computed', mostly Protect and other move rows; now all computed).
  - 3.2b: in 1,104 of them the game's own exact-HP log shows the target losing HP to the move's hit; **all 1,104 losses are one of the calculator's values**. The other 1,883 were misses, protections, or Pokémon the move was not aimed at (each move action is compared against every other active Pokémon).
  - 3.2c: the values after the damage step equal the reference's for all **3,927**, 0 mismatches.
  - 3.5d: the accuracy Showdown used in the game equals the calculator's in **1,234 of 1,234** move-target pairs.

**Tests.**
- `calc_scenarios.test.js` 4 of 5 (one test added: every scenario with the values after the damage step). The category test needs U6 and U7.
- `calc_planted.test.js` 3 of 3. `calc_moves.test.js` (new) 3 of 3: the hand-kept lists in `moves.rs` against Showdown's data.
- `calc_games.test.js`: 3.5c passes. The small real-game test still fails: with items and abilities in every real team, nothing is computed until U6 and U7 are in, and ranges, speed and KO flags belong to U9 and U10.
- `calc_differential.test.js`: as after U5 (the small full-draw run waits for U6 and U7; 3.14d is U11's, 3.4c U9's).
- `calc_coverage.test.js`: the table parts pass; status, coverage and review wait for the item, ability and speed rows.
- Rust: `scenarios.rs` damage test passes on all 533 scenarios (the speed test waits for U9); `arith.rs`, `input.rs`, `conditions.rs` pass.

**Development mismatches still open: 0.**

**Information for the merge step and later units.**
- **Weight:** Heavy Metal and Light Metal (U7) change `getWeight`; whoever ports them adds them to `moves::weight`.
- **Damage event:** Focus Sash, Focus Band, Sturdy and Disguise (U6, U7) belong in `moves::damage_event` with Endure, in Showdown's order.
- **ModifyType order:** the -ate abilities (priority -1) run before Electrify (priority -2).
- **3.2b counts:** `attacks.actualAmong` counts computed attacks the game does not contradict; the strict counts are in `attacks.actual` (decisions.md).
- **3.13c (U13):** more harmless random draws now reach Showdown's copy: a hit into a Substitute (Substitute rolls its own damage), Protect's success chance after a previous use, Shell Side Arm ties and Fickle Beam (both 'not computed').
- **3.14b (formal run):** the 8 self-targeted status move rows above are never drawn by the generator; the formal run needs them drawn, or the check has to say how such rows count.

### U6-U8 built side by side: merge, full check and close-out (2026-12-15, on mains power, battery 79% on AC, no thermal warning recorded)

**What was built side by side.** Per the user's decision (f) of 2026-12-15, U6 (items), U7 (abilities) and U8 (moves) were each built in its own git worktree, from the branch `wip/phase-3-base`, on the branches `wip/phase-3-u6`, `-u7` and `-u8`. This step joined them on a new branch `wip/phase-3-merge`, one unit at a time (`git merge --no-ff`): U6, then U7, then U8.

**What clashed and how it was settled.** No unit's rows were dropped.
- U6 went in with no clash.
- U7 clashed with U6 in the handler dispatch, the planted errors, the scenario writer, the handler status rows, this report and decisions.md. Every one was settled by keeping both: both units' handlers, plants 601-610 and 301-321, both scenario groups, and the union of the status rows (no row had two different statuses). One real join: U6 added the berry-eating events and U7's Ripen reads them. Ripen now doubles a resist berry eaten in the hit (5 new scenarios). The generated data and every scenario's packed input were rebuilt for the joined layout; no expected value changed.
- U8 clashed with both in the order the move is prepared, in the dealt values and in the weight-based moves. They were settled into Showdown's own order:
  - The move's preparation runs: the move's own type and move changes, then the field's; spread; PrepareHit; TryHit, where the protections stop the abilities' TryHit; accuracy; then the move's own TryHit and Substitute.
  - The damage a hit really deals runs Showdown's Damage step in its order: Disguise, Endure, Sturdy, Focus Sash. Cheek Pouch's heal and Symbiosis come after a berry eaten in the hit.
  - Heavy Metal and Light Metal feed the weight that Grass Knot, Low Kick, Heavy Slam and Heat Crash read.
  - Unburden counts as speed-only.
  - The status rows were again a union (24 rows, no clash).

**Full check on the joined result.** It used new development seeds 900-919, registered in runs/phase-3/seeds-dev.jsonl.
- The first full-draw differential (seed 900, 200,000 situations) found 10 mismatches, each from a join between units:
  - 5: a hit into a Substitute with a resist berry or Disguise behind it. Substitute's own hit can break it, and its HP is not in the input, so this is now 'not computed'.
  - 4: King's Shield's Attack drop did not mark "stats lowered this turn", which doubles Lash Out.
  - 1: Parental Bond was acting on Beat Up.
  - All three were fixed from Showdown's source, with named scenarios `found_900_*`. The rerun gave 187,721 compared and 0 mismatches.
- The real games (seeds 903-910, 320 games, full pool) found 3 accuracy mismatches. In each, a spread Fire move (Heat Wave, Eruption) hit two Pokémon, and the *other* one had Flash Fire. Showdown runs every target's TryHit before any accuracy roll, and Flash Fire's TryHit makes the shared move always hit. Both our reference and our calculator ran TryHit for one target only.
  - The reference now runs it for each target, still Showdown's own code on a copy [B7 amended].
  - The calculator ports what another target's TryHit can change: Flash Fire's accuracy, and a King's Shield, Spiky Shield or Baneful Bunker hit by a contact spread move. Magic Bounce on another target, and two shields both acting, are 'not computed'.
  - All 827 earlier scenarios still equal the changed reference; there are 8 new scenarios `found_904_*`.
- Final results on the fixed build:
  - Scenarios (3.1a), every category, 835 scenarios: all equal to a fresh reference run (`calc_scenarios check`), dealt values included. Per category: ally_support 14, boosts 78, burn 9, critical_hits 17, damage_abilities 151, damage_items 128, fixed_damage 31, multi_hit 24, screens 29, spread_reduction 21, stab 39, stat_dependent 199, terrain 33, type_immunities 23, weather 39.
  - Differential (3.14), full draw, seed 911, 200,000 situations, every handler kind active: 187,803 compared, **0 mismatches**, 0 errors, 0 uncounted, 12,197 'not computed'; 68% of situations had three or more handlers acting.
  - Differential, ported handlers only, seed 901, 100,000 situations: 97,673 compared, **0 mismatches**, 0 errors.
  - Differential, plain attacks, seed 902, 50,000 situations: 48,284 compared, **0 mismatches**, 0 errors.
  - Real games (3.2-3.5), seeds 903-910 rerun plus 912-919, 640 games, full pool:
    - attacks: 33,264 compared, **0 mismatches**; every one agrees with what the game showed;
    - dealt values: 33,264 compared, 0 mismatches;
    - accuracy (3.5d): 11,030 compared, **0 mismatches**.
  - Planted errors (3.13b): 108 plants in the build (5 new for the joins, 901-905), **108 caught**.
  - The whole fast suite: the same 23 Node and 11 Python failures as each unit's baseline, all belonging to later units (U9 speed, U10-U13 and the close-out checks below), plus the U9 speed-scenario test in cargo; nothing else fails. The 2 new merge tests pass.

**Close-out of the handler table (U8).**
- Coverage (3.1b): 915 of 932 required entries are covered or have a status. The 17 left are all speed and turn-order rows that the plan gives to U9 (Quick Claw, Gyro Ball, Electro Ball, Tailwind, Trick Room, Grassy Glide, Swift Swim, Sand Rush, Slush Rush, Chlorophyll, Surge Surfer, Quick Feet, Unburden, Prankster, Gale Wings, Quick Draw, Stall). Paralysis is also a speed row without a status. Every row U6-U8 own is covered: **100%**. Every field a ported row reads is in the input (3.15c: 0 missing).
- The handler table has 377 rows: 335 ported, 16 not affecting, 8 not computed, and 18 left for U9.
- Review record (3.1c): **an independent reviewer is still needed**. This step could not start a separate reviewer, and writing its own review would not be independent. The 16 'not affecting' rows and 8 'not computed' rows wait for that review.
- The 'not computed' list, with causes:
  - Real games (seeds 912-919, 16,713 attacks): 225 'not computed' = 1.35%. Of these, 217 are Illusion-only (1.30%), which is outside the 1% cap by the user's decision; the real-game run now counts them apart. The other 8 (**0.048%**, well under 1%) are a protection's effect on an attacker with an item or ability that reacts to it.
  - In seeds 903-910: 405 of 17,181 = 2.36%, of which 402 are Illusion (2.34%). The other 3 (0.017%) are 2 Magic Bounce and 1 protection reactor.
  - The full-draw differential is a stress mix, not the game's mix. Its 12,197 (6.1%) are, by cause:
    - Focus Band, a random draw in the hit: 7,155;
    - Illusion: 1,499;
    - Lock-On, whose locked target is not in the input: 791;
    - Fickle Beam, a random draw: 700;
    - Gyro Ball and Electro Ball, U9's speed rows: 688 and 684;
    - Beat Up from the bench: 308;
    - protection reactors: 269;
    - fewer than 40 each: Substitute recoil/drain, Round, Magic Bounce, Substitute break, Substitute with Air Balloon, Shell Side Arm tie, Symbiosis, Beat Up into a Substitute and handler order.
- The full pool on development seeds: 0 mismatches (above).
- Plants caught: 108 of 108 (the plan asks for at least 20).

Timing: none of these runs is a timing measurement. Power was logged before each: mains power, battery 79%, no thermal warning.
Raw outputs are in runs/phase-3/merge/ (git-ignored).

**Back into the main checkout.** Every file the merge branch changed relative to `wip/phase-3-base` (868 files: 572 added, 296 changed, none deleted) was copied into the main checkout, which stays on `main` with nothing committed.
- Before overwriting, each main copy was checked against `wip/phase-3-base`. Only docs/decisions.md differed: main had the user's decision (f) on parallel work, added after the worktrees were cut. It was merged by hand: the merge branch's file, with main's newer row (f).
- The worktrees' development seeds were added to runs/phase-3/seeds-dev.jsonl: 53 new entries, no duplicates. Seeds 900 and 903-910 appear twice on purpose, as reruns after a fix.
- The calculator was rebuilt in the main checkout. Its build hash, b2bbbb39266ec4e1..., equals the merged worktree's.
- The whole fast suite in the main checkout gives the same results as in the merged worktree, with one more failure that comes only from main's uncommitted state. `test_cargo_lock_is_committed` checks that calc/Cargo.lock is committed to git; in main, all of Phase 3 is uncommitted by instruction.
- The four worktrees (p3-base, p3-u6, p3-u7, p3-u8) were removed with `git worktree remove`. Their run outputs were copied first to runs/phase-3/worktrees/.
- The branches `wip/phase-3-base`, `-u6`, `-u7`, `-u8` and `-merge` are kept.

### U9: speed and move order (parallel unit; 2026-12-16, built in its own worktree beside U11 and U13; timing not measured by this unit, power state logged with each run in runs/phase-3/dev-u9/)

Built on branch `wip/phase-3-u9` from the snapshot after the U6-U8 merge. In parallel mode this unit ports speed and order only; joining U11's speed interface to this port is the merge step's job.

**What was built (plain English).** The calculator now answers "how fast is each Pokémon on the field, and who moves first?" exactly as Showdown does. Every rule is translated from the pinned Showdown code (`calc/core/src/speed.rs`, with the Showdown function named in each registry entry).
- **Effective Speed:** the stored Speed, the Speed stage (+6 to -6), then every Speed modifier Showdown applies: Choice Scarf, Iron Ball, Tailwind, the weather abilities (Chlorophyll, Swift Swim, Sand Rush, Slush Rush; Cloud Nine on the field turns them off), Surge Surfer, Quick Feet, Slow Start, Unburden, and paralysis last (it halves the result of all the others, unless Quick Feet). Klutz, Magic Room and Gastro Acid switch items and abilities off as in Showdown. A cap of 10,000 is ported too, although no Reg M-D Pokémon reaches it (the highest a scenario builds is 8,864).
- **Mega Evolution:** the Mega form's own Speed is used as soon as it has evolved (Showdown re-sorts the turn after Mega Evolution).
- **Trick Room:** the "action speed" Showdown sorts moves by is the Speed with its sign flipped (the Champions format's own rule).
- **Priority:** each move's priority (Protect +4, Fake Out +3, Extreme Speed +2, Trick Room -7...), plus Prankster (+1 for status moves), Gale Wings (+1 for Flying moves at full HP) and Grassy Glide (+1 in Grassy Terrain if grounded). Stall puts a Pokémon last within its priority (-0.1). Quick Claw and Quick Draw are random draws in Showdown, so the answer says "random" for them instead of guessing.
- **Order:** within one priority, faster first; an exact tie is a coin flip in Showdown, so it is listed in slot order and left out of the order check.
- **Gyro Ball and Electro Ball** now compute their power from the same Speed port (8 new damage scenarios).
- **What is 'not computed' [C12], per Pokémon:** a Pokémon whose stats are hidden (the opponent's spread: U11 computes those over spread guesses), the opponent's Pokémon while their side may hold a disguised Pokémon (Illusion), and one of your own weather-speed Pokémon when a possibly disguised opponent shows Cloud Nine.

**Checks this unit covers (development counts, development seeds 1000-1002; not attempts).**
- **3.4d (named scenarios):** 61 speed scenarios in calc/scenarios/speed/, covering the 7 named topics (Tailwind 4, Trick Room 4, paralysis 5, speed items 7, weather-speed abilities 12, priority moves 10, Mega Evolution 4) plus other speed abilities 7, Speed stages 6 and exact ties 2. Every expected value comes from Showdown on a copy of the battle; the calculator equals every one through the binding and in plain Rust, and every committed value equals a fresh reference run. Every speed row of the handler table is in at least one scenario (3.1b coverage now has nothing missing).
- **3.4c (generated speed situations, weighted towards the speed rows):**
  - Seed 1000, 50,000 situations (first build): **50,000 compared, 0 mismatches**, 0 errors; 194,296 Pokémon compared (Speed, action speed, every move's priority, the order); 563 Pokémon 'not computed', all Illusion (C12). Every speed row was active in computed situations (each between 5,440 and 28,789 times).
  - Seed 1003, 30,000 situations, confirmation on the final build (hash a6269c53...): **30,000 compared, 0 mismatches**, 0 errors; 116,560 Pokémon compared; 320 'not computed', all Illusion.
- **3.4a / 3.4b (real games, full teams), 150 games per seed:**
  - Seed 1001: Speed facts **22,243 compared, 0 mismatches** over 1,082 turns (243 'not computed', Illusion). Order: **3,123 same-priority pairs, 0 mismatches**; 953 pairs of different priority, 0 mismatches; the calculator's priority and action speed equal the action's own in Showdown's queue 3,169 of 3,169; fractional priority 3,618 of 3,618. Left out: 27 exact ties, 3 actions moved out of order (After You and the like), 8 moves not in the move slots (Struggle).
  - Seed 1002: Speed **22,986 compared, 0 mismatches** over 1,105 turns; order **3,290 pairs, 0 mismatches**; different priority 895, 0 mismatches; live 3,249 of 3,249; fractional 3,713 of 3,713; 31 ties left out.
  - Seed 1004, confirmation on the final build: Speed **21,239 compared, 0 mismatches** over 999 turns; order **3,096 pairs, 0 mismatches**; different priority 886, 0 mismatches; live 3,007 of 3,007; fractional 3,438 of 3,438; 27 ties left out.
  - The damage parts of the same games stay exact: 3.2a 7,954 / 8,239 / 7,613 attacks, 0 mismatches; 3.2b, 3.2c and 3.5d 0 mismatches.
  - No Quick Claw or Quick Draw came up in these teams, so no pair was left out as random; the scenarios and the generator cover them.
- **3.14a (full damage draw, seed 1005, 20,000 situations, final build):** 18,960 compared exactly, **0 mismatches**, 0 errors, 1,040 'not computed' (Focus Band 698, Illusion 154, Lock-On 69, Fickle Beam 58 and others listed by earlier units). Gyro Ball was computed 91 times and Electro Ball 56 times (until now they were blocked as 'speed not ported').
- Runs used at most 3 processes; each logged `pmset -g batt` and the thermal state in runs/phase-3/dev-u9/*.env.txt and wrote progress lines to runs/phase-3/progress.jsonl.

**Tests.**
- `calc_speed.test.js` 2 of 2 (one test added: hidden stats and a possible Illusion are marked 'not computed' with their cause, and the viewer's own slots still equal Showdown's).
- `calc_differential.test.js` 7 of 8: 3.4c speed mode now passes (200 situations, seed 14, 0 mismatches). Still failing: 3.14d (U11).
- `calc_games.test.js`: 3.5c passes. The small real-game test now gets past attacks and stops at the ranges (U10); its speed and order parts pass on their own in the development runs below. `speed` and `order` are filled; '3.4a speed' and '3.4b order' are no longer in the not-built list.
- `calc_coverage.test.js` 5 of 6: coverage (every required item, ability and move covered, none missing), statuses (every row has one; unassigned 0) and 3.15c (every field a ported handler reads is in the input) now pass. Still failing: 3.1c, the independent review record (not this unit's).
- `calc_items.test.js`: the U6 test that expected Quick Claw to be the one open item row now expects no open row and Quick Claw 'ported' (decisions.md).
- `calc_scenarios.test.js`, `calc_planted.test.js` and every other earlier unit's test: as before, all passing.
- Rust: `scenarios.rs` 2 of 2 (the speed scenarios now pass in plain Rust too); `arith.rs`, `input.rs`, `conditions.rs` pass.
- **The whole fast suite:** Python 204 passed, 11 failed (buckets, probability checks and the phase-3 command: U11, U14); Node 220 of 239, the 19 failing all belonging to later units (U10-U14) or the independent review (3.1c); Phase 0's check script passes; `cargo test --release --locked` passes. 220 s in all (target 300 s). Every earlier phase's test passes.

**Development mismatches still open: 0.**

**Information for the merge step and later units.**
- **U11 (probability):** `speed::stat_with(input, side, mon, stored_speed, active)` gives the effective Speed for a guessed stored Speed; a slot with hidden stats is 'not computed' until then.
- **Planted errors (3.13b):** none were added for the speed port, because the planted harness only runs damage scenarios and a damage run. Adding speed plants needs the harness to run the speed scenarios too (a shared file); suggested for the merge.
- **A possible gap in the damage facts (not changed here, flagged):** the state reader shows a disguised Pokémon as its disguise. If the disguise shows Cloud Nine, a damage fact between two of the viewer's own Pokémon in weather is still computed, although the real field may have weather. The speed facts mark this case 'not computed'; the damage facts may need the same rule.
- **3.4c formal run:** about 90-110 speed situations per second per process, so 1,000,000 situations take about 3 hours on one process.

### U11: buckets, guaranteed ranges, probabilities and narrowing, with the independent recompute (parallel unit; 2026-12-16, on battery power 45% falling, then mains power 43% charging; no thermal warning recorded; logged only: this unit takes no timing measurement)

Built in parallel with U9 (speed) and U13 (verify command) on branch `wip/phase-3-u11`. In parallel mode this copy has no speed port, so everything that reads Speed or turn order goes through one small interface (below), fed here from the reference.

**What was built (plain English).** The opponent's exact spread is hidden, so every fact about one of their Pokémon now comes in three parts:
- **The guaranteed range** (3.3): the lowest and highest value over every legal spread and nature. The calculator records which of the hidden Pokémon's stats a computation actually read (`calc/core/src/track.rs`). When only the damage formula's attack or defence number is read, it tries the corners (lowest and highest legal values); when one stat is read anywhere else, every legal value of it; if a move needs the hidden Pokémon's exact HP, every legal maximum HP with every HP its shown percentage allows. More than that (Stance Change reads the whole spread) is 'not computed'. A test checks the range is exactly the lowest and highest of Showdown's own values over every legal value.
- **The buckets** (C11): each of the 151 usage rows (100 pool species and 51 Mega forms) is grouped into 16 buckets of similar spreads (`vespasian/calc/buckets.py`, `data/bucket-table.json.gz`, 633,124 listed spreads in all). Each bucket has a weight (its share of usage) and a representative (its most-used spread). The calculator gives each representative's exact values; a probability is the weight of the buckets where a statement holds (certain KO, possible KO, faster, slower) divided by the weight of the buckets still possible.
- **Narrowing** (3.11): what a player sees during a game rules buckets out.
  - A hit: every member spread of a bucket is tried at every HP its shown percentage allows, through Showdown's damage step. A bucket is ruled out only when every member is contradicted.
  - Turn order: only two moves of equal priority, one per side, with nothing in the turn that changes order (After You, Quash, Instruct, Round, the Pledges, Dancer, Quick Claw / Custap Berry / Quick Draw). An exact Speed tie rules nothing out.
  - If nothing would be left, the set goes back to the usage prior (counted).
- **The independent recompute** (3.16b): `vespasian/calc/probcheck.py` recomputes every probability in Python from the reference's own values, dumped by the harness.

**The speed interface (to be joined to U9's port at the merge).** `engine/src/calc/speedsource.js` (`speeds`, `orderKeys`). Used by: `odds.speedOdds`, `Narrowing.observeOrder`, and `engine/src/harness/calc_narrow.js` (the order observations and the 3.16a Speed comparison). In this copy the tests feed it from the reference (`ReferenceSpeedSource` in `engine/src/reference/spread.js`, Showdown's own Speed on a copy with the guessed spread); the calculator-backed source answers 'not computed' for turn-order keys until the merge.

**Causes found by the development runs, fixed and kept.**
1. **Turn order across a whole turn.** An order observation was first committed when the second Pokémon moved, so a Quash or After You later in the same turn was missed. Order observations are now committed at the end of the turn (its residual step), after the whole turn's log is known. Found by the scenarios `after_you_excluded` and `quash_excluded`.
2. **Cosmetic formes.** The dev real-game run (seed 1103) had 72 of 3,004 range samples (2.4%) 'not computed' for Vivillon-Marine: the pinned data gives cosmetic formes no data of their own. The calculator's build now lists every cosmetic forme with its base species; 0 after the fix (decisions.md).
3. **The guaranteed range when the exact HP matters.** Moves such as Eruption need the hidden attacker's exact HP; the range now tries every legal maximum HP with every HP the shown percentage allows (was 'not computed').
4. **Another random draw inside the reference.** On seed 1101 one Dual Wingbeat into a Clefable stopped the reference: a Speed tie between two Damage-event handlers makes Showdown shuffle them, a random draw. The reference side now answers each such draw with every value it can take; here all gave the same values, so the answer is exact (decisions.md).
5. **A battle whose stored Speed is out of date.** About 0.6% of constructed differential situations; never in a real game. A guess there would read a Speed Showdown never computed, so the reference refuses it and 3.14d counts those apart (`staleSpeed`).

**Checks this unit covers, as of now (development counts, dev seeds 1101-1103; not attempts).**
- **3.10a / 3.11a-c, 3.11f, 3.16a, 3.16c (seed 1101, 20 real games, both players narrowing, final build):**
  - 1,106 observations (582 hits, 524 turn orders).
  - 3.11a: the true spread's bucket was never ruled out (1,005 checked; 101 were the 10% unusual spreads with no bucket). 3.11b: the range contained Showdown's values for all 53 unusual-spread hits.
  - 3.11c: 0 resets were needed; none empty, none with a weight that is not a number. 3.11f: the range never changed with narrowing (580 samples).
  - 3.16c: the calculator's narrowing equals the reference's for all **582 hits, 0 mismatches** (36,955 reference computations, each distinct case once).
  - 3.16a: **11,672 bucket values** and **7,808 Speed values** equal Showdown's, 0 mismatches.
  - 3.10b / 3.16b: **2,316 probabilities** equal the ones recomputed from the reference's values, 0 mismatches; `probcheck.py` on the dump agrees: 2,316 records, 0 mismatches.
  - 3.11g (information): about 15 of 16 buckets remain on average at turn 2, about 13.6 at turn 13.
- **3.11d:** **42 named scenarios** over all 17 topics (`calc/scenarios/narrowing/`, written by `engine/tools/calc_narrow_scenarios.js` from Showdown's own values); every one passes.
- **3.11e:** 5 of 5 view pairs identical (fast test); a planted leak of the opponent's true spreads makes all 5 differ.
- **3.3 (seed 1103, 40 real games):** the range from each player's own view contained Showdown's values with the true spread in **2,913 of 2,913** samples (median width 38 HP); 91 'not computed', all Illusion (C12).
- **3.14d (seed 1102, 2,000 differential situations, the first 400 with every guess):** **6,106 bucket guesses** equal Showdown run with that spread, **0 mismatches**; 864 'not computed' (situations the calculator marks 'not computed'), 32 with an out-of-date stored Speed, 35 with no hidden Pokémon. The 1,863 ordinary comparisons: 0 mismatches.

**Tests.** `tests/phase3/test_buckets.py`, `tests/phase3/test_probcheck.py`, `engine/test/calc_narrowing.test.js` pass. Added: `engine/test/calc_buckets.test.js` (the calculator's spread stats equal Showdown's for all 633,124 listed spreads; usage rows equal the team source's for every species; equal stats give equal reference values; a source scan that every read of stored stats or a spread is tracked; the range is tight against every legal value; the cosmetic formes; the 3.11e planted leak; probcheck on a small run; the exploration of other draws). In `engine/test/calc_games.test.js` the 3.3 part passes; that test as a whole still waits for U9 (speed, order) and U10 (KO flags, what-if), as before.

**Not finished here (by design).** The full `calc_games` test (U9, U10), speed-mode differential (U9), and pointing the speed interface at U9's port (merge step).


### U13: the `verify phase-3` command (parallel unit; 2026-12-16, built in its own worktree next to U9 and U11, on battery power, 52% discharging, thermal state "fair" at the start; logged only: no timing measurement is taken here)

**What was built.**
- `python -m vespasian.verify phase-3` (vespasian/verify/phase3.py) with `--list`, `--dev`, `--only` (an unknown id, or 3.8, exits 2), `--out`, `--seed`, `--write-manifest` and `--exit-check`; and `python -m vespasian.verify phase-3-bot` for 3.8.
- One Node job runner, engine/src/harness/calc_verify.js. It calls the existing harnesses unchanged and adds, to every result, the frozen format and Showdown commit it ran with and the calculator it used (binding, mode, build hash, file).
- **A formal call** (`verify phase-3` with no `--dev`):
  - refuses a stale build: the addon's built-in build hash must equal the source tree's (and the planted addon's, when 3.13b runs);
  - draws one fresh run seed and derives a seed for every job by name; a seed already in the development register or among the fast tests' fixed seeds is refused (3.0b);
  - runs every check at its formal count on 8 processes (the frozen worker count);
  - writes a progress line every 60 s for every job and for the call itself, and logs power and heat every 30 s for every check;
  - writes runs/phase-3/verify.json after every check, with the build hash and run seed on every row;
  - records every result in runs/phase-3/attempts.json; a failed check counts as an attempt until the independent reviewer classes it, and a check with 3 counted attempts refuses to run again (stop and ask);
  - appends a progress review to this report every 4 hours.
- `--write-manifest` writes calc/manifest.json only from one full formal call in which every check but 3.8 and exit passed on the current build, and only when the installed Showdown matches the port list. `phase-3-bot` refuses on the same terms.
- The checks that later units build fail loudly as "not built yet", each from its own function that the unit fills in: U9 3.4a-d; U10 3.0e, 3.5a/b/e, 3.6a-c, 3.9a/b, 3.12a-c, 3.17a/c; U11 3.3, 3.10a/b, 3.11a-g, 3.14d, 3.16a-c; U12 3.7, 3.18.
- Tests: tests/phase3/test_verify_cli.py, test_thresholds.py and test_manifest.py pass; new tests tests/phase3/test_verify_phase3.py (12) and engine/test/calc_verify.test.js (3) pass.

**Development proof** (`verify phase-3 --dev --only <every built check>`, seed 1304, 3 processes; the first run, seed 1301, found the two problems fixed below). 34 of 40 built checks pass; **0 mismatches anywhere**.

| Check | Development result |
|---|---|
| 3.1a, 3.1d | 835 scenarios, all exact through the binding; a fresh reference run equals every committed value |
| 3.2a, 3.2b, 3.2c | 81 games, 4,559 attacks compared, 0 mismatches; 1,306 of 1,306 damage values seen in the game's log are among the values; the values after Showdown's damage step equal the reference's on all 4,559 |
| 3.2d | every one of the 100 pool entries was attacker and target (after the Floette-Eternal fix below) |
| 3.5c, 3.5d | 2,700 type pairs (150 defenders, Megas included), 0 mismatches; 1,444 accuracy values, 0 mismatches |
| 3.12d | 'not computed' share toward the cap 0.17% of 4,661 attacks (mark: at most 1%) |
| 3.13a, 3.13b, 3.13d | the harness fails against the stubs; 108 of 108 planted errors caught |
| 3.14a, 3.14c, 3.14e | 3,000 situations, 0 mismatches; 68% with three or more modifiers; every varied value counted (marks scaled to the count) |
| 3.15a, 3.15b, 3.15c, 3.15d | 1,500 decision points and all 835 scenario states, 0 field mismatches; 29,240 rebuilt-battle values, 0 mismatches; no field missing; 40 of 40 pairs identical, and the planted peek caught (5 of 10 pairs differ) |
| 3.17d, 3.17e, 3.19a-d, 3.20a-d | pass |
| 3.0a-d, 3.21 | pass (3.0c checked the three 3.15 jobs that ran over 300 s: no gap) |
| **3.1b** | fails: the 18 speed and turn-order rows have no status yet (U9's rows, as the merge close-out said) |
| **3.1c** | fails: the independent review record calc/data/handler-review.json does not exist yet |
| **3.13c** | fails: 35 of 300 checks had other random draws in Showdown's copy, all with Reflect and Light Screen up together (see "Open before the formal run") |
| **3.14b** | fails: 10 ported rows are never active in the generator: Heavy Metal, Light Metal, Ally Switch, Clangorous Soul, Destiny Bond, Detect, Growth, Healing Wish, Revival Blessing, Shed Tail (U8 reported the self-targeted ones) |
| **3.17b** | fails: the Rust damage-scenario test passes; the speed-scenario test waits for U9's speed scenarios |
| **reg** | fails only on later units' tests: Python 8 (U11's buckets and probcheck modules), Node 23 (U9-U12 and U14 tests written before the code), cargo 1 (U9's speed scenarios). Earlier phases' tests all pass. Fast suite 204 s (target 300 s). |

**Found and fixed in development.**
- **3.15a at the scenario states (7 false mismatches).** Seven scenario teams hold two Raichus. The checker decided "seen" by the sheet name in the log, so it thought both had been shown. The state reader was right. The checker now decides from the battle's own fields when two sheet entries share a name, as it already did for Illusion (engine/src/harness/calc_state.js). Real teams never hold two of one species.
- **3.2d: Floette-Eternal never appeared.** Its only legal source is an event at level 72. Showdown's random generator writes it at level 51 (45 for its Mega set), so every team holding it was refused and redrawn. The validator writes every set at level 50 anyway, so the provisional teams now give such a set level 50 before validation (engine/src/calc/teams3.js). Nothing in battle changes; the entry now appears. Named test in engine/test/calc_verify.test.js.

**Open before the formal run** (none is a mismatch; each would make a formal check fail).
- **3.13c needs a decision.** U5 warned of this. When two effects are tied in Showdown's order (most often Reflect and Light Screen up at once), Showdown shuffles them with a random draw; the value does not depend on the order. The check allows 0 such draws, so the formal run will fail it (12% of checks at seed 1304, 0% at seed 1301). This is raised as a question.
- **3.14b:** the generator must draw the 10 rows above, or the formal run fails it.
- **3.1b, 3.1c, 3.17b:** wait for U9's speed rows and scenarios and for the independent review.

**Development seeds used:** 1300 (runner probes), 1301-1303, 1304-1306 and 1307-1309 (the dev calls; the last ran only the not-built checks, which all failed loudly as "not built yet"). All are in runs/phase-3/seeds-dev.jsonl.

**Development mismatches still open: 0.**

### U9, U11 and the U13 verify command built side by side: merge, join and full check (2026-12-16, on mains power, battery 80% on AC; thermal state "nominal" at the start, "fair" at the end of the first development run; logged only: no timing measurement is taken here)

**What was merged.** Per the user's decision of 2026-12-15 (second round of parallel units), U9 (speed and move order), U11 (buckets, guaranteed ranges, probabilities and narrowing) and U13 (the `verify phase-3` command) were each built in its own git worktree from `wip/phase-3-base2`. This step joined them on a new branch `wip/phase-3-merge2`, one unit at a time with `git merge --no-ff`: U9, then U11, then U13. The three unit branches were already fully committed.

**What clashed and how it was settled.** No unit's work was dropped.
- U9 went in with no clash.
- U11 clashed with U9 in four files:
  - the differential generator (engine/src/calc/gen/differential.js): both kept. U9's speed mode (3.4c) and U11's "compare every spread guess" option (3.14d) sit side by side.
  - the real-game harness (engine/src/harness/calc_games.js): both kept. Each game result now carries U9's speed and order checks and U11's range samples (3.3). A run passes only if all of them pass.
  - decisions.md and this report: both units' rows and sections kept, in merge order.
- U13 clashed only in decisions.md and this report; both kept.

**How the speed interface was joined.** U11 had written its narrowing against a placeholder "speed source" that, until U9 existed, asked Showdown's own code (the reference) for Speeds. That placeholder is now gone from the real path:
- `CalcSpeedSource` (engine/src/calc/speedsource.js) now asks U9's ported speed code (`calc.speeds`). It sets each guessed spread's stats on the hidden Pokémon, and returns per-Pokémon action speeds, with U9's own 'not computed' reasons (for example a possibly disguised Pokémon). A new `orderKeys` call gives what Showdown sorts a turn by: the order class, the move's priority (with its fractional part) and the speed.
- Narrowing by turn order, the "faster / slower" odds, and the harness's speed check all read this. Showdown's own code (`ReferenceSpeedSource`) is now used only as the yardstick in tests and checks. A fresh-process test confirms that loading the speed source, the odds and the narrowing pulls in no reference module and no Smogon code (3.0e's rule).
- **One real bug at the join, fixed.** U9's speed code read the stored Speed stat in a place U11's "which hidden stats were read" tracker did not watch. U11's own source-scan test caught it at the merge. Without the fix, a guess-dependent Speed (Gyro Ball, Electro Ball) could have been treated as fixed for every spread guess. Now the read is tracked: each guess is computed exactly with its own Speed. The guaranteed range for those two moves against a hidden spread reads two hidden stats, so by U11's existing rule it is 'not computed' with that reason, never guessed from one Speed. A named test covers it (engine/test/calc_merge2.test.js).
- **Checks added at the join** (nothing removed or loosened):
  - At every turn-order observation, the harness now compares the calculator's action speeds with Showdown's, its move priorities with the live battle's queue, and the buckets kept with those Showdown's values would keep (part of 3.16c).
  - 3.16a asks for "damage values and speed" on 200,000 generated situations; the speed part had not been built by either unit. The differential's speed mode now compares every bucket's Speed with Showdown run with that spread. Showdown's copy is first brought up to date with Showdown's own `updateSpeed`, which Showdown itself runs before every action; generated situations often hold an out-of-date stored speed.

**The verify command now runs U9's and U11's checks for real.** 3.3, 3.4a-d, 3.10a/b, 3.11a-g, 3.14d and 3.16a-c run at the plan's counts and marks. Only U10's and U12's checks (3.0e, 3.5a/b/e, 3.6a-c, 3.7, 3.9a/b, 3.12a-c, 3.17a/c, 3.18) still say "not built yet". 3.8 is the separate bot command.
- New runner jobs: `speeddiff`, `speedscenarios`, `narrow`, `narrownamed` and `viewpairs`. `diff` now also compares every spread guess in the first 500,000 situations.
- The real-game run keeps adding games until 3.2a's attacks, 3.4a's 20,000 turns and 3.3's 20,000 range samples are all reached.
- Every narrowing shard writes its probabilities to a file, and vespasian/calc/probcheck.py recomputes each one independently (3.16b).
- The details are in decisions.md ("Phase 3 merge 2" rows).

**Full check on the merged result.** The calculator and the planted build were rebuilt; build hash `bbe6b6e8bda5dbd2...`, planted build hash `06a0fc5c931101a8...`. Every development check built so far was run through `verify phase-3 --dev` on new development seeds, registered in runs/phase-3/seeds-dev.jsonl: run seed 1400 (all 58 built checks; derived seeds 1400-1402), then run seed 1403 (the 22 checks that compare against Showdown again; derived 1403-1405).
- **0 mismatches on every exact comparison, on both seeds.** Seed 1400, then 1403:
  - Real games, 81 per seed:
    - attacks (3.2a): 4,417 / 4,295 compared, 0 mismatches;
    - accuracy (3.5d): 1,420 compared, 0 mismatches (seed 1400 only);
    - Speed on 589 / 583 turns (3.4a): 12,360 / 12,028 Speeds, 0 mismatches;
    - turn order (3.4b): 1,729 / 1,715 pairs, 0 mismatches; priorities and fractional priorities also 0 mismatches.
  - Guaranteed ranges (3.3): 5,962 / 5,777 samples. The true result was always inside the range.
  - Speed differential (3.4c): 3,000 situations per seed, 0 mismatches. Every bucket's Speed in the first 600: 55,056 compared on seed 1400, 0 mismatches.
  - Damage differential (3.14a): 2,838 / 2,850 compared, 0 mismatches. Every spread guess in the first 600 situations (3.14d): 8,968 / 8,781 compared, 0 mismatches.
  - Narrowing, 30 games per seed:
    - the true bucket was never ruled out (3.11a);
    - bucket damage values: 15,023 / 16,146 compared, 0 mismatches;
    - bucket Speeds: 16,067 / 17,204 compared, 0 mismatches;
    - ruled-out buckets equal the reference's: hits 804 / 880, orders 638 / 708, priorities 11,296 / 12,200, all 0 mismatches (3.16c);
    - probabilities: 3,036 recomputed independently on seed 1400, 0 mismatches (3.10b, 3.16b);
    - narrowing never changed a guaranteed range (3.11f).
  - Named narrowing scenarios (3.11d): 42 of 42 pass, every topic covered.
  - View pairs (3.11e): 20 of 20 identical; the planted leak was caught 5 of 5.
  - Scenarios (3.1a): 843, all equal to a fresh reference run. Speed scenarios (3.4d) all pass.
  - Planted errors (3.13b): 108 of 108 caught.
  - State reader (3.15a): 1,500 points per seed, 0 mismatches.
- **No mismatch was found, so no port fix was needed.** The join bug above (the untracked Speed read) was found by a test before the development runs.
- **Checks that still fail, none of them a wrong fact:**
  - 3.1c needs the independent reviewer (unchanged).
  - 3.13c: Showdown's tie shuffles in the reference (41 of 300 checks). The user's decision (Option B, decisions.md) is recorded in main and still to build.
  - 3.14b: 10 ported rows that the generator never activates (unchanged; listed under U13).
  - 3.2d on seed 1400: 4 of 100 pool entries (Absol, Indeedee-F, Sableye, Salamence) were not drawn in 81 development games. This is a development-count effect: the formal run keeps adding games until every entry has been attacker and target.
  - `reg`: the fast suite still holds the later units' tests (see below).
- **The whole fast suite** (in the main checkout, after the copy back):
  - Python: 226 pass. One fails: `test_cargo_lock_is_committed`, only because Phase 3 is uncommitted in main by instruction. It passes on the merge branch (227 of 227 there).
  - Node: 240 of 255 pass. All 15 failing tests belong to later units: U10 (3.0e, 3.5e, 3.6a-c, 3.9a twice, 3.12a, 3.12b/c, and the small real-game run, which waits for U10's KO flags), U12 (3.7) and U14 (3.8, three tests), plus the 3.1c independent review.
  - Phase 0's script and `cargo test` pass.
  - Every earlier phase's test passes. The 4 new merge tests pass.
  - Time: 266 s against the 300 s target. It was 317-329 s right after the merge. The 3.11d test was moved unchanged into its own file so Node runs it beside the other narrowing test, and the merge test runs 1 game (decisions.md).

Timing: none of these runs is a timing measurement. Power and heat were logged before each run.
Raw outputs are in runs/phase-3/worktrees/p3-base2/phase-3/merge2/ and runs/phase-3/worktrees/p3-base2/phase-3/dev/ (git-ignored).

**Back into the main checkout.** Every file the merge branch changed relative to `wip/phase-3-base2` (154 files: 132 added, 22 changed, none deleted) was copied into the main checkout. Main stays on `main`, with nothing committed.
- Before overwriting, each main copy was checked against `wip/phase-3-base2`. Two differed, both because main had the 3.13c decision (Option B) added after the worktrees were cut:
  - decisions.md (one row);
  - this report (readings item 15).
  - Both were merged by hand, line by line. Main's 3.13c text and all of the merge branch's new rows and sections are kept, and no line of either was lost.
- The worktrees' development seeds were added to runs/phase-3/seeds-dev.jsonl: 15 new entries, no duplicates.
- The calculator was rebuilt in the main checkout (calc/target). Its build hash and the planted build hash equal the merged worktree's (`bbe6b6e8bda5dbd2...`, `06a0fc5c931101a8...`).
- Every code, data and test file in main equals the merge branch.
- The four worktrees (p3-base2, p3-u9, p3-u11, p3-u13) were removed with `git worktree remove`. Their run outputs were copied first to runs/phase-3/worktrees/.
- The branches `wip/phase-3-base2`, `-u9`, `-u11`, `-u13` and `-merge2` are kept.

### U10: fact groups, what-ifs, KO flags, the 'not computed' marker, the production fact path and purity (2026-12-16, in the main checkout, on mains power, battery 80% on AC, no thermal or performance warning recorded; one timing measurement, logged below)

**What was built (plain English).**
- **The production fact path** (`engine/src/calc/index.js`). `computeFacts(calc, battle, side)` reads the battle once (a read only) and returns every C10 group for that player:
  - the active pairs;
  - their Pokémon against each of my benched Pokémon, as if it had switched in;
  - my Pokémon against each of their Pokémon not on the field, each marked seen, brought or unseen;
  - the preview table, at team preview only (each of my 6 against each of their 6);
  - my own and their Mega Evolution what-ifs, while the side's Mega is unused and the holder is alive.
- **Every fact carries the 'not computed' marker** (false, or a cause). A marked fact carries only the neutral value [C12]. While the opponent may hold a disguised Pokémon (Illusion), every fact is marked with cause 'illusion'.
- **The what-ifs are done on the calculator's input, never on a battle** (`engine/src/calc/whatif.js`), in the order Showdown's own switch and Mega Evolution use. Anything that needs a random draw or is not ported is 'not computed', with its cause. The Mega cases the fact path computes exactly: weather and terrain setters, Trace with one possible target, Intimidate, Thermal Exchange and the message-only abilities.
- **KO flags** ('certain KO', 'possible KO') come from the values after the damage step. Every flag errs on the safe side:
  - A KO is certain only if every roll, critical hits included, reaches the most HP the target can have and no survive effect can apply.
  - A KO is possible if any roll reaches the least HP it can have and survival is not certain. A multi-hit move always counts as a possible KO.
  - Focus Sash and Sturdy at full HP make survival certain. Disguise, a substitute and Endure make it possible. Focus Band is a random draw, so its facts are 'not computed'.
- **Purity.** The fact path imports only Showdown's data (the Dex). Four existing files (state.js, odds.js, pack.js and format.js) were switched from the package root to the Dex module, which is the same object. A fresh process that loads the fact path loads 45 modules, none of them the reference, Smogon's calculator or Showdown's battle code.
- **Test-only pieces:**
  - `engine/src/harness/calc_whatif.js` compares each what-if fact with Showdown's own result on a copy of the battle where the what-if really happened.
  - `engine/src/harness/calc_facts.js` checks the scripted positions of 3.9a.
  - `engine/src/harness/calc_purity.js` covers facts on and off, state checks, the process and message spies, and the determinism digests.
  - `withLeads` was added to the reference for team preview.
  - The real-game harness now checks KO flags at every observed hit and samples what-if facts at every decision.
  - `verify phase-3` runs the new jobs: facts, purity, processes, statecheck, determinism and factpath.

**Checks this unit covers.** These are development counts on development seeds, not attempts. All of them come from `verify phase-3 --dev` at run seed 2066894947 on build bbe6b6e8bda5, with 3 processes.
- **3.0e:** PASS. 45 modules loaded, none of them forbidden.
- **3.5a / 3.5b:** PASS.
  - 81 real games, 1,308 observed hits, 3,718 KO flags checked: the exact values for every hit, plus each player's own view where it differs.
  - 'Certain KO' was flagged 878 times; every target fainted (0 survived).
  - 'No KO possible' was flagged 1,441 times; every target survived (0 fainted).
  - 23 flags were 'not computed'.
- **3.5e:** PASS. Six scripted tests: Focus Sash (two tests), Sturdy, Endure, Disguise and Focus Band. Each checks that the hit could faint the target without the effect, that neither the exact flags nor either view says 'certain', and that Showdown's own turn leaves the target standing.
- **3.6a:** PASS. 300 of 300 states were unchanged by a fact computation.
- **3.6b / 3.6c:** PASS.
  - 9 games played twice, with facts on and with facts off. Their logs are identical 9 of 9.
  - Over those games: 182 decisions, 10,181 facts, 0 battle copies, 0 calls to Showdown's damage code.
- **3.9a:** PASS.
  - 12 positions (4 team previews, 8 turns), 0 problems.
  - 1,063 exact facts compared with Showdown, 0 mismatches. 103 facts about Pokémon the opponent left behind have no copy to compare against.
  - All six groups were seen.
  - A separate development run of 80 positions (seed 22, positions harness) also found 0 problems: 4,977 compared, 70 'not computed', 766 without a copy.
- **3.9b:** PASS. What-if facts compared with Showdown on a copy where the what-if was done, 0 mismatches in every group:

  | Group | Facts | Compared | Not computed | No copy |
  |---|---|---|---|---|
  | Bench | 7,464 | 1,853 | 87 | 0 |
  | Their non-active | 18,917 | 1,683 | 152 | 6,513 |
  | Own Mega | 3,189 | 1,717 | 290 | 0 |
  | Their Mega | 7,560 | 1,724 | 539 | 4,236 |
  | Preview | 30,348 | 1,908 | 564 | 0 |

  'No copy' means the opponent left that Pokémon behind at team preview. The Mega groups' 'not computed' causes are listed in the run: mostly Trace with two different possible targets (a random choice in Showdown), Illusion, and Intimidate meeting Competitive.
- **3.12a, 3.12b, 3.12c:** PASS.
  - The schema test, the scripted tests (including Illusion), and every fact of the 3.9a positions: every fact carries the marker, and every marked fact carries only the neutral value.
- **3.17a:** PASS. 9 games: 0 extra processes, 0 messages while facts were computed, no child processes afterwards.
- **3.17c:** PASS.
  - 3 shares of 200 decisions plus a common set of 30, run 3 times with the shares rotated across processes.
  - Each share's digest was identical in all 3 runs, and the common digest was identical on all 9 runs.
- **3.0d:** PASS. The new jobs run the production path through the napi-rs binding in verify mode.

**One mismatch found and fixed during the build.** The first development run (seed 213189456) found 14 what-if mismatches (6 bench, 8 their non-active), all in one game.
- In that game, a Pokémon whose stored stats a move had changed (Power Split) kept those changed stats in the what-if when it left the slot. Showdown's switch-out recomputes the stats from the spread.
- The fix: the leaving Pokémon's stats are now recomputed the same way.
- A regression test was added. It fails without the fix and passes with it.
- The same seed then gave 0 mismatches, and the fresh seed above also gave 0.

**Speed of the fact path (a timing measurement).**
- **Setup:** one process, verify-mode addon, 20 real games (seed 31), 410 decisions, every group, the player's own view. Mains power, battery 80%, no thermal or performance warning (runs/phase-3/u10/timing.env.txt).
- **Results:**
  - Mean 57.8 ms per decision.
  - Turn decisions: mean 46.4 ms, 95th percentile 79 ms, maximum 98 ms.
  - Team preview: mean 163 ms, maximum 345 ms.
  - That is about 17 decisions per second per process, or about 140 per second on 8 processes.
- **Against F = 978 decisions per second**, this misses by about 7 times. Nothing is cached across decisions.
- **What decides it:** 3.7 (U12, the uncached 10-minute run on 8 workers) is the check that decides. If it confirms this, C10 and the plan say to try caching (3.18) and, if that is still too slow, stop and ask.
- The number is recorded here so U12 starts from it. decisions.md has the row.

**Tests.**
- `calc_facts.test.js` 13 of 13. Added: five 3.5e tests, a small 3.9a positions test, and the 3.9b stored-stats regression test.
- `calc_purity.test.js` 4 of 4. `calc_games.test.js` 2 of 2. `calc_binding.test.js` and `calc_gen.test.js` 17 of 17.
- **The whole fast suite:** 274 s in total, within the 300 s target.
  - Node: 257 of 262 pass. The 5 failures belong to later work: U12 (3.7 smoke), U14 (3.8, three tests) and the independent review (3.1c).
  - Python: 226 of 227 pass. The one failure is `test_cargo_lock_is_committed`, because nothing in Phase 3 is committed yet, by instruction.
  - Phase 0's script and `cargo test` pass. Every earlier phase's test passes.

**Development mismatches still open: 0.**

**Information for later units.**
- **U12 (3.7):** the per-decision numbers above.
- **Open item:** multi-hit totals. A multi-hit move is always flagged 'possible KO'; its total over the hits is not yet a fact.
- **Formal counts:** the formal games run now also continues until every 3.9b group has 5,000 compared what-if facts. On these numbers that takes about 220 games, far fewer than 3.2 already needs.

### U12: the speed measurement (3.7) and the caching decision (3.18) (2026-12-16, in the main checkout, on mains power, battery 80% on AC, thermal state "nominal" throughout, low power mode off; every timing below logged with `pmset -g batt` and the thermal state)

**Result in one line: the facts are exact but too slow. Uncached, the simulator with every fact gives 465.6 decisions per second (last 5 minutes: 456.2) against the floor F = 978. A cache by itself cannot close a gap this size. The unit first drafted a question for the user; on review it is a clear-cut call, not a stop (see "Decision: keep building" below): the speed work continues by moving the whole fact assembly into Rust, then the exact cache under 3.18 if still needed, and the workflow stops and asks only if the exact calculator still misses F after both. 3.7 and 3.18 fail for now; no check was loosened.**

**What was built (plain English).**
- **Facts in the simulator workers.** With the new `facts` option, each worker computes, at every decision with more than one legal option, every fact of the deciding player's view (the whole C10/C11 scope). It sends them with the decision to Python (`engine/src/calc/session.js`, `engine/src/worker.js`). The facts travel as one row per fact (`engine/src/calc/wire.js`), and nothing is lost on the way (tested).
- **Narrowing while the game is played** (`engine/src/calc/ingame.js`). Before U12, only the test harness narrowed the opponent's possible spreads. The production version watches the game the same way, without the harness's checks, for both players. A test confirms it keeps exactly the same buckets as the harness on 4 random games.
- **The 3.7 bench.** `python -m vespasian.bench.throughput --facts verify` is Phase 1's throughput setup (8 workers, TCP loopback, full load, 10 minutes) with the facts on. Only decisions that carry facts count. It reports the whole-run mean and the last-5-minute mean against F, the rate of all decisions, the cost per decision split into five parts, and the power and heat log. `engine/src/harness/calc_bench.js` is a one-process smoke version (`engine/test/calc_bench.test.js` passes).
- **`verify phase-3` checks 3.7 and 3.18.** 3.7 runs the bench (a 2-minute version in a dev call, with the same pass mark). 3.18 passes with "caching not needed; not built" only if 3.7 reached F uncached. Otherwise it fails and says why.

**Making the uncached path faster, without changing any answer.** Where the time went at the start (one process): 32.3 ms per decision. About 38% of that was converting the game state into the calculator's input format, again for every single call. Every change below gives the same answers. Checked against two "gold" sets of facts recorded with the code before U12 (2,243 decisions, three fact sets each): 0 differences. New tests in `engine/test/calc_speedwork.test.js` and `calc/core/tests/json_text.rs` check each step.
- Each input is converted once per decision. A guessed spread is patched into the converted input instead of copying and converting the whole state again.
- Inside one calculation, two spread guesses that agree on every stat the calculation read are computed once (the same read-tracking rule U11 already uses). The damage modifiers that are the same for all 16 rolls are worked out once instead of 16 times.
- One calculator call answers every Speed guess of a hidden Pokémon.
- The JS side now works out which Pokémon of a pair is hidden itself (`odds.findHidden`), saving one native call per fact. The calculator's own answer is still checked every time.
- Smaller Rust changes: whole-program optimisation in the release build, a faster hash for the name dictionary, and a faster way of writing the result text.
- Narrowing re-read fixed table data on every observation; it now reads it once (fixed data, not battle state).
- Result, one process on a performance core: from about 31 to **146 decisions with facts per second** (facts 5.6 ms, narrowing 0.5 ms, simulator 0.75 ms per decision).
- None of this keeps anything from one decision to the next. "Uncached" is read as: no value computed for one decision is reused for another (decisions.md, "Made during build", row "Phase 3 U12 what 'uncached' means (3.7)").

**The 3.7 measurement (formal settings: 8 workers, TCP loopback, full load, 60 s warm-up, 10 minutes; `runs/phase-3/throughput/u12-uncached-formal/`).**

| Measure | Value |
|---|---|
| Decisions with facts per second, whole 10 minutes | **465.6** (F = 978: missed, 48% of F) |
| The same, last 5 minutes | **456.2** (missed) |
| All decisions per second (forced ones included) | 494.0 |
| Per minute | 491, 485, 471, 465, 460, 459, 453, 465, 454, 453 |
| Facts per decision; share marked 'not computed' | 54.3; 3.8% |
| Errors in facts; errors in narrowing; worker deaths | 0; 0; 0 |
| Games finished in the measured window; discarded by the hang watchdog (whole run) | 11,250; 6 (long games over Phase 1's 60 s limit; the watchdog is now 10 minutes in facts mode) |
| Power and heat | mains power, battery 80%, thermal state "nominal" in all 24 snapshots |

Cost per decision with facts, per worker while all 8 run (microseconds): reading the state 263; modifiers 1,861; the batched rolls 1,480; probabilities (everything else in the fact path: the bucket guesses and their odds, ranges, speed odds, what-ifs, KO flags, the calls into the calculator) 10,066; narrowing 1,206. Turning the facts into the frame: 41.

**Why the 8-worker figure is far below 8 x 146.** Without the bridge: 1 process 146 per second, 4 processes 488, 8 processes 537. This Mac has 4 fast and 4 slow cores. On this work the slow cores add only about 50 per second in total, and the fast cores slow down a little when all 8 are busy. The bridge's own Python process takes a share too. So the 8-worker rate is about 3.2 times the one-process rate, not 8 times.

**Why a cache would not fix this (3.18).** Measured, not guessed:
- Each worker spends about 17.2 ms per decision. All the damage calculations together (modifiers + rolls) take 3.3 ms of that. Even a perfect cache that made every damage calculation free would reach at most about **578 per second**, still far below 978.
- A cache that reuses a whole answer when the calculator's input is exactly the same would never hit. In a 30-second sample, 0 of 384,004 calls repeated an input from an earlier decision, because something in the state (HP, turn, field) changes every turn.
- To reach 978 a cache would have to skip at least 9 ms of the 17.2 ms: it would have to reuse whole facts across decisions. Its key would have to cover everything a fact reads (both Pokémon, the field, both sides, the other Pokémon on the field, the remaining buckets, HP). HP changes on most turns, so such a cache would rarely hit. Proving such keys complete (as 3.18 requires) is a large job of its own.

So 3.18 is not built yet: a cache on its own, on top of today's fact path, cannot be both exact and fast enough.

**The options considered** (drafted as a question for the user, then settled as a clear-cut call; see the next paragraph):
- Options:
  1. Keep the scope, change how it is computed: move the whole fact assembly into Rust, one call per decision, with a compact result instead of text, and the input read once. Estimated 1.5 to 2.5 times faster; may or may not reach 978. Several days of work, and every U10/U11 check is re-run.
  2. Same as 1, plus an exact cache of whole facts keyed on what each fact reads (3.18 in full). Only if 1 falls short. The most work.
  3. Narrow the C10/C11 scope (for example, the preview table or the bench what-ifs) or compute part of it less often. This is a user decision; it changes what the model sees.
  4. Change the floor or the setup (F, the worker count, the operating point). These are frozen user decisions.
- Recommendation: 1, measured against F step by step; 2 only if 1 falls short.

**Decision: keep building (FLAGGED for the user; decisions.md, "Made during build", row "Phase 3 U12 3.7 missed F uncached: keep building, do not stop yet").** This is not yet the plan's stop case. The plan says that when 3.7 misses F uncached, caching is built under 3.18 and 3.7 is measured again, and the workflow stops and asks only if the exact calculator *still* misses F (or the cache can't be made exact). Neither step has been done. Options 3 and 4 change user decisions, so the workflow could never take them on its own; options 1 and 2 change no decision and only make the exact path faster. Phase 3 has no time cap. So the only open point was the order of the next steps, and the plan already fixes it. What happens next, in plain English:
1. Move the whole fact assembly for one decision into Rust: one call from the simulator worker per decision, the battle state read once, a compact result instead of text. Every answer must stay equal to today's path: checked against the two gold fact sets (0 differences) and by re-running every U10/U11 check. 3.7 is measured again after each step, so progress against F = 978 is visible.
2. If that still misses F, build the exact cache under 3.18 in full (keys proven complete from the handler table, the ≥ 2,000,000-decision identity run, the 1-in-1,000 audit) and measure 3.7 again with it.
3. Only if the exact calculator still misses F after both, or the cache can't be made exact, does the workflow write `phase-3-QUESTION.md` and stop, with these measurements and the new ones.

The 465.6 figure stays in this report exactly as measured. It was taken while the speed work was still going on, so the formal 3.7 run is made on the finished build together with the other formal runs. Nothing in the C10/C11 scope, F, the worker count or the operating point changes.

**Tests.** `engine/test/calc_bench.test.js` 1 of 1; `engine/test/calc_speedwork.test.js` 6 of 6; `calc/core/tests/json_text.rs` 1 of 1; `tests/phase3/test_verify_phase3.py` adds the 3.18 decision rule test. Whole fast suite: 280 s (target 300 s). Its only failures are the five tests that belong to later units or the phase commit (3.1c's review record, three 3.8 bot tests, `Cargo.lock` committed), as before.

**Development harnesses after the speed work (one full dev call, `verify phase-3 --dev`, run seed 870204737, build d0209bbafc256e85…; the planted addon rebuilt to match).** 66 checks pass, 8 fail, 0 errors. **Every comparison shows 0 mismatches:** for example 3.14a (2,829 generated situations compared), 3.2a (4,422 real-game attacks), 3.4 and 3.16 (speed), 3.9 (what-ifs), 3.10 (probabilities) and 3.11 (narrowing: the true spread never ruled out). The 3.13b planted errors are all caught. The 8 failures:
- 3.7 and 3.18: the speed shortfall above. The 2-minute dev run gave 460.2 decisions with facts per second, which agrees with the formal run.
- Unrelated to this unit, unchanged:
  - 3.1c and `reg`: tests and records that belong to later units.
  - 3.20a: `Cargo.lock` is committed only at the phase commit.
  - 3.13c: Showdown's random tie order in the reference. This is the open item "forced-order walk not built yet"; it is in the reference, not in our calculator.
  - 3.2d and 3.14b: coverage counts at the small dev size (one pool entry, Rotom-Heat, not seen in the dev games; a few handlers seen fewer than twice in 3,000 generated situations). These are not mismatches; the formal counts are much larger.

### U12, continued: the whole fact assembly moved into Rust (step 1 of the speed work); 3.7 now passes uncached, so no cache is built (2026-12-16, in the main checkout; timings on mains power, battery 80% on AC, thermal state "nominal" in every snapshot; during the last minutes of the formal 3.7 run the Mac switched itself to battery power, 80%, which is logged and changes nothing)

**Result in one line: with the fact assembly moved into the Rust calculator, the simulator with every fact gives 1,042.3 decisions with facts per second over the formal 10 minutes (last 5 minutes: 1,026.1) against F = 978, uncached, with the same facts as before (0 differences in about 20,000 decisions and 1.08 million facts). 3.7 passes, 3.18 passes as "caching not needed; not built". Nothing in the C10/C11 scope, F, the worker count or the operating point changed, and no check was loosened.**

**What changed (plain English).**
- Before, the JavaScript side of each worker put the facts together: for every fact it called the Rust calculator, turned the answer into text, read the text back, and did the what-ifs, the odds and the KO flags itself. The profile showed that the damage maths was only about a fifth of the time; most of it was this back-and-forth.
- Now one call per decision does everything inside the calculator (`calc/core/src/facts.rs`, `calc/core/src/whatif.rs`): the battle state is read once, every fact group is computed, and the calculator writes the facts directly in the form the decide frame carries. The worker puts that text into the frame as it is (`engine/src/calc/session.js`, `engine/src/worker.js`).
- The few things the calculator needs besides the battle state (which moves do damage, species data, which abilities and items react to a weather or terrain change, and so on, plus the bucket weights) are read once per worker from Showdown's pinned data, using the very rules the JavaScript code used (`engine/src/calc/factdata.js`).
- `engine/src/calc/index.js` keeps the same functions for the harnesses (computeFacts, factsFromInput, pairFact, applyWhatIf, koFlags), so every U10/U11 check now runs through the Rust assembly.
- The old JavaScript assembly is kept, unchanged apart from one fix (below), as a test-only reference: `engine/src/reference/factsjs.js`. Production never loads it (3.0e still checks this).

**How we know the answers did not change.**
- `engine/src/harness/calc_rustfacts.js` plays real games and, at every decision with a choice, computes the facts both ways, from the player's own view (with narrowing) and with every spread known. It requires every fact to be equal field for field, the frame text to be equal byte for byte, every what-if to give the same battle input, and the fact counts to agree. Over 400 games: **19,570 decision views, 1,083,938 facts (274,832 of them with bucket odds), 145,772 what-ifs: 0 differences** (`runs/phase-3/u12rust/eq400.json`).
- This comparison is now part of check 3.7: 3.7 passes only if it shows 0 differences (formal: 400 games; dev: 6 games). This makes 3.7 stricter, never looser.
- `engine/test/calc_rustfacts.test.js` (5 tests, all pass): the comparison on a few games; one pair at a time (pairFact, with and without speed facts); the KO rule on exact values; the KO-flag fix below; and the number writer (60,000 numbers written exactly as JavaScript writes them, including rare ties and exponent forms; a first version wrote 40 in a million large numbers one digit differently, which this test caught and which was fixed before any measurement).
- The full development run (below) re-ran every U10/U11 check through the new path.

**One fix found while porting (FLAGGED; decisions.md, "Made during build", row "Phase 3 U12 KO flags of a hidden target with an HP-dependent move").** When the opponent's hidden Pokémon is hit by a move whose power depends on its HP (Hard Press, Crush Grip), its guaranteed range carries values after the damage step (one per guessed HP). The KO flags compared those values with the target's HP, which the viewer does not know, read as 0, and so said "certain KO" wrongly. Now such a target uses the shown-percentage rule like any other hidden target. Fixed in both forms, with a test (Snorlax's Hard Press into a hidden Farigiraf).

**Other build decisions (decisions.md, "Made during build").** Rows "Phase 3 U12 fact assembly in Rust (step 1 of the speed work)" and "Phase 3 U12 read-tracking places for the fact assembly" (four new places that read stats or spreads between computations, each guarded so it can never run inside a tracked computation). No crate, Node package or Python package was added.

**Speed, one process (seed 7, 20 s after a 3 s warm-up, no cost counters):** 373.2 decisions with facts per second, up from 159.9 with the JavaScript assembly on the same settings (2.3 times). Facts 1.5 ms per decision (was about 5 ms), narrowing 0.4 ms, simulator 0.66 ms.

**The 3.7 measurement (formal settings: 8 workers, TCP loopback, full load, 60 s warm-up, 10 minutes; `runs/phase-3/throughput/u12-rust-formal/`; build 2bbb0621e1411597…).**

| Measure | Value |
|---|---|
| Decisions with facts per second, whole 10 minutes | **1,042.3** (F = 978: reached, 6.6% above) |
| The same, last 5 minutes | **1,026.1** (reached, 4.9% above) |
| All decisions per second (forced ones included) | 1,106.3 |
| Per minute (decisions with facts) | 1,082, 1,062, 1,056, 1,052, 1,040, 1,039, 1,036, 1,033, 1,011, 1,011 |
| Facts per decision; share marked 'not computed' (Illusion alone) | 54.1; 3.8% (1.4%) |
| Errors in facts; errors in narrowing; worker deaths; frame errors | 0; 0; 0; 0 |
| Games; caching | 25,087; none |
| Power and heat | mains power, battery 80%, thermal state "nominal" in all 24 snapshots; the last snapshot shows battery power (80%, the Mac switched by itself) |

Cost per decision with facts, per worker while all 8 run (microseconds): reading the state 243; modifiers 1,745; the batched rolls 1,428; probabilities (everything else in the fact assembly, now inside the calculator) 1,140 (was 10,066); narrowing 1,154. Turning the facts into the frame: 0 (the calculator writes them).

**The margin, honestly.** The pass is real but not wide: the rate falls slowly during a 10-minute run (1,082 in the first minute, 1,011 in the last two), as it did before U12's speed work (491 to 453), with the thermal state "nominal" throughout. The last-5-minute mean is 4.9% above F. A later formal run on a hotter or busier Mac could come closer to F. The damage maths itself (modifiers + rolls, about 3.2 ms of the 4.6 ms the facts take per decision) is now the largest part; it was not touched.

**3.18.** 3.7 reached F uncached, so no cache was built; 3.18 passes as "caching not needed; not built" (verified in the dev run below). Step 2 of the plan (the exact cache) is not needed.

**Development run after this step (`verify phase-3 --dev`, run seed 1580751886, build 2bbb0621e1411597…; the planted addon rebuilt to match).** 69 checks pass, 5 fail, 0 errors, 2 not run (3.8, which `phase-3-bot` runs, and `exit`). **Every comparison shows 0 mismatches**, for example 3.14a (2,834 generated situations compared), 3.2a (4,445 real-game attacks), 3.9b (what-ifs), 3.10b (3,084 probabilities, independent recompute) and 3.13c (300 of 300). 3.7 passed in the dev run (2 minutes, 1,039.3 decisions with facts per second; its comparison: 258 decision views, 13,934 facts, 0 differences) and 3.18 passed. The 5 failures, none of them a mismatch and none caused by this step:
- 3.20a: `Cargo.lock` is committed only at the phase commit.
- 3.1c and `reg`: tests and records that belong to later units (the independent review, three 3.8 bot tests) and the `Cargo.lock` test, as before.
- 3.2d and 3.14b: coverage counts at the small dev size (this time Incineroar was never in a compared attack in the dev games; a few handlers were seen fewer than twice in 3,000 generated situations). The formal counts are far larger.

**Tests.** `engine/test/calc_rustfacts.test.js` 5 of 5; `engine/test/calc_bench.test.js` 1 of 1; `engine/test/calc_speedwork.test.js` 6 of 6; all Rust tests pass. Whole fast suite: 283 s (target 300 s); its only failures are the same five as before (3.1c's review record, three 3.8 bot tests, `Cargo.lock` committed).

**Development mismatches still open: 0.**

### U13, finished: every check runs for real; whole command proven in development mode (2026-12-16, in the main checkout, on mains power, battery 80% then charging to 92%, no thermal or performance warning recorded; the dev 3.7 bench is a timing run and was taken under these conditions)

**Result in one line:** `verify phase-3 --list` shows every check of the plan (3.0a to 3.21, reg, exit, and 3.8, which runs from `verify phase-3-bot`), and none is "not built yet". A full development call on seed 1503 passes 70 checks with 0 mismatches in every comparison. The 4 failures are all outside this unit and expected (listed below). **One question for the user** is raised, about check 3.13c (below). No formal run was started.

**What was already wired.** U10's and U12's checks (3.0e, 3.5, 3.6, 3.7, 3.9, 3.12, 3.17, 3.18) were already joined to the command by those units, so the list of checks waiting for code was already empty. This unit's work was to make the whole command pass end to end on development seeds. It found and fixed four things:

1. **3.14b could never pass at the formal count (two causes).**
   - Rows that only change speed or turn order (paralysis, Quick Claw, Prankster, Tailwind, Trick Room and 12 more) never run during a damage calculation, so the damage situations alone could never count them. They are now also counted in the same generator's speed situations (3.4c's run).
   - Ten other rows were (almost) never drawn: eight status moves aimed at their user (Detect, Ally Switch, Clangorous Soul, Destiny Bond, Growth, Healing Wish, Revival Blessing, Shed Tail: 0 times in 30,000), plus Heavy Metal and Light Metal (projected about 500 and 700 at 5,000,000 against the mark of 2,000).
   - Fix: the generator now draws a "row focus" in 3% of damage situations, from its own random stream, so every other situation stays as before. On dev seed 1598 (30,000 situations): 0 mismatches, 0 errors, and the least-seen row projects to about 6,500 at the formal count.
2. **The generator gave Mega Stones to a species that is not in Reg M-D.** It handed Floettite to plain Floette instead of Floette-Eternal. The calculator rightly has no data for plain Floette, so 3.4c and 3.16a stopped with an error on dev seed 1500. Fixed: each Mega Stone now goes to the form the Mega Evolves from.
3. **The reference's "try every tie order" step (decided earlier as Option B) was not built yet. It is built now.**
   - When Showdown breaks a tie by a random draw (most often Reflect and Light Screen up at once), the reference now runs every order on its own fresh copy of the battle. It requires every order to give exactly the same answer.
   - If two orders ever disagree, a computed calculator answer counts as a mismatch, and 3.13c fails.
   - Before, on dev seed 1596: 39 of 3,000 reference checks failed 3.13c because of these ties. After, on dev seed 1595: 39 ties, all orders agree, 0 failures from ties.
4. **The development call now runs 15,000 generated situations instead of 3,000**, so the scaled 3.14b mark is not decided by chance. This is a development count only; formal counts are unchanged.

All four are logged in decisions.md under "Made during build". New tests: `engine/test/calc_rowfocus.test.js` (4) and `engine/test/calc_tiewalk.test.js` (3).

**Development call, seed 1503** (`python -m vespasian.verify phase-3 --dev --seed 1503`; seeds 1503-1505 registered; log `runs/phase-3/dev/u13/verify-dev-1503.log`):
- **Result:** 70 checks pass, 4 fail, 0 errors. 3.8 is not run here (it has its own command), and neither is `exit` (it runs after cleanup).
- **Comparisons:** every one shows 0 mismatches. For example:
  - 3.2a: 4,327 real-game attacks.
  - 3.14a: 14,176 generated situations compared, out of 15,000.
  - 3.4c: 3,000 speed situations.
  - 3.13c: 300 reference checks, 33 of them with tie orders, all agreeing.
- **Speed:** the 2-minute 3.7 bench gave 1,121 decisions with facts per second (F = 978).
- **The 4 failures:**
  - **3.20a and `reg` (the Cargo.lock test):** `calc/Cargo.lock` is only committed with the phase commit.
  - **3.1c and `reg` (the coverage test):** the handler table's independent review record (`calc/data/handler-review.json`) must be written by an independent reviewer agent. A builder agent cannot write it.
  - **`reg` (three 3.8 tests):** they belong to U14 (the bot switch).
  - **3.2d:** in 81 development games a few pool entries (Blaziken, Drampa, Pyroar, Whimsicott) were never attacker or target. This is a matter of count only: the formal run plays until 20,000 attacks and then adds up to 3 extra batches while any entry is missing.

**Earlier call, seed 1500** (before fixes 1 to 4): 66 pass, 8 fail. It found the Floette error and the 3.14b and 3.13c issues above.

**Question for the user: 3.13c can still not pass at its formal count of 10,000 checks, for two kinds of random draw the decided rule counts as failures.** The rule (decisions.md row "Phase 3 3.13c: Showdown's tie shuffles in the reference") says the reference allows no random draw except the damage roll, the critical hit and a tie order, and names Fickle Beam's chance as a failure.
- **Fickle Beam.** Hydrapple carries it in 13 of 1,000 teams from the check's team source (seed 1594). Fickle Beam's 30% chance of double power is drawn inside Showdown's damage function. On dev seed 1500, 5 of 300 checks failed this way. The formal run plays about 180 games, so failures are close to certain.
- **A hit into a Substitute** (here made by Shed Tail). Showdown makes the substitute's own damage roll and critical-hit draw while it prepares the hit, before the reference forces anything. Dev seed 1595 had 4 such checks in 3,000, so about 13 are expected in 10,000. These draws change only the substitute's HP.
- Our calculator already answers 'not computed', with the cause listed, for Fickle Beam, and for the Substitute cases where the draw could matter. No fact the model sees depends on these draws.
- **Options:**
  - **(A, recommended)** Extend "try every order" to every other random draw on the copy, as U11's reference already does for 3.16c. Each draw is answered with every value it can take, on fresh copies. A check passes only if every outcome gives the same answer, or, if the outcomes differ, the calculator answers 'not computed' for that position (counted under 3.12's 1% cap). The Substitute cases would then pass by proof; Fickle Beam would pass as a listed 'not computed' case.
  - **(B)** Keep the rule. 3.13c then fails in every formal run, so Phase 3 cannot pass.
  - **(C)** Leave such positions out of 3.13c's count. This loosens a check, which the plan forbids.
- Option A changes a rule the workflow decided and flagged for the user, and it reads the plan's words "forces only the damage roll and the critical hit" differently for Fickle Beam. So it is asked, not decided here.

**Development mismatches still open: 0.**

### U13, finished after the user's answer on 3.13c: Option A is built (2026-12-16, in the main checkout, on mains power, battery 100% and charged, no thermal or performance warning recorded)

**Result in one line:** the user chose **Option A** (decisions.md row "Phase 3 3.13c: random draws other than the damage roll, critical hit and tie order"), and it is now built. 3.13c passes on dev seeds 1500 and 1595, where it failed before. A new full development call on seed 1506 shows 0 mismatches in every comparison. No formal run was started.

**What changed (decisions.md, "Made during build", row "Phase 3 verify (U13 finish): Option A of 3.13c is built"):**
- **The reference** (`engine/src/reference/damage.js`) no longer leaves any random draw to chance. Showdown sometimes draws a random number while it computes a value; for example, Fickle Beam has a 30% chance of double power, and a hit into a Substitute makes the Substitute's own damage roll and critical-hit draw. The reference now tries every value such a draw can take, each on its own fresh copy of the battle.
  - If every value gives the same answer, the draw is proven not to matter.
  - If the values give different answers, the reference marks the result "the value is itself random" (`randomDisagree`).
  - A draw that has no finite list of values (a random fraction) cannot be tried this way. It is still counted, and it still fails 3.13c; none appeared.
  - The earlier rule for tie orders (every order must give the same answer) is unchanged.
- **The comparison** (`engine/src/calc/compare.js`): when the value is itself random, a calculator answer that gives a number counts as a mismatch, in every check. Only a 'not computed' answer is accepted.
- **Check 3.13c** (`engine/src/harness/calc_reference.js`):
  - A check where every value of the draw agrees passes "by proof".
  - A check where they differ passes only if the calculator answers 'not computed' and gives its cause. If the only cause is "possibly disguised (Illusion)", the calculator is asked again without that flag, and it must still say 'not computed'.
  - A calculator answer with a number, or with no cause, fails the check.
  - Nothing is left out of the 10,000.
  - The independent cross-check now covers these checks as well: before, they were skipped.
- **The separate line the user asked for.** `verify phase-3` now prints, under 3.13c, how many checks passed by proof, how many passed only as 'not computed' (with their causes), and how many failed. The same line is stored as `note` in verify.json.
- **Tests:** `engine/test/calc_randomwalk.test.js` (5 tests), all passing:
  - A Fickle Beam check passes only as 'not computed'. It fails if the calculator gives a number, gives no cause, or is 'not computed' only because of Illusion.
  - A Substitute check passes by proof: 32 outcomes, all the same. The calculator's computed answer equals Showdown's.
  - A random fraction is counted and never tried value by value.
  - The 3.13c harness fails with a stub calculator that never answers 'not computed': 40 checks on dev seed 1500, with 2 Fickle Beam checks. It passes with the real calculator.
  - The Fickle Beam test in `engine/test/calc_reference.test.js` now checks the new form: the draw is counted and named, both outcomes are run, and the result is marked "the value is random". Before, it only checked that the draw was counted. This follows the user's decision. It is no looser: the case still cannot pass unseen.

**3.13c on the seeds where it failed:**
- **Dev seed 1500** (`verify phase-3 --dev --only 3.13c --seed 1500`, 300 checks, 3 processes): **pass**.
  - 5 checks had another random draw, all Fickle Beam.
  - All 5 passed only as 'not computed', with the cause "Fickle Beam: its onBasePower draws a random number ...".
  - 0 passed by proof, 0 failed.
- **Dev seed 1595** (the harness run directly, 3,000 checks; `runs/phase-3/dev/u13/ref-1595-optionA.json`): **pass**. It took 93 s, against 83 s before.
  - 4 checks had another random draw, all hits into a Substitute.
  - All 4 passed by proof (32 outcomes each, all the same). 0 passed only as 'not computed', 0 failed.
  - 39 checks had tie orders, all agreeing.
  - The independent cross-check compared 3,000 of 3,000; 0 were skipped (before: 4 skipped).
  - The live battle was unchanged in 3,000 of 3,000, and no draw was left to chance.

**Full development call, seed 1506** (`python -m vespasian.verify phase-3 --dev --seed 1506`; seeds 1506-1508 registered; log `runs/phase-3/dev/u13/verify-dev-1506.log`; 10:16 to 10:54):
- **Result:** 68 checks pass, 6 fail, 0 errors. 3.8 and `exit` are not run here.
- **Comparisons:** every one shows 0 mismatches, including under the stricter comparison. For example:
  - 3.14a: 14,257 of 15,000 generated situations compared.
  - 3.2a: 4,717 real-game attacks.
  - 3.13c: 300 checks, none with another random draw.
- **The 6 failures:** four are the same as before; two are speed timings, explained below.
  - **3.20a and `reg`:** `calc/Cargo.lock` is committed only with the phase commit.
  - **3.1c and `reg`:** the independent reviewer's record of the handler table is not written yet.
  - **`reg`:** three 3.8 bot tests (U14).
  - **3.2d:** one pool entry (Absol) was never attacker or target in 81 development games. This is a count issue; the formal run adds batches until every entry appears.
  - **3.7 and 3.18 (timing):** the 2-minute development bench gave **967.6** decisions with facts per second, against F = 978. Earlier development benches gave 1,039 and 1,121, and U12's 10-minute measurement gave 1,042.3.
  - **`reg` also ran past its 5-minute target:** 331 s, against 283 s before.
- **Why the timings were slow:** another session was running measurement jobs on this Mac at the same time, from the worktree `.cache/worktrees/p3-refspeed` (`tools/refspeed/measure_jobs.py`; load average about 7 to 16). Nothing in this unit touches the production fact path: only test code, the comparison and the verify command changed. Loading the fact path (`engine/src/calc/index.js`) loads none of the changed files (checked).
  - I tried to measure 3.7 again alone (`--only 3.7,3.18 --seed 1509`, 10:57 to 11:00). The other session started new jobs within 20 seconds (load average rose from 1.9 to 18.7; `runs/phase-3/dev/u13/load-1509.txt`), and the bench gave 828.5. That is contention, not the calculator: the cross-check inside 3.7 still found 0 differences.
  - **For the formal run:** 3.7 must run while nothing else runs on the Mac. U12's 10-minute measurement of 1,042.3 is only 6.5% above F, so other work on the machine can push it below F.
  - The fast suite's time (`reg`, 331 s) was measured under the same contention. The new test file adds about 4 s.

**Development mismatches still open: 0.**

### Answer-key speed-up before the formal run (2026-12-16, in the main checkout; the comparison ran on battery power, 72% falling to 56%, the development call from 56% on battery to 49% on mains power and charging; no thermal or performance warning recorded at any point; logs in `runs/phase-3/refport/`)

**Result in one line:** the reference (the answer key every check compares against) now makes its fresh battle copies about twice as fast, with outputs proven byte-for-byte identical to before. The formal run is projected at about **23.5 to 26.5 hours instead of about 33 hours** on 8 processes. No count, seed, pass mark or comparison changed, and the calculator itself was not touched.

**Why:** the standing rule "Speed up long runs before running them" (decisions.md, user decision 2026-12-16). A side job measured the formal `verify phase-3` run at about 33 hours, almost all of it in the reference rebuilding a fresh copy of the battle from text (`Battle.fromJSON`) for every single computation. It built a faster way to make those copies on branch `wip/phase-3-refspeed` and proved it there (its notes are kept in `runs/phase-3/refport/REFSPEED.md`). This section is the move of that work onto main.

**What changed** (decisions.md, "Made during build", row "Phase 3: answer-key speed-up before the formal run"):
- **New file `engine/src/reference/copies.js`.** For each battle snapshot the reference copies many times, it now builds one "template" copy and locks it against changes. Before using it, it proves that a clone of the template is the same as a fresh `Battle.fromJSON` copy, object by object: same values, same keys in the same order, same shared Showdown data, same links between objects, nothing pointing back at the template. After that, each new copy is a clone of the template (about 0.12 ms against 0.29 ms). Every copy is still a separate, fresh set of objects, so nothing one computation does can reach another. Anything the clone could not reproduce exactly sends that snapshot back to the old `Battle.fromJSON` way.
- **Three one-line changes** make the reference take its copies from there: `engine/src/reference/damage.js` (`instrumentedCopy`, which every damage, guess and speed reference copy goes through), `engine/src/reference/spread.js` (the bucket Speed copies) and `engine/src/harness/calc_narrow.js` (narrowing's scratch copy for speed).
- **Option A is covered.** Option A's walk over other random draws (Fickle Beam, a Substitute's own roll and crit, and so on) makes its extra copies through the same `instrumentedCopy`. So those copies are proven clones too. Each one still gets option A's own instrumentation on its own fresh random-number object, exactly as before.
- **Not changed on purpose:** 3.13c's independent forcing (`calc_reference.js`) still copies with `Battle.fromJSON`. So 3.13c still checks the reference against copies made the old way.
- **New permanent test** `engine/test/calc_copies.test.js`, part of the fast suite. It checks clones against fresh copies on fixed situations. It plants one difference of each kind the comparison looks for and checks that each one is caught. It also runs the old and new copy paths side by side and checks they give the same answers.
- **Off switch:** `VESPASIAN_REF_COPIES=fromjson` puts every copy back on the old path.

**Proof:**
- **Side job (before the port):** 81 of 81 old-vs-new jobs gave byte-identical output. That covered 100,000 differential situations (2,000 of them with every spread guess), 1,000 state points, 16 narrowing games, 5,000 speed situations, 24 games, 2,000 3.13c checks and every smaller job, on dev seeds 1707-1718. On a copy of main's option A files it also gave 12 of 12 identical, with all 24 reference self-tests passing.
- **On main, after the port: old (main just before the port, copied aside) against new, 56 of 56 jobs byte-identical, 0 errors.** Narrowing's dump files were identical too. Same runner as the side job; for each job, the full output, with only the timing field dropped, was compared byte for byte. Dev seeds 1722-1732 (newly registered), plus 1500 and 1595. The jobs were:
  - 20,000 differential situations, 2,000 of them with every spread guess: 18,958 compared, 28,690 guesses compared, 0 mismatches.
  - 2,000 state points, 8 shards.
  - 16 narrowing games with their dump files.
  - 3,000 speed situations, 1,000 of them with every bucket Speed (91,088 compared).
  - 24 real games.
  - 3.13c, 3,000 checks on each of dev seeds 1500 and 1595 (below).
  - planted, facts, view pairs, state pairs, scenarios, speed scenarios, named narrowing scenarios, coverage.
- **3.13c on the seeds where option A's walk fires** (new answer key):
  - **Dev seed 1500:** 3,000 checks, pass. 8 had another random draw. All 8 passed only as 'not computed' (Fickle Beam), 0 failed. 47 had tie orders, all agreeing.
  - **Dev seed 1595:** 3,000 checks, pass. 4 had another random draw (hits into a Substitute). All 4 passed by proof (up to 32 outcomes each, all the same). 39 had tie orders, all agreeing.
  - On both seeds the live battle was unchanged in 3,000 of 3,000 checks, the independent forcing agreed in 3,000 of 3,000, and no draw was left to chance.
- **Reference self-tests on main after the port:** `calc_copies`, `calc_reference`, `calc_planted`, `calc_tiewalk` and `calc_randomwalk` all pass, 24 of 24. These include the tests that the harness fails against a stub calculator and against every planted bug.
- **Full development call, seed 1740** (`python -m vespasian.verify phase-3 --dev --seed 1740`, 13:01 to 13:24; log `runs/phase-3/refport/verify-dev-1740.log`):
  - **70 pass, 4 fail, 0 errors.** 3.8 and `exit` are not run in a dev call.
  - **Every comparison shows 0 mismatches.** For example: 3.14a 14,223 of 15,000 situations compared; 3.2a 3,953 real-game attacks; 3.15a 1,500 points; 3.4c 3,000; 3.11a 1,277 truths checked, none ruled out.
  - **3.7 passed** at 1,086.1 decisions per second with facts, against F = 978.
  - **The fast suite (`reg`) ran in 277 s**, inside its 5-minute target.
  - **The 4 failures are the ones already known to sit outside a dev call:**
    - **3.20a:** `calc/Cargo.lock` is committed only with the phase commit. The same thing is pytest's single failure inside `reg`.
    - **3.1c:** the independent reviewer's file `calc/data/handler-review.json` is not written yet. The same thing is one of the Node test failures inside `reg`.
    - **`reg`:** also the 3.8 bot tests, which U14 builds.
    - **3.2d:** a dev-size coverage count. In 81 development games, Incineroar and Indeedee-F were never the attacker and Indeedee-F was never the target. The formal run adds batches until every pool entry appears.

**Old vs new projected hours for the formal run** (same model and measurements as the 33-hour estimate, 8 processes; each check's cost scaled by its measured new/old CPU ratio):

| Check (job) | Old | New, side job's ratios | New, ratios measured on main after the port |
|---|---|---|---|
| 3.14a-e differential | 16.3 h | 11.9 h | 13.3 h |
| 3.10b, 3.11a-c/f/g, 3.16a-c narrowing | 9.2 h | 6.1 h | 7.1 h |
| 3.15a/b state | 4.9 h | 3.1 h | 3.6 h |
| 3.4c / 3.16a speed | 0.9 h | 1.0 h | 1.1 h |
| 3.2-3.5, 3.9b, 3.12d games | 0.7 h | 0.5 h | 0.6 h |
| everything else | about 1 h | about 1 h | about 1 h |
| **Total** | **about 33 h** | **about 23.5 h** | **about 26.5 h** |

- **Measured CPU on main:** 7,351 CPU-seconds for the old answer key and 5,852 for the new one on the same jobs (-20%).
- **New/old ratio per job on main:** differential with guesses 0.74, plain differential 0.90, state 0.74, narrowing 0.77, games 0.81, 3.13c 0.93, speed 1.04-1.16.
- **Why the speed jobs are slightly slower:** a speed situation makes only about 12 copies of one snapshot. The template has to be proven first, and that only pays off after about 10 copies.
- **Why main's gains are a little smaller than the side job's:** probably the different mix and machine state (battery power, a fuller run). Old and new were queued alternately on one pool, so both saw the same machine.
- **The honest range is about 23.5 to 26.5 hours.** Both estimates are well below 33 hours.

**Clean-up:**
- The side job's worktrees were removed with `git worktree remove`: `.cache/worktrees/p3-refspeed`, its unchanged-baseline copy `p3-refspeed-old`, and its two port-check copies `p3-refspeed-port` and `p3-refspeed-portold`. The port-check copies held only copies of main's option A files, checked identical before removal.
- The cargo target folder `.cache/cargo-target-refspeed` was deleted.
- The branch `wip/phase-3-refspeed` is kept.
- The temporary copy of main before the port, `.cache/p3-port-old`, was deleted after the comparison.
- Nothing was committed.

**Development mismatches still open: 0.**

### After the stopped first formal run: the run can now pass, except for 3.7 (2026-12-16, in the main checkout, on mains power, battery 72% charging, thermal state "fair"; no timing measurement was taken: 3.7 was not run)

**Result in one line:** of the four causes that stopped formal run 1 (`runs/phase-3/formal-r1/`), two are fixed (3.20a, `reg`'s 3.8 tests), one is left to the independent reviewer (3.1c's record), and 3.7 is being decided with the user and was not touched. A new preflight gate now refuses a formal call in about 6 minutes if anything judged quickly would fail; today it refuses on 3.1c alone.

**What stopped formal run 1** (run seed 3960985067980846630, stopped by the orchestrator 50 minutes in):
- 3.20a failed: `calc/Cargo.lock` was not committed.
- 3.1c failed: the independent reviewer's record `calc/data/handler-review.json` does not exist yet.
- `reg` would fail: it held the three tests of 3.8 (the bot switch, U14), which the plan builds only after the formal pass.
- 3.7 missed F because the Mac heated up. Its conditions are being decided with the user, so nothing about 3.7 was changed or run here.

**What was done** (decisions.md, "Made during build", the three rows dated 2026-12-16 after the answer-key speed-up):
1. **3.20a: `calc/Cargo.lock` is committed**, alone, to `main` (commit 6d1d0ff, "Phase 3: commit calc/Cargo.lock (check 3.20a)"). That is all 3.20a asks: the lock file tracked in git and unchanged since the last commit, and `cargo build --release --locked` succeeding. The build hash is unchanged (it covers the file's contents, not its git state). Every other Phase 3 file stays uncommitted until the phase passes.
2. **The 3.8 tests run in 3.8, not in `reg`.** The plan switches the bot "after 3.1–3.21 have passed" and orders it last, so U14 is **not** built now.
   - `reg` inside `verify phase-3` now runs the whole fast suite with exactly the tests named `3.8 ...` left out (Node's `--test-skip-pattern=^3\.8 `). Today these are the three tests of `engine/test/calc_bot.test.js`; `reg`'s record lists them by name under `left_to_3_8`.
   - `verify phase-3-bot` (3.8) now runs those three tests and records them. U14 keeps them in 3.8's pass mark.
   - `verify fast` on its own, and Phases 1 and 2, still run every test. Nothing is loosened: the tests move to the check they belong to and must pass there.
3. **A preflight gate for formal calls** (`vespasian/verify/phase3.py`, `gate`).
   - Before the long run starts, a formal call runs every check that uses no seed and is judged in seconds to minutes, with its own formal code and pass mark: 3.20a-d, 3.0a, 3.0e, 3.1a-d, 3.4d, 3.5c, 3.5e, 3.10a, 3.11d, 3.13a, 3.13d, 3.15c, 3.17b, 3.17d, 3.17e, 3.19a-d and `reg`. A full call also checks the manifest's prerequisite: the installed Showdown equals the port list `calc/data/sources.json`, which `--write-manifest` requires after the run.
   - If any item fails, the call is refused (exit 2) and the message names each failing item with a short reason. The build hash, the planted addon, fresh seeds (3.0b) and attempts left were already refused before this.
   - The gate records no formal result and no attempt, and uses no seed. It writes `runs/phase-3/preflight/preflight.json`. A formal `--only` call gates only its own listed checks.
   - Not in the gate: 3.7 and 3.18 (a timed measurement and the check it decides), every seeded check, and the call-wide summaries (3.0b-d, 3.21).
   - `verify phase-3 --preflight` runs the gate alone.
   - No pass mark changed: the gate runs the same checks early, and the formal call still runs them all again.

**Tests** (`tests/phase3/test_verify_phase3.py`, 5 new, all passing): the 3.8 tests are exactly the tests of `calc_bot.test.js` and no other file's; `reg` passes the skip pattern while `verify fast` does not, and every other suite is unchanged; the gate holds no timed or seeded check and refuses to hand out a seed; the gate names each failing item and writes its file; a formal call with a failing gate is refused before anything is written or any attempt recorded, `--preflight` returns the gate's result, and `--preflight --dev` is refused.

**Measured:**
- **`verify phase-3 --preflight`** (formal marks, 366 s): 25 of 27 items pass. Among them: 3.20a now passes; the manifest prerequisite passes (installed Showdown 24c80eef equals the port list, 30 files, 0 differing). It fails on:
  - **3.1c:** "no review record calc/data/handler-review.json". It needs the independent reviewer agent.
  - **`reg`:** 258.9 s, within its 5-minute target. pytest 233 passed (the Cargo.lock test now passes); cargo passes; Phase 0's script passes; Node 285 of 286, its one failure being the 3.1c review test. The three 3.8 tests were left out and listed.
- **`verify fast`, unfiltered** (270.0 s, target 300 s): pytest 233 passed; Node 284 of 288, the 4 failures being the three 3.8 tests (U14) and the 3.1c review test; Phase 0's script and cargo pass.
- **The 3.8 tests run alone** (`run_bot_tests`): 3 run, 3 fail, as expected before U14.

**Still needed before the formal run can pass:**
- 3.1c's review record, written by an independent reviewer agent.
- The decision on 3.7's conditions (with the user).
- **Attempts already recorded by formal run 1:** `runs/phase-3/attempts.json` holds unclassified failures for 3.20a, 3.1c, 3.7 and 3.18 (run seed 3960985067980846630). Under [A1] each counts as one used attempt until the independent reviewer classifies it (`phase3.classify`).

**Development mismatches still open: 0.**

### 3.7 now starts cool, and F = 800 is read from the settings file everywhere (2026-12-16, in the main checkout, on mains power, battery 81-86% charging, thermal state "nominal" at the start and "fair" after the fast suite; no timing measurement was taken: 3.7 was not run)

**Result in one line:** a formal `verify phase-3` call now waits before 3.7 until the Mac is cool (battery not charging, thermal state 'nominal'), then starts 3.7 at once and writes down the conditions it started under. Nothing else about 3.7 changed. Every place that uses F reads 800 from `vespasian/config.py`.

**Why:** the user lowered the speed floor F from 978 to 800, on the condition that 3.7 is measured starting cool (decisions.md, "Speed floor F lowered to 800, measured cool"). Formal run 1's 3.7 started while the battery was charging, and the Mac heated up within 2 minutes. The same code passed on a cool Mac that morning.

**What was built** (`vespasian/verify/phase3.py`):
- **The wait.** In a formal call, just before 3.7, the command reads power and heat every 60 seconds, with no time limit, until both of these hold:
  - the battery is **not charging**: `pmset -g batt` says "discharging" (on battery), "charged", "AC attached; not charging", or the Mac has no battery. "charging" and "finishing charge" count as charging, so it waits. If the line can't be read, it also waits.
  - the macOS thermal state is **'nominal'**: the same reading `vespasian/envlog.py` records for every timed run (`snapshot()["thermal_state"]`).
  Then 3.7 starts at once. A failed reading never crashes the call: it counts as "not yet", and the next reading comes a minute later.
- **Watching the wait.** Every reading adds a line to `runs/phase-3/progress.jsonl` under the check name `3.7:cool-wait`. The line has the usual fields (`done` is 0 while waiting and 1 when the conditions are met) plus what was read: battery state and percent, thermal state, what is not met yet, and seconds waited. The call's own heartbeat line still comes every 60 seconds, and the 4-hourly progress review still runs, so a long wait is visible.
- **What is recorded.** `verify.json` gets `checks["3.7"]["start_conditions"]`. It holds: `met` (always true when 3.7 starts in a formal call), the rule, seconds waited, number of readings, the full reading at the start (the `pmset -g batt` text, battery state, mains power or not, thermal state, low power mode), the first reading, and, for information only, any other process using more than one core at that moment (Phase 0's contamination rule). 3.7's own `started` time and `seconds` begin after the wait, so the wait is not part of the measured run.
- **The quiet marker.** While 3.7 waits and while it runs, the file `runs/QUIET-3.7` exists (JSON: process id, start time, run seed, reason), so parallel build work (the Phase 4 worktree) can pause.
  - It is removed as soon as 3.7's result is recorded, before 3.18 runs.
  - It is also removed if 3.7 errors, on Ctrl-C, or when the process is stopped with SIGTERM. For that time a SIGTERM is turned into a normal exit, so the throughput run's own cleanup of its workers also runs.
  - Only a SIGKILL can leave it behind. A watcher can spot that: the process id in the file is no longer running.
- **Only formal calls wait.** A development call (`--dev`) never waits and never makes the marker; it is never a formal result.
- **F = 800 from the settings file.**
  - The 3.7 check title is now built from `FROZEN["f"]`, `FROZEN["workers"]` and the threshold's minutes: "Uncached facts throughput >= F = 800 decisions/s, 8 workers, 10 minutes, started cool".
  - The pass mark (`thresholds3.py`) and `throughput.py` already read `FROZEN["f"]`. The tests check 800 against `FROZEN["f"]`.
  - The only 978 left in code is Phase 0's own record of what it fixed (`tools/phase0/verify_phase0.py`). That is history and stays.
  - This report's goal text and its 3.0a and 3.7 rows now say 800. The earlier unit logs above keep 978, the floor at the time.

**Decisions made here** (clear-cut; logged in decisions.md, "Made during build", row "Phase 3 verify: 3.7 waits to start cool"):
- "finishing charge" counts as charging.
- A battery line that can't be read means wait.
- Only formal calls wait.
- Other heavy processes are recorded, not waited on. The user's rule pauses our own build work through the marker. Waiting on every process above one core, macOS's own included, could block forever with nobody watching.
- The marker is removed on SIGTERM.

**Tests** (`tests/phase3/test_verify_phase3.py`, 7 new, all passing, all with fake readings):
- the `pmset` battery line read for charging, finishing charge, not charging, charged, on battery, no battery and unreadable;
- the rule needs both "not charging" and "nominal";
- the wait polls every 60 s until the conditions are met, survives a failed reading, and writes one progress line per reading with every field 3.0c needs;
- the marker exists only inside its block and is removed after an error;
- a formal `--only 3.18,3.7` call reads three times, starts 3.7 only after the third (cool) reading, has the marker during 3.7 but not during 3.18, and records the start conditions in `verify.json`;
- a dev call never reads or waits;
- the 3.7 title and pass mark carry F from the settings file.

**Measured:**
- `pytest tests/phase3/test_verify_phase3.py`: 25 passed.
- **`verify fast`, unfiltered** (260.9 s, target 300 s): pytest **240 passed** (233 before, plus 7 new). Phase 0's script and cargo pass. Node 285 of 288. The 3 failures are exactly the three 3.8 tests of `engine/test/calc_bot.test.js`: they wait for U14, and `reg` inside `verify phase-3` leaves them to 3.8. The 3.1c review test now passes. So the fast suite is green for everything the formal call runs.
- A live reading right after the fast suite: battery "charging" at 86%, thermal state "fair". A formal call started at that moment would have waited before 3.7, as intended.

**For the formal run:** nothing else to do. Start `verify phase-3` as before. It pauses before 3.7 until the Mac is cool, and logs why while it waits. If the battery keeps charging, the wait lasts that long (no time limit, by design). It ends by itself when the battery shows "charged" or "not charging" and the thermal state is 'nominal'.

### Formal run 2: causes of the 3.2 mismatches and errors, and their fixes (2026-12-16, in the main checkout, on mains power, battery 80-82%, "AC attached; not charging", no thermal or performance warning recorded; no timing measurement was taken)

**Result in one line:** the 7 mismatches and the errors of formal run 2's real-game check (3.2) have **3 distinct causes**. Two were real calculator bugs (Heal Block; a hit between the player's own Pokémon beside a disguised Zoroark-Hisui). One was a bug in the answer key's speed reader, not in the calculator (a tie between two Unaware Pokémon). All three are fixed. **All 7 affected batches, re-run alone on their formal seeds, now show 0 mismatches and 0 errors.**

**Which batches were affected** (from `runs/phase-3/progress.jsonl`, run seed 3573062124310063491). Each was re-run alone with the old code first, to see every problem, then with the fixes. Outputs are in `runs/phase-3/r2-repro/` (before) and `runs/phase-3/r2-repro/after/` (after).

| Batch | Seed | Formal run 2 | Cause | After the fixes |
|---|---|---|---|---|
| 3.2/b0/s1 | 1078490747 | 21 errors | 2 (game cg16: Clefable vs Clefable, both Unaware) | 0 mismatches, 0 errors |
| 3.2/b2/s5 | 2212249900 | 2 mismatches | 1 (game cg8 turn 2: Toxapex's Recover after Psychic Noise) | 0, 0 |
| 3.2/b2/s6 | 1956600429 | 11 errors | 2 (game cg23) | 0, 0 |
| 3.2/b3/s4 | 2170287255 | 8 errors | 2 (game cg40) | 0, 0 |
| 3.2/b3/s7 | 3728801050 | 1 error | 2 (game cg7, team-preview what-if: the Clefable pair) | 0, 0 |
| 3.2/b4/s4 | 2952512504 | 2 mismatches, 7 errors | 3 (game cg36 turns 6-7) and 2 (game cg37) | 0, 0 |
| 3.2/b4/s6 | 1237957014 | 1 error | 2 (game cg14, team-preview what-if) | 0, 0 |

Every after-run passed its whole batch: attacks, values after the damage step, accuracy, ranges, speed and order, KO flags and the what-if facts. Build `800f1b8f9afd...`. Each batch: 50 games, 2,450 to 2,985 attacks compared.

**Cause 1: Heal Block was missing from the calculator.** (A calculator bug.)
- *What happened.* Psychic Noise puts Heal Block on its target. Showdown then refuses any move with the "heal" flag. That covers Recover and Roost, and also damaging moves like Drain Punch, Giga Drain and Horn Leech. Showdown said Recover "cannot be used"; the calculator said "does no damage". With a draining move, the calculator would have given damage numbers for a move that cannot be used.
- *Why.* The list of every Showdown rule that can change a fact (the handler table) is built from the moves, abilities and items in the Champions data. Heal Block's rule is stored inside the Heal Block move, and that move is not in the Champions data. So the table never listed it, even though Psychic Noise, which is in the data, causes it.
- *Fix.* The generator now also collects every condition that an in-format move, ability or item can give: their data fields, and calls like `addVolatile('...')` in their code and in Showdown's simulator code. It adds the owner's rule to the table. That adds exactly one row, `move:healblock`. Its rule is ported exactly from Showdown (`calc/core/src/handlers/moves.rs`, `modify_move_event`).
- *Order.* Three scenarios were written first: `heal_block_recover`, `heal_block_drain_punch` and `heal_block_other` (in `calc/scenarios/stat_dependent/`). The first two failed before the port (Drain Punch: the calculator gave 16 damage values where Showdown says "cannot") and pass after it. The differential generator now places Heal Block too, so 3.14b can reach the new row.
- *Why the development runs never saw it.* The scenarios and the generated situations are built from the handler table, so a missing row was invisible to both. In real games it needs Psychic Noise, then a heal-flag move by the same Pokémon within 2 turns. That is rare.
- *New test of the whole class* (`engine/test/calc_r2_causes.test.js`): an independent, wider scan of Showdown's code finds every out-of-format condition that an in-format entry gives or names. Each one must be a row, or appear on a short reviewed list of names that are only tested, copied or removed, never added (for example Court Change swapping the Pledge conditions).

**Cause 2: the answer key's speed reader treated a tie as an error.** (Not a calculator bug; the calculator's speeds were right.)
- *What happened.* When two Pokémon with Unaware and the same Speed are on the field, Showdown runs both Unaware rules every time it reads a Speed, and breaks their tie by drawing a random number. The answer key's damage part already handled such ties: it tries every order, and requires all orders to agree. That is how decisions.md rows "Phase 3 3.13c" say it must work. The speed part was missed. It counted the draw as "Showdown used randomness" and threw an error: "reference speed: N random draws while reading speeds". In each case this happened either on the real battle (check 3.4a) or on a what-if copy (3.9b).
- *Fix.* `engine/src/reference/speed.js` now reads every Speed through the same walk as the damage part (`walkDraws`, moved out of `Reference._walk` unchanged). Each tie order runs on its own fresh copy. Every order must give the same number, or the answer key throws. This adds a requirement; it removes none.
- *Why the development runs never saw it.* It needs two Unaware Pokémon with exactly equal Speed on the field at once: a Clefable mirror with the same Speed spread. The what-if checks make it more likely, because they put every possible lead pair on the field at team preview. Development runs played far fewer games.
- *New tests.* A test builds two Unaware Clefable of equal Speed: the old reader drew 1 random number there; the new one agrees with the calculator. A test also replays the real game (seed 1078490747, game cg16). A named speed scenario, `speed_tie_unaware_handlers`, joins 3.4d.

**Cause 3: a hit on your own partner, beside a disguised Zoroark-Hisui.** (A calculator bug, in a rule chosen during the build.)
- *What happened.* In game cg36, Zoroark-Hisui was disguised as Alakazam. The real Alakazam had fainted in the other slot. The player sees "Alakazam" in both slots, one alive and one fainted. The state reader can show one entry only, so its input held one live "Alakazam" in both slots. Then Milotic's Icy Wind and Primarina's Hyper Voice were asked against their own partner. The calculator counted two foes standing and applied the 0.75x spread cut. Showdown, with only one foe standing, does not (for example 8 instead of 10, 23 instead of 31).
- *Why.* A choice made during the build (U4) said a hit between the player's own Pokémon is not touched by a possible disguise, so those hits were still computed. That is wrong. The other side can change such a hit in two ways. One is how many foes are standing (spread moves). The other is the foes' abilities and items (Fairy Aura, the Ruin abilities, Cloud Nine, Unnerve). A disguise shows the imitated Pokémon's ability and item.
- *Fix* (`calc/core/src/damage.rs`). While the opponent may hold a disguised Pokémon, every damage answer is now "not computed" with the Illusion cause, including hits between your own Pokémon.
- *What this costs.* The facts the model sees do not change at all: the production fact path never asks for a hit between your own Pokémon, and it already marks every fact while the opponent may be disguised. Only the real-game comparison loses those hits. They count as Illusion-only, which is outside the 1% cap (user decision "C12 Illusion outside the 1% cap"). The 7 after-runs show the Illusion-only share at 45 to 79 attacks per 50 games, and the share that counts toward the cap at 0 to 0.098%.
- *Test change.* The U4 test that required such a hit to be computed now requires it to be marked. It still compares the hit exactly with Showdown, with the flag cleared. That keeps its exactness check, and adds one.
- *Why the development runs never saw it.* It needs Zoroark-Hisui disguised as a Pokémon that is also on the field and fainted, plus a spread move aimed at the player's own partner. A real-game test of this game is in `engine/test/calc_r2_causes.test.js`.
- *Known limit, unchanged.* The state reader still cannot show two entries with the same name. Every fact it could affect is now marked.

**Checks after the fixes** (addon rebuilt: production build `800f1b8f9afd...`, planted build `4831d9b82737...`; `calc_gen check`: every generated file up to date):

*Development call, seed 1800.* Command: `python -m vespasian.verify phase-3 --dev --seed 1800 --only <every check except 3.7, 3.8 and exit>`. Seeds 1800-1802 are registered. Log: `runs/phase-3/r2-repro/dev/verify-dev-1800.log`; it ran 16:57 to 17:34.
- **69 pass, 4 fail, 0 errors.** Every comparison shows 0 mismatches. Examples:
  - 3.2a: 4,045 real-game attacks, 81 games.
  - 3.14a: 14,208 of 15,000 generated situations compared.
  - 3.14b: the new Heal Block row was active in 52 situations against the scaled mark of 6 (Throat Chop: 58).
  - 3.4c, 3.4d, 3.9a, 3.9b, 3.13c and 3.15a all pass.
- The 4 failures, none of them new:
  - **3.1c:** the review fingerprint (above).
  - **`reg`:** only that same 3.1c test.
  - **3.18:** it decides from 3.7, which a call without 3.7 cannot give.
  - **3.2d:** a dev-size coverage count. In 81 games, Basculegion-F, Indeedee-F and Tyranitar never attacked or were hit. The formal run adds batches until every pool entry appears.

*Fast suite.* `python -m vespasian.verify fast`, on its own, on mains power, "AC attached; not charging", 80%. Copy: `runs/phase-3/r2-repro/fast.json`.
- pytest: 240 passed. Phase 0's script and cargo pass.
- Node: 289 of 293. The 4 failures are the three 3.8 tests (they wait for U14; `reg` leaves them to 3.8) and the 3.1c review test.
- Time: 372 s, against 277 s at seed 1740's call. Other work was running on the Mac (load average about 7). pytest, which this job did not touch, slowed by the same share as Node. The new test file adds about 3 s.

**One item for the orchestrator: check 3.1c needs its independent review re-run.** 3.1c's reviewer file (`calc/data/handler-review.json`) is tied to the exact handler table by a fingerprint (sha256). The table has gained one row, `move:healblock`, so the fingerprint no longer matches, and 3.1c and the test `3.1c the independent review confirms every not-affecting row of the current table` now fail for that reason alone. Nothing the reviewer judged has changed:
- Removing the Heal Block row from today's table gives back exactly the reviewed fingerprint (`5e55cf47...`).
- The not-affecting rows are the same 16, and `handler-status.json` is untouched.

I did not edit the reviewer's file myself, because that would replace an independent confirmation with mine. The reviewer step must confirm the same 16 rows against the new table (`d8e5af3b...`) before the preflight gate passes.

### The bug hunt and the clean formal run's rules (2026-12-16)

**The user's decision** (decisions.md, "Open" table, rows "Phase 3 bug hunt before the clean formal run" and "Phase 3 clean formal run: ..."): "Yes, set it up that way but the final formal run can just be 2M instead of 5M". So instead of more full formal calls, the checks run as a long bug hunt first; fixes land into it while it runs; then one clean formal call runs, with a smaller differential count.

**What was built** (nothing was committed; the hunt was not started):

1. **The bug hunt**, `python -m vespasian.verify phase-3 --hunt` (`vespasian/verify/hunt.py`). In plain words:
   - It runs the checks in "slices", one after another, round and round, until it is stopped. A slice is one kind of run (for example 100,000 generated damage situations, or 400 real games) plus every check that reads it. Each slice gets its own new seed, written to `runs/phase-3/seeds-hunt.jsonl` before it is used. It uses 8 processes, like the formal call.
   - Every check is in it except 3.7 (the timed run), 3.8 (the bot), 3.18 (decided by 3.7) and `exit`. Checks whose answer never changes for the same build (the scenario suite, the Rust hygiene checks, the fast tests, and so on) run once per build.
   - Each slice is its own fresh process, so it always runs the code on disk at its start. At the start it computes the build hash from disk and reads the addon's built-in hash; if they differ, the slice is thrown away ("discarded") at once. It also records a hash of all the verification code, so a fix to the answer key or a harness also counts as a new build.
   - Every problem (a mismatch, an error, a cap over its limit, a crash, a failed check) is saved in full in `runs/phase-3/hunt/problems.jsonl`, with a "cause signature" (the check, the kind, the move/item/ability/field, and the message with numbers taken out) so repeats of the same bug group together.
   - `runs/phase-3/hunt/status.json`, written every minute, shows the current build; per check, how many situations ran and how many problems were found on the latest build; how many situations in a row on the latest build had no problem; every signature with when it was first and last seen, how often and on which builds; and which signatures were seen on the latest build. It also projects 3.14b's per-row counts to the clean run's 2,000,000 situations and warns about rows projected below 2,000.
   - The hunt waits before each slice while `runs/phase-3/hunt/PAUSE` exists (also while `runs/QUIET-3.7` exists). Its process id is in `runs/phase-3/hunt/pid`. Stopping it (SIGTERM or Ctrl-C) stops the running slice cleanly: its harnesses end at their next progress update, and everything they found so far is saved.
   - It ends when 1,000,000 situations in a row on the latest build, across every check, show no problem, and every check has run a full slice on that build (status.json: `end_condition_met`).
2. **The landing tool**, `python -m vespasian.verify.hunt_land <worktree>` (`vespasian/verify/hunt_land.py`). It pauses the hunt, waits up to 10 minutes for the running slice (then stops it and marks it discarded), copies the worktree's change into main's working tree (nothing is staged or committed), builds both addons to a side path and moves each into place in one step, runs a smoke check of about 40 seconds, and lifts the pause. If the build or the smoke check fails, every changed file and both addons are put back as they were, and then the pause is lifted.
3. **The clean formal call's rules** (`vespasian/verify/phase3.py`, `vespasian/verify/checkpoint.py`):
   - A failure stops the call at the **next 100,000-situation checkpoint**, not at once, so a few more problems are collected first. A capped number (3.12d's share of 'not computed' facts) stops it only when it is **more than 1.5 times its cap** at a checkpoint. A check that only fell short because its run was cut off is marked "stopped": not a pass, not a fail, and not an attempt.
   - **3.7 runs once, at the end**, only if every other check of the call passed and the build has not changed, after the cool start. 3.18 follows it; the call's summaries come last.
   - 3.14a's formal count is now **2,000,000** (`vespasian/verify/thresholds3.py`, its test, the plan and this report). Nothing else was loosened.
   - **Everything is kept**: every job's full output is saved as `<run folder>/jobs/<job>.json`, the merged example lists keep up to 10,000 examples each (were 20-50), and all of it is saved when the call is stopped by SIGTERM.
4. **An earlier rule was removed.** A previous agent had added "stop at the first mismatch" to the progress writers (`engine/src/calc/progress.js`, `vespasian/calc/progress.py`, `vespasian/bench/throughput.py` and the harnesses). It was never switched on in `verify phase-3`, and it contradicted the user's checkpoint rule. A harness now stops only when a stop file appears (written by the checkpoint stop or by SIGTERM).

**Tests written first, then the code** (all pass):
- `tests/phase3/test_checkpoint.py` (6): no failure never stops; a mismatch stops at the next checkpoint, not at once; lines from other runs are ignored; a failed check arms the stop; a cap stops only above 1.5 times, at a checkpoint; problems are split into examples, errors, caps and plain failures, and grouped by signature.
- `tests/phase3/test_clean_run.py` (12): 3.7 runs once at the end with 3.18 after it; 3.7 does not run if any earlier check failed, or on a changed build; a failure stops the call at the next checkpoint and the remaining checks are "not run"; a check on a cut-off run is "stopped" unless it shows a real problem; a job's stop file and full output; merging keeps every example; both progress writers stop on the stop file only; the old rule is gone; SIGTERM stops a call and keeps its output.
- `tests/phase3/test_hunt.py` (10): fake slices (a small script) run round-robin on fresh registered seeds; problems are saved with signatures and reset the clean run; crashed and discarded slices; once-per-build checks; PAUSE is honoured; status.json's clean run, end condition and 3.14b projection; a slice on a mismatched addon is discarded; SIGTERM stops the hunt and its slice cleanly; the code hash.
- `tests/phase3/test_hunt_land.py` (8): a landing applies the change (main's own uncommitted work untouched), swaps both addons and lifts the pause; a failed build or smoke check restores everything; a change that does not apply changes nothing; a running slice is waited for; one still running after the wait is stopped and discarded; a pause set by hand stays; two landings never overlap.

**Real checks of the new code** (small, not part of a hunt; their seeds are registered in `seeds-hunt.jsonl`; output in `runs/phase-3/hunt-codecheck/`):
- One real diff slice (2,000 situations) and one real games slice (16 games, 851 attacks): every check passed or recorded its slice counts; every job's output was saved.
- A real diff slice stopped with SIGTERM after 25 seconds: it ended 2 seconds later, saved 3,855 situations' results from all 8 jobs, and marked the rest of its checks "not run".
- The landing smoke check on the current build: passed in 38 seconds.
- A staged build of both addons: the embedded hashes matched (`800f1b8f9afd...`, planted `4831d9b82737...`); the addons in place were not touched.

**Fast suite** (`python -m vespasian.verify fast`, 285 s): pytest 276 passed (36 of them new); Phase 0's script and cargo pass; Node 289 of 293. The 4 Node failures are the same as before this change: the three 3.8 tests (they wait for the bot; `reg` leaves them to 3.8) and the 3.1c review test (the reviewer step must re-confirm the table with the Heal Block row; see above). The affected Node test files (differential, games, reference, row focus) pass on their own: 24 of 24.

**A risk to watch (not changed):** at 2,000,000 situations, 3.14b's mark of 2,000 per ported row is tight for the rarest rows. In two development runs, Growth (the rarest) was active 17-18 times per 15,000 situations, which projects to about 2,270-2,400 at 2,000,000 (about 1.15 times the mark; at 5,000,000 it was about 2.9 times). The hunt's status.json will show the projection from much larger counts. If rows show up below about 1.25 times the mark, the fix is to raise the generator's row-focus share before the clean run, not to change the mark.

### Bug hunt

The hunt started at 18:20 (local time) on 2026-12-16 with run seed 4867328699776601549 (`runs/phase-3/hunt/`). Each round below lists what was found, its cause and its fix. Fixes are made in `.cache/worktrees/p3-hunt-fix` (branch `wip/phase-3-hunt-fix`) and landed with `python -m vespasian.verify.hunt_land`.

**Round 1 (2026-12-16, on mains power; no timing measurement taken).**
- *3.1c "the review is of table 5e55..., not the current table d8e5..."* (first slice, `unseeded`): seen only on the build before 18:21, when the reviewer's record (`calc/data/handler-review.json`) had not yet been redone for the current handler table. The record was redone at 18:21 by the readiness work, which started a new build; that slice was discarded because the build changed under it. On the current tree 3.1c's review check reports no problem. Nothing to fix.
- *Not a fact bug, but a slow slice:* the first `diff` slice put all 25,000 "compare every guess" situations of 3.14d on 2 of its 8 processes. Those situations run at about 0.7-1 per second each (every one compares 10-20 spread guesses against the answer key), so those 2 processes would have needed about 4-5 hours while the other 6 finished in about 25 minutes and then sat idle. **Fix:** the same number of all-guess situations is now spread evenly over every chunk (`phase3.spread_guesses`, for 3.14d and 3.16a's speed guesses alike); the counts and marks are unchanged. Test written first: `tests/phase3/test_guess_spread.py` (8 cases, failed before the change, pass after). Development check in the worktree on 2 processes: 2,000 diff situations with 300 all-guess ones (4,167 guesses compared) and 2,000 speed situations with 300 all-guess ones (27,536 compared), 0 mismatches, 0 errors. Landed at 19:00 (`runs/phase-3/hunt/landings/20261216T185822`); the running diff slice was stopped and discarded by the landing (0 problems in it up to then: about 72,000 situations and 2,100 all-guess situations compared, 0 mismatches, 0 errors), and the smoke check passed. Logged in decisions.md ("Made during build", row "Phase 3 bug hunt: the all-guess situations spread over every chunk"). This also balances the clean formal call, whose first 10 chunks of 50,000 would otherwise all have been all-guess chunks.
- *End of round 1 (19:58, 90 minutes after it began):* no problem on the latest build (`800f1b8f9afd.c3f073f521ba`): 7 slices (facts, games, viewpairs, speeddiff, pairs, narrow, planted), 131,345 situations in a row with no problem, 0 problems on any build except the one stale 3.1c record above. 34 of the 72 hunted checks have had a full slice on this build; the other 38 (the once-per-build `unseeded` and `reg` slices, which must run again because the landing made a new build, plus diff, state, statecheck, reference, purity, processes and determinism) come next in the cycle. The speeddiff slice confirmed the spread: 2,500 all-guess situations on each of the 8 processes, all at the same speed.

**Round 2 (2026-12-16, 19:58-21:45; no timing measurement taken).**
- *Before the problem:* on build `800f1b8f9afd.c3f073f521ba` the cycle went on with no problem: state (8,000 decision points), statecheck, reference (20,000 checks), purity (500), processes (1,000), determinism (50,000), the once-per-build `unseeded` slice (3,650, including 3.1c's review check, which now passes on this build) and `reg` (the fast test suite, passed). The streak reached 224,495 situations with no problem, and 67 of the 72 hunted checks had had a full slice.
- *3.14a error "Cannot read properties of undefined (reading 'set')"* (diff slice `20261216T205312-diff-1`, seed 3312909329, situation 12871; seen in its progress lines at about 21:00, then reproduced alone in a few seconds). The situation: Maushold uses Beat Up, hit 4 of 4, into a Ceruledge behind a Substitute. The error was thrown inside Showdown's own Beat Up code, run by the reference (the answer key), because no ally was left to make the hit. **Cause, checked against the pinned Showdown source:** Beat Up keeps a list of the Pokémon that take part, one per hit. For hit k, Showdown has already taken k-1 of them off the list before the hit starts, and a Substitute works out the hit with Showdown's own damage function (taking Pokémon number k off the list). Nothing else works out that hit's damage, so hit k always comes from Pokémon number k. The reference did two things in the wrong order. It ran the Substitute's step first, which took the first Pokémon off the list. Only after that did it take off the earlier hits' Pokémon, and then it worked out the value itself. So the value for hit k used Pokémon number k+1: a power Showdown never uses for that hit. On the last hit, no Pokémon was left. The calculator had marked every "Beat Up into a Substitute" as 'not computed', with a cause that described this reference quirk ("Substitute's own damage roll uses up one more ally"), so no comparison had ever been made on it. That is why it showed up as an error and not as a mismatch. **Fix:** the reference now does these steps in Showdown's order (the hit number and the earlier hits' Pokémon are set before the move's own TryHit and the TryPrimaryHit step), and the value uses the same Pokémon as the Substitute's own calculation, because it is the same hit. The calculator's 'not computed' cause for Beat Up into a Substitute is removed, because it was never Showdown's behaviour. Beat Up into a Substitute is now computed like any other Beat Up hit, and hits that come from the bench keep their own cause. Every existing scenario's stored values are unchanged (`calc_scenarios check`). Tests written first: `engine/test/calc_hunt2.test.js` (3 cases, all 3 failed before the fix and pass after it), plus two new named scenarios, `found_hunt2_beat_up_substitute_hit1` and `_hit2` (3.1a keeps them). Checks in the worktree (2 processes): the related engine test files (28 tests), the Rust tests, `calc_gen check`, the planted-errors test (3.13b, 3 tests), and a sweep of Beat Up into a Substitute or not: user and ally statuses, both attacker slots, both targets, every hit, two kinds of bench (160 compared and equal, 64 'not computed' for the bench order, 0 errors). Two differential runs: the failing chunk's first 400 situations again, all of them all-guess (378 compared, 5,768 guesses compared, 0 mismatches, 0 errors), and 2,000 situations on a new registered dev seed 1770808166, 300 of them all-guess (1,896 compared, 4,244 guesses, 0 mismatches, 0 errors). Landed at 21:44 (`runs/phase-3/hunt/landings/20261216T213245`); the smoke check passed. The diff slice was stopped and discarded by the landing after the 10-minute wait. Up to then it had covered 31,864 situations with 0 mismatches and only this 1 error. Logged in decisions.md ("Made during build", row "Phase 3 bug hunt: Beat Up into a Substitute"; the row "Phase 3 moves 'not computed' causes" no longer lists it).
- *End of round 2 (21:45):* the landing started a new build, `7582855b7a9f.5b4941c8d1e8`. The streak starts again at 0 on it, and no check has had a full slice on it yet. The hunt resumed at once with the `facts` slice.

**Round 3 (2026-12-16, 21:45-23:16; on mains power, AC attached and not charging; no timing measurement taken).**
- *No problem found.* On build `7582855b7a9f.5b4941c8d1e8` (the one with the Beat Up fix) the hunt ran 14 slices in 90 minutes: facts, games, viewpairs, speeddiff, pairs, narrow, planted, state, statecheck, reference, purity, processes, determinism and the once-per-build `unseeded` slice. 224,878 situations in a row, 0 mismatches, 0 errors, 0 problems; no signature was seen on this build, so nothing needed a fix this round. The hunt process was alive the whole time and no job crashed.
- *End of round 3 (23:16):* the streak on the latest build is 224,878 of the 1,000,000 needed. 66 of the 72 hunted checks have had a full slice on this build. The other 6 are the differential checks 3.14a-3.14e (the `diff` slice, which is where round 2's Beat Up problem was found, so it is the important one to see again on the fixed build) and the fast test suite (`reg`, running at 23:13). Both come next in the cycle.

**Round 4 (2026-12-16 23:17 to 2026-12-17 00:47; on mains power, AC attached and not charging; no timing measurement taken).**
- *No problem found.* Still on build `7582855b7a9f.5b4941c8d1e8`. The hunt ran the fast test suite (`reg`, passed), then the `diff` slice (100,000 differential situations on seed 1659535245, 53 minutes: 94,467 compared, 5,533 'not computed', 0 mismatches, 0 errors; its 25,000 all-guess situations compared 359,587 guesses with 0 mismatches; 3.14a-3.14e all passed, and 3.14b's projection to the clean run's 2,000,000 situations has no handler row below its mark of 2,000, the lowest being Minus at about 2,780). This is the slice where round 2 found the Beat Up error, and it is clean on the fixed build. After it came facts, games (20,990), viewpairs, speeddiff (100,000) and pairs, and narrow was running at the end of the round. No new signature was seen, so nothing needed a fix. The hunt process was alive the whole time and no job crashed.
- *End of round 4 (00:47):* the streak on the latest build is 446,308 situations in a row with no problem, of the 1,000,000 needed. All 72 hunted checks have now had at least one full slice on this build, so the coverage part of the end condition is met; only the count remains.

**Round 5 (workflow round 7; 2026-12-17 00:48-02:19; on mains power, AC attached and not charging, battery 80%; no thermal warning recorded; no timing measurement taken).**
- *No problem found.* Still on build `7582855b7a9f.5b4941c8d1e8`. The hunt finished `narrow`, then ran planted (108), state (8,000 decision points), statecheck (10,000), reference (20,000), purity (500), processes (1,000), determinism (50,000), a second `diff` slice (100,000 differential situations on seed 2303473242, 44 minutes with the Phase 4 work running alongside: 94,551 compared, 5,449 'not computed', 0 mismatches, 0 errors; its 25,000 all-guess situations compared 362,162 guesses with 0 mismatches; 3.14a, 3.14c, 3.14d, 3.14e and 3.16a passed), facts (40), games (21,294) and viewpairs (200), and began `speeddiff`. Every job: 0 mismatches, 0 errors, 0 problems. No signature was seen on this build, so nothing needed a fix and nothing was landed.
- *End of round 5 (02:19):* the streak on the latest build is 667,590 situations in a row with no problem, of the 1,000,000 needed. All hunted checks have had at least one full slice on this build (coverage part of the end condition met). The hunt process (pid 81362) is healthy and running.

**Round 6 (workflow round 8; 2026-12-17 02:19-03:49; on mains power, battery 80%, AC attached and not charging; no thermal or performance warning recorded; no timing measurement taken).**
- *No problem found.* Still on build `7582855b7a9f.5b4941c8d1e8`. The hunt finished `speeddiff` (100,200), then ran pairs (200), narrow (about 10,000), planted (108), state (8,000 decision points), statecheck (10,000), reference (20,000), purity (500), processes (1,000) and determinism (50,000), all with 0 problems. At 03:14 it started a third `diff` slice (seed 511854981); at 03:49 that slice had done 43,251 of its 100,000 differential situations with 0 mismatches and 0 errors, and was still moving (checked at every poll). No new problem signature appeared on any build; the only two signatures ever seen (round 1's stale 3.1c record and round 2's Beat Up error) are both on older builds and were discarded or fixed.
- *End of round 6 (03:49, the 90-minute limit):* the streak on the latest build is 867,528 situations in a row with no problem, of the 1,000,000 needed (43 jobs on this build; 1,092,023 situations and 0 problems across all builds since the hunt began). Every hunted check has had at least one full slice on this build. When the running `diff` slice finishes cleanly (about 04:10), its 200,000 counted situations will take the streak past 1,000,000, which meets the end condition. The hunt process (pid 81362) is healthy and running; nothing needed fixing this round.

**Round 7 (workflow round 9; 2026-12-17 03:50, ended early by the workflow; on mains power, battery 80%, AC attached and not charging; no timing measurement taken).**
- *No problem found.* Still on build `7582855b7a9f.5b4941c8d1e8`. The third `diff` slice (seed 511854981) was still running with 0 mismatches and 0 errors in every progress line. No signature was seen on this build, so nothing needed a fix and nothing was landed.
- *End of round 7 (03:50):* the streak is still 867,528 situations in a row with no problem, of the 1,000,000 needed, and every hunted check has had at least one full slice on this build. The end condition is not yet met; it will be once the running `diff` slice finishes cleanly. The hunt process (pid 81362) is alive.

**End of the hunt (2026-12-17 04:12; on mains power, battery 80%, "AC attached; not charging"; no thermal or performance warning recorded; no timing measurement taken).**
- *The quiet condition was met at 04:09:50,* when the `speeddiff` slice `20261217T040301-speeddiff-4` finished: 1,089,102 situations in a row on build `7582855b7a9f.5b4941c8d1e8` with no problem, and all 72 hunted checks had run at least one full slice on that build. (A correction to round 6's note: the third `diff` slice counted 100,000 situations, not 200,000, so it took the streak to 967,528, not past 1,000,000; the next four slices, facts, games, viewpairs and speeddiff, took it past the mark.) `runs/phase-3/hunt/status.json` said so itself: `end_condition_met: true`, `every_check_full_slice: true`, no check missing, 0 problems on the latest build, no signature seen on it.
- *How it was stopped:* at 04:12 the hunt's own process (pid 81362) was sent the normal stop signal (SIGTERM); nothing else was signalled. It stopped its running slice (`20261217T041000-narrow-4`, seed 497174408) cleanly: that slice had done 1,108 situations with 0 problems, and they are saved and counted. The hunt wrote "hunt stopped after 69 jobs" to `hunt.log`, wrote its last `status.json` and removed its pid file. Afterwards no process of the hunt was left: not the hunt, not its `uv run` wrapper (pid 81360), not the slice (pid 19701) and not any of its 8 harness processes. No `PAUSE` file was left behind. The Phase 4 worktree's processes were not touched.
- *The hunt-fix worktree* (`.cache/worktrees/p3-hunt-fix`) was removed with `git worktree remove`; its branch `wip/phase-3-hunt-fix` is kept (it points at the snapshot commit 933c4ea). Before removing it, each of its 7 changed files was checked byte for byte against main's working tree: all 7 are the same, so every fix is in main (still uncommitted, as the plan asks). Its development-run outputs (`hunt2-dev`, `devcheck-spread`) were copied first to `runs/phase-3/worktrees/p3-hunt-fix/`, like the earlier worktrees. Its one development seed (1770808166) is already in `runs/phase-3/seeds-dev.jsonl`.

**Hunt summary.**
- *Length:* from 2026-12-16 18:20 to 2026-12-17 04:12 (about 9 hours 52 minutes), run seed 4867328699776601549, 8 processes, with the Phase 4 work running alongside. 69 slices (jobs): 65 finished, 1 stopped at the end, 3 thrown away (discarded) because the build changed under them, 0 crashed. 1,314,905 situations on all builds, **0 problems counted on any build.** Every slice's seed is in `runs/phase-3/seeds-hunt.jsonl` (382 entries).
- *Builds* (a build is "addon hash . code hash"; the addon is the compiled Rust calculator):
  1. `800f1b8f9afd.d7309f4fac52`: the build the hunt started on (18:20). One slice ran on it and was discarded.
  2. `800f1b8f9afd.837b81f2e18a` (18:21): the readiness work redid the reviewer's record for 3.1c (`calc/data/handler-review.json`). No code fix; same addon.
  3. `800f1b8f9afd.c3f073f521ba` (19:00): landing 1, the all-guess spread. Python only; same addon.
  4. `7582855b7a9f.5b4941c8d1e8` (21:44): landing 2, the Beat Up into a Substitute fix. New addon. This is the final build, the one the clean formal run must use.
- *Every signature (cause group) the hunt ever saw* (only these two, both on older builds; neither was seen on the final build):

  | Signature | Check | What was seen | Build | Cause | Fix | Result |
  |---|---|---|---|---|---|---|
  | `482d3d2efe6a` | 3.1c | "check failed: see measured" (the review was of an older handler table) | `800f1b8f9afd.d7309f4fac52` | The reviewer's record had not yet been redone for the current handler table when the hunt started. | None needed in code: the readiness work redid the record at 18:21 (build 2). | The slice was discarded (build changed under it), so it never counted. 3.1c passed on builds 3 and 4. |
  | `2c51013b7b53` | 3.14a | Error "Cannot read properties of undefined (reading 'set')", Beat Up hit 4 into a Substitute, seed 3312909329, situation 12871 | `800f1b8f9afd.c3f073f521ba` | The reference (the answer key) ran the Substitute step before setting up the earlier hits, so hit k used ally k+1 and the last hit had no ally left. The calculator had wrongly marked every Beat Up into a Substitute 'not computed' because of this quirk. | Landing 2: the reference now follows Showdown's order; the 'not computed' cause was removed, so these hits are now compared. Tests: `engine/test/calc_hunt2.test.js` (3), scenarios `found_hunt2_beat_up_substitute_hit1`/`_hit2`. Logged in decisions.md ("Phase 3 bug hunt: Beat Up into a Substitute"). | The slice was stopped by the landing and discarded. Three later `diff` slices on build 4 (300,000 differential situations, 75,000 all-guess ones): 0 mismatches, 0 errors. |

- *One more fix that was not a fact bug:* landing 1 (19:00) spread the slow "compare every guess" situations of 3.14d and 3.16a evenly over all chunks, so 2 processes no longer did all of them for hours while 6 sat idle. Counts and marks unchanged. Test: `tests/phase3/test_guess_spread.py` (8). Logged in decisions.md ("Phase 3 bug hunt: the all-guess situations spread over every chunk").
- *The quiet stretch on the final build* (`7582855b7a9f.5b4941c8d1e8`, 21:44 to 04:12, about 6 hours 28 minutes): 50 slices, **1,090,410 situations in a row, 0 problems, 0 mismatches, 0 errors**, every one of the 72 hunted checks with at least one full slice. By slice kind: diff 3 slices (300,000 differential situations), speeddiff 4 (400,000), determinism 3 (150,000), games 4 (85,044), reference 3 (60,000), narrow 4 (31,130, the last one stopped at the end), statecheck 3 (30,000), state 3 (24,000 decision points), unseeded 1 (3,652), processes 3 (3,000), purity 3 (1,500), viewpairs 4 (800), pairs 4 (800), planted 3 (324), facts 4 (160), and the fast test suite (`reg`) 1 (passed).
- *3.14b's projection to the clean run's 2,000,000 situations* (information only, from the 300,000 differential situations on the final build): no handler row is projected below its mark of 2,000. The lowest are Healing Wish (about 2,813, 1.41 times the mark), Minus and Detect (about 3,040 each). All are above the 1.25-times level that would have called for more row focus, so nothing was changed.
- *What this means:* the hunt found one real fact-path bug (in the answer key's Beat Up order, which also hid those cases from comparison) and one slow-work imbalance; both are fixed and tested. Since the last fix, more than 1,000,000 situations across every hunted check ran with no problem of any kind. The hunt is over; the clean formal run (2,000,000 differential situations, 3.7 once at the end after a cool start) comes next, on build `7582855b7a9f.5b4941c8d1e8`.

### After the clean formal run stopped (verify round 1): what comes next, decided under the "clear-cut calls" rule (2026-12-17; no run, no timing measurement)

**Flag for the user (decided, not asked).** The clean formal run stopped at its 1,300,000-situation checkpoint on one narrowing mismatch (Dual Wingbeat hit 1 into Aegislash: the calculator kept bucket 13, the reference ruled it out), and 3.10b ended in an error because the stop step tried to read files of narrowing shards that had never started. Two questions came up; each has one logically right answer, so the workflow decided them and logged them in decisions.md ("Phase 3 after the clean formal run stopped (verify round 1)"):

- *Resume the bug hunt first, not a straight second formal run.* Your rule says the clean formal run may start only after 1,000,000 problem-free situations in a row **on the latest build**. Fixing the mismatch makes a new build, so that quiet stretch has to be earned again. The mismatch also shows why: the hunt's last quiet stretch contained only 31,130 narrowing observations, while the formal run hit this bug after 67,658. Both faults are fixed and tested, landed into the resumed hunt, the hunt runs until the quiet condition is met again (rules and marks unchanged), and then a new clean formal run starts on fresh seeds (2,000,000 differential situations, 3.7 once at the end).
- *3.10b's error is the test's own fault: the independent reviewer should class it invalid_test,* so it does not use up a 3.10b attempt. It measured nothing about the calculator. The stop path is fixed so a stopped run judges only the narrowing shards that actually ran and records the check as "stopped", as the existing rule already says.

### Verify round 1: the fixes for the stopped clean formal run (2026-12-17, in the main checkout, on mains power, battery 80%, "AC attached; not charging", thermal state "nominal", no thermal or performance warning recorded; no timing measurement was taken)

The independent reviewer classed all three findings of the stopped clean formal run (run seed 2430131483214853112, build `7582855b7a9f.5b4941c8d1e8`) as **invalid_test**: faults of the test harness, not of the calculator. No real attempt was used. The calculator (the Rust code) did not change, so its build hash is still `7582855b7a9f...`. The harness code changed, so this is a new "latest build" for the hunt.

**1. The narrowing mismatch (3.11 shard s28, judged by 3.16c / 3.11): the answer key reused a cached answer that was filed under the wrong forme.**
- *Before:* the reference keeps a cache so it computes each distinct case only once. Each case is filed under the values Showdown actually read, such as the Defense stat. The harness built those values from the hidden Pokémon's species as it was *after* the move. Here an Aegislash-Blade fainted on Dual Wingbeat's second hit, and Showdown turns a fainted Aegislash back into its Shield forme. So the cache keys used Shield-forme Defense (base 140), while the reference copy really computed with Blade-forme Defense (base 50). Two spreads with the same Shield Defense but different Blade Defense shared one cached answer, and bucket 13 was wrongly ruled out. The reviewer measured it: Showdown with no cache keeps bucket 13, the same as the calculator.
- *After:* the fix the reviewer checked (worktree `.cache/worktrees/p3-fix-dwb`, commit 78da869) is copied into the main checkout unchanged. The harness records each Pokémon's forme at the start of the action and uses it. The cache key also checks itself: if a value Showdown read is not the value the key was made from, the case is filed under the whole spread. Its decisions.md row is "Phase 3 formal run: the narrowing reference keyed its cases by the wrong forme".
- *Added check (the reviewer's item 4):* every reference evaluation now compares the key's stats and forme with the copy's own stats for the guessed Pokémon, right after the guess is set and before the move runs. If they differ, it throws a harness error. So a key made for the wrong forme now shows up as a loud error, never as a quiet wrong verdict (`checkKeyStats` in `engine/src/harness/calc_narrow.js`; `SpreadReference.start` in `engine/src/reference/spread.js`).
- *Tests:* `engine/test/calc_hunt3.test.js` (4 tests, all pass). They rebuild the found game and check that refMismatch is 0 and bucket 13 is kept. They check that the cached reference gives the same answer as the uncached one for every bucket, both on the found observation and when an Aegislash changes Shield to Blade inside its own attack. They run the named scenario `found_hunt3_dual_wingbeat_blade_faints`. They also check that the new guard refuses the wrong forme in both situations. The reviewer's worktree showed the first two tests failing before the fix.

**2. 3.10b's error: the stop step read files of narrowing shards that never started.**
- *Before:* after the checkpoint stop, the 3.16b recompute tried to open the dump file of every planned shard (all 200). Only shards 0-101 had run, so it raised `FileNotFoundError` on `narrow-s102.jsonl`. 3.10b was recorded as an error.
- *After:* the recompute reads only the dump files of the shards whose results are counted (`Phase3.parallel_ran` pairs each result with its call). So the number of records it reads matches the number of probabilities those shards compared. Shards that never started, or were killed by a signal and returned no result, are left out of both counts. A shard that did return a result but has no dump file is still a real error. If no shard returned anything before the stop, the check is recorded as "stopped" (in the formal call and in hunt slices), not as an error. A run that is not stopped still reads every shard, and every count mark is unchanged.
- *Tests:* 5 new tests in `tests/phase3/test_clean_run.py`, all of which pass:
  - a call stopped after shard 1 of 3 raises no exception, reads only shard 0's dump, and its record count equals its probabilities compared;
  - a call that is not stopped reads every shard;
  - a shard that returned a result without its dump raises an error;
  - in a formal call, 3.10b, 3.16b and 3.11a on a stopped narrowing run are recorded "stopped", with no attempt;
  - a narrowing run with no shard result is recorded "stopped".
  On the old code, 4 of these 5 failed (`FileNotFoundError`, then `KeyError`).
- *Attempt record:* the 3.10b entry for run seed 2430131483214853112 in `runs/phase-3/attempts.json` is now classed `invalid_test` through `phase3.classify`. Attempts used for 3.10b: 0.

**3. The 46 checks that never ran** (3.0a-d, 3.11a-g, 3.12a-d, 3.13a-d, 3.14a-e, 3.15a-d, 3.16a-c, 3.17a-e, 3.18, 3.19a-d, 3.21, reg, 3.7): `runs/phase-3/verify.json` records them as "not run" (the 1,300,000-situation checkpoint stop). None of them has an entry for that run seed in attempts.json, so none used an attempt. They run in the next clean formal run on fresh seeds, at unchanged counts except 3.14a at 2,000,000. 3.7 runs once at the end, on the same build, after a cool start.

**Checked after the fixes:**
- A development call of the narrowing checks on fresh development seed 504583464 (3 processes, 30 games, `runs/phase-3/round1-dev/`) passed all 7 of 3.10b, 3.11a, 3.11b, 3.11c, 3.11d, 3.16b and 3.16c. It compared 758 hits with the reference, made 48,443 reference evaluations, and found 0 mismatches. The new key guard never fired. The independent recompute covered 2,956 records, which equals the 2,956 probabilities compared.
- The fast suite (`reg`'s suites, 3.8's tests left to 3.8) passed: pytest 289, node 298, Phase 0's check script, and cargo. Its first run took 350 s against the 5-minute target, because it ran at the same time as the development call above. A second run on its own took 277 s, within the target (pytest 150 s, node 126 s; `runs/phase-3/round1-dev/fast-alone.json`).

**What comes next** (decisions.md row "Phase 3 after the clean formal run stopped (verify round 1)", unchanged): land these fixes into the resumed bug hunt, which picks up the code on disk at its next job. Earn 1,000,000 problem-free situations in a row on the new latest build, with every hunted check running at least one full slice. Then run a new clean formal run on fresh seeds (3.14a at 2,000,000; 3.7 once at the end after a cool start). This job did not restart the hunt or start a formal run.

## Formal result

The formal result is not one run. It combines three runs and a replay, as the user decided on 2026-12-18 (decisions.md, "Phase 3 after formal-r4's calculator fix"). Every number below is copied from `runs/phase-3/formal-combined/verify.json` (written by `vespasian/verify/phase3_combine.py`) or from the decisions.md row named.

- **formal-r4** (run seed 1549349952416687183, build `7582855b7a9f...`) passed 45 checks. Then check 3.14d, inside the 3.14a differential run, found a real calculator bug: Heal Block did not stop the Volt Absorb family's heal (decisions.md, "Phase 3 formal run r4"). The calculator was fixed.
- **formal-r5** (run seed 1532361131847970746, build `4729ba008ab1...`) found a second bug at 800,000 situations of 3.14a: a Spiky Shield that knocks the attacker out takes its No Guard and Unaware out of the accuracy step (decisions.md, "Phase 3 formal run r5"). The calculator was fixed again.
- **formal-r6** (run seed 7124179905875002433, build `0b970865ed1f...`) ran every check still owed except 3.16a-c, at full counts, on fresh seeds (3.16a-c were judged afterwards on saved data; see below). Key results:
  - 3.14a: 2,000,000 situations, 1,890,917 compared, 0 mismatches.
  - 3.14d: 500,000 situations, 7,206,953 guesses compared, 0 mismatches.
  - 3.15a: 100,000 points, 0 mismatches.
  - 3.7: 876 fact decisions per second over 10 minutes (last 5 minutes 845; mark 800), with no caching.

**3.0c ("long runs are watched").** It failed at first, only because the Mac was asleep during the progress gaps of 26 jobs (gaps of 12 to 17 minutes, all at the same moments, shown by the Mac's power log). The user decided on 2026-12-19 to score it leaving out sleep time (decisions.md, "3.0c leaves out time the Mac was asleep"). Re-scored from the saved files, 24 of the 26 jobs pass. The other 2 keep an awake gap (304 s and 349 s; mark 300 s); the job was advancing, but one slow situation held its progress line back. The user accepted these two on 2026-12-20. The rule itself is unchanged. In the combined file, 3.0c shows 25 jobs with sleep time left out (16,815 s in all). The independent checker also found 10 of formal-r4's narrowing jobs (the data behind the carried 3.10b, 3.11 and 3.16a-c) with 347-585 s between progress lines, a run no 3.0 check covered (that job writes one line per finished game; whether the Mac slept cannot be told any more). The user accepted these as information on 2026-12-20 ("Accept them"); the narrowing checks are re-run in full after the leak fix, with progress every minute.

**reg (the earlier phases' tests).** formal-r6 ran it in 317.3 s (target 300 s) and it passed; formal-r7-reg ran it again in 268.6 s and confirmed it.

**The 32 carried passes.** Of formal-r4's 45 passes, 32 are carried to the fixed build by the user's rolling decision (decisions.md, 2026-12-18). Every calculator answer was compared between the old build and the new build, over about 10.8 million calls in all (1,120,763 in the real-game run, 7,623,246 in the speed differential, 1,977,014 in the narrowing run, and the smaller jobs), with 0 differences, so formal-r4's comparison with Showdown holds for the new build. The summary is `runs/phase-3/carryover/carryover.md`. The rows say "carried from formal-r4" in the Result column. The other formal-r4 passes (3.0e, 3.1a-d, 3.13a-d, 3.20a-d) were run again in formal-r6.

**3.16a-c (judged on saved data).** The user's decision lists 3.16a-c among the checks owed by the formal call; judging them on the saved data instead was the build's own clear-cut call (decisions.md, "Made during build", row "Phase 3: the combined formal result"); the independent checker confirmed the data and check code are the same as a real call would use. Phase 3's unchanged check code (`Phase3.c_3_16a/b/c`) judged them on the saved job outputs: formal-r4's carried narrowing run (200 jobs, 538,694 probability records re-checked, 0 mismatches) and formal-r6's own differential and speed-differential runs. The file names are in the `judged_from` record of each row in `runs/phase-3/formal-combined/verify.json`.

**Combined result.** 74 of 74 checks pass (3.8 and exit not run yet), and the manifest rule accepts it (`manifest_refusal` is empty). The formal result was written 2026-12-20 13:55 UTC.

## Downloads

- 2026-12-15, probe for the binding reading (3.17): cargo downloaded the crates `napi` 3, `napi-derive` 3.8.0, `napi-build` 2 and their dependencies from crates.io into `.cache/cargo` (about 23 MB, git-ignored; pre-approved: Rust crates the calculator needs, through cargo, into the project folder). `~/.cargo` was not created. The probe's build output was in `runs/phase-3/probe/` and has been deleted.
- 2026-12-15, U3: cargo downloaded `serde_json` 1.0.157 and `sha2` 0.10.9 with their dependencies (`serde_core`, `itoa`, `zmij`, `digest`, `block-buffer`, `crypto-common`, `generic-array`, `typenum`, `cpufeatures`, `version_check`) into `.cache/cargo` (now 28 MB in all, git-ignored; pre-approved). Build output in `calc/target` (about 150 MB, git-ignored). `~/.cargo` was not created.
- No Node package and no Python package has been added. `@napi-rs/cli` is not used.

## Progress reviews

Written every 4 hours while a run is longer than 4 hours.

- The bug hunt (2026-12-16 18:20 to 2026-12-17 04:12, about 9 hours 52 minutes) is the only run so far longer than 4 hours. It was reviewed every 90 minutes, more often than every 4 hours, in the round notes under "Bug hunt" above (rounds 1-7), and its end and summary are there too.
- **Clean formal run, 4-hour review (2026-12-17 08:20; on mains power, battery 80%, "AC attached; not charging"; no thermal or performance warning recorded).** Started 04:20 (log `runs/phase-3/formal-r3/verify.log`, run seed 2430131483214853112, build `7582855b7a9f...`, the hunt's final build; preflight passed first). Passed so far: the preflight checks, 3.20a-d, 3.0e, 3.1a-d, 3.2a-d (games), 3.3, 3.4a-d (1,000,000 speed situations, 0 mismatches), 3.5a-e, 3.6a-c, 3.9a-b, 3.10a. Running now: the narrowing games (3.10b/3.11/3.16), about 1,050 of 5,000 games after 1 h 45 min (about 10 games a minute). **One mismatch was reported at about 07:31** by narrowing shard `3.11/s28` (seed 3726142613); by the clean run's rule this arms a stop at the next 100,000-situation checkpoint, which at the current pace is roughly 2 hours away. 0 errors anywhere. The run is alive and moving; nothing was changed.

### Review 1 (2026-12-17T02:57:15+00:00, formal call, run seed 2430131483214853112, build 7582855b7a9f..., 4.0 hours in)

- Passed so far: 29; failed: none; errors: none; not run yet: 47.
- Running now: 3.10b (>= 20,000 pairs: probabilities in [0, 1], consistent with ranges, recomputed independently).
- Power and heat: on mains power; thermal state fair.
- Latest progress lines (last 15 minutes):
  - 3.11/s38: 25 of 25 done, 0 mismatches, 0 errors
  - 3.11/s39: 25 of 25 done, 0 mismatches, 0 errors
  - 3.11/s40: 25 of 25 done, 0 mismatches, 0 errors
  - 3.11/s41: 25 of 25 done, 0 mismatches, 0 errors
  - 3.11/s42: 25 of 25 done, 0 mismatches, 0 errors
  - 3.11/s43: 25 of 25 done, 0 mismatches, 0 errors
  - 3.11/s44: 22 of 25 done, 0 mismatches, 0 errors
  - 3.11/s45: 20 of 25 done, 0 mismatches, 0 errors
  - 3.11/s46: 15 of 25 done, 0 mismatches, 0 errors
  - 3.11/s47: 13 of 25 done, 0 mismatches, 0 errors
  - 3.11/s48: 13 of 25 done, 0 mismatches, 0 errors
  - 3.11/s49: 10 of 25 done, 0 mismatches, 0 errors
  - 3.11/s50: 3 of 25 done, 0 mismatches, 0 errors
  - 3.11/s51: 3 of 25 done, 0 mismatches, 0 errors
  - verify phase-3: 29 of 74 done, 0 mismatches, 0 errors
- **Clean formal run, end (2026-12-17 10:44; on mains power, battery 80%, "AC attached; not charging"; no thermal warning).** The run stopped itself at the 1,300,000-situation checkpoint (1,300,129 situations, 6 h 24 min), as the clean run's rule says, because of the one narrowing mismatch: shard `3.11/s28` (seed 3726142613), Dual Wingbeat hit 1 from p1b into p2a (row Aegislash), shown HP 22% to 5%, no crit; the calculator kept bucket 13 and the reference ruled it out (`runs/phase-3/jobs/3.11_narrow_s28.json`, `examples.refMismatch`). Narrowing totals at the stop: 2,461 of 5,000 games, 67,658 hits compared with the reference, 1 mismatch, 612 not computed, 109,650 true-spread checks with 0 ruled out, 0 errors. 29 checks passed (3.20a-d, 3.0e, 3.1a-d, 3.2a-d, 3.3, 3.4a-d, 3.5a-e, 3.6a-c, 3.9a-b, 3.10a). **3.10b ended in an error, not a measurement:** `FileNotFoundError ... runs/phase-3/dumps/narrow-s102.jsonl`: after the checkpoint stop, the 3.16b recompute step tried to read the dump files of narrowing shards that were never started (shards 102-199). That is a fault of the verify command's stop path, recorded in attempts.json as an error pending the reviewer's classification. 46 checks were not run (including 3.11, 3.12, 3.13, 3.14, 3.16, 3.7). Nothing was fixed by this run.
- **Verify round 1, progress review (2026-12-17 11:15; on mains power, battery 80%, "AC attached; not charging", thermal state "nominal").** Every finding of the stopped clean formal run was classed invalid_test. All three are fixed in the main checkout (see "Verify round 1: the fixes for the stopped clean formal run"):
  - the narrowing answer key's cache keys now use the forme at the action's start, check themselves, and are guarded by a new added check;
  - the stop step now judges only the narrowing shards that ran;
  - the 3.10b attempt is classed invalid_test, and attempts used are 0 for every check.
  Development call on fresh seeds: 7 of 7 narrowing checks passed, with 0 mismatches and 0 errors. The fast suite passed both times. Run on its own it took 277 s, within its 5-minute target (pytest 150 s, node 126 s). The earlier 350 s run was slow because the development call ran at the same time. No long run was started by this job, and nothing is committed. Next: land the fixes into the resumed bug hunt, then 1,000,000 problem-free situations in a row on the new latest build, then a new clean formal run.

### Review 1 (2026-12-17T10:01:12+00:00, formal call, run seed 1549349952416687183, build 7582855b7a9f..., 4.0 hours in)

- Passed so far: 29; failed: none; errors: none; not run yet: 47.
- Running now: 3.10b (>= 20,000 pairs: probabilities in [0, 1], consistent with ranges, recomputed independently).
- Power and heat: on mains power; thermal state fair.
- Latest progress lines (last 15 minutes):
  - 3.11/s12: 25 of 25 done, 0 mismatches, 0 errors
  - 3.11/s13: 25 of 25 done, 0 mismatches, 0 errors
  - 3.11/s14: 25 of 25 done, 0 mismatches, 0 errors
  - 3.11/s15: 25 of 25 done, 0 mismatches, 0 errors
  - 3.11/s16: 22 of 25 done, 0 mismatches, 0 errors
  - 3.11/s17: 11 of 25 done, 0 mismatches, 0 errors
  - 3.11/s18: 14 of 25 done, 0 mismatches, 0 errors
  - 3.11/s19: 11 of 25 done, 0 mismatches, 0 errors
  - 3.11/s20: 8 of 25 done, 0 mismatches, 0 errors
  - 3.11/s21: 8 of 25 done, 0 mismatches, 0 errors
  - 3.11/s22: 11 of 25 done, 0 mismatches, 0 errors
  - 3.11/s23: 4 of 25 done, 0 mismatches, 0 errors
  - 3.11/s8: 25 of 25 done, 0 mismatches, 0 errors
  - verify phase-3: 29 of 74 done, 0 mismatches, 0 errors
- **Fresh clean formal run (formal-r4), 4-hour review in plain English (2026-12-17 15:31 IST; now on mains power, battery 100% and charged; it started on battery power, 70% and discharging; no thermal or performance warning recorded).** This is the run the user asked for ("go straight to a fresh clean formal run"); it skipped the resumed bug hunt. It started 11:24 (log `runs/phase-3/formal-r4/verify.log`, run seed 1549349952416687183, build `7582855b7a9f...`, the same calculator build as before; the harness fixes of verify round 1 included). The independent reviewer classed the open entry for this run as "flaky" (it had only been reported before the run finished), so nothing was changed, re-run or restarted; this job only watches it (every 10 minutes, checking that the process is alive, the log and progress lines keep moving, and mismatches and errors stay at 0).
  - *Passed so far (29):* the whole preflight gate, including the fast suite (`reg`: pytest 289, node 298, Phase 0's check script and cargo, 299.7 s, inside its 5-minute target), then 3.20a-d, 3.0e, 3.1a-d, **3.2a-d (the real-game batches that failed in formal run 2 now passed: 0 mismatches, 0 errors, 61 minutes)**, 3.3, 3.4a-d (the 1,000,000 speed situations, 0 mismatches), 3.5a-e, 3.6a-c, 3.9a-b and 3.10a.
  - *Running now:* the narrowing games (3.10b, 3.11, 3.16): 494 of 5,000 games after 72 minutes (about 7 games a minute, slower than formal run 3's 10 a minute; the Phase 4 work runs alongside and the new key-check guard adds a little work), 0 mismatches, 0 errors. At this pace the narrowing games need about 11 more hours, then 3.11-3.21 (with 3.14a at 2,000,000 differential situations), and 3.7 once at the end after a cool start.
  - *Failed / errors:* none. Nothing was fixed or changed by this job.

### Review 2 (2026-12-17T14:01:14+00:00, formal call, run seed 1549349952416687183, build 7582855b7a9f..., 8.0 hours in)

- Passed so far: 29; failed: none; errors: none; not run yet: 47.
- Running now: 3.10b (>= 20,000 pairs: probabilities in [0, 1], consistent with ranges, recomputed independently).
- Power and heat: on mains power; thermal state fair.
- Latest progress lines (last 15 minutes):
  - 3.11/s78: 25 of 25 done, 0 mismatches, 0 errors
  - 3.11/s79: 25 of 25 done, 0 mismatches, 0 errors
  - 3.11/s80: 25 of 25 done, 0 mismatches, 0 errors
  - 3.11/s81: 25 of 25 done, 0 mismatches, 0 errors
  - 3.11/s82: 23 of 25 done, 0 mismatches, 0 errors
  - 3.11/s83: 22 of 25 done, 0 mismatches, 0 errors
  - 3.11/s84: 17 of 25 done, 0 mismatches, 0 errors
  - 3.11/s85: 15 of 25 done, 0 mismatches, 0 errors
  - 3.11/s86: 12 of 25 done, 0 mismatches, 0 errors
  - 3.11/s87: 9 of 25 done, 0 mismatches, 0 errors
  - 3.11/s88: 4 of 25 done, 0 mismatches, 0 errors
  - verify phase-3: 29 of 74 done, 0 mismatches, 0 errors
- **Fresh clean formal run (formal-r4), 8-hour review in plain English (2026-12-17 19:32 IST; on mains power, battery 100% and charged; no thermal or performance warning recorded).** Still alive and moving, run seed 1549349952416687183. Nothing new has passed or failed since the 4-hour review (29 passed, 0 failed, 0 errors): the run is still in the narrowing games (3.10b, 3.11, 3.16), now 2,163 of 5,000 games (shards up to s89 of 200) after 5 h 13 min, with 0 mismatches and 0 errors. That is about 6.9 games a minute, so roughly 7 more hours of narrowing games, then 3.11-3.21 (3.14a at 2,000,000 differential situations), and 3.7 once at the end after a cool start. Note: formal run 3 hit its one narrowing mismatch after 67,658 compared hits (about game 2,460); this run is about to pass that point on the fixed harness. Nothing was changed by this job.

### Review 3 (2026-12-17T18:01:16+00:00, formal call, run seed 1549349952416687183, build 7582855b7a9f..., 12.0 hours in)

- Passed so far: 29; failed: none; errors: none; not run yet: 47.
- Running now: 3.10b (>= 20,000 pairs: probabilities in [0, 1], consistent with ranges, recomputed independently).
- Power and heat: on mains power; thermal state fair.
- Latest progress lines (last 15 minutes):
  - 3.11/s144: 25 of 25 done, 0 mismatches, 0 errors
  - 3.11/s145: 25 of 25 done, 0 mismatches, 0 errors
  - 3.11/s146: 25 of 25 done, 0 mismatches, 0 errors
  - 3.11/s147: 25 of 25 done, 0 mismatches, 0 errors
  - 3.11/s148: 25 of 25 done, 0 mismatches, 0 errors
  - 3.11/s149: 25 of 25 done, 0 mismatches, 0 errors
  - 3.11/s150: 25 of 25 done, 0 mismatches, 0 errors
  - 3.11/s151: 17 of 25 done, 0 mismatches, 0 errors
  - 3.11/s152: 11 of 25 done, 0 mismatches, 0 errors
  - 3.11/s153: 11 of 25 done, 0 mismatches, 0 errors
  - 3.11/s154: 11 of 25 done, 0 mismatches, 0 errors
  - 3.11/s155: 2 of 25 done, 0 mismatches, 0 errors
  - 3.11/s156: 3 of 25 done, 0 mismatches, 0 errors
  - 3.11/s157: 1 of 25 done, 0 mismatches, 0 errors
  - verify phase-3: 29 of 74 done, 0 mismatches, 0 errors
- **Fresh clean formal run (formal-r4), 12-hour review in plain English (2026-12-17 23:32 IST; on mains power, battery 100% and charged; no thermal or performance warning recorded).** Still alive and moving, run seed 1549349952416687183; still 29 passed, 0 failed, 0 errors. The narrowing games (3.10b, 3.11, 3.16) are at about 3,800 of 5,000 games (shards up to s158 of 200) after 9 h 13 min, with 0 mismatches and 0 errors: this run is now well past the point where formal run 3 met its narrowing mismatch, on the fixed harness. About 3 more hours of narrowing games, then 3.11-3.21 (3.14a at 2,000,000 differential situations), then 3.7 once at the end after a cool start. Nothing was changed by this job.

### Review 4 (2026-12-17T22:01:19+00:00, formal call, run seed 1549349952416687183, build 7582855b7a9f..., 16.0 hours in)

- Passed so far: 45; failed: none; errors: none; not run yet: 31.
- Running now: 3.14a (>= 2,000,000 generated situations through the production path: 0 mismatches).
- Power and heat: on mains power; thermal state fair.
- Latest progress lines (last 15 minutes):
  - 3.14a/0: 2390 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/100000: 2598 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/150000: 2793 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/200000: 2368 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/250000: 2888 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/300000: 2579 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/350000: 2623 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/50000: 2688 of 50000 done, 0 mismatches, 0 errors
  - verify phase-3: 45 of 74 done, 0 mismatches, 0 errors
- **Fresh clean formal run (formal-r4), 16-hour review in plain English (2026-12-18 03:32 IST; on mains power, battery 100% and charged; no thermal or performance warning recorded).** Still alive and moving, run seed 1549349952416687183. **45 checks have now passed, 0 failed, 0 errors.** New since the 12-hour review: the narrowing games finished (all 5,000 games, 02:52, 0 mismatches against the reference, 0 errors), and 3.10b, 3.11a-g, 3.12a-d and 3.13a-d all passed. 3.13c (other random draws) found 12 Fickle Beam cases in 10,000 checks, all handled as 'not computed' with their cause listed (Fickle Beam's power doubling is itself a random draw), 0 failed. Running now: 3.14a, the 2,000,000 generated differential situations, in waves of 8 processes x 50,000; the first wave is about 22,000 situations in after 36 minutes with 0 mismatches and 0 errors. Each process starts with its share of the slow "compare every guess" situations (3.14d), so the rate should rise later in each wave; from the bug hunt's timings the 2,000,000 situations should take roughly 14 hours, then the remaining checks (3.14b-3.21) and 3.7 once at the end after a cool start. Nothing was changed by this job.

### Review 1 (2026-12-18T08:06:42+00:00, formal call, run seed 1532361131847970746, build 4729ba008ab1..., 4.0 hours in)

- Passed so far: 0; failed: none; errors: none; not run yet: 76.
- Running now: 3.14a (>= 2,000,000 generated situations through the production path: 0 mismatches).
- Power and heat: on mains power; thermal state fair.
- Latest progress lines (last 15 minutes):
  - 3.14a/200000: 44398 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/250000: 50000 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/350000: 50000 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/400000: 1903 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/450000: 1459 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/50000: 50000 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/500000: 1256 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/550000: 1281 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/600000: 606 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/650000: 484 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/700000: 72 of 50000 done, 0 mismatches, 0 errors
  - verify phase-3: 0 of 26 done, 0 mismatches, 0 errors

### Review 2 (2026-12-18T12:06:44+00:00, formal call, run seed 1532361131847970746, build 4729ba008ab1..., 8.0 hours in)

- Passed so far: 0; failed: none; errors: none; not run yet: 76.
- Running now: 3.14a (>= 2,000,000 generated situations through the production path: 0 mismatches).
- Power and heat: on mains power; thermal state fair.
- Latest progress lines (last 15 minutes):
  - 3.14a/400000: 50000 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/450000: 47042 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/500000: 50000 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/550000: 44268 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/600000: 33416 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/650000: 28905 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/700000: 33094 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/750000: 23053 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/800000: 175 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/850000: 81 of 50000 done, 0 mismatches, 0 errors
  - verify phase-3: 0 of 26 done, 0 mismatches, 0 errors

### Review 1 (2026-12-18T17:28:25+00:00, formal call, run seed 7124179905875002433, build 0b970865ed1f..., 4.0 hours in)

- Passed so far: 4; failed: none; errors: none; not run yet: 72.
- Running now: 3.14a (>= 2,000,000 generated situations through the production path: 0 mismatches).
- Power and heat: on battery (logged only; a run on battery counts); thermal state fair.
- Latest progress lines (last 15 minutes):
  - 3.14a/0: 50000 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/100000: 50000 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/150000: 29442 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/200000: 50000 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/250000: 50000 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/300000: 50000 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/350000: 50000 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/400000: 900 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/450000: 966 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/50000: 50000 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/500000: 523 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/550000: 199 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/600000: 403 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/650000: 275 of 50000 done, 0 mismatches, 0 errors
  - verify phase-3: 4 of 39 done, 0 mismatches, 0 errors

### Review 2 (2026-12-18T21:29:12+00:00, formal call, run seed 7124179905875002433, build 0b970865ed1f..., 8.0 hours in)

- Passed so far: 4; failed: none; errors: none; not run yet: 72.
- Running now: 3.14a (>= 2,000,000 generated situations through the production path: 0 mismatches).
- Power and heat: on mains power; thermal state fair.
- Latest progress lines (last 15 minutes):
  - 3.14a/400000: 39264 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/450000: 45869 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/500000: 33305 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/550000: 20847 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/600000: 30720 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/650000: 30128 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/700000: 29550 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/750000: 12704 of 50000 done, 0 mismatches, 0 errors
  - verify phase-3: 4 of 39 done, 0 mismatches, 0 errors

### Review 3 (2026-12-19T01:29:14+00:00, formal call, run seed 7124179905875002433, build 0b970865ed1f..., 12.0 hours in)

- Passed so far: 4; failed: none; errors: none; not run yet: 72.
- Running now: 3.14a (>= 2,000,000 generated situations through the production path: 0 mismatches).
- Power and heat: on mains power; thermal state fair.
- Latest progress lines (last 15 minutes):
  - 3.14a/1000000: 13737 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/1050000: 12384 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/1100000: 11502 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/1150000: 11345 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/800000: 35745 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/850000: 29160 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/900000: 22805 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/950000: 19246 of 50000 done, 0 mismatches, 0 errors
  - verify phase-3: 4 of 39 done, 0 mismatches, 0 errors

### Review 4 (2026-12-19T05:29:16+00:00, formal call, run seed 7124179905875002433, build 0b970865ed1f..., 16.0 hours in)

- Passed so far: 4; failed: none; errors: none; not run yet: 72.
- Running now: 3.14a (>= 2,000,000 generated situations through the production path: 0 mismatches).
- Power and heat: on mains power; thermal state fair.
- Latest progress lines (last 15 minutes):
  - 3.14a/1450000: 48539 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/1500000: 50000 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/1550000: 50000 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/1600000: 3367 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/1650000: 2977 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/1700000: 2914 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/1750000: 2920 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/1800000: 2077 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/1850000: 1107 of 50000 done, 0 mismatches, 0 errors
  - 3.14a/1900000: 575 of 50000 done, 0 mismatches, 0 errors
  - verify phase-3: 4 of 39 done, 0 mismatches, 0 errors

### Review 5 (2026-12-19T10:31:55+00:00, formal call, run seed 7124179905875002433, build 0b970865ed1f..., 21.1 hours in)

- Passed so far: 5; failed: none; errors: none; not run yet: 71.
- Running now: 3.14b (Every ported handler-table row active in >= 2,000 compared situations).
- Power and heat: on battery (logged only; a run on battery counts); thermal state nominal.
- Latest progress lines (last 15 minutes):
  - 3.4c/0: 40492 of 50000 done, 0 mismatches, 0 errors
  - 3.4c/100000: 38478 of 50000 done, 0 mismatches, 0 errors
  - 3.4c/150000: 40594 of 50000 done, 0 mismatches, 0 errors
  - 3.4c/200000: 40360 of 50000 done, 0 mismatches, 0 errors
  - 3.4c/250000: 39061 of 50000 done, 0 mismatches, 0 errors
  - 3.4c/300000: 39455 of 50000 done, 0 mismatches, 0 errors
  - 3.4c/350000: 40173 of 50000 done, 0 mismatches, 0 errors
  - 3.4c/50000: 40524 of 50000 done, 0 mismatches, 0 errors
  - verify phase-3: 5 of 39 done, 0 mismatches, 0 errors

### Review 6 (2026-12-19T13:29:06+00:00, formal call, run seed 7124179905875002433, build 0b970865ed1f..., 24.0 hours in)

- Passed so far: 9; failed: none; errors: none; not run yet: 67.
- Running now: 3.15a (>= 100,000 decision points and every scenario state: the input equals the battle field by field).
- Power and heat: on mains power; thermal state fair.
- Latest progress lines (last 15 minutes):
  - 3.15/s0: 3493 of 12500 done, 0 mismatches, 0 errors
  - 3.15/s1: 3956 of 12500 done, 0 mismatches, 0 errors
  - 3.15/s2: 3492 of 12500 done, 0 mismatches, 0 errors
  - 3.15/s3: 3570 of 12500 done, 0 mismatches, 0 errors
  - 3.15/s4: 3578 of 12500 done, 0 mismatches, 0 errors
  - 3.15/s5: 3913 of 12500 done, 0 mismatches, 0 errors
  - 3.15/s6: 3404 of 12500 done, 0 mismatches, 0 errors
  - 3.15/s7: 3624 of 12500 done, 0 mismatches, 0 errors
  - verify phase-3: 9 of 39 done, 0 mismatches, 0 errors
