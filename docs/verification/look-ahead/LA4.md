# LA4: look-ahead in real games

2026-12-24, cloud container, 4 cores, no other job. Plan: `docs/think-ahead-plan.md` 4.5 to 4.7, 5, 7 (LA4), 8. Status: **all marks of this package hold.** A
side of a league, evaluation or comparison game can look ahead (play mode). The frames and the actor's side of advice mode work too; training on the advice is LA6.

**First strength number with the product code:** snapshot 17 of the stand-in at depth 1 against itself at depth 0 scores **72.0%, 95% interval 66.0 to 78.0** (100
team-swapped pairs, top-25 pool, seed 41724). It speaks for a 944k model after about 4 hours of training, open sheets, and nothing else.

## What was built

| File | What |
|---|---|
| `engine/src/lookahead_seam.js` | `forWorker`: the worker's side of the frames. It makes the root text, runs the engine and holds a game's end for advice |
| `vespasian/lookahead/driver.py` | `Driver`: which decisions are looked ahead, the frames, the model rows, the move, the fallback; `looked()`: tables to policy |
| `vespasian/league/compare.py` | `python -m vespasian.league.compare` |
| `engine/src/harness/lookahead_probe.js` | Check LA2.5 in a real worker, preloaded from outside so the product holds no code for it |
| `engine/src/worker.js` | 18 lines: start, end, discard, the two frames, own step counts |
| `vespasian/bridge/server.py` | `la_eval` and `la_done` go to the batch policy; an answer may be a frame, or a tuple of frames and an index |
| `vespasian/league/play.py` | `play_games(look_ahead=, keep=, on_result=)`; teams from `pack:PATH` |
| `vespasian/selfplay/actor.py` | `SideRole.look` |
| `vespasian/league/model_api.py` | `predict`: the prediction head, for `opp_model` "predict" |
| `vespasian/model5/onepass.py`, `engine/src/stepcount.js`, `engine/src/readback.js` | 5.12d, e and f |

    VESPASIAN_CALC_VERIFY=1 python -m vespasian.league.compare --a V.pt --b V.pt --look-ahead-a depth=1 --pairs 100 --seed 41724 --teams top25 --out DIR

It prints a line every 30 s and writes `result.json`, `games.jsonl` and `looks.jsonl` (every look-ahead with its tables). It runs on the Mac's GPU if there is one
(not tried) and takes models of any size.

## Results

| Check | Mark | Result |
|---|---|---|
| V1 (a), against commit 5e4f418, without `look_ahead` and with both depths 0 | every sha256 equal | Equal, both ways: the golden version's outputs and game, all 682 frames of a 20-game bridge session, the records of 200 evaluation games, 100 ring records and 20 evaluation games of the actor, the weights after one PPO update on those records. The old commit gives the same hashes twice |
| V1 (c), 5.12e | no new field, 0 modules loaded | Met: worker (`require.cache`, read by the 9.11 readback) and Python (`sys.modules`), also with depth 0 given. The readback does report a worker that looked ahead |
| 5.12a to c at depth 0 | unchanged | Pass, final code: the 5.12 run functions called directly (dev size, not `verify phase-5`): 1,000 games with 6,218 decisions, 1 pass each; 200 games replayed, 0 step differences, 0 copies; scan 0 hits in 397 files |
| 5.12d | 0 hits, one door | 0 hits. A second way in, or the door required outside its branch, is a hit (planted) |
| 5.12f | rows tied to decisions, at most `max_leaves`; own battle's steps equal the replay's | Pass over 180 games, 1,370 look-aheads: 0 step differences, 0 copies of the real battle, 26,806 rows all tied, at most 19 a decision at depth 1 and 56 at depth 2 |
| LA2.5 in the worker | about 1,000, 0 differences | 0 in 1,370 when the text is written; 0 in 1,237 over the whole run. In the other 133 the opponent's choice arrived during the run (both seats looked ahead), so there was nothing to compare |
| 20 pairs, depth 1 against 0 | no crash, option among the candidates, record replays | Pass: 0 deaths, 0 replayed, 0 tainted; every record gives the same policy again |
| Same schedule and seed, same games | equal | 100 of 100 games equal with 2 games at once and with 20 or 40; 875 look-aheads, 0 different moves |
| Worker killed in the middle of a look-ahead | game replayed, nothing hangs | Pass; the replayed game is the one of the undisturbed run |
| Out of time (`budget_ms` 1) | raw policy | Every decision falls back, and the games are exactly those of depth 0 |

In the strength run 1,389 of 1,389 turn decisions were looked ahead (the top-25 pool has no Illusion user), 0 choices were refused, 5.12 passed, and the look-ahead
played another move than the raw policy had drawn in 48% of them. The prototype scored 66.3% (63.1 to 69.6) on
the 105-minute snapshot, an earlier one, so the two numbers are not the same measurement. They do not contradict each other.

## Speed

Snapshot 17, depth 1, 6 candidates, 3 replies, CPU model, whole matches with about 8 s of start-up in them.

| Games at once | Look-aheads a second | Mean ms each | 90th percentile |
|---|---|---|---|
| 1 | 3.5 | 174 | 247 |
| 8 | 12.8 | 358 | 503 |
| 32 | 12.9 (60 pairs), 15.1 (100 pairs) | 1,441; 1,371 | 2,433; 2,179 |
| 96 | 13.7 | 4,048 | 6,679 |

- The time of one look-ahead with many games is mostly waiting for the others. One at a time is the figure to hold against V5: 174 ms (mark 200) and 553 ms at depth
  3 (mark 750; 847 at the 90th percentile).
- All 4 cores are busy from 8 games on. The workers are the limit: about 0.25 CPU-seconds a look-ahead, with the ordinary decisions of both sides and the start of 8
  workers included. Python used 26 CPU-seconds in 65 s.
- Rows share batches with ordinary decisions: 26,271 rows in 1,802 passes of the strength run, about 15 a pass.

## What is guaranteed about reproducibility (A14)

- The look-ahead's seed and the draw of the move come from the game's seed, the seat and the number of the look-ahead in that game.
- The model's output for a row moves with its batch: up to 3.9e-7 in the tables here. Averages and the ranking of options are rounded to 1e-5, which keeps equal options
  equal. **Rounding does not make a move certain:** a draw can still fall between two nearly equal borders. Estimate: 1 look-ahead in 100,000. Seen: 0 in 875.
- When both seats look ahead, a turn's two choices can stand in the record in either order, by which reported first. The battle takes them together.
- What was played is exact: the replay record, and `looks.jsonl`.

## Deviations from the plan

- A decision waiting for its look-ahead is not held in the bridge (`None`); it is answered with the `la` frame, and `la_done` with the move. Nothing is offered again.
- The raw policy's move is always drawn first, as at depth 0. A fallback plays that move, so it is exactly the depth 0 decision.
- `la` carries `value`; `la_eval` carries both positions and token keys for "predict"; `la_done` has `finished`, `refused` and `cut`. Settings travel in the game frame only.
- Worlds are combined over the candidates complete in the fullest world; a world cut short beside it does not count. With `equilibrium`: the mean of each world's mix.
- Prediction rows get passes of their own: they need another call of the model.
- The Python tests were written before `driver.py`, the worker tests before `forWorker`; `test_play_la.py` and `test_actor_la.py` came after the code.

## Regression

- `tools/v2/regress.sh`, one full run, 2,494 s: 2,897 passed, 29 skipped, 22 failed. 21 are the baseline's names; **1 was new**:
  `tests/phase5/test_hold5.py::test_the_bridge_drops_a_held_frame_whose_game_has_ended`.
- Cause: the new "advice before the game's end" line in `server.py` read `d["t"]` of a held frame that has none. Now `d.get("t")`.
- After the fix the whole suite was **not** run again. Run again, 66 tests, all pass: `test_hold5.py`, `test_bridge.py`, `test_frames5_bridge.py`, and the look-ahead's
  `test_driver.py`, `test_play_la.py`, `test_actor_la.py`. The depth 0 identity was run again too: every hash equals the one before this package.
- `test_play_la.py` took 374 s of the 570 s a part may take, so the actor's and the command's tests moved to `test_actor_la.py`.

## Found on the way

- The actor draws all moves from one random stream, and a draw uses as many numbers as the batch is wide. The advice rows made batches wider and so changed the
  moves. The width is now that of the decisions alone.
- Advice arriving in the same read as the game's end was dropped. The server now hands it over first.
- With `max_leaves` too small for two complete candidates (12 at depth 3), every decision plays the raw policy, counted as `incomplete:max_leaves`. The defaults are enough.

## Decision rows for LA7

| Decision | Why |
|---|---|
| Draw the raw move first, always | A failed look-ahead changes nothing, not even the random stream |
| Look-ahead frames are ordinary items of the batch policy | One seam in the bridge; rows join the next pass by themselves |
| The check of the real battle sits outside the product | 5.12d stays strict: no line on the decision path may serialise a battle |

## Open

1. LA5: use `Driver.wants`, `start` and `done`; for closed seats the root text comes from `fromPlayer`.
2. LA6: set `Driver.picked` (which decisions) and `Driver.on_target` (key, indices, probabilities); give the learner's `SideRole` a `train` block. All advice of a
   game arrives before its `on_end`.
3. LA6: with advice the ring holds the same positions and moves, but values and log-probabilities can differ in the last digits (under 2e-6), because rows share
   batches. Byte equality needs passes of their own for advice. With many games at once the actor's moves are not reproducible today either.
4. V2 merge: closed seats answer `unsupported:closed`; `profile` is null and the shipped bucket table is used, so pack teams are sampled from the wrong spreads
   until the profile's table is passed to `open`.
5. The Mac's GPU was not tried.
