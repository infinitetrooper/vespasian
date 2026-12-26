# Team builder: decisions and deviations

One row each. The plan is [team-builder-plan.md](team-builder-plan.md). `docs/decisions.md` is left untouched in this PR; fold these in at merge.

## Defaults the plan fixed

| Decision | Choice | Why |
|---|---|---|
| Matchup estimate | `p(A beats B) = (v_A + 1 - v_B) / 2` from both sides' team-preview win chances | Symmetric, and each team's own spread counts through its own view. |
| Search sizes | 500 survivors, 1,500 children, 100 immigrants, 16 opponents for a new team, 4 for a survivor, panel of 64, 40 generations | Plan 4.7. With `--matchups games`: 150, 300, 30, 10, 4, 32. |
| Mega Stone | A form with a stone takes it on a coin flip, one per team | Otherwise a Mega would appear once in about 94 item draws. |
| Merging | `stats`: only nature and stat points may differ | The owner's choice. `items`, `moves`, and `six` are one flag away. |
| Real games | 8 a pair (4 a seat), 24 more for each team's 3 lowest matchups | The worst matchup is the smallest of 99 noisy numbers. |
| Prior in the real-game matrix | The preview estimate for 4 games after a PASS, else 0.5 for 2 games | Plan 5.2. |
| Tournaments | 512 entries in equal copies; a bye is a set win; everyone plays all 8 day-1 rounds; records carry into day 2; top-cut seeding by losses, then opponents' win rate, then a seeded draw | Plan 5.4. |
| Calibration marks | PASS: rank 0.60, skill above 0.02, gap 0.08. WEAK: rank 0.30, skill above 0 | Plan 4.9. |

## Where the build differs from the plan

| Where | What was built | Why |
|---|---|---|
| 3.3, the legal list | 289 forms, not 287 or 295 | The rules give 295. Six are battle-identical to another form and are merged (Vivillon-Fancy, Vivillon-Pokeball, Polteageist-Antique, Sinistcha-Masterpiece, Squawkabilly-Blue, Squawkabilly-White). Maushold-Four (weight) and Tatsugiri's two other forms (Order Up, their Mega Stones) differ in battle, so they stay. |
| 3.3, Greninja | Greninja is listed without Battle Bond | The validator turns Greninja with Battle Bond into Greninja-Bond, which is its own form on the list. |
| 4.5, the Elo prior | 0.01, not 0.1 | At 0.1 the prior pulled the most extreme teams 24 Elo towards the mean, against C6's mark of 10. At 0.01 the worst error is 2.6. |
| 4.5, the Elo solver | Newton's method, not minorise-maximise | The same fit. With the weaker prior the old method had not converged after 100,000 sweeps on sparse game results with teams that won or lost everything. Newton's method needs under 20 steps. |
| 4.7, finalists | Taken from the whole last generation, not only its survivors | It gives the same teams at the search's own merge level. It lets `--finalists 600` (the WEAK advice) exceed 500 survivors, and gives a tighter `--dedup` enough teams to choose from. |
| 3.7, rounding | A model value is rounded to 6 decimals, a score (the mean of two values) to 7 | Otherwise `p(A, B) + p(B, A)` can miss 1 by a rounding step. |
| 3.7, reproducibility | Guaranteed on the same machine with the same settings | Rounding makes it very unlikely, not impossible, that another thread count or GPU changes the last digit of a value. The batches themselves are the same on every run. |
| 4.2, speed | Torch runs on one CPU thread beside the Node processes | Measured on 1,500 pairs: 174 a second against 114 with four threads. Over 3 minutes: 136 to 180 a second. |
| 4.2, shuffles | The default was 4 in the final round (now 1, see "Going wide"), but it changes nothing | The wire block changes with team and move order; the model's value does not (0.0 difference over 200 pairs with 8 shuffles each, and the model has no notion of list position). The guide tells the owner to use `--final-shuffles 1`, which makes the final round four times shorter. |
| 5.1, games | A game that crashes the engine all 4 times it is tried is recorded as `unplayable`, without a score | `LeaguePlayer` would stop the whole run. See "Engine faults" below. |
| 5.3, tournaments | A run with `--matchups games` has no preview tournaments | Its final round robin is made of real games already. |
| 5.6, bad matchup case | X against Y is 0.5 | The plan gives X 0.62 against everyone and Y 0.58 against everyone, which cannot both hold for their own game. |
| 3.6, extra options | `calibrate --judge-pool`, `calibrate --seed`, and `all --final-shuffles` | A V2 trained on every Pokémon needs the first. `all` needs both kinds of `--shuffles`. |
| 3.7, extra files | `games/scores.npy` and `timings.json` | The report needs raw score sums and the time of each step. |
| 3.2, Node tests | Run with `node --test tests/teambuilder/node/*.test.js` | Node 22 does not accept a folder there. |
| 3.2, a file name | The evolution loop is in `evolve.py`, not `search.py` | An existing test (5.12, `scan_for_search`) refuses any import of a module named search, because the player must not look ahead. This loop picks teams and never a move, so only its name clashed. |
| C16 | A small `calibrate` runs into the same folder first | So that `calibration.json` and its part of the report are checked too. |

## Going wide

Asked for on 2026-12-25: look at millions of teams, and make that fast first. Measured with V8 on four cloud cores (Xeon with AMX).

| Decision | Why |
|---|---|
| `fast.py` reuses the parts of a team preview position | A Pokémon's vector depends on its own set only. A damage fact depends on one Pokémon of each side, and on whether the other team has Illusion. Checked on 1,600 positions: 42,770 facts, none ever differed. Everything else (moves, policy) is not read by the estimate. |
| It gives the slow judge's values | Within 0.000001 with 32-bit maths (the final round), within 0.0014 with 16-bit maths (the search), where scores spread by 0.17. Rivalry is the one exception: the battle draws unnamed genders per seat, so the slow judge also gives two answers. |
| Speed | About 3,300 matchups a second when the sets are known, from 205. In a search generation, where a third of the work is on new sets, about 850 a second. |
| `screen` builds its teams from a bank of 20,000 random sets | The engine meets each set once against the panel of 32 teams, then a million teams need no engine. |
| 50 million more teams are looked at by a guess | What each set was worth in the judged teams is fitted. On teams it had not seen, the guess agreed 0.87 with V8. Only the best 1 in 250 by the guess are then judged by V8, so the guess never ranks anything. |
| 24 teams in a row meet the same opponents | The engine works on six sets against six, so shared opponents fill its blocks. On by default with the fast judge. |
| `--trialled`, `--trial`, `--per-six`, `--start`, `--part` | Many children get a short trial and only the best join. A cap keeps one six from filling a run. Separate searches can start from different parts of a screen. |
| The final round uses 1 shuffle, not 4 | Order changes nothing (see "4.2, shuffles"), and the fast judge does not shuffle. |

## Only what the calculator can count

Asked for by the owner on 2026-12-26, after V8's first full search. It replaces "every legal Pokémon" for as long as the statistics table has rows for only some of them.

| Decision | Why |
|---|---|
| Nothing that leaves a value out of the position at team preview is used, on by default | V8's top 100 all had Zoroark-Hisui (Illusion hides every damage fact) and Pidgeot (no usage statistics, so no knock-out chances and no speed odds). |
| The list was found by trying every legal item, ability, move, and Pokémon alone | 289 Pokémon, 178 items, 213 abilities, and 520 moves. `test_counted.py` repeats this, so a changed calculator fails the test until the list is right again. |
| 200 matchups between random teams made this way leave out 0 values | The same test file. |
| Start teams that break the rule are dropped, with a message | Older runs can still be read and reported. |
| Cloud Nine, Opportunist, Trace, Mega Alakazam (it has Trace), the Metronome item, and Mirror Herb are left out too | They leave values out later in a game, and often. Without them it falls from 2% of the facts to under 1% over 1,200 random games. |
| Reflect Type is left out | It crashes the game (see "Engine faults found"). |
| Leek and Light Ball only on the Pokémon they work for, and at most 2 Mega Stones a team | They do nothing for anyone else, and only one Pokémon can Mega Evolve in a game. V8 gave its old top teams Light Balls and up to five stones. |
| Other things that leave out a value only in some later position stay in | They are rare and last a moment, such as Regenerator healing a hidden HP or a hit into a Substitute with drain. |

## Finishing with real games

Tried on 2026-12-26 with V8, after the second full search.

| Finding | Measured |
|---|---|
| The preview estimate does not order the best teams | Rank agreement with real games was -0.10, -0.06, and 0.09 among three groups of finalists. |
| 12 rounds with `--matchups games`, from the best 100 teams, helped a lot | The new top 20 won 85% of 1,600 fresh games against the old top 20. Against 40 teams neither was tuned on, they won 81% and 91%, from 68% and 85%. |
| It costs variety | 78 of the 80 teams kept hold Floette-Eternal, and 76 hold Indeedee. |

## One expected answer corrected

C15's rock-paper-scissors case first asked for top-cut rates in the order paper, scissors, rock. That order is right for round 1 only. After that, paper knocks rock out of the top score groups, and scissors then meet mostly paper, which they beat. Two separate calculations for a very large field, neither using the simulator, give scissors 11.3%, paper 1.5%, and rock 1.0%. The simulator gives 11.7%, 1.6%, and 0.9%. So the plan's expected answer was wrong, not the simulator. The check now asks for the calculated order and for each rate within 1 point, which is stricter than an order alone.

## Engine faults found

Both are in existing code that this PR does not touch. In 6,000 games between random teams they stopped about 4 in 1,000.

| Fault | Where | What happens |
|---|---|---|
| Reflect Type | `engine/src/tracker.js`, `-start` with `typechange` | Showdown sends `-start / typechange / [from] move: Reflect Type / [of] ...` without a type list. The tracker takes the `[from]` text for a type, and the encoder refuses the position: `types "frommovereflecttype" is not in the dictionary`. |
| Reflect's turns | the observation's `own_reflect_turns_left` | One game in 6,000: `history: own_reflect_turns_left has no known/unknown marker but is unknown`. Not traced further. |

C13 asks for 200 finished games of 200. Its fixed teams include a Latias with Reflect Type, so 2 games are unplayable and C13 reads FAIL. The builder has left Reflect Type out since 2026-12-26 (see above).
