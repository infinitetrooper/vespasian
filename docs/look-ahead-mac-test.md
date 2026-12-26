# Testing look-ahead on a copy of V1

One command answers two questions, on this Mac, with V1 itself:

1. **Playing:** does V1 play better when it looks ahead, with which setting, and what does a move cost?
2. **Learning:** does V1 learn more when it is trained with look-ahead?

V1 is only read. Everything runs on copies in a folder of its own, and V1's files are compared before and after.
What look-ahead is, and its settings: [look-ahead.md](look-ahead.md).

## Steps

**Not planned at the moment** (Akhil, 2026-12-26): look-ahead is used for playing only, and the [Showdown bot](look-ahead-bot.md) measures that, from the main folder. This test needs a second folder.

**1. Make a second folder.** V1 may go on training.

```sh
cd /Users/akhilvarma/Developer
git clone https://github.com/infinitetrooper/vespasian.git vespasian-look
cd vespasian-look
tools/look-ahead/mac-prepare.sh
```

The last line it prints is the command for step 3.

**2. Stop V1**, in the main folder: `./stop.sh`

**3. Run the test**, in the second folder:

```sh
tools/look-ahead/mac-test.sh
```

| To | Add |
|---|---|
| only test playing | `--only play` |
| only test learning | `--only learn` |
| train each copy longer than 4 hours | `--hours 12` |
| play with another version than V1's best | `--version 9` |

Ctrl-C stops it at any time. The same command goes on from there. What is lost is at most one lot of 200 games, or one block of an hour. You can start with `--only play`,
and later give the command without it. A larger `--hours` later goes on training, it does not start again.

**4. Read the answer:** `vespasian-look-results/REPORT.md`, beside the second folder. It is written after every step, so you can look while it runs.

**5. Start V1 again**, in the main folder: `./start.sh`. When you no longer need them, delete `vespasian-look` and `vespasian-look-results`.

## How long it takes

Learning trains for 8 hours by default (4 for each copy), and then plays its matches. How long the games take on the Mac is not known: V1 is five times the size of the model that was tried in the cloud.
The first lot of 200 games shows it, and the report lists the minutes of every step. If V1 may not rest for that long, do the two halves on different days.

## What it does

**Playing.** V1's best version plays itself on the same teams from both sides. One side looks 1 turn ahead.

| Step | Match | Games | When |
|---|---|---|---|
| `first` | 1 turn against off | 400 to 1,000 | always |
| `narrow` | 1 turn with 1 answer of the opponent against 3 answers | 1,000 | if `first` is WORTH IT |
| `time` | time for a move at each setting, one game at a time | 80 | always |
| `bot` | against max-damage, with and without | 200 | always |
| `two`, `three` | 2 turns against 1, then 3 against 2 | 400 to 1,000 each | last of all, and only if the depth before it won |

**Learning.** Two copies go on from V1's newest save with the same seed: one as always, one with look-ahead advice on a quarter of its decisions. They take turns in blocks of an hour (as always, with, with, as always),
so that heat and time of day fall on both. Then they play each other, and neither looks ahead while playing:

| Match | Games | What it says |
|---|---|---|
| after equal time | 2,000 | **the verdict**: is it worth the training time? |
| at the same number of updates | 1,000 | does it learn more from the same amount of practice? |
| each against V1 before the test | 1,000 each | did these hours teach V1 anything at all? |
| each against max-damage | 100 each | a check against something that never changes |

## The words in the report

Fixed on 2026-12-25, before any number of V1 was seen.

| Word | Rule |
|---|---|
| **WORTH IT** | 1 turn scores at least 55% against off, and the interval lies above 50% |
| **SMALL GAIN** | the interval lies above 50%, but the score is under 55% |
| **NO GAIN SHOWN**, **WORSE** | the interval holds 50%, or lies under it |
| **LEARNS MORE** | after equal time the copy with look-ahead scores at least 53%, and the interval lies above 50% |
| **LEARNS LESS** | at most 47%, and the interval lies under 50% |
| **NO DIFFERENCE SHOWN** | anything between |

`first` stops from 400 games on when its interval lies wholly above or wholly under 55%. How often each word comes out, by simulation:

| True strength of 1 turn against off | 50% | 53% | 55% | 57% | 60% |
|---|---|---|---|---|---|
| WORTH IT | 0% | 8% | 52% | 93% | 100% |

| True effect of training with it, in points | -4 | 0 | +2 | +3 | +4 | +5 |
|---|---|---|---|---|---|---|
| LEARNS MORE | 0% | 2% | 24% | 51% | 77% | 92% |
| LEARNS LESS | 77% | 2% | 0% | 0% | 0% | 0% |

So the learning test finds a large effect, not a small one. More hours do not make the match sharper, they give a slow effect time to grow. The second table assumes that two equal training runs differ by about 1 point through luck,
as two did in the cloud.

## What can go wrong

| It says | What to do |
|---|---|
| `refused: something of this project is running` | stop V1 with `./stop.sh` in the main folder |
| `refused: something that was started from this folder ... is still going` | paste the line it gives, then the same command again |
| `refused: ... missing here` | run `tools/look-ahead/mac-prepare.sh` |
| `refused: ... holds a trial with other settings` | the code or `--version` changed since: add `--out` with a new folder |
| `STOPPED: ...` | the same command goes on. If it stops at the same place twice, the log named there says why |
