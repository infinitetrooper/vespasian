# V2 package W6b: PR 6 finished, and the bot reads the lines as training reads the battle

All runs on the cloud machine with `VESPASIAN_CALC_VERIFY=1` and `OMP_NUM_THREADS=1`. Nothing connected to the real Showdown server. Nothing under `calc/` changed.

## Part A: the merge of PR 6

| Item | Now |
| --- | --- |
| A bot on a real server while `VESPASIAN_CALC_VERIFY` is set | Refused in `showdown_live/run.py` (`addresses()`, `run()`, `login_only()`), before anything connects. Tests: `tests/v2/test_w0b.py` |
| Closed games in the ladder and result records | Flagged off-training only for a model that did not train on closed sheets |
| One local game with the odds the model file names | Ported to `showdown-live/tests/test_model_file.py` |
| A `believed` V2 model in closed sheets | Plays a whole game against the local test server with its guesses. The test reads the recorded inputs |
| `v2_bot_profile.test.js`, the brain test | Repaired, ported |
| `tools/v2/regress.sh` | Also runs `showdown-live/tests` (Python and node). A test holds it there |

`baseline-failing.txt`: one entry has its new path (the LAN address test of `test_safety8.py`, which needs `/sbin/ifconfig`). It failed before under the old path.

## Part B: the bot path against training's

Random games of random legal teams, open sheets, every decision with more than one choice. Compared: the calculator's input, the narrowing's buckets, and what the model is given.

| | Positions | Model input differs | Only the calculator's input or the buckets differ | Illusion cases left out |
| --- | --- | --- | --- | --- |
| Before (seed 77, 700 games) | 24,834 | 72 | 2,504 | 150 |
| **After (seeds 77 and 577, 950 games)** | **33,327** | **0** | **66** | 127 |

Seed 577 was not used while fixing. Seeds 177, 277 and 377 (450 games each) were, and led to more fixes: in the run of seed 377 ten positions of one game still differed (Protean after a Mega Evolution, now fixed).

### The 66 that are left

All of them were looked at. None changes what the model is given.

| Cause | Positions | Why it stays |
| --- | --- | --- |
| The bench place of an opponent that hit with Future Sight and has left (`attackedBy[].slot`) | 35 | Not shown. Training's input knows it |
| A status move of an opponent's fails with no target shown, and there is a Substitute it may have hit | 13 | Not shown. Showdown counts "into a Substitute" as a success. The bot takes it to be aimed at the bot's side |
| Illusion that the harness's filter does not catch | 11 | The accepted Illusion limits |
| Outrage or Thrash of an opponent that is confused already, or cannot be, ends after two turns | 4 | Its end is not shown |
| The bot does not narrow on a transformed Pokemon, training does | 2 | Wanted. See "For W8" |
| A flinch in the middle of a turn | 1 | Not shown until the Pokemon fails to move |

### What was misread and is fixed (`engine/src/bot/protocol_state.js` unless named)

- **Own stats made from an opponent's** (Transform, Power Split, Guard Split, Speed Swap): `stats: null`, as in `w1b.md`. With the partner they are worked out exactly. They come back on leaving, fainting or a change of form.
- **Own Counter, Mirror Coat and Chilly Reception** are in the input from the start of the turn. An opponent's only once shown.
- **Whether a move worked**: a stat drop at the limit, a veil that blocks, a move into a Substitute, a failed Ally Switch, a crash, moves called by Copycat, Sleep Talk or Me First, Instruct, Dancer, Snatch.
- **Effects that need their user on the field**: Octolock and all the others that Showdown ties to a user were checked. Octolock, Mean Look and the like end when the user leaves.
- **Items**: Fling with a berry, Ripen, Pickup, Harvest, Recycle, Trick with an Unburden Pokemon, Cud Chew's count, Metronome under Magic Room.
- **Others**: Future Sight counts as a hit when it lands, the end of a rampage, Destiny Bond, Smack Down, Gravity on a flying Pokemon, Uproar, Beak Blast, Slow Start's count, Protean after a Mega Evolution, Greninja-Bond and Rockruff-Dusk.
- **`protocol_narrowing.js`**: no observation is made of a transformed Pokemon, with open or closed sheets. After Ally Switch, the bot's chosen moves go with their Pokemon. Before, it lost the order of moves (3 of the 72).

### The observation (`obs4`, `tracker.js`): both paths read these wrongly

- A berry eaten through Bug Bite, Pluck or Fling was taken for the eater's own item.
- A Round called by another Round did not reveal the move.
- An item that arrives while another is used up was lost or kept wrongly: Symbiosis against a resist berry, and White Herb from Trick or Switcheroo. Found here: 2 games in about 900.

Afterwards every item in the observation was compared with the battle's in 29,474 positions (teams with Illusion left out): 0 differ.

### The calculator's input (`engine/src/calc/state.js`)

- The cosmetic forms the calculator does not list are given under the form it lists (Florges-Blue as Florges).
- An opponent's Chilly Reception is hidden at a decision until shown, like Counter.

### Check 3.15a (`engine/src/harness/calc_state.js`)

It now expects what the player can know. Own stats must be null when an opponent's went into them, worked out by separate code from the player's view, and must equal the battle's in every other case. The tests show that a leaked number, a null where the stats are known, and a wrong number are all still found. With true spreads nothing changed.
On 400 games of random legal teams: 13,888 positions, both forms of the input, 0 mismatches. 88 of them have hidden own stats.

## Tests

- `engine/test/v2_bot_state.test.js`: 42 tests (new). At every decision of a scripted game both inputs must be the same, field by field. One case states the bench place limit.
- `engine/test/v2_calc_state.test.js`: 5 tests (new).
- `engine/test/v2_obs4.test.js`: 3 more tests.

Regression (`tools/v2/regress.sh`), only the files that touch this package:

- Node, 41 files: 0 failed.
- `showdown-live/tests`, `tests/v2`, and the files under `tests/phase4`, `phase5` and `phase8` that use the observation, the bot or the reader: 746 passed, 2 skipped, 3 failed.

| Failure | Cause |
| --- | --- |
| `showdown-live/tests/test_safety8.py`, the LAN address test | In the baseline list (`/sbin/ifconfig` is missing on this machine) |
| `tests/v2/test_schema2.py::test_a_v1_version_loads_for_open_sheets_only` | **Not from this package, still open.** It fails the same way on the merge commit 8938620, before any change here. `league/export.py` refuses a version 2 model without an input profile, and the test exports one |
| `showdown-live/tests/test_ladder10.py::test_a_closed_terminal_finishes_the_open_game_and_then_stops` | A timeout in the parallel run. It passed 4 times out of 4 alone, so probably the load of the machine |

## V1 fixture

`python -m tests.v2.make_v1_fixture --check`, before and after: 5,000 positions compared, 0 differ (Rust and Python). It was not made again.

## For W8 and others

- `engine/src/calc/ingame.js` still narrows on an opponent's transformed Pokemon, and in some cases on an own one. Such an observation can rule out the true spread. The bot no longer does it, so until `ingame.js` follows, the two differ there.
- Training's input holds a flinch and the bench place above before the player can know them. The calculator reads neither for its facts, and the model input was the same in every such position.
- The bot's guess about a hidden Substitute target only sets "its last move failed" (Stomping Tantrum, Temper Flare).

## Files changed outside the package's list

- `engine/src/calc/mode.js`: a comment.
- `engine/src/harness/bot_inputs.js`: `gameTeams(..., 'legal')`, added.
- `tests/v2/test_w0.py`: the test that the bot is in the regression.
- `docs/verification/v2/baseline-failing.txt`: the new path of one entry.

## Not run

The full regression and a formal Phase 3. The 33,327 positions are with open sheets. With closed sheets only the tests ran.

## Decision rows (for docs/decisions.md)

| Decision | Choice | Notes |
| --- | --- | --- |
| MD V2 the bot and transformed Pokemon (2026-12-24) | The bot's narrowing makes no observation of one, with open or closed sheets | Its stats are not those of its spread |
| MD V2 cosmetic forms the calculator does not list (2026-12-24) | Read as the form they are listed under, in training and in the bot | They fight the same |
| MD V2 check 3.15a (2026-12-24) | Expects what the player can know: own stats made from an opponent's null, an opponent's Counter, Mirror Coat or Chilly Reception only once shown | Follows the W1b rows |
| MD V2 an opponent's status move that fails with no target shown beside a Substitute (2026-12-24) | Taken to have hit a Substitute on the bot's side, if there is one | The line hides the target |
| MD V2 a bot on a real server (2026-12-24) | Refused while `VESPASIAN_CALC_VERIFY` is set | Moved with the bot to `showdown_live/run.py` |
