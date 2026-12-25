# LA1: sampling hidden details and building a world

Built: `engine/src/lookahead/timers.js` (`readTimers`), `world.js` (`sampleHidden`), `build.js` (`buildWorld`); the harness
`engine/src/harness/lookahead_fidelity.js` with `engine/tools/lookahead_fidelity.js`; tests `engine/test/lookahead_world.test.js`,
`engine/test/lookahead_build.test.js`.

## Results against the marks (cloud machine shared with other jobs, 2026-12-24)

2,000 games on teams of the generator, both seats, a third each played by random, max-damage and mixed bots. 28,257 turn decisions with more than one option.

    node engine/tools/lookahead_fidelity.js --seed 4 --games 1500 --workers 2 --turns 3 --forward 1
    node engine/tools/lookahead_fidelity.js --seed 4 --first 1500 --games 500 --workers 2 --turns 3 --forward 1

| Check | Mark | Measured | |
|---|---|---|---|
| LA1.1 the world read back as the player's input, every field | 0 differences in 20,000 decisions | 0 in 26,107 | met |
| LA1.1 legal list, in order | 0 differences | 0 in 26,107 | met |
| Unsupported, of all turn decisions | at most 5% | **7.6%** (2,150 of 28,257), all of them `illusion` | **missed** |
| Unsupported, Illusion games left out | (no mark of its own) | 0 of 26,107 | |
| LA1.2 spreads: remaining buckets only, chi-square, 100,000 draws on each of 5 positions | pass | pass (99.9% limit) | met |
| LA1.2 brought four, HP percentage, same seed same world | pass | pass | met |
| LA1.3 the turn really played, both players' lines | at least 97% exact | 26,234 of 26,234 | met |
| Build cost per world | under 6 ms (target) | mean 1.9 to 2.0 ms, median 1.4, 95th percentile 5.6 | met |

Sampling the hidden details costs 0.1 ms and `readTimers` 0.14 ms a decision, on top.

**The miss.** Section 4.3 rules out every game in which either sheet holds an Illusion user. The generator puts one in 149 of these 2,000 games (7.5%), so the rule alone
is over the 5%. Nothing else was unsupported. It is a decision for the plan, not something the builder can repair: accept the figure, or allow
Illusion games in which only the player's own side holds the user (the player knows that Pokémon fully; not built and not measured).

LA1.3 mismatch classes left: none. More than the marks ask:

| Extra check | Result |
|---|---|
| The same world played on, never rebuilt, for a 2nd and 3rd real turn | 22,532 of 22,532 and 18,830 of 18,830 exact |
| The true sleep, confusion, trap and rampage counters and the true HP are among what `sampleHidden` can draw | 0 outside in 55,570 |
| Sampled worlds played on for a turn with random legal choices | 26,107 worlds, 0 crashes |
| `--rare --seed 7 --games 600`: two moves of every Pokémon replaced by rarely used ones | 0 differences in 9,127; 9,310 of 9,310 turns exact; 18.2% unsupported (causes below) |

## What the harness found

Each class had one cause and was mended there; no comparison was loosened. Only wall-clock lines are left out of it.

| Mismatch | Cause |
|---|---|
| Helping Hand failed on a Pokémon that had just come in | `newlySwitched` is true for one that never came in |
| Another damage roll after a recharge turn | A move that goes on by itself keeps its target place; without it Showdown draws a random one (`lastAim`) |
| Aegislash came back in Blade's details | A change of forme that is not for good leaves the details alone |
| `status:<id>:start` for 3.3% of decisions | A Pokémon that fainted in its slot keeps its status by name |
| `shiny` missing | It is shown at team preview, so it is read there. First taken for something a player cannot know; it is not |
| Another random order with two field effects up (rare moves) | Field effects need the field as their target, or they sort before the others |
| Uproar one turn too long; a rampage without its start; PP after Spite (rare moves) | `[upkeep]` lines, renewals and Spite's line were not read |

## Unsupported, by name

- Whole decision: `illusion`; `closed-sheets:no-beliefs`; `preview`; `slots`; `transformed`; `stats` (my request and my sheet disagree); `hp-percentage`;
  `more-than-four-shown`; `attacked-by`; `forme:<id>`.
- Pending slot effects: `slot:wish`, `slot:futuremove` (Future Sight, Doom Desire), `slot:healingwish`, `slot:lunardance`. Healing Wish stays refused for the rest of
  the game once used, also after it has worked.
- Volatiles without a rule: `volatile:stockpile`, `volatile:syrupbomb`, and any not named in `build.js`; `volatile:<id>:start` and `status:<id>:start` when the
  lines never showed the start.
- Abilities: Neutralizing Gas, Gorilla Tactics, Truant (no Pokémon of the format has them); Cud Chew after a berry was eaten. Commander, Battle Bond and Opportunist were refused here and have rules since 2026-12-25
  ([final.md](final.md), "After the fixes").
- Any weather, terrain, field or side condition not named in `build.js`.

With the rare moves the causes were Future Sight 699, Healing Wish 543, Stockpile 368, Syrup Bomb 254 and Wish 168 of 11,159 decisions.

The lists rest on a scan of the 414 species, 228 abilities, 178 items and 542 moves legal in the format for code that keeps state of its own. `Nightmare` and `Rage` have a rule
that no run reached; every other volatile rule was reached at least once.

## Differences from the plan

| Point | What was built | Why |
|---|---|---|
| Team choices | The sides are made directly, then every field is written, then Showdown's own `endTurn` makes the turn and both requests | Entering team choices sets off switch-in events that would have to be undone |
| Sleep length | Drawn with Showdown's odds (2, 3 or 3 tries) without the values already ruled out | The plan said uniform; three is twice as likely as two |
| Aim of a charging move | Sampled | Showdown blanks the target of that line |
| HP percentage | Below 100 maximum HP some spreads cannot show some percentages: the draw is then among those that can | Otherwise a possible position would be refused |
| LA1.3 | Compares the lines of both players in one, forced switches of the turn included | It holds everything either seat sees |

## Open

- Closed sheets: `beliefs` is taken as `{sets: {<index>: {item, ability, moves}}, odds: {<index>: [{item, ability, moves, weight}]}}`. Tested only with beliefs equal to the
  sheet and a fully known input; V2's belief package was not in this tree.
- The bots are random and max-damage players. Positions of a trained model were not measured.
