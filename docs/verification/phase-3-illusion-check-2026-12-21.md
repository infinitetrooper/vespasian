# Focused Illusion re-check of the 2026-12-20/21 leak fix

**Decided by the user (2026-12-21):** option C, "just limit to illusion tests only, limited focused test". It replaces the full Phase 3 re-runs (3.10b, 3.11a-g, 3.12a-d, 3.15a-d, 3.16a-c at formal counts). Sized to finish in under 45 minutes beside the formal chain (coordinator, 2026-12-21).

**Result: PASS** — every mark below. Run time 56.6 min (2026-12-21T16:24:35+00:00 to 2026-12-21T17:21:10+00:00).

## Why only Illusion games
The leak fix changed `engine/src/calc/state.js` (and the checkers `calc_state.js`, `protocol_state.js`) only while an opponent holds an Illusion user in the battle: the battle log is read only then, so every other input is unchanged byte for byte (`calc_hidden_leaks.test.js` "sides without an Illusion user read exactly as before"), and Phase 3's formal pass carries for them. The frozen 100-entry pool has exactly one species that can have Illusion: **Zoroark-Hisui** (one generator set, ability Illusion). Zorua, Zorua-Hisui and Zoroark are outside the pool.

## What ran
- Build: source hash = addon hash `0b970865ed1f662362bca15063f6ad9be261ffa5317145e17bbf8c70477e3f52`; git `c3032d5626354a1d756454d569ca78429180735d` on `wip/illusion-check`.
- Run seed 8928286252411690740; job seeds derived by name with prefix `illusion3:` and checked against 5,731 seeds (every seeds*.jsonl register and verify.json under the main checkout's and every worktree's runs/, the fast tests' fixed seeds) and the hunt's ranges 9,300,000-9,999,999 and 11,000,000-11,099,999:
  - `3.11:narrow/s0`: 160982851
  - `3.11:narrow/s1`: 149381164
  - `3.11:narrow/s2`: 1237975834
  - `3.11:narrow/s3`: 36216281
  - `3.15:state`: 4072564300
- **Narrowing (Phase 3's `narrow` job, reference cross-check on):** 60 full games on 4 processes (15 per process), `nice -n 10`, random and max-damage bots alternating. Every game holds an Illusion user: a Zoroark-Hisui team (Teams3, generator draws kept only when they hold it) on p1 in even games and p2 in odd games, brought at team preview (the bot chooses only among options that bring it); the other side as the harness normally builds it (3 games had an Illusion user on both sides).
- **State reader (Phase 3's `state` job):** 400 decision points in 26 games of the same kind (one seed, 4 shards); 408 reads of an opponent side holding an Illusion user; 3.15a's scenario states (859) as in Phase 3.
- **Scripted Illusion cases (unit tests):** whole files `calc_hidden_leaks.test.js`, `calc_illusion_copies.test.js`, `illusion_teams.test.js` (43/43 pass), and every test named Illusion/disguise/Zoroark in 9 other files (12/12 pass): disguised switch-in, Illusion broken, a disguised faint, the imitated Pokémon shown back, Choice locks under a disguise, who hit whom, 3.15b rebuild exclusions, the marker.
- Count: 60 games and 400 state points, sized to the 45-minute target from the rate measured before the run (about 70 s a game per process with the reference cross-check on). The shared machine's load average then rose from about 45 to 150-330 on 8 cores (the formal chain's lane), so the narrowing part took 44.8 min (one shard had the longest games and finished 11 min after the others), the state run 5.9 min, scenarios 1.7 min, unit tests 4.3 min: 56.6 min in all. A first start at 100 games was stopped after 4 minutes when its rate showed about 65+ minutes (files kept in `aborted-100-games/`, job seeds 2393066150, 647543720, 1693202781, 1981988869; not judged).

## Illusion coverage (events)
| Event | Narrowing games | State games |
|---|---|---|
| Games | 60 | 26 |
| Sides with an Illusion user in the battle | 61 | 27 |
| Illusion user took the field | 61 | 26 |
| Disguised switch-ins (stays starting disguised) | 58 | 26 |
| Disguise broken (`|replace|`) | 54 | 19 |
| Lines showing it as itself | 58 | 21 |
| Disguised faints | 2 | 0 |
| Imitated Pokémon shown back after a disguised faint | 1 | 0 |
| Games with a disguised switch-in | 51 | 22 |
| Games with the disguise broken | 52 | 19 |
| Games with a disguised faint | 2 | 0 |
| Games with the imitated Pokémon shown back | 1 | 0 |

3.15b positions left out by the existing Illusion exclusions: 106 disguised actives, 0 showing a disguise's faint (rebuilt: 243 positions, 4838 pairs).

## Marks (Phase 3's own pass marks, at the focused counts)
| Mark | What | Result | Measured |
|---|---|---|---|
| coverage | Every game holds an Illusion user (narrowing and state runs) | **pass** | 60 narrowing games, 60 forced pairs; state 26 games |
| 3.10b | Probabilities in [0, 1], consistent with ranges, recomputed independently | **pass** | 4,322 probabilities, 0 mismatches; recompute 4,322 records, passed True |
| 3.11a | The true spread's bucket is never ruled out | **pass** | 60 games, 2,909 observations, truth checked 2,411, ruled out 0, errors 0 |
| 3.11b | Unusual spreads: the guaranteed range contains the truth | **pass** | 214 unusual checks, 0 not contained |
| 3.11c | Contradicted buckets reset to the usage prior | **pass** | 0 resets; nonFinite 0, empty 0, notPrior 0 |
| 3.11f | Narrowing never changes the guaranteed range | **pass** | 1,628 hits, range changed 0 |
| 3.11g | Average buckets remaining by turn (information only) | **pass** | 16 turns (information only) |
| 3.16a-real | Bucket damage and Speed equal the reference with that spread (real-game part of 3.16a) | **pass** | bucket values 22,309 / 0 mismatches; Speeds 23,446 / 0 |
| 3.16b | Every probability equals the independent recompute (1e-6) | **pass** | 4,322 records, passed True |
| 3.16c | Ruled-out buckets equal those ruled out with the reference's values | **pass** | 1,628 hits vs reference, 0 mismatches (266 not computed); orders 1,281 / 0; priorities 16,832 / 0; other-random computed 0 |
| 3.15a | The input equals the battle field by field (Illusion positions, and every scenario state) | **pass** | 400 points (p1 198, p2 202), field mismatches 0, pack 0, reader changed 0, errors 0; scenario states 859, mismatches 0 |
| 3.15b | A battle rebuilt from the input gives the same reference values (existing Illusion exclusions) | **pass** | 4,838 pairs, mismatches 0, reread 0, unsupported 0 |
| units | The scripted Illusion cases (unit tests) | **pass** | 55 tests pass, 0 fail |

Errors across all jobs: 0; mismatches counted: 0.

## Not checked this way
- Counts are focused, not formal (3.11a/3.16c formal: 5,000 games; 3.10b/3.16a: 20,000 pairs; 3.15a: 100,000 points). The formal counts passed before the fix (formal-r4), and the fix changes nothing outside Illusion games.
- 3.11d (named narrowing scenarios), 3.11e and 3.15d (pairs differing only in the unshown), 3.15c (field coverage), 3.16a's generated part (200,000 situations) and 3.12a-d (fact markers on generated and real positions) were not re-run: none of their inputs hold a forced Illusion user, so the fix leaves them as they passed. 3.12's Illusion behaviour is covered by the Illusion-named unit tests in calc_facts / calc_core / calc_speed.
- 3.11c passed with 0 resets: no bucket was contradicted in these games, so the reset path was not exercised here (it was in Phase 3's formal run and its named scenarios).
- Disguised faints are rare in real games (2 in 60 games; the imitated Pokémon shown back once; 0 in the state run, so 3.15b's `excludedIllusionFaint` path was not hit here): the scripted unit tests in `calc_hidden_leaks.test.js` cover those paths directly.
- Rare paths can be missed in 60 games: see the event table for how often each Illusion situation occurred; the scripted unit tests cover each one directly.

## Evidence
In `runs/phase-3/illusion-check-2026-12-21/` of the `p8-il` worktree (not in git: runs/ is ignored); this report and `result.json` are copied to `docs/verification/phase-3-illusion-check-2026-12-21.md` and `.result.json`. `result.json` (every mark's full measurements, jobs, seeds), `jobs/` (each job's full output), `logs/`, `dumps/` (every probability, input to 3.16b), `progress.jsonl`, `call.log`.
