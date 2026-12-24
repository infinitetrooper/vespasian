# V2 package W1b: the observation and the calculator's input on rare mechanics

Follows `w1.md` ("For later packages"). All runs on the cloud machine with `VESPASIAN_CALC_VERIFY=1` and `OMP_NUM_THREADS=1`. Nothing under `calc/` and nothing in `engine/src/bot/` changed.

## What was wrong and is fixed

| Fault | Fix |
| --- | --- |
| Open sheets: two opponents that Skill Swap with each other kept their old abilities | `obs4/index.js` tells the Tracker that the sheets are open. With closed sheets it does not: two closed games that differ only in the swapped abilities give the same observation (test) |
| Spikes and Toxic Spikes were read as one layer after Court Change | The layers change sides with the hazards |
| An own Pokemon in another form (Aegislash, Morpeko, Castform) had its first form's species, base stats and types | The form the lines show. Its `stats` were right already: the request gives the present form's |
| The calculator's input gave an own transformed Ditto the opponent's exact hidden stats | `calc/state.js`: those stats are null, "not known" (below) |
| The same leak through Power Split, Guard Split and Speed Swap with an opponent (whoever used it) | The same rule. Found here |
| In the middle of a turn, the input told a player that an opponent had chosen Counter or Mirror Coat before it was used | Left out at a decision until the move's line is shown. Found here |

`engine/test/v2_obs4.test.js`: 12 tests. On the code before W1b, 10 fail; the other two (closed Skill Swap; a transformed Ditto's observation) guard what was right.

## The transformed Ditto

**What the player is shown.** Showdown's request gives `baseStoredStats` (`sim/pokemon.js`, `getSwitchRequestData`), which Transform does not change (`setSpecies(..., isTransform)`). So a player's request goes on
showing Ditto's own stats, never the copied ones. Power Split, Guard Split and Speed Swap do not change it either.

**Was it a choice?** No. `docs/decisions.md` has "Own side: everything" for the state reader (Phase 3, U2) and nothing about Transform or these moves.

**Why null, and not what the bot does.** `bot/protocol_state.js` keeps Ditto's own stats in the input. That leaks nothing, but the facts are then false. Ditto as a Kingambit, against a Tyranitar:

| Fact | True | Bot's way | Now |
| --- | --- | --- | --- |
| Ditto's Iron Head on Tyranitar | 80 to 144 | 36 to 66 | not computed |
| Tyranitar's Low Kick on Ditto knocks out | not certain | certain | not computed |

The narrowing also reads this input. With false stats it can rule out the opponent's real spread; with unknown stats it rules out nothing (test). What does not need the stats (types, immunity, fixed damage such as
Night Shade, HP, moves, ability) is still computed. Stats copied from or mixed with the player's own partner stay exact, and so does Power Trick, because the player can work those out.

Limits: one unknown stat makes all five null, because the input holds all or none (Speed Swap hides the other four too). A Mega Evolution what-if after a split is "not computed" though its stats would be known.
The max-damage bot reads the same input, so its Ditto, once transformed into an opponent, now has no scored attack and picks at random. Before, it used the hidden stats. V1's fixture games have no such case.

## Training's input against the bot's

650 games of random legal teams (`soak.legal_teams`, seed 77), 22,608 positions, open sheets:

| | Positions that differ |
| --- | --- |
| This branch | 169 |
| of these, the bot's own stats (Transform, Power Split, Guard Split, Speed Swap, Power Trick) | 133 |
| the other four causes below | 36 |
| The bot changed in a scratch copy to follow the stats rule | 36 |

(9 more are the accepted Illusion cases, which the harness leaves out.) `w1.md` had 40 in another set of games. The number is higher now because the bot does not follow the new rule yet.
In the same run, 21,308 observations were compared with Showdown's state: hazard layers, form, ability and own stats all right, 0 faults (an opponent's side with an Illusion user left out).

### For package W6 (`engine/src/bot/protocol_state.js`): not edited here

1. **Own stats (133).** The request's stats are only right while nothing has moved them. After `-transform` into an opponent, or a Power Split, Guard Split or Speed Swap with one, they must be null, and the input must
   give `stats: null`, not `{}`. With the player's own partner: copy, average rounded down (attack and special attack; defense and special defense), or swap the Speeds. The request must not put them back.
   Leaving the field, fainting and a change of form do, also for a Pokemon whose stats are null. Power Trick swaps attack and defense, and again when Baton Pass takes it over.
   A change of this kind was tried in a scratch copy and removed all 133.
2. **Own Counter and Mirror Coat (15 positions, 1 game).** Very likely also the "narrowing" case of `w1.md` (4 positions in another set of games; that game was not replayed). The fault is not in `protocol_narrowing.js`: the input at the start of the bot's own Counter lacks
   the `counter` volatile, so the calculator expects 0 damage, every bucket is contradicted and the narrowing starts again from nothing.
3. **A stat drop at -6 (12, 1 game).** `-unboost|X|spd|0` means the move failed. The bot counts it as a hit, so Stomping Tantrum shows half its power the next turn.
4. **An opponent's Counter once its line is shown (1).** For the rest of that turn training's input has the `counter` volatile (the player knows it by then); the bot's has not.
5. **Fling with a berry (8, 1 game).** The target eats the berry without a line of its own. The bot misses "ate a berry", and with Ripen the halved damage.

## V1 fixture: 56 of 5,000 positions, one cause

`python -m tests.v2.make_v1_fixture --check` before: 0 differ. After: 56 differ, in 13 games. Old and new texts were compared field by field: in all 56 the only change is an own Aegislash in blade form, which is now
`aegislashblade` with its base stats, and was the shield form. Facts, options and game course are the same. The new value is the real one, and the opponent's Aegislash was already read this way.

| Game | Positions |
| --- | --- |
| 8 | 198, 200, 202 |
| 9 | 216, 218, 220, 222 |
| 12 | 275, 277, 278 |
| 15 | 337, 339 |
| 40 | 914, 922, 925 |
| 41 | 943, 945, 947, 949, 953, 955, 957 |
| 43 | 991, 993, 995, 997 |
| 55 | 1267, 1268, 1270, 1272, 1274, 1276, 1278, 1280, 1282, 1284 |
| 68 | 1583, 1584, 1586, 1588, 1590 |
| 79 | 1857, 1859, 1861, 1863 |
| 116 | 2749, 2757 |
| 204 | 4847, 4850, 4852, 4856, 4859 |
| 205 | 4875, 4877, 4879, 4883 |

The fixture was made again; `--check --python` then gives 0 differences for both encoders. V1 was trained with the old reading, so in the benchmark it sees its own blade form named correctly for the first time.
Whether that changes its strength was not measured.

## Checks

| Check | Result |
| --- | --- |
| `python -m vespasian.v2.soak --games 3000 --seed 11 --rules open --processes 1` | PASS: 3,000 finished, 0 unplayable, 0 discarded, 0 tainted; 106,779 decisions, 950 s |
| `python -m vespasian.v2.soak --games 1000 --seed 12 --rules closed --processes 1` | PASS: 1,000 finished, 0 of everything else; 35,728 decisions, 361 s |
| `tools/v2/regress.sh` on the 78 test files that touch this code (engine readers, calculator, bot, `tests/phase4`, `tests/v2`) | 963 pass, 3 fail: 2 in the baseline list, and the fixture test before the fixture was made again. Run before the last change (the Counter line rule) |
| The same on the 24 files nearest to the change, at the final code | 261 pass, 0 fail |
| Max-damage bots, 44 games of teams with Ditto or a stat-moving move | 1,190 decisions, 199 with own stats not known, no error |

Not run: the full regression, and a formal Phase 3.

## Not in W1b's files, still to do

- `engine/src/harness/calc_state.js` (check 3.15a) expects the own stats of the battle always, and an opponent's Counter volatile always. On random legal teams it now reports a mismatch wherever the player cannot
  know them (105 in 5,222 positions, all of them own stats; none in the test-only form with true spreads). It must be told the new rule before the next formal Phase 3. It was not changed here.
- `docs/decisions.md`: the rows below.

## Decision rows (for docs/decisions.md)

| Decision | Choice | Notes |
| --- | --- | --- |
| MD V2 own stats made from an opponent's (2026-12-24) | null in the calculator's input: Transform into an opponent, Power Split, Guard Split and Speed Swap with one | The request never shows them. Ditto's own stats would give false facts and unsound narrowing |
| MD V2 Counter and Mirror Coat chosen but not used (2026-12-24) | Left out of an opponent's entry at a decision until the move's line is shown | It told which move was still to come |
| MD V2 own forms (2026-12-24) | The observation gives an own Pokemon the species, types and base stats of its present form. A transformed one stays its own species | Changes V1's inputs in 56 of 5,000 fixture positions (own Aegislash in blade form) |
| MD V2 Skill Swap between two opponents (2026-12-24) | Read when the game's rules are open | Completes the W1 row |
