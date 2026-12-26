# V8 with look-ahead on Showdown

The question: how much higher does the bot's rating get when V8 looks one turn ahead? Everything else stays as it was: the same account, team, model and way of choosing moves.
What look-ahead is: [look-ahead.md](look-ahead.md). How the bot works: [play.md](play.md).

## Steps

Everything runs from the main folder, on `main`.

**1. Stop the bot** if it is running: double-click `showdown-live/stop.command`. It finishes its open game.

**2. Pull, and build the encoder**, which V2 changed. Do this before a trial starts, not during one:

```sh
cd /Users/akhilvarma/Developer/vespasian
git pull
.venv/bin/python -m vespasian.rsenc.build
```

**3. Start V8 with look-ahead:**

```sh
showdown-live/start.command MD-V1 I8 --look-ahead
```

It is the usual start command with one option more. `I8` and `V8` are the same model; V1's files keep the name V8, so the bot says `MD-V1 V8 + 1 turn`. `--look-ahead 2` looks two turns ahead. `stop.command`, or Ctrl-C, stops it as before.

**4. Look at the result** whenever you like:

```sh
.venv/bin/python tools/look-ahead/bot_report.py
```

**To go back:** stop it, and start the bot as always (`showdown-live/start.command`).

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
- **It may run beside V2's speed and learning trials** (Akhil, 2026-12-26: a bot beside training is the real situation). They do not refuse each other, and they can run from the same folder. Do not pull or build while either runs.
- A busy Mac makes look-ahead slower, not late for Showdown, which allows 55 seconds a turn and 7 minutes a game. In the cloud, with an untrained model of V8's size: nine moves in ten within 0.3 s beside a
  small learning trial, and within 4 s with the processor far overloaded as well (18 moves, the slowest 4.9 s, one played without looking ahead). `bot_report.py` shows how often that happens.
- Games with look-ahead are saved under their own name, so `showdown-live results` shows them apart too.
