# LA2: opponent-seat observer, root text, leak checks

2026-12-24, cloud container, 4 shared cores. Plan: `docs/think-ahead-plan.md` 3.3, 4.3, 4.4, 5, 7 (LA2). Status: **one mark is missed** (LA2.2, not a leak: the
bot's state reader has bugs in a file this package may not edit). LA2.5 and LA2.6 are done in part. Everything else holds.

## What was built

| File | What |
|---|---|
| `engine/src/lookahead/shadow.js` | `Shadow`: an `Observer4` for the other side fed my view lines, my exact HP rewritten to Showdown's public form. `seat({preview, hpAt})` gives the observer to use in a world |
| `engine/src/lookahead/root.js` | `rootText` (one writer for both producers), `fromPlayer(botPlayer, request, {refused, profile})` |
| `engine/src/lookahead_seam.js` | `fromGame(game, side, observer, shadow, narrowing, {profile})`, `newShadow`. Requiring it loads no look-ahead module |
| `engine/src/harness/lookahead_leak.js`, `engine/tools/lookahead_leak.js` | The checks below. `twins({compare: [{name, of(rootText)}]})` is where LA3 adds `la.run` (`of` may be async) |
| `engine/src/obs4/index.js`, `history.js` | `snapshot()`, `Observer4.restore()`. In the history, three waiting lengths (Encore, Disable, Taunt) were functions and are now plain data |

The door: the calculator input is written field by field from the reader's SCHEMA, and an opponent's exact HP, max HP, stats, spread or damage makes `rootText` throw.
An observer that has not read the present turn makes it throw too.

## Results

Commands: `VESPASIAN_CALC_VERIFY=1 node engine/tools/lookahead_leak.js --check <name> --decisions N --seed S`.

| Check | Mark | Result |
|---|---|---|
| LA2.1 door | static scan and unit tests | Pass (`lookahead_root.test.js`), for the files that exist; `la.run` comes with LA3 |
| LA2.2 producer equality | 500 games, 0 differences in 10,000 decisions | **Missed: 52 differences in 10,000** (534 games, seed 101; 53 more left out for Illusion). Causes below |
| LA2.3 twin games | 0 differences over 2,000 | Pass for the root text and for LA1's built world: 0 in 3,002 (834 pairs, 644 diverged later, 62 gave no decision; seed 102). 2,230 were past turn 1, the deepest at turn 45. The world part: 5,778 worlds built, 226 refused alike. `la.run` is not covered yet |
| LA2.4 planted leaks | both checks report | Pass for the true spreads and 7 more; one is caught by LA2.2 but not by twins (table below) |
| LA2.5 real battle untouched | about 1,000 look-aheads | Root text part only: 1,000 texts, battle JSON (seed included) unchanged, no `toJSON` call. The worker part needs LA3 and LA4 |
| LA2.6 closed sheets | 0 leaks, 0 differences | Early run with today's `BotPlayer` (no beliefs yet): 0 differences in 2,000 twin decisions, 0 unrevealed items or moves (seed 106). Root text only: LA1 refused every closed world. Run again with V2's beliefs |
| Shadow equality | 99% of 10,000 | 99.77% (9,977; seed 103) **when the truth includes the exact HP behind past HP lines**; 25.67% with the present position alone. See below |
| Restore | 0 differences over 200 games | Pass: 0 in 4,968 observations, 1,668 restores, 42 Illusion games, open and closed (seed 105) |

An extra check, stronger than twins on hidden state: at each of the 10,000 decisions of LA2.2 the hidden parts of the battle object were changed in place (spreads,
stats, exact HP and max HP with the same shown percentage, random generator, bench, damage records, the opponent's entered choice; sleep, confusion, trap, rampage
and Substitute counters in the 324 decisions that had one) and the text written again. **0 of 10,000 texts moved.**

### LA2.2: the 52 differences

All are in `input`, all come from `engine/src/bot/protocol_state.js` (V2's file, not edited), and in all of them the lines show what the bot missed. No hidden
information is involved: the worker's text is the right one. The bot on Showdown computes its facts from this same wrong input today.

| Cause | Count (seed 101) | Fix |
|---|---|---|
| A partial trap whose trapper is gone ends with `\|-end\|X\|Infestation\|[partiallytrapped]\|[silent]`. `_x_end` deletes `infestation`; `partiallytrapped` stays for good | 50 | In `_x_end`: `if (p.includes('[partiallytrapped]') && id !== 'octolock') id = 'partiallytrapped';` |
| A Pokémon that faints from its own High Jump Kick crash keeps `moveLastTurnResult` 0; Showdown has none | 2 | Clear it when the Pokémon faints this way |
| Trick or Switcheroo that swaps one Choice item for another: Showdown drops the lock, the bot keeps the old one | 0 (14 of 10,000 on seed 111) | Drop `choicelock` when the item changes, also to another Choice item |

With the first fix in a scratch copy, seed 101 gave 2 differences and seed 111 gave 14. So 0 needs all three fixes, and a new seed can still show others.

### Planted leaks

1,200 decisions of each check, seed 104. Every plant changed all 1,200 texts in LA2.2.

| Plant | Twins (of 1,203) | Battle changed in place (of 1,200) |
|---|---|---|
| true spreads (`trueSpreads`) | 533 | 1,200 |
| exact HP | 180 | 1,185 |
| which four were brought | 153 | 647 |
| order of the unseen bench | 294 | 647 |
| exact HP as a 1e-9 part of the percentage | 43 | 911 |
| the battle's random seed | 101 | 1,200 |
| the opponent's entered choice | 51 | 1,200 |
| shadow fed the opponent's own lines | 223 | 0 (it is in the lines, not the battle) |
| sleep and confusion counters | **0** | 7 |

Twin games alone would have missed the counters. LA3 should keep the in-place check for its own result.

### Shadow equality: read this before using the number

The opponent's own observer records how much its Pokémon were hurt in the last two turns from exact HP (37.4%). I am only shown whole percentages (37%), so a shadow
that sees no hidden line cannot hold the same figure. Those figures were the only difference in 7,410 of the 7,433 positions that differ without the exact HP.
`seat({hpAt})` lets a world supply exact HP for past HP lines; the 99.77% uses the true ones. A sampled world without `hpAt` gives the seat model figures rounded to
one percentage point. The 23 left over are all PP counts (off by one in the ten looked at).

## Cost

Mean over 10,000 decisions with other jobs running: `fromGame` 2.4 ms, `fromPlayer` 2.5 ms, once per looked-ahead decision. The text is 46.5 KB on average, 53.5 KB at
most: observer 14.6, shadow 13.8, input 13.0, request 2.2, timers 1.0 KB. The size does not grow with the game's length.

## Other tests

The nine existing test files that touch obs4 give the same result line by line as before the change (three `encoder4` tests fail before and after, as in
`baseline-failing.txt`). Old and new obs4 gave equal observations in 7,289 of 7,289 decisions of 300 games.

## Deviations

- The tests were written after the first version of the code, not before it.
- `fromPlayer` takes the request (a `BotPlayer` does not keep it), and the root has one more field, `refused`: the choices Showdown refused at this decision. Candidates
  are indices into the legal list, which leaves those out.
- `fromGame` refuses closed sheets: the game's reader knows the whole sheet. Closed seats use `fromPlayer`.
- In closed games the shadow has no sheet of the opponent yet. That needs V2's believed sets.

## Decision rows for LA7

| Decision | Choice |
|---|---|
| Observer state as JSON | Written generically (whatever fields the observer has), so a field added later is carried without a change here |
| Hidden state check | Twin games plus the battle changed in place at every decision; both must be clean |
| Opponent-seat damage figures | Shown percentages unless the world supplies exact HP |
