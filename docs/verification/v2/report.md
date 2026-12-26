# MD V2: what was proved, and what was not

Everything V2 needs before training has been built and joined. This page is the summary; each package's own record is beside it (`w0.md` to `w13.md`). All runs were on a cloud Linux machine without
a GPU, on 2026-12-24 and 25, with random-weight models. The packages ran with the calculator in its development mode. After its build was approved, everything was run again on the joined code the way a real
run works: 3,528 tests passed, 30 were skipped and 13 failed, all 13 for reasons of the machine (`baseline.md`). The smoke check passed too, and 2,000 closed and 1,000 open games finished with 0 unplayable.

**Nothing here says that V2 will play well.** That is decided by the benchmark after training.

## Proved

| What | How |
| --- | --- |
| The whole chain fits together | `tools/v2/smoke.sh`: PASS in 8 min 30 s. Teams, pack, odds, training, model file, benchmark and soak, all small. |
| A killed run goes on correctly | In the smoke check a run was stopped with `kill -9` after 2 updates. It went on from its last save to 4, and its versions, status and export work. W9: a repeated check played the same games with the same scores. |
| Every kind of team can be played | Closed sheets: 5,000 of 5,000 games finished, 0 unplayable, 0 discarded, 0 tainted (176,988 decisions, 790 s, seed 1101). After W13, closed sheets on the smoke check's pack: 2,000 of 2,000, 0, 0, 0 (66,937 decisions, seed 1301). Open sheets: 3,000 of 3,000, 0, 0, 0 (103,074 decisions, 356 s, seed 1102). W1: 6,000 open games of random legal teams, 0 of each. |
| Closed sheets do not leak | W6: 2,000 pairs of games that differ only in one hidden detail, 22,266 compared inputs, 0 differ. A planted leak shows up in 298 of 448. |
| Narrowing is honest in closed games | W13: 35,499 observations under right beliefs in 500 games, 0 ruled out the true spread. |
| Guesses of hidden sets are honest | W13, packs of V2's size: chances and the share that was right differ by 0.005 to 0.011 on train teams, by 0.014 to 0.048 on teams the guesses never saw. |
| Training does not turn around one core of Pokémon | W13, two made-up judges: the two teams of a game share four or more Pokémon in 13% and 11% of the games (65% and 49% before). No Pokémon is in more than half of the best teams' draws. `pack` refuses a narrow pack. |
| Held-out teams are not copies of train teams | W13: 2.6% and 0% of them have five of six sets from one train team (37% before). |
| A run that gets worse at one kind of sheets ends | W13: after 12 such checks in a row it stops with an alert (scripted scores). |
| Open sheets give the model the same inputs as before | 5,000 recorded decisions of V1's kind, byte for byte. The recording was renewed twice, for faults in the readers that were fixed on purpose (`w1.md`, `w1b.md`). |
| The two encoders agree | W7: 8,400 decisions with believed sets, 0 bytes differ. |
| The bot sees what training sees | W6b: 33,327 positions with open sheets, 0 differences in what the model is given. |
| V1 and V2 can play each other, each with its own inputs | W8's tests, and the small benchmark in the smoke check. |
| The benchmark cannot pass by accident | W10: rehearsals, other seeds, changed files, tainted games and an unapproved calculator are refused or NOT VALID. The seed comes from the two models (W12b). The opponent must be the best version of V1's ended run and the judge of the teams, and cannot be changed after the launch (W13). |
| V3 needs only a settings file and data | `tests/v2/test_next_model.py`: a stand-in md-v3 through odds, stamp, configuration, a tiny run and a benchmark. |
| The runbook's commands exist | `tests/v2/test_docs.py`: the programs accept every command, and all links resolve. |

## Found and fixed while joining the parts (W11)

- **About 1 in 1,000 closed games stopped with "more than 4 moves".** Two Pokémon can stand under one name when one uses Illusion. When one of them left, the guess about the other was not worked out again. It
  is now, and guesses only fill free move slots. With an Illusion user in every game: 12 of 1,000 games failed before, 0 of 1,000 after.
- A test exported a version without its settings. The export was right to refuse, so the test now gives them.
- The narrowing check (`calc_narrow.js`) now leaves out transformed Pokémon, as training and the bot do.

## Not proved, only possible on the Mac or later

| What | When it is settled |
| --- | --- |
| The builds and the tests on the Mac itself | [runbook](../../v2-runbook.md), step 1 |
| V1's real weights as a judge | step 3 |
| The real team pack: how strong and how varied its teams are, and how good the guesses made from it are. All numbers here are from made-up judges | steps 4 and 5 |
| The real launch: pinning, the Apple GPU, the full-size model, many games at once, the Mac's Python and Rust | steps 8 and 9. Here the launch was tried up to its refusals |
| Speed and K. On the busy cloud machine closed games ran at about 0.8 to 0.9 of the speed of open ones | step 8 |
| A promotion refused because of one kind of sheets, in real games | only tested with scripted scores |
| The full 1,000-game benchmark | step 10 |
| A game on the real Showdown server | never tried by a test, on purpose |

## Known limits

- **The guess is one set, not several.** Its chances are honest on teams like the trained ones (`w13.md`). On a very small pack, or for teams with habits of their own, they can still be too sure.
- **Speed Swap with open sheets:** the narrowing of spreads can rule out the true one after it. V1 learned with that, so it was mended for closed sheets only (`w13.md`).
- **Rare Pokémon's sets** depend on the judge. With the noisy made-up one the lowest tenth of them is at 0.35 of the best possible, with the plain one at 0.83.
- About half of the held-out top teams still share five of six Pokémon with some train team, though not their sets.
- **Illusion:** a disguised Pokémon's moves are booked to the one it looks like until it is unmasked, as a person would.
- **66 of 33,327 positions** give the calculator a slightly different input in the bot than in training, for reasons listed in `w6b.md`. None changed what the model is given.
- The team builder's teams are strong in V1's hands. V1 trained on 100 of the 289 forms, so its opinion of the others is weaker.
