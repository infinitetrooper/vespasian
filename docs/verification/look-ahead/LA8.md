# LA8: look-ahead at play for MD V3

30 and 31 December 2026, in the cloud, with V2 I10 and its own teams. All marks were set before the games they judge.

## The simulated turns on our Rust engine

`look_ahead.play.engine` = `rust` plays them on `sim/` (`battles/core/src/look`). The world is still made in JavaScript, from what the
player was shown, and handed over as text. What the engine has no rule for is played on Showdown.

| Compared with Showdown | Number | Different |
|---|---|---|
| Simulated turns: how they end, every line shown, every byte of the model's row | 23,000 | 0 |
| Whole look-aheads with a stand-in for the model, team preview too, open and closed sheets | 495 | 0 |
| Whole games between two copies of V2 I10 that look ahead, every choice | 12 | 0 |

One simulated turn takes 0.6 ms instead of 7.5 ms on a cloud core. A match runs about twice as fast: the model's own answers are now the slow part.

The games first found one crash: Showdown keeps every hit a Pokémon took, the Rust engine only each foe's latest, and a long list did not fit.
Fixed, and every game after it ran through.

`engine/src/harness/lookahead_rust.js` is the comparison; `engine/test/lookahead_rust.test.js` runs a small one.

## What makes it stronger

An idea first had to look good on 590 saved decisions, each with 16 guesses of what is hidden: the move was chosen on 3 guesses and scored on 8
others. Then it played. "Today" is `depth` 1 with `worlds` 3. "Outside opponents" are five that do not look ahead: V2 I10, I6, and I2, V1 I8, and the
max-damage player, on the same seeds for every setting. Open sheets unless named.

| Setting | Against today's look-ahead | Outside opponents, points above today |
|---|---|---|
| `temperature` 0.01: trust the simulated results more | 58.7% (55.9 to 61.5), 1,000 games | +0.8 (-0.2 to +1.9), 5,000 games |
| that and `opp_looks` 1: expect the opponent to look ahead too | 62.5% (59.9 to 65.1), 1,000 games | **-3.7** (-7.1 to -0.3), 750 games, then stopped |
| that with `opp_looks` 0.5 | 59.9% (58.0 to 61.7), 2,000 games | **+1.7** (+0.5 to +2.8), 5,000 games |
| `preview` 3 with 4 worlds | 54.8% (52.8 to 56.8), 2,000 games | **+2.4** (+0.5 to +4.3), 2,500 games |
| `opp_looks` 0.5, `temperature` 0.01, and `preview` 3 together | not played | +2.2 (+0.2 to +4.2), 2,500 games |

**A copy of itself flatters an idea.** `opp_looks` 1 had the best score of all against a copy of itself (it also beat `temperature` 0.01 alone, 56.6% over 2,000 games)
and made the model weaker against opponents that do not look ahead. So a new idea for play has to pass the outside opponents too.

`opp_looks` 0.5 beat `temperature` 0.01 alone by 53.8% (52.0 to 55.7, 2,000 games), and lost nothing to it against the outside opponents: +0.8 (-0.1 to +1.7).
Both `opp_looks` settings use `opp_width` 4.

| Closed sheets, against today's look-ahead, 1,000 games each | Score |
|---|---|
| `temperature` 0.01 | 53.8% (51.0 to 56.6) |
| that and `opp_looks` 1 | 56.2% (53.5 to 58.9) |
| that with `opp_looks` 0.5 | 56.8% (54.0 to 59.6) |

The last row is no clear gain over either part alone: +1.1 (-0.9 to +3.1) above `opp_looks` 0.5, -0.2 (-2.0 to +1.6) against `preview` 3.

## Time

One game at a time on a cloud computer, V2 I10. The Mac was not measured.

| Setting | A turn, average | Slowest tenth from |
|---|---|---|
| `depth` 1, one guess (the Showdown bot today) | 0.15 s | 0.19 s |
| `depth` 1, `worlds` 3 | 0.34 s | 0.41 s |
| that with `temperature` 0.01, `opp_looks` 0.5, `opp_width` 4 | 0.40 s | 0.52 s |
| the same on the Rust engine | 0.15 s | 0.18 s |

Team preview with `preview` 3 takes about 1.6 s, once a game. With `opp_width` 4, `max_leaves` 400 holds only 3 whole worlds, so `preview_worlds` 3 and 4 make the
same choices (61 of 61 decisions in 8 games).

## Not tested

People. A sharper player is easier to read for someone who plays it often, and none of these opponents learns.

## What did not help, and is not in the code

- More guesses alone (up to 8): at most 0.1 point a decision above 3 guesses on the saved decisions. Not played.
- The turn solved as a game between both sides: 56.0% (52.5 to 59.5) after 500 games against today's, behind the others, stopped.
- A sharper first idea before the look-ahead: 0.9 to 1.2 points a decision worse. A sharper choice after it: nothing on top of `temperature` 0.01.

The marks and every result file: `v3-checks/look-ahead-2` in the project's files.
