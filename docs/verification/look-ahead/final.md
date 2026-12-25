# Look-ahead: final verification

2026-12-24 to 25. Cloud container, 4 cores, this verification the only job (speed was measured with nothing else running). Branch claude/project-thread-tisvbn at 6e467ff,
compared where said with origin/claude/project-thread-3jftk5 (V2) at 81ce988. Marks are those of `docs/think-ahead-plan.md` sections 5 and 8. None was changed.
No run was repeated with another seed.

Every command: from the repo root, `VESPASIAN_CALC_VERIFY=1 OMP_NUM_THREADS=1`, Python `/home/user/venv/bin/python` (`$P` below). Scripts and raw results: `/home/user/ta/final`.
`M9` and `M17` are `/home/user/ta/la4/snap-009.pt` (2.25 h of training) and `snap-017.pt` (4.25 h), a small 944k stand-in model.

## Summary

| Check | Mark | Result | |
|---|---|---|---|
| Regression | no new failing name | 13 new: 6 also fail on V2, 7 are look-ahead tests | **FAIL** |
| Leaks: producers, twins, in-place (V2 check) | 0 differences | 0 | pass |
| Planted leaks, open (`plants`, `run-plants`) | each reported | each reported | pass |
| Planted leaks, closed (`closed-plants`) | each reported | 5 of 6, the real battle seed was missed | **FAIL** |
| Faithfulness (V3): differences | 0 | 0 | pass |
| Faithfulness: turns replayed exactly | at least 97% | 100% | pass |
| Faithfulness: decisions not supported, Illusion games counted | at most 5% | 9.4% (all Illusion; 0% without them) | **FAIL** |
| Speed (V5), depth 1, open / closed | at most 200 ms | 176 / 179 ms | pass |
| Speed, depth 3, open / closed | at most 750 ms | 473 / 549 ms (closed 90th percentile 785) | pass (mean) |
| Strength S1: snap-009 depth 1 v 0 | at least 58%, lower end above 53% | 64.8% (61.5 to 68.2) | pass |
| Strength S2: snap-009 depth 2 v 0 | at least 58% | 65.0% (61.6 to 68.4) | pass |
| Strength S3 to S7 | no mark | table below | report |
| Determinism (V8) | identical tables | same choices and moves; tables differ by up to 1.2e-7. Guaranteed: the same rows are asked, and a row in the same model pass gets the same bits. Not guaranteed: which rows share a pass, and with it the last digit of a cell | **FAIL** as written |
| Depth 0 identity (V1) | every hash equal | equal (one intended new result key `depth`) | pass |

## 1. Regression

`PY=$P tools/v2/regress.sh --jobs 3 --retry --out /home/user/ta/final/regress`

4,505 s. 3,733 passed, 30 skipped, 28 failed: 15 in the baseline list, **13 new**, 0 flaky.

### New, and also failing on V2 (not from this feature)

Run in a worktree of 81ce988 with its own `tools/v2/regress.sh --jobs 1` on the same files (the worktree was removed afterwards).

| Test | Error | On V2 |
|---|---|---|
| `engine/test/v2_belief.test.js` calibration | `train all, 1 shown: {"right":0.8673,"mean":0.7294,"bias":-0.1379,"ece":0.143,...}` | fails, same numbers |
| `tests/phase5/test_switch_trial5.py::test_a_change_in_v1s_folder_is_told_first` | `assert 2 == 1` | fails |
| `tests/phase5/test_switch_trial5.py::test_a_trial_stops_goes_on_and_leaves_v1_alone` | `assert 2 == 1` | fails |
| `tests/phase5/test_switch_trial5.py::test_the_small_trial_of_the_tests_keeps_the_real_rules` | `assert 2 == 0` | fails |
| `tests/phase9/test_switch.py` | part timed out, no end after 570 s | times out too (29 passed before the limit) |
| `showdown-live/tests/test_ladder10.py::test_a_closed_terminal_finishes_the_open_game_and_then_stops` | `subprocess.TimeoutExpired` | fails |

`test_switch.py` did not finish on either side, so its later tests were not run here.

### New, from this feature (these tests do not exist on V2)

| Test | Error |
|---|---|
| `engine/test/lookahead_leak.test.js` LA2.6 (small) | coverage assertion: 36 twin decisions with changed item, ability, move or sheet, needs more than 40. 0 differences, 0 revealed leaks |
| `engine/test/lookahead_worker.test.js` two input profiles in one game | every decision `unsupported:ability:opportunist` |
| `engine/test/lookahead_worker.test.js` closed game with one neutral seat | the seat that should look ahead never does (`opportunist`, `slot:futuremove`) |
| `showdown-live/tests/look_ahead.test.js` the move comes from the table | move 2, expected 4 |
| `showdown-live/tests/look_ahead.test.js` a brain that never answers | `unsupported:ability:opportunist`, expected `budget` or `late` |
| `showdown-live/tests/look_ahead.test.js` no time, a failing row, an engine error, a nonsense move | `unsupported:ability:opportunist`, expected `error:gone` |
| `showdown-live/tests/look_ahead.test.js` a game that ends | `unsupported:ability:opportunist`, expected `ended` |

Likely cause: the latest merge of V2 (6e467ff, its commit dd0cec7) rebuilt `tests/v2/fixtures/tiny-pack`. These tests take teams from it by position, and the first two teams without
Illusion now both hold Opportunist, which the look-ahead refuses by design (25 of the 406 such teams do). That explains the 6 worker and bot failures. For the LA2.6 count the new pack
is the likely cause but was not confirmed. So these read as stale tests, not as wrong moves, but what they are meant to check (fallbacks, budget, two profiles) is **not being checked** now.

## 2. Leaks and faithfulness

`T=engine/tools/lookahead_leak.js`

| Command | Mark | Result |
|---|---|---|
| `node $T --check producers --decisions 10000 --seed 905101` | 0 differences in at least 10,000 | 0 in 10,000 (539 games, 36 Illusion games left out); 0 after hidden parts were changed; battle untouched in 1,000 |
| `node $T --check run-twins --decisions 2000 --seed 905102` (open, complete `la.run`, depths 1 to 3) | 0 in at least 2,000 | 0 in 2,000 (537 pairs, 4,000 runs) |
| `node $T --check closed-twins --decisions 2000 --seed 905103` (text and `la.run`) | 0 differences, 0 leaks | 0 in 2,005; 0 leaks in 4,010 checks. 620 of 4,010 runs not supported |
| `node $T --check run-inplace --decisions 1000 --seed 905104` | 0, battle untouched | 0 in 1,000; 0 touched |
| `node $T --check plants --decisions 400 --seed 905105` | every plant reported | passes. `counters`: 400 in the producers check, only 1 with the battle changed in place, 0 twins. `shadowTruth`: 0 in place (it is in the lines, not the battle) |
| `node $T --check run-plants --seed 905106` | every plant reported | all 3 reported |
| `node $T --check closed-plants --seed 905107` | every plant reported | **FAIL (exit 1).** Reported: believed item (5 twins), believed moves (24), believed ability (12), input item (5), true spread bucket (60). Missed: `prng`, 0 of 150 |

The missed plant: games with another battle seed part from each other at once, so this run held no twin decision of kind `seed`. LA7.md saw the same miss at a lower count. The open run of the
same plant (`run-plants`) reports it (9 twins and 60 of 60 changed in place). It is a weak check, not a seen leak, but it did not catch its plant here.

The worker twins, closed worlds and closed leaves checks of LA7 were not rerun here.

`node engine/tools/lookahead_fidelity.js --games 500 --seed 905120` (exit 1)

| What | Count |
|---|---|
| Turn decisions | 7,032 in 500 games (44 Illusion games, 662 decisions) |
| World read back as the player's input | 0 different of 6,370 |
| Legal choices | 0 different of 6,370 |
| Turn really played | 6,390 of 6,390 exact |
| Not supported, without Illusion games | 0 |
| Not supported, with them | 9.4% (mark 5%): **missed**, as LA1 reported (7.6% there) |

## 3. Speed

One game at a time, `M17` with look-ahead against itself without, 20 pairs each, quiet machine.

Open: `$P -m vespasian.league.compare --a M17 --b M17 --teams top25 --in-flight 1 --pairs 20 --look-ahead-a SETTING --seed SEED --out DIR`

Closed: the same through `/home/user/ta/final/closed/compare_closed.py` with `--settings-a S --settings-b S --rules closed --teams pack`, `S=/home/user/ta/final/closed/tiny-closed.json`
(md-v2 settings with the tiny pack and input version 1). **The product refuses `M17` in closed games** ("may play open sheets only": it was made for the older inputs). The scratch script
switches that one guard off, and nothing else. All closed figures (here and S7) are made this way and say nothing about a real closed-sheet model.

| Sheets | Setting | Seed | Looked ahead | Mean ms | 90th percentile ms | V5 mark |
|---|---|---|---|---|---|---|
| open | depth=1 | 906101 | 332 of 332 | 176 | 234 | 200: pass |
| open | depth=2 | 906102 | 329 of 329 | 329 | 492 | none |
| open | depth=3 | 906103 | 267 of 267 | 473 | 718 | 750: pass |
| open | depth=1,opp_width=1 | 906104 | 245 of 245 | 83 | 111 | none |
| closed | depth=1 | 906111 | 248 of 393 | 179 | 236 | 200: pass |
| closed | depth=2 | 906112 | 244 of 390 | 398 | 537 | none |
| closed | depth=3 | 906113 | 304 of 363 | 549 | 785 | 750: pass on the mean |
| closed | depth=1,opp_width=1 | 906114 | 271 of 401 | 77 | 98 | none |

The mean is what the mark is held against here. At depth 1 one decision in ten takes more than 200 ms. The table of plan section 3.1 was not measured again.

## 4. Strength

Seeds were written into this file before the runs. Team-swapped pairs, 95% intervals, trimmed sampling, 32 games at once. All runs: 0 replayed, 0 tainted, one-pass check passed, 0 look-ahead errors.

`$P -m vespasian.league.compare --teams top25 --a M --b M --look-ahead-a A [--look-ahead-b B] --pairs N --seed S --out DIR` (S7: the closed command above)

| Run | Model | A | B | Pairs | Seed | A scores | 95% interval | Mark | |
|---|---|---|---|---|---|---|---|---|---|
| S1 | M9 | depth 1 | 0 | 300 | 906001 | 64.8% | 61.5 to 68.2 | 58%, low above 53% | pass |
| S2 | M9 | depth 2 | 0 | 300 | 906002 | 65.0% | 61.6 to 68.4 | 58% | pass |
| S3 | M17 | depth 1 | 0 | 500 | 906003 | 69.4% | 66.7 to 72.1 | none | |
| S4 | M17 | depth 2 | depth 1 | 500 | 906004 | 48.0% | 45.3 to 50.7 | none | no gain |
| S5 | M17 | depth 3 | depth 1 | 300 | 906005 | 45.8% | 42.3 to 49.4 | none | **worse than depth 1** |
| S6 | M17 | depth 1, opp_width 1 | depth 1, opp_width 3 | 500 | 906006 | 50.9% | 48.1 to 53.7 | none | no difference seen |
| S7 | M17 | depth 1 | 0 | 300 | 906007 | 57.5% | 54.3 to 60.7 | report only | closed, tiny pack, guard off |

- S4 and S5: deeper is not stronger with this model, and depth 3 is clearly weaker than depth 1. The interval of S5 lies wholly below 50%.
- S6: one reply did as well as three, at under half the time (83 against 176 ms).
- S7: 4,422 of 5,675 turn decisions were looked ahead (78%). Not looked ahead: opportunist 496, commander 233, illusion 182, battlebond 104, imprison 67, wish 66, stats 38,
  stockpile 32, futuremove 24, allyswitch 8, hp-percentage 3. This model never trained on closed sheets or on these teams.
- S1, S2: the plan asks for depth 2 against depth 1 with this model too. This verification's list did not include it.

## 5. Determinism

Three separate processes: `$P -m vespasian.league.compare --a M17 --b M17 --look-ahead-a depth=3 --pairs 1 --seed 906201 --teams top25 --in-flight 1 --out det/r1` (r2, r3).

11 look-aheads each. Candidates, priors, the final policy, the drawn move and the games are identical. The raw result tables are not bit-identical: against the first run, 10 and 9 of 198
cells differ, by at most 1.2e-7 (one step of a 32-bit float). Rounded to 5 decimals, as the product does before ranking, all cells are equal. LA4 says a model row can move with its batch;
that is the likely source. V8 says "identical tables", so it is reported as not met.

## 6. Depth 0 identity

`identity.py` (LA6 harness, copied from `/home/user/ta/la6`) and `identity2.py` (V2's own games, from `/home/user/ta/la7`), on a worktree of 81ce988 and on this branch: `$P identity.py REPO OUT.json [--off]`,
`$P identity2.py REPO OUT.json`. Their seeds are fixed inside the scripts (77, 78, 5, 6, 81).

| Compared | Result |
|---|---|
| Golden game, 682 frames of a 20-game session, 200 evaluation games (3,296 decisions), 100 ring records, the actor's evaluation games, weights and statistics after updates | equal, without a `look_ahead` setting and with both depths 0. Only difference: the match result has the new key `depth` |
| V2's own games, 16 each: open with two profiles, closed, closed against neutral | games and frames equal |
| Look-ahead modules loaded | 0 |

## Not run

Plan V6 (training smoke), the worker twins and closed world and leaf checks, strength with a model trained for closed sheets or V2's inputs, and anything on a Mac.

## After the fixes

2026-12-25, same machine, on 6fea633 (V2 at 705cf35 merged in) with the fixes in the working tree. The tables above stay as they were measured. No mark was changed. Raw results: `/home/user/ta/fix`.

### 0. The whole regression, once more

On a06bce1, the final code: `tools/v2/regress.sh --jobs 3 --retry`, 3,440 s. **3,790 passed, 30 skipped, 15 failed: all 15 are in the baseline list, 0 new, 0 flaky.**
The six names that also failed on V2 at 81ce988 pass here, `tests/phase9/test_switch.py` included (38 passed, 1,200 s).

### 1. The seven tests

At 6fea633 all seven pass again without a change, because V2 had rebuilt its tiny pack once more (256 teams). So they did depend on the pack. They now play fixed teams of their own
(`engine/test/fixtures/lookahead-teams.json`). LA2.6 compares 200 twin decisions, not 100, so that its count of more than 40 does not hang on luck; the number itself is unchanged.

The refused abilities, one by one:

| Ability | What it holds between turns | Now |
|---|---|---|
| Opportunist | A foe's raises, used up at the next move, switch-in or end of turn. Only a raise after the end of a turn can still wait | Supported. A decision with such a raise waiting is refused by name; the same now holds for Mirror Herb |
| Commander | Who is inside which Dondozo (Order Up reads it). A line shows it | Supported |
| Battle Bond | Whether it has worked this game. A line shows it | Supported |
| Gorilla Tactics, Neutralizing Gas, Truant | Not looked into further: no Pokémon of the format has them, so no game can check a rule | Still refused |

`node engine/tools/lookahead_fidelity.js --games 300 --seed 7 --turns 3 --forward 1 --holds ABILITY` (new option: one team of every game has the ability; Opportunist's foes raise their stats):

| Ability | Turns with it on the field, counted once for each player | Turns in which it worked | LA1.1 differences | LA1.3 exact |
|---|---|---|---|---|
| Opportunist | 1,216 | 50 | 0 of 4,211 | 4,240 of 4,240 |
| Commander | 1,316 | 35 started; inside a Dondozo in 438 | 0 of 4,525 | 4,604 of 4,604 |
| Battle Bond | 980 | 31 | 0 of 4,204 | 4,218 of 4,218 |

An earlier run (seed 6) had 4 wrong turns of 2,788: Order Up without its Tatsugiri. That was mended before the runs above. Ordinary teams, 500 games, seed 906340: 0 differences in 6,502, 6,516 of 6,516 exact.
With the Illusion games counted, 6.1% are not supported: the 5% mark is **still missed**, by Illusion alone.

Not supported on V2's tiny pack, the same 200 random games before and after (5,687 decisions, seed 7001):

| Sheets | Before | After | After, Illusion games left out |
|---|---|---|---|
| open | 18.8% | 13.0% | 7.2% (before 13.4%) |
| closed | 17.9% | 12.4% | 6.6% (before 12.4%) |

Played by `M17` with closed sheets (guard off as in S7, new pack, 100 pairs, seed 906350): 1,498 of 1,771 decisions looked ahead, 85% (S7: 78%). It scored 64.0% (58.6 to 69.4) against depth 0. S7's 57.5% is over
more pairs and on the older pack; the two are not the same test.

**Found on the way, in V2's reader of the lines** (`engine/src/bot/protocol_state.js`, closed sheets and the bot; two tests added). Mended: a Dondozo with a Tatsugiri inside was not marked; the Tatsugiri
stayed "inside" after the Dondozo fell or left; a fall by Perish Song after the end of the turn left the wrong status. **Open:** Dragon Darts against a Fairy type writes no line, and the reader then does not
know that the move failed (2 of 3,000 decisions in one run, seed 906323; the other two runs of 3,000 had none).

### 2. The configuration that leaked

`tests/lookahead/conftest.py` had changed `config.FROZEN` itself, and `ops/runcfg.py`, first imported during such a test, kept the changed copy. Now only the server that starts the workers is told.
`pytest tests/lookahead tests/v2/test_models.py` in one process passes, with a new test that the configuration still says 8.

### 3. The closed plant `prng`

The plant was in the text all along; the twins were blind to it. Closed teams leave genders open, Showdown draws them from the battle's seed and shows them at team preview, so every pair of kind `seed` parted
before its first decision: 60 of 60. This kind had never compared anything with closed sheets. Genders are now written down (57 of 60 pairs compare). The worker twins had the same gap, there also from the
shuffled sheets, and are mended too. Added: the change in place for closed seats (`--check run-inplace --rules closed`), which also changes the opponent's items, abilities and moves.

`--check closed-plants --seed 905107`, the seed that failed. Each plant must now be reported by both checks, in the text and in the run:

| Plant | Twins, text / run, of 150 | In place, text / run, of 60 |
|---|---|---|
| `prng` | 2 / 2 | 60 / 60 |
| believed item | 5 / 5 | 60 / 60 |
| believed moves | 33 / 32 | 60 / 60 |
| believed ability | 15 / 15 | 60 / 60 |
| input item | 5 / 1 | 60 / 40 |
| true spread bucket | 46 / 40 | 60 / 60 |

**All six reported: pass.**

### 4. Determinism

The run of section 5 three times more, with every model row and its pass written down. All three ask the same 672 rows. A row whose pass held the same rows in the same order had bit-equal answers in 1,223 of 1,223
comparisons. Of the 121 whose pass was made up differently, 82 differ. 9 and 13 of 198 cells differ, by at most 1.2e-7; moves and tables rounded to 5 decimals are equal. So the source is which rows share a pass, which
hangs on when frames arrive. V8 stays **FAIL as written**.

### 5. Reruns

| Check | Result |
|---|---|
| `engine/test/lookahead_*` (8 files) | 86 of 86 |
| `tests/lookahead` with `tests/v2/test_models.py` | 246 of 246 |
| `showdown-live` look-ahead and profile tests | 18 of 18 in Node; the Python ones pass |
| V2 and bot tests of the touched files (11 files) | 168 of 168 |
| Producers, seed 906311; Opportunist and Battle Bond held, 906312 | 0 of 2,000; 0 of 1,500 each |
| Producers, Commander held, seeds 906321 to 906323 | 0, 0 and 2 of 3,000 (Dragon Darts, above) |
| Open: complete twins 906313, in place 906314 | 0 of 302, 0 of 150 |
| Closed: complete twins 906315, and with Commander held 906341 | 0 of 307, 0 of 302; 0 leaks |
| Closed: in place 905204 and 906344 | 0 of 300, 0 of 150 |
| Worker twins, closed 906342, open 906343 | 0 of 93, 0 of 60 |
| Depth 0 against V2 at 705cf35 | every hash equal but one, without a setting and with both depths 0; the result key `depth` as before |

The one: the frames of V2's closed games differed in one of V2's own five recordings and in one of this branch's eight; all others are equal to each other, and the games always are. In this branch's odd recording one frame of 711 differs, in the count `f` of
decisions the worker answered alone, which goes out with whichever frame leaves next. That is the open question 5 of LA7.md: timing, not play.
