# V3's engine against Showdown

Checked on 2026-12-30 on a cloud machine, against the installed Showdown (`54ec6f0`). "Same" means every line, request,
refusal, and winner; where it says draws, also every random draw. What the engine is: [sim/README.md](../../../sim/README.md).

| Check | Result |
| --- | --- |
| 100,000 games played by V2's I10 on both sides, each of the 100,000 training teams once on side 1 and once on side 2 (`played`) | **same: 0 of 100,000 differ** (2,051,576 choices, 1,078 of them refused, 38,051,190 lines) |
| 1,469 recorded games, all formats, with draws (`cargo test`) | same |
| 2,100 games with odd choices: 151,055 choices, 93,851 of them refused | same |
| 400 games of the max-damage player, and 30 long games (29 end at the turn cap) | same |
| Battles rebuilt between turns (62,521 positions) and inside a turn (670), then played on, with draws | same |
| Guessed sets: the true sets, at every decision of the recorded games | nothing changes |
| Guessed sets: over 50,000 random ones | shown HP, status, boosts, and used moves stay, and the battle plays on |
| Hidden information: the other side's stat points, unshown moves, items, abilities, bench, and choice changed (over 20,000 places) | the player is sent the same; three planted leaks are found |
| Every ability and item callback Showdown lists, and every standard move | has code in the engine |

`cargo test` in `sim/` repeats the rest; a sample of 184 of the played games (rows 1, 3, and 4), and two that once differed, is in
`check/played.tsv.xz`.

A separate check of the first version found that a guess could move the shown HP by 1% under Champions' rounding, that
`played` accepted unfinished games, and that the hidden-information test left out the other side's choice. All three were
fixed before the results above.

One real difference was found later, in 1 of 20,000 random games with unusual teams played by V3's game side: Leftovers that
Symbiosis passed on at the end of a turn still heal the old holder on Showdown, and didn't here. It was fixed, the game is
in `check/played.tsv.xz`, and the 100,000 games were compared again with the fixed engine (the result above).

A second one was found on 31 December, again in 1 of 20,000 such games: a Pokémon that Revival Blessing revives in its own slot stands
there out of play until it switches back in, and Leech Seed healed it in that moment. Showdown takes the HP from the seeded Pokémon and
heals nobody. Fixed, and the game is in `check/played.tsv.xz`. Of 10,000 random games in which every other Pokémon had Revival Blessing and
most moves act at the end of the turn, the old engine played 11 differently and the fixed one 0 (7,384,894 lines). 28 of the 124,000 teams
in V2's pool have both moves. The 100,000 games were compared again with
the fixed engine (main 156ba75): the result above, to the line.

Then 66,000 random games weighted to what is rare in V2's pool (all its 289 species, 520 moves, 213 abilities, and 178 items, with 31,598
Mega Evolutions chosen), half of them with moves, abilities, and items mixed across species: 0 differ (43,700,284 lines). None of them reached the turn cap.

## Speed

One core of the cloud machine, on 250 pairs of our teams. The machine is noisy, so these are ranges over several runs.

| Playing | Games per second |
| --- | --- |
| Random choices, no text | 5,800 to 8,700; the untouched copy gives 6,600 to 8,700 in turn with it |
| V2's games, with both players' lines and requests as text | 1,200 to 1,800 |

## Known limits

- A guess can't be checked against what a player was only told, such as an announced ability or a knocked-off item. The
  caller must leave those alone.
- Nothing outside the tests uses the engine yet. The game side of V3 comes next.
