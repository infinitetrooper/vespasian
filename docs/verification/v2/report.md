# MD V2: what was proved, and what was not

Everything V2 needs before training has been built and joined. This page is the summary; each package's own record is beside it (`w0.md` to `w10.md`). All runs were on a cloud Linux machine without
a GPU, on 2026-12-24, with random-weight models and with the calculator build in its development mode, because that build is not approved yet.

**Nothing here says that V2 will play well.** That is decided by the benchmark after training.

## Proved

| What | How |
| --- | --- |
| The whole chain fits together | `tools/v2/smoke.sh`: PASS in 7 min 19 s. Teams, pack, odds, training, model file, benchmark and soak, all small. |
| A killed run goes on correctly | In the smoke check a run was stopped with `kill -9` after 2 updates. It went on from its last save to 4, and its versions, status and export work. W9: a repeated check played the same games with the same scores. |
| Every kind of team can be played | Closed sheets: 5,000 of 5,000 games finished, 0 unplayable, 0 discarded, 0 tainted (176,988 decisions, 790 s, seed 1101). Open sheets: 3,000 of 3,000, 0, 0, 0 (103,074 decisions, 356 s, seed 1102). W1: 6,000 open games of random legal teams, 0 of each. |
| Closed sheets do not leak | W6: 2,000 pairs of games that differ only in one hidden detail, 22,266 compared inputs, 0 differ. A planted leak shows up in 298 of 448. |
| Narrowing is honest in closed games | W6: 33,295 observations under right beliefs, 0 ruled out the true spread. |
| Open sheets give the model the same inputs as before | 5,000 recorded decisions of V1's kind, byte for byte. The recording was renewed twice, for faults in the readers that were fixed on purpose (`w1.md`, `w1b.md`). |
| The two encoders agree | W7: 8,400 decisions with believed sets, 0 bytes differ. |
| The bot sees what training sees | W6b: 33,327 positions with open sheets, 0 differences in what the model is given. |
| V1 and V2 can play each other, each with its own inputs | W8's tests, and the small benchmark in the smoke check. |
| The benchmark cannot pass by accident | W10: rehearsals, other seeds, changed files, tainted games and an unapproved calculator are refused or NOT VALID. Trying several seeds in several folders is **not** caught: fix the seed first. |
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
| The approved calculator build in production mode, and that `write-manifest` works on pull request 3's code | [runbook](../../v2-runbook.md), step 1 |
| V1's real weights as a judge | step 3 |
| The real team pack: how strong and how varied its teams are, and how good the guesses made from it are. The numbers in `w6.md` are from invented teams | steps 4 and 5 |
| The real launch: pinning, the Apple GPU, the full-size model, many games at once, the Mac's Python and Rust | steps 8 and 9. Here the launch was tried up to its refusals |
| Speed and K. On the busy cloud machine closed games ran at about 0.8 to 0.9 of the speed of open ones | step 8 |
| A promotion refused because of one kind of sheets, in real games | only tested with scripted scores |
| The full 1,000-game benchmark | step 10 |
| A game on the real Showdown server | never tried by a test, on purpose |

## Known limits

- **The guess is one set, not several.** On teams that were not trained on it is somewhat too sure of itself: chances near 0.6 were right about 0.4 of the time (`w6.md`). The model can learn to trust them less.
- **Illusion:** a disguised Pokémon's moves are booked to the one it looks like until it is unmasked, as a person would.
- **66 of 33,327 positions** give the calculator a slightly different input in the bot than in training, for reasons listed in `w6b.md`. None changed what the model is given.
- The team builder's teams are strong in V1's hands. V1 trained on 100 of the 289 forms, so its opinion of the others is weaker.
