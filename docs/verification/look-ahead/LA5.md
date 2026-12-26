# LA5: look-ahead in the Showdown bot, and with closed team sheets

2026-12-24, cloud container, 4 cores shared with one other builder's jobs. Plan: `docs/think-ahead-plan.md` 4 to 6 and 7 (LA5), check LA2.6; V2's closed sheets:
`docs/v2-plan.md` 2.5. Status: **all marks of this package hold.** The bot can look ahead 1 to 3 turns, with open sheets and, for a model that plays closed sheets by
guesses, with closed ones. Nothing here connected to anything but 127.0.0.1. Strength was not measured.

## The bot

    python showdown-live start --look-ahead 2              a depth; or settings: depth=2,worlds=2,budget_ms=3000; or off

Names as in `look_ahead.play` (plan 4.1). Without the flag: the model's own block (its run folder's `settings.json`, or its exported file), else off. Settings given are
laid over the model's block. `budget_ms` 0 or left out means 5000; more than 30000 is refused.

| File | What |
|---|---|
| `showdown-live/src/look_ahead.js` | The client's side: root text, engine run, the time limit, the way back to the raw move. Loaded only when the brain says so |
| `showdown-live/showdown_live/look_ahead.py` | The setting; the brain's side around `vespasian.lookahead.driver.Driver`; rows of all games share forward passes (32 at most), and another game's decision goes before them |
| `client.js`, `brain.py`, `cli.py`, `run.py`, `livetest/session.py` | Small seams |
| `showdown-live/livetest/look_ahead_check.py` | Test tool: whole games and a report from their records |

- The raw policy always answers first, exactly as at depth 0: its win chance is the one said in chat and saved, its move the one played whenever anything is missing.
- The time counts from the server's request. The search gets it less a reserve (a fifth, 50 to 400 ms); a second timer sends the raw move if the brain is busy at the end.
- `odds.jsonl` gains `look_ahead` (candidates, tables, resulting policy, raw move, reason, time), `decisions.jsonl` a short one. A line is written once the client has
  said which move it sent, so both files name the same move. Games without the flag are written as before.
- A game that ends during a look-ahead drops it and sends nothing.

Games against the scripted opponent on the local server, model: snapshot 17 (944k weights), one CPU thread, `python -m livetest.look_ahead_check`:

| Run | Games | Errors, late, defaults | Turns looked ahead | Time per looked-ahead move: mean, 95%, longest |
|---|---|---|---|---|
| **depth 2, open** | 20 | 0, 0, 0 | 92 of 144 | **375 ms, 538, 612** |
| **budget 1 ms** | 20 | 0, 0, 0 | 0 of 131, all the raw move | none; the raw answer took 14 ms, longest 24 |
| depth 2, closed (V2 settings, tiny pack's odds) | 20 | 0, 0, 0 | 98 of 131 | 340 ms, 486, 654 |
| depth 2, 2 worlds, closed | 10 | 0, 0, 0 | 63 of 72 | 644 ms, 1,026, 1,241 |
| depth 1, open | 10 | 0, 0, 0 | 72 of 72 | 277 ms, 446, 479 |
| depth 3, open | 10 | 0, 0, 0 | 62 of 83 | 644 ms, 979, 1,183 |
| depth 3, budget 400 ms | 10 | 0, 0, 0 | 12 of 83, the rest raw | longest answer of any kind 387 ms |
| depth 2, closed, V1's settings | 2 | 0, 0, 0 | 0 of 20: `closed-sheets:no-beliefs` | none |

In the open and V2-closed runs with a normal budget the only reason for not looking ahead was an Illusion user on a team. In every run the client's and the brain's records agree and the one-pass report
passes. A full-size model will be slower; with 5 s there is room for about ten times these figures.

Check 8.4a on the 20 depth-2 games: 174 of 174 positions have byte for byte the inputs of the training path.
Depth 0: no look-ahead module is loaded in either process (tested), `showdown-live` tests as before.

## Closed sheets

- `beliefs` in the root text: the guessed set of every opposing Pokémon, what was shown, and the state of the player's own reader of the lines. In `input` whatever is hidden
  stays null: a guess is never written as if it were shown.
- World 1 takes the guesses of `engine/src/belief`. Worlds 2 and up are drawn (`drawSets`) with the same odds: a listed set that agrees with everything shown, by weight, or
  unlisted details from the species' lists. No item twice, a stone only on its species, no Choice item on one that has used two moves in this stay.
- In a simulated turn both seats stay closed (`closed.js`): each is a `BotPlayer` that reads only the simulated lines, so the model gets inputs of the kind it is trained on. The
  opponent's seat knows its own team in that world and, of mine, what the real lines have shown.

| Check | Mark | Result |
|---|---|---|
| LA2.6 twins, root text and complete `la.run` result, depths 1 to 3, 1 and 2 worlds | at least 2,000, 0 differences | **0 of 2,948.** 2,111 of them differ in item, ability, moves, spread or several; the rest in choices not yet shown, order, bench |
| LA2.6 field by field: a true item, ability or move no line has named is nowhere in the text but as a guess, and the guesses follow from what was shown | 0 leaks | 0 in 5,896 texts (about 160,000 hidden details; the guesses happened to be right in 39%) |
| Planted leaks: item, moves or ability in the guesses, item as if shown, true spread bucket, real seed | each caught | 6 of 6, in the text and in the result |
| The world as the player sees it equals its own input with that world's sets | 0 | 0 of 4,878 worlds |
| Sets of the worlds accepted by Showdown's validator | all | all of 4,878 |
| Worlds played on for three turns | 0 crashes | 0 |
| True sets given, real choices played: my seat's next input block equals the real player's | byte for byte | 1,500 of 1,501. The other: a hidden Terrain Extender on a Pokémon that had fainted, a guess about a duration. 12 turns with a silent swap of abilities between two opponents left out |
| Same, the opponent's seat's view of my team | measured | 1,472 of 1,485; the others are abilities the real opponent can rule out from its own items (Frisk), one reader detail |
| Two tables: two seats in one process, runs interleaved, against each alone in its own process | equal | equal, rows and results; a second plain table in one process is refused |
| Open sheets unchanged against the commit before | equal | 602 texts and results, same sha256 |

**Not supported, closed sheets, by decision** (1,000 decisions each, world 1):

| Teams | Share | Causes |
|---|---|---|
| Tiny pack (top and mutant) | **21.4%** | transformed 66, trapping move 52, Commander 33, Opportunist 28, Future Sight 16, Battle Bond 13, Wish 2, Lock-On 2, other options than the real request 2 |
| Random legal teams | **17.0%** | Commander 62, Opportunist 38, Dragon Cheer 38, Future Sight 12, trapping move 10, Battle Bond 4, Wish 2, Ally Switch 2, other options 1, HP percentage 1 |

Teams with Illusion are not in these counts (always refused). All causes but the last two and `stats` (below) are LA1's, not special to closed sheets. The tiny pack is
a test file: V2's real pack must be measured again. 0 decisions lacked guesses.

    node engine/tools/lookahead_leak.js --check closed-twins|closed-plants|closed-worlds|closed-leaves [--decisions N] [--seed S] [--teams pack|legal] [--kinds item,sheet]

Seeds: twins 1 to 8 (260 each), 21 and 22 (400 each, hidden details only); worlds 2; leaves 1; plants 1. `closed-leaves` exits with 1 for the one case above.
Two mistakes of the new field check itself were corrected on the way, both about shown things it called hidden: an item that Trick moved to my Pokémon, and the one ability of a Mega.

Regression: engine look-ahead, V2, obs4 and bot tests 231 of 231; `tests/lookahead` and the bot's new Python tests all pass; `showdown-live` Node tests 98 of 100 (the two below).

## Note for V2's package W8 (closed games in the worker)

The closed seat is the `BotPlayer` with beliefs that W8 already makes. Right after its `decide(request, {refused})`, before it is fed another line:

    const text = require('./lookahead/root').fromPlayer(player, request, {refused, profile: name});
    open({calc, encoder, table: player.table, odds: player.setOdds, hideNames, evaluate: rows => ask(run, rows)})
        .run(text, {...st.la.cfg[m.s], cand: m.cand, value: m.value, seed: m.seed});

1. In `lookahead_seam.js` `forWorker`, `look`: replace the `unsupported:closed` line by this for closed seats, and pass `table` (the seat's view) to `open` for open seats too.
   `engine/test/lookahead_worker.test.js` expects `unsupported:closed` until then.
2. The text must be written while the player stands at the decision. The frame `la` comes back before the seat has chosen, so calling `fromPlayer` in `look` is in time.
3. The calculator holds one bucket table per process, whatever the number of handles. `open` refuses a second one. Views of the combined table must share its `text`. Key `attach` in **both**
   `calc/odds.js` and `calc/factdata.js` on that text: today each switch of table object loads it again (right, but slow). `rowOf` caches by `stats_table_sha256`, so views with
   the same statistics need the view's name in that key.
4. A player without beliefs gives `unsupported:closed-sheets:no-beliefs`; one without set odds `unsupported:closed-sheets:no-odds`.

## Deviations

1. Files outside my list, each a few lines: `engine/src/obs4/index.js` (exports the coder of plain state, for the reader's snapshot), `engine/src/lookahead/expand.js` (`allSpreads` split
   out), `vespasian/league/export.py` (an exported model keeps its `look_ahead` block). New: `engine/src/lookahead/closed.js`, `engine/src/harness/lookahead_closed.js`.
2. Set odds go to `open`, not into the root text: they are fixed for a process and large. `open`'s old parameter `tables` is now `table`.
3. `unsupported:stats` for closed sheets while Power Split, Guard Split or Speed Swap stands.

## Found, not changed

- `engine/src/bot/protocol_state.js` does not know Power Split, Guard Split and Speed Swap: the bot's facts keep the old stats. The same moves are not noticed by an
  open-sheet look-ahead when they changed the opponent's stats. For the owners of W6 and LA1.
- The same file keeps a rampage (Outrage, Thrash) after the line that ends it with confusion, when both are in one action. The bot's input is then wrong for a turn; the look-ahead steps
  back (`closed-sheets:options`).
- `engine/src/lookahead/timers.js` does not count the PP of a Round that follows a partner's Round (off by 1).
- Two tests failed before this work and still do: "closed sheets are off-training ..." in `showdown-live/tests/v2_bot_profile.test.js` (it reads a file after 30 ms). Also failing here for
  reasons outside this package: `test_safety8` (no `ifconfig`), two of `test_bootstrap10` (crates not in the cache), `tests/v2/test_benchmark.py` (imports `vespasian.bot`, which moved).

## Decision rows for LA7 to merge

| Decision | Why |
|---|---|
| The bot's look-ahead always has a time limit, 5 s by default, counted from the server's request | A late move is played by Showdown |
| The raw move is drawn before the look-ahead and is what is played when anything is missing | Same as in training games (LA4) |
| Closed sheets: hidden details stay null in the root text; guesses are kept apart | A leak check can then tell a guess from knowledge |
| Both seats of a simulated closed turn see only what the simulated lines show | The model is asked about inputs like those it is trained on |
| A world in which the player has other options than in the real request is not used | A guess can trap a Pokémon that is free |
