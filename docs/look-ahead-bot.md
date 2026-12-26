# V8 with look-ahead on Showdown

The question: how much higher does the bot's rating get when V8 looks one turn ahead? Everything else stays as it was: the same account, team, model and way of choosing moves.
What look-ahead is: [look-ahead.md](look-ahead.md). How the bot works: [play.md](play.md).

## Steps

**1. Get the second folder ready.** V1 may go on training, and the bot may go on playing. If you already made it for the [test on a copy of V1](look-ahead-mac-test.md), only `git pull` in it and give the last line again.

```sh
cd /Users/akhilvarma/Developer
git clone --branch claude/project-thread-tisvbn https://github.com/infinitetrooper/vespasian.git vespasian-look
cd vespasian-look
tools/look-ahead/mac-prepare.sh
```

**2. When V1 has stopped, stop the bot** that is running: double-click `showdown-live/stop.command` in the main folder. It finishes its open game.

**3. Start V8 with look-ahead**, in the second folder:

```sh
tools/look-ahead/mac-bot.sh
```

It says `MD-V1 V8 + 1 turn` when it starts. It uses the main folder's account, team, and saved games. `tools/look-ahead/mac-bot.sh V9` plays another version. `stop.command` in the main folder, or Ctrl-C, stops it as before,
and the same line starts it again.

**4. Look at the result** whenever you like:

```sh
.venv/bin/python tools/look-ahead/bot_report.py
```

**To go back:** stop it, and start the main folder's bot as always.

## How it is judged

V8's games without look-ahead are the comparison. The rating is averaged over every game after a side's first 50, because the rating needs about that long to settle.

| Word | Rule |
|---|---|
| **TOO EARLY** | fewer than 250 rated games with look-ahead |
| **HELPS**, **HURTS** | the average rating differs by more than luck explains: about 58 points at 250 games |
| **NO DIFFERENCE SHOWN** | anything less |

Fixed on 2026-12-26, before the first game. In a simulation it says HELPS in 2% of tests when nothing changed, in 51% when the bot is really 60 points better, and in 95% when it is 100 better.

## What to keep in mind

- **V8 looks ahead only with open team sheets.** It never learned to guess hidden items and moves, so in a closed game it plays as before. V2 can look ahead in both.
- The bot's guess of the opponent's move comes from V8 itself. Other players do other things, so expect less than when V8 plays itself.
- A move is sent within 5 seconds, whatever happens. When the time runs out it plays the move it had without looking ahead.
- **It may run beside V2's speed and learning trials** (Akhil, 2026-12-26: a bot beside training is the real situation). They do not refuse each other. Do step 1 before a trial starts, because its builds and tests can make a trial stop.
- A busy Mac makes look-ahead slower, not late for Showdown, which allows 55 seconds a turn and 7 minutes a game. In the cloud, with an untrained model of V8's size: nine moves in ten within 0.3 s beside a
  small learning trial, and within 4 s with the processor far overloaded as well (18 moves, the slowest 4.9 s, one played without looking ahead). `bot_report.py` shows how often that happens.
- Games with look-ahead are saved under their own name, so `showdown-live results` shows them apart too.
