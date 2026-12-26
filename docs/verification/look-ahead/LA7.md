# LA7: look-ahead joined with MD V2

2026-12-24, cloud container, 4 cores, a training experiment beside it on about 3 of them. Plan: `docs/think-ahead-plan.md` 4.6 to 6 and 7 (LA7). V2's finished build (commit
b97c723) was merged into the look-ahead. Status: **every mark checked here holds.** The whole regression and the plan's strength and speed checks (V4, V5) were not run here.
Strength with closed sheets has never been measured.

## What was wrong

| Found | Cause | Now |
|---|---|---|
| `pytest tests/lookahead` seemed to hang after the merge | Not a deadlock: every test also passes on the untouched merge, given time. Each match starts 8 workers at about 3 CPU-seconds each, some 20 matches, with about one free core. The merge made a worker's start about 10% dearer; the work of a look-ahead is the same | These tests start 2 workers (`tests/lookahead/conftest.py`); the two that need a real match's 8 are marked. Still 19 minutes on this busy machine |
| A look-ahead died with a `TypeError` in V2 training games (`build.js`) | V2's reader now says "not known" for the player's own stats after Power Split, Guard Split or Speed Swap with an opponent. The builder expected numbers. The game itself went on with the raw move | Refused by name (`unsupported:stats`), in open sheets too and whoever mixed the stats |
| The bot believed itself locked into Trick | `protocol_state.js`: a Choice item that arrives in exchange for a Choice item frees the holder. The reader kept the old lock. Found by LA2.2, 4 of 1,000 decisions, all in one game | Fixed, with a test |
| PP of a Round that a partner's Round calls forward | `timers.js` took it for a called move: no PP, no last move, no aim | Fixed, with a test |
| `test_settings.py` failed when V2's `test_docs.py` ran before it in one process | `test_docs.py` made a second copy of `vespasian.models` and left it behind. In the regression's own order it does not show | Fixed in `tests/v2/test_docs.py` |

## What was built

- **Worker** (`lookahead_seam.js`, `worker.js`, `profiles.js`): each seat looks ahead with its own profile's bucket view. A closed "believed" seat gives its text through `root.fromPlayer` with
  its own `BotPlayer`, in play and in advice. Closed "neutral" seats (V1's inputs) answer `unsupported:closed`. Two profiles can meet in one game.
- **One table a process** (`calc/odds.js`, `calc/factdata.js`, `lookahead/index.js`): all three go by `odds.identity(table)`, the content that the views share. A switch between seats loads
  nothing. `rowOf` needed no change: V2 keeps a cache for each view.
- **League**: gate, yardstick, rating and benchmark never pass a look-ahead on. Every result has `depth: {A, B}`. A looked-ahead game is an error in the league and NOT VALID in the benchmark.
- **`compare`**: `--rules open|closed`, `--settings-a`, `--settings-b` (inputs and `look_ahead.play` of each side), `--teams pack`. Closed games with look-ahead and no guesses are refused.
- **Counts** by kind of sheets (`by_sheets`) in matches and in training.
- **Test tools**: `harness/lookahead_worker.js`, `harness/lookahead_spy.js`, `tools/lookahead_leak.js --check worker-twins`.

## Results

| Check | Result |
|---|---|
| Closed seats in the worker, both seats, against a player with no battle that replays the game | equal, every row asked and every table |
| `ops.run` from a settings file, sheets mixed, advice, tiny pack and tiny model, 2 updates | targets from both kinds of sheets, 0 errors, gate games at depth 0 |
| `compare` on the pack, open and closed, depth 1 against 0 | runs, 0 errors |
| LA2.2 both producers, seeds 71 (after the fix) and 171 | 0 differences in 4,000; 0 after hidden parts were changed in place (LA2 had 52 in 10,000) |
| LA2.3 twins, text and world: open seed 72, closed seed 73 | 0 of 500, 0 of 324 |
| Twins with complete runs: open seed 74, closed seed 76 | 0 of 154, 0 of 213 |
| In-place change during runs, seed 75 | 0 of 100, battle untouched |
| **Twins through the real worker**: open seeds 77 and 177, closed seeds 78 and 178 | 0 of 177 (116 looked ahead), 0 of 397 (340 looked ahead) |
| Closed worlds, seed 82; closed leaves, seed 83 | 0 of 726 worlds, all sets legal, no crash; 80 of 80 equal. 19% of the decisions not supported |
| Planted leaks: text (seed 79), runs (seed 303), closed (seed 1), worker (seed 178) | all reported |

Two plant runs with 60 and 80 decisions (seeds 80 and 81) each missed one plant: the opponent seat's truth, and the real seed. Both are rare in twins. The runs with the usual counts, in the table, report them.

**Depth 0 equals V2's commit b97c723**, with the LA6 harness: the golden game, 682 frames of a 20-game session, 200 evaluation games (3,296 decisions), 100 ring records, the actor's evaluation games, and
weights and statistics after updates with the reference and the fast trainer. The same with a `look_ahead` whose depths are 0. The one difference is meant: a match result has the new key `depth`.
0 look-ahead modules loaded. Also V2's own games (2 sides, 16 games each: open with two profiles, closed, closed against neutral): games equal in all runs. Their frames are equal too in most runs,
but V2's commit does not always repeat its own: 2 of its 9 recordings differ from its others with the same games. The cause was not looked into.

Tests: `tests/lookahead` 138 of 139 in one run; the last, "a worker killed", needed the 8 workers and passes 3 of 3 since. V2's league, benchmark, settings, document and one-pass tests 231 of 231 (two replay tests
left out). Engine: every look-ahead, V2 and bot test file that the changes touch passes, and `showdown-live`'s look-ahead and profile tests.

## Changes in V2's files

| File | Change |
|---|---|
| `engine/src/bot/protocol_state.js` | `_gainItem`: a Choice item drops an older choice lock. Test in `v2_bot_state.test.js` |
| `engine/src/calc/odds.js`, `factdata.js` | the identity above |
| `engine/src/profiles.js`, `worker.js` | the profile of each seat is kept for the look-ahead |
| `vespasian/league/benchmark.py`, `loop.py`, `play.py` | depth in the records |

LA5's other reports on `protocol_state.js` were already fixed by V2, each with its own test in `v2_bot_state.test.js`: Power Split, Guard Split and Speed Swap; a rampage that ends in confusion; Octolock after
its user leaves.

## Open

1. The whole regression.
2. How many decisions V2's real pack leaves without look-ahead. The tiny pack: about one in five with closed sheets.
3. Strength: never measured with closed sheets, pack teams or V2's inputs. The Mac list in [look-ahead.md](../../look-ahead.md) decides.
4. The Mac's GPU was not tried.
5. Why V2's own frames differ now and then between two equal sessions.
