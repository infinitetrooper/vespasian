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
| Determinism (V8) | identical tables | same choices and moves; tables differ by up to 1.2e-7 | **FAIL** as written |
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
